"""The real-time monitoring pipeline.

Lifecycle:

1. **Calibration** - frames are fed to all detectors in calibration mode
   for the configured duration.  Afterwards :meth:`Detector.finish_calibration`
   derives thresholds, detectors switch to detection mode and an annotated
   calibration review job is handed to the background worker.
2. **Monitoring** - each frame's detector intensities are compared against
   the calibrated thresholds by the :class:`~amon.runtime.aggregate.EventAggregator`.
   While an event is open the pipeline captures an evidence clip (a little
   lead-in from the ring buffer plus up to ``media.max_clip_seconds``) and
   also persists the event as ``ongoing`` so a live report refresh can show
   it.  Finalised events are enqueued to the :class:`~amon.runtime.worker.BackgroundWorker`
   so GIF encoding and database writes never block frame processing.

Every frame from the video source first passes through
:class:`~amon.util.preprocess.FramePreprocessor` (``preprocessing`` config).

The pipeline runs until the source is exhausted, ``stop`` is set, or the
process receives SIGINT (Ctrl-C) or SIGTERM.  An interrupt closes open
anomalies (same path as end-of-stream) before the session is finished.
"""

from __future__ import annotations

import logging
import signal
import time
from collections import deque
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from amon.runtime.aggregate import EventAggregator, Reading
from amon.runtime.db import Database
from amon.detectors import Detector
from amon.util.logging_setup import attach_session_log
from amon.model import AnomalyEvent, Frame
from amon.util.names import generate_session_id
from amon.plugins import instantiate
from amon.util.preprocess import FramePreprocessor
from amon.sources import VideoSource, source_label
from amon.runtime.worker import BackgroundWorker

log = logging.getLogger("amon.runtime.pipeline")


def _compact_series(
    series: List[Tuple[float, float]],
    start: float,
    end: float,
    limit: int = 800,
) -> List[Tuple[float, float]]:
    """Keep a plottable series, including the samples that show the crossings."""
    if len(series) <= limit:
        return list(series)
    stride = max(1, len(series) // (limit - 8))
    chosen = set(range(0, len(series), stride))
    chosen.add(0)
    chosen.add(len(series) - 1)
    before = [i for i, (t, _) in enumerate(series) if t < start]
    after = [i for i, (t, _) in enumerate(series) if t > end]
    if before:
        chosen.add(before[-1])
    if after:
        chosen.add(after[0])
    values = [v for _, v in series]
    chosen.add(values.index(min(values)))
    chosen.add(values.index(max(values)))
    return [series[i] for i in sorted(chosen)]


def _install_terminate_as_interrupt():
    """Make SIGTERM raise KeyboardInterrupt, like Ctrl-C (SIGINT).

    Returns the previous handler so it can be restored, or ``None`` when the
    platform does not allow installing it.
    """
    if not hasattr(signal, "SIGTERM"):
        return None
    previous = signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGTERM, signal.default_int_handler)
    except (OSError, ValueError):
        return None
    return previous


def _restore_signal(signum, previous) -> None:
    if previous is None or signum is None:
        return
    try:
        signal.signal(signum, previous)
    except (OSError, ValueError):
        pass


def _preprocessing_scale(config: dict):
    """Percent scale from config, including when the section was loaded as null."""
    section = config.get("preprocessing") or {}
    scale = section.get("scale", 100)
    return 100 if scale is None else scale


#: Length of the annotated calibration review clip.
CALIBRATION_CLIP_SECONDS = 2.0

#: How often ongoing events are refreshed in the DB for live report views.
#: Measured in wall-clock seconds (not video timestamps) so non-realtime
#: file playback — which can run many times faster than the GIF worker —
#: does not flood the bounded background queue with open refreshes.
OPEN_SYNC_INTERVAL_SECONDS = 1.0


class Pipeline:
    """Runs one monitoring session as described in the module docstring.

    ``source``, ``detectors`` and ``worker`` are normally instantiated from
    the configuration but can be injected for testing.
    """

    def __init__(
        self,
        config: dict,
        source: Optional[VideoSource] = None,
        detectors: Optional[List[Detector]] = None,
        worker: Optional[BackgroundWorker] = None,
    ):
        self.config = config
        self.source = source or instantiate(config["video_source"])
        self.detectors = (
            detectors
            if detectors is not None
            else [instantiate(spec) for spec in config["detectors"]]
        )
        self.aggregator = EventAggregator(config["aggregation"])
        self._preprocess = FramePreprocessor(config.get("preprocessing"))
        self.session_id: Optional[str] = None

        data_dir = Path(config["data_dir"])
        self.db_path = data_dir / "amon.sqlite"
        self.media_dir = data_dir / "media"
        self._worker = worker

        media_cfg = config["media"]
        self._lead = float(media_cfg["lead_seconds"])
        self._max_clip = float(media_cfg["max_clip_seconds"])
        self._gif_fps = float(media_cfg.get("gif_max_fps", 10.0))
        self._detector_of: Dict[str, Detector] = {}
        self._clips: Dict[str, List[Tuple[float, np.ndarray]]] = {}
        self._region_timelines: Dict[str, List[Tuple[float, list]]] = {}
        self._enrichment: Dict[str, Tuple[dict, list]] = {}
        self._last_open_sync = time.monotonic()
        self._max_clip_frames: int = 0  # set once fps is known in run()
        self._clip_interval = 0.0
        self._worker_check_counter = 0
        self._frame_size: Optional[Tuple[int, int]] = None  # (width, height)
        # Per-channel measured samples (physical scale) kept for the plot's
        # lead-in, plus the series of each event that is still open.
        self._measure_history: Dict[str, deque] = {}
        self._plot_open: Dict[str, List[Tuple[float, float]]] = {}
        self._prev_frame_t: Optional[float] = None
        # Measured samples while a suppression span is open, spans already
        # tied to the current event, and events whose post-end block is
        # still being recorded.
        self._suppress_trace: Dict[str, List[Tuple[float, float]]] = {}
        self._event_spans: Dict[str, List[dict]] = {}
        self._deferred: Dict[str, dict] = {}
        self._closed_this_frame: Dict[str, List[dict]] = {}

    def run(self, max_frames: Optional[int] = None, stop=None) -> str:
        """Process the stream until it ends; returns the session ID."""
        fps = self.source.fps
        calibration_end = float(self.config["calibration"]["duration_seconds"])
        ring: deque = deque(
            maxlen=int(max(self._lead, CALIBRATION_CLIP_SECONDS) * fps) + 4
        )
        # Cap evidence at GIF rate — full-rate HD frames in the queue OOMs fast.
        clip_fps = min(fps, max(self._gif_fps, 1e-6))
        self._clip_interval = 1.0 / clip_fps
        self._max_clip_frames = int((self._lead + self._max_clip) * clip_fps) + 4

        db = Database(self.db_path)
        existing = {row["id"] for row in db.list_sessions()}
        self.session_id = generate_session_id(existing=existing)
        db.create_session(
            self.session_id,
            self.config["session_name"],
            source_label(self.config["video_source"]),
            fps,
            calibration_seconds=calibration_end,
        )
        db.close()

        log_path = attach_session_log(self.config, self.session_id)
        worker = self._worker or BackgroundWorker(
            self.db_path, self.media_dir, self.session_id, self.config["media"]
        )
        worker.start()
        log.info(
            "session %s started (calibrating for %.1fs)",
            self.session_id,
            calibration_end,
        )
        log.debug(
            "session %s details: fps=%.3f source=%s log_file=%s",
            self.session_id,
            fps,
            source_label(self.config["video_source"]),
            log_path,
        )

        calibrated = False
        last_t = 0.0
        interrupted = False
        previous_sigterm = _install_terminate_as_interrupt()
        try:
            try:
                for frame in self.source.frames():
                    if stop is not None and stop.is_set():
                        break
                    if max_frames is not None and frame.index >= max_frames:
                        break
                    self._ensure_worker_alive(worker)
                    frame = self._preprocess(frame)
                    if self._frame_size is None:
                        height, width = frame.image.shape[:2]
                        self._frame_size = (width, height)
                        scale = _preprocessing_scale(self.config)
                        log.info(
                            "frame size %dx%d @ %.2f fps (preprocessing scale %s%%)",
                            width,
                            height,
                            fps,
                            scale,
                        )
                        if not calibrated and calibration_end > 0:
                            log.info(
                                "starting calibration for %.1f seconds",
                                calibration_end,
                            )
                    last_t = frame.timestamp
                    ring.append((frame.timestamp, frame.image))

                    if not calibrated and frame.timestamp >= calibration_end:
                        self._finish_calibration(worker, ring, fps)
                        calibrated = True
                    if not calibrated:
                        for detector in self.detectors:
                            detector.process(frame)
                        self._prev_frame_t = frame.timestamp
                        continue

                    self._monitor_frame(frame, ring, worker, fps)
                    self._prev_frame_t = frame.timestamp
            except KeyboardInterrupt:
                # Ctrl-C / SIGTERM: leave the loop, then close open anomalies
                # the same way end-of-stream does.  A second interrupt during
                # that close still falls through to ``finally``.
                interrupted = True
                log.info(
                    "interrupt received — closing open anomalies before exit"
                )
            self._close_open_anomalies(worker, fps)
        finally:
            _restore_signal(signal.SIGTERM, previous_sigterm)
            worker.close()
            self.source.close()
            db = Database(self.db_path)
            lingering = db.finalize_lingering_ongoing(self.session_id)
            if lingering:
                log.warning(
                    "promoted %d lingering ongoing event(s) to completed at "
                    "session end (background finalize did not finish in time)",
                    lingering,
                )
            db.finish_session(self.session_id)
            db.close()
            log.info(
                "session %s finished%s",
                self.session_id,
                " (interrupted)" if interrupted else "",
            )
        if interrupted:
            raise KeyboardInterrupt
        return self.session_id

    def _close_open_anomalies(self, worker: BackgroundWorker, fps: float) -> None:
        """Flush the aggregator so anomalies still open become completed events."""
        closed_at_end, discarded_at_end = self.aggregator.flush()
        for anomaly_id in discarded_at_end:
            self._clips.pop(anomaly_id, None)
            self._region_timelines.pop(anomaly_id, None)
            self._enrichment.pop(anomaly_id, None)
            self._plot_open.pop(anomaly_id, None)
            self._event_spans.pop(anomaly_id, None)
            self._suppress_trace.pop(anomaly_id, None)
            self._deferred.pop(anomaly_id, None)
            self._forget_dynamic_channel(anomaly_id)
            worker.submit_discard(anomaly_id)
        for event in closed_at_end:
            self._finalize_event(event, worker, fps)
        self._flush_deferred(worker, fps)

    def _ensure_worker_alive(self, worker: BackgroundWorker) -> None:
        """Fail fast if the background process died (otherwise the queue fills)."""
        self._worker_check_counter += 1
        # Check every ~2s at 20 FPS without paying is_alive every frame.
        if self._worker_check_counter % 40 != 0:
            return
        is_alive = getattr(worker, "is_alive", None)
        if callable(is_alive) and not is_alive():
            raise RuntimeError(
                "background worker process died — aborting to avoid unbounded "
                "queue growth"
            )

    # --- calibration hand-off ------------------------------------------------
    def _finish_calibration(
        self, worker: BackgroundWorker, ring: deque, fps: float
    ) -> None:
        thresholds: Dict[str, dict] = {}
        annotations: dict = {}
        for detector in self.detectors:
            result = detector.finish_calibration()
            thresholds[detector.name] = result.thresholds
            annotations.update(result.annotations)
            for anomaly_id in result.thresholds:
                self._detector_of[anomaly_id] = detector
        if self._frame_size is not None:
            width, height = self._frame_size
            scale = _preprocessing_scale(self.config)
            annotations["frame"] = {
                "width": int(width),
                "height": int(height),
                "fps": float(fps),
                "scale_percent": float(scale if scale is not None else 100),
            }
            log.info(
                "calibration frame geometry: %dx%d @ %.2f fps",
                width,
                height,
                fps,
            )
        clip = [(t, img) for t, img in ring][-int(CALIBRATION_CLIP_SECONDS * fps) :]
        worker.submit_calibration(thresholds, annotations, clip, fps)
        log.info("calibration complete: %d anomalies armed", len(self._detector_of))
        for detector in self.detectors:
            for anomaly_id, value in sorted(detector.thresholds().items()):
                log.debug(
                    "calibrated threshold %s = %.6f (detector=%s)",
                    anomaly_id,
                    value,
                    detector.name,
                )
        for key, items in annotations.items():
            if isinstance(items, list):
                log.debug("calibration annotation %s: %d item(s)", key, len(items))
            else:
                log.debug("calibration annotation %s: %r", key, type(items).__name__)

    # --- monitoring ------------------------------------------------------------
    def _monitor_frame(
        self, frame: Frame, ring: deque, worker: BackgroundWorker, fps: float
    ) -> None:
        readings: Dict[str, Reading] = {}
        for detector in self.detectors:
            # Process first so detectors can register dynamic channels
            # (e.g. hud/<slug>/new) into their threshold map.
            intensities = detector.process(frame)
            calibrated = detector.thresholds()
            for anomaly_id, intensity in intensities.items():
                readings[anomaly_id] = Reading(
                    intensity, calibrated[anomaly_id], detector.name
                )
                self._detector_of.setdefault(anomaly_id, detector)

        self._record_frame_measurements(frame.timestamp)
        opened, closed, discarded = self.aggregator.update(frame.timestamp, readings)
        self._note_suppression(frame.timestamp)
        if opened or closed or discarded:
            log.debug(
                "t=%.3fs aggregation: opened=%s closed=%s discarded=%s",
                frame.timestamp,
                opened,
                [event.anomaly_id for event in closed],
                discarded,
            )

        for anomaly_id in discarded:  # too short to report - free capture state
            self._clips.pop(anomaly_id, None)
            self._region_timelines.pop(anomaly_id, None)
            self._enrichment.pop(anomaly_id, None)
            self._plot_open.pop(anomaly_id, None)
            self._event_spans.pop(anomaly_id, None)
            self._suppress_trace.pop(anomaly_id, None)
            self._forget_dynamic_channel(anomaly_id)
            worker.submit_discard(anomaly_id)

        for anomaly_id in opened:
            self._seed_plot(anomaly_id)
            self._attach_carry(anomaly_id, frame.timestamp)
            detector = self._detector_of[anomaly_id]
            boxes = [list(box) for box in detector.regions(anomaly_id)]
            self._enrichment[anomaly_id] = (detector.metadata(anomaly_id), boxes)
            # Start the evidence clip with lead-in frames from the ring buffer,
            # already subsampled to GIF rate so queue payloads stay small.
            lead_start = frame.timestamp - self._lead
            self._clips[anomaly_id] = self._subsample_clip(
                [(t, img) for t, img in ring if t >= lead_start]
            )
            self._region_timelines[anomaly_id] = (
                [(frame.timestamp, boxes)] if boxes else []
            )
            self._publish_open(anomaly_id, worker)

        # Refresh live boxes so GIF markers and ongoing rows follow overlays
        # that rewrite glyphs / resize while the event stays open.
        for anomaly_id in list(self._clips):
            self._refresh_enrichment(anomaly_id)

        now = time.monotonic()
        if now - self._last_open_sync >= OPEN_SYNC_INTERVAL_SECONDS:
            for anomaly_id in self.aggregator.peek_open():
                if anomaly_id not in opened:
                    self._publish_open(anomaly_id, worker)
            self._last_open_sync = now

        for anomaly_id, clip in self._clips.items():
            if (
                clip
                and len(clip) < self._max_clip_frames
                and frame.timestamp <= clip[0][0] + self._lead + self._max_clip
                and frame.timestamp - clip[-1][0] >= self._clip_interval - 1e-9
            ):
                clip.append((frame.timestamp, frame.image))
                # Always record the latest known box (refresh keeps last-known
                # across blink/OCR gaps) so the GIF can mark the overlay for
                # the full evidence window, not only while intensity is high.
                _, boxes = self._enrichment.get(anomaly_id, ({}, []))
                self._region_timelines.setdefault(anomaly_id, []).append(
                    (frame.timestamp, list(boxes))
                )

        for event in closed:
            self._finalize_event(event, worker, fps, frame.timestamp)
        self._advance_deferred(frame.timestamp, worker, fps)

    def _refresh_enrichment(self, anomaly_id: str) -> None:
        """Update metadata/regions from the live detector (keep last boxes on gaps)."""
        detector = self._detector_of.get(anomaly_id)
        if detector is None:
            return
        prev_meta, prev_boxes = self._enrichment.get(anomaly_id, ({}, []))
        boxes = [list(box) for box in detector.regions(anomaly_id)]
        meta = detector.metadata(anomaly_id)
        if not boxes:
            boxes = prev_boxes
        self._enrichment[anomaly_id] = (meta or prev_meta, boxes)

    def _subsample_clip(
        self, frames: List[Tuple[float, np.ndarray]]
    ) -> List[Tuple[float, np.ndarray]]:
        """Keep roughly ``gif_max_fps`` evidence frames from a dense ring slice."""
        if not frames or self._clip_interval <= 0:
            return list(frames)
        out: List[Tuple[float, np.ndarray]] = [frames[0]]
        for timed in frames[1:]:
            if timed[0] - out[-1][0] >= self._clip_interval - 1e-9:
                out.append(timed)
            if len(out) >= self._max_clip_frames:
                break
        return out

    def _plot_context_seconds(self) -> float:
        """Seconds of measured samples kept before an event and after it ends."""
        cooldown = float(self.config.get("aggregation", {}).get("cooldown_seconds", 1.0))
        return max(self._lead, cooldown, 1.0)

    def _calibrated_baseline(self, anomaly_id: str) -> Optional[float]:
        detector = self._detector_of.get(anomaly_id)
        if detector is None:
            return None
        values = detector.calibrated_values()
        if anomaly_id not in values:
            return None
        return float(values[anomaly_id])

    def _record_frame_measurements(self, timestamp: float) -> None:
        """Append this frame's physical measurement for every live channel."""
        reported: Dict[str, float] = {}
        for detector in self.detectors:
            for anomaly_id, value in detector.measurements().items():
                reported[anomaly_id] = float(value)
        for anomaly_id in self._plot_open:
            if anomaly_id not in reported:
                baseline = self._calibrated_baseline(anomaly_id)
                if baseline is not None:
                    reported[anomaly_id] = baseline
        context = self._plot_context_seconds()
        cutoff = timestamp - context - 0.5
        for anomaly_id, value in reported.items():
            ring = self._measure_history.setdefault(anomaly_id, deque())
            ring.append((timestamp, value))
            while ring and ring[0][0] < cutoff:
                ring.popleft()
            series = self._plot_open.get(anomaly_id)
            if series is not None:
                series.append((timestamp, value))

    def _seed_plot(self, anomaly_id: str) -> None:
        """Start an event series with the measured lead-in already in hand."""
        event = self.aggregator.peek_open().get(anomaly_id)
        start = float(event.start) if event is not None else 0.0
        context = self._plot_context_seconds()
        hist = self._measure_history.get(anomaly_id, ())
        series = [(t, v) for t, v in hist if t >= start - context - 1e-9]
        if not any(t < start - 1e-6 for t, _ in series):
            baseline = self._calibrated_baseline(anomaly_id)
            if baseline is not None:
                lead_t = start - context
                prev = self._prev_frame_t
                if prev is not None and lead_t < prev < start - 1e-6:
                    series.insert(0, (prev, baseline))
                if not series or series[0][0] > lead_t + 1e-6:
                    series.insert(0, (lead_t, baseline))
        self._plot_open[anomaly_id] = series

    def _measurement_block(
        self,
        anomaly_id: str,
        series: List[Tuple[float, float]],
        start: float,
        end: float,
    ) -> Optional[dict]:
        if not series:
            return None
        baseline = self._calibrated_baseline(anomaly_id)
        detector = self._detector_of.get(anomaly_id)
        if baseline is None or detector is None:
            return None
        compact = _compact_series(series, start, end)
        return {
            "baseline": baseline,
            "tolerance": abs(float(detector.measurement_tolerance(anomaly_id))),
            "timeline": [[round(t, 4), round(v, 6)] for t, v in compact],
        }

    def _frame_gap(self, timestamp: float) -> float:
        if self._prev_frame_t is None:
            return 0.05
        gap = float(timestamp) - float(self._prev_frame_t)
        return gap if gap > 1e-6 else 0.05

    def _contiguous(self, earlier_end: float, later_start: float, gap: float) -> bool:
        delta = later_start - earlier_end
        return -1e-6 <= delta <= gap * 1.51

    def _latest_measurement(
        self, anomaly_id: str, timestamp: float
    ) -> Optional[float]:
        ring = self._measure_history.get(anomaly_id)
        if not ring:
            return None
        ts, value = ring[-1]
        if abs(ts - timestamp) > 1e-6:
            return None
        return float(value)

    @staticmethod
    def _merge_times(
        series: List[Tuple[float, float]], extra: List[Tuple[float, float]]
    ) -> List[Tuple[float, float]]:
        by_time = {t: v for t, v in series}
        for t, v in extra:
            by_time.setdefault(t, v)
        return sorted(by_time.items())

    @staticmethod
    def _has_span(spans: List[dict], span: dict) -> bool:
        return any(
            abs(float(item["start"]) - float(span["start"])) < 1e-6
            and abs(float(item["end"]) - float(span["end"])) < 1e-6
            and item.get("suppressor") == span.get("suppressor")
            for item in spans
        )

    @staticmethod
    def _span_payload(spans: List[dict]) -> List[dict]:
        return [
            {
                "start": round(float(span["start"]), 4),
                "end": round(float(span["end"]), 4),
                "suppressor": span["suppressor"],
            }
            for span in spans
        ]

    def _note_suppression(self, timestamp: float) -> None:
        """Keep measured samples for spans the aggregator just computed."""
        closed = self.aggregator.pop_closed_suppression_spans()
        open_spans = self.aggregator.open_suppressions()
        for anomaly_id, spans in closed.items():
            trace = self._suppress_trace.get(anomaly_id, [])
            for span in spans:
                span["samples"] = [
                    (ts, value)
                    for ts, value in trace
                    if span["start"] - 1e-9 <= ts <= span["end"] + 1e-9
                ]
            if anomaly_id not in open_spans:
                self._suppress_trace.pop(anomaly_id, None)
            else:
                start = open_spans[anomaly_id]["start"]
                self._suppress_trace[anomaly_id] = [
                    (ts, value) for ts, value in trace if ts >= start - 1e-9
                ]
        for anomaly_id, span in open_spans.items():
            value = self._latest_measurement(anomaly_id, timestamp)
            if value is None:
                continue
            trace = self._suppress_trace.setdefault(anomaly_id, [])
            if not trace or trace[-1][0] != timestamp:
                trace.append((timestamp, value))
            deferred = self._deferred.get(anomaly_id)
            if deferred is not None:
                series = deferred["series"]
                if not series or series[-1][0] != timestamp:
                    series.append((timestamp, value))
        self._closed_this_frame = closed

    def _chain_before(
        self, spans: List[dict], event_start: float, gap: float
    ) -> List[dict]:
        chosen: List[dict] = []
        cursor = event_start
        for span in sorted(spans, key=lambda item: item["end"], reverse=True):
            if self._contiguous(float(span["end"]), cursor, gap):
                chosen.append(span)
                cursor = float(span["start"])
        return chosen

    def _attach_carry(self, anomaly_id: str, timestamp: float) -> None:
        """Prepend the suppressed stretch that ended as this event opened."""
        event = self.aggregator.peek_open().get(anomaly_id)
        if event is None:
            return
        gap = self._frame_gap(timestamp)
        spans = self._chain_before(
            self._closed_this_frame.get(anomaly_id, []), event.start, gap
        )
        if not spans:
            return
        series = self._plot_open.get(anomaly_id)
        if series is None:
            return
        stored = self._event_spans.setdefault(anomaly_id, [])
        extra: List[Tuple[float, float]] = []
        for span in spans:
            if not self._has_span(stored, span):
                stored.append(span)
            extra.extend(span.get("samples") or [])
        self._plot_open[anomaly_id] = self._merge_times(series, extra)

    def _absorb_post_spans(
        self,
        event: AnomalyEvent,
        series: List[Tuple[float, float]],
        spans: List[dict],
        gap: float,
    ) -> List[Tuple[float, float]]:
        """Keep a block that started as this event stopped firing and is suppression."""
        extra: List[Tuple[float, float]] = []
        for span in self._closed_this_frame.get(event.anomaly_id, []):
            if span["start"] < event.end - gap * 1.51:
                continue
            if span["end"] < event.end - 1e-9:
                continue
            if not self._has_span(spans, span):
                spans.append(span)
            extra.extend(span.get("samples") or [])
        return self._merge_times(series, extra)

    def _metadata_with_measurement(
        self,
        anomaly_id: str,
        metadata: dict,
        start: float,
        end: float,
        *,
        keep: bool,
        series: Optional[List[Tuple[float, float]]] = None,
        spans: Optional[List[dict]] = None,
    ) -> dict:
        if series is None:
            if keep:
                series = list(self._plot_open.get(anomaly_id) or [])
            else:
                series = list(self._plot_open.pop(anomaly_id, []) or [])
        if spans is None:
            spans = list(self._event_spans.get(anomaly_id) or [])
            if not keep:
                self._event_spans.pop(anomaly_id, None)
        merged = dict(metadata or {})
        block = self._measurement_block(anomaly_id, series, start, end)
        if block:
            merged["measurement"] = block
        if spans:
            merged["suppressed"] = self._span_payload(spans)
        return merged

    def _publish_open(self, anomaly_id: str, worker: BackgroundWorker) -> None:
        """Persist / refresh an ongoing event so live reports can show it."""
        snapshots = self.aggregator.peek_open()
        event = snapshots.get(anomaly_id)
        if event is None:
            return
        metadata, regions = self._enrichment.get(anomaly_id, ({}, []))
        event.metadata = self._metadata_with_measurement(
            anomaly_id, metadata, event.start, event.end or event.start, keep=True
        )
        event.regions = regions
        worker.submit_open(event)

    def _forget_dynamic_channel(self, anomaly_id: str) -> None:
        """Drop pipeline maps for runtime-only IDs after the event ends."""
        if anomaly_id.endswith("/new"):
            self._detector_of.pop(anomaly_id, None)

    def _finalize_event(
        self,
        event: AnomalyEvent,
        worker: BackgroundWorker,
        fps: float,
        timestamp: Optional[float] = None,
    ) -> None:
        anomaly_id = event.anomaly_id
        metadata, regions = self._enrichment.pop(anomaly_id, ({}, []))
        spans = list(self._event_spans.pop(anomaly_id, []))
        series = list(self._plot_open.pop(anomaly_id, []) or [])
        gap = self._frame_gap(timestamp if timestamp is not None else event.end)
        series = self._absorb_post_spans(event, series, spans, gap)
        clip = self._clips.pop(anomaly_id, [])
        region_timeline = self._region_timelines.pop(anomaly_id, [])
        open_span = self.aggregator.open_suppression(anomaly_id)
        if open_span is not None and open_span["start"] >= event.end - gap * 1.51:
            self._deferred[anomaly_id] = {
                "event": event,
                "metadata": metadata,
                "regions": regions,
                "series": series,
                "spans": spans,
                "clip": clip,
                "fps": fps,
                "region_timeline": region_timeline,
            }
            return
        self._emit_event(
            event, metadata, regions, series, spans, clip, region_timeline, worker, fps
        )

    def _advance_deferred(
        self, timestamp: float, worker: BackgroundWorker, fps: float
    ) -> None:
        for anomaly_id in list(self._deferred):
            item = self._deferred[anomaly_id]
            event = item["event"]
            gap = self._frame_gap(timestamp)
            item["series"] = self._absorb_post_spans(
                event, item["series"], item["spans"], gap
            )
            open_span = self.aggregator.open_suppression(anomaly_id)
            if (
                open_span is not None
                and open_span["start"] >= event.end - gap * 1.51
            ):
                continue
            self._deferred.pop(anomaly_id)
            self._emit_event(
                event,
                item["metadata"],
                item["regions"],
                item["series"],
                item["spans"],
                item["clip"],
                item["region_timeline"],
                worker,
                fps,
            )

    def _flush_deferred(self, worker: BackgroundWorker, fps: float) -> None:
        """Write events whose suppression block was still open at stream end."""
        for anomaly_id in list(self._deferred):
            item = self._deferred.pop(anomaly_id)
            event = item["event"]
            open_span = self.aggregator.open_suppression(anomaly_id)
            if open_span is not None and open_span["start"] >= event.end - 1e-6:
                trace = self._suppress_trace.get(anomaly_id, [])
                open_span = dict(open_span)
                open_span["samples"] = [
                    (ts, value)
                    for ts, value in trace
                    if ts >= open_span["start"] - 1e-9
                ]
                if not self._has_span(item["spans"], open_span):
                    item["spans"].append(open_span)
                item["series"] = self._merge_times(
                    item["series"], open_span["samples"]
                )
            self._emit_event(
                event,
                item["metadata"],
                item["regions"],
                item["series"],
                item["spans"],
                item["clip"],
                item["region_timeline"],
                worker,
                fps,
            )

    def _emit_event(
        self,
        event: AnomalyEvent,
        metadata: dict,
        regions: list,
        series: List[Tuple[float, float]],
        spans: List[dict],
        clip: list,
        region_timeline: list,
        worker: BackgroundWorker,
        fps: float,
    ) -> None:
        event.metadata = self._metadata_with_measurement(
            event.anomaly_id,
            metadata,
            event.start,
            event.end,
            keep=False,
            series=series,
            spans=spans,
        )
        event.regions = regions
        worker.submit_event(event, clip, fps, region_timeline=region_timeline)
        self._forget_dynamic_channel(event.anomaly_id)
        log.info(
            "event %s: %.1fs-%.1fs (%.1fs, peak %.2f)",
            event.anomaly_id,
            event.start,
            event.end,
            event.duration,
            event.max_intensity,
        )
        log.debug(
            "event %s details: threshold=%.4f clip_frames=%d metadata_keys=%s regions=%d",
            event.anomaly_id,
            event.threshold,
            len(clip),
            sorted(event.metadata.keys()),
            len(regions),
        )
