# amon - User Guide

`amon` monitors a video stream of a static scene, automatically calibrates
itself, detects anomalies (noise, flicker, contrast changes, HUD changes,
spatial distortions) and records each occurrence as a single event with
timestamps, intensity measurements and a GIF as visual evidence.  Results
are reviewed in the browser and can be exported as a standalone HTML
archive.  Everything runs fully offline.

German illustrated handbook (Markdown → printable HTML/PDF):
[docs/nutzerhandbuch/](docs/nutzerhandbuch/).

## Installation

### Developer / connected machine

Requires Python 3.9+. Dependencies are managed with pip-tools. Lockfiles are
**not** committed — compile them on your machine:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install pip-tools
pip-compile --strip-extras -o requirements.txt requirements.in
pip-sync requirements.txt
```

(Runtime-only inputs for portable builds live in `requirements-runtime.in`;
`scripts/bundle_portable.py` compiles and caches the lockfile automatically.)

### Offline / USB portable bundle

On a machine with network (same OS/arch as the offline target):

```bash
python scripts/bundle_portable.py          # Windows: python scripts\bundle_portable.py
```

This downloads CPython and runtime wheels into `dist/cache/` on the first
run (later runs reuse the cache) and writes `dist/amon-portable-<platform>/`.

Copy that folder to a USB stick. On the offline PC:

```bat
amon.bat synth test-video.avi
amon.bat monitor test.yaml
```

## Step by step

Commands below assume the virtualenv is active and the current directory is
the project. On the portable bundle, use `amon.bat` instead of
`python -m amon`.

### 1. Synthetic demo, then the report

This is the shortest path that produces a session you can open.

1. Generate the demo clip. It writes `test-video.avi` in the current
   directory, with a known schedule of noise, flicker, contrast, HUD and
   spatial anomalies.

   ```bash
   python -m amon synth test-video.avi
   ```

2. Monitor that file. `test.yaml` already points at `test-video.avi`.
   The first 10 seconds are calibration (the scene should look normal).
   Monitoring then runs until the file ends. With `realtime: false` the
   file is processed as fast as the machine allows, so a short clip
   finishes in seconds rather than playing out in real time.

   ```bash
   python -m amon monitor test.yaml
   ```

   The terminal prints the session name when the run finishes. Events and
   clips are stored under `data/`.

3. Open the report. The browser opens on the port in `test.yaml`
   (`report.port`, 5006). The newest session is selected. Expand a row to
   see the evidence clip, the facts (detector, start, end, duration, peak,
   baseline, threshold) and the intensity plot. How to read that plot is
   in [Reading the intensity plot](#reading-the-intensity-plot).

   ```bash
   python -m amon report test.yaml
   ```

   Leave the report running if you want to export from the Export tab.
   Stop it with `Ctrl-C` in that terminal.

### 2. Monitor a video file of your own

1. Put the recording somewhere readable, for example next to the config.
2. In `test.yaml` (or a copy of it), set `video_source.config.path` to
   that file. Keep `video_source.class` as the file source.
3. Set `calibration.duration_seconds` to a stretch at the start of the
   file where the picture is the normal scene. Detection uses what it
   learns there.
4. Leave `video_source.config.realtime` as `false` to process the file as
   fast as possible. Set it to `true` when you want the file paced like a
   live stream; if the machine falls behind, frames are skipped and a
   warning can be logged.
5. Run monitor, then the report:

   ```bash
   python -m amon monitor test.yaml
   python -m amon report test.yaml
   ```

### 3. Tune settings against a live preview

Use this when the overlays are faint, the background is busy, or the
frame needs a different scale or brightness before you trust a long
session. Sensitivity (`tolerance`) is not on this screen; that stays in
the YAML.

1. For a calm file preview, generate a clip with no scheduled anomalies
   and open the tuning config (port 5007 unless you pass `--port`):

   ```bash
   python -m amon synth test-video-clean.avi --clean
   python -m amon tune tune.yaml
   ```

   `tune.yaml` points at that clean clip. You can pass `test.yaml` or
   `stream.yaml` instead when you want the preview on that source.

2. The left column is the settings, grouped by what they change. The
   right side is the live picture annotated the same way as the
   calibration review: blue boxes with the text or symbol that was read
   and the blink rate, green dots for tracked background points. Moving a
   slider recalibrates; the picture updates after about a second. The
   question mark beside a slider names the YAML key it writes. Length
   sliders are a percent of the processed frame width, and the caption
   shows the pixel size on the current frame.

3. **Save** asks whether to overwrite the file you opened or to write a
   new one (`<name>-tuned.yaml` by default). A new file is the default
   because rewriting drops comments. A selected live capture device is
   written as `video_source`; if you did not choose one, an existing file
   source is left as it is.

4. Monitor with the saved file:

   ```bash
   python -m amon monitor tune.yaml
   ```

   A capture device can only be opened by one process. Stop `tune` before
   `monitor` on the same device, and the other way around.

### 4. Monitor a live capture

1. In `stream.yaml`, set `video_source.config.device` to a portable index
   (`0`, `1`, …) or, on Linux, a path such as `/dev/video0`.
2. Point the camera at the normal scene, then start monitoring. Calibration
   runs first; keep the scene normal until it finishes. The session then
   stays open until you press `Ctrl-C` (sessions may run for days).

   ```bash
   python -m amon monitor stream.yaml
   ```

3. Open the report in another terminal while the session is still running,
   or after you stop it. Ongoing events are marked until they end.

   ```bash
   python -m amon report stream.yaml
   ```

### 5. Export a report

From the report's **Export** tab, choose **Small HTML (no GIFs)**,
**Full HTML (with GIFs)**, or **CSV**. Or, from a terminal, pass the session
name printed at the end of `monitor` (also the folder name under `data/media/`):

```bash
python -m amon export test.yaml --session <session-id> --format html
python -m amon export test.yaml --session <session-id> --format html-small
python -m amon export test.yaml --session <session-id> --format csv
```

Files land in `data/exports/` unless you pass `--output`. The HTML file
is one document: clips and plots are embedded, and it does not need the
report server. Open it in a browser. To hand it to someone as a PDF, use
the browser's print dialog (A4, background graphics on). Each event keeps
its facts, clip and plot together; long metadata continues on the next
page instead of being cut off.

CSV is one row per anomaly, with times in seconds after calibration
(`start_s` / `end_s`) and wall-clock times, for a spreadsheet.

## Configuration

Two ready-made configs ship with the project:

| File | Purpose |
|---|---|
| `test.yaml` | File source — synthetic / recorded `test-video.avi` |
| `tune.yaml` | File source — clean synthetic clip for the configuration tool |
| `stream.yaml` | Live video input (USB adapter, capture card, webcam) |

All behaviour is controlled by the YAML file you pass to the CLI. The most
important keys:

| Key | Meaning |
|---|---|
| `video_source.config.path` | The video file to monitor (file source). |
| `video_source.config.device` | Capture device index or path (stream source). |
| `video_source.config.processing_fps` | Max FPS delivered to the pipeline (stream and file). |
| `video_source.config.frame_buffer_size` | Live-stream software buffer (default 1). When full, oldest frames are dropped so a slow pipeline cannot grow RAM. |
| `video_source.config.warn_on_dropped_frames` | Log a warning when drops are sustained (default `true`). Applies to live capture and to file playback with `realtime: true`. Set `false` to silence it. |
| `video_source.config.reconnect_attempts` | Live-stream reopen tries after failed reads (default 10). Set `0` to disable. |
| `video_source.config.realtime` | `true` paces file playback like a live stream. |
| `preprocessing.scale` | Scale percent of frame size (aspect preserved). |
| `preprocessing.rotate` | Clockwise rotation in degrees. |
| `preprocessing.brightness` | Additive brightness offset `[-255, 255]`. |
| `preprocessing.contrast` | Contrast gain (`1.0` = unchanged). |
| `calibration.duration_seconds` | Length of the automatic calibration phase. |
| `detectors` | Which detector plugins to load and their settings. |
| `aggregation.suppresses` | Exclusion hierarchy (empty by default — list every rule you want). |
| `media.max_clip_seconds` | Evidence clips of long events are cut to this length. |
| `media.queue_maxsize` | Max pending background jobs (GIF/DB). Default 8; protects RAM if the worker stalls. |
| `data_dir` | Where the database, media and exports are stored. |
| `logging.console_level` | Terminal verbosity (`INFO` = anomalies only). |
| `logging.file_level` | Per-run file verbosity (`DEBUG` = full detection trace). |
| `logging.dir` | Folder for per-run log files (`logs/<session_id>.log`). |
| `logging.max_bytes` | Rotate each log file at this size (default 50 MiB). |
| `logging.backup_count` | Rotated backups kept per session (default 5). |
| `logging.console` | Also print logs to the terminal (`true`/`false`). |

Detector thresholds are learned automatically during calibration. Each
detector accepts an optional ``tolerance`` — a float for all of its
anomalies, or a mapping per anomaly type (trailing ID segment such as
``noise`` / ``text``, full ID, or ``default``). Example: ``1.2`` requires
intensity to exceed the calibrated cutoff by 20%:

```yaml
detectors:
  - class: amon.detectors.temporal.TemporalDetector
    config:
      tolerance:
        noise: 1.2
        flicker: 1.0
        contrast: 1.0
```

### Diagnostic logging

Each monitoring run writes a log file named after the session, e.g.
`logs/Oceanic-Robin.log`. Console and file levels are independent:

```yaml
logging:
  console: true
  console_level: INFO    # OPEN / CLOSE / FINALIZE on the terminal
  file_level: DEBUG      # intensity-vs-threshold + suppression in the file
  dir: logs
```

Overrides: `python -m amon monitor test.yaml --log-level DEBUG` sets the
**file** level (use `--console-log-level` for the terminal).

At console `INFO` you only see session start/finish, the processed frame size
and FPS (after preprocessing), a line that calibration is starting and how
many seconds it takes, calibration complete, and each detected anomaly
(`event <id>: start-end (duration, peak)`). File `DEBUG` traces aggregation:
OPEN / CLOSE / DISCARD / SUPPRESSED (and why a crossing did not become a
reported anomaly). Quiet frames are not logged.

### Preprocessing

Frames from any video source pass through an optional preprocessing stage
before calibration/detection:

```yaml
preprocessing:
  scale: 50        # percent of input size (aspect ratio preserved)
  rotate: 90       # degrees clockwise
  brightness: 10   # additive [-255, 255]
  contrast: 1.2    # multiplicative gain
```

Order: rotate → scale → brightness/contrast.  Defaults leave the image
unchanged.  HUD/spatial sizes that used to be absolute pixels
(`merge_kernel`, search margins, glyph gates, match distances, …) are now
fractions of the **processed** frame width (`*_rel`, areas as
`*_rel_sq`), so a 25% scale keeps the same relative merging behaviour
without retuning.

### Live video input

Use `stream.yaml` and set `device` to a portable index (`0`, `1`, …) or,
on Linux, a path such as `/dev/video0`.  Native resolution and frame rate
are detected automatically; optional `processing_fps` throttles capture.
A small software buffer (`frame_buffer_size`, default 1) drops the oldest
frame when the pipeline falls behind so memory cannot grow without bound;
if that happens often, a warning is logged that the machine may be too
slow for the current resolution/FPS (disable with
`warn_on_dropped_frames: false`).  Transient capture failures reopen
the device (`reconnect_attempts`, default 10).  Image transforms (`scale`,
`rotate`, `brightness`, `contrast`) are set under `preprocessing`.  If the
device cannot be opened, available alternatives are listed in the error
message.

### File playback

`realtime: true` paces the file like a live stream.  If monitoring falls
behind wall-clock time, frames are skipped to catch up and the same
overload warning can fire (`warn_on_dropped_frames: false` silences it).
With `realtime: false` (default), the file is processed as fast as
possible and `processing_fps` skips are intentional — they do not warn.

## Tuning the configuration

Good settings depend on the environment — how bright the overlays are,
how much texture the background has.  Instead of editing YAML and running
a session to see the result, open the tuning UI:

```bash
python -m amon synth test-video-clean.avi --clean
python -m amon tune tune.yaml           # or stream.yaml / test.yaml; --port changes 5007
```

`tune.yaml` points at a 30 s anomaly-free clip (`--clean`), so the preview
shows stable HUD text and tracking points instead of the demo schedule.
The left side has the settings, grouped by what they affect; the right
side shows the live video annotated exactly like the calibration review
in the report — blue boxes with the text that was read and the measured
blink rate, green dots for the tracked background points.  The settings
column scrolls on its own; the preview stays fixed.  Moving a slider
recalibrates with the new value, so the effect is visible after about a
second.  Hover the question mark next to a slider to see what the value
does and which configuration key it writes.  Length sliders are a percent
of the processed frame width; the label shows, in parentheses, how many
pixels that percent is on the preview.  Halving the image size halves
those pixel counts, while the stored fraction stays the same.  The minimum
element area is relative to the square of the width; its parenthesis shows
px² on the current frame.

| Group | Affects |
|---|---|
| Video source | Live capture device for the preview; written to `video_source` on save. File sources stay in the YAML. |
| Image preparation | `preprocessing` — size, brightness, contrast, rotation. Applies to everything downstream. |
| HUD element detection | Which bright areas become a HUD element, and how glyphs are grouped into one box. |
| Text recognition | Whether an overlay is read as text or kept as `symbol-N`. |
| Background tracking | How many background points are tracked, and how far they stay away from overlays. |

**Save** at the bottom of the page asks whether to overwrite the file you
opened or to write a new one (`<name>-tuned.yaml` by default).  Only the
tuned values are merged into the document — including a selected live
capture device as `video_source`; if none was chosen, an existing file
source is left alone — but comments are lost when a file is rewritten,
which is why a new file is the default.  Sensitivity (`tolerance`) is not
part of the UI; edit that in the YAML.

A capture device can only be opened by one process at a time, so stop a
running `monitor` session before tuning a live input (and vice versa).

## Running a monitoring session

```bash
python -m amon monitor test.yaml      # file demo
python -m amon monitor stream.yaml    # live capture
```

The session starts with the calibration phase. Before that phase the
console logs how many seconds it takes, so the quiet wait is expected.
The video should show *normal* behaviour during this time, then
monitoring starts automatically and runs until the video ends or you press
`Ctrl-C`; sessions may run for days. Detected events are written to
`<data_dir>/amon.sqlite` and their GIFs to `<data_dir>/media/<session>/`
in the background while monitoring continues in real time.

## Viewing reports

```bash
python -m amon report test.yaml     # or stream.yaml
```

opens the report UI in your browser (port from `report.port`, default
5006).  The UI serves all JavaScript, CSS and fonts from the local Panel
process (`report.offline: true` by default) so it works without internet
access.  Set `report.address` to `0.0.0.0` when opening the UI from another
machine on an isolated network (WebSocket origins are configured
automatically).  You can:

- pick any completed or still-running session,
- browse events chronologically,
- open an event to see its clip, the facts, the intensity plot described
  below, and detector metadata,
- review the calibration: an annotated GIF marks tracked feature points,
  HUD elements, their recognised text and blink frequencies; frame size and
  FPS are shown under the calibration image.

## Reading the intensity plot

Expand an event. Beside the clip, the diagram shows the **measured value**
around that event, in monitoring time (seconds after calibration). Vertical
lines labelled `start` and `end` are the event. The legend uses these names:

| Legend | What you are looking at |
|---|---|
| **intensity** | The measured value, drawn as a solid red line. Noise and flicker use the detector score. Contrast uses the frame's standard deviation. Size uses the overlay's area, blink its toggle rate, text the normalised edit distance. |
| **calibrated baseline** | The value learned while the scene was normal, drawn dotted. |
| **threshold (baseline+tolerance)** | The line the measurement has to cross. It sits on the same scale as the measurement. |
| **suppressed by other anomalies** | A red dashed stretch of the same measurement. The score was already past the detection threshold, and another anomaly blocked this channel from opening or closing. |

The threshold label says baseline+tolerance because that is the usual case:
the measurement rises through a line above the baseline. Contrast, and
sometimes blink or size, are a drop. For those, the line is drawn at
**baseline minus tolerance**, on the side the measurement actually crossed,
so you can see it go through the line and come back. The legend wording
stays the same; the line is placed for that channel.

A dashed stretch is suppression, not a late start. Flicker is the common
cause. While flicker is active, and for a short linger after it ends, it
blocks other channels (HUD text, spatial distortion, and others listed in
`aggregation.suppresses`). Those samples stay on the diagram as
**suppressed by other anomalies**. The start line is the first time this
channel was across the threshold and no longer blocked. The end line is the
last such time. A dashed stretch after the end is the same kind of block.
Samples that have simply returned to the normal side of the threshold are
cooldown; they stay on the solid line and do not extend the event.

The collapsed row's peak is the detection score. On the expanded plot,
contrast, blink and size show the measurement, so the curve can sit well
above or below the detection score printed on the row.

## Exporting reports

On the report's **Export** tab, choose **Small HTML (no GIFs)**,
**Full HTML (with GIFs)**, or **CSV**, then click **Export report**. Or run:

```bash
python -m amon export test.yaml --session <session-id> --format html
python -m amon export test.yaml --session <session-id> --format html-small
python -m amon export test.yaml --session <session-id> --format csv
```

The session id is the name printed when monitoring finishes, and the
folder name under `data/media/`. Full HTML embeds the evidence GIF and the
intensity plot. Small HTML uses one still per event, taken from a frame
where the anomaly marker is active, and contains no GIF. Embedded GIFs and
images are at most 400 px tall. Either file works with no report server.
Open it in a browser and print to PDF (A4, background graphics on) when
someone else needs a document they can read offline. CSV is one row per
anomaly, with times in seconds after calibration (`start_s` / `end_s`) and
wall-clock times. Exports go to `<data_dir>/exports/`. Use `--output` for
another path. The format defaults to `export.format` in the config
(`html`, `html-small`, or `csv`).
