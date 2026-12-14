"""GIF generation and annotation for event evidence and calibration review."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union

import cv2
import numpy as np
from PIL import Image

from amon.model import AnomalyEvent, Box

HIGHLIGHT = (0, 0, 255)  # BGR red for anomaly regions
KEYPOINT = (0, 200, 0)  # BGR green for tracked feature points
HUD_BOX = (255, 128, 0)  # BGR blue-ish for HUD element markers

#: (timestamp, BGR image) pairs as captured by the pipeline's ring buffer.
TimedFrames = Sequence[Tuple[float, np.ndarray]]


def write_gif(frames: List[np.ndarray], path: Union[str, Path], fps: float) -> str:
    """Write BGR frames as an animated GIF and return the path."""
    images = [Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)) for f in frames]
    if not images:
        raise ValueError("cannot write a GIF without frames")

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    images[0].save(
        str(path),
        save_all=True,
        append_images=images[1:],
        duration=int(1000 / fps),
        loop=0,
    )
    return str(path)


def subsample(
    frames: TimedFrames, source_fps: float, target_fps: float
) -> List[Tuple[float, np.ndarray]]:
    """Reduce the frame rate to ``target_fps`` by dropping frames."""
    stride = max(1, int(round(source_fps / max(target_fps, 1e-6))))
    return list(frames)[::stride]


def regions_at(
    timeline: Sequence[Tuple[float, Sequence[Box]]],
    timestamp: float,
    fallback: Sequence[Box] = (),
) -> List[Box]:
    """Latest non-empty boxes at or before ``timestamp`` (else ``fallback``)."""
    chosen: List[Box] = [tuple(box) for box in fallback]  # type: ignore[misc]
    for t, boxes in timeline:
        if t > timestamp:
            break
        if boxes:
            chosen = [tuple(box) for box in boxes]  # type: ignore[misc]
    return chosen


def write_event_gif(
    frames: TimedFrames,
    event: AnomalyEvent,
    path: Union[str, Path],
    fps: float,
    gif_fps: float,
    region_timeline: Optional[Sequence[Tuple[float, Sequence[Box]]]] = None,
) -> str:
    """Render an event evidence GIF, highlighting affected regions.

    When ``region_timeline`` is provided, each frame uses the latest known
    box at that time and **keeps** drawing it for the rest of the clip —
    including after ``event.end``.  That way a ``hud/*/new`` overlay that
    rewrites its glyphs (or briefly drops out of detection) stays marked
    for as long as evidence frames were captured, not only during the
    aggregator's open window.

    Without a timeline, ``event.regions`` is drawn for
    ``event.start`` … ``event.end`` as before.
    """
    selected = subsample(frames, fps, gif_fps)
    timeline = list(region_timeline or [])
    rendered = []
    for t, image in selected:
        canvas = image.copy()
        if timeline:
            # Carry the last non-empty box forward through the whole clip so
            # the marker survives content changes and short detection gaps.
            boxes = regions_at(timeline, t, ())
            if not boxes and t >= event.start:
                boxes = [tuple(box) for box in (event.regions or [])]  # type: ignore[misc]
        elif event.start <= t <= event.end:
            boxes = list(event.regions or [])
        else:
            boxes = []
        if boxes:
            for box in boxes:
                _draw_box(canvas, box, HIGHLIGHT)
            cv2.putText(
                canvas,
                event.anomaly_id,
                (6, canvas.shape[0] - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                HIGHLIGHT,
                1,
                cv2.LINE_AA,
            )
        rendered.append(canvas)
    return write_gif(rendered, path, min(gif_fps, fps))



# Cap height of FONT_HERSHEY_SIMPLEX at scale 1 (cv2.getTextSize).
_SIMPLEX_UNIT_PX = 27.0
# Label height, box stroke and keypoint radius as a fraction of the frame's
# shorter side. A fixed pixel size is huge on a small feed and, once a large
# feed is shown at the report's display width, too small to read.
_LABEL_FRACTION = 0.032
_STROKE_FRACTION = 0.0035
_KEYPOINT_FRACTION = 0.007


def _overlay_style(image: np.ndarray) -> Tuple[float, int, int]:
    """Font scale, stroke thickness and keypoint radius for this frame."""
    short = max(1, min(int(image.shape[0]), int(image.shape[1])))
    label_px = _LABEL_FRACTION * short
    font_scale = label_px / _SIMPLEX_UNIT_PX
    thickness = max(1, int(round(_STROKE_FRACTION * short)))
    radius = max(1, int(round(_KEYPOINT_FRACTION * short)))
    return font_scale, thickness, radius


def annotate_calibration(image: np.ndarray, annotations: dict) -> np.ndarray:
    """Draw keypoints, HUD boxes, texts and blink frequencies on a frame.

    Stroke, type and keypoint size stay a constant fraction of the frame,
    so a small feed and a large one read the same way when displayed.
    """
    canvas = image.copy()
    font_scale, thickness, radius = _overlay_style(canvas)
    for x, y in annotations.get("keypoints", []):
        cv2.circle(canvas, (int(x), int(y)), radius, KEYPOINT, -1, cv2.LINE_AA)
    for element in annotations.get("hud_elements", []):
        x, y, w, h = [int(v) for v in element["box"]]
        _draw_box(canvas, (x, y, w, h), HUD_BOX, thickness)
        blink = element.get("blink_hz", 0)
        label = f"{element.get('text') or element['id']}" + (
            f" @ {blink:g} Hz" if blink else ""
        )
        (_text_w, text_h), _baseline = cv2.getTextSize(
            label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, thickness
        )
        gap = max(1, int(round(text_h * 0.35)))
        margin = max(2, thickness)
        if y < text_h + gap:
            text_y = min(canvas.shape[0] - gap, y + h + text_h + gap)
        else:
            text_y = y - gap
        cv2.putText(
            canvas,
            label,
            (max(margin, x - margin), text_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            HUD_BOX,
            thickness,
            cv2.LINE_AA,
        )
    return canvas


def write_calibration_gif(
    frames: TimedFrames,
    annotations: dict,
    path: Union[str, Path],
    fps: float,
    gif_fps: float,
) -> str:
    """Render the annotated calibration review GIF."""
    selected = subsample(frames, fps, gif_fps)
    rendered = [annotate_calibration(image, annotations) for _, image in selected]
    return write_gif(rendered, path, min(gif_fps, fps))


def _draw_box(
    canvas: np.ndarray,
    box: Box,
    color: Tuple[int, int, int],
    thickness: int = 1,
) -> None:
    x, y, w, h = [int(v) for v in box]
    cv2.rectangle(canvas, (x, y), (x + w, y + h), color, thickness)
