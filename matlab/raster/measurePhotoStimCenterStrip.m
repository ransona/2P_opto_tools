function result = measurePhotoStimCenterStrip(file, pageRange, triggerFrame, timing)
% Measure strip phase in raw TIFF coordinates using the acquisition mask.
% Pages must be consecutive, single-channel ScanImage frames. triggerFrame
% is the acquired frame number at the start edge of the DO record.
assert(timing.bidirectional && ~timing.mroiEnable, ...
    'Center-strip calibration requires full-field bidirectional acquisition.');
validateattributes(pageRange,{'numeric'},{'integer','positive','numel',2});
validateattributes(triggerFrame,{'numeric'},{'integer','positive','scalar'});
assert(pageRange(2) >= pageRange(1), 'Last page must follow first page.');
reader = Tiff(file,'r');
closeReader = onCleanup(@()reader.close()); %#ok<NASGU>
edges = [0; cumsum(double(timing.acquisitionMask(:)))] / timing.sampleRateAcq;
p = timing.pixelsPerLine;
assert(numel(edges)==p+1 && all(diff(edges)>0), 'Invalid acquisition pixel mask.');
lineCount = timing.linesPerFrame;
phase0 = NaN(pageRange(2)-pageRange(1)+1,1);
lineSlope = phase0;
active = false(size(phase0));
frameNumbers = phase0;
for page = pageRange(1):pageRange(2)
    k = page-pageRange(1)+1;
    reader.setDirectory(page);
    desc = reader.getTag('ImageDescription');
    token = regexp(desc,'(?m)^frameNumberAcquisition\s*=\s*(\d+)','tokens','once');
    assert(~isempty(token),'Use the original logged ScanImage TIFF with frame metadata.');
    frameNumbers(k) = str2double(token{1});
    im = double(reader.read());
    assert(isequal(size(im),[lineCount p]),'TIFF dimensions do not match the timing snapshot.');
    baseline = median(im,2);
    noise = max(1,1.4826*median(abs(im-baseline),2));
    weights = max(0, im-baseline-max(8*noise,100));
    mass = sum(weights,2);
    center = (weights*((0:p-1)'+0.5)) ./ max(mass,1);
    % A real strip has sustained column contrast on both sweep directions.
    % Sparse bright pixels in blank frames can have substantial row mass.
    profile = [mean(im(1:2:end,:),1); mean(im(2:2:end,:),1)];
    profile = conv2(profile,ones(1,11)/11,'valid');
    profileContrast = max(profile,[],2)-median(profile,2);
    profileNoise = max(1,1.4826*median(abs(diff(profile,1,2)),2));
    active(k) = all(profileContrast > max(30,8*profileNoise));
    if ~active(k), continue, end
    valid = mass > 3000 & center > 55 & center < p-55;
    phase = interp1(0:p,edges,center) - edges(p/2+1);
    reverse = xor(logical(timing.reverseLineRead),mod((1:lineCount)',2)==0);
    phase(reverse) = -phase(reverse);
    blocks = 16;
    phaseBlock = NaN(blocks,1);
    rowBlock = phaseBlock;
    for b = 1:blocks
        rows = (floor((b-1)*lineCount/blocks)+1):floor(b*lineCount/blocks);
        a = phase(rows(valid(rows) & ~reverse(rows)));
        z = phase(rows(valid(rows) & reverse(rows)));
        if numel(a)<4 || numel(z)<4, continue, end
        if abs(median(a)-median(z)) > 2e-6, continue, end
        phaseBlock(b) = (median(a)+median(z))/2;
        rowBlock(b) = mean(rows)-1;
    end
    good = isfinite(phaseBlock);
    if nnz(good) < 12, continue, end
    fit = polyfit(rowBlock(good),phaseBlock(good),1);
    lineSlope(k) = fit(1);
    phase0(k) = fit(2);
end
assert(all(diff(frameNumbers)==1),'Select consecutive pages from one logged channel.');
relative = frameNumbers-triggerFrame;
slots = mod(frameNumbers-1,timing.framesPerVolume)+1;
valid = isfinite(phase0) & relative>=0;
assert(nnz(valid)>=2,'Too few frames with an unclipped, parity-consistent strip.');
% Keep consecutive visible observations on the same plane. This avoids
% spanning a phase wrap when the band passes beyond the image edges.
best = [];
for slot = unique(slots(valid))'
    indices = find(valid & slots==slot);
    boundaries = [0; find(diff(relative(indices))~=timing.framesPerVolume | ...
        abs(diff(phase0(indices)))>10e-6); numel(indices)];
    for k=1:numel(boundaries)-1
        run = indices(boundaries(k)+1:boundaries(k+1));
        if numel(run)>numel(best), best=run; end
    end
end
assert(numel(best)>=3,'Need three consecutive visible volumes on the same plane.');
fit = polyfit(relative(best),phase0(best),1);
% phase0 is the measured center-of-strip timing for the first line of each
% frame.  The intercept is therefore the delay of the middle of the first
% line's bar at the DO trigger frame; use its negative as the correction.
firstLineCenterDelayS = fit(2);
result = struct('firstLineCenterDelayS',firstLineCenterDelayS, ...
    'offsetDeltaS',-firstLineCenterDelayS, 'frameDeltaS',-fit(1), ...
    'lineDeltaS',-median(lineSlope(best)), 'activeSlots',unique(slots(active & relative>=0))', ...
    'triggerSlot',mod(triggerFrame-1,timing.framesPerVolume)+1, ...
    'fitFrames',frameNumbers(best)', 'fitResidualS', ...
    sqrt(mean((phase0(best)-polyval(fit,relative(best))).^2)));
end
