"""Frame-level detections are merged into anomaly events here.

An event opens when an anomaly's intensity reaches its calibrated
threshold and closes once the intensity stayed below the threshold for a
configurable cooldown, so a continuous anomaly yields exactly one event.

A configurable *exclusion hierarchy* suppresses side-effects of a primary
anomaly (e.g. a flickering screen would otherwise also trigger HUD and
spatial detections).  Rules map a suppressor pattern to target patterns:

- ``*`` matches one or more path characters with **no** capture binding
  (``hud/*/text`` matches any element's text channel).
- ``#`` matches one path segment and **binds** across suppressor and
  target when both sides use the same number of ``#`` markers
  (``hud/#/size`` → ``hud/#/text`` only suppresses the *same* element).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from amon.model import AnomalyEvent

log = logging.getLogger("amon.runtime.aggregate")


def _compile_pattern(pattern: str) -> Tuple[re.Pattern, int]:
    """Compile a suppression pattern into ``(regex, hash_capture_count)``.

    ``*`` → non-capturing ``(?:.+)`` (any span, no binding).
    ``#`` → capturing ``([^/]+)`` (one segment, used for same-scope rules).
    """
    if pattern == "*":
        return re.compile("^.+$"), 0

    pieces: List[str] = []
    hash_count = 0
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            pieces.append("(?:.+)")
            i += 1
        elif ch == "#":
            pieces.append("([^/]+)")
            hash_count += 1
            i += 1
        else:
            j = i
            while j < len(pattern) and pattern[j] not in "*#":
                j += 1
            pieces.append(re.escape(pattern[i:j]))
            i = j
    return re.compile("^" + "".join(pieces) + "$"), hash_count


def _substitute_hashes(pattern: str, captures: Tuple[str, ...]) -> str:
    for capture in captures:
        pattern = pattern.replace("#", capture, 1)
    return pattern


class SuppressionRules:
    """Evaluates the exclusion hierarchy from the aggregation config."""

    def __init__(self, rules: Dict[str, List[str]]):
        self._rules = []
        for sup, targets in (rules or {}).items():
            sup_re, hash_count = _compile_pattern(sup)
            compiled_targets = [
                (target, *_compile_pattern(target)) for target in targets
            ]
            self._rules.append((sup_re, hash_count, compiled_targets))

    def suppressed(self, anomaly_id: str, active: Iterable[str]) -> bool:
        """True if ``anomaly_id`` is suppressed by any *other* active anomaly."""
        return self.suppressor_of(anomaly_id, active) is not None

    def suppressor_of(
        self, anomaly_id: str, active: Iterable[str]
    ) -> Optional[str]:
        """Return the active anomaly ID that suppresses ``anomaly_id``, if any."""
        for suppressor in active:
            if suppressor == anomaly_id:
                continue
            for sup_re, hash_count, targets in self._rules:
                match = sup_re.match(suppressor)
                if not match:
                    continue
                captures = match.groups()
                for target, target_re, target_hashes in targets:
                    if hash_count and target_hashes == hash_count:
                        if _substitute_hashes(target, captures) == anomaly_id:
                            return suppressor
                    elif target_re.match(anomaly_id):
                        return suppressor
        return None


@dataclass
class Reading:
    """One anomaly measurement for the current frame."""

    intensity: float
    threshold: float
    detector: str


@dataclass
class _OpenEvent:
    event: AnomalyEvent
    last_above: float
    cooling: bool = False  # True after the first below-threshold frame


class EventAggregator:
    """Stateful aggregation of per-frame readings into :class:`AnomalyEvent`.

    Config keys (see ``aggregation`` section of the config file):
    ``cooldown_seconds``, ``min_duration_seconds``, ``max_timeline_points``
    and ``suppresses``.
    """

    def __init__(self, config: dict):
        self.cooldown = float(config.get("cooldown_seconds", 1.0))
        self.min_duration = float(config.get("min_duration_seconds", 0.5))
        self.max_points = int(config.get("max_timeline_points", 2000))
        self.linger = float(config.get("suppression_linger_seconds", 2.5))
        self.rules = SuppressionRules(config.get("suppresses", {}))
        self._open: Dict[str, _OpenEvent] = {}
        self._streaks: Dict[str, Tuple[float, float]] = (
            {}
        )  # aid -> (streak start, last raw)
        # aid -> suppressor id for the current contiguous suppression streak
        self._suppress_streak: Dict[str, str] = {}
        # Spans where the detection score was at or above threshold and a
        # suppressor blocked the event. Closed spans are drained by the pipeline.
        self._open_suppression: Dict[str, dict] = {}
        self._closed_suppression: Dict[str, List[dict]] = {}

    def open_suppression(self, anomaly_id: str) -> Optional[dict]:
        """Span still blocked on the latest frame, or ``None``."""
        span = self._open_suppression.get(anomaly_id)
        return dict(span) if span is not None else None

    def open_suppressions(self) -> Dict[str, dict]:
        """Every channel still blocked on the latest frame."""
        return {aid: dict(span) for aid, span in self._open_suppression.items()}

    def pop_closed_suppression_spans(self) -> Dict[str, List[dict]]:
        """Return and clear spans that finished on this or a previous frame."""
        closed = {
            aid: [dict(span) for span in spans]
            for aid, spans in self._closed_suppression.items()
            if spans
        }
        self._closed_suppression.clear()
        return closed

    def _track_suppression_spans(self, t: float) -> None:
        """Record contiguous frames the aggregator has already marked suppressed.

        ``_suppress_streak`` holds the blocker for every channel that is
        above its detection threshold and blocked on this frame. A change
        of blocker starts a new span. Leaving the map ends the span.
        """
        for aid, blocker in self._suppress_streak.items():
            span = self._open_suppression.get(aid)
            if span is None or span["suppressor"] != blocker:
                if span is not None:
                    self._closed_suppression.setdefault(aid, []).append(span)
                self._open_suppression[aid] = {
                    "start": t,
                    "end": t,
                    "suppressor": blocker,
                }
            else:
                span["end"] = t
        for aid in list(self._open_suppression):
            if aid not in self._suppress_streak:
                self._closed_suppression.setdefault(aid, []).append(
                    self._open_suppression.pop(aid)
                )

    def update(
        self, t: float, readings: Dict[str, Reading]
    ) -> Tuple[List[str], List[AnomalyEvent], List[str]]:
        """Process one frame's readings.

        Returns ``(opened ids, closed events, discarded ids)`` where
        discarded ids belong to events dropped for being shorter than
        ``min_duration_seconds``.
        """
        raw = {aid for aid, r in readings.items() if r.intensity >= r.threshold}
        for aid in raw:
            start, last = self._streaks.get(aid, (t, t))
            self._streaks[aid] = (t if t - last > self.cooldown else start, t)
        # Drop streak rows that can no longer affect linger so the map cannot
        # grow without bound over multi-day runs with many dynamic IDs.
        streak_ttl = self.linger + self.cooldown
        for aid in [
            aid for aid, (_, last) in self._streaks.items() if t - last > streak_ttl
        ]:
            del self._streaks[aid]
        # Suppression is instantaneous for currently raw anomalies.  On top,
        # *sustained* suppressors keep their grip for a short linger after
        # subsiding: windowed metrics of suppressed detectors (e.g. HUD blink
        # rates) need time to drain the primary anomaly's side-effects.
        # Momentary spikes get no linger so they cannot mask real follow-ups.
        suppressors = set(raw)
        for aid, (start, last) in self._streaks.items():
            if last - start >= self.min_duration and t - last <= self.linger:
                suppressors.add(aid)

        firing: set = set()
        currently_suppressed: set = set()
        for aid in raw:
            blocker = self.rules.suppressor_of(aid, suppressors)
            reading = readings[aid]
            if blocker is not None:
                currently_suppressed.add(aid)
                if self._suppress_streak.get(aid) != blocker:
                    log.debug(
                        "t=%.3fs SUPPRESSED %s: intensity=%.4f >= threshold=%.4f "
                        "(detector=%s) blocked by suppressor %s — will NOT become "
                        "an anomaly while this suppressor is active "
                        "(raw_above_threshold=%s linger_eligible=%s)",
                        t,
                        aid,
                        reading.intensity,
                        reading.threshold,
                        reading.detector,
                        blocker,
                        sorted(raw),
                        sorted(suppressors - raw),
                    )
                    self._suppress_streak[aid] = blocker
            else:
                firing.add(aid)

        for aid in list(self._suppress_streak):
            if aid not in currently_suppressed:
                log.debug(
                    "t=%.3fs SUPPRESSION_END %s: no longer blocked (was suppressed by %s)",
                    t,
                    aid,
                    self._suppress_streak.pop(aid),
                )
        self._track_suppression_spans(t)

        opened: List[str] = []
        closed: List[AnomalyEvent] = []
        discarded: List[str] = []
        # Dynamic channels (e.g. hud/<slug>/new) may vanish from readings when
        # the overlay disappears — treat missing open IDs as intensity 0 so
        # cooldown can close them instead of leaving them stuck until flush.
        absent_open = [
            aid for aid in self._open if aid not in readings
        ]
        for aid in absent_open:
            state = self._open[aid]
            readings[aid] = Reading(
                intensity=0.0,
                threshold=state.event.threshold,
                detector=state.event.detector,
            )

        for aid, reading in readings.items():
            state = self._open.get(aid)
            if aid in firing:
                if state is None:
                    state = _OpenEvent(
                        event=AnomalyEvent(
                            anomaly_id=aid,
                            detector=reading.detector,
                            start=t,
                            end=t,
                            max_intensity=reading.intensity,
                            threshold=reading.threshold,
                        ),
                        last_above=t,
                    )
                    self._open[aid] = state
                    opened.append(aid)
                    log.debug(
                        "t=%.3fs OPEN %s: intensity=%.4f >= threshold=%.4f "
                        "(detector=%s); stays open until below threshold for "
                        "cooldown=%.2fs, then kept only if duration >= "
                        "min_duration=%.2fs",
                        t,
                        aid,
                        reading.intensity,
                        reading.threshold,
                        reading.detector,
                        self.cooldown,
                        self.min_duration,
                    )
                else:
                    state.cooling = False
                state.last_above = t
                state.event.max_intensity = max(
                    state.event.max_intensity, reading.intensity
                )
                self._append_point(state, t, reading.intensity)
            elif state is not None:
                self._append_point(state, t, reading.intensity)
                below_for = t - state.last_above
                if not state.cooling:
                    state.cooling = True
                    log.debug(
                        "t=%.3fs COOLDOWN_START %s: intensity=%.4f dropped below "
                        "threshold=%.4f after being above since %.3fs "
                        "(peak_so_far=%.4f); close after cooldown=%.2fs below",
                        t,
                        aid,
                        reading.intensity,
                        reading.threshold,
                        state.event.start,
                        state.event.max_intensity,
                        self.cooldown,
                    )
                if below_for >= self.cooldown:
                    duration_so_far = state.last_above - state.event.start
                    event = self._close(aid)
                    if event:
                        closed.append(event)
                        log.debug(
                            "t=%.3fs CLOSE %s: %.3fs-%.3fs (duration=%.3fs, "
                            "peak=%.4f, threshold=%.4f) — will be reported",
                            t,
                            aid,
                            event.start,
                            event.end,
                            event.duration,
                            event.max_intensity,
                            event.threshold,
                        )
                    else:
                        discarded.append(aid)
                        log.debug(
                            "t=%.3fs DISCARD %s: was above threshold %.3fs-%.3fs "
                            "(duration=%.3fs) but shorter than "
                            "min_duration_seconds=%.2fs — NOT reported as an anomaly",
                            t,
                            aid,
                            state.event.start,
                            state.last_above,
                            duration_so_far,
                            self.min_duration,
                        )
        return opened, closed, discarded

    def peek_open(self) -> Dict[str, AnomalyEvent]:
        """Snapshots of still-open events with ``end`` set to last-above time."""
        snapshots: Dict[str, AnomalyEvent] = {}
        for aid, state in self._open.items():
            event = state.event
            snapshots[aid] = AnomalyEvent(
                anomaly_id=event.anomaly_id,
                detector=event.detector,
                start=event.start,
                end=state.last_above,
                max_intensity=event.max_intensity,
                threshold=event.threshold,
                timeline=list(event.timeline),
                metadata=dict(event.metadata),
                regions=list(event.regions),
            )
        return snapshots

    def flush(self) -> Tuple[List[AnomalyEvent], List[str]]:
        """Close all events that are still open (called at stream end).

        Returns ``(completed_events, discarded_anomaly_ids)``.  Discarded IDs
        were open at EOF but shorter than ``min_duration_seconds``.
        """
        still_open = list(self._open)
        if still_open:
            log.debug(
                "flush: closing %d still-open event(s) at stream end: %s",
                len(still_open),
                still_open,
            )
        closed: List[AnomalyEvent] = []
        discarded: List[str] = []
        for aid in still_open:
            event = self._close(aid)
            if event:
                closed.append(event)
                log.debug(
                    "flush CLOSE %s: %.3fs-%.3fs (duration=%.3fs, peak=%.4f)",
                    aid,
                    event.start,
                    event.end,
                    event.duration,
                    event.max_intensity,
                )
            else:
                discarded.append(aid)
                log.debug(
                    "flush DISCARD %s: open at stream end but duration shorter "
                    "than min_duration_seconds=%.2fs",
                    aid,
                    self.min_duration,
                )
        return closed, discarded

    def _close(self, aid: str) -> Optional[AnomalyEvent]:
        state = self._open.pop(aid)
        event = state.event
        event.end = state.last_above
        # Trim the cooldown tail from the timeline and drop glitches.
        event.timeline = [(t, v) for t, v in event.timeline if t <= event.end]
        return event if event.duration >= self.min_duration else None

    def _append_point(self, state: _OpenEvent, t: float, intensity: float) -> None:
        timeline = state.event.timeline
        timeline.append((t, intensity))
        if len(timeline) > self.max_points:
            # Halve resolution but keep the most recent point.
            state.event.timeline = timeline[::2] + timeline[-1:]
