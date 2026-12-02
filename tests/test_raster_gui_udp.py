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
    assert "Stimulation Schema" in [window.main_tabs.tabText(i) for i in range(window.main_tabs.count())]
    assert window.schema_type_tabs.tabText(1) == "Raster schema"
    assert window.schema_type_tabs.widget(1) is window.raster_widget
    window.scanimage_control.shutdown()
    window.close()


def test_raster_schema_buttons_prep_arm_trigger(gui, tmp_path):
    from opto_schema_gui.raster_schema import load_raster_schema
    app, control, widget, path, calls = gui
    sample = Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    widget.open_schema(sample)
    assert widget.schema.selected_pattern == "checkerboard_100"
    assert widget.trigger_mode.currentText() == "Wait for Trigger button"
    widget.duration.setValue(0.5)
    saved = tmp_path / "test.raster.yaml"
    widget.save_schema(saved)
    assert load_raster_schema(saved).patterns["checkerboard_100"].duration_s == 0.5

    def click(action):
        widget.manual_buttons[action].click()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.processEvents()
            try:
                result = json.loads(widget.status.toPlainText())
                if result.get("action") == action or "error" in result:
                    assert "error" not in result, result
                    return result
            except json.JSONDecodeError:
                pass
            time.sleep(0.005)
        raise AssertionError(f"{action} did not finish")

    prep = click("prep")
    assert prep["prepared"] and not prep["armed"]
    arm = click("arm")
    assert arm["armed"] and arm["generatedSamples"] == 0
    trigger = click("trigger")
    assert trigger["simulatedTTLSent"] and trigger["generatedSamples"] == 0
    # Simulated volume edges complete the record after the trigger has arrived.
    control._runtimes["Raster"].status = "acquiring"
    finished = control.run_raster("Raster", "status")
    assert finished["completed"] and finished["generatedSamples"] == finished["expectedSamples"]
    assert not click("stop")["armed"]
    widget.resize(1200, 1000)
    widget.show()
    app.processEvents()
    widget.grab().save(str(tmp_path / "raster-schema.png"))


def test_named_schema_pattern_duration_and_trigger_override_udp(gui):
    app, control, widget, path, calls = gui
    sample = Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    widget.open_schema(sample)
    widget.save()
    control.run_raster("Raster", "capture")
    control._runtimes["Raster"].status = "acquiring"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.02)
        # Connected UDP sockets only accept replies from the request endpoint.
        sock.connect(("127.0.0.1", path.raster_listener_port))
        request = dict(action="raster_stimulus", schema_name="Raster commissioning test",
                       pattern_name="alternating_stripes", duration_s=0.25,
                       external_trigger=False, request_id="named-pattern")
        sock.send(json.dumps(request).encode())
        reply = receive(app, sock)
        assert reply["status"] == "ready", reply
        assert reply["pattern_name"] == "alternating_stripes"
        assert reply["raster"]["pattern"] == "stripes"
        assert reply["duration_s"] == 0.25
        assert reply["raster"]["completed"]
        sock.send(json.dumps(dict(action="raster_status")).encode())
        assert receive(app, sock)["idle"]
        request.update(external_trigger=True, external_arm_source="/PXI1Slot4/PFI0")
        sock.send(json.dumps(request).encode())
        armed = receive(app, sock)
        assert armed["status"] == "ready" and armed["raster"]["armed"]
        assert armed["raster"]["externalArmSource"] == "/PXI1Slot4/PFI0"
        sock.send(json.dumps(dict(action="raster_stop")).encode())
        assert receive(app, sock)["idle"]


def test_external_trigger_checkbox_disables_saved_gate(gui):
    app, control, widget, path, calls = gui
    widget.new_schema()
    assert widget.external_enabled.isChecked()
    widget.external_enabled.setChecked(False)
    options = widget.edited_design().options()
    assert options["externalArmSource"] == "" and not options["simulateExternalTTL"]


def test_complete_bvgui_run_against_raster_gui(gui, tmp_path, monkeypatch):
    import sys
    bvgui_root = Path(__file__).resolve().parents[2] / "bvGUI-raster"
    if not bvgui_root.exists():
        pytest.skip("bvGUI checkout is not present for cross-app integration")
    monkeypatch.syspath_prepend(str(bvgui_root / "python"))
    from bvgui.config import load_machine_config
    from bvgui.models import FeatureInstance, Protocol, Stimulus
    from bvgui.runtime import ExperimentRunner
    import threading
    app, control, widget, path, calls = gui
    widget.open_schema(Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml")
    widget.save()
    control.run_raster("Raster", "capture")
    control._runtimes["Raster"].status = "acquiring"
    config = load_machine_config("ar-lab-tl1")
    config.local_save_root = tmp_path / "bvdata"
    config.local_save_root_raw = str(config.local_save_root)
    config.remote_save_root = str(tmp_path / "remote")
    config.python_exe = ""
    config.raster_listener = "127.0.0.1"
    config.raster_port = path.raster_listener_port
    runner = ExperimentRunner(config, [], lambda _: None)
    runner.bonvision_backend_mode = "simulated"
    runner.timeline_backend_mode = "simulated"
    def reject_slm(*args):
        raise AssertionError("Raster must never invoke opto_2p")
    monkeypatch.setattr(runner, "_start_opto_trial", reject_slm)
    protocol = Protocol(sequence_repeats="1", iti="0", randomize=False, stimuli=[Stimulus(features=[
        FeatureInstance(type="opto_raster", params=dict(enable="1", schema_name="Raster commissioning test",
            pattern_name="alternating_stripes", duration="0.05", external_trigger="0"))])])
    outcome = {}
    def run():
        try:
            outcome["artifacts"] = runner.run(protocol, "TEST", [], test_mode=True, pause_after_preload_s=0)
        except Exception as exc:
            outcome["error"] = exc
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    deadline = time.monotonic() + 10
    while worker.is_alive() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert not worker.is_alive(), "bvGUI did not finish"
    assert "error" not in outcome, outcome
    assert outcome["artifacts"].stim_mat_path.exists()
    assert [call[0][1] for call in calls] == ["capture", "stimulate", "status", "stop"]


def test_gui_restart_closes_session_before_launching_replacement(gui, monkeypatch):
    app, control, widget, path, calls = gui
    runtime = control._runtimes["Raster"]
    events = []
    runtime.session = SimpleNamespace(simulated=False, exit_and_wait=lambda: events.append("exit"),
                                      stop=lambda: events.append("disconnect"))
    monkeypatch.setattr(control, "_ensure_session", lambda *a, **k: runtime)
    monkeypatch.setattr(control, "_stop_listener", lambda *a: events.append("listeners"))
    monkeypatch.setattr(control, "_launch_path", lambda *a: events.append("launch"))
    control._restart_path("Raster")
    assert events == ["exit", "disconnect", "listeners", "launch"]
    assert runtime.session is None
