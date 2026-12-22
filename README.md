# tremorlab

Multi-IMU tremor and movement-disorder acquisition and analysis for macOS (Apple Silicon),
Python 3.11+, PySide6 + pyqtgraph. Six WitMotion WT9011DCL-RF wireless 9-axis IMUs stream
through one WitMotion USB RF receiver (CH340 USB-UART, 2.4 GHz RF, not BLE). The app streams
them live, records protocol-driven sessions to Parquet, and computes tremor, bradykinesia,
gait and inter-limb coherence metrics with an HTML report and a tidy CSV.

Everything is local. No cloud, no telemetry.

```
tremorlab/
  device/     port discovery, frame parser, pluggable demux, command writer, raw capture tool
  stream/     per-sensor ring buffers, rate estimator, gap/drop detector
  record/     session model, YAML task protocols, protocol runner, Parquet + JSON writers
  analysis/   preprocessing, spectral, tremor, bradykinesia, gait, coherence, report
  ui/         main window, live tiles, PSD panel, session wizard, config, review view
  sim/        fake receiver (scenarios) served on a pty the real app opens as a port
  protocols/  built-in YAML protocols (copy, edit, point --protocol-dir at your folder)
  cli.py      capture | analyze-capture | record | analyze | redemux | recover | simulate | gui | ports
```

The device, stream, record and analysis layers import without Qt and can be used from
notebooks.

## Install (macOS)

```bash
cd tremorlab
uv sync --extra dev            # or: python3.11 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
uv run tremorlab --version
```

PyCharm: open the folder, set the interpreter to `.venv`, and use the run configurations in
`.run/` (GUI on simulator, GUI on hardware, raw capture, smoke, pytest).

CH340 driver: macOS 10.14+ ships one. Do not install third-party CH340 kexts. The receiver
shows up as `/dev/cu.wchusbserial*` or `/dev/cu.usbserial-*` (VID 0x1A86, PID 0x7523).

nRF52 receiver: some units are a Nordic nRF52 with native USB instead. It shows up as
`/dev/cu.usbmodem*` (VID 0x1915, PID 0x521A) and needs no driver. Both are detected automatically.
Its 29-byte records are decoded by the `nrf52` demux, chosen automatically. The layout was inferred
from captures. The byte before each record is the sensor ID. **Sensors that share an ID are merged into
one node**, so check that every sensor has its own line under Channels before recording.
Register reads, writes and the restart command (`FF AA ...`) appear to be answered by the receiver
itself, not by a sensor.
If data stops for 2 s, or the receiver drops off USB, the port is reopened (15 s limit); the GUI status
bar counts these reconnects.

```bash
tremorlab ports                # lists candidates, known receivers first
```

## Quick start without hardware

```bash
make smoke                                     # 20 s simulated session, asserts 6 ids >= 95 Hz, 5 Hz peak, amplitude
tremorlab gui --simulate pd_rest_tremor        # live view on the built-in simulator
tremorlab simulate --scenario et_postural      # serve a pty, then: tremorlab gui --port /dev/ttys0xx
tremorlab analyze sessions/<id>/<timestamp>    # report.html + metrics.csv
```

Scenarios: `quiet`, `pd_rest_tremor` (5 Hz, R wrist), `et_postural` (7 Hz bilateral),
`orthostatic` (15 Hz both ankles, coherent), `finger_tapping` (3 Hz with decrement on the right), `gait` (0.9 Hz stride, turns every 20 s),
`dropped_frames`, `bad_checksums`, `intraop_et`, `intraop_pd` (right-arm tremor follows the logged
amplitude).

## First milestone: raw capture and frame-structure analysis

How the RF receiver tags frames with the originating sensor is **unverified**. Do this before
trusting any multi-sensor data:

```bash
tremorlab capture --raw --seconds 10            # -> captures/capture.bin, .hex, .analysis.json
tremorlab analyze-capture captures/capture.bin  # re-run the analysis on an existing capture
```

The analysis reports: byte counts, frame counts, checksum failures, the histogram of unparsed
bytes between consecutive frames, the distribution of the byte immediately preceding each
`0x55` header, per-prefix accel-frame rates, and a suggested demux strategy. Rules:

* mostly one byte between frames with 2..32 distinct values -> `prefix_id` (device-ID byte)
* many frames with non-standard type bytes -> `type_offset` (per-node type blocks)
* back-to-back standard frames, no ID -> ambiguous: single node, or untagged round-robin.
  Repeat with one node powered, then two, and compare rates.

Then fix the demux:

1. `tremorlab/device/demux.py`: set `DEFAULT_DEMUX`, or adjust `PrefixIdDemux(valid_ids=...)`,
   `TypeOffsetDemux(stride=..., n_nodes=...)`. The parser's `known_types` must include any
   extended type bytes for a type-offset scheme.
2. Confirm ID-to-node mapping by moving one sensor at a time and watching the live tiles.
3. `tremorlab/device/config.py`: `DEFAULT_ADDRESSING` decides how a configuration command is
   routed to one node (`broadcast` vs `prefix`). Also unverified.
4. If the receiver uses the 20-byte `0x61` combined frame, nothing changes: the parser accepts
   it and the demux assembles it.

If the capture is ambiguous, stop and look at the `.hex` log by hand before building further.

## Bandwidth warning (verify on hardware)

At 115200 baud a UART carries about 11.5 kB/s. Six nodes at 100 Hz with three standard
11-byte frames per sample (plus one ID byte) is 6 x 100 x 34 = 20.4 kB/s; with the 20-byte
combined frame it is 12.6 kB/s. Both exceed 115200 baud. Either the receiver runs at a higher
baud (`--baud 230400`, `460800`, `921600`), or it aggregates differently, or the vendor's
"100 Hz x 6 nodes" figure is not sustainable over this link. The capture analysis prints the
measured per-prefix rate; if it is well under 100 Hz with 6 nodes on, try a higher baud first.

## Protocol facts the code relies on

From the WT901 family protocol (confirm against the WT9011DCL-RF datasheet):

* Output frame: `0x55, type, 8 data bytes (4 x int16 LE), checksum`; checksum is the low byte
  of the sum of the first 10 bytes. Types `0x51` accel, `0x52` gyro, `0x53` angle, `0x54` mag,
  `0x59` quaternion; some firmware emits a 20-byte `0x61` combined frame without checksum.
* Scaling: accel raw/32768 x 16 g, gyro raw/32768 x 2000 deg/s, angle raw/32768 x 180 deg.
* Commands `FF AA reg valL valH`; unlock `FF AA 69 88 B5`, save `FF AA 00 00 00`, rate register
  `0x03` (`0x09` = 100 Hz, `0x0B` = 200 Hz), content mask `0x02`, calibration `0x01`.

`tremorlab/device/protocol.py` holds all of this in one place.

## Running a session

The window has three columns: the protocol and its conditions on the left; the task header,
epoch strip, channel traces and condition comparison table in the middle; the power spectrum,
stat tiles, peak frequency by condition and epoch QC on the right.

1. `tremorlab gui` (or `--port /dev/cu.wchusbserialXXXX`). Pick port and baud in the second
   row, then Start stream. The chips at the top right show how many links are at rate.
2. Sensor map: assign each detected ID to a site. Default template: L wrist, R wrist,
   L ankle, R ankle, sternum, head; tapping template uses L/R index finger. Saved per patient
   under `sessions/<patient>/sensor_map.json`.
3. Configure (optional): rate, content mask, accel zeroing, magnetometer calibration. Every
   write is unlock, write, save, then verified by the observed rate.
4. **Channels** opens a panel to choose what the traces show (sensors, signals, axes, time
   span, one scale for all; double-click a sensor to show only that one). This changes the
   display only; `ui_settings.json` in the sessions folder remembers it. **Pause view**
   freezes the plots while streaming and recording go on. Each row shows the live peak of
   the last seconds when one stands out.
5. **Free run** (mode switch at the top), then **Record free run**: records without timed
   tasks until you stop it. Tick the sensors to save; all signals of those sensors are
   stored, and `raw.bin` always keeps every sensor. Headless:
   `tremorlab record --patient P001 --protocol free_run`, stop with Ctrl-C.
6. **Task protocol**: choose a protocol under PROTOCOL. "+ Add condition" appends a task for
   this session only. **Start protocol** asks for the patient pseudonym (no PHI), medication
   ON/OFF/NA, DBS on/off/NA plus free-text settings and notes. The header shows the task,
   instruction and timer.
   * Skip (`N`) ends the task now and keeps its data.
   * Repeat rejects the current run and restarts the task.
   * Reject epoch rejects the current run and moves on.
   * `M` or `Space` drops a marker.
7. Each finished run of a task is an epoch (E1, E2, ...). Click one in the strip to see its
   spectrum and numbers for the selected channel, then Accept, Reject or Trim it and add a
   note. Decisions are stored as `epoch_qc` events; rejected epochs and trimmed margins are
   left out of the analysis. The raw data is never changed.
8. The comparison table lists, per epoch, peak frequency (only when the tremor criteria in
   `analysis/constants.py` are met), shift against the first rest epoch, accel and gyro
   band RMS, tilt range and the gyro axis with the most band power (sensor frame X/Y/Z, not
   an anatomical axis). Export CSV saves it; Write report runs the full analysis after the
   recording has stopped.
9. Review: drag the shaded range to get tremor numbers for that part. Open any session,
   browse task x sensor traces and PSD, run analysis, write the
   report (`report.html` + `metrics.csv`, PDF via the browser's print dialog or `--pdf` with
   `weasyprint` installed).

Output per session, append-only: `sessions/<id>/<YYYYmmdd_HHMMSS>/raw.parquet` (long format:
sensor_id, site, host_ts_ns, t_s, task, ax..yaw), `meta.json`, `events.json`.

Each session also keeps `raw.bin` + `raw.idx`: the bytes exactly as they came off the port,
with a host timestamp per read chunk. Two uses:

* Wrong demux: `tremorlab redemux sessions/<id>/<timestamp> --demux type_offset` rebuilds the
  samples with another strategy into a sibling folder; the original is untouched.
* Crash: while recording, data goes to `parts/part-NNNNN.parquet` (one complete file per
  ~10 s) and is merged into `raw.parquet` on stop. An interrupted session still opens in
  review and analysis; `tremorlab recover sessions/<id>/<timestamp>` writes the merged file.

Headless: `tremorlab record --patient P001 --protocol tremor_battery`.

Protocols are YAML (`tremorlab/protocols/*.yaml`); copy one to your own folder and pass
`--protocol-dir`. Each task carries `analysis: tremor_rest | tremor_postural | tremor_kinetic |
tremor_orthostatic | brady_tapping | gait`, which selects the metric set.

## Intraoperative DBS testing (ET and PD)

Mode **Intraop DBS** at the top. Trials are started by the operator, one stimulation setting per
trial. Research use: thresholds are not clinically validated, and the app recommends no contact
or position. **It does not control or read the stimulator.** Every setting is typed in by hand.

Before a case: give each sensor its own ID (sensors that share an ID are merged into one), and
clear the 2.4 GHz link and the sensors with biomedical engineering. Neither has been tested in an
operating room. Use a pseudonym, never a name or record number.

1. Start stream, then **Start intraop session**: battery (`intraop_et` or `intraop_pd`), tested
   arm, target, and the site of each sensor. Suggested sites are the back of the hand and the
   index finger of both arms; the other arm serves as control.
2. Record the core task (arms outstretched for ET, rest while counting for PD) before insertion,
   then again after MER or with the lead in and stimulation off.
3. At each step enter what was set on the stimulator, then run the core task again. Track,
   depth or contact changes log stimulation as off.

| Key | Action |
|---|---|
| Space | start or stop the selected task |
| Up / Down | amplitude one step up or down (0.5 mA by default) |
| B | core task with stimulation off |
| W | stimulation switched off, start the washout timer |
| E | side effect at the current settings |
| X | reject the last trial, or restore it |

Tremor is 3-12 Hz gyro RMS at the hand sensor (index finger or wrist if there is none).

* **Stimulation effect**: against the latest stim-off trial of the same task, track and depth,
  after insertion and after full washout (120 s by default).
* **Insertion effect**: first stim-off trial after insertion against the last one before it.
* No percentage is given without a usable reference, without tremor in the reference, or with
  more than 20% of the data missing. The status column says why.
* The report lists, per contact configuration, the lowest tested amplitude with 50% and 75%
  reduction, the side-effect threshold and the difference. Transient paresthesia is not counted
  as limiting.

`trials.csv` has one row per trial and sensor. Settings are saved at every change, so they survive
a crash. Batteries are YAML files with an `intraop:` block; copy one to change tasks, durations,
step or washout. Try it without hardware: `tremorlab gui --simulate intraop_pd` (right arm).

## Analysis

* Resample to a uniform 100 Hz grid from host timestamps (bursts of frames that arrived in one
  serial chunk are spread back at the nominal period; gaps > 3 periods are flagged).
* Accel: 4th-order Butterworth high-pass 0.5 Hz, zero-phase, then 1 to 20 Hz band-pass. Gyro:
  detrend, 1 to 20 Hz band-pass. Principal axis by SVD.
* Tremor per task and sensor: Welch (2 s Hann, 50% overlap), dominant peak in 3 to 12 Hz with
  parabolic refinement, half width, peak +/-1 Hz power ratio, band-limited gyro and accel RMS
  (and logs), tremor stability index (SD of Hilbert instantaneous frequency), spectral entropy,
  dyskinesia indicator (1 to 3 Hz power and entropy over rolling 5 s windows), re-emergent
  latency (rest-derived threshold, causal filtering), inter-limb coherence and phase at the
  peak for homologous pairs, orthostatic flag (coherent 13 to 18 Hz in both ankles).
* The sample rate is measured from timestamps, live and offline; sensors need not run at 100 Hz.
  Gaps are left out of spectra and RMS instead of being interpolated (`valid_data_pct`).
* Tremor counts as present when band RMS and peak SNR both pass their thresholds and the spectrum
  has a real local peak. `tremor_amplitude_pp_deg` is peak-to-peak rotation, RMS velocity / (2 pi f).
* Over time: 3 s windows every 1 s give percent of time with tremor, 90th percentile RMS and
  frequency variability. Coherence is listed with its 95% significance level.
* Bradykinesia from gyro: cycles on the principal axis, tap frequency, integrated angular
  excursion per cycle, decrement slope and first/last-third ratio, interval CV, halts, peak
  velocity.
* Gait: swing peaks from ankle gyro, cadence, stride-time CV, L/R step-time asymmetry, turns
  from trunk yaw rate, arm-swing asymmetry.

Thresholds live in `tremorlab/analysis/constants.py` as named placeholders. They cite nothing
on purpose; set them from your own reference data.

## iPad app

[`ipad/`](ipad/README.md) holds a native iPad app for the Bluetooth version of the sensors
(WT9011DCL-BT50). Its sessions are read with `tremorlab import-ipad <zip or folder> --analyze`.

## Tests

```bash
make test     # pytest: parser/resync/checksum, demux schemes, scaling, resampler, Welch peak
              # and amplitude on synthetic sinusoids, tapping detector, gait, coherence,
              # writer/reader round trip, pty end-to-end with the planted 5 Hz tremor
make lint     # ruff
make smoke    # simulator + headless recorder 20 s, six IDs >= 95 Hz, 5 Hz within 0.25 Hz,
              # amplitude within 10%
```

## Standalone macOS app (.dmg)

`packaging/build_dmg.sh` builds `dist/TremorLab-<version>-arm64.dmg`: a windowed TremorLab.app
with Python, Qt and all libraries bundled, so the target Mac needs nothing installed. It makes
its own `.venv-build` (PyInstaller + PySide6-Essentials only). Requirements on the target Mac:
Apple Silicon, macOS 14 or later. The app is ad-hoc signed, not notarized, so the first open
needs right-click → Open (or System Settings → Privacy & Security → Open Anyway). The app keeps
sessions in `~/Documents/TremorLab/sessions`.
