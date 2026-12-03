"""Persisted raster designs and commands shared by the GUI and bvGUI UDP path."""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .matlab_bridge import matlab_string

PATTERNS = ("stripes", "checkerboard", "center_strip_frames_1_3_5", "center_strip_all_frames", "allhigh", "custom", "hand_drawn")


def opto_duration(command: str) -> float:
    fields = command.strip().split(",")
    if len(fields) < 2:
        raise ValueError("opto_command needs at least two comma-separated numbers")
    try:
        numbers = [float(value) for value in fields]
    except ValueError as exc:
        raise ValueError("opto_command must contain comma-separated numbers") from exc
    if not all(math.isfinite(value) for value in numbers) or numbers[1] <= 0:
        raise ValueError("The second opto_command number must be a positive finite duration in seconds")
    return numbers[1]


@dataclass
class RasterDesign:
    pattern: str = "checkerboard"
    checker_size: int = 100
    stripe_height: int = 10
    every_nth_volume: int = 1
    offset_us: float = 0.0
    aom_delay_us: float = 1.0
    guard_ms: float = 10.0
    external_arm_source: str = ""
    simulate_external_ttl: bool = False
    external_trigger_enabled: bool | None = None
    laser1_power_pct: float | None = None
    laser2_power_pct: float | None = None
    # Rectangles use zero-based half-open image coordinates; plane 0 means all planes.
    rectangles: list[list[int]] = field(default_factory=list)
    scan: dict = field(default_factory=dict)

    def __post_init__(self):
        # Migrate saved simulator schemas to direct-volume operation.
        # Keep the obsolete field readable so existing files still open.
        if self.simulate_external_ttl:
            self.simulate_external_ttl = False
            if not self.external_arm_source:
                self.external_trigger_enabled = False

    def validate(self):
        for index, value in enumerate((self.laser1_power_pct, self.laser2_power_pct), 1):
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                      or not math.isfinite(value) or not 0 <= value <= 100):
                raise ValueError(f"Laser {index} power must be blank or a percentage from 0 to 100")
        if self.pattern not in PATTERNS:
            raise ValueError("Unknown raster pattern")
        if self.external_trigger_enabled is not None and not isinstance(self.external_trigger_enabled, bool):
            raise ValueError("external_trigger_enabled must be a boolean")
        for value in (self.checker_size, self.stripe_height, self.every_nth_volume):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("Pattern sizes and volume interval must be positive integers")
        for value in (self.offset_us, self.aom_delay_us, self.guard_ms):
            if not math.isfinite(value):
                raise ValueError("Timing values must be finite")
        if self.aom_delay_us < 0 or self.guard_ms < 0:
            raise ValueError("AOM delay and guard must be nonnegative")
        if self.external_trigger_enabled is True and not self.external_arm_source.strip():
            raise ValueError("External triggering requires a physical TTL terminal")
        width, height = self.scan.get("pixelsPerLine", 512), self.scan.get("linesPerFrame", 512)
        planes = self.scan.get("framesPerVolume", 1)
        for rect in self.rectangles:
            if len(rect) != 5 or any(not isinstance(v, int) for v in rect):
                raise ValueError("Each rectangle must contain integer x0,y0,x1,y1,plane")
            x0, y0, x1, y1, plane = rect
            if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height and 0 <= plane <= planes):
                raise ValueError("Rectangle lies outside the captured scan")
        if self.pattern in {"custom", "hand_drawn"} and not self.rectangles:
            raise ValueError("Draw at least one stimulation region")
        if self.pattern in {"custom", "hand_drawn"} and not self.scan:
            raise ValueError("Capture the scan configuration before preparing a custom mask")

    def options(self):
        self.validate()
        enabled = self.external_trigger_enabled
        if enabled is None:
            enabled = bool(self.external_arm_source)
        # MATLAB's raster generator consumes custom rectangles for both the
        # rectangle and hand-drawn editors; the schema retains the user-facing
        # hand_drawn type for round-tripping in the GUI.
        matlab_pattern = "custom" if self.pattern == "hand_drawn" else self.pattern
        options = dict(pattern=matlab_pattern, checkerSizePixels=self.checker_size,
                    lineBlockSize=self.stripe_height, everyNthVolume=self.every_nth_volume,
                    frameStartOffsetS=self.offset_us * 1e-6,
                    aomOpticalDelayS=self.aom_delay_us * 1e-6, offGuardS=self.guard_ms * 1e-3,
                    externalArmSource=self.external_arm_source if enabled else "",
                    simulateExternalTTL=False,
                    rectangles=self.rectangles, scanBasis=self.scan)
        for index, value in enumerate((self.laser1_power_pct, self.laser2_power_pct), 1):
            if value is not None:
                options[f"laser{index}PowerPct"] = value
        return options


class RasterLibrary:
    def __init__(self, path: Path):
        self.path = path

    def read(self):
        if not self.path.exists():
            return {"version": 1, "selected": "Default checkerboard", "patterns": {
                "Default checkerboard": asdict(RasterDesign())}}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("version") != 1 or data.get("selected") not in data.get("patterns", {}):
            raise ValueError(f"Invalid raster pattern library: {self.path}")
        return data

    def selected(self):
        data = self.read()
        return RasterDesign(**data["patterns"][data["selected"]])

    def save(self, name: str, design: RasterDesign):
        if not name.strip():
            raise ValueError("Enter a pattern name")
        design.validate()
        data = self.read()
        data["patterns"][name] = asdict(design)
        data["selected"] = name
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, filename = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2, allow_nan=False)
            os.replace(filename, self.path)
        finally:
            if os.path.exists(filename):
                os.unlink(filename)


def raster_command(action: str, design: RasterDesign | None = None, duration: float = 1.0) -> str:
    if action not in {"capture", "prep", "stimulate", "arm", "stop", "status", "reset", "reset_force", "shutdown", "imaging", "stimulation"}:
        raise ValueError("Unknown raster action")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Duration must be positive and finite")
    payload = json.dumps(design.options() if design else {}, separators=(",", ":"), allow_nan=False)
    return (f"disp(['RASTER_JSON ' jsonencode(optoRasterCommand({matlab_string(action)}, "
            f"{duration!r}, jsondecode({matlab_string(payload)})))]);")


def raster_result(lines):
    for line in lines:
        if line.startswith("RASTER_JSON "):
            return json.loads(line[len("RASTER_JSON "):])
    raise RuntimeError("MATLAB did not return raster status")
