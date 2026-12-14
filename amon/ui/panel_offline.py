"""Explicit offline configuration for the Panel live report UI.

Panel and Bokeh default to loading JavaScript, CSS and fonts from public
CDNs (``cdn.bokeh.org``, ``cdn.holoviz.org``, ``cdn.jsdelivr.net``,
``fonts.googleapis.com``).  In an air-gapped environment those requests
fail and the UI never initialises.

Call :func:`configure_offline_panel` once before building or serving the
report.  It forces Bokeh/Panel into **server** resource mode (assets
served from the local Panel process), uses the Bootstrap design (fully
bundled in the Panel wheel), and injects a system-font stylesheet.

The module also holds the few small widget helpers shared by the report
and the tuning UI, so neither has to deal with Panel version differences
itself.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Union

_CONFIGURED = False

_LOCAL_DIST = "static/extensions/panel/"

# System font stack — no Google Fonts or other CDN font requests.
_OFFLINE_CSS = """
body, .bk-root, .bk-btn, .navbar {
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, Helvetica,
    Arial, sans-serif;
}
"""

_EXTERNAL_URL = re.compile(
    r"(?:https?:)?//(?!(?:127\.0\.0\.1|localhost)\b)[^\s\"'<>]+",
    re.IGNORECASE,
)


def configure_offline_panel(report_config: Optional[Dict[str, Any]] = None) -> None:
    """Initialise Panel for offline use (idempotent)."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    report_config = report_config or {}
    offline = report_config.get("offline", True)

    if offline:
        os.environ["BOKEH_RESOURCES"] = "server"
        from bokeh.settings import settings

        settings.resources.set_value("server")

    import panel as pn

    # Bootstrap design ships inside the Panel wheel (no jsDelivr / Google Fonts).
    pn.extension(design="bootstrap", theme="default")
    if offline:
        pn.config.global_css.append(_OFFLINE_CSS)
    # Let report card loads / periodic refreshes run off the UI thread.
    if pn.config.nthreads is None:
        pn.config.nthreads = 4

    _CONFIGURED = True


def widget_caption(text: str) -> dict:
    """Caption kwarg compatible with Panel ``label`` (1.9+) and ``name`` (older)."""
    import panel as pn

    # Panel 1.9+ deprecates Widget.name in favour of Widget.label.
    if "label" in pn.widgets.Widget.param:
        return {"label": text}
    return {"name": text}


def button_style(style: str = "primary") -> dict:
    """Button style kwarg: ``color`` on Panel 1.9+, ``button_type`` on older."""
    import panel as pn

    if "color" in pn.widgets.Button.param:
        return {"color": style}
    return {"button_type": style}


def help_icon(text: str):
    """A question-mark icon that reveals ``text`` on hover.

    Sliders cannot carry a description on every supported Panel version,
    so the explanation lives in a separate icon next to the widget.
    ``text`` may contain HTML (``<code>``, ``<br>``); the Markdown fallback
    maps those tags to a readable equivalent.  Falls back to plain text
    when ``TooltipIcon`` is unavailable.
    """
    import panel as pn

    tooltip = getattr(pn.widgets, "TooltipIcon", None)
    if tooltip is None:  # pragma: no cover - depends on the Panel version
        md = (
            text.replace("<code>", "`")
            .replace("</code>", "`")
            .replace("<br>", "  \n")
        )
        return pn.pane.Markdown(f"*{md}*", margin=(0, 8))
    return tooltip(value=text, align="center", margin=(0, 0, 0, 4))


def websocket_origins(
    address: str,
    port: int,
    user_origins: Optional[Union[str, List[str]]] = None,
) -> List[str]:
    """Return Bokeh ``allow_websocket_origin`` values for *address*/*port*.

    Bokeh defaults to ``localhost:<port>`` only.  When the server binds to
    ``127.0.0.1`` the browser Origin header is ``http://127.0.0.1:<port>``
    and the WebSocket handshake is rejected unless that host is allowed.
    """
    if user_origins is not None:
        if isinstance(user_origins, str):
            return [user_origins]
        return list(user_origins)

    if address in ("0.0.0.0", "::"):
        return ["*"]

    if address in ("127.0.0.1", "localhost"):
        return [f"localhost:{port}", f"127.0.0.1:{port}"]

    return [f"{address}:{port}"]


def assert_offline_html(html: str) -> None:
    """Raise ``AssertionError`` if *html* references external resources."""
    external = sorted(set(_EXTERNAL_URL.findall(html)))
    if external:
        raise AssertionError(
            "Report HTML still references external resources:\n"
            + "\n".join(f"  - {url}" for url in external)
        )
