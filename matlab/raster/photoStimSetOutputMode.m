function s = photoStimSetOutputMode(mode)
%PHOTOSTIMSETOUTPUTMODE Select continuous imaging high or gated stimulation.
global photoStimVolumeController
global hSI
if isempty(photoStimVolumeController) || ~isa(photoStimVolumeController,'PhotoStimVolumeController')
    photoStimVolumeController=PhotoStimVolumeController(hSI);
end
s=photoStimVolumeController.setOutputMode(mode);
end
