from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.widgets import RectangleSelector
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
                            QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                            QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .raster import PATTERNS, RasterDesign
from .raster_schema import RasterSchema, RasterStimulus, load_raster_schema, save_raster_schema


class RasterWidget(QWidget):
    def __init__(self, control, parent=None):
        super().__init__(parent)
        self.control = control
        self.design = RasterDesign()
        self.schema = RasterSchema()
        self.schema_path = None
        self._schema_owned = False
        self._loading = False
        layout = QHBoxLayout(self)
        controls = QWidget()
        panel = QVBoxLayout(controls)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(controls)
        scroll.setMinimumWidth(420)
        scroll.setMaximumWidth(520)
        layout.addWidget(scroll, 1)
        self.schema_file = QLabel("Schema type: raster_stim • Unsaved schema")
        self.schema_file.setWordWrap(True)
        panel.addWidget(self.schema_file)
        file_buttons = QHBoxLayout()
        for title, callback in (("New raster schema", self.new_schema),
                                ("Open schema", self.open_schema), ("Save schema", self.save_schema)):
            button = QPushButton(title)
            button.clicked.connect(lambda _, callback=callback: callback())
            file_buttons.addWidget(button)
        panel.addLayout(file_buttons)
        form = QFormLayout()
        panel.addLayout(form)
        self.schema_name = QLineEdit(self.schema.name)
        self.path = QComboBox()
        self.saved = QComboBox()
        self.name = QLineEdit("Default checkerboard")
        self.pattern = QComboBox()
        self.pattern.addItems(PATTERNS)
        self.checker = self.integer(1, 512, 100)
        self.stripe = self.integer(1, 512, 10)
        self.interval = self.integer(1, 1000, 1)
        self.plane = self.integer(0, 1000, 0)
        self.plane.setSpecialValueText("All planes")
        self.duration = self.decimal(0.001, 3600, 1, 3)
        self.offset = self.decimal(-10000, 10000, 0, 3)
        self.aom = self.decimal(0, 10000, 1, 3)
        self.guard = self.decimal(0, 1000, 10, 3)
        self.external = QLineEdit()
        self.external.setPlaceholderText("Empty = next volume on ARM")
        self.trigger_mode = QComboBox()
        self.trigger_mode.addItems(["Next volume on ARM", "Wait for Trigger button", "External TTL"])
        self.external_enabled = QCheckBox("Enable external triggering")
        self.external_enabled.toggled.connect(self.external_toggled)
        self.trigger_mode.currentIndexChanged.connect(
            lambda index: self.external_enabled.setChecked(index != 0) if not self._loading else None)
        for label, widget in (("Schema name", self.schema_name), ("ScanImage path", self.path), ("Schema pattern", self.saved),
                              ("Pattern name", self.name), ("Pattern", self.pattern),
                              ("Checker size (pixels)", self.checker), ("Stripe height (pixels)", self.stripe),
                              ("Every Nth volume", self.interval), ("Preview / draw plane", self.plane),
                              ("Stimulus duration (s)", self.duration), ("Timing offset (µs)", self.offset),
                              ("AOM delay (µs)", self.aom), ("End guard (ms)", self.guard),
                              ("", self.external_enabled), ("Trigger mode", self.trigger_mode), ("External arm terminal", self.external)):
            form.addRow(label, widget)
        self.geometry = QLabel("Capture the scan configuration from MATLAB to begin.")
        self.geometry.setWordWrap(True)
        panel.addWidget(self.geometry)
        panel.addWidget(QLabel("Manual schema test: PREP → ARM → TRIGGER"))
        manual = QHBoxLayout()
        self.manual_buttons = {}
        for title, action in (("PREP", "prep"), ("ARM", "arm"), ("TRIGGER", "trigger"), ("STOP", "stop")):
            button = QPushButton(title)
            button.clicked.connect(lambda _, action=action: self.action(action))
            self.manual_buttons[action] = button
            manual.addWidget(button)
        panel.addLayout(manual)
        for buttons in (
            [("Refresh paths", self.refresh_paths), ("Capture scan from MATLAB", lambda: self.action("capture"))],
            [("Save and select for UDP", self.save), ("Clear rectangles", self.clear)],
            [("Reset counter (idle)", lambda: self.action("reset")), ("Stimulate", lambda: self.action("stimulate"))],
            [("Stimulation output", lambda: self.action("stimulation"))],
            [("Imaging output (continuous HIGH)", lambda: self.action("imaging"))],
            [("Status", lambda: self.action("status"))],
        ):
            row = QHBoxLayout()
            for title, callback in buttons:
                button = QPushButton(title)
                button.clicked.connect(callback)
                row.addWidget(button)
            panel.addLayout(row)
        note = QLabel("bvGUI opto_command: second comma-separated number = seconds. "
                      "Named UDP requests select a published schema and pattern. Duration uses resonant-clock ticks. "
                      "Reset the counter while idle before each new Grab. "
                      "Draw rectangles on the preview for a custom mask; plane 0 applies to all planes.")
        note.setWordWrap(True)
        panel.addWidget(note)
        self.status = QPlainTextEdit()
        self.status.setReadOnly(True)
        self.status.setMaximumHeight(150)
        panel.addWidget(self.status)
        figure = Figure(figsize=(6, 6), layout="constrained")
        self.canvas = FigureCanvasQTAgg(figure)
        self.axes = figure.add_subplot(111)
        layout.addWidget(self.canvas, 2)
        self.selector = RectangleSelector(self.axes, self.draw_rectangle, button=[1],
                                          minspanx=1, minspany=1, spancoords="data")
        self.path.currentTextChanged.connect(self.load_library)
        self.saved.currentTextChanged.connect(self.load_saved)
        for widget in (self.pattern,):
            widget.currentTextChanged.connect(self.preview)
        for widget in (self.checker, self.stripe, self.plane):
            widget.valueChanged.connect(self.preview)
        control.raster_result_ready.connect(self.result)
        control.config_combo.currentTextChanged.connect(lambda: QTimer.singleShot(0, self.refresh_paths))
        self.refresh_paths()

    @staticmethod
    def integer(low, high, value):
        widget = QSpinBox()
        widget.setRange(low, high)
        widget.setValue(value)
        return widget

    @staticmethod
    def decimal(low, high, value, decimals):
        widget = QDoubleSpinBox()
        widget.setDecimals(decimals)
        widget.setRange(low, high)
        widget.setValue(value)
        return widget

    def refresh_paths(self):
        previous = self.path.currentText()
        self.path.blockSignals(True)
        self.path.clear()
        self.path.addItems([name for name, runtime in self.control._runtimes.items()
                            if runtime.path_config.raster_enabled])
        if previous:
            self.path.setCurrentText(previous)
        self.path.blockSignals(False)
        self.load_library()

    def load_library(self):
        if self._schema_owned:
            self.refresh_schema_patterns()
            return
        try:
            if self.path.currentText():
                data = self.control.raster_library(self.path.currentText()).read()
                self.schema = RasterSchema(name="Machine raster patterns", selected_pattern=data["selected"],
                    patterns={name: RasterStimulus(design=RasterDesign(**design)) for name, design in data["patterns"].items()})
                self.schema_name.setText(self.schema.name)
        except Exception as exc:
            self.status.setPlainText(str(exc))
        self.refresh_schema_patterns()

    def refresh_schema_patterns(self):
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItems(self.schema.patterns)
        self.saved.setCurrentText(self.schema.selected_pattern)
        self.saved.blockSignals(False)
        self.load_saved()

    def load_saved(self):
        if not self.saved.currentText():
            return
        try:
            self.schema.selected_pattern = self.saved.currentText()
            stimulus = self.schema.patterns[self.schema.selected_pattern]
            # Keep editor mutations independent until Save/PREP snapshots them.
            from copy import deepcopy
            self.design = deepcopy(stimulus.design)
            self._loading = True
            self.duration.setValue(stimulus.duration_s)
            self.name.setText(self.saved.currentText())
            self.pattern.setCurrentText(self.design.pattern)
            for widget, value in ((self.checker, self.design.checker_size), (self.stripe, self.design.stripe_height),
                                  (self.interval, self.design.every_nth_volume), (self.offset, self.design.offset_us),
                                  (self.aom, self.design.aom_delay_us), (self.guard, self.design.guard_ms)):
                widget.setValue(value)
            self.external.setText(self.design.external_arm_source)
            self.trigger_mode.setCurrentIndex(1 if self.design.simulate_external_ttl else
                                             (2 if self.design.external_arm_source else 0))
            enabled = self.design.external_trigger_enabled
            self.external_enabled.setChecked(enabled if enabled is not None else self.trigger_mode.currentIndex() != 0)
            self._loading = False
            self.preview()
        except Exception as exc:
            self._loading = False
            self.status.setPlainText(str(exc))

    def edited_design(self):
        if self.external_enabled.isChecked() and self.trigger_mode.currentIndex() == 2 and not self.external.text().strip():
            raise ValueError("Enter the external TTL arm terminal")
        return RasterDesign(pattern=self.pattern.currentText(), checker_size=self.checker.value(),
                            stripe_height=self.stripe.value(), every_nth_volume=self.interval.value(),
                            offset_us=self.offset.value(), aom_delay_us=self.aom.value(),
                            guard_ms=self.guard.value(),
                            external_arm_source=self.external.text().strip() if self.trigger_mode.currentIndex() == 2 else "",
                            simulate_external_ttl=self.trigger_mode.currentIndex() == 1,
                            external_trigger_enabled=self.external_enabled.isChecked(),
                            rectangles=[r[:] for r in self.design.rectangles], scan=dict(self.design.scan))

    def save(self):
        try:
            if not self.path.currentText():
                raise ValueError("Select a raster-enabled ScanImage configuration first")
            self.control.raster_library(self.path.currentText()).save(self.name.text().strip(), self.edited_design())
            self.update_schema()
            self.publish_schema()
            self.refresh_schema_patterns()
            self.status.setPlainText("Saved and selected for bvGUI UDP stimulation.")
        except Exception as exc:
            QMessageBox.warning(self, "Raster pattern", str(exc))

    def external_toggled(self, checked):
        if self._loading:
            return
        if not checked:
            self.trigger_mode.setCurrentIndex(0)
        elif self.trigger_mode.currentIndex() == 0:
            self.trigger_mode.setCurrentIndex(1)

    def publish_schema(self):
        from .raster_schema import schema_filename
        directory = self.control._runtimes[self.path.currentText()].path_config.directory / "raster_schemas"
        save_raster_schema(directory / schema_filename(self.schema.name), self.schema)

    def update_schema(self):
        stimulus = RasterStimulus(self.duration.value(), self.edited_design())
        stimulus.validate()
        name = self.name.text().strip()
        if not name:
            raise ValueError("Enter a pattern name")
        self.schema.name = self.schema_name.text().strip()
        self.schema.patterns[name] = stimulus
        self.schema.selected_pattern = name
        self.schema.validate()
        self._schema_owned = True

    def new_schema(self):
        self.schema = RasterSchema()
        self.schema_path = None
        self._schema_owned = True
        self.schema_name.setText(self.schema.name)
        self.schema_file.setText("Schema type: raster_stim • Unsaved schema")
        self.refresh_schema_patterns()
        self.status.setPlainText("New raster schema. PREP → ARM → TRIGGER tests the selected pattern.")

    def open_schema(self, path=None):
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Open raster stimulus schema", "", "Raster schemas (*.yaml *.yml)")
        if not path:
            return
        try:
            self.schema = load_raster_schema(path)
            self.schema_path = Path(path)
            self._schema_owned = True
            self.schema_name.setText(self.schema.name)
            self.schema_file.setText(f"Schema type: raster_stim • {self.schema_path}")
            self.refresh_schema_patterns()
            self.status.setPlainText(f"Opened raster schema: {path}")
        except Exception as exc:
            QMessageBox.warning(self, "Raster schema", str(exc))

    def save_schema(self, path=None):
        if path is None:
            path = self.schema_path
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Save raster stimulus schema", "raster_schema.yaml", "Raster schemas (*.yaml *.yml)")
        if not path:
            return
        try:
            self.update_schema()
            save_raster_schema(path, self.schema)
            self.schema_path = Path(path)
            self.schema_file.setText(f"Schema type: raster_stim • {self.schema_path}")
            self.refresh_schema_patterns()
            self.status.setPlainText(f"Saved raster schema: {path}")
        except Exception as exc:
            QMessageBox.warning(self, "Raster schema", str(exc))

    def clear(self):
        self.design.rectangles.clear()
        self.preview()

    def draw_rectangle(self, press, release):
        if not self.design.scan:
            self.status.setPlainText("Capture scan configuration before drawing.")
            return
        if press.xdata is None or release.xdata is None:
            return
        width = int(self.design.scan["pixelsPerLine"])
        height = int(self.design.scan["linesPerFrame"])
        x0, x1 = sorted([max(0, min(width, round(v))) for v in (press.xdata, release.xdata)])
        y0, y1 = sorted([max(0, min(height, round(v))) for v in (press.ydata, release.ydata)])
        if x1 > x0 and y1 > y0:
            self.design.rectangles.append([x0, y0, x1, y1, self.plane.value()])
            self.pattern.setCurrentText("custom")
            self.preview()

    def preview(self, *_):
        if self._loading:
            return
        width = int(self.design.scan.get("pixelsPerLine", 512))
        height = int(self.design.scan.get("linesPerFrame", 512))
        planes = int(self.design.scan.get("framesPerVolume", 1))
        self.plane.setMaximum(planes)
        y, x = np.indices((height, width))
        pattern = self.pattern.currentText()
        if pattern == "checkerboard":
            mask = (x // self.checker.value() + y // self.checker.value()) % 2 == 0
        elif pattern == "stripes":
            mask = y // self.stripe.value() % 2 == 0
        elif pattern == "allhigh":
            mask = np.ones((height, width), dtype=bool)
        elif pattern == "center_strip_frames_1_3_5":
            first = (width - 100) // 2
            mask = (x >= first) & (x < first + 100) & (self.plane.value() in (0, 1, 3, 5))
        else:
            mask = np.zeros((height, width), dtype=bool)
            for x0, y0, x1, y1, plane in self.design.rectangles:
                if plane == 0 or self.plane.value() == 0 or plane == self.plane.value():
                    mask[y0:y1, x0:x1] = True
        self.axes.clear()
        self.axes.imshow(mask, cmap="gray", vmin=0, vmax=1, origin="upper", extent=(0, width, height, 0))
        self.axes.set(title="Requested mask (ideal pixels)", xlabel="X pixel", ylabel="Y pixel")
        self.canvas.draw_idle()
        self.geometry.setText(f"{width} × {height}, {planes} frames/volume. " +
                              ("Simulated scan basis." if self.design.scan.get("simulated") else
                               ("Captured from MATLAB." if self.design.scan else "No live scan captured.")))

    def action(self, action):
        path = self.path.currentText()
        if not path:
            self.status.setPlainText("Select a raster-enabled configuration in ScanImage Control.")
            return
        try:
            design = self.edited_design() if action in ("prep", "stimulate") else None
            if design:
                design.validate()
            duration = self.duration.value()
            def execute(name):
                try:
                    self.control.run_raster(name, action, design, duration)
                except Exception as exc:
                    self.control.raster_result_ready.emit(name, "error", {"error": str(exc)})
                    raise
            self.status.setPlainText(f"{action}…")
            self.control._spawn_action(path, f"raster {action}", execute)
        except Exception as exc:
            self.status.setPlainText(str(exc))

    def result(self, path, action, result):
        if path != self.path.currentText():
            return
        if action == "capture":
            self.design.scan = result
            self.preview()
        self.status.setPlainText(json.dumps(result, indent=2))
