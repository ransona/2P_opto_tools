function ok = stopPhotoStimListener()
global photoStimDedicatedListener
if isempty(photoStimDedicatedListener)
    ok = true; return;
end
try photoStimDedicatedListener.stop(); catch, end
photoStimDedicatedListener=[];
ok = true;
end
