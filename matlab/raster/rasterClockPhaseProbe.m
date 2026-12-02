function result=rasterClockPhaseProbe(action,firstTerminal,secondTerminal,nSamples)
%RASTERCLOCKPHASEPROBE Diagnostic ctr3 input; never drives a digital output.
% Finite samples start on a frame edge. Stop before changing acquisition.
persistent task readCount
global hSI
if nargin<2, firstTerminal='/PXI1Slot4/PXI_Trig0'; end
if nargin<3, secondTerminal='/PXI1Slot4/PXI_Trig6'; end
if nargin<4, nSamples=2500; end
switch action
    case {'prepare','prepare_counts'}
        release();
        readCount=nSamples;
        task=dabs.ni.daqmx.Task('Opto_ResonantClockPhaseProbe');
        try
            if strcmp(action,'prepare_counts')
                ch=task.createCICountEdgesChan('PXI1Slot4',3,'ClockTicks', ...
                    'DAQmx_Val_CountUp','DAQmx_Val_Rising',0);
                ch.set('countEdgesTerm',secondTerminal);
                task.cfgSampClkTiming(8000,'DAQmx_Val_FiniteSamps',nSamples, ...
                    firstTerminal,'DAQmx_Val_Rising');
            else
            ch=task.createCITwoEdgeSepChan('PXI1Slot4',3,'ClockPhase', ...
                'DAQmx_Val_Rising','DAQmx_Val_Rising',2e-8,1e-4,'DAQmx_Val_Seconds');
            ch.set('twoEdgeSepFirstTerm',firstTerminal);
            ch.set('twoEdgeSepSecondTerm',secondTerminal);
            ch.set('ctrTimebaseSrc','/PXI1Slot4/100MHzTimebase');
            task.cfgImplicitTiming('DAQmx_Val_FiniteSamps',nSamples);
            end
            task.cfgInputBuffer(max(2,nSamples));
            task.set('armStartTrigType','DAQmx_Val_DigEdge');
            task.set('digEdgeArmStartTrigSrc','/PXI1Slot4/PXI_Trig1');
            task.set('digEdgeArmStartTrigEdge','DAQmx_Val_Rising');
            task.control('DAQmx_Val_Task_Verify');
            result=struct('first',firstTerminal,'second',secondTerminal);
        catch ME
            release(); rethrow(ME);
        end
    case 'start'
        task.start(); result=struct('started',true);
    case 'read'
        [data,n]=task.readCounterData(readCount,3);
        result=struct('seconds',data,'count',n,'done',task.isTaskDone());
    case 'stop'
        release(); result=struct('stopped',true);
    otherwise
        error('Unknown phase probe action.');
end
    function release()
        if ~isempty(task)
            try task.abort(); catch, end
            try task.control('DAQmx_Val_Task_Unreserve'); catch, end
            try delete(task); catch, end
        end
        task=[];
    end
end
