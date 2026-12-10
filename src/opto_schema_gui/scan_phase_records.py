"""GUI-owned, rig/config/path/ScanImage-CFG-specific internal phase records."""
import hashlib
import json
import ntpath
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np


MODES = {"Nearest Neighbor", "Next Lower", "Next Higher", "Interpolate"}


def cfg_identity(filename):
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Load a named ScanImage CFG before saving or restoring phase calibration")
    return ntpath.normcase(ntpath.normpath(filename.strip()))


def record_path(path_config, filename):
    key = hashlib.sha256(cfg_identity(filename).encode("utf-8")).hexdigest()[:24]
    return Path(path_config.directory) / "scan_phase_records" / (key + ".json")


def phase_arrays(data):
    volts = np.atleast_1d(data.get("mapVoltages", [])).astype(float)
    phases = np.atleast_1d(data.get("mapPhaseS", [])).astype(float)
    if not volts.size or volts.size != phases.size or not np.isfinite(volts).all() or not np.isfinite(phases).all():
        raise ValueError("Phase map must contain matching finite voltage and phase arrays")
    if np.unique(volts).size != volts.size or (volts < 0).any():
        raise ValueError("Phase map voltage keys must be unique and nonnegative")
    if data.get("mode") not in MODES:
        raise ValueError("Unrecognized ScanImage phase lookup mode")
    order = np.argsort(volts)
    return volts[order], phases[order]


def validate_record(record, path_config, internal):
    if record.get("version") != 1:
        raise ValueError("Unsupported GUI scan-phase record version")
    identity = (path_config.machine_name, path_config.config_name, path_config.name)
    if tuple(record.get("identity", [])) != identity:
        raise ValueError("Saved phase record belongs to a different rig/GUI configuration/path")
    saved = record["phase"]
    if cfg_identity(saved.get("configFile")) != cfg_identity(internal.get("configFile")):
        raise ValueError("Saved phase record belongs to a different ScanImage CFG")
    for key in ("scannerName", "scannerClass", "sampleRateHz"):
        if not saved.get(key) or saved[key] != internal.get(key):
            raise ValueError(f"Saved phase record is incompatible with current ScanImage ({key})")
    phase_arrays(saved)
    return saved


def load_record(path_config, internal):
    path = record_path(path_config, internal.get("configFile"))
    if not path.exists():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    validate_record(record, path_config, internal)
    return record


def save_record(path_config, internal):
    volts, phases = phase_arrays(internal)
    snapshot = {key: internal[key] for key in
                ("configFile", "scannerName", "scannerClass", "sampleRateHz", "mode")}
    snapshot.update(mapVoltages=volts.tolist(), mapPhaseS=phases.tolist())
    record = dict(version=1, identity=[path_config.machine_name, path_config.config_name, path_config.name],
                  savedAt=datetime.now(timezone.utc).isoformat(), phase=snapshot)
    validate_record(record, path_config, internal)
    path = record_path(path_config, internal["configFile"])
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        shutil.copy2(path, path.with_suffix(f".{stamp}.bak"))
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2, allow_nan=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


def lookup_phases(saved, voltages):
    keys, values = phase_arrays(saved)
    result = []
    for voltage in np.atleast_1d(voltages):
        key = np.floor(float(voltage) * 1000 + .5) / 1000
        hi = int(np.searchsorted(keys, key))
        if hi == 0:
            value = values[0]
        elif hi == len(keys):
            value = values[-1]
        elif keys[hi] == key:
            value = values[hi]
        elif saved["mode"] == "Interpolate":
            value = np.interp(key, keys, values)
        elif saved["mode"] == "Next Lower":
            value = values[hi]
        elif saved["mode"] == "Next Higher":
            value = values[hi - 1]
        else:
            value = values[hi - 1] if key - keys[hi - 1] < keys[hi] - key else values[hi]
        result.append(float(value))
    return result


def comparison_text(record, internal):
    saved = record["phase"]
    old_v, old_p = phase_arrays(saved)
    current = dict(zip(np.atleast_1d(internal.get("mapVoltages", [])),
                       np.atleast_1d(internal.get("mapPhaseS", []))))
    previous = dict(zip(old_v, old_p))
    lines = [f"GUI record saved: {record['savedAt']}",
             f"Lookup mode: GUI={saved['mode']}; ScanImage={internal.get('mode', 'unknown')}",
             "Voltage (V) | GUI phase (µs) | ScanImage phase (µs) | Difference (µs)"]
    for voltage in sorted(set(previous) | set(current)):
        a, b = previous.get(voltage), current.get(voltage)
        fmt = lambda value: "missing" if value is None else f"{value*1e6:+.4f}"
        lines.append(f"{voltage:.3f} | {fmt(a)} | {fmt(b)} | {fmt(None if a is None or b is None else b-a)}")
    return "\n".join(lines)
