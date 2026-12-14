"""Report app shell: session selector, tabs, serve entrypoint."""

from __future__ import annotations

from pathlib import Path

import panel as pn

from amon.runtime.db import Database
from amon.ui.panel_offline import (
    configure_offline_panel,
    websocket_origins,
    widget_caption,
)
from amon.ui.report.calibration import calibration_tab
from amon.ui.report.catalogue import events_tab
from amon.ui.report.export_panel import export_tab
from amon.ui.report.theme import ACCENT, ACCENT_DARK, PENDING_CSS, REPORT_TITLE
from amon.util.timefmt import format_wall_time

def _session_label(session: dict) -> str:
    status = "" if session["status"] == "completed" else f" [{session['status']}]"
    started = format_wall_time(session["started_at"])
    name = session["name"]
    if name and name != session["id"]:
        return f"{session['id']} ({name}) · {started}{status}"
    return f"{session['id']} · {started}{status}"


def session_view(config: dict, session_id: str) -> pn.Column:
    """The full report for a single session."""
    db = Database(Path(config["data_dir"]) / "amon.sqlite")
    try:
        session = db.get_session(session_id)
        events = db.list_events(session_id)
        calibration = db.get_calibration(session_id)
    finally:
        db.close()

    status_color = ACCENT if session["status"] == "running" else "#2e7d32"
    finished = ""
    if session.get("finished_at"):
        finished = f" · finished {format_wall_time(session['finished_at'])}"
    ongoing = sum(1 for event in events if event.get("status") == "ongoing")
    ongoing_bit = f" · **{ongoing}** ongoing" if ongoing else ""
    header = pn.pane.Markdown(
        f"## {session['id']}\n"
        f"**Started** {format_wall_time(session['started_at'])}{finished}  \n"
        f"<span style='color:{status_color};font-weight:600'>{session['status'].upper()}</span>"
        f" · **{len(events)}** anomalies{ongoing_bit} · source `{session['source']}`"
        + (
            f" · config `{session['name']}`"
            if session.get("name") and session["name"] != session["id"]
            else ""
        ),
        stylesheets=[PENDING_CSS],
    )
    body = pn.Tabs(
        (
            "Anomalies",
            (
                events_tab(
                    config,
                    session_id,
                    events,
                    session.get("started_at"),
                    float(session.get("calibration_seconds") or 0.0),
                    calibration=calibration,
                )
                if events
                else pn.pane.Markdown("*No anomalies recorded.*")
            ),
        ),
        ("Calibration", calibration_tab(calibration, session)),
        ("Export", export_tab(config, session_id)),
        tabs_location="above",
        sizing_mode="stretch_width",
    )
    return pn.Column(header, body, sizing_mode="stretch_width")


def build_app(config: dict):
    """Assemble the report application (a Panel template)."""
    configure_offline_panel(config.get("report"))
    db = Database(Path(config["data_dir"]) / "amon.sqlite")
    try:
        sessions = db.list_sessions()
    finally:
        db.close()

    template = pn.template.BootstrapTemplate(
        title=REPORT_TITLE,
        theme="default",
        header_background=ACCENT_DARK,
    )
    template.config.raw_css.append(
        f"""
        .bk-btn.bk-btn-primary {{
            background-color: {ACCENT};
            border-color: {ACCENT_DARK};
        }}
        .bk-btn.bk-btn-primary:hover {{
            background-color: {ACCENT_DARK};
        }}
    """
    )
    if not sessions:
        template.main.append(pn.pane.Markdown("## No monitoring sessions found."))
        return template

    options = {_session_label(s): s["id"] for s in sessions}
    session_select = pn.widgets.Select(
        **widget_caption("Monitoring session"), options=options, width=400
    )
    template.main.append(
        pn.Column(
            pn.Row(session_select, sizing_mode="stretch_width"),
            pn.bind(lambda sid: session_view(config, sid), session_select),
            sizing_mode="stretch_width",
        )
    )
    return template


def serve(config: dict) -> None:
    """Launch the report UI in the browser (blocks until stopped)."""
    report = config["report"]
    configure_offline_panel(report)
    port = int(report["port"])
    address = report.get("address", "127.0.0.1")
    pn.serve(
        lambda: build_app(config),
        port=port,
        address=address,
        show=True,
        websocket_origin=websocket_origins(
            address, port, report.get("websocket_origin")
        ),
    )
