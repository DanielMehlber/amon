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
                    last_t = frame.timestamp
                    ring.append((frame.timestamp, frame.image))

                    if not calibrated and frame.timestamp >= calibration_end:
                        self._finish_calibration(worker, ring, fps)
                        calibrated = True
                    if not calibrated:
                        for detector in self.detectors:
                            detector.process(frame)
                        continue

                    self._monitor_frame(frame, ring, worker, fps)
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
            self._forget_dynamic_channel(anomaly_id)
            worker.submit_discard(anomaly_id)
        for event in closed_at_end:
            self._finalize_event(event, worker, fps)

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

        opened, closed, discarded = self.aggregator.update(frame.timestamp, readings)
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
            self._forget_dynamic_channel(anomaly_id)
            worker.submit_discard(anomaly_id)

        for anomaly_id in opened:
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
            self._finalize_event(event, worker, fps)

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

    def _publish_open(self, anomaly_id: str, worker: BackgroundWorker) -> None:
        """Persist / refresh an ongoing event so live reports can show it."""
        snapshots = self.aggregator.peek_open()
        event = snapshots.get(anomaly_id)
        if event is None:
            return
        metadata, regions = self._enrichment.get(anomaly_id, ({}, []))
        event.metadata = metadata
        event.regions = regions
        worker.submit_open(event)

    def _forget_dynamic_channel(self, anomaly_id: str) -> None:
        """Drop pipeline maps for runtime-only IDs after the event ends."""
        if anomaly_id.endswith("/new"):
            self._detector_of.pop(anomaly_id, None)

    def _finalize_event(
        self, event: AnomalyEvent, worker: BackgroundWorker, fps: float
    ) -> None:
        metadata, regions = self._enrichment.pop(event.anomaly_id, ({}, []))
        event.metadata = metadata
        event.regions = regions
        clip = self._clips.pop(event.anomaly_id, [])
        region_timeline = self._region_timelines.pop(event.anomaly_id, [])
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
            sorted(metadata.keys()),
            len(regions),
        )
