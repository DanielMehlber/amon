"""Unit tests for the HUD detector."""

import pytest

from amon.detectors.hud import HudDetector
from tests.helpers import calibrate, make_frames, peak_intensities

@pytest.fixture(scope="module")
def hud_detector(scene):
    detector = HudDetector()
    calibrate(detector, scene)
    return detector

class TestHudDetector:
    def test_calibration_finds_expected_elements(self, hud_detector):
        """Asserts that calibration discovers the seven expected HUD elements with correct texts and blink rates."""
        elements = hud_detector._elements
        assert len(elements) == 7
        texts = {e.text for e in elements.values()}
        assert "CAM01" in texts
        assert "REC" in texts
        assert "STAT01" in texts
        assert {"S", "A", "X"} <= texts
        assert not any(t.startswith("symbol-") for t in texts)
        blink_rates = sorted(e.toggle_rate for e in elements.values())
        assert blink_rates[0] == pytest.approx(0.0, abs=0.3)  # static labels
        assert blink_rates[-1] == pytest.approx(4.0, abs=0.8)  # 2 Hz REC blinker

    def test_anomaly_ids_cover_all_aspects(self, hud_detector):
        """Asserts that every calibrated element has text/size/blink/missing thresholds and no static /new IDs."""
        thresholds = hud_detector.thresholds()
        # Calibrated elements expose text/size/blink/missing; new overlays are
        # registered dynamically when they appear (no static hud/new threshold).
        for element_id in hud_detector._elements:
            for aspect in ("text", "size", "blink", "missing"):
                assert f"hud/{element_id}/{aspect}" in thresholds
            assert f"hud/{element_id}/position" not in thresholds
        assert not any(aid.endswith("/new") for aid in thresholds)

    def test_clean_footage_stays_below_thresholds(self, scene):
        """Asserts that peak HUD intensities on clean footage stay below their thresholds."""
        detector = HudDetector()
        calibrate(detector, scene)
        peaks = peak_intensities(detector, scene, 10.0, 15.0)
        thresholds = detector.thresholds()
        for aid, peak in peaks.items():
            assert peak < thresholds[aid], aid

    def _fresh(self, scene, warmup_start):
        """Detector with blink windows warmed up on clean footage."""
        detector = HudDetector()
        calibrate(detector, scene)
        peak_intensities(detector, scene, warmup_start, warmup_start + 2.5)
        return detector

    def _label_id(self, detector):
        return next(
            e.element_id for e in detector._elements.values() if e.text == "CAM01"
        )

    def _blinker_id(self, detector):
        return next(
            e.element_id for e in detector._elements.values() if e.text == "REC"
        )

    def test_text_change_detected(self, scene):
        """Asserts that a scheduled HUD text change exceeds the text threshold."""
        from amon.synthetic import SCHEDULE

        start, end = next((s, e) for k, s, e in SCHEDULE if k == "hud_text")
        detector = self._fresh(scene, start - 5.0)
        label = self._label_id(detector)
        peaks = peak_intensities(detector, scene, start, end)
        assert peaks[f"hud/{label}/text"] > detector.thresholds()[f"hud/{label}/text"]

    def test_small_move_is_same_element(self, scene):
        """A CAM01 move of about 3 px stays inside the search margin and raises no text, size, blink, missing, or /new channel."""
        detector = self._fresh(scene, 10.0)
        label = self._label_id(detector)
        original = scene._hud_org

        def shifted(spec, active):
            org = original(spec, active)
            if spec.key == "cam":
                return org[0] + 3, org[1]
            return org

        scene._hud_org = shifted
        try:
            peaks = peak_intensities(detector, scene, 12.5, 14.5)
        finally:
            scene._hud_org = original

        thresholds = detector.thresholds()
        for aspect in ("text", "size", "blink", "missing"):
            aid = f"hud/{label}/{aspect}"
            assert peaks.get(aid, 0.0) < thresholds[aid], aid
        for aid, peak in peaks.items():
            if aid.endswith("/new"):
                assert peak < thresholds[aid], aid

    def test_size_change_detected(self, scene):
        """Asserts that a scheduled HUD resize exceeds the size threshold."""
        detector = self._fresh(scene, 62.0)
        label = self._label_id(detector)
        peaks = peak_intensities(detector, scene, 65.5, 67.5)
        assert peaks[f"hud/{label}/size"] > detector.thresholds()[f"hud/{label}/size"]

    def test_new_text_detected(self, scene):
        """Asserts that new overlays fire multiple /new channels above threshold with metadata and regions."""
        detector = self._fresh(scene, 66.0)
        peaks = peak_intensities(detector, scene, 69.2, 70.8)
        new_aids = [aid for aid in peaks if aid.endswith("/new")]
        assert len(new_aids) >= 2  # ALERT + WARN
        thresholds = detector.thresholds()
        for aid in new_aids:
            assert peaks[aid] > thresholds[aid]
            assert detector.metadata(aid).get("new") is True
            assert detector.regions(aid)

    def test_new_overlay_keeps_id_when_text_mutates(self, scene):
        """Appear → rewrite glyphs in place → still one frozen /new channel."""
        from amon.synthetic import MUTATE_FLIP_AT

        detector = self._fresh(scene, MUTATE_FLIP_AT - 4.0)
        seen_ids = set()
        for frame in make_frames(scene, MUTATE_FLIP_AT - 2.5, MUTATE_FLIP_AT + 2.5):
            intensities = detector.process(frame)
            new_aids = [aid for aid in intensities if aid.endswith("/new")]
            seen_ids.update(new_aids)
            if MUTATE_FLIP_AT - 2.3 <= frame.timestamp < MUTATE_FLIP_AT:
                assert "hud/alert/new" in intensities
            if frame.timestamp >= MUTATE_FLIP_AT + 0.2:
                # Still the spawn ID — not hud/1000/new.
                assert "hud/alert/new" in intensities
                assert "hud/1000/new" not in intensities
        assert seen_ids == {"hud/alert/new"}

    def test_non_text_icon_spawns_as_symbol(self, scene):
        """Dots/crosshairs must not be forced into a letter slug."""
        import cv2

        from amon.model import Frame

        detector = self._fresh(scene, 10.0)
        # Build a frame from clean footage with a filled dot outside HUD cover.
        base = scene.frame(10.0, index=200)
        img = base.copy()
        cv2.circle(img, (160, 120), 12, (255, 255, 255), -1)
        intensities = detector.process(
            Frame(index=201, timestamp=10.05, image=img)
        )
        new_aids = [aid for aid in intensities if aid.endswith("/new")]
        assert new_aids == ["hud/symbol-1/new"]
        assert detector.metadata("hud/symbol-1/new").get("text") == "symbol-1"

    def test_scheduled_crosshair_and_dot_are_symbols(self, scene):
        """Synth schedule draws a centre crosshair + side dot as symbol-N /new."""
        from amon.synthetic import SYMBOL_END, SYMBOL_START

        detector = self._fresh(scene, SYMBOL_START - 2.0)
        seen = set()
        for frame in make_frames(scene, SYMBOL_START, SYMBOL_END):
            intensities = detector.process(frame)
            seen.update(aid for aid in intensities if aid.endswith("/new"))
        assert seen == {"hud/symbol-1/new", "hud/symbol-2/new"}
        # Must not invent letter/digit slugs for these icons.
        assert not any(
            aid.split("/")[1] not in {"symbol-1", "symbol-2"} for aid in seen
        )
        for aid in seen:
            assert detector.metadata(aid).get("text", "").startswith("symbol-")

    def test_new_overlay_survives_numeric_steps_and_blink(self, scene):
        """1000 → 2000 in steps, then blink — still a single hud/1000/new."""
        from amon.synthetic import (
            CYCLE_BLINK_START,
            CYCLE_START,
            cycle_hud_text,
        )

        detector = self._fresh(scene, CYCLE_START - 2.0)
        seen_ids = set()
        seen_on_frames = 0
        for frame in make_frames(scene, CYCLE_START, CYCLE_BLINK_START + 3.5):
            intensities = detector.process(frame)
            new_aids = [aid for aid in intensities if aid.endswith("/new")]
            seen_ids.update(new_aids)
            if "hud/1000/new" in intensities:
                seen_on_frames += 1
            assert "hud/2000/new" not in intensities
            if CYCLE_START <= frame.timestamp < CYCLE_BLINK_START:
                assert cycle_hud_text(frame.timestamp) in {
                    "1000",
                    "1200",
                    "1400",
                    "1600",
                    "1800",
                    "2000",
                }
                assert "hud/1000/new" in intensities
        assert seen_ids == {"hud/1000/new"}
        # Blink at 2 Hz still yields many above-threshold frames overall.
        assert seen_on_frames >= 40

    def test_dynamic_new_thresholds_are_forgotten_after_ttl(self, scene):
        """Pruned runtime tracks must not leave thresholds forever."""
        from amon.synthetic import CYCLE_START, SYMBOL_END

        detector = HudDetector({"new_track_ttl_seconds": 0.5})
        calibrate(detector, scene)
        # Drive one cycle overlay briefly.
        for frame in make_frames(scene, CYCLE_START, CYCLE_START + 1.0):
            detector.process(frame)
        assert any(aid.endswith("/new") for aid in detector.thresholds())
        # After the last scheduled /new window + TTL, clean frames forget it.
        for frame in make_frames(scene, SYMBOL_END + 0.5, SYMBOL_END + 2.0):
            detector.process(frame)
        assert not any(aid.endswith("/new") for aid in detector.thresholds())
        assert detector._new_tracks == []

    def test_blink_frequency_change_detected(self, scene):
        """Asserts that a scheduled blink-rate change exceeds the blink threshold."""
        from amon.synthetic import SCHEDULE

        start, end = next((s, e) for k, s, e in SCHEDULE if k == "hud_blink_freq")
        detector = self._fresh(scene, start - 5.0)
        blinker = self._blinker_id(detector)
        peaks = peak_intensities(detector, scene, start, end)
        assert (
            peaks[f"hud/{blinker}/blink"]
            > detector.thresholds()[f"hud/{blinker}/blink"]
        )

    def test_blink_stop_detected(self, scene):
        """Asserts that a scheduled blink stop exceeds the blink threshold."""
        from amon.synthetic import SCHEDULE

        start, end = next((s, e) for k, s, e in SCHEDULE if k == "hud_blink_stop")
        detector = self._fresh(scene, start - 5.0)
        blinker = self._blinker_id(detector)
        peaks = peak_intensities(detector, scene, start, end)
        assert (
            peaks[f"hud/{blinker}/blink"]
            > detector.thresholds()[f"hud/{blinker}/blink"]
        )

    def test_steady_label_disappearance_is_missing(self, scene):
        """STAT01 missing above threshold, text stays below during hud_missing."""
        from amon.synthetic import SCHEDULE

        start, end = next((s, e) for k, s, e in SCHEDULE if k == "hud_missing")
        detector = self._fresh(scene, start - 5.0)
        stat = next(
            e.element_id for e in detector._elements.values() if e.text == "STAT01"
        )
        peaks = peak_intensities(detector, scene, start, end)
        thresholds = detector.thresholds()
        assert peaks[f"hud/{stat}/missing"] > thresholds[f"hud/{stat}/missing"]
        assert peaks.get(f"hud/{stat}/text", 0.0) < thresholds[f"hud/{stat}/text"]
