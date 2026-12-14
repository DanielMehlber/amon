"""Lazy anomaly cards: skeleton, detail body, and collapsible row."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Callable, ClassVar, Dict, List, Mapping, Optional, Tuple

import param
import panel as pn

from amon.ui.panel_offline import button_style
from amon.ui.plots import intensity_figure, measurement_plot, metadata_for_display
from amon.ui.report.theme import (
    ACCENT,
    ACCENT_DARK,
    ACCENT_LIGHT,
    CARD_HEADER_CSS,
    CARD_SHELL_CSS,
    DETAIL_CSS,
    DETAIL_STATS_CSS,
    PENDING_CSS,
    SKELETON_CSS,
)
from amon.ui.report.threads import run_in_thread
from amon.util.timefmt import format_offset_wall_time, monitoring_offset

def _json_block(data) -> pn.pane.Markdown:
    """Render JSON as a fenced code block (no jsoneditor CDN dependency)."""
    text = json.dumps(data, indent=2, sort_keys=True, default=str)
    return pn.pane.Markdown(
        f"```json\n{text}\n```",
        margin=(0, 0),
        sizing_mode="stretch_width",
        stylesheets=[DETAIL_CSS],
    )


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
        # Plain text: Card titles escape HTML, so no spinner markup here.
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


def _event_skeleton() -> pn.Column:
    """Placeholder shown while an anomaly card body loads."""
    return pn.Column(
        pn.pane.HTML(
            """
            <div style="display:flex;gap:1rem;align-items:flex-start;padding:0.15rem 0;">
              <div class="amon-skel amon-skel-media" aria-hidden="true"></div>
              <div style="flex:1;padding-top:0.15rem;">
                <div class="amon-skel amon-skel-line medium"></div>
                <div class="amon-skel amon-skel-line long"></div>
                <div class="amon-skel amon-skel-line short"></div>
                <div class="amon-skel amon-skel-line medium"></div>
              </div>
            </div>
            <div class="amon-skel" style="width:100%;height:200px;margin-top:0.85rem;"></div>
            """,
            sizing_mode="stretch_width",
        ),
        stylesheets=[SKELETON_CSS],
        sizing_mode="stretch_width",
        margin=(4, 0),
    )


def _stat_rows(
    event: dict,
    session_start: Optional[float],
    calibration_seconds: float,
    calibration: Optional[dict],
) -> Tuple[List[Tuple[str, str]], str]:
    """Label/value pairs for the expanded card, plus an optional note."""
    wall_start = format_offset_wall_time(session_start, event["start"])
    rel_start = monitoring_offset(event["start"], calibration_seconds)
    rows: List[Tuple[str, str]] = [
        ("Detector", f"<code>{html.escape(str(event['detector']))}</code>"),
    ]
    note = ""
    if _is_ongoing(event):
        rows.append(
            (
                "Status",
                'ongoing <span class="amon-pending-spinner" aria-hidden="true"></span>',
            )
        )
        rows.append(
            ("Started", f"{rel_start:.2f} s ({html.escape(wall_start)})")
        )
        rows.append(("Elapsed so far", f"{event['duration']:.2f} s"))
        note = (
            "Evidence GIF is generated when the anomaly ends "
            "(returns below threshold or session finishes)."
        )
    else:
        wall_end = format_offset_wall_time(session_start, event["end"])
        rel_end = monitoring_offset(event["end"], calibration_seconds)
        rows.append(("Start", f"{rel_start:.2f} s ({html.escape(wall_start)})"))
        rows.append(("End", f"{rel_end:.2f} s ({html.escape(wall_end)})"))
        rows.append(("Duration", f"{event['duration']:.2f} s"))
    levels = measurement_plot(event, calibration_seconds)
    if levels is not None:
        window = [
            y
            for x, y in zip(levels["xs"], levels["ys"])
            if levels["start"] - 1e-6 <= x <= levels["end"] + 1e-6
        ]
        sample = window or levels["ys"]
        peak = max(sample, key=lambda y: abs(y - levels["baseline"]))
        rows.append(("Peak intensity", f"{peak:.3f}"))
        rows.append(("Baseline", f"{levels['baseline']:.3f}"))
        rows.append(("Threshold", f"{levels['threshold']:.3f}"))
    else:
        rows.append(("Peak intensity", f"{event['max_intensity']:.3f}"))
        rows.append(("Threshold", f"{event['threshold']:.3f}"))
    return rows, note


def _stats_html(
    event: dict,
    session_start: Optional[float],
    calibration_seconds: float,
    calibration: Optional[dict],
) -> str:
    rows, note = _stat_rows(event, session_start, calibration_seconds, calibration)
    body = "".join(
        "<div class='amon-stat'>"
        f"<span class='amon-k'>{html.escape(label)}</span>"
        f"<span class='amon-v'>{value}</span>"
        "</div>"
        for label, value in rows
    )
    note_html = (
        f"<p class='amon-note'>{html.escape(note)}</p>" if note else ""
    )
    title = html.escape(str(event["anomaly_id"]))
    return (
        f"<div class='amon-detail-title'>{title}</div>"
        f"<div class='amon-stats'>{body}</div>"
        f"{note_html}"
    )


def event_detail(
    event: dict,
    session_start: Optional[float] = None,
    calibration_seconds: float = 0.0,
    calibration: Optional[dict] = None,
) -> pn.Column:
    """Expanded card body: media, stats, intensity plot, metadata."""
    stats = pn.pane.HTML(
        _stats_html(event, session_start, calibration_seconds, calibration),
        sizing_mode="stretch_width",
        margin=(0, 0),
        stylesheets=[PENDING_CSS, DETAIL_STATS_CSS],
    )

    figure = intensity_figure(
        event,
        height=360,
        calibration_seconds=calibration_seconds,
        calibration=calibration,
    )
    plot = pn.pane.Bokeh(
        figure,
        sizing_mode="stretch_width",
        height=figure.height,
        margin=0,
    )
    media = None
    if event.get("media") and Path(event["media"]).exists():
        media = pn.pane.Image(
            event["media"],
            width=480,
            margin=(0, 16, 0, 0),
            styles={
                "border": f"2px solid {ACCENT}",
                "border-radius": "4px",
                "display": "block",
            },
        )
    if media is not None:
        visual = pn.Row(
            media,
            pn.Column(plot, sizing_mode="stretch_width", margin=0),
            sizing_mode="stretch_width",
            align="start",
            margin=(10, 0, 0, 0),
        )
    else:
        visual = pn.Column(plot, sizing_mode="stretch_width", margin=(10, 0, 0, 0))

    parts = []
    if _is_ongoing(event):
        parts.append(
            pn.Row(
                pn.indicators.LoadingSpinner(
                    value=True, width=22, height=22, color="danger"
                ),
                pn.pane.Markdown(
                    "**Still ongoing** — this card updates automatically while "
                    "the session is open.",
                    styles={"color": ACCENT_DARK},
                    margin=(0, 0),
                    stylesheets=[DETAIL_CSS],
                ),
                sizing_mode="stretch_width",
                align="center",
                margin=(0, 0, 8, 0),
            )
        )
    parts.append(stats)
    parts.append(visual)
    if event["metadata"]:
        parts.append(
            pn.pane.Markdown(
                "**Detector metadata**",
                margin=(12, 0, 2, 0),
                stylesheets=[DETAIL_CSS],
            )
        )
        parts.append(_json_block(metadata_for_display(event["metadata"])))
    if event["regions"]:
        parts.append(
            pn.pane.Markdown(
                f"**Highlighted regions:** `{event['regions']}`",
                margin=(10, 0, 0, 0),
                stylesheets=[DETAIL_CSS],
            )
        )
    return pn.Column(
        *parts,
        sizing_mode="stretch_width",
        margin=(10, 12, 12, 12),
        stylesheets=[DETAIL_CSS, DETAIL_STATS_CSS],
    )


def _event_fingerprint(event: dict) -> tuple:
    """Fields that should trigger a loaded-card refresh when they change."""
    return (
        event.get("status"),
        event.get("end"),
        event.get("duration"),
        event.get("max_intensity"),
        event.get("media"),
    )


def _card_header_background(event: dict) -> str:
    return ACCENT_LIGHT if _is_ongoing(event) else "#f5f5f5"


def _card_header_label(collapsed: bool, summary: str) -> str:
    marker = "▸" if collapsed else "▾"
    return f"{marker}  {summary}"


class LazyAnomalyCard(pn.Column):
    """Content-sized collapsible anomaly row (avoids Panel Card flex/sticky bugs)."""

    collapsed = param.Boolean(default=True)

    # Keep collapsed as a Python-only param; Column's Bokeh model has no such attr.
    _rename: ClassVar[Mapping[str, Optional[str]]] = {
        "objects": "children",
        "collapsed": None,
    }


def _make_lazy_card(
    event: dict,
    session_start: Optional[float],
    calibration_seconds: float,
    on_expand: Optional[Callable[[LazyAnomalyCard], None]] = None,
    calibration: Optional[dict] = None,
) -> LazyAnomalyCard:
    """Collapsible card whose body stays a skeleton until the card is opened."""
    summary = _event_summary(event, session_start, calibration_seconds)
    body = pn.Column(
        _event_skeleton(),
        sizing_mode="stretch_width",
        visible=False,
        margin=(0, 6, 4, 6),
    )
    state: Dict[str, Any] = {
        "event": event,
        "loaded": False,
        "loading": False,
        "fingerprint": _event_fingerprint(event),
    }

    header = pn.widgets.Button(
        name=_card_header_label(True, summary),
        sizing_mode="stretch_width",
        margin=(0, 0),
        **button_style("light"),
        styles={
            "color": "#212121",
            "background": _card_header_background(event),
            "text-align": "left",
            "white-space": "normal",
            "height": "auto",
            "padding": "0.35rem 0.65rem",
            "--amon-header-bg": _card_header_background(event),
        },
        stylesheets=[CARD_HEADER_CSS],
    )

    card = LazyAnomalyCard(
        header,
        body,
        collapsed=True,
        sizing_mode="stretch_width",
        margin=(0, 0, 8, 0),
        styles={
            "border": "1px solid rgba(0, 0, 0, 0.125)",
            "border-radius": "0.25rem",
            "background": "white",
            "box-shadow": "rgba(0, 0, 0, 0.12) 0 1px 3px",
            "overflow": "visible",
            "height": "auto",
        },
        stylesheets=[PENDING_CSS, CARD_SHELL_CSS],
    )

    def show_detail(detail: pn.Column) -> None:
        body.objects = [detail]
        state["loaded"] = True
        state["loading"] = False
        state["fingerprint"] = _event_fingerprint(state["event"])

    def load_detail(*, force: bool = False) -> None:
        if state["loading"]:
            return
        if state["loaded"] and not force:
            return
        state["loading"] = True
        if force or not state["loaded"]:
            body.objects = [_event_skeleton()]

        current = state["event"]
        start = session_start
        calib = calibration_seconds
        calibration_row = calibration

        def build() -> None:
            detail = event_detail(current, start, calib, calibration_row)

            def apply() -> None:
                show_detail(detail)

            pn.state.execute(apply, schedule=True)

        run_in_thread(build)

    def apply_collapsed(collapsed: bool) -> None:
        body.visible = not collapsed
        header.name = _card_header_label(collapsed, state["summary"])
        if not collapsed:
            if on_expand is not None:
                on_expand(card)
            load_detail()

    def on_collapsed(change) -> None:
        apply_collapsed(bool(change.new))

    def on_header_click(_) -> None:
        card.collapsed = not card.collapsed

    state["summary"] = summary
    state["header"] = header
    header.on_click(on_header_click)
    card.param.watch(on_collapsed, "collapsed")
    card._amon_state = state  # type: ignore[attr-defined]
    card._amon_load = load_detail  # type: ignore[attr-defined]
    card._amon_event_id = event["id"]  # type: ignore[attr-defined]
    card._amon_body = body  # type: ignore[attr-defined]
    card._amon_set_summary = (  # type: ignore[attr-defined]
        lambda text: _update_card_summary(card, text)
    )
    return card


def _update_card_summary(card: LazyAnomalyCard, summary: str) -> None:
    state = card._amon_state  # type: ignore[attr-defined]
    state["summary"] = summary
    state["header"].name = _card_header_label(card.collapsed, summary)
    state["header"].styles = {
        **state["header"].styles,
        "color": "#212121",
        "background": _card_header_background(state["event"]),
        "--amon-header-bg": _card_header_background(state["event"]),
    }


