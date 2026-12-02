function s=photoStimResetVolumeCounter(hSI)
%PHOTOSTIMRESETVOLUMECOUNTER Reset/start the volume divider before a grab.
global photoStimVolumeController
if isempty(photoStimVolumeController) || ~isa(photoStimVolumeController,'PhotoStimVolumeController')
    photoStimVolumeController=PhotoStimVolumeController(hSI);
end
photoStimVolumeController.resetVolumeCounter();
s=photoStimVolumeController.status();
end
