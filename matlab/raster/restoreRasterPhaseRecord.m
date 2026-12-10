function result=restoreRasterPhaseRecord(hSI,request,backupRoot)
% Restore a complete config-specific phase map, without saving unrelated CFG settings.
assert(strcmpi(hSI.acqState,'idle'),'Stop acquisition before restoring scan phase.');
assert(~hSI.hRoiManager.mroiEnable,'Restore scan phase with full-field scanning selected.');
global photoStimVolumeController
if ~isempty(photoStimVolumeController) && isvalid(photoStimVolumeController)
    s=photoStimVolumeController.status();
    assert(~s.prepared && ~s.armed,'Stop raster stimulation before restoring scan phase.');
end
scan=hSI.hScan2D; saved=request.saved; expected=request.expected;
normalize=@(p)lower(strrep(char(p),'\','/'));
assert(strcmp(normalize(hSI.hConfigurationSaver.cfgFilename),normalize(saved.configFile)), ...
    'Loaded ScanImage CFG changed; reopen the phase plot.');
assert(strcmp(scan.name,saved.scannerName) && strcmp(class(scan),saved.scannerClass), ...
    'Saved phase map is for a different scanner.');
assert(scan.hAcq.stateMachineLoopRate==saved.sampleRateHz,'ScanImage timing clock differs from the saved record.');
oldKeys=cell2mat(keys(scan.linePhaseMap)); oldValues=cell2mat(values(scan.linePhaseMap));
assert(isequal(oldKeys(:),double(expected.mapVoltages(:))) && ...
    isequal(oldValues(:),double(expected.mapPhaseS(:))) && strcmp(scan.linePhaseMode,expected.mode), ...
    'ScanImage phase map changed since comparison; reopen the phase plot.');
newKeys=double(saved.mapVoltages(:)'); newValues=double(saved.mapPhaseS(:)');
validateattributes(newKeys,{'double'},{'nonempty','finite','nonnegative'});
validateattributes(newValues,{'double'},{'nonempty','finite'});
assert(numel(newKeys)==numel(newValues) && numel(unique(newKeys))==numel(newKeys),'Invalid saved phase table.');
assert(ismember(char(saved.mode),{'Nearest Neighbor','Next Lower','Next Higher','Interpolate'}),'Invalid saved phase lookup mode.');
oldPhase=scan.linePhase; oldMode=scan.linePhaseMode; oldFlag=scan.flagZoomChanged;
if nargin<3, backupRoot='V:\temp\raster_scan_calib\scanphase_backups'; end
if ~isfolder(backupRoot), mkdir(backupRoot); end
backupPath=[tempname(backupRoot) '.mat'];
save(backupPath,'oldKeys','oldValues','oldPhase','oldMode','request');
try
    if ~isempty(oldKeys), remove(scan.linePhaseMap,keys(scan.linePhaseMap)); end
    for k=1:numel(newKeys), scan.linePhaseMap(newKeys(k))=newValues(k); end
    scan.linePhaseMode=char(saved.mode);
    scan.flagZoomChanged=true;
    scan.linePhase=scan.zzzEstimateLinePhase(scan.hCtl.nextResonantVoltage());
    scan.flagZoomChanged=oldFlag;
    scan.saveMaps(true,false,false);
catch ME
    if ~isempty(keys(scan.linePhaseMap)), remove(scan.linePhaseMap,keys(scan.linePhaseMap)); end
    for k=1:numel(oldKeys), scan.linePhaseMap(oldKeys(k))=oldValues(k); end
    scan.linePhaseMode=oldMode;
    scan.flagZoomChanged=true; scan.linePhase=oldPhase; scan.flagZoomChanged=oldFlag;
    try scan.saveMaps(true,false,false); catch restoreError
        warning('Raster:PhaseRestore','Could not save restored map: %s. Backup: %s',restoreError.message,backupPath);
    end
    rethrow(ME);
end
result=struct('backupPath',backupPath,'entryCount',numel(newKeys));
end
