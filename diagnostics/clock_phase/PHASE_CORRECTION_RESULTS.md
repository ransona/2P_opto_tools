# Corrected sample-clock test — 2026-12-02

Subsequent testing found that clock phase alone left a first-sample ambiguity.
See `START_MARGIN_RESULTS.md` for the additional trigger-margin correction and
the repeated-start validation of the current implementation.

Complete report: `corrected_20261202_225940.json`.

Slot3 ctr2 generates a delayed, retriggerable pulse for every PXI_Trig6 tick,
exported on PXI_Trig7. Slot4 ctr3 measures the corrected clock against the
resonant reference and independently counts corrected edges between resonant
periods. The volume divider and external arm counter remain on Slot4.

Calibration targets a 750 ns reference-to-next-clock interval. It adjusts the
counter initial delay on a 100 MHz timebase and can select either trigger edge
to stay within the tested 20–900 ns delay range. A separate bench trial at raw
phase 770 ns converged to 750 ns using a falling-edge trigger and 440 ns delay;
its edge-count verification also returned exactly 126 ticks/period.

Five fresh 100-volume Grabs used the integrated controller PREP path. Each
PREP automatically calibrated that Grab, then configured and armed a finite
all-low DO record on PXI_Trig7. No optical stimulation was requested.

| Grab | Raw phase ns | Corrected ns | Independent phase after playback ns | DO samples |
| --- | ---: | ---: | ---: | ---: |
| 1 | 560 | 750 | 750 | 798168 |
| 2 | 570 | 750 | 750 | 798168 |
| 3 | 580 | 750 | 750 | 798168 |
| 4 | 650 | 750 | 740 | 798168 |
| 5 | 880 | 750 | 750 | 798168 |

All DO records generated exactly their expected sample totals. For every run,
the minimum, maximum and mean edge counts per resonant period were all 126:
no omitted or duplicate ticks were detected in the verification windows.
Each independent phase check used 2500 samples. The observed median spread
after playback was 10 ns versus 320 ns for the raw phase. Short-term electrical
jitter remained approximately 13–15 ns standard deviation; fixed alignment
does not imply zero edge jitter. Calibration tolerance is 20 ns.

After each Grab ended the acquisition-state listener invalidated calibration.
The next PREP recalibrated; no old phase solution was reused across Grabs.
The final test cleanup restored the prior volume count (31999), logging state
(off), released the input probe and clock task, and left stimulation stopped.
Correction was then re-enabled for the current MATLAB session, with ready=false
until the next PREP during Grab.

The initial incomplete reports are retained as diagnostics, not included in
the five-run result. Earlier runner versions used a stale software volume count
and did not wait for the return motor move between Grabs. The final runner
waits for new hardware volume edges and settled motion. ScanImage's normal
shutdown routine cleared residual active-component flags from those aborted
startup trials. No device reset or external source-code edit was used.

This validates electrical phase stabilization and actual DO playback using the
corrected clock. It does not show an optical strip image, establish absolute
specimen coordinates, or prove that scanner motion never shifts relative to
its reference. The chosen electrical target needs a single fixed optical
calibration if absolute centering is required. Existing frame-offset calibration
may need adjustment once when switching from an arbitrary raw phase to 750 ns.

Usage and resource ownership are described in the main README. Correction is
opt-in, session-local; enable with `rasterPhaseCorrectedClock('enable')`.
PREP must occur after Grab starts and real frame/volume edges are present.
The first PREP takes several measurement windows (typically about 1–2 seconds).
Slot3 ctr2/PXI_Trig7 must be free. Slot4 ctr3 is released when calibration ends.
If the requested target cannot be reached or edge-count verification fails,
PREP fails before stimulation can be armed.
