function test_raster_start_margin_workflow()
% Run the real electrical calibration with synthetic counter measurements.
% This separate offline MATLAB process must not be a connected rig session.
global hSI rasterMarginMock
repo=fileparts(fileparts(mfilename('fullpath')));
fixtures=fullfile(repo,'tests','offline_fixtures','start_margin');
addpath(fullfile(repo,'matlab','raster')); addpath(fixtures,'-begin');
cleanup=onCleanup(@()rmpath(fixtures)); %#ok<NASGU>
hSI=struct('acqState','grab','hScan2D',struct('scannerFrequency',1e6/126, ...
    'resonantTimebaseTicksPerPeriod',126),'hStackManager',struct('numFramesPerVolumeWithFlyback',5));
assert(startsWith(which('dabs.ni.daqmx.Task'),fixtures),'Offline DAQ fixture not selected');
for unsafeBatches=[0 1 5 6]
    rasterMarginMock=struct('unsafeBatches',unsafeBatches,'marginReads',0, ...
        'verified',false,'liveTasks',0,'probeStopped',false);
    if unsafeBatches<6
        result=calibrateRasterClockPhase();
        assert(result.startMarginMeasurementAttempts==unsafeBatches+1);
        assert(result.startMarginMinS>200e-9 && result.startMarginMaxS<800e-9);
        assert(result.startClockAdvanceTicks==1 && rasterMarginMock.verified);
    else
        try
            calibrateRasterClockPhase();
            error('Test:MissingError','Persistent unsafe pulses must withhold READY');
        catch ME
            assert(contains(ME.message,'too close to a sample edge after 6 measurements'));
            assert(~rasterMarginMock.verified);
        end
    end
    assert(rasterMarginMock.liveTasks==0,'Gate task leaked on success/failure');
    assert(rasterMarginMock.probeStopped,'Measurement probe not released');
end
for incompleteBatches=[1 6]
    rasterMarginMock=struct('unsafeBatches',0,'incompleteBatches',incompleteBatches, ...
        'marginReads',0,'verified',false,'liveTasks',0,'probeStopped',false);
    if incompleteBatches<6
        result=calibrateRasterClockPhase();
        assert(result.startMarginMeasurementAttempts==2 && rasterMarginMock.verified);
    else
        try
            calibrateRasterClockPhase();
            error('Test:MissingError','Incomplete pulses must withhold READY');
        catch ME
            assert(contains(ME.message,'Incomplete start-pulse-to-clock measurement after 6 attempts'));
            assert(~rasterMarginMock.verified);
        end
    end
    assert(rasterMarginMock.liveTasks==0 && rasterMarginMock.probeStopped);
end
disp('OFFLINE START MARGIN WORKFLOW PASS: immediate success, 1/5 rejected batches recover, persistent failure with cleanup');
end
