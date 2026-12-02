function ok = closePhotoStimGui()
%CLOSEPHOTOSTIMGUI Close the optional photostimulation GUI only.
h=findall(0,'Type','figure','Tag','PhotoStimVolumeGUI');
for k=1:numel(h), close(h(k)); end
ok=true;
end
