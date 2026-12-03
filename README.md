# 2P_opto_tools
Code related to optogenetics and holography experiments.

Current raster architecture and key working checkpoint:
[Raster agent handover](docs/RASTER_AGENT_HANDOVER.md). This covers both clock
phase stabilization and playback-start margin/whole-tick compensation.

## Raster stimulation (ScanImage 5.7 / MATLAB R2019b)

Raster triggering now offers only **Next volume on ARM** (default) or
**External TTL** with a physical PFI input terminal. PREP loads the record;
ARM waits for the next aligned volume edge. In External TTL mode the physical
rising edge enables the arm counter first, and playback begins at the following
volume edge. PAT performs PREP then ARM with the selected mode. There is no
software Trigger button or counter-3 TTL simulator; ctr3 is no longer reserved
by raster stimulation. Saved simulator designs migrate to direct-volume mode.
Legacy simulator fields remain readable for file/status compatibility but
cannot create a digital output. The software-only MATLAB test backend remains
available; it does not generate hardware TTLs.

Reload the MATLAB controller while idle and restart the Opto Schema GUI after
updating this version. No physical input terminal is selected automatically.

### Electrical sample-clock phase correction

The automatic center-strip calibration and zoom-range confirmation workflow
now resets the counter while idle, enables phase correction, starts the logged
Grab through UDPWithEvents, waits for fresh volume edges, and only then
PREPs/ARMs the strip. Each confirmation Grab independently verifies the same
electrical clock target before playback. The analysis uses the recorded
waveform timing and hardware-derived playback frame interval, excluding startup
frames and the partial record tail. It stops on completion and restores the
previous logging/channel/path/stem/volume settings, including on failure.
Motor return motion is allowed to settle between acquisitions.

Clock phase correction also calibrates playback-start margin. A fixed clock
phase alone left the direct volume edge only 10–40 ns ahead of a sample edge
at the tested zoom, allowing a one-sample start ambiguity. Corrected playback
now always uses the Slot4 ctr2 start-pulse task, even in direct-volume mode.
Calibration measures its pulse-to-clock interval with ctr3 and chooses a delay
near half a sample period. Real external TTL mode uses the same pulse task
with the additional hardware arm condition. Direct-volume mode does not wait
for an external TTL. The measured start margin must stay more than 200 ns
from both neighboring sample edges before PREP is accepted.

Calibration also measures volume-to-start-pulse latency and computes how many
whole sample edges the gate passes. The buffer is advanced by exactly that
many ticks, with low padding, preserving its volume-referenced pattern timing.
The calibration workflow uses the same compensated path. Illumination before
the physical first output sample cannot be recovered; those initial ticks are
effectively clipped for patterns that begin high immediately.

For raster-enabled paths, OptoGUI/bvGUI acquisition startup now enables the
correction automatically. It resets the volume counter while idle, starts Grab
through UDPWithEvents, waits for a fresh hardware volume edge and for
`startGrab` to return, then runs both electrical calibrations before allowing
the acquisition READY reply. Debug feedback announces calibration and reports
the raw/corrected clock phase, residual and programmed clock delay, followed
by the playback-start delay, measured margin range and whole-tick buffer
advance. Failed verification withholds READY. Keep stimulation unarmed during
startup and allow enough acquisition duration and command timeout for the
multi-volume measurements. This step does not PREP/ARM stimulation or perform
optical calibration.

For manually started Grabs, enable correction in MATLAB with
`rasterPhaseCorrectedClock('enable')`. Start Grab, wait for real volume counts,
then use the normal Raster PREP/ARM or PAT controls. If startup calibration has
not already completed, the first PREP measures and corrects clock phase and
playback-start margin before preparing playback.
It requires PREP during Grab; pre-Grab PREP is rejected while this option is
enabled. Subsequent PREPs reuse that Grab's verified phase. Acquisition-state
changes invalidate the calibration. Stop stimulation before calling
`rasterPhaseCorrectedClock('disable')` to restore the original PXI_Trig6 clock.
The enabled setting is session-local and controller shutdown disables it.

The optional clock uses **PXI1Slot3/ctr2**, with the original resonant tick as
its retrigger input and **PXI_Trig7** as its output. **PXI1Slot4/ctr3** measures
phase against PXI_Trig0 and checks edge counts. These resources must remain
available; the standard volume divider and external TTL arm counters remain
on Slot4. No physical loopback or illumination is required.

`calibrateRasterClockPhase()` targets a 750 ns interval from the rising resonant
period reference to the next corrected sample edge. It measures the actual
result and adjusts counter delay in 10 ns increments. It can select rising or
falling source edges to avoid requesting an almost-full-period delay. Before
acceptance it verifies 126 output ticks per resonant period at the tested scan
setting (more generally, the live ticks-per-period value), and requires phase
error within 20 ns. Calibration must finish while Grab remains active.

The 750 ns target defines repeatable electrical alignment, not an independently
measured optical center. Retain a fixed spatial calibration after choosing the
electrical target. Short-term electrical jitter remains; correction removes
the measured between-Grab offset. Failed calibration blocks PREP instead of
silently using an unverified clock. A calibrated source persists across
stimulation STOP but must not be changed while playback is armed.

The fitted spatial frame offset is persisted separately for each ScanImage zoom
in `[raster] zoom_offsets_json` in the active root `config.ini`. Hardware raster
PREP reloads these offsets into MATLAB before building the waveform. The Raster
DAQ Config dialog includes a plot of the saved offset versus zoom.

`scripts/verify_corrected_grab_phase.py` repeats Grabs, prepares all-low DO
records using the corrected clock, verifies completion and independent ctr3
phase after playback, and restores settings. Results are saved under
`diagnostics/clock_phase/`. This electrical test does not acquire an optical
bar image or prove absolute specimen-space alignment.

The separate **Raster Schema** tab supports mouse-specific or common schemas,
multiple patterns with individual durations, left/right pattern navigation,
and vertically stacked masks for all planes. Schema-level timing and MATLAB
scan-config binding are checked before playback. Raster storage uses the same
`<root>/<mouse ID>/<schema name>/schema.yaml` convention as SLM; common schemas
use `common` instead of a mouse ID. bvGUI's separate `opto_raster` feature selects
the scope and pattern; duration comes from the saved pattern.

The original SLM Stimulation Schema tab and its controls retain their original
layout and tab indexes. See [raster setup and protocol](docs/RASTER_STIMULATION.md).

## Experiment workflow

### Prepare in advance

1. A pattern file which contains multiple stimulation patterns. Each pattern is a combination of cells, defined in `x,y,z` coordinates, that will be stimulated for some period of time and some frequency and power. For example, one pattern could be: cell1 `(x20,y34,z100)` and cell2 `(x40,y80,z400)` stimulated for 1 second at 10 Hz at 20% power. Each pattern will become one ScanImage **stimulus group**.
2. A sequence file which contains multiple sequences. Each sequence is a list of patterns and the time relative to trial onset when each should be triggered. Patterns should not overlap in time, and the pattern file generation code guarantees this.

### During experiment

1. bvGUI sends the full condition and trial-order metadata once with `update_experiment_params`, then registers the schema/trial plan with `prep_patterns`. Registration validates the schema but does not generate ScanImage masks, stimulus groups, or analogue waveforms.
2. Before **every** trial, bvGUI sends `start_trial` with the zero-based trial-order index, including non-opto trials.
3. For an opto trial, 2P Opto Tools builds only that trial's sequence groups, generates its phase masks and finite analogue waveform, arms the externally triggered vDAQ waveform, and replies `ready` only after all of this is complete.
4. For a non-opto trial, it releases the prior photostim task and replies `ready` without arming stimulation.
5. bvGUI waits for the `start_trial` reply before it starts BonVision/the physical trial. At trial onset, BonVision's digital edge starts the already armed vDAQ waveform and precisely timed phase-mask and power updates.

This deliberately trades inter-trial preparation latency for bounded memory: ScanImage never stores an experiment-wide analogue waveform. The `trial_index` must be the position in the full randomized trial order, not a condition index.

## Pattern Builder GUI

PyQt editor for one YAML schema file containing both stimulation patterns and sequences.

### Install

```bash
pip install -e .
```

### Run

Without installing:

```bash
python run_pattern_builder_gui.py
```

If you prefer a console entry point:

```bash
opto-schema-gui
```

## ScanImage bridge

There is now a Python CLI for launching configured ScanImage paths and importing schema `patterns` into ScanImage photostimulation stimulus groups.

Configs live under:

- [configs](/home/adamranson/code/2P_opto_tools/configs)

Current machine setup:

- [configs/ar-lab-si2](/home/adamranson/code/2P_opto_tools/configs/ar-lab-si2)

Run:

```bash
python run_scanimage_bridge.py /path/to/schema.yaml --machine ar-lab-si2 --config PS
```

Or, if installed as a console script:

```bash
opto-scanimage-bridge /path/to/schema.yaml --machine ar-lab-si2 --config PS
```

The bridge:

- loads one machine/config from `configs/<machine>/<config>/config.ini`
- launches one MATLAB session per configured path
- adds this repo's MATLAB helper path
- runs each path's `launch.m`
- imports patterns with `opto.scanimage.importSchemaPatterns(...)`

Each path folder contains:

- `launch.m`
- `start_script.m`
- `stop_script.m`

`launch.m` owns ScanImage startup, including the machine data file path. Python does not reconstruct that startup command from the INI.

Current configs for `ar-lab-si2`:

- `P1_imaging`
- `P1_P2_imaging`
- `PS`

### External configuration repository

Machine and ScanImage configurations can be stored outside this code repository,
for example in a separate configuration Git repository. The selected folder must
contain the machine folders directly:

```text
<configuration-folder>/
  ar-lab-si2/
    machine.ini
    PS-SI2026/
      config.ini
      PS-SI2026/
        launch.m
        start_script.m
        stop_script.m
```

On Windows, the GUI stores the selected folder in:

```text
HKCU\Software\2POptoTools
  ConfigRoot = <configuration-folder>
```

On first launch, or if the stored folder no longer exists, the GUI asks the user
to select it. The `Change Config Folder` button in the ScanImage Config panel
opens the same selector later. Until a folder is selected, configuration
discovery is disabled and the machine/configuration controls remain empty. On
Linux, the equivalent per-user setting is stored in
`~/.config/2p_opto_tools/config_root.txt`.

Important:

- `simulation_mode = auto` in each path config will automatically fall back to simulated MATLAB sessions when MATLAB is not available.
- The current implementation imports `patterns` only. Sequence support comes later.
- `frequency_hz` is not yet mapped to ScanImage pulse timing; the initial import path uses continuous dwell stimuli and warns accordingly.
- The `PS` launch folder expects sibling files referenced by its `launch.m`, including `GGtoP1_working.mat` and `SLMtoGG_working.mat`.

## ScanImage control tab

The main PyQt GUI now includes a `ScanImage Control` tab.

It can:

- discover machines and configs from `configs/`
- launch one MATLAB session per configured path
- run `launch.m` for a path
- run `start_script.m` before acquisition
- run `stop_script.m` after stop
- import the currently saved schema `patterns` into the configured photostim path
- start `Focus`
- start `Acquire`
- stop the current ScanImage acquisition
- listen for UDP messages and map them to ScanImage actions
- show a live debug log of GUI actions, UDP packets, and MATLAB responses
- continuously write the same diagnostic history to `C:\\temp\\2p_opto_tools_operations.log` on Windows
- export that diagnostic log from the `Export Diagnostic Log` button in the Debug Log panel
- run one UDP listener per configured path
- launch all paths in a config in the configured launch order with an inter-path delay

The persistent diagnostic log is line-buffered, so it remains useful after a
freeze or forced GUI exit. It contains GUI actions, UDP messages, MATLAB status
messages, connection state, and an immediate Python-side state snapshot when an
action errors. It has no periodic background activity and does not query MATLAB,
so it adds no acquisition-time engine traffic. The log is not cleared by `Clear
Debug Output`.

The GUI also writes a separate low-overhead Windows resource log to
`C:\\temp\\2p_opto_tools_resources.log`. It records total system RAM and GPU
VRAM usage every five seconds using the native Windows memory API and
`nvidia-smi`, without querying MATLAB or ScanImage. The resource log rotates at
10 MB independently of the diagnostic log.

Each launched MATLAB path also starts a MATLAB `diary` in MATLAB's `tempdir`,
named `2p_opto_tools_<path>_matlab_diary.log`. This captures Command Window and
ScanImage output that may be produced while a Python Engine command is still
blocked. If an Engine command times out, any output received before the timeout
is included in the Python diagnostic log error.

UDP trigger messages currently supported:

- `acquire`
- `start_acquisition`
- `grab`
- `gogo`
- `focus`
- `stop`
- `abort`
- `import`

To retrieve the latest detailed diagnostic-log lines remotely, send JSON to any
configured path listener:

```json
{"action":"get_diagnostic_log","request_id":"debug-001","lines":200}
```

The reply contains the latest `lines` from the current diagnostic log. Replies
are split into bounded UDP JSON chunks with `chunk_index` and `chunk_count`; the
receiver should concatenate the `lines` arrays in chunk order. The maximum
request is capped at 2000 lines. Each response includes `requested_lines`,
`total_lines` returned, and `log_path`. The command reads only the current log
file, not rotated archives.

The same protocol can retrieve the other runtime logs:

```json
{"action":"get_resource_log","request_id":"debug-002","lines":200}
{"action":"get_matlab_diary","request_id":"debug-003","lines":200}
```

These commands also return bounded chunks and only expose the GUI's known
resource-log or per-path MATLAB-diary file.

Plain-text start commands can optionally include an experiment ID:

- `acquire 2026-01-01_01_TEST`
- `gogo:2026-01-01_01_TEST`

### Online response export

When Online Analysis is configured for an experiment, every completed trial is
recorded to a temporary JSON stream. On normal acquisition stop, ScanImage path
shutdown, or replacement by a new experiment, the GUI writes:

```text
<NAS experiment root>/online_analysis/online_analysis_responses.json
```

This final JSON contains source/pipeline identity, SLM stimulation coordinates,
integration-field coordinates, condition definitions, and raw irregular samples
for every trial and cell. An interrupted final trial is retained with
`complete: false`. The source mapping includes the original Suite2p ROI ID,
post-pipeline cell ID, source plane, and source channel when the cell came from
processed data.

Use `examples/load_online_response_traces.py` to load a specific pipeline cell
ID and condition into a common time base plus a trial-by-time NumPy array, or
to load all cells into a nested condition/cell structure.

Each path listener also supports the legacy MATLAB-serialized command subset used by the old listeners in `legacy/`:

- `COM/GOGO` with `meta{1} = expID`
- `COM/STOP`
- outbound `COM/READY` replies

Legacy `COM/GOGO` handling now mirrors the old listeners on a per-path basis:

- reads `expID` from `meta{1}`
- derives `animalID` from the `expID`
- creates local and remote acquisition folders
- sets `hScan2D.logFilePath`
- sets `hScan2D.logFileStem`
- optionally saves selected scanfield metadata if `saveSelectedScanfieldToFolder` exists
- saves `_imageMeta.mat` if motor ROI metadata is available
- runs the path's `start_script.m`
- sends back legacy `COM/READY`

Legacy `COM/STOP` waits for any active photostim trial completion check before
running the path's `stop_script.m` and sending `COM/READY`. If the trial cannot
be confirmed complete, acquisition is left running and no `READY` reply is sent.

All UDP parsing, routing, and replies are handled in Python. The MATLAB scripts do not perform UDP I/O.

Each config INI defines:

- `launch_order`
- `launch_delay_s`
- optional `photostim_path`
- per-path listener and reply endpoints
- per-path MATLAB executable
- per-path `hSI` / `hSICtl` variable names
- per-path local/remote data roots
- per-path photostim import options

When MATLAB is not available, the bridge runs in simulated mode. In that mode the GUI still launches paths, runs simulated `launch.m` / `start_script.m` / `stop_script.m`, imports schema patterns, accepts UDP commands, and logs simulated ScanImage responses.

The `ScanImage Control` tab also includes a `Force Simulated Mode` toggle. When enabled, path launches and photostim prep stay entirely in the simulated backend even if MATLAB is installed. This is useful for testing UDP flow, schema resolution, and prep logic without touching a live ScanImage session.

## Diagnostics tab

The main GUI also includes a `Diagnostics` tab for direct live-system test procedures.

### Acquire SLM volume for PSF

`Acquire SLM volume for PSF` is intended for measuring the axial point-spread function of SLM stimulation using a thin fluorescent sample.

Current workflow:

1. Select the ScanImage path and acquisition settings in the popup dialog.
2. The tool creates one output folder per requested SLM `(x,y,z)` coordinate under:
   - `F:\slm_psf\<timestamp>\volume_x=<x>_y=<y>_z=<z>`
3. Before the run starts, the tool backs up the current ScanImage state and then configures:
   - motor-centered uniform z stack
   - requested frame size
   - frames per slice
   - saved-frame averaging
   - display averaging
   - logging path and filename
4. Motion detection is disabled for the diagnostic run by setting:
   - `hSI.hMotionManager.enable = false`
5. For each requested SLM coordinate, the tool:
   - moves the motor Z stage to the requested center Z
   - configures one SLM spiral stimulus at the requested `(x,y,z)`
   - starts photostimulation and waits for it to become active
   - sets the logging directory and filename
   - starts the z-stack grab
   - waits for acquisition to finish
6. After all volumes are complete, the tool restores the prior ScanImage state.

Current default acquisition values:

- `x = [-200:200:200]`
- `y = [-200:200:200]`
- `z = [-200:200:200]`
- spiral size:
  - `30 x 30 um`
- frame size:
  - `128 x 128`
- slices:
  - `5`
- frames per slice:
  - `10`
- saved-frame logging:
  - all frames are retained; Python performs the exact per-slice arithmetic average during processing
- display average:
  - `5`
- z step:
  - `5 um`
- stimulation duration:
  - `7 ms`
- power vector:
  - `[0 0 1]`

After acquisition:

- each volume is processed by averaging all pixels in each saved frame group to produce intensity vs z
- a Gaussian fit is attempted for each volume
- per-volume results are saved to:
  - `slm_psf_result.json`
- the aggregate run summary is saved to:
  - `slm_psf_summary.json`

Abort behavior:

- pressing `Abort` stops the diagnostic run from the Python GUI
- after an aborted run, the GUI asks whether the partially acquired data folder should be deleted

Visualisation tools in the `Diagnostics` tab:

- `3D FWHM Plot`
- `Cross Section`
- `Open Existing Result`

### Flatten Window

The `Flatten Window` tab measures the inclination of a fluorescent sample surface relative to the current imaging plane and reviews completed calibrations.

1. Enter the animal ID and acquisition settings. The default is a centered motor stack from `-50` to `+50 um`, with `5 um` spacing and `10` frames averaged per slice.
2. The tool starts ScanImage focus mode. Adjust the sample position, frame, and zoom until the surface transition is approximately in the centre of the live image, then click `Acquire`.
3. Focus is stopped. The current frame and zoom are retained while ScanImage acquires a uniform, motor-actuated, centred Z stack. Current ScanImage logging records all frames at each depth; the tool then computes the exact arithmetic mean per depth during processing.
4. The run is saved under:
   - `F:\flatness calibration\<animalID>\<timestamp>`
5. The saved images are divided into a configurable grid (default `10 x 10`). A four-parameter sigmoid is fitted to each tile's mean intensity versus Z. Tile midpoint depths are fitted with:
   - `z = a*x + b*y + c`
6. The GUI reports the measured tilt and its opposite correction in degrees:
   - slope `a = dz/dx` gives rotation about the physical Y axis: `atan(a)`
   - slope `b = dz/dy` gives rotation about the physical X axis: `atan(b)`

The reported correction has the opposite sign to the fitted tilt. Confirm the physical stage/controller axis and sign convention with a small test adjustment before relying on the sign. The complete acquisition settings, FOV coordinates, slice-average tile profiles, sigmoid fits, plane coefficients, and correction angles are saved in `flatness_calibration_summary.json` in the run folder. The averaged Z stack is saved as `flatness_slice_averages.tif`.

The tab can display:

- three embedded square views: measured versus fitted cross-sections across Y and X, plus the measured surface with transparent fitted plane;
- a frame-shaped, colorbar-labelled grid of fitted transition Z values with red per-tile labels;
- an embedded selected-tile panel: click a grid tile to display its transition frame and full brightness-versus-Z profile with fitted sigmoid midpoint.

Enter an animal ID in `Load Calibration` to select from that animal's completed runs. Re-run the procedure after adjustment to verify that both corrections are near zero.

### File format

The app writes one YAML file:

- `schema.yaml`

It contains both `patterns` and `sequences`.

Each sequence step stores the pattern name, `start_s`, and computed `end_s` so downstream code can recover transition times without recomputing them.

### Importable stimulation configuration files

Use `Import configuration` in the `Project` area of the `Stimulation Schema` tab to import a human-readable YAML file containing one or more batches of patterns and sequences. Each batch names the processed source experiment and user, then lists the patterns and sequences to add.

The import is all-or-nothing. If any source cell ID cannot be resolved, any required parameter is missing, any imported name already exists, or the resulting schema is invalid, the GUI shows a warning and cancels the whole import.

Imported cells are specified as processed cell IDs from the source experiment, not as SLM coordinates. The importer resolves each processed cell ID to an imaging pixel and then converts that pixel to photostimulation coordinates using ScanImage selected-scanfield metadata. The source experiment must therefore have a `*_selectedScanfield.roi` metadata file available in the resolved experiment folder. TIFF header metadata is not used as a fallback.

On Ubuntu, processed cell imports look under `/home/<user_id>/data/Repository/<animalID>/<expID>/recordings`. On Windows, processed cell imports look under `F:\Local_Repository_Processed\<animalID>\<expID>\recordings` and `F:\Local_Repository_Processed\<animalID>\<expID>`.

The import YAML should contain:

- `source`: default source experiment for all import blocks, or a per-block `source`.
- `source.user_id` / `source.userID`: source user ID.
- `source.exp_id` / `source.expID`: source experiment ID.
- `source.channel`: optional processed channel, default `0`.
- `patterns`: list of patterns to create.
- `patterns[].power_percent`: percent laser power per cell. The ScanImage laser-3 beam power is this value multiplied by the number of cells in the pattern.
- `patterns[].cells`: list of processed cell IDs and per-cell power scaling factors.
- `sequences`: list of sequences to create.
- `sequences[].steps`: ordered list of pattern names and sequence-relative start times.

Pattern and sequence names must be unique across the current schema and the whole import file. Sequence step start times must use the same 50 ms time grid as the editor.

Example with two different stimulation patterns and two sequences:

```yaml
imports:
  - source:
      user_id: adamranson
      exp_id: 2026-04-10_09_TEST
      channel: 0
    patterns:
      - name: P_cells_000_001_slow
        duration_s: 1.0
        frequency_hz: 10.0
        duty_cycle: 0.2
        power_percent: 30.0  # percent per cell; two cells sends 60% total laser-3 power to ScanImage
        spiral_width: 15.0
        spiral_height: 15.0
        notes: Slow 10 Hz pattern targeting two processed cells.
        cells:
          - cell_id: 0
            power_scale: 1.0
          - cell_id: 1
            power_scale: 0.75
            label: cell_1_low_power
      - name: P_cell_001_fast
        duration_s: 0.5
        frequency_hz: 20.0
        duty_cycle: 0.5
        power_percent: 25.0  # percent per cell; one cell sends 25% total laser-3 power to ScanImage
        spiral_width: 10.0
        spiral_height: 10.0
        notes: Faster 20 Hz pattern targeting one processed cell.
        cells:
          - cell_id: 1
            power_scale: 1.0
    sequences:
      - name: S_combined_then_fast
        notes: Stimulate both cells first, then the fast single-cell pattern.
        steps:
          - pattern: P_cells_000_001_slow
            start_s: 0.0
          - pattern: P_cell_001_fast
            start_s: 1.0
      - name: S_fast_only
        notes: Run only the fast single-cell pattern.
        steps:
          - pattern: P_cell_001_fast
            start_s: 0.0
```

For multiple source experiments, add more entries under `imports:`.

The importer also accepts `userID`, `expID`, and `cellID` aliases for `user_id`, `exp_id`, and `cell_id`.

### Creating a bvGUI config from a schema

After saving an opto schema, use the MATLAB helper in the bvGUI repo to create a bvGUI stimulation config where every schema sequence runs once:

```matlab
schemaPath = '\\ar-lab-nas1\DataServer\opto_schemas\TEST\DEFAULT\schema.yaml';
outputPath = 'C:\Code\repos\bvGUI\configs\ar-lab-tl2\stimsets\photo_stim_default.mat';
build_bvgui_config_from_opto_schema(schemaPath, outputPath);
```

The helper infers `schema_name` from the parent folder of `schema.yaml` unless a third argument is provided:

```matlab
build_bvgui_config_from_opto_schema(schemaPath, outputPath, 'DEFAULT');
```

The generated `.mat` contains one `opto_2p` stimulus per schema sequence. The `seq_num` values are zero-based, matching the opto_2p UDP protocol used by bvGUI and 2P_OPTO_TOOLS.

### Save location

The app reads `config.ini` in the repo root and uses `paths.save_root` as the base output directory.

Default save path:

- `<save_root>/<animal_id>/<project_name>/schema.yaml`
