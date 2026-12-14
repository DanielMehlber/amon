"""Browser-based reporting interface built with Panel (white theme).

Layout: a session selector at the top, below it three tabs -

- **Anomalies**: catalogue of collapsible anomaly cards. Card bodies
  (including evidence GIFs) load asynchronously when opened, with a
  skeleton placeholder until ready. Entries refresh periodically from the
  database without rebuilding the whole page.
- **Calibration**: annotated calibration media, HUD element cards, thresholds.
- **Export**: one-click export to the formats registered in
  :mod:`amon.export.exporters`.
"""

from __future__ import annotations

from amon.ui.report.anomaly import (
    LazyAnomalyCard,
    _event_summary,
    event_detail,
)
from amon.ui.report.app import build_app, serve, session_view, _session_label
from amon.ui.report.calibration import (
    _calibration_frame_meta,
    calibration_tab,
)
from amon.ui.report.catalogue import _event_catalog, events_tab
from amon.ui.report.export_panel import export_tab
from amon.ui.report.theme import ACCENT, ACCENT_DARK, ACCENT_LIGHT, REPORT_TITLE

__all__ = [
    "ACCENT",
    "ACCENT_DARK",
    "ACCENT_LIGHT",
    "REPORT_TITLE",
    "LazyAnomalyCard",
    "build_app",
    "serve",
    "session_view",
    "events_tab",
    "calibration_tab",
    "export_tab",
    "event_detail",
    "_event_catalog",
    "_event_summary",
    "_calibration_frame_meta",
    "_session_label",
]
