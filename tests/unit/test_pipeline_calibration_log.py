"""The console says calibration is starting before the quiet wait."""

import numpy as np

from amon.config import merge_defaults
from amon.detectors import Detector
from amon.model import CalibrationResult, Frame
from amon.runtime.pipeline import Pipeline


class _QuietDetector(Detector):
    name = "stub"

    def _calibrate(self, frame: Frame) -> None:
        return None

    def _finish_calibration(self) -> CalibrationResult:
        return CalibrationResult(thresholds={})

    def _detect(self, frame: Frame) -> dict:
        return {}


class _ShortSource:
    def __init__(self):
        self.fps = 10.0

    def frames(self):
        image = np.zeros((8, 8, 3), dtype=np.uint8)
        for index, timestamp in enumerate((0.0, 0.6)):
            yield Frame(index=index, timestamp=timestamp, image=image)

    def close(self) -> None:
        return None


class _RecordingWorker:
    def start(self) -> None:
        return None

    def is_alive(self) -> bool:
        return True

    def submit_open(self, event) -> None:
        return None

    def submit_discard(self, anomaly_id: str) -> None:
        return None

    def submit_event(self, event, frames, fps, region_timeline=None) -> None:
        return None

    def submit_calibration(self, thresholds, annotations, frames, fps) -> None:
        return None

    def close(self) -> None:
        return None


def test_calibration_start_is_logged_before_it_finishes(tmp_path):
    """The start line names the wait, and it is written before completion."""
    config = merge_defaults(
        {
            "data_dir": str(tmp_path),
            "calibration": {"duration_seconds": 0.5},
            "aggregation": {"suppresses": {}},
            "logging": {"dir": str(tmp_path / "logs"), "console": False},
        }
    )
    pipeline = Pipeline(
        config,
        source=_ShortSource(),
        detectors=[_QuietDetector()],
        worker=_RecordingWorker(),
    )
    pipeline.run()

    log_text = (tmp_path / "logs" / f"{pipeline.session_id}.log").read_text()
    start = log_text.index("starting calibration for 0.5 seconds")
    done = log_text.index("calibration complete")
    assert start < done
