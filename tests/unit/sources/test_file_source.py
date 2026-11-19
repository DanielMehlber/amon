"""Unit tests for VideoFileSource."""

import time
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from amon.sources import SourceError
from amon.sources.file import VideoFileSource
from amon.synthetic import FPS


class TestVideoFileSource:
    def test_unopenable_file_raises(self, tmp_path):
        """Asserts an unreadable path raises SourceError about failing to open."""
        with pytest.raises(SourceError, match="cannot open"):
            VideoFileSource({"path": str(tmp_path / "nope.avi")})

    def test_reads_frames_sequentially(self, synthetic_video):
        """Asserts frames arrive in order with expected fps, timestamps, and image shape."""
        with VideoFileSource({"path": synthetic_video}) as source:
            assert source.fps == pytest.approx(FPS)
            frames = []
            for frame in source.frames():
                frames.append(frame)
                if frame.index >= 9:
                    break
            assert [f.index for f in frames] == list(range(10))
            assert frames[1].timestamp == pytest.approx(1 / FPS)
            assert frames[0].image.ndim == 3

    def test_processing_fps_skips_frames(self, synthetic_video):
        """Asserts processing_fps halves output rate and spaces timestamps accordingly."""
        cap = FPS / 2.0
        with VideoFileSource(
            {"path": synthetic_video, "processing_fps": cap}
        ) as source:
            assert source.file_fps == pytest.approx(FPS)
            assert source.fps == pytest.approx(cap)
            interval = 1.0 / source.fps
            frames = []
            for frame in source.frames():
                frames.append(frame)
                if frame.timestamp >= 1.0:
                    break
            # About one second of video at half rate → ~cap frames, not FPS.
            assert len(frames) == pytest.approx(source.fps, abs=1)
            gaps = [
                frames[i + 1].timestamp - frames[i].timestamp
                for i in range(len(frames) - 1)
            ]
            assert gaps
            assert min(gaps) >= interval - 1e-9
            assert max(gaps) <= interval + 1.0 / source.file_fps + 1e-9

    def test_realtime_catchup_warns_when_pipeline_lags(self, synthetic_video):
        """Realtime mode skips ahead when wall time is behind file time."""
        image = np.zeros((24, 32, 3), dtype=np.uint8)
        reads = [(True, image)] * 80 + [(False, None)]
        clock = {"t": 0.0}

        def fake_monotonic():
            return clock["t"]

        with patch("cv2.VideoCapture") as capture_cls:
            _mock_open_capture(
                capture_cls, width=32, height=24, fps=20.0, read_frames=reads
            )
            with patch("amon.sources.file.time.monotonic", side_effect=fake_monotonic):
                with patch(
                    "amon.sources.frame_buffer.time.monotonic", side_effect=fake_monotonic
                ):
                    with patch("amon.sources.file.time.sleep"):
                        with patch("amon.sources.frame_buffer.log.warning") as warn:
                            source = VideoFileSource(
                                {
                                    "path": "ignored.avi",
                                    "realtime": True,
                                    "fps": 20.0,
                                    "warn_on_dropped_frames": True,
                                }
                            )
                            frames = []
                            for frame in source.frames():
                                frames.append(frame)
                                if len(frames) == 1:
                                    # Suddenly fall ~2s behind so the next reads skip ahead.
                                    clock["t"] = 2.0
                                else:
                                    clock["t"] += 0.2  # stay slower than 20 fps
                                if len(frames) >= 6:
                                    break
                            source.close()
                            assert frames
                            assert any(f.timestamp >= 2.0 - 1e-6 for f in frames[1:])
                            assert warn.called
                            message = warn.call_args[0][0] % warn.call_args[0][1:]
                            assert "too slow" in message

    def test_realtime_catchup_silent_when_warn_disabled(self, synthetic_video):
        """Asserts realtime catch-up still skips ahead but emits no overload warning when disabled."""
        image = np.zeros((24, 32, 3), dtype=np.uint8)
        reads = [(True, image)] * 80 + [(False, None)]
        clock = {"t": 0.0}

        def fake_monotonic():
            return clock["t"]

        with patch("cv2.VideoCapture") as capture_cls:
            _mock_open_capture(
                capture_cls, width=32, height=24, fps=20.0, read_frames=reads
            )
            with patch("amon.sources.file.time.monotonic", side_effect=fake_monotonic):
                with patch(
                    "amon.sources.frame_buffer.time.monotonic", side_effect=fake_monotonic
                ):
                    with patch("amon.sources.file.time.sleep"):
                        with patch("amon.sources.frame_buffer.log.warning") as warn:
                            source = VideoFileSource(
                                {
                                    "path": "ignored.avi",
                                    "realtime": True,
                                    "fps": 20.0,
                                    "warn_on_dropped_frames": False,
                                }
                            )
                            frames = []
                            for frame in source.frames():
                                frames.append(frame)
                                if len(frames) == 1:
                                    clock["t"] = 2.0
                                else:
                                    clock["t"] += 0.2
                                if len(frames) >= 6:
                                    break
                            source.close()
                            assert frames
                            assert not warn.called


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

