"""Shared helpers for detector and pipeline tests."""

from __future__ import annotations

from amon.detectors import Detector
from amon.model import Frame
from amon.synthetic import FPS, SyntheticVideo


def make_frames(scene: SyntheticVideo, t0: float, t1: float):
    """Yield synthetic frames for the time range [t0, t1)."""
    for i in range(int(round(t0 * FPS)), int(round(t1 * FPS))):
        t = i / FPS
        yield Frame(index=i, timestamp=t, image=scene.frame(t, index=i))


def calibrate(detector, scene: SyntheticVideo, duration: float = 10.0):
    """Run a detector through the calibration phase on clean footage."""
    for frame in make_frames(scene, 0.0, duration):
        detector.process(frame)
    return detector.finish_calibration()


class FailingDetector(Detector):
    """Always raises — referenced by dotted path to test error isolation."""

    name = "failing"

    def _calibrate(self, frame):
        raise RuntimeError("calibration frame rejected")

    def _finish_calibration(self):
        raise RuntimeError("no thresholds available")

    def _detect(self, frame):
        raise RuntimeError("no intensities available")


def peak_intensities(detector, scene, t0, t1, warmup=0.3):
    """Max intensity per anomaly over a time range (detection mode).

    A short warmup precedes the measured range so that stateful metrics
    (previous frame, sliding windows) settle. The first frame only seeds
    previous-frame state — after a timestamp jump it would otherwise look
    like a huge noise/flicker spike.
    """
    frames = list(make_frames(scene, t0 - warmup, t1))
    if not frames:
        return {}
    detector.process(frames[0])
    peaks = {}
    for frame in frames[1:]:
        intensities = detector.process(frame)
        if frame.timestamp < t0:
            continue
        for aid, value in intensities.items():
            peaks[aid] = max(peaks.get(aid, 0.0), value)
    return peaks
