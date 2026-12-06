"""Unit tests for thresholds, config, plugins, detector sections, and OCR basics."""

import numpy as np
import pytest
from amon.config import DEFAULTS, load_config, merge_defaults
from amon.plugins import instantiate, load_class
from amon.util.stats import robust_threshold
from amon.util.textocr import levenshtein_norm, read_hud, read_text, slugify

class TestRobustThreshold:
    def test_empty_samples_fall_back_to_floor(self):
        """Asserts that an empty sample list returns the configured floor."""
        assert robust_threshold([], floor=2.5) == 2.5

    def test_threshold_clears_all_calibration_samples(self):
        """Asserts that the computed threshold sits strictly above every calibration sample."""
        samples = list(np.random.default_rng(1).normal(1.0, 0.1, 200))
        threshold = robust_threshold(samples)
        assert threshold > max(samples)

    def test_outliers_do_not_explode_threshold(self):
        """Asserts that a single huge calibration glitch does not inflate the threshold unboundedly."""
        samples = [0.1] * 100 + [50.0]  # one glitch during calibration
        threshold = robust_threshold(samples)
        assert threshold == pytest.approx(75.0)  # headroom * max, not sigma-based

    def test_floor_applies_to_zero_samples(self):
        """Asserts that all-zero samples still yield at least the floor threshold."""
        assert robust_threshold([0.0] * 50, floor=3.0) == 3.0

class TestConfig:
    def test_defaults_are_merged(self):
        """Asserts that partial overrides keep sibling default keys intact."""
        config = merge_defaults({"calibration": {"duration_seconds": 3.0}})
        assert config["calibration"]["duration_seconds"] == 3.0
        assert config["media"]["lead_seconds"] == DEFAULTS["media"]["lead_seconds"]

    def test_no_default_suppressions(self):
        """Asserts that defaults and an empty merge leave aggregation.suppresses empty."""
        assert DEFAULTS["aggregation"]["suppresses"] == {}
        config = merge_defaults({})
        assert config["aggregation"]["suppresses"] == {}

    def test_suppressions_must_be_listed_explicitly(self):
        """Asserts that only explicitly configured suppression rules are present after merge."""
        config = merge_defaults(
            {
                "aggregation": {
                    "suppresses": {"temporal/flicker": ["*"]},
                }
            }
        )
        assert config["aggregation"]["suppresses"] == {"temporal/flicker": ["*"]}
        assert "temporal/contrast" not in config["aggregation"]["suppresses"]

    def test_empty_yaml_section_keeps_mapping_defaults(self, tmp_path):
        """Asserts that a comment-only YAML section does not wipe mapping defaults."""
        path = tmp_path / "c.yaml"
        path.write_text("preprocessing:\n  # scale: 50\n", encoding="utf-8")
        config = load_config(path)
        assert config["preprocessing"] == DEFAULTS["preprocessing"]

    def test_null_does_not_replace_a_mapping_default(self):
        """Asserts that an explicit null leaves an existing mapping default in place."""
        config = merge_defaults({"preprocessing": None, "media": None})
        assert config["preprocessing"]["scale"] == 100
        assert config["media"]["lead_seconds"] == DEFAULTS["media"]["lead_seconds"]

    def test_scalar_null_still_overrides(self):
        """Asserts that null still replaces a scalar default."""
        config = merge_defaults({"session_name": None})
        assert config["session_name"] is None

    def test_load_config(self, tmp_path):
        """Asserts that load_config applies YAML overrides and fills remaining defaults."""
        path = tmp_path / "c.yaml"
        path.write_text("session_name: abc\nmedia:\n  gif_max_fps: 5\n")
        config = load_config(path)
        assert config["session_name"] == "abc"
        assert config["media"]["gif_max_fps"] == 5
        assert config["aggregation"]["cooldown_seconds"] > 0

class TestPlugins:
    def test_load_class(self):
        """Asserts that load_class resolves a dotted path to the TemporalDetector class."""
        cls = load_class("amon.detectors.temporal.TemporalDetector")
        assert cls.__name__ == "TemporalDetector"

    def test_instantiate_passes_config(self):
        """Asserts that instantiate builds a detector with overrides and default tolerance map."""
        detector = instantiate(
            {
                "class": "amon.detectors.temporal.TemporalDetector",
                "config": {"noise_floor": 9.0},
            }
        )
        assert detector.config["noise_floor"] == 9.0
        assert detector.config["tolerance"] == {
            "noise": 1.0,
            "flicker": 1.0,
            "contrast": 1.0,
        }
        assert detector.mode == "calibration"

class TestTolerance:
    def _calibrate_frames(self):
        from amon.model import Frame

        rng = np.random.default_rng(0)
        return [
            Frame(
                index=i,
                timestamp=i / 10.0,
                image=rng.integers(40, 80, (48, 64, 3), dtype=np.uint8),
            )
            for i in range(30)
        ]

    def test_scalar_tolerance_scales_all_thresholds(self):
        """Asserts that a scalar tolerance multiplies every calibrated threshold equally."""
        from amon.detectors.temporal import TemporalDetector

        frames = self._calibrate_frames()

        def calibrated(tolerance) -> dict:
            detector = TemporalDetector({"tolerance": tolerance})
            for frame in frames:
                detector.process(frame)
            return detector.finish_calibration().thresholds

        base = calibrated(1.0)
        scaled = calibrated(1.2)
        assert set(scaled) == set(base)
        for aid in base:
            assert scaled[aid] == pytest.approx(base[aid] * 1.2)

    def test_per_anomaly_tolerance_scales_only_named_types(self):
        """Asserts that per-type tolerance scales named channels and falls back for others."""
        from amon.detectors import resolve_tolerance
        from amon.detectors.temporal import CONTRAST, FLICKER, NOISE, TemporalDetector

        assert resolve_tolerance("temporal/noise", {"noise": 1.5}) == 1.5
        assert resolve_tolerance("hud/cam01/text", {"text": 1.3}) == 1.3
        assert resolve_tolerance("temporal/flicker", {"noise": 1.5}) == 1.0
        assert resolve_tolerance("temporal/flicker", {"default": 1.1}) == 1.1

        frames = self._calibrate_frames()
        base = TemporalDetector({"tolerance": 1.0})
        for frame in frames:
            base.process(frame)
        base_thr = base.finish_calibration().thresholds

        detector = TemporalDetector(
            {"tolerance": {"noise": 1.5, "flicker": 1.0, "contrast": 1.1}}
        )
        for frame in frames:
            detector.process(frame)
        scaled = detector.finish_calibration().thresholds

        assert scaled[NOISE] == pytest.approx(base_thr[NOISE] * 1.5)
        assert scaled[FLICKER] == pytest.approx(base_thr[FLICKER] * 1.0)
        assert scaled[CONTRAST] == pytest.approx(base_thr[CONTRAST] * 1.1)

class TestDetectorConfigSections:
    def test_temporal_and_spatial_sections_flatten(self):
        """Asserts that nested thresholds/features sections flatten onto detector config."""
        from amon.detectors.spatial import SpatialDetector
        from amon.detectors.temporal import TemporalDetector

        temporal = TemporalDetector({"thresholds": {"noise_floor": 4.0}})
        assert temporal.config["noise_floor"] == 4.0
        assert temporal.config["window_seconds"] == 0.5

        spatial = SpatialDetector({"features": {"max_corners": 80}})
        assert spatial.config["max_corners"] == 80
        assert spatial.config["bright_threshold"] == 220

class TestTextOcr:
    def _render_text(self, text: str, size: int = 28) -> np.ndarray:
        from amon.util.textocr import resolve_glyph_font
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype(str(resolve_glyph_font()), size=size)
        img = Image.new("L", (220, 48), 0)
        ImageDraw.Draw(img).text((8, 8), text, fill=255, font=font)
        return np.asarray(img)

    def test_reads_rendered_text(self):
        """Asserts that OCR recovers the exact string from a rendered glyph image."""
        assert read_text(self._render_text("CAM 01")) == "CAM 01"

    def test_rejects_tiny_speckles(self):
        """Sub-min-size bright blobs must not be matched as letters."""
        canvas = np.zeros((40, 40), np.uint8)
        canvas[10:13, 10:13] = 255  # 3x3 speck — below default min height/area
        assert read_text(canvas) == ""
        # Same speck clears size gates only if thresholds are lowered; it still
        # fails the letter-score gate and is reported as a symbol, not text.
        assert read_text(canvas, min_glyph_height=2, min_glyph_area=4) == ""
        assert read_hud(canvas, min_glyph_height=2, min_glyph_area=4).is_symbol

    def test_rejects_oversized_blobs(self):
        """Large bright regions must not be treated as glyphs."""
        canvas = np.zeros((120, 120), np.uint8)
        canvas[10:100, 10:100] = 255  # 90x90 — above default max height/width
        assert read_text(canvas) == ""
        # Even with raised size caps, a solid block is not a confident letter.
        assert read_text(canvas, max_glyph_height=100, max_glyph_width=100) == ""
        assert read_hud(
            canvas, max_glyph_height=100, max_glyph_width=100
        ).is_symbol

    def test_empty_image_reads_empty(self):
        """Asserts that a blank canvas yields empty text and is not a symbol."""
        assert read_text(np.zeros((20, 20), np.uint8)) == ""
        assert not read_hud(np.zeros((20, 20), np.uint8)).is_symbol
