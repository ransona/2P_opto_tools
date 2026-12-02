"""Commission live raster playback through the running GUI's UDP API.

Temporarily zeros beam powers, disables logging and limits acquisition length.
Restores those settings after aborting the test Grab. Never enables PMTs.
"""
import argparse
import json
import math
import socket
import time
from pathlib import Path


def request(payload, port=1816, timeout=15):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.connect(("127.0.0.1", port))
        sock.send(json.dumps(payload).encode())
        result = json.loads(sock.recv(65535))
    if result.get("status") != "ready":
        raise RuntimeError(result)
    return result


def matlab(code):
    return request(dict(action="matlab_eval", path_name="Raster", command=code))["data"]["lines"]


def invoke(command, **kwargs):
    return request(dict(action="invoke", command=command, path_name="Raster", **kwargs))


def wait_state(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = request(dict(action="get_state"))["data"]
        raw = state["raster_schema"]["status"]
        try:
            value = json.loads(raw)
            if "error" in value:
                raise RuntimeError(value)
            if predicate(value):
                return value
        except json.JSONDecodeError:
            pass
        time.sleep(0.1)
    raise TimeoutError("GUI raster action did not reach expected state")


def status():
    return request(dict(action="raster_status"), port=8888)["raster"]


def wait_completed(timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = status()
        if value["completed"]:
            assert value["generatedSamples"] == value["expectedSamples"], value
            return value
        if value.get("lastError"):
            raise RuntimeError(value)
        time.sleep(0.1)
    raise TimeoutError("Raster waveform did not complete")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true", required=True, help="Run a live, zero-beam-power test acquisition")
    parser.parse_args()
    report = {}
    matlab("assert(strcmpi(hSI.acqState,'idle')); assert(~exist('optoGuiPlaybackBackup','var')); "
           "optoGuiPlaybackBackup=struct('powers',hSI.hBeams.powers,'loggingEnable',hSI.hChannels.loggingEnable,"
           "'numVolumes',hSI.hStackManager.numVolumes,'logFilePath',hSI.hScan2D.logFilePath,'logFileStem',hSI.hScan2D.logFileStem); "
           "hSI.hBeams.powers=zeros(size(hSI.hBeams.powers)); hSI.hChannels.loggingEnable=false; hSI.hStackManager.numVolumes=100;")
    try:
        # SI5.7 quantizes a zero request to LUT index 1 (reported as 0.1%).
        # Verify the zero nominal command as well as that minimum LUT value.
        report["beam_test"] = json.loads(matlab("disp(jsonencode(struct('nominal',hSI.hBeams.powersNominal,'reported',hSI.hBeams.powers)));")[0])
        assert all(value == 0 for value in report["beam_test"]["nominal"])
        assert all(value <= 0.1 for value in report["beam_test"]["reported"])
        invoke("acquire", exp_id="2026-12-02_01_RASTER_GUI_TEST")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = json.loads(matlab("disp(jsonencode(struct('state',hSI.acqState)));")[0])["state"]
            if state == "grab":
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("ScanImage Grab did not start")
        invoke("raster_capture")
        report["scan"] = wait_state(lambda s: "pixelsPerLine" in s)
        invoke("raster_prep")
        report["prep"] = wait_state(lambda s: s.get("prepared") and not s.get("armed"))
        invoke("raster_arm")
        report["arm"] = wait_state(lambda s: s.get("armed") and s.get("waitingForExternalSequence"))
        assert report["arm"]["generatedSamples"] == 0
        invoke("raster_trigger")
        report["manual_completed"] = wait_completed()
        expected = report["manual_completed"]["stimDurationS"]
        assert abs(report["manual_completed"]["windowDurationS"]-expected) <= 1/report["manual_completed"]["sampleRateHz"]
        print("Manual GUI PREP/ARM/TRIGGER completed with exact finite sample count", flush=True)
        report["named_ready"] = request(dict(action="raster_stimulus", request_id="live-gui-named-250ms",
            schema_name="Raster commissioning test", pattern_name="alternating_stripes", common_schema=True,
            external_trigger=False), port=8888)
        report["named_completed"] = wait_completed()
        assert report["named_completed"]["pattern"] == "stripes"
        assert not report["named_completed"]["externalArmSource"]
        assert abs(report["named_completed"]["windowDurationS"]-0.25) <= 1/report["named_completed"]["sampleRateHz"]
        print("Named UDP pattern completed for 0.25 seconds with external triggering disabled", flush=True)
    finally:
        try:
            request(dict(action="raster_stop"), port=8888)
            invoke("stop_acquisition")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if json.loads(matlab("disp(jsonencode(struct('state',hSI.acqState)));")[0])["state"] == "idle":
                    break
                time.sleep(0.2)
            report["restored"] = matlab("assert(strcmpi(hSI.acqState,'idle')); "
                "hSI.hBeams.powers=optoGuiPlaybackBackup.powers; hSI.hChannels.loggingEnable=optoGuiPlaybackBackup.loggingEnable; "
                "hSI.hStackManager.numVolumes=optoGuiPlaybackBackup.numVolumes; hSI.hScan2D.logFilePath=optoGuiPlaybackBackup.logFilePath; "
                "hSI.hScan2D.logFileStem=optoGuiPlaybackBackup.logFileStem; clear optoGuiPlaybackBackup; "
                "disp(jsonencode(struct('state',hSI.acqState,'powers',hSI.hBeams.powers,'numVolumes',hSI.hStackManager.numVolumes))); ")
        finally:
            output = Path(__file__).resolve().parents[1] / ".test-output" / "live_gui_playback.json"
            output.parent.mkdir(exist_ok=True)
            output.write_text(json.dumps(report, indent=2))
    print("LIVE_GUI_PLAYBACK_PASSED: scan idle and settings restored", flush=True)


if __name__ == "__main__":
    main()
