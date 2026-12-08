# amon - Developer Guide

This document describes the architecture, the image-processing algorithms
and the extension points. The code favours small interfaces and KISS: the
framework owns all generic logic; plugins only implement their algorithm.

## Architecture overview

Code under `amon/` is split into focused subpackages so the package root
stays small:

| Package | Role |
|---|---|
| `amon.sources` | Video input plugins |
| `amon.detectors` | Anomaly detector plugins |
| `amon.runtime` | Session pipeline, aggregation, SQLite, GIF media |
| `amon.ui` | Panel report and configuration-tuning UIs |
| `amon.export` | HTML/CSV exporters |
| `amon.util` | Shared helpers (preprocess, OCR, stats, scale, …) |

```
VideoSource ──frames──▶ Pipeline ──intensities──▶ EventAggregator
                          │                            │ events
                          │  Detector plugins          ▼
                          │  (calibration ▸ detection) BackgroundWorker (separate process)
                          │                            ├─ GIF generation (runtime/media.py)
                          ▼                            └─ SQLite writes (runtime/db.py)
                        ring buffer (evidence clips)

Report UI (Panel, ui/report.py) ◀── reads ── SQLite + media files ── reads ──▶ Exporters
```

- `amon/runtime/pipeline.py` - the session lifecycle: calibration phase, switch to
  detection, per-frame aggregation, evidence-clip capture, worker hand-off.
- `amon/runtime/aggregate.py` - threshold crossing → event state machine, plus the
  suppression hierarchy.
- `amon/runtime/worker.py` - a `multiprocessing.Process` receiving jobs through a
  queue; the pipeline never blocks on I/O (non-functional requirement).
- `amon/runtime/db.py` - SQLite persistence (sessions, calibrations, events).
- `amon/ui/report.py`, `amon/ui/panel_offline.py`, `amon/export/exporters.py`, `amon/ui/plots.py` -
  Panel UI (with explicit offline resource configuration), standalone HTML export.
- `amon/ui/settings.py`, `amon/ui/preview.py`, `amon/ui/tune.py` - the configuration
  tuning tool (`python -m amon tune <config>`): tunable-setting table,
  rolling calibration preview, Panel UI.

## Detector interface (`amon/detectors/__init__.py`)

```python
class MyDetector(Detector):
    name = "mine"

    def _calibrate(self, frame): ...            # gather statistics
    def _finish_calibration(self) -> CalibrationResult: ...  # thresholds + baseline
    def _detect(self, frame) -> Dict[str, float]: ...        # anomaly id -> intensity
```

Key points:

- Detectors start in **calibration mode**; the pipeline feeds frames, then
  calls `finish_calibration()`, which returns a `CalibrationResult`
  (thresholds + JSON-serialisable annotations) and switches the detector
  to **detection mode**. Mode handling lives in the base class.
- `process(frame)` returns a mapping of anomaly IDs (e.g.
  `hud/cam01/text`) to intensity values. The *pipeline* queries
  `thresholds()` and decides what constitutes a detection - detectors
  never aggregate events themselves.
- Optional hooks: `metadata(anomaly_id)` (static context stored with the
  event) and `regions(anomaly_id)` (image regions to highlight in the
  evidence GIF).
- `default_config()` may nest knobs under sections (`ocr`, `thresholds`,
  …); the base class deep-merges YAML overrides and flattens sections for
  runtime access. `tolerance` stays a nested map.
- Register the detector in the config; no core changes needed:

```yaml
detectors:
  - class: mypackage.MyDetector
    config: {some_option: 3}
```

## Video source interface (`amon/sources/__init__.py`)

Implement `fps` and `frames()` (a generator of `Frame` objects), raise
`SourceError` when the stream cannot be opened. Bundled implementations:

- `VideoFileSource` — pre-recorded files (`amon/sources/file.py`). Optional
  ``processing_fps`` skips frames so the pipeline never sees more than that
  many frames per second of video time; ``realtime`` paces wall-clock delivery
  and skips ahead when the pipeline lags (same overload warning as live
  capture unless ``warn_on_dropped_frames: false``).
- `VideoInputStream` — live capture devices such as USB adapters or
  capture cards (`amon/sources/stream.py`).  Prefer numeric ``device``
  indices (portable across Linux/macOS/Windows); OpenCV selects the native
  backend via ``CAP_ANY``.  Native resolution and FPS are auto-detected;
  ``processing_fps`` optionally throttles output.  A reader thread feeds a
  dropping ``frame_buffer_size`` queue (default 1) so a slow pipeline
  discards oldest frames instead of growing RAM; sustained drops log a
  hardware-too-slow warning unless ``warn_on_dropped_frames: false``.
  Transient capture failures reopen the device
  up to ``reconnect_attempts`` times.  When the configured device is
  unavailable, open alternatives are listed in the error before the
  pipeline aborts.

Reference a plugin from the config by dotted class path; no core changes needed.

## Preprocessing (`amon/util/preprocess.py`)

After each frame leaves the video source, the pipeline runs
``FramePreprocessor`` (config key ``preprocessing``):

- ``scale`` — percent of input size, aspect preserved
- ``rotate`` — degrees clockwise (90/180/270 use a fast OpenCV path)
- ``brightness`` / ``contrast`` — ``out = contrast * image + brightness``

Order is rotate → scale → brightness/contrast.  Identity defaults disable
the stage.  Applies to every source type.

## Image-processing algorithms

Intuition-first explanations for developers new to computer vision live in
the [algorithm knowledge base](docs/README.md). The sections below focus on
how those techniques are wired into this codebase.

### Threshold calibration (`amon/util/stats.py`)

All detectors collect intensity samples on clean calibration footage and
derive thresholds as `max(floor, median + k·MAD·1.4826, 1.5·max(samples))`.
The MAD-based sigma is robust against occasional glitches; the
`1.5·max` term guarantees clearance above everything seen during
calibration; the floor encodes the metric's physical scale. Config key
`tolerance` (default `1.0`, or a per-anomaly mapping keyed by trailing
segment / full ID / `default`) then multiplies calibrated thresholds —
`noise: 1.2` requires that intensity to exceed the learned cutoff by
20%. No manual per-metric absolute tuning is required.

Detector YAML configs are **sectioned** (`ocr`, `thresholds`,
`segmentation`, …). The base ``Detector`` deep-merges overrides into
``default_config()``, then flattens sections so runtime code still reads
flat keys (`self.config["glyph_font"]`). ``tolerance`` stays a nested map.
Flat overrides in tests (e.g. `HudDetector({"new_track_ttl_seconds": 0.5})`)
still work.

### Temporal detector (`detectors/temporal.py`)

- **Noise**: robust std (`1.4826·MAD`) of the frame difference after
  removing its spatial mean. Global brightness changes cancel out;
  small blinking HUD regions barely move the median - only dense,
  per-pixel change (sensor noise) scores high.
- **Flicker**: mean absolute change of global brightness over a short
  sliding window - uniform oscillation moves the global mean strongly.
- **Contrast**: relative deviation of the intensity std from the
  calibrated baseline.

### HUD detector (`detectors/hud.py`)

HUD overlays are assumed bright. Calibration collects per-frame bright
masks (`gray > bright_threshold`) and the temporal max image; the union
mask is dilated and split into connected components = HUD elements. Per
element it learns: bounding box, centroid, pixel count, text (via the
offline glyph matcher in `textocr.py`, Otsu-binarised, matched against
TrueType templates (default: bundled VCR OSD Mono under `amon/fonts/`;
override with `glyph_font`); size gates and the merge dilation are
fractions of the processed frame width (`*_rel` / `*_rel_sq`,
authored as absolute pixels at ~1200 px) so downscaling does not require
retuning; OCR crops pad by `glyph_crop_pad_rel` beyond the bright-mask
box so anti-aliased glyph edges are not clipped; glyphs scoring below
`min_glyph_match_score` are not forced
to a letter — icon-only or unreadable crops become `symbol-1`,
`symbol-2`, … for both calibrated element IDs and unexpected `/new`
overlays) and the blink toggle rate (and ``on_ratio``). Each calibrated
element has a centre. ``search_margin_rel`` is a fraction of the processed
frame width (default 20/1200) and is the identity tolerance. While the
label centre stays inside that margin of the calibrated element, it is the
same element: text change, size change, and blink still apply. A centre
outside that margin leaves the original element absent, and a bright blob
elsewhere is a new overlay. There is no ``hud/<id>/position`` channel.
Intensities are normalised Levenshtein text distance, relative box-area
change, toggle-rate deviation over the blink window, and
``hud/<id>/missing``. A steadily visible element (``on_ratio`` near 1, not
a blinker) raises ``missing`` after it has been absent for the blink window
(default 2 s). Shorter gaps, including a normal blink-off half-cycle, stay
quiet. Blinkers raise ``hud/<id>/blink`` when they stop or stay absent long
enough for the window to fill, including slow blinkers whose calibrated
toggle rate is below ``blink_floor`` (about 1 Hz); the same metric covers a
frequency change. Unexpected overlays each get a channel
``hud/<slug>/new`` named from the **first** OCR reading (letters or digits);
continuity is by centroid so later glyph rewrites do not open a second
event or calibrated-style text/size/blink/missing anomalies.

### Spatial detector (`detectors/spatial.py`)

Calibration builds the temporal median of sampled frames (baseline image)
and detects Shi-Tomasi corners on it, masking out dilated ever-bright
(HUD) pixels so HUD overlays are ignored. Detection tracks all corners
from the baseline into the current frame with pyramidal Lucas-Kanade flow
plus a forward-backward consistency check; the intensity is the
third-largest displacement, which tolerates single-point outliers but
responds to any locally coherent distortion. Regions around displaced
points are attached as highlights.

## Event aggregation and the suppression hierarchy

`EventAggregator.update(t, readings)` implements a per-anomaly state
machine: an event opens at threshold crossing, stays open while intensity
re-crosses within `cooldown_seconds`, and is dropped if shorter than
`min_duration_seconds`. Continuous anomalies therefore produce exactly
one event. Open events are also written to the database as `status=ongoing`
(refreshed about once per second) so a live report refresh can show
anomalies that have not closed yet; closing promotes the same row to
`completed` and attaches the evidence GIF.

Per-run diagnostic logs go to `logging.dir` / `<session_id>.log` (default
`logs/`). Console and file levels are set separately (`console_level`,
`file_level`; defaults INFO / DEBUG). Files rotate at `logging.max_bytes`
(50 MiB) with `backup_count` backups so multi-day DEBUG traces cannot fill
the disk. Use `file_level: DEBUG` (or `--log-level DEBUG`) to record
aggregation decisions (OPEN / CLOSE / DISCARD / SUPPRESSED).

The `suppresses` config maps suppressor patterns to target patterns.
Defaults are **empty**: every rule must be listed in the session YAML
(deep-merge would otherwise keep omitted default keys forever).
``*`` matches any path span with no capture binding; ``#`` matches one
segment and binds across suppressor/target when both sides use the same
``#`` count (`hud/#/size` suppresses `hud/#/text` of that element only).
There is no position suppressor. ``temporal/flicker`` suppresses every
other channel, so HUD element events are not counted while the picture is
flickering: visibility and blink cannot be measured then.
``temporal/contrast`` suppresses ``hud/*`` during a global brightness crush,
for the same reason. Noise does not suppress HUD text.
While a suppressor is raw-active - and for `suppression_linger_seconds`
after a *sustained* suppressor subsides, giving windowed metrics time to
drain - matching targets cannot open events.

## Persistence

SQLite file `amon.sqlite` in `data_dir`; schema in `db.py` (sessions,
calibrations, events). WAL journal mode is enabled for long-lived writers.
Event timestamps are stored in seconds from session/video start (including
calibration).  The session row holds the wall-clock epoch and
`calibration_seconds` so the report UI and exporters can show
monitoring-relative offsets (after calibration) next to absolute wall
clock. Media files are stored under `media/<session>/`
and referenced by path. Disk usage for completed events/GIFs still grows
with every anomaly over a multi-day run — operators should plan retention
outside the monitor process.

## Background processing

`BackgroundWorker` owns a **bounded** `multiprocessing.Queue`
(`media.queue_maxsize`, default 8) and a worker process. Ongoing refreshes
are paced on **wall clock** (not video time) and dropped when the queue is
full; final events apply back-pressure, then degrade to a DB-only write
(no evidence frames) rather than aborting the session. Each worker job is isolated with try/except so one failure cannot
kill the process. The pipeline aborts if the worker process dies so RAM
cannot grow without bound. Evidence clips are captured at `gif_max_fps`
(not full source rate) and clipped to `media.max_clip_seconds`. A media
failure never loses the event record.

## Export architecture

`exporters.Exporter` is the interface (`format`, `suffix`, `export()`);
implementations register in the `EXPORTERS` dict and become available to
the CLI (`--format`) and the UI automatically. `HtmlArchiveExporter`
builds a static Panel layout and saves it with inlined Bokeh resources and
base64-embedded media - a single self-contained file.

## Configuration tuning tool

`python -m amon tune <config>` serves a second Panel app (port 5007, so it
can run next to the report) that adjusts the environment-dependent
settings against a live annotated preview.  Three modules, each with one
job:

- `amon/ui/settings.py` — the declarative table of tunable settings: label,
  help text, widget range and the `Target`(s) a value is written to.
  Everything else derives from it, so adding a knob to the UI means
  adding one `Setting`.  It also owns the two conversions the UI needs:
  length sliders are a percent of the processed frame width ⇄ the stored
  `*_rel` fractions (areas stay a relative px² knob ⇄ `*_rel_sq`), and the
  slider caption appends the pixel size on the current preview frame, which
  follows `preprocessing.scale`.  Section placement puts a value into
  `segmentation` / `ocr` / `features`
  unless the file already overrides it flatly, which would win during
  `flatten_detector_config`.  `apply_settings()` is used for both the
  preview and saving; `save_settings()` writes the **raw** YAML document
  with the tuned values merged in, never the tree merged with `DEFAULTS`
  (that would freeze today's defaults into the file).
- `amon/ui/preview.py` — `PreviewEngine` runs the pipeline's calibration
  continuously: a rolling window of `WINDOW_SECONDS` of frames is fed to
  freshly constructed detectors, `finish_calibration()` closes it, and the
  resulting annotations go through `media.annotate_calibration()` onto the
  newest frame.  The preview is therefore the same image the report
  stores, for the settings currently dialled in.  `feed()` / `render()`
  are synchronous so tests drive them frame by frame; `start()` only adds
  a thread that pulls from the configured source (reopening it when a file
  ends or a device drops out).  Source and detector failures become
  `PreviewSnapshot.error` instead of killing the thread.
- `amon/ui/tune.py` — the Panel UI: one `Card` per setting group, each slider
  paired with a `TooltipIcon` (sliders cannot carry a description on every
  Panel version) whose text ends with the configuration key, a periodic
  callback pushing JPEG frames into a `pn.pane.JPG`, and a `Save` button
  that opens the template modal to overwrite or rename.  Tool constants
  (port, refresh rate, preview width) are module-level — the tool has no
  configuration section of its own, so the YAML it edits is never extended
  with tool-specific keys.

Sensitivity (`tolerance`) is deliberately not tunable here — it is not
visible in a calibration image.  Live capture devices are selected via a
dropdown (`list_video_source_options` / `video_source_spec` in
`amon/sources` — devices only, never files); changing it calls
`PreviewEngine.set_video_source`, which reopens the capture thread, and
saving writes the `video_source` block when a device was chosen.

## Testing

- `amon/synthetic.py` generates a deterministic video with a known
  anomaly schedule (`SCHEDULE`, `EXPECTED_EVENTS`), covering every
  anomaly type plus an overlapping flicker+noise scenario.
  `python -m amon synth <path> --clean` writes a shorter baseline-only
  clip (no schedule events) for the configuration tuning UI.
- Tests live under three categories (run any subset with
  `python -m pytest tests/<category>`):
  - `tests/e2e/` — full pipeline against the encoded video (events,
    timing, suppression, DB, media). Prefer these for specification /
    Prüfungsvorschrift mapping.
  - `tests/unit/` — focused module tests (detectors, sources,
    aggregation, export, …), including intentional overlap with e2e
    functional coverage.
  - `tests/bugs/` — narrow regression locks for past failure modes.
- Shared fixtures live in `tests/conftest.py`; helpers in
  `tests/helpers.py`.
- Run everything with `python -m pytest`.

## Portable offline distribution

```bash
python3 scripts/bundle_portable.py
```

Build OS must equal target OS. The script automatically:

1. Fetches a relocatable CPython into `dist/cache/` (skipped if already cached).
   This is **not** the host Python: system installs use fixed paths and cannot
   be copied to USB; PBS builds are self-contained (~30–50 MB compressed).
2. Compiles `requirements-runtime.in` → `dist/cache/requirements-runtime.txt`
   when the input is newer than the lockfile.
3. Downloads wheels into `dist/cache/wheels/` only when the lockfile digest
   changes (no double-download on re-runs).
4. Assembles `dist/amon-portable-<platform>/` with `amon` / `amon.bat`
   launchers (`python -m amon`, no venv activate).

If CPython cannot be downloaded (offline build machine, firewall, 403), place
the matching `cpython-*-<triple>-install_only.tar.gz` from
[python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases)
into `dist/cache/` manually; the script prints the exact pattern on failure.

## Technical decisions

- **OpenCV + classical CV** instead of learned models: deterministic,
  fast, fully offline, no training data needed.
- **SQLite** as the local file database: zero-infrastructure, atomic,
  queryable; media stays on the filesystem to keep the DB small.
- **Multiprocessing (not threads)** for I/O: GIF encoding is CPU-bound,
  so a separate process protects the real-time loop from the GIL.
- **Panel** for the UI (project constraint) - declarative, no handwritten
  HTML, Bootstrap theme with explicit offline resource configuration.
- **pip-tools** for reproducible dependency pinning.
- **Portable CPython + wheelhouse** for USB/offline distribution instead of
  a frozen single-file binary (friendlier to OpenCV/Panel and field debug).
