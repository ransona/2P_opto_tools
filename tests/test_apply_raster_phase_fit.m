% Offline map-update and rollback checks using struct/function-handle mocks.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
backupRoot=tempname; mkdir(backupRoot);
cleanup=onCleanup(@()rmdir(backupRoot,'s')); %#ok<NASGU>
scan=struct('name','MockScanner','linePhase',-2e-6,'linePhaseMode','Nearest Neighbor','flagZoomChanged',false, ...
    'linePhaseMap',containers.Map([1 2],[-1e-6 -2e-6]), ...
    'hAcq',struct('stateMachineLoopRate',80e6), ...
    'hCtl',struct('nextResonantFov',@()0.5,'nextResonantVoltage',@()2), ...
    'zzzResonantFov2Volts',@(fov)4*fov, ...
    'zzzEstimateLinePhase',@(voltage)-voltage*1e-6,'saveMaps',@(a,b,c)[]);
hSI=struct('acqState','idle','hScan2D',scan, ...
    'hRoiManager',struct('scanZoomFactor',2,'mroiEnable',false), ...
    'hConfigurationSaver',struct('cfgFilename','C:\mock.cfg'));
expected=captureRasterPhaseOffsets(hSI,[1 2 3 4]);
request=struct('zooms',[3 4],'phaseS',[-1.987e-6 -2.135e-6],'expected',expected);
result=applyRasterPhaseFit(hSI,request,backupRoot);
assert(isfile(result.backupPath));
backup=load(result.backupPath);
assert(isequal(backup.mapVoltages,[1 2]));
assert(hSI.hScan2D.linePhaseMap(2)==-2e-6); % unrelated entry retained
assert(abs(hSI.hScan2D.linePhaseMap(1.333)-(-1.9875e-6))<1e-12);
assert(abs(hSI.hScan2D.linePhaseMap(1)-(-2.1375e-6))<1e-12);
try
    applyRasterPhaseFit(hSI,request,backupRoot);
    error('Test:Failure','Stale preview accepted');
catch ME
    assert(~strcmp(ME.identifier,'Test:Failure'));
end
hSI.acqState='grab';
try
    applyRasterPhaseFit(hSI,request,backupRoot);
    error('Test:Failure','Update during Grab accepted');
catch ME
    assert(~strcmp(ME.identifier,'Test:Failure'));
end
hSI.acqState='idle';
request.expected=captureRasterPhaseOffsets(hSI,[1 2 3 4]);
oldKeys=keys(hSI.hScan2D.linePhaseMap); oldValues=values(hSI.hScan2D.linePhaseMap);
hSI.hScan2D.saveMaps=@(a,b,c)error('Test:Save','Simulated save failure');
try
    applyRasterPhaseFit(hSI,request,backupRoot);
    error('Test:Failure','Failed save was accepted');
catch ME
    assert(strcmp(ME.identifier,'Test:Save'));
end
assert(isequal(keys(hSI.hScan2D.linePhaseMap),oldKeys));
assert(isequal(values(hSI.hScan2D.linePhaseMap),oldValues));
disp('OFFLINE SCANIMAGE PHASE FIT APPLY PASS');
