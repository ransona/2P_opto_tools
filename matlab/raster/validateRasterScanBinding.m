function validateRasterScanBinding(basis,current)
%VALIDATERASTERSCANBINDING Reject different files, edited CFGs or live geometry.
fields={'configFile','configFileHash','pixelsPerLine','linesPerFrame','framesPerVolume', ...
    'mroiEnable','bidirectional','reverseLineRead','fillFractionSpatial','linePhase', ...
    'scanZoomFactor','scanRotation','scanAngleMultiplierFast','scanAngleMultiplierSlow', ...
    'scanAngleShiftFast','scanAngleShiftSlow','planeZOffsets','numDiscardFlybackFrames'};
assert(isstruct(basis) && isfield(basis,'configFile') && ~isempty(basis.configFile), ...
    'Raster schema must be associated with a saved MATLAB scan configuration. Capture it first.');
assert(isfield(basis,'configFileHash') && ~isempty(basis.configFileHash), ...
    'Raster schema scan config file is missing or has no fingerprint. Capture a saved CFG first.');
for k=1:numel(fields)
    key=fields{k};
    assert(isfield(basis,key) && isfield(current,key), ...
        'Raster schema scan binding is incomplete (%s); capture and review the schema.',key);
    expected=basis.(key); actual=current.(key);
    if strcmp(key,'configFile')
        matches=strcmpi(strrep(char(expected),'','/'),strrep(char(actual),'','/'));
    elseif isnumeric(expected) && isnumeric(actual)
        matches=isequal(expected(:),actual(:));
    else
        matches=isequal(expected,actual);
    end
    assert(matches,'Raster schema scan configuration mismatch (%s). Load its associated MATLAB config or recapture and review the schema.',key);
end
end
