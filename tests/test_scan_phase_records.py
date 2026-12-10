from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from opto_schema_gui.scan_phase_records import (save_record, load_record, record_path,
                                               validate_record, lookup_phases, comparison_text)


def config(tmp_path):
    return SimpleNamespace(directory=tmp_path / 'Rig' / 'Raster' / 'Scanner',
                           machine_name='Rig', config_name='Raster', name='Scanner')


def phase():
    return dict(configFile=r'C:\SI\five_planes.cfg', scannerName='ResScanner',
                scannerClass='scanimage.components.scan2d.ResScan', sampleRateHz=80e6,
                mapVoltages=[1, 2, 4], mapPhaseS=[-1e-6, -2e-6, -3e-6], mode='Nearest Neighbor')


def test_records_are_specific_to_rig_gui_config_path_and_scanimage_cfg(tmp_path):
    cfg, current = config(tmp_path), phase()
    filename = save_record(cfg, current)
    record = load_record(cfg, current)
    assert record['phase']['mapPhaseS'] == current['mapPhaseS']
    assert filename == record_path(cfg, r'c:/si/FIVE_PLANES.cfg')
    other = dict(current, configFile=r'C:\SI\one_plane.cfg')
    assert load_record(cfg, other) is None
    other_cfg = deepcopy(cfg)
    other_cfg.config_name = 'Aggregate'
    other_cfg.directory = tmp_path / 'Rig' / 'Aggregate' / 'Scanner'
    assert load_record(other_cfg, current) is None
    with pytest.raises(ValueError, match='rig/GUI'):
        validate_record(record, other_cfg, current)


def test_overwriting_gui_record_keeps_a_backup(tmp_path):
    cfg, current = config(tmp_path), phase()
    filename = save_record(cfg, current)
    current['mapPhaseS'] = [-4e-6, -5e-6, -6e-6]
    save_record(cfg, current)
    assert len(list(filename.parent.glob('*.bak'))) == 1
    assert load_record(cfg, current)['phase']['mapPhaseS'] == current['mapPhaseS']


@pytest.mark.parametrize('change', [dict(scannerName='OtherScanner'), dict(sampleRateHz=1e6)])
def test_incompatible_record_is_rejected(tmp_path, change):
    cfg, current = config(tmp_path), phase()
    save_record(cfg, current)
    with pytest.raises(ValueError, match='incompatible'):
        load_record(cfg, dict(current, **change))


def test_comparison_and_lookup_use_raw_voltage_table(tmp_path):
    cfg, current = config(tmp_path), phase()
    save_record(cfg, current)
    record = load_record(cfg, current)
    np.testing.assert_allclose(lookup_phases(record['phase'], [1, 1.5, 2, 8]), [-1e-6, -2e-6, -2e-6, -3e-6])
    saved = dict(record['phase'], mode='Interpolate')
    np.testing.assert_allclose(lookup_phases(saved, [1.5]), [-1.5e-6])
    text = comparison_text(record, dict(current, mapVoltages=[1, 2], mapPhaseS=[0, -2e-6]))
    assert '+1.0000' in text and 'missing' in text
