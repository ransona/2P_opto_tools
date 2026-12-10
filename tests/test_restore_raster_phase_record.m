% Offline restoration tests: no ScanImage object or DAQ tasks.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
backupRoot=tempname; mkdir(backupRoot);
cleanup=onCleanup(@()rmdir(backupRoot,'s')); %#ok<NASGU>
scan=struct('name','MockScanner','linePhase',-2e-6,'linePhaseMode','Nearest Neighbor','flagZoomChanged',false, ...
    'linePhaseMap',containers.Map([1 2 3],[-1e-6 -2e-6 -3e-6]), ...
    'hAcq',struct('stateMachineLoopRate',80e6), ...
    'hCtl',struct('nextResonantFov',@()0.5,'nextResonantVoltage',@()2), ...
    'zzzResonantFov2Volts',@(fov)4*fov, ...
    'zzzEstimateLinePhase',@(voltage)-voltage*1e-6,'saveMaps',@(a,b,c)[]);
hSI=struct('acqState','idle','hScan2D',scan, ...
    'hRoiManager',struct('scanZoomFactor',2,'mroiEnable',false), ...
    'hConfigurationSaver',struct('cfgFilename','C:\mock.cfg'));
expected=captureRasterPhaseOffsets(hSI,[1 2]);
saved=expected; saved.mapVoltages=[1 2]; saved.mapPhaseS=[-4e-6 -5e-6];
request=struct('saved',saved,'expected',expected);
result=restoreRasterPhaseRecord(hSI,request,backupRoot);
assert(isfile(result.backupPath) && result.entryCount==2);
assert(isequal(cell2mat(keys(hSI.hScan2D.linePhaseMap)),[1 2]));
assert(isequal(cell2mat(values(hSI.hScan2D.linePhaseMap)),[-4e-6 -5e-6]));
backup=load(result.backupPath);
assert(isequal(backup.oldKeys,[1 2 3]));
try
    restoreRasterPhaseRecord(hSI,request,backupRoot);
    error('Test:Failure','Stale comparison accepted');
catch ME
    assert(~strcmp(ME.identifier,'Test:Failure'));
end
request.expected=captureRasterPhaseOffsets(hSI,[1 2]);
request.saved.configFile='C:\other.cfg';
try
    restoreRasterPhaseRecord(hSI,request,backupRoot);
    error('Test:Failure','Different CFG accepted');
catch ME
    assert(~strcmp(ME.identifier,'Test:Failure'));
end
request.saved.configFile='C:\mock.cfg';
hSI.acqState='grab';
try
    restoreRasterPhaseRecord(hSI,request,backupRoot);
    error('Test:Failure','Grab accepted');
catch ME
    assert(~strcmp(ME.identifier,'Test:Failure'));
end
hSI.acqState='idle';
request.saved.mapPhaseS=[-7e-6 -8e-6];
hSI.hScan2D.saveMaps=@(a,b,c)error('Test:Save','Simulated save failure');
try
    restoreRasterPhaseRecord(hSI,request,backupRoot);
    error('Test:Failure','Failed save accepted');
catch ME
    assert(strcmp(ME.identifier,'Test:Save'));
end
assert(isequal(cell2mat(values(hSI.hScan2D.linePhaseMap)),[-4e-6 -5e-6]));
disp('OFFLINE CONFIG-SPECIFIC PHASE RESTORE PASS');
