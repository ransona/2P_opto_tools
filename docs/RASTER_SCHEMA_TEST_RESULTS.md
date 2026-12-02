# Raster schema integration checks — 2026-12-02

## Schema and Qt designer

37 Python tests passed, including:

- Dedicated `schema_type: raster_stim` YAML round trip and rejection by the SLM loader.
- Opening the three-pattern commissioning schema and saving a duration override.
- Actual Qt PREP, ARM, TRIGGER and STOP button callbacks, state transitions,
  rejected out-of-order commands and duplicate triggers.
- External-trigger checkbox disabling the saved gate.
- Named schema/pattern selection, duration override, external TTL on/off,
  status and stop over real loopback UDP sockets. Connected sockets verify
  that the raster port replies from the request endpoint.
- A complete Python bvGUI trial through the actual Qt raster server with
  simulated ScanImage/BonVision, including ready, completion, cleanup and
  exported trial artifacts. No opto_2p handler is called.

The commissioning schema is `examples/raster_test_schema.yaml`; an installed
copy is included in the example machine configuration's `raster_schemas` folder.

## MATLAB waveform and bvGUI client

R2019b offline waveform tests passed: preset/custom-mask equivalence, skipped
volume blanking, ending guard, geometry rejection and finite record duration
to within one resonant tick. Syntax checks cover all raster helpers and the
machine scripts.

Seven bvGUI raster tests passed. These include the separate feature catalog,
request validation and an R2019b MATLAB UDP client sending start/status/stop
with both external-trigger settings to a loopback mock. The MATLAB bvGUI class
also passed its syntax check. The existing opto_2p GUI was not operated.

## Live idle handshake

`scripts/test_raster_schema_idle.py` passed against the already-running MATLAB
workspace on this microscope. It captured live scan geometry into a raster
schema, preserved the existing timing calibration, performed PREP → ARM →
Trigger → STOP and verified:

- Prepared and armed states were returned correctly.
- The counter-generated test TTL was sent.
- Generated waveform samples remained zero throughout, because ScanImage was idle.
- Beam power settings and the running persistent volume counter were preserved.
- The MATLAB search path was restored afterward.

This check used the existing live controller object. Restart MATLAB to load
the updated controller before relying on the new finite-duration behavior.
No Grab, physical external-input test, emitted waveform or optical-output test
was performed. Detailed local results are in `.test-output/live_schema_test.json`.

## Existing opto_2p check

Compared the bvGUI working tree with its original checkout: ten existing
opto/SLM functions are AST-identical, and all four existing `opto`/`opto_2p`
feature-definition MAT files are byte-identical. The raster work adds the
separate `opto_raster` feature and independent endpoint settings.
