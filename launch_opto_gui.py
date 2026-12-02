"""Start the opto GUI, or raise the existing instance when it is already running."""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path


CONTROL_HOST = "127.0.0.1"
PROBE_HOST = "0.0.0.0"
CONTROL_PORT = 1816


def _existing_gui() -> bool:
    """Return true when the GUI control port is already owned."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # The GUI listens on the wildcard address. Probe the same address;
        # probing loopback alone can succeed alongside an existing wildcard
        # UDP listener on Windows.
        probe.bind((PROBE_HOST, CONTROL_PORT))
    except OSError:
        return True
    finally:
        probe.close()
    return False


def _raise_existing_gui() -> None:
    payload = json.dumps({"action": "invoke", "command": "show_window"}).encode("utf-8")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.sendto(payload, (CONTROL_HOST, CONTROL_PORT))


def main() -> None:
    if _existing_gui():
        _raise_existing_gui()
        return

    root = Path(__file__).resolve().parent
    src = root / "src"
    sys.path.insert(0, str(src))
    from opto_schema_gui.app import main as app_main

    app_main()


if __name__ == "__main__":
    main()
