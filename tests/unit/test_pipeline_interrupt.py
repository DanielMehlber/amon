"""Interrupt handling: open anomalies are closed before the process exits."""

import numpy as np
import pytest

from amon.config import merge_defaults
from amon.runtime.db import EVENT_STATUS_COMPLETED, Database
from amon.detectors import Detector
from amon.model import CalibrationResult, Frame
from amon.runtime.pipeline import Pipeline


class _StickyDetector(Detector):
    """Reports one anomaly above threshold on every monitoring frame."""

    name = "stub"

    def _calibrate(self, frame: Frame) -> None:
        return None

    def _finish_calibration(self) -> CalibrationResult:
        return CalibrationResult(thresholds={"stub/noise": 0.5})

    def _detect(self, frame: Frame) -> dict:
        return {"stub/noise": 1.0}


class _InterruptSource:
    def __init__(self):
        self.fps = 10.0
        self.closed = False

    def frames(self):
        image = np.zeros((8, 8, 3), dtype=np.uint8)
        for index, timestamp in enumerate((0.0, 0.6, 1.2)):
            yield Frame(index=index, timestamp=timestamp, image=image)
        raise KeyboardInterrupt

    def close(self) -> None:
        self.closed = True


class _RecordingWorker:
    def __init__(self):
        self.events = []
        self.closed = False

    def start(self) -> None:
        return None

    def is_alive(self) -> bool:
        return True

    def submit_open(self, event) -> None:
        return None

    def submit_discard(self, anomaly_id: str) -> None:
        return None

    def submit_event(self, event, frames, fps, region_timeline=None) -> None:
        self.events.append(event)

    def submit_calibration(self, thresholds, annotations, frames, fps) -> None:
        return None

    def close(self) -> None:
        self.closed = True


def test_keyboard_interrupt_closes_open_anomalies(tmp_path):
    """Ctrl-C must flush still-open anomalies before the session is finished."""
    config = merge_defaults(
        {
            "data_dir": str(tmp_path),
            "calibration": {"duration_seconds": 0.0},
            "aggregation": {
                "cooldown_seconds": 5.0,
                "min_duration_seconds": 0.5,
                "suppresses": {},
            },
            "logging": {"dir": str(tmp_path / "logs"), "console": False},
        }
    )
    source = _InterruptSource()
    worker = _RecordingWorker()
    pipeline = Pipeline(
        config,
        source=source,
        detectors=[_StickyDetector()],
        worker=worker,
    )

    with pytest.raises(KeyboardInterrupt):
        pipeline.run()

    assert worker.closed
    assert source.closed
    assert len(worker.events) == 1
    event = worker.events[0]
    assert event.anomaly_id == "stub/noise"
    assert event.end == pytest.approx(1.2)
    assert event.duration >= 0.5

    db = Database(tmp_path / "amon.sqlite")
    session = db.get_session(pipeline.session_id)
    assert session["status"] == "completed"
    rows = db.list_events(pipeline.session_id)
    assert rows == [] or all(
        row["status"] == EVENT_STATUS_COMPLETED for row in rows
    )
    db.close()
