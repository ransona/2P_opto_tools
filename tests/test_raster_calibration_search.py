import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from contextlib import nullcontext

import numpy as np
import pytest

import opto_schema_gui.raster_calibration_search as search
from opto_schema_gui.matlab_bridge import MatlabSessionCancelled
from opto_schema_gui.scanimage_control import ScanImageControlWidget


def scan():
    return dict(scanZoomFactor=3, pixelsPerLine=512, acquisitionMask=[8]*512,
                sampleRateAcq=80e6, resonantTimebaseRateHz=1e6,
                triggerHoldOff=620, stateMachineLoopRate=80e6, bidirectional=True)


def record(offset, error, parity=.1e-6):
    return dict(fit=dict(appliedOffsetS=offset, netOffsetS=offset-error,
                        firstLineCenterDelayS=error, lineSeparationS=parity), scan=scan())


def test_distinct_waveforms_bounded_near_prediction():
    s = scan(); original=-8e-6; prediction=-8.2e-6
    offsets=search.candidate_offsets(s,original,prediction)
    signatures=[search.strip_edge_ticks(s,x) for x in offsets]
    assert 0 < len(offsets) <= 4
    assert len(set(signatures)) == len(offsets)
    assert search.strip_edge_ticks(s,original) not in signatures
    assert all(abs(x-prediction) <= 1e-6 for x in offsets)


def test_candidate_rounding_matches_edges_and_matlab_ties():
    s=scan();s.update(triggerHoldOff=0,acquisitionMask=[80]*512)
    # 1 us/pixel; original centre strip starts at pixel 206 and ends at 306.
    assert search.strip_edge_ticks(s,1e-6)==(206,306,206,306)
    assert search.strip_edge_ticks(s,1.5e-6)==(207,307,207,307)


def test_even_odd_validation_does_not_change_odd_estimator():
    image=np.zeros((32,512));image[::2,200:300]=100;image[1::2,210:310]=100
    metrics=search.parity_metrics(image,np.arange(513)*1e-7)
    assert metrics['oddLineCenterPixels']==pytest.approx(250)
    assert metrics['evenLineCenterPixels']==pytest.approx(260)
    assert metrics['lineSeparationS']==pytest.approx(1e-6)


@pytest.mark.parametrize('key',['linePhase','scanZoomFactor','framesPerVolume','configFileHash'])
def test_changed_capture_context_is_not_compared(key):
    before=scan();after=deepcopy(before);after[key]='changed'
    with pytest.raises(ValueError,match=key):search.validate_capture_context(before,after)


@pytest.mark.parametrize('before,after',[(.160e-6,-.335e-6),(.344e-6,-.631e-6),(.242e-6,-.741e-6),(.175e-6,-.932e-6)])
def test_supplied_regressions_are_rejected(before,after):
    b=record(-8e-6,before);c=record(-8.2e-6,after)
    assert not search.confirmation_decision([b,b],[c,c],12.5e-9)[0]


def test_centring_improvement_cannot_worsen_line_alignment():
    b=record(-8e-6,.5e-6,.1e-6);c=record(-8.5e-6,.01e-6,.8e-6)
    assert search.confirmation_decision([b,b],[c,c],12.5e-9)[1]=='Alternating-line alignment worsened'


def test_repeatability_requires_real_improvement():
    bs=[record(0,.3e-6),record(0,.1e-6)]
    cs=[record(1,.05e-6),record(1,.08e-6)]
    assert not search.confirmation_decision(bs,cs,12.5e-9)[0]


def test_signed_repeatability_and_nonfinite_results():
    bs=[record(0,.3e-6),record(0,-.3e-6)];cs=[record(1,.01e-6)]*2
    assert not search.confirmation_decision(bs,cs,12.5e-9)[0]
    with pytest.raises(ValueError,match='Nonfinite'):
        search.confirmation_decision([record(0,float('nan'))]*2,cs,12.5e-9)


def test_atomic_save_failure_preserves_entire_settings_file(tmp_path,monkeypatch):
    from opto_schema_gui import raster_protocol as protocol
    path=tmp_path/'config.ini';path.write_text('[unrelated]\nvalue = keep\n[raster]\nzoom_offsets_json = {"z_3": -8e-6}\n')
    original=path.read_bytes()
    def fail(*args):raise OSError('disk failure')
    monkeypatch.setattr(protocol.os,'replace',fail)
    with pytest.raises(OSError):protocol.save_raster_calibration_offsets(tmp_path,{'z_3':-7e-6})
    assert path.read_bytes()==original and not list(tmp_path.glob('*.tmp'))


def test_windows_report_reader_sharing_violation_is_retried(tmp_path,monkeypatch):
    from opto_schema_gui import raster_protocol as protocol
    source=tmp_path/'new.tmp';destination=tmp_path/'report.json';source.write_text('new');destination.write_text('old')
    replace=protocol.os.replace;calls=[]
    def transient(*args):
        calls.append(1)
        if len(calls)<3:
            error=PermissionError('reader still open');error.winerror=32;raise error
        replace(*args)
    monkeypatch.setattr(protocol.os,'replace',transient)
    monkeypatch.setattr(protocol.time,'sleep',lambda _:None)
    protocol.replace_calibration_file(source,destination)
    assert len(calls)==3 and destination.read_text()=='new' and not source.exists()


def test_remote_calibration_forwards_explicit_powers():
    calls=[]
    worker=SimpleNamespace(_runtimes={'Raster':None},
        _calibration_laser_powers=ScanImageControlWidget._calibration_laser_powers,
        _spawn_action=lambda path,label,fn:fn(path),
        _run_raster_calibration_zoom_range=lambda *args:calls.append(args))
    ScanImageControlWidget.invoke_remote_action(worker,'raster_calibrate',path_name='Raster',
        zoom_first=3,zoom_last=4,laser_powers=(0,6))
    assert calls==[('Raster',3,4,(0,6))]


def test_saved_report_reopens_partial_results_without_rig_access(tmp_path):
    calls=[];worker=SimpleNamespace(_show_raster_calibration_result=lambda *args:calls.append(args))
    path=tmp_path/'report.json';results=[dict(zoom=3,outcome='Failed',reason='bad TIFF')]
    path.write_text(json.dumps(dict(version=1,results=results)))
    ScanImageControlWidget.open_raster_calibration_report(worker,'Raster',path)
    assert calls[0][1]['results']==results
    path.write_text('{}')
    with pytest.raises(ValueError,match='saved zoom calibration report'):
        ScanImageControlWidget.open_raster_calibration_report(worker,'Raster',path)


def test_search_persists_only_after_repeat_confirmations(monkeypatch):
    monkeypatch.setattr(search,'candidate_offsets',lambda *a: [-8.2e-6,-8.4e-6])
    events=[]
    def acquire(offset,label):
        events.append(label)
        return record(-8e-6 if offset is None else offset,
                      .4e-6 if offset in (None,-8e-6) else (.2e-6 if offset==-8.2e-6 else .01e-6))
    result=search.search_zoom(acquire,lambda offset:events.append(('save',offset)),lambda r:None)
    assert result['outcome']=='Improved'
    assert events[-3:]==['baseline repeat','candidate confirmation',('save',-8.4e-6)]


@pytest.mark.parametrize('error_type',[RuntimeError,MatlabSessionCancelled])
def test_failed_or_cancelled_confirmation_never_saves(monkeypatch,error_type):
    monkeypatch.setattr(search,'candidate_offsets',lambda *a:[-8.4e-6])
    saved=[]
    def acquire(offset,label):
        if label=='candidate confirmation':raise error_type('stop')
        return record(-8e-6 if offset is None else offset,.4e-6 if offset in (None,-8e-6) else .01e-6)
    with pytest.raises(error_type):search.search_zoom(acquire,saved.append,lambda r:None)
    assert saved==[]


def test_rejection_continues_range_and_preserves_other_zoom_settings(tmp_path,monkeypatch):
    import opto_schema_gui.scanimage_control as module
    from opto_schema_gui.raster_protocol import save_raster_calibration_offsets,load_raster_calibration_offsets
    save_raster_calibration_offsets(tmp_path,dict(z_3=-8e-6,z_4=-7e-6,z_99=-9e-6))
    active=[3];saved_states=[]
    def evaluate(code,**kwargs):
        if 'scanZoomFactor=' in code:active[0]=int(code.split('scanZoomFactor=')[1].split(';')[0])
    runtime=SimpleNamespace(session=SimpleNamespace(eval=evaluate),lock=nullcontext(),
                            path_config=SimpleNamespace(hsi_variable='hSI',command_timeout_s=60))
    def exercise(acquire,persist,progress):
        progress(dict(outcome='Previous retained',reason='Rejected',selectedOffsetS=-8e-6))
        if active[0]==4:
            persist(-7.2e-6);progress(dict(outcome='Improved',reason='Confirmed',selectedOffsetS=-7.2e-6))
        saved_states.append(load_raster_calibration_offsets(tmp_path))
    monkeypatch.setattr(module,'search_zoom',exercise)
    monkeypatch.setattr(module,'Path',lambda _:tmp_path)
    worker=SimpleNamespace(repo_root=tmp_path,_ensure_session=lambda _:runtime,
        _calibration_laser_powers=lambda p:p,_wait_raster_calibration_idle=lambda _:None,
        _check_raster_calibration_cancelled=lambda _:None,_sync_raster_calibration_offsets=lambda _:None,
        raster_calibration_ready=SimpleNamespace(emit=lambda *a:None))
    ScanImageControlWidget._run_raster_calibration_zoom_range_active(worker,'Raster',3,4,(0,6))
    assert saved_states==[dict(z_3=-8e-6,z_4=-7e-6,z_99=-9e-6),dict(z_3=-8e-6,z_4=-7.2e-6,z_99=-9e-6)]
    assert worker._raster_calibration_trial_offsets=={}
    report=json.loads(next(tmp_path.glob('zoom_search_*.json')).read_text())
    assert report['status']=='finished' and report['laserPowersPct']==[0,6]


@pytest.mark.parametrize('cancel',[False,True])
def test_range_capture_failure_recovers_or_cancellation_stops(tmp_path,monkeypatch,cancel):
    import opto_schema_gui.scanimage_control as module
    calls=[]
    def fail(acquire,persist,progress):
        calls.append(1)
        if cancel:raise MatlabSessionCancelled('cancel')
        raise ValueError('bad TIFF')
    monkeypatch.setattr(module,'search_zoom',fail);monkeypatch.setattr(module,'Path',lambda _:tmp_path)
    runtime=SimpleNamespace(session=SimpleNamespace(eval=lambda *a,**k:None),lock=nullcontext(),path_config=SimpleNamespace(hsi_variable='hSI',command_timeout_s=60))
    worker=SimpleNamespace(repo_root=tmp_path,_ensure_session=lambda _:runtime,
        _calibration_laser_powers=lambda p:p,_wait_raster_calibration_idle=lambda _:None,
        _check_raster_calibration_cancelled=lambda _:None,_sync_raster_calibration_offsets=lambda _:None,
        raster_calibration_ready=SimpleNamespace(emit=lambda *a:None))
    if cancel:
        with pytest.raises(MatlabSessionCancelled):ScanImageControlWidget._run_raster_calibration_zoom_range_active(worker,'Raster',1,3,(0,6))
    else:ScanImageControlWidget._run_raster_calibration_zoom_range_active(worker,'Raster',1,3,(0,6))
    assert len(calls)==(1 if cancel else 3)
    assert worker._raster_calibration_trial_offsets=={}
