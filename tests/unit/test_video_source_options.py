"""Unit tests for live video-source dropdown helpers."""

import pytest

from amon.sources import (
    FILE_SOURCE_CLASS,
    STREAM_SOURCE_CLASS,
    list_video_source_options,
    video_source_choice_id,
    video_source_choice_label,
    video_source_spec,
)


class TestVideoSourceChoices:
    def test_choice_id_only_for_live_devices(self):
        assert (
            video_source_choice_id(
                {"class": STREAM_SOURCE_CLASS, "config": {"device": 0}}
            )
            == "device:0"
        )
        assert (
            video_source_choice_id(
                {
                    "class": FILE_SOURCE_CLASS,
                    "config": {"path": "clips/demo.avi"},
                }
            )
            == ""
        )

    def test_labels_are_german(self):
        assert video_source_choice_label("device:0") == "Kamera 0"
        assert video_source_choice_label("device:/dev/video0") == "Gerät (/dev/video0)"

    def test_options_list_only_capture_devices(self):
        current = {
            "class": FILE_SOURCE_CLASS,
            "config": {"path": "clips/demo.avi"},
        }
        options = list_video_source_options(current, devices=["0", "1"])

        assert options == {"Kamera 0": "device:0", "Kamera 1": "device:1"}
        assert "Datei (demo.avi)" not in options

    def test_options_keep_unprobed_current_device(self):
        current = {
            "class": STREAM_SOURCE_CLASS,
            "config": {"device": 2},
        }
        options = list_video_source_options(current, devices=["0"])

        assert options["Kamera 0"] == "device:0"
        assert options["Kamera 2"] == "device:2"

    def test_spec_switches_device_and_keeps_processing_fps(self):
        previous = {
            "class": STREAM_SOURCE_CLASS,
            "config": {"device": 0, "processing_fps": 10},
        }
        spec = video_source_spec("device:1", previous)

        assert spec["class"] == STREAM_SOURCE_CLASS
        assert spec["config"] == {"device": 1, "processing_fps": 10}

    def test_spec_drops_file_keys_when_switching_to_device(self):
        previous = {
            "class": FILE_SOURCE_CLASS,
            "config": {"path": "demo.avi", "realtime": True, "processing_fps": 12},
        }
        spec = video_source_spec("device:0", previous)

        assert spec["class"] == STREAM_SOURCE_CLASS
        assert spec["config"] == {"device": 0, "processing_fps": 12}
        assert "path" not in spec["config"]
        assert "realtime" not in spec["config"]

    def test_spec_rejects_file_choices(self):
        with pytest.raises(ValueError, match="unknown video source choice"):
            video_source_spec("file:clips/demo.avi", {})
