"""Unit tests for ongoing / completed event persistence."""

from amon.runtime.db import EVENT_STATUS_COMPLETED, EVENT_STATUS_ONGOING, Database
from amon.model import AnomalyEvent


def _event(aid: str = "hud/cam/text", start: float = 1.0, end: float = 1.5) -> AnomalyEvent:
    return AnomalyEvent(
        anomaly_id=aid,
        detector="hud",
        start=start,
        end=end,
        max_intensity=0.9,
        threshold=0.3,
        timeline=[(start, 0.9)],
        metadata={"text": "CAM01"},
        regions=[[1, 2, 3, 4]],
    )


class TestOngoingEvents:
    def test_upsert_then_complete(self, tmp_path):
        """Asserts upsert creates an ongoing row that complete_event finalizes in place."""
        db = Database(tmp_path / "amon.sqlite")
        db.create_session("s1", "test", "file", 10.0)

        event = _event(end=1.2)
        row_id = db.upsert_ongoing_event("s1", event)
        rows = db.list_events("s1")
        assert len(rows) == 1
        assert rows[0]["status"] == EVENT_STATUS_ONGOING
        assert rows[0]["id"] == row_id
        assert rows[0]["media"] is None

        event.end = 4.0
        event.max_intensity = 1.2
        event.timeline.append((4.0, 1.2))
        completed_id = db.complete_event("s1", event, media="/tmp/x.gif")
        assert completed_id == row_id
        rows = db.list_events("s1")
        assert len(rows) == 1
        assert rows[0]["status"] == EVENT_STATUS_COMPLETED
        assert rows[0]["end"] == 4.0
        assert rows[0]["media"] == "/tmp/x.gif"
        db.close()

    def test_discard_removes_ongoing(self, tmp_path):
        """Asserts discard_ongoing_event removes the provisional row."""
        db = Database(tmp_path / "amon.sqlite")
        db.create_session("s1", "test", "file", 10.0)
        db.upsert_ongoing_event("s1", _event())
        db.discard_ongoing_event("s1", "hud/cam/text")
        assert db.list_events("s1") == []
        db.close()

    def test_one_ongoing_per_anomaly(self, tmp_path):
        """Asserts repeated upserts for the same anomaly_id reuse one ongoing row."""
        db = Database(tmp_path / "amon.sqlite")
        db.create_session("s1", "test", "file", 10.0)
        first = db.upsert_ongoing_event("s1", _event(end=1.0))
        second = db.upsert_ongoing_event("s1", _event(end=2.5))
        assert first == second
        rows = db.list_events("s1")
        assert len(rows) == 1
        assert rows[0]["end"] == 2.5
        db.close()

class TestOngoingPersistenceExtras:
    def test_finalize_lingering_ongoing(self, tmp_path):
        """Asserts finalize_lingering_ongoing completes leftover ongoing rows once."""
        db = Database(tmp_path / "amon.sqlite")
        db.create_session("s1", "n", "src", 20.0)
        db.upsert_ongoing_event("s1", _event(end=3.0))
        assert db.finalize_lingering_ongoing("s1") == 1
        assert db.finalize_lingering_ongoing("s1") == 0
        rows = db.list_events("s1")
        assert len(rows) == 1
        assert rows[0]["status"] == EVENT_STATUS_COMPLETED
        db.close()

