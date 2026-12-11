"""Browse zoom calibration captures at a useful image size."""
from functools import lru_cache

import numpy as np
import tifffile
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QStyle, QVBoxLayout


def _average_image(path, plane, frames_per_volume, first=1, last=None):
    stack = np.asarray(tifffile.imread(path))
    if stack.ndim == 2:
        stack = stack[None, ...]
    stack = stack[first - 1:last]
    pages = stack if plane <= 0 else stack[(plane - first) % frames_per_volume::frames_per_volume]
    if stack.ndim != 3 or not len(pages):
        raise ValueError("No image frames available for this plane")
    return np.mean(pages, axis=0, dtype=np.float64)


class RasterZoomCalibrationDialog(QDialog):
    def __init__(self, path_name, results, parent=None):
        super().__init__(parent)
        self.results = list(results)
        # Cache only four averaged images; do not retain entire TIFF stacks.
        self._average = lru_cache(maxsize=4)(_average_image)
        self.setWindowTitle(f"Raster zoom calibration — {path_name}")
        self.resize(1100, 750)
        layout = QVBoxLayout(self)
        navigation = QHBoxLayout()
        self.previous = QPushButton("Previous zoom")
        self.previous.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowLeft))
        self.previous.setAccessibleName("Previous zoom")
        self.next = QPushButton("Next zoom")
        self.next.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight))
        self.next.setAccessibleName("Next zoom")
        for button in (self.previous, self.next):
            button.setMinimumHeight(32)
        self.zoom = QComboBox()
        for index, result in enumerate(self.results):
            outcome = f" — {result['outcome']}" if result.get('outcome') else ''
            self.zoom.addItem(f"Zoom {result['zoom']}{outcome}  ({index + 1} of {len(self.results)})")
        navigation.addWidget(self.previous)
        navigation.addStretch()
        navigation.addWidget(self.zoom)
        navigation.addStretch()
        navigation.addWidget(self.next)
        layout.addLayout(navigation)
        self.summary = QLabel()
        self.summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.capture = QComboBox()
        self.capture.currentIndexChanged.connect(lambda _: self.show_capture())
        layout.addWidget(self.capture)
        self.figure = Figure(figsize=(11, 6), layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout.addWidget(self.canvas, 1)
        self.axes = self.figure.subplots(1, 2)
        legend = QLabel("Cyan: frame centre     Red: measured bar centre     ← / →: switch zoom")
        legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(legend)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        self.previous.clicked.connect(lambda: self.zoom.setCurrentIndex(self.zoom.currentIndex() - 1))
        self.next.clicked.connect(lambda: self.zoom.setCurrentIndex(self.zoom.currentIndex() + 1))
        self.zoom.currentIndexChanged.connect(self.show_zoom)
        self._shortcuts = []
        for key, button in (("Left", self.previous), ("Right", self.next)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda button=button: button.click() if button.isEnabled() else None)
            self._shortcuts.append(shortcut)
        self.show_zoom(0)

    def show_zoom(self, index):
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(0 <= index < len(self.results) - 1)
        if not 0 <= index < len(self.results):
            return
        item = self.results[index]
        self.capture.blockSignals(True)
        self.capture.clear()
        if 'baseline' in item:
            self._baseline = item['baseline']
            self._captures = [item.get('selected', self._baseline)]
            self.capture.addItem('Retained result')
            for trial in item.get('trials', []):
                self._captures.append(trial)
                self.capture.addItem(f"Trial: {trial['label']} — {trial['fit']['appliedOffsetS']*1e6:+.3f} µs")
            for key, label in (('baselineRepeat', 'Baseline repeat'), ('candidateConfirmation', 'Candidate confirmation')):
                if key in item:
                    self._captures.append(item[key]); self.capture.addItem(label)
        else:
            self._baseline = dict(fit=item.get('fit', {}), tif_path=item.get('tif_path', ''))
            self._captures = [dict(fit=item.get('confirmation', {}), tif_path=item.get('confirmation_tif', ''))]
            self.capture.addItem('Confirmation')
        self.capture.setEnabled(len(self._captures) > 1)
        self.capture.blockSignals(False)
        self.show_capture()

    def show_capture(self):
        item = self.results[self.zoom.currentIndex()]
        selected = self._captures[max(0, self.capture.currentIndex())]
        before, after = self._baseline['fit'], selected['fit']
        if not before or not after:
            self.summary.setText(f"{item.get('outcome', 'Failed')}: {item.get('reason', 'No images available')}")
            for axis in self.axes:
                axis.clear(); axis.set_axis_off()
            self.canvas.draw_idle()
            return
        outcome = item.get('outcome', '')
        selected_offset = item.get('selectedOffsetS')
        status = (f"{outcome} — retained offset {selected_offset*1e6:+.3f} µs\n"
                  if selected_offset is not None else (f"{outcome}\n" if outcome else ''))
        reason = item.get('reason', '')
        if item.get('repeatabilityToleranceS') is not None:
            reason += f" (repeatability allowance {item['repeatabilityToleranceS']*1e6:.3f} µs)"
        self.summary.setText(
            status + f"Baseline delay: {before['firstLineCenterDelayS'] * 1e6:+.3f} µs     "
            f"Displayed delay: {after['firstLineCenterDelayS'] * 1e6:+.3f} µs\n" + reason
        )
        for axis, capture, measurement, title in zip(
            self.axes, (self._baseline, selected), (before, after), ('Baseline', self.capture.currentText())
        ):
            axis.clear()
            axis.set_title(f"Zoom {item['zoom']} — {title}")
            axis.set_axis_off()
            try:
                image = self._average(str(capture['tif_path']), int(measurement.get("fitPlane", 1)),
                                      int(measurement.get("framesPerVolume", 1)),
                                      int(capture.get('first_page', 1)), capture.get('last_page'))
                axis.imshow(image, cmap="gray")
                axis.axvline(image.shape[1] / 2 - 0.5, color="cyan", linewidth=0.8)
                axis.axvline(measurement["barCenterPixels"] - 0.5, color="red", linewidth=0.8)
            except Exception as exc:
                axis.text(0.5, 0.5, f"Image unavailable\n{exc}", ha="center", va="center",
                          wrap=True, transform=axis.transAxes)
        self.canvas.draw_idle()
