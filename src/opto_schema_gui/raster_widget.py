from __future__ import annotations

import json
from dataclasses import asdict

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.widgets import RectangleSelector
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                            QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                            QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .raster import PATTERNS, RasterDesign


class RasterWidget(QWidget):
    def __init__(self, control, parent=None):
        super().__init__(parent)
        self.control = control
        self.design = RasterDesign()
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
        form = QFormLayout()
        panel.addLayout(form)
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
        for label, widget in (("ScanImage path", self.path), ("Saved pattern", self.saved),
                              ("Pattern name", self.name), ("Pattern", self.pattern),
                              ("Checker size (pixels)", self.checker), ("Stripe height (pixels)", self.stripe),
                              ("Every Nth volume", self.interval), ("Preview / draw plane", self.plane),
                              ("Manual duration (s)", self.duration), ("Timing offset (µs)", self.offset),
                              ("AOM delay (µs)", self.aom), ("End guard (ms)", self.guard),
                              ("Trigger mode", self.trigger_mode), ("External arm terminal", self.external)):
            form.addRow(label, widget)
        self.geometry = QLabel("Capture the scan configuration from MATLAB to begin.")
        self.geometry.setWordWrap(True)
        panel.addWidget(self.geometry)
        for buttons in (
            [("Refresh paths", self.refresh_paths), ("Capture scan from MATLAB", lambda: self.action("capture"))],
            [("Save and select for UDP", self.save), ("Clear rectangles", self.clear)],
            [("Reset counter (idle)", lambda: self.action("reset")), ("PREP", lambda: self.action("prep"))],
            [("ARM", lambda: self.action("arm")), ("Stimulate", lambda: self.action("stimulate"))],
            [("Trigger", lambda: self.action("trigger")), ("Stimulation output", lambda: self.action("stimulation"))],
            [("Imaging output (continuous HIGH)", lambda: self.action("imaging"))],
            [("STOP stimulation", lambda: self.action("stop")), ("Status", lambda: self.action("status"))],
        ):
            row = QHBoxLayout()
            for title, callback in buttons:
                button = QPushButton(title)
                button.clicked.connect(callback)
                row.addWidget(button)
            panel.addLayout(row)
        note = QLabel("bvGUI opto_command: second comma-separated number = seconds. "
                      "UDP uses the saved selected pattern. Duration rounds up to whole volumes. "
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
        self.saved.blockSignals(True)
        self.saved.clear()
        try:
            if self.path.currentText():
                data = self.control.raster_library(self.path.currentText()).read()
                self.saved.addItems(data["patterns"])
                self.saved.setCurrentText(data["selected"])
        except Exception as exc:
            self.status.setPlainText(str(exc))
        self.saved.blockSignals(False)
        self.load_saved()

    def load_saved(self):
        if not self.path.currentText() or not self.saved.currentText():
            self.design = RasterDesign()
            self.preview()
            return
        try:
            data = self.control.raster_library(self.path.currentText()).read()
            self.design = RasterDesign(**data["patterns"][self.saved.currentText()])
            self._loading = True
            self.name.setText(self.saved.currentText())
            self.pattern.setCurrentText(self.design.pattern)
            for widget, value in ((self.checker, self.design.checker_size), (self.stripe, self.design.stripe_height),
                                  (self.interval, self.design.every_nth_volume), (self.offset, self.design.offset_us),
                                  (self.aom, self.design.aom_delay_us), (self.guard, self.design.guard_ms)):
                widget.setValue(value)
            self.external.setText(self.design.external_arm_source)
            self.trigger_mode.setCurrentIndex(1 if self.design.simulate_external_ttl else
                                             (2 if self.design.external_arm_source else 0))
            self._loading = False
            self.preview()
        except Exception as exc:
            self._loading = False
            self.status.setPlainText(str(exc))

    def edited_design(self):
        if self.trigger_mode.currentIndex() == 2 and not self.external.text().strip():
            raise ValueError("Enter the external TTL arm terminal")
        return RasterDesign(pattern=self.pattern.currentText(), checker_size=self.checker.value(),
                            stripe_height=self.stripe.value(), every_nth_volume=self.interval.value(),
                            offset_us=self.offset.value(), aom_delay_us=self.aom.value(),
                            guard_ms=self.guard.value(),
                            external_arm_source=self.external.text().strip() if self.trigger_mode.currentIndex() == 2 else "",
                            simulate_external_ttl=self.trigger_mode.currentIndex() == 1,
                            rectangles=[r[:] for r in self.design.rectangles], scan=dict(self.design.scan))

    def save(self):
        try:
            if not self.path.currentText():
                raise ValueError("Select a raster-enabled ScanImage configuration first")
            self.control.raster_library(self.path.currentText()).save(self.name.text().strip(), self.edited_design())
            self.load_library()
            self.status.setPlainText("Saved and selected for bvGUI UDP stimulation.")
        except Exception as exc:
            QMessageBox.warning(self, "Raster pattern", str(exc))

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
                              ("Captured from MATLAB." if self.design.scan else "No live scan captured."))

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
