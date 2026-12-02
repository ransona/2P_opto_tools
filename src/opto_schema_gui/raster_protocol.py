"""Resolve bvGUI raster requests without changing SLM/opto_2p routing."""
import math
from pathlib import Path

from .raster import RasterDesign, RasterLibrary, opto_duration
from .raster_schema import load_raster_schema, schema_filename


def resolve_raster_request(message, directory: Path):
    library = RasterLibrary(directory / "raster_patterns.json")
    if isinstance(message, str):
        design = library.selected()
        design.simulate_external_ttl = False
        return design, opto_duration(message), {}
    schema_name = str(message.get("schema_name", "")).strip()
    pattern_name = str(message.get("pattern_name", "")).strip()
    default_duration = None
    if schema_name:
        schema = load_raster_schema(directory / "raster_schemas" / schema_filename(schema_name))
        pattern_name = pattern_name or schema.selected_pattern
        if pattern_name not in schema.patterns:
            raise ValueError(f"Pattern '{pattern_name}' is not in raster schema '{schema_name}'")
        stimulus = schema.patterns[pattern_name]
        design, default_duration = stimulus.design, stimulus.duration_s
    else:
        data = library.read()
        pattern_name = pattern_name or data["selected"]
        if pattern_name not in data["patterns"]:
            raise ValueError(f"Raster pattern '{pattern_name}' is not installed")
        design = RasterDesign(**data["patterns"][pattern_name])
    if "duration_s" in message:
        duration = message["duration_s"]
    elif "opto_command" in message:
        duration = opto_duration(str(message["opto_command"]))
    else:
        duration = default_duration
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise ValueError("duration_s must be a positive finite number in seconds")
    external = message.get("external_trigger", False)
    if not isinstance(external, bool):
        raise ValueError("external_trigger must be a JSON boolean")
    source = str(message.get("external_arm_source", design.external_arm_source)).strip()
    if external and not source:
        raise ValueError("External triggering requires external_arm_source or a saved physical TTL terminal")
    design.external_trigger_enabled = external
    design.external_arm_source = source if external else ""
    design.simulate_external_ttl = False
    design.validate()
    return design, float(duration), dict(schema_name=schema_name, pattern_name=pattern_name, external_trigger=external)
