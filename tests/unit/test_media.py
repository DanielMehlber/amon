"""Unit tests for evidence region timeline helpers."""

from pathlib import Path
import numpy as np
from amon.runtime.media import HIGHLIGHT, regions_at, write_event_gif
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
