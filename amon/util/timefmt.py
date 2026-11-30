"""Timestamp helpers for reports: wall clock and post-calibration offsets."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Sequence


def format_wall_time(epoch: Optional[float]) -> str:
    """Format a Unix epoch timestamp for display, or em dash when missing."""
    if epoch is None:
        return "—"
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")


def format_offset_wall_time(
    session_start: Optional[float], offset_s: Optional[float]
) -> str:
    """Wall-clock time of a video offset, or em dash when the session start is unknown.

    ``offset_s`` is measured from session/video start (including calibration),
    matching how event times are stored in the database.
    """
    if session_start is None or offset_s is None:
        return "—"
    return format_wall_time(float(session_start) + float(offset_s))


def monitoring_offset(
    video_offset_s: Optional[float], calibration_seconds: float = 0.0
) -> float:
    """Seconds since detection began (video time minus calibration).

    Stored event timestamps include the calibration phase; reports show
    time relative to monitoring start by subtracting ``calibration_seconds``.
    """
    if video_offset_s is None:
        return 0.0
    return float(video_offset_s) - float(calibration_seconds or 0.0)


def shift_timeline(
    timeline: Optional[Sequence[Sequence[float]]],
    calibration_seconds: float = 0.0,
) -> List[List[float]]:
    """Shift timeline sample times onto the post-calibration clock."""
    if not timeline:
        return []
    cal = float(calibration_seconds or 0.0)
    return [[float(point[0]) - cal, point[1]] for point in timeline]