"""Raster schemas share SLM storage conventions without changing SLM models."""

from __future__ import annotations

import math
import os
import tempfile
import configparser
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from .raster import RasterDesign


def path_component(value, label="Name"):
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or any(ch in value for ch in '<>:"/\\|?*')
        or value in {".", ".."}
        or value.endswith((".", " "))
    ):
        raise ValueError(f"{label} must be a valid single directory name")
    if value.split(".")[0].upper() in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *[f"COM{i}" for i in range(1, 10)],
        *[f"LPT{i}" for i in range(1, 10)],
    }:
        raise ValueError(f"{label} uses a reserved directory name")
    return value


def schema_filename(name):
    return path_component(name, "Schema name") + ".yaml"


def raster_schema_path(root, mouse_id, schema_name, common_schema=False):
    if not isinstance(common_schema, bool):
        raise ValueError("common_schema must be a boolean")
    owner = "common" if common_schema else path_component(mouse_id, "Mouse ID")
    if not common_schema and owner.lower() == "common":
        raise ValueError("Use Common schema for schemas shared across mice")
    return (
        Path(root) / owner / path_component(schema_name, "Schema name") / "schema.yaml"
    )


# Compare configured geometry, not startup-measured resonant rate. Waveforms
# always use a fresh hardware timing capture. MATLAB performs the same guard.
SCAN_FIELDS = (
    "configFile",
    "configFileHash",
    "pixelsPerLine",
    "linesPerFrame",
    "framesPerVolume",
    "mroiEnable",
    "bidirectional",
    "reverseLineRead",
    "fillFractionSpatial",
    "linePhase",
    "scanZoomFactor",
    "scanRotation",
    "scanAngleMultiplierFast",
    "scanAngleMultiplierSlow",
    "scanAngleShiftFast",
    "scanAngleShiftSlow",
    "planeZOffsets",
    "numDiscardFlybackFrames",
)


def configured_raster_timing_offset_us() -> float:
    """Read the default for new raster schemas from the repository config."""
    config = configparser.ConfigParser()
    config.read(Path(__file__).resolve().parents[2] / "config.ini")
    try:
        return config.getfloat("raster", "timing_offset_us", fallback=-9.95)
    except (ValueError, TypeError):
        return -9.95


def validate_scan_binding(basis, current):
    if (
        not basis
        or any(key not in basis for key in SCAN_FIELDS)
        or not basis.get("configFile")
        or not basis.get("configFileHash")
    ):
        raise ValueError(
            "Capture and bind a saved MATLAB scan configuration before running this raster schema"
        )
    for key in SCAN_FIELDS:
        expected, actual = basis[key], current.get(key)
        if key == "configFile":
            expected = str(expected).replace("\\", "/").lower()
            actual = str(actual).replace("\\", "/").lower()
        if expected != actual:
            raise ValueError(
                f"Raster schema scan configuration mismatch ({key}); load the associated MATLAB config or recapture and review the schema"
            )


@dataclass
class RasterStimulus:
    duration_s: float = 1.0
    design: RasterDesign = field(
        default_factory=lambda: RasterDesign(simulate_external_ttl=True)
    )

    def validate(self):
        if (
            isinstance(self.duration_s, bool)
            or not isinstance(self.duration_s, (int, float))
            or not math.isfinite(self.duration_s)
            or self.duration_s <= 0
        ):
            raise ValueError("Raster stimulus duration_s must be positive and finite")
        self.design.validate()


@dataclass
class RasterSchema:
    name: str = "Raster stimulus schema"
    mouse_id: str = "TEST"
    common_schema: bool = False
    offset_us: float = field(default_factory=configured_raster_timing_offset_us)
    aom_delay_us: float = 1.0
    scan_config: dict = field(default_factory=dict)
    selected_pattern: str = "checkerboard_100"
    patterns: dict[str, RasterStimulus] = field(
        default_factory=lambda: {"checkerboard_100": RasterStimulus()}
    )

    def effective_stimulus(self, name=None):
        name = name or self.selected_pattern
        if name not in self.patterns:
            raise ValueError(f"Pattern '{name}' is not in raster schema '{self.name}'")
        stimulus = deepcopy(self.patterns[name])
        stimulus.design.offset_us = self.offset_us
        stimulus.design.aom_delay_us = self.aom_delay_us
        stimulus.design.scan = deepcopy(self.scan_config)
        return stimulus

    def validate(self, for_run=False):
        raster_schema_path(Path("."), self.mouse_id, self.name, self.common_schema)
        if not self.patterns or self.selected_pattern not in self.patterns:
            raise ValueError("Select a pattern in the raster schema")
        if (
            not math.isfinite(self.offset_us)
            or not math.isfinite(self.aom_delay_us)
            or self.aom_delay_us < 0
        ):
            raise ValueError("Schema timing must be finite and AOM delay nonnegative")
        for name in self.patterns:
            path_component(name, "Pattern name")
            self.effective_stimulus(name).validate()
        if for_run:
            validate_scan_binding(self.scan_config, self.scan_config)

    def as_dict(self):
        self.validate()
        patterns = {}
        for name, stimulus in self.patterns.items():
            design = asdict(stimulus.design)
            for key in ("offset_us", "aom_delay_us", "scan"):
                design.pop(key)
            patterns[name] = dict(duration_s=stimulus.duration_s, design=design)
        return dict(
            schema_type="raster_stim",
            version=2,
            name=self.name,
            mouse_id=self.mouse_id,
            common_schema=self.common_schema,
            timing=dict(offset_us=self.offset_us, aom_delay_us=self.aom_delay_us),
            scan_config=self.scan_config,
            selected_pattern=self.selected_pattern,
            patterns=patterns,
        )


def load_raster_schema(path: str | Path) -> RasterSchema:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_type") != "raster_stim":
        raise ValueError(
            "Expected schema_type: raster_stim; use the SLM designer for cell/sequence schemas"
        )
    if type(data.get("version")) is not int or data["version"] not in (1, 2):
        raise ValueError("Unsupported raster schema version")
    try:
        patterns = {
            name: RasterStimulus(
                duration_s=value["duration_s"], design=RasterDesign(**value["design"])
            )
            for name, value in data["patterns"].items()
        }
        if data["version"] == 1:
            designs = [value.design for value in patterns.values()]
            timing = {(value.offset_us, value.aom_delay_us) for value in designs}
            if len(timing) != 1:
                raise ValueError(
                    "Legacy raster schema has conflicting per-pattern timing; reconcile it before migration"
                )
            scans = [value.scan for value in designs if value.scan]
            if scans and any(value != scans[0] for value in scans):
                raise ValueError(
                    "Legacy raster schema has conflicting scan configurations"
                )
            offset, aom = next(iter(timing))
            scan = scans[0] if scans else {}
        else:
            offset, aom = data["timing"]["offset_us"], data["timing"]["aom_delay_us"]
            scan = data["scan_config"]
            if any(
                set(value["design"]) & {"offset_us", "aom_delay_us", "scan"}
                for value in data["patterns"].values()
            ):
                raise ValueError(
                    "Scan configuration and timing belong to the schema, not its patterns"
                )
        schema = RasterSchema(
            name=data["name"],
            mouse_id=data.get("mouse_id", "TEST"),
            common_schema=data.get("common_schema", False),
            offset_us=offset,
            aom_delay_us=aom,
            scan_config=scan,
            selected_pattern=data["selected_pattern"],
            patterns=patterns,
        )
        schema.validate()
        return schema
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid raster stimulus schema: {exc}") from exc


def save_raster_schema(path: str | Path, schema: RasterSchema):
    data = schema.as_dict()
    path = Path(path)
    if path.exists():
        existing = yaml.safe_load(path.read_text(encoding="utf-8"))
        if (
            not isinstance(existing, dict)
            or existing.get("schema_type") != "raster_stim"
        ):
            raise ValueError(
                "Refusing to overwrite an existing SLM/non-raster schema; choose another schema name"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            yaml.safe_dump(data, stream, sort_keys=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
