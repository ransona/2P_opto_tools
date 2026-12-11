function test_raster_probe_cleanup_hardware()
% Explicit rig test: reserve ctr2 without starting/exporting a pulse or AOM.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
for fail=[true false true false]
    task=dabs.ni.daqmx.Task('RasterCalibrationCleanupTest');
    cleanup=onCleanup(@()releaseRasterCalibrationTask(task));
    task.createCOPulseChanTime('PXI1Slot4',2,'CleanupProbe',1e-6,1e-6,1e-7);
    task.set('exportedCtrOutEventOutputTerm','');
    assert(isempty(task.get('exportedCtrOutEventOutputTerm')));
    task.cfgImplicitTiming('DAQmx_Val_FiniteSamps',1);
    task.control('DAQmx_Val_Task_Commit');
    if fail
        try
            failWithCleanup(task);
            error('Test:MissingError','Expected injected failure');
        catch ME
            assert(strcmp(ME.identifier,'Test:InjectedProbeFailure'));
        end
    end
    clear cleanup;
    tasks=dabs.ni.daqmx.Task.getTaskMap();
    assert(~tasks.isKey('RasterCalibrationCleanupTest'),'Probe leaked after cleanup');
end
disp('HARDWARE PROBE CLEANUP PASS: success and exception paths release ctr2');
end

function failWithCleanup(task)
cleanup=onCleanup(@()releaseRasterCalibrationTask(task)); %#ok<NASGU>
error('Test:InjectedProbeFailure','Injected error after counter reservation');
end
