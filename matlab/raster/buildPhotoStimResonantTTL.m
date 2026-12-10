function [waveform, timing] = buildPhotoStimResonantTTL(hSI, options)
%BUILD PHOTOSTIM TTL IN RESONANT-TIMEBASE TICKS.
% One output sample corresponds to one ScanImage resonant-timebase tick.
% This removes the independent nominal-1-MHz clock from the raster timing.
if nargin < 2 || isempty(options), options = struct(); end
defaults = struct('offGuardS',0.010,'lineBlockSize',10,'everyNthVolume',1, ...
    'recordVolumes',1,'pattern','stripes','checkerSizePixels',100, ...
    'frameStartOffsetS',0,'linePeriodCorrectionS',0, ...
    'aomOpticalDelayS',1e-6,'triggerSlot',1);
names = fieldnames(defaults);
for k = 1:numel(names)
    if ~isfield(options,names{k}), options.(names{k}) = defaults.(names{k}); end
end
if isstruct(hSI)
    timing = hSI;
else
    timing = capturePhotoStimVolumeTiming(hSI,1e6);
end
assert(~timing.mroiEnable,'The resonant-timebase builder supports full-field imaging only.');
assert(timing.bidirectional,'The resonant-timebase builder currently requires bidirectional scanning.');
assert(timing.pixelsPerLine == 512 && timing.linesPerFrame == 512, ...
    'The current resonant-timebase builder requires a 512x512 frame.');
assert(timing.resonantTimebaseTicksPerPeriod == 2*floor(timing.resonantTimebaseTicksPerPeriod/2), ...
    'The resonant timebase period must contain an even number of ticks.');
assert(timing.framesPerVolume >= 1 && timing.framesPerVolume == round(timing.framesPerVolume), ...
    'Invalid frames-per-volume value.');
assert(options.recordVolumes >= 1 && options.recordVolumes == round(options.recordVolumes), ...
    'recordVolumes must be a positive integer.');
assert(options.everyNthVolume >= 1 && options.everyNthVolume == round(options.everyNthVolume), ...
    'everyNthVolume must be a positive integer.');

pattern = lower(char(options.pattern));
assert(ismember(pattern,{'stripes','checkerboard','center_strip_frames_1_3_5','center_strip_all_frames','allhigh','constant_high_test','custom'}), ...
    'Unsupported stimulation pattern.');
validateattributes(options.checkerSizePixels,{'numeric'},{'scalar','integer','positive','finite'});
validateattributes(options.lineBlockSize,{'numeric'},{'scalar','integer','positive','finite'});
if strcmp(pattern,'custom')
    assert(isfield(options,'customMask') && islogical(options.customMask) && ...
        size(options.customMask,1)==timing.linesPerFrame && ...
        size(options.customMask,2)==timing.pixelsPerLine && ...
        size(options.customMask,3)==timing.framesPerVolume,'Custom mask must match the captured volume.');
end
tickRate = timing.resonantTimebaseRateHz;
ticksPerPeriod = double(timing.resonantTimebaseTicksPerPeriod);
lineTicks = round(ticksPerPeriod/2 + options.linePeriodCorrectionS*tickRate);
frameTicks = round(timing.framePeriodS * tickRate);
volumeTicks = timing.framesPerVolume * frameTicks;
assert(frameTicks >= timing.linesPerFrame*lineTicks, ...
    'The resonant tick frame is shorter than the image raster.');
offGuardTicks = round(options.offGuardS*tickRate);
aomDelayTicks = round(options.aomOpticalDelayS*tickRate);
assert(offGuardTicks + aomDelayTicks < volumeTicks, ...
    'The guard and AOM delay must fit within one volume.');
scanOffsetExactTicks = (timing.triggerHoldOff/timing.stateMachineLoopRate + ...
    options.frameStartOffsetS - options.aomOpticalDelayS)*tickRate;
scanOffsetTicks = round(scanOffsetExactTicks); % legacy diagnostic field only
leadingFrames = mod(1-options.triggerSlot,timing.framesPerVolume);
leadingTicks = leadingFrames*frameTicks;
windowTicks = volumeTicks - offGuardTicks - aomDelayTicks;

binCounts = double(timing.acquisitionMask(:));
assert(numel(binCounts) == timing.pixelsPerLine && all(isfinite(binCounts) & binCounts >= 0), ...
    'ScanImage acquisition pixel mask is unavailable.');
pixelEdgesS = [0;cumsum(binCounts)] / timing.sampleRateAcq;
pixelEdgesExactTicks = pixelEdgesS*tickRate;
pixelEdgesTicks = round(pixelEdgesExactTicks); % legacy diagnostic field only
assert(pixelEdgesExactTicks(end) <= lineTicks, ...
    'Acquisition pixel timing exceeds the resonant half-line.');

starts = zeros(0,1); stops = zeros(0,1);
x = 0:(timing.pixelsPerLine-1);
for frameIdx = 1:timing.framesPerVolume
    for lineIdx = 1:timing.linesPerFrame
        if strcmp(pattern,'custom')
            lineMask = options.customMask(lineIdx,:,frameIdx);
        elseif strcmp(pattern,'allhigh')
            lineMask = true(1,timing.pixelsPerLine);
        elseif strcmp(pattern,'checkerboard')
            lineMask = mod(floor(x/options.checkerSizePixels) + ...
                floor((lineIdx-1)/options.checkerSizePixels),2) == 0;
        elseif strcmp(pattern,'center_strip_frames_1_3_5') || strcmp(pattern,'center_strip_all_frames')
            lineMask = false(1,timing.pixelsPerLine);
            if strcmp(pattern,'center_strip_all_frames') || any(frameIdx == [1 3 5])
                first = floor((timing.pixelsPerLine-100)/2)+1;
                lineMask(first:first+99) = true;
            end
        else
            lineMask = repmat(mod(floor((lineIdx-1)/options.lineBlockSize),2) == 0, ...
                1,timing.pixelsPerLine);
        end
        reverseLine = timing.bidirectional && xor(timing.reverseLineRead,~mod(lineIdx,2));
        edges = pixelEdgesExactTicks;
        if reverseLine
            lineMask = fliplr(lineMask);
            edges = pixelEdgesExactTicks(end)-flipud(pixelEdgesExactTicks);
        end
        trans = diff([false lineMask false]);
        lineStart = (frameIdx-1)*frameTicks + (lineIdx-1)*lineTicks + scanOffsetExactTicks;
        % Compose offset, scan direction and pixel timing before quantizing.
        % Separate rounding discards fractional calibration corrections and
        % makes reversed edges depend on the rounded image-window duration.
        starts = [starts; round(lineStart + edges(trans > 0))]; %#ok<AGROW>
        stops = [stops; round(lineStart + edges(trans < 0))]; %#ok<AGROW>
    end
end
if strcmp(pattern,'constant_high_test')
    starts = 0;
    stops = windowTicks;
end

recordVolumes = round(options.recordVolumes);
waveform = false(leadingTicks + recordVolumes*volumeTicks,1);
for volumeIdx = 1:options.everyNthVolume:recordVolumes
    base = leadingTicks + (volumeIdx-1)*volumeTicks;
    % A negative electrical offset must not illuminate the preceding skipped
    % volume. Clip each active volume independently, including its first tick.
    first = max(base,base + starts);
    last = min(base + stops, min(numel(waveform),base + windowTicks));
    for k = 1:numel(first)
        % Edges delimit a half-open interval [startTick, stopTick). Sample
        % index stopTick+1 is already LOW; including it widens every bright
        % region by one output tick and shrinks its complementary dark region.
        lo = first(k)+1; hi = last(k);
        if hi >= lo, waveform(lo:hi) = true; end
    end
end

if isfield(options,'stimDurationS')
    validateattributes(options.stimDurationS,{'numeric'},{'scalar','finite','positive'});
    % Preserve volume alignment, but stop the finite record at the requested
    % duration instead of rounding its length up to a complete final volume.
    durationTicks = ceil(options.stimDurationS*tickRate);
    waveform = waveform(1:min(numel(waveform),leadingTicks+durationTicks));
    if offGuardTicks > 0
        waveform(max(1,numel(waveform)-offGuardTicks+1):end)=false;
    else
        waveform(end)=false;
    end
    timing.requestedDurationS = options.stimDurationS;
end

timing.sampleRateHz = tickRate;
timing.sampleClockMode = 'resonantTimebase';
timing.sampleClockSource = timing.resonantTimebaseTerminal;
timing.resonantTimebaseRateHz = tickRate;
timing.ticksPerResonantPeriod = ticksPerPeriod;
timing.ticksPerLine = lineTicks;
timing.frameTicks = frameTicks;
timing.volumeTicks = volumeTicks;
timing.offGuardTicks = offGuardTicks;
timing.aomDelayTicks = aomDelayTicks;
timing.scanOffsetTicks = scanOffsetTicks;
timing.scanOffsetExactTicks = scanOffsetExactTicks;
timing.windowTicks = windowTicks;
timing.leadingFrames = leadingFrames;
timing.leadingTicks = leadingTicks;
timing.recordVolumes = recordVolumes;
timing.scheduleVolumes = recordVolumes;
timing.everyNthVolume = options.everyNthVolume;
timing.pattern = pattern;
timing.checkerSizePixels = options.checkerSizePixels;
timing.frameStartOffsetS = options.frameStartOffsetS;
timing.aomOpticalDelayS = options.aomOpticalDelayS;
timing.offGuardS = options.offGuardS;
timing.linePeriodCorrectionS = options.linePeriodCorrectionS;
timing.framePeriodCorrectionS = 0;
timing.waveformVersion = ['resonant-ticks-' pattern '-v3-compose-then-round'];
timing.waveformHighSamples = nnz(waveform);
timing.waveformLowSamples = numel(waveform)-nnz(waveform);
timing.windowDurationS = numel(waveform)/tickRate;
timing.windowSamples = numel(waveform);
timing.retriggerable = false;
timing.divideBy = timing.framesPerVolume;
timing.binCounts = binCounts;
timing.pixelEdgesTicks = pixelEdgesTicks;
end
