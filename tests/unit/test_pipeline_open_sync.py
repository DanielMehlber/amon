"""Ongoing open refreshes must follow wall clock, not video time.

Non-realtime file playback advances video timestamps much faster than the
GIF/DB worker can drain jobs. Syncing opens on video time flooded the
bounded queue and dropped open jobs near the end of the synthetic clip.
"""

from __future__ import annotations

import numpy as np

from amon.config import merge_defaults
from amon.detectors import Detector
from amon.model import CalibrationResult, Frame
from amon.runtime.pipeline import OPEN_SYNC_INTERVAL_SECONDS, Pipeline


class _StickyDetector(Detector):
    name = "stub"

    def _calibrate(self, frame: Frame) -> None:
        return None

    def _finish_calibration(self) -> CalibrationResult:
        return CalibrationResult(thresholds={"stub/noise": 0.5})

    def _detect(self, frame: Frame) -> dict:
        return {"stub/noise": 1.0}


class _CountingWorker:
    def __init__(self):
        self.open_count = 0

    def start(self) -> None:
        return None

    def is_alive(self) -> bool:
        return True

    def submit_open(self, event) -> None:
        self.open_count += 1

    def submit_discard(self, anomaly_id: str) -> None:
        return None

    def submit_event(self, event, frames, fps, region_timeline=None) -> None:
        return None

    def submit_calibration(self, thresholds, annotations, frames, fps) -> None:
        return None

    def close(self) -> None:
        return None


class _ScriptedSource:
    """Yields frames; ``on_frame`` can advance a fake wall clock between them."""

    def __init__(self, timestamps, on_frame=None):
        self.fps = 10.0
        self._timestamps = list(timestamps)
        self._on_frame = on_frame

    def frames(self):
        image = np.zeros((8, 8, 3), dtype=np.uint8)
        for index, timestamp in enumerate(self._timestamps):
            if self._on_frame is not None:
                self._on_frame(index, timestamp)
            yield Frame(index=index, timestamp=timestamp, image=image)

    def close(self) -> None:
        return None


def _config(tmp_path):
    return merge_defaults(
        {
            "data_dir": str(tmp_path),
            "calibration": {"duration_seconds": 0.0},
            "aggregation": {
                "cooldown_seconds": 30.0,
                "min_duration_seconds": 0.0,
                "suppresses": {},
            },
            "logging": {"dir": str(tmp_path / "logs"), "console": False},
        }
    )


def test_open_sync_ignores_fast_video_time(tmp_path, monkeypatch):
    """Many video-seconds without wall time must not spam open refreshes."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(
        "amon.runtime.pipeline.time.monotonic", lambda: clock["t"]
    )

    # Calibrate at 0.0, open at 0.1, then race five video-seconds with wall frozen.
    timestamps = [0.0, 0.1] + [0.1 + i * 0.5 for i in range(1, 12)]
    worker = _CountingWorker()
    Pipeline(
        _config(tmp_path),
        source=_ScriptedSource(timestamps),
        detectors=[_StickyDetector()],
        worker=worker,
    ).run()

    assert worker.open_count == 1


def test_open_sync_fires_after_wall_interval(tmp_path, monkeypatch):
    """After OPEN_SYNC_INTERVAL wall seconds, an open refresh is published."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(
        "amon.runtime.pipeline.time.monotonic", lambda: clock["t"]
    )

    def advance_wall(index, timestamp):
        # After the anomaly is open (frame index 1 at t=0.1), jump wall clock
        # past the sync interval before the next monitoring frame.
        if index == 2:
            clock["t"] += OPEN_SYNC_INTERVAL_SECONDS + 0.01

    timestamps = [0.0, 0.1, 0.2, 0.3]
    worker = _CountingWorker()
    Pipeline(
        _config(tmp_path),
        source=_ScriptedSource(timestamps, on_frame=advance_wall),
        detectors=[_StickyDetector()],
        worker=worker,
    ).run()

    # Initial open on frame 1, plus one wall-clock refresh on a later frame.
    assert worker.open_count == 2
