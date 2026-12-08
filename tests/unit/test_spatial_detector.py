"""Unit tests for the spatial detector."""

import cv2
import numpy as np
import pytest

from amon.detectors.spatial import SpatialDetector
from amon.model import Frame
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

    def test_tracking_points_avoid_screen_edges_and_hud_boxes(self, spatial_detector, scene):
        """Points must sit only on background — not on the frame border or HUD boxes."""
        points = spatial_detector._points.reshape(-1, 2)
        assert len(points) >= 20
        gray = cv2.cvtColor(scene.frame(5.0, index=100), cv2.COLOR_BGR2GRAY)
        spatial_detector._set_frame_width(gray)
        bright = gray > int(spatial_detector.config["bright_threshold"])
        excluded = spatial_detector._tracking_exclusion_mask(bright)
        margin = spatial_detector._length_px("edge_margin_rel")
        height, width = gray.shape[:2]

        for x, y in points:
            xi, yi = int(round(x)), int(round(y))
            assert margin <= xi < width - margin
            assert margin <= yi < height - margin
            assert excluded[yi, xi] == 0, f"point ({xi},{yi}) sits on exclusion mask"

    def test_exclusion_mask_covers_edges_and_nonbright_hud_corners(self, scene):
        """Mask includes screen edges plus HUD box corners that are not bright pixels."""
        detector = SpatialDetector()
        calibrate(detector, scene)
        gray = cv2.cvtColor(scene.frame(5.0, index=100), cv2.COLOR_BGR2GRAY)
        detector._set_frame_width(gray)
        bright = gray > int(detector.config["bright_threshold"])
        excluded = detector._tracking_exclusion_mask(bright)
        margin = detector._length_px("edge_margin_rel")
        height, width = gray.shape[:2]

        assert excluded[0, 0] == 1
        assert excluded[height - 1, width - 1] == 1
        assert excluded[margin // 2, width // 2] == 1
        assert excluded[height // 2, margin // 2] == 1

        # A dark pixel just outside bright ink but inside a HUD component box
        # must still be excluded (natural corner against the background).
        dilate = max(3, detector._length_px("exclusion_dilate_rel"))
        bright_only = cv2.dilate(
            bright.astype(np.uint8), np.ones((dilate, dilate), np.uint8)
        )
        box_only = (excluded > 0) & (bright_only == 0)
        # Strip the edge border so we inspect HUD-box extras only.
        box_only[:margin, :] = False
        box_only[-margin:, :] = False
        box_only[:, :margin] = False
        box_only[:, -margin:] = False
        assert box_only.any(), "expected filled HUD boxes beyond dilated bright ink"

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
        from amon.synthetic import SCHEDULE

        start, end = next((s, e) for k, s, e in SCHEDULE if k == "hud_text")
        threshold = spatial_detector.thresholds()["spatial/distortion"]
        peaks = peak_intensities(spatial_detector, scene, start, end)
        assert peaks["spatial/distortion"] < threshold
