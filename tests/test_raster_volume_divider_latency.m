function results=test_raster_volume_divider_latency(device)
% Compare legacy/pulse first-edge timing with a 100 MHz hardware measurement.
% Explicit electrical test: ctr3=frames, ctr0=divider, ctr2=interval input.
% No physical exports or stimulation output. Requires those counters free.
if nargin<1, device='PXI1Slot4'; end
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
results=struct('n',{},'legacyS',{},'pulseS',{},'differenceS',{});
for n=[4 5 8]
    old=zeros(1,5); pulse=old;
    for k=1:5
        old(k)=measure(device,n,true);
        pulse(k)=measure(device,n,false);
    end
    difference=pulse-old;
    fprintf('N=%d pulse-minus-toggle latency: median %.1f ns range [%.1f, %.1f] ns\n', ...
        n,median(difference)*1e9,min(difference)*1e9,max(difference)*1e9);
    assert(all(abs(difference)<=100e-9),'Divider mode changes timing by over 100 ns.');
    results(end+1)=struct('n',n,'legacyS',old,'pulseS',pulse,'differenceS',difference); %#ok<AGROW>
end
disp('HARDWARE VOLUME DIVIDER LATENCY PASS');
end

function value=measure(device,n,legacy)
frameSource=sprintf('/%s/Ctr3InternalOutput',device);
clock=dabs.ni.daqmx.Task('RasterDividerLatency_Frames');
clockCleanup=onCleanup(@()release(clock)); %#ok<NASGU>
clock.createCOPulseChanFreq(device,3,'SyntheticFrame',10000,0.5,0.001);
clock.cfgImplicitTiming('DAQmx_Val_FiniteSamps',n+2);
clock.set('exportedCtrOutEventOutputTerm','');
assert(isempty(clock.get('exportedCtrOutEventOutputTerm')));
divider=dabs.ni.daqmx.Task('RasterDividerLatency_Divider');
dividerCleanup=onCleanup(@()release(divider)); %#ok<NASGU>
if legacy
    divider.createCOPulseChanTicks(device,0,'LegacyDivider',frameSource,n-2,2,n+1);
    divider.cfgImplicitTiming('DAQmx_Val_ContSamps');
    source=sprintf('/%s/Ctr0InternalOutput',device);
else
    source=configureRasterVolumeDivider(divider,device,0,frameSource,n);
end
divider.set('exportedCtrOutEventOutputTerm','');
assert(isempty(divider.get('exportedCtrOutEventOutputTerm')));
probe=dabs.ni.daqmx.Task('RasterDividerLatency_Interval');
probeCleanup=onCleanup(@()release(probe)); %#ok<NASGU>
ch=probe.createCITwoEdgeSepChan(device,2,'FirstVolumeDelay', ...
    'DAQmx_Val_Rising','DAQmx_Val_Rising',20e-9,1,'DAQmx_Val_Seconds');
ch.set('twoEdgeSepFirstTerm',frameSource);
ch.set('twoEdgeSepSecondTerm',source);
ch.set('ctrTimebaseSrc',sprintf('/%s/100MHzTimebase',device));
% Buffer the first interval in hardware; a scalar on-demand read after the
% finite synthetic source has stopped would wait for a new pair of edges.
probe.cfgImplicitTiming('DAQmx_Val_ContSamps',100);
probe.cfgInputBuffer(100);
probe.start(); divider.start(); clock.start();
clock.waitUntilTaskDone(5);
[value,count]=probe.readCounterData(1,5);
assert(count==1,'Missing first-volume timing measurement.');
assert(abs(value-n/10000)<1e-6,'First volume edge is on the wrong input frame.');
clock.stop();
end

function release(task)
try task.abort(); catch, end
try delete(task); catch, end
end
