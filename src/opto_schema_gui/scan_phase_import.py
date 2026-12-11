"""Preview copying a saved phase table into the currently loaded CFG."""
import ntpath
from copy import deepcopy

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from .scan_phase_records import (available_phase_records, comparison_text,
                                 lookup_phases, phase_record_from_file, prepare_import_record)


class ScanPhaseImportDialog(QDialog):
    def __init__(self, control, path_name, internal, root):
        super().__init__(control)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.control, self.path_name, self.internal = control, path_name, deepcopy(internal)
        self.path_config = control._runtimes[path_name].path_config
        self.records = available_phase_records(root, self.path_config.machine_name)
        self.selected = None
        self.busy = False
        self.setWindowTitle(f'Import scan phase — {path_name}')
        self.resize(900, 650)
        layout = QVBoxLayout(self)
        target = QLabel('Target: ' + str(internal.get('configFile', '')))
        target.setWordWrap(True); layout.addWidget(target)
        row = QHBoxLayout()
        self.sources = QComboBox()
        for record in self.records:
            self.sources.addItem(self.label(record))
        row.addWidget(self.sources, 1)
        self.browse = QPushButton('Browse…')
        self.browse.clicked.connect(self.browse_source)
        row.addWidget(self.browse); layout.addLayout(row)
        self.source = QLabel(); self.source.setWordWrap(True); layout.addWidget(self.source)
        self.figure = Figure(figsize=(8, 3), layout='constrained')
        self.canvas = FigureCanvasQTAgg(self.figure); self.axes = self.figure.subplots()
        layout.addWidget(self.canvas, 1)
        self.comparison = QPlainTextEdit(); self.comparison.setReadOnly(True)
        self.comparison.setMaximumHeight(150); layout.addWidget(self.comparison)
        self.feedback = QLabel(); self.feedback.setWordWrap(True); layout.addWidget(self.feedback)
        buttons = QHBoxLayout()
        self.apply_button = QPushButton('Apply to current configuration')
        self.apply_button.clicked.connect(self.apply)
        buttons.addWidget(self.apply_button)
        close = QPushButton('Close'); close.clicked.connect(self.close); buttons.addWidget(close)
        layout.addLayout(buttons)
        self.sources.currentIndexChanged.connect(self.preview)
        control.raster_phase_record_ready.connect(self.result)
        self.preview(self.sources.currentIndex())

    @staticmethod
    def label(record):
        return (f"{record['identity'][1]} / {record['identity'][2]} — "
                f"{ntpath.basename(record['phase']['configFile'])} — {record.get('savedAt', '')}")

    def browse_source(self):
        filename, _ = QFileDialog.getOpenFileName(self, 'Select source phase record or its ScanImage CFG',
            str(self.path_config.directory), 'Phase records or configurations (*.json *.cfg)')
        if not filename:
            return
        try:
            record = phase_record_from_file(filename, self.records)
            self.records.append(record)
            self.sources.addItem(self.label(record))
            self.sources.setCurrentIndex(len(self.records) - 1)
        except Exception as exc:
            self.selected = None
            self.apply_button.setEnabled(False)
            self.feedback.setText(str(exc))

    def preview(self, index):
        self.selected = None
        self.apply_button.setEnabled(False)
        self.axes.clear()
        if not 0 <= index < len(self.records):
            self.source.setText('No saved phase records found. Save a phase record in the source configuration, or browse to one.')
            self.canvas.draw_idle(); return
        source = self.records[index]
        try:
            prepared = prepare_import_record(source, self.path_config, self.internal)
            self.source.setText('Source: ' + source['phase']['configFile'])
            self.comparison.setPlainText(comparison_text(prepared, self.internal))
            zooms = np.atleast_1d(self.internal.get('lookupZooms', []))
            volts = np.atleast_1d(self.internal.get('lookupVoltages', []))
            if zooms.size and len(volts):
                current = lookup_phases(self.internal, volts) if np.atleast_1d(self.internal.get('mapVoltages', [])).size else []
                if current:
                    self.axes.plot(zooms, np.asarray(current)*1e6, 'o-', label='Current ScanImage')
                self.axes.plot(zooms, np.asarray(lookup_phases(prepared['phase'], volts))*1e6,
                               's--', label='Source table')
            else:
                self.axes.plot(self.internal.get('mapVoltages', []),
                               np.asarray(self.internal.get('mapPhaseS', []))*1e6, 'o-', label='Current ScanImage')
                self.axes.plot(prepared['phase']['mapVoltages'], np.asarray(prepared['phase']['mapPhaseS'])*1e6,
                               's--', label='Source table')
            self.axes.set(xlabel='ScanImage zoom' if zooms.size else 'Resonant voltage (V)', ylabel='Scan phase (µs)')
            self.axes.grid(True, alpha=.3); self.axes.legend()
            self.feedback.setText('Copies the complete phase table and lookup mode. The current table is backed up; '
                                  'a separate GUI record is saved for the target configuration.')
            self.selected = source
            self.apply_button.setEnabled(not self.busy)
        except Exception as exc:
            self.source.setText('Source: ' + str(source.get('phase', {}).get('configFile', 'unknown')))
            self.comparison.clear(); self.feedback.setText(str(exc))
        self.canvas.draw_idle()

    def apply(self):
        if self.selected is None or self.busy:
            return
        source = deepcopy(self.selected)
        self.busy = True
        for widget in (self.apply_button, self.sources, self.browse):
            widget.setEnabled(False)
        self.feedback.setText('Applying scan-phase table to the current configuration…')
        self.control._spawn_action(self.path_name, 'import scan phase from another config',
            lambda name: self.control._raster_phase_record_action(name, 'import', self.internal, source))

    def result(self, path_name, result):
        if path_name != self.path_name or not self.busy or result.get('action') != 'import':
            return
        self.busy = False
        self.feedback.setText(result.get('error') or result.get('message', ''))
        if result.get('error'):
            self.sources.setEnabled(True); self.browse.setEnabled(True)
            self.apply_button.setEnabled(self.selected is not None)
        else:
            self.accept()  # The refreshed phase plot displays the saved target record.
