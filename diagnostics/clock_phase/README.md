# Per-Grab electrical phase measurement, 2026-12-02

Report: `20261202_225046.json`. Reproduce with
`scripts/measure_grab_clock_phase.py` against an idle initialized MATLAB session.
MATLAB helper: `matlab/raster/rasterClockPhaseProbe.m`.

The probe uses PXI1Slot4/ctr3 as a two-edge separation input, with the
100 MHz counter timebase. First edge is rising PXI_Trig0 (resonant period
reference); second is rising PXI_Trig6 (the DO sample-clock source). Acquisition
uses the rising resonant reference (`periodClockOnFallingEdge=false`).
The measurement task is armed by a rising frame-clock edge on PXI_Trig1.
It captures 2500 finite measurements per Grab, approximately the first 0.32 s
of measurement activity, rather than the whole 20-volume acquisition.

Five separate 20-volume Grabs started through UDPWithEvents port 5011. No
stimulation output task was started. Logging was temporarily disabled; the
original logging state and volume count were restored. The previous stimulation
task was stopped to free ctr3. The probe was aborted/unreserved/deleted afterward.

| Grab | Phase median (ns) | Standard deviation (ns) |
| --- | ---: | ---: |
| 1 | 450 | 13.02 |
| 2 | 750 | 13.32 |
| 3 | 660 | 13.94 |
| 4 | 710 | 13.62 |
| 5 | 830 | 13.31 |

For each Grab, all ten successive 250-sample block medians equaled its reported
overall median at the available 10 ns measurement resolution. This establishes
within-window stability and a clear startup-dependent phase change across Grabs.
Absolute phase includes fixed measurement-path delays; relative changes are
the relevant result. The nominal counter resolution is not an absolute
calibration of measurement accuracy.

After every acquisition, a software candidate waveform was built at -9.95 us
using the live settings. All five candidates had the same SHA-256:
`e44af58fd484894011ec64f2912d2ccd988c887eaaf9e89ce7897d132a9525cc`.
All had scanOffsetTicks=-4, holdoff=583 at 80 MHz, linePhase=-1.9875 us,
and resonant timebase rate estimate 997709.483299023 Hz. Thus changing
software waveform rounding does not explain the electrical variation in these
trials. These hashes are candidate buffers, not actual played records.

The measured central acquisition dwell is 75 ns/pixel. A 380 ns range is
approximately 5.1 pixels of shift in one direction; the opposite scan direction
would move oppositely, making an approximately 10.1-pixel change in parity
separation plausible. This is strong electrical evidence for the reported
per-Grab alignment changes. No paired optical images were acquired, so this
does not quantify optical correlation or rule out additional alignment errors.

The existing global offset rounds to whole approximately 1 us ticks and cannot
cancel the measured fractional phase changes precisely. Future correction
should stabilize or adjust sample-clock phase, referenced to this measurement,
while retaining resonant frequency synchronization. A counter-generated delayed
clock is a proposed next experiment, not yet implemented or validated. Its
trigger throughput, resource routing, phase wrap and start-tick selection must
be tested. The absolute target phase requires a known good bench alignment;
this measurement alone cannot determine the desired optical center.
