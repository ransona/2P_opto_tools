# Raster agent handover — key working checkpoint, 2026-12-02

This document describes the current `include-raster` implementation in
`C:\Code\2P_opto_tools-raster`. Edit only this repository unless the user
authorizes another location. The earlier `C:\Code\raster_stim` checkout is
provenance, not the current runtime source. Do not copy its controller over this
one: the integration has custom masks, requested-duration clipping, schema
binding, electrical phase correction and playback-start compensation.

## Operational entry points

### Manual Grab after Abort

Electrical startup margin adjustment must check every measured pulse before
accepting a batch. A centered median with an unsafe outlier used to end the
adjustment loop and then immediately fail READY. The loop now retries up to
six batches within the same Grab, retaining a centered delay on an isolated
outlier batch. A phase cluster split across zero/one clock period is steered
using circular phase: its ordinary median can incorrectly look centered.
Incomplete probe batches also retry, but can never verify READY. The strict
200 ns limits remain; persistent failures still withhold
READY. `START_MARGIN` diagnostics report each batch's delay/median/range, and
startup feedback includes the number of attempts. Offline tests
`test_raster_start_margin` and `test_raster_start_margin_workflow` exercise
recovery, persistent rejection, and task cleanup without touching hardware.
`scripts/test_raster_grab_startup.py` explicitly tests repeated electrical
startup on an idle rig with laser powers zero, logging disabled, and settings
restored in cleanup. It records handshake timings and rejected margin batches
under `V:\temp\raster_scan_calib\startup_retry_*`.

PREP now enables/verifies the corrected resonant clock and start gate during
Grab even when acquisition was started directly in ScanImage. Previously only
Python's `queue_grab` enabled this handshake; manual Grab could silently use
the raw clock, whose phase changes on restart. The acquisition-state listener
invalidates verification on Abort/next Grab. PAT therefore synchronizes once
for each new Grab and reuses the verified clock within that acquisition.
It does not rebind the schema or change saved optical calibration offsets.
Synchronization failures prevent preparation/arming and precede pattern power
application. The explicit rig regression script is
`scripts/test_raster_abort_restart.py` (0% laser 1 / 6% laser 2; idle rig only).

### Copying internal ScanImage phase tables between configurations

In **Raster DAQ config → Phase offsets**, use **Load scan phase from another
config…**. Select a GUI-saved source table, preview it against the current
table, then apply. Imports require the same rig, scanner name/class and clock.
The guarded MATLAB restore checks that the target CFG and current phase table
still match the preview, requires idle acquisition, and backs up the old table.
The import saves a separate target-specific GUI record with source provenance;
the source record and raster pattern timing offsets are unchanged. If saving
the target GUI record fails, the original ScanImage table is restored.

Browse accepts saved phase-record JSON files or a source `.cfg` with an
associated GUI phase record. A ScanImage `.cfg` alone does not contain its full
voltage/phase table: save the source phase table to the GUI configuration first.

- Python GUI: Raster Schema tab in `src/opto_schema_gui/raster_widget.py`.
- Python-to-MATLAB command dispatch: `raster.py`, `scanimage_control.py`, and
  `matlab/raster/optoRasterCommand.m`.
- MATLAB controller: global `photoStimVolumeController`, class
  `matlab/raster/PhotoStimVolumeController.m`.
- Waveform: `buildPhotoStimResonantTTL.m`, using captured live ScanImage timing.
- Electrical correction: `rasterPhaseCorrectedClock.m`,
  `calibrateRasterClockPhase.m`, and `rasterClockPhaseProbe.m`.
- Runtime dependencies: MATLAB R2019b, ScanImage 5.7, NI-DAQmx, and the
  configured ScanImage launch path. Use `which ... -all` to check loaded copies.
  ScanImage commonly resolves under `C:\Program Files\Vidrio`, rather than the
  agent's ScanImageAggregateCompanion workspace.

In the current MATLAB session correction has been enabled. For a fresh session:

```matlab
rasterPhaseCorrectedClock('enable');
```

Reset the volume counter while idle, start Grab, wait for real volume counts,
then PREP/ARM or PAT. Electrical correction requires PREP during Grab. After
stimulation is stopped, `rasterPhaseCorrectedClock('disable')` restores the
uncorrected clock path on the next PREP. The setting is session-local and
controller shutdown disables it. It is not automatically enabled for every
normal GUI launch. The automatic optical calibration workflow enables it.

## Hardware ownership

| Resource | Current purpose |
| --- | --- |
| PXI_Trig0 | ScanImage resonant period reference; rising edge used in tests |
| PXI_Trig1 | ScanImage frame clock |
| PXI_Trig6 | Original ScanImage resonant-derived sample clock |
| PXI1Slot3/ctr2 | Retriggerable delayed copy of each original sample tick |
| PXI_Trig7 | Corrected sample clock, consumed by Slot4 DO |
| PXI1Slot4/ctr0 | Persistent frame-to-volume divider |
| PXI1Slot4/ctr1 | Persistent volume-edge monitor |
| PXI1Slot4/ctr2 | Playback start pulse; optional physical-TTL arm condition |
| PXI1Slot4/ctr3 | Electrical phase, edge-count and start-margin measurement |
| PXI1Slot4/port0/line7 | Finite AOM gating waveform |
| PXI1Slot4/PFI11 | Existing exported volume signal for oscilloscope |

Slot3 ctr2 and Slot4 ctr2 are different counters. Never allocate either to a
competing task. Slot4 ctr3 is released when measurements finish. The removed
TTL simulator no longer occupies it. Counter 2's default physical output on
the tested Slot4 card is PFI12; do not choose that terminal as its external arm
input. The current commissioning MDF disables the DAQ shutter that previously
conflicted with raster tasks. Do not silently restore that shutter or change
other ScanImage output ownership.

## Volume and stimulation state machines

ctr0 starts before Grab and maintains volume-plane alignment independently
of stimulation. With five planes, its rising edges occur at acquired frames
6,11,16,... . The first volume is intentionally skipped. A one-volume Grab
cannot exercise this trigger path. The generic divider accepts N>=4; N=1
bypasses division, and two-/three-frame volumes are explicitly unsupported.
Clock/start-margin calibration follows the same routing: one-plane scans use
the direct ScanImage frame clock as the volume source, while multi-plane scans
use Slot4 ctr0's divided output. This avoids requiring a nonexistent ctr0 pulse
when running a single-plane acquisition.

Normal RESET COUNTER is idle-only. PREP, ARM, playback completion and STOP
preserve the divider and monitor. Reset before each new Grab. A separate
**Force reset counter** button exists next to the idle reset button in Raster
Schema for diagnostics: it stops stimulation and resets during Grab, leaves
acquisition running, and marks plane alignment unknown. It does not recover
the correct plane cycle. Re-PREP/ARM afterward; use all-plane patterns when
investigating forced-reset effects.

PREP stops/replaces a previous stimulation record, captures one live timing
snapshot, builds the full finite record, writes the buffer and verifies tasks.
It is not a seamless buffer queue. It can run during Grab with the persistent
counter already aligned. ARM starts DO listening before enabling its hardware
start pulse. The completion timer only detects completion; it does not time
playback. STOP aborts/unreserves/deletes owned stimulation tasks, retaining
counter alignment and the same Grab's corrected clock. Shutdown additionally
releases persistent counters, corrected clock and scope routing and forces
the output low. A transient safe-low task still exists for interruption and
shutdown; do not claim all such tasks were removed.

There are now only two GUI trigger modes:

1. **Next volume on ARM:** no external TTL condition. In corrected mode ctr2
   still supplies the delayed start pulse on the next volume edge.
2. **External TTL:** a verified physical PFI rising edge arms ctr2; the next
   volume edge produces its delayed pulse and starts the record.

The software Trigger button and counter-3 TTL generator were removed. PAT
performs PREP then ARM. Historical simulator fields remain readable for file/
status compatibility but cannot generate a TTL. Old simulator schemas migrate
to direct-volume mode. Physical external input wiring is not automatically
selected. A physical-TTL test of the latest delay path has not been performed;
the earlier arm/start counter logic was verified using internal test pulses.

One hardware start plays the complete finite record once. Further volume or
TTL edges do not replay it. Another request requires PREP/ARM. Every-other-
volume scheduling is encoded as low volumes inside this record; the divider
remains equal to the acquisition's plane count. Imaging output mode deliberately
holds line7 HIGH, independently of the finite stimulation waveform mode.

## Why both clock phase and start margin must be corrected

The original onboard nominal-1-MHz clock drifted against the resonant scanner.
Switching to ScanImage's resonant timebase fixed frequency drift but did not
define repeatable phase at Grab startup. ctr3 measured different reference-to-
clock phases in separate Grabs while candidate waveform hashes were identical:
450,750,660,710,830 ns. Each acquisition's measured phase was stable within
its window. This explained a plausible electrical source of between-Grab
alignment variation; it did not alone prove optical correlation.

The corrected clock on PXI_Trig7 targets a 750 ns interval from the rising
resonant reference to the next clock edge. Slot3 ctr2 uses the 100 MHz timebase
and emits one 40 ns pulse per original tick, with programmable initial delay.
The correction is measured and adjusted in 10 ns steps. It can select rising
or falling trigger edges to avoid nearly full-period delays. ctr3 verifies
phase within 20 ns and counts corrected edges per resonant period. At the
tested settings all checks returned exactly 126 ticks/period, without loss
or duplication. The corrected clock preserves frequency synchronization.

However, fixing that phase placed the volume edge only **10–40 ns ahead of a
sample edge** at zoom 6. Synchronization latency could accept that edge or
the following edge independently on successive PATs. One tick is about 1 us,
or 13 central pixels at 75 ns/pixel. Opposite scan directions move in opposite
spatial directions, producing a much larger alternating-line split. Therefore
clock-phase stability alone was not a sufficient verification criterion.

The current correction also calibrates actual playback-start margin:

```text
ctr0 volume edge
  -> Slot4 ctr2 delayed start pulse (optionally waiting for physical TTL first)
  -> DO start trigger
  -> next corrected sample edge, deliberately about half a tick later
```

A temporary retriggerable Slot4 ctr2 task lets ctr3 measure eight pulse-to-clock
intervals. Calibration adjusts its delay toward half a sample period and
requires every measured margin to exceed 200 ns from both adjacent clock
edges. Production uses that same pulse path/delay as a one-shot. It also
measures volume-to-pulse latency and computes the number of whole clock edges
passed by the gate. The waveform buffer is advanced by exactly that count and
padded low. This preserves the intended volume-referenced pattern timing,
rather than introducing an uncompensated extra-tick offset. Initial samples
before the physical start cannot be output; an initially high pattern is
effectively clipped over those first ticks.

At the final tested zoom-6 setting, start-gate delay was 500 ns and compensation
was one tick. Those are measured results, not universal constants. Do not hard
code them in place of measurement. A failed clock/margin/count verification
blocks PREP before playback can be armed.

Acquisition-state changes invalidate calibration via a listener. For
raster-enabled OptoGUI/bvGUI acquisition startup, `UdpWorkspace.queue_grab`
enables correction, resets the divider while idle, starts Grab using
UDPWithEvents and waits for startGrab to return and a fresh hardware volume
count. It then runs `calibrateRasterClockPhase()` before returning acquisition
success. The bvGUI READY reply waits for this completion. Debug feedback
announces both calibrations and reports raw/target/corrected phase, residual,
clock delay and edge, then start-gate delay, measured margin range and integer
buffer advance. Verification failure withholds READY. Startup requires an
unarmed controller, enough acquisition volumes and a sufficient command
timeout; it does not stimulate or perform optical alignment.

For manually started Grabs, the next PREP during Grab remains a fallback that
calibrates when needed; subsequent normal PATs in the same Grab reuse the
verified values. The strip-calibration workflow preserves the startup result
instead of enabling the clock again and invalidating it.
Do not stop/reconfigure the corrected clock while DO is armed. The correction
helpers enforce that constraint. Phase calibration is not a motor/laser command
and does not require optical illumination, but it does require real scanner
and frame pulses and available counter routes.

## Waveform timing, calibration and limits

The builder uses ScanImage's acquisition mask and cumulative nonuniform pixel
timing, not constant pixel dwell. It supports full-field bidirectional 512x512
scanning and rejects MROI/unidirectional geometries. Forward/reverse masks and
pixel edges account for reverseLineRead. Frame/volume ticks include flyback.
The integrated builder supports named patterns and custom per-plane masks.

Its approximately 1 MHz tick grid limits arbitrary mask boundaries. A 75 ns
pixel does not imply 75 ns TTL update capability. Global frameStartOffsetS
and pixel edges are quantized; the electrical clock delay provides finer phase
placement of the whole grid, not arbitrary independently timed pixel edges.
The builder includes FPGA trigger holdoff and subtracts AOM optical delay
(normally 1 us). Do not add ScanImage linePhase again: holdoff already contains
its contribution. Review inclusive pulse-stop indexing when assessing widths.
Line-period correction is rounded to an integer tick; it is not a continuous
sub-nanosecond line-phase adjustment. Changing line period to solve a start
offset can introduce genuine spatial drift.

This integrated repository clips the finite record to requested duration in
ticks, rather than always outputting whole final volumes. Record allocation
still uses volume counts. A low ending guard and per-volume blanking can
truncate the final plane; allhigh follows active raster pixels, whereas the
scope-only constant-high mode fills its window with the ending guard retained.
The gate compensation adds low padding without changing total sample count.

Optical strip calibration is now ordered: idle reset -> logged Grab through
UDPWithEvents -> fresh hardware volume edges -> electrical clock AND margin
calibration -> PREP/ARM strip -> completion -> TIFF analysis. A bounded finite
Grab provides startup/calibration headroom; logging/channel/path/stem/volume
settings are restored even on failure. Motor return motion must settle before
the next acquisition. Do not use a stale software volume total as readiness.

The analysis interval is inferred while playback is active using consistent
hardware volume counts and generated-sample counts. Reads crossing a volume
boundary are rejected; reads too near sample-count boundaries are rejected.
Startup frames, the first playback frame and the partial/guarded record tail
are excluded. TIFF frame metadata selects the valid page range. If a file
split occurs, use the part with the largest valid range (at least three frames).
The waveform's actual timing snapshot is retained with the fit. Zoom-range
confirmation starts a new Grab and independently restores the same electrical
target before playing the confirmation strip.

The fitted spatial offset is stored in MATLAB's zoom-indexed calibration map and
persisted by the GUI in `[raster] zoom_offsets_json` in the active root
`config.ini`. Every hardware raster PREP reloads that map before calling the
MATLAB waveform command, so the corrections survive MATLAB/GUI restarts. The
offset is separate from electrical phase. The chosen 750 ns target is an electrical convention, not a
guarantee of optical centering. The older -9.95 us value is historical bench
calibration, not a universal value for every zoom/configuration. Always assess
alternating directions separately; pooled centroids can hide opposite shifts.
The analysis assumes suitable contrast and cannot establish optical alignment
on arbitrary tissue from electrical measurements alone.

### Verified optical zoom search

Automatic current-zoom and range calibration now share a per-zoom search.
It acquires the original offset, tests up to four distinct rounded centre-strip
waveforms within one hardware tick of the predicted correction, repeats the
original, and independently confirms the best promising candidate. Candidate
signatures reproduce MATLAB's compose-then-round edges; identical waveforms
are skipped. The odd-line median remains the centring estimator. A separate
odd/even half-height measurement checks spatial line alignment.

Acceptance requires the worst confirmed candidate centring error to beat the
best baseline error beyond signed acquisition-to-acquisition variation (with
one acquisition ADC tick as the minimum tolerance), and no line-separation
increase beyond its measured repeatability. Trials use temporary schema-offset
deltas relative to the persisted zoom record; they never overwrite that record.
Only confirmed winners are atomically saved to config.ini. Rejection, failed
confirmation and cancellation retain the old offset. Rejected/unusable zooms
continue when the rig is responsive, idle and settled; unrecoverable rig errors
stop the range. Previously confirmed zooms survive aborts. ScanImage's internal
scan-phase values are not written; a phase change within one zoom rejects it.

The power dialog defaults to laser 1 = 0%, laser 2 = 6%; blanks still preserve
current powers. The GUI admin UDP `invoke/raster_calibrate` accepts optional
`laser1_power_pct` and `laser2_power_pct` alongside `zoom_first`/`zoom_last`.
Laser/acquisition settings are restored after each capture. Viewer outcomes
are Improved, Previous retained, Failed or Aborted, with retained offsets and
a selector for inspecting rejected trials. Images use the same TIFF page
interval as the fit. Incremental `zoom_search_*.json` reports under
`V:/temp/raster_scan_calib` retain original offsets, powers, all timing/fit/TIFF
records and decisions, including partial results after failures.
Use **Open saved results…** in the calibration window to revisit those reports
without an acquisition (`invoke/raster_open_calibration_report` also accepts
`report_path` and `path_name`). Atomic record replacement retries brief Windows
reader-sharing violations; it never exposes a partially written settings file.

Electrical calibration probes now capture owned handles by value in cleanup
callbacks, so R2019b exception unwinding cannot leave ctr2 reserved. The
hardware cleanup regression injects errors after reservation and verifies
that the task name/counter can immediately be reused. Ambiguous whole-sample
latency estimates remeasure the electrical intervals up to three times within
the same Grab; the 100 ns consistency and 200 ns edge-margin limits remain
unchanged. No optical playback is attempted before electrical verification.

2026-12-11 verification: 143 Python tests passed; the ctr2 cleanup hardware
test passed both success and injected-exception paths. Live tests at requested
laser powers [0,6]% covered every integer zoom 1-12, including a recovered
8-12 sweep after repairing the old probe leak. Saved decisions and unchanged
non-calibration settings were independently checked. Combined JSON/CSV results
are `V:/temp/raster_scan_calib/zoom_search_verified_1_12_20261211.*`; the JSON
records its source reports and recovery coverage.

Important remaining observation: zoom 8 retained its old offset because two
captures at -8.682078126 us measured -0.668 and +0.341 us. Their generated strip
edge signatures were identical (17,24,17,24), as were 607 holdoff ticks and
997789.2896 Hz. Volume-to-clock phase wrapped from 30 ns to 980 ns while the
start-clock advance changed from 1 to 0. This is evidence of a separate
sample-origin/wrap repeatability issue, not just optical-fit noise or a changed
ScanImage line phase. The new acceptance guard detected it and saved no update
for zoom 8. Any future reference-origin change must account for existing saved
Raster offsets; do not infer that a clock-phase check alone proves repeatable
optical alignment.

## Verification associated with this checkpoint

- Five corrected Grabs: raw phase 560–880 ns, corrected 750 ns; independent
  checks after all-low DO playback returned 740–750 ns. Exactly 126 ticks per
  resonant period and complete expected sample totals.
- Latest start-margin test: 12 repeated starts in each of two Grabs, 24 total.
  Measured actual pulse-to-clock gaps were 480–550 ns in Grab 1 and 490–520 ns
  in Grab 2, compared with uncorrected 10–40 ns proximity. All records completed
  exactly 249488 samples. Nonzero strip buffer compensation was checked against
  the reference builder without arming those records.
- An earlier additional 24-start test verified the gate before compensation
  was added. Partial reports are retained and explicitly excluded from the
  completed-test claims.
- 66 relevant Python tests passed, including calibration ordering, active-page
  filtering, boundary/race rejection, configuration restoration, trigger mode
  migration and GUI command dispatch.

Detailed evidence is in `diagnostics/clock_phase/README.md`,
`PHASE_CORRECTION_RESULTS.md`, and `START_MARGIN_RESULTS.md`, with raw JSONs.
Reproduce using `scripts/measure_grab_clock_phase.py`,
`verify_corrected_grab_phase.py`, and `verify_playback_start_margin.py`.
Tests use all-low playback and restore acquisition settings. The final state
was idle at zoom 6 with original 31999-volume/logging-off settings restored,
stimulation unarmed, and correction re-enabled awaiting the next Grab.

This is the key electrically verified working checkpoint. The latest trigger-
margin fix has not been validated with paired optical strip images. Do not
describe electrical tests as proof of absolute optical centering or of a
physically wired external TTL input.

## Debugging constraints

Use the authenticated loopback evaluator on 5010 for diagnostics and routine
MATLAB control; read the current token from `C:\temp\mlkey.txt` and never commit
it. Start Grabs only through the UDPWithEvents listener on 5011, with
`TOKEN NOWAIT hSI.startGrab;` or the supported workspace queue_grab method.
Never use GOGO (the real-experiment path), timer/evalc acquisition starts,
or repeated sends just because a one-way command has no reply.

MATLAB listener readiness is not ScanImage readiness. Confirm loaded config,
finite frame timing, real hardware counts, and startGrab's return. The microscope
can report idle before its return motor move finishes. Aborting startup early
can leave active component flags behind; avoid doing so. Historical trials
used ScanImage's normal shutdown routine to clear those flags, without resetting
DAQ devices or editing ScanImage itself.

Class-file edits do not update a live controller. Reload while idle after
closing any legacy MATLAB GUI and deleting its controller, then clear the class
and relevant function definitions and recreate the controller. Do not clear
classes or global state during Grab. Python GUI code changes require GUI
restart. Respect other agents' unrelated untracked files and dirty changes.
