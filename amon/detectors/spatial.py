"""Spatial anomaly detector: geometric distortion of the background scene.

During calibration the detector builds a *baseline image* as the temporal
median of sampled calibration frames (removing transient content) and
detects stable Shi-Tomasi corner features on it. Tracking points are
placed only on the background. An exclusion mask removes:

- dilated bright HUD ink (pixels above ``bright_threshold``);
- filled HUD component boxes (so natural corners of overlays against the
  background cannot become points even when those corner pixels are dark);
- a screen-edge border (frame edges and corners).

In detection mode every feature point is tracked from the baseline image
into the current frame with pyramidal Lucas-Kanade optical flow.  A
forward-backward consistency check discards unreliable tracks. Points that
land on the live exclusion mask are ignored. The anomaly intensity
``spatial/distortion`` is the third-largest point displacement in pixels:
a genuine distortion moves a cluster of points, while the ranking makes
single-point outliers harmless.

The detection threshold is calibrated by measuring displacement jitter of
the calibration frames against the baseline.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import cv2
import numpy as np

from amon.detectors import Detector
from amon.model import Box, CalibrationResult, Frame
from amon.util.scale import REFERENCE_WIDTH_PX, rel_width, rel_width_float
from amon.util.stats import robust_threshold

DISTORTION = "spatial/distortion"

# Absolute defaults were authored at REFERENCE_WIDTH_PX; config stores
# fractions of the processed frame width.
_W = float(REFERENCE_WIDTH_PX)


class SpatialDetector(Detector):
    """Detects background distortions via feature tracking, ignoring HUDs."""

    name = "spatial"

    @classmethod
    def default_config(cls) -> dict:
        return {
            "segmentation": {
                "bright_threshold": 220,  # HUD brightness (matches HudDetector)
                "exclusion_dilate_rel": 21 / _W,  # was 21 px
                # Frame border where points must not be placed or counted.
                "edge_margin_rel": 24 / _W,  # was 24 px
                # Extra pad when filling HUD component boxes into the mask.
                "hud_box_pad_rel": 6 / _W,  # was 6 px
            },
            "features": {
                "max_corners": 150,
                "corner_quality": 0.03,
                "corner_min_distance_rel": 7 / _W,  # was 7 px
                "max_baseline_frames": 40,  # calibration frames kept for the median
            },
            "tracking": {
                "fb_max_error_rel": 1.5 / _W,  # was 1.5 px
                "outlier_rank": 3,  # use the k-th largest displacement
                "region_size_rel": 28 / _W,  # was 28 px
            },
            "thresholds": {
                "sigma_k": 8.0,
                "floor_rel": 2.5 / _W,  # was 2.5 px
            },
            # Per-anomaly threshold multipliers (float also accepted).
            "tolerance": {"distortion": 1.0},
        }

    def __init__(self, config: dict = None):
        super().__init__(config)
        self._grays: List[np.ndarray] = []
        self._bright: Optional[np.ndarray] = None
        self._baseline: Optional[np.ndarray] = None
        self._points: Optional[np.ndarray] = None
        self._last_moved: List[Box] = []
        self._frame_width = REFERENCE_WIDTH_PX

    def _set_frame_width(self, image: np.ndarray) -> None:
        self._frame_width = int(image.shape[1])

    def _length_px(self, key: str, *, minimum: int = 1) -> int:
        return rel_width(self.config[key], self._frame_width, minimum=minimum)

    def _length_pxf(self, key: str, *, minimum: float = 0.0) -> float:
        return rel_width_float(
            self.config[key], self._frame_width, minimum=minimum
        )

    def _tracking_exclusion_mask(self, bright: np.ndarray) -> np.ndarray:
        """Build the mask of pixels that must not host / count as track points.

        Combines the legacy dilated bright-HUD ink with filled HUD component
        boxes (natural overlay corners) and a screen-edge border.
        """
        height, width = bright.shape[:2]
        bright_u8 = bright.astype(np.uint8)

        # Dilate bright ink by the configured radius (anti-aliased fringe).
        dilate = max(3, self._length_px("exclusion_dilate_rel"))
        kernel = np.ones((dilate, dilate), np.uint8)
        excluded = cv2.dilate(bright_u8, kernel)

        # Fill each HUD blob's bounding box so dark corners of the overlay
        # against the scene cannot become Shi-Tomasi points.
        merge = max(3, dilate)
        merge_kernel = np.ones((merge, merge), np.uint8)
        blobs = cv2.dilate(bright_u8, merge_kernel)
        count, _labels, stats, _ = cv2.connectedComponentsWithStats(blobs)
        pad = self._length_px("hud_box_pad_rel")
        min_area = max(8, pad * pad)
        for i in range(1, count):
            x, y, box_w, box_h, area = stats[i]
            if int(area) < min_area:
                continue
            x0, y0 = max(0, int(x) - pad), max(0, int(y) - pad)
            x1 = min(width, int(x) + int(box_w) + pad)
            y1 = min(height, int(y) + int(box_h) + pad)
            excluded[y0:y1, x0:x1] = 1

        margin = self._length_px("edge_margin_rel")
        if margin > 0:
            excluded[:margin, :] = 1
            excluded[-margin:, :] = 1
            excluded[:, :margin] = 1
            excluded[:, -margin:] = 1
        return excluded

    # --- calibration ------------------------------------------------------
    def _calibrate(self, frame: Frame) -> None:
        gray = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)
        self._set_frame_width(gray)
        bright = gray > int(self.config["bright_threshold"])
        self._bright = bright if self._bright is None else (self._bright | bright)
        self._grays.append(gray)

    def _finish_calibration(self) -> CalibrationResult:
        if self._grays:
            self._set_frame_width(self._grays[0])
        # Subsample stored frames to bound the median computation.
        keep = int(self.config["max_baseline_frames"])
        stride = max(1, len(self._grays) // keep)
        samples = self._grays[::stride]
        self._baseline = np.median(np.stack(samples), axis=0).astype(np.uint8)

        excluded = self._tracking_exclusion_mask(self._bright)

        # Find the corner features in the baseline image
        # using Shi-Tomasi corner detection (which is the default)
        self._points = cv2.goodFeaturesToTrack(
            self._baseline,
            maxCorners=int(self.config["max_corners"]),
            qualityLevel=float(self.config["corner_quality"]),
            minDistance=self._length_px("corner_min_distance_rel"),
            mask=(1 - excluded) * 255,
        )

        jitter = [self._calculate_keypoint_displacement(g) for g in samples]
        self._calibrated = {
            DISTORTION: float(np.median(jitter)) if jitter else 0.0,
        }
        thresholds = {
            DISTORTION: robust_threshold(
                jitter,
                self.config["sigma_k"],
                self._length_pxf("floor_rel"),
            )
        }
        keypoints = [] if self._points is None else self._points.reshape(-1, 2).tolist()
        self._grays = []  # free calibration memory
        return CalibrationResult(
            thresholds=thresholds, annotations={"keypoints": keypoints}
        )

    # --- detection ----------------------------------------------------------
    def _detect(self, frame: Frame) -> Dict[str, float]:
        gray = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)
        self._set_frame_width(gray)
        displacement = self._calculate_keypoint_displacement(
            gray, record_regions=True
        )
        self._measurements = {DISTORTION: displacement}
        return {DISTORTION: displacement}

    def _calculate_keypoint_displacement(
        self, gray: np.ndarray, record_regions: bool = False
    ) -> float:
        """Rank-filtered maximum displacement of baseline features in ``gray``."""
        if self._points is None or len(self._points) == 0:
            return 0.0

        # Calculate the forward and backward optical flow of the tracked keypoints
        # between the baseline image and the current frame.
        fwd, st_f, _ = cv2.calcOpticalFlowPyrLK(
            self._baseline, gray, self._points, None
        )
        back, st_b, _ = cv2.calcOpticalFlowPyrLK(gray, self._baseline, fwd, None)

        # Calculate the forward-backward error.
        fb_error = np.linalg.norm((back - self._points).reshape(-1, 2), axis=1)
        valid = (
            (st_f.ravel() == 1)
            & (st_b.ravel() == 1)
            & (fb_error < self._length_pxf("fb_max_error_rel"))
        )
        if not valid.any():
            return 0.0

        # Calculate the displacement of the tracked keypoints.
        displacement = np.linalg.norm((fwd - self._points).reshape(-1, 2), axis=1)
        displacement[~valid] = 0.0

        # Ignore points on the live exclusion mask (bright HUD, HUD boxes,
        # screen edge) so overlay motion and border corners cannot score.
        if displacement.any():
            thr = int(self.config["bright_threshold"])
            excluded = self._tracking_exclusion_mask(gray > thr)
            height, width = excluded.shape[:2]

            def _on_excluded(pts: np.ndarray) -> np.ndarray:
                rounded = np.round(pts.reshape(-1, 2)).astype(int)
                flags = np.zeros(len(rounded), dtype=bool)
                for i, (x, y) in enumerate(rounded):
                    if 0 <= x < width and 0 <= y < height and excluded[y, x]:
                        flags[i] = True
                return flags

            displacement[_on_excluded(self._points) | _on_excluded(fwd)] = 0.0

        # Record the regions of the moved keypoints.
        if record_regions:
            threshold = self._thresholds.get(DISTORTION, np.inf)
            half = self._length_px("region_size_rel") // 2
            self._last_moved = [
                (int(x) - half, int(y) - half, 2 * half, 2 * half)
                for (x, y), d in zip(self._points.reshape(-1, 2), displacement)
                if d >= threshold
            ]

        # Calculate the rank-filtered maximum displacement to avoid large outliers
        # by using the k-th largest displacement. Alternatives like the mean or median
        # would be more sensitive to small changes in the background.
        rank = min(int(self.config["outlier_rank"]), int(valid.sum())) - 1
        return float(np.sort(displacement)[::-1][max(rank, 0)])

    # --- event enrichment ------------------------------------------------------
    def metadata(self, anomaly_id: str) -> dict:
        count = 0 if self._points is None else len(self._points)
        return {"tracked_points": int(count), "moved_points": len(self._last_moved)}

    def regions(self, anomaly_id: str) -> List[Box]:
        return list(self._last_moved)
