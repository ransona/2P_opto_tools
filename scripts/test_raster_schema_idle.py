"""Live PREP/ARM/Trigger handshake while ScanImage stays idle; never starts Grab.

Requires an existing idle raster MATLAB session and leaves its optical settings
and persistent volume counter unchanged. No waveform samples should be emitted.
"""
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from opto_schema_gui.matlab_bridge import matlab_string
from opto_schema_gui.raster import raster_command, raster_result
from opto_schema_gui.raster_schema import load_raster_schema, save_raster_schema
from opto_schema_gui.workspace_udp import UdpWorkspace


def main():
    root = Path(__file__).resolve().parents[1]
    output = root / ".test-output"
    output.mkdir(exist_ok=True)
    workspace = UdpWorkspace(SimpleNamespace(workspace_token_file=r"C:\temp\mlkey.txt", workspace_port=5010))
    def state():
        lines = workspace.eval("global hSI photoStimVolumeController; "
            "assert(strcmpi(hSI.acqState,'idle'),'Test requires idle ScanImage'); "
            "assert(~isempty(photoStimVolumeController),'Existing raster controller required'); "
            "disp(['RASTER_JSON ' jsonencode(struct('powers',hSI.hBeams.powers,'acqState',hSI.acqState,"
            "'controller',photoStimVolumeController.status()))]);")
        return raster_result(lines)
    initial = state()
    assert not initial["controller"]["prepared"] and not initial["controller"]["armed"], "Existing stimulation must be stopped before this test"
    assert initial["controller"]["outputMode"] == "stimulation", "Test requires stimulation output mode"
    results = {"initial": initial, "mode": "idle handshake; no Grab or emitted waveform"}
    changed = False
    workspace.eval("assert(~exist('optoRasterSchemaTestOriginalPath','var')); optoRasterSchemaTestOriginalPath=path; "
                   f"addpath({matlab_string(str(root / 'matlab' / 'raster'))});")
    try:
        capture = raster_result(workspace.eval(raster_command("capture")))
        schema = load_raster_schema(root / "examples" / "raster_test_schema.yaml")
        stimulus = schema.patterns[schema.selected_pattern]
        schema.scan_config = capture
        schema.offset_us = initial["controller"]["frameStartOffsetS"] * 1e6
        schema.aom_delay_us = initial["controller"]["aomOpticalDelayS"] * 1e6
        stimulus.design.guard_ms = initial["controller"]["offGuardS"] * 1000
        stimulus.design.simulate_external_ttl = True
        stimulus.design.external_trigger_enabled = True
        save_raster_schema(output / "live_test.raster.yaml", schema)
        stimulus = schema.effective_stimulus()
        for action in ("prep", "arm", "trigger", "stop"):
            state()
            changed = True
            command = raster_command(action, stimulus.design if action == "prep" else None, stimulus.duration_s)
            result = raster_result(workspace.eval("assert(strcmpi(hSI.acqState,'idle')); " + command, 60))
            results[action] = result
            if action == "prep":
                assert result["prepared"] and not result["armed"]
            if action == "arm":
                assert result["armed"] and result["waitingForExternalSequence"]
            if action == "trigger":
                assert result["armed"] and result["simulatedTTLSent"] and result["generatedSamples"] == 0
                time.sleep(0.1)
            if action == "stop":
                assert not result["armed"] and result["generatedSamples"] == 0
        final = state()
        assert final["powers"] == initial["powers"]
        assert final["controller"]["counterRunning"] == initial["controller"]["counterRunning"]
        results["final"] = final
    finally:
        if changed:
            workspace.eval(raster_command("stop"))
        workspace.eval("path(optoRasterSchemaTestOriginalPath); clear optoRasterSchemaTestOriginalPath;")
    (output / "live_schema_test.json").write_text(json.dumps(results, indent=2))
    print("LIVE_IDLE_PREP_ARM_TRIGGER_PASSED: prepared, armed, TTL sent, zero generated samples, stopped; beam powers preserved")


if __name__ == "__main__":
    main()
