"""Preview a fit of ScanImage's own recorded phase points, independently of Raster offsets."""
import numpy as np
from PyQt6.QtWidgets import QDialog, QVBoxLayout, QFormLayout, QSpinBox, QLabel, QPushButton, QPlainTextEdit


def fit_scanimage_phase(internal, fit_first, fit_last, apply_first, apply_last):
    if fit_first > fit_last or apply_first > apply_last:
        raise ValueError("Range starts must not exceed range ends")
    zooms = np.atleast_1d(internal.get("zooms", [])).astype(float)
    phases = np.atleast_1d(internal.get("phaseS", [])).astype(float)
    recorded = np.atleast_1d(internal.get("recorded", [])).astype(bool)
    if zooms.size != phases.size or recorded.size != zooms.size:
        raise ValueError("Reopen the phase plot to load recorded ScanImage calibration points")
    selected = recorded & np.isfinite(zooms) & np.isfinite(phases) & (zooms >= fit_first) & (zooms <= fit_last)
    if np.unique(zooms[selected]).size < 2:
        raise ValueError("Select at least two recorded ScanImage phase points; interpolated values are excluded")
    slope, intercept = np.polyfit(zooms[selected], phases[selected], 1)
    targets = np.arange(apply_first, apply_last + 1)
    predicted = slope * targets + intercept
    rate = float(internal["sampleRateHz"])
    if not np.isfinite(rate) or rate <= 0:
        raise ValueError("Invalid ScanImage phase clock")
    # MATLAB round uses ties away from zero.
    samples = predicted * rate
    quantized = np.sign(samples) * np.floor(np.abs(samples) + .5) / rate
    return dict(zooms=targets.tolist(), phaseS=quantized.tolist(), expected=internal,
                slopeS=float(slope), interceptS=float(intercept),
                sourceZooms=zooms[selected].tolist(), sourcePhaseS=phases[selected].tolist())


class ScanImagePhaseFitDialog(QDialog):
    def __init__(self, control, path, internal):
        super().__init__(control)
        self.control, self.path, self.internal = control, path, internal
        self.request = None
        self.busy = False
        self.setWindowTitle(f"Linear fit — ScanImage internal phase — {path}")
        self.resize(620, 500)
        layout = QVBoxLayout(self)
        note = QLabel("Fit recorded ScanImage phase points versus zoom. Choose a separate target range to smooth or extrapolate. Raster pattern timing offsets are not modified.")
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        layout.addLayout(form)
        recorded = np.atleast_1d(internal.get("recorded", [])).astype(bool)
        zooms = np.atleast_1d(internal.get("zooms", [])).astype(float)
        available = zooms[recorded] if recorded.size == zooms.size else np.array([])
        first = max(1, int(np.ceil(available.min()))) if available.size else 1
        last = max(first, int(np.floor(available.max()))) if available.size else 2
        self.ranges = []
        for label, value in (("Fit from zoom", first), ("Fit through zoom", last),
                             ("Apply from zoom", first), ("Apply through zoom", last)):
            spin = QSpinBox()
            spin.setRange(1, 1000)
            spin.setValue(value)
            spin.valueChanged.connect(self.invalidate)
            self.ranges.append(spin)
            form.addRow(label, spin)
        preview = QPushButton("Preview linear fit")
        preview.clicked.connect(self.preview)
        layout.addWidget(preview)
        self.preview_button = preview
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output)
        self.apply_button = QPushButton("Apply fit and save ScanImage phase map")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        layout.addWidget(self.apply_button)
        control.raster_phase_fit_ready.connect(self.result)

    def invalidate(self, *_):
        self.request = None
        self.apply_button.setEnabled(False)
        self.output.setPlainText("Preview the updated ranges before applying.")

    def preview(self):
        try:
            self.request = fit_scanimage_phase(self.internal, *(s.value() for s in self.ranges))
            r = self.request
            self.output.setPlainText(
                f"Source zooms: {r['sourceZooms']}\n"
                f"Phase (µs) = {r['slopeS']*1e6:+.6f} × zoom {r['interceptS']*1e6:+.6f}\n\n"
                "Proposed values (rounded to the ScanImage clock):\n" +
                "\n".join(f"Zoom {z}: {p*1e6:+.4f} µs" for z, p in zip(r['zooms'], r['phaseS'])) +
                "\n\nApplying requires ScanImage idle and raster stimulation stopped. A backup will be saved before writing.")
            self.apply_button.setEnabled(True)
        except Exception as exc:
            self.request = None
            self.apply_button.setEnabled(False)
            self.output.setPlainText(str(exc))

    def apply(self):
        if self.request is None or self.busy:
            return
        self.busy = True
        for widget in [*self.ranges, self.preview_button, self.apply_button]:
            widget.setEnabled(False)
        self.output.appendPlainText("\nApplying and saving…")
        request = self.request
        self.control._spawn_action(self.path, "apply ScanImage phase fit",
            lambda path: self.control._apply_scanimage_phase_fit(path, request))

    def result(self, path, result):
        if path != self.path or not self.busy:
            return
        self.busy = False
        if result.get("error"):
            self.output.appendPlainText("\nFailed: " + result["error"])
            self.preview_button.setEnabled(True)
            for widget in self.ranges:
                widget.setEnabled(True)
        else:
            self.output.appendPlainText("\nScanImage phase map saved. Backup: " + result["backupPath"] +
                                       "\nThe phase plot has been refreshed. Reopen this fit window for another update.")
