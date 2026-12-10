function results=test_raster_volume_divider_hardware(device)
% Electrical test using synthetic frame pulses; no ScanImage or AOM output.
% Explicit opt-in: reserves ctr3 (frames), ctr0 (divider), ctr1 (monitor).
% Never resets a device or deletes another owner's tasks. A reservation
% conflict fails the test and releases only tasks created here.
if nargin<1, device='PXI1Slot4'; end
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
results=struct('n',{},'frames',{},'mode',{},'expected',{},'observed',{});
for n=[1:8 16 31 100 1024]
    for frames=unique([n n+1 2*n 2*n+1 17*n+1])
        results(end+1)=run(n,frames,false,device); %#ok<AGROW>
    end
end
% Confirm that the old toggle path and pulse path have identical boundaries.
for n=[4 5 8]
    for frames=[n n+1 2*n 2*n+1 17*n+1]
        results(end+1)=run(n,frames,true,device); %#ok<AGROW>
    end
end
% The actual playback start gate must accept the new short volume pulse.
for n=1:8
    for frames=[n n+1 17*n+1]
        results(end+1)=run(n,frames,false,device,true); %#ok<AGROW>
    end
end
fprintf('HARDWARE VOLUME DIVIDER PASS: %d boundary/count/reset cases\n',numel(results));
end

    function result=run(n,frames,legacy,device,viaGate)
        if nargin<5, viaGate=false; end
        frameSource=sprintf('/%s/Ctr3InternalOutput',device);
        clock=dabs.ni.daqmx.Task('RasterDividerTest_Frames');
        clockCleanup=onCleanup(@()release(clock)); %#ok<NASGU>
        clock.createCOPulseChanFreq(device,3,'SyntheticFrame',10000,0.5,0.001);
        clock.cfgImplicitTiming('DAQmx_Val_FiniteSamps',frames);
        % Suppress automatic exports: all signals remain inside the card.
        clock.set('exportedCtrOutEventOutputTerm','');
        assert(isempty(clock.get('exportedCtrOutEventOutputTerm')));
        mode='frame_clock'; source=frameSource;
        divider=[];
        if n>1
            divider=dabs.ni.daqmx.Task('RasterDividerTest_Divider');
            dividerCleanup=onCleanup(@()release(divider)); %#ok<NASGU>
            if legacy
                divider.createCOPulseChanTicks(device,0,'LegacyDivider',frameSource,n-2,2,n+1);
                divider.cfgImplicitTiming('DAQmx_Val_ContSamps');
                source=sprintf('/%s/Ctr0InternalOutput',device);
                mode='legacy_toggle';
            else
                source=configureRasterVolumeDivider(divider,device,0,frameSource,n);
                assert(strcmp(divider.get('exportedCtrOutEventOutputBehavior'),'DAQmx_Val_Pulse'));
                mode='terminal_count_pulse';
            end
            divider.set('exportedCtrOutEventOutputTerm','');
            assert(isempty(divider.get('exportedCtrOutEventOutputTerm')));
        end
        gate=[];
        if viaGate
            gate=dabs.ni.daqmx.Task('RasterDividerTest_StartGate');
            gateCleanup=onCleanup(@()release(gate)); %#ok<NASGU>
            gate.createCOPulseChanTime(device,2,'PlaybackStart',1e-6,1e-6,1e-7);
            gate.channels(1).set('ctrTimebaseSrc',sprintf('/%s/100MHzTimebase',device));
            gate.cfgImplicitTiming('DAQmx_Val_FiniteSamps',1);
            gate.cfgDigEdgeStartTrig(source,'DAQmx_Val_Rising');
            gate.set('exportedCtrOutEventOutputTerm','');
            assert(isempty(gate.get('exportedCtrOutEventOutputTerm')));
            source=sprintf('/%s/Ctr2InternalOutput',device);
            mode=[mode '_start_gate'];
        end
        monitor=dabs.ni.daqmx.Task('RasterDividerTest_Monitor');
        monitorCleanup=onCleanup(@()release(monitor)); %#ok<NASGU>
        monitor.createCICountEdgesChan(device,1,'VolumeCount','DAQmx_Val_CountUp','DAQmx_Val_Rising',0);
        monitor.channels(1).set('countEdgesTerm',source);
        monitor.start();
        if ~isempty(gate), gate.start(); end
        if ~isempty(divider), divider.start(); end
        assert(monitor.readCounterDataScalar()==0,'Unexpected pulse before any frame.');
        clock.start(); clock.waitUntilTaskDone(5);
        observed=monitor.readCounterDataScalar();
        if n==1, expected=frames; else, expected=floor((frames-1)/n); end
        if viaGate, expected=min(expected,1); end
        fprintf('N=%d frames=%d %s expected=%d observed=%d\n',n,frames,mode,expected,observed);
        assert(observed==expected,'Unexpected volume count/startup phase.');
        result=struct('n',n,'frames',frames,'mode',mode, ...
            'expected',expected,'observed',observed);
        clock.stop();
    end
    function release(task)
        try task.abort(); catch, end
        try delete(task); catch, end
    end
