"""Command line interface: ``python -m amon <command>``.

Commands:

- ``monitor <config>``: run a monitoring session (Ctrl-C stops gracefully).
- ``report <config>``: launch the browser-based report UI.
- ``tune <config>``: adjust detector settings with a live calibration preview.
- ``export <config> --session <id>``: export a session report.
- ``synth <path>``: generate the synthetic test video (``--clean`` omits anomalies).
"""

from __future__ import annotations

import argparse
import sys

from amon.config import load_config


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="amon", description="Video anomaly monitoring framework"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_monitor = sub.add_parser("monitor", help="run a monitoring session")
    p_monitor.add_argument("config", help="path to the YAML configuration file")
    p_monitor.add_argument(
        "--max-frames", type=int, default=None, help="stop after N frames"
    )
    p_monitor.add_argument(
        "--log-level",
        default=None,
        help="override logging.file_level (DEBUG, INFO, WARNING, ERROR)",
    )
    p_monitor.add_argument(
        "--console-log-level",
        default=None,
        help="override logging.console_level (DEBUG, INFO, WARNING, ERROR)",
    )

    p_report = sub.add_parser("report", help="launch the report UI in the browser")
    p_report.add_argument("config", help="path to the YAML configuration file")

    p_tune = sub.add_parser(
        "tune", help="adjust the configuration with a live calibration preview"
    )
    p_tune.add_argument("config", help="path to the YAML configuration file")
    p_tune.add_argument(
        "--port",
        type=int,
        default=None,
        help="port of the tuning UI (default 5007)",
    )

    p_export = sub.add_parser("export", help="export a session report")
    p_export.add_argument("config", help="path to the YAML configuration file")
    p_export.add_argument("--session", required=True, help="session ID to export")
    p_export.add_argument(
        "--format", default=None, help="export format (default: from config)"
    )
    p_export.add_argument("--output", default=None, help="output file path")

    p_synth = sub.add_parser("synth", help="generate the synthetic test video")
    p_synth.add_argument("path", help="output video path (.avi or .mp4)")
    p_synth.add_argument(
        "--clean",
        action="store_true",
        help="omit scheduled anomalies (baseline HUD only; for tuning)",
    )

    args = parser.parse_args(argv)

    if args.command == "synth":
        from amon.synthetic import write_video

        print(write_video(args.path, anomalies=not args.clean))
        return 0

    config = load_config(args.config)
    if args.command == "monitor":
        log_cfg = config.setdefault("logging", {})
        if getattr(args, "log_level", None):
            log_cfg["file_level"] = args.log_level
        if getattr(args, "console_log_level", None):
            log_cfg["console_level"] = args.console_log_level

    from amon.util.logging_setup import configure_logging

    configure_logging(config)

    if args.command == "monitor":
        return _monitor(config, args.max_frames)
    if args.command == "report":
        from amon.ui.report import serve

        serve(config)
        return 0
    if args.command == "tune":
        from amon.ui.tune import DEFAULT_PORT, serve

        serve(
            config,
            _load_raw_config(args.config),
            args.config,
            args.port or DEFAULT_PORT,
        )
        return 0
    if args.command == "export":
        from amon.export.exporters import export_session

        out = export_session(config, args.session, args.format, args.output)
        print(out)
        return 0
    return 2


def _load_raw_config(path: str) -> dict:
    """The YAML document exactly as written on disk (no defaults merged in).

    The tuning UI writes its changes back into this tree, so saving never
    bakes the framework defaults into the user's file.
    """
    import yaml

    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _monitor(config: dict, max_frames) -> int:
    from amon.runtime.pipeline import Pipeline
    from amon.sources import SourceError

    try:
        pipeline = Pipeline(config)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        session_id = pipeline.run(max_frames=max_frames)
    except KeyboardInterrupt:
        # run() already flushed open anomalies and finished the session.
        session_id = pipeline.session_id
        if session_id:
            print(f"session {session_id} stopped by user", file=sys.stderr)
        else:
            print("stopped by user", file=sys.stderr)
        return 0
    print(f"session {session_id} completed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
