function source=configureRasterVolumeDivider(task,device,counterID,frameClock,n)
%CONFIGURERASTERVOLUMEDIVIDER One hardware pulse per N input frame edges.
% Both reload registers contain N (minimum 2). In pulse mode EVERY register
% expiration emits a rising edge; toggle mode would divide by 2*N instead.
% Skip the first complete volume: first pulse at frame N+1, then 2*N+1, ...
% On the installed X Series device the pulse-mode terminal-count edge occurs
% one source edge earlier than the toggle-mode rising edge for the same
% initial-delay setting. N+2 preserves the existing N+1 frame boundary.
% Keep this configuration shared by the controller and electrical bench test.
validateattributes(n,{'numeric'},{'scalar','finite','integer','>=',2,'<=',2^32-3});
task.createCOPulseChanTicks(device,counterID,'PhotoStimVolumeDivider', ...
    frameClock,n,n,n+2);
task.cfgImplicitTiming('DAQmx_Val_ContSamps');
task.set('exportedCtrOutEventOutputBehavior','DAQmx_Val_Pulse');
task.set('exportedCtrOutEventPulsePolarity','DAQmx_Val_ActiveHigh');
task.control('DAQmx_Val_Task_Verify');
source=sprintf('/%s/Ctr%dInternalOutput',device,counterID);
end
