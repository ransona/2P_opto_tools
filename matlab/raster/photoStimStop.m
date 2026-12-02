function s = photoStimStop()
global photoStimVolumeController
if ~isempty(photoStimVolumeController)
    photoStimVolumeController.stop();
end
s = photoStimStatus();
end
