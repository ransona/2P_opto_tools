from __future__ import annotations

import json
import configparser
from copy import deepcopy
from pathlib import Path

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.widgets import RectangleSelector
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QDialog,
    QDialogButtonBox,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .raster import PATTERNS, RasterDesign
from .raster_schema import (
    RasterSchema,
    RasterStimulus,
    load_raster_schema,
    save_raster_schema,
    raster_schema_path,
)


def plane_mask(design, scan, plane):
    width, height = (
        int(scan.get("pixelsPerLine", 512)),
        int(scan.get("linesPerFrame", 512)),
    )
    y, x = np.indices((height, width))
    if design.pattern == "checkerboard":
        return (x // design.checker_size + y // design.checker_size) % 2 == 0
    if design.pattern == "stripes":
        return y // design.stripe_height % 2 == 0
    if design.pattern == "allhigh":
        return np.ones((height, width), dtype=bool)
    if design.pattern in {"center_strip_frames_1_3_5", "center_strip_all_frames"}:
        first = (width - 100) // 2
        return (x >= first) & (x < first + 100) & (design.pattern == "center_strip_all_frames" or plane in (1, 3, 5))
    mask = np.zeros((height, width), dtype=bool)
    for x0, y0, x1, y1, target in design.rectangles:
        if target in (0, plane):
            mask[y0:y1, x0:x1] = True
    return mask


def draw_mask_background(axes, frame):
    """Display-only horizontal flip and robust contrast for mask reference frames."""
    frame = np.asarray(frame)
    finite = frame[np.isfinite(frame)]
    low, high = np.percentile(finite, [1, 99]) if finite.size else (0.0, 1.0)
    if high <= low:
        high = low + 1.0
    return axes.imshow(np.fliplr(frame), cmap="gray", origin="upper", vmin=low, vmax=high)


class HandDrawDialog(QDialog):
    """Edit one plane's binary mask over an optional rolling-average frame."""

    def __init__(self, mask, frame=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hand-drawn raster mask")
        self.resize(850, 760)
        self.mask = np.asarray(mask, dtype=bool).copy()
        self.frame = None if frame is None else np.asarray(frame)
        self.erase = False
        self.brush_size = 20
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Brush (pixels)"))
        self.brush = QSpinBox()
        self.brush.setRange(1, 200)
        self.brush.setValue(20)
        self.brush.valueChanged.connect(lambda value: setattr(self, "brush_size", int(value)))
        controls.addWidget(self.brush)
        self.erase_button = QPushButton("Erase")
        self.erase_button.setCheckable(True)
        self.erase_button.toggled.connect(lambda checked: setattr(self, "erase", bool(checked)))
        controls.addWidget(self.erase_button)
        self.fill_button = QPushButton("Fill")
        self.fill_button.setCheckable(True)
        self.fill_button.setToolTip("Click to fill a connected blank region. Enable Erase to clear a connected mask region.")
        controls.addWidget(self.fill_button)
        clear = QPushButton("Clear mask")
        clear.clicked.connect(self.clear_mask)
        controls.addWidget(clear)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.figure = Figure(figsize=(7, 7), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout.addWidget(self.canvas, 1)
        self.axes = self.figure.add_subplot(111)
        self.axes.set_axis_off()
        self._pressed = False
        self._draw()
        self.canvas.mpl_connect("button_press_event", self._press)
        self.canvas.mpl_connect("button_release_event", self._release)
        self.canvas.mpl_connect("motion_notify_event", self._move)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def clear_mask(self):
        self.mask.fill(False)
        self._draw()

    def _draw(self):
        self.axes.clear()
        self.axes.set_axis_off()
        if self.frame is not None and self.frame.shape == self.mask.shape:
            draw_mask_background(self.axes, self.frame)
        else:
            self.axes.imshow(np.zeros_like(self.mask), cmap="gray", vmin=0, vmax=1, origin="upper")
        overlay = np.ma.masked_where(~self.mask, self.mask)
        self.axes.imshow(overlay, cmap="autumn", alpha=0.55, vmin=0, vmax=1, origin="upper")
        self.axes.set_xlim(0, self.mask.shape[1])
        self.axes.set_ylim(self.mask.shape[0], 0)
        self.canvas.draw_idle()

    def _paint(self, event):
        if event.inaxes is not self.axes or event.xdata is None or event.ydata is None:
            return
        radius = max(1, self.brush_size // 2)
        x = int(round(event.xdata))
        y = int(round(event.ydata))
        yy, xx = np.ogrid[: self.mask.shape[0], : self.mask.shape[1]]
        region = (xx - x) ** 2 + (yy - y) ** 2 <= radius ** 2
        self.mask[region] = not self.erase
        self._draw()

    def _press(self, event):
        if event.button == 1:
            if self.fill_button.isChecked():
                self._pressed = False
                self._fill(event)
                return
            self._pressed = True
            self._paint(event)

    def _fill(self, event):
        if event.inaxes is not self.axes or event.xdata is None or event.ydata is None:
            return
        x, y = int(round(event.xdata)), int(round(event.ydata))
        if not (0 <= x < self.mask.shape[1] and 0 <= y < self.mask.shape[0]):
            return
        value = not self.erase
        if self.mask[y, x] == value:
            return
        from scipy.ndimage import binary_propagation

        seed = np.zeros_like(self.mask)
        seed[y, x] = True
        # Four-connected pixels prevent fill leaking through diagonal corners.
        region = binary_propagation(seed, mask=self.mask == self.mask[y, x])
        self.mask[region] = value
        self._draw()

    def _move(self, event):
        if self._pressed:
            self._paint(event)

    def _release(self, event):
        if event.button == 1:
            self._pressed = False


class RasterWidget(QWidget):
    def __init__(self, control, parent=None):
        super().__init__(parent)
        self.control = control
        self.schema = RasterSchema()
        self.schema_path = None
        self.design = RasterDesign()
        self._active_pattern = None
        self._loading = False
        self._busy = False
        self._pat_running = False
        self._dirty = False
        self._selectors = []
        self._hand_masks = {}
        self._reference_frames = {}
        layout = QHBoxLayout(self)
        controls = QWidget()
        panel = QVBoxLayout(controls)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(controls)
        scroll.setMinimumWidth(440)
        scroll.setMaximumWidth(540)
        layout.addWidget(scroll, 1)
        self.schema_file = QLabel("Raster schema • unsaved")
        self.schema_file.setWordWrap(True)
        panel.addWidget(self.schema_file)
        # Pattern selection is always at the top, ahead of schema settings.
        navigation = QHBoxLayout()
        self.previous_pattern = QPushButton("←")
        self.next_pattern = QPushButton("→")
        self.saved = QComboBox()
        self.previous_pattern.clicked.connect(lambda: self.move_pattern(-1))
        self.next_pattern.clicked.connect(lambda: self.move_pattern(1))
        for widget in (self.previous_pattern, self.saved, self.next_pattern):
            navigation.addWidget(widget)
        panel.addLayout(navigation)
        self._buttons(
            panel,
            [
                ("Add pattern", self.add_pattern),
                ("Copy pattern", self.copy_pattern),
                ("Delete pattern", self.delete_pattern),
            ],
        )
        self._buttons(
            panel,
            [
                ("New schema", self.new_schema),
                ("Open schema", self.open_schema),
                ("Save schema", self.save_schema),
            ],
        )
        self._buttons(panel, [("Save as…", self.save_as)])
        schema_form = QFormLayout()
        panel.addLayout(schema_form)
        self.schema_name = QLineEdit(self.schema.name)
        self.mouse_id = QLineEdit("TEST")
        self.common_schema = QCheckBox("Common schema — shared across mice")
        self.path = QComboBox()
        self.offset = self.decimal(-10000, 10000, 0, 3)
        self.aom = self.decimal(0, 10000, 1, 3)
        for label, widget in (
            ("Schema name", self.schema_name),
            ("Mouse ID", self.mouse_id),
            ("", self.common_schema),
            ("ScanImage path", self.path),
            ("Schema timing offset (µs)", self.offset),
            ("Schema AOM delay (µs)", self.aom),
        ):
            schema_form.addRow(label, widget)
        self.config_label = QLabel("Scan config: capture from MATLAB before running")
        self.config_label.setWordWrap(True)
        panel.addWidget(self.config_label)
        self.storage_label = QLabel()
        self.storage_label.setWordWrap(True)
        panel.addWidget(self.storage_label)
        self._buttons(
            panel,
            [("Capture / bind MATLAB scan config", lambda: self.action("capture"))],
        )
        panel.addWidget(QLabel("Selected pattern"))
        form = QFormLayout()
        panel.addLayout(form)
        self.name = QLineEdit()
        self.pattern = QComboBox()
        for pattern_name in PATTERNS:
            self.pattern.addItem("Hand drawn" if pattern_name == "hand_drawn" else pattern_name, pattern_name)
        self.checker = self.integer(1, 512, 100)
        self.stripe = self.integer(1, 512, 10)
        self.interval = self.integer(1, 1000, 1)
        self.plane = self.integer(0, 1000, 0)
        self.plane.setSpecialValueText("All planes")
        self.duration = self.decimal(0.001, 3600, 1, 3)
        self.laser1_power = QLineEdit()
        self.laser2_power = QLineEdit()
        for widget in (self.laser1_power, self.laser2_power):
            widget.setPlaceholderText("Unchanged")
            widget.setToolTip("ScanImage beam power (%), 0–100. Blank leaves this laser unchanged. Restored after playback or stop.")
            widget.textChanged.connect(self.mark_dirty)
        self.guard = self.decimal(0, 1000, 10, 3)
        self.brush_size = self.integer(1, 200, 20)
        self.capture_frames_button = QPushButton("Load rolling-average frames from MATLAB")
        self.background_channel = QComboBox()
        for channel in range(1, 5):
            self.background_channel.addItem(f"Channel {channel}", channel)
        preferences = configparser.ConfigParser()
        preferences.read(self.control.repo_root / "config.ini", encoding="utf-8")
        try:
            channel = preferences.getint("raster", "background_channel", fallback=1)
        except ValueError:
            channel = 1
        self.background_channel.setCurrentIndex(max(0, self.background_channel.findData(channel)))
        self.background_channel.currentIndexChanged.connect(self._background_channel_changed)
        self.capture_frames_button.clicked.connect(self.capture_reference_frames)
        self.capture_frames_button.setEnabled(False)
        self.external = QLineEdit()
        self.external_enabled = QCheckBox("Enable external triggering")
        self.trigger_mode = QComboBox()
        self.trigger_mode.addItems(
            ["Next volume on ARM", "External TTL"]
        )
        for label, widget in (
            ("Pattern name", self.name),
            ("Mask type", self.pattern),
            ("Duration (s)", self.duration),
            ("Laser 1 power (%)", self.laser1_power),
            ("Laser 2 power (%)", self.laser2_power),
            ("Checker size (pixels)", self.checker),
            ("Stripe height (pixels)", self.stripe),
            ("Every Nth volume", self.interval),
            ("Draw into plane", self.plane),
            ("End guard (ms)", self.guard),
            ("Brush size (pixels)", self.brush_size),
            ("Background channel", self.background_channel),
            ("", self.external_enabled),
            ("Trigger mode", self.trigger_mode),
            ("External arm terminal", self.external),
        ):
            form.addRow(label, widget)
        self.geometry = QLabel()
        self.geometry.setWordWrap(True)
        panel.addWidget(self.geometry)
        panel.addWidget(QLabel("PREP → ARM → next volume (after physical TTL if enabled)"))
        manual = QHBoxLayout()
        self.manual_buttons = {}
        for title, action in (
            ("PREP", "prep"),
            ("ARM", "arm"),
            ("PAT", "pat"),
            ("STOP", "stop"),
        ):
            button = QPushButton(title)
            button.clicked.connect(lambda _, action=action: self.action(action))
            manual.addWidget(button)
            self.manual_buttons[action] = button
        panel.addLayout(manual)
        self._buttons(
            panel,
            [("Refresh paths", self.refresh_paths), ("Clear rectangles", self.clear)],
        )
        form.addRow("", self.capture_frames_button)
        panel.addWidget(QLabel("Hand drawn: double-click a plane preview to edit its mask"))
        self._buttons(
            panel,
            [
                ("Reset counter (idle)", lambda: self.action("reset")),
                ("Force reset counter", lambda: self.action("reset_force")),
                ("Stimulate", lambda: self.action("stimulate")),
            ],
        )
        self._buttons(
            panel,
            [
                ("Stimulation output", lambda: self.action("stimulation")),
                ("Status", lambda: self.action("status")),
            ],
        )
        self._buttons(
            panel,
            [("Imaging output (continuous HIGH)", lambda: self.action("imaging"))],
        )
        self.status = QPlainTextEdit()
        self.status.setReadOnly(True)
        self.status.setMaximumHeight(150)
        panel.addWidget(self.status)
        preview_scroll = QScrollArea()
        preview_scroll.setWidgetResizable(True)
        self.figure = Figure(figsize=(6, 10), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        preview_scroll.setWidget(self.canvas)
        layout.addWidget(preview_scroll, 2)
        self.axes = None
        self.plane_axes = []
        self.saved.currentTextChanged.connect(self.select_pattern)
        self.path.currentTextChanged.connect(lambda: None)
        self.common_schema.toggled.connect(self.common_toggled)
        self.external_enabled.toggled.connect(self.external_toggled)
        self.trigger_mode.currentIndexChanged.connect(
            lambda i: (
                self.external_enabled.setChecked(i != 0) if not self._loading else None
            )
        )
        for widget in (self.schema_name, self.mouse_id):
            widget.textChanged.connect(self.storage_changed)
        for widget in (self.name, self.external):
            widget.textChanged.connect(self.mark_dirty)
        for widget in (self.duration, self.interval, self.offset, self.aom, self.guard):
            widget.valueChanged.connect(self.mark_dirty)
        self.pattern.currentTextChanged.connect(self.preview)
        self.pattern.currentTextChanged.connect(self._hand_mode_changed)
        for widget in (self.checker, self.stripe, self.plane):
            widget.valueChanged.connect(self.preview)
        self.brush_size.valueChanged.connect(self.mark_dirty)
        self.canvas.mpl_connect("button_press_event", self._preview_double_click)
        control.raster_result_ready.connect(self.result)
        control.raster_frames_ready.connect(self.reference_frames_result)
        control.config_combo.currentTextChanged.connect(
            lambda: QTimer.singleShot(0, self.refresh_paths)
        )
        self.refresh_paths()
        self.load_saved()
        self.storage_changed()
        self._dirty = False

    def _buttons(self, panel, buttons):
        row = QHBoxLayout()
        for title, callback in buttons:
            button = QPushButton(title)
            button.clicked.connect(lambda _, callback=callback: callback())
            row.addWidget(button)
        panel.addLayout(row)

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

    def mark_dirty(self, *_):
        if not self._loading:
            self._dirty = True

    def storage_changed(self, *_):
        self.mark_dirty()
        try:
            path = raster_schema_path(
                self.control.save_root,
                self.mouse_id.text().strip(),
                self.schema_name.text().strip(),
                self.common_schema.isChecked(),
            )
            self.storage_label.setText("Schema location: " + str(path))
        except ValueError as exc:
            self.storage_label.setText(str(exc))

    def common_toggled(self, checked):
        self.mouse_id.setEnabled(not checked)
        self.storage_changed()

    def refresh_paths(self):
        previous = self.path.currentText()
        self.path.blockSignals(True)
        self.path.clear()
        self.path.addItems(
            [
                name
                for name, runtime in self.control._runtimes.items()
                if runtime.path_config.raster_enabled
            ]
        )
        if previous:
            self.path.setCurrentText(previous)
        self.path.blockSignals(False)
        # Machine config changes never replace a loaded/edited raster schema.
        if not self.saved.count():
            self.refresh_schema_patterns()

    def refresh_schema_patterns(self):
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItems(self.schema.patterns)
        self.saved.setCurrentText(self.schema.selected_pattern)
        self.saved.blockSignals(False)
        self.load_saved()

    def sync_schema_settings(self):
        self.schema.name = self.schema_name.text().strip()
        self.schema.mouse_id = self.mouse_id.text().strip()
        self.schema.common_schema = self.common_schema.isChecked()
        self.schema.offset_us = self.offset.value()
        self.schema.aom_delay_us = self.aom.value()

    def edited_design(self):
        if (
            self.external_enabled.isChecked()
            and self.trigger_mode.currentIndex() == 1
            and not self.external.text().strip()
        ):
            raise ValueError("Enter the external TTL arm terminal")
        return RasterDesign(
            pattern=self.pattern_key(),
            checker_size=self.checker.value(),
            stripe_height=self.stripe.value(),
            every_nth_volume=self.interval.value(),
            offset_us=self.offset.value(),
            aom_delay_us=self.aom.value(),
            laser1_power_pct=self._optional_power(self.laser1_power, 1),
            laser2_power_pct=self._optional_power(self.laser2_power, 2),
            guard_ms=self.guard.value(),
            external_arm_source=self.external.text().strip()
            if self.trigger_mode.currentIndex() == 1
            else "",
            simulate_external_ttl=False,
            external_trigger_enabled=self.external_enabled.isChecked(),
            rectangles=self._hand_rectangles() if self.pattern_key() == "hand_drawn" else deepcopy(self.design.rectangles),
            scan=deepcopy(self.schema.scan_config),
        )

    @staticmethod
    def _optional_power(widget, index):
        text = widget.text().strip()
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"Laser {index} power must be blank or a percentage from 0 to 100")
        if not np.isfinite(value) or not 0 <= value <= 100:
            raise ValueError(f"Laser {index} power must be blank or a percentage from 0 to 100")
        return value

    def _hand_rectangles(self):
        """Convert painted masks to compact row-run rectangles for MATLAB."""
        rectangles = []
        for plane, mask in sorted(self._hand_masks.items()):
            active = {}
            for y, row in enumerate(np.asarray(mask, dtype=bool)):
                runs = []
                start = None
                for x, value in enumerate(np.r_[row, False]):
                    if value and start is None:
                        start = x
                    elif not value and start is not None:
                        runs.append((start, x))
                        start = None
                next_active = {}
                for run in runs:
                    if run in active:
                        next_active[run] = active[run]
                    else:
                        next_active[run] = y
                for run, y0 in active.items():
                    if run not in next_active:
                        rectangles.append([run[0], y0, run[1], y, plane])
                active = next_active
            for (x0, x1), y0 in active.items():
                rectangles.append([x0, y0, x1, mask.shape[0], plane])
        return rectangles

    def _hand_mode_changed(self, value):
        is_hand = self.pattern_key() == "hand_drawn"
        self.capture_frames_button.setEnabled(is_hand and bool(self.path.currentText()))
        if is_hand:
            self._ensure_hand_masks()
            if not self._loading and self.path.currentText() and not self._reference_frames:
                QTimer.singleShot(0, self.capture_reference_frames)
        self.preview()

    def _ensure_hand_masks(self):
        scan = self.schema.scan_config
        width = int(scan.get("pixelsPerLine", 512))
        height = int(scan.get("linesPerFrame", 512))
        planes = int(scan.get("framesPerVolume", 1))
        for plane in range(1, planes + 1):
            self._hand_masks.setdefault(plane, np.zeros((height, width), dtype=bool))
        self._hand_masks = {
            plane: mask for plane, mask in self._hand_masks.items() if plane <= planes
        }

    def _preview_double_click(self, event):
        if self.pattern_key() != "hand_drawn" or not event.dblclick:
            return
        if event.inaxes not in self.plane_axes:
            return
        plane = self.plane_axes.index(event.inaxes) + 1
        self._ensure_hand_masks()
        dialog = HandDrawDialog(self._hand_masks[plane], self._reference_frames.get(plane), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._hand_masks[plane] = dialog.mask
            self.mark_dirty()
            self.preview()

    def capture_reference_frames(self):
        path = self.path.currentText()
        if not path or self.pattern_key() != "hand_drawn":
            return
        channel = int(self.background_channel.currentData())
        self.status.setPlainText(f"Loading channel {channel} rolling-average frames from MATLAB…")
        self.capture_frames_button.setEnabled(False)

        def execute(name):
            try:
                frames = self.control.capture_raster_display_frames(name, channel=channel)
                self.control.raster_frames_ready.emit(name, frames)
            except Exception as exc:
                self.control.raster_frames_ready.emit(name, {"error": str(exc)})
                raise

        self.control._spawn_action(path, "capture rolling-average frames", execute)

    def _background_channel_changed(self, *_):
        preferences = configparser.ConfigParser()
        path = self.control.repo_root / "config.ini"
        preferences.read(path, encoding="utf-8")
        if not preferences.has_section("raster"):
            preferences.add_section("raster")
        preferences.set("raster", "background_channel", str(self.background_channel.currentData()))
        with path.open("w", encoding="utf-8") as stream:
            preferences.write(stream)
        self._reference_frames = {}
        self.preview()
        self.capture_reference_frames()

    def pattern_key(self):
        return str(self.pattern.currentData() or self.pattern.currentText())

    def reference_frames_result(self, path, frames):
        if path != self.path.currentText():
            return
        self.capture_frames_button.setEnabled(True)
        if isinstance(frames, dict) and "error" in frames:
            self.status.setPlainText("Rolling-average frame capture failed: " + str(frames["error"]))
            return
        self._reference_frames = {
            index + 1: np.asarray(frame) for index, frame in enumerate(frames)
        }
        self.status.setPlainText(
            f"Loaded {len(self._reference_frames)} rolling-average plane frame(s) from MATLAB"
        )
        self.preview()

    def commit_pattern(self):
        self.sync_schema_settings()
        if self._active_pattern is None:
            return
        name = self.name.text().strip()
        if not name:
            raise ValueError("Enter a pattern name")
        if name != self._active_pattern and name in self.schema.patterns:
            raise ValueError("Another pattern already has that name")
        stimulus = RasterStimulus(self.duration.value(), self.edited_design())
        # Allow incomplete masks to stay in an unsaved draft while navigating.
        old = self._active_pattern
        self.schema.patterns = {
            name if key == old else key: stimulus if key == old else val
            for key, val in self.schema.patterns.items()
        }
        self.schema.selected_pattern = name
        self._active_pattern = name

    def select_pattern(self, name):
        if self._loading or not name or name == self._active_pattern:
            return
        try:
            self.commit_pattern()
            self.schema.selected_pattern = name
            self.refresh_schema_patterns()
        except Exception as exc:
            self.status.setPlainText(str(exc))
            self.saved.blockSignals(True)
            self.saved.setCurrentText(self._active_pattern)
            self.saved.blockSignals(False)

    def move_pattern(self, direction):
        index = self.saved.currentIndex() + direction
        if 0 <= index < self.saved.count():
            self.saved.setCurrentIndex(index)

    def load_saved(self):
        self._loading = True
        self._active_pattern = self.schema.selected_pattern
        stimulus = self.schema.effective_stimulus()
        self.design = deepcopy(stimulus.design)
        self.schema_name.setText(self.schema.name)
        self.mouse_id.setText(self.schema.mouse_id)
        self.common_schema.setChecked(self.schema.common_schema)
        self.mouse_id.setEnabled(not self.schema.common_schema)
        self.offset.setValue(self.schema.offset_us)
        self.aom.setValue(self.schema.aom_delay_us)
        self.name.setText(self._active_pattern)
        self.pattern.setCurrentIndex(max(0, self.pattern.findData(self.design.pattern)))
        self.duration.setValue(stimulus.duration_s)
        for widget, value in ((self.laser1_power, self.design.laser1_power_pct),
                              (self.laser2_power, self.design.laser2_power_pct)):
            widget.setText("" if value is None else f"{value:g}")
        for widget, value in (
            (self.checker, self.design.checker_size),
            (self.stripe, self.design.stripe_height),
            (self.interval, self.design.every_nth_volume),
            (self.guard, self.design.guard_ms),
        ):
            widget.setValue(value)
        self.external.setText(self.design.external_arm_source)
        enabled = self.design.external_trigger_enabled
        self.trigger_mode.setCurrentIndex(
            1 if self.design.external_arm_source else 0
        )
        self.external_enabled.setChecked(
            enabled if enabled is not None else self.trigger_mode.currentIndex() != 0
        )
        self._hand_masks = {}
        if self.design.pattern == "hand_drawn":
            self._ensure_hand_masks()
            for plane in self._hand_masks:
                self._hand_masks[plane] = plane_mask(self.design, self.schema.scan_config, plane)
        self._loading = False
        self.previous_pattern.setEnabled(self.saved.currentIndex() > 0)
        self.next_pattern.setEnabled(self.saved.currentIndex() < self.saved.count() - 1)
        self.preview()
        self.storage_changed()

    def unique_name(self, base):
        name = base
        index = 2
        while name in self.schema.patterns:
            name = f"{base}_{index}"
            index += 1
        return name

    def add_pattern(self):
        try:
            self.commit_pattern()
            name = self.unique_name("pattern")
            self.schema.patterns[name] = RasterStimulus()
            self.schema.selected_pattern = name
            self.refresh_schema_patterns()
            self._dirty = True
        except Exception as exc:
            self.status.setPlainText(str(exc))

    def copy_pattern(self):
        try:
            self.commit_pattern()
            name = self.unique_name(self._active_pattern + "_copy")
            self.schema.patterns[name] = deepcopy(
                self.schema.patterns[self._active_pattern]
            )
            self.schema.selected_pattern = name
            self.refresh_schema_patterns()
            self._dirty = True
        except Exception as exc:
            self.status.setPlainText(str(exc))

    def delete_pattern(self):
        if len(self.schema.patterns) <= 1:
            self.status.setPlainText("A schema must contain at least one pattern")
            return
        self.commit_pattern()
        self.schema.patterns.pop(self._active_pattern)
        self.schema.selected_pattern = next(iter(self.schema.patterns))
        self.refresh_schema_patterns()
        self._dirty = True

    def update_schema(self):
        self.commit_pattern()
        self.schema.validate()

    def confirm_discard(self):
        if not self._dirty:
            return True
        return (
            QMessageBox.question(
                self,
                "Unsaved raster schema",
                "Discard unsaved raster edits?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            == QMessageBox.StandardButton.Discard
        )

    def new_schema(self):
        if not self.confirm_discard():
            return
        self.schema = RasterSchema()
        self.schema_path = None
        self._active_pattern = None
        self._hand_masks = {}
        self._reference_frames = {}
        self.refresh_schema_patterns()
        self._dirty = False
        self.schema_file.setText("Raster schema • unsaved")

    def open_schema(self, path=None):
        if path is None:
            if not self.confirm_discard():
                return
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Open raster schema",
                str(self.control.schema_root),
                "Raster schemas (*.yaml *.yml)",
            )
        if not path:
            return
        try:
            schema = load_raster_schema(path)
            self.schema = schema
            self.schema_path = Path(path)
            self._active_pattern = None
            self._hand_masks = {}
            self._reference_frames = {}
            self.refresh_schema_patterns()
            self._dirty = False
            self.schema_file.setText("Raster schema • " + str(self.schema_path))
            self.status.setPlainText(
                "Opened raster schema. Capture/bind a MATLAB config if unbound."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Raster schema", str(exc))

    def save_schema(self, path=None):
        try:
            self.update_schema()
            if path is None:
                path = raster_schema_path(
                    self.control.save_root,
                    self.schema.mouse_id,
                    self.schema.name,
                    self.schema.common_schema,
                )
            target = Path(path)
            # Never silently replace another schema when naming/scope changes.
            if target.exists() and (
                self.schema_path is None
                or target.resolve() != self.schema_path.resolve()
            ):
                if (
                    QMessageBox.question(
                        self,
                        "Overwrite raster schema",
                        f"Replace existing raster schema '{target}'?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    != QMessageBox.StandardButton.Yes
                ):
                    return False
            save_raster_schema(target, self.schema)
            self.schema_path = target
            self.refresh_schema_patterns()
            self._dirty = False
            self.schema_file.setText("Raster schema • " + str(self.schema_path))
            self.status.setPlainText("Saved schema: " + str(path))
            return True
        except Exception as exc:
            QMessageBox.warning(self, "Raster schema", str(exc))
            return False

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save raster schema as",
            str(self.schema_path or self.control.save_root / "schema.yaml"),
            "Raster schemas (*.yaml *.yml)",
        )
        if path:
            self.save_schema(path)

    def save(self):
        return self.save_schema()

    def external_toggled(self, checked):
        if self._loading:
            return
        if not checked:
            self.trigger_mode.setCurrentIndex(0)
        elif self.trigger_mode.currentIndex() == 0:
            self.trigger_mode.setCurrentIndex(1)
        self.mark_dirty()

    def clear(self):
        if self.pattern_key() == "hand_drawn":
            self._ensure_hand_masks()
            for mask in self._hand_masks.values():
                mask.fill(False)
        else:
            self.design.rectangles.clear()
        self.preview()

    def draw_rectangle(self, press, release, plane=None):
        if not self.schema.scan_config:
            self.status.setPlainText(
                "Capture/bind a MATLAB scan configuration before drawing"
            )
            return
        if press.xdata is None or release.xdata is None:
            return
        scan = self.schema.scan_config
        width = int(scan["pixelsPerLine"])
        height = int(scan["linesPerFrame"])
        x0, x1 = sorted(
            max(0, min(width, round(v))) for v in (press.xdata, release.xdata)
        )
        y0, y1 = sorted(
            max(0, min(height, round(v))) for v in (press.ydata, release.ydata)
        )
        if x1 > x0 and y1 > y0:
            target = (
                self.plane.value()
                if plane is None or self.plane.value() == 0
                else plane
            )
            self.design.rectangles.append([x0, y0, x1, y1, target])
            self.pattern.setCurrentText("custom")
            self.preview()

    def preview(self, *_):
        if self._loading:
            return
        self.mark_dirty()
        scan = self.schema.scan_config
        width = int(scan.get("pixelsPerLine", 512))
        height = int(scan.get("linesPerFrame", 512))
        planes = int(scan.get("framesPerVolume", 1))
        self.plane.setMaximum(planes)
        if self.pattern_key() == "hand_drawn":
            self._ensure_hand_masks()
        # Rebuild only when plane count changes so drawing callbacks stay stable.
        if len(self.plane_axes) != planes:
            for selector in self._selectors:
                selector.disconnect_events()
            self._selectors = []
            self.figure.clear()
            self.plane_axes = list(np.atleast_1d(self.figure.subplots(planes, 1)))
            self.axes = self.plane_axes[0]
            self.canvas.setMinimumHeight(planes * 330)
            for index, axes in enumerate(self.plane_axes, 1):
                self._selectors.append(
                    RectangleSelector(
                        axes,
                        lambda press, release, plane=index: self.draw_rectangle(
                            press, release, plane
                        ),
                        button=[1],
                        minspanx=1,
                        minspany=1,
                        spancoords="data",
                    )
                )
        design = RasterDesign(
            pattern=self.pattern_key(),
            checker_size=self.checker.value(),
            stripe_height=self.stripe.value(),
            rectangles=self.design.rectangles,
        )
        for index, axes in enumerate(self.plane_axes, 1):
            mask = (
                self._hand_masks.get(index, np.zeros((height, width), dtype=bool))
                if self.pattern_key() == "hand_drawn"
                else plane_mask(design, scan, index)
            )
            axes.clear()
            axes.set_axis_off()
            frame = self._reference_frames.get(index)
            if self.pattern_key() == "hand_drawn" and frame is not None and frame.shape == mask.shape:
                draw_mask_background(axes, frame)
                axes.imshow(np.ma.masked_where(~mask, mask), cmap="autumn", alpha=0.55,
                            vmin=0, vmax=1, origin="upper")
            else:
                axes.imshow(mask, cmap="gray", vmin=0, vmax=1, origin="upper",
                            extent=(0, width, height, 0))
            if axes.images:
                axes.images[-1].set_extent((0, width, height, 0))
            axes.set(
                title=f"Plane {index} — {'hand-drawn mask over rolling average' if self.pattern_key() == 'hand_drawn' else 'requested mask'}",
                xlabel="X pixel",
                ylabel="Y pixel",
            )
        self.canvas.draw_idle()
        self.geometry.setText(
            f"{width} × {height}, {planes} frames/volume. All planes shown vertically."
        )
        self.config_label.setText(
            "Associated MATLAB config: " + str(scan.get("configFile", "not bound"))
        )
        self.capture_frames_button.setEnabled(self.pattern_key() == "hand_drawn" and bool(self.path.currentText()))

    def action(self, action):
        path = self.path.currentText()
        if not path:
            self.status.setPlainText("Select a raster-enabled ScanImage path first")
            return
        if self._busy:
            self.status.setPlainText("Wait for the current raster action to finish")
            return
        try:
            design = None
            duration = 1.0
            if action in ("prep", "stimulate", "pat"):
                self.update_schema()
                self.schema.validate(for_run=True)
                stimulus = self.schema.effective_stimulus()
                design = stimulus.design
                duration = stimulus.duration_s
            if action == "capture":
                self.commit_pattern()
            self._busy = True
            self._pat_running = action == "pat"

            def execute(name):
                try:
                    if action == "pat":
                        # PAT prepares and arms; hardware decides the start.
                        self.control.run_raster(name, "prep", design, duration)
                        self.control.run_raster(name, "arm")
                    else:
                        self.control.run_raster(name, action, design, duration)
                except Exception as exc:
                    self.control.raster_result_ready.emit(
                        name, "error", {"error": str(exc)}
                    )
                    raise

            if action == "reset_force":
                self.status.setPlainText("Stopping stimulation and resetting counter during Grab; plane phase will be unknown…")
            else:
                self.status.setPlainText(action + "…")
            self.control._spawn_action(path, "raster " + action, execute)
        except Exception as exc:
            self._busy = False
            self.status.setPlainText(str(exc))

    def result(self, path, action, result):
        if path != self.path.currentText():
            return
        if self._pat_running and action == "prep":
            # PAT is a single user action; retain busy state until ARM
            # completes rather than exposing the intermediate results.
            return
        if self._pat_running and action == "arm":
            self._pat_running = False
            result = dict(result) if isinstance(result, dict) else {"result": result}
            result["action"] = "pat"
        if action == "error":
            self._pat_running = False
        self._busy = False
        if action == "capture":
            self.schema.scan_config = deepcopy(result)
            self.design.scan = deepcopy(result)
            self.preview()
        self.status.setPlainText(json.dumps(result, indent=2))
