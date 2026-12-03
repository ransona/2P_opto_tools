from pathlib import Path

import pytest
import yaml

from opto_schema_gui.io import load_schema
from opto_schema_gui.raster_schema import (
    RasterSchema,
    load_raster_schema,
    save_raster_schema,
)
from opto_schema_gui.raster_protocol import load_raster_calibration_offsets, save_raster_calibration_offsets


def test_zoom_calibration_offsets_round_trip(tmp_path):
    (tmp_path / "config.ini").write_text("[raster]\nexternal_trigger = false\n", encoding="utf-8")
    save_raster_calibration_offsets(tmp_path, {"z_4": -2.5e-6, "z_6_5": 1.25e-6})
    assert load_raster_calibration_offsets(tmp_path) == {"z_4": -2.5e-6, "z_6_5": 1.25e-6}
from opto_schema_gui.raster_simulation import RasterSimulation
from opto_schema_gui.raster_protocol import resolve_raster_request
from opto_schema_gui.raster_schema import raster_schema_path, validate_scan_binding
from copy import deepcopy


def test_raster_schema_round_trip_and_slm_rejection(tmp_path):
    sample = (
        Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    )
    schema = load_raster_schema(sample)
    assert len(schema.patterns) == 3
    path = tmp_path / "copy.yaml"
    save_raster_schema(path, schema)
    assert load_raster_schema(path).as_dict() == schema.as_dict()
    with pytest.raises(ValueError, match="Raster schema"):
        load_schema(path)


def test_pattern_laser_powers_round_trip_and_udp_resolution(tmp_path):
    sample = Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    schema = load_raster_schema(sample)
    first, second = list(schema.patterns)[:2]
    schema.scan_config = deepcopy(RasterSimulation().scan_config)
    schema.patterns[first].design.laser1_power_pct = 0
    schema.patterns[first].design.laser2_power_pct = 32.5
    path = raster_schema_path(tmp_path, schema.mouse_id, schema.name, schema.common_schema)
    save_raster_schema(path, schema)
    loaded = load_raster_schema(path)
    assert loaded.patterns[first].design.laser1_power_pct == 0
    assert loaded.patterns[second].design.laser1_power_pct is None
    design, _, _ = resolve_raster_request(dict(schema_name=schema.name, pattern_name=first,
        mouse_id=schema.mouse_id, common_schema=schema.common_schema), tmp_path,
        trigger_settings={"external_trigger": False, "external_arm_source": ""})
    assert design.options()["laser1PowerPct"] == 0
    assert design.options()["laser2PowerPct"] == 32.5
    assert "laser1PowerPct" not in loaded.effective_stimulus(second).design.options()


@pytest.mark.parametrize(
    "mutation", ["type", "version", "selection", "duration", "pattern"]
)
def test_invalid_raster_schema_rejected(tmp_path, mutation):
    data = RasterSchema().as_dict()
    if mutation == "type":
        data["schema_type"] = "slm"
    elif mutation == "version":
        data["version"] = 99
    elif mutation == "selection":
        data["selected_pattern"] = "missing"
    elif mutation == "duration":
        data["patterns"]["checkerboard_100"]["duration_s"] = -1
    else:
        data["patterns"]["checkerboard_100"]["design"]["pattern"] = "unknown"
    path = tmp_path / "invalid.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError):
        load_raster_schema(path)


def test_lifecycle_rejects_out_of_order_and_removed_trigger():
    simulation = RasterSimulation()
    with pytest.raises(ValueError, match="PREP"):
        simulation.execute("arm")
    with pytest.raises(ValueError, match="removed"):
        simulation.execute("trigger")
    stimulus = RasterSchema().patterns["checkerboard_100"]
    stimulus.design.scan = simulation.execute("capture")
    simulation.execute("prep", stimulus.design, stimulus.duration_s)
    simulation.execute("arm")
    with pytest.raises(ValueError, match="already armed"):
        simulation.execute("prep", stimulus.design)
    with pytest.raises(ValueError, match="removed"):
        simulation.execute("trigger")
    assert simulation.execute("stop")["armed"] is False


def test_physical_ttl_mode_waits_and_legacy_simulator_migrates():
    from opto_schema_gui.raster import RasterDesign, raster_command

    old = RasterDesign(simulate_external_ttl=True, external_trigger_enabled=True)
    assert old.options()["externalArmSource"] == ""
    assert not old.options()["simulateExternalTTL"]
    with pytest.raises(ValueError, match="Unknown raster action"):
        raster_command("trigger")
    simulation = RasterSimulation()
    design = RasterDesign(external_arm_source="/PXI1Slot4/PFI0", external_trigger_enabled=True,
                          scan=simulation.execute("capture"))
    simulation.execute("prep", design)
    simulation.execute("arm")
    waiting = simulation.execute("status", acquiring=True)
    assert waiting["armed"] and waiting["generatedSamples"] == 0
    assert waiting["waitingForExternalSequence"]


@pytest.mark.parametrize(
    "patch",
    [
        {"schema_name": "../escape"},
        {"pattern_name": "missing"},
        {"duration_s": 0},
        {"duration_s": float("nan")},
    ],
)
def test_named_request_validation(tmp_path, patch):
    schema = RasterSchema(scan_config=RasterSimulation().execute("capture"))
    save_raster_schema(raster_schema_path(tmp_path, "TEST", schema.name), schema)
    request = dict(
        schema_name=schema.name,
        pattern_name=schema.selected_pattern,
        mouse_id="TEST",
        external_trigger=False,
    )
    request.update(patch)
    with pytest.raises(ValueError):
        resolve_raster_request(request, tmp_path)


def test_schema_timing_scan_and_pattern_durations_have_one_owner(tmp_path):
    from opto_schema_gui.raster_schema import RasterStimulus
    from opto_schema_gui.raster import RasterDesign

    schema = RasterSchema(
        offset_us=-9.95,
        aom_delay_us=2,
        scan_config=RasterSimulation().execute("capture"),
    )
    schema.patterns["second"] = RasterStimulus(0.25, RasterDesign(pattern="stripes"))
    data = schema.as_dict()
    assert data["version"] == 2
    assert data["timing"] == dict(offset_us=-9.95, aom_delay_us=2)
    for pattern in data["patterns"].values():
        assert not set(pattern["design"]) & {"offset_us", "aom_delay_us", "scan"}
    assert schema.effective_stimulus("second").design.offset_us == -9.95
    assert schema.effective_stimulus("second").duration_s == 0.25
    schema.offset_us = 10
    assert all(
        schema.effective_stimulus(name).design.offset_us == 10
        for name in schema.patterns
    )


def test_storage_matches_slm_convention_and_separates_common_scope(tmp_path):
    schema = RasterSchema(
        mouse_id="MOUSE_A", scan_config=RasterSimulation().execute("capture")
    )
    mouse_path = raster_schema_path(tmp_path, schema.mouse_id, schema.name)
    assert mouse_path == tmp_path / "MOUSE_A" / schema.name / "schema.yaml"
    save_raster_schema(mouse_path, schema)
    design, duration, _ = resolve_raster_request(
        dict(schema_name=schema.name, mouse_id="MOUSE_A"), tmp_path
    )
    assert duration == 1
    with pytest.raises(FileNotFoundError):
        resolve_raster_request(
            dict(schema_name=schema.name, mouse_id="MOUSE_B"), tmp_path
        )
    schema.common_schema = True
    common_path = raster_schema_path(tmp_path, "", schema.name, True)
    save_raster_schema(common_path, schema)
    for mouse in ("MOUSE_A", "MOUSE_B"):
        _, duration, identity = resolve_raster_request(
            dict(schema_name=schema.name, mouse_id=mouse, common_schema=True), tmp_path
        )
        assert duration == 1 and identity["common_schema"]


def test_same_root_cannot_overwrite_slm_schema(tmp_path):
    target = tmp_path / "TEST" / "SLM" / "schema.yaml"
    target.parent.mkdir(parents=True)
    original = "version: 1\npatterns: {}\nsequences: {}\n"
    target.write_text(original)
    with pytest.raises(ValueError, match="overwrite"):
        save_raster_schema(target, RasterSchema(name="SLM"))
    assert target.read_text() == original


@pytest.mark.parametrize(
    "field,value",
    [
        ("framesPerVolume", 6),
        ("pixelsPerLine", 256),
            ("linesPerFrame", 256),
    ],
)
def test_mismatched_scan_rejected_before_prep_and_arm(field, value):
    sim = RasterSimulation()
    scan = sim.execute("capture")
    altered = deepcopy(scan)
    altered[field] = value
    with pytest.raises(ValueError, match="mismatch"):
        validate_scan_binding(scan, altered)
    schema = RasterSchema(scan_config=scan)
    sim.execute("prep", schema.effective_stimulus().design)
    sim.scan_config = altered
    with pytest.raises(ValueError, match="mismatch"):
        sim.execute("arm")
    assert not sim.state["armed"]


def test_measured_scanner_frequency_changes_do_not_break_config_binding():
    scan = RasterSimulation().execute("capture")
    current = deepcopy(scan)
    current["scannerFrequencyHz"] = 7917.1
    current["framePeriodS"] = 0.0334
    validate_scan_binding(scan, current)


def test_unbound_schema_saves_as_draft_but_cannot_run(tmp_path):
    schema = RasterSchema()
    path = raster_schema_path(tmp_path, "TEST", schema.name)
    save_raster_schema(path, schema)
    with pytest.raises(ValueError, match="Capture"):
        resolve_raster_request(dict(schema_name=schema.name, mouse_id="TEST"), tmp_path)
