"""Soll sequences for HUD and temporal detectors.

Each test states the required behaviour. A failure means the detector does
not meet that behaviour yet; assertions are not relaxed to today's output.
"""

import copy

import numpy as np
import pytest

from amon.config import DEFAULTS
from amon.detectors.hud import HudDetector
from amon.detectors.temporal import CONTRAST, FLICKER, TemporalDetector
from amon.model import Frame
from amon.runtime.aggregate import EventAggregator, Reading
from amon.synthetic import FPS, NEW_HUDS, SyntheticVideo
from tests.helpers import calibrate

# Blink intensities are only meaningful once the 2s window has filled.
EARLY = 1.0
LATE = 2.2
# TEMP22 sits on the same row, 120 px right of CAM01, so a pure +120 x
# redraw lands inside that cover and cannot appear as a new overlay.
CAM_MOVE = (120, 100)


class _Sample:
    def __init__(self, t, intensities, news, thresholds):
        self.t = t
        self.intensities = intensities
        self.news = news
        self.thresholds = thresholds


@pytest.fixture(scope="module")
def clean_scene():
    """Synthetic scene with the baseline HUD and no scheduled anomalies."""
    return SyntheticVideo(anomalies=False)


@pytest.fixture(scope="module")
def hud_template(clean_scene):
    """One calibration shared by deepcopy so each test starts fresh."""
    detector = HudDetector()
    calibrate(detector, clean_scene)
    return detector


def _fresh(template):
    return copy.deepcopy(template)


def _by_text(detector, text):
    return next(element for element in detector._elements.values() if element.text == text)


def _aid(element_id, aspect):
    return f"hud/{element_id}/{aspect}"


def _indices(t0, t1):
    return range(int(round(t0 * FPS)), int(round(t1 * FPS)))


def _paint(image, background, box, pad=12):
    """Cover a calibrated box, expanded by ``pad`` px, with clean background."""
    x, y, w, h = box
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1 = min(image.shape[1], x + w + pad)
    y1 = min(image.shape[0], y + h + pad)
    image[y0:y1, x0:x1] = background[y0:y1, x0:x1]


def _with_hooks(
    scene,
    t,
    index,
    visible_fn=None,
    text_fn=None,
    org_fn=None,
    scale_fn=None,
    erase=(),
    flicker=False,
    draw=(),
):
    """Render one frame, optionally replacing HUD hooks, then post-edit it.

    Hook callables return ``None`` to keep the scene's own decision.
    ``visible_fn`` / ``text_fn`` are ``(spec, t, active)``; org/scale are ``(spec, active)``.
    """
    orig = (scene._hud_visible, scene._hud_text, scene._hud_org, scene._hud_scale)
    try:
        if visible_fn is not None:
            def visible(spec, tt, active, _orig=orig[0], _fn=visible_fn):
                decision = _fn(spec, tt, active)
                return _orig(spec, tt, active) if decision is None else decision

            scene._hud_visible = visible
        if text_fn is not None:
            def text(spec, tt, active, _orig=orig[1], _fn=text_fn):
                decision = _fn(spec, tt, active)
                return _orig(spec, tt, active) if decision is None else decision

            scene._hud_text = text
        if org_fn is not None:
            def org(spec, active, _orig=orig[2], _fn=org_fn):
                decision = _fn(spec, active)
                return _orig(spec, active) if decision is None else decision

            scene._hud_org = org
        if scale_fn is not None:
            def scale(spec, active, _orig=orig[3], _fn=scale_fn):
                decision = _fn(spec, active)
                return _orig(spec, active) if decision is None else decision

            scene._hud_scale = scale
        image = scene.frame(t, index=index)
    finally:
        scene._hud_visible, scene._hud_text, scene._hud_org, scene._hud_scale = orig

    if flicker:
        image = SyntheticVideo._black_cutout(
            image, SyntheticVideo._square(t, 5.0)
        )
    for spec in draw:
        SyntheticVideo._draw_text(image, spec.text, spec.org, spec.scale)
    for box in erase:
        _paint(image, scene.background, box)
    return image


def _drive(detector, scene, t0, t1, render=None, prime=2.5, observe=None):
    """Process ``[t0, t1)`` and return samples. ``prime`` seconds of clean video precede it."""
    samples = []
    start = t0 - prime if prime else t0
    for i in _indices(start, t1):
        t = i / FPS
        if render is not None and t >= t0:
            image = render(t, i)
        else:
            image = scene.frame(t, index=i)
        intensities = detector.process(Frame(index=i, timestamp=t, image=image))
        if observe is not None and t >= t0:
            observe(t, detector, intensities)
        if t >= t0:
            news = {
                aid: detector.metadata(aid).get("text", "")
                for aid in intensities
                if aid.endswith("/new")
            }
            samples.append(_Sample(t, intensities, news, detector.thresholds()))
    return samples


def _slice(samples, t0, t1):
    return [sample for sample in samples if t0 <= sample.t < t1]


def _firing_problem(samples, aid, t0, t1):
    """``None`` when ``aid`` is present on every frame and its peak exceeds its threshold."""
    window = _slice(samples, t0, t1)
    if not window:
        return f"{aid} window [{t0:.2f}, {t1:.2f}) is empty"
    values = []
    for sample in window:
        if aid not in sample.intensities:
            return f"{aid} missing from intensities at t={sample.t:.2f}"
        if aid not in sample.thresholds:
            return f"{aid} has no threshold at t={sample.t:.2f}"
        values.append((sample.intensities[aid], sample.thresholds[aid]))
    peak, thr = max(values, key=lambda item: item[0])
    if not peak > thr:
        return f"{aid} peak {peak:.3f} <= threshold {thr:.3f}"
    return None


def _assert_firing(samples, aid, t0, t1):
    problem = _firing_problem(samples, aid, t0, t1)
    assert problem is None, problem


def _assert_all_above(samples, aid, t0, t1):
    window = _slice(samples, t0, t1)
    assert window, f"{aid} window [{t0:.2f}, {t1:.2f}) is empty"
    for sample in window:
        assert aid in sample.intensities, f"{aid} missing from intensities at t={sample.t:.2f}"
        assert aid in sample.thresholds, f"{aid} has no threshold at t={sample.t:.2f}"
        value = sample.intensities[aid]
        thr = sample.thresholds[aid]
        assert value > thr, f"{aid} {value:.3f} <= threshold {thr:.3f} at t={sample.t:.2f}"


def _assert_under(samples, aid, t0, t1):
    window = _slice(samples, t0, t1)
    assert window, f"{aid} window [{t0:.2f}, {t1:.2f}) is empty"
    for sample in window:
        value = sample.intensities.get(aid, 0.0)
        thr = sample.thresholds.get(aid)
        if thr is None:
            assert value <= 0.0, f"{aid} {value:.3f} at t={sample.t:.2f} with no threshold"
        else:
            assert value < thr, (
                f"{aid} {value:.3f} >= threshold {thr:.3f} at t={sample.t:.2f}"
            )


def _assert_aspects_under(samples, element_id, t0, t1, aspects):
    for aspect in aspects:
        _assert_under(samples, _aid(element_id, aspect), t0, t1)


def _assert_new_text(samples, text, t0, t1):
    window = _slice(samples, t0, t1)
    assert window, f"no frames in [{t0:.2f}, {t1:.2f})"
    for sample in window:
        matched = [
            (aid, sample.intensities[aid], sample.thresholds.get(aid))
            for aid, label in sample.news.items()
            if label == text
        ]
        assert matched, f"no hud/*/new with text {text!r} at t={sample.t:.2f}"
        aid, value, thr = matched[0]
        assert thr is not None, f"{aid} has no threshold at t={sample.t:.2f}"
        assert value > thr, f"{aid} {value:.3f} <= threshold {thr:.3f} at t={sample.t:.2f}"


def _calibrate(scene, edit=None, duration=10.0):
    detector = HudDetector()
    for i in _indices(0.0, duration):
        t = i / FPS
        image = scene.frame(t, index=i)
        if edit is not None:
            edit(image, t)
        detector.process(Frame(index=i, timestamp=t, image=image))
    detector.finish_calibration()
    return detector


def _erased(scene, boxes):
    def render(t, index):
        return _with_hooks(scene, t, index, erase=boxes)

    return render


class TestAnomalySequences:
    def test_static_cam01_removed_for_4s_raises_missing(self, hud_template, clean_scene):
        """S-02: a static CAM01 label removed for 4s must raise hud/cam01/missing and stay quiet on text, position, size, and blink."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")
        samples = _drive(det, clean_scene, 12.0, 16.0, render=_erased(clean_scene, (element.box,)))
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "blink"))
        _assert_under(samples, _aid(element.element_id, "missing"), 12.0, 12.0 + EARLY)
        _assert_firing(samples, _aid(element.element_id, "missing"), 12.0 + LATE, 16.0)

    def test_static_cam01_removed_for_1s_stays_quiet(self, hud_template, clean_scene):
        """S-02: CAM01 removed for 1s must keep hud/cam01/missing under threshold."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")

        def render(t, index):
            boxes = (element.box,) if t < 13.0 else ()
            return _with_hooks(clean_scene, t, index, erase=boxes)

        samples = _drive(det, clean_scene, 12.0, 15.0, render=render)
        _assert_aspects_under(
            samples, element.element_id, 12.0, 15.0,
            ("text", "position", "size", "blink", "missing"),
        )

    def test_rec_removed_for_4s_raises_blink(self, hud_template, clean_scene):
        """S-03: REC removed for 4s must raise hud/rec/blink after the blink window fills, while text, position, size, and missing stay under."""
        det = _fresh(hud_template)
        element = _by_text(det, "REC")
        samples = _drive(det, clean_scene, 12.0, 16.0, render=_erased(clean_scene, (element.box,)))
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "missing"))
        _assert_under(samples, _aid(element.element_id, "blink"), 12.0, 12.0 + EARLY)
        _assert_firing(samples, _aid(element.element_id, "blink"), 12.0 + LATE, 16.0)

    def test_rec_removed_for_1s_blink_stays_under(self, hud_template, clean_scene):
        """S-03: REC removed for only 1s must keep hud/rec/blink under threshold."""
        det = _fresh(hud_template)
        element = _by_text(det, "REC")

        def render(t, index):
            boxes = (element.box,) if t < 13.0 else ()
            return _with_hooks(clean_scene, t, index, erase=boxes)

        samples = _drive(det, clean_scene, 12.0, 15.0, render=render)
        _assert_aspects_under(
            samples, element.element_id, 12.0, 15.0,
            ("text", "position", "size", "blink", "missing"),
        )

    def test_temp22_removed_for_4s_raises_blink(self, hud_template, clean_scene):
        """S-04: TEMP22 removed for 4s must raise hud/temp22/blink after the blink window fills, while text, position, size, and missing stay under."""
        det = _fresh(hud_template)
        element = _by_text(det, "TEMP22")
        samples = _drive(det, clean_scene, 12.0, 16.0, render=_erased(clean_scene, (element.box,)))
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "missing"))
        _assert_under(samples, _aid(element.element_id, "blink"), 12.0, 12.0 + EARLY)
        _assert_firing(samples, _aid(element.element_id, "blink"), 12.0 + LATE, 16.0)

    def test_rec_forced_visible_for_1s_blink_stays_under(self, hud_template, clean_scene):
        """S-05: REC forced visible for 1s must keep hud/rec/blink under threshold."""
        det = _fresh(hud_template)
        element = _by_text(det, "REC")

        def render(t, index):
            def visible_fn(spec, tt, active):
                if spec.key == "rec" and tt < 13.0:
                    return True
                return None

            return _with_hooks(clean_scene, t, index, visible_fn=visible_fn)

        samples = _drive(det, clean_scene, 12.0, 15.0, render=render)
        _assert_aspects_under(
            samples, element.element_id, 12.0, 15.0,
            ("text", "position", "size", "blink", "missing"),
        )

    def test_temp22_forced_visible_for_4s_raises_blink(self, hud_template, clean_scene):
        """S-06: TEMP22 forced always visible for 4s must raise hud/temp22/blink after the blink window fills, while text, position, size, and missing stay under."""
        det = _fresh(hud_template)
        element = _by_text(det, "TEMP22")

        def render(t, index):
            def visible_fn(spec, tt, active):
                if spec.key == "temp":
                    return True
                return None

            return _with_hooks(clean_scene, t, index, visible_fn=visible_fn)

        samples = _drive(det, clean_scene, 12.0, 16.0, render=render)
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "missing"))
        _assert_under(samples, _aid(element.element_id, "blink"), 12.0, 12.0 + EARLY)
        _assert_firing(samples, _aid(element.element_id, "blink"), 12.0 + LATE, 16.0)

    def test_cam01_blinking_at_2hz_raises_blink(self, hud_template, clean_scene):
        """S-07: CAM01 blinking at 2 Hz for 4s must raise hud/cam01/blink while text, position, size, and missing stay under, including off half-cycles."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")

        def render(t, index):
            def visible_fn(spec, tt, active):
                if spec.key == "cam":
                    return SyntheticVideo._square(tt, 2.0)
                return None

            return _with_hooks(clean_scene, t, index, visible_fn=visible_fn)

        samples = _drive(det, clean_scene, 12.0, 16.0, render=render)
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "missing"))
        off = [
            sample.intensities[_aid(element.element_id, "text")]
            for sample in samples
            if not SyntheticVideo._square(sample.t, 2.0)
        ]
        assert off, "expected 2 Hz off half-cycles"
        assert all(value == 0.0 for value in off), "off half-cycle text must be 0"
        _assert_under(samples, _aid(element.element_id, "blink"), 12.0, 12.0 + EARLY)
        _assert_firing(samples, _aid(element.element_id, "blink"), 12.0 + LATE, 16.0)

    def test_rec_fast_blink_then_removed_keeps_blink(self, hud_template, clean_scene):
        """S-08: REC at 6 Hz for 3s then removed must keep hud/rec/blink above threshold through the fast blink and the late absence."""
        det = _fresh(hud_template)
        element = _by_text(det, "REC")

        def render(t, index):
            def visible_fn(spec, tt, active):
                if spec.key == "rec" and tt < 15.0:
                    return SyntheticVideo._square(tt, 6.0)
                return None

            boxes = (element.box,) if t >= 15.0 else ()
            return _with_hooks(clean_scene, t, index, visible_fn=visible_fn, erase=boxes)

        samples = _drive(det, clean_scene, 12.0, 20.0, render=render)
        _assert_firing(samples, _aid(element.element_id, "blink"), 14.2, 15.0)
        _assert_firing(samples, _aid(element.element_id, "blink"), 17.2, 20.0)
        _assert_all_above(samples, _aid(element.element_id, "blink"), 19.0, 20.0)
        _assert_aspects_under(samples, element.element_id, 15.0, 20.0, ("text", "position", "size", "missing"))

    def test_cam01_restored_clears_missing(self, hud_template, clean_scene):
        """S-09: CAM01 removed for 4s then restored unchanged must raise hud/cam01/missing while absent and clear every cam01 channel after return."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")

        def render(t, index):
            boxes = (element.box,) if t < 16.0 else ()
            return _with_hooks(clean_scene, t, index, erase=boxes)

        samples = _drive(det, clean_scene, 12.0, 20.0, render=render)
        _assert_aspects_under(
            samples, element.element_id, 16.5, 20.0,
            ("text", "position", "size", "blink", "missing"),
        )
        _assert_firing(samples, _aid(element.element_id, "missing"), 14.2, 16.0)

    def test_brief_return_resets_cam01_missing_not_rec_blink(self, hud_template, clean_scene):
        """S-10: a 0.2s return resets CAM01 missing, while REC with the same timing keeps hud/rec/blink above threshold across the gap."""
        det = _fresh(hud_template)
        cam = _by_text(det, "CAM01")
        rec = _by_text(det, "REC")

        def render(t, index):
            gone = (12.0 <= t < 16.0) or (16.2 <= t < 20.0)
            boxes = (cam.box, rec.box) if gone else ()
            return _with_hooks(clean_scene, t, index, erase=boxes)

        samples = _drive(det, clean_scene, 12.0, 20.0, render=render)
        _assert_all_above(samples, _aid(rec.element_id, "blink"), 14.0, 20.0)
        _assert_aspects_under(samples, cam.element_id, 12.0, 20.0, ("text", "position", "size", "blink"))
        _assert_under(samples, _aid(cam.element_id, "missing"), 16.2, 18.0)
        _assert_firing(samples, _aid(cam.element_id, "missing"), 14.2, 16.0)
        _assert_firing(samples, _aid(cam.element_id, "missing"), 18.4, 20.0)

    def test_cam01_returns_as_different_text(self, hud_template, clean_scene):
        """S-11: CAM01 removed for 4s then restored as ERR42 must raise missing only while absent and text only after the return."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")

        def render(t, index):
            def text_fn(spec, tt, active):
                if spec.key == "cam" and t >= 16.0:
                    return "ERR42"
                return None

            boxes = (element.box,) if t < 16.0 else ()
            return _with_hooks(clean_scene, t, index, text_fn=text_fn, erase=boxes)

        samples = _drive(det, clean_scene, 12.0, 19.0, render=render)
        _assert_under(samples, _aid(element.element_id, "text"), 12.0, 16.0)
        _assert_all_above(samples, _aid(element.element_id, "text"), 16.0, 19.0)
        _assert_aspects_under(samples, element.element_id, 16.0, 19.0, ("position", "size", "blink"))
        _assert_under(samples, _aid(element.element_id, "missing"), 16.0, 19.0)
        _assert_firing(samples, _aid(element.element_id, "missing"), 14.2, 16.0)

    def test_cam01_and_stat01_removed_both_raise_missing(self, hud_template, clean_scene):
        """S-12: CAM01 and STAT01 both removed for 4s must raise hud/cam01/missing and hud/stat01/missing after the blink window fills."""
        det = _fresh(hud_template)
        cam = _by_text(det, "CAM01")
        stat = _by_text(det, "STAT01")
        samples = _drive(
            det, clean_scene, 12.0, 16.0, render=_erased(clean_scene, (cam.box, stat.box)),
        )
        for element in (cam, stat):
            _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "blink"))
            _assert_under(samples, _aid(element.element_id, "missing"), 12.0, 12.0 + EARLY)
        problems = [
            problem
            for problem in (
                _firing_problem(samples, _aid(cam.element_id, "missing"), 14.2, 16.0),
                _firing_problem(samples, _aid(stat.element_id, "missing"), 14.2, 16.0),
            )
            if problem
        ]
        assert not problems, "; ".join(problems)

    def test_cam01_scaled_then_removed_raises_missing_promptly(self, hud_template, clean_scene):
        """S-16: CAM01 scaled to 1.35 then removed must raise size during the scale and hud/cam01/missing in the late absence without extra delay."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")

        def render(t, index):
            def scale_fn(spec, active):
                if spec.key == "cam" and t < 15.0:
                    return spec.scale * 1.35
                return None

            boxes = (element.box,) if t >= 15.0 else ()
            return _with_hooks(clean_scene, t, index, scale_fn=scale_fn, erase=boxes)

        samples = _drive(det, clean_scene, 12.0, 20.0, render=render)
        problems = [
            problem
            for problem in (
                _firing_problem(samples, _aid(element.element_id, "size"), 12.0, 15.0),
                _firing_problem(samples, _aid(element.element_id, "missing"), 17.0, 17.5),
                _firing_problem(samples, _aid(element.element_id, "missing"), 17.2, 20.0),
            )
            if problem
        ]
        assert not problems, "; ".join(problems)

    def test_rec_text_changes_on_blink_without_blink_alarm(self, hud_template, clean_scene):
        """S-18: REC keeps a 2 Hz blink while on-frames show different text, so hud/rec/text fires on on-frames, blink stays under, and off-frames text is 0."""
        det = _fresh(hud_template)
        element = _by_text(det, "REC")
        text_id = _aid(element.element_id, "text")

        def render(t, index):
            def text_fn(spec, tt, active):
                if spec.key == "rec":
                    return "OFF"
                return None

            return _with_hooks(clean_scene, t, index, text_fn=text_fn)

        samples = _drive(det, clean_scene, 12.0, 16.0, render=render)
        on_values, off_values = [], []
        for sample in samples:
            value = sample.intensities[text_id]
            if SyntheticVideo._square(sample.t, 2.0):
                on_values.append((value, sample.thresholds[text_id]))
            else:
                off_values.append(value)
        assert on_values and off_values
        assert all(value == 0.0 for value in off_values), "off-frame text must be 0"
        assert all(value > thr for value, thr in on_values), "on-frame text must exceed threshold"
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("position", "size", "blink", "missing"))

    def test_alert_gap_past_ttl_fires_new_again(self, hud_template, clean_scene):
        """S-23: ALERT present 12-14s, absent past the 1s TTL, then present again must drop hud/alert/new at 15s and fire it on return."""
        det = _fresh(hud_template)
        alert = next(spec for spec in NEW_HUDS if spec.text == "ALERT")
        at_gap = {}

        def render(t, index):
            draw = (alert,) if (12.0 <= t < 14.0) or (15.2 <= t < 17.0) else ()
            return _with_hooks(clean_scene, t, index, draw=draw)

        def observe(t, detector, intensities):
            if abs(t - 15.0) < 1e-9:
                at_gap["intensities"] = intensities
                at_gap["tracks"] = [track.anomaly_id for track in detector._new_tracks]
                at_gap["thresholds"] = detector.thresholds()

        samples = _drive(det, clean_scene, 12.0, 17.0, render=render, prime=0.5, observe=observe)
        ids = {
            aid
            for sample in _slice(samples, 12.2, 14.0)
            for aid, label in sample.news.items()
            if label == "ALERT"
        }
        assert ids == {"hud/alert/new"}
        aid = "hud/alert/new"
        _assert_all_above(samples, aid, 12.2, 14.0)
        assert aid not in at_gap["intensities"], f"{aid} still present at t=15.0"
        assert aid not in at_gap["tracks"], f"{aid} track was not pruned by t=15.0"
        assert aid not in at_gap["thresholds"], f"{aid} threshold survived the TTL"
        _assert_all_above(samples, aid, 15.4, 17.0)

    def test_cam01_absent_during_calibration_is_new_overlay(self, hud_template, clean_scene):
        """S-24: CAM01 absent through calibration and drawn at 12-16s must raise a hud/*/new for CAM01 and no calibrated cam01 channel."""
        ref_box = _by_text(hud_template, "CAM01").box
        det = _calibrate(
            clean_scene, edit=lambda image, t: _paint(image, clean_scene.background, ref_box),
        )
        assert all(element.text != "CAM01" for element in det._elements.values())
        samples = _drive(det, clean_scene, 12.0, 16.0, prime=0.0)
        for aspect in ("text", "position", "size", "blink", "missing"):
            _assert_under(samples, _aid("cam01", aspect), 12.0, 16.0)
        _assert_new_text(samples, "CAM01", 12.2, 16.0)

    def test_cam01_half_calibration_absence_stays_quiet(self, hud_template, clean_scene):
        """S-25: CAM01 absent for the first half of calibration must not raise hud/cam01/missing or blink when later removed."""
        ref_box = _by_text(hud_template, "CAM01").box

        def edit(image, t):
            if t < 5.0:
                _paint(image, clean_scene.background, ref_box)

        det = _calibrate(clean_scene, edit=edit)
        element = _by_text(det, "CAM01")
        assert element.on_ratio < 0.7
        samples = _drive(det, clean_scene, 12.0, 16.0, render=_erased(clean_scene, (element.box,)))
        _assert_aspects_under(
            samples, element.element_id, 12.0, 16.0,
            ("text", "position", "size", "blink", "missing"),
        )

    def test_cam01_brief_calibration_gap_then_removed_raises_missing(self, hud_template, clean_scene):
        """S-25: CAM01 missing only 4.0-4.5s during calibration must raise hud/cam01/missing when removed for 4s, with blink under threshold."""
        ref_box = _by_text(hud_template, "CAM01").box

        def edit(image, t):
            if 4.0 <= t < 4.5:
                _paint(image, clean_scene.background, ref_box)

        det = _calibrate(clean_scene, edit=edit)
        element = _by_text(det, "CAM01")
        assert element.on_ratio > 0.9
        samples = _drive(det, clean_scene, 12.0, 16.0, render=_erased(clean_scene, (element.box,)))
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "blink"))
        _assert_under(samples, _aid(element.element_id, "missing"), 12.0, 12.0 + EARLY)
        _assert_firing(samples, _aid(element.element_id, "missing"), 12.0 + LATE, 16.0)

    def test_cam01_large_move_raises_missing_and_new(self, hud_template, clean_scene):
        """S-26: CAM01 redrawn +120 px in x and +100 px in y for 4s must raise hud/cam01/missing and a hud/*/new for CAM01, with text, position, size, and blink under."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")
        dx, dy = CAM_MOVE

        def render(t, index):
            def org_fn(spec, active):
                if spec.key == "cam":
                    return spec.org[0] + dx, spec.org[1] + dy
                return None

            return _with_hooks(clean_scene, t, index, org_fn=org_fn)

        samples = _drive(det, clean_scene, 12.0, 16.0, render=render)
        _assert_new_text(samples, "CAM01", 12.2, 16.0)
        _assert_aspects_under(samples, element.element_id, 12.0, 16.0, ("text", "position", "size", "blink"))
        _assert_under(samples, _aid(element.element_id, "missing"), 12.0, 12.0 + EARLY)
        _assert_firing(samples, _aid(element.element_id, "missing"), 12.0 + LATE, 16.0)

    def test_cam01_short_move_raises_new_not_missing(self, hud_template, clean_scene):
        """S-26: CAM01 moved +120 px in x for 1.5s must raise hud/*/new while hud/cam01/missing stays under threshold."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")
        dx, dy = CAM_MOVE

        def render(t, index):
            def org_fn(spec, active):
                if spec.key == "cam" and t < 13.5:
                    return spec.org[0] + dx, spec.org[1] + dy
                return None

            return _with_hooks(clean_scene, t, index, org_fn=org_fn)

        samples = _drive(det, clean_scene, 12.0, 16.0, render=render)
        _assert_new_text(samples, "CAM01", 12.0, 13.5)
        _assert_under(samples, _aid(element.element_id, "missing"), 12.0, 16.0)

    def test_flicker_suppresses_hud_missing_until_linger_ends(self, hud_template, clean_scene):
        """S-27: flicker + CAM01 removed must raise temporal/flicker; HUD missing must not open during flicker.

        Missing may open only after suppression linger — we do not require HUD
        detection while the picture is flickering.
        """
        hud = _fresh(hud_template)
        temporal = TemporalDetector()
        calibrate(temporal, clean_scene)
        element = _by_text(hud, "CAM01")
        missing_aid = _aid(element.element_id, "missing")
        linger = float(DEFAULTS["aggregation"]["suppression_linger_seconds"])
        flicker_end = 15.0
        agg = EventAggregator(
            {
                "cooldown_seconds": DEFAULTS["aggregation"]["cooldown_seconds"],
                "min_duration_seconds": DEFAULTS["aggregation"]["min_duration_seconds"],
                "suppression_linger_seconds": linger,
                "suppresses": {
                    "temporal/flicker": ["*"],
                    "temporal/noise": ["temporal/contrast"],
                    "temporal/contrast": ["hud/*"],
                    "hud/#/size": ["hud/#/text"],
                },
            }
        )

        def render(t, index):
            return _with_hooks(
                clean_scene,
                t,
                index,
                erase=(element.box,) if t >= 13.0 else (),
                flicker=12.0 <= t < flicker_end,
            )

        opened_at = {FLICKER: [], missing_aid: []}
        for i in _indices(10.0, 22.0):
            t = i / FPS
            image = render(t, i) if t >= 12.0 else clean_scene.frame(t, index=i)
            frame = Frame(index=i, timestamp=t, image=image)
            readings = {}
            for detector in (temporal, hud):
                intensities = detector.process(frame)
                thresholds = detector.thresholds()
                for aid, value in intensities.items():
                    if aid in thresholds:
                        readings[aid] = Reading(value, thresholds[aid], detector.name)
            opened, _, _ = agg.update(t, readings)
            for aid in opened:
                if aid in opened_at:
                    opened_at[aid].append(t)

        assert opened_at[FLICKER], "temporal/flicker did not open"
        assert all(t < flicker_end for t in opened_at[FLICKER])
        during = [t for t in opened_at[missing_aid] if t < flicker_end]
        assert during == [], f"HUD missing opened during flicker: {during}"
        after = [t for t in opened_at[missing_aid] if t >= flicker_end + linger - 1e-9]
        assert after, "HUD missing did not open after flicker linger"
        # Flicker metric drains over window_seconds after injection stops, so
        # linger is measured from the last above-threshold flicker frame.
        assert after[0] >= flicker_end + linger - 1e-6
        assert after[0] <= flicker_end + linger + 1.0

    def test_contrast_window_raises_no_hud_blink_or_missing(self):
        """S-29: contrast is a global photometric disturbance, so HUD element events are not counted — same rule as flicker, not an edge case."""
        from amon.synthetic import SCHEDULE

        scene = SyntheticVideo()
        start, end = next((s, e) for k, s, e in SCHEDULE if k == "contrast")
        assert "contrast" in scene.active(0.5 * (start + end))
        hud = HudDetector()
        temporal = TemporalDetector()
        calibrate(hud, scene)
        calibrate(temporal, scene)
        aggregation = DEFAULTS["aggregation"]
        agg = EventAggregator(
            {
                "cooldown_seconds": aggregation["cooldown_seconds"],
                "min_duration_seconds": aggregation["min_duration_seconds"],
                "suppression_linger_seconds": aggregation["suppression_linger_seconds"],
                "suppresses": {
                    "temporal/flicker": ["*"],
                    "temporal/noise": ["temporal/contrast"],
                    "temporal/contrast": ["hud/*"],
                    "hud/#/size": ["hud/#/text"],
                },
            }
        )
        contrast_opened = []
        hud_opened = []
        for i in _indices(start - 2.0, end + 2.0):
            t = i / FPS
            frame = Frame(index=i, timestamp=t, image=scene.frame(t, index=i))
            readings = {}
            for detector in (temporal, hud):
                intensities = detector.process(frame)
                thresholds = detector.thresholds()
                for aid, intensity in intensities.items():
                    readings[aid] = Reading(intensity, thresholds[aid], detector.name)
            opened, _, _ = agg.update(t, readings)
            if CONTRAST in opened:
                contrast_opened.append(t)
            if start <= t < end:
                hud_opened.extend(
                    aid
                    for aid in opened
                    if aid.startswith("hud/") and (aid.endswith("/blink") or aid.endswith("/missing"))
                )
        assert contrast_opened, "temporal/contrast did not open"
        assert hud_opened == []

    def test_noise_burst_does_not_hide_cam01_text_change(self, hud_template, clean_scene):
        """S-30: CAM01 text changed to ERR42 during a noise burst must still raise hud/cam01/text."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")

        def render(t, index):
            def text_fn(spec, tt, active):
                if spec.key == "cam":
                    return "ERR42"
                return None

            image = _with_hooks(clean_scene, t, index, text_fn=text_fn)
            return clean_scene._apply_noise(image, 22.0, index + 1_000_000)

        samples = _drive(det, clean_scene, 12.0, 15.0, render=render)
        _assert_firing(samples, _aid(element.element_id, "text"), 12.2, 15.0)
