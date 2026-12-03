import json
import socket
import threading
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from opto_schema_gui.raster import RasterDesign, RasterLibrary, opto_duration, raster_command, raster_result
from opto_schema_gui.matlab_bridge import MatlabSessionError
from opto_schema_gui.workspace_udp import UdpWorkspace


@pytest.mark.parametrize("command,expected", [("10,2.5,50,0.5", 2.5), ("0, 0.01", 0.01)])
def test_second_number_is_seconds(command, expected):
    assert opto_duration(command) == expected


@pytest.mark.parametrize("value", [-1, 101, float("nan"), float("inf"), True, "20"])
def test_invalid_pattern_laser_power_rejected(value):
    with pytest.raises(ValueError, match="Laser 2 power"):
        RasterDesign(laser2_power_pct=value).validate()


@pytest.mark.parametrize("command", ["", "1", "1,0", "1,-1", "1,nan", "1,inf", "a,1", "1,2,"])
def test_bad_commands_rejected(command):
    with pytest.raises(ValueError):
        opto_duration(command)


def test_library_reopens_selected_geometry_and_calibration(tmp_path):
    path = tmp_path / "raster_patterns.json"
    library = RasterLibrary(path)
    design = RasterDesign(pattern="custom", offset_us=-9.95, rectangles=[[1, 2, 100, 120, 3]],
                          scan=dict(pixelsPerLine=512, linesPerFrame=512, framesPerVolume=5))
    library.save("Cells A", design)
    library.save("Cells B", RasterDesign(pattern="stripes"))
    library.save("Cells A", design)
    assert asdict(RasterLibrary(path).selected()) == asdict(design)
    assert set(library.read()["patterns"]) == {"Default checkerboard", "Cells A", "Cells B"}


def test_custom_masks_reject_bad_planes_and_coordinates():
    for rectangle in ([0, 0, 513, 10, 0], [1, 1, 1, 20, 0], [0, 0, 10, 20, 6]):
        with pytest.raises(ValueError):
            RasterDesign(pattern="custom", rectangles=[rectangle],
                         scan=dict(framesPerVolume=5)).validate()


def test_command_quotes_json_and_uses_r2019b_function_call():
    design = RasterDesign(external_arm_source="/Dev1/PFI0")
    command = raster_command("stimulate", design, 2.5)
    assert "optoRasterCommand('stimulate', 2.5, jsondecode(" in command
    assert "simulateExternalTTL" in command
    assert "Name=" not in command
    assert raster_result(['noise', 'RASTER_JSON {"armed":true}']) == {"armed": True}


def test_hand_drawn_design_uses_custom_matlab_mask():
    design = RasterDesign(
        pattern="hand_drawn",
        rectangles=[[10, 20, 30, 40, 1]],
        scan={"pixelsPerLine": 64, "linesPerFrame": 64, "framesPerVolume": 2},
    )
    options = design.options()
    assert options["pattern"] == "custom"
    assert options["rectangles"] == [[10, 20, 30, 40, 1]]


def test_workspace_udp_authenticates_and_does_not_retry(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("test-token")
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    config = SimpleNamespace(workspace_token_file=str(token_file), workspace_port=server.getsockname()[1])
    packets = []

    def receive():
        data, address = server.recvfrom(65535)
        packets.append(data.decode())
        server.sendto(b'OK RASTER_JSON {"armed":true}', address)

    thread = threading.Thread(target=receive)
    thread.start()
    session = UdpWorkspace(config)
    assert raster_result(session.eval("status", 1)) == {"armed": True}
    thread.join()
    assert packets == ["test-token status"]
    with pytest.raises(MatlabSessionError, match="not retried"):
        session.eval("stimulate", 0.03)
    assert server.recvfrom(65535)[0] == b"test-token stimulate"
    server.settimeout(0.03)
    with pytest.raises(socket.timeout):
        server.recvfrom(65535)
    server.close()


def test_grab_uses_separate_event_endpoint_once(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("test-token")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as event:
        event.bind(("127.0.0.1", 0))
        event.settimeout(0.03)
        session = UdpWorkspace(SimpleNamespace(workspace_token_file=str(token_file),
                                               workspace_event_port=event.getsockname()[1]))
        session.queue_grab()
        assert event.recvfrom(65535)[0] == b"test-token GRAB"
        with pytest.raises(socket.timeout):
            event.recvfrom(65535)


def test_busy_workspace_does_not_spawn_second_matlab(tmp_path, monkeypatch):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as busy:
        busy.bind(("127.0.0.1", 0))
        session = UdpWorkspace(SimpleNamespace(hsi_variable="hSI", raster_enabled=True,
                                               workspace_port=busy.getsockname()[1]))
        def unavailable(*args):
            raise MatlabSessionError("No reply")
        monkeypatch.setattr(session, "eval", unavailable)
        with pytest.raises(MatlabSessionError, match="occupied"):
            session.start("launch")
        assert session.process is None


def test_exit_is_queued_outside_event_callback(tmp_path, monkeypatch):
    token_file = tmp_path / "token"
    token_file.write_text("test-token")
    control = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    event = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    control.bind(("127.0.0.1", 0))
    event.bind(("127.0.0.1", 0))
    session = UdpWorkspace(SimpleNamespace(workspace_token_file=str(token_file),
        workspace_port=control.getsockname()[1], workspace_event_port=event.getsockname()[1]))
    monkeypatch.setattr(session, "eval", lambda *args: [])
    packets = []
    def close():
        packets.append(event.recvfrom(65535)[0].decode())
        control.close()
        event.close()
    thread = threading.Thread(target=close)
    thread.start()
    session.exit_and_wait(timeout_s=2)
    thread.join()
    assert len(packets) == 1
    assert packets[0].startswith("test-token NOWAIT javaMethod('consoleEval'")
    assert "exit(''force'');" in packets[0]


def test_windows_launcher_success_exit_does_not_abort_startup(tmp_path, monkeypatch):
    import opto_schema_gui.workspace_udp as transport
    config = SimpleNamespace(hsi_variable="hSI", raster_enabled=False, workspace_port=0,
        matlab_executable="matlab.exe", matlab_flags=[], directory=tmp_path, startup_timeout_s=1)
    session = UdpWorkspace(config)
    calls = []
    def evaluate(*args):
        calls.append(args)
        if len(calls) <= 2:
            raise MatlabSessionError("Not ready")
        return ["WORKSPACE_READY"]
    monkeypatch.setattr(session, "eval", evaluate)
    monkeypatch.setattr(transport.subprocess, "Popen", lambda *a, **k: SimpleNamespace(poll=lambda: 0))
    assert session.start("run('launch.m')") is False


def test_raster_grab_waits_for_return_and_volume_edge(tmp_path, monkeypatch):
    token_file = tmp_path / "token"
    token_file.write_text("test-token")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as event:
        event.bind(("127.0.0.1", 0))
        session = UdpWorkspace(SimpleNamespace(workspace_token_file=str(token_file),
            workspace_event_port=event.getsockname()[1], raster_enabled=True, command_timeout_s=1))
        snapshots = iter([[], ['GUI_GRAB {"returned":false,"state":"grab","count":0,"error":""}'],
                          ['GUI_GRAB {"returned":true,"state":"grab","count":1,"error":""}']])
        order = []
        def evaluate(code, *args, **kwargs):
            if 'GUI_GRAB_PHASE ' in code:
                order.append('calibration')
                return ['GUI_GRAB_PHASE '+json.dumps(verified_phase_packet())]
            order.append('startup')
            return next(snapshots)
        monkeypatch.setattr(session, "eval", evaluate)
        feedback = []
        lines = session.queue_grab(status_callback=feedback.append)
        assert "aligned volume clock confirmed" in lines[0]
        assert order == ['startup', 'startup', 'startup', 'calibration']
        assert 'CLOCK PHASE' in lines[1] and 'PLAYBACK START' in lines[2]
        assert 'READY allowed' in feedback[-1]
        payload = event.recvfrom(65535)[0].decode()
        assert payload.count("hSI.startGrab") == 1
        assert "optoGuiGrabStartReturned=true" in payload


def verified_phase_packet():
    return dict(state='grab', ready=True, enabled=True, result=dict(
        rawPhaseS=560e-9,targetS=750e-9,correctedPhaseS=750e-9,errorS=0,
        delayS=140e-9,edge='DAQmx_Val_Rising',startGateDelayS=500e-9,
        startMarginMedianS=510e-9,startMarginMinS=480e-9,startMarginMaxS=550e-9,
        startClockAdvanceTicks=1))


@pytest.mark.parametrize('bad', ['ended', 'unverified', 'missing', 'phase_error', 'short_margin'])
def test_grab_calibration_rejects_bad_results(monkeypatch, bad):
    packet = verified_phase_packet()
    if bad == 'ended': packet['state'] = 'idle'
    if bad == 'unverified': packet['ready'] = False
    if bad == 'missing': del packet['result']['startGateDelayS']
    if bad == 'phase_error': packet['result']['errorS'] = 100e-9
    if bad == 'short_margin': packet['result']['startMarginMinS'] = 20e-9
    session = UdpWorkspace(SimpleNamespace(command_timeout_s=60))
    monkeypatch.setattr(session, 'eval', lambda *args, **kwargs:
                        ['GUI_GRAB_PHASE '+json.dumps(packet)])
    feedback = []
    with pytest.raises(MatlabSessionError):
        session._calibrate_grab_clock(feedback.append)
    assert not any('CLOCK PHASE:' in line for line in feedback)


def test_grab_calibration_failure_never_reports_ready(tmp_path, monkeypatch):
    token_file=tmp_path/'token'
    token_file.write_text('test-token')
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as event:
        event.bind(('127.0.0.1',0))
        session=UdpWorkspace(SimpleNamespace(workspace_token_file=str(token_file),
            workspace_event_port=event.getsockname()[1],raster_enabled=True,command_timeout_s=1))
        def evaluate(code,*args,**kwargs):
            if 'GUI_GRAB_PHASE ' in code:
                raise MatlabSessionError('Clock verification failed')
            if 'GUI_GRAB ' in code:
                return ['GUI_GRAB {"returned":true,"state":"grab","count":1,"error":""}']
            return []
        monkeypatch.setattr(session,'eval',evaluate)
        feedback=[]
        with pytest.raises(MatlabSessionError,match='READY withheld'):
            session.queue_grab(status_callback=feedback.append)
        assert 'READY withheld' in feedback[-1]
        assert not any('READY allowed' in line for line in feedback)
