"""CLI tests: startup errors and the export command."""

from pathlib import Path
import yaml
from amon.__main__ import main

def write_config(path: Path, **overrides) -> str:
    config = {
        "video_source": {
            "class": "amon.sources.file.VideoFileSource",
            "config": {"path": "does-not-exist.avi"},
        }
    }
    config.update(overrides)
    path.write_text(yaml.safe_dump(config))
    return str(path)

class TestCli:
    def test_monitor_reports_unopenable_source(self, tmp_path, capsys):
        """Asserts that monitor exits 1 and prints when the video source cannot be opened."""
        config = write_config(tmp_path / "c.yaml")
        assert main(["monitor", config]) == 1
        assert "cannot open" in capsys.readouterr().err

    def test_tune_command_passes_the_raw_document(self, tmp_path, monkeypatch):
        """Asserts tune serves the UI with the unmerged YAML so saving keeps it clean."""
        import amon.ui.tune

        config = write_config(tmp_path / "c.yaml")
        captured = {}
        monkeypatch.setattr(
            amon.ui.tune,
            "serve",
            lambda merged, raw, path, port: captured.update(
                merged=merged, raw=raw, path=path, port=port
            ),
        )

        assert main(["tune", config]) == 0
        assert captured["path"] == config
        assert captured["port"] == amon.ui.tune.DEFAULT_PORT
        assert "aggregation" not in captured["raw"]
        assert captured["merged"]["aggregation"]["suppresses"] == {}

    def test_synth_clean_omits_anomalies(self, tmp_path, monkeypatch):
        """Asserts ``synth --clean`` asks for an anomaly-free clip."""
        import amon.synthetic

        captured = {}
        monkeypatch.setattr(
            amon.synthetic,
            "write_video",
            lambda path, **kwargs: captured.update(path=path, **kwargs) or path,
        )
        out = str(tmp_path / "clean.avi")
        assert main(["synth", out, "--clean"]) == 0
        assert captured["path"] == out
        assert captured["anomalies"] is False

    def test_export_command(self, completed_session, tmp_path, capsys):
        """Asserts that export writes an HTML report for a completed session and exits 0."""
        session_config, session_id = completed_session
        config = write_config(tmp_path / "c.yaml", data_dir=session_config["data_dir"])
        out = tmp_path / "report.html"
        assert (
            main(["export", config, "--session", session_id, "--output", str(out)]) == 0
        )
        assert out.exists()
