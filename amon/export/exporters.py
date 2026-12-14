"""Report export.

Exporters are looked up by format name in :data:`EXPORTERS`; adding a new
format means implementing :class:`Exporter` and registering the class -
the CLI and report UI pick it up automatically.

The bundled HTML exporters write a lightweight standalone file with
base64-embedded media and static intensity plots — no Panel/Bokeh runtime
required to open it. ``html`` keeps the evidence GIFs. ``html-small``
replaces each GIF with one still where the anomaly marker is active.
Embedded GIFs and images are at most 400 px tall.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, Optional, Type

from amon.export.csv_export import write_events_csv
from amon.runtime.db import Database
from amon.export.html_export import write_html_report


class Exporter(ABC):
    """Interface for report exporters."""

    #: Format name used in the config, CLI and UI.
    format: str = ""
    #: Label shown in the report's export menu.
    label: str = ""
    #: File suffix of the produced artifact.
    suffix: str = ""

    @abstractmethod
    def export(
        self, session: dict, events: list, calibration: Optional[dict], out_path: Path
    ) -> Path:
        """Write the report for one session to ``out_path``."""


class HtmlArchiveExporter(Exporter):
    """Standalone offline HTML archive with embedded GIFs and plots."""

    format = "html"
    label = "Full HTML (with GIFs)"
    suffix = ".html"

    def export(
        self, session: dict, events: list, calibration: Optional[dict], out_path: Path
    ) -> Path:
        return write_html_report(session, events, calibration, out_path, include_gifs=True)


class HtmlSmallExporter(Exporter):
    """HTML archive with one marked still per event instead of a GIF."""

    format = "html-small"
    label = "Small HTML (no GIFs)"
    suffix = ".small.html"

    def export(
        self, session: dict, events: list, calibration: Optional[dict], out_path: Path
    ) -> Path:
        return write_html_report(
            session, events, calibration, out_path, include_gifs=False
        )


class CsvEventsExporter(Exporter):
    """Tabular export of anomaly events (one row per occurrence)."""

    format = "csv"
    label = "CSV"
    suffix = ".csv"

    def export(
        self, session: dict, events: list, calibration: Optional[dict], out_path: Path
    ) -> Path:
        return write_events_csv(session, events, out_path)


EXPORTERS: Dict[str, Type[Exporter]] = {
    HtmlSmallExporter.format: HtmlSmallExporter,
    HtmlArchiveExporter.format: HtmlArchiveExporter,
    CsvEventsExporter.format: CsvEventsExporter,
}


def export_session(
    config: dict,
    session_id: str,
    fmt: Optional[str] = None,
    out_path: Optional[str] = None,
) -> Path:
    """Export one session's report; returns the written file path."""
    fmt = fmt or config["export"]["format"]
    if fmt not in EXPORTERS:
        raise ValueError(
            f"unknown export format '{fmt}' (available: {', '.join(EXPORTERS)})"
        )
    exporter = EXPORTERS[fmt]()

    db = Database(Path(config["data_dir"]) / "amon.sqlite")
    try:
        session = db.get_session(session_id)
        if session is None:
            raise ValueError(f"unknown session '{session_id}'")
        events = db.list_events(session_id)
        calibration = db.get_calibration(session_id)
    finally:
        db.close()

    if out_path is None:
        out_dir = Path(config["data_dir"]) / "exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"report-{session_id}{exporter.suffix}"
    return exporter.export(session, events, calibration, Path(out_path))
