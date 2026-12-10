function result=applyRasterPhaseFit(hSI,request,backupRoot)
% Update only selected internal phase-map entries, retaining a recovery copy.
assert(strcmpi(hSI.acqState,'idle'),'Stop acquisition before applying a scan-phase fit.');
assert(~hSI.hRoiManager.mroiEnable,'Phase fitting requires full-field scanning.');
global photoStimVolumeController
if ~isempty(photoStimVolumeController) && isvalid(photoStimVolumeController)
    status=photoStimVolumeController.status();
    assert(~status.prepared && ~status.armed,'Stop raster stimulation before applying a scan-phase fit.');
end
scan=hSI.hScan2D;
zooms=double(request.zooms(:)'); phases=double(request.phaseS(:)');
validateattributes(zooms,{'double'},{'nonempty','finite','integer','>=',1});
validateattributes(phases,{'double'},{'nonempty','finite'});
assert(numel(zooms)==numel(phases) && numel(unique(zooms))==numel(zooms),'Invalid fit targets.');
mapVoltages=cell2mat(keys(scan.linePhaseMap));
mapPhaseS=cell2mat(values(scan.linePhaseMap));
assert(isequal(mapVoltages(:),double(request.expected.mapVoltages(:))) && ...
    isequal(mapPhaseS(:),double(request.expected.mapPhaseS(:))), ...
    'ScanImage phase map changed since preview. Close and reopen the phase plot.');
fovAtZoomOne=scan.hCtl.nextResonantFov()*hSI.hRoiManager.scanZoomFactor;
assert(abs(fovAtZoomOne-request.expected.fovAtZoomOne)<1e-9 && ...
    scan.hAcq.stateMachineLoopRate==request.expected.sampleRateHz, ...
    'ScanImage geometry/timing changed since preview. Close and reopen the phase plot.');
targetVoltages=zeros(size(zooms));
for k=1:numel(zooms)
    targetVoltages(k)=round(scan.zzzResonantFov2Volts(fovAtZoomOne/zooms(k))*1000)/1000;
end
assert(numel(unique(targetVoltages))==numel(targetVoltages),'Selected zooms share a phase-map voltage key.');
phases=round(phases*scan.hAcq.stateMachineLoopRate)/scan.hAcq.stateMachineLoopRate;
oldPhase=scan.linePhase; oldFlag=scan.flagZoomChanged;
if nargin<3, backupRoot='V:\temp\raster_scan_calib\scanphase_backups'; end
if ~isfolder(backupRoot), mkdir(backupRoot); end
backupPath=[tempname(backupRoot) '.mat'];
save(backupPath,'mapVoltages','mapPhaseS','oldPhase','request','targetVoltages','phases');
try
    for k=1:numel(zooms), scan.linePhaseMap(targetVoltages(k))=phases(k); end
    % Match ScanImage's own zoom-update path. Suppress caching the new phase
    % under the previous physical scanner voltage while idle.
    scan.flagZoomChanged=true;
    scan.linePhase=scan.zzzEstimateLinePhase(scan.hCtl.nextResonantVoltage());
    scan.flagZoomChanged=oldFlag;
    scan.saveMaps(true,false,false);
catch ME
    remove(scan.linePhaseMap,keys(scan.linePhaseMap));
    for k=1:numel(mapVoltages), scan.linePhaseMap(mapVoltages(k))=mapPhaseS(k); end
    scan.flagZoomChanged=true; scan.linePhase=oldPhase; scan.flagZoomChanged=oldFlag;
    try scan.saveMaps(true,false,false); catch restoreError
        warning('Raster:PhaseRestore','Could not save restored map: %s. Backup: %s',restoreError.message,backupPath);
    end
    rethrow(ME);
end
result=struct('zooms',zooms,'phaseS',phases,'backupPath',backupPath);
end
