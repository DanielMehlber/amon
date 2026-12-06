"""Browser-based configuration tuning with a live calibration preview.

``python -m amon tune <config>`` opens the configuration that would be
used for a monitoring session, shows the tunable values as grouped
sliders and, next to them, the live video annotated exactly like the
calibration review in the report: blue boxes with the text that was read
and the measured blink rate, green dots for the tracked feature points.
Changing a slider restarts the rolling calibration
(:mod:`amon.ui.preview`), so the effect of a value is visible within about a
second instead of after a full monitoring session.

The settings themselves - what they do, where they are written - live in
:mod:`amon.ui.settings`; this module only turns that table into widgets.

Nothing is written until **Save** at the bottom of the page: the dialog
offers overwriting the loaded file or saving under a new name.  The tool
has no configuration of its own (ports and refresh rates are the module
constants below), so the YAML it reads is never extended with
tool-specific keys.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import panel as pn

from amon.ui.panel_offline import (
    button_style,
    configure_offline_panel,
    help_icon,
    websocket_origins,
    widget_caption,
)
from amon.ui.preview import PreviewEngine, PreviewSnapshot
from amon.ui.report import ACCENT, ACCENT_DARK
from amon.ui.settings import (
    GROUPS,
    SETTINGS,
    Setting,
    current_values,
    save_settings,
    settings_for,
)
from amon.sources import (
    list_video_source_options,
    source_label,
    video_source_choice_id,
    video_source_spec,
)

log = logging.getLogger("amon.ui.tune")

TUNE_TITLE = "Anomaly Detection · Konfiguration"

#: Port of the tuning UI.  Differs from the report (5006) so both can run.
DEFAULT_PORT = 5007

#: The tool is a local helper — never bind it to a reachable interface.
ADDRESS = "127.0.0.1"

#: How often the preview image is refreshed in the browser.
REFRESH_HZ = 6

#: Display width of the preview image.  Smaller frames are not blown up
#: beyond MIN_PREVIEW_WIDTH, which would only blur the annotations.
PREVIEW_WIDTH = 720
MIN_PREVIEW_WIDTH = 420

#: Width of the settings column.
SETTINGS_WIDTH = 480

#: Height of the scrollable settings column.  Keeps the preview fixed on
#: the right while the sliders scroll independently (≈ viewport minus header).
SETTINGS_HEIGHT = 780

Widgets = Dict[str, pn.widgets.Widget]


def build_app(
    config: dict,
    raw_config: dict,
    path: str,
    engine: Optional[PreviewEngine] = None,
):
    """Assemble the tuning application (a Panel template).

    ``config`` is the merged configuration driving the preview,
    ``raw_config`` the untouched YAML document that saving writes back to
    (so defaults are never baked into the file), and ``path`` the file
    both were loaded from.
    """
    configure_offline_panel({"offline": True})
    engine = engine or PreviewEngine(config)
    values = current_values(config)
    engine.apply(values)

    source_section, source_select = _video_source_section(config, engine)
    sections, widgets = _settings_sections(config, values)
    sync_pixels, set_frame_width = _pixel_readout(widgets)
    _watch_settings(widgets, engine, sync_pixels)

    template = _template()
    preview, refresh = _preview_column(engine, set_frame_width)
    refresh()
    if pn.state.curdoc is not None:
        pn.state.add_periodic_callback(refresh, period=int(1000 / REFRESH_HZ))

    save_button, save_status = _save_controls(
        template, raw_config, path, widgets, source_select
    )
    # Settings scroll inside a fixed-height column; the preview stays put.
    settings = pn.Column(
        pn.pane.Markdown(
            f"### Einstellungen\nGeladen aus `{path}`. "
            "Fragezeichen: Wirkung und geschriebener Konfigurationsschlüssel."
        ),
        source_section,
        *sections,
        save_button,
        save_status,
        width=SETTINGS_WIDTH,
        height=SETTINGS_HEIGHT,
        scroll=True,
    )
    template.main.append(
        pn.Row(
            settings,
            pn.Spacer(width=24),
            preview,
            sizing_mode="stretch_width",
        )
    )
    return template


# --- settings column ---------------------------------------------------------
def _video_source_section(
    config: dict, engine: PreviewEngine
) -> Tuple[pn.Column, pn.widgets.Select]:
    """Dropdown that switches the preview to a live capture device."""
    options = list_video_source_options(config.get("video_source"))
    current = video_source_choice_id(config.get("video_source") or {})
    if not options:
        options = {"Kein Capture-Gerät gefunden": ""}
        current = ""
    elif current not in options.values():
        # File-based configs keep their preview until the user picks a live
        # capture entry — do not invent a selection.
        options = {"— Capture-Gerät wählen —": "", **options}
        current = ""

    select = pn.widgets.Select(
        **widget_caption("Videoquelle"),
        options=options,
        value=current,
        sizing_mode="stretch_width",
    )

    def on_change(event) -> None:
        choice = event.new
        if not choice:
            return
        previous = engine.config.get("video_source") or config.get("video_source") or {}
        try:
            engine.set_video_source(video_source_spec(choice, previous))
        except ValueError as exc:
            log.warning("tune: invalid video source %r: %s", choice, exc)

    select.param.watch(on_change, "value")
    section = pn.Column(
        pn.pane.Markdown(
            "#### Videoquelle\n"
            "Live-Capture für Vorschau und Speichern. "
            "Ein Gerät kann nur von einem Prozess geöffnet werden.",
            styles={"color": "#555"},
            margin=(12, 8, 4, 8),
        ),
        pn.Row(
            select,
            help_icon(
                "Wählt `video_source` als Live-Capture (Geräteindex oder Pfad). "
                "Beim Speichern wird der Block in die YAML geschrieben. "
                "Dateiquellen bleiben der manuellen YAML vorbehalten."
            ),
            sizing_mode="stretch_width",
            margin=(0, 4),
        ),
        sizing_mode="stretch_width",
    )
    return section, select


def _settings_sections(
    config: dict, values: dict
) -> Tuple[List[pn.Column], Widgets]:
    """One plain section per group of settings, plus the widgets keyed by setting."""
    sections: List[pn.Column] = []
    widgets: Widgets = {}
    for group in GROUPS:
        group_settings = settings_for(group.key, config)
        if not group_settings:  # detector not configured — no dead sliders
            continue
        rows: List[pn.viewable.Viewable] = [
            pn.pane.Markdown(
                f"#### {group.title}\n{group.description}",
                styles={"color": "#555"},
                margin=(12, 8, 4, 8),
            )
        ]
        for setting in group_settings:
            widget = _widget(setting, values[setting.key])
            widgets[setting.key] = widget
            rows.append(
                pn.Row(
                    widget,
                    help_icon(setting.tooltip),
                    sizing_mode="stretch_width",
                    margin=(0, 4),
                )
            )
        sections.append(pn.Column(*rows, sizing_mode="stretch_width"))
    return sections, widgets


def _widget(setting: Setting, value) -> pn.widgets.Widget:
    """Build the widget for one setting (a slider, or a choice when discrete)."""
    caption = widget_caption(setting.caption)
    if setting.options:
        # A Select keeps its caption visible; a button group would not.
        return pn.widgets.Select(
            **caption,
            options=list(setting.options),
            value=value,
            sizing_mode="stretch_width",
        )
    if setting.integer:
        return pn.widgets.IntSlider(
            **caption,
            start=int(setting.start),
            end=int(setting.end),
            step=int(setting.step),
            value=int(value),
            sizing_mode="stretch_width",
        )
    return pn.widgets.FloatSlider(
        **caption,
        start=float(setting.start),
        end=float(setting.end),
        step=float(setting.step),
        value=float(value),
        sizing_mode="stretch_width",
    )


def _set_caption(widget: pn.widgets.Widget, text: str) -> None:
    """Set the caption Panel shows, on ``label`` and on the legacy ``name``."""
    if "label" in widget.param and widget.label != text:
        widget.label = text
    if "name" in widget.param and widget.name != text:
        widget.name = text


def _pixel_readout(widgets: Widgets):
    """Keep each geometry slider's caption in pixels of the current frame.

    The slider value stays a percent of width (or the relative area).  The
    caption's pixel count is ``percent / 100 * processed width``, so it
    follows ``preprocessing.scale`` as soon as the preview frame does.
    """
    width: Dict[str, Optional[int]] = {"px": None}

    def sync() -> None:
        frame_width = width["px"]
        for setting in SETTINGS:
            if not setting.scale:
                continue
            widget = widgets.get(setting.key)
            if widget is None:
                continue
            _set_caption(widget, setting.caption_for(widget.value, frame_width))

    def set_frame_width(frame_width: Optional[int]) -> None:
        width["px"] = frame_width
        sync()

    return sync, set_frame_width


def _watch_settings(
    widgets: Widgets,
    engine: PreviewEngine,
    sync_pixels: Optional[Callable[[], None]] = None,
) -> None:
    """Restart the preview calibration whenever a setting changes."""

    def on_change(_event) -> None:
        if sync_pixels is not None:
            sync_pixels()
        engine.apply({key: widget.value for key, widget in widgets.items()})

    for widget in widgets.values():
        # Throttled where available, so dragging a slider does not restart
        # the calibration for every intermediate value.
        event = "value_throttled" if "value_throttled" in widget.param else "value"
        widget.param.watch(on_change, event)


# --- preview column ----------------------------------------------------------
def _preview_column(
    engine: PreviewEngine,
    on_width: Optional[Callable[[Optional[int]], None]] = None,
) -> Tuple[pn.Column, Callable[[], None]]:
    """The annotated preview, plus the callback that refreshes it."""
    image = pn.pane.JPG(
        None,
        width=PREVIEW_WIDTH,
        styles={"border": f"2px solid {ACCENT}", "border-radius": "6px"},
    )
    placeholder = pn.pane.Markdown(_waiting_text(engine.config, None))
    status = pn.pane.Markdown("", sizing_mode="stretch_width")
    thresholds = pn.pane.Markdown("*Noch nicht kalibriert.*")

    def refresh() -> None:
        snapshot = engine.snapshot()
        live = engine.config
        if on_width is not None:
            on_width(None if snapshot is None else snapshot.width)
        if snapshot is None:
            placeholder.object = _waiting_text(live, engine.error)
            return
        placeholder.visible = False
        image.width = min(PREVIEW_WIDTH, max(MIN_PREVIEW_WIDTH, snapshot.width))
        image.object = snapshot.jpeg
        status.object = _status_text(live, snapshot)
        thresholds.object = _thresholds_text(snapshot)

    column = pn.Column(
        pn.pane.Markdown(
            "### Live-Kalibrierung\n"
            "Echte Kalibrierung der aktuellen Einstellungen, etwa einmal "
            "pro Sekunde — dieselben Annotationen wie im Bericht."
        ),
        placeholder,
        image,
        status,
        pn.Card(
            thresholds,
            title="Kalibrierte Schwellwerte",
            collapsed=True,
            sizing_mode="stretch_width",
        ),
        sizing_mode="stretch_width",
        # Stick to the top of the viewport if the page itself scrolls.
        styles={"position": "sticky", "top": "12px", "align-self": "flex-start"},
    )
    return column, refresh


def _waiting_text(config: dict, error: Optional[str]) -> str:
    label = source_label(config["video_source"])
    if error:
        return f"**Videoquelle `{label}` nicht verfügbar:** {error}"
    return f"*Videoquelle `{label}` wird geöffnet …*"


def _status_text(config: dict, snapshot: PreviewSnapshot) -> str:
    """Markdown summary under the preview image."""
    lines = [
        f"**Quelle:** `{source_label(config['video_source'])}` · "
        f"**Bild:** {snapshot.width}×{snapshot.height} px · "
        f"**Quellen-FPS:** {snapshot.source_fps:g}"
    ]
    if snapshot.hud_elements:
        elements = " · ".join(
            _element_label(element) for element in snapshot.hud_elements
        )
        lines.append(f"**HUD-Elemente ({len(snapshot.hud_elements)}):** {elements}")
    else:
        lines.append("**HUD-Elemente:** keine erkannt")
    lines.append(f"**Tracking-Punkte:** {snapshot.keypoint_count}")
    if not snapshot.calibrated:
        lines.append("*Aktuelle Einstellungen werden kalibriert …*")
    if snapshot.error:
        lines.append(f"**Problem:** {snapshot.error}")
    return "  \n".join(lines)


def _element_label(element: dict) -> str:
    text = element.get("text") or element.get("id") or "?"
    blink = element.get("blink_hz") or 0
    return f"`{text}` @ {blink:g} Hz" if blink else f"`{text}`"


def _thresholds_text(snapshot: PreviewSnapshot) -> str:
    if not snapshot.thresholds:
        return "*Noch nicht kalibriert.*"
    data = {key: round(value, 4) for key, value in sorted(snapshot.thresholds.items())}
    return (
        "Schwellwerte, die die aktuellen Einstellungen kalibrieren würden "
        "(vor den Toleranzfaktoren je Anomalie):\n\n"
        f"```json\n{json.dumps(data, indent=2)}\n```"
    )


# --- saving ------------------------------------------------------------------
def _save_controls(
    template,
    raw_config: dict,
    path: str,
    widgets: Widgets,
    source_select: pn.widgets.Select,
) -> Tuple[pn.widgets.Button, pn.pane.Markdown]:
    """The Save button at the end of the page and its overwrite-or-rename dialog."""
    source = Path(path)
    suggestion = source.with_name(f"{source.stem}-tuned{source.suffix or '.yaml'}")

    save_button = pn.widgets.Button(
        **widget_caption("Speichern"), **button_style("primary"), width=160
    )
    save_status = pn.pane.Markdown("", sizing_mode="stretch_width")
    filename = pn.widgets.TextInput(
        **widget_caption("Neue Datei"),
        value=str(suggestion),
        sizing_mode="stretch_width",
    )
    overwrite_button = pn.widgets.Button(
        **widget_caption(f"{source.name} überschreiben"), **button_style("danger")
    )
    save_as_button = pn.widgets.Button(
        **widget_caption("Speichern unter"), **button_style("primary")
    )
    cancel_button = pn.widgets.Button(
        **widget_caption("Abbrechen"), **button_style("light")
    )
    dialog_status = pn.pane.Markdown("", sizing_mode="stretch_width")
    # Overwriting an existing target needs a second click on the same path.
    confirmed: Dict[str, str] = {}

    def write(target: Path) -> None:
        values = {key: widget.value for key, widget in widgets.items()}
        choice = source_select.value
        video_source = None
        if choice:
            previous = raw_config.get("video_source") or {}
            try:
                video_source = video_source_spec(choice, previous)
            except ValueError as exc:
                dialog_status.object = f"**Ungültige Videoquelle:** {exc}"
                return
        try:
            written = save_settings(
                raw_config, values, target, video_source=video_source
            )
        except OSError as exc:
            dialog_status.object = f"**Konnte {target} nicht schreiben:** {exc}"
            return
        confirmed.clear()
        dialog_status.object = ""
        save_status.object = f"Gespeichert unter `{written}`"
        _close_modal(template)

    def on_save_as(_event) -> None:
        target = Path(filename.value.strip() or str(suggestion))
        if target.exists() and confirmed.get("path") != str(target):
            confirmed["path"] = str(target)
            dialog_status.object = (
                f"`{target}` existiert — erneut **Speichern unter** wählen, "
                "um zu überschreiben."
            )
            return
        write(target)

    def on_cancel(_event) -> None:
        confirmed.clear()
        dialog_status.object = ""
        _close_modal(template)

    def on_save(_event) -> None:
        save_status.object = ""
        dialog_status.object = ""
        confirmed.clear()
        if not _open_modal(template):
            # No modal available (e.g. built outside a server): save next to
            # the loaded file rather than doing nothing.
            write(suggestion)

    overwrite_button.on_click(lambda _event: write(source))
    save_as_button.on_click(on_save_as)
    cancel_button.on_click(on_cancel)
    filename.param.watch(on_cancel, "value")
    save_button.on_click(on_save)

    template.modal.append(
        pn.Column(
            pn.pane.Markdown(
                "### Konfiguration speichern\n"
                "Eingestellte Werte werden in die geladene Datei eingemischt; "
                "alles andere bleibt unverändert. Beim Neuschreiben gehen "
                "Kommentare verloren."
            ),
            overwrite_button,
            pn.layout.Divider(),
            filename,
            save_as_button,
            dialog_status,
            cancel_button,
            sizing_mode="stretch_width",
        )
    )
    return save_button, save_status


def _open_modal(template) -> bool:
    try:
        template.open_modal()
        return True
    except Exception:  # pragma: no cover - no server session attached
        log.debug("tune: cannot open the save dialog", exc_info=True)
        return False


def _close_modal(template) -> None:
    try:
        template.close_modal()
    except Exception:  # pragma: no cover - no server session attached
        log.debug("tune: cannot close the save dialog", exc_info=True)


# --- serving -----------------------------------------------------------------
def _template():
    template = pn.template.BootstrapTemplate(
        title=TUNE_TITLE, theme="default", header_background=ACCENT_DARK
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
    return template


def serve(config: dict, raw_config: dict, path: str, port: int = DEFAULT_PORT) -> None:
    """Launch the tuning UI in the browser (blocks until stopped).

    One engine is shared by all browser sessions: it owns the capture
    device, which cannot be opened twice.
    """
    configure_offline_panel({"offline": True})
    engine = PreviewEngine(config)
    engine.start()
    try:
        pn.serve(
            lambda: build_app(config, raw_config, path, engine=engine),
            port=port,
            address=ADDRESS,
            show=True,
            websocket_origin=websocket_origins(ADDRESS, port),
        )
    finally:
        engine.close()
