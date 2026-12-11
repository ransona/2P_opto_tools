"""Known-delay TIFFs exercise the Python calibration fit and scan parity."""
import numpy as np
import pytest
import tifffile

from opto_schema_gui.scanimage_control import ScanImageControlWidget


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("drift_pixels", [0, 1])
@pytest.mark.parametrize("intensity", [20, 1000])
def test_known_bar_delay(tmp_path, reverse, drift_pixels, intensity):
    width, height = 512, 512
    path = tmp_path / "calibration.tif"
    with tifffile.TiffWriter(path) as writer:
        for frame in range(1, 21):
            image = np.random.default_rng(frame).normal(0, 3, (height, width))
            # Opposite displacement on alternating lines represents the
            # same physical delay in forward/reverse sweep directions.
            for row in range(height):
                backward = reverse ^ (row % 2 == 1)
                shift = 20 + (frame - 1) * drift_pixels
                center = 256 + (-shift if backward else shift)
                image[row, center - 50:center + 50] += intensity
            writer.write(image, description=f"frameNumberAcquisition = {frame}", metadata=None)
    timing = dict(bidirectional=True, mroiEnable=False, pixelsPerLine=width,
                  linesPerFrame=height, framesPerVolume=5, sampleRateAcq=1e7,
                  acquisitionMask=[1] * width, reverseLineRead=reverse)
    fit = ScanImageControlWidget._measure_raster_center_strip_python(str(path), 1, 20, 1, timing)
    expected_delay = (20 + 9.5 * drift_pixels) / 1e7
    assert fit["firstLineCenterDelayS"] == pytest.approx(expected_delay, abs=3e-8)
    assert fit["offsetDeltaS"] == pytest.approx(-expected_delay, abs=3e-8)
    assert fit["lineDeltaS"] == pytest.approx(0, abs=1e-12)
    assert fit["frameDeltaS"] == pytest.approx(0, abs=1e-12)
    assert fit["averagedVolumes"] == 4
    assert fit["activeSlots"] == [1, 2, 3, 4, 5]
    assert fit["fitPlane"] == 0
    assert fit["fitFrames"] == list(range(1, 21))


def test_playback_interval_uses_hardware_count_not_software_volume_total():
    snapshot = dict(before=7, after=7, samples=166320+1000, expected=332640,
                    volumeTicks=166320, frameTicks=33264, planes=5,
                    guardTicks=10000, armed=True, completed=False)
    # Started on counter edge 6, acquired frame 31; guard excludes final frame.
    assert ScanImageControlWidget._raster_calibration_interval(snapshot) == (31, 39)
    # Direct frame-clock counts start at frame 1 in single-plane mode.
    single_plane = dict(snapshot, planes=1, volumeTicks=33264, samples=33264+1000, expected=99800)
    assert ScanImageControlWidget._raster_calibration_interval(single_plane) == (6, 7)
    for update in (dict(before=6), dict(samples=166320), dict(completed=True),
                   dict(armed=False), dict(samples=None)):
        assert ScanImageControlWidget._raster_calibration_interval(dict(snapshot, **update)) is None


@pytest.mark.parametrize("update,reason", [
    (dict(after=8), "counter changed during read"),
    (dict(armed=False), "no longer armed"),
    (dict(completed=True), "already completed"),
    (dict(samples=0), "greater than zero"),
    (dict(samples=166320), "too close to volume edge"),
    (dict(before=1, after=1), "inferred start counter 0 < 1"),
    (dict(volumeTicks=0), "must both be positive"),
    (dict(samples=None), "missing/nonfinite numeric fields: samples"),
])
def test_playback_interval_logs_rejection_criterion_and_values(update, reason):
    snapshot = dict(before=7, after=7, samples=167320, expected=332640,
                    volumeTicks=166320, frameTicks=33264, planes=5,
                    guardTicks=10000, armed=True, completed=False)
    messages = []
    assert ScanImageControlWidget._raster_calibration_interval(
        dict(snapshot, **update), rejection_log=messages.append) is None
    assert len(messages) == 1 and reason in messages[0]
    assert 'before=' in messages[0] and 'samples=' in messages[0]


def test_calibration_grab_precedes_prep_and_filters_tiff_interval(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from contextlib import nullcontext
    import json
    import opto_schema_gui.scanimage_control as module

    directory = tmp_path / 'capture'
    directory.mkdir()
    with tifffile.TiffWriter(directory / 'raster_calibration.tif') as writer:
        for frame in range(1, 31):
            writer.write(np.zeros((8, 8), dtype=np.int16),
                         description=f'frameNumberAcquisition = {frame}', metadata=None)
    order = []
    logs = []
    snapshots = iter([
        dict(before=2, after=3, samples=200, expected=332640, volumeTicks=166320,
             frameTicks=33264, guardTicks=10000, planes=5, armed=True, completed=False),
        dict(before=3, after=3, samples=1000, expected=332640, volumeTicks=166320,
             frameTicks=33264, guardTicks=10000, planes=5, armed=True, completed=False),
        dict(before=5, after=5, samples=332640, expected=332640, volumeTicks=166320,
             frameTicks=33264, guardTicks=10000, planes=5, armed=False, completed=True)])
    states = iter(['grab', 'grab', 'grab', 'idle'])
    def evaluate(code, **kwargs):
        if 'RASTER_CAL_STATE' in code:
            return ['RASTER_CAL_STATE '+next(states)]
        if 'RASTER_CAL_PLAYBACK' in code:
            assert 'captureRasterPlaybackSnapshot' in code
            assert 'cs=photoStimVolumeController.status()' not in code
            return ['RASTER_CAL_PLAYBACK '+json.dumps(next(snapshots))]
        if '.abort()' in code:
            order.append('abort')
        return []
    runtime = SimpleNamespace(session=SimpleNamespace(eval=evaluate), lock=nullcontext(),
                              path_config=SimpleNamespace(hsi_variable='hSI', command_timeout_s=60))
    worker = SimpleNamespace(_ensure_session=lambda _: runtime, _raster_calibration_timing={'Raster': {}},
        signals=SimpleNamespace(log_message=SimpleNamespace(emit=logs.append)),
        _check_raster_calibration_cancelled=lambda _: None,
        _reset_raster_calibration_counter=lambda _: order.append('reset'),
        _start_raster_calibration_grab=lambda *args: order.append('grab'),
        _prepare_raster_calibration=lambda _, powers: order.append(('prep', powers)),
        _raster_calibration_interval=ScanImageControlWidget._raster_calibration_interval)
    # Keep every generated artifact inside the test directory.
    class Root:
        def mkdir(self, **kwargs): pass
        def __truediv__(self, _): return directory
    monkeypatch.setattr(module, 'Path', lambda _: Root())
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    result = ScanImageControlWidget._acquire_raster_calibration_tif_active(worker, 'Raster', (0, 7.5))
    assert order == ['reset', 'grab', ('prep', (0, 7.5)), 'abort']
    assert result == (str(directory / 'raster_calibration.tif'), 17, 24, 16)
    assert any('rejected sample 1' in line and 'crossed a volume edge' in line for line in logs)
    assert any('accepted' in line and '1 rejected sample' in line for line in logs)


@pytest.mark.parametrize("cancelled", [False, True])
def test_calibration_failure_restores_acquisition_settings(cancelled):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from opto_schema_gui.matlab_bridge import MatlabSessionCancelled

    commands = []
    runtime = SimpleNamespace(session=SimpleNamespace(eval=lambda code, **kwargs: commands.append(code)),
                              lock=nullcontext(), path_config=SimpleNamespace(
                                  hsi_variable='hSI', command_timeout_s=60))
    def fail(_, powers):
        if cancelled:
            raise MatlabSessionCancelled('phase calibration failed')
        raise RuntimeError('phase calibration failed')
    worker = SimpleNamespace(_ensure_session=lambda _: runtime,
        _calibration_laser_powers=ScanImageControlWidget._calibration_laser_powers,
        _check_raster_calibration_cancelled=lambda _: None,
        _wait_raster_calibration_idle=lambda _: None,
        _acquire_raster_calibration_tif_active=fail)
    with pytest.raises((RuntimeError, MatlabSessionCancelled), match='phase calibration failed'):
        ScanImageControlWidget._acquire_raster_calibration_tif(worker, 'Raster')
    assert 'optoRasterCalRestoreState=struct' in commands[0]
    for property_name in ('loggingEnable', 'channelSave', 'logFilePath', 'logFileStem', 'numVolumes'):
        assert property_name in commands[-1]
    assert 'photoStimVolumeController.stop()' in commands[-1]


def test_zoom_range_uses_same_powers_for_measurement_and_confirmation(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    import opto_schema_gui.scanimage_control as module
    acquisitions = []
    runtime = SimpleNamespace(session=SimpleNamespace(eval=lambda *args, **kwargs: []),
        lock=nullcontext(), path_config=SimpleNamespace(hsi_variable='hSI', command_timeout_s=60))
    def acquire(path, powers):
        acquisitions.append(powers)
        return 'mock.tif', 1, 10, 1
    worker = SimpleNamespace(_ensure_session=lambda _: runtime,
        _calibration_laser_powers=ScanImageControlWidget._calibration_laser_powers,
        _wait_raster_calibration_idle=lambda _: None,
        _check_raster_calibration_cancelled=lambda _: None,
        _acquire_raster_calibration_tif=acquire,
        _analyze_raster_calibration=lambda *args, **kwargs: dict(firstLineCenterDelayS=1e-6, offsetDeltaS=-1e-6,
                                                              lineSeparationS=0),
        raster_calibration_ready=SimpleNamespace(emit=lambda *args: None))
    worker.repo_root = tmp_path
    worker._sync_raster_calibration_offsets = lambda _: None
    worker._raster_calibration_timing = {'Raster': {'calibrationScan': {}}}
    monkeypatch.setattr(module, 'Path', lambda _: tmp_path)
    def search(acquire, persist, progress):
        acquire(None, 'baseline')
        acquire(0, 'confirmation')
        progress(dict(outcome='Previous retained', reason='test', selectedOffsetS=0))
    monkeypatch.setattr(module, 'search_zoom', search)
    ScanImageControlWidget._run_raster_calibration_zoom_range_active(worker, 'Raster', 2, 3, (None, 7.5))
    assert acquisitions == [(None, 7.5)] * 4


def test_calibration_starts_unarmed_through_event_grab():
    from contextlib import nullcontext
    from types import SimpleNamespace

    calls = []
    runtime = SimpleNamespace(session=SimpleNamespace(
        eval=lambda code, **kwargs: calls.append(('configure', code)) or [],
        queue_grab=lambda **kwargs: calls.append(('event_grab', kwargs)) or []),
        lock=nullcontext(), path_config=SimpleNamespace(hsi_variable='hSI', command_timeout_s=60))
    worker = SimpleNamespace(_ensure_session=lambda _: runtime,
        raster_calibration_ready=SimpleNamespace(emit=lambda *args: None))
    ScanImageControlWidget._start_raster_calibration_grab(worker, 'Raster', 'test', 'calibration', '1')
    assert [x[0] for x in calls] == ['configure', 'event_grab']
    assert callable(calls[-1][1]['status_callback'])
    assert 'requestedVolumes' not in calls[0][1]


def calibration_analyzer(tmp_path, applied_offset, residual):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from opto_schema_gui.raster_protocol import save_raster_calibration_offsets
    commands, logs = [], []
    save_raster_calibration_offsets(tmp_path, {'z_2': applied_offset, 'z_5': -9e-6})
    runtime = SimpleNamespace(session=SimpleNamespace(eval=lambda command, **kwargs: commands.append(command)),
                              lock=nullcontext(), path_config=SimpleNamespace(command_timeout_s=60))
    worker = SimpleNamespace(repo_root=tmp_path,
        _raster_calibration_timing={'Raster': dict(appliedOffsetS=applied_offset,
            calibrationScan=dict(scanZoomFactor=2))}, _raster_calibration_acquisitions={},
        _ensure_session=lambda _: runtime, _check_raster_calibration_cancelled=lambda _: None,
        _measure_raster_center_strip_python=lambda *args: dict(offsetDeltaS=-residual, firstLineCenterDelayS=residual),
        signals=SimpleNamespace(log_message=SimpleNamespace(emit=logs.append)),
        raster_calibration_ready=SimpleNamespace(emit=lambda *args: None))
    return worker, commands, logs


def test_repeated_calibration_adds_residual_to_actual_applied_offset_once(tmp_path):
    from opto_schema_gui.raster_protocol import load_raster_calibration_offsets, save_raster_calibration_offsets
    worker, commands, logs = calibration_analyzer(tmp_path, -8e-6, .4e-6)
    analyze = ScanImageControlWidget._analyze_raster_calibration
    fit = analyze(worker, 'Raster', 'before.tif', 1, 10, 1, publish=False)
    assert fit['netOffsetS'] == pytest.approx(-8.4e-6)
    assert load_raster_calibration_offsets(tmp_path)['z_2'] == pytest.approx(-8.4e-6)
    assert 'previousOffset' not in commands[-1]
    assert 'totalOffset=' + repr(fit['netOffsetS']) in commands[-1]
    # Re-analyzing the same captured baseline must not add another -0.4 us.
    analyze(worker, 'Raster', 'before.tif', 1, 10, 1, publish=False)
    assert load_raster_calibration_offsets(tmp_path)['z_2'] == pytest.approx(-8.4e-6)
    # A new acquisition uses -8.4 us, and its opposite-sign residual advances
    # the net correction toward zero rather than accumulating with wrong sign.
    worker._raster_calibration_timing['Raster']['appliedOffsetS'] = -8.4e-6
    worker._measure_raster_center_strip_python = lambda *args: dict(offsetDeltaS=.15e-6, firstLineCenterDelayS=-.15e-6)
    next_fit = analyze(worker, 'Raster', 'next.tif', 1, 10, 1, publish=False)
    assert next_fit['netOffsetS'] == pytest.approx(-8.25e-6)
    offsets = load_raster_calibration_offsets(tmp_path)
    assert offsets['z_5'] == pytest.approx(-9e-6)
    assert '+ correction=' in logs[-1] and '= net=' in logs[-1]
    # Confirmation reports a residual but does not publish an additional update.
    count = len(commands)
    analyze(worker, 'Raster', 'confirmation.tif', 1, 10, 1, publish=False, store=False)
    assert len(commands) == count
    assert load_raster_calibration_offsets(tmp_path) == offsets
    # The source of truth is the recorded playback baseline, not a mutable file value.
    save_raster_calibration_offsets(tmp_path, dict(offsets, z_2=-99e-6))
    analyze(worker, 'Raster', 'next.tif', 1, 10, 1, publish=False)
    assert load_raster_calibration_offsets(tmp_path)['z_2'] == pytest.approx(-8.25e-6)


def test_calibration_uses_tiff_specific_baseline_not_latest_prep(tmp_path):
    import os
    worker, _, _ = calibration_analyzer(tmp_path, -8e-6, .4e-6)
    worker._raster_calibration_acquisitions[('Raster', os.path.normcase(os.path.abspath('first.tif')))] = dict(
        appliedOffsetS=-7e-6, calibrationScan=dict(scanZoomFactor=2))
    fit = ScanImageControlWidget._analyze_raster_calibration(worker, 'Raster', 'first.tif', 1, 10, 1,
                                                           publish=False, store=False)
    assert fit['netOffsetS'] == pytest.approx(-7.4e-6)


def test_calibration_refuses_to_guess_missing_applied_offset(tmp_path):
    worker, commands, _ = calibration_analyzer(tmp_path, -8e-6, .4e-6)
    worker._raster_calibration_timing['Raster'].pop('appliedOffsetS')
    with pytest.raises(ValueError, match='no recorded applied offset'):
        ScanImageControlWidget._analyze_raster_calibration(worker, 'Raster', 'unknown.tif', 1, 10, 1,
                                                          publish=False)
    assert not commands


@pytest.mark.parametrize("applied,residual,net", [
    (0.0, 8e-6, -8e-6), (-8e-6, 0.0, -8e-6),
    (-8e-6, -1e-6, -7e-6), (3e-6, 1e-6, 2e-6),
])
def test_calibration_offset_sign_and_zero_residual(tmp_path, applied, residual, net):
    worker, _, _ = calibration_analyzer(tmp_path, applied, residual)
    fit = ScanImageControlWidget._analyze_raster_calibration(worker, 'Raster', 'test.tif', 1, 10, 1,
                                                           publish=False)
    assert fit['netOffsetS'] == pytest.approx(net)
