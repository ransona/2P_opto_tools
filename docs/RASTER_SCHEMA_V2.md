# Raster schema ownership and compatibility — 2026-12-02

## SLM compatibility check

The original SLM Stimulation Schema tab is restored directly under main tab
index 1. Its nested Pattern Editor/Sequence Editor controls and connections
are unchanged. Raster is appended as a separate main tab, so the existing
ScanImage, schema, online activity, diagnostics and flatten-window indexes
remain 0–4.

`tests/test_slm_compatibility.py` compares the original upstream editor classes
and existing MainWindow handlers with commit `5863ab0`. All original editor
classes match; 166 existing MainWindow/editor methods match, apart from the
four main-window methods that add or expose the raster tab. Removing only the
two raster-tab statements reproduces the complete upstream UI construction.
The SLM models file is unchanged, accounting for Windows line endings.
The original SLM storage, save/load/import and toolbar behavior are retained.
The loader's raster-type rejection guard prevents opening a raster file as SLM.

The existing bvGUI opto_2p and Arduino opto MAT feature definitions are unchanged,
and the ten existing opto/SLM helper methods match their original implementation.
Only the separate opto_raster feature was updated.

## Config-specific ScanImage phase records

The phase-offset window can save the current internal ScanImage phase table to
`<selected rig configuration>/<path>/scan_phase_records/<CFG-path hash>.json`.
Records are isolated by rig, GUI configuration, path, and loaded ScanImage CFG
filename. Re-saving archives the previous JSON record. The upper plot overlays
the matching GUI record; the comparison table lists native voltage keys and
differences in microseconds. The lower Raster-pattern calibration stays separate.

"Use GUI scan phase in ScanImage" replaces the internal phase table and its
lookup mode, refreshes the current phase, and persists the table with ScanImage's
calibration API. It requires idle acquisition and stopped raster stimulation,
checks that the CFG/scanner/clock and compared live table still match, and
backs up the previous table under `V:\temp\raster_scan_calib\scanphase_backups`.
It does not save other current settings into the loaded `.cfg` file and is never
applied automatically on GUI startup.

## Schema v2 details

Optical timing calibration is cumulative: `net = captured applied offset +
measured offsetDeltaS`, where `offsetDeltaS` is the negative of the detected
bar-centre residual. The exact net value is assigned to both the MATLAB
workspace and the persisted GUI zoom-offset entry; neither destination adds
the residual to its own independently changing value. Each automatic TIFF
keeps its playback timing snapshot in the running GUI. Re-analysing that same
measurement therefore does not apply the residual twice. Confirmation runs
report residuals without updating calibration. Zoom sweeps retain the existing
calibration as their starting point, with an explicit zero schema offset, and
the debug log shows applied offset + residual correction = net offset.

Each pattern's `design` also accepts optional `laser1_power_pct` and
`laser2_power_pct` (0–100 percent, using ScanImage beam indices 1 and 2).
Omitted or null values leave that beam unchanged; zero is an explicit setting.
PREP records the previous values and applies the specified powers through
`hSI.hBeams.powers`. Completion, STOP, ScanImage acquisition end/abort, or a
failed arm restores the saved powers for the overridden beams only. Powers
remain overridden while a prepared/armed pattern waits for playback; STOP
also cancels an unused PREP. ScanImage's calibration resolution and configured
power limits still apply. The schema fields and UDP requests use the same path.

- Uses the same configured save_root/schema_root and
  `<root>/<mouse ID>/<schema name>/schema.yaml` convention as SLM.
- Common schemas use `<root>/common/<schema name>/schema.yaml` and explicit
  common_schema=true in bvGUI. Missing mouse schemas never fall back to common.
- Every schema owns its scan-config binding, timing offset and AOM delay.
- Named patterns own independent durations and masks; no duration override is
  accepted from bvGUI. Its feature definitions contain common_schema and no
  duration field. The experiment mouse ID is supplied for mouse-specific lookup.
- Left/right arrows, add/copy/delete, draft retention and vertical per-plane
  masks are available in the separate raster designer.
- PREP, ARM and manual Trigger reject mismatched scan files/geometry.

## Validation

60 Python raster-system tests and eight bvGUI raster tests passed. Coverage
includes SLM compatibility, shared-root storage and collision protection,
mouse/common ownership, independent pattern durations, shared schema timing,
arrow navigation, per-plane masks, unbound drafts, config mismatch checks,
both trigger modes and the complete simulated bvGUI-to-GUI workflow.

MATLAB R2019b offline waveform and binding tests passed. The MATLAB bvGUI
client test verifies both trigger modes, common_schema and the absence of
duration overrides against a loopback mock.

The installed commissioning schema was migrated to
`\\ar-lab-nas1\DataServer\opto_schemas\common\Raster commissioning test\schema.yaml`.
Its three pattern durations are 1 s, 0.25 s and 0.5 s; its schema timing offset
is -9.95 us and AOM delay is 1 us. The old machine-local file and a copy of the
previous shared file are retained as migration backups outside the code repo.

Live playback through the running GUI passed for manual PREP/ARM/Trigger and
the named common-schema UDP request. The test commanded zero nominal beam
power (SI5.7 displays its minimum LUT entry as 0.1%), generated the expected
finite samples, stopped and restored the original power/logging/acquisition
settings. A deliberately wrong zoom binding returned a config-mismatch error
without arming or generating additional samples. Temporary mismatch-test
schema files were removed after that check.

ScanImage was left idle with stimulation unarmed. The common schema is open
in the new raster tab. This does not independently verify optical output,
spatial alignment or external physical input wiring.
