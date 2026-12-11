"""Exercise phase transfer without applying a phase map to the live rig."""
import json
import os
import threading
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from opto_schema_gui import scanimage_control
from opto_schema_gui.scan_phase_import import ScanPhaseImportDialog
from opto_schema_gui.scan_phase_records import load_record, save_record


def setup_records(tmp_path):
    cfg = SimpleNamespace(directory=tmp_path/'Rig'/'Source'/'Scanner',
        machine_name='Rig', config_name='Source', name='Scanner',
        hsi_variable='hSI', command_timeout_s=10)
    phase = dict(configFile=r'C:\SI\source.cfg', scannerName='ResScanner',
        scannerClass='ResScan', sampleRateHz=80e6, mode='Nearest Neighbor',
        mapVoltages=[1, 2], mapPhaseS=[-1e-6, -2e-6])
    source_file = save_record(cfg, phase)
    source = load_record(cfg, phase)
    cfg = SimpleNamespace(**dict(vars(cfg), directory=tmp_path/'Rig'/'Target'/'Scanner', config_name='Target'))
    current = dict(phase, configFile=r'C:\SI\target.cfg', mapPhaseS=[0, 0],
                   lookupZooms=1, lookupVoltages=2)
    return cfg, current, source_file, source


@pytest.mark.parametrize('fail_save', [False, True])
def test_import_apply_and_guarded_rollback(tmp_path, monkeypatch, fail_save):
    cfg, current, source_file, source = setup_records(tmp_path)
    original = source_file.read_bytes()
    session = SimpleNamespace(simulated=False, eval=Mock(return_value=[
        'RASTER_PHASE_RECORD '+json.dumps(dict(backupPath='backup.mat', entryCount=2))]))
    runtime = SimpleNamespace(session=session, lock=threading.Lock(), path_config=cfg)
    control = SimpleNamespace(_ensure_session=lambda _: runtime,
        raster_phase_record_ready=SimpleNamespace(emit=Mock()), _read_raster_phase_offsets=Mock())
    if fail_save:
        monkeypatch.setattr(scanimage_control, 'save_record', Mock(side_effect=OSError('disk full')))
        with pytest.raises(Exception, match='previous phase table restored'):
            scanimage_control.ScanImageControlWidget._raster_phase_record_action(
                control, 'Scanner', 'import', current, source)
        assert session.eval.call_count == 2
        assert 'restoreRasterPhaseRecord' in session.eval.call_args.args[0]
        assert control.raster_phase_record_ready.emit.call_args.args[1]['action'] == 'import'
    else:
        scanimage_control.ScanImageControlWidget._raster_phase_record_action(
            control, 'Scanner', 'import', current, source)
        copied = load_record(cfg, current)
        assert copied['phase']['mapPhaseS'] == source['phase']['mapPhaseS']
        assert copied['phase']['configFile'] == current['configFile']
        assert copied['importedFrom']['configFile'] == source['phase']['configFile']
        assert session.eval.call_count == 1
        assert control._read_raster_phase_offsets.call_count == 1
    assert source_file.read_bytes() == original


def test_dialog_previews_scalar_zoom_without_applying(tmp_path):
    app = QApplication.instance() or QApplication([])
    cfg, current, _, _ = setup_records(tmp_path)

    class Control(QWidget):
        raster_phase_record_ready = pyqtSignal(str, object)

    control = Control()
    control._runtimes = {'Scanner': SimpleNamespace(path_config=cfg)}
    control._spawn_action = Mock()
    dialog = ScanPhaseImportDialog(control, 'Scanner', current, tmp_path)
    dialog.show(); app.processEvents()
    assert dialog.apply_button.isEnabled()
    assert len(dialog.axes.lines) == 2
    assert 'source.cfg' in dialog.comparison.toPlainText()
    assert not control._spawn_action.called
    dialog.grab().save(str(tmp_path/'phase-import.png'))
    dialog.close(); control.close(); app.processEvents()
