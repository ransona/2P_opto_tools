"""Confirmed Raster mode state shared by the path dropdown and pop-out."""
from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QButtonGroup, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class RasterModeControl(QObject):
    changed = pyqtSignal()
    polled = pyqtSignal(int, object)

    def __init__(self, control, path):
        super().__init__(control)
        self.control, self.path = control, path
        self.mode = None
        self.error = ""
        self.confirmed = False
        self.switching = False
        self.polling = False
        self.revision = 0
        self.dialog = None
        self.disposed = False
        self.polled.connect(self._polled)
        control.raster_result_ready.connect(self.result)

    def request(self, mode):
        if self.switching or self.disposed:
            return
        self.switching = True
        self.error = ""
        self.revision += 1
        self.changed.emit()
        self.control._spawn_action(self.path, f"set Raster output mode: {mode}",
            lambda path: self.control._set_raster_output_mode(path, mode))

    def result(self, path, action, result):
        if self.disposed or path != self.path or not isinstance(result, dict):
            return
        if action in {"imaging", "stimulation"}:
            self.revision += 1
            self.switching = False
            if result.get("error"):
                self.error = str(result["error"])
                self.changed.emit()
                return
        if result.get("outputMode") in {"imaging", "stimulation"}:
            self.mode = result["outputMode"]
            self.confirmed = True
            self.error = ""
            self.changed.emit()

    def poll(self):
        if self.disposed or self.polling or self.switching:
            return
        self.polling = True
        revision = self.revision

        def read():
            try:
                result = self.control._read_raster_output_mode(self.path)
            except Exception as exc:
                result = {"error": str(exc)}
            self.polled.emit(revision, result)

        threading.Thread(target=read, daemon=True).start()

    def _polled(self, revision, result):
        self.polling = False
        if self.disposed or self.switching or revision != self.revision or result is None:
            return
        if result.get("error"):
            self.confirmed = False
            self.error = str(result["error"])
            self.changed.emit()
        else:
            # Keep a failed-switch explanation visible until the next switch,
            # rather than erasing it on the next one-second status poll.
            error = self.error if self.confirmed else ""
            self.result(self.path, "status", result)
            if error:
                self.error = error
                self.changed.emit()

    def open(self):
        if self.dialog is None:
            self.dialog = RasterModeDialog(self)
        if not self.dialog.isVisible():
            self.confirmed = False
            self.error = ""
            self.changed.emit()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        self.poll()

    def dispose(self):
        if self.disposed:
            return
        self.disposed = True
        if self.dialog is not None:
            self.dialog.close()
        self.control.raster_result_ready.disconnect(self.result)


class RasterModeDialog(QDialog):
    def __init__(self, state):
        # A parented native window is minimized with its owner on Windows.
        # Keep this window independent; RasterModeControl.dispose closes it
        # explicitly on shutdown or when changing machine configuration.
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.state = state
        self.setWindowTitle(f"Raster laser mode — {state.path}")
        self.resize(430, 190)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"ScanImage path: {state.path}"))
        self.help_label = QLabel()
        self.help_label.setWordWrap(True)
        layout.addWidget(self.help_label)
        switch_row = QHBoxLayout()
        switch_row.setSpacing(0)
        self.mode_buttons = {}
        self.button_group = QButtonGroup(self)
        for mode, title in (("stimulation", "Raster stimulation"), ("imaging", "Imaging")):
            button = QPushButton(title)
            button.setCheckable(True)
            button.setMinimumHeight(90)
            active_color = "#1d4ed8" if mode == "stimulation" else "#166534"
            active_border = "#1e40af" if mode == "stimulation" else "#14532d"
            button.setStyleSheet(
                "QPushButton {font-size: 20px; font-weight: bold; padding: 12px; "
                "border: 2px solid #64748b; background: #e2e8f0; color: #334155;} "
                f"QPushButton:checked {{background: {active_color}; color: white; border-color: {active_border};}} "
                "QPushButton:disabled:!checked {color: #64748b; background: #e2e8f0;}"
            )
            button.clicked.connect(lambda _, mode=mode: self.select_mode(mode))
            self.button_group.addButton(button)
            self.mode_buttons[mode] = button
            switch_row.addWidget(button)
        layout.addLayout(switch_row)
        self.progress_label = QLabel()
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.progress_label)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #b91c1c;")
        layout.addWidget(self.error_label)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(state.poll)
        state.changed.connect(self.refresh)
        self.refresh()

    def select_mode(self, mode):
        # A click requests a change; the highlighted position remains the
        # confirmed MATLAB mode until that change succeeds.
        self.refresh()
        if self.state.confirmed and not self.state.switching and mode != self.state.mode:
            self.state.request(mode)

    def refresh(self):
        state = self.state
        self.help_label.setText("Output is continuously HIGH." if state.mode == "imaging" else
            "Output is normally LOW, controlled by the pattern." if state.mode == "stimulation" else
            "Reading the current mode from MATLAB…")
        self.button_group.setExclusive(False)
        for mode, button in self.mode_buttons.items():
            button.setChecked(mode == state.mode)
            button.setEnabled(state.confirmed and not state.switching)
        self.button_group.setExclusive(True)
        self.progress_label.setText("Switching…" if state.switching else
            "Checking current mode…" if not state.confirmed else "")
        self.progress_label.setVisible(bool(self.progress_label.text()))
        self.error_label.setText(state.error)
        self.error_label.setVisible(bool(state.error))

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)
