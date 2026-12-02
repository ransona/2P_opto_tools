from pathlib import Path

import pytest
import yaml

from opto_schema_gui.io import load_schema
from opto_schema_gui.raster_schema import RasterSchema, load_raster_schema, save_raster_schema
from opto_schema_gui.raster_simulation import RasterSimulation
from opto_schema_gui.raster_protocol import resolve_raster_request


def test_raster_schema_round_trip_and_slm_rejection(tmp_path):
    sample = Path(__file__).resolve().parents[1] / "examples" / "raster_test_schema.yaml"
    schema = load_raster_schema(sample)
    assert len(schema.patterns) == 3
    path = tmp_path / "copy.yaml"
    save_raster_schema(path, schema)
    assert load_raster_schema(path).as_dict() == schema.as_dict()
    with pytest.raises(ValueError, match="Raster schema"):
        load_schema(path)


@pytest.mark.parametrize("mutation", ["type", "version", "selection", "duration", "pattern"])
def test_invalid_raster_schema_rejected(tmp_path, mutation):
    data = RasterSchema().as_dict()
    if mutation == "type":
        data["schema_type"] = "slm"
    elif mutation == "version":
        data["version"] = 2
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


def test_lifecycle_rejects_out_of_order_and_duplicate_trigger():
    simulation = RasterSimulation()
    with pytest.raises(ValueError, match="PREP"):
        simulation.execute("arm")
    with pytest.raises(ValueError, match="PREP"):
        simulation.execute("trigger")
    stimulus = RasterSchema().patterns["checkerboard_100"]
    simulation.execute("prep", stimulus.design, stimulus.duration_s)
    simulation.execute("arm")
    with pytest.raises(ValueError, match="already armed"):
        simulation.execute("prep", stimulus.design)
    simulation.execute("trigger")
    with pytest.raises(ValueError, match="one Trigger"):
        simulation.execute("trigger")
    assert simulation.execute("stop")["armed"] is False


@pytest.mark.parametrize("patch", [{"schema_name":"../escape"}, {"pattern_name":"missing"},
    {"duration_s":0}, {"duration_s":float('nan')}, {"external_trigger":"false"},
    {"external_trigger":True}])
def test_named_request_validation(tmp_path, patch):
    schema = RasterSchema()
    save_raster_schema(tmp_path / "raster_schemas" / (schema.name + ".yaml"), schema)
    request = dict(schema_name=schema.name, pattern_name=schema.selected_pattern,
                   duration_s=1, external_trigger=False)
    request.update(patch)
    with pytest.raises(ValueError):
        resolve_raster_request(request, tmp_path)
