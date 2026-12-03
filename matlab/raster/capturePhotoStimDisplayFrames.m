function frames = capturePhotoStimDisplayFrames(hSI,allowLiveFallback)
%CAPTUREPHOTOSTIMDISPLAYFRAMES Copy ScanImage's completed acquisition frames.
if nargin < 2, allowLiveFallback = false; end
frames = struct('zIndex',{},'zValue',{},'frameNumber',{},'imageData',{},'channels',{});
% ScanImage copies the completed per-plane display result here during a hard
% acquisition abort. Unlike rollingStripeDataBuffer, this is not being
% modified stripe-by-stripe while we read it.
buffer = hSI.hDisplay.lastAcqStripeDataBuffer;
if isempty(buffer) && allowLiveFallback
    buffer = hSI.hDisplay.rollingStripeDataBuffer;
end
if isempty(buffer), return; end
factor = hSI.hDisplay.displayRollingAverageFactor;
if ~isnumeric(factor) || ~isscalar(factor) || ~isfinite(factor) || factor <= 0
    factor = 1;
end
zValues = hSI.hDisplay.displayZs;
for z = 1:numel(buffer)
    if isempty(buffer{z}) || numel(buffer{z}) < 1, continue; end
    stripe = buffer{z};
    % Accept the live-buffer shape as a defensive compatibility fallback.
    if iscell(stripe), stripe = stripe{1}; end
    if isempty(stripe) || isempty(stripe.roiData), continue; end
    roi = stripe.roiData{1};
    if isempty(roi) || isempty(roi.imageData), continue; end
    frames(end+1).zIndex = z; %#ok<AGROW>
    if numel(zValues) >= z, frames(end).zValue = zValues(z); else, frames(end).zValue = NaN; end
    frames(end).frameNumber = roi.frameNumberAcq;
    frames(end).channels = roi.channels;
    frames(end).imageData = cell(size(roi.imageData));
    for ch = 1:numel(roi.imageData)
        if isempty(roi.imageData{ch}) || isempty(roi.imageData{ch}{1}), continue; end
        imageData = single(roi.imageData{ch}{1}) ./ factor;
        % ScanImage's rolling display buffer is stored in the microscope's
        % acquisition orientation. Rotate the validation display clockwise
        % so it matches the spatial orientation used by the pattern preview.
        frames(end).imageData{ch} = rot90(imageData,-1);
    end
end
end
