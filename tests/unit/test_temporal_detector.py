"""Unit tests for the temporal detector."""

import pytest

from amon.detectors.temporal import CONTRAST, FLICKER, NOISE, TemporalDetector
from tests.helpers import calibrate, peak_intensities

@pytest.fixture(scope="module")
def temporal_detector(scene):
    detector = TemporalDetector()
    calibrate(detector, scene)
    return detector

class TestTemporalDetector:
    def test_calibration_produces_thresholds(self, temporal_detector):
        """Asserts that calibration sets positive thresholds for noise, flicker, and contrast and enters detection mode."""
        thresholds = temporal_detector.thresholds()
        assert set(thresholds) == {NOISE, FLICKER, CONTRAST}
        assert all(v > 0 for v in thresholds.values())
        assert temporal_detector.mode == "detection"

    def test_clean_footage_stays_below_thresholds(self, temporal_detector, scene):
        """Asserts that peak intensities on clean footage stay below all temporal thresholds."""
        peaks = peak_intensities(temporal_detector, scene, 12.0, 15.0)
        thresholds = temporal_detector.thresholds()
        for aid in thresholds:
            assert peaks[aid] < thresholds[aid], aid

    def test_noise_window_fires_noise(self, temporal_detector, scene):
        """Asserts that the scheduled noise window exceeds the noise threshold without tripping flicker."""
        peaks = peak_intensities(temporal_detector, scene, 16.5, 18.5)
        assert peaks[NOISE] > temporal_detector.thresholds()[NOISE]
        assert peaks[FLICKER] < temporal_detector.thresholds()[FLICKER]

    def test_flicker_window_fires_flicker(self, temporal_detector, scene):
        """Asserts that the scheduled flicker window exceeds the flicker threshold."""
        peaks = peak_intensities(temporal_detector, scene, 23.5, 25.5)
        assert peaks[FLICKER] > temporal_detector.thresholds()[FLICKER]

    def test_contrast_window_fires_contrast(self, temporal_detector, scene):
        """Asserts that the scheduled contrast window exceeds the contrast threshold without tripping noise."""
        peaks = peak_intensities(temporal_detector, scene, 30.5, 32.5)
        assert peaks[CONTRAST] > temporal_detector.thresholds()[CONTRAST]
        assert peaks[NOISE] < temporal_detector.thresholds()[NOISE]
