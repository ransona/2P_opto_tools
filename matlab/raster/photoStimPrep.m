function s = photoStimPrep(stimDurationS, options)
%PHOTOSTIMPREP Build and load the placeholder volume waveform.
if nargin < 1 || isempty(stimDurationS)
    error('PhotoStim:DurationRequired', ...
        'PREP requires a positive stimulation duration in seconds.');
end
if nargin < 2 || isempty(options), options = struct(); end
options.stimDurationS = stimDurationS;
global hSI photoStimVolumeController
assert(~isempty(hSI) && isa(hSI,'scanimage.SI'), 'ScanImage hSI is not available.');
if isempty(photoStimVolumeController) || ~isvalidHandle(photoStimVolumeController)
    photoStimVolumeController = PhotoStimVolumeController(hSI);
end
s = photoStimVolumeController.prep(options);
end

function tf = isvalidHandle(obj)
tf = isa(obj,'PhotoStimVolumeController');
end
