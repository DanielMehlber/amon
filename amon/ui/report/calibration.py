"""Calibration review tab widgets."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import panel as pn

from amon.ui.report.anomaly import _json_block
from amon.ui.report.theme import ACCENT, ACCENT_LIGHT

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


