function result=rasterPhaseCorrectedClock(action,delayS,edge)
%RASTERPHASECORRECTEDCLOCK Optional delayed copy of each resonant tick.
% Owns only Slot3 ctr2 and PXI_Trig7; Slot4 ctr3 remains a measurement input.
persistent task programmedDelay ready enabled verification stateListener
global hSI photoStimVolumeController
if isempty(ready), ready=false; end
if isempty(enabled), enabled=false; end
if nargin<2, delayS=200e-9; end
if nargin<3, edge='DAQmx_Val_Rising'; end
switch action
    case 'status'
        result=struct('enabled',enabled,'ready',ready, ...
            'source','/PXI1Slot4/PXI_Trig7','verification',verification);
    case 'enable'
        enabled=true; ready=false;
        if isempty(stateListener) || ~isvalid(stateListener)
            stateListener=addlistener(hSI,'acqState','PostSet', ...
                @(~,~)rasterPhaseCorrectedClock('invalidate'));
        end
        result=struct('enabled',true);
    case 'invalidate'
        ready=false; result=struct('ready',false);
    case 'verified'
        verification=delayS; ready=true;
        result=struct('ready',true);
    case 'disable'
        assert(isempty(photoStimVolumeController) || ~photoStimVolumeController.armed, ...
            'Stop stimulation before disabling its sample clock.');
        release(); enabled=false; ready=false; result=struct('enabled',false);
    case 'prepare'
        assert(isempty(photoStimVolumeController) || ~photoStimVolumeController.armed, ...
            'Stop stimulation before changing its sample clock.');
        validateattributes(delayS,{'numeric'},{'scalar','finite','>=',20e-9,'<=',900e-9});
        release();
        ready=false;
        task=dabs.ni.daqmx.Task('Opto_PhaseCorrectedSampleClock');
        try
            ch=task.createCOPulseChanTime('PXI1Slot3',2,'PhaseClock',40e-9,40e-9,delayS);
            ch.set('ctrTimebaseSrc','/PXI1Slot3/100MHzTimebase');
            ch.set('pulseTerm','/PXI1Slot3/PXI_Trig7');
            ch.set('enableInitialDelayOnRetrigger',true);
            task.cfgImplicitTiming('DAQmx_Val_FiniteSamps',1);
            task.cfgDigEdgeStartTrig('/PXI1Slot3/PXI_Trig6',edge);
            task.set('startTrigRetriggerable',true);
            task.control('DAQmx_Val_Task_Verify');
            programmedDelay=delayS;
        catch ME
            release(); rethrow(ME);
        end
        result=struct('source','/PXI1Slot4/PXI_Trig7','delayS',programmedDelay);
    case 'start'
        task.start(); result=struct('started',true,'delayS',programmedDelay);
    case 'stop'
        assert(isempty(photoStimVolumeController) || ~photoStimVolumeController.armed, ...
            'Stop stimulation before stopping its sample clock.');
        release(); ready=false; result=struct('stopped',true);
    otherwise
        error('Unknown phase clock action.');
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
