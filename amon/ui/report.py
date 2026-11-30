"""Browser-based reporting interface built with Panel (white theme).

Layout: a session selector at the top, below it three tabs -

- **Events**: filterable, scrollable catalogue of collapsible anomaly cards
  (summary visible when collapsed, full detail when expanded).
- **Calibration**: annotated calibration media, HUD element cards, thresholds.
- **Export**: one-click export to the formats registered in
  :mod:`amon.export.exporters`.

All widgets are Panel components; no HTML is written by hand.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

import panel as pn

from amon.runtime.db import Database
from amon.ui.panel_offline import (
    button_style,
    configure_offline_panel,
    websocket_origins,
    widget_caption,
)
from amon.ui.plots import intensity_figure
from amon.util.timefmt import (
    format_offset_wall_time,
    format_wall_time,
    monitoring_offset,
)

# Report chrome — red accent throughout the UI and plots.
ACCENT = "#c62828"
ACCENT_DARK = "#b71c1c"
ACCENT_LIGHT = "#ffebee"

REPORT_TITLE = "Video Stream Anomaly Detection"
SORT_OPTIONS = {
    "Start time (earliest first)": lambda e: e["start"],
    "Start time (latest first)": lambda e: -e["start"],
    "Duration (longest first)": lambda e: -e["duration"],
    "Peak intensity (highest first)": lambda e: -e["max_intensity"],
}

_PENDING_CSS = f"""
@keyframes amon-spin {{
    to {{ transform: rotate(360deg); }}
}}
.amon-pending-spinner {{
    display: inline-block;
    width: 0.85em;
    height: 0.85em;
    margin-right: 0.45em;
    border: 2px solid {ACCENT_LIGHT};
    border-top-color: {ACCENT};
    border-radius: 50%;
    vertical-align: -0.1em;
    animation: amon-spin 0.8s linear infinite;
}}
.amon-pending-badge {{
    display: inline-block;
    margin-left: 0.5em;
    padding: 0.1em 0.55em;
    border-radius: 999px;
    background: {ACCENT_LIGHT};
    color: {ACCENT_DARK};
    font-size: 0.75em;
    font-weight: 700;
    letter-spacing: 0.04em;
    vertical-align: middle;
}}
"""


def _session_label(session: dict) -> str:
    status = "" if session["status"] == "completed" else f" [{session['status']}]"
    started = format_wall_time(session["started_at"])
    name = session["name"]
    if name and name != session["id"]:
        return f"{session['id']} ({name}) · {started}{status}"
    return f"{session['id']} · {started}{status}"


def _filter_events(
    events: List[dict],
    search: str,
    selected_types: List[str],
    min_duration: float,
    sort_key: str,
) -> List[dict]:
    """Apply search, type and duration filters, then sort."""
    query = (search or "").strip().lower()
    chosen = []
    for event in events:
        if selected_types and event["anomaly_id"] not in selected_types:
            continue
        if event["duration"] < min_duration:
            continue
        if (
            query
            and query not in event["anomaly_id"].lower()
            and query not in event["detector"].lower()
        ):
            continue
        chosen.append(event)
    chosen.sort(
        key=SORT_OPTIONS.get(sort_key, SORT_OPTIONS["Start time (earliest first)"])
    )
    return chosen


def _json_block(data) -> pn.pane.Markdown:
    """Render JSON as a fenced code block (no jsoneditor CDN dependency)."""
    text = json.dumps(data, indent=2, sort_keys=True, default=str)
    return pn.pane.Markdown(f"```json\n{text}\n```")


def _is_ongoing(event: dict) -> bool:
    return event.get("status") == "ongoing"


def _event_summary(
    event: dict,
    session_start: Optional[float] = None,
    calibration_seconds: float = 0.0,
) -> str:
    """One-line label for a collapsed catalogue card."""
    wall_start = format_offset_wall_time(session_start, event["start"])
    rel_start = monitoring_offset(event["start"], calibration_seconds)
    if _is_ongoing(event):
        # Plain text: Accordion titles escape HTML, so no spinner markup here.
        return (
            f"⟳ ONGOING · {event['anomaly_id']}  ·  "
            f"since {rel_start:.1f}s ({wall_start})  ·  "
            f"{event['duration']:.1f}s so far  ·  "
            f"peak {event['max_intensity']:.2f}"
        )
    wall_end = format_offset_wall_time(session_start, event["end"])
    rel_end = monitoring_offset(event["end"], calibration_seconds)
    return (
        f"{event['anomaly_id']}  ·  "
        f"{rel_start:.1f}s → {rel_end:.1f}s  ·  "
        f"{wall_start} → {wall_end}  ·  "
        f"{event['duration']:.1f}s  ·  "
        f"peak {event['max_intensity']:.2f}"
    )


def event_detail(
    event: dict,
    session_start: Optional[float] = None,
    calibration_seconds: float = 0.0,
) -> pn.Column:
    """Expanded card body: media, stats, intensity plot, metadata."""
    wall_start = format_offset_wall_time(session_start, event["start"])
    rel_start = monitoring_offset(event["start"], calibration_seconds)
    if _is_ongoing(event):
        timing = (
            f"- **Status:** ongoing "
            f'<span class="amon-pending-spinner" aria-hidden="true"></span>\n'
            f"- **Started:** {rel_start:.2f} s ({wall_start})\n"
            f"- **Elapsed so far:** {event['duration']:.2f} s\n"
        )
        media_note = (
            "\n*Evidence GIF is generated when the anomaly ends "
            "(returns below threshold or session finishes).*\n"
        )
    else:
        wall_end = format_offset_wall_time(session_start, event["end"])
        rel_end = monitoring_offset(event["end"], calibration_seconds)
        timing = (
            f"- **Start:** {rel_start:.2f} s ({wall_start})\n"
            f"- **End:** {rel_end:.2f} s ({wall_end})\n"
            f"- **Duration:** {event['duration']:.2f} s\n"
        )
        media_note = ""

    stats = pn.pane.Markdown(
        f"#### {event['anomaly_id']}\n\n"
        f"- **Detector:** `{event['detector']}`\n"
        f"{timing}"
        f"- **Peak intensity:** {event['max_intensity']:.3f}\n"
        f"- **Threshold:** {event['threshold']:.3f}\n"
        f"{media_note}",
        styles={"padding": "0.5rem 1rem"},
        stylesheets=[_PENDING_CSS],
    )

    media_pane = None
    if event["media"] and Path(event["media"]).exists():
        media_pane = pn.pane.Image(
            event["media"],
            width=400,
            styles={"border": f"2px solid {ACCENT}", "border-radius": "6px"},
        )

    header_bits = []
    if _is_ongoing(event):
        header_bits.append(
            pn.Row(
                pn.indicators.LoadingSpinner(
                    value=True, width=28, height=28, color="danger"
                ),
                pn.pane.Markdown(
                    "**Still ongoing** — refresh the report to update elapsed time "
                    "and peak intensity.",
                    styles={"color": ACCENT_DARK},
                ),
                sizing_mode="stretch_width",
            )
        )
    header_bits.append(
        pn.Row(
            pn.Column(media_pane or pn.Spacer(width=0), width=420, margin=(0, 16, 0, 0)),
            pn.Column(stats, sizing_mode="stretch_width"),
            sizing_mode="stretch_width",
        )
    )

    parts = [
        *header_bits,
        pn.pane.Bokeh(
            intensity_figure(
                event, width=680, calibration_seconds=calibration_seconds
            )
        ),
    ]
    if event["metadata"]:
        parts.append(pn.pane.Markdown("**Detector metadata**"))
        parts.append(_json_block(event["metadata"]))
    if event["regions"]:
        parts.append(pn.pane.Markdown(f"**Highlighted regions:** `{event['regions']}`"))
    return pn.Column(*parts, sizing_mode="stretch_width", margin=(8, 0))


def _event_catalog(
    events: List[dict],
    search: str,
    selected_types: List[str],
    min_duration: float,
    sort_key: str,
    session_start: Optional[float] = None,
    calibration_seconds: float = 0.0,
) -> pn.Column:
    """Scrollable accordion catalogue, shop-style expandable cards."""
    chosen = _filter_events(events, search, selected_types, min_duration, sort_key)
    if not chosen:
        return pn.Column(
            pn.pane.Markdown("*No anomalies match the current filters.*"),
            sizing_mode="stretch_width",
        )

    cards = [
        (
            _event_summary(event, session_start, calibration_seconds),
            event_detail(event, session_start, calibration_seconds),
        )
        for event in chosen
    ]
    ongoing = sum(1 for event in events if _is_ongoing(event))
    catalogue = pn.Accordion(
        *cards,
        active=[],
        toggle=True,
        sizing_mode="stretch_width",
        stylesheets=[
            f"""
            {_PENDING_CSS}
            :host .accordion-button {{
                font-weight: 600;
            }}
            :host .accordion-button:not(.collapsed) {{
                color: {ACCENT_DARK};
                background-color: {ACCENT_LIGHT};
            }}
        """
        ],
    )
    ongoing_note = (
        f" · **{ongoing}** ongoing"
        if ongoing
        else ""
    )
    return pn.Column(
        pn.pane.Markdown(
            f"**{len(chosen)}** of **{len(events)}** anomalies{ongoing_note}  \n"
            "*Expand a card to see evidence, intensity plot and metadata. "
            "Refresh the page while a session is running to update ongoing anomalies.*"
        ),
        catalogue,
        scroll=True,
        height=680,
        sizing_mode="stretch_width",
        styles={
            "border": f"1px solid {ACCENT_LIGHT}",
            "border-radius": "8px",
            "padding": "12px",
            "background": "#fafafa",
        },
    )


def events_tab(
    config: dict,
    session_id: str,
    events: list,
    session_start: Optional[float] = None,
    calibration_seconds: float = 0.0,
) -> pn.Column:
    """Filterable, scrollable catalogue of collapsible anomaly cards."""
    from amon.export.exporters import export_session

    types = sorted({e["anomaly_id"] for e in events})
    max_duration = max([e["duration"] for e in events] + [1.0])

    search = pn.widgets.TextInput(
        **widget_caption("Search"),
        placeholder="Filter by anomaly or detector…",
        sizing_mode="stretch_width",
    )
    type_filter = pn.widgets.MultiChoice(
        **widget_caption("Anomaly type"),
        options=types,
        value=[],
        sizing_mode="stretch_width",
    )
    min_duration = pn.widgets.FloatSlider(
        **widget_caption("Min duration (s)"),
        start=0.0,
        end=max_duration,
        step=0.1,
        value=0.0,
    )
    sort_by = pn.widgets.Select(
        **widget_caption("Sort by"),
        options=list(SORT_OPTIONS),
        value="Start time (earliest first)",
    )

    filters = pn.Row(
        pn.Column(search, sizing_mode="stretch_width"),
        pn.Column(type_filter, sizing_mode="stretch_width"),
        pn.Column(min_duration, width=280),
        pn.Column(sort_by, width=280),
        sizing_mode="stretch_width",
    )

    export_button = pn.widgets.Button(
        **widget_caption("Export events as CSV"),
        **button_style("primary"),
        width=200,
    )
    export_status = pn.pane.Markdown("")

    def run_csv_export(_):
        try:
            path = export_session(config, session_id, "csv")
            export_status.object = f"Exported **{len(events)}** events to `{path}`"
        except Exception as exc:
            export_status.object = f"**Export failed:** {exc}"

    export_button.on_click(run_csv_export)
    export_row = pn.Row(export_button, export_status, sizing_mode="stretch_width")

    return pn.Column(
        filters,
        export_row,
        pn.bind(
            _event_catalog,
            events,
            search,
            type_filter,
            min_duration,
            sort_by,
            session_start,
            calibration_seconds,
        ),
        sizing_mode="stretch_width",
    )


def _hud_element_card(element: dict) -> pn.Column:
    """Single HUD element as a compact info card."""
    blink = element.get("blink_hz", 0)
    blink_line = f" · blinks at **{blink:g} Hz**" if blink else " · static"
    box = element.get("box", [])
    return pn.Column(
        pn.pane.Markdown(
            f"**{element.get('text') or element['id']}** (`{element['id']}`){blink_line}  \n"
            f"Bounding box: `{box}` · on-screen **{element.get('on_ratio', 0):.0%}** of calibration",
        ),
        styles={
            "border": f"1px solid {ACCENT_LIGHT}",
            "border-left": f"4px solid {ACCENT}",
            "border-radius": "6px",
            "padding": "10px 14px",
            "margin-bottom": "8px",
            "background": "white",
        },
        sizing_mode="stretch_width",
    )


def calibration_tab(
    calibration: dict, session: Optional[dict] = None
) -> pn.Column:
    """Calibration review: media, HUD cards, feature-point count, thresholds."""
    if calibration is None:
        return pn.Column(pn.pane.Markdown("*No calibration recorded yet.*"))

    parts = [pn.pane.Markdown("### Calibration review")]
    if calibration["media"] and Path(calibration["media"]).exists():
        parts.append(
            pn.pane.Image(
                calibration["media"],
                width=520,
                styles={
                    "border": f"2px solid {ACCENT}",
                    "border-radius": "6px",
                    "display": "block",
                    "margin": "0 auto",
                },
            )
        )
        meta = _calibration_frame_meta(calibration, session)
        if meta:
            parts.append(
                pn.pane.Markdown(
                    meta,
                    styles={"text-align": "center", "margin-top": "4px"},
                )
            )

    elements = calibration["annotations"].get("hud_elements", [])
    if elements:
        parts.append(pn.pane.Markdown("#### HUD elements"))
        parts.extend(_hud_element_card(element) for element in elements)

    keypoints = calibration["annotations"].get("keypoints", [])
    parts.append(
        pn.pane.Markdown(
            f"#### Feature points\n**{len(keypoints)}** stable corners tracked for spatial detection."
        )
    )

    parts.append(pn.pane.Markdown("#### Calibrated thresholds"))
    parts.append(_json_block(calibration["thresholds"]))
    return pn.Column(*parts, sizing_mode="stretch_width")


def _calibration_frame_meta(
    calibration: dict, session: Optional[dict] = None
) -> str:
    """Markdown line with frame size and FPS for under the calibration image."""
    frame = (calibration.get("annotations") or {}).get("frame") or {}
    session = session or {}
    width = frame.get("width")
    height = frame.get("height")
    fps = frame.get("fps", session.get("fps"))
    bits: List[str] = []
    if width and height:
        bits.append(f"**Frame size:** {int(width)}×{int(height)} px")
    if fps is not None and fps != "":
        bits.append(f"**FPS:** {float(fps):g}")
    return " · ".join(bits)


def export_tab(config: dict, session_id: str) -> pn.Column:
    from amon.export.exporters import EXPORTERS, export_session

    format_select = pn.widgets.Select(
        **widget_caption("Format"), options=list(EXPORTERS)
    )
    button = pn.widgets.Button(
        **widget_caption("Export report"), **button_style("primary")
    )
    status = pn.pane.Markdown("")

    def run_export(_):
        try:
            path = export_session(config, session_id, format_select.value)
            status.object = f"Exported to `{path}`"
        except Exception as exc:
            status.object = f"**Export failed:** {exc}"

    button.on_click(run_export)
    return pn.Column(format_select, button, status)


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
        stylesheets=[_PENDING_CSS],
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
