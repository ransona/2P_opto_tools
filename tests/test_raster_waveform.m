% Pure waveform tests; never construct a controller or access DAQ hardware.
testRoot=fileparts(mfilename('fullpath'));
addpath(fullfile(fileparts(testRoot),'matlab','raster'));
t=struct('mroiEnable',false,'bidirectional',true,'reverseLineRead',false, ...
    'pixelsPerLine',512,'linesPerFrame',512,'framesPerVolume',5, ...
    'resonantTimebaseTicksPerPeriod',126,'resonantTimebaseRateHz',997950, ...
    'framePeriodS',33264/997950,'triggerHoldOff',0,'stateMachineLoopRate',80e6, ...
    'acquisitionMask',7*ones(512,1),'sampleRateAcq',80e6, ...
    'resonantTimebaseTerminal','/PXI1Slot4/PXI_Trig6');
[allHigh,meta]=buildPhotoStimResonantTTL(t,struct('pattern','allhigh'));
assert(numel(allHigh)==166320 && any(allHigh));
mask=true(512,512,5);
custom=buildPhotoStimResonantTTL(t,struct('pattern','custom','customMask',mask));
assert(isequal(custom,allHigh),'Custom full mask differs from allhigh.');
[x,y]=meshgrid(0:511,0:511);
mask=repmat(mod(floor(x/100)+floor(y/100),2)==0,1,1,5);
checker=buildPhotoStimResonantTTL(t,struct('pattern','checkerboard','checkerSizePixels',100));
custom=buildPhotoStimResonantTTL(t,struct('pattern','custom','customMask',mask));
assert(isequal(custom,checker),'Custom checker differs from named checkerboard.');
empty=buildPhotoStimResonantTTL(t,struct('pattern','custom','customMask',false(512,512,5)));
assert(~any(empty));
scheduled=buildPhotoStimResonantTTL(t,struct('pattern','allhigh','recordVolumes',3,'everyNthVolume',2));
assert(isequal(scheduled(1:166320),allHigh));
assert(~any(scheduled(166321:332640)));
assert(isequal(scheduled(332641:end),allHigh));
assert(~any(allHigh(end-meta.offGuardTicks+1:end)),'End guard must remain low.');
[finite,finiteMeta]=buildPhotoStimResonantTTL(t,struct('pattern','checkerboard', ...
    'recordVolumes',7,'stimDurationS',1.0));
assert(numel(finite)==997950,'Duration must be bounded by resonant ticks, not whole volumes.');
assert(abs(finiteMeta.windowDurationS-1.0)<1/997950);
assert(~any(finite(end-finiteMeta.offGuardTicks+1:end)),'Requested-duration tail must be low.');
failed=false;
try
    buildPhotoStimResonantTTL(t,struct('pattern','custom','customMask',true(512,511,5)));
catch
    failed=true;
end
assert(failed,'Mismatched geometry must be rejected.');
files=[dir(fullfile(fileparts(testRoot),'matlab','raster','*.m')); ...
    dir(fullfile(fileparts(testRoot),'examples','raster-configs','scanimage-r2019b','Raster','Raster','*.m'))];
for k=1:numel(files)
    issues=checkcode(fullfile(files(k).folder,files(k).name),'-id');
    for j=1:numel(issues)
        assert(~strcmp(issues(j).id,'SYNER'),'MATLAB syntax error: %s',issues(j).message);
    end
end
disp('RASTER_OFFLINE_TESTS_PASSED');
