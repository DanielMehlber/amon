"""HUD event rules required by the product behaviour.

Covers duplicate labels, /new continuity (mutate + disappear + blink),
text-then-size suppression, independent blink vs text, and text-then-gone.
"""

from __future__ import annotations

import pytest

from amon.detectors.hud import HudDetector
from amon.model import Frame
from amon.runtime.aggregate import EventAggregator, Reading
from amon.synthetic import (
    FPS,
    MUTATE_HUD,
    MUTATE_TEXT_AFTER,
    SyntheticVideo,
)
from tests.helpers import calibrate
from tests.unit.test_anomaly_sequences import (
    LATE,
    _aid,
    _assert_all_above,
    _assert_aspects_under,
    _assert_firing,
    _assert_under,
    _by_text,
    _drive,
    _fresh,
    _paint,
    _with_hooks,
)


@pytest.fixture(scope="module")
def clean_scene():
    return SyntheticVideo(anomalies=False)


@pytest.fixture(scope="module")
def hud_template(clean_scene):
    detector = HudDetector()
    calibrate(detector, clean_scene)
    return detector


def _agg():
    return EventAggregator(
        {
            "cooldown_seconds": 0.5,
            "min_duration_seconds": 0.4,
            "suppression_linger_seconds": 1.0,
            "suppresses": {
                "hud/#/size": ["hud/#/text"],
            },
        }
    )


def _feed_aggregator(detector, scene, t0, t1, render=None, prime=2.0):
    """Drive detector + aggregator; return (samples-like intensities path, events)."""
    agg = _agg()
    opened, closed = [], []
    start = t0 - prime if prime else t0
    for i in range(int(round(start * FPS)), int(round(t1 * FPS))):
        t = i / FPS
        if render is not None and t >= t0:
            image = render(t, i)
        else:
            image = scene.frame(t, index=i)
        intensities = detector.process(Frame(index=i, timestamp=t, image=image))
        if t < t0:
            continue
        thresholds = detector.thresholds()
        readings = {
            aid: Reading(value, thresholds[aid], detector.name)
            for aid, value in intensities.items()
            if aid in thresholds
        }
        o, c, _ = agg.update(t, readings)
        opened.extend((t, aid) for aid in o)
        closed.extend(c)
    flushed, _ = agg.flush()
    closed.extend(flushed)
    return opened, closed


class TestDuplicateHudLabels:
    def test_two_text_elements_with_same_content(self, clean_scene):
        """Two CAM01 labels at different places calibrate as two elements and both track."""
        ref = SyntheticVideo(anomalies=False)
        # Second CAM01 in the clear centre of the frame.
        twin_org = (140, 140)

        def edit(image, t):
            SyntheticVideo._draw_text(image, "CAM01", twin_org, 1.0)

        detector = HudDetector()
        for i in range(int(round(10.0 * FPS))):
            t = i / FPS
            image = ref.frame(t, index=i)
            edit(image, t)
            detector.process(Frame(index=i, timestamp=t, image=image))
        detector.finish_calibration()

        cam_elements = [
            element for element in detector._elements.values() if element.text == "CAM01"
        ]
        assert len(cam_elements) == 2
        ids = {element.element_id for element in cam_elements}
        assert len(ids) == 2

        # Erase only the twin; original CAM01 stays. Twin must go missing;
        # original text/size/blink stay quiet.
        twin = max(cam_elements, key=lambda element: element.centroid[1])
        original = min(cam_elements, key=lambda element: element.centroid[1])

        def render(t, index):
            image = ref.frame(t, index=index)
            SyntheticVideo._draw_text(image, "CAM01", twin_org, 1.0)
            if t >= 12.0:
                _paint(image, ref.background, twin.box, pad=8)
            return image

        samples = _drive(detector, ref, 12.0, 16.0, render=render, prime=0.0)
        _assert_firing(samples, _aid(twin.element_id, "missing"), 12.0 + LATE, 16.0)
        _assert_aspects_under(
            samples, original.element_id, 12.0, 16.0, ("text", "size", "blink", "missing")
        )


class TestNewOverlayContinuity:
    def test_appearing_text_changes_value_then_disappears(self, hud_template, clean_scene):
        """ALERT appears, mutates to 1000, then vanishes — one /new, no blink/size/text side channels."""
        det = _fresh(hud_template)
        alert = MUTATE_HUD

        def render(t, index):
            draw = ()
            if 12.0 <= t < 18.0:
                text = MUTATE_TEXT_AFTER if t >= 15.0 else alert.text
                draw = (
                    type(alert)(
                        key=alert.key,
                        text=text,
                        org=alert.org,
                        scale=alert.scale,
                        blink_hz=0.0,
                    ),
                )
            return _with_hooks(clean_scene, t, index, draw=draw)

        samples = _drive(det, clean_scene, 12.0, 20.0, render=render, prime=0.5)
        aid = "hud/alert/new"
        _assert_all_above(samples, aid, 12.2, 15.0)
        _assert_all_above(samples, aid, 15.2, 18.0)
        # After disappear (+ TTL buffer inside window), channel is gone.
        late = [sample for sample in samples if sample.t >= 19.2]
        assert late
        for sample in late:
            assert aid not in sample.intensities
        # No calibrated-style side anomalies for the runtime overlay.
        for sample in samples:
            if 12.2 <= sample.t < 18.0:
                side = [
                    key
                    for key in sample.intensities
                    if key.endswith(("/text", "/size", "/blink", "/missing"))
                    and "alert" in key
                    and not key.endswith("/new")
                ]
                assert side == [], f"unexpected side channels at t={sample.t}: {side}"

    def test_matching_existing_content_appears_changes_then_disappears(
        self, hud_template, clean_scene
    ):
        """A second CAM01 appears, rewrites to ERR42, then vanishes — still one /new track."""
        det = _fresh(hud_template)
        org = (200, 160)

        def render(t, index):
            draw = ()
            if 12.0 <= t < 18.0:
                text = "ERR42" if t >= 15.0 else "CAM01"
                from amon.synthetic import HudSpec

                draw = (HudSpec("twin", text, org, 1.0, 0.0),)
            return _with_hooks(clean_scene, t, index, draw=draw)

        samples = _drive(det, clean_scene, 12.0, 20.0, render=render, prime=0.5)
        # Spawn ID freezes on first OCR (CAM01).
        aid = "hud/cam01/new"
        _assert_all_above(samples, aid, 12.2, 15.0)
        _assert_all_above(samples, aid, 15.2, 18.0)
        assert all(
            "hud/err42/new" not in sample.intensities
            for sample in samples
            if 15.0 <= sample.t < 18.0
        )
        for sample in samples:
            if sample.t >= 19.2:
                assert aid not in sample.intensities

    def test_new_overlay_blink_is_ignored_as_separate_anomaly(
        self, hud_template, clean_scene
    ):
        """Appearing overlay that blinks still only raises /new — never /blink."""
        det = _fresh(hud_template)
        from amon.synthetic import HudSpec

        def render(t, index):
            draw = ()
            if 12.0 <= t < 18.0:
                on = SyntheticVideo._square(t, 2.0)
                if on:
                    draw = (HudSpec("blinky", "ALERT", (200, 160), 1.0, 0.0),)
            return _with_hooks(clean_scene, t, index, draw=draw)

        samples = _drive(det, clean_scene, 12.0, 18.0, render=render, prime=0.5)
        # Some on-frames must fire /new.
        on_hits = [
            sample
            for sample in samples
            if 12.5 <= sample.t < 18.0 and "hud/alert/new" in sample.intensities
        ]
        assert len(on_hits) >= 10
        for sample in samples:
            blink_aids = [
                key for key in sample.intensities if key.endswith("/blink") and "alert" in key
            ]
            assert blink_aids == []


class TestExistingElementRules:
    def test_text_change_suppresses_following_size(self, hud_template, clean_scene):
        """When CAM01 text changes (and the box reflows), size stays under threshold."""
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")

        def render(t, index):
            def text_fn(spec, tt, active):
                if spec.key == "cam":
                    return "ERR42"
                return None

            def scale_fn(spec, active):
                if spec.key == "cam":
                    return spec.scale * 1.4
                return None

            return _with_hooks(
                clean_scene, t, index, text_fn=text_fn, scale_fn=scale_fn
            )

        samples = _drive(det, clean_scene, 12.0, 16.0, render=render)
        _assert_firing(samples, _aid(element.element_id, "text"), 12.2, 16.0)
        _assert_under(samples, _aid(element.element_id, "size"), 12.0, 16.0)

    def test_blink_and_text_are_independent(self, hud_template, clean_scene):
        """Existing-element blink and text changes log separately and do not block each other."""
        det = _fresh(hud_template)
        cam = _by_text(det, "CAM01")
        rec = _by_text(det, "REC")

        def render(t, index):
            def text_fn(spec, tt, active):
                if spec.key == "cam":
                    return "ERR42"
                return None

            def visible_fn(spec, tt, active):
                if spec.key == "rec":
                    return SyntheticVideo._square(tt, 6.0)
                return None

            return _with_hooks(
                clean_scene, t, index, text_fn=text_fn, visible_fn=visible_fn
            )

        opened, closed = _feed_aggregator(det, clean_scene, 12.0, 16.0, render=render)
        opened_ids = {aid for _, aid in opened}
        assert _aid(cam.element_id, "text") in opened_ids
        assert _aid(rec.element_id, "blink") in opened_ids
        text_events = [
            event for event in closed if event.anomaly_id == _aid(cam.element_id, "text")
        ]
        blink_events = [
            event for event in closed if event.anomaly_id == _aid(rec.element_id, "blink")
        ]
        assert text_events and blink_events

    def test_text_change_then_removal_opens_gone(self, hud_template, clean_scene):
        """Text changes, then the element is removed: text closes, missing/gone opens.

        When the label returns with the original text, text stays quiet.
        When it returns with different text, text fires again.
        """
        det = _fresh(hud_template)
        element = _by_text(det, "CAM01")
        text_aid = _aid(element.element_id, "text")
        gone_aid = _aid(element.element_id, "missing")

        def render(t, index):
            image = clean_scene.frame(t, index=index)
            if 12.0 <= t < 14.0:
                # Replace CAM01 with ERR42 in place.
                _paint(image, clean_scene.background, element.box, pad=8)
                SyntheticVideo._draw_text(
                    image, "ERR42", (14, 28), 1.0
                )
            elif 14.0 <= t < 18.0:
                _paint(image, clean_scene.background, element.box, pad=8)
            elif 18.0 <= t < 20.0:
                # Back with original text — text channel must stay under.
                pass
            elif 20.0 <= t < 22.0:
                _paint(image, clean_scene.background, element.box, pad=8)
                SyntheticVideo._draw_text(image, "ERR99", (14, 28), 1.0)
            return image

        opened, closed = _feed_aggregator(
            det, clean_scene, 12.0, 22.0, render=render, prime=2.5
        )
        # Text opens during the edit window.
        text_open_times = [t for t, aid in opened if aid == text_aid]
        gone_open_times = [t for t, aid in opened if aid == gone_aid]
        assert text_open_times and text_open_times[0] < 14.0
        assert gone_open_times and gone_open_times[0] >= 14.0

        # Text event must close before or when gone takes over (not stay open forever).
        text_closed = [event for event in closed if event.anomaly_id == text_aid]
        assert text_closed
        assert text_closed[0].end < 18.0

        # During absence, gone/missing is above; during original-text return, text under.
        # Re-drive intensities for precise checks.
        det2 = _fresh(hud_template)
        samples = _drive(det2, clean_scene, 12.0, 22.0, render=render, prime=2.5)
        _assert_firing(samples, text_aid, 12.2, 14.0)
        _assert_under(samples, text_aid, 14.5, 18.0)
        _assert_firing(samples, gone_aid, 14.0 + LATE, 18.0)
        _assert_under(samples, text_aid, 18.2, 20.0)
        _assert_under(samples, gone_aid, 18.2, 20.0)
        _assert_firing(samples, text_aid, 20.2, 22.0)
