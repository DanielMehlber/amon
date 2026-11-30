"""Regression: legacy session DBs gain an ongoing status column on open."""

import sqlite3

from amon.runtime.db import Database


class TestLegacyDbMigrate:
    def test_migrate_adds_status_to_legacy_db(self, tmp_path):
        """Asserts opening a pre-status schema adds the events.status column."""
        path = tmp_path / "legacy.sqlite"
        conn = sqlite3.connect(str(path))
        conn.executescript(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY, name TEXT, started_at REAL,
                finished_at REAL, source TEXT, fps REAL, status TEXT
            );
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT, anomaly_id TEXT, detector TEXT,
                start REAL, end REAL, duration REAL, max_intensity REAL,
                threshold REAL, timeline TEXT, metadata TEXT, regions TEXT, media TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO sessions VALUES ('s1','n',1,NULL,'f',10,'running')"
        )
        conn.commit()
        conn.close()

        db = Database(path)
        event_columns = {
            row[1] for row in db._conn.execute("PRAGMA table_info(events)")
        }
        session_columns = {
            row[1] for row in db._conn.execute("PRAGMA table_info(sessions)")
        }
        assert "status" in event_columns
        assert "calibration_seconds" in session_columns
        db.close()
