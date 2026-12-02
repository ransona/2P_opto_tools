"""Exercise the real Qt tab and listener through UDP, using simulated MATLAB."""
import json
import os
import shutil
import socket
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QFont, QFontDatabase

from opto_schema_gui import matlab_bridge
from opto_schema_gui.models import ExperimentProject
from opto_schema_gui.raster_widget import RasterWidget
from opto_schema_gui.scanimage_control import PathRuntime, ScanImageControlWidget


def unused_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def receive(app, sock):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        app.processEvents()
        try:
            return json.loads(sock.recvfrom(65535)[0])
        except socket.timeout:
            pass
    raise AssertionError("UDP reply did not arrive")


@pytest.fixture
def gui(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    font = Path("C:/Windows/Fonts/segoeui.ttf")
    if font.exists():
        QFontDatabase.addApplicationFont(str(font))
        app.setFont(QFont("Segoe UI", 9))
    repo = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(matlab_bridge, "get_config_root_setting", lambda: repo / "examples" / "raster-configs")
    monkeypatch.setattr(ScanImageControlWidget, "_ensure_config_root_selected", lambda self: None)
    monkeypatch.setattr(ScanImageControlWidget, "_resource_monitor_worker", lambda self: None)
    monkeypatch.setattr(ScanImageControlWidget, "_initialize_diagnostic_log", lambda self: tmp_path / "diagnostic.log")
    monkeypatch.setattr(ScanImageControlWidget, "_initialize_resource_log", lambda self: tmp_path / "resource.log")
    control = ScanImageControlWidget(lambda: None, ExperimentProject)
    config = matlab_bridge.load_machine_config(repo, "scanimage-r2019b", "Raster")
    path = config.paths["Raster"]
    for script in ("start_script.m", "stop_script.m"):
        shutil.copyfile(path.directory / script, tmp_path / script)
    path.directory = tmp_path
    path.listener_host = "127.0.0.1"
    path.listener_port = unused_port()
    path.raster_listener_port = unused_port()
    control.machine_config = config
    control._runtimes = {"Raster": PathRuntime(path)}
    control.force_simulated_checkbox.setChecked(True)
    widget = RasterWidget(control)
    calls = []
    original = control.run_raster

    def run(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(control, "run_raster", run)
    yield app, control, widget, path, calls
    control.shutdown()
    widget.close()
    control.close()
    app.processEvents()


def test_tab_captures_design_saves_and_receives_bvgui_packet(gui, tmp_path):
    app, control, widget, path, calls = gui
    result = control.run_raster("Raster", "capture")
    assert result["simulated"]
    assert widget.design.scan["framesPerVolume"] == 5
    widget.plane.setValue(3)
    widget.draw_rectangle(SimpleNamespace(xdata=20, ydata=40), SimpleNamespace(xdata=100, ydata=150))
    widget.name.setText("Plane 3 rectangle")
    widget.save()
    saved = control.raster_library("Raster").selected()
    assert saved.pattern == "custom"
    assert saved.rectangles == [[20, 40, 100, 150, 3]]
    widget.resize(1200, 900)
    widget.show()
    app.processEvents()
    widget.grab().save(str(tmp_path / "raster-preview.png"))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.02)
        deadline = time.monotonic() + 2
        while control._runtimes["Raster"].raster_listener._socket is None and time.monotonic() < deadline:
            app.processEvents()
        sock.sendto(b"100,2.5,50,0.5", ("127.0.0.1", path.raster_listener_port))
        reply = receive(app, sock)
        assert reply["status"] == "ready"
        assert reply["duration_s"] == 2.5
        assert reply["raster"]["simulated"] is True
        assert calls[-1][0][2].rectangles == [[20, 40, 100, 150, 3]]
        sock.sendto(b"100,nan,50,0.5", ("127.0.0.1", path.raster_listener_port))
        assert receive(app, sock)["status"] == "error"


def test_json_udp_and_config_defaults(gui):
    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    assert path.workspace_transport == "udp"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.02)
        sock.sendto(json.dumps(dict(action="opto_stimulus", opto_command="99,0.25,10,1",
                                   request_id="trial-123")).encode(), ("127.0.0.1", path.listener_port))
        reply = receive(app, sock)
        assert reply["request_id"] == "trial-123"
        assert reply["duration_s"] == 0.25
        assert reply["raster"]["pattern"] == "checkerboard"


def test_simulated_experiment_starts_via_event_transport(gui):
    app, control, widget, path, calls = gui
    control._start_acquisition("Raster", "2026-12-02_01_TEST")
    assert control._runtimes["Raster"].status == "acquiring"
    assert control._runtimes["Raster"].session.simulated


def test_main_window_contains_raster_tab(gui, monkeypatch):
    from opto_schema_gui.app import MainWindow
    monkeypatch.setattr(MainWindow, "_start_gui_control_listener", lambda self: None)
    window = MainWindow()
    assert "Raster Stimulation" in [window.main_tabs.tabText(i) for i in range(window.main_tabs.count())]
    window.scanimage_control.shutdown()
    window.close()
