"""Unit tests for the rolling calibration preview behind the tuning UI."""

import time

import cv2
import numpy as np
import pytest

from amon.config import merge_defaults
from amon.ui.preview import PreviewEngine
from amon.ui.settings import current_values
from tests.helpers import make_frames

#: Seconds of synthetic video fed per calibration window (> WINDOW_SECONDS).
WINDOW = 2.0


@pytest.fixture
def config():
    return merge_defaults({})


@pytest.fixture
def engine(config):
    engine = PreviewEngine(config)
    yield engine
    engine.close()


def calibrate(engine, config, scene, **overrides):
    """Apply settings, feed one full window and return the rendered preview."""
    values = current_values(config)
    values.update(overrides)
    engine.apply(values)
    for frame in make_frames(scene, 0.0, WINDOW):
        engine.feed(frame)
    return engine.render()


class TestRollingCalibration:
    def test_window_yields_the_report_calibration_annotations(
        self, engine, config, scene
    ):
        """Asserts a closed window produces HUD elements, feature points and thresholds."""
        snapshot = calibrate(engine, config, scene)

        assert snapshot.calibrated
        assert snapshot.error is None
        texts = [element["text"] for element in snapshot.hud_elements]
        assert "CAM01" in texts and "REC" in texts
        assert snapshot.keypoint_count > 0
        assert "spatial/distortion" in snapshot.thresholds
        assert "temporal/noise" in snapshot.thresholds
        assert "hud/cam01/text" in snapshot.thresholds

    def test_preview_image_is_the_annotated_frame(self, engine, config, scene):
        """Asserts the snapshot carries a JPEG of the processed frame size."""
        snapshot = calibrate(engine, config, scene)

        image = cv2.imdecode(np.frombuffer(snapshot.jpeg, np.uint8), cv2.IMREAD_COLOR)
        assert image.shape == (snapshot.height, snapshot.width, 3)
        assert (snapshot.width, snapshot.height) == (320, 240)

    def test_preprocessing_applies_to_the_preview(self, engine, config, scene):
        """Asserts a 50% image size halves the previewed frame."""
        snapshot = calibrate(engine, config, scene, scale=50)

        assert (snapshot.width, snapshot.height) == (160, 120)
        image = cv2.imdecode(np.frombuffer(snapshot.jpeg, np.uint8), cv2.IMREAD_COLOR)
        assert image.shape[:2] == (120, 160)

    def test_letter_confidence_turns_words_into_symbols(self, engine, config, scene):
        """Asserts a high letter confidence labels overlays symbol-N instead of text."""
        readable = calibrate(engine, config, scene, min_glyph_match_score=0.45)
        strict = calibrate(engine, config, scene, min_glyph_match_score=0.9)

        assert "cam01" in [element["id"] for element in readable.hud_elements]
        assert strict.hud_elements
        assert all(
            element["id"].startswith("symbol-") for element in strict.hud_elements
        )

    def test_tracking_point_limit_is_visible(self, engine, config, scene):
        """Asserts the maximum tracking points setting bounds the previewed points."""
        snapshot = calibrate(engine, config, scene, max_corners=40)

        assert snapshot.keypoint_count == 40

    def test_changing_a_setting_drops_stale_annotations(self, engine, config, scene):
        """Asserts annotations measured with the old settings are not kept on screen."""
        calibrate(engine, config, scene)
        values = current_values(config)
        values["bright_threshold"] = 180
        engine.apply(values)

        snapshot = engine.render()
        assert not snapshot.calibrated
        assert snapshot.hud_elements == []
        assert snapshot.keypoint_count == 0
        assert snapshot.jpeg  # the video keeps playing while recalibrating

    def test_video_shows_before_the_first_window_closes(self, engine, config, scene):
        """Asserts a partial window still renders an (unannotated) preview frame."""
        engine.apply(current_values(config))
        for frame in make_frames(scene, 0.0, 0.1):
            engine.feed(frame)
        snapshot = engine.render()

        assert snapshot is not None
        assert not snapshot.calibrated
        assert snapshot.hud_elements == []


class TestFailureHandling:
    def test_detector_failure_is_reported_not_raised(self, scene):
        """Asserts a broken detector surfaces as an error instead of killing the preview."""
        config = merge_defaults(
            {"detectors": [{"class": "tests.helpers.FailingDetector", "config": {}}]}
        )
        engine = PreviewEngine(config)
        try:
            for frame in make_frames(scene, 0.0, 0.5):
                engine.feed(frame)
            snapshot = engine.render()
        finally:
            engine.close()

        assert snapshot.error is not None
        assert "failing" in snapshot.error

    def test_unavailable_source_is_reported(self, tmp_path):
        """Asserts an unopenable video source ends up as an error for the UI."""
        config = merge_defaults(
            {
                "video_source": {
                    "class": "amon.sources.file.VideoFileSource",
                    "config": {"path": str(tmp_path / "missing.avi")},
                }
            }
        )
        engine = PreviewEngine(config)
        engine.start()
        try:
            deadline = time.monotonic() + 5.0
            while engine.error is None and time.monotonic() < deadline:
                time.sleep(0.05)
            error = engine.error
        finally:
            engine.close()

        assert error is not None
        assert "missing.avi" in error

    def test_set_video_source_updates_config_and_clears_annotations(
        self, engine, config, scene
    ):
        """Asserts switching the source keeps the new spec and drops old overlays."""
        calibrate(engine, config, scene)
        engine.set_video_source(
            {
                "class": "amon.sources.file.VideoFileSource",
                "config": {"path": "other.avi"},
            }
        )

        assert engine.config["video_source"]["config"]["path"] == "other.avi"
        snapshot = engine.render()
        assert not snapshot.calibrated
        assert snapshot.hud_elements == []
