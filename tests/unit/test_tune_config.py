"""Unit tests for the tunable settings table, saving and the tuning UI."""

from pathlib import Path

import pytest
import yaml

from amon.config import load_config, merge_defaults
from amon.detectors.hud import HudDetector
from amon.util.scale import REFERENCE_WIDTH_PX
from amon.ui.settings import (
    GROUPS,
    SETTINGS,
    apply_settings,
    current_values,
    save_settings,
    settings_for,
)

RAW_CONFIG = {
    "session_name": "tuning",
    "video_source": {
        "class": "amon.sources.file.VideoFileSource",
        "config": {"path": "test-video.avi"},
    },
    "detectors": [
        {"class": "amon.detectors.hud.HudDetector", "config": {"tolerance": {"text": 1.0}}},
        {"class": "amon.detectors.spatial.SpatialDetector", "config": {}},
    ],
    "aggregation": {"suppresses": {"temporal/flicker": ["*"]}},
}


def _hud_config(config: dict) -> dict:
    for spec in config["detectors"]:
        if spec["class"].endswith("HudDetector"):
            return spec["config"]
    raise AssertionError("no HUD detector in the configuration")


def _spatial_config(config: dict) -> dict:
    for spec in config["detectors"]:
        if spec["class"].endswith("SpatialDetector"):
            return spec["config"]
    raise AssertionError("no spatial detector in the configuration")


class TestSettingsTable:
    def test_every_setting_explains_itself(self):
        """Asserts each setting has help text naming its own configuration key."""
        for setting in SETTINGS:
            assert setting.help.strip()
            assert "Config:" in setting.tooltip
            for target in setting.targets:
                assert target.identifier in setting.tooltip

    def test_labels_are_plain_language(self):
        """Asserts no widget label is just the raw configuration key."""
        for setting in SETTINGS:
            keys = {target.key for target in setting.targets} | {setting.key}
            assert setting.label not in keys
            assert setting.label[0].isupper()

    def test_groups_are_described_and_used(self):
        """Asserts every group has a description and every setting a known group."""
        group_keys = {group.key for group in GROUPS}
        for group in GROUPS:
            assert group.title.strip() and group.description.strip()
        for setting in SETTINGS:
            assert setting.group in group_keys

    def test_current_values_come_from_the_configuration(self):
        """Asserts configured values (not defaults) are reported back to the UI."""
        config = merge_defaults(
            {
                "preprocessing": {"scale": 50},
                "detectors": [
                    {
                        "class": "amon.detectors.hud.HudDetector",
                        "config": {"segmentation": {"bright_threshold": 180}},
                    }
                ],
            }
        )
        values = current_values(config)

        assert values["scale"] == 50
        assert values["bright_threshold"] == 180

    def test_pixel_values_round_trip_through_fractions(self):
        """Asserts width-relative settings survive the widget → fraction → widget conversion."""
        for setting in SETTINGS:
            if not setting.scale:
                continue
            if setting.integer:
                samples = (setting.start, setting.end, (setting.start + setting.end) // 2)
            else:
                samples = (setting.start, setting.end, (setting.start + setting.end) / 2)
            for value in samples:
                stored = setting.to_config(value)
                assert setting.from_config(stored) == pytest.approx(value)

    def test_lengths_are_stored_as_percent_of_width(self):
        """Asserts a percent slider is written as that percent of the frame width."""
        config = apply_settings(RAW_CONFIG, {"merge_kernel": 3})

        assert _hud_config(config)["segmentation"]["merge_kernel_rel"] == pytest.approx(
            0.03
        )
        assert _hud_config(config)["segmentation"]["merge_kernel_rel"] == pytest.approx(
            36 / REFERENCE_WIDTH_PX
        )

    def test_percent_label_tracks_the_processed_width(self):
        """Asserts 5% is 100 px on a 2000-wide frame and 50 px after a 50% scale."""
        setting = next(item for item in SETTINGS if item.key == "merge_kernel")

        assert setting.effect_pixels(5, 2000) == 100
        assert setting.effect_pixels(5, 1000) == 50
        assert setting.caption_for(5, None) == setting.caption
        assert "100 px" in setting.caption_for(5, 2000)
        assert "50 px" in setting.caption_for(5, 1000)

    def test_area_label_scales_with_the_square_of_the_width(self):
        """Asserts the area readout shrinks with the square of a downscaled frame."""
        setting = next(item for item in SETTINGS if item.key == "min_element_area")

        assert setting.effect_pixels(15, REFERENCE_WIDTH_PX) == 15
        assert setting.effect_pixels(15, REFERENCE_WIDTH_PX // 2) == 4

    def test_areas_are_stored_relative_to_the_squared_width(self):
        """Asserts an area slider is written as a fraction of the squared reference width."""
        config = apply_settings(RAW_CONFIG, {"min_element_area": 15})
        stored = _hud_config(config)["segmentation"]["min_element_area_rel_sq"]

        assert stored == pytest.approx(15 / REFERENCE_WIDTH_PX**2, rel=1e-4)

    def test_brightness_threshold_reaches_both_detectors(self):
        """Asserts the shared brightness threshold is written for HUD and spatial."""
        config = apply_settings(RAW_CONFIG, {"bright_threshold": 210})

        assert _hud_config(config)["segmentation"]["bright_threshold"] == 210
        assert _spatial_config(config)["segmentation"]["bright_threshold"] == 210

    def test_existing_flat_override_keeps_its_shape(self):
        """Asserts a flat key is updated in place, since flattening would let it win."""
        raw = {
            "detectors": [
                {
                    "class": "amon.detectors.hud.HudDetector",
                    "config": {"bright_threshold": 200},
                }
            ]
        }
        config = apply_settings(raw, {"bright_threshold": 240})
        hud = _hud_config(config)

        assert hud["bright_threshold"] == 240
        assert "segmentation" not in hud

    def test_detectors_are_matched_by_class(self):
        """Asserts a subclass registered under its own path still receives values."""
        raw = {
            "detectors": [
                {"class": "tests.unit.test_tune_config.CustomHudDetector", "config": {}}
            ]
        }
        config = apply_settings(raw, {"bright_threshold": 205})

        assert config["detectors"][0]["config"]["segmentation"]["bright_threshold"] == 205

    def test_group_without_its_detector_is_dropped(self):
        """Asserts settings of an unconfigured detector are not offered."""
        config = merge_defaults(
            {"detectors": [{"class": "amon.detectors.hud.HudDetector", "config": {}}]}
        )

        assert settings_for("hud", config)
        assert settings_for("spatial", config) == []
        assert settings_for("image", config)  # preprocessing is always available


class CustomHudDetector(HudDetector):
    """Subclass used to check class-based detector matching."""


def _widgets(template, kind=None):
    """Widgets in the page and the save dialog, keyed by their caption.

    ``template.select`` cannot be used: on Panel 1.4 it also walks
    non-viewable render items and raises.
    """
    import panel as pn

    found = {}
    for area in (*template.main, *template.modal):
        for widget in area.select(kind or pn.widgets.Widget):
            found[widget.name] = widget
    return found


class TestSaving:
    def test_saved_file_keeps_the_original_document(self, tmp_path):
        """Asserts saving writes the tuned values without inlining the defaults."""
        target = tmp_path / "tuned.yaml"
        values = {"scale": 50, "bright_threshold": 210, "corner_quality": 0.05}

        written = save_settings(RAW_CONFIG, values, target)
        document = yaml.safe_load(Path(written).read_text(encoding="utf-8"))

        assert document["session_name"] == "tuning"
        assert document["aggregation"] == {"suppresses": {"temporal/flicker": ["*"]}}
        assert "media" not in document

    def test_saved_file_can_replace_the_video_source(self, tmp_path):
        """Asserts an explicit video_source replaces the document block on save."""
        target = tmp_path / "stream-tuned.yaml"
        source = {
            "class": "amon.sources.stream.VideoInputStream",
            "config": {"device": 1, "processing_fps": 10},
        }

        save_settings(RAW_CONFIG, {"scale": 50}, target, video_source=source)
        document = yaml.safe_load(Path(target).read_text(encoding="utf-8"))

        assert document["video_source"] == source
        assert document["session_name"] == "tuning"
        assert "logging" not in document
        assert "report" not in document

    def test_saved_file_loads_back_with_the_tuned_values(self, tmp_path):
        """Asserts a round trip through load_config returns the chosen values."""
        target = tmp_path / "tuned.yaml"
        values = current_values(merge_defaults(RAW_CONFIG))
        values.update({"scale": 40, "bright_threshold": 205, "max_corners": 60})

        save_settings(RAW_CONFIG, values, target)
        reloaded = current_values(load_config(target))

        assert reloaded["scale"] == 40
        assert reloaded["bright_threshold"] == 205
        assert reloaded["max_corners"] == 60

    def test_detectors_are_materialised_when_the_file_omits_them(self, tmp_path):
        """Asserts tuning a file that relies on the default detector set still works."""
        target = tmp_path / "minimal.yaml"

        save_settings({"session_name": "minimal"}, {"bright_threshold": 215}, target)
        document = yaml.safe_load(Path(target).read_text(encoding="utf-8"))

        assert _hud_config(document)["segmentation"]["bright_threshold"] == 215
        assert current_values(load_config(target))["bright_threshold"] == 215


@pytest.fixture
def no_capture_probe(monkeypatch):
    """Avoid opening real cameras while assembling the tuning UI in tests."""
    monkeypatch.setattr(
        "amon.sources.stream.list_capture_devices",
        lambda max_probe=10: [],
    )


class TestTuningApp:
    def test_app_builds_without_a_server(self, synthetic_video, no_capture_probe):
        """Asserts the Panel app assembles with a slider per setting and a save dialog."""
        import panel as pn

        from amon.ui.tune import build_app

        raw = {
            "video_source": {
                "class": "amon.sources.file.VideoFileSource",
                "config": {"path": synthetic_video},
            }
        }
        template = build_app(merge_defaults(raw), raw, "session.yaml")

        widgets = _widgets(template)
        sliders = [
            widget
            for widget in widgets.values()
            if isinstance(widget, (pn.widgets.IntSlider, pn.widgets.FloatSlider))
        ]
        assert len(sliders) == len([s for s in SETTINGS if not s.options])
        assert len(template.modal) == 1
        assert "Speichern" in widgets
        assert "session.yaml überschreiben" in widgets
        for setting in SETTINGS:
            assert setting.caption in widgets
        assert "Videoquelle" in widgets
        # File configs are not dropdown choices — no live device selected yet.
        assert widgets["Videoquelle"].value == ""

    def test_save_dialog_writes_the_file(self, tmp_path, synthetic_video, no_capture_probe):
        """Asserts the dialog's Save-as button writes the tuned configuration."""
        import panel as pn

        from amon.ui.tune import build_app

        raw = {
            "video_source": {
                "class": "amon.sources.file.VideoFileSource",
                "config": {"path": synthetic_video},
            }
        }
        config_path = tmp_path / "session.yaml"
        config_path.write_text(yaml.safe_dump(raw), encoding="utf-8")
        template = build_app(merge_defaults(raw), raw, str(config_path))

        widgets = _widgets(template)
        widgets["Overlay-Helligkeitsschwelle (Grauwert)"].value = 208
        widgets["Speichern unter"].clicks += 1

        saved = tmp_path / "session-tuned.yaml"
        assert saved.exists()
        assert current_values(load_config(saved))["bright_threshold"] == 208
        # No live device chosen — the original file source stays untouched.
        document = yaml.safe_load(saved.read_text(encoding="utf-8"))
        assert document["video_source"]["config"]["path"] == synthetic_video

    def test_save_dialog_writes_the_selected_video_source(
        self, tmp_path, synthetic_video, no_capture_probe
    ):
        """Asserts saving persists the dropdown's capture device into the YAML."""
        from amon.ui.tune import build_app

        raw = {
            "video_source": {
                "class": "amon.sources.file.VideoFileSource",
                "config": {"path": synthetic_video, "processing_fps": 9},
            }
        }
        config_path = tmp_path / "session.yaml"
        config_path.write_text(yaml.safe_dump(raw), encoding="utf-8")
        template = build_app(merge_defaults(raw), raw, str(config_path))

        widgets = _widgets(template)
        source = widgets["Videoquelle"]
        # Inject a capture option without probing real hardware.
        source.options = {**source.options, "Kamera 0": "device:0"}
        source.value = "device:0"
        widgets["Speichern unter"].clicks += 1

        saved = yaml.safe_load(
            (tmp_path / "session-tuned.yaml").read_text(encoding="utf-8")
        )
        assert saved["video_source"]["class"].endswith("VideoInputStream")
        assert saved["video_source"]["config"]["device"] == 0
        assert saved["video_source"]["config"]["processing_fps"] == 9
        assert "path" not in saved["video_source"]["config"]