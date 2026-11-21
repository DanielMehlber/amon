"""Video source plugin interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, Iterator, List, Mapping, Optional, Union

from amon.model import Frame

FILE_SOURCE_CLASS = "amon.sources.file.VideoFileSource"
STREAM_SOURCE_CLASS = "amon.sources.stream.VideoInputStream"

#: Config keys that belong only to a file source (dropped when switching
#: to a capture device so the YAML stays meaningful).
_FILE_ONLY_KEYS = frozenset({"path", "realtime", "fps"})


class SourceError(RuntimeError):
    """Raised when a video source cannot be opened or read."""


class VideoSource(ABC):
    """Interface every video source plugin implements.

    Sources are instantiated from the configuration file with a single
    ``config`` dict and only need to yield :class:`~amon.model.Frame`
    objects; all generic logic (calibration, detection, persistence) is
    handled by the framework.
    """

    def __init__(self, config: dict = None):
        self.config = dict(config or {})

    @property
    @abstractmethod
    def fps(self) -> float:
        """Nominal frames per second of the stream."""

    @abstractmethod
    def frames(self) -> Iterator[Frame]:
        """Yield frames until the stream ends or the source is closed."""

    def close(self) -> None:
        """Release any underlying resources."""

    def __enter__(self) -> "VideoSource":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def source_label(spec: dict) -> str:
    """Human-readable source identifier stored on the session row."""
    cfg = spec.get("config") or {}
    if "path" in cfg:
        return str(cfg["path"])
    if "device" in cfg:
        return str(cfg["device"])
    return str(spec.get("class", ""))


def video_source_choice_id(spec: Mapping[str, object]) -> str:
    """Stable id for a live capture source (``device:…``), else empty.

    File sources are not offered in the tuning dropdown, so they yield
    an empty id even when ``config.path`` is set.
    """
    cfg = spec.get("config") or {}
    if not isinstance(cfg, Mapping):
        return ""
    if "device" in cfg and cfg["device"] is not None:
        return f"device:{cfg['device']}"
    return ""


def video_source_choice_label(choice_id: str) -> str:
    """German UI label for a :func:`video_source_choice_id` value."""
    if choice_id.startswith("device:"):
        device = choice_id[7:]
        if device.isdigit():
            return f"Kamera {device}"
        return f"Gerät ({device})"
    return choice_id


def list_video_source_options(
    current_spec: Optional[Mapping[str, object]] = None,
    devices: Optional[List[str]] = None,
) -> Dict[str, str]:
    """Map display labels to live-capture choice ids for the source dropdown.

    Only capture devices are listed — never file paths.  The currently
    configured device is kept even when OpenCV cannot probe it (busy or
    denied).  ``devices`` defaults to
    :func:`amon.sources.stream.list_capture_devices`.
    """
    if devices is None:
        from amon.sources.stream import list_capture_devices

        devices = list_capture_devices()

    options: Dict[str, str] = {}
    for device in devices:
        choice = f"device:{device}"
        options[video_source_choice_label(choice)] = choice

    current_id = video_source_choice_id(dict(current_spec or {}))
    if current_id and current_id not in options.values():
        options[video_source_choice_label(current_id)] = current_id
    return options


def video_source_spec(
    choice_id: str,
    previous: Optional[Mapping[str, object]] = None,
) -> dict:
    """Build a live ``video_source`` plugin spec from a dropdown choice id.

    Sibling keys from ``previous`` are kept (e.g. ``processing_fps``);
    file-only keys are dropped so a path never lingers under a capture
    device.
    """
    if not choice_id.startswith("device:"):
        raise ValueError(f"unknown video source choice: {choice_id!r}")
    raw = choice_id[7:]
    if not raw:
        raise ValueError("device source choice requires a device")

    previous = dict(previous or {})
    prev_cfg = (
        dict(previous.get("config") or {})
        if isinstance(previous.get("config"), Mapping)
        else {}
    )
    device: Union[int, str] = int(raw) if raw.isdigit() else raw
    config = {
        key: value for key, value in prev_cfg.items() if key not in _FILE_ONLY_KEYS
    }
    config["device"] = device
    return {"class": STREAM_SOURCE_CLASS, "config": config}