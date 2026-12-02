"""Read a live timing snapshot and analyze a recorded TIFF without stimulation."""
import json
import socket
import sys
import tifffile
from opto_schema_gui.scanimage_control import ScanImageControlWidget

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.settimeout(10)
    sock.sendto(json.dumps(dict(action="matlab_eval", path_name="Raster",
        command="disp(['CAL_TIMING ' jsonencode(capturePhotoStimVolumeTiming(hSI))]);")).encode(), ("127.0.0.1", 1816))
    response = json.loads(sock.recv(65535))
scan = next(json.loads(line[len("CAL_TIMING "):]) for line in response["data"]["lines"] if line.startswith("CAL_TIMING "))
with tifffile.TiffFile(sys.argv[1]) as reader:
    count = len(reader.pages)
print(ScanImageControlWidget._measure_raster_center_strip_python(sys.argv[1], 1, count, 1, scan))
