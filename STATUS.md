# Build status by milestone

Rebuilt 2026-12-14 from the October spec (README) because the earlier copy was no longer on
disk. Built and tested on Linux x86-64 / Python 3.13 in a container (no macOS, no hardware).
Everything hardware-related is "implemented per spec, unverified on the device".

## 1. Repository, README, packaging

Works: `pyproject.toml` (hatchling, `tremorlab` console script, `uv sync --extra dev` or
`pip install -e ".[dev]"`), Makefile (`test`, `lint`, `smoke`, `gui-sim`, `capture`), PyCharm
run configurations in `.run/` (GUI simulator, GUI hardware, raw capture, ports, smoke, pytest).
Not done: no `uv.lock` committed (generate on the Mac with `uv lock`).

## 2. Raw capture + frame-structure analysis

Works: `tremorlab capture --raw --seconds 10` writes `.bin`, timestamped `.hex` and
`.analysis.json` and prints the analysis; `tremorlab analyze-capture` and
`tools/analyze_capture.py --dump N` re-analyse. Tests cover prefix-ID, type-offset and
untagged (reported "ambiguous") layouts.
Assumed: WT901-family framing, 115200 baud default. `DEFAULT_DEMUX = "prefix_id"` in
`device/demux.py` and `DEFAULT_ADDRESSING = "broadcast"` in `device/config.py` are GUESSES.
Bandwidth: 6 nodes x 100 Hz x 34 bytes = 20.4 kB/s exceeds 115200 baud (~11.5 kB/s). The
capture analysis prints per-prefix rates and warns near the ceiling.

## 3. Live streaming of six simulated sensors at 100 Hz

Works: `tremorlab gui --simulate pd_rest_tremor`, or `tremorlab simulate` + `tremorlab gui
--port <pty>`. Six tiles (accel + gyro, 10 s, Euler angles, rate/gaps with red warning below
90 Hz), rolling Welch PSD with 3-12 Hz peaks, stream/record/marker/next-task controls,
M / Space marker, N next task. The reader thread only timestamps and queues bytes; parsing,
demux, buffers and the writer run on a 50 ms timer, plots on 100 ms, PSD on 1 s.
Measured offscreen in the container: six links at 99.6-100 Hz, 0 gaps while rendering;
one full redraw ~60 ms in the software rasteriser. Not measured on an M-series Mac.

## 4. Record a protocol and review it

Works: session wizard (pseudonym check, med ON/OFF/NA, DBS on/off/NA + settings, protocol,
skip-optional, notes), sensor map dialog with templates and per-patient persistence,
configuration dialog (rate, content mask, accel zero, mag calibration; rate verified by the
observed rate after 3 s), protocol panel with countdown. Append-only
`sessions/<patient>/<timestamp>/` with `raw.parquet`, `meta.json`, `events.json`. Review
window: session list, task x sensor traces with markers, PSD, analysis table, report.
Headless `tremorlab record` covers the same path without Qt.

## 5. Analysis and report

`make smoke` (20 s real-time simulator): six IDs at 100.0 Hz; planted 5 Hz recovered at
5.000 Hz; gyro band RMS 41.9 vs 42.4 deg/s (1.3%); accel 0.0700 vs 0.0707 g (0.9%).
Report: protocol timeline with markers, per-task PSD and coherence (inline SVG), metric
tables, data-quality table; `metrics.csv` tidy. PDF via browser print or `--pdf` with
weasyprint.
Limits: thresholds in `analysis/constants.py` are placeholders; bradykinesia, gait,
orthostatic and re-emergent metrics are validated on synthetic signals only; quaternion and
magnetometer frames are parsed but not analysed; no HDF5 export.

## 6. Tests and lint

40 tests pass on Python 3.13 and 3.14 (`pytest`, incl. pty end-to-end and offscreen GUI),
`ruff check` and `ruff format --check` clean. GitHub Actions runs lint, tests and the smoke
test on Linux and macOS, Python 3.11 and 3.14.

## 7. Changes after the rebuild (2026-12-14)

* Crash-safe recording: data is written as complete part files and merged on stop. The
  earlier single-file writer left an unreadable Parquet file if the app died mid-session.
* Raw byte log per session (`raw.bin`, `raw.idx`) and `tremorlab redemux`, so a session
  recorded with the wrong demux guess can be rebuilt instead of lost.
* Tapping metrics only for the limb under test (`side:` in the protocol YAML).
* GUI: baud selector in the toolbar; configuration writes run off the GUI thread (accel
  zeroing used to freeze the window for about 3.5 s).
* LICENSE (MIT), CI workflow.

## 8. GUI redesign (2026-12-14)

Main window rebuilt after the "MD Neurophys Recorder" mockup (six-IMU variant): dark theme,
conditions list with Done/Running/Queued, task header with timer and Repeat / Skip / Reject
epoch, epoch strip, per-channel ACC and GYRO traces, condition comparison table with CSV
export, power spectrum (ACC or gyro), stat tiles, peak frequency by condition, epoch QC
(Accept / Reject / Trim / note). QC decisions are `epoch_qc` events honoured by the analysis.
Differences from the mockup: no pause (the button starts and stops the protocol); "Dominant
axis" is the sensor-frame gyro axis, not pronation-supination or flexion-extension, which
would need a sensor-to-segment calibration; "Shift vs rest" replaces "Shift with load".
Simulator fix: noise no longer restarts with every chunk (it showed as periodic spikes).
Checked offscreen on the simulator only; not yet seen on a Mac display.

## 9. Merge with the nRF52 / free run work (2026-12-15)

The redesign was merged into the branch that added nRF52 receiver support, reconnect, free
run recording, the channel panel, measured sample rate and the review range selection.
All of those are kept: the channel panel is a dock opened with **Channels**, free run is a
mode with its own record button, the traces follow the panel's sensors, signals, axes, time
span and scale, and live peaks are shown on each trace row (the separate live peak table is
gone). Epoch summaries use the measured sample rate. 66 tests pass on Python 3.13 and 3.14.

## 10. Intraoperative DBS testing (2026-12-22, version 0.2.0)

New mode with ET and PD batteries, operator-paced trials, a stimulation and side-effect log,
separate insertion and stimulation effects, reduction thresholds per contact configuration, an
intraoperative report and `trials.csv`. See the README section.
Checked on the simulator only: planted reductions are recovered within 5 percentage points for
both batteries. Not checked: real sensors, the operating room, 2.4 GHz coexistence.
Task durations, the 120 s washout and the movement flag are engineering defaults.

## 11. iPad app (2026-12-22, ipad-0.1.0)

- Native app in `ipad/`: Bluetooth sensors (WT9011DCL-BT50), timed protocols, free run,
  intraoperative DBS mode, reports, simulator. `tremorlab import-ipad` reads its sessions.
- The Swift analysis is tested against reference values from the Python version
  (relative tolerance 1e-6).
- Not verified: real BT50 sensors, a real iPad, the number of sensors an iPad streams at 100 Hz,
  recording with the screen locked.
