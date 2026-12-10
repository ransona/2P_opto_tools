% Offline: use mock lookup functions, never construct ScanImage or DAQ tasks.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
scan=struct('name','MockScanner','linePhase',-2e-6,'linePhaseMode','Nearest Neighbor', ...
    'linePhaseMap',containers.Map([1 2],[-1e-6 -2e-6]), ...
    'hCtl',struct('nextResonantFov',@()0.5), ...
    'hAcq',struct('stateMachineLoopRate',80e6), ...
    'zzzResonantFov2Volts',@(fov)4*fov, ...
    'zzzEstimateLinePhase',@(voltage)-voltage*1e-6);
hSI=struct('hScan2D',scan,'hRoiManager',struct('scanZoomFactor',2,'mroiEnable',false), ...
    'hConfigurationSaver',struct('cfgFilename','C:\mock.cfg'));
result=captureRasterPhaseOffsets(hSI,[1 2 4]);
assert(isequal(result.zooms,[1 2 3 4]));
assert(max(abs(result.phaseS-[-4 -2 -4/3 -1]*1e-6))<1e-12);
assert(hSI.hRoiManager.scanZoomFactor==2 && hSI.hScan2D.linePhase==-2e-6);
hSI.hScan2D.linePhaseMap=containers.Map('KeyType','double','ValueType','double');
result=captureRasterPhaseOffsets(hSI,[]);
assert(isempty(result.zooms) && ~isempty(result.error));
hSI.hRoiManager.mroiEnable=true;
result=captureRasterPhaseOffsets(hSI,[1 2]);
assert(isempty(result.zooms) && ~isempty(result.error));
disp('OFFLINE PHASE PLOT READOUT PASS');
