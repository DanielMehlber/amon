"""Shared fixtures: synthetic test video and a completed monitoring session."""

from __future__ import annotations

import pytest

from amon.config import merge_defaults
from amon.synthetic import write_video


@pytest.fixture(scope="session")
def synthetic_video(tmp_path_factory) -> str:
    """Path to the deterministic synthetic test video."""
    path = tmp_path_factory.mktemp("video") / "synthetic.avi"
    return write_video(str(path))


@pytest.fixture(scope="session")
def scene():
    """Direct (codec-free) access to synthetic frames for unit tests."""
    from amon.synthetic import SyntheticVideo

    return SyntheticVideo()


@pytest.fixture(scope="session")
def completed_session(synthetic_video, tmp_path_factory):
    """Run the full pipeline once on the synthetic video.

    Returns ``(config, session_id)``; tests inspect the resulting database
    and media files.
    """
    from amon.runtime.pipeline import Pipeline

    data_dir = tmp_path_factory.mktemp("data")
    config = merge_defaults(
        {
            "session_name": "e2e",
            "data_dir": str(data_dir),
            "video_source": {
                "class": "amon.sources.file.VideoFileSource",
                "config": {"path": synthetic_video},
            },
            "calibration": {"duration_seconds": 10.0},
            # Explicit — defaults ship with no suppressions.
            "aggregation": {
                "suppresses": {
                    "temporal/flicker": ["*"],
                    "temporal/noise": ["temporal/contrast"],
                    "hud/#/size": ["hud/#/text", "hud/#/position"],
                    "hud/#/position": ["hud/#/text"],
                }
            },
        }
    )
    session_id = Pipeline(config).run()
    return config, session_id
