"""The tunable subset of the configuration, as a declarative table.

The monitoring pipeline reads dozens of knobs; only a handful actually
need adjusting when the software moves to a different environment.  This
module names those, describes what each one does in plain language and
knows where its value belongs in the configuration tree.  The tuning UI
(:mod:`amon.ui.tune`) builds its widgets from :data:`GROUPS` / :data:`SETTINGS`
and never hard-codes a configuration path itself.

Two conversions happen here so the rest of the code can stay simple:

- **Percent instead of fractions.**  Detector geometry is stored as a
  fraction of the processed frame width (see :mod:`amon.util.scale`) so one
  config survives ``preprocessing.scale`` changes.  Length sliders edit that
  fraction as a percent of width.  The tuning UI appends how many pixels
  that percent is on the frame currently in the preview; the count follows
  the processed width, including ``preprocessing.scale``.  Areas stay a
  relative knob (fraction of width²) and only the appended px² count
  tracks the current frame.
- **Sections instead of flat keys.**  Detector configs group knobs under
  ``segmentation`` / ``ocr`` / ``features``; a value is written into its
  section unless the loaded file already carries it as a flat override
  (which would win during flattening, see
  :func:`amon.detectors.flatten_detector_config`).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

import yaml

from amon.config import DEFAULTS, deep_merge
from amon.detectors import flatten_detector_config
from amon.detectors.hud import HudDetector
from amon.detectors.spatial import SpatialDetector
from amon.plugins import load_class
from amon.util.scale import REFERENCE_WIDTH_PX

#: Decimal places kept when a pixel slider is converted into a fraction.
_FRACTION_DIGITS = 10

#: Decimal places kept for plain float settings (contrast, quality, …).
_FLOAT_DIGITS = 4


@dataclass(frozen=True)
class Target:
    """Where a setting's value lives in the configuration tree.

    ``detector`` is ``None`` for top-level sections such as
    ``preprocessing``; otherwise the value goes into the ``config``
    section of that detector's plugin spec.
    """

    section: str
    key: str
    detector: Optional[type] = None

    @property
    def identifier(self) -> str:
        """Dotted path shown in the help tooltip (``detectors.hud.ocr.…``)."""
        if self.detector is None:
            return f"{self.section}.{self.key}"
        return f"detectors.{self.detector.name}.{self.section}.{self.key}"


@dataclass(frozen=True)
class SettingGroup:
    """A card in the tuning UI: a few related settings plus what they do."""

    key: str
    title: str
    description: str


@dataclass(frozen=True)
class Setting:
    """One tunable value: how to show it, and where to write it.

    ``scale`` selects the conversion: ``"width"`` for lengths edited as a
    percent of the processed frame width, ``"width_sq"`` for areas stored
    as a fraction of width², empty for plain numbers.  ``options`` turns
    the setting into a discrete choice instead of a slider.
    """

    key: str
    group: str
    label: str
    help: str
    targets: Tuple[Target, ...]
    start: float = 0.0
    end: float = 1.0
    step: float = 1.0
    integer: bool = False
    scale: str = ""
    unit: str = ""
    options: Tuple[int, ...] = ()

    @property
    def caption(self) -> str:
        """Widget label including the unit (``Bildgröße (% der Eingabe)``)."""
        return f"{self.label} ({self.unit})" if self.unit else self.label

    @property
    def tooltip(self) -> str:
        """Help text plus the configuration key(s) the setting writes to.

        The raw keys are deliberately kept out of the widget label — names
        like ``visible_fraction`` are misleading without context — but they
        belong in the tooltip so a value can be found again in the YAML.
        Keys are wrapped in ``<code>`` so the tooltip renders them monospace.
        """
        identifiers = ", ".join(
            f"<code>{target.identifier}</code>" for target in self.targets
        )
        return f"{self.help}<br>Config: {identifiers}"

    def to_config(self, value: Any) -> Any:
        """Convert a widget value into the form stored in the YAML."""
        if self.scale == "width":
            return round(float(value) / 100.0, _FRACTION_DIGITS)
        if self.scale == "width_sq":
            reference = float(REFERENCE_WIDTH_PX) ** 2
            return round(float(value) / reference, _FRACTION_DIGITS)
        if self.integer or self.options:
            return int(round(float(value)))
        return round(float(value), _FLOAT_DIGITS)

    def from_config(self, stored: Any) -> Any:
        """Convert a stored value into a widget value (clamped to the range)."""
        value = float(stored)
        if self.scale == "width":
            value *= 100.0
        elif self.scale == "width_sq":
            value *= float(REFERENCE_WIDTH_PX) ** 2
        if self.options:
            return min(self.options, key=lambda option: abs(option - value))
        value = min(max(value, self.start), self.end)
        return int(round(value)) if self.integer else round(value, _FLOAT_DIGITS)

    def effect_pixels(self, value: Any, width: Optional[int]) -> Optional[int]:
        """Pixel size of this widget value on a processed frame of ``width``.

        Lengths are a percent of that width.  Areas are reference px² and
        scale with the square of the width.  ``None`` when the frame size
        is not known yet.
        """
        if not self.scale or width is None or width <= 0:
            return None
        if self.scale == "width":
            return int(round(float(value) / 100.0 * float(width)))
        reference = float(REFERENCE_WIDTH_PX) ** 2
        return int(round(float(value) / reference * float(width) * float(width)))

    def caption_for(self, value: Any, width: Optional[int]) -> str:
        """Slider caption, with the current frame's pixel size in parentheses."""
        pixels = self.effect_pixels(value, width)
        if pixels is None:
            return self.caption
        suffix = "px²" if self.scale == "width_sq" else "px"
        if self.unit:
            return f"{self.label} ({self.unit}, {pixels} {suffix})"
        return f"{self.label} ({pixels} {suffix})"

    def current(self, config: Mapping[str, Any]) -> Any:
        """Widget value for this setting as configured in ``config``."""
        stored = _stored_value(config, self.targets[0])
        return self.from_config(stored)


GROUPS: Tuple[SettingGroup, ...] = (
    SettingGroup(
        key="image",
        title="Bildaufbereitung",
        description="Vor den Detektoren — wirkt auf alle Erkennungen.",
    ),
    SettingGroup(
        key="hud",
        title="HUD-Elementerkennung",
        description="Steuert welche hellen Bereiche als HUD erkannt werden.",
    ),
    SettingGroup(
        key="ocr",
        title="Texterkennung",
        description="Steuert die Texterkennung von HUD Elementen.",
    ),
    SettingGroup(
        key="spatial",
        title="Hintergrund-Tracking",
        description="Tracking-Punkte, um Verzerrungen des Hintergrunds erkennen zu können.",
    ),
)


SETTINGS: Tuple[Setting, ...] = (
    # --- image preparation -------------------------------------------------
    Setting(
        key="scale",
        group="image",
        label="Bildgröße",
        unit="% der Eingabe",
        help=(
            "Kleiner: schnellere Verarbeitung auf langsamer Hardware, aber kleine Overlays können unleserlich werden. "
        ),
        targets=(Target("preprocessing", "scale"),),
        start=10,
        end=100,
        step=5,
        integer=True,
    ),
    Setting(
        key="brightness",
        group="image",
        label="Helligkeit",
        help=(
            "Bei zu dunkler oder zu heller Umgebung regulieren. Zu helle Einstellungen können " \
            "jedoch die HUD-Erkennung beeinflussen."
        ),
        targets=(Target("preprocessing", "brightness"),),
        start=-100,
        end=100,
        step=1,
        integer=True,
    ),
    Setting(
        key="contrast",
        group="image",
        label="Kontrast",
        help=(
            "Kann Kanten und Ecken hervorheben, Hell/Dunkel kann besser unterschieden werden."
        ),
        targets=(Target("preprocessing", "contrast"),),
        start=0.5,
        end=3.0,
        step=0.05,
    ),
    Setting(
        key="rotate",
        group="image",
        label="Drehung",
        unit="Grad im Uhrzeigersinn",
        help="Wenn die Aufnahmequelle ein gedrehtes Bild liefert.",
        targets=(Target("preprocessing", "rotate"),),
        options=(0, 90, 180, 270),
    ),
    # --- HUD element detection ---------------------------------------------
    Setting(
        key="bright_threshold",
        group="hud",
        label="Overlay-Helligkeitsschwelle",
        unit="Grauwert",
        help=(
            "Über diesem Helligkeitswert wird ein Pixel als HUD in Betracht gezogen. "
            "Dient dazu das hellere HUD sauber vom dunkleren Hintergrund abzutrennen."
        ),
        # Both detectors must agree on what "bright" means: the spatial
        # detector uses the same value to mask HUD pixels out of tracking.
        targets=(
            Target("segmentation", "bright_threshold", HudDetector),
            Target("segmentation", "bright_threshold", SpatialDetector),
        ),
        start=100,
        end=254,
        step=1,
        integer=True,
    ),
    Setting(
        key="merge_kernel",
        group="hud",
        label="Zeichen-Zusammenführungsabstand",
        unit="% der Breite",
        help=(
            "Bei höheren Werten verschmelzen einzeln erkannte Buchstaben zu Wörtern. "
            "Zu kleine Werte sorgen für unnötige Zerlegung in einzelne Buchstaben. "
            "Die Klammer zeigt die Pixel auf dem aktuellen Bild."
        ),
        targets=(Target("segmentation", "merge_kernel_rel", HudDetector),),
        start=0.5,
        end=6.0,
        step=0.1,
        scale="width",
    ),
    Setting(
        key="min_element_area",
        group="hud",
        label="Minimale Elementgröße",
        unit="relativ zur Breite²",
        help=(
            "Alle HUD-Elemente unter dieser Größe werden ausgemustert. Das verhindert, "
            "dass kleine Punkte oder Flecken als HUD erkannt werden. "
            "Die Klammer zeigt die Fläche auf dem aktuellen Bild."
        ),
        targets=(Target("segmentation", "min_element_area_rel_sq", HudDetector),),
        start=2,
        end=400,
        step=1,
        integer=True,
        scale="width_sq",
    ),
    Setting(
        key="search_margin",
        group="hud",
        label="Element-Suchfenster",
        unit="% der Breite",
        help=(
            "Toleranz für Offset von HUD-Elementen. Kleiner: Leichte Verschiebungen führen "
            "schneller zu Anomaliemeldungen. "
            "Die Klammer zeigt die Pixel auf dem aktuellen Bild."
        ),
        targets=(Target("segmentation", "search_margin_rel", HudDetector),),
        start=0.3,
        end=5.0,
        step=0.1,
        scale="width",
    ),
    Setting(
        key="visible_fraction",
        group="hud",
        label="Sichtbarkeitsschwelle",
        unit="Anteil der Pixel",
        help=(
            "Anteil heller Pixel für sichbaren Zustand beim Blinken. Höher: teilweise dunkle "
            "Elemente gelten als aus (Blinkrate steigt). Niedriger: schwache "
            "Reste zählen noch."
        ),
        targets=(Target("segmentation", "visible_fraction", HudDetector),),
        start=0.05,
        end=0.9,
        step=0.05,
    ),
    # --- text recognition --------------------------------------------------
    Setting(
        key="min_glyph_match_score",
        group="ocr",
        label="Buchstaben-Sicherheit",
        help=(
            "Mindestübereinstimmung von Buchstaben mit der Schriftvorlage. Höher: unsichere "
            "Formen werden `symbol-N` statt falscher Buchstaben. Niedriger: "
            "mehr Text, auch Fehlzuordnungen zu Buchstaben, wo keine sind."
        ),
        targets=(Target("ocr", "min_glyph_match_score", HudDetector),),
        start=0.1,
        end=0.9,
        step=0.05,
    ),
    Setting(
        key="glyph_crop_pad",
        group="ocr",
        label="Zuschnitt-Rand um Text",
        unit="% der Breite",
        help=(
            "Extra-Rand vor dem Lesen. Höher: weiche Ränder (z. B. S) bleiben "
            "vollständig. Niedriger: weniger Tinte von Nachbarn. "
            "Die Klammer zeigt die Pixel auf dem aktuellen Bild."
        ),
        targets=(Target("ocr", "glyph_crop_pad_rel", HudDetector),),
        start=0,
        end=1.7,
        step=0.1,
        scale="width",
    ),
    Setting(
        key="min_glyph_height",
        group="ocr",
        label="Kleinste Zeichenhöhe",
        unit="% der Breite",
        help=(
            "Kleinere HUD-Elemente werden nicht als Zeichen gesehen. Höher: Rauschen weg. Niedriger: kleine "
            "Glyphen — Schmutz kann zu Buchstaben werden. "
            "Die Klammer zeigt die Pixel auf dem aktuellen Bild."
        ),
        targets=(Target("ocr", "min_glyph_height_rel", HudDetector),),
        start=0.2,
        end=3.3,
        step=0.1,
        scale="width",
    ),
    Setting(
        key="max_glyph_height",
        group="ocr",
        label="Größte Zeichenhöhe",
        unit="% der Breite",
        help=(
            "Größere HUD-Elemente werden keine Zeichen. Begrenzt die Fehlzuordnung von größeren "
            "HUD Flächen zu Buchstaben. "
            "Die Klammer zeigt die Pixel auf dem aktuellen Bild."
        ),
        targets=(Target("ocr", "max_glyph_height_rel", HudDetector),),
        start=3.3,
        end=25,
        step=0.1,
        scale="width",
    ),
    # --- background tracking -----------------------------------------------
    Setting(
        key="max_corners",
        group="spatial",
        label="Maximale Tracking-Punkte",
        help=(
            "Höher: Verzerrungen an mehr Stellen, mehr Last. Niedriger: "
            "günstiger, lokale Verzerrungen können fehlen."
        ),
        targets=(Target("features", "max_corners", SpatialDetector),),
        start=20,
        end=500,
        step=10,
        integer=True,
    ),
    Setting(
        key="corner_quality",
        group="spatial",
        label="Minimale Punktqualität",
        help=(
            "Wie markant eine Ecke sein muss. Niedriger: mehr Punkte auch auf "
            "schwacher Textur. Höher: weniger, stabilere Punkte."
        ),
        targets=(Target("features", "corner_quality", SpatialDetector),),
        start=0.005,
        end=0.2,
        step=0.005,
    ),
    Setting(
        key="corner_min_distance",
        group="spatial",
        label="Minimaler Punktabstand",
        unit="% der Breite",
        help=(
            "Höher: Punkte verteilen sich über die Szene. Niedriger: dichte "
            "Cluster auf starker Textur. "
            "Die Klammer zeigt die Pixel auf dem aktuellen Bild."
        ),
        targets=(Target("features", "corner_min_distance_rel", SpatialDetector),),
        start=0.2,
        end=3.3,
        step=0.1,
        scale="width",
    ),
    Setting(
        key="exclusion_dilate",
        group="spatial",
        label="HUD-Sicherheitsabstand",
        unit="% der Breite",
        help=(
            "Sperrzone um Overlay-Pixel. Höher: Overlay-Bewegung nicht als "
            "Verzerrung; weniger Hintergrund. Niedriger: mehr Abdeckung, "
            "HUD-Ränder können als Verzerrung zählen. "
            "Die Klammer zeigt die Pixel auf dem aktuellen Bild."
        ),
        targets=(Target("segmentation", "exclusion_dilate_rel", SpatialDetector),),
        start=0.3,
        end=5.0,
        step=0.1,
        scale="width",
    ),
)

#: Settings keyed by their identifier, for lookups from the UI.
BY_KEY: Dict[str, Setting] = {setting.key: setting for setting in SETTINGS}


def settings_for(group: str, config: Mapping[str, Any]) -> List[Setting]:
    """Settings of ``group`` that ``config`` can actually apply.

    A group whose detector is not configured is dropped, so tuning a
    pipeline without, say, the spatial detector shows no dead sliders.
    """
    available = []
    for setting in SETTINGS:
        if setting.group != group:
            continue
        detector = setting.targets[0].detector
        if detector is not None and _detector_spec(config, detector) is None:
            continue
        available.append(setting)
    return available


def current_values(config: Mapping[str, Any]) -> Dict[str, Any]:
    """Widget values for every setting, as configured in ``config``."""
    return {setting.key: setting.current(config) for setting in SETTINGS}


def apply_settings(config: Mapping[str, Any], values: Mapping[str, Any]) -> dict:
    """Return a copy of ``config`` with the tuned ``values`` written in.

    Used for both the live preview (applied to the merged configuration)
    and saving (applied to the raw YAML document), so there is only one
    place that knows where a setting belongs.
    """
    out = copy.deepcopy(dict(config))
    for key, value in values.items():
        setting = BY_KEY.get(key)
        if setting is None or value is None:
            continue
        stored = setting.to_config(value)
        for target in setting.targets:
            if target.detector is None:
                _write_section(out, target.section, target.key, stored)
                continue
            spec = _detector_spec(out, target.detector, create=True)
            if spec is None:
                continue
            detector_config = spec.setdefault("config", {})
            if not isinstance(detector_config, dict):
                detector_config = {}
                spec["config"] = detector_config
            _write_detector_value(detector_config, target.section, target.key, stored)
    return out


def save_settings(
    raw_config: Optional[Mapping[str, Any]],
    values: Mapping[str, Any],
    path: Union[str, Path],
    video_source: Optional[Mapping[str, Any]] = None,
) -> str:
    """Write the tuned ``values`` into ``raw_config`` and save it as YAML.

    ``raw_config`` must be the *raw* document as read from disk, not the
    configuration merged with :data:`~amon.config.DEFAULTS`: writing a
    merged tree back would freeze today's defaults into the file forever
    (``aggregation.suppresses`` is the cautionary example).

    When ``video_source`` is given it replaces the document's
    ``video_source`` block so the tuning UI can persist a device chosen
    from the dropdown without hand-editing YAML.
    """
    document = apply_settings(raw_config or {}, values)
    if video_source is not None:
        document["video_source"] = copy.deepcopy(dict(video_source))
    text = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    target = Path(path)
    if target.parent != Path(""):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return str(target)


def _write_section(config: dict, section: str, key: str, value: Any) -> None:
    current = config.get(section)
    if not isinstance(current, dict):
        current = {}
        config[section] = current
    current[key] = value


def _write_detector_value(
    detector_config: dict, section: str, key: str, value: Any
) -> None:
    """Write ``key`` into its section, respecting an existing flat override.

    ``flatten_detector_config`` lets a top-level scalar win over the same
    key inside a section, so a file that already overrides the key flatly
    must keep that shape or the new value would be ignored at runtime.
    """
    if key in detector_config and not isinstance(detector_config[key], dict):
        detector_config[key] = value
        return
    _write_section(detector_config, section, key, value)


def _detector_spec(
    config: Mapping[str, Any], detector_cls: type, create: bool = False
) -> Optional[dict]:
    """Plugin spec of the configured detector that is a ``detector_cls``.

    Matching is by class, not by dotted path, so a subclass configured
    under its own name is still recognised.
    """
    specs = config.get("detectors")
    if not isinstance(specs, list):
        if not create or not isinstance(config, dict):
            return None
        # The file relies on the default detector set; materialise it so the
        # tuned values have somewhere to live.
        specs = copy.deepcopy(DEFAULTS["detectors"])
        config["detectors"] = specs
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        try:
            loaded = load_class(str(spec.get("class", "")))
        except (ImportError, ValueError):
            continue
        if isinstance(loaded, type) and issubclass(loaded, detector_cls):
            return spec
    return None


def _stored_value(config: Mapping[str, Any], target: Target) -> Any:
    """Value currently configured for ``target`` (falling back to defaults)."""
    if target.detector is None:
        section = config.get(target.section)
        if isinstance(section, dict) and target.key in section:
            return section[target.key]
        return (DEFAULTS.get(target.section) or {})[target.key]
    return _effective_detector_config(config, target.detector)[target.key]


def _effective_detector_config(
    config: Mapping[str, Any], detector_cls: type
) -> Dict[str, Any]:
    """Flat detector config exactly as the detector would see it at runtime."""
    merged = copy.deepcopy(detector_cls.default_config())
    spec = _detector_spec(config, detector_cls)
    if spec is not None and isinstance(spec.get("config"), dict):
        merged = deep_merge(merged, copy.deepcopy(spec["config"]))
    return flatten_detector_config(merged)
