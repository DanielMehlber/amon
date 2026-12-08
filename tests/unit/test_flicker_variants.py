"""Flicker must catch every brightness-oscillation style and suppress all else."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from amon.detectors.hud import HudDetector
from amon.detectors.spatial import SpatialDetector
from amon.detectors.temporal import FLICKER, TemporalDetector
from amon.model import Frame
from amon.runtime.aggregate import EventAggregator, Reading
from amon.synthetic import (
    FLICKER_ANOMALY_HZ,
    FLICKER_CARRY_SIDE_EFFECTS,
    FLICKER_HUD_BRIGHT_THRESHOLD,
    FLICKER_SCHEDULE_KEYS,
    FLICKER_SLIGHT_AMP,
    FPS,
    SCHEDULE,
    SyntheticVideo,
)
from tests.helpers import calibrate, make_frames


def _suppressing_aggregator() -> EventAggregator:
    return EventAggregator(
        {
            "cooldown_seconds": 1.0,
            "min_duration_seconds": 0.5,
            "suppression_linger_seconds": 2.5,
            "suppresses": {
                "temporal/flicker": ["*"],
                "temporal/noise": ["temporal/contrast"],
                "temporal/contrast": ["hud/*"],
                "hud/#/size": ["hud/#/text"],
            },
        }
    )


@pytest.fixture(scope="module")
def clean_scene():
    return SyntheticVideo(anomalies=False)


@pytest.fixture(scope="module")
def scheduled_scene():
    return SyntheticVideo(anomalies=True)


class TestFlickerVariantsDetect:
    @pytest.mark.parametrize(
        "key",
        [
            "flicker_slight",
            "flicker",
            "flicker_blackout",
            "flicker_background",
        ],
    )
    def test_scheduled_flicker_variant_fires(self, scheduled_scene, key):
        """Each synthetic flicker style must raise temporal/flicker above threshold."""
        start, end = next((s, e) for k, s, e in SCHEDULE if k == key)
        detector = TemporalDetector()
        calibrate(detector, scheduled_scene)
        thr = detector.thresholds()[FLICKER]
        peaks = []
        for frame in make_frames(scheduled_scene, start, end):
            peaks.append(detector.process(frame)[FLICKER])
        assert peaks and max(peaks) > thr, f"{key}: peak {max(peaks) if peaks else None} <= {thr}"

    def test_schedule_lists_all_flicker_styles(self):
        """Synthetic schedule must include every required flicker style."""
        keys = {key for key, _, _ in SCHEDULE}
        required = {
            "flicker_slight",
            "flicker",
            "flicker_blackout",
            "flicker_background",
        }
        assert required <= keys
        assert required <= FLICKER_SCHEDULE_KEYS


class TestFlickerSuppressesEverything:
    def test_flicker_blocks_all_other_anomaly_events(self, clean_scene):
        """While flickering, HUD / spatial / noise / contrast must not open events."""
        temporal = TemporalDetector()
        hud = HudDetector()
        spatial = SpatialDetector()
        calibrate(temporal, clean_scene)
        calibrate(hud, clean_scene)
        calibrate(spatial, clean_scene)
        cam = next(el for el in hud._elements.values() if el.text == "CAM01")
        agg = _suppressing_aggregator()

        opened = []
        for i in range(int(10 * FPS), int(16 * FPS)):
            t = i / FPS
            image = clean_scene.frame(t, index=i).copy()
            if 12.0 <= t < 15.0:
                # Black cutout flicker + erase CAM01 — only flicker may open.
                cut = SyntheticVideo._square(t, FLICKER_ANOMALY_HZ)
                image = SyntheticVideo._black_cutout(image, cut)
                x, y, w, h = cam.box
                image[y : y + h, x : x + w] = clean_scene.background[
                    y : y + h, x : x + w
                ]
            frame = Frame(index=i, timestamp=t, image=image)
            readings = {}
            for detector in (temporal, hud, spatial):
                intensities = detector.process(frame)
                thresholds = detector.thresholds()
                for aid, value in intensities.items():
                    if aid in thresholds:
                        readings[aid] = Reading(
                            value, thresholds[aid], detector.name
                        )
            o, _, _ = agg.update(t, readings)
            opened.extend((t, aid) for aid in o)

        flicker_opens = [t for t, aid in opened if aid == FLICKER]
        other_opens = [
            aid for t, aid in opened if aid != FLICKER and 12.0 <= t < 15.0
        ]
        assert flicker_opens, "temporal/flicker did not open"
        assert other_opens == [], f"flicker failed to suppress: {other_opens}"


class TestFlickerStyleProperties:
    def test_slight_keeps_hud_readable(self, clean_scene):
        """Slight flicker must keep bright HUD pixels present (not blacked out)."""
        t = 12.1
        image = clean_scene.frame(t, index=int(t * FPS)).astype(np.float32)
        delta = (
            FLICKER_SLIGHT_AMP
            if SyntheticVideo._square(t, FLICKER_ANOMALY_HZ)
            else -FLICKER_SLIGHT_AMP
        )
        flickered = np.clip(image + delta, 0, 255).astype(np.uint8)
        gray = cv2.cvtColor(flickered, cv2.COLOR_BGR2GRAY)
        assert (gray > FLICKER_HUD_BRIGHT_THRESHOLD).any()

    def test_blackout_cuts_to_black_not_white(self, scheduled_scene):
        """Blackout flicker interrupts with black; other frames keep the picture."""
        start, end = next((s, e) for k, s, e in SCHEDULE if k == "flicker_blackout")
        saw_black = False
        saw_picture = False
        for frame in make_frames(scheduled_scene, start, end):
            if int(frame.image.max()) == 0:
                saw_black = True
                continue
            # Visible half must not be an opaque white wash.
            assert int(frame.image.min()) < 250
            assert len(np.unique(frame.image)) > 2
            saw_picture = True
        assert saw_black and saw_picture

    def test_background_flicker_leaves_hud_pixels(self, scheduled_scene):
        """Background-only flicker must not darken HUD ink to the floor."""
        start, end = next(
            (s, e) for k, s, e in SCHEDULE if k == "flicker_background"
        )
        for frame in make_frames(scheduled_scene, start, min(start + 0.5, end)):
            gray = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)
            assert (gray > FLICKER_HUD_BRIGHT_THRESHOLD).sum() > 100


class TestChangesDuringFlickerSurfaceAfter:
    """Lasting changes made while flicker suppresses others must open afterward.

    Detectors keep measuring against calibration baselines every frame; suppress
    only blocks aggregator opens. After flicker (and linger) ends, the still-
    high readings open events — no reset to the last unsuppressed frame.
    """

    def test_text_changed_during_flicker_opens_after(self, clean_scene):
        temporal = TemporalDetector()
        hud = HudDetector()
        calibrate(temporal, clean_scene)
        calibrate(hud, clean_scene)
        cam = next(el for el in hud._elements.values() if el.text == "CAM01")
        text_aid = f"hud/{cam.element_id}/text"
        agg = _suppressing_aggregator()
        linger = 2.5
        flicker_end = 15.0
        opened = []

        for i in range(int(10 * FPS), int(22 * FPS)):
            t = i / FPS
            image = clean_scene.frame(t, index=i).copy()
            if 12.0 <= t < flicker_end:
                cut = SyntheticVideo._square(t, FLICKER_ANOMALY_HZ)
                image = SyntheticVideo._black_cutout(image, cut)
            if t >= 13.0:
                x, y, w, h = cam.box
                pad = 8
                image[
                    max(0, y - pad) : y + h + pad, max(0, x - pad) : x + w + pad
                ] = clean_scene.background[
                    max(0, y - pad) : y + h + pad, max(0, x - pad) : x + w + pad
                ]
                SyntheticVideo._draw_text(image, "ERR42", (14, 28), 1.0)
            frame = Frame(index=i, timestamp=t, image=image)
            readings = {}
            for detector in (temporal, hud):
                intensities = detector.process(frame)
                thresholds = detector.thresholds()
                for aid, value in intensities.items():
                    if aid in thresholds:
                        readings[aid] = Reading(
                            value, thresholds[aid], detector.name
                        )
            o, _, _ = agg.update(t, readings)
            opened.extend((t, aid) for aid in o)

        assert any(aid == FLICKER for _, aid in opened)
        during = [t for t, aid in opened if aid == text_aid and t < flicker_end]
        assert during == [], f"text opened during flicker: {during}"
        after = [t for t, aid in opened if aid == text_aid and t >= flicker_end]
        assert after, "text change that began during flicker did not open after"
        assert after[0] >= flicker_end + linger - 1.0

    def test_scheduled_carry_text_and_spatial(self, scheduled_scene):
        """Synthetic carry windows: flicker first, then the lasting change alarms."""
        temporal = TemporalDetector()
        hud = HudDetector()
        spatial = SpatialDetector()
        calibrate(temporal, scheduled_scene)
        calibrate(hud, scheduled_scene)
        calibrate(spatial, scheduled_scene)
        agg = _suppressing_aggregator()
        opened = []
        for frame in make_frames(scheduled_scene, 74.0, 94.0):
            readings = {}
            for detector in (temporal, hud, spatial):
                intensities = detector.process(frame)
                thresholds = detector.thresholds()
                for aid, value in intensities.items():
                    if aid in thresholds:
                        readings[aid] = Reading(
                            value, thresholds[aid], detector.name
                        )
            o, _, _ = agg.update(frame.timestamp, readings)
            opened.extend((frame.timestamp, aid) for aid in o)

        assert any(
            aid == FLICKER and 75.5 <= t < 76.5 for t, aid in opened
        ), "flicker_carry_spatial did not raise flicker"

        spatial_during = [
            t
            for t, aid in opened
            if aid == "spatial/distortion" and 75.5 <= t < 76.5
        ]
        assert spatial_during == []
        spatial_after = [
            t
            for t, aid in opened
            if aid == "spatial/distortion" and 76.5 <= t < 82.0
        ]
        assert spatial_after, "warp begun during flicker did not open after"

        text_during = [
            t
            for t, aid in opened
            if aid.endswith("/text") and 85.5 <= t < 87.5
        ]
        assert text_during == []
        text_after = [
            t
            for t, aid in opened
            if aid.endswith("/text") and 87.5 <= t < 92.5
        ]
        assert text_after, "text rewrite begun during flicker did not open after"
        assert FLICKER_CARRY_SIDE_EFFECTS  # documented for e2e
