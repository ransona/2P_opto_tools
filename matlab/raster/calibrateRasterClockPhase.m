function result=calibrateRasterClockPhase(targetS)
%CALIBRATERASTERCLOCKPHASE Electrical calibration within the current Grab.
% Leaves the verified delayed clock running; no stimulation output is driven.
global hSI
if nargin<1, targetS=750e-9; end
assert(strcmpi(hSI.acqState,'grab'),'Start Grab before calibrating clock phase.');
rasterPhaseCorrectedClock('enable');
periodS=1/(hSI.hScan2D.scannerFrequency*hSI.hScan2D.resonantTimebaseTicksPerPeriod);
% The volume source depends on the active stack geometry.  With one plane
% there is no frame divider: the ScanImage frame clock is the volume edge.
% For multi-plane stacks PhotoStimVolumeController divides the frame clock
% with Slot4 ctr0 and routes its output as Ctr0InternalOutput.  Calibration
% must measure the same source that will start playback.
framesPerVolume=hSI.hStackManager.numFramesPerVolumeWithFlyback;
assert(isscalar(framesPerVolume) && isfinite(framesPerVolume) && ...
    framesPerVolume>=1 && framesPerVolume==round(framesPerVolume), ...
    'Invalid frames-per-volume value.');
if framesPerVolume==1
    volumeSource='/PXI1Slot3/PXI_Trig1';
else
    volumeSource='/PXI1Slot4/Ctr0InternalOutput';
end
guard=onCleanup(@()rasterClockPhaseProbe('stop')); %#ok<NASGU>
raw=measure('/PXI1Slot4/PXI_Trig6');
delay=200e-9;
edge='DAQmx_Val_Rising';
trials=struct('delayS',{},'phaseS',{},'jitterS',{},'edge',{});
for k=1:6
    rasterPhaseCorrectedClock('prepare',delay,edge);
    rasterPhaseCorrectedClock('start');
    shifted=measure('/PXI1Slot4/PXI_Trig7');
    phase=median(shifted);
    errorS=mod(targetS-phase+periodS/2,periodS)-periodS/2;
    trials(end+1)=struct('delayS',delay,'phaseS',phase,'jitterS',std(shifted),'edge',edge); %#ok<AGROW>
    fprintf('CLOCK_PHASE raw=%.0f ns delay=%.0f ns measured=%.0f ns error=%.0f ns\n', ...
        median(raw)*1e9,delay*1e9,phase*1e9,errorS*1e9);
    if abs(errorS)<=20e-9, break; end
    delay=round(mod(delay+errorS,periodS)/10e-9)*10e-9;
    if delay<20e-9 || delay>900e-9
        assert(strcmp(edge,'DAQmx_Val_Rising'),'Clock phase cannot be reached with either input edge.');
        edge='DAQmx_Val_Falling'; delay=200e-9;
    end
end
assert(abs(errorS)<=20e-9,'Clock phase did not converge.');
% Verify there is one corrected output edge per original resonant tick.
rasterClockPhaseProbe('prepare_counts','/PXI1Slot4/PXI_Trig0','/PXI1Slot4/PXI_Trig7');
rasterClockPhaseProbe('start');
samples=rasterClockPhaseProbe('read');
counts=diff(double(samples.seconds));
expected=hSI.hScan2D.resonantTimebaseTicksPerPeriod;
assert(samples.count==2500 && all(abs(counts-expected)<=1) && abs(mean(counts)-expected)<.01, ...
    'Corrected clock is missing or adding sample edges.');
result=struct('rawPhaseS',median(raw),'targetS',targetS,'correctedPhaseS',phase, ...
    'errorS',errorS,'delayS',delay,'edge',edge,'trials',trials, ...
    'ticksPerPeriodMean',mean(counts),'ticksPerPeriodMin',min(counts), ...
    'ticksPerPeriodMax',max(counts),'source','/PXI1Slot4/PXI_Trig7', ...
    'framesPerVolume',framesPerVolume,'volumeSource',volumeSource);
% A stable clock alone does not ensure a deterministic FIRST sample. Measure
% and move the actual volume-derived start pulse midway between clock edges.
rasterClockPhaseProbe('prepare',volumeSource,'/PXI1Slot4/PXI_Trig7',8);
rasterClockPhaseProbe('start'); vg=rasterClockPhaseProbe('read');
assert(vg.count==8,'Incomplete volume-to-clock measurement.');
result.volumeToClockMedianS=median(vg.seconds);
gate=[];
gateCleanup=[];
gateDelay=100e-9;
for k=1:6
    clear gateCleanup;
    gate=dabs.ni.daqmx.Task('Opto_StartMarginProbe');
    % Capture this handle by value. A nested cleanup that accesses the parent
    % workspace can fail during exception unwinding in R2019b, leaking ctr2.
    gateCleanup=onCleanup(@()releaseRasterCalibrationTask(gate));
    gc=gate.createCOPulseChanTime('PXI1Slot4',2,'StartMargin',1e-6,1e-6,gateDelay);
    gc.set('ctrTimebaseSrc','/PXI1Slot4/100MHzTimebase');
    gate.cfgImplicitTiming('DAQmx_Val_FiniteSamps',1);
    gate.cfgDigEdgeStartTrig(volumeSource,'DAQmx_Val_Rising');
    gate.set('startTrigRetriggerable',true);
    gc.set('enableInitialDelayOnRetrigger',true);
    rasterClockPhaseProbe('prepare','/PXI1Slot4/Ctr2InternalOutput','/PXI1Slot4/PXI_Trig7',8);
    rasterClockPhaseProbe('start'); gate.start();
    gm=rasterClockPhaseProbe('read');
    if gm.count~=8 || numel(gm.seconds)~=8 || any(~isfinite(gm.seconds))
        fprintf('START_MARGIN attempt=%d delay=%.0f ns rejected: incomplete batch (%d/8 pulses)\n', ...
            k,gateDelay*1e9,gm.count);
        assert(k<6,'Incomplete start-pulse-to-clock measurement after %d attempts (%d/8 pulses).',k,gm.count);
        % Coincident edges can leave a two-edge interval unmeasured. Use
        % partial data only to move the probe away from that edge; never
        % accept it as verification. With no intervals, try a quarter tick.
        usable=double(gm.seconds(isfinite(gm.seconds)));
        if isempty(usable), adjustment=periodS/4; else, adjustment=median(usable)-periodS/2; end
        gateDelay=max(20e-9,round((mod(gateDelay+adjustment-20e-9,periodS)+20e-9)/10e-9)*10e-9);
        continue;
    end
    margin=rasterStartMarginDecision(gm.seconds,periodS,gateDelay);
    gap=margin.medianS;
    fprintf('START_MARGIN attempt=%d delay=%.0f ns median=%.0f ns range=[%.0f,%.0f] ns safe=%d\n', ...
        k,gateDelay*1e9,gap*1e9,margin.minS*1e9,margin.maxS*1e9,margin.safe);
    if margin.wrapped
        fprintf('START_MARGIN wrapped edge cluster: phase=%.0f ns; adjusting delay\n',margin.steeringGapS*1e9);
    end
    % A centered median alone is insufficient: one pulse may still fall
    % next to a clock edge. Remeasure that batch before withholding READY.
    % A centered but unsafe batch keeps its delay; moving a correctly
    % centered gate in response to an outlier would make alignment worse.
    if margin.accept, break; end
    if k==6, break; end % Retain the delay actually measured on the last trial.
    gateDelay=margin.nextDelayS;
end
assert(margin.safe, ...
    ['Playback start pulse is too close to a sample edge after %d measurements. ' ...
     'Delay %.0f ns; measured range [%.0f,%.0f] ns; required (200,%.0f) ns.'], ...
    k,gateDelay*1e9,margin.minS*1e9,margin.maxS*1e9,(periodS-200e-9)*1e9);
result.startMarginMeasurementAttempts=k;
% These intervals are measured on successive volume edges. Repeat the
% measurements if phase drift makes their first combined estimate ambiguous;
% never relax the timing tolerance or restart Grab/stimulation as a retry.
for latencyAttempt=1:3
    if latencyAttempt>1
        vg=measureInterval(volumeSource,'/PXI1Slot4/PXI_Trig7');
        gm=measureInterval('/PXI1Slot4/Ctr2InternalOutput','/PXI1Slot4/PXI_Trig7');
        gap=median(gm.seconds);
    end
    gl=measureInterval(volumeSource,'/PXI1Slot4/Ctr2InternalOutput');
    result.volumeToClockMedianS=median(vg.seconds);
    result.startGateLatencyS=median(gl.seconds);
    advance=round((result.startGateLatencyS+gap-result.volumeToClockMedianS)/periodS);
    residual=abs(result.startGateLatencyS+gap-result.volumeToClockMedianS-advance*periodS);
    latencyValid=advance>=0 && advance<=3 && residual<100e-9 && ...
        all(gm.seconds>200e-9 & gm.seconds<periodS-200e-9);
    if latencyValid, break; end
    fprintf('START_LATENCY attempt=%d residual=%.0f ns; remeasuring electrical intervals\n',latencyAttempt,residual*1e9);
end
assert(latencyValid, ...
    'Cannot establish the start-gate whole-sample latency.');
result.startGateDelayS=gateDelay;
result.startMarginMedianS=gap;
result.startMarginMinS=min(gm.seconds);
result.startMarginMaxS=max(gm.seconds);
result.startLatencyMeasurementAttempts=latencyAttempt;
result.startClockAdvanceTicks=advance;
clear gateCleanup;
assert(strcmpi(hSI.acqState,'grab'),'Grab ended during phase calibration; retry in the next Grab.');
rasterPhaseCorrectedClock('verified',result);
    function values=measure(source)
        rasterClockPhaseProbe('prepare','/PXI1Slot4/PXI_Trig0',source);
        rasterClockPhaseProbe('start');
        sample=rasterClockPhaseProbe('read');
        assert(sample.count==2500,'Incomplete phase measurement.');
        values=sample.seconds;
    end
    function sample=measureInterval(first,second)
        rasterClockPhaseProbe('prepare',first,second,8);
        rasterClockPhaseProbe('start'); sample=rasterClockPhaseProbe('read');
        assert(sample.count==8,'Incomplete start-gate interval measurement.');
    end
end
