"""Wall-clock timestamp formatting for reports."""
from __future__ import annotations

from datetime import datetime
from typing import Optional


def format_wall_time(epoch: Optional[float]) -> str:
    """Format a Unix epoch timestamp for display, or em dash when missing."""
    if epoch is None:
        return "—"
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")


def format_offset_wall_time(
    session_start: Optional[float], offset_s: Optional[float]
) -> str:
    """Wall-clock time of a video offset, or em dash when the session start is unknown."""
    if session_start is None or offset_s is None:
        return "—"
    return format_wall_time(float(session_start) + float(offset_s))
