"""Standalone HTML report writer with embedded media (no Panel runtime)."""

from __future__ import annotations

import base64
import html
import io
import json
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from amon.ui.plots import (
    LABEL_BASELINE,
    LABEL_INTENSITY,
    LABEL_SUPPRESSED,
    LABEL_THRESHOLD,
    _suppressed_polyline,
    measurement_plot,
    metadata_for_display,
)
from amon.util.timefmt import (
    format_offset_wall_time,
    format_wall_time,
    monitoring_offset,
)

ACCENT = (198, 40, 40)
MUTED = (158, 158, 158)
BASELINE = (66, 66, 66)
MARKER = (97, 97, 97)
INK = (33, 33, 33)

# Wide enough that start/end labels stay readable when the plot is printed
# beside the clip on an A4 page. The embedded bitmap is then capped in height.
_PLOT_W = 1100
_PLOT_H = 520

#: Embedded GIFs and stills are never taller than this.
MAX_EXPORT_HEIGHT = 400


def _fit_height(image: Image.Image, max_height: int = MAX_EXPORT_HEIGHT) -> Image.Image:
    """Scale ``image`` down so its height is at most ``max_height``."""
    image = image.convert("RGB")
    if image.height <= max_height:
        return image
    width = max(1, int(round(image.width * max_height / image.height)))
    return image.resize((width, max_height), Image.Resampling.LANCZOS)


def _marker_score(image: Image.Image) -> int:
    """How many highlight-red pixels the frame carries.

    Event GIFs draw anomaly boxes and the anomaly id in pure red. A frame
    with those pixels is one where the marker is on and the anomaly shows.
    """
    red, green, blue = np.asarray(image.convert("RGB")).transpose(2, 0, 1)
    return int(np.count_nonzero((red > 180) & (green < 80) & (blue < 80)))


def _png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _resized_gif_bytes(path: Path, max_height: int = MAX_EXPORT_HEIGHT) -> bytes:
    """GIF bytes, scaled down when the frame is taller than ``max_height``."""
    image = Image.open(path)
    if image.height <= max_height:
        return path.read_bytes()
    frames = []
    duration = int(image.info.get("duration") or 100)
    count = getattr(image, "n_frames", 1)
    for index in range(count):
        image.seek(index)
        frames.append(_fit_height(image, max_height))
        duration = int(image.info.get("duration") or duration)
    buffer = io.BytesIO()
    frames[0].save(
        buffer,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=duration,
        loop=0,
    )
    return buffer.getvalue()


def _evidence_still_bytes(path: Path, max_height: int = MAX_EXPORT_HEIGHT) -> bytes:
    """One PNG from a GIF: a frame where the anomaly marker is active."""
    image = Image.open(path)
    count = getattr(image, "n_frames", 1)
    scored = []
    for index in range(count):
        image.seek(index)
        frame = image.convert("RGB")
        scored.append((index, _marker_score(frame), frame))
    best = max(score for _, score, _ in scored)
    if best < 12:
        chosen = scored[count // 2][2]
    else:
        marked = [
            (index, frame)
            for index, score, frame in scored
            if score >= max(12, int(best * 0.5))
        ]
        chosen = marked[len(marked) // 2][1]
    return _png_bytes(_fit_height(chosen, max_height))


def _data_uri(mime: str, data: bytes) -> str:
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def _embedded_media(path: str, *, include_gifs: bool) -> Optional[str]:
    """Data URI for an evidence or calibration file, height-capped.

    GIFs stay animated when ``include_gifs`` is set. Otherwise a GIF becomes
    one PNG of a frame where the marker is on.
    """
    file_path = Path(path)
    if not file_path.exists():
        return None
    if file_path.suffix.lower() == ".gif":
        if include_gifs:
            return _data_uri("image/gif", _resized_gif_bytes(file_path))
        return _data_uri("image/png", _evidence_still_bytes(file_path))
    image = _fit_height(Image.open(file_path))
    return _data_uri("image/png", _png_bytes(image))


def _font(size: int) -> ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def _text_width(font: ImageFont.ImageFont, text: str) -> int:
    if hasattr(font, "getlength"):
        return int(font.getlength(text))
    box = font.getbbox(text)
    return int(box[2] - box[0])


def _dash_polyline(draw, points, color, width: int = 3, dash: int = 8, gap: int = 5) -> None:
    """Draw a polyline as short dashes, skipping gaps between separate spans."""
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 != x0 or y0 != y0 or x1 != x1 or y1 != y1:
            continue
        length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        if length < 1:
            continue
        step = dash + gap
        dist = 0.0
        while dist < length:
            a = dist / length
            b = min(dist + dash, length) / length
            draw.line(
                [
                    (x0 + (x1 - x0) * a, y0 + (y1 - y0) * a),
                    (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b),
                ],
                fill=color,
                width=width,
            )
            dist += step


def _dash_hline(draw, y: int, x0: int, x1: int, color, dash: int, gap: int, width: int = 3) -> None:
    x = x0
    while x < x1:
        draw.line([(x, y), (min(x + dash, x1), y)], fill=color, width=width)
        x += dash + gap


def _fmt_tick(value: float) -> str:
    magnitude = abs(value)
    if magnitude >= 100:
        return f"{value:.0f}"
    if magnitude >= 10:
        return f"{value:.1f}"
    return f"{value:.2f}"


def _intensity_plot_png(event: dict, calibration_seconds: float = 0.0) -> bytes:
    """Render the measured series, baseline, threshold, and start/end marks."""
    width, height = _PLOT_W, _PLOT_H
    margin_l, margin_r, margin_t, margin_b = 72, 28, 18, 56
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font = _font(26)
    small = _font(22)
    levels = measurement_plot(event, calibration_seconds)
    if levels is None:
        draw.text((margin_l, height // 2), "measured series not recorded", fill=MUTED, font=font)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    xs, ys = levels["xs"], levels["ys"]
    baseline = levels["baseline"]
    threshold = levels["threshold"]
    x_min, x_max = min(xs), max(xs)
    if x_max == x_min:
        x_max = x_min + 1.0
    y_lo = min(min(ys), baseline, threshold)
    y_hi = max(max(ys), baseline, threshold)
    span = y_hi - y_lo
    if span == 0:
        span = abs(y_hi) or 1.0
    pad = span * 0.12
    y_lo -= pad
    y_hi += pad

    plot_l, plot_r = margin_l, width - margin_r
    plot_t, plot_b = margin_t, height - margin_b

    def px(x: float) -> int:
        return int(plot_l + (x - x_min) / (x_max - x_min) * (plot_r - plot_l))

    def py(y: float) -> int:
        return int(plot_b - (y - y_lo) / (y_hi - y_lo) * (plot_b - plot_t))

    for tick in (y_lo, (y_lo + y_hi) / 2.0, y_hi):
        tick_y = py(tick)
        draw.line([(plot_l, tick_y), (plot_r, tick_y)], fill=(238, 238, 238), width=1)
        label = _fmt_tick(tick)
        draw.text((4, tick_y - 12), label, fill=(80, 80, 80), font=small)

    baseline_y = py(baseline)
    threshold_y = py(threshold)
    _dash_hline(draw, baseline_y, plot_l, plot_r, BASELINE, dash=2, gap=5, width=3)
    _dash_hline(draw, threshold_y, plot_l, plot_r, MUTED, dash=10, gap=6, width=3)

    points = [(px(x), py(y)) for x, y in zip(xs, ys)]
    if len(points) >= 2:
        draw.line(points, fill=ACCENT, width=3)
    elif points:
        draw.ellipse(
            [points[0][0] - 3, points[0][1] - 3, points[0][0] + 3, points[0][1] + 3],
            fill=ACCENT,
        )

    suppressed_x, suppressed_y = _suppressed_polyline(xs, ys, levels["suppressed"])
    suppressed_pts: List[Tuple[float, float]] = []
    for x, y in zip(suppressed_x, suppressed_y):
        if x != x or y != y:
            suppressed_pts.append((float("nan"), float("nan")))
        else:
            suppressed_pts.append((px(x), py(y)))
    run: List[Tuple[float, float]] = []
    runs: List[List[Tuple[float, float]]] = []
    for point in suppressed_pts:
        if point[0] != point[0]:
            if len(run) >= 2:
                runs.append(run)
            run = []
        else:
            run.append(point)
    if len(run) >= 2:
        runs.append(run)
    for segment in runs:
        draw.line(segment, fill="white", width=7)
        _dash_polyline(draw, segment, ACCENT, width=3)

    for x_value, caption, align in (
        (levels["start"], f"start {levels['start']:.1f}s", "right"),
        (levels["end"], f"end {levels['end']:.1f}s", "left"),
    ):
        mark = px(x_value)
        draw.line([(mark, plot_t), (mark, plot_b)], fill=MARKER, width=2)
        caption_w = _text_width(small, caption)
        if align == "right":
            text_x = max(plot_l, mark - caption_w - 6)
        else:
            text_x = min(plot_r - caption_w, mark + 6)
        draw.rectangle(
            [text_x - 2, plot_t + 2, text_x + caption_w + 2, plot_t + 28],
            fill="white",
        )
        draw.text((text_x, plot_t + 4), caption, fill=INK, font=small)

    axis = "monitoring time (s)"
    draw.text(
        ((plot_l + plot_r - _text_width(small, axis)) // 2, height - 36),
        axis,
        fill=(80, 80, 80),
        font=small,
    )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _legend_html(include_suppressed: bool) -> str:
    """Text legend using the same names as the interactive plot."""
    items = [
        ("solid", LABEL_INTENSITY),
        ("dotted", LABEL_BASELINE),
        ("threshold", LABEL_THRESHOLD),
    ]
    if include_suppressed:
        items.insert(1, ("dashed", LABEL_SUPPRESSED))
    parts = ["<ul class='legend'>"]
    for kind, label in items:
        parts.append(
            f"<li><i class='swatch {kind}'></i> {html.escape(label)}</li>"
        )
    parts.append("</ul>")
    return "".join(parts)


def _fact(label: str, value: str) -> str:
    return (
        "<div class='fact'>"
        f"<span class='k'>{html.escape(label)}</span> "
        f"<span class='v'>{value}</span>"
        "</div>"
    )


def _event_facts(
    event: dict,
    session_start,
    calibration_seconds: float,
) -> Tuple[str, bool]:
    """Facts grid matching the expanded report card. Returns HTML and whether a span exists."""
    wall_start = html.escape(format_offset_wall_time(session_start, event["start"]))
    rel_start = monitoring_offset(event["start"], calibration_seconds)
    ongoing = event.get("status") == "ongoing"
    facts = [
        _fact("Detector", f"<code>{html.escape(str(event.get('detector') or ''))}</code>"),
    ]
    if ongoing:
        facts.append(_fact("Status", "ongoing"))
        facts.append(_fact("Start", f"{rel_start:.2f}s ({wall_start})"))
        facts.append(_fact("Elapsed so far", f"{event['duration']:.2f} s"))
    else:
        wall_end = html.escape(format_offset_wall_time(session_start, event["end"]))
        rel_end = monitoring_offset(event["end"], calibration_seconds)
        facts.append(_fact("Start", f"{rel_start:.2f}s ({wall_start})"))
        facts.append(_fact("End", f"{rel_end:.2f}s ({wall_end})"))
        facts.append(_fact("Duration", f"{event['duration']:.2f} s"))
    levels = measurement_plot(event, calibration_seconds)
    spans = (levels or {}).get("suppressed") or []
    if levels is not None:
        window = [
            y
            for x, y in zip(levels["xs"], levels["ys"])
            if levels["start"] - 1e-6 <= x <= levels["end"] + 1e-6
        ]
        sample = window or levels["ys"]
        peak = max(sample, key=lambda y: abs(y - levels["baseline"]))
        facts.append(_fact("Peak intensity", f"{peak:.3f}"))
        facts.append(_fact("Baseline", f"{levels['baseline']:.3f}"))
        facts.append(_fact("Threshold", f"{levels['threshold']:.3f}"))
    else:
        facts.append(_fact("Peak intensity", f"{event['max_intensity']:.3f}"))
        facts.append(_fact("Threshold", f"{event['threshold']:.3f}"))
    return "<div class='facts'>" + "".join(facts) + "</div>", bool(spans)


_CSS = """
@page { size: A4; margin: 14mm; }
html { font-size: 11pt; }
body {
  font-family: "Segoe UI", Helvetica, Arial, sans-serif;
  color: #212121;
  line-height: 1.4;
  margin: 0 auto;
  max-width: 980px;
  padding: 1.25rem 1rem 2rem;
}
h1, h2, h3 { color: #212121; font-weight: 650; line-height: 1.25; }
h1 { font-size: 1.45rem; margin: 0 0 0.6rem; }
h2 { font-size: 1.2rem; margin: 1.4rem 0 0.5rem; break-after: avoid; page-break-after: avoid; }
h3 { font-size: 1.05rem; margin: 0 0 0.45rem; break-after: avoid; page-break-after: avoid; }
h4 { font-size: 0.95rem; margin: 0.8rem 0 0.25rem; break-after: avoid; page-break-after: avoid; }
p { margin: 0.35rem 0; }
code { background: #f4f4f4; padding: 0.05em 0.35em; border-radius: 3px; }
.meta { color: #424242; }
.event {
  border-top: 1px solid #e0e0e0;
  padding: 0.9rem 0 1.1rem;
}
.facts {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.28rem 1.2rem;
  margin: 0 0 0.75rem;
}
.fact .k { color: #424242; font-weight: 650; }
.note { color: #616161; margin: 0.4rem 0 0.6rem; }
.visual {
  display: grid;
  grid-template-columns: minmax(160px, 34%) minmax(0, 1fr);
  gap: 0.75rem;
  align-items: start;
  break-inside: avoid;
  page-break-inside: avoid;
}
.clip, .plot {
  max-width: 100%;
  height: auto;
  display: block;
}
.clip { border: 2px solid #c62828; border-radius: 4px; }
.legend {
  list-style: none;
  padding: 0;
  margin: 0 0 0.35rem;
}
.legend li { display: inline-block; margin: 0 0.85rem 0.25rem 0; }
.swatch {
  display: inline-block;
  width: 1.7rem;
  height: 0;
  border-top: 3px solid #c62828;
  margin-right: 0.35rem;
  vertical-align: middle;
}
.swatch.dashed { border-top-style: dashed; }
.swatch.dotted { border-top-style: dotted; border-top-color: #424242; }
.swatch.threshold { border-top-style: dashed; border-top-color: #9e9e9e; }
pre {
  background: #fafafa;
  padding: 0.6rem 0.75rem;
  border-radius: 6px;
  white-space: pre-wrap;
  word-break: break-word;
  overflow: visible;
  font-size: 0.82rem;
}
table { border-collapse: collapse; width: 100%; margin: 0.5rem 0 0.8rem; break-inside: avoid; page-break-inside: avoid; }
td, th { border: 1px solid #e0e0e0; padding: 0.35rem 0.55rem; text-align: left; vertical-align: top; }
img { max-width: 100%; height: auto; }
.calibration-media { max-width: 100%; height: auto; border: 2px solid #c62828; border-radius: 4px; }
@media print {
  body { max-width: none; padding: 0; }
  .event { break-inside: auto; }
  .facts, .visual, .legend, table, h2, h3, h4 { break-inside: avoid; page-break-inside: avoid; }
  img, .clip, .plot, .calibration-media { max-width: 100% !important; height: auto !important; }
  pre { break-inside: auto; }
}
"""


def write_html_report(
    session: dict,
    events: list,
    calibration: Optional[dict],
    out_path: Path,
    *,
    include_gifs: bool = True,
) -> Path:
    """Write a self-contained, print-friendly HTML archive to ``out_path``.

    ``include_gifs`` embeds the evidence clips. When it is false, each clip
    is one still of a frame where the anomaly marker is active.
    """
    parts: List[str] = [
        "<!DOCTYPE html>",
        "<html lang='en'><head>",
        "<meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<title>Report: {html.escape(session['id'])}</title>",
        f"<style>{_CSS}</style>",
        "</head><body>",
        f"<h1>Monitoring report: {html.escape(session['name'])}</h1>",
        "<p class='meta'>",
        f"<strong>Run:</strong> {html.escape(session['id'])}<br>",
        f"<strong>Status:</strong> {html.escape(session['status'])}<br>",
        f"<strong>Started:</strong> {html.escape(format_wall_time(session['started_at']))}<br>",
    ]
    if session.get("finished_at"):
        parts.append(
            f"<strong>Finished:</strong> {html.escape(format_wall_time(session['finished_at']))}<br>"
        )
    parts += [
        f"<strong>Events:</strong> {len(events)}<br>",
        f"<strong>Source:</strong> <code>{html.escape(session.get('source') or '')}</code>",
        "</p>",
    ]

    parts.append("<h2>Calibration</h2>")
    if calibration is None:
        parts.append("<p><em>Not recorded.</em></p>")
    else:
        if calibration.get("media"):
            uri = _embedded_media(calibration["media"], include_gifs=include_gifs)
            if uri:
                parts.append(
                    f"<p><img class='calibration-media' src='{uri}' alt='Calibration review'></p>"
                )
        frame = (calibration.get("annotations") or {}).get("frame") or {}
        width = frame.get("width")
        height = frame.get("height")
        fps = frame.get("fps", session.get("fps"))
        meta_bits = []
        if width and height:
            meta_bits.append(
                f"<strong>Frame size:</strong> {int(width)}×{int(height)} px"
            )
        if fps is not None and fps != "":
            meta_bits.append(f"<strong>FPS:</strong> {float(fps):g}")
        if meta_bits:
            parts.append("<p class='meta'>" + " · ".join(meta_bits) + "</p>")
        elements = calibration["annotations"].get("hud_elements", [])
        if elements:
            parts.append("<table><tr><th>HUD</th><th>Text</th><th>Blink (Hz)</th></tr>")
            for element in elements:
                parts.append(
                    "<tr>"
                    f"<td>{html.escape(element['id'])}</td>"
                    f"<td>{html.escape(str(element.get('text') or ''))}</td>"
                    f"<td>{html.escape(str(element.get('blink_hz', 0)))}</td>"
                    "</tr>"
                )
            parts.append("</table>")
        keypoints = len(calibration["annotations"].get("keypoints", []))
        parts.append(f"<p><strong>Feature points:</strong> {keypoints}</p>")
        parts.append(
            "<pre>"
            + html.escape(json.dumps(calibration["thresholds"], indent=2))
            + "</pre>"
        )

    parts.append(f"<h2>Events ({len(events)})</h2>")
    session_start = session.get("started_at")
    calibration_seconds = float(session.get("calibration_seconds") or 0.0)
    for event in events:
        ongoing = event.get("status") == "ongoing"
        title = html.escape(event["anomaly_id"])
        if ongoing:
            title = f"{title} <em>(ongoing)</em>"
        facts, has_suppressed = _event_facts(event, session_start, calibration_seconds)
        parts += [
            "<section class='event'>",
            f"<h3>{title}</h3>",
            facts,
        ]
        if ongoing:
            parts.append(
                "<p class='note'>Evidence clip is generated when the anomaly ends.</p>"
            )
        clip = ""
        if event.get("media"):
            uri = _embedded_media(event["media"], include_gifs=include_gifs)
            if uri:
                clip = f"<img class='clip' src='{uri}' alt='Event evidence'>"
        plot_uri = _data_uri(
            "image/png",
            _png_bytes(
                _fit_height(Image.open(io.BytesIO(_intensity_plot_png(event, calibration_seconds))))
            ),
        )
        plot = (
            _legend_html(has_suppressed)
            + f"<img class='plot' src='{plot_uri}' alt='Intensity plot'>"
        )
        if clip:
            parts.append(f"<div class='visual'>{clip}<div>{plot}</div></div>")
        else:
            parts.append(f"<div class='visual'><div>{plot}</div></div>")
        if event.get("metadata"):
            parts.append("<h4>Detector metadata</h4>")
            parts.append(
                "<pre>"
                + html.escape(
                    json.dumps(metadata_for_display(event["metadata"]), indent=2)
                )
                + "</pre>"
            )
        if event.get("regions"):
            parts.append(
                "<p><strong>Highlighted regions:</strong> "
                f"<code>{html.escape(str(event['regions']))}</code></p>"
            )
        parts.append("</section>")

    parts.append("</body></html>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path
