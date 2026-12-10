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
from PyQt6.QtWidgets import QApplication, QMessageBox
from PyQt6.QtGui import QFont, QFontDatabase

from opto_schema_gui import matlab_bridge
from opto_schema_gui import scanimage_control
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
    monkeypatch.setattr(
        matlab_bridge,
        "get_config_root_setting",
        lambda: repo / "examples" / "raster-configs",
    )
    monkeypatch.setattr(
        ScanImageControlWidget, "_ensure_config_root_selected", lambda self: None
    )
    monkeypatch.setattr(
        ScanImageControlWidget, "_resource_monitor_worker", lambda self: None
    )
    monkeypatch.setattr(
        scanimage_control,
        "load_raster_trigger_settings",
        lambda root: {"external_trigger": False, "external_arm_source": ""},
    )
    monkeypatch.setattr(
        ScanImageControlWidget,
        "_initialize_diagnostic_log",
        lambda self: tmp_path / "diagnostic.log",
    )
    monkeypatch.setattr(
        ScanImageControlWidget,
        "_initialize_resource_log",
        lambda self: tmp_path / "resource.log",
    )

    def warning(*args):
        raise AssertionError(str(args[-1]))

    monkeypatch.setattr(QMessageBox, "warning", warning)
    control = ScanImageControlWidget(lambda: None, ExperimentProject)
    control.save_root = tmp_path / "schemas"
    control.schema_root = control.save_root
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
    widget.draw_rectangle(
        SimpleNamespace(xdata=20, ydata=40), SimpleNamespace(xdata=100, ydata=150)
    )
    widget.name.setText("Plane 3 rectangle")
    widget.save()
    from opto_schema_gui.raster_schema import load_raster_schema

    saved = load_raster_schema(widget.schema_path).effective_stimulus().design
    assert saved.pattern == "custom"
    assert saved.rectangles == [[20, 40, 100, 150, 3]]
    widget.resize(1200, 900)
    widget.show()
    app.processEvents()
    widget.grab().save(str(tmp_path / "raster-preview.png"))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.02)
        deadline = time.monotonic() + 2
        while (
            control._runtimes["Raster"].raster_listener._socket is None
            and time.monotonic() < deadline
        ):
            app.processEvents()
        sock.sendto(
            json.dumps(
                dict(
                    action="raster_stimulus",
                    schema_name=widget.schema.name,
                    pattern_name=widget.schema.selected_pattern,
                    mouse_id="TEST",
                    common_schema=False,
                )
            ).encode(),
            ("127.0.0.1", path.raster_listener_port),
        )
        reply = receive(app, sock)
        assert reply["status"] == "ready"
        assert reply["duration_s"] == 1.0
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
        sock.sendto(
            json.dumps(
                dict(
                    action="opto_stimulus",
                    opto_command="99,0.25,10,1",
                    request_id="trial-123",
                )
            ).encode(),
            ("127.0.0.1", path.listener_port),
        )
        reply = receive(app, sock)
        assert reply["request_id"] == "trial-123"
        assert reply["status"] == "error"
        assert "duration" in reply["error"]


def test_simulated_experiment_starts_via_event_transport(gui, monkeypatch):
    app, control, widget, path, calls = gui
    runtime = control._ensure_session("Raster")
    startup = []
    monkeypatch.setattr(runtime.session, "eval", lambda command, **kwargs: startup.append(command) or [])
    monkeypatch.setattr(runtime.session, "queue_grab", lambda **kwargs: startup.append("grab"))
    control._start_acquisition("Raster", "2026-12-02_01_TEST", enable_logging=True)
    assert runtime.status == "acquiring"
    assert runtime.session.simulated
    assert len(startup) == 2 and startup[1] == "grab"
    command = startup[0]
    assert command.index("start_script.m") < command.index("hChannels.loggingEnable = true")
    assert "if isempty(hSI.hChannels.channelSave)" in command
    assert "hSI.hChannels.channelSave = hSI.hChannels.channelDisplay" in command


def test_main_window_contains_raster_tab(gui, monkeypatch):
    from opto_schema_gui.app import MainWindow

    monkeypatch.setattr(MainWindow, "_start_gui_control_listener", lambda self: None)
    window = MainWindow()
    assert "Stimulation Schema" in [
        window.main_tabs.tabText(i) for i in range(window.main_tabs.count())
    ]
    assert window.main_tabs.widget(1) is window.schema_splitter
    assert [window.main_tabs.tabText(i) for i in range(5)] == [
        "ScanImage Control",
        "Stimulation Schema",
        "Online activity",
        "Diagnostics",
        "Flatten Window",
    ]
    assert window.main_tabs.widget(5) is window.raster_widget
    window.scanimage_control.shutdown()
    window.close()


def test_force_reset_button_during_grab(gui):
    from PyQt6.QtWidgets import QPushButton
    from opto_schema_gui.raster import raster_command

    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    runtime = control._runtimes["Raster"]
    runtime.status = "acquiring"
    runtime.raster_simulation.state.update(prepared=True, armed=True, volumeCount=12)
    button = next(b for b in widget.findChildren(QPushButton)
                  if b.text() == "Force reset counter")
    button.click()
    deadline = time.monotonic() + 5
    while widget._busy and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert not widget._busy
    assert calls[-1][0][1] == "reset_force"
    result = json.loads(widget.status.toPlainText())
    assert result["counterResetDuringGrab"]
    assert result["forcedCounterResetCount"] == 1
    assert not result["armed"] and not result["prepared"]
    assert runtime.status == "acquiring"
    assert "optoRasterCommand('reset_force'" in raster_command("reset_force")


def test_raster_mode_popout_confirms_syncs_and_leaves_mode_on_close(gui, monkeypatch):
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QComboBox, QPushButton

    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    control._rebuild_path_tabs()
    state = control._raster_mode_controls["Raster"]

    def wait_for(predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        raise AssertionError("Mode UI did not settle")

    buttons = control._path_tabs["Raster"].tab.findChildren(QPushButton)
    next(b for b in buttons if b.text() == "Open mode switch").click()
    dialog = state.dialog
    assert dialog.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    wait_for(lambda: state.confirmed)
    assert state.mode == "stimulation"
    assert all(call[0][1] == "capture" for call in calls)
    state.open()
    assert state.dialog is dialog
    assert dialog.mode_buttons["stimulation"].isChecked()
    dialog.mode_buttons["imaging"].click()
    assert state.switching and not dialog.mode_buttons["imaging"].isEnabled()
    assert dialog.mode_buttons["stimulation"].isChecked()
    wait_for(lambda: not state.switching)
    assert state.mode == "imaging"
    assert dialog.mode_buttons["imaging"].isChecked()
    combo = next(c for c in control._path_tabs["Raster"].tab.findChildren(QComboBox)
                 if c.findData("stimulation") >= 0)
    assert combo.currentData() == "imaging"
    assert "continuously HIGH" in dialog.help_label.text()
    combo.setCurrentIndex(combo.findData("stimulation"))
    wait_for(lambda: not state.switching)
    assert state.mode == "stimulation"
    # Changes from other controls are also reflected by the shared result signal.
    control.run_raster("Raster", "imaging")
    assert state.mode == "imaging" and combo.currentData() == "imaging"

    def reject(name, mode):
        control.raster_result_ready.emit(name, mode, {"error": "Stop the prepared stimulation first"})

    monkeypatch.setattr(control, "_set_raster_output_mode", reject)
    dialog.mode_buttons["stimulation"].click()
    wait_for(lambda: not state.switching)
    assert state.mode == "imaging" and combo.currentData() == "imaging"
    assert dialog.mode_buttons["imaging"].isChecked()
    assert "Stop the prepared" in dialog.error_label.text()
    state.poll()
    wait_for(lambda: not state.polling)
    assert "Stop the prepared" in dialog.error_label.text()
    count = len(calls)
    dialog.close()
    assert not dialog.timer.isActive()
    assert state.mode == "imaging" and len(calls) == count
    state.open()
    wait_for(lambda: state.confirmed)
    assert state.dialog is dialog and state.mode == "imaging"


def test_raster_mode_poll_skips_busy_matlab_and_stale_results(gui):
    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    control._rebuild_path_tabs()
    state = control._raster_mode_controls["Raster"]
    runtime = control._runtimes["Raster"]
    with runtime.lock:
        assert control._read_raster_output_mode("Raster") is None
    state.result("Raster", "imaging", {"outputMode": "imaging"})
    state._polled(state.revision - 1, {"outputMode": "stimulation"})
    assert state.mode == "imaging"
    state._polled(state.revision, {"error": "MATLAB disconnected"})
    assert not state.confirmed and "disconnected" in state.error
    state.dialog = None
    state.open()
    deadline = time.monotonic() + 5
    while not state.confirmed and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert state.confirmed and state.mode == "stimulation"
    assert state.dialog.mode_buttons["stimulation"].isEnabled()


def test_combined_phase_plot_keeps_scanimage_and_raster_sources_separate(gui):
    import numpy as np
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from PyQt6.QtWidgets import QPushButton

    app, control, widget, path, calls = gui
    control._show_raster_daq_config("Raster", {})
    captions = [button.text() for button in control._raster_daq_dialog.findChildren(QPushButton)]
    assert captions.count("Plot phase offsets…") == 1
    assert "Plot saved zoom offsets…" not in captions
    assert "Plot ScanImage phase offsets…" not in captions
    control._show_raster_phase_offsets("Raster", {
        "internal": {"zooms": [1, 2], "phaseS": [-2e-6, -1.5e-6],
                     "currentZoom": 2, "currentPhaseS": -1.5e-6, "mode": "Nearest Neighbor"},
        "raster": [(1, -8e-6), (2, -9e-6)],
    })
    dialog = control._raster_phase_offsets_dialog
    upper, lower = dialog.findChild(FigureCanvasQTAgg).figure.axes
    np.testing.assert_allclose(upper.lines[0].get_ydata(), [-2, -1.5])
    np.testing.assert_allclose(lower.lines[0].get_ydata(), [-8, -9])
    dialog.close()
    control._show_raster_phase_offsets("Raster", {
        "internal": {"error": "MATLAB unavailable"}, "raster": [(2, -9e-6)],
    })
    dialog = control._raster_phase_offsets_dialog
    upper, lower = dialog.findChild(FigureCanvasQTAgg).figure.axes
    assert not upper.lines and upper.texts[0].get_text() == "MATLAB unavailable"
    np.testing.assert_allclose(lower.lines[0].get_ydata(), [-9])
    dialog.close()
    control._raster_daq_dialog.close()


def test_scanimage_phase_fit_previews_before_applying(gui, monkeypatch):
    from opto_schema_gui.raster_phase_fit import ScanImagePhaseFitDialog
    app, control, widget, path, calls = gui
    internal = dict(zooms=[1, 2, 3], phaseS=[-1e-6, -2e-6, -3e-6],
                    recorded=[True, True, True], sampleRateHz=80e6)
    dialog = ScanImagePhaseFitDialog(control, "Raster", internal)
    requests = []

    def apply(path, request):
        requests.append(request)
        control.raster_phase_fit_ready.emit(path, {"backupPath": "mock-backup.mat"})

    monkeypatch.setattr(control, "_apply_scanimage_phase_fit", apply)
    assert not dialog.apply_button.isEnabled()
    dialog.ranges[2].setValue(6)
    dialog.ranges[3].setValue(8)
    dialog.preview()
    assert not requests
    assert dialog.apply_button.isEnabled()
    assert "Zoom 8: -8.0000" in dialog.output.toPlainText()
    dialog.ranges[3].setValue(9)
    assert not dialog.apply_button.isEnabled()
    dialog.preview()
    dialog.apply_button.click()
    deadline = time.monotonic() + 5
    while dialog.busy and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert not dialog.busy and requests[0]["zooms"] == [6, 7, 8, 9]
    assert "mock-backup.mat" in dialog.output.toPlainText()
    dialog.close()


def test_gui_phase_record_save_restore_and_overlay(gui, monkeypatch):
    from contextlib import nullcontext
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from opto_schema_gui.scan_phase_records import load_record
    app, control, widget, path, calls = gui
    internal = dict(configFile=r'C:\SI\five.cfg', scannerName='ResScanner', scannerClass='ResScan',
        sampleRateHz=80e6, mode='Nearest Neighbor', mapVoltages=[1, 2], mapPhaseS=[-1e-6, -2e-6],
        zooms=[1, 2], phaseS=[-2e-6, -1e-6], lookupZooms=[1, 2], lookupVoltages=[2, 1],
        currentZoom=2, currentPhaseS=-1e-6)
    messages = []
    commands = []
    def evaluate(command, **kwargs):
        commands.append(command)
        return ['RASTER_PHASE_RECORD {"backupPath":"mock-backup.mat","entryCount":2}']
    fake = SimpleNamespace(session=SimpleNamespace(simulated=False, eval=evaluate),
        lock=nullcontext(), path_config=path)
    monkeypatch.setattr(control, '_ensure_session', lambda _: fake)
    monkeypatch.setattr(control, '_capture_scanimage_phase_offsets', lambda *args: internal)
    monkeypatch.setattr(control, '_read_raster_phase_offsets', lambda name, message='': messages.append(message))
    control._raster_phase_record_action('Raster', 'save', internal, None)
    record = load_record(path, internal)
    assert record is not None and not commands
    control._show_raster_phase_offsets('Raster', dict(internal=internal, raster=[], saved=record))
    dialog = control._raster_phase_offsets_dialog
    upper = dialog.findChild(FigureCanvasQTAgg).figure.axes[0]
    assert any(line.get_label() == 'GUI saved phase record' for line in upper.lines)
    control._raster_phase_record_action('Raster', 'restore', internal, record)
    assert 'restoreRasterPhaseRecord' in commands[-1]
    assert 'cfgSaveConfig' not in commands[-1]
    assert 'mock-backup.mat' in messages[-1]
    dialog.close()


def test_calibration_offset_feedback_is_immediate_and_in_microseconds():
    fmt = ScanImageControlWidget._format_raster_calibration_feedback
    measured = fmt(dict(stage='zoom_measured', zoom=4, detectedOffsetS=2e-6, correctionS=-2e-6))
    assert 'Zoom 4' in measured and '+2.000 µs' in measured and '-2.000 µs' in measured
    confirmed = fmt(dict(stage='zoom_confirmed', zoom=4, detectedOffsetS=.15e-6))
    assert 'residual' in confirmed and '+0.150 µs' in confirmed


def test_calibration_power_prompt_and_prepared_pattern(gui, monkeypatch):
    from PyQt6.QtWidgets import QInputDialog
    app, control, widget, path, calls = gui
    answers = iter([("", True), ("7.5", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: next(answers))
    powers = control._prompt_calibration_laser_powers(control)
    assert powers == (None, 7.5)
    control._prepare_raster_calibration("Raster", powers)
    design = calls[-1][0][2]
    assert design.laser1_power_pct is None and design.laser2_power_pct == 7.5
    assert control._raster_calibration_timing["Raster"]["calibrationLaserPowersPct"] == [None, 7.5]
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("", False))
    assert control._prompt_calibration_laser_powers(control) is None


def test_calibration_reports_scanimage_power_readback(gui, monkeypatch):
    from contextlib import nullcontext
    app, control, widget, path, calls = gui
    scan = dict(scanZoomFactor=2, frameStartOffsetS=-8e-6, clockPhaseCorrection={})
    def evaluate(command, **kwargs):
        if 'RASTER_CAL_TIMING' in command:
            assert 'hSI.hBeams.powers' in command
            return ['RASTER_CAL_TIMING ' + json.dumps(scan), 'RASTER_CAL_POWER [0.1,8]']
        if 'RASTER_CAL_SCAN' in command:
            return ['RASTER_CAL_SCAN ' + json.dumps(scan)]
        return []
    runtime = SimpleNamespace(session=SimpleNamespace(simulated=False, eval=evaluate),
                             lock=nullcontext(), path_config=path)
    monkeypatch.setattr(control, '_ensure_session', lambda _: runtime)
    monkeypatch.setattr(control, 'run_raster', lambda *args: dict(frameStartOffsetS=-8e-6, stimDurationS=5))
    control._prepare_raster_calibration('Raster', (0, 8))
    timing = control._raster_calibration_timing['Raster']
    assert timing['calibrationLaserPowersPct'] == [0, 8]
    assert timing['actualLaserPowersPct'] == [.1, 8]
    feedback = control._format_raster_calibration_feedback(dict(stage='prepared', status=timing))
    assert 'requested powers=[0, 8]%' in feedback and 'readback=[0.1, 8.0]%' in feedback


def test_abort_calibration_button_cancels_and_reenables_controls(gui):
    from PyQt6.QtWidgets import QPushButton
    from opto_schema_gui.matlab_bridge import MatlabSessionCancelled
    app, control, widget, path, calls = gui
    control._open_raster_calibration_dialog("Raster")
    dialog = control._raster_calibration_dialog
    buttons = dialog.findChildren(QPushButton)
    abort = next(b for b in buttons if b.text() == "Abort calibration")
    run = next(b for b in buttons if b.text() == "Run calibration at current zoom")
    assert not abort.isEnabled()
    with pytest.raises(MatlabSessionCancelled):
        with control._raster_calibration_workflow("Raster"):
            assert abort.isEnabled() and not run.isEnabled()
            abort.click()
            assert not abort.isEnabled()
            control._check_raster_calibration_cancelled("Raster")
    assert run.isEnabled() and not abort.isEnabled()
    assert "Raster" not in control._raster_calibration_cancel_events
    dialog.close()


def test_abort_zoom_range_does_not_run_confirmation_or_next_zoom(gui, monkeypatch, tmp_path):
    from opto_schema_gui.matlab_bridge import MatlabSessionCancelled
    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    runtime = control._runtimes["Raster"]
    monkeypatch.setattr(runtime.session, "eval", lambda *args, **kwargs: [])
    monkeypatch.setattr(control, "_wait_raster_calibration_idle", lambda _: None)
    monkeypatch.setattr(scanimage_control, "Path", lambda _: tmp_path)
    acquisitions = []
    def acquire(name, powers):
        acquisitions.append(powers)
        control._abort_raster_calibration(name)
        return "mock.tif", 1, 10, 1
    monkeypatch.setattr(control, "_acquire_raster_calibration_tif", acquire)
    with pytest.raises(MatlabSessionCancelled):
        control._run_raster_calibration_zoom_range("Raster", 1, 3, (None, 7.5))
    assert acquisitions == [(None, 7.5)]
    assert "Raster" not in control._raster_calibration_cancel_events


def test_hand_draw_fill_and_erase_respect_boundary(gui):
    import numpy as np
    from opto_schema_gui.raster_widget import HandDrawDialog

    mask = np.zeros((20, 20), dtype=bool)
    mask[4:16, 4] = mask[4:16, 15] = True
    mask[4, 4:16] = mask[15, 4:16] = True
    dialog = HandDrawDialog(mask)
    dialog.fill_button.setChecked(True)
    event = SimpleNamespace(button=1, inaxes=dialog.axes, xdata=10, ydata=10)
    dialog._press(event)
    assert dialog.mask[4:16, 4:16].all()
    assert not dialog.mask[:4].any()
    assert not dialog._pressed
    assert not mask[10, 10]  # Cancel must leave the caller's mask untouched.
    dialog.erase_button.setChecked(True)
    dialog._press(event)
    assert not dialog.mask.any()
    dialog.close()


def test_raster_schema_buttons_prep_arm_trigger(gui, tmp_path):
    from opto_schema_gui.raster_schema import load_raster_schema

    app, control, widget, path, calls = gui
    sample = (
        Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    )
    widget.open_schema(sample)
    assert widget.schema.selected_pattern == "checkerboard_100"
    assert widget.trigger_mode.currentText() == "Next volume on ARM"
    assert "trigger" not in widget.manual_buttons
    control.run_raster("Raster", "capture")
    widget.duration.setValue(0.5)
    widget.laser1_power.setText("0")
    widget.laser2_power.setText("25.5")
    saved = tmp_path / "test.raster.yaml"
    widget.save_schema(saved)
    assert load_raster_schema(saved).patterns["checkerboard_100"].duration_s == 0.5
    stored = load_raster_schema(saved).patterns["checkerboard_100"].design
    assert stored.laser1_power_pct == 0
    assert stored.laser2_power_pct == 25.5
    widget.move_pattern(1)
    assert widget.laser1_power.text() == ""
    assert widget.laser2_power.text() == ""
    widget.move_pattern(-1)
    assert widget.laser1_power.text() == "0"
    assert widget.laser2_power.text() == "25.5"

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
    # Simulated volume edges complete the record after the trigger has arrived.
    control._runtimes["Raster"].status = "acquiring"
    finished = control.run_raster("Raster", "status")
    assert (
        finished["completed"]
        and finished["generatedSamples"] == finished["expectedSamples"]
    )
    assert not click("stop")["armed"]
    pat = click("pat")
    assert pat["completed"]
    assert not click("stop")["armed"]
    widget.resize(1200, 1000)
    widget.show()
    app.processEvents()
    widget.grab().save(str(tmp_path / "raster-schema.png"))


def test_named_schema_pattern_duration_and_trigger_override_udp(gui):
    app, control, widget, path, calls = gui
    sample = (
        Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    )
    widget.open_schema(sample)
    control.run_raster("Raster", "capture")
    widget.save()
    control._runtimes["Raster"].status = "acquiring"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.02)
        # Connected UDP sockets only accept replies from the request endpoint.
        sock.connect(("127.0.0.1", path.raster_listener_port))
        request = dict(
            action="raster_stimulus",
            schema_name="Raster commissioning test",
            pattern_name="alternating_stripes",
            common_schema=True,
            external_trigger=False,
            request_id="named-pattern",
        )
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
        # UDP fields cannot override the opto GUI trigger settings.
        assert armed["status"] == "ready" and armed["raster"]["completed"]
        assert armed["raster"]["externalArmSource"] == ""
        sock.send(json.dumps(dict(action="raster_stop")).encode())
        assert receive(app, sock)["idle"]


def test_external_trigger_checkbox_disables_saved_gate(gui):
    app, control, widget, path, calls = gui
    widget.new_schema()
    widget.external.setText('/PXI1Slot4/PFI0')
    widget.external_enabled.setChecked(True)
    assert widget.edited_design().options()["externalArmSource"] == '/PXI1Slot4/PFI0'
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
    widget.open_schema(
        Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    )
    control.run_raster("Raster", "capture")
    widget.save()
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
    protocol = Protocol(
        sequence_repeats="1",
        iti="0",
        randomize=False,
        stimuli=[
            Stimulus(
                features=[
                    FeatureInstance(
                        type="opto_raster",
                        params=dict(
                            enable="1",
                            schema_name="Raster commissioning test",
                            pattern_name="alternating_stripes",
                            common_schema="true",
                        ),
                    )
                ]
            )
        ],
    )
    outcome = {}

    def run():
        try:
            outcome["artifacts"] = runner.run(
                protocol, "TEST", [], test_mode=True, pause_after_preload_s=0
            )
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
    runtime.session = SimpleNamespace(
        simulated=False,
        exit_and_wait=lambda: events.append("exit"),
        stop=lambda: events.append("disconnect"),
    )
    monkeypatch.setattr(control, "_ensure_session", lambda *a, **k: runtime)
    monkeypatch.setattr(
        control, "_stop_listener", lambda *a: events.append("listeners")
    )
    monkeypatch.setattr(control, "_launch_path", lambda *a: events.append("launch"))
    control._restart_path("Raster")
    assert events == ["exit", "disconnect", "listeners", "launch"]
    assert runtime.session is None


def test_pattern_arrows_preserve_unsaved_masks_durations_and_schema_timing(gui):
    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    widget.duration.setValue(0.25)
    widget.offset.setValue(-9.95)
    widget.aom.setValue(2)
    widget.pattern.setCurrentText("stripes")
    widget.add_pattern()
    widget.duration.setValue(0.75)
    widget.pattern.setCurrentText("checkerboard")
    widget.previous_pattern.click()
    assert widget.duration.value() == 0.25 and widget.pattern.currentText() == "stripes"
    widget.next_pattern.click()
    assert widget.duration.value() == 0.75
    assert widget.offset.value() == -9.95 and widget.aom.value() == 2
    widget.copy_pattern()
    assert len(widget.schema.patterns) == 3
    widget.delete_pattern()
    assert len(widget.schema.patterns) == 2
    assert widget.save_schema()
    from opto_schema_gui.raster_schema import load_raster_schema

    saved = load_raster_schema(widget.schema_path)
    assert sorted(s.duration_s for s in saved.patterns.values()) == [0.25, 0.75]


def test_all_planes_are_vertically_stacked_and_plane_specific(gui, tmp_path):
    from opto_schema_gui.raster_widget import plane_mask

    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    widget.pattern.setCurrentText("center_strip_frames_1_3_5")
    assert len(widget.plane_axes) == 5
    assert [bool(axes.images[0].get_array().any()) for axes in widget.plane_axes] == [
        True,
        False,
        True,
        False,
        True,
    ]
    widget.plane.setValue(3)
    widget.draw_rectangle(
        SimpleNamespace(xdata=1, ydata=2), SimpleNamespace(xdata=30, ydata=40)
    )
    assert [bool(axes.images[0].get_array().any()) for axes in widget.plane_axes] == [
        False,
        False,
        True,
        False,
        False,
    ]
    positions = [axes.get_subplotspec().rowspan.start for axes in widget.plane_axes]
    assert positions == [0, 1, 2, 3, 4]
    widget.resize(1280, 1000)
    widget.show()
    app.processEvents()
    widget.grab().save(str(tmp_path / "stacked-plane-designer.png"))
    widget.figure.savefig(tmp_path / "all-five-plane-masks.png", dpi=80)


def test_mouse_and_common_storage_box_uses_shared_roots(gui):
    app, control, widget, path, calls = gui
    widget.mouse_id.setText("MOUSE_X")
    widget.schema_name.setText("Patterns A")
    assert widget.save_schema()
    assert (
        widget.schema_path
        == control.save_root / "MOUSE_X" / "Patterns A" / "schema.yaml"
    )
    widget.common_schema.setChecked(True)
    assert not widget.mouse_id.isEnabled()
    assert widget.save_schema()
    assert (
        widget.schema_path
        == control.save_root / "common" / "Patterns A" / "schema.yaml"
    )


def test_named_udp_mismatch_rejected_without_arming_or_stopping_scan(gui):
    app, control, widget, path, calls = gui
    control.run_raster("Raster", "capture")
    widget.common_schema.setChecked(True)
    assert widget.save_schema()
    control._runtimes["Raster"].raster_simulation.scan_config["pixelsPerLine"] = 256
    control._runtimes["Raster"].status = "acquiring"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.02)
        sock.sendto(
            json.dumps(
                dict(
                    action="raster_stimulus",
                    schema_name=widget.schema.name,
                    pattern_name=widget.schema.selected_pattern,
                    common_schema=True,
                )
            ).encode(),
            ("127.0.0.1", path.raster_listener_port),
        )
        reply = receive(app, sock)
    assert reply["status"] == "error" and "mismatch" in reply["error"]
    runtime = control._runtimes["Raster"]
    assert not runtime.raster_simulation.state["armed"]
    assert runtime.status == "acquiring"
