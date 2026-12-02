function [waveform, timing] = buildPhotoStimPlaceholderVolumeTTL(hSI, options)
%BUILDPHOTOSTIMPLACEHOLDERVOLUMETTL Build a raster-synchronised volume TTL.
if nargin < 2 || isempty(options), options = struct(); end
if ~isfield(options,'sampleRateHz'), options.sampleRateHz = 1e6; end
if ~isfield(options,'offGuardS'), options.offGuardS = 0.010; end
if ~isfield(options,'lineBlockSize'), options.lineBlockSize = 10; end
if ~isfield(options,'everyNthVolume'), options.everyNthVolume = 1; end
if ~isfield(options,'recordVolumes'), options.recordVolumes = 1; end
if ~isfield(options,'pattern'), options.pattern = 'stripes'; end
if ~isfield(options,'checkerSizePixels'), options.checkerSizePixels = 100; end
if ~isfield(options,'frameStartOffsetS'), options.frameStartOffsetS = 0; end
if ~isfield(options,'aomOpticalDelayS'), options.aomOpticalDelayS = 1e-6; end
if ~isfield(options,'linePeriodCorrectionS'), options.linePeriodCorrectionS = 0; end
if ~isfield(options,'framePeriodCorrectionS'), options.framePeriodCorrectionS = 0; end
if ~isfield(options,'triggerSlot'), options.triggerSlot = 1; end

if isstruct(hSI)
    timing = hSI;
    timing.sampleRateHz = options.sampleRateHz;
else
    timing = capturePhotoStimVolumeTiming(hSI, options.sampleRateHz);
end
timing.linePeriodS = timing.linePeriodS + options.linePeriodCorrectionS;
timing.framePeriodS = timing.framePeriodS + options.framePeriodCorrectionS;
timing.volumeDurationS = timing.framesPerVolume * timing.framePeriodS;
assert(all(isfinite([timing.linePeriodS timing.framePeriodS])) && ...
    timing.linePeriodS > 0 && timing.framePeriodS >= timing.linesPerFrame * timing.linePeriodS, ...
    'Corrected raster timing must fit within the frame period.');
assert(~timing.mroiEnable, 'The first placeholder generator supports full-field imaging only.');
assert(timing.pixelsPerLine == 512 && timing.linesPerFrame == 512, ...
    'The first placeholder generator requires a 512x512 frame.');
assert(timing.framesPerVolume >= 1 && timing.framesPerVolume == round(timing.framesPerVolume), ...
    'Invalid frames-per-volume value.');
validateattributes(options.triggerSlot,{'numeric'},{'scalar','integer','>=',1,'<=',timing.framesPerVolume});
leadingFrames = mod(1-options.triggerSlot,timing.framesPerVolume);
leadingTimeS = leadingFrames*timing.framePeriodS;
assert(options.offGuardS >= 0 && options.offGuardS < timing.volumeDurationS, ...
    'offGuardS must be shorter than one volume.');
pattern = lower(char(options.pattern));
assert(ismember(pattern,{'stripes','checkerboard','center_strip_frames_1_3_5','center_strip_all_frames', ...
    'allhigh','constant_high_test'}), ...
    'pattern must be stripes, checkerboard, center_strip_frames_1_3_5, allhigh, or constant_high_test.');
assert(options.checkerSizePixels >= 1 && isfinite(options.checkerSizePixels), ...
    'checkerSizePixels must be positive.');
assert(isfinite(options.sampleRateHz) && options.sampleRateHz > 0, ...
    'sampleRateHz must be positive and finite.');
assert(isfinite(options.lineBlockSize) && options.lineBlockSize >= 1 && ...
    options.lineBlockSize == round(options.lineBlockSize), ...
    'lineBlockSize must be a positive integer.');
assert(isfinite(options.everyNthVolume) && options.everyNthVolume >= 1 && ...
    options.everyNthVolume == round(options.everyNthVolume), ...
    'everyNthVolume must be a positive integer.');
assert(isfinite(options.recordVolumes) && options.recordVolumes >= 1 && ...
    options.recordVolumes == round(options.recordVolumes), ...
    'recordVolumes must be a positive integer.');
assert(isfinite(options.frameStartOffsetS), ...
    'frameStartOffsetS must be finite.');
assert(isfinite(options.aomOpticalDelayS) && options.aomOpticalDelayS >= 0, ...
    'aomOpticalDelayS must be finite and nonnegative.');
assert(options.offGuardS + options.aomOpticalDelayS < timing.volumeDurationS, ...
    'offGuardS plus aomOpticalDelayS must be shorter than one volume.');

% The TTL must lead the optical response, while the electrical low must
% precede the clean-frame boundary by both the configured guard and the AOM
% optical delay.
windowDurationS = timing.volumeDurationS - options.offGuardS - options.aomOpticalDelayS;
windowSamples = floor(windowDurationS * timing.sampleRateHz);
pulseStarts = cell(timing.linesPerFrame,timing.framesPerVolume);
pulseStops = pulseStarts;
binCounts = double(timing.acquisitionMask(:));
assert(numel(binCounts) == timing.pixelsPerLine && all(isfinite(binCounts) & binCounts >= 0) ...
    && sum(binCounts) > 0 && isfinite(timing.sampleRateAcq) && timing.sampleRateAcq > 0, ...
    'ScanImage acquisition pixel mask is unavailable for the current geometry.');
pixelEdgesS = [0; cumsum(binCounts)] / timing.sampleRateAcq;
triggerHoldOffS = timing.triggerHoldOff / timing.stateMachineLoopRate;
% frameStartOffsetS bridges the DO trigger to the first FPGA period edge.
% FPGA holdoff already contains linePhase and the acquisition window delay.
scanOffsetS = triggerHoldOffS + options.frameStartOffsetS - options.aomOpticalDelayS;
offsetSamples = round(scanOffsetS * timing.sampleRateHz);
frameSamples = round(timing.framePeriodS * timing.sampleRateHz);
x = 0:(timing.pixelsPerLine-1);
for frameIdx = 1:timing.framesPerVolume
    for lineIdx = 1:timing.linesPerFrame
        % Derive each line boundary from absolute time. This avoids applying
        % a rounded line length repeatedly and accumulating phase error.
        lineStartS = (frameIdx-1) * timing.framePeriodS + ...
            (lineIdx-1) * timing.linePeriodS + scanOffsetS;
        if strcmp(pattern,'allhigh')
            lineMask = true(1,timing.pixelsPerLine);
        elseif strcmp(pattern,'checkerboard')
            lineMask = mod(floor(x/options.checkerSizePixels) + ...
                floor((lineIdx-1)/options.checkerSizePixels),2) == 0;
        elseif strcmp(pattern,'center_strip_frames_1_3_5') || strcmp(pattern,'center_strip_all_frames')
            lineMask = false(1,timing.pixelsPerLine);
            if strcmp(pattern,'center_strip_all_frames') || any(frameIdx == [1 3 5])
                stripStart = floor((timing.pixelsPerLine-100)/2) + 1;
                lineMask(stripStart:stripStart+99) = true;
            end
        else
            lineHigh = mod(floor((lineIdx-1) / options.lineBlockSize),2) == 0;
            lineMask = repmat(lineHigh,1,timing.pixelsPerLine);
        end
        reverseLine = timing.bidirectional && xor(timing.reverseLineRead, ...
            ~mod(lineIdx,2));
        edgesS = pixelEdgesS;
        if reverseLine
            lineMask = fliplr(lineMask);
            edgesS = pixelEdgesS(end) - flipud(pixelEdgesS);
        end
        transitions = diff([false lineMask false]);
        pulseStarts{lineIdx,frameIdx} = lineStartS + edgesS(transitions > 0);
        pulseStops{lineIdx,frameIdx} = lineStartS + edgesS(transitions < 0);
    end
end

% Build one continuous finite record for the complete requested duration.
% The first volume starts on the hardware trigger; later volume edges are
% intentionally irrelevant because the output task is non-retriggerable.
scheduleSpacing = max(1,round(options.everyNthVolume));
recordVolumes = max(1,round(options.recordVolumes));
starts = vertcat(pulseStarts{:});
stops = vertcat(pulseStops{:});
if strcmp(pattern,'constant_high_test')
    % Bench-only scope test. This intentionally ignores scanner blanking
    % and line timing. Use only with laser/PMTs off. Preserve the complete
    % scheduled volume span and leave the normal off guard at its end.
    starts = 0;
    stops = windowDurationS;
end
waveform = false(round((leadingTimeS+timing.volumeDurationS*recordVolumes)*timing.sampleRateHz),1);
for volumeIdx = 1:scheduleSpacing:recordVolumes
    volumeStartS = leadingTimeS+(volumeIdx-1)*timing.volumeDurationS;
    first = max(ceil(volumeStartS*timing.sampleRateHz), ...
        round((volumeStartS+starts)*timing.sampleRateHz))+1;
    last = min([numel(waveform)-1, floor((volumeStartS+windowDurationS)*timing.sampleRateHz)]);
    last = min(last,round((volumeStartS+stops)*timing.sampleRateHz));
    for pulse = 1:numel(first)
        waveform(first(pulse):last(pulse)) = true;
    end
end

timing.offGuardS = options.offGuardS;
timing.aomOpticalDelayS = options.aomOpticalDelayS;
timing.frameStartOffsetS = options.frameStartOffsetS;
timing.triggerHoldOffS = triggerHoldOffS;
timing.scanOffsetS = scanOffsetS;
timing.offsetSamples = offsetSamples;
timing.frameSamples = frameSamples;
timing.singleVolumeWindowDurationS = windowSamples / timing.sampleRateHz;
timing.singleVolumeWindowSamples = windowSamples;
timing.scheduleVolumes = recordVolumes;
timing.recordVolumes = recordVolumes;
timing.windowDurationS = numel(waveform) / timing.sampleRateHz;
timing.windowSamples = numel(waveform);
timing.lineBlockSize = options.lineBlockSize;
timing.pattern = pattern;
timing.checkerSizePixels = options.checkerSizePixels;
timing.centerStripWidthPixels = 100;
timing.everyNthVolume = options.everyNthVolume;
timing.retriggerable = false;
timing.divideBy = timing.framesPerVolume;
timing.binCounts = binCounts;
timing.pixelEdgesS = pixelEdgesS;
timing.linePeriodCorrectionS = options.linePeriodCorrectionS;
timing.framePeriodCorrectionS = options.framePeriodCorrectionS;
timing.triggerSlot = options.triggerSlot;
timing.leadingFrames = leadingFrames;
timing.leadingTimeS = leadingTimeS;
timing.waveformVersion = ['pattern-' pattern '-v2'];
timing.waveformHighSamples = nnz(waveform);
timing.waveformLowSamples = numel(waveform) - nnz(waveform);
end
