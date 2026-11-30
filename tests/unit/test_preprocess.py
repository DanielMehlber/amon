"""Unit tests for the frame preprocessing stage."""

import numpy as np
import pytest
from amon.model import Frame
from amon.util.preprocess import FramePreprocessor
from amon.sources import SourceError

def _frame(width=200, height=100, value=128):
    image = np.full((height, width, 3), value, dtype=np.uint8)
    return Frame(index=0, timestamp=0.0, image=image)

class TestFramePreprocessor:
    def test_identity_is_disabled(self):
        """Asserts that default-identity settings leave preprocessing disabled and return the same frame object."""
        prep = FramePreprocessor(
            {"scale": 100, "rotate": 0, "brightness": 0, "contrast": 1.0}
        )
        assert not prep.enabled
        frame = _frame()
        assert prep(frame) is frame

    def test_scale_preserves_aspect_ratio(self):
        """Asserts that 50% scale halves both dimensions of a 200×100 frame."""
        prep = FramePreprocessor({"scale": 50})
        out = prep(_frame(200, 100))
        assert out.image.shape[:2] == (50, 100)

    def test_rotate_90_swaps_dimensions(self):
        """Asserts that a 90° rotate turns a 200×100 (W×H) frame into image shape (200, 100)."""
        prep = FramePreprocessor({"rotate": 90})
        out = prep(_frame(200, 100))
        assert out.image.shape[:2] == (200, 100)

    def test_rotate_180_keeps_dimensions(self):
        """Asserts that a 180° rotate leaves height and width unchanged."""
        prep = FramePreprocessor({"rotate": 180})
        out = prep(_frame(200, 100))
        assert out.image.shape[:2] == (100, 200)

    def test_brightness_raises_pixel_values(self):
        """Asserts that brightness +40 lifts mean pixel value from 100 to about 140."""
        prep = FramePreprocessor({"brightness": 40})
        out = prep(_frame(value=100))
        assert int(out.image.mean()) == pytest.approx(140, abs=1)

    def test_contrast_scales_around_zero(self):
        """Asserts that contrast 2.0 doubles mean pixel value from 50 to about 100."""
        prep = FramePreprocessor({"contrast": 2.0})
        out = prep(_frame(value=50))
        assert int(out.image.mean()) == pytest.approx(100, abs=1)

    def test_order_rotate_then_scale(self):
        """Asserts that rotate-then-scale yields 100×50 for a 200×100 input at 90° and 50% scale."""
        prep = FramePreprocessor({"rotate": 90, "scale": 50})
        # 200x100 → rotate 90 → 200x100 → scale 50% → 100x50
        out = prep(_frame(200, 100))
        assert out.image.shape[:2] == (100, 50)
