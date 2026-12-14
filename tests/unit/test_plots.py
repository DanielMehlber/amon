"""Intensity plots: measured value, calibrated baseline, baseline ± tolerance."""

import pytest

from amon.ui.plots import ACCENT, BASELINE_COLOR, intensity_figure, measurement_plot

ACCENT_MUTED = "#9e9e9e"


def _legend(fig):
    legends = [obj for obj in fig.above if obj.__class__.__name__ == "Legend"]
    assert len(legends) == 1
    assert not any(obj.__class__.__name__ == "Legend" for obj in fig.center)
    return legends[0]


def _item(fig, label):
    for item in _legend(fig).items:
        if item.label.value == label:
            return item
    raise AssertionError(f"missing legend entry {label!r}")


def _ys(fig, label):
    return list(_item(fig, label).renderers[0].data_source.data["y"])


def _xs(fig, label):
    return list(_item(fig, label).renderers[0].data_source.data["x"])


def _event(**overrides):
    event = {
        "anomaly_id": "temporal/noise",
        "detector": "temporal",
        "start": 16.0,
        "end": 19.0,
        "max_intensity": 20.0,
        "threshold": 7.32,
        "timeline": [[16.0, 14.7], [19.0, 20.0]],
        "metadata": {
            "measurement": {
                "baseline": 4.0,
                "tolerance": 3.32,
                "timeline": [
                    [14.5, 3.8],
                    [15.5, 4.2],
                    [16.0, 8.1],
                    [17.5, 20.0],
                    [19.0, 9.0],
                    [19.6, 4.1],
                    [20.2, 3.9],
                ],
            }
        },
        "regions": [],
        "media": None,
        "status": "completed",
    }
    event.update(overrides)
    return event


class TestMeasurementPlot:
    def test_upper_crossing_is_baseline_plus_tolerance(self):
        """Noise rises through the calibrated value plus the tolerance."""
        levels = measurement_plot(_event(), calibration_seconds=10.0)
        assert levels["baseline"] == pytest.approx(4.0)
        assert levels["threshold"] == pytest.approx(7.32)
        assert min(levels["xs"]) == pytest.approx(4.5)
        assert max(levels["xs"]) == pytest.approx(10.2)
        assert levels["start"] == pytest.approx(6.0)
        assert levels["end"] == pytest.approx(9.0)
        assert max(levels["ys"]) == pytest.approx(20.0)

    def test_lower_crossing_uses_the_calibrated_std_not_a_deviation(self):
        """Contrast is the frame std. A drop crosses baseline minus tolerance."""
        event = _event(
            anomaly_id="temporal/contrast",
            threshold=0.33,
            max_intensity=0.57,
            start=23.0,
            end=26.5,
            timeline=[[23.0, 0.51], [26.5, 0.57]],
            metadata={
                "baseline_std": 31.79,
                "measurement": {
                    "baseline": 31.79,
                    "tolerance": 10.5,
                    "timeline": [
                        [22.0, 31.5],
                        [23.0, 18.0],
                        [25.0, 14.2],
                        [26.5, 19.0],
                        [27.5, 31.2],
                    ],
                },
            },
        )
        levels = measurement_plot(event, calibration_seconds=10.0)
        assert levels["baseline"] == pytest.approx(31.79)
        assert levels["threshold"] == pytest.approx(31.79 - 10.5)
        assert min(levels["ys"]) == pytest.approx(14.2)
        assert levels["start"] == pytest.approx(13.0)
        assert levels["end"] == pytest.approx(16.5)

    def test_missing_series_is_not_a_zero_baseline(self):
        event = _event(metadata={"baseline_std": 31.79})
        assert measurement_plot(event) is None


class TestIntensityFigure:
    def test_legend_lines_and_event_markers(self):
        """Legend names the four series; start and end are marked."""
        event = _event()
        fig = intensity_figure(event, calibration_seconds=10.0)
        assert [item.label.value for item in _legend(fig).items] == [
            "intensity",
            "calibrated baseline",
            "threshold (baseline+tolerance)",
        ]
        assert _ys(fig, "calibrated baseline") == pytest.approx([4.0, 4.0])
        assert _ys(fig, "threshold (baseline+tolerance)") == pytest.approx([7.32, 7.32])
        assert _xs(fig, "intensity")[0] < 6.0 < 9.0 < _xs(fig, "intensity")[-1]
        assert _item(fig, "intensity").renderers[0].glyph.line_color == ACCENT
        assert _item(fig, "calibrated baseline").renderers[0].glyph.line_color == BASELINE_COLOR
        assert _item(fig, "threshold (baseline+tolerance)").renderers[0].glyph.line_color == ACCENT_MUTED
        assert fig.background_fill_color == "white"
        assert fig.sizing_mode == "stretch_width"
        assert fig.title is None or not getattr(fig.title, "text", None)

        spans = [obj for obj in fig.center if obj.__class__.__name__ == "Span"]
        assert sorted(span.location for span in spans) == pytest.approx([6.0, 9.0])
        labels = [
            obj.text
            for obj in fig.center
            if obj.__class__.__name__ == "Label" and obj.y_units == "data"
        ]
        assert "start 6.0s" in labels
        assert "end 9.0s" in labels

    def test_contrast_figure_does_not_use_the_deviation_score(self):
        event = _event(
            anomaly_id="temporal/contrast",
            threshold=0.33,
            max_intensity=0.57,
            start=23.0,
            end=26.5,
            timeline=[[23.0, 0.51], [26.5, 0.57]],
            metadata={
                "measurement": {
                    "baseline": 31.79,
                    "tolerance": 10.5,
                    "timeline": [
                        [22.0, 32.0],
                        [23.0, 20.0],
                        [26.5, 18.0],
                        [27.5, 31.0],
                    ],
                }
            },
        )
        fig = intensity_figure(event)
        assert _ys(fig, "calibrated baseline") == pytest.approx([31.79, 31.79])
        assert _ys(fig, "threshold (baseline+tolerance)") == pytest.approx([21.29, 21.29])
        assert min(_ys(fig, "intensity")) < _ys(fig, "threshold (baseline+tolerance)")[0] < _ys(fig, "calibrated baseline")[0]
        assert max(_ys(fig, "intensity")) > 30

    def test_suppressed_samples_are_a_dashed_segment(self):
        """A stored suppression span restyles those samples; the threshold stays signed."""
        event = _event(
            metadata={
                "measurement": {
                    "baseline": 4.0,
                    "tolerance": 3.32,
                    "timeline": [
                        [14.0, 9.0],
                        [15.0, 12.0],
                        [15.9, 11.0],
                        [16.0, 8.1],
                        [17.5, 20.0],
                        [19.0, 9.0],
                        [20.2, 3.9],
                    ],
                },
                "suppressed": [
                    {"start": 14.0, "end": 15.9, "suppressor": "temporal/flicker"}
                ],
            }
        )
        fig = intensity_figure(event, calibration_seconds=10.0)
        labels = [item.label.value for item in _legend(fig).items]
        assert labels == [
            "intensity",
            "suppressed by other anomalies",
            "calibrated baseline",
            "threshold (baseline+tolerance)",
        ]
        dashed = _item(fig, "suppressed by other anomalies").renderers[0].glyph
        assert dashed.line_color == ACCENT
        assert dashed.line_dash not in ("solid", [])
        xs = [
            x
            for x in _item(fig, "suppressed by other anomalies").renderers[0].data_source.data["x"]
            if x == x
        ]
        assert min(xs) == pytest.approx(4.0)
        assert any(x < 6.0 for x in xs)
        assert max(xs) == pytest.approx(6.0)
        assert _ys(fig, "calibrated baseline") == pytest.approx([4.0, 4.0])
        assert _ys(fig, "threshold (baseline+tolerance)") == pytest.approx([7.32, 7.32])
