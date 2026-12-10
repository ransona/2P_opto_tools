"""Opt-in real ScanImage Grabs and GUI PREP/ARM using plane-labelled masks.

Run only on the rig: --run --laser2-power 3. Restores acquisition settings;
leaves the GUI/MATLAB open and retains TIFFs, test schemas and a report.
"""
import argparse
import json
import socket
import time
from datetime import datetime
from pathlib import Path

from opto_schema_gui.raster import RasterDesign
from opto_schema_gui.raster_schema import RasterSchema, RasterStimulus, save_raster_schema

PATH_NAME = 'Raster'


def request(action, **values):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(75)
        sock.sendto(json.dumps(dict(action=action, **values)).encode(), ("127.0.0.1", 1816))
        reply = json.loads(sock.recv(65535))
    if reply.get("status") != "ready":
        raise RuntimeError(reply)
    return reply["data"]


def matlab(code):
    return request("matlab_eval", path_name=PATH_NAME, command=code)["lines"]


def query(expression):
    # Read-only polling uses the same workspace listener directly, so it
    # neither floods the GUI log nor waits on the GUI's acquisition lock.
    token = Path('C:/temp/mlkey.txt').read_text().strip()
    code = "disp(['DIVIDER_TEST_JSON ' jsonencode(" + expression + ")]);"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(8)
        sock.sendto((token + ' ' + code).encode(), ('127.0.0.1', 5010))
        reply = sock.recv(65535).decode()
    if not reply.startswith('OK '):
        raise RuntimeError(reply)
    lines = reply[3:].splitlines()
    return json.loads(next(line.split(" ", 1)[1] for line in lines if line.startswith("DIVIDER_TEST_JSON ")))


def invoke(command, **values):
    return request("invoke", command=command, path_name=PATH_NAME, **values)


def wait(predicate, label, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = query("struct('state',hSI.acqState,'raster',photoStimVolumeController.status())")
        if value["raster"].get("lastError"):
            raise RuntimeError(value)
        if predicate(value):
            return value
        time.sleep(0.25)
    raise TimeoutError(f"{label}: {value}")


def main():
    global PATH_NAME
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", required=True)
    parser.add_argument("--laser2-power", type=float, default=0)
    parser.add_argument("--planes", default="2,3,5")
    parser.add_argument("--path-name", default='Raster')
    args = parser.parse_args()
    PATH_NAME = args.path_name
    if not 0 <= args.laser2_power <= 100:
        raise ValueError("Laser power must be in [0,100]")
    planes = [int(n) for n in args.planes.split(",")]
    if not planes or any(n < 1 for n in planes):
        raise ValueError("Use positive plane counts")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output = Path("V:/temp/raster_scan_calib") / ("volume_divider_" + stamp)
    output.mkdir(parents=True, exist_ok=False)
    report = {"output": str(output), "laser2_power_pct": args.laser2_power, "runs": []}
    matlab("assert(strcmpi(hSI.acqState,'idle')); assert(~exist('volumeDividerLiveBackup','var')); "
           "assert(hSI.hStackManager.enable && hSI.hStackManager.isFastZ); "
           "assert(hSI.hFastZ.numDiscardFlybackFrames==0); "
           "global photoStimVolumeController; photoStimResetVolumeCounter(hSI); "
           "volumeDividerLiveBackup=struct('numSlices',hSI.hStackManager.numSlices,"
           "'numVolumes',hSI.hStackManager.numVolumes,'powers',hSI.hBeams.powers,"
           "'channelSave',hSI.hChannels.channelSave,'loggingEnable',hSI.hChannels.loggingEnable,"
           "'logFilePath',hSI.hScan2D.logFilePath,'logFileStem',hSI.hScan2D.logFileStem,"
           "'outputMode',photoStimVolumeController.outputMode);")
    try:
        matlab("photoStimVolumeController.stop(); photoStimVolumeController.setOutputMode('stimulation'); "
               "hSI.hBeams.powers=zeros(size(hSI.hBeams.powers)); "
               "hSI.hChannels.channelSave=double(1); hSI.hStackManager.numVolumes=200;")
        for n in planes:
            matlab(f"assert(strcmpi(hSI.acqState,'idle')); hSI.hStackManager.numSlices={n}; "
                   f"assert(hSI.hStackManager.numFramesPerVolumeWithFlyback=={n});")
            scan = query("capturePhotoStimVolumeTiming(hSI)")
            width, height = scan["pixelsPerLine"], scan["linesPerFrame"]
            # Distinct horizontal positions identify which volume plane played.
            centers = [width * (0.2 + 0.6 * p / max(1, n - 1)) for p in range(n)]
            rectangles = [[round(x - width * .06), 0, round(x + width * .06), height, p + 1]
                          for p, x in enumerate(centers)]
            design = RasterDesign(pattern="custom", rectangles=rectangles,
                                  external_trigger_enabled=False, laser1_power_pct=0,
                                  laser2_power_pct=args.laser2_power)
            schema = RasterSchema(name=f"Divider test {stamp} N{n}", mouse_id="TEST",
                                  scan_config=scan, selected_pattern="plane_labels",
                                  patterns={"plane_labels": RasterStimulus(2.0, design)})
            schema_path = output / f"schema_N{n}.yaml"
            save_raster_schema(schema_path, schema)
            invoke("raster_open_schema", schema_path=str(schema_path))
            # Use the normal GUI acquisition path, including event-driven GRAB
            # and its idle counter reset. Data follows the configured expID root.
            exp_id = f"{datetime.now():%Y-%m-%d}_{n:02d}_DIVIDER_TEST_{stamp}"
            run = {"n": n, "expected_centers_px": centers, "schema": str(schema_path), "exp_id": exp_id}
            report["runs"].append(run)
            invoke("acquire", exp_id=exp_id)
            run["started"] = wait(lambda v: v["state"] == "grab" and v["raster"]["volumeCount"] >= 3,
                                  "Grab start")
            run["log_path"] = query("hSI.hScan2D.logFilePath")
            invoke("raster_prep")
            run["prepared"] = wait(lambda v: v["raster"]["prepared"], "PREP")
            run["prepared_powers"] = query("hSI.hBeams.powers")
            invoke("raster_arm")
            run["completed"] = wait(lambda v: v["raster"]["completed"], "playback completion")
            status = run["completed"]["raster"]
            assert status["generatedSamples"] == status["expectedSamples"]
            assert status["dividerPlanes"] == n
            assert status["volumeDividerMode"] == ("frame_clock" if n == 1 else "terminal_count_pulse")
            invoke("stop_acquisition")
            wait(lambda v: v["state"] == "idle", "Grab stop")
            run["restored_pattern_powers"] = query("hSI.hBeams.powers")
            print(f"N={n}: GUI playback completed, {status['generatedSamples']} samples; "
                  f"PREP powers={run['prepared_powers']}; TIFFs={run['log_path']}", flush=True)
            (output / "report.json").write_text(json.dumps(report, indent=2))
    except Exception as exc:
        report["error"] = str(exc)
        raise
    finally:
        matlab("photoStimVolumeController.stop(); hSI.hMotors.stop(); "
               "if ~strcmpi(hSI.acqState,'idle'), hSI.abort(); end; "
               "if hSI.hScan2D.active || hSI.hStackManager.active || hSI.hChannels.active, hSI.zzzShutdown(false,false); end; "
               "assert(strcmpi(hSI.acqState,'idle') && ~hSI.hScan2D.active && ~hSI.hStackManager.active && ~hSI.hChannels.active,'Acquisition cleanup failed'); "
               "hSI.hStackManager.numSlices=volumeDividerLiveBackup.numSlices; "
               "hSI.hStackManager.numVolumes=volumeDividerLiveBackup.numVolumes; "
               "hSI.hChannels.channelSave=volumeDividerLiveBackup.channelSave; "
               "hSI.hChannels.loggingEnable=volumeDividerLiveBackup.loggingEnable; "
               "hSI.hScan2D.logFilePath=volumeDividerLiveBackup.logFilePath; "
               "hSI.hScan2D.logFileStem=volumeDividerLiveBackup.logFileStem; "
               "photoStimVolumeController.setOutputMode(volumeDividerLiveBackup.outputMode); "
               "hSI.hBeams.powers=volumeDividerLiveBackup.powers; "
               "photoStimVolumeController.resetVolumeCounter(); clear volumeDividerLiveBackup;")
        report["restored"] = True
        (output / "report.json").write_text(json.dumps(report, indent=2))
    print(f"LIVE GUI VOLUME DIVIDER PASS: {output}", flush=True)


if __name__ == "__main__":
    main()
