function s = photoStimStatus()
global photoStimVolumeController
if isempty(photoStimVolumeController)
    s = struct('prepared',false,'armed',false,'message','not prepared');
else
    s = photoStimVolumeController.status();
end
end
