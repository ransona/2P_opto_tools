function test_raster_volume_divider()
% Test the actual configuration helper with a recording task, without DAQ.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
calls={};
task=struct('createCOPulseChanTicks',@create,'cfgImplicitTiming',@timing, ...
    'set',@setProperty,'control',@control);
for n=[2:16 100 1024]
    calls={};
    source=configureRasterVolumeDivider(task,'PXI1Slot4',0,'/frame',n);
    assert(strcmp(source,'/PXI1Slot4/Ctr0InternalOutput'));
    assert(isequal(calls{1},{'create','PXI1Slot4',0,'PhotoStimVolumeDivider','/frame',n,n,n+2}));
    assert(isequal(calls{2},{'timing','DAQmx_Val_ContSamps'}));
    assert(isequal(calls{3},{'set','exportedCtrOutEventOutputBehavior','DAQmx_Val_Pulse'}));
    assert(isequal(calls{4},{'set','exportedCtrOutEventPulsePolarity','DAQmx_Val_ActiveHigh'}));
    assert(isequal(calls{5},{'control','DAQmx_Val_Task_Verify'}));
end
for n=[0 1 -1 2.5 NaN Inf 2^32-2 2^32-1]
    calls={}; rejected=false;
    try configureRasterVolumeDivider(task,'PXI1Slot4',0,'/frame',n);
    catch, rejected=true;
    end
    assert(rejected && isempty(calls),'Reject invalid geometry before touching hardware.');
end
disp('OFFLINE VOLUME DIVIDER PASS');
    function create(varargin), calls{end+1}=[{'create'} varargin]; end
    function timing(varargin), calls{end+1}=[{'timing'} varargin]; end
    function setProperty(varargin), calls{end+1}=[{'set'} varargin]; end
    function control(varargin), calls{end+1}=[{'control'} varargin]; end
end
