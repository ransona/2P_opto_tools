function s = photoStimArm()
global photoStimVolumeController
assert(~isempty(photoStimVolumeController), 'Run PREP before ARM.');
photoStimVolumeController.arm();
s = photoStimVolumeController.status();
end
