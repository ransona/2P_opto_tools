"""R2019b workspace access without a release-specific MATLAB Python engine.

Uses raster_stim's authenticated loopback evaluator. Never retries a command:
a timeout may mean that MATLAB executed it but its reply was lost.
"""
from __future__ import annotations

import socket
import os
import json
import subprocess
import time
from pathlib import Path

from .matlab_bridge import MatlabSessionCancelled, MatlabSessionError, matlab_string


class UdpWorkspace:
    def __init__(self, config):
        self.config = config
        self.process = None

    def queue_grab(self, allow_armed_raster: bool = False):
        token = Path(self.config.workspace_token_file).read_text().strip()
        raster = getattr(self.config, "raster_enabled", False)
        if raster:
            self.eval("optoGuiGrabStartReturned=false; optoGuiRasterCounterReset=false;")
            # A previous Grab can leave the persistent raster volume divider
            # aligned to an old frame. Reset it immediately before starting a
            # new Grab when the controller already exists. Do not construct a
            # controller here: ordinary imaging Grabs must remain independent
            # of Raster stimulation.
            if allow_armed_raster:
                command = "NOWAIT hSI.startGrab; optoGuiGrabStartReturned=true;"
            else:
                command = (
                "NOWAIT if exist('photoStimVolumeController','var') && "
                "~isempty(photoStimVolumeController) && "
                "isvalid(photoStimVolumeController), "
                "assert(~photoStimVolumeController.armed, "
                "'Stop raster stimulation before starting a new Grab.'); "
                "photoStimVolumeController.resetVolumeCounter(); "
                "optoGuiRasterCounterReset=true; end; "
                "hSI.startGrab; optoGuiGrabStartReturned=true;"
                )
        else:
            command = "GRAB"
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(f"{token} {command}".encode("utf-8"),
                        ("127.0.0.1", self.config.workspace_event_port))
        if raster:
            # acqState changes to Grab before ScanImage finishes starting its
            # scanner/tasks. Wait for startGrab to return and one aligned
            # volume edge before bvGUI receives READY or raster PREP runs.
            deadline = time.monotonic() + self.config.command_timeout_s
            code = ("optoGrabEventState=grabListener.status(); "
                    "global photoStimVolumeController; optoGrabCounterState=photoStimVolumeController.status(); "
                    "disp(['GUI_GRAB ' jsonencode(struct('returned',optoGuiGrabStartReturned,"
                    "'counterReset',optoGuiRasterCounterReset,'state',hSI.acqState,"
                    "'count',optoGrabCounterState.volumeCount,'error',optoGrabEventState.lastError))]);")
            while time.monotonic() < deadline:
                try:
                    lines = self.eval(code, min(2, max(0.1, deadline-time.monotonic())))
                except MatlabSessionError as exc:
                    if "did not reply" not in str(exc):
                        raise
                    continue
                for line in lines:
                    if not line.startswith("GUI_GRAB "):
                        continue
                    state = json.loads(line[len("GUI_GRAB "):])
                    if state["error"]:
                        raise MatlabSessionError(state["error"])
                    if state["returned"] and state["state"].lower() == "grab" and state["count"] >= 1:
                        detail = "ScanImage Grab started; aligned volume clock confirmed"
                        if state.get("counterReset"):
                            detail += "; raster volume counter reset"
                        return [detail]
                    if state["returned"] and state["state"].lower() == "idle":
                        raise MatlabSessionError("Grab ended before an aligned volume clock was confirmed")
                time.sleep(0.05)
            raise MatlabSessionError("Grab start/volume clock was not confirmed; acquisition command was not retried")
        return ["Grab requested through the MATLAB event listener (sent once)"]

    def exit_and_wait(self, timeout_s=20):
        lines = self.eval("assert(strcmpi(hSI.acqState,'idle'),'Stop acquisition before restarting MATLAB'); "
                  "global photoStimVolumeController; "
                  "if ~isempty(photoStimVolumeController), photoStimVolumeController.shutdown(); end; "
                  "fprintf('MATLAB_PROCESS_ID %d\\n',feature('getpid'));")
        pid = next((int(line.split()[-1]) for line in lines if line.startswith("MATLAB_PROCESS_ID ")), None)
        handle = None
        if os.name == "nt" and pid is not None:
            import ctypes
            kernel = ctypes.windll.kernel32
            kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            handle = kernel.OpenProcess(0x100001, False, pid)
            if not handle:
                raise MatlabSessionError("Could not monitor MATLAB process shutdown")
        token = Path(self.config.workspace_token_file).read_text().strip()
        # Exiting inside the .NET receive callback can deadlock MATLAB's
        # shutdown while it waits for that very callback to return. Queue the
        # exit on the desktop instead, then let the receive callback unwind.
        exit_code = ("try closePhotoStimGui(); catch; end; "
                     "try grabListener.stop(); catch; end; exit('force');")
        code = ("NOWAIT javaMethod('consoleEval','com.mathworks.mlservices.MLExecuteServices',"
                + matlab_string(exit_code) + ");")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(f"{token} {code}".encode(), ("127.0.0.1", self.config.workspace_event_port))
        deadline = time.monotonic() + timeout_s
        try:
            while time.monotonic() < deadline:
                free = True
                for port in (self.config.workspace_port, self.config.workspace_event_port):
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                        try:
                            probe.bind(("127.0.0.1", port))
                        except OSError:
                            free = False
                process_exited = handle is None or kernel.WaitForSingleObject(handle, 0) == 0
                if free and process_exited:
                    return False
                time.sleep(0.25)
            if handle:
                # This is an explicit GUI restart, with idle state verified
                # and raster tasks shut down before the exit request. Some
                # R2019b desktop/timer combinations hang during teardown.
                # Terminate only the exact MATLAB process we queried, then
                # wait for its handle before permitting a replacement.
                if not kernel.TerminateProcess(handle, 1) or kernel.WaitForSingleObject(handle, 10000) != 0:
                    raise MatlabSessionError("Could not finish shutting down the old MATLAB process")
                return True
        finally:
            if handle:
                kernel.CloseHandle(handle)
        raise MatlabSessionError("MATLAB did not close; a second session was not launched")

    def eval(self, command: str, timeout_s: float = 30.0) -> list[str]:
        try:
            token = Path(self.config.workspace_token_file).read_text().strip()
        except OSError as exc:
            raise MatlabSessionError("MATLAB workspace token is unavailable") from exc
        payload = f"{token} {command}".encode("utf-8")
        if len(payload) > 60000:
            raise MatlabSessionError("Workspace command exceeds the UDP payload limit")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(("127.0.0.1", self.config.workspace_port))
            sock.send(payload)
            try:
                reply = sock.recv(65535).decode("utf-8")
            except OSError as exc:
                raise MatlabSessionError("MATLAB workspace did not reply; command was not retried") from exc
        if not reply.startswith("OK "):
            raise MatlabSessionError(reply)
        return reply[3:].strip().splitlines()

    def start(self, startup_command, status_callback=None, cancel_event=None) -> bool:
        probe = (
            f"assert(exist({matlab_string(self.config.hsi_variable)},'var') == 1); "
            f"assert(isvalid({self.config.hsi_variable})); "
            f"assert(isfinite({self.config.hsi_variable}.hRoiManager.scanFramePeriod)); "
            "disp('WORKSPACE_READY');"
        )
        if self.config.raster_enabled:
            probe = ("if exist('optoRasterReady','var'), assert(optoRasterReady); end; " + probe)
        try:
            self.eval(probe, 0.5)
            self.eval(f"addpath(genpath({matlab_string(str(self.config.repo_matlab_path))})); "
                      f"cd({matlab_string(str(self.config.directory))});")
            return True
        except MatlabSessionError:
            pass
        # A responding listener may still be starting ScanImage. Never launch
        # another hardware session merely because hSI is not ready yet.
        existing = False
        try:
            self.eval("disp('WORKSPACE_ALIVE');", 0.5)
            existing = True
        except MatlabSessionError:
            pass
        if cancel_event is not None and cancel_event.is_set():
            raise MatlabSessionCancelled("MATLAB connection cancelled")
        if status_callback:
            status_callback("Launching MATLAB with the R2019b workspace listener")
        if not existing:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe_socket:
                try:
                    probe_socket.bind(("127.0.0.1", self.config.workspace_port))
                except OSError as exc:
                    raise MatlabSessionError(
                        "The MATLAB workspace listener port is occupied but did not reply. "
                        "Check the existing MATLAB session before launching another."
                    ) from exc
            self.process = subprocess.Popen(
                [self.config.matlab_executable, *self.config.matlab_flags, "-r", startup_command],
                cwd=self.config.directory,
            )
        deadline = time.monotonic() + self.config.startup_timeout_s
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise MatlabSessionCancelled("MATLAB connection cancelled; MATLAB remains open")
            if self.process is not None and self.process.poll() not in (None, 0):
                raise MatlabSessionError("MATLAB launcher failed during startup")
            try:
                self.eval(probe, 0.5)
                if existing:
                    self.eval(f"addpath(genpath({matlab_string(str(self.config.repo_matlab_path))})); "
                              f"cd({matlab_string(str(self.config.directory))});")
                return existing
            except MatlabSessionError:
                time.sleep(0.25)
        raise MatlabSessionError("Timed out waiting for ScanImage startup; MATLAB remains open")
