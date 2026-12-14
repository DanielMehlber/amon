"""Export tab for session report download formats."""

from __future__ import annotations

import panel as pn

from amon.ui.panel_offline import button_style, widget_caption

def export_tab(config: dict, session_id: str) -> pn.Column:
    from amon.export.exporters import EXPORTERS, export_session

    options = {cls.label: fmt for fmt, cls in EXPORTERS.items()}
    preferred = (config.get("export") or {}).get("format") or "html"
    if preferred not in EXPORTERS:
        preferred = "html"
    format_select = pn.widgets.Select(
        **widget_caption("Format"), options=options, value=preferred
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


