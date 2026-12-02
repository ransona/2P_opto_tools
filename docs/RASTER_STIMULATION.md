# Raster stimulation

The **Stimulation Schema → Raster schema** designer uses the volume-aligned NI-DAQ controller from
`raster_stim`. Python handles pattern editing, persistence and bvGUI UDP;
MATLAB owns the finite waveform, resonant clock and volume counters. The SLM
schema editor and its existing Engine configurations remain available.

## Install and configure this machine

The Python GUI requires Python 3.10 or later. MATLAB R2019b is reached through
its authenticated loopback workspace listener, so its release-specific Python
Engine package is unnecessary. From the repository directory:

```powershell
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -e .
.\run_raster_gui.cmd
```

Copy `examples/raster-configs/scanimage-r2019b` into your external configuration
root, or select `examples/raster-configs` using **Change Config Folder** to try
the supplied configuration directly. Select machine `scanimage-r2019b`, config
`Raster`, then launch its `Raster` path. **Force Simulated Mode** exercises the
Python interface without MATLAB or hardware. Leave it off for acquisition.

The configuration follows the existing `machine.ini`, `config.ini`, `launch.m`,
`start_script.m`, `stop_script.m` layout. Review the machine paths in `launch.m`
and the data roots in `config.ini`. The supplied paths match the raster setup:

- MATLAB: `C:\Program Files\MATLAB\R2019b\bin\matlab.exe` (desktop required).
- ScanImage 5.7 must already be on MATLAB's saved search path.
- Legacy helpers and event DLL: `C:\Code\siListen`; only `zfocus` and
  `setBeamCalibration` run, because Python replaces the legacy UDP receiver.
- Initial scan configuration:
  `C:\Users\ScanImage\Documents\SI\Ruben\fastz-5-planes_sparse_30.cfg`.
- The copied photostimulation MDF retains its disabled DAQ shutter, matching
  the commissioned raster setup. Optical-path configuration remains manual.

`workspace_transport=udp` selects the R2019b connection. The default for all
other configurations is `engine`. The evaluator uses port 5010 and a fresh
token from `C:\temp\mlkey.txt`; acquisition uses the separate event endpoint
5011. Both bind to loopback. If changing these endpoints, update the launch
script and INI together. The token must remain private and is never saved in
the pattern library or Python logs. Raster helpers currently use global `hSI`.

The workspace adapter attaches to a ready listener or starts the configured
MATLAB executable. It waits for the configuration to finish loading. Commands
are sent once; a lost reply does not cause a second stimulation request or
Grab. The start script configures logging and resets the volume counter while
idle; Python then sends `GRAB` through the event endpoint. Stop runs the stop
script and aborts stimulation/acquisition. Disconnecting releases the raster
controller's owned DAQ tasks and leaves MATLAB open.

For a complete MATLAB restart, use **Restart MATLAB** on the path's action
panel, or send GUI control UDP on port 1816:

```json
{"action":"invoke","command":"restart_path","path_name":"Raster"}
```

The GUI checks that ScanImage is idle, shuts down raster-owned tasks, queues
MATLAB exit outside the UDP receive callback, and waits for the exact old
process to finish before launching a replacement. If R2019b hangs during
desktop teardown, this explicit restart terminates that already-stopped
process after a bounded wait. A normal **Stop Path** only disconnects.
Windows' MATLAB launcher may exit successfully before its child is ready;
the GUI waits for workspace readiness rather than treating that as failure.

Acquisition READY waits for `startGrab` to return and one aligned volume edge.
This avoids preparing against transient scan timing during startup. The Grab
command is still sent once through the event endpoint; only status reads poll.

The GUI control endpoint also supports `raster_open_schema` (with
`schema_path`), `raster_capture`, `raster_prep`, `raster_arm`, `raster_trigger`,
`raster_stop`, `raster_status`, and `raster_reset` as `invoke` commands. Set
`schema_type: "raster_stim"` with `set_state` to show the raster designer, or
invoke `show_window` to raise the GUI.

An existing MATLAB session can be attached through its raster workspace
listener. Custom masks require the updated controller; if an older controller
is already instantiated, restart MATLAB using this configuration before using
custom masks. Do not mix the original MATLAB raster GUI with the Python tab.

## Design and run

1. Open **Stimulation Schema → Raster schema** and select the launched raster path.
   Use **New raster schema**, **Open schema**, and **Save schema** for standalone
   `schema_type: raster_stim`, version 1 YAML files. The SLM loader rejects this
   schema type. `examples/raster_test_schema.yaml` contains a checkerboard,
   alternating stripes, and the central strip on frames 1/3/5.
2. Click **Capture scan from MATLAB**. The design retains the timing/geometry
   snapshot. A subsequent PREP rejects a saved design if the captured scan
   geometry or timing has changed; capture again and review it.
3. Choose checkerboard, horizontal stripes, the existing center strip on
   frames 1/3/5, all raster pixels, or a custom mask. Draw custom rectangles
   with the left mouse button. Plane 0 applies to every frame of the volume;
   another plane number applies only to that frame. Clear removes rectangles.
   The preview shows ideal pixels, not measured optical output or sampled
   hardware resolution. Plane 0 previews the union of per-plane rectangles.
4. Adjust checker/stripe size, volume interval, residual timing offset, AOM
   delay and ending guard. Click **Save and select for UDP** to persist the
   named pattern and publish the full schema under
   `<configuration>/<path>/raster_schemas/<schema name>.yaml` for bvGUI. Selecting a library entry alone
   loads it for editing; saving activates it for UDP. Manual PREP/Stimulate
   uses the current editor values, including unsaved edits.
5. Reset the volume counter while idle before each new Grab. GUI-started
   acquisition does this automatically in `start_script.m`. Starting a Grab
   directly in MATLAB requires the manual reset first.
6. For manual use, PREP builds the record and ARM waits for the selected
   hardware condition. **Stimulate** combines PREP and ARM. Default: next
   aligned volume. **Wait for Trigger button** uses the controller's counter
   pulse simulator; press **Trigger** after ARM. **External TTL** requires a
   verified available physical terminal. Select the trigger mode before PREP.
   **Enable external triggering** turns gating on/off explicitly. With it off,
   ARM starts at the next aligned volume. With it on, choose the test Trigger
   button or a physical TTL terminal.
7. STOP aborts stimulation while preserving the persistent volume divider.
   **Imaging output** drives the gate continuously HIGH; **Stimulation output**
   returns to finite raster gating. These controls do not change laser power,
   PMTs or ScanImage's optical-path settings.

Named designs, selected pattern, calibration values and the captured scan are
saved atomically in `<configuration>/<path>/raster_patterns.json`. This file
belongs in the external machine-configuration repository when sharing setup.
Each machine/path has an independent library. The duration spinbox saves the
schema's default stimulus duration; bvGUI may override it per request.

## bvGUI protocol

Use the separate **opto_raster** bvGUI feature. The existing **opto_2p** feature,
its SLM messages, and the original **opto**/Arduino sender remain unchanged.
Both Python and MATLAB bvGUI support the new feature. Its fields select
`schema_name`, `pattern_name`, `duration` (seconds), `external_trigger` (0/1),
optional `external_arm_source`, `trigger_timeout`, and the raster `host`/`port`.
The provided raster configuration includes the published **Raster commissioning
test** schema with pattern **checkerboard_100** ready for selection.

The current microscope computer is `158.109.214.227`; the new feature defaults
to that host and UDP port **8888**. Its endpoint is independent of the existing
`opto_2p_listener` settings. Update the raster host if the microscope address
changes. The Python client's network fallback uses `raster_listener` and
`raster_port` in bvGUI.ini. BonVision/physical TTL wiring is configured separately.

```json
{"action":"raster_stimulus","request_id":"trial-42","schema_name":"Raster commissioning test","pattern_name":"checkerboard_100","duration_s":2.5,"external_trigger":false}
```

With `external_trigger: false`, both saved external terminals and the manual
Trigger-button simulator are disabled: playback starts at the next eligible
volume after PREP/ARM. With `true`, supply `external_arm_source` or save a
physical terminal in the design; the controller waits for that TTL and the
next volume. A missing physical terminal returns an error. Incoming requests
never select a hardware terminal automatically.

Both bvGUI clients send this request after resource preload, wait for the
matching `ready` reply before starting the trial, poll `raster_status` for
completion, and send `raster_stop` on cleanup/abort. Polling does not trigger
playback; the configured hardware routes do. Trigger timeout bounds the wait
if a physical edge never arrives. An idle/aborted output is not reported as
successful completion. Request IDs correlate responses; do not retry timed-out
stimulus requests automatically.

Status and stop requests are:

```json
{"action":"raster_status"}
{"action":"raster_stop"}
```

The dedicated port replies from the same endpoint, including when a client
uses a connected UDP socket. The standard path listener on 1813 also accepts
these JSON requests. Unknown schemas/patterns, invalid durations, and requests
while already armed return errors without replacing active output.

### Legacy requests

Both MATLAB and Python bvGUI implementations already send the enabled `opto`
feature's `opto_command` as a UTF-8 string to port **8888**. Point that endpoint
at this computer. The supplied INI enables a second listener on 8888 alongside
the existing acquisition/control listener on **1813**. No bvGUI code changes
are needed when its existing target address already points at this machine.

For example:

```text
100,2.5,50,0.5
```

requests **2.5 seconds**, using the saved selected raster design. Other numbers
are validated as finite numeric fields but currently do not change power,
frequency, delay or duty cycle. Empty, malformed, nonfinite and nonpositive
durations return an error without preparing stimulation.

The standard path listener also accepts:

```json
{"action":"opto_stimulus","opto_command":"100,2.5,50,0.5","request_id":"trial-42"}
```

JSON replies carry `status: ready` after PREP/ARM succeeds, the parsed
`duration_s`, controller status and the request ID. `ready` means armed, not
completed. Errors carry `status: error` and an explanation. The raw bvGUI
sender does not wait for readiness; waveform generation therefore adds
software latency before playback begins at an eligible volume. It does not
provide the pre-armed physical-onset timing of the SLM trial protocol.

UDP requests disable the manual Trigger-button simulator, so the UDP packet
itself requests playback. Raw legacy strings retain a saved physical terminal.
JSON requests use `external_trigger` (default false) to explicitly override
that choice. Requests while already
armed/running are rejected rather than replacing active output. There is no
automatic retry or request queue. Use STOP to cancel before a new request.

## Timing limits and validation

The production builder supports full-field, bidirectional **512 × 512** scans.
Volumes may have one frame or at least four; the existing divider rejects two
and three. The first volume is intentionally skipped in multi-plane mode.
Changing scan geometry requires recapturing/reviewing the design and resetting
the divider while idle. Custom masks include flyback slots in the controller's
frames-per-volume indexing; select actual imaging planes when drawing.

The resonant sample clock and existing DAQ assignments are preserved. The
record length is the requested duration rounded up by at most one resonant
tick, rather than a whole final volume. Skipped volumes remain low inside that
duration. Sample timing has roughly 1 µs resolution at the commissioned rate.
The final low guard is included in the requested duration; requests shorter
than that guard can contain no illuminated ticks. Restart MATLAB after updating
the controller class: an already-loaded legacy object retains its old duration
behavior until replaced in a fresh session.
The ending guard may truncate the final plane. Negative offsets are clipped
inside each stimulated volume, preventing a leading tick from illuminating
the preceding skipped volume. Optical spatial alignment still requires
measurement; the GUI's ideal mask is not calibration evidence.

Python tests exercise parsing, saved libraries, custom-mask geometry, the Qt
tab, raw and JSON UDP, and authenticated workspace transport. The MATLAB
offline test uses synthetic scan timing to compare custom masks against named
patterns, verify alternating volumes and ending guards, and reject incompatible
mask geometry. Neither test starts a physical DAQ task:

```powershell
.venv\Scripts\python.exe -m pytest -q tests
& 'C:\Program Files\MATLAB\R2019b\bin\matlab.exe' -batch "run('C:\Code\2P_opto_tools-raster\tests\test_raster_waveform.m')"
```

Physical DAQ, network routing from the bvGUI computer, emitted TTL and optical
alignment need verification on the microscope before experimental use.
