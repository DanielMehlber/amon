"""Unit tests for relative geometry scaling helpers."""

from amon.detectors.hud import HudDetector
from amon.util.scale import REFERENCE_WIDTH_PX, rel_width, rel_width_float, rel_width_sq


class TestScaleHelpers:
    def test_rel_round_trip_at_reference(self):
        """Asserts relative width helpers recover the original pixels at REFERENCE_WIDTH."""
        assert rel_width(15 / REFERENCE_WIDTH_PX, REFERENCE_WIDTH_PX) == 15
        assert rel_width(20 / REFERENCE_WIDTH_PX, REFERENCE_WIDTH_PX) == 20
        assert rel_width_sq(15 / REFERENCE_WIDTH_PX**2, REFERENCE_WIDTH_PX) == 15

    def test_rel_scales_with_frame(self):
        """Asserts relative widths scale down proportionally for narrower frames."""
        # 15 px @ 1200 → 4 px @ 300 (25% scale)
        assert rel_width(15 / REFERENCE_WIDTH_PX, 300) == 4
        assert rel_width_float(30 / REFERENCE_WIDTH_PX, 300) == 7.5

    def test_rel_round_up_for_max_gates(self):
        """Asserts round_up ceils fractional scaled widths for max-gate headroom."""
        # 96/1200 * 320 = 25.6 → ceil keeps glyph headroom after size anomalies
        assert rel_width(96 / REFERENCE_WIDTH_PX, 320, round_up=True) == 26


class TestDetectorRelativeDefaults:
    def test_hud_merge_kernel_scales_down(self):
        """Asserts HUD relative lengths and floors scale down at 25% frame width."""
        detector = HudDetector()
        detector._frame_width = 300  # 25% of 1200
        assert detector._length_px("merge_kernel_rel") == 9
        assert detector._length_px("search_margin_rel") == 5
        assert detector._length_px("glyph_crop_pad_rel") == 2
        assert detector._length_pxf("position_floor_rel") == 1.5
        assert detector._length_pxf("new_match_distance_rel") == 7.5
