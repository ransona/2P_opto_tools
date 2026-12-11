"""Resolve raster schemas using the existing SLM root/mouse/name convention."""

import configparser
import json
import math
import os
import tempfile
import time
from pathlib import Path

from .raster_schema import load_raster_schema, raster_schema_path


def replace_calibration_file(source, destination):
    """Allow Windows readers to close before atomically replacing a record."""
    for attempt in range(8):
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 7:
                raise
            time.sleep(.01 * (attempt + 1))


def load_raster_calibration_offsets(root):
    """Load persisted frame-offset corrections, keyed by ScanImage zoom."""
    config = configparser.ConfigParser()
    config.read(Path(root) / "config.ini", encoding="utf-8")
    if not config.has_section("raster"):
        return {}
    raw = config["raster"].get("zoom_offsets_json", fallback="{}").strip()
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("[raster] zoom_offsets_json is not valid JSON") from exc
    if not isinstance(values, dict):
        raise ValueError("[raster] zoom_offsets_json must be a JSON object")
    result = {}
    for key, value in values.items():
        if not isinstance(key, str) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("[raster] zoom_offsets_json contains an invalid offset")
        result[key] = float(value)
    return result


def save_raster_calibration_offsets(root, offsets):
    """Persist zoom frame offsets in the GUI's root config.ini."""
    clean = {str(key): float(value) for key, value in offsets.items()
             if isinstance(value, (int, float)) and math.isfinite(value)}
    config_path = Path(root) / "config.ini"
    config = configparser.ConfigParser()
    config.read(config_path, encoding="utf-8")
    if not config.has_section("raster"):
        config.add_section("raster")
    config.set("raster", "zoom_offsets_json", json.dumps(clean, sort_keys=True, separators=(",", ":")))
    fd, temporary = tempfile.mkstemp(dir=config_path.parent, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            config.write(handle)
        replace_calibration_file(temporary, config_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_raster_trigger_settings(root):
    config = configparser.ConfigParser()
    config.read(Path(root) / "config.ini", encoding="utf-8")
    section = config["raster"] if config.has_section("raster") else None
    try:
        external = section.getboolean("external_trigger", fallback=False) if section else False
    except ValueError as exc:
        raise ValueError("[raster] external_trigger must be true or false") from exc
    return {
        "external_trigger": external,
        "external_arm_source": section.get("external_arm_source", fallback="").strip() if section else "",
    }


def resolve_raster_request(message, root, trigger_settings=None):
    if not isinstance(message, dict):
        raise ValueError(
            "Raster playback requires a named schema request; duration belongs to the schema pattern"
        )
    if "duration_s" in message or "opto_command" in message or "duration" in message:
        raise ValueError(
            "Set duration in the raster schema pattern; bvGUI cannot override it"
        )
    common = message.get("common_schema", False)
    if not isinstance(common, bool):
        raise ValueError("common_schema must be a JSON boolean")
    mouse = str(message.get("mouse_id", "")).strip()
    if not mouse and message.get("expID"):
        mouse = str(message["expID"])[14:]
    path = raster_schema_path(root, mouse, message.get("schema_name", ""), common)
    schema = load_raster_schema(path)
    if schema.name != message.get("schema_name"):
        raise ValueError("Raster schema name does not match its storage directory")
    if schema.common_schema != common or (not common and schema.mouse_id != mouse):
        raise ValueError(
            "Raster schema mouse/common ownership does not match the request"
        )
    schema.validate(for_run=True)
    name = message.get("pattern_name") or schema.selected_pattern
    stimulus = schema.effective_stimulus(name)
    design = stimulus.design
    if trigger_settings is None:
        # Direct library callers retain the old optional override. The live
        # GUI UDP path always passes its config.ini settings explicitly.
        external = message.get("external_trigger", False)
        if not isinstance(external, bool):
            raise ValueError("external_trigger must be a JSON boolean")
        source = str(message.get("external_arm_source", design.external_arm_source)).strip()
    else:
        external = trigger_settings["external_trigger"]
        source = trigger_settings["external_arm_source"]
    if external and not source:
        raise ValueError(
            "External triggering requires a saved or requested physical TTL terminal"
        )
    design.external_trigger_enabled = external
    design.external_arm_source = source if external else ""
    design.simulate_external_ttl = False
    design.validate()
    return (
        design,
        stimulus.duration_s,
        dict(
            schema_name=schema.name,
            pattern_name=name,
            mouse_id=mouse,
            common_schema=common,
            external_trigger=external,
        ),
    )
