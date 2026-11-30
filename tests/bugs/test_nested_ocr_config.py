"""Regression: nested detector OCR overrides must keep sibling defaults."""

import pytest


class TestNestedOcrConfig:
    def test_nested_ocr_override_keeps_sibling_defaults(self):
        """Asserts that a nested OCR override preserves other HudDetector defaults."""
        from amon.detectors.hud import HudDetector
        from amon.util.textocr import DEFAULT_MIN_MATCH_SCORE

        detector = HudDetector({"ocr": {"glyph_font": "Custom.ttf"}})
        assert detector.config["glyph_font"] == "Custom.ttf"
        assert detector.config["min_glyph_match_score"] == DEFAULT_MIN_MATCH_SCORE
        assert detector.config["bright_threshold"] == 220
        assert detector.config["merge_kernel_rel"] == pytest.approx(0.03)
