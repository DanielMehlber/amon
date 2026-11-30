"""Regression: OCR symbols vs letters — icons, fragmented S, lone glyphs."""

import numpy as np
import pytest

from amon.detectors.hud import HudDetector
from amon.util.textocr import read_hud, read_text
from tests.helpers import calibrate


class TestOcrSymbolLetter:
    def _render_text(self, text: str, size: int = 28) -> np.ndarray:
        from amon.util.textocr import resolve_glyph_font
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype(str(resolve_glyph_font()), size=size)
        img = Image.new("L", (220, 48), 0)
        ImageDraw.Draw(img).text((8, 8), text, fill=255, font=font)
        return np.asarray(img)


    def test_icons_are_symbols_not_forced_letters(self):
        """Asserts that icon-like shapes are classified as symbols with empty text."""
        import cv2

        # Filled dot previously forced to "4"; must be a symbol now.
        dot = np.zeros((48, 48), np.uint8)
        cv2.circle(dot, (24, 24), 10, 255, -1)
        result = read_hud(dot)
        assert result.is_symbol
        assert result.text == ""
        assert read_text(dot) == ""

        cross = np.zeros((64, 64), np.uint8)
        cv2.line(cross, (32, 8), (32, 56), 255, 2)
        cv2.line(cross, (8, 32), (56, 32), 255, 2)
        assert read_hud(cross).is_symbol


    def test_fragmented_single_s_rescored_as_letter(self):
        """Noisy/fragmented lone S must not fall through to symbol-N."""
        from amon.util.textocr import resolve_glyph_font
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype(str(resolve_glyph_font()), size=18)
        cell = Image.new("L", (48, 48), 0)
        ImageDraw.Draw(cell).text((4, 4), "S", fill=255, font=font)
        ink = np.asarray(cell)
        canvas = np.full_like(ink, 50)
        canvas = np.maximum(
            canvas, ((ink.astype(np.float32) / 255) * 200).astype(np.uint8)
        )
        rng = np.random.default_rng(0)
        noisy = np.clip(
            canvas.astype(np.int16) + rng.integers(-20, 20, canvas.shape), 0, 255
        ).astype(np.uint8)
        result = read_hud(
            noisy, min_glyph_height=2, min_glyph_area=1, max_glyph_height=40
        )
        assert not result.is_symbol
        assert result.text == "S"



class TestHudSingleLetterRegression:
    def test_single_letter_elements_are_letters_not_symbols(self, scene):
        """Lone glyphs must calibrate as letter IDs, not symbol-N."""
        detector = HudDetector()
        calibrate(detector, scene)
        by_text = {e.text: e for e in detector._elements.values()}
        for letter in ("S", "A", "X"):
            assert letter in by_text, f"missing lone {letter!r}"
            element = by_text[letter]
            assert not element.element_id.startswith("symbol-")
            assert element.element_id == letter.lower()

