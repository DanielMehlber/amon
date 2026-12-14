"""Unit tests for evidence region timeline helpers."""

from pathlib import Path
import numpy as np
import pytest
from amon.runtime.media import HIGHLIGHT, annotate_calibration, regions_at, write_event_gif
from amon.model import AnomalyEvent

def test_regions_at_tracks_latest_nonempty_box():
    """Asserts that empty timeline gaps keep the previous box and pre-start uses fallback."""
    timeline = [
        (1.0, [(10, 10, 20, 10)]),
        (2.0, []),  # blink gap — keep previous
        (3.0, [(40, 40, 50, 20)]),
    ]
    assert regions_at(timeline, 0.5, fallback=[(1, 1, 1, 1)]) == [(1, 1, 1, 1)]
    assert regions_at(timeline, 1.5) == [(10, 10, 20, 10)]
    assert regions_at(timeline, 2.5) == [(10, 10, 20, 10)]
    assert regions_at(timeline, 3.5) == [(40, 40, 50, 20)]


def _label_height(height: int, width: int) -> int:
    """Pixel height of the HUD label drawn above a box in the upper third."""
    box = (width // 10, height // 3, width // 8, height // 12)
    image = np.zeros((height, width, 3), np.uint8)
    canvas = annotate_calibration(
        image,
        {"hud_elements": [{"id": "cam01", "box": box, "text": "CAM01"}]},
    )
    band = canvas[: box[1]]
    rows = np.where(band.any(axis=2).any(axis=1))[0]
    assert len(rows), "label was not drawn"
    return int(rows.max() - rows.min() + 1)


def test_calibration_labels_keep_a_constant_fraction_of_the_frame():
    """A small feed and a large one get the same label size relative to the frame."""
    small = _label_height(240, 320)
    large = _label_height(1080, 1920)
    assert large / small == pytest.approx(1080 / 240, rel=0.2)
    assert small / 240 == pytest.approx(large / 1080, rel=0.2)
    assert 0.015 < small / 240 < 0.06
