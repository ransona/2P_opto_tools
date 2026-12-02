# Repeated-start ambiguity and correction — zoom 6, 2026-12-02

Clock phase alone was insufficient: measured ctr0 volume-edge to the next
corrected-clock edge was 10–40 ns. NI trigger/sample synchronization could
therefore accept either that edge or the following edge. One approximately
1 us sample is about 13 central pixels at 75 ns/pixel, with opposite spatial
shifts on alternate sweep directions. This is a credible electrical cause
of the reported two-state pattern. It was not demonstrated with paired images.

Corrected playback now always passes through the Slot4 ctr2 start-pulse task.
During calibration, a temporary retriggerable ctr2 task allows ctr3 to measure
its actual pulse-to-clock margin over eight volumes. Its programmed delay is
adjusted to roughly half a clock period. The production task uses the same
delay/path, with an optional physical TTL Arm Start Trigger. Clock phase still
uses Slot3 ctr2/PXI_Trig7; these are distinct counters on different devices.

Calibration additionally measures volume-to-start-pulse latency and combines
that with both clock gaps to determine the integer clock edges passed by the
gate. The prepared buffer is advanced by that exact count and padded low,
preserving pattern timing relative to the earliest volume-following clock
edge. Initial data before the physical start cannot be output and is clipped.

Final integration report: `start_margin_20261202_234448.json`.
Runner: `scripts/verify_playback_start_margin.py`.

| Grab | Repeated starts | Volume-to-clock median | Actual start-to-clock range | Buffer advance |
| --- | ---: | ---: | ---: | ---: |
| 1 | 12 | 30 ns | 480–550 ns | 1 tick |
| 2 | 12 | 20 ns | 490–520 ns | 1 tick |

All 24 all-low records generated exactly 249488 samples and completed. Nonzero
center-strip buffers were separately compared with the correctly advanced
reference buffers, without arming those records. Both comparisons passed.
Thus timing and buffer compensation were verified without sample illumination.
Earlier `start_margin_20261202_234221.json` verified 24 starts before buffer
compensation was added; the initial empty report records an input-buffer-size
issue fixed by explicitly allocating at least two CI buffer samples.

The calibration rejects start margins within 200 ns of either adjacent clock
edge. Actual single-event measurements still have finite jitter; the objective
is to keep trigger synchronization far from either edge, rather than eliminate
all jitter. No optical before/after image was acquired in these tests.

The normal corrected PREP path includes this start-margin calibration once per
Grab and reuses it for subsequent PATs. The automatic optical calibration uses
the same path. The current MATLAB controller was reloaded and correction was
re-enabled after test cleanup. ScanImage was left idle at zoom 6 with original
volume/logging settings restored; no stimulation is armed.
