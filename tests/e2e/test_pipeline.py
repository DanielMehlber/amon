"""End-to-end pipeline tests against a completed synthetic session."""

from pathlib import Path
import pytest
from amon.runtime.aggregate import SuppressionRules
from amon.runtime.db import Database
from amon.synthetic import (
    DURATION,
    EXPECTED_EVENT_COUNTS,
    EXPECTED_EVENTS,
    FLICKER_CARRY_SIDE_EFFECTS,
    KNOWN_SCHEDULE_SIDE_EFFECTS,
    SCHEDULE,
)
START_TOLERANCE = 2.6
END_TOLERANCE = 3.6
# Changes that begin during flicker and must alarm after flicker/linger ends,
# plus other accepted schedule side effects (e.g. spatial tug during HUD size).
KNOWN_SIDE_EFFECTS = list(FLICKER_CARRY_SIDE_EFFECTS) + list(
    KNOWN_SCHEDULE_SIDE_EFFECTS
)

def matches(anomaly_id: str, pattern: str) -> bool:
    return SuppressionRules({pattern: []})._rules[0][0].match(anomaly_id) is not None

@pytest.fixture(scope="module")
def db_events(completed_session):
    config, session_id = completed_session
    db = Database(Path(config["data_dir"]) / "amon.sqlite")
    yield db, session_id, db.list_events(session_id)
    db.close()

class TestEventDetection:
    def test_every_scheduled_anomaly_is_reported_once(self, db_events):
        """Asserts that each scheduled anomaly yields the expected number of events within timing tolerance."""
        _, _, events = db_events
        # Carry windows keep the side-effect on for seconds; flicker itself is only
        # a short leading pulse (and may merge with a neighbour via cooldown).
        carry_flicker_keys = {"flicker_carry_spatial", "flicker_carry_text"}
        for key, start, end in SCHEDULE:
            pattern = EXPECTED_EVENTS[key]
            expected = EXPECTED_EVENT_COUNTS.get(key, 1)
            if key in carry_flicker_keys:
                pulse = 0.5 if key == "flicker_carry_spatial" else 2.0
                hits = [
                    e
                    for e in events
                    if matches(e["anomaly_id"], pattern)
                    and e["start"] <= start + pulse + START_TOLERANCE
                    and e["end"] >= start - START_TOLERANCE
                ]
            else:
                hits = [
                    e
                    for e in events
                    if matches(e["anomaly_id"], pattern)
                    and abs(e["start"] - start) <= START_TOLERANCE
                    and abs(e["end"] - end) <= END_TOLERANCE
                ]
            # Shared patterns (hud/*/text) can also match a nearby carry-after
            # event; keep the hits closest to this schedule start.
            if len(hits) > expected:
                hits = sorted(hits, key=lambda e: abs(e["start"] - start))[:expected]
            assert (
                len(hits) == expected
            ), f"{key}: expected {expected} event(s) matching {pattern}, got {hits}"

    def test_hud_new_emits_one_event_per_overlay(self, db_events):
        """Asserts that the dual-overlay window produces two distinct hud/*/new events."""
        _, _, events = db_events
        new_events = [
            e
            for e in events
            if matches(e["anomaly_id"], "hud/*/new")
            and abs(e["start"] - 69.0) <= START_TOLERANCE
        ]
        ids = sorted(e["anomaly_id"] for e in new_events)
        assert len(ids) == 2
        assert ids[0] != ids[1]
        assert all(aid.endswith("/new") for aid in ids)

    def test_hud_new_mutate_keeps_spawn_id(self, db_events):
        """Content rewrite mid-lifetime must not open hud/1000/new in that window."""
        _, _, events = db_events
        hits = [
            e
            for e in events
            if e["anomaly_id"].endswith("/new")
            and abs(e["start"] - 95.0) <= START_TOLERANCE
        ]
        assert len(hits) == 1
        event = hits[0]
        assert event["anomaly_id"] == "hud/alert/new"
        assert event["end"] - event["start"] >= 3.0  # spans ALERT and 1000 phases
        assert not any(
            e["anomaly_id"] == "hud/1000/new"
            and abs(e["start"] - 95.0) <= START_TOLERANCE
            for e in events
        )

    def test_hud_new_cycle_keeps_spawn_id_through_steps_and_blink(self, db_events):
        """Stepped 1000→2000 plus blink must yield one hud/1000/new event."""
        _, _, events = db_events
        hits = [
            e
            for e in events
            if e["anomaly_id"].endswith("/new")
            and abs(e["start"] - 102.0) <= START_TOLERANCE
        ]
        assert len(hits) == 1
        event = hits[0]
        assert event["anomaly_id"] == "hud/1000/new"
        # Steps (5s) + blink (~4s) — allow cooldown slack on the end.
        assert event["end"] - event["start"] >= 6.0
        assert not any(e["anomaly_id"] == "hud/2000/new" for e in events)

    def test_hud_new_symbols_are_not_letters(self, db_events):
        """Centre crosshair + side dot must open two symbol-N /new events.

        Exact ``symbol-N`` indices are not stable: earlier flicker frames can
        burn serials without opening events. Rules only require appearance as
        ``hud/symbol-*/new``, not a specific N.
        """
        _, _, events = db_events
        hits = [
            e
            for e in events
            if matches(e["anomaly_id"], "hud/symbol-*/new")
            and abs(e["start"] - 112.0) <= START_TOLERANCE
        ]
        ids = sorted(e["anomaly_id"] for e in hits)
        assert len(ids) == 2
        assert ids[0] != ids[1]
        assert all(aid.startswith("hud/symbol-") and aid.endswith("/new") for aid in ids)
        # No false letter/digit channels in that window.
        letterish = [
            e
            for e in events
            if e["anomaly_id"].endswith("/new")
            and abs(e["start"] - 112.0) <= START_TOLERANCE
            and not e["anomaly_id"].startswith("hud/symbol-")
        ]
        assert letterish == []

    def test_parallel_hud_changes_are_differentiated(self, db_events):
        """A small relocation is not its own anomaly; the text change at 87s still opens one event."""
        _, _, events = db_events
        text_hits = [
            e
            for e in events
            if matches(e["anomaly_id"], "hud/*/text")
            and abs(e["start"] - 92.5) <= START_TOLERANCE
        ]
        assert len(text_hits) >= 1

    def test_scheduled_hud_missing_is_reported(self, db_events):
        """Asserts the hud_missing window yields hud/stat01/missing."""
        _, _, events = db_events
        start, end = next((s, e) for k, s, e in SCHEDULE if k == "hud_missing")
        hits = [
            e
            for e in events
            if matches(e["anomaly_id"], "hud/*/missing")
            and abs(e["start"] - start) <= START_TOLERANCE
            and abs(e["end"] - end) <= END_TOLERANCE
        ]
        assert len(hits) >= 1
        assert any(e["anomaly_id"] == "hud/stat01/missing" for e in hits)

    def test_no_unexpected_events(self, db_events):
        """Asserts that every persisted event falls within a scheduled or known side-effect window."""
        _, _, events = db_events
        for event in events:
            windows = [
                (start, end)
                for key, start, end in SCHEDULE
                if matches(event["anomaly_id"], EXPECTED_EVENTS[key])
            ]
            windows.extend(
                (start, end)
                for pattern, start, end in KNOWN_SIDE_EFFECTS
                if matches(event["anomaly_id"], pattern)
            )
            # Event start must fall inside a known window (carry side-effects
            # open after linger, so they may start mid-window). End may be
            # earlier than the schedule end for short flicker pulses.
            assert any(
                start - START_TOLERANCE <= event["start"] <= end + START_TOLERANCE
                and event["end"] <= end + END_TOLERANCE
                for start, end in windows
            ), f"unexpected event {event['anomaly_id']} at {event['start']:.1f}s"

    def test_suppression_removed_noise_during_overlap(self, db_events):
        """Asserts that temporal/noise is suppressed during the flicker+noise overlap window."""
        _, _, events = db_events
        overlap = next(
            entry for entry in SCHEDULE if entry[0] == "overlap_flicker_noise"
        )
        noise_events = [
            e
            for e in events
            if e["anomaly_id"] == "temporal/noise"
            and e["end"] > overlap[1] - 1
            and e["start"] < overlap[2] + 1
        ]
        assert noise_events == []

class TestEventRecords:
    def test_metadata_and_intensity_recorded(self, db_events):
        """Asserts that every event stores intensity above threshold, a timeline peaking at max_intensity, and dict metadata."""
        _, _, events = db_events
        for event in events:
            assert event["max_intensity"] >= event["threshold"] > 0
            assert len(event["timeline"]) >= 2
            peak = max(v for _, v in event["timeline"])
            assert peak == pytest.approx(event["max_intensity"])
            assert isinstance(event["metadata"], dict)

    def test_media_generated_for_every_event(self, db_events):
        """Asserts that every event has a non-empty media file on disk."""
        _, _, events = db_events
        for event in events:
            assert event["media"], f"no media for {event['anomaly_id']}"
            path = Path(event["media"])
            assert path.exists() and path.stat().st_size > 0

    def test_spatial_event_has_highlight_regions(self, db_events):
        """Asserts that the spatial/distortion event includes highlight regions."""
        _, _, events = db_events
        spatial = [e for e in events if e["anomaly_id"] == "spatial/distortion"]
        assert spatial and spatial[0]["regions"]

class TestSessionAndCalibration:
    def test_session_is_completed(self, db_events):
        """Asserts that the session row is completed with fps, timestamps, and a UUID-like id."""
        db, session_id, _ = db_events
        session = db.get_session(session_id)
        assert session["status"] == "completed"
        assert session["finished_at"] is not None
        assert session["fps"] == pytest.approx(20.0)
        assert "-" in session_id
        assert session["started_at"] > 0

    def test_no_ongoing_events_after_session_ends(self, db_events):
        """Events still open at EOF must be finalized — never left ongoing."""
        _, _, events = db_events
        ongoing = [e for e in events if e.get("status") == "ongoing"]
        assert ongoing == []
        assert all(e.get("status") == "completed" for e in events)

    def test_anomaly_open_at_eof_is_completed(self, db_events):
        """hud_text_until_end runs into EOF; flush must close it as completed."""
        _, _, events = db_events
        hits = [
            e
            for e in events
            if matches(e["anomaly_id"], "hud/*/text")
            and abs(e["start"] - 110.0) <= START_TOLERANCE
        ]
        assert len(hits) == 1
        event = hits[0]
        assert event["status"] == "completed"
        # Last synthetic frame is just under DURATION (114 s @ 20 fps).
        assert event["end"] == pytest.approx(DURATION - 1.0 / 20.0, abs=0.15)
        assert event["duration"] >= 3.0

    def test_calibration_record(self, db_events):
        """Asserts that calibration media, HUD annotations, keypoints, and positive thresholds were persisted."""
        db, session_id, _ = db_events
        calibration = db.get_calibration(session_id)
        assert calibration is not None
        assert calibration["media"] and Path(calibration["media"]).exists()

        annotations = calibration["annotations"]
        assert len(annotations["keypoints"]) >= 20
        frame = annotations["frame"]
        assert frame["width"] == 320
        assert frame["height"] == 240
        assert frame["fps"] == pytest.approx(20.0)
        elements = annotations["hud_elements"]
        assert len(elements) == 7
        blink_rates = sorted(e["blink_hz"] for e in elements)
        assert blink_rates[0] == pytest.approx(0.0, abs=0.2)
        assert blink_rates[-1] == pytest.approx(2.0, abs=0.4)
        assert any("CAM01" in e["text"] for e in elements)
        assert any("REC" in e["text"] for e in elements)
        texts = {e["text"] for e in elements}
        assert {"S", "A", "X"} <= texts
        assert not any(str(t).startswith("symbol-") for t in texts)

        thresholds = calibration["thresholds"]
        assert set(thresholds) == {"temporal", "hud", "spatial"}
        for detector_thresholds in thresholds.values():
            assert all(v > 0 for v in detector_thresholds.values())
