"""Unit tests for live VideoInputStream and device probing."""

import time
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from amon.sources import SourceError
from amon.sources.stream import VideoInputStream, list_capture_devices


class TestListCaptureDevices:
    def test_lists_openable_indices(self):
        """Asserts device probing returns openable numeric indices and /dev paths."""
        with patch("amon.sources.stream._probe_capture_device") as probe:
            probe.side_effect = lambda device: device in (0, 2, "/dev/video0")
            with patch("amon.sources.stream.glob.glob", return_value=["/dev/video0"]):
                assert list_capture_devices(max_probe=4) == ["0", "2", "/dev/video0"]

class TestOpenCapture:
    def test_integer_uses_cap_any(self):
        """Asserts integer device indices open via CAP_ANY."""
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            from amon.sources.stream import _open_capture

            _open_capture(0)
            capture_cls.assert_called_once_with(0, cv2.CAP_ANY)

class TestVideoInputStream:
    def test_unopenable_device_lists_alternatives(self):
        """Asserts open failure lists available capture devices in the error."""
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            capture_cls.return_value.isOpened.return_value = False
            with patch(
                "amon.sources.stream.list_capture_devices", return_value=["0", "2"]
            ):
                with pytest.raises(SourceError, match="available devices: 0, 2"):
                    VideoInputStream({"device": 99})

    def test_unopenable_device_without_alternatives(self):
        """Asserts open failure reports when no capture devices are found."""
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            capture_cls.return_value.isOpened.return_value = False
            with patch("amon.sources.stream.list_capture_devices", return_value=[]):
                with pytest.raises(SourceError, match="no capture devices found"):
                    VideoInputStream({"device": 99})

    def test_auto_detects_native_properties(self):
        """Asserts native size/fps are detected and become the pipeline fps by default."""
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            _mock_open_capture(capture_cls, width=1280, height=720, fps=25.0)
            source = VideoInputStream({"device": 0})
            assert source.native_size == (1280, 720)
            assert source.native_fps == 25.0
            assert source.fps == 25.0

    def test_processing_fps_caps_output_rate(self):
        """Asserts processing_fps throttles emit rate and timestamps to the capped fps."""
        image = np.zeros((240, 320, 3), dtype=np.uint8)
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            # Pace the mock capture like a real camera so throttling sees
            # wall-clock gaps instead of an instant end-of-stream burst.
            _mock_open_capture(
                capture_cls,
                width=320,
                height=240,
                fps=30.0,
                read_frames=[(True, image)] * 40 + [(False, None)],
                read_interval=0.02,  # ~50 FPS producer
            )
            source = VideoInputStream(
                {"device": 0, "processing_fps": 10, "reconnect_attempts": 0}
            )
            assert source.fps == 10.0

            frames = []
            t0 = time.monotonic()
            for frame in source.frames():
                frames.append(frame)
                if len(frames) >= 3:
                    break
            source.close()
            elapsed = time.monotonic() - t0
            assert len(frames) == 3
            assert frames[1].timestamp == pytest.approx(0.1)
            # 3 frames at 10 FPS need ~0.2s between first and third emit.
            assert elapsed >= 0.18

    def test_reads_frames_from_device(self):
        """Asserts frames are delivered from a path device with buffer size applied."""
        image = np.zeros((240, 320, 3), dtype=np.uint8)
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            _mock_open_capture(
                capture_cls,
                width=320,
                height=240,
                fps=25.0,
                read_frames=[(True, image)] * 8 + [(False, None)],
                read_interval=0.05,  # slower than min emit interval (1/25s)
            )
            with VideoInputStream(
                {"device": "/dev/video0", "reconnect_attempts": 0}
            ) as source:
                assert source.device == "/dev/video0"
                frames = []
                for frame in source.frames():
                    frames.append(frame)
                    if len(frames) >= 2:
                        break
            assert len(frames) == 2
            assert frames[1].timestamp == pytest.approx(1 / 25)
            capture_cls.return_value.set.assert_any_call(cv2.CAP_PROP_BUFFERSIZE, 1.0)

    def test_live_stream_prefers_latest_frame_when_behind(self):
        """Slow consumer must see recent frames, not an unbounded backlog."""
        images = [np.full((16, 16, 3), i, dtype=np.uint8) for i in range(12)]
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            _mock_open_capture(
                capture_cls,
                width=16,
                height=16,
                fps=30.0,
                read_frames=[(True, img) for img in images] + [(False, None)],
            )
            source = VideoInputStream(
                {"device": 0, "frame_buffer_size": 1, "reconnect_attempts": 0}
            )
            # Let the reader collapse the burst into the single-slot buffer.
            time.sleep(0.05)
            frame = next(source.frames())
            source.close()
            assert int(frame.image[0, 0, 0]) >= 5

    def test_reconnects_after_transient_read_failure(self):
        """Asserts a transient read failure triggers reopen and continues delivering frames."""
        image = np.zeros((16, 16, 3), dtype=np.uint8)
        reads = [
            (True, image),  # _detect_stream_size
            (True, image),  # first delivered frame
            (False, None),  # glitch → reconnect
            (True, image),  # after reopen
            (False, None),  # end after reconnect budget
        ]
        state = {"i": 0, "opens": 0}

        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            cap = capture_cls.return_value
            cap.isOpened.return_value = True

            def get_prop(prop):
                if prop == cv2.CAP_PROP_FRAME_WIDTH:
                    return 16
                if prop == cv2.CAP_PROP_FRAME_HEIGHT:
                    return 16
                if prop == cv2.CAP_PROP_FPS:
                    return 25.0
                return 0

            def read():
                i = state["i"]
                state["i"] = i + 1
                if i < len(reads):
                    return reads[i]
                return False, None

            cap.get.side_effect = get_prop
            cap.read.side_effect = read

            def open_capture(device):
                state["opens"] += 1
                return cap

            with patch("amon.sources.stream._open_capture", side_effect=open_capture):
                source = VideoInputStream(
                    {
                        "device": 0,
                        "processing_fps": 1000,  # avoid throttle dropping the recovery frame
                        "reconnect_attempts": 1,
                        "reconnect_backoff_seconds": 0.01,
                    }
                )
                frames = list(source.frames())
                source.close()
            assert len(frames) == 2
            assert state["opens"] >= 2  # initial + reconnect

    def test_estimates_fps_when_device_reports_zero(self):
        """Asserts FPS is estimated from a short read burst when the driver reports zero."""
        image = np.zeros((240, 320, 3), dtype=np.uint8)
        with patch("amon.sources.stream.cv2.VideoCapture") as capture_cls:
            cap = _mock_open_capture(
                capture_cls,
                fps=0.0,
                read_frames=[(True, image)] * 11 + [(False, None)],
            )
            times = iter([0.0, 0.5])
            with patch(
                "amon.sources.stream.time.monotonic", side_effect=lambda: next(times)
            ):
                source = VideoInputStream({"device": 0})
            assert source.native_fps == pytest.approx(20.0, rel=0.01)
            assert cap.read.call_count >= 11

def _mock_open_capture(
    capture_cls,
    *,
    opened=True,
    width=1920,
    height=1080,
    fps=30.0,
    read_frames=None,
    read_interval: float = 0.0,
):
    cap = capture_cls.return_value
    cap.isOpened.return_value = opened

    def get_prop(prop):
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return width
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return height
        if prop == cv2.CAP_PROP_FPS:
            return fps
        return 0

    cap.get.side_effect = get_prop
    if read_frames is None:
        image = np.zeros((height, width, 3), dtype=np.uint8)
        read_frames = [(True, image)]

    frames_iter = iter(list(read_frames))

    def read():
        if read_interval > 0:
            time.sleep(read_interval)
        try:
            return next(frames_iter)
        except StopIteration:
            return False, None

    cap.read.side_effect = read
    return cap

