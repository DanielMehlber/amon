"""Bokeh figures shared by the report UI and the exporters."""
from __future__ import annotations

from typing import Optional

from bokeh.models import Label, Legend, LegendItem, Span
from bokeh.plotting import figure

from amon.util.timefmt import monitoring_offset, shift_timeline

ACCENT = "#c62828"
ACCENT_MUTED = "#9e9e9e"
#: Dotted reference for the calibrated measurement. Distinct from the
#: dashed threshold and the solid red intensity series.
BASELINE_COLOR = "#424242"
MARKER_COLOR = "#616161"

LABEL_INTENSITY = "intensity"
LABEL_SUPPRESSED = "suppressed by other anomalies"
LABEL_BASELINE = "calibrated baseline"
LABEL_THRESHOLD = "threshold (baseline+tolerance)"


def _numeric(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def measurement_plot(event: dict, calibration_seconds: float = 0.0) -> Optional[dict]:
    """Measured series plus the calibrated baseline and the crossed threshold.

    Intensity is the physical measurement, baseline is the calibrated value
    of that measurement, and the threshold is that value plus or minus the
    tolerance — the sign is the side the event actually crossed.

    Returns ``None`` when this event has no stored measurement series.
    Times in the result are monitoring time (seconds after calibration).
    """
    block = (event.get("metadata") or {}).get("measurement")
    if not isinstance(block, dict):
        return None
    baseline = _numeric(block.get("baseline"))
    tolerance = _numeric(block.get("tolerance"))
    timeline = block.get("timeline")
    if baseline is None or tolerance is None or not timeline:
        return None
    shifted = shift_timeline(timeline, calibration_seconds)
    if not shifted:
        return None
    xs = [point[0] for point in shifted]
    ys = [point[1] for point in shifted]
    start = monitoring_offset(event.get("start"), calibration_seconds)
    end = monitoring_offset(event.get("end", event.get("start")), calibration_seconds)
    threshold = _crossed_threshold(baseline, abs(tolerance), xs, ys, start, end)
    return {
        "xs": xs,
        "ys": ys,
        "baseline": baseline,
        "tolerance": abs(tolerance),
        "threshold": threshold,
        "start": start,
        "end": end,
        "suppressed": _suppressed_spans(event, calibration_seconds),
    }


def _suppressed_spans(event: dict, calibration_seconds: float) -> list:
    """Stored suppression spans in monitoring time."""
    raw = (event.get("metadata") or {}).get("suppressed") or []
    spans = []
    if not isinstance(raw, list):
        return spans
    for span in raw:
        if not isinstance(span, dict):
            continue
        start = _numeric(span.get("start"))
        end = _numeric(span.get("end"))
        if start is None or end is None:
            continue
        spans.append(
            {
                "start": monitoring_offset(start, calibration_seconds),
                "end": monitoring_offset(end, calibration_seconds),
                "suppressor": str(span.get("suppressor") or ""),
            }
        )
    return spans


def _covers(x: float, spans: list) -> bool:
    return any(span["start"] - 1e-6 <= x <= span["end"] + 1e-6 for span in spans)


def _suppressed_polyline(xs: list, ys: list, spans: list):
    """Measured samples that fall inside a stored suppression span.

    NaN breaks the line between separate spans. One sample on either side
    is included so the dashed stretch meets the solid series.
    """
    if not spans:
        return [], []
    covered = [_covers(x, spans) for x in xs]
    out_x: list = []
    out_y: list = []
    in_run = False
    for i, (x, y) in enumerate(zip(xs, ys)):
        neighbor = (i > 0 and covered[i - 1]) or (i + 1 < len(xs) and covered[i + 1])
        if covered[i] or neighbor:
            if out_x and not in_run:
                out_x.append(float("nan"))
                out_y.append(float("nan"))
            out_x.append(x)
            out_y.append(y)
            in_run = True
        else:
            in_run = False
    return out_x, out_y


def _crossed_threshold(
    baseline: float,
    tolerance: float,
    xs: list,
    ys: list,
    start: float,
    end: float,
) -> float:
    """``baseline + tolerance`` or ``baseline - tolerance``, whichever was crossed."""
    inside = [y for x, y in zip(xs, ys) if start - 1e-6 <= x <= end + 1e-6]
    sample = inside or list(ys)
    extreme = max(sample, key=lambda y: abs(y - baseline))
    sign = 1.0 if extreme >= baseline else -1.0
    return baseline + sign * tolerance


def metadata_for_display(metadata: dict) -> dict:
    """Metadata for the card, without the raw measurement sample list."""
    if not isinstance(metadata, dict):
        return {}
    shown = dict(metadata)
    measurement = shown.get("measurement")
    if isinstance(measurement, dict) and "timeline" in measurement:
        measurement = dict(measurement)
        timeline = measurement.pop("timeline", None)
        if isinstance(timeline, list):
            measurement["samples"] = len(timeline)
        shown["measurement"] = measurement
    return shown


def _time_marker(fig, x: float, text: str, *, align: str) -> None:
    fig.add_layout(
        Span(
            location=float(x),
            dimension="height",
            line_color=MARKER_COLOR,
            line_width=1.25,
        )
    )
    fig.add_layout(
        Label(
            x=float(x),
            y=0,
            x_offset=-6 if align == "right" else 6,
            y_offset=-4,
            text=text,
            text_align=align,
            text_baseline="top",
            text_font_size="11px",
            text_color="#424242",
            background_fill_color="white",
            background_fill_alpha=0.92,
            border_line_alpha=0,
            y_units="data",
        )
    )


def intensity_figure(
    event: dict,
    width: Optional[int] = None,
    height: int = 260,
    calibration_seconds: float = 0.0,
    calibration: Optional[dict] = None,
):
    """Measured intensity with the calibrated baseline and the threshold.

    The x-axis is monitoring time and includes the samples before the
    event starts and after it ends, so the crossings are on the plot.
    Vertical lines mark the event start and end. ``calibration`` is
    accepted for call-site compatibility; the levels come from the
    event's stored measurement series.
    """
    del calibration  # levels are stored on the event, not recomputed here
    fig_kwargs = dict(
        height=height,
        title=None,
        x_axis_label="monitoring time (s)",
        y_axis_label="intensity",
        toolbar_location=None,
        background_fill_color="white",
        border_fill_color="white",
        outline_line_color="#e0e0e0",
        min_border_left=62,
        min_border_right=16,
        min_border_top=8,
        min_border_bottom=46,
    )
    if width is None:
        fig_kwargs["sizing_mode"] = "stretch_width"
    else:
        fig_kwargs["width"] = width
    fig = figure(**fig_kwargs)
    fig.grid.grid_line_color = "#eeeeee"
    fig.xaxis.axis_label_text_font_size = "12px"
    fig.yaxis.axis_label_text_font_size = "12px"
    fig.xaxis.major_label_text_font_size = "11px"
    fig.yaxis.major_label_text_font_size = "11px"
    fig.xaxis.axis_label_standoff = 8
    fig.yaxis.axis_label_standoff = 10

    levels = measurement_plot(event, calibration_seconds)
    if levels is None:
        fig.add_layout(
            Label(
                x=12,
                y=12,
                text="measured series not recorded",
                x_units="screen",
                y_units="screen",
                text_font_size="12px",
                text_color="#757575",
                text_baseline="bottom",
            )
        )
        return fig

    xs, ys = levels["xs"], levels["ys"]
    baseline = levels["baseline"]
    threshold = levels["threshold"]
    x0, x1 = min(xs), max(xs)
    if x1 <= x0:
        x0 -= 0.5
        x1 += 0.5
    y_top = max(list(ys) + [baseline, threshold])

    intensity = fig.line(xs, ys, line_width=2.5, color=ACCENT)
    legend_items = [LegendItem(label=LABEL_INTENSITY, renderers=[intensity])]
    suppressed_x, suppressed_y = _suppressed_polyline(xs, ys, levels["suppressed"])
    if len(suppressed_x) >= 2:
        # Knock out the solid stroke so the dashed gaps stay visible.
        fig.line(suppressed_x, suppressed_y, line_width=4.5, color="white")
        suppressed = fig.line(
            suppressed_x,
            suppressed_y,
            line_width=2.5,
            color=ACCENT,
            line_dash="dashed",
        )
        legend_items.append(LegendItem(label=LABEL_SUPPRESSED, renderers=[suppressed]))
    baseline_line = fig.line(
        [x0, x1],
        [baseline, baseline],
        line_width=2,
        color=BASELINE_COLOR,
        line_dash="dotted",
    )
    threshold_line = fig.line(
        [x0, x1],
        [threshold, threshold],
        line_width=2,
        color=ACCENT_MUTED,
        line_dash="dashed",
    )
    fig.add_layout(
        Legend(
            items=legend_items + [
                LegendItem(label=LABEL_BASELINE, renderers=[baseline_line]),
                LegendItem(label=LABEL_THRESHOLD, renderers=[threshold_line]),
            ],
            orientation="horizontal",
            location="top_left",
            label_text_font_size="12px",
            spacing=16,
            padding=2,
            margin=0,
            background_fill_alpha=0,
            border_line_alpha=0,
            click_policy="none",
            glyph_height=12,
            glyph_width=28,
        ),
        "above",
    )

    start_x, end_x = levels["start"], levels["end"]
    _time_marker(fig, start_x, f"start {start_x:.1f}s", align="right")
    _time_marker(fig, end_x, f"end {end_x:.1f}s", align="left")
    for label in fig.center:
        if label.__class__.__name__ == "Label" and label.y_units == "data":
            label.y = y_top

    fig.y_range.range_padding = 0.18
    fig.x_range.range_padding = 0.04
    return fig
