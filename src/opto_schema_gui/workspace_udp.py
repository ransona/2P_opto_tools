"""R2019b workspace access without a release-specific MATLAB Python engine.

Uses raster_stim's authenticated loopback evaluator. Never retries a command:
a timeout may mean that MATLAB executed it but its reply was lost.
"""
from __future__ import annotations

import socket
import subprocess
import time
from pathlib import Path

from .matlab_bridge import MatlabSessionCancelled, MatlabSessionError, matlab_string


class UdpWorkspace:
    def __init__(self, config):
        self.config = config
        self.process = None

    def queue_grab(self):
        token = Path(self.config.workspace_token_file).read_text().strip()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(f"{token} GRAB".encode("utf-8"),
                        ("127.0.0.1", self.config.workspace_event_port))
        return ["Grab requested through the MATLAB event listener (sent once)"]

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
            if self.process is not None and self.process.poll() is not None:
                raise MatlabSessionError("MATLAB exited during startup")
            try:
                self.eval(probe, 0.5)
                if existing:
                    self.eval(f"addpath(genpath({matlab_string(str(self.config.repo_matlab_path))})); "
                              f"cd({matlab_string(str(self.config.directory))});")
                return existing
            except MatlabSessionError:
                time.sleep(0.25)
        raise MatlabSessionError("Timed out waiting for ScanImage startup; MATLAB remains open")
