# Raster schemas and playback

## Existing SLM functionality

The existing **Stimulation Schema** tab, Pattern Editor, Sequence Editor,
SLM schema models, toolbar actions, save/load/import handlers and original tab
indexes are preserved. Raster uses a separate **Raster Schema** tab appended
after the existing tabs. A regression check compares the original editor
classes and MainWindow SLM handlers to upstream commit `5863ab0`.
The SLM loader only adds a type guard to reject raster files opened in it.
The existing bvGUI `opto_2p` and Arduino `opto` features remain unchanged.

## Storage: the same convention as SLM schemas

`config.ini` contains `[paths] save_root` (GUI saves) and `schema_root` (incoming
requests). These are the same settings the SLM editor already uses. Currently
both point to `\\ar-lab-nas1\DataServer\opto_schemas`.

| Scope | Location |
| --- | --- |
| Mouse-specific | `<root>/<mouse ID>/<schema name>/schema.yaml` |
| Common across mice | `<root>/common/<schema name>/schema.yaml` |

Use the raster **Mouse ID** box for mouse-specific schemas. Check **Common
schema — shared across mice** to save under `common`; Mouse ID is then disabled.
Saving never overwrites an SLM schema. A naming collision requires a different
schema name. **Save schema** writes to the configured convention; **Save as**
can export a copy anywhere, but bvGUI resolves from `schema_root` only.
Machine-local `raster_schemas` directories are no longer used for requests.

`examples/raster_test_schema.yaml` and
`examples/raster_schemas/common/Raster commissioning test/schema.yaml` are draft
examples. Open one, capture the local MATLAB configuration, review and save it
to the shared root. The installed commissioning schema was migrated to
`common/Raster commissioning test/schema.yaml` with the current -9.95 us timing
calibration retained. Legacy external files remain as backups.

## Schema and pattern ownership

The dedicated YAML type is `schema_type: raster_stim`, **version 2**. A schema
owns its mouse/common scope, MATLAB scan binding, timing offset and AOM delay.
It contains multiple named patterns. Each pattern owns its duration in seconds,
mask, volume interval, guard and trigger settings. The timing offset, AOM delay
and scan binding appear once at schema level in the saved file.

At the top of the raster tab, choose a pattern using the dropdown or **left /
right arrows**. **Add pattern**, **Copy pattern**, and **Delete pattern** manage
the schema's patterns. Edits are retained while navigating, including unsaved
mask changes and per-pattern durations. Timing edits apply to all patterns.
**Save schema** persists the full schema, not just the selected pattern.

Every volume plane's requested mask is shown in a vertically stacked,
scrollable preview. The center-strip preset is high on planes 1, 3 and 5, with
other planes shown blank. Custom rectangles can target a selected plane or all
planes. These are ideal requested masks, not measured optical output.

Legacy version 1 schemas load through a migration path when their per-pattern
scan/timing settings agree. Conflicting timing or scan bindings cause an
explicit migration error. Save writes version 2. Unbound drafts can be saved,
but cannot be run until a saved MATLAB scan configuration is captured.

## Scan configuration binding and mismatch errors

**Capture / bind MATLAB scan config** associates the whole schema with the
currently loaded ScanImage CFG. It stores the CFG path, SHA-256 file digest,
frame/volume geometry, zoom, rotation, scan multipliers/shifts, line phase,
bidirectional settings, flyback count and relative plane Z offsets.

PREP rejects a different CFG file, edited CFG content or changed live geometry.
ARM rechecks the prepared schema binding, so changing configuration after PREP
also fails. It never silently loads another config or recaptures on mismatch.
Load the associated MATLAB config or deliberately recapture and review the
schema. Absolute motor position is excluded so a common schema can be used
across mice; relative plane spacing remains checked. Measured scanner frequency
can change slightly on startup; the controller captures fresh hardware timing
for waveform construction without treating that measurement as a config change.

## bvGUI: separate opto_raster feature

The feature has `schema_name`, `pattern_name`, **common_schema** (true/false),
`external_trigger`, optional `external_arm_source`, `trigger_timeout`, host and
port. It has **no duration setting**. Mouse ID is supplied by the experiment's
mouse selection, including test runs. With common_schema=false, requests look
under that mouse. With true, they use `common`, independently of the mouse.

```json
{"action":"raster_stimulus","request_id":"trial-42","schema_name":"Raster commissioning test","pattern_name":"alternating_stripes","mouse_id":"ESAB123","common_schema":true,"external_trigger":false}
```

The server uses the saved pattern duration. Incoming `duration`, `duration_s`
or legacy raw-duration commands are rejected with an explicit instruction to
set duration in the schema. `raster_describe` accepts the same identity fields
and returns the stored duration before trial preparation. Python bvGUI uses it
for its blank visual trial duration; both clients use the server's duration for
completion timeout. A ready reply confirms preparation/arming and includes the
authoritative duration. It does not mean playback has completed.

With external_trigger=false, playback starts on the next eligible volume after
the request. With true, it waits for a verified physical TTL input and then the
next volume. Incoming requests never select a terminal automatically. The
manual GUI Trigger-button simulator is disabled for bvGUI requests.

Clients wait for ready before starting the trial, poll `raster_status` for
successful completion and send `raster_stop` on cleanup/abort. Requests while
armed are rejected. UDP stimulation requests are sent once, without an
automatic retry. A missing physical trigger is bounded by trigger_timeout.
The separate raster endpoint is `158.109.214.227:8888`. Existing opto_2p network
settings are independent and unchanged.

## Manual operation and launch

Install with Python 3.11 and launch `run_raster_gui.cmd`. Use **ScanImage Control**
to select the external machine config and launch MATLAB. The configured machine
is `ar-lab-si1`, config/path `Raster`, external root
`C:\Code\opto-raster-configs`. Force Simulated Mode must be off for hardware.
R2019b uses the authenticated loopback workspace transport on 5010 and the
separate event endpoint 5011; Python owns acquisition/raster UDP.

Reset the volume counter while idle before each new Grab. GUI-started grabs do
this in start_script.m and wait for startGrab to return plus an aligned volume
edge before reporting acquisition ready. PREP → ARM → TRIGGER operates the
selected pattern. Enable external triggering to use the manual Trigger-button
simulator or a physical TTL terminal; disable it for next-volume-on-ARM.
STOP aborts stimulation while preserving the persistent volume divider.
Imaging output deliberately drives the digital gate continuously HIGH; optical
power/PMT settings are separate.

The path's **Restart MATLAB** action is also available on GUI UDP port 1816:

```json
{"action":"invoke","command":"restart_path","path_name":"Raster"}
```

Restart requires idle ScanImage, shuts down raster-owned tasks, queues desktop
exit and waits for the old process. R2019b can hang during teardown; this
explicit restart has a bounded fallback terminating only that verified process
before launching the replacement. Stop Path merely disconnects.
GUI UDP also accepts raster_open_schema, raster_capture, raster_prep,
raster_arm, raster_trigger, raster_stop, raster_status and raster_reset.

## Timing and verification

The builder requires full-field, bidirectional 512x512 acquisition. The volume
divider supports one frame or at least four; two and three are rejected.
Duration is the record's wall-clock length, quantized to a resonant tick. Skipped
volumes stay low inside that duration. The final low guard is included, so a
request shorter than the guard can have no high ticks. Negative offsets are
clipped inside their stimulated volume. Hardware timing is about 1 us per tick.

Tests cover SLM compatibility, schema ownership/storage, independent durations,
shared timing, arrow navigation, per-plane masks, strict config checks, named
UDP and a complete simulated bvGUI trial. R2019b offline tests check waveform
construction and scan-binding rejection. Live checks previously verified DAQ
sample generation through the GUI while nominal beam power was zero. That
zero command displays as 0.1% due to SI5.7 LUT indexing. Physical input wiring,
optical power and spatial alignment still require microscope measurement.
