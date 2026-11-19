"""Unit tests for the spatial detector."""

import pytest

from amon.detectors.spatial import SpatialDetector
from tests.helpers import calibrate, peak_intensities

@pytest.fixture(scope="module")
def spatial_detector(scene):
    detector = SpatialDetector()
    calibrate(detector, scene)
    return detector

class TestSpatialDetector:
    def test_calibration_finds_keypoints_outside_hud(self, spatial_detector):
        """Asserts that calibration finds many keypoints and nearly all sit below the HUD strip."""
        points = spatial_detector._points.reshape(-1, 2)
        assert len(points) >= 20
        # Most corners should sit on the landscape, not on HUD overlays.
        assert (points[:, 1] > 26).mean() > 0.95

    def test_clean_footage_stays_below_threshold(self, spatial_detector, scene):
        """Asserts that spatial distortion stays below threshold on clean footage."""
        threshold = spatial_detector.thresholds()["spatial/distortion"]
        peaks = peak_intensities(spatial_detector, scene, 12.0, 15.0)
        assert peaks["spatial/distortion"] < threshold

    def test_distortion_detected_and_localised(self, spatial_detector, scene):
        """Asserts that the warp window exceeds threshold and localises at least one region on the hillside."""
        threshold = spatial_detector.thresholds()["spatial/distortion"]
        peaks = peak_intensities(spatial_detector, scene, 72.5, 74.5)
        assert peaks["spatial/distortion"] > threshold

        regions = spatial_detector.regions("spatial/distortion")
        assert regions
        # Affine warp moves terrain features; at least one highlight should sit
        # on the hillside rather than in the top/bottom HUD strips.
        assert any(40 < ry + rh / 2 < 195 for _, ry, _, rh in regions)

    def test_hud_changes_are_ignored(self, spatial_detector, scene):
        """Asserts that a HUD text-change window does not trip spatial distortion."""
        threshold = spatial_detector.thresholds()["spatial/distortion"]
        peaks = peak_intensities(spatial_detector, scene, 37.5, 39.5)  # HUD text change window
        assert peaks["spatial/distortion"] < threshold
