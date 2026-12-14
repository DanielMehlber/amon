"""Tests for the report UI construction and the HTML archive export."""

import csv
import io
from pathlib import Path
import pytest
from PIL import Image, ImageDraw
from amon.runtime.db import Database
from amon.export.exporters import EXPORTERS, export_session
from amon.export.html_export import (
    _evidence_still_bytes,
    _marker_score,
    _resized_gif_bytes,
)


def _embedded_heights(html: str, mime: str) -> list:
    import base64
    import re

    heights = []
    for blob in re.findall(rf"data:{mime};base64,([A-Za-z0-9+/=]+)", html):
        image = Image.open(io.BytesIO(base64.b64decode(blob)))
        heights.append(image.height)
    return heights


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
        assert "class='facts'" in html
        assert "class='visual'" in html
        assert "intensity" in html
        assert "calibrated baseline" in html
        assert "threshold (baseline+tolerance)" in html
        assert "suppressed by other anomalies" in html
        assert "page-break-inside" in html
        assert Path(out).stat().st_size > 10_000
        assert "<script" not in html.lower()
        assert _embedded_heights(html, "image/gif")
        assert max(_embedded_heights(html, "image/gif")) <= 400
        assert max(_embedded_heights(html, "image/png")) <= 400

    def test_small_html_uses_a_still_instead_of_a_gif(self, session_data, tmp_path):
        """Small HTML keeps a marked frame and does not embed a GIF."""
        config, session_id, _ = session_data
        out = export_session(
            config, session_id, "html-small", str(tmp_path / "report.small.html")
        )
        html = Path(out).read_text(encoding="utf-8", errors="ignore")
        assert "image/gif" not in html
        assert "image/png" in html
        assert max(_embedded_heights(html, "image/png")) <= 400

    def test_small_html_default_name(self, session_data):
        """The small archive does not overwrite the full HTML export."""
        config, session_id, _ = session_data
        out = export_session(config, session_id, "html-small")
        assert Path(out).name.endswith(".small.html")
        assert Path(out).exists()

    def test_default_output_location(self, session_data):
        """Asserts the default export path is under data_dir/exports and exists."""
        config, session_id, _ = session_data
        out = export_session(config, session_id)
        assert Path(out).exists()
        assert Path(out).parent == Path(config["data_dir"]) / "exports"


def test_still_uses_the_frame_where_the_marker_is_active(tmp_path):
    """The small-export still is a frame that actually carries the red marker."""
    frames = []
    for index in range(5):
        image = Image.new("RGB", (80, 60), (20, 20, 20))
        if index == 3:
            ImageDraw.Draw(image).rectangle((8, 8, 50, 40), outline=(255, 0, 0), width=3)
        frames.append(image)
    path = tmp_path / "clip.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=80, loop=0)
    still = Image.open(io.BytesIO(_evidence_still_bytes(path)))
    assert still.size == (80, 60)
    assert _marker_score(still) > 12


def test_tall_gif_export_is_capped_at_400px(tmp_path):
    """A GIF taller than 400 px is scaled down, keeping its aspect ratio."""
    image = Image.new("RGB", (100, 800), (30, 30, 30))
    path = tmp_path / "tall.gif"
    image.save(path, format="GIF")
    exported = Image.open(io.BytesIO(_resized_gif_bytes(path)))
    assert exported.height == 400
    assert exported.width == 50


def test_export_menu_offers_small_and_full_html():
    """The two HTML archives are distinct formats with the names shown in the UI."""
    assert EXPORTERS["html-small"].label == "Small HTML (no GIFs)"
    assert EXPORTERS["html"].label == "Full HTML (with GIFs)"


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

    def test_event_catalog_is_lazy(self, session_data):
        """Asserts the catalogue lists all events as collapsed skeleton cards."""
        import panel as pn

        from amon.ui.report import _event_catalog, _event_summary, events_tab
        from amon.util.timefmt import format_offset_wall_time, monitoring_offset

        config, session_id, db = session_data
        events = db.list_events(session_id)
        session = db.get_session(session_id)
        calibration = float(session.get("calibration_seconds") or 0.0)

        label = _event_summary(events[0], session["started_at"], calibration)
        assert (
            f"{monitoring_offset(events[0]['start'], calibration):.1f}s" in label
        )
        assert format_offset_wall_time(session["started_at"], events[0]["start"]) in label
        assert format_offset_wall_time(session["started_at"], events[0]["end"]) in label

        catalogue = _event_catalog(
            events,
            session["started_at"],
            calibration,
            config=config,
            session_id=session_id,
        )
        # Page scrolls; catalogue itself is not a fixed-height nested scroller.
        assert catalogue.height is None
        assert catalogue.scroll is False
        # header markdown + card list
        card_list = catalogue[1]
        assert len(card_list) == len(events)
        from amon.ui.report import LazyAnomalyCard

        assert all(isinstance(card, LazyAnomalyCard) for card in card_list)
        assert all(card.collapsed for card in card_list)
        # Collapsed headers stay dark text, not the red plot accent.
        assert card_list[0][0].styles["color"] == "#212121"
        # Bodies stay skeletons until opened — no eager Image panes.
        for card in card_list:
            assert not any(isinstance(pane, pn.pane.Image) for pane in card.select())

        tab = events_tab(
            config,
            session_id,
            events,
            session["started_at"],
            calibration,
        )
        # Catalogue only — no CSV export button or filter widgets on this tab.
        assert not any(
            isinstance(widget, pn.widgets.Button)
            and "csv" in (getattr(widget, "name", "") or "").lower()
            for widget in tab.select()
        )
        assert not any(
            isinstance(widget, (pn.widgets.TextInput, pn.widgets.MultiChoice, pn.widgets.FloatSlider))
            for widget in tab.select()
        )

    def test_expanded_plot_uses_measured_series(self, session_data):
        """Plots the live measurement against the calibrated value ± tolerance."""
        import panel as pn

        from amon.ui.plots import intensity_figure, measurement_plot
        from amon.ui.report import event_detail
        from amon.util.timefmt import monitoring_offset

        config, session_id, db = session_data
        del config
        session = db.get_session(session_id)
        calibration = db.get_calibration(session_id)
        events = db.list_events(session_id)
        assert events
        calib_s = float(session.get("calibration_seconds") or 0.0)

        saw_contrast = False
        saw_noise = False
        for event in events:
            block = (event.get("metadata") or {}).get("measurement") or {}
            assert "baseline" in block and "tolerance" in block
            assert len(block["timeline"]) >= 2
            levels = measurement_plot(event, calib_s)
            assert levels is not None
            sign = 1.0 if levels["threshold"] >= block["baseline"] else -1.0
            assert levels["baseline"] == pytest.approx(block["baseline"])
            assert levels["threshold"] == pytest.approx(
                block["baseline"] + sign * block["tolerance"]
            )
            fig = intensity_figure(
                event,
                calibration_seconds=calib_s,
                calibration=calibration,
            )
            legend = next(obj for obj in fig.above if obj.__class__.__name__ == "Legend")
            labels = [item.label.value for item in legend.items]
            assert labels[0] == "intensity"
            assert labels[-2:] == [
                "calibrated baseline",
                "threshold (baseline+tolerance)",
            ]
            stored_spans = (event.get("metadata") or {}).get("suppressed") or []
            if stored_spans:
                assert "suppressed by other anomalies" in labels
            series = next(
                item.renderers[0].data_source.data
                for item in legend.items
                if item.label.value == "intensity"
            )
            assert min(series["x"]) < levels["start"]
            spans = [
                obj.location for obj in fig.center if obj.__class__.__name__ == "Span"
            ]
            assert sorted(spans) == pytest.approx([levels["start"], levels["end"]])
            inside = [
                y
                for x, y in zip(series["x"], series["y"])
                if levels["start"] - 1e-6 <= x <= levels["end"] + 1e-6
            ]
            assert inside
            if levels["threshold"] >= levels["baseline"]:
                assert max(inside) >= levels["threshold"] - 1e-3
            else:
                assert min(inside) <= levels["threshold"] + 1e-3

            if event["anomaly_id"] == "temporal/contrast":
                saw_contrast = True
                assert levels["baseline"] == pytest.approx(
                    event["metadata"]["baseline_std"], abs=0.02
                )
                assert levels["baseline"] > 5
                assert max(series["y"]) > 5
                assert levels["threshold"] < levels["baseline"]
                assert max(series["x"]) > levels["end"]
            if event["anomaly_id"] == "temporal/noise":
                saw_noise = True
                assert levels["baseline"] > 0.2
                assert levels["threshold"] > levels["baseline"]
                assert max(series["x"]) > levels["end"]

        assert saw_contrast and saw_noise
        carry = [
            event
            for event in events
            if event["anomaly_id"] in {"hud/cam01/text", "spatial/distortion"}
            and any(
                span["end"] <= event["start"] + 1e-3
                for span in (event.get("metadata") or {}).get("suppressed") or []
            )
        ]
        assert carry, "a text or spatial event should keep its pre-open suppression span"
        carried = carry[0]
        carried_fig = intensity_figure(carried, calibration_seconds=calib_s)
        carried_legend = next(
            obj for obj in carried_fig.above if obj.__class__.__name__ == "Legend"
        )
        dashed = next(
            item.renderers[0]
            for item in carried_legend.items
            if item.label.value == "suppressed by other anomalies"
        )
        assert dashed.glyph.line_dash != "solid"
        dash_x = [
            x
            for x in dashed.data_source.data["x"]
            if x == x  # drop NaN breaks
        ]
        start_x = monitoring_offset(carried["start"], calib_s)
        assert min(dash_x) < start_x

        sample = next(
            event for event in events if event["anomaly_id"] == "temporal/noise"
        )
        detail = event_detail(sample, session["started_at"], calib_s, calibration)
        plots = [pane for pane in detail.select() if isinstance(pane, pn.pane.Bokeh)]
        images = [pane for pane in detail.select() if isinstance(pane, pn.pane.Image)]
        assert len(plots) == 1
        assert plots[0].sizing_mode == "stretch_width"
        assert plots[0].object.sizing_mode == "stretch_width"
        assert images and images[0].width == 480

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
