"""Regression: non-realtime processing_fps skips must not fire overload warnings."""

from unittest.mock import patch

from amon.sources.file import VideoFileSource
from amon.synthetic import FPS


def test_non_realtime_processing_fps_skips_do_not_warn(synthetic_video):
    """Intentional processing_fps subsample must not fire overload warnings."""
    with patch("amon.sources.frame_buffer.log.warning") as warn:
        with VideoFileSource(
            {
                "path": synthetic_video,
                "realtime": False,
                "processing_fps": FPS / 2.0,
                "warn_on_dropped_frames": True,
            }
        ) as source:
            for i, _frame in enumerate(source.frames()):
                if i >= 30:
                    break
        assert not warn.called
