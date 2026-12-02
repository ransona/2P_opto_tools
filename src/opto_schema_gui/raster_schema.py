"""Standalone raster schemas, distinct from SLM cell/sequence schemas."""
from __future__ import annotations

import math
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from .raster import RasterDesign


def schema_filename(name):
    if not isinstance(name, str) or not name.strip() or any(ch in name for ch in '<>:"/\\|?*') or name in {".", ".."} or name.endswith((".", " ")):
        raise ValueError("Schema name must be a valid filename without directories")
    return name + ".yaml"


@dataclass
class RasterStimulus:
    duration_s: float = 1.0
    design: RasterDesign = field(default_factory=lambda: RasterDesign(simulate_external_ttl=True))

    def validate(self):
        if isinstance(self.duration_s, bool) or not isinstance(self.duration_s, (int, float)) or not math.isfinite(self.duration_s) or self.duration_s <= 0:
            raise ValueError("Raster stimulus duration_s must be positive and finite")
        self.design.validate()


@dataclass
class RasterSchema:
    name: str = "Raster stimulus schema"
    selected_pattern: str = "checkerboard_100"
    patterns: dict[str, RasterStimulus] = field(default_factory=lambda: {"checkerboard_100": RasterStimulus()})

    def validate(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Raster schema needs a name")
        if not self.patterns or self.selected_pattern not in self.patterns:
            raise ValueError("Select a pattern in the raster schema")
        for name, stimulus in self.patterns.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Raster patterns need names")
            stimulus.validate()

    def as_dict(self):
        self.validate()
        return dict(schema_type="raster_stim", version=1, name=self.name,
                    selected_pattern=self.selected_pattern,
                    patterns={name: asdict(stimulus) for name, stimulus in self.patterns.items()})


def load_raster_schema(path: str | Path) -> RasterSchema:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_type") != "raster_stim":
        raise ValueError("Expected schema_type: raster_stim; use the SLM designer for cell/sequence schemas")
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("Unsupported raster schema version")
    try:
        schema = RasterSchema(name=data["name"], selected_pattern=data["selected_pattern"], patterns={
            name: RasterStimulus(duration_s=value["duration_s"], design=RasterDesign(**value["design"]))
            for name, value in data["patterns"].items()})
        schema.validate()
        return schema
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid raster stimulus schema: {exc}") from exc


def save_raster_schema(path: str | Path, schema: RasterSchema):
    data = schema.as_dict()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yaml.safe_dump(data, stream, sort_keys=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
