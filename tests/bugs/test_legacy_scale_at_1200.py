"""Regression: HUD/spatial relative defaults still match legacy pixel values at width 1200."""

from amon.detectors.hud import HudDetector
from amon.detectors.spatial import SpatialDetector
from amon.util.scale import REFERENCE_WIDTH_PX, rel_width, rel_width_float, rel_width_sq

class TestDetectorRelativeDefaults:
    def test_hud_defaults_match_legacy_at_1200(self):
        """Asserts HUD relative defaults equal legacy pixel values at 1200px width."""
        detector = HudDetector()
        detector._frame_width = REFERENCE_WIDTH_PX
        assert detector._length_px("merge_kernel_rel") == 36
        assert detector._length_px("search_margin_rel") == 20
        assert detector._length_px("min_glyph_height_rel") == 8
        assert detector._area_px("min_element_area_rel_sq") == 15
        assert detector._area_px("min_glyph_area_rel_sq") == 20
        assert detector._length_px("glyph_crop_pad_rel") == 6

    def test_spatial_defaults_match_legacy_at_1200(self):
        """Asserts spatial relative defaults equal legacy pixel values at 1200px width."""
        detector = SpatialDetector()
        detector._frame_width = REFERENCE_WIDTH_PX
        assert detector._length_px("exclusion_dilate_rel") == 21
        assert detector._length_px("edge_margin_rel") == 24
        assert detector._length_px("hud_box_pad_rel") == 6
        assert detector._length_px("corner_min_distance_rel") == 7
        assert detector._length_pxf("fb_max_error_rel") == 1.5
        assert detector._length_pxf("floor_rel") == 2.5
        assert detector._length_px("region_size_rel") == 28
