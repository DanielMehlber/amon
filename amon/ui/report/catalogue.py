"""Anomaly catalogue: lazy card list with periodic DB refresh."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import panel as pn

from amon.runtime.db import Database
from amon.ui.report.anomaly import (
    LazyAnomalyCard,
    _card_header_background,
    _event_fingerprint,
    _event_summary,
    _is_ongoing,
    _make_lazy_card,
    _update_card_summary,
)
from amon.ui.report.theme import ACCENT_LIGHT, REFRESH_PERIOD_MS
from amon.ui.report.threads import ensure_panel_threads, run_in_thread

def _count_markdown(events: List[dict]) -> str:
    ongoing = sum(1 for event in events if _is_ongoing(event))
    ongoing_note = f" · **{ongoing}** ongoing" if ongoing else ""
    return (
        f"**{len(events)}** anomalies{ongoing_note}  \n"
        "*Expand a card to load evidence, intensity plot and metadata. "
        "Open cards refresh automatically while this page is open.*"
    )


def _load_session_events(config: dict, session_id: str) -> List[dict]:
    db = Database(Path(config["data_dir"]) / "amon.sqlite")
    try:
        return db.list_events(session_id)
    finally:
        db.close()


def _event_catalog(
    events: List[dict],
    session_start: Optional[float] = None,
    calibration_seconds: float = 0.0,
    *,
    config: Optional[dict] = None,
    session_id: Optional[str] = None,
    calibration: Optional[dict] = None,
) -> pn.Column:
    """Scrollable catalogue of lazy-loading anomaly cards."""
    header = pn.pane.Markdown(_count_markdown(events))
    list_col = pn.Column(
        sizing_mode="stretch_width",
        margin=(0, 0),
        styles={
            "overflow": "visible",
            "height": "auto",
        },
        stylesheets=[
            """
            :host {
              display: block !important;
              overflow: visible !important;
              height: auto !important;
            }
            """
        ],
    )

    catalogue_state: Dict[str, Any] = {
        "cards": [],
        "session_start": session_start,
        "calibration_seconds": calibration_seconds,
        "calibration": calibration,
        "callback": None,
    }

    def collapse_others(opened: LazyAnomalyCard) -> None:
        for other in catalogue_state["cards"]:
            if other is not opened and not other.collapsed:
                other.collapsed = True

    def build_cards(event_rows: List[dict]) -> List[LazyAnomalyCard]:
        return [
            _make_lazy_card(
                event,
                catalogue_state["session_start"],
                catalogue_state["calibration_seconds"],
                on_expand=collapse_others,
                calibration=catalogue_state["calibration"],
            )
            for event in event_rows
        ]

    def set_cards(event_rows: List[dict]) -> None:
        cards = build_cards(event_rows)
        catalogue_state["cards"] = cards
        list_col.objects = cards
        header.object = _count_markdown(event_rows)

    set_cards(list(events))

    def apply_refresh(fresh: List[dict]) -> None:
        cards: List[LazyAnomalyCard] = catalogue_state["cards"]
        by_id = {event["id"]: event for event in fresh}
        existing = {card._amon_event_id: card for card in cards}  # type: ignore[attr-defined]
        start = catalogue_state["session_start"]
        calib = catalogue_state["calibration_seconds"]

        for event_id, card in existing.items():
            event = by_id.get(event_id)
            if event is None:
                continue
            state = card._amon_state  # type: ignore[attr-defined]
            state["event"] = event
            summary = _event_summary(event, start, calib)
            if state["summary"] != summary:
                _update_card_summary(card, summary)
            else:
                state["header"].styles = {
                    **state["header"].styles,
                    "color": "#212121",
                    "background": _card_header_background(event),
                    "--amon-header-bg": _card_header_background(event),
                }
            fingerprint = _event_fingerprint(event)
            if (
                not card.collapsed
                and state["loaded"]
                and fingerprint != state["fingerprint"]
            ):
                card._amon_load(force=True)  # type: ignore[attr-defined]

        ordered_cards: List[LazyAnomalyCard] = []
        for event in fresh:
            card = existing.get(event["id"])
            if card is None:
                card = _make_lazy_card(
                    event,
                    start,
                    calib,
                    on_expand=collapse_others,
                    calibration=catalogue_state["calibration"],
                )
            ordered_cards.append(card)

        catalogue_state["cards"] = ordered_cards
        if [c._amon_event_id for c in list_col.objects] != [  # type: ignore[attr-defined]
            c._amon_event_id for c in ordered_cards  # type: ignore[attr-defined]
        ]:
            list_col.objects = ordered_cards
        header.object = _count_markdown(fresh)

    def refresh() -> None:
        if config is None or session_id is None:
            return
        # Drop the callback once this catalogue is no longer mounted.
        if not getattr(list_col, "_models", None):
            callback = catalogue_state.get("callback")
            if callback is not None:
                callback.stop()
                catalogue_state["callback"] = None
            return

        def work() -> None:
            try:
                fresh = _load_session_events(config, session_id)
            except Exception:
                return

            def apply() -> None:
                apply_refresh(fresh)

            pn.state.execute(apply, schedule=True)

        run_in_thread(work)

    def start_periodic() -> None:
        if catalogue_state["callback"] is not None:
            return
        ensure_panel_threads()
        catalogue_state["callback"] = pn.state.add_periodic_callback(
            refresh, REFRESH_PERIOD_MS
        )

    if config is not None and session_id is not None:
        ensure_panel_threads()
        if pn.state.curdoc is not None:
            pn.state.onload(start_periodic)
        elif pn.state.loaded:
            start_periodic()

    # Page-level scroll only — no nested catalogue scrollbar. Cards stay in
    # normal document flow so an expanded body pushes siblings down.
    return pn.Column(
        header,
        list_col,
        sizing_mode="stretch_width",
        styles={
            "border": f"1px solid {ACCENT_LIGHT}",
            "border-radius": "8px",
            "padding": "12px",
            "background": "#fafafa",
            "overflow": "visible",
            "height": "auto",
        },
        stylesheets=[
            """
            :host {
              overflow: visible !important;
              height: auto !important;
              max-height: none !important;
            }
            """
        ],
    )


def events_tab(
    config: dict,
    session_id: str,
    events: list,
    session_start: Optional[float] = None,
    calibration_seconds: float = 0.0,
    calibration: Optional[dict] = None,
) -> pn.Column:
    """Catalogue of collapsible anomaly cards (export lives on the Export tab)."""
    return _event_catalog(
        events,
        session_start,
        calibration_seconds,
        config=config,
        session_id=session_id,
        calibration=calibration,
    )


