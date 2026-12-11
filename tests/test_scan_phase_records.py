from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from opto_schema_gui.scan_phase_records import (save_record, load_record, record_path,
                                               validate_record, lookup_phases, comparison_text,
                                               prepare_import_record, available_phase_records, phase_record_from_file)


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


def test_import_rebinds_config_without_weakening_normal_restore(tmp_path):
    cfg, source_phase = config(tmp_path), phase()
    filename = save_record(cfg, source_phase); source = load_record(cfg, source_phase)
    target_cfg = deepcopy(cfg); target_cfg.config_name = 'Aggregate'; target_cfg.name = 'OtherPath'
    target_cfg.directory = tmp_path/'Rig'/'Aggregate'/'OtherPath'
    target_phase = dict(source_phase, configFile=r'C:\SI\one_plane.cfg', mapPhaseS=[0,0,0])
    original_bytes = filename.read_bytes()
    with pytest.raises(ValueError):validate_record(source,target_cfg,target_phase)
    copied = prepare_import_record(source,target_cfg,target_phase)
    validate_record(copied,target_cfg,target_phase)
    assert copied['phase']['configFile']==target_phase['configFile']
    assert copied['phase']['mapPhaseS']==source_phase['mapPhaseS']
    assert copied['importedFrom']['configFile']==source_phase['configFile']
    target_file = save_record(target_cfg,copied['phase'],imported_from=copied['importedFrom'])
    target_record = load_record(target_cfg,target_phase)
    assert target_file != filename and filename.read_bytes()==original_bytes
    assert target_record['importedFrom']['identity']==source['identity']
    assert source['phase']['configFile']==source_phase['configFile']


@pytest.mark.parametrize('change',[dict(scannerName='Other'),dict(scannerClass='Other'),dict(sampleRateHz=1e6)])
def test_import_rejects_incompatible_scanner_or_clock(tmp_path,change):
    cfg,p=config(tmp_path),phase();save_record(cfg,p);source=load_record(cfg,p)
    with pytest.raises(ValueError,match='incompatible'):prepare_import_record(source,cfg,dict(p,**change))


def test_import_rejects_other_rig_and_sorts_voltage_keys(tmp_path):
    cfg,p=config(tmp_path),phase();save_record(cfg,p);source=load_record(cfg,p)
    source['phase'].update(mapVoltages=[4,1,2],mapPhaseS=[-3e-6,-1e-6,-2e-6])
    copied=prepare_import_record(source,cfg,p)
    assert copied['phase']['mapVoltages']==[1,2,4]
    assert copied['phase']['mapPhaseS']==[-1e-6,-2e-6,-3e-6]
    source['identity'][0]='OtherRig'
    with pytest.raises(ValueError,match='same rig'):prepare_import_record(source,cfg,p)


def test_discovery_and_cfg_picker_resolve_saved_table(tmp_path):
    import json
    cfg,p=config(tmp_path),phase();filename=save_record(cfg,p)
    (filename.parent/'broken.json').write_text('[]')
    (filename.parent/'other.json').write_text(json.dumps(dict(version=1,identity=['OtherRig','X','Y'],phase=p)))
    records=available_phase_records(tmp_path,'Rig')
    assert len(records)==1 and records[0]['recordPath']==str(filename)
    assert phase_record_from_file(p['configFile'],records)['phase']['mapPhaseS']==p['mapPhaseS']
    assert phase_record_from_file(filename,records)['phase']['configFile']==p['configFile']
    with pytest.raises(ValueError,match='No GUI phase table'):phase_record_from_file(r'C:\SI\missing.cfg',records)
