from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from copy import deepcopy
import ctypes
import configparser
import hashlib
import math
import html
import json
import os
import random
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import time
import traceback
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml
import numpy as np
import tifffile
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .legacy_matlab_codec import build_ready_message, extract_legacy_command
from .io import load_schema
from .raster import RasterDesign, RasterLibrary, opto_duration, raster_command, raster_result
from .raster_simulation import RasterSimulation
from .raster_mode import RasterModeControl
from .raster_phase_fit import ScanImagePhaseFitDialog
from .raster_calibration_view import RasterZoomCalibrationDialog
from .raster_calibration_search import parity_metrics, search_zoom, validate_capture_context
from .scan_phase_records import (cfg_identity, load_record, save_record,
                                 validate_record, lookup_phases, comparison_text, prepare_import_record)
from .scan_phase_import import ScanPhaseImportDialog
from .raster_protocol import (
    load_raster_calibration_offsets,
    load_raster_trigger_settings,
    resolve_raster_request,
    save_raster_calibration_offsets,
    replace_calibration_file,
)
from .matlab_bridge import (
    ExperimentContext,
    MachineConfig,
    MatlabSession,
    MatlabSessionError,
    MatlabSessionCancelled,
    PathConfig,
    autodetect_machine_name,
    build_abort_photostim_command,
    build_begin_slm_psf_diagnostic_command,
    build_begin_flatness_calibration_command,
    build_check_flatness_motor_command,
    build_check_flatness_calibration_status_command,
    build_check_slm_psf_volume_status_command,
    build_clear_integration_rois_command,
    build_clear_photostim_command,
    build_experiment_context,
    build_global_preamble,
    build_generate_photostim_grid_command,
    build_import_command,
    build_inspect_photostim_command,
    build_online_analysis_delta_command,
    build_prepare_schema_photostim_command,
    build_prepare_trial_waveform_command,
    build_photostim_sequence_status_command,
    build_raw_vdaq_do_test_status_command,
    build_restore_online_analysis_command,
    build_restore_slm_psf_diagnostic_command,
    build_restore_flatness_calibration_command,
    build_run_flatness_calibration_command,
    build_start_flatness_focus_command,
    build_stop_flatness_focus_command,
    build_run_script_command,
    build_run_slm_psf_volume_command,
    build_schema_payload_load_command,
    build_configure_online_analysis_command,
    build_start_trial_waveform_command,
    build_stop_trial_waveform_command,
    build_test_stim_waveform_command,
    build_test_stim_waveform_external_start_command_configurable,
    build_test_photostim_command,
    build_trial_waveform_status_command,
    build_trigger_photostim_command,
    build_warmup_photostim_command,
    build_arm_trial_waveform_command,
    configs_root,
    context_to_matlab_variables,
    get_config_root_setting,
    get_machine_default_config_name,
    is_config_root,
    list_config_names,
    list_machine_names,
    load_machine_config,
    matlab_string,
    matlab_engine,
    set_config_root_setting,
)
from .models import ExperimentProject, Pattern


MAX_UDP_DATAGRAM_BYTES = 65535
DIAGNOSTIC_LOG_UDP_MAX_LINES = 2000
DIAGNOSTIC_LOG_UDP_CHUNK_BYTES = 48 * 1024
DIAGNOSTIC_LOG_MAX_BYTES = 10 * 1024 * 1024
RESOURCE_LOG_MAX_BYTES = 10 * 1024 * 1024
RESOURCE_SAMPLE_INTERVAL_S = 5.0


class _WindowsMemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_uint32),
        ("memory_load", ctypes.c_uint32),
        ("total_phys", ctypes.c_ulonglong),
        ("available_phys", ctypes.c_ulonglong),
        ("total_page_file", ctypes.c_ulonglong),
        ("available_page_file", ctypes.c_ulonglong),
        ("total_virtual", ctypes.c_ulonglong),
        ("available_virtual", ctypes.c_ulonglong),
        ("available_extended_virtual", ctypes.c_ulonglong),
    ]

    def read(self) -> bool:
        self.length = ctypes.sizeof(self)
        global_memory_status_ex = ctypes.windll.kernel32.GlobalMemoryStatusEx
        global_memory_status_ex.argtypes = [ctypes.POINTER(_WindowsMemoryStatus)]
        global_memory_status_ex.restype = ctypes.c_bool
        return bool(global_memory_status_ex(ctypes.byref(self)))


class ScanImageSignals(QObject):
    log_message = pyqtSignal(str)
    simple_status_message = pyqtSignal(str)
    path_status = pyqtSignal(str, str)
    path_udp_log = pyqtSignal(str, str)
    waveform_test_result = pyqtSignal(str, int, int, int)
    show_connecting_dialog = pyqtSignal(str, str, object)
    update_connecting_dialog = pyqtSignal(str, str)
    hide_connecting_dialog = pyqtSignal(str)
    update_progress = pyqtSignal(str)
    update_status_ready = pyqtSignal(object, object)
    update_finished = pyqtSignal(bool, str)


@dataclass
class PreparedPhotostimState:
    schema_path: Path | None = None
    schema_name: str = ""
    exp_id: str = ""
    prepared_seq_nums: list[int] = field(default_factory=list)
    prepared_sequence_names: list[str] = field(default_factory=list)
    imported_pattern_names: list[str] = field(default_factory=list)
    pattern_to_schema_index: dict[str, int] = field(default_factory=dict)
    sequence_to_stimulus_group: dict[str, int] = field(default_factory=dict)
    sequence_to_stimulus_groups: dict[str, list[int]] = field(default_factory=dict)
    planned_trial_seq_nums: list[int | None] = field(default_factory=list)
    phase_mask_batch_size: int = 100
    phase_mask_batch_status: str = "idle"
    phase_mask_batch_error: str = ""
    phase_mask_batch_index: int = 0
    prepared_trial_start_index: int | None = None
    prepared_trial_stop_index: int | None = None
    prepared_opto_trial_indices: list[int] = field(default_factory=list)
    phase_mask_batch_pattern_names: list[str] = field(default_factory=list)
    triggered_seq_num: int | None = None
    triggered_sequence_name: str = ""
    triggered_stimulus_groups: list[int] = field(default_factory=list)
    triggered_insert_position: int | None = None
    triggered_idle_position: int | None = None
    remaining_expected_triggers: int | None = None
    ready_sequence_position: int | None = None
    ready_completed_sequences: int | None = None
    waveform_expected_done_time_s: float | None = None

    def reset(self) -> None:
        self.schema_path = None
        self.schema_name = ""
        self.exp_id = ""
        self.prepared_seq_nums = []
        self.prepared_sequence_names = []
        self.imported_pattern_names = []
        self.pattern_to_schema_index = {}
        self.sequence_to_stimulus_group = {}
        self.sequence_to_stimulus_groups = {}
        self.planned_trial_seq_nums = []
        self.phase_mask_batch_size = 100
        self.phase_mask_batch_status = "idle"
        self.phase_mask_batch_error = ""
        self.phase_mask_batch_index = 0
        self.prepared_trial_start_index = None
        self.prepared_trial_stop_index = None
        self.prepared_opto_trial_indices = []
        self.phase_mask_batch_pattern_names = []
        self.triggered_seq_num = None
        self.triggered_sequence_name = ""
        self.triggered_stimulus_groups = []
        self.triggered_insert_position = None
        self.triggered_idle_position = None
        self.remaining_expected_triggers = None
        self.ready_sequence_position = None
        self.ready_completed_sequences = None
        self.waveform_expected_done_time_s = None


@dataclass
class PhaseMaskBatchPlan:
    batch_index: int
    start_index: int
    stop_index: int
    opto_trial_indices: list[int]
    trial_seq_nums: list[int]
    seq_nums: list[int]
    sequence_names: list[str]
    pattern_names: list[str]
    pattern_to_schema_index: dict[str, int]


@dataclass
class ExperimentTrackingState:
    exp_id: str = ""
    schema_name: str = ""
    params: dict[str, object] = field(default_factory=dict)
    stimulus_conditions: list[dict[str, object]] = field(default_factory=list)
    trial_condition_indices: list[int] = field(default_factory=list)
    current_trial_order_index: int | None = None
    current_trial_index: int | None = None
    current_stimulus_condition: dict[str, object] | None = None

    def reset(self) -> None:
        self.exp_id = ""
        self.schema_name = ""
        self.params = {}
        self.stimulus_conditions = []
        self.trial_condition_indices = []
        self.current_trial_order_index = None
        self.current_trial_index = None
        self.current_stimulus_condition = None


@dataclass
class PathRuntime:
    path_config: PathConfig
    session: MatlabSession | None = None
    udp_listener: "UdpListener | None" = None
    raster_listener: "UdpListener | None" = None
    raster_simulation: RasterSimulation = field(default_factory=RasterSimulation)
    status: str = "stopped"
    launched: bool = False
    session_lost: bool = False
    session_loss_message: str = ""
    last_context: ExperimentContext | None = None
    prepared_photostim: PreparedPhotostimState = field(default_factory=PreparedPhotostimState)
    experiment_tracking: ExperimentTrackingState = field(default_factory=ExperimentTrackingState)
    lock: threading.Lock = field(default_factory=threading.Lock)
    experiment_update_lock: threading.Lock = field(default_factory=threading.Lock)
    software_trigger_stop: threading.Event | None = None
    software_trigger_thread: threading.Thread | None = None
    waveform_monitor_stop: threading.Event | None = None
    waveform_monitor_thread: threading.Thread | None = None


@dataclass
class OnlineAnalysisCellState:
    roi_name: str
    label: str
    x_um: float
    y_um: float
    z_um: float
    stim_z_um: float | None
    origin: str
    imaging_path: str
    origin_exp_id: str = ""
    origin_user_id: str = ""
    origin_processed_cell_id: int | None = None
    origin_suite2p_roi_id: int | None = None
    origin_plane_index: int | None = None
    origin_channel: int | None = None
    origin_roi_folder_name: str = ""
    origin_z_um: float | None = None
    pattern_names: list[str] = field(default_factory=list)


@dataclass
class OnlineAnalysisConditionState:
    index: int
    label: str
    sequence_name: str = ""
    seq_num: int | None = None
    stimulus_id: object | None = None
    supported: bool = False
    reason: str = ""
    cell_roi_names: list[str] = field(default_factory=list)
    cell_patterns: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class OnlineAnalysisSample:
    timestamp: float
    frame_number: int
    value: float
    host_monotonic: float
    host_wall_time: float


@dataclass
class OnlineAnalysisTrial:
    condition_index: int
    ordinal: int
    start_timestamp: float | None = None
    trigger_host_monotonic: float | None = None
    trigger_host_wall_time: float | None = None
    trigger_timestamp_by_roi: dict[str, float] = field(default_factory=dict)
    trigger_frame_by_roi: dict[str, int] = field(default_factory=dict)
    trigger_cursor_by_roi: dict[str, int] = field(default_factory=dict)
    samples_by_roi: dict[str, list[OnlineAnalysisSample]] = field(default_factory=dict)


@dataclass
class OnlineAnalysisState:
    enabled: bool = True
    imaging_path: str = ""
    requested_imaging_path: str = ""
    exp_id: str = ""
    configured: bool = False
    configuration_signature: str = ""
    pending_configuration_signature: str = ""
    channel: int = 1
    roi_diameter_px: int = 11
    pre_s: float = 1.0
    post_s: float = 3.0
    history_length: int = 1024
    # Integration values remain in ScanImage's circular history between
    # polls, so a modest poll rate avoids interrupting MATLAB acquisition
    # processing without dropping samples.
    poll_interval_s: float = 0.1
    last_error: str = ""
    conditions: dict[int, OnlineAnalysisConditionState] = field(default_factory=dict)
    cells_by_roi_name: dict[str, OnlineAnalysisCellState] = field(default_factory=dict)
    roi_names_in_order: list[str] = field(default_factory=list)
    last_cursors: list[int] = field(default_factory=list)
    last_frame_by_roi: dict[str, int] = field(default_factory=dict)
    recent_samples_by_roi: dict[str, deque[OnlineAnalysisSample]] = field(default_factory=dict)
    completed_trials_by_condition: dict[int, list[OnlineAnalysisTrial]] = field(default_factory=dict)
    trial_ordinal_by_condition: dict[int, int] = field(default_factory=dict)
    active_trial: OnlineAnalysisTrial | None = None
    current_condition_index: int | None = None
    poll_stop: threading.Event | None = None
    poll_thread: threading.Thread | None = None
    export_root: Path | None = None
    export_staging_path: Path | None = None
    export_output_path: Path | None = None
    export_exp_id: str = ""
    export_finalized: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def clear_runtime_buffers(self) -> None:
        self.last_cursors = []
        self.last_frame_by_roi = {}
        self.recent_samples_by_roi = {}
        self.completed_trials_by_condition = {}
        self.trial_ordinal_by_condition = {}
        self.active_trial = None
        self.roi_names_in_order = []

    def reset_export(self) -> None:
        self.export_root = None
        self.export_staging_path = None
        self.export_output_path = None
        self.export_exp_id = ""
        self.export_finalized = False


@dataclass
class TestSlmPatternWidgets:
    name_edit: QLineEdit
    overall_power_spin: QDoubleSpinBox
    duration_spin: QDoubleSpinBox
    spiral_width_spin: QDoubleSpinBox
    spiral_height_spin: QDoubleSpinBox
    cells_table: QTableWidget


@dataclass
class PathTabWidgets:
    tab: QWidget
    info_label: QLabel
    udp_text: QPlainTextEdit
    launch_btn: QPushButton
    focus_btn: QPushButton
    acquire_btn: QPushButton
    stop_acq_btn: QPushButton
    test_slm_btn: QPushButton
    inspect_slm_btn: QPushButton
    start_listener_btn: QPushButton
    stop_listener_btn: QPushButton


class UdpListener(threading.Thread):
    def __init__(self, path_name: str, host: str, port: int, signals: _ControlSignals, message_signal=None):
        super().__init__(daemon=True)
        self.path_name = path_name
        self.host = host
        self.port = port
        self.signals = signals
        self.message_signal = message_signal if message_signal is not None else signals.udp_message
        self._stop_event = threading.Event()
        self._socket: socket.socket | None = None

    def run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket = sock
        try:
            sock.bind((self.host, self.port))
            sock.settimeout(0.2)
            self.signals.log_message.emit(f"[{self.path_name}] UDP listener started on {self.host}:{self.port}")
            while not self._stop_event.is_set():
                try:
                    payload, address = sock.recvfrom(MAX_UDP_DATAGRAM_BYTES)
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    self.message_signal.emit(self.path_name, payload, address)
                except Exception as exc:  # pragma: no cover - defensive thread guard
                    self.signals.log_message.emit(
                        f"[{self.path_name}] UDP listener handler error: {exc}"
                    )
        finally:
            try:
                sock.close()
            except OSError:
                pass
            self.signals.log_message.emit(f"[{self.path_name}] UDP listener stopped")

    def stop(self) -> None:
        self._stop_event.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass

    def send(self, payload: bytes, address: tuple[str, int]) -> None:
        if self._socket is None:
            return
        try:
            self._socket.sendto(payload, address)
        except OSError:
            pass


class _ControlSignals(ScanImageSignals):
    udp_message = pyqtSignal(str, bytes, tuple)
    remote_prompt_response = pyqtSignal(str, str, object)
    matlab_session_lost = pyqtSignal(str, str)


class TestSlmDialog(QDialog):
    def __init__(self, send_callback: Callable[[list[dict[str, object]]], None], parent: QWidget | None = None):
        super().__init__(parent)
        self._send_callback = send_callback
        self.setWindowTitle("Test SLM Patterns")
        self.resize(900, 700)
        self._pattern_widgets: list[TestSlmPatternWidgets] = []
        self._build_ui()
        self._regenerate_patterns()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        config_box = QGroupBox("Random Pattern Settings")
        config_form = QFormLayout(config_box)
        self.pattern_count_spin = QSpinBox()
        self.pattern_count_spin.setRange(1, 50)
        self.pattern_count_spin.setValue(3)
        self.neuron_count_spin = QSpinBox()
        self.neuron_count_spin.setRange(1, 100)
        self.neuron_count_spin.setValue(3)
        self.range_min_spin = QDoubleSpinBox()
        self.range_min_spin.setRange(-100000.0, 100000.0)
        self.range_min_spin.setDecimals(4)
        self.range_min_spin.setValue(-50.0)
        self.range_max_spin = QDoubleSpinBox()
        self.range_max_spin.setRange(-100000.0, 100000.0)
        self.range_max_spin.setDecimals(4)
        self.range_max_spin.setValue(50.0)
        config_form.addRow("Pattern Count", self.pattern_count_spin)
        config_form.addRow("Neurons Per Pattern", self.neuron_count_spin)
        config_form.addRow("Min Coordinate", self.range_min_spin)
        config_form.addRow("Max Coordinate", self.range_max_spin)
        layout.addWidget(config_box)

        self.pattern_tabs = QTabWidget()
        layout.addWidget(self.pattern_tabs, 1)

        button_row = QHBoxLayout()
        self.generate_btn = QPushButton("Gen New Random Pattern")
        self.cross_btn = QPushButton("Gen Test Cross")
        self.send_btn = QPushButton("Send To ScanImage")
        self.cancel_btn = QPushButton("Cancel")
        button_row.addWidget(self.generate_btn)
        button_row.addWidget(self.cross_btn)
        button_row.addStretch(1)
        button_row.addWidget(self.send_btn)
        button_row.addWidget(self.cancel_btn)
        layout.addLayout(button_row)

        self.generate_btn.clicked.connect(self._regenerate_patterns)
        self.cross_btn.clicked.connect(self._generate_cross_patterns)
        self.send_btn.clicked.connect(self._send_if_valid)
        self.cancel_btn.clicked.connect(self.reject)

    def _random_value(self) -> float:
        low = self.range_min_spin.value()
        high = self.range_max_spin.value()
        if low > high:
            low, high = high, low
        return random.uniform(low, high)

    def _regenerate_patterns(self) -> None:
        self.pattern_tabs.clear()
        self._pattern_widgets = []
        pattern_count = self.pattern_count_spin.value()
        neuron_count = self.neuron_count_spin.value()
        for pattern_index in range(pattern_count):
            tab = QWidget()
            tab_layout = QVBoxLayout(tab)
            form_box = QGroupBox(f"Pattern {pattern_index + 1}")
            form = QFormLayout(form_box)
            name_edit = QLineEdit(f"test_pattern_{pattern_index + 1}")
            overall_power_spin = QDoubleSpinBox()
            overall_power_spin.setRange(0.0, 100.0)
            overall_power_spin.setDecimals(4)
            overall_power_spin.setValue(5.0)
            duration_spin = QDoubleSpinBox()
            duration_spin.setRange(0.0001, 9999.0)
            duration_spin.setDecimals(4)
            duration_spin.setValue(0.010)
            spiral_width_spin = QDoubleSpinBox()
            spiral_width_spin.setRange(0.0, 9999.0)
            spiral_width_spin.setDecimals(4)
            spiral_width_spin.setValue(10.0)
            spiral_height_spin = QDoubleSpinBox()
            spiral_height_spin.setRange(0.0, 9999.0)
            spiral_height_spin.setDecimals(4)
            spiral_height_spin.setValue(10.0)
            form.addRow("Name", name_edit)
            form.addRow("Overall Power", overall_power_spin)
            form.addRow("Duration (s)", duration_spin)
            form.addRow("Spiral Width", spiral_width_spin)
            form.addRow("Spiral Height", spiral_height_spin)
            tab_layout.addWidget(form_box)

            cells_table = QTableWidget(neuron_count, 4)
            cells_table.setHorizontalHeaderLabels(["X", "Y", "Z", "Relative Power"])
            cells_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            cells_table.horizontalHeader().setStretchLastSection(True)
            for row in range(neuron_count):
                cells_table.setItem(row, 0, QTableWidgetItem(f"{self._random_value():.4f}"))
                cells_table.setItem(row, 1, QTableWidgetItem(f"{self._random_value():.4f}"))
                cells_table.setItem(row, 2, QTableWidgetItem(f"{self._random_value():.4f}"))
                cells_table.setItem(row, 3, QTableWidgetItem(f"{random.uniform(0.5, 1.5):.4f}"))
            tab_layout.addWidget(QLabel("SLM Target Points"))
            tab_layout.addWidget(cells_table, 1)
            self.pattern_tabs.addTab(tab, f"Pattern {pattern_index + 1}")
            self._pattern_widgets.append(
                TestSlmPatternWidgets(
                    name_edit=name_edit,
                    overall_power_spin=overall_power_spin,
                    duration_spin=duration_spin,
                    spiral_width_spin=spiral_width_spin,
                    spiral_height_spin=spiral_height_spin,
                    cells_table=cells_table,
                )
            )

    def _generate_cross_patterns(self) -> None:
        self.pattern_tabs.clear()
        self._pattern_widgets = []
        pattern_count = self.pattern_count_spin.value()
        neuron_count = max(1, self.neuron_count_spin.value())
        low = self.range_min_spin.value()
        high = self.range_max_spin.value()
        if low > high:
            low, high = high, low
        center = 0.0
        left = low
        right = high
        down = low
        up = high
        base_cross = [
            (center, center, center),
            (center, up, center),
            (center, down, center),
            (left, center, center),
            (right, center, center),
        ]
        for pattern_index in range(pattern_count):
            tab = QWidget()
            tab_layout = QVBoxLayout(tab)
            form_box = QGroupBox(f"Pattern {pattern_index + 1}")
            form = QFormLayout(form_box)
            name_edit = QLineEdit(f"test_cross_{pattern_index + 1}")
            overall_power_spin = QDoubleSpinBox()
            overall_power_spin.setRange(0.0, 100.0)
            overall_power_spin.setDecimals(4)
            overall_power_spin.setValue(5.0)
            duration_spin = QDoubleSpinBox()
            duration_spin.setRange(0.0001, 9999.0)
            duration_spin.setDecimals(4)
            duration_spin.setValue(0.010)
            spiral_width_spin = QDoubleSpinBox()
            spiral_width_spin.setRange(0.0, 9999.0)
            spiral_width_spin.setDecimals(4)
            spiral_width_spin.setValue(10.0)
            spiral_height_spin = QDoubleSpinBox()
            spiral_height_spin.setRange(0.0, 9999.0)
            spiral_height_spin.setDecimals(4)
            spiral_height_spin.setValue(10.0)
            form.addRow("Name", name_edit)
            form.addRow("Overall Power", overall_power_spin)
            form.addRow("Duration (s)", duration_spin)
            form.addRow("Spiral Width", spiral_width_spin)
            form.addRow("Spiral Height", spiral_height_spin)
            tab_layout.addWidget(form_box)

            cells_table = QTableWidget(neuron_count, 4)
            cells_table.setHorizontalHeaderLabels(["X", "Y", "Z", "Relative Power"])
            cells_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            cells_table.horizontalHeader().setStretchLastSection(True)
            for row in range(neuron_count):
                x, y, z = base_cross[row % len(base_cross)]
                cells_table.setItem(row, 0, QTableWidgetItem(f"{x:.4f}"))
                cells_table.setItem(row, 1, QTableWidgetItem(f"{y:.4f}"))
                cells_table.setItem(row, 2, QTableWidgetItem(f"{z:.4f}"))
                cells_table.setItem(row, 3, QTableWidgetItem("1.0000"))
            tab_layout.addWidget(QLabel("SLM Target Points"))
            tab_layout.addWidget(cells_table, 1)
            self.pattern_tabs.addTab(tab, f"Pattern {pattern_index + 1}")
            self._pattern_widgets.append(
                TestSlmPatternWidgets(
                    name_edit=name_edit,
                    overall_power_spin=overall_power_spin,
                    duration_spin=duration_spin,
                    spiral_width_spin=spiral_width_spin,
                    spiral_height_spin=spiral_height_spin,
                    cells_table=cells_table,
                )
            )

    def _send_if_valid(self) -> None:
        try:
            patterns = self.gather_patterns()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Test SLM Pattern", str(exc))
            return
        self._send_callback(patterns)

    def gather_patterns(self) -> list[dict[str, object]]:
        patterns: list[dict[str, object]] = []
        for pattern_index, widgets in enumerate(self._pattern_widgets, start=1):
            cells: list[dict[str, float]] = []
            for row in range(widgets.cells_table.rowCount()):
                values: list[str] = []
                for col in range(widgets.cells_table.columnCount()):
                    item = widgets.cells_table.item(row, col)
                    values.append(item.text().strip() if item is not None else "")
                if any(not value for value in values):
                    raise ValueError(f"Pattern {pattern_index} cell row {row + 1} is incomplete.")
                try:
                    x, y, z, relative_power = (float(value) for value in values)
                except ValueError as exc:
                    raise ValueError(f"Pattern {pattern_index} cell row {row + 1} contains invalid numbers.") from exc
                if relative_power < 0:
                    raise ValueError(
                        f"Pattern {pattern_index} cell row {row + 1} must have Relative Power >= 0."
                    )
                if relative_power > 1:
                    raise ValueError(
                        f"Pattern {pattern_index} cell row {row + 1} must have Relative Power <= 1."
                    )
                cells.append(
                    {
                        "x": x,
                        "y": y,
                        "z": z,
                        "relative_power": relative_power,
                    }
                )
            name = widgets.name_edit.text().strip() or f"test_pattern_{pattern_index}"
            patterns.append(
                {
                    "name": name,
                    "overall_power": widgets.overall_power_spin.value(),
                    "duration_s": widgets.duration_spin.value(),
                    "spiral_width": widgets.spiral_width_spin.value(),
                    "spiral_height": widgets.spiral_height_spin.value(),
                    "cells": cells,
                }
            )
        return patterns


class PhotostimTestDialog(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Test Photostim")
        self.resize(460, 220)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.schema_name_edit = QLineEdit("DEFAULT")
        self.exp_id_edit = QLineEdit("2026-03-25_10_TEST")
        self.seq_num_spin = QSpinBox()
        self.seq_num_spin.setRange(0, 1000000)
        self.seq_num_spin.setValue(0)
        form.addRow("Schema Name", self.schema_name_edit)
        form.addRow("Exp ID", self.exp_id_edit)
        form.addRow("Trigger Seq Num (0-based)", self.seq_num_spin)
        layout.addLayout(form)

        note = QLabel("Run Prep pre-builds all schema sequences. Seq Num is only used by Run Trigger.")
        note.setWordWrap(True)
        layout.addWidget(note)

        button_row = QHBoxLayout()
        self.run_prep_btn = QPushButton("Run Prep")
        self.run_trigger_btn = QPushButton("Run Trigger")
        self.cancel_btn = QPushButton("Cancel")
        button_row.addStretch(1)
        button_row.addWidget(self.run_prep_btn)
        button_row.addWidget(self.run_trigger_btn)
        button_row.addWidget(self.cancel_btn)
        layout.addLayout(button_row)

        self.cancel_btn.clicked.connect(self.reject)

    def values(self) -> tuple[str, str, int]:
        return (
            self.schema_name_edit.text().strip(),
            self.exp_id_edit.text().strip(),
            self.seq_num_spin.value(),
        )


class StimWaveformTestDialog(QDialog):
    def __init__(
        self,
        path_name: str,
        preview_callback: Callable[[], tuple[bool, int | None, list[int]]],
        stimulate_callback: Callable[[float, float, float], None],
        result_signal: pyqtSignal,
        action_label: str = "Stimulate",
        require_sequence_capacity: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._path_name = path_name
        self._preview_callback = preview_callback
        self._stimulate_callback = stimulate_callback
        self._require_sequence_capacity = require_sequence_capacity
        self.setWindowTitle("Test Stim Waveform")
        self.resize(460, 260)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.freq_spin = QDoubleSpinBox()
        self.freq_spin.setRange(0.1, 1000.0)
        self.freq_spin.setDecimals(3)
        self.freq_spin.setValue(10.0)
        self.duty_spin = QDoubleSpinBox()
        self.duty_spin.setRange(0.001, 1.0)
        self.duty_spin.setDecimals(3)
        self.duty_spin.setSingleStep(0.01)
        self.duty_spin.setValue(0.1)
        self.duration_spin = QDoubleSpinBox()
        self.duration_spin.setRange(0.001, 60.0)
        self.duration_spin.setDecimals(3)
        self.duration_spin.setValue(0.5)
        form.addRow("Frequency (Hz)", self.freq_spin)
        form.addRow("Duty Cycle", self.duty_spin)
        form.addRow("Duration (s)", self.duration_spin)
        layout.addLayout(form)

        info_form = QFormLayout()
        self.generated_count_label = QLabel("-")
        self.pulse_width_label = QLabel("-")
        self.remaining_entries_label = QLabel("-")
        self.enough_entries_label = QLabel("-")
        self.advanced_count_label = QLabel("-")
        info_form.addRow("Pulses Generated", self.generated_count_label)
        info_form.addRow("Pulse Width (ms)", self.pulse_width_label)
        if require_sequence_capacity:
            info_form.addRow("Remaining Seq Entries", self.remaining_entries_label)
            info_form.addRow("Enough Entries", self.enough_entries_label)
        info_form.addRow("Seq Advanced", self.advanced_count_label)
        layout.addLayout(info_form)

        button_row = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.stimulate_btn = QPushButton(action_label)
        self.cancel_btn = QPushButton("Cancel")
        button_row.addStretch(1)
        button_row.addWidget(self.refresh_btn)
        button_row.addWidget(self.stimulate_btn)
        button_row.addWidget(self.cancel_btn)
        layout.addLayout(button_row)

        self.freq_spin.valueChanged.connect(self._refresh_preview)
        self.duty_spin.valueChanged.connect(self._refresh_preview)
        self.duration_spin.valueChanged.connect(self._refresh_preview)
        self.refresh_btn.clicked.connect(self._refresh_preview)
        self.stimulate_btn.clicked.connect(self._stimulate)
        self.cancel_btn.clicked.connect(self.reject)
        result_signal.connect(self._handle_result)
        self._refresh_preview()

    def _requested_pulse_count(self) -> int:
        return max(1, int(round(self.freq_spin.value() * self.duration_spin.value())))

    def _refresh_preview(self) -> None:
        requested_pulses = self._requested_pulse_count()
        pulse_width_ms = 1000.0 * self.duty_spin.value() / self.freq_spin.value()
        active, position, sequence = self._preview_callback()
        remaining_entries = 0
        if position is not None:
            remaining_entries = max(0, len(sequence) - position + 1)
        enough = active and (remaining_entries >= requested_pulses if self._require_sequence_capacity else True)
        self.generated_count_label.setText(str(requested_pulses))
        self.pulse_width_label.setText(f"{pulse_width_ms:.3f}")
        if self._require_sequence_capacity:
            self.remaining_entries_label.setText(str(remaining_entries))
            self.enough_entries_label.setText("Yes" if enough else "No")
        self.stimulate_btn.setEnabled(enough)

    def _stimulate(self) -> None:
        if not self.stimulate_btn.isEnabled():
            QMessageBox.warning(
                self,
                "Not ready",
                "Photostim is not active or there are not enough remaining stimulus groups after the current position.",
            )
            return
        self.advanced_count_label.setText("Running...")
        self._stimulate_callback(self.freq_spin.value(), self.duty_spin.value(), self.duration_spin.value())

    def _handle_result(self, path_name: str, before_position: int, after_position: int, delta: int) -> None:
        if path_name != self._path_name:
            return
        self.advanced_count_label.setText(str(delta))
        self._refresh_preview()


class MatlabConnectDialog(QDialog):
    _spinner_frames = ("|", "/", "-", "\\")

    def __init__(self, config_name: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._spinner_index = 0
        self._cancel_callback: Callable[[], None] | None = None
        self._closing_programmatically = False
        self.setWindowTitle("Connecting to MATLAB")
        self.setModal(True)
        self.resize(460, 150)

        layout = QVBoxLayout(self)
        self.title_label = QLabel(f"Connecting to MATLAB session with config {config_name}")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        spinner_row = QHBoxLayout()
        self.spinner_label = QLabel(self._spinner_frames[0])
        self.spinner_label.setMinimumWidth(24)
        spinner_row.addWidget(self.spinner_label)
        self.status_label = QLabel("Currently waiting for MATLAB and ScanImage to become ready...")
        self.status_label.setWordWrap(True)
        spinner_row.addWidget(self.status_label, 1)
        layout.addLayout(spinner_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        layout.addWidget(self.progress_bar)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._cancel_requested)
        button_row.addWidget(self.cancel_btn)
        layout.addLayout(button_row)

        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._advance_spinner)
        self._timer.start()

    def set_status_text(self, text: str) -> None:
        self.status_label.setText(text)

    def set_cancel_callback(self, callback: Callable[[], None]) -> None:
        self._cancel_callback = callback

    def mark_cancelling(self) -> None:
        self.status_label.setText("Cancelling MATLAB connection...")
        self.cancel_btn.setEnabled(False)

    def _advance_spinner(self) -> None:
        self._spinner_index = (self._spinner_index + 1) % len(self._spinner_frames)
        self.spinner_label.setText(self._spinner_frames[self._spinner_index])

    def _cancel_requested(self) -> None:
        self.mark_cancelling()
        if self._cancel_callback is not None:
            self._cancel_callback()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        if not self._closing_programmatically and self.cancel_btn.isEnabled():
            self._cancel_requested()
        super().closeEvent(event)


class UpdateProgressDialog(QDialog):
    """Show the update transcript while network Git operations run in a worker."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Updating 2P Opto Tools")
        self.setModal(True)
        self.resize(760, 440)

        layout = QVBoxLayout(self)
        self.status_label = QLabel("Checking repository state...")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.output_text = QPlainTextEdit()
        self.output_text.setReadOnly(True)
        self.output_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self.output_text, 1)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.close_btn = QPushButton("Close")
        self.close_btn.setEnabled(False)
        self.close_btn.clicked.connect(self.close)
        button_row.addWidget(self.close_btn)
        layout.addLayout(button_row)

    def append(self, message: str) -> None:
        self.output_text.appendPlainText(message)
        scrollbar = self.output_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def set_finished(self, success: bool, detail: str) -> None:
        self.status_label.setText(f"{detail} Restarting application..." if success else f"Operation failed: {detail}")
        self.close_btn.setEnabled(True)

    def closeEvent(self, event) -> None:
        if not self.close_btn.isEnabled():
            event.ignore()
            return
        super().closeEvent(event)


class RepoVersionDialog(QDialog):
    """Let the user select a historical commit to run temporarily."""

    def __init__(self, commits: list[tuple[str, str, str, str, str]], current_sha: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._selected_sha = ""
        self.setWindowTitle("Choose Repository Version")
        self.resize(900, 560)

        layout = QVBoxLayout(self)
        description = QLabel(
            "Select a commit to run. The application will check it out in detached mode and restart. "
            "Tracked local changes must be clean; use this selector again to choose another version."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        self.commit_table = QTableWidget(len(commits), 4)
        self.commit_table.setHorizontalHeaderLabels(["Commit", "Date", "Author", "Message"])
        self.commit_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.commit_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.commit_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, (sha, short_sha, date, author, subject) in enumerate(commits):
            commit_label = f"{short_sha} (current)" if sha == current_sha else short_sha
            values = [commit_label, date, author, subject]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, sha)
                self.commit_table.setItem(row, column, item)
            if sha == current_sha:
                self.commit_table.selectRow(row)
        self.commit_table.resizeColumnsToContents()
        self.commit_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.commit_table, 1)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.switch_btn = QPushButton("Switch And Restart")
        self.switch_btn.setEnabled(self.commit_table.currentRow() >= 0)
        button_row.addWidget(self.cancel_btn)
        button_row.addWidget(self.switch_btn)
        layout.addLayout(button_row)

        self.cancel_btn.clicked.connect(self.reject)
        self.switch_btn.clicked.connect(self._accept_selected)
        self.commit_table.itemDoubleClicked.connect(lambda _item: self._accept_selected())
        self.commit_table.itemSelectionChanged.connect(
            lambda: self.switch_btn.setEnabled(self.commit_table.currentRow() >= 0)
        )

    @property
    def selected_sha(self) -> str:
        return self._selected_sha

    def _accept_selected(self) -> None:
        row = self.commit_table.currentRow()
        item = self.commit_table.item(row, 0) if row >= 0 else None
        sha = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not isinstance(sha, str) or not sha:
            return
        self._selected_sha = sha
        self.accept()


class ScanImageControlWidget(QWidget):
    raster_result_ready = pyqtSignal(str, str, object)
    raster_frames_ready = pyqtSignal(str, object)
    raster_daq_status_ready = pyqtSignal(str, object)
    raster_calibration_ready = pyqtSignal(str, object)
    raster_phase_offsets_ready = pyqtSignal(str, object)
    raster_phase_fit_ready = pyqtSignal(str, object)
    raster_phase_record_ready = pyqtSignal(str, object)
    raster_udp_message = pyqtSignal(str, bytes, tuple)

    def raster_library(self, path_name):
        return RasterLibrary(self._runtimes[path_name].path_config.directory / "raster_patterns.json")

    def run_raster(self, path_name, action, design=None, duration=1.0):
        if not self._runtimes[path_name].path_config.raster_enabled:
            raise ValueError("Raster stimulation is not enabled for this path")
        self.signals.log_message.emit(
            f"[{path_name}] raster {action} requested"
            + (f" (duration={duration:g}s)" if action in {"prep", "stimulate"} else "")
        )
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            if runtime.session.simulated:
                result = runtime.raster_simulation.execute(action, design, duration,
                                                            acquiring=runtime.status == "acquiring")
            else:
                self._sync_raster_calibration_offsets(runtime)
                lines = runtime.session.eval(
                    raster_command(action, design, duration),
                    timeout_s=runtime.path_config.command_timeout_s)
                for line in lines:
                    if line.startswith('Raster playback:'):
                        self.signals.log_message.emit(f'[{path_name}] {line}')
                result = raster_result(lines)
            self.raster_result_ready.emit(path_name, action, result)
            self.signals.log_message.emit(
                f"[{path_name}] raster {action}: {self._compact_raster_status(result)}"
            )
            return result

    def _sync_raster_calibration_offsets(self, runtime) -> None:
        """Make persisted GUI calibration available to the MATLAB raster command."""
        offsets = load_raster_calibration_offsets(self.repo_root)
        # Preserve a valid map that may already be present in this MATLAB
        # session when upgrading to the persistent config format. A restart
        # naturally has no such map, and a later calibration will populate it.
        if not offsets:
            return
        assignments = []
        for key, value in sorted(offsets.items()):
            if not key.startswith("z_"):
                continue
            assignments.append(
                f"cal.{key}=struct('offsetDeltaS',{value:.17g},'lineDeltaS',0,'frameDeltaS',0);"
            )
        command = "cal=struct(); " + " ".join(assignments) + " assignin('base','optoRasterCalibrationByZoom',cal);"
        runtime.session.eval(command, timeout_s=runtime.path_config.command_timeout_s)

    @staticmethod
    def _compact_raster_status(result: object) -> str:
        if not isinstance(result, dict):
            return str(result)
        fields = []
        if result.get("completed"):
            fields.append("playback=completed")
        elif result.get("generatedWaveformPlays", 0):
            fields.append("playback=started")
        elif result.get("armed"):
            fields.append("playback=armed_waiting_for_volume")
        for key in ("pattern", "outputMode", "prepared", "armed", "stimDurationS",
                    "requestedVolumes", "volumeTriggerCount", "generatedWaveformPlays",
                    "completed", "lastError"):
            if key in result and result[key] not in (None, ""):
                value = result[key]
                if isinstance(value, float):
                    value = f"{value:g}"
                fields.append(f"{key}={value}")
        return " ".join(fields) or "status=ready"

    def capture_raster_display_frames(self, path_name, channel=1):
        """Copy rolling-average frames using the actual ScanImage channel ID."""
        if isinstance(channel, bool) or channel not in (1, 2, 3, 4):
            raise ValueError("Select a background channel from 1 to 4")
        runtime = self._ensure_session(path_name)
        if runtime.session.simulated:
            scan = runtime.raster_simulation.scan_config
            width = int(scan.get("pixelsPerLine", 512))
            height = int(scan.get("linesPerFrame", 512))
            planes = int(scan.get("framesPerVolume", 1))
            return [np.zeros((height, width), dtype=np.float32) for _ in range(planes)]
        from scipy.io import loadmat

        output_path = Path(tempfile.mkstemp(prefix="opto_raster_frames_", suffix=".mat")[1])
        try:
            target = matlab_string(str(output_path))
            hsi = runtime.path_config.hsi_variable
            command = (
                f"frames=capturePhotoStimDisplayFrames({hsi},true); stack=[]; "
                "for k=1:numel(frames), "
                f"ch=find(frames(k).channels=={int(channel)},1); "
                f"assert(~isempty(ch),'Background channel {int(channel)} is unavailable in the display buffer; enable it in ScanImage.'); "
                "if ~isempty(frames(k).imageData) && ~isempty(frames(k).imageData{ch}), "
                "img=single(frames(k).imageData{ch}); "
                "if isempty(stack), stack=zeros(size(img,1),size(img,2),numel(frames),'single'); end; "
                "stack(:,:,k)=img; end; end; "
                f"save({target},'stack','-v7'); disp('RASTER_FRAMES_SAVED');"
            )
            with runtime.lock:
                lines = runtime.session.eval(command, timeout_s=runtime.path_config.command_timeout_s)
            if not any("RASTER_FRAMES_SAVED" in line for line in lines):
                raise MatlabSessionError("MATLAB did not save rolling-average frames")
            data = loadmat(output_path, squeeze_me=False)
            stack = np.asarray(data.get("stack", np.empty((0, 0, 0))), dtype=np.float32)
            if stack.ndim == 2:
                stack = stack[:, :, None]
            return [stack[:, :, index] for index in range(stack.shape[2])]
        finally:
            try:
                output_path.unlink()
            except OSError:
                pass

    def _request_raster_daq_config(self) -> None:
        """Fetch the selected path's live raster DAQ routing off the UI thread."""
        index = self.path_tabs.currentIndex()
        if index < 0:
            QMessageBox.information(self, "Raster DAQ config", "No ScanImage path is available.")
            return
        # Tab labels include a live status suffix (for example ``Raster
        # [ready]``); use the runtime key associated with the tab instead of
        # parsing the display label.
        current_tab = self.path_tabs.currentWidget()
        path_name = next(
            (name for name, widgets in self._path_tabs.items() if widgets.tab is current_tab),
            "",
        )
        if not path_name:
            QMessageBox.warning(self, "Raster DAQ config", "The selected path is unavailable.")
            return
        self._spawn_action(path_name, "read raster DAQ config", self._read_raster_daq_config)

    def _read_raster_output_mode(self, path_name):
        """Quiet, nonblocking status read for the visible mode pop-out."""
        runtime = self._runtimes.get(path_name)
        if runtime is None or runtime.session is None:
            raise MatlabSessionError("Connect the ScanImage path to read its laser mode.")
        if not runtime.lock.acquire(blocking=False):
            return None
        try:
            if runtime.session.simulated:
                return dict(outputMode=runtime.raster_simulation.state["outputMode"])
            return raster_result(runtime.session.eval(
                raster_command("status"), timeout_s=min(5.0, runtime.path_config.command_timeout_s)))
        finally:
            runtime.lock.release()

    def _read_raster_daq_config(self, path_name: str) -> None:
        result = self.run_raster(path_name, "status")
        self.raster_daq_status_ready.emit(path_name, result)

    @staticmethod
    def _calibration_laser_powers(laser_powers=None):
        power1, power2 = (None, None) if laser_powers is None else laser_powers
        RasterDesign(laser1_power_pct=power1, laser2_power_pct=power2).validate()
        return power1, power2

    @contextmanager
    def _raster_calibration_workflow(self, path_name):
        with self._raster_calibration_workflow_lock:
            if path_name in self._raster_calibration_cancel_events:
                raise MatlabSessionError("A calibration is already running on this ScanImage path")
            self._raster_calibration_cancel_events[path_name] = threading.Event()
        self.raster_calibration_ready.emit(path_name, {"stage": "workflow_started"})
        try:
            yield
            self._check_raster_calibration_cancelled(path_name)
        except MatlabSessionCancelled:
            self.raster_calibration_ready.emit(path_name, {"stage": "workflow_aborted"})
            raise
        finally:
            with self._raster_calibration_workflow_lock:
                self._raster_calibration_cancel_events.pop(path_name, None)
            self.raster_calibration_ready.emit(path_name, {"stage": "workflow_finished"})

    def _check_raster_calibration_cancelled(self, path_name):
        event = self._raster_calibration_cancel_events.get(path_name)
        if event is not None and event.is_set():
            raise MatlabSessionCancelled("Raster calibration aborted")

    def _abort_raster_calibration(self, path_name):
        event = self._raster_calibration_cancel_events.get(path_name)
        if event is not None:
            event.set()
            self.raster_calibration_ready.emit(path_name, {"stage": "abort_requested"})

    def _prompt_calibration_laser_powers(self, parent):
        powers = []
        for laser in (1, 2):
            text, ok = QInputDialog.getText(parent, "Calibration pattern power",
                f"Laser {laser} power (%, 0–100). Leave blank to keep its current power:",
                text="0" if laser == 1 else "6")
            if not ok:
                return None
            try:
                power = float(text.strip()) if text.strip() else None
                RasterDesign(laser1_power_pct=power).validate()
            except ValueError:
                QMessageBox.warning(parent, "Invalid calibration power",
                    f"Laser {laser} power must be blank or a finite percentage from 0 to 100.")
                return None
            powers.append(power)
        return tuple(powers)

    def _prepare_raster_calibration(self, path_name: str, laser_powers=None) -> None:
        self._check_raster_calibration_cancelled(path_name)
        power1, power2 = self._calibration_laser_powers(laser_powers)
        runtime = self._ensure_session(path_name)
        # MATLAB can retain an older function definition in a long-lived
        # workspace. Reload the Raster command before each calibration so the
        # zoom result is not contaminated by an earlier line-phase policy.
        with runtime.lock:
            runtime.session.eval("clear optoRasterCommand;", timeout_s=runtime.path_config.command_timeout_s)
            if not runtime.session.simulated:
                runtime.session.eval(
                    f"assert(strcmpi({runtime.path_config.hsi_variable}.acqState,'grab'),"
                    "'Start the calibration Grab before preparing the strip'); "
                    "assert(~photoStimVolumeController.armed,'Stop the previous stimulation first'); "
                    "calClockState=rasterPhaseCorrectedClock('status'); "
                    "if ~calClockState.enabled, rasterPhaseCorrectedClock('enable'); end;",
                    timeout_s=runtime.path_config.command_timeout_s)
        scan = runtime.raster_simulation.scan_config if runtime.session.simulated else {}
        if not scan:
            lines = runtime.session.eval(
                f"disp(['RASTER_CAL_SCAN ' jsonencode(capturePhotoStimVolumeTiming({runtime.path_config.hsi_variable}))]);",
                timeout_s=runtime.path_config.command_timeout_s,
            )
            scan = next(
                (json.loads(line[len("RASTER_CAL_SCAN "):]) for line in lines if line.startswith("RASTER_CAL_SCAN ")),
                {},
            )
        design = RasterDesign(
            pattern="center_strip_all_frames",
            scan=scan,
            offset_us=0.0,
            external_trigger_enabled=False,
            laser1_power_pct=power1,
            laser2_power_pct=power2,
        )
        trial = getattr(self, '_raster_calibration_trial_offsets', {}).get(path_name)
        if trial is not None:
            # run_raster adds the persisted zoom offset. Supply only the
            # difference so this acquisition tests an absolute candidate
            # without changing either the durable record or MATLAB's map.
            key = f"z_{float(scan['scanZoomFactor']):.6g}".replace('.', '_')
            saved = load_raster_calibration_offsets(self.repo_root).get(key, 0.0)
            design.offset_us = (trial - saved) * 1e6
        self._check_raster_calibration_cancelled(path_name)
        result = self.run_raster(path_name, "stimulate", design, 5.0)
        result = dict(result)
        if not runtime.session.simulated:
            lines = runtime.session.eval(
                "disp(['RASTER_CAL_TIMING ' jsonencode(photoStimVolumeController.timing)]); "
                f"disp(['RASTER_CAL_POWER ' jsonencode({runtime.path_config.hsi_variable}.hBeams.powers)]);",
                timeout_s=runtime.path_config.command_timeout_s,
            )
            scan = next((json.loads(line[len('RASTER_CAL_TIMING '):])
                         for line in lines if line.startswith('RASTER_CAL_TIMING ')), {})
            if not scan or "clockPhaseCorrection" not in scan:
                raise MatlabSessionError("Calibration playback did not use a verified phase-corrected clock")
            actual_powers = next((json.loads(line[len('RASTER_CAL_POWER '):])
                                  for line in lines if line.startswith('RASTER_CAL_POWER ')), None)
            if actual_powers is not None:
                result["actualLaserPowersPct"] = np.atleast_1d(actual_powers).tolist()
                self.signals.log_message.emit(
                    f"[{path_name}] Calibration laser power: requested={[power1, power2]}%, "
                    f"ScanImage readback={result['actualLaserPowersPct']}%")
        result["calibrationZoom"] = scan.get("scanZoomFactor", "unknown")
        applied_offset = scan.get("frameStartOffsetS", result.get("frameStartOffsetS"))
        if runtime.session.simulated:
            applied_offset = design.offset_us * 1e-6
        if not isinstance(applied_offset, (int, float)) or not math.isfinite(applied_offset):
            raise MatlabSessionError("Calibration playback did not report its applied frame offset")
        result["appliedOffsetS"] = float(applied_offset)
        result["calibrationLaserPowersPct"] = [power1, power2]
        # Keep the exact timing snapshot used to build the calibration waveform
        # so the TIFF analysis can run locally in Python without re-reading or
        # re-analyzing the data in MATLAB.
        result["calibrationScan"] = scan
        self._raster_calibration_timing[path_name] = dict(result)
        feedback = {key: value for key, value in result.items() if key != "calibrationScan"}
        self.raster_calibration_ready.emit(path_name, {"stage": "prepared", "status": feedback})

    def _reset_raster_calibration_counter(self, path_name: str) -> None:
        """Stop any previous raster arm and reset the volume clock while idle.

        Calibration acquisitions must start from a known volume edge.  The
        normal armed-Grab path deliberately does not reset the counter, so a
        stale divider count or an extra trigger from the preceding acquisition
        could otherwise shift the calibration pattern by one volume.
        """
        runtime = self._ensure_session(path_name)
        command = (
            f"assert(strcmpi({runtime.path_config.hsi_variable}.acqState,'idle'),"
            "'ScanImage must be idle before resetting the calibration counter.'); "
            "global photoStimVolumeController; "
            "if isempty(photoStimVolumeController) || ~isvalid(photoStimVolumeController), "
            "photoStimVolumeController=PhotoStimVolumeController(hSI); end; "
            "photoStimVolumeController.stop(); "
            "photoStimVolumeController.resetVolumeCounter(); "
            "rasterPhaseCorrectedClock('enable'); "
            "disp('RASTER_CAL_COUNTER_RESET');"
        )
        with runtime.lock:
            lines = runtime.session.eval(command, timeout_s=runtime.path_config.command_timeout_s)
        if not any("RASTER_CAL_COUNTER_RESET" in line for line in lines):
            raise MatlabSessionError("Calibration volume counter reset was not confirmed")

    def _analyze_raster_calibration(self, path_name: str, tif_path: str, first_page: int, last_page: int, trigger_frame: int, *, publish: bool = True, store: bool = True) -> dict:
        acquisition_key = (path_name, os.path.normcase(os.path.abspath(tif_path)))
        timing = self._raster_calibration_acquisitions.get(acquisition_key,
            self._raster_calibration_timing.get(path_name))
        if not timing:
            raise ValueError("Prepare and arm the center-strip calibration first")
        scan = timing.get("calibrationScan") or {}
        fit = self._measure_raster_center_strip_python(
            tif_path, first_page, last_page, trigger_frame, scan
        )
        self._check_raster_calibration_cancelled(path_name)
        # MATLAB remains the ScanImage execution environment, so publish only
        # the compact fitted correction back into its workspace.  The image
        # analysis itself is entirely Python-side.
        runtime = self._ensure_session(path_name)
        zoom = float(scan.get("scanZoomFactor", timing.get("calibrationZoom", 0)))
        applied_offset = timing.get("appliedOffsetS", scan.get("frameStartOffsetS", timing.get("frameStartOffsetS")))
        if not isinstance(applied_offset, (int, float)) or not math.isfinite(applied_offset):
            raise ValueError("Calibration has no recorded applied offset; prepare and acquire a new calibration first")
        correction = float(fit["offsetDeltaS"])
        if not math.isfinite(correction):
            raise ValueError("Calibration correction must be finite")
        net_offset = float(applied_offset) + correction
        if not math.isfinite(net_offset):
            raise ValueError("Net calibration offset must be finite")
        fit.update(appliedOffsetS=float(applied_offset), netOffsetS=net_offset,
                   scanPhaseS=scan.get('linePhase'))
        command = (
            f"zoom={zoom!r}; key=['z_' regexprep(num2str(zoom,'%.6g'),'[^0-9A-Za-z_]','_')]; "
            "if evalin('base','exist(''optoRasterCalibrationByZoom'',''var'')'), cal=evalin('base','optoRasterCalibrationByZoom'); else, cal=struct(); end; "
            f"totalOffset={net_offset!r}; "
            "cal.(key)=struct('offsetDeltaS',totalOffset,'lineDeltaS',0,'frameDeltaS',0,'zoom',zoom); "
            "assignin('base','optoRasterCalibrationByZoom',cal); disp(['RASTER_CAL_FIT ' jsonencode(cal.(key))]);"
        )
        if store:
            with runtime.lock:
                self._check_raster_calibration_cancelled(path_name)
                runtime.session.eval(command, timeout_s=max(runtime.path_config.command_timeout_s, 120))
                offsets = load_raster_calibration_offsets(self.repo_root)
                key = f"z_{zoom:.6g}".replace(".", "_")
                offsets[key] = net_offset
                save_raster_calibration_offsets(self.repo_root, offsets)
            self.signals.log_message.emit(
                f"[{path_name}] saved Raster zoom offset: zoom={zoom:g}, "
                f"applied={applied_offset * 1e6:+.3f} µs "
                f"+ correction={correction * 1e6:+.3f} µs "
                f"= net={net_offset * 1e6:+.3f} µs"
            )
        result = {
            "stage": "fit", "fit": fit, "timing": {key: value for key, value in timing.items() if key != "calibrationScan"},
            "tif_path": tif_path, "first_page": first_page, "last_page": last_page,
        }
        if publish:
            self.raster_calibration_ready.emit(path_name, result)
        return fit

    @staticmethod
    def _measure_raster_center_strip_python(
        tif_path: str, first_page: int, last_page: int, trigger_frame: int, timing: dict
    ) -> dict:
        """Port measurePhotoStimCenterStrip.m to NumPy/tifffile."""
        import re

        if not bool(timing.get("bidirectional", False)) or bool(timing.get("mroiEnable", False)):
            raise ValueError("Center-strip calibration requires full-field bidirectional acquisition")
        first_page, last_page = int(first_page), int(last_page)
        trigger_frame = int(trigger_frame)
        if first_page < 1 or last_page < first_page or trigger_frame < 1:
            raise ValueError("Invalid TIFF page range or trigger frame")
        p = int(timing.get("pixelsPerLine", 0))
        line_count = int(timing.get("linesPerFrame", 0))
        frames_per_volume = int(timing.get("framesPerVolume", 0))
        sample_rate_acq = float(timing.get("sampleRateAcq", 0))
        mask = np.asarray(timing.get("acquisitionMask", []), dtype=float).reshape(-1)
        if p <= 0 or line_count <= 0 or frames_per_volume <= 0 or sample_rate_acq <= 0 or mask.size != p:
            raise ValueError("Calibration timing snapshot is missing acquisition geometry")
        edges = np.concatenate(([0.0], np.cumsum(mask))) / sample_rate_acq
        if not np.all(np.isfinite(edges)) or not np.all(np.diff(edges) > 0):
            raise ValueError("Invalid acquisition pixel mask")
        phase0, line_slope, active, frame_numbers = [], [], [], []
        all_sum = None
        all_count = 0
        with tifffile.TiffFile(tif_path) as reader:
            if last_page > len(reader.pages):
                raise ValueError(f"TIFF has {len(reader.pages)} pages, but page {last_page} was requested")
            # Average raw frames from repeated volumes for each plane before
            # applying any intensity threshold or estimating bar centers.
            for page_index in range(first_page - 1, last_page):
                page = reader.pages[page_index]
                match = re.search(r"(?m)^frameNumberAcquisition\s*=\s*(\d+)", page.description or "")
                if not match:
                    raise ValueError("Use the original logged ScanImage TIFF with frame metadata")
                number = int(match.group(1))
                if number < trigger_frame:
                    continue
                image = np.asarray(page.asarray(), dtype=float)
                if image.shape != (line_count, p):
                    raise ValueError("TIFF dimensions do not match the timing snapshot")
                all_sum = image.copy() if all_sum is None else all_sum + image
                all_count += 1
            if all_count == 0:
                raise ValueError("No calibration frames were found in the selected TIFF range")
            all_frame_average = all_sum / all_count
            alignment = parity_metrics(all_frame_average, edges)
            for page_index in range(first_page - 1, last_page):
                page = reader.pages[page_index]
                description = page.description or ""
                match = re.search(r"(?m)^frameNumberAcquisition\s*=\s*(\d+)", description)
                if not match:
                    raise ValueError("Use the original logged ScanImage TIFF with frame metadata")
                frame_numbers.append(int(match.group(1)))
                image = all_frame_average
                if image.shape != (line_count, p):
                    raise ValueError(f"TIFF frame shape {image.shape} does not match {(line_count, p)}")
                # Combine the requested rows before locating the bar. A
                # full-line intensity centroid is biased by background noise.
                profile = np.median(image[0::2], axis=0)
                smooth = np.convolve(np.pad(profile, (3, 3), mode="edge"), np.ones(7) / 7, mode="valid")
                level = np.median(smooth) + (np.max(smooth) - np.median(smooth)) / 2
                peak = int(np.argmax(smooth))
                left = right = peak
                while left > 0 and smooth[left - 1] > level:
                    left -= 1
                while right < p - 1 and smooth[right + 1] > level:
                    right += 1
                # Interpolate half-height crossings in pixel-center coordinates.
                lo = float(left) + 0.5
                hi = float(right) + 0.5
                if left > 0 and smooth[left] != smooth[left - 1]:
                    lo = left - 0.5 + (level - smooth[left - 1]) / (smooth[left] - smooth[left - 1])
                if right < p - 1 and smooth[right] != smooth[right + 1]:
                    hi = right + 0.5 + (smooth[right] - level) / (smooth[right] - smooth[right + 1])
                bar_center = (lo + hi) / 2
                direction = -1 if bool(timing.get("reverseLineRead", False)) else 1
                edge_delay = direction * (np.interp(bar_center, np.arange(p + 1), edges) - edges[p // 2])
                baseline = np.median(image, axis=1)
                # The bar is present on every frame. Subtract each line's
                # background and use all positive signal; no contrast or
                # clipping quality gate is applied.
                weights = np.maximum(0.0, image - baseline[:, None])
                mass = np.sum(weights, axis=1)
                center = (weights @ (np.arange(p, dtype=float) + 0.5)) / np.maximum(mass, np.finfo(float).eps)
                active.append(True)
                phase0.append(np.nan)
                line_slope.append(np.nan)
                valid_rows = np.ones(line_count, dtype=bool)
                phase = np.interp(center, np.arange(p + 1, dtype=float), edges) - edges[p // 2]
                reverse = np.logical_xor(bool(timing.get("reverseLineRead", False)), (np.arange(line_count) + 1) % 2 == 0)
                phase[reverse] *= -1
                # The all-frame calibration uses the first line direction:
                # line 1, 3, 5, ... from every acquired frame. This gives a
                # direct median offset from the frame centre after ScanImage
                # has aligned the alternating directions.
                first_direction = valid_rows & ~reverse
                first_direction_phase = phase[first_direction]
                if first_direction_phase.size:
                    phase0[-1] = float(edge_delay)
                phase_blocks, row_blocks = [], []
                for block in range(16):
                    rows = np.arange((block * line_count) // 16, ((block + 1) * line_count) // 16)
                    forward = phase[rows[valid_rows[rows] & ~reverse[rows]]]
                    backward = phase[rows[valid_rows[rows] & reverse[rows]]]
                    if not forward.size or not backward.size:
                        continue
                    phase_blocks.append((np.median(forward) + np.median(backward)) / 2)
                    row_blocks.append(float(np.mean(rows)))
                if len(phase_blocks) >= 12:
                    line_fit = np.polyfit(row_blocks, phase_blocks, 1)
                    line_slope[-1] = float(line_fit[0])
        frame_numbers = np.asarray(frame_numbers, dtype=int)
        if frame_numbers.size > 1 and not np.all(np.diff(frame_numbers) == 1):
            raise ValueError("Select consecutive pages from one logged channel")
        relative = frame_numbers - trigger_frame
        slots = np.mod(frame_numbers - 1, frames_per_volume) + 1
        phase0 = np.asarray(phase0, dtype=float)
        line_slope = np.asarray(line_slope, dtype=float)
        active = np.asarray(active, dtype=bool)
        valid = np.isfinite(phase0) & (relative >= 0)
        if not np.any(valid):
            raise ValueError("Calibration TIFF contains no finite line-center measurements")
        # All frames carry the same calibration bar. Use the median of the
        # first-direction lines across the complete acquisition; no plane or
        # volume slot is selected.
        best = np.flatnonzero(valid)
        if best.size < 3:
            raise ValueError("Need at least three visible calibration frames")
        first_line_delay = float(np.median(phase0[best]))
        return {
            "firstLineCenterDelayS": first_line_delay,
            **alignment,
            "offsetDeltaS": -first_line_delay,
            # Averaging volumes measures their mean offset; it cannot measure
            # temporal frame drift. Do not infer drift from repeated averages.
            "frameDeltaS": 0.0,
            "lineDeltaS": 0.0,
            "activeSlots": [int(value) for value in np.unique(slots[active & (relative >= 0)])],
            "triggerSlot": int((trigger_frame - 1) % frames_per_volume + 1),
            "fitPlane": 0,
            "averagedVolumes": int(max(1, all_count // frames_per_volume)),
            "framesPerVolume": frames_per_volume,
            "analysisMode": "all_frame_average_first_line_direction",
            "barCenterPixels": float(bar_center),
            "barEdgesPixels": [float(lo), float(hi)],
            "selectedRows": "1,3,5,...",
            "fitFrames": [int(value) for value in frame_numbers[best]],
            "fitResidualS": None,
        }

    def _start_raster_calibration_grab(self, path_name: str, output_dir: str, stem: str, channels: str) -> None:
        runtime = self._ensure_session(path_name)
        channel_values = [int(value.strip()) for value in channels.split(",") if value.strip()]
        if not channel_values or any(value < 1 for value in channel_values):
            raise ValueError("Enter saved channel numbers as a comma-separated list, e.g. 1")
        channel_mask = "[" + " ".join("1" if value in channel_values else "0" for value in range(1, max(channel_values) + 1)) + "]"
        command = (
            f"assert(strcmpi({runtime.path_config.hsi_variable}.acqState,'idle'),'ScanImage must be idle before calibration Grab.'); "
            f"if exist({matlab_string(output_dir)},'dir')~=7, mkdir({matlab_string(output_dir)}); end; "
            f"{runtime.path_config.hsi_variable}.hChannels.loggingEnable=true; "
            f"{runtime.path_config.hsi_variable}.hChannels.channelSave={channel_mask}; "
            f"{runtime.path_config.hsi_variable}.hScan2D.logFilePath={matlab_string(output_dir)}; "
            f"{runtime.path_config.hsi_variable}.hScan2D.logFileStem={matlab_string(stem)}; "
            f"{runtime.path_config.hsi_variable}.hStackManager.numVolumes=max(10,ceil(30/"
            f"({runtime.path_config.hsi_variable}.hRoiManager.scanFramePeriod*"
            f"{runtime.path_config.hsi_variable}.hStackManager.numFramesPerVolumeWithFlyback))+3); "
            "disp('RASTER_CAL_LOGGING_READY');"
        )
        with runtime.lock:
            lines = runtime.session.eval(command, timeout_s=runtime.path_config.command_timeout_s)
            # queue_grab confirms startGrab returned AND fresh hardware volume
            # edges before allowing phase measurement / stimulation PREP.
            grab_lines = runtime.session.queue_grab(
                status_callback=lambda message: self._emit_lines(path_name, [message]))
        self.raster_calibration_ready.emit(path_name, {"stage": "grab_started", "lines": lines + grab_lines, "output_dir": output_dir, "stem": stem, "channels": channel_values})

    @staticmethod
    def _raster_calibration_interval(snapshot: dict, rejection_log=None) -> tuple[int, int] | None:
        """Infer playback's first frame from consistent hardware counters.

        Reject readings crossing a volume edge or too close to a record edge.
        For a divided stack, the first edge is on frame N+1. In single-plane
        mode the monitor counts the frame clock starting at frame 1.
        """
        numeric = ("before", "after", "samples", "volumeTicks", "frameTicks", "planes", "expected", "guardTicks")
        def reject(reasons):
            if rejection_log is not None:
                fields = " ".join(f"{key}={snapshot.get(key)!r}" for key in
                    (*numeric, "armed", "completed", "readAttempts", "counterReadSpanS", "readError")
                    if key in snapshot)
                rejection_log("; ".join(reasons) + " | " + fields)
            return None

        invalid = [key for key in numeric if not isinstance(snapshot.get(key), (int, float))
                   or not math.isfinite(snapshot[key])]
        if invalid:
            return reject(["missing/nonfinite numeric fields: " + ", ".join(invalid)])
        before, after = snapshot["before"], snapshot["after"]
        samples = snapshot["samples"]
        vt, ft, planes = snapshot["volumeTicks"], snapshot["frameTicks"], snapshot["planes"]
        reasons = []
        if not snapshot["armed"]:
            reasons.append("playback is no longer armed")
        if snapshot["completed"]:
            reasons.append("playback already completed; no in-playback sample available")
        if before != after:
            reasons.append(f"volume counter changed during read ({before:g} -> {after:g}); crossed a volume edge")
        if vt <= 0 or ft <= 0:
            reasons.append("volumeTicks and frameTicks must both be positive")
        if not 0 < samples < snapshot["expected"]:
            reasons.append("generated samples must be greater than zero and below the expected total")
        if reasons:
            return reject(reasons)
        remainder = samples % vt
        if remainder < 64 or remainder > vt - 64:
            return reject([f"sample too close to volume edge: within-volume ticks={remainder:g}; "
                           f"required 64 <= ticks <= {vt-64:g}"])
        start_count = int(before) - int(samples // vt)
        if start_count < 1:
            return reject([f"inferred start counter {start_count} < 1 "
                           f"(counter {before:g} minus {int(samples // vt)} elapsed volumes)"])
        first_frame = start_count if planes == 1 else 1 + start_count * int(planes)
        # Skip the initial frame and final partial/guarded frame. Return an
        # inclusive range of complete frames from the known active record.
        last_frame = first_frame + int((snapshot["expected"] - snapshot["guardTicks"]) // ft) - 1
        if last_frame <= first_frame:
            reject([f"too few complete frames after guard: first={first_frame}, last={last_frame}"])
            raise MatlabSessionError("Calibration record has too few complete frames")
        return first_frame, last_frame

    def _wait_raster_calibration_idle(self, path_name: str) -> None:
        self._check_raster_calibration_cancelled(path_name)
        runtime = self._ensure_session(path_name)
        if runtime.session.simulated:
            return
        deadline = time.monotonic() + 60
        settled = None
        while time.monotonic() < deadline:
            self._check_raster_calibration_cancelled(path_name)
            lines = runtime.session.eval(
                f"disp(['RASTER_CAL_IDLE ' jsonencode(struct('state',{runtime.path_config.hsi_variable}.acqState,"
                f"'moving',any({runtime.path_config.hsi_variable}.hMotors.moveInProgress)))]);",
                timeout_s=min(5, runtime.path_config.command_timeout_s))
            state = next((json.loads(line[len('RASTER_CAL_IDLE '):])
                          for line in lines if line.startswith('RASTER_CAL_IDLE ')), None)
            if not state or state['state'].lower() != 'idle':
                raise MatlabSessionError('Stop acquisition before calibration')
            if not state['moving']:
                if settled is None:
                    settled = time.monotonic()
                if time.monotonic() - settled >= .5:
                    return
            else:
                settled = None
            time.sleep(.1)
        raise MatlabSessionError('Motor return move did not settle before calibration')

    def _acquire_raster_calibration_tif(self, path_name: str, laser_powers=None) -> tuple[str, int, int, int]:
        """Restore the acquisition configuration even when calibration fails."""
        laser_powers = self._calibration_laser_powers(laser_powers)
        runtime = self._ensure_session(path_name)
        hsi = runtime.path_config.hsi_variable
        self._wait_raster_calibration_idle(path_name)
        with runtime.lock:
            runtime.session.eval(
                f"assert(strcmpi({hsi}.acqState,'idle'),'Stop acquisition before calibration'); "
                f"optoRasterCalRestoreState=struct('logging',{hsi}.hChannels.loggingEnable,"
                f"'channels',{hsi}.hChannels.channelSave,'path',{hsi}.hScan2D.logFilePath,"
                f"'stem',{hsi}.hScan2D.logFileStem,'volumes',{hsi}.hStackManager.numVolumes);",
                timeout_s=runtime.path_config.command_timeout_s)
        try:
            acquisition = self._acquire_raster_calibration_tif_active(path_name, laser_powers)
            key = (path_name, os.path.normcase(os.path.abspath(acquisition[0])))
            self._raster_calibration_acquisitions[key] = deepcopy(self._raster_calibration_timing[path_name])
            return acquisition
        finally:
            with runtime.lock:
                restore_lines = runtime.session.eval(
                    "global photoStimVolumeController; photoStimVolumeController.stop(); "
                    f"if ~strcmpi({hsi}.acqState,'idle'), {hsi}.abort(); end; "
                    f"{hsi}.hChannels.loggingEnable=optoRasterCalRestoreState.logging; "
                    f"{hsi}.hChannels.channelSave=optoRasterCalRestoreState.channels; "
                    f"{hsi}.hScan2D.logFilePath=optoRasterCalRestoreState.path; "
                    f"{hsi}.hScan2D.logFileStem=optoRasterCalRestoreState.stem; "
                    f"{hsi}.hStackManager.numVolumes=optoRasterCalRestoreState.volumes; "
                    f"disp(['RASTER_CAL_RESTORED_POWER ' jsonencode({hsi}.hBeams.powers)]);",
                    timeout_s=runtime.path_config.command_timeout_s)
            for line in restore_lines or []:
                if line.startswith("RASTER_CAL_RESTORED_POWER "):
                    self.signals.log_message.emit(
                        f"[{path_name}] Calibration finished: restored ScanImage laser powers "
                        f"{line[len('RASTER_CAL_RESTORED_POWER '):]}%")

    def _acquire_raster_calibration_tif_active(self, path_name: str, laser_powers=None) -> tuple[str, int, int, int]:
        """Start Grab, correct electrical phase, then play and isolate the strip."""
        self._check_raster_calibration_cancelled(path_name)
        calibration_root = Path(r"V:\temp\raster_scan_calib")
        calibration_root.mkdir(parents=True, exist_ok=True)
        self._reset_raster_calibration_counter(path_name)
        run_dir = calibration_root / f"phase_corrected_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
        run_dir.mkdir(parents=True, exist_ok=True)
        self._start_raster_calibration_grab(path_name, str(run_dir), "raster_calibration", "1")
        self._check_raster_calibration_cancelled(path_name)
        self._prepare_raster_calibration(path_name, laser_powers)
        runtime = self._ensure_session(path_name)
        hsi = runtime.path_config.hsi_variable
        deadline = time.monotonic() + max(60.0, runtime.path_config.command_timeout_s * 4)
        stop_requested = False
        interval = None
        rejected_samples = 0
        last_rejection = "none"
        def log_interval_rejection(reason):
            nonlocal rejected_samples, last_rejection
            rejected_samples += 1
            last_rejection = reason
            self.signals.log_message.emit(
                f"[{path_name}] Calibration frame interval — rejected sample {rejected_samples}: {reason}")
        while time.monotonic() < deadline:
            self._check_raster_calibration_cancelled(path_name)
            if not stop_requested:
                with runtime.lock:
                    raster_lines = runtime.session.eval(
                        "global photoStimVolumeController; "
                        "disp(['RASTER_CAL_PLAYBACK ' jsonencode(captureRasterPlaybackSnapshot(photoStimVolumeController))]);",
                        timeout_s=min(5.0, runtime.path_config.command_timeout_s),
                    )
                snapshot = next((json.loads(line[len('RASTER_CAL_PLAYBACK '):])
                                 for line in raster_lines if line.startswith('RASTER_CAL_PLAYBACK ')), None)
                if snapshot is None:
                    raise MatlabSessionError("No calibration hardware playback status returned")
                if interval is None:
                    interval = self._raster_calibration_interval(snapshot, rejection_log=log_interval_rejection)
                    if interval is not None:
                        self.signals.log_message.emit(
                            f"[{path_name}] Calibration frame interval accepted: "
                            f"frames after {interval[0]} through {interval[1]}; "
                            f"{rejected_samples} rejected sample(s) before acceptance; "
                            f"counter bracket={snapshot.get('counterReadSpanS', 0)*1000:.2f} ms, "
                            f"read attempts={snapshot.get('readAttempts', 1)}")
                if snapshot["completed"]:
                    if interval is None:
                        raise MatlabSessionError(
                            "Could not establish calibration frame interval during playback. "
                            f"Rejected {rejected_samples} sample(s). Last rejection: {last_rejection}")
                    with runtime.lock:
                        runtime.session.eval(
                            f"if ~strcmpi({hsi}.acqState,'idle'), {hsi}.abort(); end;",
                            timeout_s=runtime.path_config.command_timeout_s,
                        )
                    stop_requested = True
                    break
                if snapshot.get("state", "").lower() == "idle":
                    break
            time.sleep(0.25)
        else:
            raise MatlabSessionError("Calibration Grab did not finish before timeout")
        if interval is None or not stop_requested:
            raise MatlabSessionError("Grab ended before calibration playback was verified complete")
        time.sleep(1.0)
        candidates = sorted(
            [*run_dir.glob("raster_calibration*.tif"), *run_dir.glob("raster_calibration*.tiff")],
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            raise FileNotFoundError(f"No calibration TIFF was written in {run_dir}")
        import re
        selections = []
        for candidate in candidates:
            with tifffile.TiffFile(candidate) as reader:
                pages = []
                for index, page in enumerate(reader.pages, 1):
                    match = re.search(r'(?m)^frameNumberAcquisition\s*=\s*(\d+)', page.description or '')
                    if match and interval[0] < int(match.group(1)) <= interval[1]:
                        pages.append(index)
                if len(pages) >= 3:
                    selections.append((len(pages),str(candidate),pages[0],pages[-1]))
        if not selections:
            raise MatlabSessionError("No TIFF contains at least three complete stimulated frames")
        _, tif_path, first_page, last_page = max(selections)
        self._raster_calibration_timing[path_name]['playbackFrameInterval'] = list(interval)
        return tif_path, first_page, last_page, interval[0]

    def _run_raster_calibration_once(self, path_name: str, laser_powers=None) -> None:
        """Run one center-strip calibration at the current zoom."""
        with self._raster_calibration_workflow(path_name):
            self._run_raster_calibration_once_active(path_name, laser_powers)

    def _run_raster_calibration_once_active(self, path_name, laser_powers):
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            lines = runtime.session.eval(
                f"disp(['RASTER_CAL_CURRENT_ZOOM ' num2str({runtime.path_config.hsi_variable}.hRoiManager.scanZoomFactor,17)]);",
                timeout_s=runtime.path_config.command_timeout_s)
        zoom = next(float(line.split(' ', 1)[1]) for line in lines if line.startswith('RASTER_CAL_CURRENT_ZOOM '))
        if not zoom.is_integer():
            raise ValueError('Automatic calibration requires an integer zoom')
        self._run_raster_calibration_zoom_range_active(path_name, int(zoom), int(zoom), laser_powers)

    def _run_raster_calibration_zoom_range(self, path_name: str, first_zoom: int, last_zoom: int, laser_powers=None) -> None:
        """Calibrate each integer zoom, then acquire confirmation TIFFs."""
        with self._raster_calibration_workflow(path_name):
            self._run_raster_calibration_zoom_range_active(path_name, first_zoom, last_zoom, laser_powers)

    def _run_raster_calibration_zoom_range_active(self, path_name, first_zoom, last_zoom, laser_powers):
        laser_powers = self._calibration_laser_powers(laser_powers)
        if first_zoom > last_zoom:
            first_zoom, last_zoom = last_zoom, first_zoom
        runtime = self._ensure_session(path_name)
        root = Path(r"V:\temp\raster_scan_calib")
        root.mkdir(parents=True, exist_ok=True)
        results = []
        report_path = root / f"zoom_search_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.json"
        report = dict(version=1, laserPowersPct=laser_powers, results=results,
                      originalOffsets=load_raster_calibration_offsets(self.repo_root), status='running')
        if not hasattr(self, '_raster_calibration_trial_offsets'):
            self._raster_calibration_trial_offsets = {}

        def save_report():
            temporary = report_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
            replace_calibration_file(temporary, report_path)

        def feedback(message):
            self.raster_calibration_ready.emit(path_name, dict(stage='zoom_search', message=message))

        try:
            for zoom in range(first_zoom, last_zoom + 1):
                self._check_raster_calibration_cancelled(path_name)
                record = dict(zoom=zoom, outcome='Failed', trials=[])
                results.append(record)

                def progress(update):
                    record.update(update)
                    save_report()

                def acquire(offset, label):
                    self._check_raster_calibration_cancelled(path_name)
                    if offset is None:
                        self._raster_calibration_trial_offsets.pop(path_name, None)
                    else:
                        self._raster_calibration_trial_offsets[path_name] = offset
                    feedback(f"Zoom {zoom}: {label}" + (f", offset={offset*1e6:+.3f} µs" if offset is not None else ''))
                    tif, first, last, trigger = self._acquire_raster_calibration_tif(path_name, laser_powers)
                    fit = self._analyze_raster_calibration(path_name, tif, first, last, trigger, publish=False, store=False)
                    scan = deepcopy(self._raster_calibration_timing[path_name]['calibrationScan'])
                    if record.get('baseline'):
                        validate_capture_context(record['baseline']['scan'], scan)
                    feedback(f"Zoom {zoom}: {label}, measured={fit['firstLineCenterDelayS']*1e6:+.3f} µs, "
                             f"line separation={fit['lineSeparationS']*1e6:.3f} µs")
                    return dict(label=label, fit=fit, scan=scan, tif_path=tif,
                                first_page=first, last_page=last, trigger_frame=trigger)

                def persist(offset):
                    self._check_raster_calibration_cancelled(path_name)
                    offsets = load_raster_calibration_offsets(self.repo_root)
                    offsets[f'z_{zoom}'] = float(offset)
                    save_raster_calibration_offsets(self.repo_root, offsets)

                try:
                    self._wait_raster_calibration_idle(path_name)
                    with runtime.lock:
                        runtime.session.eval(
                            f"assert(strcmpi({runtime.path_config.hsi_variable}.acqState,'idle')); "
                            f"{runtime.path_config.hsi_variable}.hRoiManager.scanZoomFactor={zoom};",
                            timeout_s=runtime.path_config.command_timeout_s)
                    search_zoom(acquire, persist, progress)
                    feedback(f"Zoom {zoom}: {record['outcome']} — {record['reason']}; "
                             f"retained offset={record['selectedOffsetS']*1e6:+.3f} µs")
                except MatlabSessionCancelled:
                    record.update(outcome='Aborted', reason='User aborted; previous offset retained')
                    raise
                except Exception as exc:
                    record.update(outcome='Failed', reason=str(exc))
                    feedback(f"Zoom {zoom}: failed; previous offset retained — {exc}")
                    # A bad capture must not stop other zooms. Continue only
                    # after a responsive, idle and settled rig is confirmed.
                    self._wait_raster_calibration_idle(path_name)
                finally:
                    self._raster_calibration_trial_offsets.pop(path_name, None)
                    save_report()
            report['status'] = 'finished'
        except Exception as exc:
            report.update(status='aborted' if isinstance(exc, MatlabSessionCancelled) else 'failed', error=str(exc))
            raise
        finally:
            self._raster_calibration_trial_offsets.pop(path_name, None)
            save_report()
            # Temporary trials never modified the saved map; restore its
            # workspace representation for subsequent manual PREP as well.
            try:
                with runtime.lock:
                    self._sync_raster_calibration_offsets(runtime)
            except Exception as exc:
                feedback(f"Saved calibration retained; workspace resync unavailable: {exc}")
            self.raster_calibration_ready.emit(path_name, dict(stage='range_fit', results=results, report_path=str(report_path)))

    def _show_raster_daq_config(self, path_name: str, result: object) -> None:
        if not isinstance(result, dict):
            result = {"status": result}
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Raster stimulation DAQ config — {path_name}")
        dialog.resize(700, 560)
        layout = QVBoxLayout(dialog)
        settings_box = QGroupBox("UDP raster trigger settings (stored in config.ini)")
        settings_layout = QFormLayout(settings_box)
        settings = load_raster_trigger_settings(self.repo_root)
        external = QCheckBox("Externally triggered")
        external.setChecked(settings["external_trigger"])
        source = QLineEdit(settings["external_arm_source"])
        source.setPlaceholderText("e.g. /PXI1Slot4/PFI0")
        settings_layout.addRow("Trigger mode", external)
        settings_layout.addRow("External arm source", source)
        layout.addWidget(settings_box)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText(json.dumps(result, indent=2, sort_keys=True, default=str))
        layout.addWidget(text)
        buttons = QDialogButtonBox()
        calibrate = buttons.addButton("Calibrate center-strip timing…", QDialogButtonBox.ButtonRole.ActionRole)
        plot_offsets = buttons.addButton("Plot phase offsets…", QDialogButtonBox.ButtonRole.ActionRole)
        save = buttons.addButton("Save settings", QDialogButtonBox.ButtonRole.AcceptRole)
        close = buttons.addButton(QDialogButtonBox.StandardButton.Close)
        save.clicked.connect(
            lambda: self._save_raster_trigger_settings(
                external.isChecked(), source.text(), dialog
            )
        )
        close.clicked.connect(dialog.reject)
        calibrate.clicked.connect(lambda: self._open_raster_calibration_dialog(path_name))
        plot_offsets.clicked.connect(lambda: self._spawn_action(
            path_name, "read phase offsets", self._read_raster_phase_offsets))
        layout.addWidget(buttons)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._raster_daq_dialog = dialog

    def _capture_scanimage_phase_offsets(self, path_name, zooms=()):
        runtime = self._ensure_session(path_name)
        if runtime.session.simulated:
            return {"error": "Internal ScanImage phase map unavailable in simulated mode."}
        expression = "[" + " ".join(str(zoom) for zoom in zooms) + "]"
        with runtime.lock:
            lines = runtime.session.eval(
                f"disp(['RASTER_SCAN_PHASE ' jsonencode(captureRasterPhaseOffsets("
                f"{runtime.path_config.hsi_variable},{expression}))]);",
                timeout_s=min(runtime.path_config.command_timeout_s, 10))
        packet = next((json.loads(line[len("RASTER_SCAN_PHASE "):])
                       for line in lines if line.startswith("RASTER_SCAN_PHASE ")), None)
        if packet is None:
            raise MatlabSessionError("ScanImage did not return its internal phase map")
        return packet

    def _read_raster_phase_offsets(self, path_name: str, message="") -> None:
        offsets = load_raster_calibration_offsets(self.repo_root)
        rows = []
        for key, value in offsets.items():
            try:
                zoom = float(key[2:].replace("_", ".")) if key.startswith("z_") else float("nan")
            except ValueError:
                continue
            if math.isfinite(zoom) and zoom >= 1:
                rows.append((zoom, value))
        rows.sort()
        internal = {}
        try:
            internal = self._capture_scanimage_phase_offsets(path_name, [zoom for zoom, _ in rows])
        except Exception as exc:
            internal = {"error": str(exc)}
        saved, record_error = None, ""
        if internal.get("configFile"):
            try:
                saved = load_record(self._runtimes[path_name].path_config, internal)
            except Exception as exc:
                record_error = str(exc)
        self.raster_phase_offsets_ready.emit(path_name, {
            "internal": internal, "raster": rows, "saved": saved,
            "recordError": record_error, "message": message})

    def _show_raster_phase_offsets(self, path_name: str, data: object) -> None:
        """Display independent ScanImage and GUI calibration sources together."""
        existing = getattr(self, "_raster_phase_offsets_dialog", None)
        if existing is not None:
            existing.close()
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Phase offsets — {path_name}")
        dialog.resize(850, 740)
        layout = QVBoxLayout(dialog)
        figure = Figure(figsize=(8, 7), layout="constrained")
        canvas = FigureCanvasQTAgg(figure)
        upper, lower = figure.subplots(2, 1, sharex=True)
        internal = data["internal"]
        zooms = np.atleast_1d(internal.get("zooms", [])).astype(float)
        phases = np.atleast_1d(internal.get("phaseS", [])).astype(float)
        saved = data.get("saved")
        if zooms.size:
            upper.plot(zooms, phases * 1e6, "o-", color="tab:blue", label="ScanImage phase map")
        if internal.get("currentZoom") is not None:
            upper.plot([internal["currentZoom"]], [internal["currentPhaseS"] * 1e6],
                       "x", color="tab:red", markersize=9, label="Current ScanImage value")
        if saved and internal.get("lookupZooms"):
            saved_curve = lookup_phases(saved["phase"], internal["lookupVoltages"])
            upper.plot(np.atleast_1d(internal["lookupZooms"]), np.asarray(saved_curve) * 1e6,
                       "s--", color="tab:purple", label="GUI saved phase record")
        if zooms.size or internal.get("currentZoom") is not None or saved:
            upper.legend(loc="best")
        if internal.get("error"):
            upper.text(.5, .5, internal["error"], transform=upper.transAxes,
                       ha="center", va="center", wrap=True)
        upper.set_title("ScanImage internal scan-phase offsets" +
                        (f" — {internal['mode']}" if internal.get("mode") else ""))
        upper.set_ylabel("Scan phase (µs)")
        rows = data["raster"]
        if rows:
            lower.plot([zoom for zoom, _ in rows], [value * 1e6 for _, value in rows],
                       "o-", color="tab:orange")
        else:
            lower.text(.5, .5, "No raster calibration offsets saved in config.ini yet.",
                       transform=lower.transAxes, ha="center", va="center")
        lower.set_title("Raster pattern timing offsets — 2P Opto GUI calibration")
        lower.set_ylabel("Pattern time offset (µs)")
        lower.set_xlabel("ScanImage zoom")
        for axis in (upper, lower):
            axis.grid(True, alpha=.3)
        canvas.draw_idle()
        layout.addWidget(canvas, 1)
        config_label = QLabel("ScanImage CFG: " + str(internal.get("configFile") or "not available"))
        config_label.setWordWrap(True)
        layout.addWidget(config_label)
        comparison = QPlainTextEdit()
        comparison.setReadOnly(True)
        comparison.setMaximumHeight(140)
        comparison.setPlainText(comparison_text(saved, internal) if saved else
            data.get("recordError") or "No GUI phase record saved for this rig/configuration and ScanImage CFG.")
        layout.addWidget(comparison)
        record_buttons = QHBoxLayout()
        save_phase = QPushButton("Save current scan phase to GUI config")
        restore_phase = QPushButton("Use GUI scan phase in ScanImage")
        save_phase.setEnabled(bool(internal.get("configFile") and internal.get("mapVoltages")))
        restore_phase.setEnabled(saved is not None)
        record_buttons.addWidget(save_phase)
        record_buttons.addWidget(restore_phase)
        layout.addLayout(record_buttons)
        import_phase = QPushButton('Load scan phase from another config…')
        import_phase.setEnabled(bool(internal.get('configFile') and internal.get('scannerName') and
                                     internal.get('sampleRateHz') and 'MROI' not in internal.get('error', '')))
        import_phase.clicked.connect(lambda: self._open_scan_phase_import(path_name, internal))
        layout.addWidget(import_phase)
        record_feedback = QLabel(data.get("message", ""))
        record_feedback.setWordWrap(True)
        layout.addWidget(record_feedback)
        def record_action(action):
            if action == "restore":
                answer = QMessageBox.question(dialog, "Restore GUI scan-phase record",
                    "Replace ScanImage's complete internal phase table and lookup mode with this GUI record? "
                    "The old table will be backed up. The loaded CFG file's other settings will not be saved.")
                if answer != QMessageBox.StandardButton.Yes:
                    return
            save_phase.setEnabled(False)
            restore_phase.setEnabled(False)
            record_feedback.setText("Saving phase record…" if action == "save" else "Restoring phase record…")
            self._spawn_action(path_name, f"{action} GUI scan-phase record",
                lambda name: self._raster_phase_record_action(name, action, internal, saved))
        save_phase.clicked.connect(lambda: record_action("save"))
        restore_phase.clicked.connect(lambda: record_action("restore"))
        def record_result(name, result):
            if name == path_name and result.get("error"):
                record_feedback.setText(result["error"])
                save_phase.setEnabled(bool(internal.get("configFile") and internal.get("mapVoltages")))
                restore_phase.setEnabled(saved is not None)
        self.raster_phase_record_ready.connect(record_result)
        fit = QPushButton("Linear fit → ScanImage phase map…")
        fit.setEnabled(bool(np.any(internal.get("recorded", []))) and not internal.get("error"))
        fit.clicked.connect(lambda: self._open_scanimage_phase_fit(path_name, internal))
        layout.addWidget(fit)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._raster_phase_offsets_dialog = dialog

    def _raster_phase_record_action(self, path_name, action, displayed, record):
        try:
            runtime = self._ensure_session(path_name)
            if runtime.session.simulated:
                raise MatlabSessionError("Scan-phase records require a real ScanImage configuration")
            if action == "save":
                current = self._capture_scanimage_phase_offsets(path_name)
                if cfg_identity(current.get("configFile")) != cfg_identity(displayed.get("configFile")):
                    raise MatlabSessionError("Loaded ScanImage CFG changed; reopen the phase plot")
                target = save_record(runtime.path_config, current)
                message = f"GUI scan-phase record saved to {target}"
            elif action in {"restore", "import"}:
                prepared = prepare_import_record(record, runtime.path_config, displayed) if action == 'import' else record
                phase = validate_record(prepared, runtime.path_config, displayed)
                payload = matlab_string(json.dumps(dict(saved=phase, expected=displayed), allow_nan=False))
                with runtime.lock:
                    lines = runtime.session.eval(
                        f"disp(['RASTER_PHASE_RECORD ' jsonencode(restoreRasterPhaseRecord("
                        f"{runtime.path_config.hsi_variable},jsondecode({payload})))]);",
                        timeout_s=runtime.path_config.command_timeout_s)
                result = next((json.loads(line[len("RASTER_PHASE_RECORD "):])
                               for line in lines if line.startswith("RASTER_PHASE_RECORD ")), None)
                if result is None:
                    raise MatlabSessionError("Phase restoration was not confirmed; refresh before retrying")
                message = f"GUI phase record applied and saved in ScanImage. Previous table backup: {result['backupPath']}"
                if action == 'import':
                    try:
                        target = save_record(runtime.path_config, phase, imported_from=prepared['importedFrom'])
                    except Exception as save_error:
                        # The GUI record is part of the transfer: if its save
                        # fails, restore the original target phase table too.
                        expected_import = dict(displayed, mapVoltages=phase['mapVoltages'],
                                               mapPhaseS=phase['mapPhaseS'], mode=phase['mode'])
                        rollback = matlab_string(json.dumps(dict(saved=displayed, expected=expected_import), allow_nan=False))
                        try:
                            with runtime.lock:
                                runtime.session.eval(
                                    f"restoreRasterPhaseRecord({runtime.path_config.hsi_variable},jsondecode({rollback}));",
                                    timeout_s=runtime.path_config.command_timeout_s)
                        except Exception as restore_error:
                            raise MatlabSessionError(f'Could not save imported GUI record or restore the previous map. '
                                f"Backup: {result['backupPath']}. {restore_error}") from save_error
                        raise MatlabSessionError(f'Could not save imported GUI record; previous phase table restored: {save_error}') from save_error
                    message = (f"Imported scan phase from {prepared['importedFrom']['configFile']} into {phase['configFile']}. "
                               f"Target GUI record: {target}. Previous table backup: {result['backupPath']}")
            else:
                raise ValueError("Unknown scan-phase record action")
            self.raster_phase_record_ready.emit(path_name, {"message": message, "action": action})
            self._read_raster_phase_offsets(path_name, message)
        except Exception as exc:
            self.raster_phase_record_ready.emit(path_name, {"error": str(exc), "action": action})
            raise

    def _open_scan_phase_import(self, path_name, internal):
        existing = getattr(self, '_scan_phase_import_dialog', None)
        if existing is not None:
            try:
                if existing.busy:
                    existing.show(); existing.raise_(); return
                existing.close()
            except RuntimeError:
                pass  # Qt may already have deleted the closed dialog.
        root = get_config_root_setting()
        if root is None:
            root = self._runtimes[path_name].path_config.directory.parent.parent
        dialog = ScanPhaseImportDialog(self, path_name, internal, root)
        dialog.show(); dialog.raise_(); dialog.activateWindow()
        self._scan_phase_import_dialog = dialog

    def _open_scanimage_phase_fit(self, path_name, internal):
        existing = getattr(self, "_raster_phase_fit_dialog", None)
        if existing is not None and existing.path == path_name and (existing.isVisible() or existing.busy):
            existing.show()
            existing.raise_()
            return
        dialog = ScanImagePhaseFitDialog(self, path_name, internal)
        dialog.show()
        self._raster_phase_fit_dialog = dialog

    def _apply_scanimage_phase_fit(self, path_name, request):
        try:
            runtime = self._ensure_session(path_name)
            if runtime.session.simulated:
                raise MatlabSessionError("Internal ScanImage phase fitting requires a real MATLAB session")
            payload = matlab_string(json.dumps(request, allow_nan=False))
            with runtime.lock:
                lines = runtime.session.eval(
                    f"disp(['RASTER_PHASE_FIT ' jsonencode(applyRasterPhaseFit("
                    f"{runtime.path_config.hsi_variable},jsondecode({payload})))]);",
                    timeout_s=runtime.path_config.command_timeout_s)
            result = next((json.loads(line[len("RASTER_PHASE_FIT "):])
                           for line in lines if line.startswith("RASTER_PHASE_FIT ")), None)
            if result is None:
                raise MatlabSessionError("ScanImage phase-map update was not confirmed; refresh before retrying")
            self.raster_phase_fit_ready.emit(path_name, result)
            self._read_raster_phase_offsets(path_name)
        except Exception as exc:
            self.raster_phase_fit_ready.emit(path_name, {"error": str(exc)})
            raise

    def _open_raster_calibration_dialog(self, path_name: str) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Raster timing calibration — {path_name}")
        dialog.resize(700, 500)
        layout = QVBoxLayout(dialog)
        instructions = QLabel(
            "Use a uniform fluorescent target. Automatic calibration starts a logged Grab, "
            "verifies electrical clock phase, then plays and analyzes the strip. "
            "For manual operation: start the logged Grab first, then prepare the strip; "
            "analyze only its playback frames."
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        controls = QHBoxLayout()
        run_range = QPushButton("Run calibration for zoom range…")
        run_once = QPushButton("Run calibration at current zoom")
        prepare = QPushButton("Prepare + arm center strip")
        grab = QPushButton("Set logging + start Grab…")
        select = QPushButton("Analyze TIFF…")
        controls.addWidget(run_range)
        controls.addWidget(run_once)
        abort = QPushButton("Abort calibration")
        abort.setStyleSheet("color: #b91c1c; font-weight: bold;")
        abort.setEnabled(path_name in self._raster_calibration_cancel_events)
        abort.clicked.connect(lambda: self._abort_raster_calibration(path_name))
        controls.addWidget(abort)
        layout.addLayout(controls)
        manual_controls = QHBoxLayout()
        for button in (grab, prepare, select):
            manual_controls.addWidget(button)
        layout.addLayout(manual_controls)
        output = QPlainTextEdit()
        output.setReadOnly(True)
        layout.addWidget(output, 1)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        footer = QHBoxLayout()
        open_results = QPushButton('Open saved results…')
        def open_report():
            filename, _ = QFileDialog.getOpenFileName(dialog, 'Open zoom calibration results',
                r'V:\temp\raster_scan_calib', 'Calibration reports (*.json)')
            if filename:
                try:
                    self.open_raster_calibration_report(path_name, filename)
                except Exception as exc:
                    QMessageBox.warning(dialog, 'Could not open calibration report', str(exc))
        open_results.clicked.connect(open_report)
        footer.addWidget(open_results)
        footer.addStretch()
        footer.addWidget(close)
        layout.addLayout(footer)
        capture_info = {"directory": "", "stem": ""}
        def prepare_strip():
            powers = self._prompt_calibration_laser_powers(dialog)
            if powers is not None:
                self._spawn_action(path_name, "prepare Raster center-strip calibration",
                    lambda name: self._prepare_raster_calibration(name, powers))
        prepare.clicked.connect(prepare_strip)
        def start_range():
            first, ok1 = QInputDialog.getInt(dialog, "Zoom range", "First integer zoom:", 1, 1, 100)
            if not ok1: return
            last, ok2 = QInputDialog.getInt(dialog, "Zoom range", "Last integer zoom:", first, 1, 100)
            if ok2:
                powers = self._prompt_calibration_laser_powers(dialog)
                if powers is not None:
                    self._spawn_action(path_name, f"calibrate Raster zooms {first}-{last}",
                        lambda name: self._run_raster_calibration_zoom_range(name, first, last, powers))
        run_range.clicked.connect(start_range)
        def start_once():
            powers = self._prompt_calibration_laser_powers(dialog)
            if powers is not None:
                self._spawn_action(path_name, 'run phase-corrected calibration at current zoom',
                    lambda name: self._run_raster_calibration_once(name, powers))
        run_once.clicked.connect(start_once)

        def start_grab():
            calibration_root = Path(r"V:\temp\raster_scan_calib")
            calibration_root.mkdir(parents=True, exist_ok=True)
            output_dir = QFileDialog.getExistingDirectory(
                dialog,
                "Calibration TIFF output root",
                str(calibration_root),
            )
            if not output_dir:
                return
            zoom = self._raster_calibration_timing.get(path_name, {}).get("calibrationZoom", "unknown")
            zoom_text = str(zoom).replace(".", "p").replace("/", "_")
            run_dir = Path(output_dir) / f"zoom_{zoom_text}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            run_dir.mkdir(parents=True, exist_ok=True)
            stem, ok1 = QInputDialog.getText(dialog, "Calibration filename", "TIFF filename stem:", text="raster_calibration")
            if not ok1 or not stem.strip():
                return
            channels, ok2 = QInputDialog.getText(dialog, "Saved channels", "Channel numbers to save (comma-separated):", text="1")
            if not ok2:
                return
            capture_info.update(directory=str(run_dir), stem=stem.strip())
            def start_manual(name):
                self._wait_raster_calibration_idle(name)
                self._reset_raster_calibration_counter(name)
                self._start_raster_calibration_grab(name, str(run_dir), stem.strip(), channels)
            self._spawn_action(
                path_name,
                "configure logging and start Raster calibration Grab",
                start_manual,
            )

        grab.clicked.connect(start_grab)

        def analyze():
            tif = ""
            if capture_info["directory"]:
                candidates = sorted(
                    [*Path(capture_info["directory"]).glob(capture_info["stem"] + "*.tif"),
                     *Path(capture_info["directory"]).glob(capture_info["stem"] + "*.tiff")],
                    key=lambda item: item.stat().st_mtime,
                    reverse=True,
                )
                if candidates:
                    tif = str(candidates[0])
            if not tif:
                tif, _ = QFileDialog.getOpenFileName(dialog, "Select original ScanImage TIFF", "", "TIFF files (*.tif *.tiff)")
            if not tif:
                return
            first, ok1 = QInputDialog.getInt(dialog, "First TIFF page", "First page:", 1, 1, 100000)
            if not ok1:
                return
            last, ok2 = QInputDialog.getInt(dialog, "Last TIFF page", "Last page:", first + 20, first, 100000)
            if not ok2:
                return
            trigger, ok3 = QInputDialog.getInt(dialog, "Trigger frame", "Acquired frame at DO start edge:", 1, 1, 100000000)
            if not ok3:
                return
            self._spawn_action(path_name, "analyze Raster center-strip calibration", lambda name: self._analyze_raster_calibration(name, tif, first, last, trigger))

        select.clicked.connect(analyze)
        def update_workflow(name, result):
            if name != path_name or not isinstance(result, dict):
                return
            stage = result.get("stage")
            if stage not in {"workflow_started", "workflow_finished", "abort_requested"}:
                return
            active = stage != "workflow_finished"
            for button in (run_range, run_once, prepare, grab, select):
                button.setEnabled(not active)
            abort.setEnabled(active and stage != "abort_requested")
            abort.setText("Aborting…" if stage == "abort_requested" else "Abort calibration")
        self.raster_calibration_ready.connect(update_workflow)
        if path_name in self._raster_calibration_cancel_events:
            update_workflow(path_name, {"stage": "workflow_started"})
        self.raster_calibration_ready.connect(
            lambda name, result: output.appendPlainText(self._format_raster_calibration_feedback(result))
            if name == path_name else None
        )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._raster_calibration_dialog = dialog

    def _show_raster_calibration_result(self, path_name: str, result: object) -> None:
        self.signals.log_message.emit(f"[{path_name}] Raster calibration: {self._format_raster_calibration_feedback(result)}")
        if isinstance(result, dict) and result.get("stage") == "range_fit":
            results = result.get("results", [])
            if not results:
                return
            dialog = RasterZoomCalibrationDialog(path_name, results, self)
            dialog.show(); dialog.raise_(); dialog.activateWindow()
            self._raster_calibration_result_dialog = dialog
            return
        if not isinstance(result, dict) or result.get("stage") != "fit":
            return
        fit = result.get("fit", {})
        first_line_delay_us = float(
            fit.get("firstLineCenterDelayS", -float(fit.get("offsetDeltaS", 0)))
        ) * 1e6
        summary = (
            f"First-line bar-center delay: {first_line_delay_us:+.3f} µs\n"
            f"Frame offset correction: {float(fit.get('offsetDeltaS', 0))*1e6:+.3f} µs\n"
            f"Analyzed frames: all planes/frames (TIFF acquisition frames {fit.get('fitFrames', [])})\n"
            f"Averaged volumes: {fit.get('averagedVolumes', '?')}\n"
            "Frame drift: not measured from volume averages\n"
            f"Line correction: {float(fit.get('lineDeltaS', 0))*1e9:+.3f} ns\n"
            "Estimator: median odd-line profile, half-height bar edges\n"
            "These corrections have been applied to the next Raster PREP."
        )
        try:
            stack = tifffile.imread(str(result["tif_path"]))
            stack = np.asarray(stack)
            if stack.ndim == 2:
                stack = stack[None, ...]
            first = max(1, int(result.get("first_page", 1))) - 1
            last = min(stack.shape[0], int(result.get("last_page", stack.shape[0])))
            pages = stack[first:last]
            indices = np.linspace(0, len(pages) - 1, min(6, len(pages))).astype(int) if len(pages) else []
            dialog = QDialog(self)
            dialog.setWindowTitle(f"Raster calibration result — {path_name}")
            dialog.resize(900, 700)
            layout = QVBoxLayout(dialog)
            layout.addWidget(QLabel(summary))
            figure = Figure(figsize=(10, 6), layout="constrained")
            canvas = FigureCanvasQTAgg(figure)
            layout.addWidget(canvas, 1)
            axes = figure.subplots(max(1, len(indices)), 1, squeeze=False).ravel()
            for axis, index in zip(axes, indices):
                axis.imshow(pages[index], cmap="gray")
                axis.set_title(f"TIFF page {first + index + 1} — original calibration capture")
                axis.set_axis_off()
            canvas.draw_idle()
            close = QPushButton("Close")
            close.clicked.connect(dialog.accept)
            layout.addWidget(close)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            self._raster_calibration_result_dialog = dialog
        except Exception as exc:
            self.signals.log_message.emit(f"[{path_name}] Raster calibration image preview unavailable: {exc}")

    def open_raster_calibration_report(self, path_name, filename):
        data = json.loads(Path(filename).read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('results'), list) or not data['results']:
            raise ValueError('Select a saved zoom calibration report')
        if not all(isinstance(item, dict) and 'zoom' in item for item in data['results']):
            raise ValueError('Invalid zoom calibration results')
        self._show_raster_calibration_result(path_name, dict(stage='range_fit', results=data['results'], report_path=str(filename)))

    @staticmethod
    def _format_raster_calibration_feedback(result: object) -> str:
        if not isinstance(result, dict):
            return str(result)
        stage = result.get("stage", "update")
        if stage == 'zoom_search':
            return result.get('message', '')
        if stage == 'range_fit':
            return f"Zoom calibration results available. Report: {result.get('report_path', '')}"
        if stage == "zoom_measured":
            equation = (f"applied {result['appliedOffsetS']*1e6:+.3f} µs + "
                        f"correction {result['correctionS']*1e6:+.3f} µs = "
                        f"net {result['netOffsetS']*1e6:+.3f} µs"
                        if result.get("appliedOffsetS") is not None and result.get("netOffsetS") is not None else
                        f"additional correction {result['correctionS']*1e6:+.3f} µs")
            return (f"Zoom {result['zoom']:g}: detected offset {result['detectedOffsetS']*1e6:+.3f} µs; "
                    f"{equation}. Acquiring confirmation…")
        if stage == "zoom_confirmed":
            return f"Zoom {result['zoom']:g}: confirmation residual offset {result['detectedOffsetS']*1e6:+.3f} µs."
        if stage in {"workflow_started", "workflow_finished", "workflow_aborted", "abort_requested"}:
            return {
                "workflow_started": "Calibration started.",
                "workflow_finished": "Calibration workflow ended; controls available.",
                "workflow_aborted": "Calibration aborted; remaining acquisitions cancelled and acquisition settings restored.",
                "abort_requested": "Abort requested; waiting for the current MATLAB operation, then stopping and restoring settings…",
            }[stage]
        if stage == "prepared":
            status = result.get("status", {})
            if isinstance(status, dict):
                zoom = status.get("calibrationZoom", "?")
                duration = float(status.get("stimDurationS", 0) or 0)
                phase = float(status.get("scanPhaseCorrectionS", 0) or 0) * 1e6
                offset = float(status.get("frameStartOffsetS", 0) or 0) * 1e6
                power = (f", requested powers={status['calibrationLaserPowersPct']}%"
                         if "calibrationLaserPowersPct" in status else "")
                if "actualLaserPowersPct" in status:
                    power += f", ScanImage readback={status['actualLaserPowersPct']}%"
                return (f"Center strip prepared and armed — zoom={zoom}, duration={duration:g}s, "
                        f"pattern offset={offset:+.3f} µs, added scan phase={phase:+.3f} µs{power}")
            return "Center strip prepared and armed"
        if stage == "grab_started":
            channels = ",".join(map(str, result.get("channels", [])))
            return f"Calibration Grab started — channels={channels}, output={result.get('output_dir', '')}"
        if stage == "fit":
            fit = result.get("fit", {})
            return (
                f"Calibration fit — offset={float(fit.get('offsetDeltaS', 0))*1e6:+.3f} µs, "
                f"frame={float(fit.get('frameDeltaS', 0))*1e6:+.3f} µs, "
                f"line={float(fit.get('lineDeltaS', 0))*1e9:+.3f} ns, "
                "estimator=odd-line bar edges"
            )
        return f"Calibration {stage}"

    def _save_raster_trigger_settings(self, external: bool, source: str, dialog: QDialog) -> None:
        config_path = self.repo_root / "config.ini"
        config = configparser.ConfigParser()
        config.read(config_path, encoding="utf-8")
        if not config.has_section("raster"):
            config.add_section("raster")
        config.set("raster", "external_trigger", "true" if external else "false")
        config.set("raster", "external_arm_source", source.strip())
        with config_path.open("w", encoding="utf-8") as handle:
            config.write(handle)
        self.signals.log_message.emit(
            f"[raster] saved UDP trigger settings: external_trigger={external}, "
            f"external_arm_source={source.strip() or '<unset>'}"
        )
        dialog.accept()

    def _handle_raster_udp_message(self, path_name, payload, address):
        message = self._extract_json_command(payload)
        if message is None:
            message = payload.decode("utf-8", errors="replace").strip()
        action = message.get("action", "raster_stimulus") if isinstance(message, dict) else "opto_stimulus"
        self.signals.path_udp_log.emit(
            path_name,
            f"[{path_name} raster udp {address[0]}:{address[1]}] received action={action}",
        )
        self.signals.log_message.emit(
            f"[{path_name}] raster UDP request received: action={action}"
            + (f" request_id={message.get('request_id')}" if isinstance(message, dict) and message.get("request_id") else "")
        )
        self._raster_udp(path_name, message, address, dedicated=True)

    def _raster_udp(self, path_name, command, address, request_id="", dedicated=False):
        def worker():
            action = command.get("action", "raster_stimulus") if isinstance(command, dict) else "opto_stimulus"
            reply = dict(action=action, request_id=command.get("request_id", request_id) if isinstance(command, dict) else request_id)
            try:
                if action in {"raster_status", "raster_stop"}:
                    self.signals.log_message.emit(f"[{path_name}] raster UDP executing {action}")
                    result = self.run_raster(path_name, "status" if action == "raster_status" else "stop")
                    reply.update(status="ready", idle=not result.get("armed", False), raster=result)
                elif action in {"opto_stimulus", "opto", "raster_stimulus", "raster_describe"}:
                    self.signals.log_message.emit(f"[{path_name}] raster UDP resolving schema request")
                    design, duration, identity = resolve_raster_request(
                        command,
                        self.schema_root,
                        trigger_settings=load_raster_trigger_settings(self.repo_root),
                    )
                    self.signals.log_message.emit(
                        f"[{path_name}] raster schema resolved: "
                        f"schema={identity['schema_name']} pattern={identity['pattern_name']} "
                        f"duration={duration:g}s external_trigger={identity['external_trigger']}"
                    )
                    if action == "raster_describe":
                        reply.update(status="ready", duration_s=duration, **identity)
                    else:
                        self.signals.log_message.emit(
                            f"[{path_name}] raster stimulation preparing/arming waveform"
                        )
                        result = self.run_raster(path_name, "stimulate", design, duration)
                        reply.update(status="ready", duration_s=duration, raster=result, **identity)
                        self.signals.log_message.emit(
                            f"[{path_name}] raster stimulation prepared and armed; waiting for volume trigger"
                        )
                else:
                    raise ValueError(f"Unsupported raster action: {action}")
            except Exception as exc:
                reply.update(status="error", error=str(exc))
                self.signals.log_message.emit(f"[{path_name}] raster UDP error: {exc}")
            if dedicated:
                runtime = self._runtimes.get(path_name)
                if runtime and runtime.raster_listener:
                    runtime.raster_listener.send(json.dumps(reply).encode(), address)
            else:
                self._send_json_reply(path_name, address, reply)
        threading.Thread(target=worker, daemon=True).start()

    def __init__(
        self,
        schema_path_provider: Callable[[], Path | None],
        project_provider: Callable[[], ExperimentProject],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.schema_path_provider = schema_path_provider
        self.project_provider = project_provider
        self.repo_root = Path(__file__).resolve().parents[2]
        self._diagnostic_log_lock = threading.Lock()
        self._diagnostic_log_path = self._initialize_diagnostic_log()
        self._resource_log_lock = threading.Lock()
        self._resource_log_path = self._initialize_resource_log()
        self._resource_monitor_stop = threading.Event()
        self._resource_monitor_thread = threading.Thread(
            target=self._resource_monitor_worker,
            name="opto-resource-monitor",
            daemon=True,
        )
        self._resource_monitor_thread.start()
        self.signals = _ControlSignals()
        self.signals.log_message.connect(self._append_log)
        self.signals.simple_status_message.connect(self._append_simple_status)
        self.signals.log_message.connect(
            self._append_diagnostic_log,
            Qt.ConnectionType.DirectConnection,
        )
        self.signals.path_udp_log.connect(
            self._append_udp_diagnostic_log,
            Qt.ConnectionType.DirectConnection,
        )
        self.signals.path_status.connect(
            self._append_status_diagnostic_log,
            Qt.ConnectionType.DirectConnection,
        )
        self.signals.update_connecting_dialog.connect(
            self._append_connection_diagnostic_log,
            Qt.ConnectionType.DirectConnection,
        )
        self.signals.path_status.connect(self._set_path_status)
        self.signals.path_udp_log.connect(self._append_path_udp_log)
        self.signals.waveform_test_result.connect(lambda *_: None)
        self.signals.udp_message.connect(self._handle_udp_message)
        self.raster_udp_message.connect(self._handle_raster_udp_message)
        self.raster_daq_status_ready.connect(self._show_raster_daq_config)
        self.raster_calibration_ready.connect(self._show_raster_calibration_result)
        self.raster_phase_offsets_ready.connect(self._show_raster_phase_offsets)
        self.signals.remote_prompt_response.connect(self._handle_remote_prompt_response)
        self.signals.matlab_session_lost.connect(self._show_matlab_session_lost_prompt)
        self.signals.show_connecting_dialog.connect(self._show_connecting_dialog)
        self.signals.update_connecting_dialog.connect(self._update_connecting_dialog)
        self.signals.hide_connecting_dialog.connect(self._hide_connecting_dialog)
        self.signals.update_progress.connect(self._append_update_progress)
        self.signals.update_status_ready.connect(self._begin_update_after_status)
        self.signals.update_finished.connect(self._finish_update_and_restart)
        self.machine_config: MachineConfig | None = None
        self._runtimes: dict[str, PathRuntime] = {}
        self._raster_calibration_timing: dict[str, dict[str, object]] = {}
        self._raster_calibration_acquisitions: dict[tuple[str, str], dict] = {}
        self._raster_calibration_cancel_events: dict[str, threading.Event] = {}
        self._raster_calibration_workflow_lock = threading.Lock()
        self._path_tabs: dict[str, PathTabWidgets] = {}
        self._raster_mode_controls: dict[str, RasterModeControl] = {}
        self._connect_dialogs: dict[str, MatlabConnectDialog] = {}
        self._update_progress_dialog: UpdateProgressDialog | None = None
        self._update_in_progress = False
        self._ignore_combo_changes = False
        self._current_machine_name = ""
        self._current_config_name = ""
        self._last_exp_id = ""
        self._debug_history: list[tuple[str, str, bool]] = []
        self._startup_reconnect_prompt_pending = True
        self._startup_reconnect_prompt_shown = False
        self._startup_reconnect_prompt_box: QMessageBox | None = None
        self._startup_reconnect_prompt_paths: list[str] = []
        self._remote_prompt_token = 0
        self._remote_prompt_waiters: dict[int, tuple[threading.Event, dict[str, object]]] = {}
        self._session_loss_prompt_boxes: dict[str, QMessageBox] = {}
        self._debug_category_enabled: dict[str, bool] = {
            "general": True,
            "udp": True,
            "experiment": True,
            "software_trigger_times": True,
            "software_trigger_count": True,
            "stimuli": True,
            "phase_mask_batch": True,
        }
        self._online_analysis = OnlineAnalysisState()
        self._gui_state_path = self.repo_root / ".gui_state.ini"
        self.save_root, self.schema_root = self._load_path_roots()
        self._build_ui()
        self._load_gui_state()
        self.reload_discovery()
        QTimer.singleShot(0, self._ensure_config_root_selected)

    @staticmethod
    def _sequence_position_delta(before_position: int | None, after_position: int | None) -> int:
        if before_position is None or after_position is None:
            return 0
        return max(0, after_position - before_position)

    def _format_photostim_state(
        self,
        active: bool,
        position: int | None,
        completed_sequences: int | None,
        sequence: list[int] | None = None,
    ) -> str:
        parts = [
            f"active={int(active)}",
            f"sequencePosition={'NaN' if position is None else position}",
            f"completedSequences={'NaN' if completed_sequences is None else completed_sequences}",
        ]
        if sequence is not None:
            preview = " ".join(str(v) for v in sequence[:12])
            if len(sequence) > 12:
                preview = preview + " ..."
            parts.append(f"sequenceHead=[{preview}]")
        return ", ".join(parts)

    def online_analysis_enabled(self) -> bool:
        with self._online_analysis.lock:
            return self._online_analysis.enabled

    def available_path_names(self) -> list[str]:
        return list(self._runtimes.keys())

    def preferred_photostim_path_name(self) -> str:
        if self.machine_config is not None and self.machine_config.photostim_path:
            return self.machine_config.photostim_path
        names = self.available_path_names()
        return names[0] if names else ""

    def run_slm_psf_diagnostic(
        self,
        path_name: str,
        *,
        pixels_per_line: int,
        lines_per_frame: int,
        num_slices: int,
        frames_per_slice: int,
        z_step_um: float,
        log_average_factor: int,
        display_average_factor: int,
        sequence_duration_s: float,
        spiral_width_um: float,
        spiral_height_um: float,
        power_values: list[float],
        volumes: list[dict[str, object]],
        progress_callback: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        if path_name not in self._runtimes:
            raise ValueError(f"Unknown path '{path_name}'")
        if not volumes:
            raise ValueError("No SLM PSF diagnostic volumes were requested.")

        runtime = self._runtimes[path_name]
        self.eval_matlab_command(
            path_name,
            build_begin_slm_psf_diagnostic_command(
                runtime.path_config,
                pixels_per_line=int(pixels_per_line),
                lines_per_frame=int(lines_per_frame),
                num_slices=int(num_slices),
                frames_per_slice=int(frames_per_slice),
                z_step_um=float(z_step_um),
                log_average_factor=int(log_average_factor),
                display_average_factor=int(display_average_factor),
            ),
            prepend_preamble=False,
            timeout_s=300.0,
        )
        total = len(volumes)
        try:
            for index, volume in enumerate(volumes, start=1):
                if cancel_check is not None and cancel_check():
                    raise RuntimeError("SLM PSF diagnostic aborted.")
                x_um = float(volume["x_um"])
                y_um = float(volume["y_um"])
                z_um = float(volume["z_um"])
                volume_dir = str(volume["volume_dir"])
                if progress_callback is not None:
                    progress_callback(index - 1, total, f"Volume {index}/{total}: x={x_um:g}, y={y_um:g}, z={z_um:g}")
                self.eval_matlab_command(
                    path_name,
                    build_run_slm_psf_volume_command(
                        runtime.path_config,
                        x_um=x_um,
                        y_um=y_um,
                        z_um=z_um,
                        volume_dir=volume_dir,
                        pixels_per_line=int(pixels_per_line),
                        lines_per_frame=int(lines_per_frame),
                        num_slices=int(num_slices),
                        frames_per_slice=int(frames_per_slice),
                        z_step_um=float(z_step_um),
                        sequence_duration_s=float(sequence_duration_s),
                        spiral_width_um=float(spiral_width_um),
                        spiral_height_um=float(spiral_height_um),
                        power_values=[float(value) for value in power_values],
                    ),
                    prepend_preamble=False,
                    timeout_s=300.0,
                )
                acquisition_deadline = time.monotonic() + 7200.0
                while True:
                    if cancel_check is not None and cancel_check():
                        raise RuntimeError("SLM PSF diagnostic aborted.")
                    active_lines = self.eval_matlab_command(
                        path_name,
                        build_check_slm_psf_volume_status_command(runtime.path_config),
                        prepend_preamble=False,
                        timeout_s=30.0,
                    )
                    acq_active = bool(self._extract_marker_int(active_lines, "SLM_PSF_STATUS_ACTIVE"))
                    if not acq_active:
                        break
                    if time.monotonic() >= acquisition_deadline:
                        raise RuntimeError("Timed out waiting for SLM PSF stack acquisition to finish.")
                    time.sleep(0.1)
                if progress_callback is not None:
                    progress_callback(index, total, f"Completed volume {index}/{total}")
        finally:
            try:
                self.eval_matlab_command(
                    path_name,
                    build_restore_slm_psf_diagnostic_command(runtime.path_config),
                    prepend_preamble=False,
                    timeout_s=300.0,
                )
            except Exception as exc:
                self.signals.log_message.emit(f"[{path_name}] SLM PSF restore warning: {exc}")

    def start_flatness_focus(self, path_name: str) -> None:
        """Start focus for the user to centre the surface transition."""
        if path_name not in self._runtimes:
            raise ValueError(f"Unknown path '{path_name}'")
        runtime = self._runtimes[path_name]
        self.eval_matlab_command(
            path_name,
            build_start_flatness_focus_command(runtime.path_config),
            prepend_preamble=False,
            timeout_s=60.0,
        )

    def stop_flatness_focus(self, path_name: str) -> None:
        if path_name not in self._runtimes:
            raise ValueError(f"Unknown path '{path_name}'")
        runtime = self._runtimes[path_name]
        self.eval_matlab_command(
            path_name,
            build_stop_flatness_focus_command(runtime.path_config),
            prepend_preamble=False,
            timeout_s=60.0,
        )

    def check_flatness_motor_ready(self, path_name: str) -> tuple[bool, str]:
        """Check motor initialization without changing ScanImage state."""
        if path_name not in self._runtimes:
            raise ValueError(f"Unknown path '{path_name}'")
        runtime = self._runtimes[path_name]
        lines = self.eval_matlab_command(
            path_name,
            build_check_flatness_motor_command(runtime.path_config),
            prepend_preamble=False,
            timeout_s=60.0,
        )
        payload = self._extract_marker_json(lines, "FLATNESS_MOTOR_STATUS_JSON")
        if not isinstance(payload, dict):
            raise RuntimeError("ScanImage did not return motor initialization status.")
        ready = bool(payload.get("ready", False))
        details = str(payload.get("error_message", "")).strip()
        if not details:
            details = f"initialized motor instances: {payload.get('num_instances', 0)}"
        return ready, details

    def run_flatness_calibration(
        self,
        path_name: str,
        *,
        output_dir: str,
        num_slices: int,
        frames_per_slice: int,
        z_step_um: float,
        log_average_factor: int,
        display_average_factor: int,
        progress_callback: Callable[[int, int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> list[list[float]]:
        """Acquire one centered motor stack and return its live ScanImage FOV in um."""
        if path_name not in self._runtimes:
            raise ValueError(f"Unknown path '{path_name}'")
        runtime = self._runtimes[path_name]
        try:
            begin_lines = self.eval_matlab_command(
                path_name,
                build_begin_flatness_calibration_command(
                    runtime.path_config,
                    num_slices=int(num_slices),
                    frames_per_slice=int(frames_per_slice),
                    z_step_um=float(z_step_um),
                    log_average_factor=int(log_average_factor),
                    display_average_factor=int(display_average_factor),
                ),
                prepend_preamble=False,
                timeout_s=300.0,
            )
            fov_um = self._extract_marker_json(begin_lines, "FLATNESS_FOV_UM_JSON")
            if not isinstance(fov_um, list):
                raise RuntimeError("ScanImage did not return its imaging FOV for flatness calibration.")
            try:
                fov_um = [[float(value) for value in row] for row in fov_um]
            except (TypeError, ValueError) as exc:
                raise RuntimeError("ScanImage returned an invalid imaging FOV for flatness calibration.") from exc
            if progress_callback is not None:
                progress_callback(0, 1, "Starting centered motor Z stack")
            self.eval_matlab_command(
                path_name,
                build_run_flatness_calibration_command(runtime.path_config, output_dir=output_dir),
                prepend_preamble=False,
                timeout_s=300.0,
            )
            deadline = time.monotonic() + 7200.0
            while True:
                if cancel_check is not None and cancel_check():
                    raise RuntimeError("Flatness calibration aborted.")
                lines = self.eval_matlab_command(
                    path_name,
                    build_check_flatness_calibration_status_command(runtime.path_config),
                    prepend_preamble=False,
                    timeout_s=30.0,
                )
                if not bool(self._extract_marker_int(lines, "FLATNESS_STATUS_ACTIVE")):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("Timed out waiting for the flatness calibration stack to finish.")
                time.sleep(0.1)
            if progress_callback is not None:
                progress_callback(1, 1, "Stack acquisition complete; processing tiles")
            return fov_um
        finally:
            try:
                self.eval_matlab_command(
                    path_name,
                    build_restore_flatness_calibration_command(runtime.path_config),
                    prepend_preamble=False,
                    timeout_s=300.0,
                )
            except Exception as exc:
                self.signals.log_message.emit(f"[{path_name}] flatness calibration restore warning: {exc}")

    def set_online_analysis_enabled(self, enabled: bool) -> None:
        with self._online_analysis.lock:
            if self._online_analysis.enabled == enabled:
                return
            self._online_analysis.enabled = enabled
        if not enabled:
            try:
                self._restore_online_analysis(clear_runtime=True)
            except Exception as exc:
                self.signals.log_message.emit(f"[online analysis] restore failed: {exc}")
        else:
            self._configure_online_analysis_if_possible_async()

    def set_online_analysis_settings(
        self,
        *,
        imaging_path: str | None = None,
        channel: int,
        roi_diameter_px: int,
        pre_s: float,
        post_s: float,
    ) -> None:
        reconfigure = False
        with self._online_analysis.lock:
            normalized_path = (imaging_path or "").strip()
            if normalized_path != self._online_analysis.requested_imaging_path:
                self._online_analysis.requested_imaging_path = normalized_path
                reconfigure = True
            if self._online_analysis.channel != int(channel):
                self._online_analysis.channel = int(channel)
                reconfigure = True
            if self._online_analysis.roi_diameter_px != int(roi_diameter_px):
                self._online_analysis.roi_diameter_px = int(roi_diameter_px)
                reconfigure = True
            self._online_analysis.pre_s = max(0.0, float(pre_s))
            self._online_analysis.post_s = max(0.1, float(post_s))
        if reconfigure and self.online_analysis_enabled():
            self._configure_online_analysis_if_possible_async()

    def get_online_analysis_snapshot(
        self,
        selected_condition_index: int | None = None,
        *,
        include_all_conditions: bool = False,
    ) -> dict[str, object]:
        with self._online_analysis.lock:
            state = self._online_analysis
            conditions_payload: list[dict[str, object]] = []
            for index in sorted(state.conditions):
                condition = state.conditions[index]
                conditions_payload.append(
                    {
                        "index": condition.index,
                        "label": condition.label,
                        "sequence_name": condition.sequence_name,
                        "seq_num": condition.seq_num,
                        "stimulus_id": condition.stimulus_id,
                        "supported": condition.supported,
                        "reason": condition.reason,
                        "trial_count": len(state.completed_trials_by_condition.get(index, [])),
                    }
                )

            selected_index = selected_condition_index
            if selected_index is None or selected_index not in state.conditions:
                selected_index = state.current_condition_index
            if selected_index is None:
                supported_indices = [idx for idx, cond in state.conditions.items() if cond.supported]
                selected_index = supported_indices[0] if supported_indices else None

            current_trial_stimulus_id: object | None = None
            if state.current_condition_index is not None:
                current_condition = state.conditions.get(state.current_condition_index)
                if current_condition is not None:
                    current_trial_stimulus_id = current_condition.stimulus_id

            cell_payloads: list[dict[str, object]] = []
            if selected_index is not None and selected_index in state.conditions:
                condition = state.conditions[selected_index]
                completed_trials = state.completed_trials_by_condition.get(selected_index, [])
                active_trial = (
                    state.active_trial
                    if state.active_trial is not None
                    and state.active_trial.condition_index == selected_index
                    and state.active_trial.start_timestamp is not None
                    else None
                )
                for roi_name in condition.cell_roi_names:
                    cell = state.cells_by_roi_name.get(roi_name)
                    if cell is None:
                        continue
                    completed = [
                        self._trial_series_payload(trial, roi_name, state.pre_s, state.post_s)
                        for trial in completed_trials
                    ]
                    completed = [series for series in completed if series is not None]
                    current = (
                        self._trial_series_payload(active_trial, roi_name, state.pre_s, state.post_s)
                        if active_trial is not None
                        else None
                    )
                    cell_payloads.append(
                        {
                            "roi_name": roi_name,
                            "label": cell.label,
                            "x_um": cell.x_um,
                            "y_um": cell.y_um,
                            "z_um": cell.z_um,
                            "origin": cell.origin,
                            "patterns": condition.cell_patterns.get(roi_name, cell.pattern_names),
                            "completed_trials": completed,
                            "current_trial": current,
                        }
                    )

            all_conditions_payload: list[dict[str, object]] = []
            if include_all_conditions:
                all_roi_names = list(state.cells_by_roi_name)
                for condition_index in sorted(state.conditions):
                    condition = state.conditions[condition_index]
                    completed_trials = state.completed_trials_by_condition.get(condition_index, [])
                    active_trial = (
                        state.active_trial
                        if state.active_trial is not None
                        and state.active_trial.condition_index == condition_index
                        and state.active_trial.start_timestamp is not None
                        else None
                    )
                    associated_roi_names = set(condition.cell_roi_names)
                    condition_cells: list[dict[str, object]] = []
                    for roi_name in all_roi_names:
                        cell = state.cells_by_roi_name[roi_name]
                        completed = [
                            self._trial_series_payload(trial, roi_name, state.pre_s, state.post_s)
                            for trial in completed_trials
                        ]
                        current = (
                            self._trial_series_payload(active_trial, roi_name, state.pre_s, state.post_s)
                            if active_trial is not None
                            else None
                        )
                        condition_cells.append(
                            {
                                "roi_name": roi_name,
                                "label": cell.label,
                                "x_um": cell.x_um,
                                "y_um": cell.y_um,
                                "z_um": cell.z_um,
                                "origin": cell.origin,
                                "patterns": condition.cell_patterns.get(roi_name, cell.pattern_names),
                                "associated": roi_name in associated_roi_names,
                                "completed_trials": [series for series in completed if series is not None],
                                "current_trial": current,
                            }
                        )
                    all_conditions_payload.append(
                        {
                            "index": condition.index,
                            "label": condition.label,
                            "supported": condition.supported,
                            "active": condition.index == state.current_condition_index,
                            "trial_count": len(completed_trials),
                            "cells": condition_cells,
                        }
                    )

            return {
                "enabled": state.enabled,
                "configured": state.configured,
                "exp_id": state.exp_id,
                "imaging_path": state.imaging_path,
                "requested_imaging_path": state.requested_imaging_path,
                "available_imaging_paths": self._available_online_analysis_paths(),
                "channel": state.channel,
                "roi_diameter_px": state.roi_diameter_px,
                "pre_s": state.pre_s,
                "post_s": state.post_s,
                "last_error": state.last_error,
                "conditions": conditions_payload,
                "current_condition_index": state.current_condition_index,
                "current_trial_stimulus_id": current_trial_stimulus_id,
                "selected_condition_index": selected_index,
                "cells": cell_payloads,
                "all_conditions": all_conditions_payload,
            }

    def _trial_series_payload(
        self,
        trial: OnlineAnalysisTrial | None,
        roi_name: str,
        pre_s: float,
        post_s: float,
    ) -> dict[str, object] | None:
        if trial is None or trial.start_timestamp is None:
            return None
        samples = trial.samples_by_roi.get(roi_name, [])
        if not samples:
            return None
        times: list[float] = []
        values: list[float] = []
        for sample in samples:
            rel_t = sample.timestamp - trial.start_timestamp
            if rel_t < -pre_s or rel_t > post_s:
                continue
            times.append(rel_t)
            values.append(sample.value)
        if not times:
            return None
        return {
            "times": times,
            "values": values,
            "ordinal": trial.ordinal,
        }

    def _configure_online_analysis_if_possible_async(self) -> None:
        threading.Thread(target=self._configure_online_analysis_if_possible, daemon=True).start()

    def _configure_online_analysis_if_possible(self) -> bool:
        if not self.online_analysis_enabled():
            return True
        tracking_runtime_name = self._online_analysis_tracking_runtime_name()
        if not tracking_runtime_name:
            return False
        runtime = self._runtimes.get(tracking_runtime_name)
        if runtime is None or not runtime.experiment_tracking.params:
            return False
        if runtime.prepared_photostim.schema_path is None:
            self.signals.log_message.emit(
                "[online analysis] waiting for prep_patterns before configuring ROIs"
            )
            return False
        try:
            self._configure_online_analysis_for_tracking(runtime.experiment_tracking)
            return True
        except Exception as exc:
            with self._online_analysis.lock:
                self._online_analysis.last_error = str(exc)
            self.signals.log_message.emit(f"[online analysis] configure failed: {exc}")
            return False

    def _online_analysis_tracking_runtime_name(self) -> str:
        if self.machine_config is not None:
            photostim_path = self.machine_config.photostim_path
            if photostim_path and photostim_path in self._runtimes:
                return photostim_path
        for path_name, runtime in self._runtimes.items():
            if runtime.experiment_tracking.params:
                return path_name
        return ""

    def _default_online_analysis_imaging_path(self) -> str:
        with self._online_analysis.lock:
            requested = self._online_analysis.requested_imaging_path.strip()
        if requested:
            return requested
        if self.machine_config is not None:
            if len(self.machine_config.launch_order) == 1:
                return self.machine_config.launch_order[0]
            photostim_path = self.machine_config.photostim_path
            for path_name in self.machine_config.launch_order:
                if path_name != photostim_path:
                    return path_name
            if photostim_path:
                return photostim_path
        return "P1"

    def _available_online_analysis_paths(self) -> list[str]:
        if self.machine_config is not None:
            return list(self.machine_config.launch_order)
        return list(self._runtimes.keys())

    def _condition_opto_seq_num(
        self,
        condition_payload: dict[str, object],
        sequence_count: int,
    ) -> tuple[int | None, str]:
        features = condition_payload.get("features")
        if not isinstance(features, list):
            return None, "Condition does not contain a valid feature list."
        opto_features = [
            feature
            for feature in features
            if isinstance(feature, dict)
            and str(feature.get("name", "")).strip() == "opto_2p"
            and not (
                isinstance(feature.get("params"), dict)
                and int(feature["params"].get("enable", 1)) == 0
            )
        ]
        if not opto_features:
            return None, "Condition does not contain an enabled opto_2p feature."
        if len(opto_features) > 1:
            return None, "Condition must contain no more than one enabled opto_2p feature."
        params = opto_features[0].get("params")
        if not isinstance(params, dict) or "seq_num" not in params:
            return None, "opto_2p feature is missing seq_num."
        seq_num = int(params["seq_num"])
        if seq_num < 0 or seq_num >= sequence_count:
            return None, f"seq_num {seq_num} is out of range for the current schema."
        return seq_num, ""

    def _condition_is_non_opto(self, reason: str) -> bool:
        return reason in {
            "Condition does not contain a valid feature list.",
            "Condition does not contain an enabled opto_2p feature.",
        }

    def _infer_schema_name_from_conditions(self, conditions: list[dict[str, object]]) -> str:
        first_schema_name = ""
        for condition_index, condition in enumerate(conditions):
            features = condition.get("features")
            if not isinstance(features, list):
                continue
            for feature_index, feature in enumerate(features):
                if not isinstance(feature, dict):
                    continue
                if str(feature.get("name", "")).strip() != "opto_2p":
                    continue
                params = feature.get("params")
                if not isinstance(params, dict):
                    continue
                schema_name = str(params.get("schema_name", "")).strip()
                if not schema_name:
                    continue
                if not first_schema_name:
                    first_schema_name = schema_name
                elif schema_name != first_schema_name:
                    raise ValueError(
                        "All opto_2p stimulus conditions must use the same schema_name; "
                        f"first schema_name='{first_schema_name}', but "
                        f"stimulus_conditions[{condition_index}].features[{feature_index}] "
                        f"has schema_name='{schema_name}'"
                    )
        return first_schema_name

    def _normalize_stimulus_conditions_payload(self, conditions_raw: object) -> list[dict[str, object]]:
        if isinstance(conditions_raw, dict):
            raw_items = [conditions_raw]
        elif isinstance(conditions_raw, list):
            raw_items = conditions_raw
        else:
            raise ValueError(
                "update_experiment_params requires stimulus_conditions to be an object or list; "
                f"received {type(conditions_raw).__name__}"
            )

        stimulus_conditions: list[dict[str, object]] = []
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                raise ValueError(f"stimulus_conditions[{idx}] must be an object")
            condition = dict(item)
            features = condition.get("features")
            if isinstance(features, dict):
                condition["features"] = [features]
            elif features is None:
                condition["features"] = []
            elif not isinstance(features, list):
                raise ValueError(
                    f"stimulus_conditions[{idx}].features must be an object or list; "
                    f"received {type(features).__name__}"
                )
            stimulus_conditions.append(condition)
        return stimulus_conditions

    def _normalize_trial_condition_indices_payload(
        self,
        trial_condition_indices_raw: object,
        stimulus_condition_count: int,
    ) -> list[int]:
        if trial_condition_indices_raw is None:
            return list(range(stimulus_condition_count))
        if isinstance(trial_condition_indices_raw, list):
            raw_items = trial_condition_indices_raw
        else:
            raw_items = [trial_condition_indices_raw]

        trial_condition_indices: list[int] = []
        for idx, item in enumerate(raw_items):
            trial_index = int(item)
            if trial_index < 0 or trial_index >= stimulus_condition_count:
                raise ValueError(
                    f"trial_condition_indices[{idx}]={trial_index} is out of range for "
                    f"{stimulus_condition_count} stimulus condition(s)"
                )
            trial_condition_indices.append(trial_index)
        return trial_condition_indices

    def _condition_index_for_trial_index(self, tracking: ExperimentTrackingState, trial_index: int) -> int:
        if tracking.trial_condition_indices:
            if trial_index < 0 or trial_index >= len(tracking.trial_condition_indices):
                raise IndexError(
                    f"trial_index {trial_index} is out of range for {len(tracking.trial_condition_indices)} planned trial(s)"
                )
            return int(tracking.trial_condition_indices[trial_index])
        if trial_index < 0 or trial_index >= len(tracking.stimulus_conditions):
            raise IndexError(
                f"trial_index {trial_index} is out of range for {len(tracking.stimulus_conditions)} stimulus condition(s)"
            )
        return trial_index

    def _configure_online_analysis_for_tracking(self, tracking: ExperimentTrackingState) -> None:
        project = self._online_analysis_project(tracking)
        sequence_names = list(project.sequences.keys())

        conditions: dict[int, OnlineAnalysisConditionState] = {}
        cells_by_key: dict[str, OnlineAnalysisCellState] = {}
        cell_key_to_roi_name: dict[str, str] = {}
        imaging_path = self._default_online_analysis_imaging_path()

        roi_counter = 1
        for index, condition_payload in enumerate(tracking.stimulus_conditions):
            condition = OnlineAnalysisConditionState(
                index=index,
                label=self._online_analysis_condition_label(index, condition_payload),
                stimulus_id=condition_payload.get("stimulus_id"),
            )
            conditions[index] = condition

            seq_num, reason = self._condition_opto_seq_num(condition_payload, len(sequence_names))
            if seq_num is None:
                condition.reason = reason
                condition.label = f"{condition.label} (0 unique cells)"
                continue
            sequence_name = sequence_names[seq_num]
            sequence = project.sequences[sequence_name]
            condition.sequence_name = sequence_name
            condition.seq_num = seq_num

            for step in sequence.steps:
                pattern = project.patterns.get(step.pattern)
                if pattern is None:
                    continue
                for cell in pattern.cells:
                    key = (
                        f"proc:{int(cell.origin_processed_cell_id)}"
                        if cell.origin_processed_cell_id is not None
                        else f"xyz:{cell.x:.6f}:{cell.y:.6f}:{cell.z:.6f}"
                    )
                    roi_name = cell_key_to_roi_name.get(key)
                    if roi_name is None:
                        roi_name = f"OA_{roi_counter:03d}"
                        roi_counter += 1
                        cells_by_key[key] = OnlineAnalysisCellState(
                            roi_name=roi_name,
                            label=cell.label or roi_name,
                            x_um=float(cell.x),
                            y_um=float(cell.y),
                            z_um=float(cell.origin_z_um if cell.origin_z_um is not None else cell.z),
                            stim_z_um=float(cell.z),
                            origin=cell.origin or f"x={cell.x:g} y={cell.y:g} z={cell.z:g}",
                            imaging_path=imaging_path,
                            origin_exp_id=cell.origin_exp_id,
                            origin_user_id=cell.origin_user_id,
                            origin_processed_cell_id=cell.origin_processed_cell_id,
                            origin_suite2p_roi_id=cell.origin_suite2p_roi_id,
                            origin_plane_index=cell.origin_plane_index,
                            origin_channel=cell.origin_channel,
                            origin_roi_folder_name=cell.origin_roi_folder_name,
                            origin_z_um=cell.origin_z_um,
                            pattern_names=[],
                        )
                        cell_key_to_roi_name[key] = roi_name
                    condition.cell_roi_names.append(roi_name)
                    patterns = condition.cell_patterns.setdefault(roi_name, [])
                    if pattern.name not in patterns:
                        patterns.append(pattern.name)

            if condition.cell_roi_names:
                deduped = list(dict.fromkeys(condition.cell_roi_names))
                condition.cell_roi_names = deduped
                condition.supported = True
            else:
                condition.reason = "No cells were found in the condition sequence."
            condition.label = f"{condition.label} ({len(condition.cell_roi_names)} unique cells)"

        if not cells_by_key:
            with self._online_analysis.lock:
                self._online_analysis.conditions = conditions
                self._online_analysis.cells_by_roi_name = {}
                self._online_analysis.imaging_path = ""
                self._online_analysis.exp_id = tracking.exp_id
                self._online_analysis.configured = False
                self._online_analysis.configuration_signature = ""
                self._online_analysis.pending_configuration_signature = ""
                self._online_analysis.last_error = "No plottable cells were found for the current experiment conditions."
                self._clear_online_analysis_runtime_buffers_locked(
                    "no_plottable_cells",
                    emit_log=False,
                )
            self._stop_online_analysis_poller()
            return

        imaging_runtime = self._runtimes.get(imaging_path)
        if imaging_runtime is None or imaging_runtime.session is None:
            with self._online_analysis.lock:
                self._online_analysis.conditions = conditions
                self._online_analysis.cells_by_roi_name = {
                    cell.roi_name: cell for cell in cells_by_key.values()
                }
                self._online_analysis.imaging_path = imaging_path
                self._online_analysis.exp_id = tracking.exp_id
                self._online_analysis.configured = False
                self._online_analysis.configuration_signature = ""
                self._online_analysis.pending_configuration_signature = ""
                self._online_analysis.last_error = f"Imaging path '{imaging_path}' is not launched."
                self._clear_online_analysis_runtime_buffers_locked(
                    f"imaging_path_unavailable:{imaging_path}",
                    emit_log=False,
                )
            self._stop_online_analysis_poller()
            return

        with self._online_analysis.lock:
            channel = self._online_analysis.channel
            roi_diameter_px = self._online_analysis.roi_diameter_px
            history_length = self._online_analysis.history_length

        roi_specs = [
            {
                "roi_name": cell.roi_name,
                "label": cell.label,
                "x_um": cell.x_um,
                "y_um": cell.y_um,
                "z_um": cell.z_um,
            }
            for cell in cells_by_key.values()
        ]

        configuration_signature = json.dumps(
            {
                "exp_id": tracking.exp_id,
                "imaging_path": imaging_path,
                "channel": channel,
                "roi_diameter_px": roi_diameter_px,
                "history_length": history_length,
                "rois": roi_specs,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        with self._online_analysis.lock:
            if (
                self._online_analysis.configured
                and self._online_analysis.configuration_signature == configuration_signature
            ):
                # The same experiment-wide ROI group is already active. It must
                # remain untouched while imaging is running between trials.
                return
            self._online_analysis.pending_configuration_signature = configuration_signature

        lines = self.eval_matlab_command(
            imaging_path,
            build_configure_online_analysis_command(
                imaging_runtime.path_config,
                roi_specs,
                channel=channel,
                roi_diameter_px=roi_diameter_px,
                history_length=history_length,
            ),
            prepend_preamble=False,
        )
        payload = self._extract_json_marker(lines, "ONLINE_ANALYSIS_CONFIG_JSON")
        added = {
            str(name)
            for name in payload.get("added", [])
            if isinstance(name, str)
        }
        if not added:
            raise RuntimeError("ScanImage did not accept any online analysis ROIs.")

        conditions_filtered: dict[int, OnlineAnalysisConditionState] = {}
        cells_by_roi_name: dict[str, OnlineAnalysisCellState] = {}
        for condition_index, condition in conditions.items():
            filtered_roi_names = [roi_name for roi_name in condition.cell_roi_names if roi_name in added]
            filtered_patterns = {
                roi_name: patterns
                for roi_name, patterns in condition.cell_patterns.items()
                if roi_name in added
            }
            condition.cell_roi_names = filtered_roi_names
            condition.cell_patterns = filtered_patterns
            if condition.supported and not filtered_roi_names:
                condition.supported = False
                condition.reason = "No Online Analysis ROIs could be created for this condition."
            conditions_filtered[condition_index] = condition

        for cell in cells_by_key.values():
            if cell.roi_name in added:
                cells_by_roi_name[cell.roi_name] = cell

        with self._online_analysis.lock:
            self._online_analysis.conditions = conditions_filtered
            self._online_analysis.cells_by_roi_name = cells_by_roi_name
            self._online_analysis.imaging_path = imaging_path
            self._online_analysis.exp_id = tracking.exp_id
            self._online_analysis.configured = True
            self._online_analysis.configuration_signature = configuration_signature
            self._online_analysis.pending_configuration_signature = ""
            self._online_analysis.last_error = ""
            self._online_analysis.current_condition_index = tracking.current_trial_index
            self._clear_online_analysis_runtime_buffers_locked(
                f"configure:{tracking.exp_id}:{imaging_path}",
                emit_log=False,
            )
        try:
            self._initialize_online_analysis_export(tracking)
        except Exception as exc:
            self.signals.log_message.emit(f"[online analysis] export setup warning: {exc}")
        self._start_online_analysis_poller()

    def _online_analysis_project(self, tracking: ExperimentTrackingState) -> ExperimentProject:
        tracking_runtime_name = self._online_analysis_tracking_runtime_name()
        runtime = self._runtimes.get(tracking_runtime_name) if tracking_runtime_name else None
        if runtime is not None:
            schema_path = runtime.prepared_photostim.schema_path
            if schema_path is not None and schema_path.is_file():
                return load_schema(schema_path)
        raise RuntimeError(
            "Online analysis requires a prepared running schema on the active photostim path. "
            "Run prep_patterns for the current experiment before enabling Online Analysis."
        )

    def _initialize_online_analysis_export(self, tracking: ExperimentTrackingState) -> None:
        tracking_runtime_name = self._online_analysis_tracking_runtime_name()
        runtime = self._runtimes.get(tracking_runtime_name) if tracking_runtime_name else None
        if runtime is None or not tracking.exp_id:
            return
        experiment_root = self._resolve_experiment_root(
            runtime,
            tracking.exp_id,
            tracking.params.get("params_path"),
        )
        export_root = experiment_root / "online_analysis"
        export_root.mkdir(parents=True, exist_ok=True)
        with self._online_analysis.lock:
            state = self._online_analysis
            if (
                state.export_exp_id == tracking.exp_id
                and state.export_staging_path is not None
                and not state.export_finalized
            ):
                return
            state.reset_export()
            state.export_root = export_root
            state.export_staging_path = export_root / f".online_analysis_responses_{os.getpid()}.jsonl"
            state.export_output_path = export_root / "online_analysis_responses.json"
            state.export_exp_id = tracking.exp_id
            state.export_staging_path.write_text("", encoding="utf-8")
        self.signals.log_message.emit(
            f"[online analysis] trial export initialized: {export_root}"
        )

    def _restore_online_analysis(self, clear_runtime: bool) -> None:
        self._stop_online_analysis_poller()
        imaging_path = ""
        with self._online_analysis.lock:
            imaging_path = self._online_analysis.imaging_path
        if imaging_path:
            runtime = self._runtimes.get(imaging_path)
            if runtime is not None and runtime.session is not None:
                try:
                    self.eval_matlab_command(
                        imaging_path,
                        build_restore_online_analysis_command(runtime.path_config),
                        prepend_preamble=False,
                    )
                except Exception as exc:
                    self.signals.log_message.emit(f"[online analysis] restore warning: {exc}")
        with self._online_analysis.lock:
            self._online_analysis.configured = False
            self._online_analysis.configuration_signature = ""
            self._online_analysis.pending_configuration_signature = ""
            self._clear_online_analysis_runtime_buffers_locked(
                "restore",
                emit_log=False,
            )
            if clear_runtime:
                self._online_analysis.conditions = {}
                self._online_analysis.cells_by_roi_name = {}
                self._online_analysis.imaging_path = ""
                self._online_analysis.exp_id = ""
                self._online_analysis.current_condition_index = None
                self._online_analysis.last_error = ""

    def _stop_online_analysis_poller(self) -> None:
        with self._online_analysis.lock:
            stop_event = self._online_analysis.poll_stop
            thread = self._online_analysis.poll_thread
            self._online_analysis.poll_stop = None
            self._online_analysis.poll_thread = None
        if stop_event is not None:
            stop_event.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def _start_online_analysis_poller(self) -> None:
        with self._online_analysis.lock:
            if not self._online_analysis.enabled or not self._online_analysis.configured:
                return
            if self._online_analysis.poll_thread is not None and self._online_analysis.poll_thread.is_alive():
                return
            stop_event = threading.Event()
            imaging_path = self._online_analysis.imaging_path
            self._online_analysis.poll_stop = stop_event
            thread = threading.Thread(
                target=self._online_analysis_poll_loop,
                args=(imaging_path, stop_event),
                daemon=True,
            )
            self._online_analysis.poll_thread = thread
        thread.start()

    def _online_analysis_poll_loop(self, imaging_path: str, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            try:
                self._poll_online_analysis_once(imaging_path)
            except Exception as exc:
                if stop_event.is_set():
                    return
                message = str(exc)
                if self._is_matlab_session_loss(exc):
                    # The MATLAB Engine object can remain non-None after ScanImage
                    # has exited. Invalidate it and stop polling rather than retrying.
                    self._handle_possible_matlab_session_loss(
                        imaging_path,
                        "polling online-analysis data",
                        exc,
                    )
                    stop_event.set()
                    return
                with self._online_analysis.lock:
                    previous_error = self._online_analysis.last_error
                    self._online_analysis.last_error = message
                if message != previous_error:
                    self.signals.log_message.emit(f"[online analysis] poll warning: {message}")
            with self._online_analysis.lock:
                poll_interval_s = max(0.01, float(self._online_analysis.poll_interval_s))
            stop_event.wait(poll_interval_s)

    def _poll_online_analysis_once(self, imaging_path: str) -> None:
        runtime = self._runtimes.get(imaging_path)
        if runtime is None or runtime.session is None:
            return
        poll_received_monotonic = time.monotonic()
        poll_received_wall_time = time.time()
        with self._online_analysis.lock:
            last_cursors = list(self._online_analysis.last_cursors)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_online_analysis_delta_command(runtime.path_config, last_cursors),
                timeout_s=runtime.path_config.command_timeout_s,
            )
        payload = self._extract_json_marker(lines, "ONLINE_ANALYSIS_DELTA_JSON")
        roi_names = [str(name) for name in payload.get("roi_names", [])]
        cursors_raw = payload.get("cursors", [])
        values_raw = payload.get("values", [])
        timestamps_raw = payload.get("timestamps", [])
        frame_numbers_raw = payload.get("frame_numbers", [])

        def _normalize_flat_series(raw: object, expected_count: int) -> list[object]:
            if raw in (None, ""):
                return []
            if isinstance(raw, list):
                return raw
            if expected_count == 1:
                return [raw]
            return []

        cursors_raw_list = _normalize_flat_series(cursors_raw, len(roi_names))
        cursors = [int(float(value)) for value in cursors_raw_list]

        def _normalize_roi_series(raw: object, expected_count: int) -> list[list[object]]:
            if raw in (None, ""):
                return [[] for _ in range(expected_count)]
            if not isinstance(raw, list):
                if expected_count == 1:
                    return [[raw]]
                return [[] for _ in range(expected_count)]
            if not raw:
                return [[] for _ in range(expected_count)]
            if all(not isinstance(item, list) for item in raw):
                if expected_count <= 1:
                    return [raw]
                if len(raw) == expected_count:
                    return [[item] for item in raw]
                return [raw]
            normalized: list[list[object]] = []
            for item in raw:
                if isinstance(item, list):
                    normalized.append(item)
                elif item in (None, ""):
                    normalized.append([])
                else:
                    normalized.append([item])
            while len(normalized) < expected_count:
                normalized.append([])
            return normalized

        values = _normalize_roi_series(values_raw, len(roi_names))
        timestamps = _normalize_roi_series(timestamps_raw, len(roi_names))
        frame_numbers = _normalize_roi_series(frame_numbers_raw, len(roi_names))

        with self._online_analysis.lock:
            state = self._online_analysis
            if state.roi_names_in_order and state.roi_names_in_order != roi_names:
                previous_order = list(state.roi_names_in_order)
                self._clear_online_analysis_runtime_buffers_locked(
                    f"roi_order_changed previous={previous_order} new={roi_names}",
                    emit_log=False,
                )
            if not state.roi_names_in_order:
                state.roi_names_in_order = list(roi_names)

            all_new_samples: list[tuple[str, OnlineAnalysisSample]] = []
            total_raw_samples = 0
            skipped_nonpositive = 0
            skipped_old_frame = 0
            accepted_by_roi: dict[str, int] = {}
            for index, roi_name in enumerate(roi_names):
                roi_values = values[index] if isinstance(values, list) and index < len(values) and isinstance(values[index], list) else []
                roi_timestamps = (
                    timestamps[index]
                    if isinstance(timestamps, list) and index < len(timestamps) and isinstance(timestamps[index], list)
                    else []
                )
                roi_frames = (
                    frame_numbers[index]
                    if isinstance(frame_numbers, list) and index < len(frame_numbers) and isinstance(frame_numbers[index], list)
                    else []
                )
                sample_count = min(len(roi_values), len(roi_timestamps), len(roi_frames))
                total_raw_samples += sample_count
                for sample_index in range(sample_count):
                    timestamp = float(roi_timestamps[sample_index])
                    frame_number = int(float(roi_frames[sample_index]))
                    value = float(roi_values[sample_index])
                    if timestamp <= 0 or frame_number <= 0:
                        skipped_nonpositive += 1
                        continue
                    if frame_number <= state.last_frame_by_roi.get(roi_name, -1):
                        skipped_old_frame += 1
                        continue
                    sample = OnlineAnalysisSample(
                        timestamp=timestamp,
                        frame_number=frame_number,
                        value=value,
                        host_monotonic=poll_received_monotonic,
                        host_wall_time=poll_received_wall_time,
                    )
                    state.last_frame_by_roi[roi_name] = frame_number
                    recent = state.recent_samples_by_roi.setdefault(roi_name, deque())
                    recent.append(sample)
                    all_new_samples.append((roi_name, sample))
                    accepted_by_roi[roi_name] = accepted_by_roi.get(roi_name, 0) + 1
            state.last_cursors = cursors
            self._trim_recent_samples_locked()
            if all_new_samples:
                all_new_samples.sort(key=lambda item: (item[1].timestamp, item[1].frame_number))
                if state.active_trial is not None and state.active_trial.start_timestamp is None:
                    estimated_start_timestamp = self._estimate_trial_start_timestamp_locked(state.active_trial)
                    if estimated_start_timestamp is None:
                        estimated_start_timestamp = all_new_samples[0][1].timestamp
                    state.active_trial.start_timestamp = estimated_start_timestamp
                    self._seed_active_trial_from_recent_locked(state.active_trial)
                if state.active_trial is not None and state.active_trial.start_timestamp is not None:
                    self._append_samples_to_active_trial_locked(all_new_samples)
                    end_timestamp = state.active_trial.start_timestamp + state.post_s
                    if all_new_samples[-1][1].timestamp >= end_timestamp:
                        self._finalize_active_trial_locked()

    def _trim_recent_samples_locked(self) -> None:
        state = self._online_analysis
        latest_timestamp = max(
            (samples[-1].timestamp for samples in state.recent_samples_by_roi.values() if samples),
            default=None,
        )
        if latest_timestamp is None:
            return
        keep_after = latest_timestamp - max(state.pre_s + state.post_s + 2.0, 10.0)
        for samples in state.recent_samples_by_roi.values():
            while samples and samples[0].timestamp < keep_after:
                samples.popleft()

    def _seed_active_trial_from_recent_locked(self, trial: OnlineAnalysisTrial) -> None:
        if trial.start_timestamp is None:
            return
        state = self._online_analysis
        start_min = trial.start_timestamp - state.pre_s
        end_timestamp = trial.start_timestamp + state.post_s
        for roi_name in state.cells_by_roi_name:
            trigger_frame = trial.trigger_frame_by_roi.get(roi_name)
            seeded = [
                sample
                for sample in state.recent_samples_by_roi.get(roi_name, deque())
                if start_min <= sample.timestamp <= end_timestamp
                and not (
                    sample.timestamp > trial.start_timestamp
                    and trigger_frame is not None
                    and sample.frame_number <= trigger_frame
                )
            ]
            trial.samples_by_roi[roi_name] = list(seeded)

    def _append_samples_to_active_trial_locked(
        self,
        new_samples: list[tuple[str, OnlineAnalysisSample]],
    ) -> None:
        trial = self._online_analysis.active_trial
        if trial is None or trial.start_timestamp is None:
            return
        state = self._online_analysis
        start_min = trial.start_timestamp - state.pre_s
        end_timestamp = trial.start_timestamp + state.post_s
        valid_roi_names = set(state.cells_by_roi_name)
        for roi_name, sample in new_samples:
            if roi_name not in valid_roi_names:
                continue
            if sample.timestamp < start_min:
                continue
            if sample.timestamp > end_timestamp:
                continue
            trigger_frame = trial.trigger_frame_by_roi.get(roi_name)
            if (
                sample.timestamp > trial.start_timestamp
                and trigger_frame is not None
                and sample.frame_number <= trigger_frame
            ):
                continue
            bucket = trial.samples_by_roi.setdefault(roi_name, [])
            if bucket and bucket[-1].frame_number == sample.frame_number:
                continue
            bucket.append(sample)

    def _estimate_trial_start_timestamp_locked(self, trial: OnlineAnalysisTrial) -> float | None:
        if trial.trigger_timestamp_by_roi:
            return min(trial.trigger_timestamp_by_roi.values())
        if trial.trigger_host_monotonic is None and trial.trigger_host_wall_time is None:
            return None
        latest_sample: OnlineAnalysisSample | None = None
        for samples in self._online_analysis.recent_samples_by_roi.values():
            if not samples:
                continue
            candidate = samples[-1]
            if latest_sample is None or candidate.host_wall_time > latest_sample.host_wall_time:
                latest_sample = candidate
        if latest_sample is None:
            return None
        if trial.trigger_host_wall_time is not None:
            host_delta = trial.trigger_host_wall_time - latest_sample.host_wall_time
        elif trial.trigger_host_monotonic is not None:
            host_delta = trial.trigger_host_monotonic - latest_sample.host_monotonic
        else:
            return None
        return latest_sample.timestamp + host_delta

    @staticmethod
    def _json_number(value: float | int | None) -> float | int | None:
        if value is None:
            return None
        numeric = float(value)
        if not math.isfinite(numeric):
            return None
        return int(numeric) if isinstance(value, int) else numeric

    def _online_analysis_trial_export_payload_locked(
        self,
        trial: OnlineAnalysisTrial,
        *,
        complete: bool,
        end_reason: str,
    ) -> dict[str, object]:
        state = self._online_analysis
        condition = state.conditions.get(trial.condition_index)
        cells: dict[str, object] = {}
        for roi_name in state.cells_by_roi_name:
            samples = trial.samples_by_roi.get(roi_name, [])
            cells[roi_name] = {
                "time_s": [
                    self._json_number(sample.timestamp - trial.start_timestamp)
                    if trial.start_timestamp is not None
                    else None
                    for sample in samples
                ],
                "value": [self._json_number(sample.value) for sample in samples],
                "scanimage_timestamp_s": [self._json_number(sample.timestamp) for sample in samples],
                "frame_number": [self._json_number(sample.frame_number) for sample in samples],
            }
        return {
            "condition_index": trial.condition_index,
            "condition_label": condition.label if condition is not None else "",
            "stimulus_id": condition.stimulus_id if condition is not None else None,
            "sequence_name": condition.sequence_name if condition is not None else "",
            "sequence_number": condition.seq_num if condition is not None else None,
            "ordinal": trial.ordinal,
            "complete": complete,
            "end_reason": end_reason,
            "time_zero": {
                "integration_timestamp_s": self._json_number(trial.start_timestamp),
                "host_waveform_trigger_time_s": self._json_number(trial.trigger_host_wall_time),
                "host_waveform_trigger_monotonic_s": self._json_number(trial.trigger_host_monotonic),
                "integration_timestamp_by_roi_s": {
                    roi_name: self._json_number(timestamp)
                    for roi_name, timestamp in trial.trigger_timestamp_by_roi.items()
                },
                "integration_frame_by_roi": {
                    roi_name: self._json_number(frame_number)
                    for roi_name, frame_number in trial.trigger_frame_by_roi.items()
                },
            },
            "cells": cells,
        }

    def _append_online_analysis_trial_export_locked(
        self,
        trial: OnlineAnalysisTrial,
        *,
        complete: bool,
        end_reason: str,
    ) -> None:
        staging_path = self._online_analysis.export_staging_path
        if staging_path is None:
            return
        payload = self._online_analysis_trial_export_payload_locked(
            trial,
            complete=complete,
            end_reason=end_reason,
        )
        try:
            with staging_path.open("a", encoding="utf-8") as handle:
                json.dump(payload, handle, allow_nan=False, separators=(",", ":"), default=str)
                handle.write("\n")
                handle.flush()
        except OSError as exc:
            self._online_analysis.last_error = f"Online analysis export write failed: {exc}"
            self.signals.log_message.emit(f"[online analysis] export write warning: {exc}")

    def _finalize_active_trial_locked(
        self,
        *,
        complete: bool = True,
        end_reason: str = "post_window_complete",
    ) -> None:
        state = self._online_analysis
        trial = state.active_trial
        if trial is None:
            return
        if trial.start_timestamp is not None:
            self._seed_active_trial_from_recent_locked(trial)
        self._append_online_analysis_trial_export_locked(
            trial,
            complete=complete,
            end_reason=end_reason,
        )
        state.completed_trials_by_condition.setdefault(trial.condition_index, []).append(trial)
        state.completed_trials_by_condition[trial.condition_index] = state.completed_trials_by_condition[
            trial.condition_index
        ][-50:]
        state.active_trial = None

    def _online_analysis_export_metadata_locked(self) -> dict[str, object]:
        state = self._online_analysis
        cells = []
        for roi_name, cell in state.cells_by_roi_name.items():
            cells.append(
                {
                    "online_roi_name": roi_name,
                    "label": cell.label,
                    "stimulation_coordinates_um": {
                        "x": self._json_number(cell.x_um),
                        "y": self._json_number(cell.y_um),
                        "z": self._json_number(cell.stim_z_um),
                    },
                    "integration_coordinates_um": {
                        "x": self._json_number(cell.x_um),
                        "y": self._json_number(cell.y_um),
                        "z": self._json_number(cell.z_um),
                    },
                    "origin": {
                        "exp_id": cell.origin_exp_id,
                        "user_id": cell.origin_user_id,
                        "plane": cell.origin_plane_index,
                        "source_channel": cell.origin_channel,
                        "suite2p_roi_id": cell.origin_suite2p_roi_id,
                        "pipeline_cell_id": cell.origin_processed_cell_id,
                        "imaging_path": cell.imaging_path,
                        "roi_folder_name": cell.origin_roi_folder_name,
                        "plane_z_um": self._json_number(cell.origin_z_um),
                        "description": cell.origin,
                    },
                    "online_analysis_channel": state.channel,
                    "pattern_names": list(cell.pattern_names),
                }
            )
        conditions = []
        for condition_index in sorted(state.conditions):
            condition = state.conditions[condition_index]
            conditions.append(
                {
                    "condition_index": condition.index,
                    "label": condition.label,
                    "stimulus_id": condition.stimulus_id,
                    "sequence_name": condition.sequence_name,
                    "sequence_number": condition.seq_num,
                    "supported": condition.supported,
                    "reason": condition.reason,
                    "targeted_online_roi_names": list(condition.cell_roi_names),
                    "cell_patterns": dict(condition.cell_patterns),
                }
            )
        return {
            "format_version": 1,
            "exp_id": state.exp_id,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "online_analysis": {
                "imaging_path": state.imaging_path,
                "channel": state.channel,
                "roi_diameter_px": state.roi_diameter_px,
                "pre_s": state.pre_s,
                "post_s": state.post_s,
            },
            "cells": cells,
            "conditions": conditions,
        }

    def _finalize_online_analysis_export(self, reason: str) -> None:
        with self._online_analysis.lock:
            state = self._online_analysis
            if state.export_finalized:
                return
            if state.active_trial is not None:
                self._finalize_active_trial_locked(
                    complete=False,
                    end_reason=reason,
                )
            staging_path = state.export_staging_path
            output_path = state.export_output_path
            metadata = self._online_analysis_export_metadata_locked()

        if staging_path is None or output_path is None:
            return
        try:
            trials: list[dict[str, object]] = []
            with staging_path.open("r", encoding="utf-8") as handle:
                for line_number, line in enumerate(handle, start=1):
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    if not isinstance(record, dict):
                        raise ValueError(f"Trial record {line_number} is not a JSON object.")
                    trials.append(record)
            payload = {
                **metadata,
                "export_reason": reason,
                "trial_count": len(trials),
                "trials": trials,
            }
            temporary_fd, temporary_name = tempfile.mkstemp(
                prefix=".online_analysis_responses_",
                suffix=".tmp",
                dir=output_path.parent,
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(temporary_fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, allow_nan=False, indent=2, default=str)
                    handle.write("\n")
                os.replace(temporary_path, output_path)
            finally:
                if temporary_path.exists():
                    temporary_path.unlink()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            with self._online_analysis.lock:
                self._online_analysis.last_error = f"Online analysis export finalization failed: {exc}"
            self.signals.log_message.emit(f"[online analysis] export finalization warning: {exc}")
            return

        with self._online_analysis.lock:
            if self._online_analysis.export_staging_path == staging_path:
                self._online_analysis.export_finalized = True
        try:
            staging_path.unlink(missing_ok=True)
        except OSError as exc:
            self.signals.log_message.emit(f"[online analysis] export cleanup warning: {exc}")
        self.signals.log_message.emit(
            f"[online analysis] exported {len(trials)} trial(s) to {output_path} ({reason})"
        )

    def _clear_online_analysis_runtime_buffers_locked(self, reason: str, emit_log: bool = True) -> None:
        state = self._online_analysis
        recent_counts = {roi_name: len(samples) for roi_name, samples in state.recent_samples_by_roi.items()}
        completed_counts = {
            condition_index: len(trials)
            for condition_index, trials in state.completed_trials_by_condition.items()
        }
        if state.active_trial is None:
            active_trial_summary = "none"
        else:
            active_trial_summary = (
                f"condition={state.active_trial.condition_index} "
                f"ordinal={state.active_trial.ordinal} "
                f"start={state.active_trial.start_timestamp}"
            )
        summary = (
            f"last_cursors={list(state.last_cursors)} "
            f"last_frame_keys={sorted(state.last_frame_by_roi.keys())} "
            f"recent_counts={recent_counts} "
            f"completed_counts={completed_counts} "
            f"active_trial={active_trial_summary}"
        )
        state.clear_runtime_buffers()

    def _mark_online_analysis_trial_start(
        self,
        trigger_host_wall_time: float | None = None,
        trigger_snapshot: dict[str, object] | None = None,
    ) -> None:
        if not self.online_analysis_enabled():
            return
        tracking_runtime_name = self._online_analysis_tracking_runtime_name()
        if not tracking_runtime_name:
            return
        runtime = self._runtimes.get(tracking_runtime_name)
        if runtime is None:
            return
        condition_index = runtime.experiment_tracking.current_trial_index
        if condition_index is None:
            return
        with self._online_analysis.lock:
            state = self._online_analysis
            state.current_condition_index = condition_index
            condition = state.conditions.get(condition_index)
            if condition is None or not condition.supported:
                return
            if state.active_trial is not None:
                self._finalize_active_trial_locked(
                    complete=False,
                    end_reason="next_trial_started",
                )
            ordinal = state.trial_ordinal_by_condition.get(condition_index, 0) + 1
            state.trial_ordinal_by_condition[condition_index] = ordinal
            trigger_host_monotonic = time.monotonic()
            if trigger_host_wall_time is None:
                trigger_host_wall_time = time.time()
            trigger_timestamp_by_roi: dict[str, float] = {}
            trigger_frame_by_roi: dict[str, int] = {}
            trigger_cursor_by_roi: dict[str, int] = {}
            if isinstance(trigger_snapshot, dict):
                roi_names_raw = trigger_snapshot.get("roi_names", [])
                timestamps_raw = trigger_snapshot.get("timestamps", [])
                frame_numbers_raw = trigger_snapshot.get("frame_numbers", [])
                cursors_raw = trigger_snapshot.get("cursors", [])
                if isinstance(roi_names_raw, list):
                    roi_names = [str(name) for name in roi_names_raw]
                else:
                    roi_names = []
                if not isinstance(timestamps_raw, list):
                    timestamps_raw = [timestamps_raw] if len(roi_names) == 1 and timestamps_raw not in (None, "") else []
                if not isinstance(frame_numbers_raw, list):
                    frame_numbers_raw = [frame_numbers_raw] if len(roi_names) == 1 and frame_numbers_raw not in (None, "") else []
                if not isinstance(cursors_raw, list):
                    cursors_raw = [cursors_raw] if len(roi_names) == 1 and cursors_raw not in (None, "") else []
                for idx, roi_name in enumerate(roi_names):
                    if idx < len(timestamps_raw):
                        try:
                            timestamp = float(timestamps_raw[idx])
                        except (TypeError, ValueError):
                            timestamp = 0.0
                        if timestamp > 0:
                            trigger_timestamp_by_roi[roi_name] = timestamp
                    if idx < len(frame_numbers_raw):
                        try:
                            frame_number = int(float(frame_numbers_raw[idx]))
                        except (TypeError, ValueError):
                            frame_number = 0
                        if frame_number > 0:
                            trigger_frame_by_roi[roi_name] = frame_number
                    if idx < len(cursors_raw):
                        try:
                            cursor = int(float(cursors_raw[idx]))
                        except (TypeError, ValueError):
                            cursor = 0
                        if cursor > 0:
                            trigger_cursor_by_roi[roi_name] = cursor
            state.active_trial = OnlineAnalysisTrial(
                condition_index=condition_index,
                ordinal=ordinal,
                trigger_host_monotonic=trigger_host_monotonic,
                trigger_host_wall_time=trigger_host_wall_time,
                trigger_timestamp_by_roi=trigger_timestamp_by_roi,
                trigger_frame_by_roi=trigger_frame_by_roi,
                trigger_cursor_by_roi=trigger_cursor_by_roi,
            )
            if trigger_timestamp_by_roi:
                state.active_trial.start_timestamp = min(trigger_timestamp_by_roi.values())
            else:
                estimated_start_timestamp = self._estimate_trial_start_timestamp_locked(state.active_trial)
                if estimated_start_timestamp is not None:
                    state.active_trial.start_timestamp = estimated_start_timestamp
            if state.active_trial.start_timestamp is not None:
                self._seed_active_trial_from_recent_locked(state.active_trial)

    def _online_analysis_condition_label(self, index: int, condition_payload: dict[str, object]) -> str:
        stimulus_id = condition_payload.get("stimulus_id")
        if stimulus_id is None:
            return f"Condition {index}"
        return f"Condition {index} (stimulus_id={stimulus_id})"

    def _extract_json_marker(self, lines: list[str], marker_name: str) -> dict[str, object]:
        marker = False
        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            if marker:
                payload = json.loads(line)
                if isinstance(payload, dict):
                    return payload
                raise ValueError(f"{marker_name} did not produce an object payload")
            if line == marker_name:
                marker = True
        raise ValueError(f"Marker '{marker_name}' was not found in MATLAB output.")

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        config_box = QGroupBox("ScanImage Config")
        config_layout = QVBoxLayout(config_box)

        controls_row = QHBoxLayout()
        controls_row.addWidget(QLabel("Machine"))
        self.machine_combo = QComboBox()
        controls_row.addWidget(self.machine_combo)
        controls_row.addWidget(QLabel("Config"))
        self.config_combo = QComboBox()
        controls_row.addWidget(self.config_combo)
        self.force_simulated_checkbox = QCheckBox("Force Simulated Mode")
        self.ignore_incomplete_trigger_checkbox = QCheckBox("Send mismatch errors upstream")
        self.ignore_incomplete_trigger_checkbox.setChecked(True)
        self.trigger_mode_combo = QComboBox()
        self.trigger_mode_combo.addItem("Software trigger (debug)", "software")
        self.trigger_mode_combo.addItem("Hardware external trigger", "hardware")
        self.trigger_mode_combo.setCurrentIndex(1)
        self.phase_mask_batch_size_edit = QLineEdit("100")
        self.phase_mask_batch_size_edit.setMaximumWidth(80)
        self.phase_mask_batch_size_edit.setToolTip(
            "Maximum number of trials to prepare phase masks for in one batch."
        )
        self.phase_mask_batch_size_edit.editingFinished.connect(self._normalize_phase_mask_batch_size_text)
        controls_row.addWidget(self.force_simulated_checkbox)
        controls_row.addWidget(self.ignore_incomplete_trigger_checkbox)
        controls_row.addWidget(QLabel("Trigger mode"))
        controls_row.addWidget(self.trigger_mode_combo)
        controls_row.addWidget(QLabel("Phase mask batch size"))
        controls_row.addWidget(self.phase_mask_batch_size_edit)
        controls_row.addStretch(1)
        config_layout.addLayout(controls_row)

        self.config_root_label = QLabel()
        self.config_root_label.setWordWrap(True)
        self.config_root_label.setToolTip("Folder containing the machine configuration folders.")
        config_layout.addWidget(self.config_root_label)

        buttons_row = QHBoxLayout()
        self.clear_all_logs_btn = QPushButton("All")
        self.start_config_btn = QPushButton("Start Config")
        self.stop_config_btn = QPushButton("Stop Config")
        self.reload_btn = QPushButton("Reload Configs")
        self.change_config_root_btn = QPushButton("Change Config Folder")
        self.test_prep_patterns_btn = QPushButton("Test Photostim")
        self.test_stim_waveform_btn = QPushButton("Test stim waveform")
        self.test_stim_waveform_external_btn = QPushButton("Test stim waveform ext")
        self.show_raster_daq_btn = QPushButton("Show raster DAQ config")
        self.start_config_btn.setStyleSheet("color: #15803d;")
        self.stop_config_btn.setStyleSheet("color: #b91c1c;")
        for button in (
            self.clear_all_logs_btn,
            self.start_config_btn,
            self.stop_config_btn,
            self.reload_btn,
            self.change_config_root_btn,
            self.test_prep_patterns_btn,
            self.test_stim_waveform_btn,
            self.test_stim_waveform_external_btn,
            self.show_raster_daq_btn,
        ):
            buttons_row.addWidget(button)
        buttons_row.addStretch(1)
        config_layout.addLayout(buttons_row)
        layout.addWidget(config_box)

        self.paths_box = QGroupBox("Paths")
        paths_layout = QVBoxLayout(self.paths_box)
        self.path_tabs = QTabWidget()
        paths_layout.addWidget(self.path_tabs)
        layout.addWidget(self.paths_box, 1)

        log_box = QGroupBox("Debug Log")
        log_layout = QVBoxLayout(log_box)
        filter_row = QWidget()
        filter_layout = QHBoxLayout(filter_row)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        self.show_general_debug_checkbox = QCheckBox("General")
        self.show_udp_debug_checkbox = QCheckBox("UDP commands")
        self.show_experiment_debug_checkbox = QCheckBox("Experiment info")
        self.show_trigger_times_debug_checkbox = QCheckBox("Software trigger times")
        self.show_trigger_count_debug_checkbox = QCheckBox("Trigger count check")
        self.show_stimuli_debug_checkbox = QCheckBox("Stimuli")
        self.show_phase_mask_batch_debug_checkbox = QCheckBox("Phase mask batches")
        self.clear_log_btn = QPushButton("Clear Debug Output")
        self.export_diagnostic_log_btn = QPushButton("Export Diagnostic Log")
        for checkbox in (
            self.show_general_debug_checkbox,
            self.show_udp_debug_checkbox,
            self.show_experiment_debug_checkbox,
            self.show_trigger_times_debug_checkbox,
            self.show_trigger_count_debug_checkbox,
            self.show_stimuli_debug_checkbox,
            self.show_phase_mask_batch_debug_checkbox,
        ):
            checkbox.setChecked(True)
            checkbox.toggled.connect(self._refresh_debug_log)
            checkbox.toggled.connect(self._save_gui_state)
            filter_layout.addWidget(checkbox)
        filter_layout.addWidget(self.clear_log_btn)
        filter_layout.addWidget(self.export_diagnostic_log_btn)
        filter_layout.addStretch(1)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        log_layout.addWidget(filter_row)
        log_splitter = QSplitter(Qt.Orientation.Horizontal)
        simple_status_box = QGroupBox("Status")
        simple_status_layout = QVBoxLayout(simple_status_box)
        self.simple_status_text = QPlainTextEdit()
        self.simple_status_text.setReadOnly(True)
        self.simple_status_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        simple_status_layout.addWidget(self.simple_status_text)
        detailed_log_box = QGroupBox("Detailed Debug Log")
        detailed_log_layout = QVBoxLayout(detailed_log_box)
        detailed_log_layout.setContentsMargins(0, 0, 0, 0)
        detailed_log_layout.addWidget(self.log_text)
        log_splitter.addWidget(simple_status_box)
        log_splitter.addWidget(detailed_log_box)
        log_splitter.setStretchFactor(0, 1)
        log_splitter.setStretchFactor(1, 1)
        # Use real pixel sizes; [1, 1] is treated as a near-zero request and
        # lets Qt expand the panes according to their unequal size hints.
        log_splitter.setSizes([500, 500])
        log_layout.addWidget(log_splitter, 1)
        layout.addWidget(log_box, 1)

        self.reload_btn.clicked.connect(self.reload_discovery)
        self.change_config_root_btn.clicked.connect(self._change_config_root)
        self.machine_combo.currentTextChanged.connect(self._on_machine_changed)
        self.config_combo.currentTextChanged.connect(self._on_config_changed)
        self.start_config_btn.clicked.connect(self.start_config)
        self.stop_config_btn.clicked.connect(self.stop_config)
        self.test_prep_patterns_btn.clicked.connect(self._open_photostim_test_dialog)
        self.test_stim_waveform_btn.clicked.connect(self._run_test_stim_waveform)
        self.test_stim_waveform_external_btn.clicked.connect(self._run_test_stim_waveform_external)
        self.show_raster_daq_btn.clicked.connect(self._request_raster_daq_config)
        self.clear_log_btn.clicked.connect(self._clear_all_logs)
        self.clear_all_logs_btn.clicked.connect(self._clear_all_logs)
        self.export_diagnostic_log_btn.clicked.connect(self._export_diagnostic_log)
        self.force_simulated_checkbox.toggled.connect(self._on_force_simulated_toggled)

    def _clear_all_logs(self) -> None:
        self._debug_history.clear()
        self.log_text.clear()
        self.simple_status_text.clear()
        for widgets in self._path_tabs.values():
            widgets.udp_text.clear()

    def _append_simple_status(self, message: str) -> None:
        # Preserve explicit blank lines so experiment boundaries remain easy to scan.
        for line in str(message).split("\n"):
            if line:
                self.simple_status_text.appendPlainText(f"{self._timestamp()} {line}")
            else:
                self.simple_status_text.appendPlainText("")
        scrollbar = self.simple_status_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _export_diagnostic_log(self) -> None:
        source = self._diagnostic_log_path
        if source is None or not source.is_file():
            QMessageBox.warning(self, "Diagnostic log unavailable", "No diagnostic log file is available to export.")
            return
        self._record_diagnostic_state_snapshot("manual_export")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"2p_opto_tools_diagnostic_{timestamp}.log"
        destination_text, _ = QFileDialog.getSaveFileName(
            self,
            "Export Diagnostic Log",
            str(Path.home() / default_name),
            "Log files (*.log);;All files (*)",
        )
        if not destination_text:
            return
        destination = Path(destination_text)
        try:
            shutil.copyfile(source, destination)
        except OSError as exc:
            QMessageBox.warning(self, "Diagnostic log export failed", str(exc))
            self._append_diagnostic_log(f"DIAGNOSTIC_LOG_EXPORT_ERROR destination={destination} error={exc}")
            return
        self.signals.log_message.emit(f"[diagnostic] exported operation log to {destination}")

    def _show_connecting_dialog(self, path_name: str, config_name: str, cancel_event: object) -> None:
        self._hide_connecting_dialog(path_name)
        dialog = MatlabConnectDialog(config_name, self)
        if isinstance(cancel_event, threading.Event):
            dialog.set_cancel_callback(cancel_event.set)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._connect_dialogs[path_name] = dialog

    def _update_connecting_dialog(self, path_name: str, message: str) -> None:
        dialog = self._connect_dialogs.get(path_name)
        if dialog is not None:
            dialog.set_status_text(message)

    def _hide_connecting_dialog(self, path_name: str) -> None:
        dialog = self._connect_dialogs.pop(path_name, None)
        if dialog is not None:
            dialog._closing_programmatically = True
            dialog.close()
            dialog.deleteLater()

    def reload_discovery(self) -> None:
        self._update_config_root_label()
        machine_names = list_machine_names(self.repo_root)
        self._ignore_combo_changes = True
        self.machine_combo.clear()
        self.machine_combo.addItems(machine_names)
        desired_machine = self._current_machine_name or autodetect_machine_name(self.repo_root)
        if desired_machine and desired_machine in machine_names:
            self.machine_combo.setCurrentText(desired_machine)
        elif machine_names:
            self.machine_combo.setCurrentIndex(0)
        self._ignore_combo_changes = False
        self._populate_configs_for_machine(self.machine_combo.currentText())
        self.signals.log_message.emit(f"Discovered machines: {', '.join(machine_names) if machine_names else 'none'}")

    def _update_config_root_label(self) -> None:
        root = configs_root(self.repo_root)
        if root is None:
            self.config_root_label.setText("Configuration folder: not selected")
            return
        self.config_root_label.setText(f"Configuration folder (external): {root}")

    def _ensure_config_root_selected(self) -> None:
        if get_config_root_setting() is not None:
            return
        answer = QMessageBox.information(
            self,
            "Select Configuration Folder",
            "No machine configuration folder is registered for this computer.\n\n"
            "Select the folder containing the machine configuration folders. "
            "The selected location will be remembered for future launches.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Ok,
        )
        if answer == QMessageBox.StandardButton.Ok:
            self._change_config_root()
        else:
            self.signals.log_message.emit(
                "No external configuration folder selected; configuration discovery is disabled"
            )

    def _change_config_root(self) -> None:
        current_root = configs_root(self.repo_root)
        selected = QFileDialog.getExistingDirectory(
            self,
            "Select Configuration Folder",
            str(current_root if current_root is not None and current_root.is_dir() else self.repo_root),
        )
        if not selected:
            return

        candidate = Path(selected).expanduser().resolve()
        if not is_config_root(candidate):
            QMessageBox.warning(
                self,
                "Invalid Configuration Folder",
                "The selected folder does not contain usable machine configuration folders.",
            )
            return

        if self._has_active_paths():
            self.signals.log_message.emit("[config] Configuration folder change requested; stopping active paths first")
            self._teardown_active_paths_for_config_change()
        try:
            stored_root = set_config_root_setting(candidate)
        except Exception as exc:
            QMessageBox.critical(self, "Configuration Folder", f"Could not store the configuration folder:\n{exc}")
            return

        self._current_machine_name = ""
        self._current_config_name = ""
        self.signals.log_message.emit(f"[config] Using external configuration folder: {stored_root}")
        self.reload_discovery()

    def _load_path_roots(self) -> tuple[Path, Path]:
        config = configparser.ConfigParser()
        config.read(self.repo_root / "config.ini")
        raw_save_root = config.get("paths", "save_root", fallback="./data")
        raw_schema_root = config.get("paths", "schema_root", fallback="./data")
        save_root = self._resolve_root_path(raw_save_root)
        schema_root = self._resolve_root_path(raw_schema_root)
        return save_root, schema_root

    def _resolve_root_path(self, raw_path: str) -> Path:
        normalized = raw_path.replace("/", "\\").rstrip("\\").lower()
        windows_schema_root = r"\\ar-lab-nas1\DataServer\opto_schemas".lower()
        if sys.platform.startswith("linux") and normalized == windows_schema_root:
            return Path("/mnt/nas2/opto_schemas")
        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            path = (self.repo_root / path).resolve()
        return path

    def _load_gui_state(self) -> None:
        parser = configparser.ConfigParser()
        if not self._gui_state_path.is_file():
            return
        parser.read(self._gui_state_path)
        if not parser.has_section("debug"):
            return
        section = parser["debug"]
        mapping = (
            ("general", self.show_general_debug_checkbox),
            ("udp", self.show_udp_debug_checkbox),
            ("experiment", self.show_experiment_debug_checkbox),
            ("software_trigger_times", self.show_trigger_times_debug_checkbox),
            ("software_trigger_count", self.show_trigger_count_debug_checkbox),
            ("stimuli", self.show_stimuli_debug_checkbox),
            ("phase_mask_batch", self.show_phase_mask_batch_debug_checkbox),
        )
        for key, checkbox in mapping:
            if key in section:
                checkbox.setChecked(section.getboolean(key, fallback=checkbox.isChecked()))

    def _save_gui_state(self, *_args) -> None:
        parser = configparser.ConfigParser()
        parser["debug"] = {
            "general": str(self.show_general_debug_checkbox.isChecked()).lower(),
            "udp": str(self.show_udp_debug_checkbox.isChecked()).lower(),
            "experiment": str(self.show_experiment_debug_checkbox.isChecked()).lower(),
            "software_trigger_times": str(self.show_trigger_times_debug_checkbox.isChecked()).lower(),
            "software_trigger_count": str(self.show_trigger_count_debug_checkbox.isChecked()).lower(),
            "stimuli": str(self.show_stimuli_debug_checkbox.isChecked()).lower(),
            "phase_mask_batch": str(self.show_phase_mask_batch_debug_checkbox.isChecked()).lower(),
        }
        with self._gui_state_path.open("w", encoding="utf-8") as handle:
            parser.write(handle)

    def _on_force_simulated_toggled(self, checked: bool) -> None:
        mode = "enabled" if checked else "disabled"
        self.signals.log_message.emit(f"[config] Force Simulated Mode {mode}")

    def _current_trigger_mode(self) -> str:
        data = self.trigger_mode_combo.currentData()
        return str(data) if data is not None else "software"

    def _phase_mask_batch_size(self) -> int:
        try:
            value = round(float(self.phase_mask_batch_size_edit.text().strip()))
        except ValueError:
            value = 1
        value = max(1, int(value))
        self.phase_mask_batch_size_edit.setText(str(value))
        return value

    def _normalize_phase_mask_batch_size_text(self) -> None:
        self._phase_mask_batch_size()

    def _open_photostim_test_dialog(self) -> None:
        dialog = PhotostimTestDialog(self)
        def run_mode(mode: str) -> None:
            schema_name, exp_id, seq_num = dialog.values()
            if not schema_name or not exp_id:
                QMessageBox.warning(self, "Invalid photostim input", "Schema Name and Exp ID are required.")
                return
            if mode == "prep":
                self.signals.log_message.emit(
                    f"[config] GUI prep_patterns schema_name={schema_name} expID={exp_id} seq_num={seq_num}"
                )
                self._handle_prep_patterns_request(
                    request_path_name=self.machine_config.photostim_path if self.machine_config else "",
                    schema_name=schema_name,
                    exp_id=exp_id,
                    seq_num=seq_num,
                    reply_address=None,
                )
            else:
                self.signals.log_message.emit(
                    f"[config] GUI trigger_photo_stim schema_name={schema_name} expID={exp_id} seq_num={seq_num}"
                )
                self._handle_trigger_photo_stim_request(
                    request_path_name=self.machine_config.photostim_path if self.machine_config else "",
                    schema_name=schema_name,
                    exp_id=exp_id,
                    seq_num=seq_num,
                    reply_address=None,
                )
        dialog.run_prep_btn.clicked.connect(lambda: run_mode("prep"))
        dialog.run_trigger_btn.clicked.connect(lambda: run_mode("trigger"))
        dialog.exec()

    def shutdown(self) -> None:
        for state in self._raster_mode_controls.values():
            state.dispose()
        self._raster_mode_controls.clear()
        self._stop_resource_monitor()
        for path_name in list(self._runtimes):
            try:
                self._stop_path(path_name)
            except Exception as exc:
                self.signals.log_message.emit(f"[{path_name}] shutdown warning: {exc}")

    def _report_update_progress(self, message: str) -> None:
        self.signals.log_message.emit(message)
        self.signals.update_progress.emit(message)

    def _run_git_command(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self._report_update_progress(f"> git {shlex.join(args)}")
        completed = subprocess.run(
            ["git", *args],
            cwd=self.repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        self._report_update_progress(f"[update] git exited with code {completed.returncode}")
        return completed

    def _relaunch_command(self) -> list[str]:
        if sys.argv and sys.argv[0]:
            launcher = Path(sys.argv[0])
            if not launcher.is_absolute():
                launcher = (self.repo_root / launcher).resolve()
        else:
            launcher = self.repo_root / "run_pattern_builder_gui.py"
        return [sys.executable, str(launcher), *sys.argv[1:]]

    def _log_process_output(self, prefix: str, completed: subprocess.CompletedProcess[str]) -> None:
        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        if stdout:
            for line in stdout.splitlines():
                cleaned = line.strip()
                if cleaned:
                    self._report_update_progress(f"{prefix} {cleaned}")
        if stderr:
            for line in stderr.splitlines():
                cleaned = line.strip()
                if cleaned:
                    self._report_update_progress(f"{prefix} stderr: {cleaned}")

    @staticmethod
    def _is_ignorable_git_status_entry(entry: str) -> bool:
        if not entry or len(entry) < 4:
            return False
        path = entry[3:].strip().strip('"')
        return path.endswith(".pyc") and "__pycache__/" in path

    @staticmethod
    def _git_status_entry_path(entry: str) -> str:
        return entry[3:].strip().strip('"') if len(entry) >= 4 else ""

    @staticmethod
    def _is_untracked_git_status_entry(entry: str) -> bool:
        return entry.startswith("?? ")

    def _is_repo_config_path(self, path: str) -> bool:
        normalized = path.replace("\\", "/").lstrip("./")
        return normalized == "config.ini" or normalized.startswith("configs/")

    def _prompt_config_update_policy(self, config_entries: list[str]) -> str:
        preview_paths = [self._git_status_entry_path(entry) for entry in config_entries[:8]]
        preview = "\n".join(preview_paths)
        if len(config_entries) > len(preview_paths):
            preview += f"\n... and {len(config_entries) - len(preview_paths)} more"
        box = QMessageBox(self)
        box.setWindowTitle("Config Changes Detected")
        box.setText("Local config changes must be synced to remote before update.")
        box.setInformativeText(
            "The update will commit these config changes, pull/rebase latest remote changes, then push:\n\n"
            f"{preview}"
        )
        sync_push_button = box.addButton("Sync And Push", QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(sync_push_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked == sync_push_button:
            return "sync_push"
        return "cancel"

    def _commit_git_changes(self, entries: list[str], message: str) -> bool:
        tracked_paths = [self._git_status_entry_path(entry) for entry in entries if self._git_status_entry_path(entry)]
        if not tracked_paths:
            return True
        self._report_update_progress("[update] Committing local config changes before update")
        add_result = self._run_git_command(["add", "--", *tracked_paths])
        self._log_process_output("[update]", add_result)
        if add_result.returncode != 0:
            return False
        commit_result = self._run_git_command(["commit", "-m", message])
        self._log_process_output("[update]", commit_result)
        return commit_result.returncode == 0

    def _current_git_branch(self) -> str | None:
        branch_result = self._run_git_command(["branch", "--show-current"])
        self._log_process_output("[update]", branch_result)
        if branch_result.returncode != 0:
            return None
        branch = (branch_result.stdout or "").strip()
        return branch or None

    def _push_current_branch(self) -> bool:
        branch = self._current_git_branch()
        if not branch:
            self._report_update_progress("[update] Could not determine current git branch for push")
            return False
        self._report_update_progress(f"[update] Pushing local config commit to origin/{branch}")
        push_result = self._run_git_command(["push", "origin", branch])
        self._log_process_output("[update]", push_result)
        return push_result.returncode == 0

    def _discard_tracked_git_changes(self, entries: list[str]) -> bool:
        tracked_paths = [self._git_status_entry_path(entry) for entry in entries if self._git_status_entry_path(entry)]
        if not tracked_paths:
            return True
        self._report_update_progress("[update] Discarding tracked local changes before pull")
        for entry in entries[:10]:
            self._report_update_progress(f"[update] reset {entry}")
        restore_result = self._run_git_command(["restore", "--source=HEAD", "--", *tracked_paths])
        self._log_process_output("[update]", restore_result)
        return restore_result.returncode == 0

    def update_and_restart(self) -> None:
        self._update_and_restart()

    def choose_repo_version(self) -> None:
        if self._update_in_progress:
            QMessageBox.information(self, "Repository operation", "A repository operation is already in progress.")
            return
        try:
            history_result = subprocess.run(
                [
                    "git",
                    "log",
                    "--all",
                    "--date=short",
                    "--pretty=format:%H%x1f%h%x1f%ad%x1f%an%x1f%s",
                    "-n",
                    "100",
                ],
                cwd=self.repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            head_result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=self.repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            QMessageBox.critical(self, "Repository history", f"Could not run git:\n{exc}")
            return
        if history_result.returncode != 0 or head_result.returncode != 0:
            detail = (history_result.stderr or head_result.stderr or "Unknown git error").strip()
            QMessageBox.critical(self, "Repository history", f"Could not read repository history:\n{detail}")
            return

        commits: list[tuple[str, str, str, str, str]] = []
        for line in history_result.stdout.splitlines():
            fields = line.split("\x1f", 4)
            if len(fields) == 5 and fields[0]:
                commits.append((fields[0], fields[1], fields[2], fields[3], fields[4]))
        if not commits:
            QMessageBox.warning(self, "Repository history", "No commits were found in this repository.")
            return

        dialog = RepoVersionDialog(commits, head_result.stdout.strip(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.selected_sha:
            return
        if dialog.selected_sha == head_result.stdout.strip():
            QMessageBox.information(self, "Repository version", "The selected version is already active.")
            return
        self._switch_repo_version_and_restart(dialog.selected_sha)

    def _switch_repo_version_and_restart(self, target_sha: str) -> None:
        self._update_in_progress = True
        self._update_progress_dialog = UpdateProgressDialog(self)
        self._update_progress_dialog.setWindowTitle("Switching 2P Opto Tools Version")
        self._update_progress_dialog.status_label.setText(f"Preparing to switch to {target_sha[:12]}...")
        self._update_progress_dialog.show()
        QApplication.processEvents()
        threading.Thread(target=self._run_repo_version_switch, args=(target_sha,), daemon=True).start()

    def _run_repo_version_switch(self, target_sha: str) -> None:
        try:
            status_result = self._run_git_command(["status", "--porcelain", "--untracked-files=no"])
            self._log_process_output("[version]", status_result)
            if status_result.returncode != 0:
                raise RuntimeError("Could not inspect git status before changing version.")
            dirty_entries = [
                line.rstrip()
                for line in status_result.stdout.splitlines()
                if line.strip() and not self._is_ignorable_git_status_entry(line.rstrip())
            ]
            if dirty_entries:
                for entry in dirty_entries:
                    self._report_update_progress(f"[version] local change: {entry}")
                raise RuntimeError(
                    "Tracked local changes are present. Sync or discard them before changing repository version."
                )

            checkout_result = self._run_git_command(["checkout", "--detach", target_sha])
            self._log_process_output("[version]", checkout_result)
            if checkout_result.returncode != 0:
                raise RuntimeError(f"Could not check out commit {target_sha[:12]}.")
            self._report_update_progress(f"[version] Checked out {target_sha[:12]} in detached mode")
            self._relaunch_application()
        except Exception as exc:
            self._report_update_progress(f"[version] ERROR: {exc}")
            self.signals.update_finished.emit(False, str(exc))
            return

        self._report_update_progress("[version] Restarting application")
        self.signals.update_finished.emit(True, "Version switch complete.")

    def _update_and_restart(self) -> None:
        if self._update_in_progress:
            if self._update_progress_dialog is not None:
                self._update_progress_dialog.raise_()
                self._update_progress_dialog.activateWindow()
            return

        self._update_in_progress = True
        self._update_progress_dialog = UpdateProgressDialog(self)
        self._update_progress_dialog.show()
        QApplication.processEvents()
        threading.Thread(target=self._inspect_update_status, daemon=True).start()

    def _inspect_update_status(self) -> None:
        try:
            status_result = self._run_git_command(["status", "--porcelain", "--untracked-files=all"])
        except Exception as exc:
            self._report_update_progress(f"[update] ERROR: {exc}")
            self.signals.update_finished.emit(False, "Could not start git status.")
            return
        if status_result.returncode != 0:
            self._log_process_output("[update]", status_result)
            self.signals.update_finished.emit(False, "Could not inspect git status.")
            return
        dirty_entries = [
            line.rstrip()
            for line in status_result.stdout.splitlines()
            if line.strip() and not self._is_ignorable_git_status_entry(line.rstrip())
        ]
        config_entries = [entry for entry in dirty_entries if self._is_repo_config_path(self._git_status_entry_path(entry))]
        other_entries = [
            entry
            for entry in dirty_entries
            if entry not in config_entries and not self._is_untracked_git_status_entry(entry)
        ]
        self.signals.update_status_ready.emit(config_entries, other_entries)

    def _begin_update_after_status(self, config_entries: list[str], other_entries: list[str]) -> None:
        should_use_rebase_pull = False
        should_push_after_pull = False
        commit_message: str | None = None
        if config_entries:
            policy = self._prompt_config_update_policy(config_entries)
            if policy == "cancel":
                self._report_update_progress("[update] Update cancelled by user")
                self._finish_update_and_restart(False, "Update cancelled by user.")
                return
            if policy == "sync_push":
                commit_message = (
                    f"Sync local configs before update "
                    f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                )
                should_use_rebase_pull = True
                should_push_after_pull = True

        self._update_progress_dialog.status_label.setText("Updating repository. Git commands and output are shown below.")
        threading.Thread(
            target=self._run_update_and_restart,
            args=(
                config_entries,
                other_entries,
                commit_message if config_entries else None,
                should_use_rebase_pull,
                should_push_after_pull,
            ),
            daemon=True,
        ).start()

    def _run_update_and_restart(
        self,
        config_entries: list[str],
        other_entries: list[str],
        commit_message: str | None,
        should_use_rebase_pull: bool,
        should_push_after_pull: bool,
    ) -> None:
        try:
            if config_entries:
                assert commit_message is not None
                if not self._commit_git_changes(config_entries, commit_message):
                    raise RuntimeError("Could not commit local config changes before updating.")
            if other_entries and not self._discard_tracked_git_changes(other_entries):
                raise RuntimeError("Could not discard tracked local changes before pulling.")

            pull_cmd = (
                ["pull", "--rebase", "--autostash"]
                if should_use_rebase_pull
                else ["pull", "--ff-only"]
            )
            self._report_update_progress(f"[update] Running git {' '.join(pull_cmd)}")
            pull_result = self._run_git_command(pull_cmd)
            self._log_process_output("[update]", pull_result)
            if pull_result.returncode != 0:
                raise RuntimeError(f"git {' '.join(pull_cmd)} failed.")

            if should_push_after_pull and not self._push_current_branch():
                raise RuntimeError("Could not push local config changes after pulling.")

            self._relaunch_application()
        except Exception as exc:
            self._report_update_progress(f"[update] ERROR: {exc}")
            self.signals.update_finished.emit(False, str(exc))
            return

        self._report_update_progress("[update] Restarting application")
        self.signals.update_finished.emit(True, "Update complete.")

    def _relaunch_application(self) -> None:
        relaunch_cmd = self._relaunch_command()
        self._report_update_progress(f"[update] Relaunching: {shlex.join(relaunch_cmd)}")
        popen_kwargs: dict[str, object] = {
            "cwd": self.repo_root,
            "start_new_session": True,
        }
        if sys.platform.startswith("win"):
            creationflags = 0
            creationflags |= getattr(subprocess, "DETACHED_PROCESS", 0)
            creationflags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if creationflags:
                popen_kwargs["creationflags"] = creationflags
        subprocess.Popen(relaunch_cmd, **popen_kwargs)

    def _append_update_progress(self, message: str) -> None:
        if self._update_progress_dialog is not None:
            self._update_progress_dialog.append(message)
            if message.startswith("> git "):
                self._update_progress_dialog.status_label.setText(f"Running: {message[2:]}")

    def _finish_update_and_restart(self, success: bool, detail: str) -> None:
        self._update_in_progress = False
        if self._update_progress_dialog is not None:
            self._update_progress_dialog.set_finished(success, detail)
        if not success:
            QMessageBox.critical(
                self,
                "Update failed",
                f"{detail}\n\nThe update transcript remains open and is also in the diagnostic log.",
            )
            return

        # Let the user see the final status before the existing process exits.
        QTimer.singleShot(250, self._complete_update_restart)

    def _complete_update_restart(self) -> None:
        self.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _has_active_paths(self) -> bool:
        return any(runtime.session is not None for runtime in self._runtimes.values())

    def _on_machine_changed(self, machine_name: str) -> None:
        if self._ignore_combo_changes:
            return
        if self._has_active_paths():
            self.signals.log_message.emit("[config] Machine change requested; stopping active paths first")
            self._teardown_active_paths_for_config_change()
        self._populate_configs_for_machine(machine_name)

    def _populate_configs_for_machine(self, machine_name: str) -> None:
        config_names = list_config_names(self.repo_root, machine_name) if machine_name else []
        self._ignore_combo_changes = True
        self.config_combo.clear()
        self.config_combo.addItems(config_names)
        desired_config = self._current_config_name
        if desired_config and desired_config in config_names:
            self.config_combo.setCurrentText(desired_config)
        else:
            default_config = get_machine_default_config_name(self.repo_root, machine_name) if machine_name else None
            if default_config and default_config in config_names:
                self.config_combo.setCurrentText(default_config)
            elif config_names:
                self.config_combo.setCurrentIndex(0)
        self._ignore_combo_changes = False
        self._load_selected_config()

    def _on_config_changed(self, _: str) -> None:
        if self._ignore_combo_changes:
            return
        if self._has_active_paths():
            self.signals.log_message.emit("[config] Config change requested; stopping active paths first")
            self._teardown_active_paths_for_config_change()
        self._load_selected_config()

    def _reset_combo_selection(self) -> None:
        self._ignore_combo_changes = True
        if self._current_machine_name:
            self.machine_combo.setCurrentText(self._current_machine_name)
            self._populate_configs_for_machine(self._current_machine_name)
            if self._current_config_name:
                self.config_combo.setCurrentText(self._current_config_name)
        self._ignore_combo_changes = False

    def _teardown_active_paths_for_config_change(self) -> None:
        if self.machine_config is None:
            return
        self._startup_reconnect_prompt_pending = False
        self._startup_reconnect_prompt_shown = False
        self._startup_reconnect_prompt_paths = []
        if self._startup_reconnect_prompt_box is not None:
            self._startup_reconnect_prompt_box.hide()
            self._startup_reconnect_prompt_box.deleteLater()
            self._startup_reconnect_prompt_box = None
        for path_name in reversed(self.machine_config.launch_order):
            runtime = self._runtimes.get(path_name)
            if runtime is None:
                continue
            if runtime.session is None and runtime.udp_listener is None:
                continue
            self._run_action(path_name, "stop path for config change", self._stop_path)

    def _load_selected_config(self) -> None:
        machine_name = self.machine_combo.currentText().strip()
        config_name = self.config_combo.currentText().strip()
        if not machine_name or not config_name:
            self.machine_config = None
            self._runtimes = {}
            self._path_tabs = {}
            self.path_tabs.clear()
            self.paths_box.setTitle("Paths")
            return

        try:
            machine_config = load_machine_config(self.repo_root, machine_name, config_name)
        except Exception as exc:
            QMessageBox.warning(self, "Invalid ScanImage config", str(exc))
            self.signals.log_message.emit(f"Failed to load {machine_name}/{config_name}: {exc}")
            return

        self.machine_config = machine_config
        self._current_machine_name = machine_name
        self._current_config_name = config_name
        self._runtimes = {
            path_name: PathRuntime(path_config=path_config)
            for path_name, path_config in machine_config.paths.items()
        }
        self._rebuild_path_tabs()
        self.paths_box.setTitle(f"Paths - {config_name}")
        self.signals.log_message.emit(
            f"Loaded {machine_name}/{config_name} with paths: {', '.join(machine_config.launch_order)}"
        )
        if self._startup_reconnect_prompt_pending and not self._startup_reconnect_prompt_shown:
            QTimer.singleShot(0, self._prompt_startup_reconnect_if_available)

    def _rebuild_path_tabs(self) -> None:
        for state in self._raster_mode_controls.values():
            state.dispose()
        self._raster_mode_controls.clear()
        self.path_tabs.clear()
        self._path_tabs = {}
        if self.machine_config is None:
            return
        for path_name in self.machine_config.launch_order:
            self._add_path_tab(path_name)

    def _find_available_shared_paths(self) -> list[str]:
        if self.machine_config is None or matlab_engine is None or self.force_simulated_checkbox.isChecked():
            return []
        try:
            available = set(matlab_engine.find_matlab())
        except Exception:
            return []
        found: list[str] = []
        for path_name in self.machine_config.launch_order:
            path_config = self.machine_config.paths[path_name]
            if path_config.engine_name in available:
                found.append(path_name)
        return found

    def _prompt_startup_reconnect_if_available(self) -> None:
        self._startup_reconnect_prompt_pending = False
        if self._startup_reconnect_prompt_shown or self.machine_config is None or self._has_active_paths():
            return
        available_paths = self._find_available_shared_paths()
        if not available_paths:
            return
        self._startup_reconnect_prompt_shown = True
        self._startup_reconnect_prompt_paths = list(available_paths)
        joined = ", ".join(self._startup_reconnect_prompt_paths)
        box = QMessageBox(self)
        box.setWindowTitle("Reconnect MATLAB")
        box.setText(f"Found running MATLAB session(s) for: {joined}.\nConnect to them now?")
        yes_button = box.addButton(QMessageBox.StandardButton.Yes)
        no_button = box.addButton(QMessageBox.StandardButton.No)
        box.setDefaultButton(yes_button)
        self._startup_reconnect_prompt_box = box
        yes_button.clicked.connect(lambda: self._resolve_startup_reconnect_prompt(True))
        no_button.clicked.connect(lambda: self._resolve_startup_reconnect_prompt(False))
        box.open()

    def _resolve_startup_reconnect_prompt(self, should_reconnect: bool) -> None:
        available_paths = list(self._startup_reconnect_prompt_paths)
        joined = ", ".join(available_paths)
        box = self._startup_reconnect_prompt_box
        self._startup_reconnect_prompt_box = None
        self._startup_reconnect_prompt_paths = []
        if box is not None:
            box.hide()
            box.deleteLater()
        if not should_reconnect:
            if joined:
                self.signals.log_message.emit(f"[config] existing MATLAB sessions ignored: {joined}")
            return

        def worker() -> None:
            for path_name in available_paths:
                self._run_action(path_name, f"Launching path: {path_name}", self._launch_path)

        threading.Thread(target=worker, daemon=True).start()

    def pending_remote_prompt(self) -> dict[str, object] | None:
        if self._startup_reconnect_prompt_box is not None and self._startup_reconnect_prompt_paths:
            return {
                "prompt_id": "startup_reconnect",
                "message": (
                    "Found running MATLAB session(s) for: "
                    + ", ".join(self._startup_reconnect_prompt_paths)
                    + ". Connect to them now?"
                ),
                "choices": ["yes", "no"],
                "paths": list(self._startup_reconnect_prompt_paths),
            }
        return None

    def respond_remote_prompt(self, prompt_id: str, choice: str) -> bool:
        if threading.current_thread() is threading.main_thread():
            return self._respond_remote_prompt_ui(prompt_id, choice)

        self._remote_prompt_token += 1
        token = self._remote_prompt_token
        done = threading.Event()
        holder: dict[str, object] = {}
        self._remote_prompt_waiters[token] = (done, holder)
        self.signals.remote_prompt_response.emit(prompt_id, choice, token)
        if not done.wait(5.0):
            self._remote_prompt_waiters.pop(token, None)
            raise TimeoutError("Timed out waiting for GUI thread to handle remote prompt")
        error = holder.get("error")
        if isinstance(error, BaseException):
            raise error
        return bool(holder.get("handled", False))

    def _respond_remote_prompt_ui(self, prompt_id: str, choice: str) -> bool:
        if prompt_id != "startup_reconnect" or self._startup_reconnect_prompt_box is None:
            return False
        normalized = choice.strip().lower()
        if normalized not in {"yes", "no"}:
            raise ValueError("Prompt choice must be 'yes' or 'no'")
        self._resolve_startup_reconnect_prompt(normalized == "yes")
        return True

    def _handle_remote_prompt_response(self, prompt_id: str, choice: str, token: object) -> None:
        waiter = self._remote_prompt_waiters.get(int(token))
        if waiter is None:
            return
        done, holder = waiter
        try:
            holder["handled"] = self._respond_remote_prompt_ui(prompt_id, choice)
        except Exception as exc:
            holder["error"] = exc
        finally:
            done.set()
            self._remote_prompt_waiters.pop(int(token), None)

    def get_debug_log_lines(self, last_n: int = 200) -> list[str]:
        lines = [f"{timestamp} {message}" for timestamp, message, _ in self._debug_history]
        if last_n > 0:
            return lines[-last_n:]
        return lines

    def get_path_udp_log_lines(self, path_name: str, last_n: int = 200) -> list[str]:
        widgets = self._path_tabs.get(path_name)
        if widgets is None:
            raise KeyError(f"Unknown path '{path_name}'")
        lines = [line for line in widgets.udp_text.toPlainText().splitlines() if line.strip()]
        if last_n > 0:
            return lines[-last_n:]
        return lines

    def get_remote_state(self) -> dict[str, object]:
        path_states: dict[str, object] = {}
        for path_name, runtime in self._runtimes.items():
            path_states[path_name] = {
                "status": runtime.status,
                "launched": runtime.launched,
                "listener_on": runtime.udp_listener is not None,
                "engine_name": runtime.path_config.engine_name,
                "listener_host": runtime.path_config.listener_host,
                "listener_port": runtime.path_config.listener_port,
                "experiment_tracking": {
                    "exp_id": runtime.experiment_tracking.exp_id,
                    "schema_name": runtime.experiment_tracking.schema_name,
                    "current_trial_index": runtime.experiment_tracking.current_trial_order_index,
                    "current_condition_index": runtime.experiment_tracking.current_trial_index,
                    "stimulus_condition_count": len(runtime.experiment_tracking.stimulus_conditions),
                    "planned_trial_count": len(runtime.experiment_tracking.trial_condition_indices),
                    "current_stimulus_condition": runtime.experiment_tracking.current_stimulus_condition,
                    "params": runtime.experiment_tracking.params,
                },
            }
        return {
            "machine": self.machine_combo.currentText(),
            "config": self.config_combo.currentText(),
            "force_simulated": self.force_simulated_checkbox.isChecked(),
            "send_mismatch_errors_upstream": self.ignore_incomplete_trigger_checkbox.isChecked(),
            "trigger_mode": {
                "label": self.trigger_mode_combo.currentText(),
                "value": self._current_trigger_mode(),
            },
            "phase_mask_batch_size": self._phase_mask_batch_size(),
            "photostim_path": self.machine_config.photostim_path if self.machine_config is not None else "",
            "paths": path_states,
            "online_analysis": self.get_online_analysis_snapshot(),
            "pending_prompt": self.pending_remote_prompt(),
        }

    def set_remote_state(self, values: dict[str, object]) -> dict[str, object]:
        applied: dict[str, object] = {}
        if "machine" in values:
            machine = str(values["machine"])
            if self._has_active_paths() and machine != self.machine_combo.currentText():
                raise ValueError("Stop all paths before switching machine")
            index = self.machine_combo.findText(machine)
            if index < 0:
                raise ValueError(f"Unknown machine '{machine}'")
            self.machine_combo.setCurrentIndex(index)
            applied["machine"] = self.machine_combo.currentText()
        if "config" in values:
            config = str(values["config"])
            if self._has_active_paths() and config != self.config_combo.currentText():
                raise ValueError("Stop all paths before switching config")
            index = self.config_combo.findText(config)
            if index < 0:
                raise ValueError(f"Unknown config '{config}'")
            self.config_combo.setCurrentIndex(index)
            applied["config"] = self.config_combo.currentText()
        if "force_simulated" in values:
            checked = bool(values["force_simulated"])
            self.force_simulated_checkbox.setChecked(checked)
            applied["force_simulated"] = self.force_simulated_checkbox.isChecked()
        if "send_mismatch_errors_upstream" in values:
            checked = bool(values["send_mismatch_errors_upstream"])
            self.ignore_incomplete_trigger_checkbox.setChecked(checked)
            applied["send_mismatch_errors_upstream"] = self.ignore_incomplete_trigger_checkbox.isChecked()
        if "trigger_mode" in values:
            trigger_mode = str(values["trigger_mode"]).strip()
            trigger_mode = {
                "waveform_software": "software",
                "waveform_external": "hardware",
            }.get(trigger_mode, trigger_mode)
            index = self.trigger_mode_combo.findData(trigger_mode)
            if index < 0:
                index = self.trigger_mode_combo.findText(trigger_mode)
            if index < 0:
                raise ValueError(f"Unknown trigger mode '{trigger_mode}'")
            self.trigger_mode_combo.setCurrentIndex(index)
            applied["trigger_mode"] = self._current_trigger_mode()
        if "phase_mask_batch_size" in values:
            try:
                batch_size = round(float(str(values["phase_mask_batch_size"]).strip()))
            except ValueError:
                batch_size = 1
            batch_size = max(1, int(batch_size))
            self.phase_mask_batch_size_edit.setText(str(batch_size))
            applied["phase_mask_batch_size"] = self._phase_mask_batch_size()
        return applied

    def invoke_remote_action(
        self,
        action: str,
        path_name: str | None = None,
        exp_id: str | None = None,
        zoom_first: int | None = None,
        zoom_last: int | None = None,
        laser_powers=None,
    ) -> dict[str, object]:
        normalized = action.strip().lower()
        if normalized == "reload_configs":
            self.reload_discovery()
            return {"started": True}
        if normalized == "start_config":
            self.start_config()
            return {"started": True}
        if normalized == "stop_config":
            self.stop_config()
            return {"started": True}
        if normalized == "update_and_restart":
            self._update_and_restart()
            return {"started": True}
        if normalized == "import_patterns":
            self.import_patterns_for_photostim()
            return {"started": True}
        if not path_name:
            raise ValueError("path_name is required for path-scoped actions")
        if path_name not in self._runtimes:
            raise ValueError(f"Unknown path '{path_name}'")
        if normalized in {"launch_path", "start_path"}:
            self._spawn_action(path_name, f"Launching path: {path_name}", self._launch_path)
            return {"started": True}
        if normalized == "restart_path":
            self._spawn_action(path_name, "Restarting MATLAB through GUI", self._restart_path)
            return {"started": True}
        if normalized == "stop_path":
            self._spawn_action(path_name, "stop path", self._stop_path)
            return {"started": True}
        if normalized == "focus_path":
            self._spawn_action(path_name, "focus", self._focus_path)
            return {"started": True}
        if normalized == "acquire":
            if not exp_id:
                raise ValueError("exp_id is required for acquire")
            self._spawn_action(path_name, "acquire", lambda name: self._start_acquisition(name, exp_id, enable_logging=True))
            return {"started": True}
        if normalized == "stop_acquisition":
            self._spawn_action(path_name, "stop acquisition", self._stop_acquisition)
            return {"started": True}
        if normalized == "inspect_slm":
            self._spawn_action(path_name, "inspect slm", self._inspect_photostim_api)
            return {"started": True}
        if normalized == "start_listener":
            self._spawn_action(path_name, "start listener", self._start_listener)
            return {"started": True}
        if normalized == "stop_listener":
            self._spawn_action(path_name, "stop listener", self._stop_listener)
            return {"started": True}
        if normalized in {"raster_calibrate", "calibrate_raster"}:
            if zoom_first is None or zoom_last is None:
                raise ValueError("raster_calibrate requires integer zoom_first and zoom_last")
            first, last = int(zoom_first), int(zoom_last)
            powers = self._calibration_laser_powers(laser_powers)
            self._spawn_action(path_name, f"calibrate Raster zooms {first}-{last}", lambda name: self._run_raster_calibration_zoom_range(name, first, last, powers))
            return {"started": True}
        raise ValueError(f"Unknown action '{action}'")

    def eval_matlab_command(
        self,
        path_name: str,
        command: str,
        timeout_s: float | None = None,
        prepend_preamble: bool = True,
    ) -> list[str]:
        runtime = self._ensure_session(path_name)
        matlab_command = command
        if prepend_preamble:
            matlab_command = "\n".join([build_global_preamble(runtime.path_config), command])
        try:
            with runtime.lock:
                assert runtime.session is not None
                lines = runtime.session.eval(
                    matlab_command,
                    timeout_s=timeout_s if timeout_s is not None else runtime.path_config.command_timeout_s,
                )
        except Exception as exc:
            self._handle_possible_matlab_session_loss(path_name, "executing a MATLAB command", exc)
            raise MatlabSessionError(self._matlab_connection_error(path_name, exc)) from exc
        self._emit_lines(path_name, lines)
        return lines

    def _add_path_tab(self, path_name: str) -> None:
        runtime = self._runtimes[path_name]
        tab = QWidget()
        layout = QVBoxLayout(tab)

        info_box = QGroupBox("Path")
        info_layout = QHBoxLayout(info_box)
        info_label = QLabel(self._path_summary(path_name))
        info_label.setWordWrap(True)
        info_layout.addWidget(info_label)
        layout.addWidget(info_box)

        buttons_box = QGroupBox("Actions")
        buttons_layout = QHBoxLayout(buttons_box)
        launch_btn = QPushButton("Launch Path")
        focus_btn = QPushButton("Focus")
        acquire_btn = QPushButton("Acquire")
        stop_acq_btn = QPushButton("Stop")
        test_slm_btn = QPushButton("Test SLM")
        inspect_slm_btn = QPushButton("Inspect SLM")
        start_listener_btn = QPushButton("Start Listener")
        stop_listener_btn = QPushButton("Stop Listener")
        if runtime.path_config.workspace_transport == "udp":
            restart_btn = QPushButton("Restart MATLAB")
            restart_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, "Restart MATLAB", self._restart_path))
            buttons_layout.addWidget(restart_btn)
        for button in [
            launch_btn,
            acquire_btn,
            focus_btn,
            stop_acq_btn,
            test_slm_btn,
            inspect_slm_btn,
            start_listener_btn,
            stop_listener_btn,
        ]:
            buttons_layout.addWidget(button)
        buttons_layout.addStretch(1)
        layout.addWidget(buttons_box)

        if runtime.path_config.raster_enabled:
            state = RasterModeControl(self, path_name)
            self._raster_mode_controls[path_name] = state
            mode_box = QGroupBox("Raster laser output mode")
            mode_layout = QHBoxLayout(mode_box)
            mode_layout.addWidget(QLabel("Mode"))
            mode_combo = QComboBox()
            mode_combo.addItem("Raster stimulation — normally LOW, pattern controlled", "stimulation")
            mode_combo.addItem("Imaging — continuously HIGH", "imaging")
            mode_layout.addWidget(mode_combo, 1)
            mode_help = QLabel("Switch to Imaging before using the Raster laser for imaging.")
            mode_help.setWordWrap(True)
            mode_layout.addWidget(mode_help, 1)
            popout = QPushButton("Open mode switch")
            popout.clicked.connect(lambda _: state.open())
            mode_layout.addWidget(popout)
            layout.addWidget(mode_box)

            def update_mode_feedback():
                mode_combo.setEnabled(not state.switching)
                if state.mode:
                    mode_combo.blockSignals(True)
                    mode_combo.setCurrentIndex(mode_combo.findData(state.mode))
                    mode_combo.blockSignals(False)
                if state.switching:
                    mode_help.setText("Applying mode…")
                elif state.error:
                    mode_help.setText(f"Mode change/status failed: {state.error}")
                elif state.mode == "imaging":
                    mode_help.setText("Imaging mode active — output is continuously HIGH.")
                elif state.mode == "stimulation":
                    mode_help.setText("Raster stimulation mode active — output is LOW until pattern playback.")

            state.changed.connect(update_mode_feedback)

            def change_raster_mode(index: int, name: str = path_name) -> None:
                mode = str(mode_combo.itemData(index))
                state.request(mode)

            mode_combo.currentIndexChanged.connect(change_raster_mode)

        udp_box = QGroupBox("UDP Messages")
        udp_layout = QVBoxLayout(udp_box)
        udp_text = QPlainTextEdit()
        udp_text.setReadOnly(True)
        udp_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        udp_text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        udp_text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        udp_text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        one_line_height = udp_text.fontMetrics().lineSpacing() + (2 * udp_text.frameWidth()) + 10
        udp_text.setFixedHeight(one_line_height)
        udp_layout.addWidget(udp_text)
        layout.addWidget(udp_box)

        widgets = PathTabWidgets(
            tab=tab,
            info_label=info_label,
            udp_text=udp_text,
            launch_btn=launch_btn,
            focus_btn=focus_btn,
            acquire_btn=acquire_btn,
            stop_acq_btn=stop_acq_btn,
            test_slm_btn=test_slm_btn,
            inspect_slm_btn=inspect_slm_btn,
            start_listener_btn=start_listener_btn,
            stop_listener_btn=stop_listener_btn,
        )
        self._path_tabs[path_name] = widgets
        self.path_tabs.addTab(tab, path_name)

        launch_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, f"Launching path: {name}", self._launch_path))
        focus_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, "focus", self._focus_path))
        acquire_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, "acquire", self._acquire_path_from_ui))
        stop_acq_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, "stop acquisition", self._stop_acquisition))
        test_slm_btn.clicked.connect(lambda _, name=path_name: self._open_test_slm_dialog(name))
        inspect_slm_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, "inspect slm", self._inspect_photostim_api))
        start_listener_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, "start listener", self._start_listener))
        stop_listener_btn.clicked.connect(lambda _, name=path_name: self._spawn_action(name, "stop listener", self._stop_listener))

        self._set_path_status(path_name, runtime.status)
        self._refresh_path_listener_info(path_name)

    def _set_raster_output_mode(self, path_name: str, mode: str) -> None:
        if mode not in {"imaging", "stimulation"}:
            raise ValueError(f"Unknown Raster output mode: {mode}")
        try:
            self.run_raster(path_name, mode)
        except Exception as exc:
            self.raster_result_ready.emit(path_name, mode, {"error": str(exc)})
            raise

    def _spawn_action(self, path_name: str, label: str, fn: Callable[[str], None]) -> None:
        threading.Thread(target=self._run_action, args=(path_name, label, fn), daemon=True).start()

    def _run_action(self, path_name: str, label: str, fn: Callable[[str], None]) -> bool:
        self.signals.log_message.emit(f"[{path_name}] {label}")
        try:
            fn(path_name)
        except MatlabSessionCancelled as exc:
            self.signals.log_message.emit(f"[{path_name}] {exc}")
            self._record_diagnostic_incident(path_name, label, exc)
            return False
        except Exception as exc:
            self._handle_possible_matlab_session_loss(path_name, label, exc)
            self.signals.log_message.emit(f"[{path_name}] ERROR: {exc}")
            self._record_diagnostic_incident(path_name, label, exc)
            return False
        return True

    @staticmethod
    def _is_matlab_session_loss(exc: BaseException) -> bool:
        message = str(exc).lower()
        return any(
            marker in message
            for marker in (
                "unknown exception",
                "matlab session is not running",
                "matlab engine",
                "engine is not running",
                "engine has been disconnected",
                "connection to matlab",
            )
        )

    def _matlab_connection_error(self, path_name: str, exc: BaseException) -> str:
        runtime = self._runtimes.get(path_name)
        if runtime is not None and runtime.session_lost:
            return (
                "Connection to MATLAB session has been lost. "
                "Re-initiate the MATLAB connection in OptoGUI before continuing."
            )
        return str(exc)

    def _handle_possible_matlab_session_loss(
        self,
        path_name: str,
        operation: str,
        exc: BaseException,
    ) -> bool:
        if not self._is_matlab_session_loss(exc):
            return False
        runtime = self._runtimes.get(path_name)
        if runtime is None:
            return False
        message = (
            "Connection to MATLAB session has been lost while "
            f"{operation}: {exc}"
        )
        with runtime.lock:
            if runtime.session_lost:
                return True
            session = runtime.session
            runtime.session = None
            runtime.session_lost = True
            runtime.session_loss_message = message
            runtime.status = "MATLAB disconnected"
            runtime.launched = False
            runtime.prepared_photostim.reset()
        if session is not None:
            session.stop()
        self._cancel_software_trigger(path_name)
        self._cancel_waveform_monitor(path_name)
        self._stop_online_analysis_poller()
        with self._online_analysis.lock:
            self._online_analysis.last_error = message
            self._online_analysis.configured = False
        self.signals.path_status.emit(path_name, "MATLAB disconnected")
        self.signals.simple_status_message.emit(
            f"WARNING: MATLAB connection lost for {path_name}; BVGUI requests will fail until reconnected"
        )
        self.signals.log_message.emit(f"[{path_name}] {message}")
        self.signals.matlab_session_lost.emit(path_name, message)
        return True

    def _show_matlab_session_lost_prompt(self, path_name: str, message: str) -> None:
        if path_name in self._session_loss_prompt_boxes:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("MATLAB connection lost")
        box.setText(
            f"The MATLAB/ScanImage session for '{path_name}' is no longer available.\n\n"
            "BVGUI requests will receive an error until the connection is re-established.\n\n"
            "Attempt to re-initiate the MATLAB connection now?"
        )
        box.setInformativeText(message)
        yes_button = box.addButton("Re-initiate MATLAB", QMessageBox.ButtonRole.AcceptRole)
        no_button = box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        self._session_loss_prompt_boxes[path_name] = box

        def resolve(button: object) -> None:
            if button is yes_button:
                self._resolve_matlab_session_loss_prompt(path_name, True)
            elif button is no_button:
                self._resolve_matlab_session_loss_prompt(path_name, False)

        box.clicked.connect(resolve)
        box.open()

    def _resolve_matlab_session_loss_prompt(self, path_name: str, reconnect: bool) -> None:
        box = self._session_loss_prompt_boxes.pop(path_name, None)
        if box is not None:
            box.close()
            box.deleteLater()
        if not reconnect:
            self.signals.log_message.emit(
                f"[{path_name}] MATLAB reconnection deferred; BVGUI requests remain blocked"
            )
            return
        runtime = self._runtimes.get(path_name)
        if runtime is not None:
            runtime.status = "reconnecting"
            self.signals.path_status.emit(path_name, runtime.status)
        self._spawn_action(path_name, "Re-initiating MATLAB connection", self._launch_path)

    def start_config(self) -> None:
        if self.machine_config is None:
            QMessageBox.warning(self, "No config", "No ScanImage config is selected.")
            return

        def worker() -> None:
            assert self.machine_config is not None
            order = self.machine_config.launch_order
            for index, path_name in enumerate(order):
                if not self._run_action(path_name, f"Launching path: {path_name}", self._launch_path):
                    break
                if index < len(order) - 1 and self.machine_config.launch_delay_s > 0:
                    delay = self.machine_config.launch_delay_s
                    self.signals.log_message.emit(
                        f"[config] waiting {delay:.1f}s before launching {order[index + 1]}"
                    )
                    time.sleep(delay)

        threading.Thread(target=worker, daemon=True).start()

    def stop_config(self) -> None:
        if self.machine_config is None:
            return

        def worker() -> None:
            assert self.machine_config is not None
            for path_name in reversed(self.machine_config.launch_order):
                self._run_action(path_name, "stop path", self._stop_path)

        threading.Thread(target=worker, daemon=True).start()

    def import_patterns_for_photostim(self) -> None:
        if self.machine_config is None:
            return
        schema_path = self.schema_path_provider()
        if schema_path is None:
            self.signals.log_message.emit("Pattern import cancelled: no saved schema path available")
            return
        if not self.machine_config.photostim_path:
            self.signals.log_message.emit("Pattern import skipped: no photostim path configured")
            return
        path_name = self.machine_config.photostim_path
        self._spawn_action(path_name, "import patterns", lambda name: self._import_patterns(name, schema_path))

    def send_pattern_to_scanimage(self, pattern: Pattern) -> None:
        if self.machine_config is None:
            self.signals.log_message.emit("Send pattern skipped: no machine config loaded")
            return
        if not self.machine_config.photostim_path:
            self.signals.log_message.emit("Send pattern skipped: no photostim path configured")
            return
        path_name = self.machine_config.photostim_path
        pattern_payload = pattern.as_dict()
        self._spawn_action(
            path_name,
            f"send pattern {pattern.name}",
            lambda name, payload=pattern_payload: self._send_single_pattern_to_scanimage(name, payload),
        )

    def generate_diagnostic_photostim_grid(
        self,
        path_name: str,
        *,
        point_rows_um: list[list[float]],
        spiral_width_um: float,
        spiral_height_um: float,
        pause_duration_s: float,
        stim_duration_s: float,
        power_percent: float,
    ) -> None:
        if not path_name:
            self.signals.log_message.emit("Generate photostim grid skipped: no path selected")
            return
        payload_rows = [[float(row[0]), float(row[1]), float(row[2]), float(row[3])] for row in point_rows_um]
        self._spawn_action(
            path_name,
            "generate photostim grid",
            lambda name, rows=payload_rows: self._generate_diagnostic_photostim_grid(
                name,
                rows,
                float(spiral_width_um),
                float(spiral_height_um),
                float(pause_duration_s),
                float(stim_duration_s),
                float(power_percent),
            ),
        )

    def _ensure_session(self, path_name: str, *, allow_session_loss_reconnect: bool = False) -> PathRuntime:
        runtime = self._runtimes[path_name]
        with runtime.lock:
            if runtime.session is None and runtime.session_lost and not allow_session_loss_reconnect:
                raise MatlabSessionError(
                    "Connection to MATLAB session has been lost. "
                    "Re-initiate the MATLAB connection in OptoGUI before continuing."
                )
            if runtime.session is None:
                show_connect_dialog = not self.force_simulated_checkbox.isChecked()
                cancel_event = threading.Event()
                session = MatlabSession(
                    runtime.path_config,
                    force_simulated=self.force_simulated_checkbox.isChecked(),
                )
                try:
                    if show_connect_dialog:
                        self.signals.show_connecting_dialog.emit(
                            path_name,
                            runtime.path_config.config_name,
                            cancel_event,
                        )
                    session.start(
                        startup_command=self._build_launch_startup_command(runtime.path_config),
                        status_callback=(
                            lambda message, current_path=path_name: self._report_startup_status(
                                current_path, message
                            )
                        )
                        if show_connect_dialog
                        else None,
                        cancel_event=cancel_event if show_connect_dialog else None,
                    )
                except Exception:
                    runtime.session = None
                    raise
                finally:
                    if show_connect_dialog:
                        self.signals.hide_connecting_dialog.emit(path_name)
                runtime.session = session
                runtime.session_lost = False
                runtime.session_loss_message = ""
                if session.simulated:
                    runtime.status = "simulated"
                elif session.attached:
                    runtime.status = "reconnected"
                else:
                    runtime.status = "ready"
                runtime.launched = True
                self.signals.path_status.emit(path_name, runtime.status)
                if session.simulated:
                    mode = "forced simulated mode" if self.force_simulated_checkbox.isChecked() else "simulated mode"
                    self.signals.log_message.emit(f"[{path_name}] MATLAB session started in {mode}")
                elif session.attached:
                    self.signals.log_message.emit(
                        f"[{path_name}] reconnected to existing MATLAB session '{runtime.path_config.engine_name}'"
                    )
                else:
                    self.signals.log_message.emit(f"[{path_name}] MATLAB session started")
        if runtime.path_config.listener_auto_start:
            self._start_listener(path_name)
        return runtime

    def _report_startup_status(self, path_name: str, message: str) -> None:
        """Show the current MATLAB startup stage and retain it in the GUI log."""
        self.signals.update_connecting_dialog.emit(path_name, message)
        self.signals.log_message.emit(f"[{path_name}] startup: {message}")

    def _build_launch_startup_command(self, path_config: PathConfig) -> str:
        safe_path_name = "".join(
            character if character.isalnum() else "_"
            for character in path_config.name
        )
        diary_filename = f"2p_opto_tools_{safe_path_name}_matlab_diary.log"
        diary_filename_expr = matlab_string(diary_filename)
        return "; ".join(
            [
                f"addpath(genpath({matlab_string(str(path_config.repo_matlab_path))}))",
                f"cd({matlab_string(str(path_config.directory))})",
                f"matlabDiaryPath = fullfile(tempdir, {diary_filename_expr})",
                "diary(matlabDiaryPath)",
                "fprintf('MATLAB_DIARY_PATH:%s\\n', matlabDiaryPath)",
                "run('launch.m')",
            ]
        )

    def _launch_path(self, path_name: str) -> None:
        self._ensure_session(path_name, allow_session_loss_reconnect=True)
        try:
            self._configure_online_analysis_if_possible()
        except Exception as exc:
            self.signals.log_message.emit(f"[online analysis] launch hook warning: {exc}")

    def _restart_path(self, path_name):
        runtime = self._ensure_session(path_name, allow_session_loss_reconnect=True)
        if runtime.path_config.workspace_transport != "udp":
            raise MatlabSessionError("Restart MATLAB is available for UDP workspace configurations")
        with runtime.lock:
            runtime.status = "restarting"
            self.signals.path_status.emit(path_name, runtime.status)
            if not runtime.session.simulated:
                forced = runtime.session.exit_and_wait()
                if forced:
                    self.signals.log_message.emit(f"[{path_name}] MATLAB desktop required forced exit after raster tasks were shut down")
            runtime.session.stop()
            runtime.session = None
            runtime.launched = False
        self._stop_listener(path_name)
        self._launch_path(path_name)

    def _stop_path(self, path_name: str) -> None:
        runtime = self._runtimes[path_name]
        self._cancel_software_trigger(path_name)
        self._cancel_waveform_monitor(path_name)
        self._stop_listener(path_name)
        try:
            if path_name == self._online_analysis.imaging_path:
                self._finalize_online_analysis_export("imaging_path_shutdown")
                self._restore_online_analysis(clear_runtime=False)
        except Exception as exc:
            self.signals.log_message.emit(f"[online analysis] stop hook warning: {exc}")
        with runtime.lock:
            if runtime.session is not None:
                if runtime.path_config.raster_enabled and not runtime.session.simulated:
                    runtime.session.eval(raster_command("shutdown"), timeout_s=runtime.path_config.command_timeout_s)
                runtime.session.stop()
                runtime.session = None
            runtime.session_lost = False
            runtime.session_loss_message = ""
            runtime.status = "stopped"
            runtime.launched = False
            runtime.last_context = None
            self.signals.path_status.emit(path_name, runtime.status)
            self.signals.log_message.emit(f"[{path_name}] MATLAB path disconnected")

    def _focus_path(self, path_name: str) -> None:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                "\n".join([build_global_preamble(runtime.path_config), runtime.path_config.focus_command]),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "focus"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)

    def _current_exp_id(self) -> str:
        return self._last_exp_id.strip()

    def _acquire_path_from_ui(self, path_name: str) -> None:
        exp_id = self._current_exp_id()
        if not exp_id:
            raise ValueError("Exp ID is required for acquisition")
        self._start_acquisition(path_name, exp_id)

    def _start_acquisition(self, path_name: str, exp_id: str, *, enable_logging: bool = False) -> None:
        runtime = self._ensure_session(path_name)
        context = build_experiment_context(runtime.path_config, exp_id)
        self._last_exp_id = exp_id
        self.signals.simple_status_message.emit(
            f"Starting experiment {exp_id} on ScanImage {path_name}"
        )
        with runtime.lock:
            assert runtime.session is not None
            config = runtime.path_config
            command = build_run_script_command(config, "start_script.m", context_to_matlab_variables(context))
            if enable_logging:
                hsi = config.hsi_variable
                channels = f"{hsi}.hChannels"
                logging_setup = (
                    f"global {hsi};\n"
                    f"assert(strcmpi({hsi}.acqState,'idle'),'ScanImage must be idle before enabling Grab logging.');\n"
                    f"if isempty({channels}.channelSave),\n"
                    f"    assert(~isempty({channels}.channelDisplay),'Select a ScanImage channel to save.');\n"
                    f"    {channels}.channelSave = {channels}.channelDisplay;\n"
                    "end\n"
                    f"if ~{channels}.loggingEnable, {channels}.loggingEnable = true; end\n"
                    "disp('ScanImage Grab logging enabled');"
                )
                # UDP starts Grab separately. Engine paths can start it in the script.
                if config.workspace_transport == "udp":
                    command = f"{command}\n{logging_setup}"
                else:
                    command = f"{logging_setup}\n{command}"
            lines = runtime.session.eval(
                command, timeout_s=config.command_timeout_s,
            )
            if runtime.path_config.workspace_transport == "udp":
                self._emit_lines(path_name, lines)
                lines = []
                runtime.session.queue_grab(
                    status_callback=lambda message: self._emit_lines(path_name, [message]))
            runtime.last_context = context
            runtime.status = "acquiring"
            self.signals.path_status.emit(path_name, runtime.status)
            self.signals.simple_status_message.emit(
                f"ScanImage {path_name} grab started"
            )
            self._emit_lines(path_name, lines)

    def _stop_acquisition(self, path_name: str) -> None:
        runtime = self._ensure_session(path_name)
        self._wait_for_trial_completion_before_stop(path_name)
        self._cancel_software_trigger(path_name)
        self._cancel_waveform_monitor(path_name)
        context_vars = (
            context_to_matlab_variables(runtime.last_context)
            if runtime.last_context is not None
            else None
        )
        try:
            with runtime.lock:
                assert runtime.session is not None
                self.signals.log_message.emit(f"[{path_name}] STOP: cleaning up trial waveform task")
                try:
                    waveform_lines = runtime.session.eval(
                        build_stop_trial_waveform_command(runtime.path_config),
                        timeout_s=runtime.path_config.command_timeout_s,
                    )
                    self._emit_lines(path_name, waveform_lines)
                    self.signals.log_message.emit(f"[{path_name}] STOP: trial waveform cleanup returned")
                except Exception as exc:
                    self.signals.log_message.emit(f"[{path_name}] STOP: trial waveform cleanup failed: {exc}")
                self.signals.log_message.emit(f"[{path_name}] STOP: running stop_script.m")
                lines = runtime.session.eval(
                    build_run_script_command(runtime.path_config, "stop_script.m", context_vars),
                    timeout_s=runtime.path_config.command_timeout_s,
                )
                runtime.status = "ready"
                self.signals.path_status.emit(path_name, runtime.status)
                self.signals.simple_status_message.emit(
                    f"ScanImage {path_name} grab stopped"
                )
                self._emit_lines(path_name, lines)
                self.signals.log_message.emit(f"[{path_name}] STOP: stop_script.m returned")
        finally:
            if path_name == self._online_analysis.imaging_path:
                self._finalize_online_analysis_export("acquisition_stopped")

    def _wait_for_trial_completion_before_stop(self, path_name: str) -> None:
        """Do not tear down ScanImage while the current photostim trial is active."""
        runtime = self._ensure_session(path_name)
        prep_state = runtime.prepared_photostim
        monitor = runtime.waveform_monitor_thread
        if monitor is not None and monitor.is_alive() and monitor is not threading.current_thread():
            wait_timeout_s = max(
                35.0,
                float(prep_state.waveform_expected_done_time_s or 0.0) + 5.0,
            )
            self.signals.simple_status_message.emit(
                f"Waiting for photostim trial to complete before stopping {path_name}"
            )
            self.signals.log_message.emit(
                f"[{path_name}] STOP: waiting for active trial monitor, timeout={wait_timeout_s:.1f}s"
            )
            monitor.join(timeout=wait_timeout_s)
            if monitor.is_alive():
                raise RuntimeError(
                    f"Photostim trial did not complete within {wait_timeout_s:.1f}s; "
                    "acquisition was not stopped."
                )
            self.signals.log_message.emit(
                f"[{path_name}] STOP: active trial monitor completed"
            )
            return

        if prep_state.remaining_expected_triggers is None:
            return

        self.signals.simple_status_message.emit(
            f"Waiting for photostim trial to complete before stopping {path_name}"
        )
        self.signals.log_message.emit(
            f"[{path_name}] STOP: pending trial detected; running completion check before stop"
        )
        mismatch = self._finalize_pending_photostim_check(
            path_name,
            "STOP trial completion check",
        )
        if mismatch is not None:
            raise RuntimeError(
                f"Photostim trial did not complete cleanly ({mismatch}); acquisition was not stopped."
            )
        self.signals.log_message.emit(
            f"[{path_name}] STOP: pending photostim trial completed"
        )

    def _open_test_slm_dialog(self, path_name: str) -> None:
        dialog = TestSlmDialog(
            lambda patterns: self._spawn_action(
                path_name,
                "test slm",
                lambda name: self._test_photostim_api(name, patterns),
            ),
            self,
        )
        dialog.exec()

    def _run_test_stim_waveform(self) -> None:
        if self.machine_config is None or not self.machine_config.photostim_path:
            self.signals.log_message.emit("Test stim waveform skipped: no photostim path configured")
            return
        path_name = self.machine_config.photostim_path
        dialog = StimWaveformTestDialog(
            path_name,
            lambda: self._get_waveform_test_preview(path_name),
            lambda frequency_hz, duty_cycle, duration_s: self._spawn_action(
                path_name,
                "test stim waveform",
                lambda name: self._test_stim_waveform_configured(name, frequency_hz, duty_cycle, duration_s),
            ),
            self.signals.waveform_test_result,
            "Stimulate",
            True,
            self,
        )
        dialog.exec()

    def _run_test_stim_waveform_external(self) -> None:
        if self.machine_config is None or not self.machine_config.photostim_path:
            self.signals.log_message.emit("Test stim waveform ext skipped: no photostim path configured")
            return
        path_name = self.machine_config.photostim_path
        dialog = StimWaveformTestDialog(
            path_name,
            lambda: self._get_waveform_test_preview(path_name),
            lambda frequency_hz, duty_cycle, duration_s: self._spawn_action(
                path_name,
                "test stim waveform external start",
                lambda name: self._test_stim_waveform_external_configured(name, frequency_hz, duty_cycle, duration_s),
            ),
            self.signals.waveform_test_result,
            "Arm External",
            False,
            self,
        )
        dialog.exec()

    def _test_photostim_api(self, path_name: str, patterns: list[dict[str, object]] | None = None) -> None:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_test_photostim_command(runtime.path_config, patterns),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "photostim test"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)

    def _inspect_photostim_api(self, path_name: str) -> None:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_inspect_photostim_command(runtime.path_config),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "photostim inspect"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)

    def _test_stim_waveform(self, path_name: str) -> None:
        self._test_stim_waveform_configured(path_name, 10.0, 0.1, 0.5)

    def _test_stim_waveform_configured(
        self,
        path_name: str,
        frequency_hz: float,
        duty_cycle: float,
        duration_s: float,
    ) -> None:
        runtime = self._ensure_session(path_name)
        _, before_position, _, _, _ = self._query_photostim_sequence_state(path_name)
        pulse_count = max(1, int(round(frequency_hz * duration_s)))
        pulse_times_s = [((idx + 1) / frequency_hz) for idx in range(pulse_count)]
        pulse_width_s = duty_cycle / frequency_hz
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_test_stim_waveform_command(runtime.path_config, pulse_times_s, pulse_width_s),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "stim waveform test"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)
        time.sleep((max(pulse_times_s) if pulse_times_s else 0.0) + pulse_width_s + 2.0)
        _, after_position, _, _, _ = self._query_photostim_sequence_state(path_name)
        before_value = 0 if before_position is None else before_position
        after_value = 0 if after_position is None else after_position
        delta = self._sequence_position_delta(before_position, after_position)
        self.signals.waveform_test_result.emit(path_name, before_value, after_value, delta)

    def _test_stim_waveform_external(self, path_name: str) -> None:
        self._test_stim_waveform_external_configured(path_name, 10.0, 0.1, 0.5)

    def _test_stim_waveform_external_configured(
        self,
        path_name: str,
        frequency_hz: float,
        duty_cycle: float,
        duration_s: float,
    ) -> None:
        runtime = self._ensure_session(path_name)
        _, position_before, _, completed_before, _ = self._query_photostim_sequence_state(path_name)
        pulse_count = max(1, int(round(frequency_hz * duration_s)))
        pulse_times_s = [((idx + 1) / frequency_hz) for idx in range(pulse_count)]
        pulse_width_s = duty_cycle / frequency_hz
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_test_stim_waveform_external_start_command_configurable(
                    runtime.path_config, pulse_times_s, pulse_width_s
                ),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "stim waveform ext test"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)
        self.signals.log_message.emit(
            f"[{path_name}] Pulse external trial trigger input {runtime.path_config.trial_waveform_start_trigger_port} now"
        )
        self._start_test_waveform_external_monitor(
            path_name,
            position_before=position_before,
            completed_before=completed_before,
            expected_duration_s=(max(pulse_times_s) if pulse_times_s else 0.0) + pulse_width_s + 0.1,
        )

    def _import_patterns(self, path_name: str, schema_path: Path) -> None:
        self._import_pattern_subset(path_name, schema_path, None)

    def _send_single_pattern_to_scanimage(self, path_name: str, pattern_payload: dict[str, object]) -> None:
        pattern_name = str(pattern_payload.get("name", "")).strip()
        if not pattern_name:
            raise ValueError("Pattern name cannot be empty.")
        cells = pattern_payload.get("cells")
        if not isinstance(cells, list) or not cells:
            raise ValueError(f"Pattern '{pattern_name}' must contain at least one cell.")
        runtime = self._ensure_session(path_name)
        self._clear_online_analysis_integration_rois("send_pattern_to_scanimage")
        schema_payload = {
            "version": 1,
            "project": "manual_send",
            "patterns": {
                pattern_name: pattern_payload,
            },
            "sequences": {
                "S1": {
                    "name": "S1",
                    "notes": "Generated by Send Pattern to ScanImage",
                    "steps": [
                        {
                            "pattern": pattern_name,
                            "start_s": 0.0,
                            "end_s": float(pattern_payload.get("duration_s", 0.0)),
                        }
                    ],
                }
            },
        }
        schema_json_path = runtime.path_config.directory / "_opto_single_pattern_payload.json"
        schema_json_path.write_text(json.dumps(schema_payload, separators=(",", ":")))
        pattern_duration_s = max(float(pattern_payload.get("duration_s", 0.0) or 0.0), 0.001)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_schema_payload_load_command(runtime.path_config, schema_json_path=schema_json_path),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            self._emit_lines(path_name, lines)
            lines = runtime.session.eval(
                build_prepare_schema_photostim_command(
                    runtime.path_config,
                    0,
                    [0],
                    configure_sequence=True,
                    start_photostim=True,
                    pre_stim_pause_duration=0.0,
                    blank_duration=0.1,
                    block_duration=pattern_duration_s,
                    prefix_blank_to_sequence=False,
                    embed_blank_and_park_in_stim_group=False,
                    single_epoch_pattern=True,
                    num_sequences=float("inf"),
                ),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "pattern sent"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)
            runtime.prepared_photostim.reset()
            runtime.prepared_photostim.schema_name = "__single_pattern__"
            runtime.prepared_photostim.prepared_seq_nums = [0]
            runtime.prepared_photostim.prepared_sequence_names = ["S1"]
            runtime.prepared_photostim.imported_pattern_names = [pattern_name]
            self.signals.log_message.emit(
                f"[{path_name}] started single test pattern '{pattern_name}' as a single active SLM epoch"
            )

    def _generate_diagnostic_photostim_grid(
        self,
        path_name: str,
        point_rows_um: list[list[float]],
        spiral_width_um: float,
        spiral_height_um: float,
        pause_duration_s: float,
        stim_duration_s: float,
        power_percent: float,
    ) -> None:
        runtime = self._ensure_session(path_name)
        self._cancel_software_trigger(path_name)
        self._cancel_waveform_monitor(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_generate_photostim_grid_command(
                    runtime.path_config,
                    point_rows_um=point_rows_um,
                    spiral_width_um=spiral_width_um,
                    spiral_height_um=spiral_height_um,
                    pause_duration_s=pause_duration_s,
                    stim_duration_s=stim_duration_s,
                    power_percent=power_percent,
                ),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "photostim grid"
            runtime.prepared_photostim.reset()
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)
            self.signals.log_message.emit(
                f"[{path_name}] generated diagnostic photostim grid with {len(point_rows_um)} point(s)"
            )

    def _import_pattern_subset(
        self,
        path_name: str,
        schema_path: Path,
        pattern_names: list[str] | None,
        prepare_sequence: bool = False,
        start_photostim: bool = False,
        prepared_seq_num: int | None = None,
        prepared_trial_seq_nums: list[int] | None = None,
    ) -> None:
        import_started = time.perf_counter()
        self.signals.log_message.emit(
            f"[{path_name}] TIMING per-trial import begin: prepare_sequence={prepare_sequence} "
            f"start_photostim={start_photostim}"
        )
        if prepare_sequence or start_photostim:
            schema_load_started = time.perf_counter()
            project = load_schema(schema_path)
            required_seq_nums = []
            if prepared_seq_num is not None:
                required_seq_nums.append(int(prepared_seq_num))
            required_seq_nums.extend(int(value) for value in (prepared_trial_seq_nums or []))
            self._validate_schema_for_photostim(project, required_seq_nums)
            self.signals.log_message.emit(
                f"[{path_name}] TIMING Python schema load/validation: "
                f"{time.perf_counter() - schema_load_started:.3f}s"
            )
        runtime = self._ensure_session(path_name)
        schema_json_path: Path | None = None
        if prepare_sequence or start_photostim:
            payload_started = time.perf_counter()
            schema_payload = yaml.safe_load(schema_path.read_text()) or {}
            schema_json_path = runtime.path_config.directory / "_opto_schema_payload.json"
            schema_json_path.write_text(json.dumps(schema_payload, separators=(",", ":")))
            self.signals.log_message.emit(
                f"[{path_name}] TIMING schema payload read/write: "
                f"{time.perf_counter() - payload_started:.3f}s path={schema_json_path}"
            )
        with runtime.lock:
            assert runtime.session is not None
            if prepare_sequence or start_photostim:
                assert schema_json_path is not None
                payload_command_started = time.perf_counter()
                self.signals.log_message.emit(
                    f"[{path_name}] TIMING MATLAB payload-load begin"
                )
                lines = runtime.session.eval(
                    build_schema_payload_load_command(runtime.path_config, schema_json_path=schema_json_path),
                    timeout_s=runtime.path_config.command_timeout_s,
                )
                self.signals.log_message.emit(
                    f"[{path_name}] TIMING MATLAB payload-load end: "
                    f"{time.perf_counter() - payload_command_started:.3f}s"
                )
                self._emit_lines(path_name, lines)
                prepare_command_started = time.perf_counter()
                self.signals.log_message.emit(
                    f"[{path_name}] TIMING MATLAB photostim-prepare begin"
                )
                lines = runtime.session.eval(
                    build_prepare_schema_photostim_command(
                        runtime.path_config,
                        0 if prepared_seq_num is None else int(prepared_seq_num),
                        [] if prepared_trial_seq_nums is None else list(prepared_trial_seq_nums),
                    ),
                    timeout_s=runtime.path_config.command_timeout_s,
                )
                self.signals.log_message.emit(
                    f"[{path_name}] TIMING MATLAB photostim-prepare end: "
                    f"{time.perf_counter() - prepare_command_started:.3f}s"
                )
            else:
                lines = runtime.session.eval(
                    build_import_command(
                        schema_path,
                        runtime.path_config,
                        pattern_names=pattern_names,
                        prepare_sequence=prepare_sequence,
                        start_photostim=start_photostim,
                        schema_json_path=schema_json_path,
                    ),
                    timeout_s=runtime.path_config.command_timeout_s,
                )
            runtime.status = "photostim ready" if start_photostim else "patterns imported"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)
        self.signals.log_message.emit(
            f"[{path_name}] TIMING per-trial import total: "
            f"{time.perf_counter() - import_started:.3f}s"
        )
        if schema_json_path is not None:
            try:
                schema_json_path.unlink(missing_ok=True)
            except Exception:
                pass

    def _sequence_pattern_name_sets(self, project) -> dict[int, set[str]]:
        sequence_patterns: dict[int, set[str]] = {}
        for seq_num, sequence_name in enumerate(project.sequences.keys()):
            sequence = project.sequences[sequence_name]
            pattern_names: set[str] = set()
            for step in sequence.steps:
                if step.pattern not in project.patterns:
                    raise ValueError(f"Sequence '{sequence_name}' references unknown pattern '{step.pattern}'")
                pattern_names.add(step.pattern)
            sequence_patterns[seq_num] = pattern_names
        return sequence_patterns

    def _sequence_unique_cell_count(self, project, seq_num: int) -> int:
        sequence_name = list(project.sequences.keys())[seq_num]
        sequence = project.sequences[sequence_name]
        unique_cells: set[tuple[object, ...]] = set()
        for step in sequence.steps:
            pattern = project.patterns[step.pattern]
            for cell in pattern.cells:
                if cell.origin_processed_cell_id is not None:
                    key = ("proc", int(cell.origin_processed_cell_id))
                else:
                    key = ("xyz", round(float(cell.x), 6), round(float(cell.y), 6), round(float(cell.z), 6))
                unique_cells.add(key)
        return len(unique_cells)

    def _sequence_expected_duration_s(self, project, seq_num: int) -> float:
        sequence_name = list(project.sequences.keys())[seq_num]
        sequence = project.sequences[sequence_name]
        return max(
            (float(step.start_s) + float(project.patterns[step.pattern].duration_s) for step in sequence.steps),
            default=0.0,
        )

    def _validate_schema_for_photostim(self, project, required_seq_nums: list[int]) -> None:
        errors = project.validate()
        sequence_names = list(project.sequences.keys())
        if not sequence_names:
            errors.insert(0, "Schema does not contain any sequences.")
        for seq_num in required_seq_nums:
            if seq_num < 0 or seq_num >= len(sequence_names):
                errors.append(
                    f"Requested seq_num {seq_num} is out of range for {len(sequence_names)} sequence(s)."
                )
        if errors:
            detail = "\n".join(f"- {error}" for error in errors)
            raise ValueError(f"Schema photostim preflight failed:\n{detail}")

    def _build_phase_mask_batch_plan(
        self,
        project,
        planned_trial_seq_nums: list[int | None],
        start_index: int,
        batch_size: int,
        batch_index: int,
    ) -> PhaseMaskBatchPlan | None:
        if batch_size < 1:
            batch_size = 1
        sequence_names = list(project.sequences.keys())
        schema_pattern_names = list(project.patterns.keys())
        sequence_patterns = self._sequence_pattern_name_sets(project)
        used_pattern_names: set[str] = set()
        opto_trial_indices: list[int] = []
        trial_seq_nums: list[int] = []
        stop_index: int | None = None

        for trial_index in range(max(0, start_index), len(planned_trial_seq_nums)):
            seq_num = planned_trial_seq_nums[trial_index]
            if seq_num is None:
                continue
            if seq_num < 0 or seq_num >= len(sequence_names):
                raise IndexError(f"seq_num {seq_num} is out of range for {len(sequence_names)} sequence(s)")
            next_pattern_names = used_pattern_names | sequence_patterns[seq_num]
            if len(next_pattern_names) > batch_size:
                if not opto_trial_indices:
                    raise ValueError(
                        f"Trial {trial_index} sequence '{sequence_names[seq_num]}' requires "
                        f"{len(sequence_patterns[seq_num])} unique pattern(s), exceeding phase mask batch size {batch_size}."
                    )
                break
            used_pattern_names = next_pattern_names
            opto_trial_indices.append(trial_index)
            trial_seq_nums.append(seq_num)
            stop_index = trial_index

        if not opto_trial_indices or stop_index is None:
            return None

        seq_nums = list(dict.fromkeys(trial_seq_nums))
        prepared_sequence_names = [sequence_names[seq_num] for seq_num in seq_nums]
        pattern_names = [name for name in schema_pattern_names if name in used_pattern_names]
        pattern_to_schema_index = {
            name: index + 1 for index, name in enumerate(schema_pattern_names) if name in used_pattern_names
        }
        return PhaseMaskBatchPlan(
            batch_index=batch_index,
            start_index=max(0, start_index),
            stop_index=stop_index,
            opto_trial_indices=opto_trial_indices,
            trial_seq_nums=trial_seq_nums,
            seq_nums=seq_nums,
            sequence_names=prepared_sequence_names,
            pattern_names=pattern_names,
            pattern_to_schema_index=pattern_to_schema_index,
        )

    def _log_phase_mask_batch_plan(self, path_name: str, plan: PhaseMaskBatchPlan, batch_size: int) -> None:
        trial_count = plan.stop_index - plan.start_index + 1
        self.signals.log_message.emit(
            f"[{path_name}] phase-mask batch {plan.batch_index}: trials {plan.start_index}-{plan.stop_index} "
            f"({trial_count} trial(s), {len(plan.opto_trial_indices)} opto trial(s)) uses "
            f"{len(plan.pattern_names)}/{batch_size} unique pattern mask(s)"
        )
        self.signals.log_message.emit(
            f"[{path_name}] phase-mask batch {plan.batch_index}: seq_nums={plan.seq_nums} "
            f"patterns={plan.pattern_names}"
        )

    def _sequence_group_mappings(
        self,
        runtime: PathRuntime,
        project,
        sequence_names: list[str],
    ) -> tuple[dict[str, int], dict[str, list[int]]]:
        sequence_to_stimulus_group: dict[str, int] = {}
        sequence_to_stimulus_groups: dict[str, list[int]] = {}
        next_group_num = 3
        photostim_block_duration_s = runtime.path_config.sequence_block_duration_s
        for sequence_name in sequence_names:
            sequence = project.sequences[sequence_name]
            sequence_end_s = 0.0
            for step in sequence.steps:
                pattern = project.patterns[step.pattern]
                sequence_end_s = max(sequence_end_s, float(step.start_s) + float(pattern.duration_s))
            block_group_count = max(1, int(math.ceil(sequence_end_s / photostim_block_duration_s)))
            if runtime.path_config.warmup_first_mask:
                next_group_num += 1
            step_groups = list(range(next_group_num, next_group_num + block_group_count))
            sequence_to_stimulus_groups[sequence_name] = step_groups
            sequence_to_stimulus_group[sequence_name] = step_groups[0]
            next_group_num += block_group_count
        return sequence_to_stimulus_group, sequence_to_stimulus_groups

    def _clear_pending_photostim_trial_state(self, prep_state: PreparedPhotostimState) -> None:
        prep_state.triggered_seq_num = None
        prep_state.triggered_sequence_name = ""
        prep_state.triggered_stimulus_groups = []
        prep_state.triggered_insert_position = None
        prep_state.triggered_idle_position = None
        prep_state.remaining_expected_triggers = None
        prep_state.ready_sequence_position = None
        prep_state.ready_completed_sequences = None
        prep_state.waveform_expected_done_time_s = None

    def _apply_phase_mask_batch_success(
        self,
        path_name: str,
        project,
        plan: PhaseMaskBatchPlan,
    ) -> None:
        runtime = self._runtimes[path_name]
        prep_state = runtime.prepared_photostim
        prep_state.prepared_seq_nums = list(plan.seq_nums)
        prep_state.prepared_sequence_names = list(plan.sequence_names)
        prep_state.imported_pattern_names = list(plan.pattern_names)
        prep_state.pattern_to_schema_index = dict(plan.pattern_to_schema_index)
        prep_state.sequence_to_stimulus_group, prep_state.sequence_to_stimulus_groups = self._sequence_group_mappings(
            runtime,
            project,
            plan.sequence_names,
        )
        prep_state.phase_mask_batch_status = "ready"
        prep_state.phase_mask_batch_error = ""
        prep_state.phase_mask_batch_index = plan.batch_index
        prep_state.prepared_trial_start_index = plan.start_index
        prep_state.prepared_trial_stop_index = plan.stop_index
        prep_state.prepared_opto_trial_indices = list(plan.opto_trial_indices)
        prep_state.phase_mask_batch_pattern_names = list(plan.pattern_names)
        self._clear_pending_photostim_trial_state(prep_state)
        self.signals.log_message.emit(
            f"[{path_name}] phase-mask batch {plan.batch_index} ready: "
            f"prepared {len(plan.pattern_names)} unique pattern mask(s) for "
            f"{len(plan.opto_trial_indices)} opto trial(s)"
        )

    def _prepare_phase_mask_batch(
        self,
        path_name: str,
        schema_path: Path,
        project,
        plan: PhaseMaskBatchPlan,
    ) -> None:
        self._import_pattern_subset(
            path_name,
            schema_path,
            plan.pattern_names,
            prepare_sequence=True,
            start_photostim=True,
            prepared_seq_num=plan.seq_nums[0],
            prepared_trial_seq_nums=plan.trial_seq_nums,
        )
        self._apply_phase_mask_batch_success(path_name, project, plan)
        self.signals.log_message.emit(
            f"[{path_name}] prepared sequence block stimulus groups for {len(plan.sequence_names)} sequence(s)"
        )

    def _find_next_opto_trial_index(
        self,
        planned_trial_seq_nums: list[int | None],
        start_index: int,
    ) -> int | None:
        for trial_index in range(max(0, start_index), len(planned_trial_seq_nums)):
            if planned_trial_seq_nums[trial_index] is not None:
                return trial_index
        return None

    def _start_next_phase_mask_batch_if_needed(self, path_name: str, current_trial_index: int | None) -> bool:
        runtime = self._runtimes[path_name]
        prep_state = runtime.prepared_photostim
        if prep_state.phase_mask_batch_status == "preparing":
            return True
        if prep_state.phase_mask_batch_status == "error":
            return False
        if current_trial_index is None or not prep_state.prepared_opto_trial_indices:
            return False
        if current_trial_index != max(prep_state.prepared_opto_trial_indices):
            return False
        if prep_state.prepared_trial_stop_index is None:
            return False

        next_start_index = prep_state.prepared_trial_stop_index + 1
        next_opto_index = self._find_next_opto_trial_index(prep_state.planned_trial_seq_nums, next_start_index)
        if next_opto_index is None:
            self.signals.log_message.emit(
                f"[{path_name}] phase-mask batch {prep_state.phase_mask_batch_index}: no later opto trials require masks"
            )
            return False

        schema_path = prep_state.schema_path
        if schema_path is None:
            prep_state.phase_mask_batch_status = "error"
            prep_state.phase_mask_batch_error = "No prepared schema path is available for next phase-mask batch."
            return False
        project = load_schema(schema_path)
        next_plan = self._build_phase_mask_batch_plan(
            project,
            prep_state.planned_trial_seq_nums,
            start_index=next_start_index,
            batch_size=prep_state.phase_mask_batch_size,
            batch_index=prep_state.phase_mask_batch_index + 1,
        )
        if next_plan is None:
            self.signals.log_message.emit(
                f"[{path_name}] phase-mask batch {prep_state.phase_mask_batch_index}: no next batch is needed"
            )
            return False

        prep_state.phase_mask_batch_status = "preparing"
        prep_state.phase_mask_batch_error = ""
        self._log_phase_mask_batch_plan(path_name, next_plan, prep_state.phase_mask_batch_size)
        self.signals.log_message.emit(
            f"[{path_name}] phase-mask batch boundary reached after trial {current_trial_index}; "
            f"preparing batch {next_plan.batch_index}"
        )

        def worker() -> None:
            try:
                self._prepare_phase_mask_batch(path_name, schema_path, project, next_plan)
            except Exception as exc:
                prep_state.phase_mask_batch_status = "error"
                prep_state.phase_mask_batch_error = str(exc)
                self.signals.log_message.emit(
                    f"[{path_name}] ERROR: phase-mask batch {next_plan.batch_index} preparation failed: {exc}"
                )

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _emit_lines(self, path_name: str, lines: list[str]) -> None:
        if not lines:
            self.signals.log_message.emit(f"[{path_name}] command completed")
            return
        for line in lines:
            cleaned = line.strip()
            if cleaned:
                self.signals.log_message.emit(f"[{path_name}] {cleaned}")

    def _append_log(self, message: str) -> None:
        line = f"{self._timestamp()} {message}"
        category = self._categorize_debug_message(message)
        is_error = "ERROR:" in message
        self._debug_history.append((line, category, is_error))
        if not self._should_show_debug_category(category):
            return
        if is_error:
            cursor = self.log_text.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertHtml(f"<span style='color:#b91c1c;'>{html.escape(line)}</span><br>")
            self.log_text.setTextCursor(cursor)
        else:
            self.log_text.append(line)
        scrollbar = self.log_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _initialize_diagnostic_log(self) -> Path | None:
        if sys.platform.startswith("win"):
            preferred_dir = Path("C:/temp")
        else:
            preferred_dir = Path(tempfile.gettempdir())
        preferred_path = preferred_dir / "2p_opto_tools_operations.log"
        try:
            preferred_dir.mkdir(parents=True, exist_ok=True)
            path = preferred_path
        except OSError:
            fallback_dir = Path(tempfile.gettempdir()) / "2p_opto_tools"
            try:
                fallback_dir.mkdir(parents=True, exist_ok=True)
                path = fallback_dir / "2p_opto_tools_operations.log"
            except OSError:
                return None
        self._write_diagnostic_log(
            path,
            f"=== GUI diagnostic logging started pid={os.getpid()} cwd={Path.cwd()} ===",
        )
        return path

    def _initialize_resource_log(self) -> Path | None:
        if sys.platform.startswith("win"):
            preferred_dir = Path("C:/temp")
        else:
            preferred_dir = Path(tempfile.gettempdir())
        preferred_path = preferred_dir / "2p_opto_tools_resources.log"
        try:
            preferred_dir.mkdir(parents=True, exist_ok=True)
            path = preferred_path
        except OSError:
            fallback_dir = Path(tempfile.gettempdir()) / "2p_opto_tools"
            try:
                fallback_dir.mkdir(parents=True, exist_ok=True)
                path = fallback_dir / "2p_opto_tools_resources.log"
            except OSError:
                return None
        self._write_resource_log(
            path,
            f"=== resource monitoring started pid={os.getpid()} interval_s={RESOURCE_SAMPLE_INTERVAL_S:.1f} ===",
        )
        return path

    def _write_resource_log(self, path: Path | None, message: str) -> None:
        if path is None:
            return
        timestamp = datetime.now().isoformat(timespec="milliseconds")
        line = f"{timestamp} {message}\n"
        try:
            with self._resource_log_lock:
                if path.exists() and path.stat().st_size + len(line.encode("utf-8")) >= RESOURCE_LOG_MAX_BYTES:
                    rotation_stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                    archived_path = path.with_name(
                        f"{path.stem}_{rotation_stamp}{path.suffix}"
                    )
                    path.replace(archived_path)
                    with path.open("w", encoding="utf-8") as handle:
                        handle.write(
                            f"{timestamp} === resource log rotated from {archived_path.name} at 10 MB ===\n"
                        )
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
                    handle.flush()
        except OSError:
            # Resource logging must never interfere with GUI or acquisition.
            return

    def _stop_resource_monitor(self) -> None:
        stop_event = getattr(self, "_resource_monitor_stop", None)
        thread = getattr(self, "_resource_monitor_thread", None)
        if stop_event is None:
            return
        stop_event.set()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def _resource_monitor_worker(self) -> None:
        while not self._resource_monitor_stop.is_set():
            sample = self._read_resource_sample()
            if sample is not None:
                self._write_resource_log(self._resource_log_path, sample)
            if self._resource_monitor_stop.wait(RESOURCE_SAMPLE_INTERVAL_S):
                break

    def _read_resource_sample(self) -> str | None:
        if not sys.platform.startswith("win"):
            return f"resource_status=unsupported_platform platform={sys.platform}"

        try:
            memory_status = _WindowsMemoryStatus()
            if not memory_status.read():
                return "resource_status=ram_unavailable"
            total_mb = memory_status.total_phys // (1024 * 1024)
            available_mb = memory_status.available_phys // (1024 * 1024)
            used_mb = max(0, total_mb - available_mb)
            used_percent = (100.0 * used_mb / total_mb) if total_mb else 0.0
        except Exception as exc:
            return f"resource_status=ram_error error={type(exc).__name__}"

        gpu_values = self._read_nvidia_smi_memory()
        fields = [
            "resource_status=ok",
            f"ram_used_mb={used_mb}",
            f"ram_available_mb={available_mb}",
            f"ram_total_mb={total_mb}",
            f"ram_used_percent={used_percent:.1f}",
        ]
        if gpu_values is None:
            fields.append("gpu_status=unavailable")
        else:
            fields.append("gpu_status=ok")
            for gpu_index, used_mb, total_mb in gpu_values:
                fields.extend(
                    [
                        f"gpu{gpu_index}_used_mb={used_mb}",
                        f"gpu{gpu_index}_total_mb={total_mb}",
                    ]
                )
        return " ".join(fields)

    @staticmethod
    def _read_nvidia_smi_memory() -> list[tuple[int, int, int]] | None:
        executable = shutil.which("nvidia-smi")
        if executable is None and sys.platform.startswith("win"):
            candidate = Path("C:/Program Files/NVIDIA Corporation/NVSMI/nvidia-smi.exe")
            if candidate.is_file():
                executable = str(candidate)
        if executable is None:
            return None
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            completed = subprocess.run(
                [
                    executable,
                    "--query-gpu=index,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2.0,
                creationflags=creation_flags,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if completed.returncode != 0:
            return None
        values: list[tuple[int, int, int]] = []
        for line in completed.stdout.splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) != 3:
                continue
            try:
                values.append((int(parts[0]), int(parts[1]), int(parts[2])))
            except ValueError:
                continue
        return values or None

    def _write_diagnostic_log(self, path: Path | None, message: str) -> None:
        if path is None:
            return
        timestamp = datetime.now().isoformat(timespec="milliseconds")
        thread_id = threading.get_ident()
        line = f"{timestamp} thread={thread_id} {message}\n"
        try:
            with self._diagnostic_log_lock:
                if path.exists() and path.stat().st_size + len(line.encode("utf-8")) >= DIAGNOSTIC_LOG_MAX_BYTES:
                    rotation_stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                    archived_path = path.with_name(
                        f"{path.stem}_{rotation_stamp}{path.suffix}"
                    )
                    path.replace(archived_path)
                    rotation_line = (
                        f"{timestamp} thread={thread_id} "
                        f"=== diagnostic log rotated from {archived_path.name} at 10 MB ===\n"
                    )
                    with path.open("w", encoding="utf-8") as handle:
                        handle.write(rotation_line)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
                    handle.flush()
        except OSError:
            # Diagnostic logging must never interfere with GUI operation.
            return

    def _diagnostic_state_payload(self) -> dict[str, object]:
        """Capture Python-side state only; never poll MATLAB from diagnostic logging."""
        paths: dict[str, object] = {}
        for path_name, runtime in self._runtimes.items():
            tracking = runtime.experiment_tracking
            prepared = runtime.prepared_photostim
            paths[path_name] = {
                "status": runtime.status,
                "launched": runtime.launched,
                "session_lost": runtime.session_lost,
                "session_loss_message": runtime.session_loss_message,
                "listener_on": runtime.udp_listener is not None,
                "experiment": {
                    "exp_id": tracking.exp_id,
                    "schema_name": tracking.schema_name,
                    "current_trial_order_index": tracking.current_trial_order_index,
                    "current_condition_index": tracking.current_trial_index,
                    "planned_trial_count": len(tracking.trial_condition_indices),
                    "stimulus_condition_count": len(tracking.stimulus_conditions),
                },
                "photostim": {
                    "prepared": bool(prepared.schema_path),
                    "phase_mask_batch_status": prepared.phase_mask_batch_status,
                    "phase_mask_batch_index": prepared.phase_mask_batch_index,
                    "prepared_trial_start_index": prepared.prepared_trial_start_index,
                    "prepared_trial_stop_index": prepared.prepared_trial_stop_index,
                    "phase_mask_pattern_count": len(prepared.phase_mask_batch_pattern_names),
                    "triggered_seq_num": prepared.triggered_seq_num,
                    "triggered_sequence_name": prepared.triggered_sequence_name,
                    "triggered_insert_position": prepared.triggered_insert_position,
                    "triggered_idle_position": prepared.triggered_idle_position,
                    "triggered_stimulus_group_count": len(prepared.triggered_stimulus_groups),
                },
            }

        with self._online_analysis.lock:
            online = {
                "enabled": self._online_analysis.enabled,
                "configured": self._online_analysis.configured,
                "exp_id": self._online_analysis.exp_id,
                "current_condition_index": self._online_analysis.current_condition_index,
                "active_trial_condition_index": (
                    self._online_analysis.active_trial.condition_index
                    if self._online_analysis.active_trial is not None
                    else None
                ),
                "active_trial_ordinal": (
                    self._online_analysis.active_trial.ordinal
                    if self._online_analysis.active_trial is not None
                    else None
                ),
                "roi_count": len(self._online_analysis.cells_by_roi_name),
                "last_error": self._online_analysis.last_error,
            }

        return {
            "machine": self._current_machine_name,
            "config": self._current_config_name,
            "photostim_path": self.machine_config.photostim_path if self.machine_config is not None else "",
            "paths": paths,
            "online_analysis": online,
        }

    def _record_diagnostic_state_snapshot(self, reason: str) -> None:
        payload = self._diagnostic_state_payload()
        self._append_diagnostic_log(
            f"STATE_SNAPSHOT reason={reason} payload={json.dumps(payload, sort_keys=True, separators=(',', ':'))}"
        )

    def _record_diagnostic_incident(self, path_name: str, label: str, error: Exception) -> None:
        incident = {
            "path": path_name,
            "action": label,
            "error_type": type(error).__name__,
            "error": str(error),
            "traceback": traceback.format_exc(),
        }
        self._append_diagnostic_log(
            f"INCIDENT payload={json.dumps(incident, sort_keys=True, separators=(',', ':'))}"
        )
        self._record_diagnostic_state_snapshot("action_error")

    def _append_diagnostic_log(self, message: str) -> None:
        self._write_diagnostic_log(self._diagnostic_log_path, message)

    def _append_udp_diagnostic_log(self, path_name: str, message: str) -> None:
        self._write_diagnostic_log(self._diagnostic_log_path, f"[{path_name}] {message}")

    def _append_status_diagnostic_log(self, path_name: str, status: str) -> None:
        self._write_diagnostic_log(
            self._diagnostic_log_path,
            f"[{path_name}] status={status}",
        )

    def _append_connection_diagnostic_log(self, path_name: str, message: str) -> None:
        self._write_diagnostic_log(
            self._diagnostic_log_path,
            f"[{path_name}] connection-status={message}",
        )

    def _categorize_debug_message(self, message: str) -> str:
        lower = message.lower()
        if lower.startswith("[") and "stimuli:" in lower:
            return "stimuli"
        if "phase-mask batch" in lower or "phase mask batch" in lower or "phase_mask_batch" in lower:
            return "phase_mask_batch"
        if "updated experiment parameters" in lower or "current trial set to index" in lower:
            return "experiment"
        if "software trigger count check" in lower:
            return "software_trigger_count"
        if "software trigger" in lower:
            return "software_trigger_times"
        if " udp " in lower or lower.startswith("[") and "udp" in lower:
            return "udp"
        return "general"

    def _should_show_debug_category(self, category: str) -> bool:
        self._debug_category_enabled = {
            "general": self.show_general_debug_checkbox.isChecked(),
            "udp": self.show_udp_debug_checkbox.isChecked(),
            "experiment": self.show_experiment_debug_checkbox.isChecked(),
            "software_trigger_times": self.show_trigger_times_debug_checkbox.isChecked(),
            "software_trigger_count": self.show_trigger_count_debug_checkbox.isChecked(),
            "stimuli": self.show_stimuli_debug_checkbox.isChecked(),
            "phase_mask_batch": self.show_phase_mask_batch_debug_checkbox.isChecked(),
        }
        if category == "udp":
            return self.show_udp_debug_checkbox.isChecked()
        if category == "experiment":
            return self.show_experiment_debug_checkbox.isChecked()
        if category == "software_trigger_times":
            return self.show_trigger_times_debug_checkbox.isChecked()
        if category == "software_trigger_count":
            return self.show_trigger_count_debug_checkbox.isChecked()
        if category == "stimuli":
            return self.show_stimuli_debug_checkbox.isChecked()
        if category == "phase_mask_batch":
            return self.show_phase_mask_batch_debug_checkbox.isChecked()
        return self.show_general_debug_checkbox.isChecked()

    def _refresh_debug_log(self) -> None:
        self.log_text.clear()
        for line, category, is_error in self._debug_history:
            if not self._should_show_debug_category(category):
                continue
            if is_error:
                cursor = self.log_text.textCursor()
                cursor.movePosition(QTextCursor.MoveOperation.End)
                cursor.insertHtml(f"<span style='color:#b91c1c;'>{html.escape(line)}</span><br>")
                self.log_text.setTextCursor(cursor)
            else:
                self.log_text.append(line)
        scrollbar = self.log_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _set_path_status(self, path_name: str, status: str) -> None:
        runtime = self._runtimes.get(path_name)
        if runtime is not None:
            runtime.status = status
        widgets = self._path_tabs.get(path_name)
        if widgets is not None:
            widgets.info_label.setText(self._path_summary(path_name))
            index = self.path_tabs.indexOf(widgets.tab)
            if index >= 0:
                self.path_tabs.setTabText(index, f"{path_name} [{status}]")

    def _append_path_udp_log(self, path_name: str, message: str) -> None:
        widgets = self._path_tabs.get(path_name)
        if widgets is None:
            return
        widgets.udp_text.appendPlainText(f"{self._timestamp()} {message}")
        scrollbar = widgets.udp_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _timestamp(self) -> str:
        return datetime.now().strftime("%H:%M:%S")

    def _listener_summary(self, path_name: str) -> str:
        runtime = self._runtimes[path_name]
        state = "on" if runtime.udp_listener is not None else "off"
        cfg = runtime.path_config
        return f"{cfg.listener_host}:{cfg.listener_port} [{state}]"

    def _path_summary(self, path_name: str) -> str:
        runtime = self._runtimes[path_name]
        parts = [
            f"Status: {runtime.status}",
            f"UDP listener: {self._listener_summary(path_name)}",
        ]
        if self.machine_config is not None and path_name == self.machine_config.photostim_path:
            parts.extend(
                [
                    f"External trial trigger input: {runtime.path_config.trial_waveform_start_trigger_port}",
                    f"Photostim trigger input: {runtime.path_config.trial_waveform_photostim_trigger_term}",
                    f"Photostim trigger output: {runtime.path_config.trial_waveform_output_port}",
                ]
            )
        return " | ".join(parts)

    def _refresh_path_listener_info(self, path_name: str) -> None:
        widgets = self._path_tabs.get(path_name)
        if widgets is None:
            return
        widgets.info_label.setText(self._path_summary(path_name))

    def _handle_udp_message(self, path_name: str, payload: bytes, address: tuple) -> None:
        json_message = self._extract_json_command(payload)
        if json_message is not None:
            self._handle_json_udp_message(path_name, json_message, address)
            return

        legacy = extract_legacy_command(payload)
        if legacy is not None:
            self._handle_legacy_udp_message(path_name, legacy, address)
            return

        message = payload.decode("utf-8", errors="replace").strip()
        udp_line = f"[{path_name} udp {address[0]}:{address[1]}] received text command={message}"
        self.signals.path_udp_log.emit(path_name, udp_line)
        self.signals.log_message.emit(f"[{path_name}] received text UDP command '{message}'")
        if not message:
            return

        runtime = self._runtimes.get(path_name)
        if runtime is not None and runtime.path_config.raster_enabled and "," in message:
            self._raster_udp(path_name, message, address)
            return

        command, exp_id = self._parse_plain_udp_command(message)
        if command in {"acquire", "start_acquisition", "grab", "gogo"}:
            exp_id = exp_id or self._current_exp_id()
            if not exp_id:
                self.signals.log_message.emit(f"[{path_name} udp] acquire ignored: no expID provided")
                return
            self._spawn_action(path_name, f"UDP {command}", lambda name: self._start_acquisition(name, exp_id, enable_logging=True))
            return
        if command == "focus":
            self._spawn_action(path_name, "UDP focus", self._focus_path)
            return
        if command in {"stop", "abort"}:
            self._spawn_action(path_name, f"UDP {command}", self._stop_acquisition)
            return
        if command == "import":
            self.import_patterns_for_photostim()
            return
        self.signals.log_message.emit(f"[{path_name} udp] ignored unknown command '{message}'")

    def _parse_plain_udp_command(self, message: str) -> tuple[str, str | None]:
        stripped = message.strip()
        if ":" in stripped:
            command, exp_id = stripped.split(":", 1)
            return command.strip().lower(), exp_id.strip() or None
        if " " in stripped:
            command, exp_id = stripped.split(None, 1)
            return command.strip().lower(), exp_id.strip() or None
        return stripped.lower(), None

    def _resolve_external_json_path(self, raw_path: str) -> Path:
        raw_path = raw_path.strip()
        if not raw_path:
            raise FileNotFoundError("Empty params_path")

        candidates: list[Path] = [Path(raw_path).expanduser()]
        if sys.platform.startswith("linux"):
            normalized = raw_path.replace("\\", "/")
            normalized_lower = normalized.lower()
            unc_prefix = "//ar-lab-nas1/dataserver/"
            if normalized_lower.startswith(unc_prefix):
                relative = normalized[len(unc_prefix):]
                candidates.append(Path("/mnt/nas2") / relative)

        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()
        candidate_text = ", ".join(str(candidate) for candidate in candidates)
        raise FileNotFoundError(f"Could not find params_path '{raw_path}' (checked: {candidate_text})")

    def _resolve_experiment_root(
        self,
        runtime: PathRuntime,
        exp_id: str,
        params_path: object,
    ) -> Path:
        """Resolve the NAS experiment root from the authoritative controller payload."""
        params_file = Path(str(params_path)).expanduser() if params_path else None
        if params_file is not None and params_file.is_file():
            experiment_root = params_file.resolve().parent
        else:
            animal_id = exp_id[14:] if len(exp_id) >= 15 else ""
            if not animal_id or not runtime.path_config.remote_data_root:
                raise FileNotFoundError(
                    "Cannot determine NAS experiment root for schema snapshot: "
                    "update_experiment_params must provide params_path."
                )
            raw_root = runtime.path_config.remote_data_root.replace("\\", "/")
            if sys.platform.startswith("linux") and raw_root.lower().startswith("//ar-lab-nas1/dataserver/"):
                raw_root = str(Path("/mnt/nas2") / raw_root[len("//ar-lab-nas1/dataserver/"):])
            experiment_root = Path(raw_root) / animal_id / exp_id

        experiment_root.mkdir(parents=True, exist_ok=True)
        if not experiment_root.is_dir():
            raise FileNotFoundError(f"Could not create NAS experiment root: {experiment_root}")
        return experiment_root

    def _snapshot_schema_for_experiment(
        self,
        runtime: PathRuntime,
        exp_id: str,
        schema_path: Path,
        params_path: object,
    ) -> Path:
        """Store one immutable schema snapshot in the NAS experiment root."""
        experiment_root = self._resolve_experiment_root(runtime, exp_id, params_path)

        destination = experiment_root / "schema.yaml"
        source_digest = hashlib.sha256(schema_path.read_bytes()).digest()
        if destination.exists():
            destination_digest = hashlib.sha256(destination.read_bytes()).digest()
            if destination_digest != source_digest:
                raise RuntimeError(
                    f"Experiment schema snapshot already exists and differs from requested schema: {destination}"
                )
            self.signals.log_message.emit(f"[experiment] existing schema snapshot verified: {destination}")
            return destination

        temporary_fd, temporary_name = tempfile.mkstemp(
            prefix=".schema-",
            suffix=".tmp",
            dir=experiment_root,
        )
        os.close(temporary_fd)
        temporary = Path(temporary_name)
        try:
            shutil.copyfile(schema_path, temporary)
            os.replace(temporary, destination)
        finally:
            if temporary.exists():
                temporary.unlink()
        self.signals.log_message.emit(f"[experiment] saved schema snapshot: {destination}")
        return destination

    def _load_update_experiment_params_message(self, message: dict[str, object]) -> dict[str, object]:
        params_path_raw = message.get("params_path")
        if params_path_raw is None:
            return message
        self.signals.log_message.emit(
            f"[udp] loading update_experiment_params from params_path={params_path_raw}"
        )
        params_path = self._resolve_external_json_path(str(params_path_raw))
        payload = json.loads(params_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"Experiment params file must contain a JSON object: {params_path}")

        notification_exp_id = str(message.get("expID", "")).strip()
        file_exp_id = str(payload.get("expID", "")).strip()
        if notification_exp_id and file_exp_id and notification_exp_id != file_exp_id:
            raise ValueError(
                "update_experiment_params expID mismatch between UDP notification and params file; "
                f"notification expID='{notification_exp_id}', file expID='{file_exp_id}'"
            )
        loaded = dict(payload)
        loaded["action"] = "update_experiment_params"
        loaded["params_path"] = str(params_path)
        if notification_exp_id and not file_exp_id:
            loaded["expID"] = notification_exp_id
        self.signals.log_message.emit(
            f"[udp] loaded update_experiment_params from {params_path}"
        )
        return loaded

    def _process_update_experiment_params_udp(
        self,
        path_name: str,
        message: dict[str, object],
        address: tuple[str, int],
    ) -> None:
        try:
            runtime = self._runtimes[path_name]
            with runtime.experiment_update_lock:
                self.signals.log_message.emit(
                    f"[{path_name}] processing update_experiment_params exclusively for expID="
                    f"'{str(message.get('expID', '')).strip()}'"
                )
                loaded_message = self._load_update_experiment_params_message(message)
                self._handle_update_experiment_params_request(
                    request_path_name=path_name,
                    message=loaded_message,
                    reply_address=address,
                )
        except Exception as exc:
            self._handle_possible_matlab_session_loss(path_name, "updating experiment parameters", exc)
            self.signals.log_message.emit(
                f"[{path_name}] update_experiment_params failed: {exc}"
            )
            self._send_json_reply(
                path_name,
                address,
                {
                    "action": "update_experiment_params",
                    "status": "error",
                    "error": self._matlab_connection_error(path_name, exc),
                },
            )

    def _process_start_trial_udp(
        self,
        path_name: str,
        message: dict[str, object],
        address: tuple[str, int],
    ) -> None:
        try:
            runtime = self._runtimes[path_name]
            # Preparation changes ScanImage photostim state. Keep it serialized
            # with experiment updates and defer the reply until the trial is armed.
            with runtime.experiment_update_lock:
                self._handle_start_trial_request(path_name, message, address)
        except Exception as exc:
            self._handle_possible_matlab_session_loss(path_name, "preparing a trial", exc)
            self.signals.log_message.emit(f"[{path_name}] start_trial preparation failed: {exc}")
            self._send_json_reply(
                path_name,
                address,
                {"action": "start_trial", "status": "error", "error": self._matlab_connection_error(path_name, exc)},
            )

    def _extract_json_command(self, payload: bytes) -> dict[str, object] | None:
        try:
            decoded = payload.decode("utf-8").strip()
        except UnicodeDecodeError:
            return None
        if not decoded.startswith("{"):
            return None
        try:
            parsed = json.loads(decoded)
        except json.JSONDecodeError as exc:
            self.signals.log_message.emit(
                f"[udp] ignored malformed JSON datagram ({len(payload)} byte(s)): {exc}"
            )
            return None
        if not isinstance(parsed, dict):
            return None
        return parsed

    def _handle_json_udp_message(self, path_name: str, message: dict[str, object], address: tuple[str, int]) -> None:
        action = str(message.get("action", "")).strip()
        udp_line = f"[{path_name} udp {address[0]}:{address[1]}] received action={action}"
        self.signals.path_udp_log.emit(path_name, udp_line)

        runtime = self._runtimes.get(path_name)
        if action in {"opto_stimulus", "opto", "raster_stimulus", "raster_describe", "raster_status", "raster_stop"}:
            self._raster_udp(path_name, message, address,
                             str(message.get("request_id", "")))
            return
        log_actions = {
            "list_log_files",
            "get_diagnostic_log",
            "get_resource_log",
            "get_matlab_diary",
        }
        if runtime is not None and runtime.session_lost and action not in log_actions:
            self._send_json_reply(
                path_name,
                address,
                {
                    "action": action,
                    "status": "error",
                    "error": (
                        "Connection to MATLAB session has been lost. "
                        "Re-initiate the MATLAB connection in OptoGUI before continuing."
                    ),
                    "connection_lost": True,
                    "reconnect_required": True,
                },
            )
            self.signals.log_message.emit(
                f"[{path_name}] rejected UDP action '{action}': MATLAB session is disconnected"
            )
            return

        if action == "list_log_files":
            self._send_log_file_list(path_name, address, str(message.get("log", "all")))
            return

        if action in {"get_diagnostic_log", "get_resource_log", "get_matlab_diary"}:
            requested_lines = message.get("lines", 100)
            request_id = str(message.get("request_id", "")).strip()
            archive = str(message.get("archive", "")).strip()
            self.signals.log_message.emit(
                f"[{path_name}] requested {action} tail lines={requested_lines}"
                + (f" archive={archive}" if archive else "")
                + (f" request_id={request_id}" if request_id else "")
            )
            threading.Thread(
                target=self._send_log_file_udp,
                args=(path_name, address, requested_lines, request_id, action, archive),
                daemon=True,
            ).start()
            return

        if action == "update_experiment_params":
            exp_id = str(message.get("expID", "")).strip()
            self.signals.log_message.emit(
                f"[{path_name}] received experiment parameters for expID='{exp_id}'"
            )
            threading.Thread(
                target=self._process_update_experiment_params_udp,
                args=(path_name, dict(message), address),
                daemon=True,
            ).start()
            return

        if action == "start_trial":
            trial_index_raw = message.get("trial_index")
            self.signals.log_message.emit(
                f"[{path_name}] requested per-trial photostim preparation for index={trial_index_raw}"
            )
            threading.Thread(
                target=self._process_start_trial_udp,
                args=(path_name, dict(message), address),
                daemon=True,
            ).start()
            return

        if action == "prep_patterns":
            photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
            if not photostim_path:
                self._send_json_reply(
                    path_name,
                    address,
                    {
                        "action": "prep_patterns",
                        "status": "error",
                        "error": "No photostim path configured",
                    },
                )
                return

            schema_name = str(message.get("schema_name", "")).strip()
            exp_id = str(message.get("expID", "")).strip()
            if not schema_name:
                schema_name = self._runtimes[photostim_path].experiment_tracking.schema_name
            seq_nums_raw = message.get("seq_nums")
            self.signals.log_message.emit(
                f"[{path_name}] requested photostim prep for schema='{schema_name}' expID='{exp_id}'"
            )
            if isinstance(seq_nums_raw, list):
                seq_nums = seq_nums_raw
            elif seq_nums_raw is None:
                seq_nums = []
            else:
                seq_nums = [seq_nums_raw]
            if not schema_name or not exp_id or not seq_nums:
                self._send_json_reply(
                    path_name,
                    address,
                    {
                        "action": "prep_patterns",
                        "status": "error",
                        "schema_name": schema_name,
                        "expID": exp_id,
                        "seq_nums": seq_nums_raw,
                        "error": "prep_patterns requires schema_name, expID, and seq_nums",
                    },
                )
                return

            try:
                seq_num = int(seq_nums[0])
                self._handle_prep_patterns_request(
                    request_path_name=path_name,
                    schema_name=schema_name,
                    exp_id=exp_id,
                    seq_num=seq_num,
                    reply_address=address,
                )
            except Exception as exc:
                self._handle_possible_matlab_session_loss(path_name, "preparing photostimulation patterns", exc)
                self._send_json_reply(
                    path_name,
                    address,
                    {
                        "action": "prep_patterns",
                        "status": "error",
                        "schema_name": schema_name,
                        "expID": exp_id,
                        "seq_nums": seq_nums_raw,
                        "error": self._matlab_connection_error(path_name, exc),
                    },
                )
            return

        if action == "trigger_photo_stim":
            schema_name = str(message.get("schema_name", "")).strip()
            exp_id = str(message.get("expID", "")).strip()
            seq_num_raw = message.get("seq_num")
            photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
            if not schema_name and photostim_path in self._runtimes:
                schema_name = self._runtimes[photostim_path].experiment_tracking.schema_name
            self.signals.log_message.emit(
                f"[{path_name}] requested photostim trigger for schema='{schema_name}' expID='{exp_id}' seq_num={seq_num_raw}"
            )
            if not schema_name or not exp_id or seq_num_raw is None:
                self._send_json_reply(
                    path_name,
                    address,
                    {
                        "action": "trigger_photo_stim",
                        "status": "error",
                        "schema_name": schema_name,
                        "expID": exp_id,
                        "seq_num": seq_num_raw,
                        "error": "trigger_photo_stim requires schema_name, expID, and seq_num",
                    },
                )
                return
            try:
                seq_num = int(seq_num_raw)
                self._handle_trigger_photo_stim_request(
                    request_path_name=path_name,
                    schema_name=schema_name,
                    exp_id=exp_id,
                    seq_num=seq_num,
                    reply_address=address,
                )
            except Exception as exc:
                self._handle_possible_matlab_session_loss(path_name, "triggering photostimulation", exc)
                self._send_json_reply(
                    path_name,
                    address,
                    {
                        "action": "trigger_photo_stim",
                        "status": "error",
                        "schema_name": schema_name,
                        "expID": exp_id,
                        "seq_num": seq_num_raw,
                        "error": self._matlab_connection_error(path_name, exc),
                    },
                )
            return
        if action == "check_idle":
            self.signals.log_message.emit(f"[{path_name}] requested photostim idle check")
            try:
                self._handle_check_idle_request(
                    request_path_name=path_name,
                    reply_address=address,
                )
            except Exception as exc:
                self._handle_possible_matlab_session_loss(path_name, "checking ScanImage idle state", exc)
                self._send_json_reply(
                    path_name,
                    address,
                    {
                        "action": "check_idle",
                        "status": "error",
                        "error": self._matlab_connection_error(path_name, exc),
                    },
                )
            return
        self.signals.log_message.emit(f"[{path_name} udp] ignored unknown json action '{action}'")

    def _send_log_file_udp(
        self,
        path_name: str,
        address: tuple[str, int],
        requested_lines: object,
        request_id: str,
        action: str,
        archive: str = "",
    ) -> None:
        """Send an approved log-file tail as bounded, reassemblable UDP chunks."""
        log_paths = {
            "get_diagnostic_log": self._diagnostic_log_path,
            "get_resource_log": self._resource_log_path,
            "get_matlab_diary": self._matlab_diary_path(path_name),
        }
        try:
            line_count = int(requested_lines)
        except (TypeError, ValueError):
            self._send_json_reply(
                path_name,
                address,
                {
                    "action": action,
                    "status": "error",
                    "request_id": request_id,
                    "error": "lines must be a positive integer",
                },
            )
            return
        if line_count <= 0:
            self._send_json_reply(
                path_name,
                address,
                {
                    "action": action,
                    "status": "error",
                    "request_id": request_id,
                    "error": "lines must be a positive integer",
                },
            )
            return
        if line_count > DIAGNOSTIC_LOG_UDP_MAX_LINES:
            line_count = DIAGNOSTIC_LOG_UDP_MAX_LINES

        active_path = log_paths[action]
        log_path = self._select_log_path(active_path, archive)
        if archive and log_path is None:
            self._send_json_reply(
                path_name,
                address,
                {"action": action, "status": "error", "request_id": request_id,
                 "error": f"unknown or unsafe log archive '{archive}'"},
            )
            return
        if log_path is None or not log_path.is_file():
            self._send_json_reply(
                path_name,
                address,
                {
                    "action": action,
                    "status": "error",
                    "request_id": request_id,
                    "error": f"{action} file is not available",
                },
            )
            return

        try:
            log_lock = self._resource_log_lock if action == "get_resource_log" else self._diagnostic_log_lock
            with log_lock:
                with log_path.open("r", encoding="utf-8", errors="replace") as handle:
                    selected_lines = list(deque(handle, maxlen=line_count))
        except OSError as exc:
            self._send_json_reply(
                path_name,
                address,
                {
                    "action": action,
                    "status": "error",
                    "request_id": request_id,
                    "error": str(exc),
                },
            )
            return

        clean_lines = [line.rstrip("\r\n") for line in selected_lines]
        chunks: list[list[str]] = []
        current: list[str] = []
        for line in clean_lines:
            candidate = current + [line]
            probe = {
                "action": action,
                "status": "chunk",
                "request_id": request_id,
                "chunk_index": 0,
                "chunk_count": 1,
                "requested_lines": int(requested_lines),
                "total_lines": len(clean_lines),
                "log_path": str(log_path),
                "archive": archive,
                "lines": candidate,
            }
            encoded_size = len(json.dumps(probe, separators=(",", ":")).encode("utf-8"))
            if current and encoded_size > DIAGNOSTIC_LOG_UDP_CHUNK_BYTES:
                chunks.append(current)
                current = [line]
            else:
                current = candidate
        if current or not chunks:
            chunks.append(current)

        for chunk_index, chunk in enumerate(chunks):
            self._send_json_reply(
                path_name,
                address,
                {
                    "action": action,
                    "status": "chunk",
                    "request_id": request_id,
                    "chunk_index": chunk_index,
                    "chunk_count": len(chunks),
                    "requested_lines": int(requested_lines),
                    "total_lines": len(clean_lines),
                    "log_path": str(log_path),
                    "archive": archive,
                    "lines": chunk,
                },
            )
        self.signals.log_message.emit(
            f"[{path_name}] sent {action} tail lines={len(clean_lines)} "
            f"chunks={len(chunks)} archive={archive or '<active>'} "
            f"request_id={request_id or '<none>'}"
        )

    def _send_log_file_list(
        self,
        path_name: str,
        address: tuple[str, int],
        requested_log: str,
    ) -> None:
        """Return active and rotated logs without accepting arbitrary paths."""
        paths = {
            "diagnostic": self._diagnostic_log_path,
            "resource": self._resource_log_path,
            "matlab_diary": self._matlab_diary_path(path_name),
        }
        if requested_log not in {"all", *paths}:
            self._send_json_reply(
                path_name, address,
                {"action": "list_log_files", "status": "error",
                 "error": "log must be diagnostic, resource, matlab_diary, or all"},
            )
            return

        files: list[dict[str, object]] = []
        for log_name, active_path in paths.items():
            if requested_log not in {"all", log_name} or active_path is None:
                continue
            candidates = [active_path]
            candidates.extend(sorted(
                active_path.parent.glob(f"{active_path.stem}_*{active_path.suffix}"),
                key=lambda item: item.name, reverse=True,
            ))
            for candidate in candidates:
                try:
                    stat = candidate.stat()
                except OSError:
                    continue
                files.append({
                    "log": log_name,
                    "archive": "" if candidate == active_path else candidate.name,
                    "name": candidate.name,
                    "path": str(candidate),
                    "bytes": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                })
        self._send_json_reply(
            path_name, address,
            {"action": "list_log_files", "status": "ok", "files": files},
        )

    @staticmethod
    def _select_log_path(active_path: Path | None, archive: str) -> Path | None:
        if active_path is None:
            return None
        if not archive:
            return active_path
        candidate = Path(archive)
        if candidate.name != archive or candidate.parent != Path('.'):
            return None
        if not candidate.name.startswith(f"{active_path.stem}_"):
            return None
        if candidate.suffix != active_path.suffix:
            return None
        resolved = active_path.parent / candidate.name
        try:
            if resolved.resolve().parent != active_path.parent.resolve():
                return None
        except OSError:
            return None
        return resolved

    @staticmethod
    def _matlab_diary_path(path_name: str) -> Path:
        safe_path_name = "".join(
            character if character.isalnum() else "_"
            for character in path_name
        )
        return Path(tempfile.gettempdir()) / f"2p_opto_tools_{safe_path_name}_matlab_diary.log"

    def _clear_scanimage_state_for_new_experiment(self, old_exp_id: str, new_exp_id: str) -> None:
        self.signals.log_message.emit(
            f"[experiment] clearing ScanImage photostim and integration ROIs for new experiment "
            f"old='{old_exp_id or '<none>'}' new='{new_exp_id}'"
        )

        photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
        if photostim_path and photostim_path in self._runtimes:
            photostim_runtime = self._runtimes[photostim_path]
            photostim_runtime.prepared_photostim.reset()
            if photostim_runtime.session is not None:
                try:
                    lines = photostim_runtime.session.eval(
                        build_clear_photostim_command(photostim_runtime.path_config),
                        timeout_s=photostim_runtime.path_config.command_timeout_s,
                    )
                    for line in lines:
                        if line.strip():
                            self.signals.log_message.emit(f"[{photostim_path}] {line}")
                except Exception as exc:
                    self.signals.log_message.emit(f"[{photostim_path}] clear photostim warning: {exc}")

        self._clear_online_analysis_integration_rois(f"new_experiment:{new_exp_id}")

    def _clear_online_analysis_integration_rois(self, reason: str) -> None:
        self.signals.log_message.emit(f"[online analysis] clearing integration ROIs ({reason})")
        self._finalize_online_analysis_export(reason)
        self._stop_online_analysis_poller()

        for path_name, runtime in self._runtimes.items():
            if runtime.session is None:
                continue
            try:
                with runtime.lock:
                    if runtime.session is None:
                        continue
                    lines = runtime.session.eval(
                        build_clear_integration_rois_command(runtime.path_config),
                        timeout_s=runtime.path_config.command_timeout_s,
                    )
                for line in lines:
                    if line.strip():
                        self.signals.log_message.emit(f"[{path_name}] {line}")
            except Exception as exc:
                self.signals.log_message.emit(f"[{path_name}] clear integration ROI warning: {exc}")

        with self._online_analysis.lock:
            self._online_analysis.configured = False
            self._online_analysis.configuration_signature = ""
            self._online_analysis.pending_configuration_signature = ""
            self._clear_online_analysis_runtime_buffers_locked(
                reason,
                emit_log=False,
            )
            self._online_analysis.conditions = {}
            self._online_analysis.cells_by_roi_name = {}
            self._online_analysis.imaging_path = ""
            self._online_analysis.exp_id = ""
            self._online_analysis.current_condition_index = None
            self._online_analysis.last_error = ""
            self._online_analysis.reset_export()

    def _handle_update_experiment_params_request(
        self,
        request_path_name: str,
        message: dict[str, object],
        reply_address: tuple[str, int],
    ) -> None:
        runtime = self._runtimes[request_path_name]
        tracking = runtime.experiment_tracking
        exp_id = str(message.get("expID", "")).strip()
        conditions_raw = message.get("stimulus_conditions")
        if conditions_raw is None:
            raise ValueError("update_experiment_params requires stimulus_conditions")
        stimulus_conditions = self._normalize_stimulus_conditions_payload(conditions_raw)
        schema_name = self._infer_schema_name_from_conditions(stimulus_conditions)
        if schema_name:
            self.signals.log_message.emit(
                f"[{request_path_name}] using schema_name='{schema_name}' from opto_2p feature params"
            )
        trial_condition_indices_raw = message.get("trial_condition_indices")
        trial_condition_indices = self._normalize_trial_condition_indices_payload(
            trial_condition_indices_raw,
            len(stimulus_conditions),
        )
        if trial_condition_indices_raw is None:
            self.signals.log_message.emit(
                f"[{request_path_name}] trial_condition_indices missing; using one pass through "
                f"{len(stimulus_conditions)} stimulus condition(s)"
            )

        normalized_params = {k: v for k, v in message.items() if k != "action"}
        normalized_params["stimulus_conditions"] = stimulus_conditions
        normalized_params["trial_condition_indices"] = trial_condition_indices
        if tracking.exp_id == exp_id and tracking.params == normalized_params:
            self.signals.log_message.emit(
                f"[{request_path_name}] duplicate update_experiment_params for expID='{exp_id}'; "
                "state is already current, returning ready without ScanImage mutation"
            )
            self._send_json_reply(
                request_path_name,
                reply_address,
                {
                    "action": "update_experiment_params",
                    "status": "ready",
                    "expID": exp_id,
                    "schema_name": tracking.schema_name,
                    "stimulus_condition_count": len(stimulus_conditions),
                    "trial_count": len(trial_condition_indices),
                },
            )
            return

        schema_path: Path | None = None
        if schema_name:
            schema_path = self._resolve_schema_path(schema_name, exp_id)
            project = load_schema(schema_path)
            required_seq_nums: list[int] = []
            for condition in stimulus_conditions:
                seq_num, reason = self._condition_opto_seq_num(
                    condition,
                    len(project.sequences),
                )
                if seq_num is None:
                    if not self._condition_is_non_opto(reason):
                        raise ValueError(f"Invalid photostim condition: {reason}")
                    continue
                required_seq_nums.append(seq_num)
            self._validate_schema_for_photostim(project, required_seq_nums)
            schema_snapshot_path = self._snapshot_schema_for_experiment(
                runtime,
                exp_id,
                schema_path,
                message.get("params_path"),
            )
        else:
            schema_snapshot_path = None

        old_exp_id = tracking.exp_id
        if exp_id and exp_id != old_exp_id:
            schema_status = str(schema_path) if schema_path is not None else "none"
            self.signals.simple_status_message.emit(
                f"\n\n\nNew experiment started: {exp_id}\n"
                f"Schema file: {schema_status}"
            )
            self._clear_scanimage_state_for_new_experiment(old_exp_id, exp_id)

        tracking.reset()
        tracking.exp_id = exp_id
        tracking.schema_name = schema_name
        tracking.params = normalized_params
        tracking.stimulus_conditions = stimulus_conditions
        tracking.trial_condition_indices = trial_condition_indices

        self._send_json_reply(
            request_path_name,
            reply_address,
            {
                "action": "update_experiment_params",
                "status": "ready",
                "expID": exp_id,
                "schema_name": schema_name,
                "schema_snapshot_path": str(schema_snapshot_path) if schema_snapshot_path is not None else "",
                "stimulus_condition_count": len(stimulus_conditions),
                "trial_count": len(trial_condition_indices),
            },
        )
        try:
            self._configure_online_analysis_if_possible()
        except Exception as exc:
            self.signals.log_message.emit(f"[online analysis] experiment update hook warning: {exc}")

    def _handle_start_trial_request(
        self,
        request_path_name: str,
        message: dict[str, object],
        reply_address: tuple[str, int],
    ) -> None:
        runtime = self._runtimes[request_path_name]
        tracking = runtime.experiment_tracking
        if not tracking.params:
            raise ValueError("start_trial requires prior update_experiment_params")
        trial_index_raw = message.get("trial_index")
        if trial_index_raw is None:
            raise ValueError("start_trial requires trial_index")
        trial_index = int(trial_index_raw)
        request_started = time.perf_counter()
        self.signals.log_message.emit(
            f"[{request_path_name}] TIMING start_trial received: trial_index={trial_index}"
        )
        condition_index = self._condition_index_for_trial_index(tracking, trial_index)
        if condition_index < 0 or condition_index >= len(tracking.stimulus_conditions):
            raise IndexError(
                f"Resolved condition index {condition_index} is out of range for {len(tracking.stimulus_conditions)} stimulus condition(s)"
            )

        tracking.current_trial_order_index = trial_index
        tracking.current_trial_index = condition_index
        tracking.current_stimulus_condition = dict(tracking.stimulus_conditions[condition_index])
        selected_stimulus_id = tracking.current_stimulus_condition.get("stimulus_id")
        self.signals.log_message.emit(
            f"[{request_path_name}] preparing trial_index={trial_index} condition_index={condition_index}"
            + (f" stimulus_id={selected_stimulus_id}" if selected_stimulus_id is not None else "")
        )
        self.signals.simple_status_message.emit(
            f"Photostim preparation requested: trial {trial_index}, "
            f"stimulus {selected_stimulus_id if selected_stimulus_id is not None else condition_index}"
        )
        with self._online_analysis.lock:
            self._online_analysis.current_condition_index = condition_index

        photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
        if not photostim_path:
            raise ValueError("No photostim path configured")
        prep_state = self._runtimes[photostim_path].prepared_photostim
        if prep_state.exp_id != tracking.exp_id or prep_state.schema_name != tracking.schema_name:
            raise ValueError(
                "start_trial requires prep_patterns to register the current experiment before trials begin."
            )
        if trial_index >= len(prep_state.planned_trial_seq_nums):
            raise IndexError(
                f"trial_index {trial_index} is outside registered trial plan of "
                f"{len(prep_state.planned_trial_seq_nums)} trial(s)"
            )

        if self.online_analysis_enabled():
            with self._online_analysis.lock:
                pending_signature = self._online_analysis.pending_configuration_signature
                online_exp_id = self._online_analysis.exp_id
            if pending_signature or online_exp_id != tracking.exp_id:
                raise RuntimeError(
                    "Online analysis ROIs have not been allocated for this experiment. "
                    "Run prep_patterns while ScanImage is idle before starting trials."
                )

        planned_seq_num = prep_state.planned_trial_seq_nums[trial_index]
        if planned_seq_num is None:
            self.signals.log_message.emit(
                f"[{photostim_path}] trial {trial_index} has no opto_2p feature; releasing prior photostim state"
            )
            self._abort_photo_stim(photostim_path)
            prep_state.phase_mask_batch_status = "ready"
            self._clear_pending_photostim_trial_state(prep_state)
            self._send_json_reply(
                request_path_name,
                reply_address,
                {
                    "action": "start_trial",
                    "status": "ready",
                    "expID": tracking.exp_id,
                    "schema_name": tracking.schema_name,
                    "trial_index": trial_index,
                    "condition_index": condition_index,
                    "opto_enabled": False,
                },
            )
            self.signals.simple_status_message.emit(
                f"Photostim preparation completed: trial {trial_index}, "
                f"stimulus {selected_stimulus_id if selected_stimulus_id is not None else condition_index} "
                "(no photostim, 0 unique cells, expected length unavailable)"
            )
            return

        schema_path = prep_state.schema_path
        if schema_path is None:
            raise ValueError("No registered schema path is available for per-trial preparation.")
        planning_started = time.perf_counter()
        project = load_schema(schema_path)
        self._validate_schema_for_photostim(project, [planned_seq_num])
        sequence_names = list(project.sequences.keys())
        sequence_name = sequence_names[planned_seq_num]
        unique_cell_count = self._sequence_unique_cell_count(project, planned_seq_num)
        expected_duration_s = self._sequence_expected_duration_s(project, planned_seq_num)
        pattern_names = [
            name
            for name in project.patterns.keys()
            if name in self._sequence_pattern_name_sets(project)[planned_seq_num]
        ]

        self.signals.log_message.emit(
            f"[{photostim_path}] per-trial preparation {trial_index}: sequence '{sequence_name}', "
            f"{len(pattern_names)} unique schema pattern(s)"
        )
        self.signals.log_message.emit(
            f"[{photostim_path}] TIMING Python trial planning: "
            f"{time.perf_counter() - planning_started:.3f}s"
        )
        prep_state.phase_mask_batch_status = "preparing"
        prep_state.phase_mask_batch_error = ""
        self._clear_pending_photostim_trial_state(prep_state)
        photostim_prep_started = time.perf_counter()
        self._import_pattern_subset(
            photostim_path,
            schema_path,
            pattern_names,
            prepare_sequence=True,
            start_photostim=True,
            prepared_seq_num=planned_seq_num,
            prepared_trial_seq_nums=[planned_seq_num],
        )
        photostim_prep_duration = time.perf_counter() - photostim_prep_started
        self.signals.log_message.emit(
            f"[{photostim_path}] TIMING start_trial preparation through ScanImage: "
            f"{time.perf_counter() - request_started:.3f}s"
        )
        prep_state.prepared_seq_nums = [planned_seq_num]
        prep_state.prepared_sequence_names = [sequence_name]
        prep_state.imported_pattern_names = list(pattern_names)
        prep_state.pattern_to_schema_index = {
            name: index + 1 for index, name in enumerate(project.patterns.keys()) if name in pattern_names
        }
        prep_state.sequence_to_stimulus_group, prep_state.sequence_to_stimulus_groups = self._sequence_group_mappings(
            self._runtimes[photostim_path], project, [sequence_name]
        )
        prep_state.prepared_trial_start_index = trial_index
        prep_state.prepared_trial_stop_index = trial_index
        prep_state.prepared_opto_trial_indices = [trial_index]
        prep_state.phase_mask_batch_pattern_names = list(pattern_names)
        prep_state.phase_mask_batch_status = "ready"

        _, stimulus_group_nums, trigger_times_s, stimulus_pattern_numbers = self._resolve_trigger_groups(
            project, planned_seq_num, prep_state.sequence_to_stimulus_groups
        )
        self._trigger_photo_stim_checked(
            photostim_path,
            stimulus_group_nums,
            trigger_times_s,
            stimulus_pattern_numbers,
            sequence_name,
            schema_name=tracking.schema_name,
            exp_id=tracking.exp_id,
            seq_num=planned_seq_num,
        )
        self.signals.log_message.emit(
            f"[{photostim_path}] TIMING start_trial waveform arm: "
            f"{time.perf_counter() - request_started:.3f}s total"
        )
        prep_state.triggered_seq_num = planned_seq_num
        prep_state.triggered_sequence_name = sequence_name
        prep_state.triggered_stimulus_groups = list(stimulus_group_nums)

        self.signals.log_message.emit(
            f"[{photostim_path}] trial {trial_index} armed and ready: sequence '{sequence_name}', "
            f"{len(stimulus_group_nums)} stimulus group advance(s)"
        )
        self.signals.simple_status_message.emit(
            f"Photostim preparation completed in {photostim_prep_duration:.3f}s: trial {trial_index}, "
            f"stimulus {selected_stimulus_id if selected_stimulus_id is not None else condition_index}, "
            f"{unique_cell_count} unique cells, expected length {expected_duration_s:.3f}s"
        )
        self.signals.simple_status_message.emit(
            f"Awaiting BonVision start trigger: trial {trial_index}, "
            f"stimulus {selected_stimulus_id if selected_stimulus_id is not None else condition_index}, "
            f"{unique_cell_count} unique cells, expected length {expected_duration_s:.3f}s"
        )
        self._send_json_reply(
            request_path_name,
            reply_address,
            {
                "action": "start_trial",
                "status": "ready",
                "expID": tracking.exp_id,
                "schema_name": tracking.schema_name,
                "trial_index": trial_index,
                "condition_index": condition_index,
                "opto_enabled": True,
                "seq_num": planned_seq_num,
                "sequence_name": sequence_name,
                "stimulus_group_count": len(stimulus_group_nums),
                "pattern_count": len(pattern_names),
            },
        )

    def _send_json_reply(self, path_name: str, address: tuple[str, int], payload: dict[str, object]) -> None:
        runtime = self._runtimes.get(path_name)
        if runtime is None or runtime.udp_listener is None:
            self.signals.log_message.emit(f"[{path_name}] could not send JSON reply; listener is not running")
            return
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        runtime.udp_listener.send(encoded, address)
        action = str(payload.get("action", "")).strip() or "unknown"
        status = str(payload.get("status", "")).strip() or "unknown"
        line = f"[{path_name} udp {address[0]}:{address[1]}] sent action={action} status={status}"
        self.signals.path_udp_log.emit(path_name, line)
        self.signals.log_message.emit(f"[{path_name}] sent UDP reply for '{action}' with status '{status}'")

    def _handle_prep_patterns_request(
        self,
        request_path_name: str,
        schema_name: str,
        exp_id: str,
        seq_num: int,
        reply_address: tuple[str, int] | None,
    ) -> None:
        photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
        if not photostim_path:
            if reply_address is not None:
                self._send_json_reply(
                    request_path_name,
                    reply_address,
                    {
                        "action": "prep_patterns",
                        "status": "error",
                        "error": "No photostim path configured",
                    },
                )
            else:
                self.signals.log_message.emit("[config] prep_patterns skipped: no photostim path configured")
            return

        schema_path = self._resolve_schema_path(schema_name, exp_id)
        self.signals.log_message.emit("--------------------")
        self.signals.log_message.emit("Registering full trial plan for per-trial photostim preparation")
        self.signals.log_message.emit(f"Loading schema: {schema_path}")
        project = load_schema(schema_path)
        self._validate_schema_for_photostim(project, [seq_num])
        runtime = self._runtimes[photostim_path]
        prep_state = runtime.prepared_photostim
        tracking = runtime.experiment_tracking
        if tracking.exp_id != exp_id:
            raise ValueError(
                "prep_patterns requires update_experiment_params for the same expID before prep so the full trial order is known."
            )
        if not tracking.trial_condition_indices:
            raise ValueError(
                "prep_patterns requires update_experiment_params to include trial_condition_indices for the full experiment trial order."
            )
        # Registration is metadata-only, but it supersedes every previous
        # per-trial mapping so a retried registration cannot reuse stale groups.
        prep_state.reset()
        prep_state.schema_path = schema_path
        prep_state.schema_name = schema_name
        prep_state.exp_id = exp_id

        sequence_names = list(project.sequences.keys())
        planned_trial_seq_nums: list[int | None] = []
        skipped_non_opto_trials: list[dict[str, int]] = []
        for trial_order_idx, condition_index in enumerate(tracking.trial_condition_indices):
            condition_payload = tracking.stimulus_conditions[condition_index]
            resolved_seq_num, reason = self._condition_opto_seq_num(condition_payload, len(sequence_names))
            if resolved_seq_num is None:
                if not self._condition_is_non_opto(reason):
                    raise ValueError(
                        f"trial_condition_indices[{trial_order_idx}] -> condition {condition_index} is invalid for photostim prep: {reason}"
                    )
                skipped_non_opto_trials.append(
                    {
                        "trial_index": int(trial_order_idx),
                        "condition_index": int(condition_index),
                    }
                )
                planned_trial_seq_nums.append(None)
                continue
            planned_trial_seq_nums.append(int(resolved_seq_num))
        if not any(seq_num is not None for seq_num in planned_trial_seq_nums):
            raise ValueError("prep_patterns did not find any planned trials with an enabled opto_2p feature.")
        prep_state.planned_trial_seq_nums = list(planned_trial_seq_nums)
        prep_state.phase_mask_batch_status = "registered"
        prep_state.phase_mask_batch_error = ""
        self._clear_pending_photostim_trial_state(prep_state)
        self.signals.log_message.emit(
            f"[{photostim_path}] registered {len(planned_trial_seq_nums)} planned trial(s) for per-trial photostim preparation; "
            "no ScanImage masks or analogue waveforms were generated."
        )
        if self.online_analysis_enabled() and not self._configure_online_analysis_if_possible():
            with self._online_analysis.lock:
                detail = self._online_analysis.last_error
            raise RuntimeError(
                "Online analysis ROI allocation must complete while ScanImage is idle before trials begin."
                + (f" ScanImage reported: {detail}" if detail else "")
            )
        payload = {
            "action": "prep_patterns",
            "status": "ready",
            "schema_name": schema_name,
            "expID": exp_id,
            "seq_num": seq_num,
            "preparation_mode": "per_trial",
            "planned_trial_seq_nums": list(planned_trial_seq_nums),
            "skipped_non_opto_trials": list(skipped_non_opto_trials),
            "prepared_seq_nums": [],
            "prepared_sequence_names": [],
            "pattern_names": [],
            "stimulus_groups": [],
        }
        if reply_address is not None:
            self._send_json_reply(request_path_name, reply_address, payload)
        else:
            self.signals.log_message.emit(f"[config] gui prep_patterns result={payload}")

    def _handle_trigger_photo_stim_request(
        self,
        request_path_name: str,
        schema_name: str,
        exp_id: str,
        seq_num: int,
        reply_address: tuple[str, int] | None,
    ) -> None:
        photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
        if not photostim_path:
            payload = {
                "action": "trigger_photo_stim",
                "status": "error",
                "error": "No photostim path configured",
            }
            if reply_address is not None:
                self._send_json_reply(request_path_name, reply_address, payload)
            else:
                self.signals.log_message.emit("[config] trigger_photo_stim skipped: no photostim path configured")
            return

        schema_path = self._resolve_schema_path(schema_name, exp_id)
        self.signals.log_message.emit(f"Loading schema: {schema_path}")
        project = load_schema(schema_path)
        self._validate_schema_for_photostim(project, [seq_num])
        runtime = self._runtimes[photostim_path]
        prep_state = runtime.prepared_photostim
        if prep_state.schema_path != schema_path or prep_state.schema_name != schema_name or prep_state.exp_id != exp_id:
            raise ValueError("trigger_photo_stim requires matching prepared photostim state. Run prep_patterns first.")
        if prep_state.prepared_trial_start_index is not None:
            raise ValueError(
                "Per-trial photostim is already armed by start_trial. "
                "Do not send trigger_photo_stim; start the physical trial only after start_trial returns ready."
            )
        if prep_state.phase_mask_batch_status == "preparing":
            raise ValueError("Phase-mask batch preparation is still in progress.")
        if prep_state.phase_mask_batch_status == "error":
            raise ValueError(f"Phase-mask batch preparation failed: {prep_state.phase_mask_batch_error or 'unknown error'}")
        if not prep_state.sequence_to_stimulus_group:
            raise ValueError("No prepared stimulus group mapping is available. Run prep_patterns first.")
        current_trial_index = runtime.experiment_tracking.current_trial_order_index
        if prep_state.planned_trial_seq_nums and current_trial_index is not None:
            if current_trial_index < 0 or current_trial_index >= len(prep_state.planned_trial_seq_nums):
                raise ValueError(f"Current trial index {current_trial_index} is outside the planned trial list.")
            planned_seq_num = prep_state.planned_trial_seq_nums[current_trial_index]
            if planned_seq_num is None:
                raise ValueError(f"Current trial index {current_trial_index} is not an opto trial.")
            if planned_seq_num != seq_num:
                raise ValueError(
                    f"trigger_photo_stim seq_num={seq_num} does not match planned seq_num={planned_seq_num} "
                    f"for trial {current_trial_index}."
                )
            if current_trial_index not in prep_state.prepared_opto_trial_indices:
                raise ValueError(
                    f"Trial {current_trial_index} is outside prepared phase-mask batch "
                    f"{prep_state.phase_mask_batch_index} "
                    f"(prepared opto trials={prep_state.prepared_opto_trial_indices})."
                )

        sequence_name, stimulus_group_nums, trigger_times_s, stimulus_pattern_numbers = self._resolve_trigger_groups(
            project,
            seq_num,
            prep_state.sequence_to_stimulus_groups,
        )

        def worker() -> None:
            ok = self._run_action(
                photostim_path,
                "json trigger_photo_stim" if reply_address is not None else "gui trigger_photo_stim",
                lambda name: self._trigger_photo_stim_checked(
                    name,
                    stimulus_group_nums,
                    trigger_times_s,
                    stimulus_pattern_numbers,
                    sequence_name,
                    request_path_name=request_path_name if reply_address is not None else None,
                    reply_address=reply_address,
                    schema_name=schema_name,
                    exp_id=exp_id,
                    seq_num=seq_num,
                ),
            )
            prep_state_local = self._runtimes[photostim_path].prepared_photostim
            status = "ready" if ok else "error"
            payload = {
                "action": "trigger_photo_stim",
                "status": status,
                "schema_name": schema_name,
                "expID": exp_id,
                "seq_num": seq_num,
                "sequence_name": sequence_name,
                "stimulus_group_count": len(stimulus_group_nums),
            }
            if ok:
                insert_position = prep_state_local.triggered_insert_position
                idle_position = prep_state_local.triggered_idle_position
                prep_state_local.triggered_seq_num = seq_num
                prep_state_local.triggered_sequence_name = sequence_name
                prep_state_local.triggered_stimulus_groups = list(stimulus_group_nums)
                self.signals.log_message.emit(
                    f"[{photostim_path}] triggered sequence '{sequence_name}' via {len(stimulus_group_nums)} stimulus groups "
                    f"(insert_position={insert_position}, idle_position={idle_position})"
                )
            else:
                payload["error"] = self._matlab_connection_error(
                    request_path_name,
                    RuntimeError("trigger_photo_stim failed"),
                )

            if reply_address is not None:
                self._send_json_reply(request_path_name, reply_address, payload)
            else:
                self.signals.log_message.emit(f"[config] gui trigger_photo_stim result={payload}")

        threading.Thread(target=worker, daemon=True).start()

    def _handle_check_idle_request(
        self,
        request_path_name: str,
        reply_address: tuple[str, int] | None,
    ) -> None:
        photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
        if not photostim_path:
            payload = {
                "action": "check_idle",
                "status": "error",
                "error": "No photostim path configured",
            }
            if reply_address is not None:
                self._send_json_reply(request_path_name, reply_address, payload)
            else:
                self.signals.log_message.emit("[config] check_idle skipped: no photostim path configured")
            return

        def worker() -> None:
            ok = self._run_action(
                photostim_path,
                "json check_idle" if reply_address is not None else "gui check_idle",
                lambda name: self._check_photostim_idle(name, request_path_name, reply_address),
            )
            if not ok and reply_address is None:
                self.signals.log_message.emit("[config] gui check_idle failed")
            elif not ok and reply_address is not None:
                self._send_json_reply(
                    request_path_name,
                    reply_address,
                    {
                        "action": "check_idle",
                        "status": "error",
                        "error": self._matlab_connection_error(
                            photostim_path,
                            RuntimeError("check_idle failed"),
                        ),
                    },
                )

        threading.Thread(target=worker, daemon=True).start()

    def _resolve_trigger_groups(
        self,
        project,
        seq_num: int,
        sequence_to_stimulus_groups: dict[str, list[int]],
    ) -> tuple[str, list[int], list[float], list[int]]:
        sequence_names = list(project.sequences.keys())
        if not sequence_names:
            raise ValueError("Schema does not contain any sequences")
        if seq_num < 0 or seq_num >= len(sequence_names):
            raise IndexError(f"seq_num {seq_num} is out of range for {len(sequence_names)} sequence(s)")

        sequence_name = sequence_names[seq_num]
        if sequence_name not in sequence_to_stimulus_groups:
            raise ValueError(f"Sequence '{sequence_name}' has not been prepared yet.")
        sequence = project.sequences[sequence_name]
        stimulus_group_nums = list(sequence_to_stimulus_groups[sequence_name])
        photostim_path = self.machine_config.photostim_path if self.machine_config is not None else None
        if not photostim_path:
            raise ValueError("No photostim path configured")
        block_duration_s = self._runtimes[photostim_path].path_config.sequence_block_duration_s
        if block_duration_s <= 0:
            raise ValueError("Configured sequence block duration must be positive.")

        planned_group_nums: list[int] = []
        trigger_times_s: list[float] = []
        stimulus_pattern_numbers: list[int] = []
        schema_pattern_names = list(project.patterns.keys())
        sequence_end_s = 0.0
        for step in sequence.steps:
            pattern = project.patterns[step.pattern]
            sequence_end_s = max(sequence_end_s, float(step.start_s) + float(pattern.duration_s))
        expected_block_count = max(1, int(math.ceil(sequence_end_s / block_duration_s)))
        if expected_block_count != len(stimulus_group_nums):
            raise ValueError(
                f"Prepared block mapping for sequence '{sequence_name}' contains {len(stimulus_group_nums)} groups but {expected_block_count} are required."
            )

        for block_idx, stimulus_group_num in enumerate(stimulus_group_nums):
            block_start_s = block_idx * block_duration_s
            block_end_s = block_start_s + block_duration_s
            planned_group_nums.append(stimulus_group_num)

            representative_pattern_num = 0
            for step in sequence.steps:
                pattern = project.patterns[step.pattern]
                step_start_s = float(step.start_s)
                step_end_s = step_start_s + float(pattern.duration_s)
                if min(block_end_s, step_end_s) > max(block_start_s, step_start_s):
                    representative_pattern_num = schema_pattern_names.index(step.pattern) + 1
                    break
            stimulus_pattern_numbers.append(representative_pattern_num)

        planned_group_nums.append(2)
        trigger_times_s = [block_duration_s * idx for idx in range(len(planned_group_nums))]
        return sequence_name, planned_group_nums, trigger_times_s, stimulus_pattern_numbers

    def _apply_trigger_sequence(self, path_name: str, stimulus_group_nums: list[int]) -> None:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_trigger_photostim_command(
                    runtime.path_config,
                    stimulus_group_nums,
                ),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.status = "photostim triggered"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)
            return lines

    def _extract_marker_int(self, lines: list[str], marker_name: str) -> int | None:
        marker = None
        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            if line == marker_name:
                marker = marker_name
                continue
            if marker == marker_name:
                try:
                    return int(float(line))
                except ValueError:
                    return None
        return None

    @staticmethod
    def _extract_marker_json(lines: list[str], marker_name: str) -> object | None:
        prefix = f"{marker_name}:"
        for raw_line in lines:
            line = raw_line.strip()
            if line.startswith(prefix):
                try:
                    return json.loads(line[len(prefix) :])
                except json.JSONDecodeError:
                    return None
        return None

    def _abort_photo_stim(self, path_name: str) -> None:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_abort_photostim_command(runtime.path_config),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            runtime.prepared_photostim.triggered_seq_num = None
            runtime.prepared_photostim.triggered_sequence_name = ""
            runtime.prepared_photostim.triggered_stimulus_groups = []
            runtime.prepared_photostim.triggered_insert_position = None
            runtime.prepared_photostim.triggered_idle_position = None
            runtime.prepared_photostim.remaining_expected_triggers = None
            runtime.prepared_photostim.ready_sequence_position = None
            runtime.prepared_photostim.ready_completed_sequences = None
            runtime.status = "photostim aborted"
            self.signals.path_status.emit(path_name, runtime.status)
            self._emit_lines(path_name, lines)
        self._cancel_software_trigger(path_name)
        self._cancel_waveform_monitor(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_stop_trial_waveform_command(runtime.path_config),
                timeout_s=runtime.path_config.command_timeout_s,
            )
        self._emit_lines(path_name, lines)

    def _query_photostim_sequence_state(self, path_name: str) -> tuple[bool, int | None, list[int], int | None, str]:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_photostim_sequence_status_command(runtime.path_config),
                timeout_s=runtime.path_config.command_timeout_s,
            )
        active = False
        position: int | None = None
        sequence: list[int] = []
        completed_sequences: int | None = None
        status_text = ""
        marker = None
        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            if line in {
                "PHOTOSTIM_ACTIVE",
                "PHOTOSTIM_SEQUENCE_POSITION",
                "PHOTOSTIM_COMPLETED_SEQUENCES",
                "PHOTOSTIM_SEQUENCE_SELECTED",
                "PHOTOSTIM_STATUS_TEXT",
                "PHOTOSTIM_STATUS_READY",
            }:
                marker = line
                continue
            if marker == "PHOTOSTIM_ACTIVE":
                try:
                    active = bool(int(float(line)))
                except ValueError:
                    active = False
            elif marker == "PHOTOSTIM_SEQUENCE_POSITION":
                try:
                    position = int(float(line))
                except ValueError:
                    position = None
            elif marker == "PHOTOSTIM_COMPLETED_SEQUENCES":
                try:
                    completed_sequences = int(float(line))
                except ValueError:
                    completed_sequences = None
            elif marker == "PHOTOSTIM_SEQUENCE_SELECTED":
                try:
                    sequence.extend(int(float(part)) for part in line.split())
                except ValueError:
                    pass
            elif marker == "PHOTOSTIM_STATUS_TEXT":
                status_text = line
        return active, position, sequence, completed_sequences, status_text

    def _check_photostim_idle(
        self,
        path_name: str,
        request_path_name: str | None = None,
        reply_address: tuple[str, int] | None = None,
    ) -> None:
        runtime = self._ensure_session(path_name)
        prep_state = runtime.prepared_photostim
        if prep_state.phase_mask_batch_status == "preparing":
            payload: dict[str, object] = {
                "action": "check_idle",
                "status": "ready",
                "idle": False,
                "running": True,
                "reason": "preparing_phase_mask_batch",
                "expected_idle_after_s": 1.0,
                "phase_mask_batch_status": prep_state.phase_mask_batch_status,
                "phase_mask_batch_index": prep_state.phase_mask_batch_index,
                "phase_mask_batch_size": prep_state.phase_mask_batch_size,
            }
            self.signals.log_message.emit(
                f"[{path_name}] check_idle -> idle=0 running=1 reason=preparing_phase_mask_batch "
                f"batch={prep_state.phase_mask_batch_index}"
            )
            if reply_address is not None and request_path_name is not None:
                self._send_json_reply(request_path_name, reply_address, payload)
            return
        if prep_state.phase_mask_batch_status == "error":
            payload = {
                "action": "check_idle",
                "status": "error",
                "idle": False,
                "running": False,
                "reason": "phase_mask_batch_error",
                "error": prep_state.phase_mask_batch_error or "Phase-mask batch preparation failed.",
                "phase_mask_batch_status": prep_state.phase_mask_batch_status,
                "phase_mask_batch_index": prep_state.phase_mask_batch_index,
                "phase_mask_batch_size": prep_state.phase_mask_batch_size,
            }
            self.signals.log_message.emit(
                f"[{path_name}] ERROR: check_idle phase-mask batch error: {payload['error']}"
            )
            if reply_address is not None and request_path_name is not None:
                self._send_json_reply(request_path_name, reply_address, payload)
            return
        active, position, sequence, completed_sequences, status_text = self._query_photostim_sequence_state(path_name)
        idle_position = prep_state.triggered_idle_position
        insert_position = prep_state.triggered_insert_position
        block_duration_s = float(runtime.path_config.sequence_block_duration_s)
        has_pending_trial = idle_position is not None and insert_position is not None
        expected_idle_after_s: float | None = None
        if not active:
            idle = True
            running = False
            reason = "photostim_inactive"
            expected_idle_after_s = 0.0
        elif not has_pending_trial:
            idle = True
            running = False
            reason = "no_pending_trial"
            expected_idle_after_s = 0.0
        elif position is None:
            idle = False
            running = True
            reason = "pending_trial_unknown_position"
        elif position >= idle_position:
            idle = True
            running = False
            reason = "terminal_idle_park_reached"
            expected_idle_after_s = 0.0
        elif position < insert_position:
            idle = False
            running = True
            reason = "waiting_for_trial_start"
        else:
            idle = False
            running = True
            reason = "trial_running_or_armed"
            expected_idle_after_s = max(0, idle_position - position) * block_duration_s

        payload: dict[str, object] = {
            "action": "check_idle",
            "status": "ready",
            "idle": idle,
            "running": running,
            "reason": reason,
            "expected_idle_after_s": expected_idle_after_s,
            "photostim_active": active,
            "sequence_position": position,
            "completed_sequences": completed_sequences,
            "photostim_status": status_text,
            "triggered_seq_num": prep_state.triggered_seq_num,
            "triggered_sequence_name": prep_state.triggered_sequence_name,
            "triggered_insert_position": insert_position,
            "triggered_idle_position": idle_position,
            "triggered_stimulus_group_count": len(prep_state.triggered_stimulus_groups),
            "phase_mask_batch_status": prep_state.phase_mask_batch_status,
            "phase_mask_batch_index": prep_state.phase_mask_batch_index,
            "phase_mask_batch_size": prep_state.phase_mask_batch_size,
            "prepared_trial_start_index": prep_state.prepared_trial_start_index,
            "prepared_trial_stop_index": prep_state.prepared_trial_stop_index,
            "prepared_opto_trial_indices": list(prep_state.prepared_opto_trial_indices),
            "phase_mask_pattern_count": len(prep_state.phase_mask_batch_pattern_names),
        }
        self.signals.log_message.emit(
            f"[{path_name}] check_idle -> idle={int(idle)} running={int(running)} "
            f"position={'NaN' if position is None else position} "
            f"idle_position={'NaN' if idle_position is None else idle_position} "
            f"reason={reason} "
            f"expected_idle_after_s={'NaN' if expected_idle_after_s is None else f'{expected_idle_after_s:.3f}'} "
            f"phase_mask_batch={prep_state.phase_mask_batch_index}:{prep_state.phase_mask_batch_status}"
        )
        if reply_address is not None and request_path_name is not None:
            self._send_json_reply(request_path_name, reply_address, payload)

    def _get_waveform_test_preview(self, path_name: str) -> tuple[bool, int | None, list[int]]:
        active, position, sequence, _, _ = self._query_photostim_sequence_state(path_name)
        return active, position, sequence

    def _cancel_software_trigger(self, path_name: str) -> None:
        runtime = self._runtimes[path_name]
        if runtime.software_trigger_stop is not None:
            runtime.software_trigger_stop.set()
        runtime.software_trigger_stop = None
        runtime.software_trigger_thread = None

    def _cancel_waveform_monitor(self, path_name: str) -> None:
        runtime = self._runtimes[path_name]
        if runtime.waveform_monitor_stop is not None:
            runtime.waveform_monitor_stop.set()
        runtime.waveform_monitor_stop = None
        runtime.waveform_monitor_thread = None

    def _query_trial_waveform_status(
        self, path_name: str
    ) -> tuple[bool, bool, bool, float | None, int, str, str, dict[str, object] | None]:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_trial_waveform_status_command(runtime.path_config),
                timeout_s=runtime.path_config.command_timeout_s,
            )
        active = False
        done = True
        started = False
        started_wall_time: float | None = None
        callback_count = 0
        callback_snapshot_status = "not_run"
        callback_error = ""
        integration_snapshot: dict[str, object] | None = None
        marker = None
        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            if line in {
                "TRIAL_WAVEFORM_TASK_ACTIVE",
                "TRIAL_WAVEFORM_TASK_DONE",
                "TRIAL_WAVEFORM_TASK_STARTED",
                "TRIAL_WAVEFORM_TASK_STARTED_WALL_TIME",
                "TRIAL_WAVEFORM_CALLBACK_COUNT",
                "TRIAL_WAVEFORM_CALLBACK_SNAPSHOT_STATUS",
                "TRIAL_WAVEFORM_CALLBACK_ERROR",
                "TRIAL_WAVEFORM_INTEGRATION_SNAPSHOT_JSON",
                "TRIAL_WAVEFORM_STATUS_READY",
            }:
                marker = line
                continue
            if marker == "TRIAL_WAVEFORM_TASK_ACTIVE":
                try:
                    active = bool(int(float(line)))
                except ValueError:
                    active = False
            elif marker == "TRIAL_WAVEFORM_TASK_DONE":
                try:
                    done = bool(int(float(line)))
                except ValueError:
                    done = True
            elif marker == "TRIAL_WAVEFORM_TASK_STARTED":
                try:
                    started = bool(int(float(line)))
                except ValueError:
                    started = False
            elif marker == "TRIAL_WAVEFORM_TASK_STARTED_WALL_TIME":
                try:
                    candidate = float(line)
                except ValueError:
                    candidate = float("nan")
                if candidate > 0:
                    started_wall_time = candidate
            elif marker == "TRIAL_WAVEFORM_CALLBACK_COUNT":
                try:
                    callback_count = int(float(line))
                except ValueError:
                    callback_count = 0
            elif marker == "TRIAL_WAVEFORM_CALLBACK_SNAPSHOT_STATUS":
                callback_snapshot_status = line
            elif marker == "TRIAL_WAVEFORM_CALLBACK_ERROR":
                callback_error = line
            elif marker == "TRIAL_WAVEFORM_INTEGRATION_SNAPSHOT_JSON":
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    payload = None
                if isinstance(payload, dict):
                    integration_snapshot = payload
        return (
            active,
            done,
            started,
            started_wall_time,
            callback_count,
            callback_snapshot_status,
            callback_error,
            integration_snapshot,
        )

    def _query_raw_vdaq_do_test_status(self, path_name: str) -> tuple[bool, bool]:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_raw_vdaq_do_test_status_command(),
                timeout_s=runtime.path_config.command_timeout_s,
            )
        active = False
        done = True
        marker = None
        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue
            if line in {"RAW_VDAQ_DO_TEST_ACTIVE", "RAW_VDAQ_DO_TEST_DONE", "RAW_VDAQ_DO_TEST_STATUS_READY"}:
                marker = line
                continue
            if marker == "RAW_VDAQ_DO_TEST_ACTIVE":
                try:
                    active = bool(int(float(line)))
                except ValueError:
                    active = False
            elif marker == "RAW_VDAQ_DO_TEST_DONE":
                try:
                    done = bool(int(float(line)))
                except ValueError:
                    done = True
        return active, done

    def _prepare_trial_waveform(self, path_name: str, trigger_times_s: list[float], external_start: bool) -> None:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_prepare_trial_waveform_command(runtime.path_config, trigger_times_s, external_start),
                timeout_s=runtime.path_config.command_timeout_s,
            )
            if external_start:
                lines.extend(
                    runtime.session.eval(
                        build_arm_trial_waveform_command(runtime.path_config),
                        timeout_s=runtime.path_config.command_timeout_s,
                    )
                )
        self._emit_lines(path_name, lines)

    def _start_trial_waveform(self, path_name: str) -> None:
        runtime = self._ensure_session(path_name)
        with runtime.lock:
            assert runtime.session is not None
            lines = runtime.session.eval(
                build_start_trial_waveform_command(runtime.path_config),
                timeout_s=runtime.path_config.command_timeout_s,
            )
        self._emit_lines(path_name, lines)

    def _start_waveform_software_playback(
        self,
        path_name: str,
        sequence_name: str,
        request_path_name: str | None = None,
        reply_address: tuple[str, int] | None = None,
        schema_name: str | None = None,
        exp_id: str | None = None,
        seq_num: int | None = None,
    ) -> None:
        self._cancel_waveform_monitor(path_name)
        runtime = self._runtimes[path_name]
        stop_event = threading.Event()
        runtime.waveform_monitor_stop = stop_event

        def worker() -> None:
            try:
                self._start_trial_waveform(path_name)
                self._monitor_waveform_completion(
                    path_name,
                    sequence_name,
                    stop_event,
                    request_path_name=request_path_name,
                    reply_address=reply_address,
                    schema_name=schema_name,
                    exp_id=exp_id,
                    seq_num=seq_num,
                    wait_for_start=True,
                )
            finally:
                runtime.waveform_monitor_stop = None
                runtime.waveform_monitor_thread = None

        thread = threading.Thread(target=worker, daemon=True)
        runtime.waveform_monitor_thread = thread
        thread.start()

    def _start_waveform_external_monitor(
        self,
        path_name: str,
        sequence_name: str,
        request_path_name: str | None = None,
        reply_address: tuple[str, int] | None = None,
        schema_name: str | None = None,
        exp_id: str | None = None,
        seq_num: int | None = None,
    ) -> None:
        self._cancel_waveform_monitor(path_name)
        runtime = self._runtimes[path_name]
        stop_event = threading.Event()
        runtime.waveform_monitor_stop = stop_event

        def worker() -> None:
            try:
                self._monitor_waveform_completion(
                    path_name,
                    sequence_name,
                    stop_event,
                    request_path_name=request_path_name,
                    reply_address=reply_address,
                    schema_name=schema_name,
                    exp_id=exp_id,
                    seq_num=seq_num,
                    wait_for_start=True,
                )
            finally:
                runtime.waveform_monitor_stop = None
                runtime.waveform_monitor_thread = None

        thread = threading.Thread(target=worker, daemon=True)
        runtime.waveform_monitor_thread = thread
        thread.start()

    def _start_test_waveform_external_monitor(
        self,
        path_name: str,
        position_before: int | None,
        completed_before: int | None,
        expected_duration_s: float,
    ) -> None:
        runtime = self._runtimes[path_name]
        stop_event = threading.Event()

        def worker() -> None:
            start_deadline = time.monotonic() + 30.0
            waveform_started = False
            while not stop_event.is_set() and time.monotonic() < start_deadline:
                active, done = self._query_raw_vdaq_do_test_status(path_name)
                if active or not done:
                    waveform_started = True
                    self.signals.log_message.emit(f"[{path_name}] External waveform start detected")
                    break
                time.sleep(0.02)
            if not waveform_started:
                self.signals.log_message.emit(
                    f"[{path_name}] ERROR: External waveform start was not detected on {runtime.path_config.trial_waveform_start_trigger_port}"
                )
                self.signals.waveform_test_result.emit(
                    path_name,
                    0 if position_before is None else position_before,
                    0 if position_before is None else position_before,
                    0,
                )
                return

            finish_wait = time.monotonic() + max(2.0, expected_duration_s + 2.0)
            while not stop_event.is_set() and time.monotonic() < finish_wait:
                time.sleep(0.05)

            active_after, position_after, _, completed_after, _ = self._query_photostim_sequence_state(path_name)
            delivered_count = self._sequence_position_delta(position_before, position_after)
            waveform_advanced = False
            if position_before is not None and position_after is not None and position_after > position_before:
                waveform_advanced = True
            if (
                not waveform_advanced
                and completed_before is not None
                and completed_after is not None
                and completed_after > completed_before
            ):
                waveform_advanced = True
            self.signals.log_message.emit(f"[{path_name}] Photostim active after external waveform test: {int(active_after)}")
            self.signals.log_message.emit(
                f"[{path_name}] Photostim sequence position after external waveform test: "
                + ("NaN" if position_after is None else str(position_after))
            )
            self.signals.log_message.emit(
                f"[{path_name}] Photostim completed sequences after external waveform test: "
                + ("NaN" if completed_after is None else str(completed_after))
            )
            self.signals.log_message.emit(
                f"[{path_name}] Photostim sequence position summary: "
                + ("NaN" if position_before is None else str(position_before))
                + " -> "
                + ("NaN" if position_after is None else str(position_after))
            )
            self.signals.log_message.emit(f"[{path_name}] Photostim sequence position delta: {delivered_count}")
            self.signals.log_message.emit(f"[{path_name}] Waveform external-start advanced photostim: {int(waveform_advanced)}")
            self.signals.log_message.emit(f"[{path_name}] Waveform external-start advanced photostim count: {delivered_count}")
            self.signals.waveform_test_result.emit(
                path_name,
                0 if position_before is None else position_before,
                0 if position_after is None else position_after,
                delivered_count,
            )

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def _monitor_waveform_completion(
        self,
        path_name: str,
        sequence_name: str,
        stop_event: threading.Event,
        request_path_name: str | None = None,
        reply_address: tuple[str, int] | None = None,
        schema_name: str | None = None,
        exp_id: str | None = None,
        seq_num: int | None = None,
        wait_for_start: bool = False,
    ) -> None:
        runtime = self._runtimes[path_name]
        prep_state = runtime.prepared_photostim
        trial_start_marked = not wait_for_start

        def mark_trial_start_once() -> None:
            nonlocal trial_start_marked
            if trial_start_marked:
                return
            trial_start_marked = True
            try:
                self._mark_online_analysis_trial_start()
            except Exception as exc:
                self.signals.log_message.emit(f"[online analysis] trial-start hook warning: {exc}")

        if wait_for_start:
            start_deadline = time.monotonic() + 30.0
            last_callback_count: int | None = None
            last_callback_status: str | None = None
            last_callback_error: str | None = None
            while not stop_event.is_set() and time.monotonic() < start_deadline:
                (
                    active,
                    done,
                    started,
                    started_wall_time,
                    callback_count,
                    callback_status,
                    callback_error,
                    integration_snapshot,
                ) = self._query_trial_waveform_status(path_name)
                if callback_count != last_callback_count:
                    self.signals.log_message.emit(
                        f"[{path_name}] waveform callback count={callback_count}, "
                        f"snapshot_status={callback_status}"
                    )
                    last_callback_count = callback_count
                if callback_status != last_callback_status:
                    self.signals.log_message.emit(
                        f"[{path_name}] waveform callback snapshot status={callback_status}"
                    )
                    last_callback_status = callback_status
                if callback_error != last_callback_error:
                    if callback_error:
                        self.signals.log_message.emit(
                            f"[{path_name}] waveform callback snapshot error: {callback_error}"
                        )
                    last_callback_error = callback_error
                if started:
                    self.signals.simple_status_message.emit(
                        f"Photostim sequence triggered: sequence '{sequence_name}'"
                    )
                    if started_wall_time is None and integration_snapshot is None:
                        mark_trial_start_once()
                    else:
                        self._mark_online_analysis_trial_start(started_wall_time, integration_snapshot)
                    trial_start_marked = True
                    break
                time.sleep(0.02)

        mismatch_message = self._finalize_pending_photostim_check(
            path_name,
            "Waveform trigger count check",
            on_start=None,
        )
        if wait_for_start and not trial_start_marked:
            self.signals.log_message.emit(
                f"[{path_name}] ERROR: waveform external start was not detected for sequence '{sequence_name}'"
            )
            self.signals.log_message.emit(
                f"[{path_name}] waveform start diagnostics: callback_count="
                f"{last_callback_count if 'last_callback_count' in locals() else 'unknown'}, "
                f"snapshot_status={last_callback_status if 'last_callback_status' in locals() else 'unknown'}, "
                f"callback_error={last_callback_error if 'last_callback_error' in locals() else ''}"
            )
        if (
            mismatch_message is not None
            and self.ignore_incomplete_trigger_checkbox.isChecked()
            and request_path_name is not None
            and reply_address is not None
        ):
            payload = {
                "action": "trigger_photo_stim",
                "status": "error",
                "phase": "completion_check",
                "schema_name": schema_name,
                "expID": exp_id,
                "seq_num": seq_num,
                "sequence_name": sequence_name,
                "error": mismatch_message,
            }
            self._send_json_reply(request_path_name, reply_address, payload)

    def _wait_for_expected_photostim_completion(
        self,
        path_name: str,
        ready_position: int | None,
        ready_completed_sequences: int | None,
        expected_remaining: int,
        timeout_s: float = 2.0,
        on_start: Callable[[], None] | None = None,
    ) -> tuple[bool, int | None, int | None, int]:
        deadline = time.monotonic() + timeout_s
        last_active = False
        last_position: int | None = None
        last_completed: int | None = None
        max_delivered = 0
        start_marked = False
        while time.monotonic() < deadline:
            active, current_position, _, completed_sequences, _ = self._query_photostim_sequence_state(path_name)
            last_active = active
            last_position = current_position
            last_completed = completed_sequences
            if ready_position is not None and current_position is not None:
                delivered = max(0, current_position - ready_position)
                if delivered > max_delivered:
                    max_delivered = delivered
            else:
                delivered = 0
            if not start_marked:
                if delivered > 0 or (
                    ready_completed_sequences is not None
                    and completed_sequences is not None
                    and completed_sequences > ready_completed_sequences
                ):
                    start_marked = True
                    if on_start is not None:
                        on_start()
            if (
                ready_completed_sequences is not None
                and completed_sequences is not None
                and completed_sequences > ready_completed_sequences
                and not active
            ):
                return active, current_position, completed_sequences, expected_remaining
            if max_delivered >= expected_remaining:
                return active, current_position, completed_sequences, max_delivered
            time.sleep(0.02)
        return last_active, last_position, last_completed, max_delivered

    def _finalize_pending_photostim_check(
        self,
        path_name: str,
        label: str,
        on_start: Callable[[], None] | None = None,
    ) -> str | None:
        runtime = self._ensure_session(path_name)
        prep_state = runtime.prepared_photostim
        expected_remaining = prep_state.remaining_expected_triggers
        ready_position = prep_state.ready_sequence_position
        ready_completed = prep_state.ready_completed_sequences
        if expected_remaining is None or ready_position is None:
            return None
        timeout_s = 2.0
        if prep_state.waveform_expected_done_time_s is not None:
            timeout_s = max(timeout_s, float(prep_state.waveform_expected_done_time_s) + 1.0)
        active, current_position, completed_sequences, max_delivered = self._wait_for_expected_photostim_completion(
            path_name,
            ready_position,
            ready_completed,
            expected_remaining,
            timeout_s=timeout_s,
            on_start=on_start,
        )
        if (
            ready_completed is not None
            and completed_sequences is not None
            and completed_sequences > ready_completed
            and not active
        ):
            delivered_triggers = expected_remaining
        else:
            delivered_triggers = min(max_delivered, expected_remaining)
        if self._debug_category_enabled.get("software_trigger_count", True):
            self.signals.log_message.emit(
                f"[{path_name}] {label}: {delivered_triggers} stimuli delivered, {expected_remaining} expected"
            )
        prep_state.remaining_expected_triggers = None
        prep_state.ready_sequence_position = None
        prep_state.ready_completed_sequences = None
        prep_state.waveform_expected_done_time_s = None
        if delivered_triggers != expected_remaining:
            return f"{delivered_triggers} stimuli delivered, {expected_remaining} expected"
        return None

    def _trigger_photo_stim_checked(
        self,
        path_name: str,
        stimulus_group_nums: list[int],
        trigger_times_s: list[float],
        stimulus_pattern_numbers: list[int],
        sequence_name: str,
        request_path_name: str | None = None,
        reply_address: tuple[str, int] | None = None,
        schema_name: str | None = None,
        exp_id: str | None = None,
        seq_num: int | None = None,
    ) -> None:
        if not stimulus_group_nums:
            raise ValueError("No prepared stimulus groups are available for this sequence.")
        trigger_started = time.perf_counter()
        self.signals.log_message.emit(
            f"[{path_name}] TIMING trigger/waveform setup begin: "
            f"groups={len(stimulus_group_nums)} pulses={len(trigger_times_s)}"
        )
        runtime = self._ensure_session(path_name)
        prep_state = runtime.prepared_photostim
        self._cancel_software_trigger(path_name)
        self._cancel_waveform_monitor(path_name)
        if len(trigger_times_s) != len(stimulus_group_nums):
            raise ValueError("Trigger timing does not match the planned triggered stimulus sequence.")
        if runtime.path_config.warmup_first_mask:
            warmup_group_num = stimulus_group_nums[0] - 1
            self.signals.log_message.emit(
                f"[{path_name}] triggering zero-power first-mask warm-up group {warmup_group_num}"
            )
            with runtime.lock:
                assert runtime.session is not None
                warmup_lines = runtime.session.eval(
                    build_warmup_photostim_command(runtime.path_config, warmup_group_num),
                    timeout_s=runtime.path_config.command_timeout_s,
                )
            self._emit_lines(path_name, warmup_lines)
            self.signals.log_message.emit(
                f"[{path_name}] zero-power first-mask warm-up completed"
            )
        trigger_lines = self._apply_trigger_sequence(path_name, stimulus_group_nums)
        self.signals.log_message.emit(
            f"[{path_name}] TIMING trigger sequence programmed: "
            f"{time.perf_counter() - trigger_started:.3f}s"
        )
        prep_state.triggered_insert_position = self._extract_marker_int(trigger_lines, "TRIGGER_PHOTOSTIM_INSERT_POSITION")
        prep_state.triggered_idle_position = self._extract_marker_int(trigger_lines, "TRIGGER_PHOTOSTIM_IDLE_POSITION")

        prep_state.remaining_expected_triggers = None
        prep_state.ready_sequence_position = None
        prep_state.ready_completed_sequences = None
        prep_state.waveform_expected_done_time_s = None

        baseline_active, baseline_position, _, baseline_completed, _ = self._query_photostim_sequence_state(path_name)
        self.signals.log_message.emit(
            f"[{path_name}] TIMING photostim state query: "
            f"{time.perf_counter() - trigger_started:.3f}s"
        )
        if not baseline_active:
            raise RuntimeError("Photostim is not active after programming the trigger sequence.")

        software_mode = self._current_trigger_mode() != "hardware"
        if software_mode:
            prep_state.ready_sequence_position = baseline_position
            prep_state.ready_completed_sequences = baseline_completed
            prep_state.remaining_expected_triggers = len(trigger_times_s)
            prep_state.waveform_expected_done_time_s = trigger_times_s[-1] if trigger_times_s else 0.0
            self._prepare_trial_waveform(path_name, trigger_times_s, external_start=False)
            self.signals.log_message.emit(
                f"[{path_name}] TIMING waveform prepared: "
                f"{time.perf_counter() - trigger_started:.3f}s"
            )
            self._start_waveform_software_playback(
                path_name,
                sequence_name,
                request_path_name=request_path_name,
                reply_address=reply_address,
                schema_name=schema_name,
                exp_id=exp_id,
                seq_num=seq_num,
            )
            self.signals.log_message.emit(
                f"[{path_name}] sequence started from software trigger train"
            )
        else:
            prep_state.ready_sequence_position = baseline_position
            prep_state.ready_completed_sequences = baseline_completed
            prep_state.remaining_expected_triggers = len(trigger_times_s)
            prep_state.waveform_expected_done_time_s = trigger_times_s[-1] if trigger_times_s else 0.0
            self._prepare_trial_waveform(path_name, trigger_times_s, external_start=True)
            self.signals.log_message.emit(
                f"[{path_name}] TIMING waveform prepared: "
                f"{time.perf_counter() - trigger_started:.3f}s"
            )
            self._start_waveform_external_monitor(
                path_name,
                sequence_name,
                request_path_name=request_path_name,
                reply_address=reply_address,
                schema_name=schema_name,
                exp_id=exp_id,
                seq_num=seq_num,
            )
            self.signals.log_message.emit(
                f"[{path_name}] sequence armed and waiting for external trigger train"
            )

    def _resolve_schema_path(self, schema_name: str, exp_id: str) -> Path:
        animal_id = exp_id[14:] if len(exp_id) >= 15 else ""
        if not animal_id:
            raise FileNotFoundError(f"Could not derive animalID from expID '{exp_id}'")

        schema_dir = self.schema_root / animal_id / schema_name
        candidates = [
            schema_dir / "schema.yaml",
            schema_dir / "schema.yml",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()

        raise FileNotFoundError(
            f"Schema not found for schema_name '{schema_name}' under '{self.schema_root / animal_id}'"
        )

    def _patterns_for_sequences(
        self,
        project,
        seq_nums: list[int],
    ) -> tuple[list[str], list[str], dict[str, int]]:
        sequence_names = list(project.sequences.keys())
        if not sequence_names:
            raise ValueError("Schema does not contain any sequences")
        if not seq_nums:
            raise ValueError("No seq_num values have been prepared")

        prepared_sequence_names: list[str] = []
        used_pattern_names: set[str] = set()
        for seq_num in seq_nums:
            if seq_num < 0 or seq_num >= len(sequence_names):
                raise IndexError(f"seq_num {seq_num} is out of range for {len(sequence_names)} sequence(s)")
            sequence_name = sequence_names[seq_num]
            prepared_sequence_names.append(sequence_name)
            sequence = project.sequences[sequence_name]
            for step in sequence.steps:
                used_pattern_names.add(step.pattern)

        if not used_pattern_names:
            raise ValueError("Prepared sequence set does not reference any patterns")

        schema_pattern_names = list(project.patterns.keys())
        pattern_names = [name for name in schema_pattern_names if name in used_pattern_names]
        if not pattern_names:
            raise ValueError("Prepared sequence set does not reference any schema patterns")

        pattern_to_schema_index = {
            name: index + 1 for index, name in enumerate(schema_pattern_names) if name in used_pattern_names
        }
        return prepared_sequence_names, pattern_names, pattern_to_schema_index

    def _handle_legacy_udp_message(self, path_name: str, message: dict[str, object], address: tuple[str, int]) -> None:
        message_type = str(message.get("messageType", ""))
        command = str(message.get("messageData", ""))
        meta = message.get("meta")
        confirm_id = message.get("confirmID")
        details = [f"type={message_type}", f"command={command}"]
        if meta not in (None, [], ""):
            details.append(f"meta={meta}")
        if confirm_id not in (None, ""):
            details.append(f"confirmID={confirm_id}")
        udp_line = f"[{path_name} udp {address[0]}:{address[1]}] received legacy command={command or 'UNKNOWN'}"
        self.signals.path_udp_log.emit(path_name, udp_line)
        self.signals.log_message.emit(f"[{path_name}] received legacy UDP command '{command or 'UNKNOWN'}'")
        if str(message.get("messageType", "")) != "COM":
            self.signals.log_message.emit(f"[{path_name} udp] ignored legacy packet with unsupported messageType")
            return

        command = str(message.get("messageData", "")).upper()
        if command == "READY":
            self.signals.log_message.emit(f"[{path_name} udp] ignored inbound READY packet")
            return

        confirm_id = int(float(message.get("confirmID", 0) or 0))
        ready_payload = build_ready_message(confirm_id)

        def send_ready() -> None:
            runtime = self._runtimes[path_name]
            listener = runtime.udp_listener
            reply_address = address
            cfg = runtime.path_config
            if cfg.reply_host and cfg.reply_port > 0:
                reply_address = (cfg.reply_host, cfg.reply_port)
            if listener is not None:
                listener.send(ready_payload, reply_address)
            ready_line = f"[{path_name} udp {reply_address[0]}:{reply_address[1]}] sent legacy READY"
            self.signals.path_udp_log.emit(path_name, ready_line)
            self.signals.log_message.emit(f"[{path_name}] sent legacy READY reply")

        if command == "GOGO":
            meta = message.get("meta")
            exp_id = None
            if isinstance(meta, list) and meta:
                exp_id = str(meta[0])
            if not exp_id:
                self.signals.log_message.emit(f"[{path_name} udp] ignored legacy GOGO without expID in meta")
                return

            def worker() -> None:
                ok = self._run_action(path_name, "legacy GOGO", lambda name: self._start_acquisition(name, exp_id, enable_logging=True))
                if ok:
                    send_ready()

            threading.Thread(target=worker, daemon=True).start()
            return

        if command == "STOP":
            def worker() -> None:
                self.signals.log_message.emit(f"[{path_name}] handling legacy STOP")
                ok = self._run_action(path_name, "legacy STOP", self._stop_acquisition)
                if ok:
                    self._finalize_online_analysis_export("legacy_stop")
                    send_ready()
                else:
                    self.signals.log_message.emit(f"[{path_name}] legacy STOP failed before READY")

            threading.Thread(target=worker, daemon=True).start()
            return

        self.signals.log_message.emit(f"[{path_name} udp] ignored unknown legacy command '{command}'")

    def _start_listener(self, path_name: str) -> None:
        runtime = self._runtimes[path_name]
        with runtime.lock:
            if runtime.udp_listener is not None or runtime.path_config.listener_port <= 0:
                return
            runtime.udp_listener = UdpListener(
                path_name=path_name,
                host=runtime.path_config.listener_host,
                port=runtime.path_config.listener_port,
                signals=self.signals,
            )
            runtime.udp_listener.start()
            raster_port = runtime.path_config.raster_listener_port
            if runtime.path_config.raster_enabled and raster_port > 0 and raster_port != runtime.path_config.listener_port:
                runtime.raster_listener = UdpListener(
                    path_name=path_name, host=runtime.path_config.listener_host,
                    port=raster_port, signals=self.signals, message_signal=self.raster_udp_message)
                runtime.raster_listener.start()
        self._refresh_path_listener_info(path_name)

    def _stop_listener(self, path_name: str) -> None:
        runtime = self._runtimes[path_name]
        with runtime.lock:
            if runtime.raster_listener is not None:
                runtime.raster_listener.stop()
                runtime.raster_listener = None
            if runtime.udp_listener is None:
                return
            runtime.udp_listener.stop()
            runtime.udp_listener = None
        self._refresh_path_listener_info(path_name)
