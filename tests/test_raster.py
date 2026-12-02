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
