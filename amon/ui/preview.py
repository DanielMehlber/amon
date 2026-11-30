"""Continuous calibration preview for the configuration tuning UI.

A monitoring session calibrates once at its start and hands an annotated
review clip to the report.  Tuning detector parameters against that flow
means editing YAML, running a session, opening the report — trial and
error.

This module turns the same calibration into something continuous: a short
rolling window of frames is fed to **freshly constructed detectors**, the
window is closed with :meth:`~amon.detectors.Detector.finish_calibration`
and the resulting annotations are drawn onto the newest frame with
:func:`amon.runtime.media.annotate_calibration`.  The preview therefore shows
exactly the calibration image the report would store — HUD boxes with the
text that was read and the measured blink rate, plus the tracked feature
points — but for the settings currently dialled in.

Between two windows the latest frame is drawn with the *last known*
annotations, so the video stays fluid while the overlay refreshes about
once per window.

No UI framework is imported here: :meth:`PreviewEngine.feed` and
:meth:`PreviewEngine.render` are synchronous and can be driven frame by
frame from a test.  :meth:`PreviewEngine.start` merely adds a thread that
pulls frames from the configured video source.
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

import cv2
import numpy as np

from amon.runtime import media
from amon.detectors import Detector
from amon.model import Frame
from amon.plugins import instantiate
from amon.util.preprocess import FramePreprocessor
from amon.ui.settings import apply_settings
from amon.sources import SourceError, VideoSource

log = logging.getLogger("amon.ui.preview")

#: Video seconds covered by one rolling calibration window.  Long enough
#: for the HUD detector to see a blink cycle, short enough to feel live.
WINDOW_SECONDS = 1.5

#: A window is never closed with fewer frames (detectors need a baseline).
MIN_WINDOW_FRAMES = 4

#: Hard cap so a source with a standing clock cannot grow a window forever.
MAX_WINDOW_FRAMES = 150

#: Frames per second the worker thread pulls from the source.  Also paces
#: video files, which would otherwise be decoded as fast as the CPU allows.
MAX_PREVIEW_FPS = 12.0

#: Pause before a failed or exhausted source is reopened.
RETRY_SECONDS = 2.0

#: JPEG quality of the preview image handed to the browser.
JPEG_QUALITY = 80


@dataclass
class PreviewSnapshot:
    """Everything the UI needs to draw one preview update."""

    jpeg: bytes
    width: int
    height: int
    source_fps: float
    calibrated: bool
    hud_elements: List[dict] = field(default_factory=list)
    keypoint_count: int = 0
    thresholds: Dict[str, float] = field(default_factory=dict)
    error: Optional[str] = None


class PreviewEngine:
    """Keeps a rolling calibration running for the current settings.

    ``config`` is the merged session configuration.  Call :meth:`apply`
    whenever a detector/preprocessing setting changes, and
    :meth:`set_video_source` when the capture device or file changes.
    Then read :meth:`snapshot`.
    """

    def __init__(
        self,
        config: dict,
        window_seconds: float = WINDOW_SECONDS,
        jpeg_quality: int = JPEG_QUALITY,
    ):
        self._base_config = copy.deepcopy(config)
        self._window_seconds = float(window_seconds)
        self._jpeg_quality = int(jpeg_quality)
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._thread: Optional[threading.Thread] = None
        #: Bumped by :meth:`set_video_source` so the worker reopens the stream.
        self._source_epoch = 0

        self._config = copy.deepcopy(config)
        self._preprocess = FramePreprocessor(self._config.get("preprocessing"))
        self._detectors: List[Detector] = []
        self._image: Optional[np.ndarray] = None
        self._annotations: dict = {}
        self._thresholds: Dict[str, float] = {}
        self._calibrated = False
        self._window_start: Optional[float] = None
        self._window_frames = 0
        self._source_fps = 0.0
        self._error: Optional[str] = None
        self._snapshot: Optional[PreviewSnapshot] = None
        with self._lock:
            self._restart_window()

    # --- settings -----------------------------------------------------------
    def apply(self, values: Mapping[str, Any]) -> None:
        """Adopt new widget values and restart the calibration window.

        The previous annotations are dropped: keeping boxes that were
        measured with other settings on screen would be misleading.
        The video source itself is left alone — use :meth:`set_video_source`.
        """
        with self._lock:
            try:
                config = apply_settings(self._base_config, values)
                preprocess = FramePreprocessor(config.get("preprocessing"))
            except Exception as exc:  # invalid combination — keep running
                self._error = f"invalid settings: {exc}"
                return
            self._config = config
            self._preprocess = preprocess
            self._annotations = {}
            self._thresholds = {}
            self._calibrated = False
            self._error = None
            self._restart_window()

    def set_video_source(self, spec: Mapping[str, Any]) -> None:
        """Switch the capture device or file the preview reads from.

        Updates both the base configuration (so later :meth:`apply` calls
        keep the new source) and the live configuration, then forces the
        worker thread to reopen the stream on the next loop.
        """
        with self._lock:
            source = copy.deepcopy(dict(spec))
            self._base_config["video_source"] = source
            self._config["video_source"] = copy.deepcopy(source)
            self._annotations = {}
            self._thresholds = {}
            self._calibrated = False
            self._error = None
            self._source_epoch += 1
            self._restart_window()

    @property
    def config(self) -> dict:
        """The configuration the preview is currently calibrating with."""
        with self._lock:
            return copy.deepcopy(self._config)

    @property
    def error(self) -> Optional[str]:
        """Last failure, also readable before the first frame arrived."""
        with self._lock:
            return self._error

    # --- frame processing ---------------------------------------------------
    def feed(self, frame: Frame) -> None:
        """Preprocess one source frame and calibrate once the window is full."""
        with self._lock:
            try:
                processed = self._preprocess(frame)
            except Exception as exc:
                self._error = f"preprocessing failed: {exc}"
                return
            self._image = processed.image

            # A reopened file source restarts its clock at zero.
            if self._window_start is None or processed.timestamp < self._window_start:
                self._window_start = processed.timestamp
                self._window_frames = 0

            for detector in self._detectors:
                try:
                    detector.process(processed)
                except Exception as exc:
                    log.debug("preview: %s detector failed", detector.name, exc_info=True)
                    self._error = f"{detector.name} detector failed: {exc}"
                    self._restart_window()
                    return

            self._window_frames += 1
            span = processed.timestamp - self._window_start
            if self._window_frames < MIN_WINDOW_FRAMES:
                return
            if span >= self._window_seconds or self._window_frames >= MAX_WINDOW_FRAMES:
                self._close_window()

    def render(self) -> Optional[PreviewSnapshot]:
        """Annotate the newest frame and encode it as JPEG for the UI."""
        with self._lock:
            image = self._image
            if image is None:
                return self._snapshot
            canvas = media.annotate_calibration(image, self._annotations)
            ok, buffer = cv2.imencode(
                ".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), self._jpeg_quality]
            )
            if not ok:
                return self._snapshot
            height, width = image.shape[:2]
            self._snapshot = PreviewSnapshot(
                jpeg=buffer.tobytes(),
                width=int(width),
                height=int(height),
                source_fps=self._source_fps,
                calibrated=self._calibrated,
                hud_elements=list(self._annotations.get("hud_elements", [])),
                keypoint_count=len(self._annotations.get("keypoints", [])),
                thresholds=dict(self._thresholds),
                error=self._error,
            )
            return self._snapshot

    def snapshot(self) -> Optional[PreviewSnapshot]:
        """The most recently rendered preview, or ``None`` before the first."""
        with self._lock:
            return self._snapshot

    # --- calibration windows (callers hold the lock) ------------------------
    def _restart_window(self) -> None:
        try:
            self._detectors = [
                instantiate(spec) for spec in self._config.get("detectors") or []
            ]
        except Exception as exc:
            self._detectors = []
            self._error = f"cannot create detectors: {exc}"
        self._window_start = None
        self._window_frames = 0

    def _close_window(self) -> None:
        """Finish calibration on every detector and keep its annotations."""
        annotations: dict = {}
        thresholds: Dict[str, float] = {}
        self._error = None
        for detector in self._detectors:
            try:
                result = detector.finish_calibration()
            except Exception as exc:
                log.debug("preview: %s calibration failed", detector.name, exc_info=True)
                self._error = f"{detector.name} calibration failed: {exc}"
                continue
            annotations.update(result.annotations)
            thresholds.update(result.thresholds)
        self._annotations = annotations
        self._thresholds = thresholds
        self._calibrated = True
        self._restart_window()

    # --- source thread ------------------------------------------------------
    def start(self) -> None:
        """Start pulling frames from the configured video source."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="amon-preview", daemon=True
        )
        self._thread.start()

    def close(self) -> None:
        """Stop the worker thread (the source is released by the thread)."""
        self._closed.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=5.0)

    def _run(self) -> None:
        interval = 1.0 / MAX_PREVIEW_FPS
        while not self._closed.is_set():
            delivered = self._stream_once(interval)
            if self._closed.is_set():
                break
            # A video file ran out or a device dropped: reopen so the preview
            # keeps running instead of freezing on the last frame.  Pause
            # first unless the source actually delivered something, so a
            # permanently broken source cannot spin this loop.
            if delivered == 0:
                self._closed.wait(RETRY_SECONDS)

    def _stream_once(self, interval: float) -> int:
        """Open the source, feed frames until it ends; returns the frame count."""
        source: Optional[VideoSource] = None
        delivered = 0
        with self._lock:
            epoch = self._source_epoch
            spec = copy.deepcopy(self._base_config["video_source"])
        try:
            source = instantiate(spec)
            self._set_source_fps(source.fps)
            for frame in source.frames():
                if self._closed.is_set():
                    break
                with self._lock:
                    if self._source_epoch != epoch:
                        break
                started = time.monotonic()
                self.feed(frame)
                self.render()
                delivered += 1
                wait = interval - (time.monotonic() - started)
                if wait > 0:
                    self._closed.wait(wait)
        except SourceError as exc:
            self._set_error(str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("preview source failed")
            self._set_error(str(exc))
        finally:
            if source is not None:
                try:
                    source.close()
                except Exception:
                    log.debug("preview: closing the source failed", exc_info=True)
        return delivered

    def _set_source_fps(self, fps: float) -> None:
        with self._lock:
            self._source_fps = float(fps)

    def _set_error(self, message: str) -> None:
        with self._lock:
            self._error = message
        self.render()
