"""CSV export of session events for offline analysis."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import List, Optional

from amon.util.timefmt import format_offset_wall_time, monitoring_offset

COLUMNS = (
    "event_id",
    "anomaly_id",
    "detector",
    "status",
    "start_s",
    "end_s",
    "duration_s",
    "max_intensity",
    "threshold",
    "start_time",
    "end_time",
    "media",
)


def _wall_time(session_start: Optional[float], offset_s: float) -> str:
    if session_start is None:
        return ""
    return format_offset_wall_time(session_start, offset_s)


def write_events_csv(session: dict, events: List[dict], out_path: Path) -> Path:
    """Write one row per anomaly event; returns ``out_path``.

    ``start_s`` / ``end_s`` are seconds since monitoring began (after
    calibration).  ``start_time`` / ``end_time`` are absolute wall clock.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    session_start = session.get("started_at")
    calibration = float(session.get("calibration_seconds") or 0.0)

    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for event in events:
            writer.writerow(
                {
                    "event_id": event["id"],
                    "anomaly_id": event["anomaly_id"],
                    "detector": event["detector"],
                    "status": event.get("status") or "completed",
                    "start_s": f"{monitoring_offset(event['start'], calibration):.3f}",
                    "end_s": f"{monitoring_offset(event['end'], calibration):.3f}",
                    "duration_s": f"{event['duration']:.3f}",
                    "max_intensity": f"{event['max_intensity']:.6f}",
                    "threshold": f"{event['threshold']:.6f}",
                    "start_time": _wall_time(session_start, event["start"]),
                    "end_time": (
                        ""
                        if event.get("status") == "ongoing"
                        else _wall_time(session_start, event["end"])
                    ),
                    "media": event.get("media") or "",
                }
            )
    return out_path
