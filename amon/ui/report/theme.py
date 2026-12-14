"""Shared report chrome: accents, titles, and component CSS."""

from __future__ import annotations

# Report chrome — red accent throughout the UI and plots.
ACCENT = "#c62828"
ACCENT_DARK = "#b71c1c"
ACCENT_LIGHT = "#ffebee"

REPORT_TITLE = "Video Stream Anomaly Detection"
REFRESH_PERIOD_MS = 2500
WORKER_THREADS = 4

PENDING_CSS = f"""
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

SKELETON_CSS = f"""
@keyframes amon-skel-shine {{
    0% {{ background-position: 200% 0; }}
    100% {{ background-position: -200% 0; }}
}}
.amon-skel {{
    background: linear-gradient(90deg, #eeeeee 25%, #f5f5f5 50%, #eeeeee 75%);
    background-size: 200% 100%;
    animation: amon-skel-shine 1.2s ease-in-out infinite;
    border-radius: 6px;
}}
.amon-skel-media {{
    width: 480px;
    height: 360px;
    flex: 0 0 auto;
    border: 2px solid {ACCENT_LIGHT};
}}
.amon-skel-line {{
    height: 0.9em;
    margin: 0.35em 0;
}}
.amon-skel-line.short {{ width: 45%; }}
.amon-skel-line.medium {{ width: 70%; }}
.amon-skel-line.long {{ width: 90%; }}
"""

# Custom collapsible rows (not pn.Card): Panel Card uses sticky headers and
# flex:auto when expanded, which clips bodies and slides them under neighbours.
CARD_SHELL_CSS = """
:host {
  display: block !important;
  flex: 0 0 auto !important;
  height: auto !important;
  max-height: none !important;
  overflow: visible !important;
  position: relative !important;
}
"""

CARD_HEADER_CSS = """
:host, button, .bk-btn, .bk-btn-default, .bk-btn-light {
  color: #212121 !important;
  background-color: var(--amon-header-bg, #f5f5f5) !important;
  border: none !important;
  box-shadow: none !important;
  white-space: normal !important;
  height: auto !important;
  min-height: 2.1rem;
  text-align: left !important;
  padding: 0.35rem 0.65rem !important;
  line-height: 1.3 !important;
  font-weight: 600 !important;
  font-size: 0.9rem !important;
  overflow: visible !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  border-radius: 0.25rem !important;
}
:host:hover, button:hover, .bk-btn:hover {
  filter: brightness(0.98);
}
"""

DETAIL_CSS = """
:host {
  margin: 0 !important;
}
h1, h2, h3, h4, h5, h6, p, ul, ol, pre, blockquote {
  margin-top: 0.35em !important;
  margin-bottom: 0.35em !important;
}
ul, ol {
  padding-left: 1.2em !important;
}
pre {
  max-width: 100%;
  overflow: auto;
  white-space: pre-wrap;
}
.codehilite {
  background: #f6f6f6 !important;
  color: #212121 !important;
  border: 1px solid #e4e4e4;
  border-radius: 6px;
  padding: 0.55rem 0.75rem;
  width: 100%;
  box-sizing: border-box;
}
.codehilite pre {
  background: transparent !important;
  border: none !important;
  margin: 0 !important;
  padding: 0 !important;
  width: 100% !important;
}
.codehilite span, .codehilite code {
  color: #212121 !important;
  background: transparent !important;
}
"""

# Expanded-card facts. Dark text on white; the red accent stays on the
# evidence border and the intensity series, not on these labels.
DETAIL_STATS_CSS = """
.amon-detail-title {
  margin: 0 0 0.55rem 0;
  font-size: 1.02rem;
  font-weight: 650;
  line-height: 1.3;
  color: #212121;
}
.amon-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(17rem, 1fr));
  gap: 0.38rem 1.25rem;
  align-items: baseline;
  margin: 0;
  color: #212121;
  font-size: 0.92rem;
  line-height: 1.4;
}
.amon-stat {
  display: flex;
  gap: 0.45rem;
  align-items: baseline;
  min-width: 0;
}
.amon-stats .amon-k {
  color: #424242;
  font-weight: 600;
  white-space: nowrap;
}
.amon-stats .amon-v {
  color: #212121;
  white-space: nowrap;
}
.amon-stats code {
  color: #212121;
  background: #f4f4f4;
  padding: 0.05em 0.35em;
  border-radius: 3px;
  font-size: 0.92em;
}
.amon-note {
  margin: 0.7rem 0 0 0;
  color: #616161;
  font-size: 0.88rem;
  line-height: 1.4;
}
"""


