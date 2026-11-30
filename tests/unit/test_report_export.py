"""Tests for the report UI construction and the HTML archive export."""

import csv
from pathlib import Path
import pytest
from amon.runtime.db import Database
from amon.export.exporters import EXPORTERS, export_session

@pytest.fixture
def session_data(completed_session):
    config, session_id = completed_session
    db = Database(Path(config["data_dir"]) / "amon.sqlite")
    yield config, session_id, db
    db.close()

class TestHtmlExport:
    def test_export_produces_standalone_archive(self, session_data, tmp_path):
        """Asserts HTML export embeds session metadata, events, and images without scripts."""
        config, session_id, db = session_data
        out = export_session(config, session_id, "html", str(tmp_path / "report.html"))
        html = Path(out).read_text(encoding="utf-8", errors="ignore")
        session = db.get_session(session_id)

        assert html.startswith("<!DOCTYPE html>")
        for event in db.list_events(session_id):
            assert event["anomaly_id"] in html
        assert "data:image" in html
        assert "Started:" in html
        assert session["id"] in html
        from amon.util.timefmt import format_offset_wall_time, monitoring_offset

        first = db.list_events(session_id)[0]
        calibration = float(session.get("calibration_seconds") or 0.0)
        assert (
            f"{monitoring_offset(first['start'], calibration):.2f}s" in html
        )
        assert format_offset_wall_time(session["started_at"], first["start"]) in html
        assert format_offset_wall_time(session["started_at"], first["end"]) in html
        assert session["calibration_seconds"] == pytest.approx(
            config["calibration"]["duration_seconds"]
        )
        assert "Frame size:" in html
        assert "320×240" in html
        assert "FPS:" in html
        assert Path(out).stat().st_size > 10_000
        assert "<script" not in html.lower()

    def test_default_output_location(self, session_data):
        """Asserts the default export path is under data_dir/exports and exists."""
        config, session_id, _ = session_data
        out = export_session(config, session_id)
        assert Path(out).exists()
        assert Path(out).parent == Path(config["data_dir"]) / "exports"

class TestCsvExport:
    def test_export_produces_analyzable_table(self, session_data, tmp_path):
        """Asserts CSV rows match DB events with expected timing and status columns."""
        config, session_id, db = session_data
        out = export_session(config, session_id, "csv", str(tmp_path / "events.csv"))
        rows = list(csv.DictReader(Path(out).read_text(encoding="utf-8").splitlines()))
        events = db.list_events(session_id)

        assert len(rows) == len(events)
        assert rows[0]["anomaly_id"] == events[0]["anomaly_id"]
        assert rows[0]["status"] == "completed"
        from amon.util.timefmt import monitoring_offset

        session = db.get_session(session_id)
        calibration = float(session.get("calibration_seconds") or 0.0)
        assert float(rows[0]["start_s"]) == pytest.approx(
            monitoring_offset(events[0]["start"], calibration), abs=0.001
        )
        assert rows[0]["start_time"]
        assert float(rows[0]["duration_s"]) == pytest.approx(events[0]["duration"], abs=0.001)

class TestReportUi:
    def test_calibration_frame_meta(self):
        """Asserts frame meta prefers annotation size/fps and falls back to session fps."""
        from amon.ui.report import _calibration_frame_meta

        meta = _calibration_frame_meta(
            {"annotations": {"frame": {"width": 640, "height": 360, "fps": 25.0}}},
            {"fps": 30.0},
        )
        assert "640×360" in meta
        assert "25" in meta

        meta_fallback = _calibration_frame_meta(
            {"annotations": {}},
            {"fps": 30.0},
        )
        assert "Frame size" not in meta_fallback
        assert "30" in meta_fallback

    def test_session_view_has_tabs(self, session_data):
        """Asserts the session view exposes Anomalies, Calibration, and Export tabs."""
        from amon.ui.report import session_view

        config, session_id, _ = session_data
        view = session_view(config, session_id)
        tabs = view[1]
        assert [name for name, _ in zip(tabs._names, tabs)] == [
            "Anomalies",
            "Calibration",
            "Export",
        ]

    def test_event_filter_and_catalog(self, session_data):
        """Asserts event filtering keeps matching ids and the catalog has fixed height."""
        from amon.ui.report import _filter_events, _event_catalog, _event_summary
        from amon.util.timefmt import format_offset_wall_time, monitoring_offset

        config, session_id, db = session_data
        events = db.list_events(session_id)
        session = db.get_session(session_id)
        filtered = _filter_events(
            events, "flicker", [], 0.0, "Start time (earliest first)"
        )
        assert filtered and all("flicker" in e["anomaly_id"] for e in filtered)

        calibration = float(session.get("calibration_seconds") or 0.0)
        label = _event_summary(events[0], session["started_at"], calibration)
        assert (
            f"{monitoring_offset(events[0]['start'], calibration):.1f}s" in label
        )
        assert format_offset_wall_time(session["started_at"], events[0]["start"]) in label
        assert format_offset_wall_time(session["started_at"], events[0]["end"]) in label

        catalogue = _event_catalog(
            events,
            "",
            [],
            0.0,
            "Start time (earliest first)",
            session["started_at"],
            calibration,
        )
        assert catalogue.height == 680

    def test_empty_database_shows_message(self, tmp_path):
        """Asserts build_app still returns a template when the database is empty."""
        from amon.config import merge_defaults
        from amon.ui.report import build_app

        config = merge_defaults({"data_dir": str(tmp_path)})
        template = build_app(config)
        assert template is not None

class TestOfflinePanel:
    def test_websocket_origins_for_loopback(self):
        """Asserts loopback hosts get localhost/127 aliases, overrides, and wildcard bind."""
        from amon.ui.panel_offline import websocket_origins

        assert set(websocket_origins("127.0.0.1", 5006)) == {
            "localhost:5006",
            "127.0.0.1:5006",
        }
        assert set(websocket_origins("localhost", 5006)) == {
            "localhost:5006",
            "127.0.0.1:5006",
        }
        assert websocket_origins("127.0.0.1", 5006, ["host:1234"]) == ["host:1234"]
        assert websocket_origins("0.0.0.0", 5006) == ["*"]

    def test_offline_config_forces_local_resources(self, monkeypatch):
        """Asserts offline mode forces server resources and rejects CDN asset URLs."""
        monkeypatch.setenv("BOKEH_RESOURCES", "cdn")

        import amon.ui.panel_offline as panel_offline

        panel_offline._CONFIGURED = False
        panel_offline.configure_offline_panel({"offline": True})

        from bokeh.settings import settings
        from panel.theme.bootstrap import Bootstrap

        assert settings.resources() == "server"
        res = Bootstrap().resolve_resources(cdn=False)
        for url in list(res["css"].values()) + list(res["js"].values()):
            assert not url.startswith(("http://", "https://", "//"))
            assert "jsdelivr" not in url

    def test_served_html_has_no_jsdelivr(self, session_data, monkeypatch):
        """Asserts a live-served report page has no CDN or remote script hosts."""
        import socket
        import threading
        import time
        import urllib.error
        import urllib.request

        import panel as pn

        from amon.ui.panel_offline import assert_offline_html, websocket_origins
        from amon.ui.report import build_app

        monkeypatch.setenv("BOKEH_RESOURCES", "cdn")
        # Proxies on isolated machines often return HTTP 403 for urllib→localhost.
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
        monkeypatch.delenv("HTTP_PROXY", raising=False)
        monkeypatch.delenv("HTTPS_PROXY", raising=False)
        monkeypatch.delenv("http_proxy", raising=False)
        monkeypatch.delenv("https_proxy", raising=False)

        config, _, _ = session_data
        address = "127.0.0.1"
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((address, 0))
            port = sock.getsockname()[1]

        threading.Thread(
            target=lambda: pn.serve(
                lambda: build_app(config),
                port=port,
                show=False,
                threaded=True,
                address=address,
                websocket_origin=websocket_origins(address, port),
            ),
            daemon=True,
        ).start()

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request(
            f"http://{address}:{port}/",
            headers={
                "User-Agent": "amon-tests/1.0",
                "Accept": "text/html",
            },
        )
        html = None
        last_error = None
        for _ in range(40):
            try:
                with opener.open(request, timeout=2) as response:
                    html = response.read().decode()
                break
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
                last_error = exc
                time.sleep(0.25)
        assert html is not None, f"report server did not become ready: {last_error}"

        assert_offline_html(html)
        assert "jsdelivr" not in html
        assert "googleapis" not in html
        assert "cdn.bokeh.org" not in html
        assert "cdn.holoviz.org" not in html
