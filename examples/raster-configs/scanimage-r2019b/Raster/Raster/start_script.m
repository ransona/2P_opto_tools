% Called once per experiment after Python assigns expID and expDir.
global hSI
assert(strcmpi(hSI.acqState,'idle'),'ScanImage must be idle before acquisition.');
if ~isfolder(expDir), mkdir(expDir); end
hSI.hScan2D.logFilePath = expDir;
hSI.hScan2D.logFileStem = expID;
photoStimResetVolumeCounter(hSI);
% Python sends GRAB once through workspace_event_port after this script returns.
