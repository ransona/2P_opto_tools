"""Resolve raster schemas using the existing SLM root/mouse/name convention."""

from .raster_schema import load_raster_schema, raster_schema_path


def resolve_raster_request(message, root):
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
    # bvGUI supplies this field explicitly (and defaults it to true). Keep
    # generic UDP clients backward-compatible when they omit the field.
    external = message.get("external_trigger", False)
    if not isinstance(external, bool):
        raise ValueError("external_trigger must be a JSON boolean")
    source = str(message.get("external_arm_source", design.external_arm_source)).strip()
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
