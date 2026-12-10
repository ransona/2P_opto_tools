# Raster agent handover — key working checkpoint, 2026-12-02

This document describes the current `include-raster` implementation in
`C:\Code\2P_opto_tools-raster`. Edit only this repository unless the user
authorizes another location. The earlier `C:\Code\raster_stim` checkout is
provenance, not the current runtime source. Do not copy its controller over this
one: the integration has custom masks, requested-duration clipping, schema
binding, electrical phase correction and playback-start compensation.

## Operational entry points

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
cannot exercise this trigger path. N=1 bypasses division. For every N>=2,
ctr0 uses terminal-count pulse mode with both reload registers set to N.
Each register expiration emits a short active-high pulse, so the rising-edge
interval is N frames (toggle mode would give 2*N). Pulse mode's initial-delay
register is N+2: the installed X Series hardware emits terminal-count pulses
one input edge earlier than toggle-mode rising edges with equal delay settings.
This preserves the existing first output at frame N+1 (electrically tested).
This supports two-/three-frame volumes without additional counters. Status
reports `volumeDividerMode` as `frame_clock` or `terminal_count_pulse`.
`tests/test_raster_volume_divider_hardware.m` tests synthetic frame boundaries
on ctr3/ctr0/ctr1 with physical exports disabled; it never drives the AOM line.
Commissioned on PXI1Slot4 (PXIe-6341, DAQmx 19.6): 98 count/reset/start-gate
cases passed for N=1..8,16,31,100,1024, including legacy comparisons at 4/5/8.
`tests/test_raster_volume_divider_latency.m` measured identical legacy/pulse
first-edge times at N=4/5/8 in five repetitions each (10 ns timebase resolution).
The Python raster/SLM regression selection passed 109 tests, and MATLAB offline
divider, checker-width, waveform and playback-snapshot tests passed.
Live optical validation remains pending: attempts through the GUI on both
Raster and Aggregate stalled before any acquired frames; the FPGA reported
`Wait for Trigger` even with software triggering. A five-plane control also
failed and ScanImage reported a pending stage move during recovery. This must
be resolved before claiming optical validation. `scripts/test_volume_divider_live.py`
retains test schemas/reports under `V:/temp/raster_scan_calib/volume_divider_*`
and TIFFs follow the configured experiment data root. Run explicitly with
`--run --path-name Aggregate --laser2-power 3` when the rig is ready.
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
