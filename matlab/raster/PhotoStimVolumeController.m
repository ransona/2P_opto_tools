classdef PhotoStimVolumeController < handle
    %PHOTOSTIMVOLUMECONTROLLER Finite PXI4 stimulation on hardware volume edges.
    % PREP/ARM may run during Grab with an already aligned volume counter.
    properties (SetAccess=private)
        hSI
        hDividerTask = []
        hOutputTask = []
        hMonitorTask = []
        hStaticTask = []
        hArmGateTask = []
        simulateExternalTTL = false
        simulatedTTLSent = false
        externalArmSource = ''
        armGateCounterID = 2
        armGateDelayS = 1e-7
        outputTaskConfigured = false
        staticHigh = false
        completionTimer = []
        validationFrames = struct('zIndex',{},'zValue',{},'frameNumber',{},'imageData',{})
        validationReady = false
        validationVersion = 0
        validationError = ''
        waveform = logical.empty(0,1)
        timing = struct()
        prepared = false
        armed = false
        sampleRateHz = 1e6
        sampleClockMode = 'resonanttimebase'
        sampleClockSource = '/PXI1Slot4/PXI_Trig6'
        offGuardS = 0.010
        frameStartOffsetS = 0
        linePeriodCorrectionS = 0
        framePeriodCorrectionS = 0
        triggerSlot = 1
        aomOpticalDelayS = 1e-6
        lineBlockSize = 10
        pattern = 'stripes'
        outputMode = 'stimulation'
        checkerSizePixels = 100
        customMask = []
        everyNthVolume = 1
        stimDurationS = NaN
        requestedVolumes = NaN
        completionTriggerTarget = NaN
        completed = false
        lastVolumeTriggerCount = NaN
        armCountBaseline = 0
        lastGeneratedSamples = NaN
        lastDividerSyncTime = 0
        dividerPlanes = NaN
        counterResetDuringGrab = false
        forcedCounterResetCount = 0
        dividerRunning = false
        volumeCountRunning = false
        counterStartLeadS = 0.005
        outputDevice = 'PXI1Slot4'
        outputChannel = 'port0/line7'
        counterDevice = 'PXI1Slot4'
        counterID = 0
        monitorCounterID = 1
        frameClockTerminal = '/PXI1Slot3/PXI_Trig1'
        counterOutput = '/PXI1Slot4/Ctr0InternalOutput'
        volumePulseTerminal = '/PXI1Slot4/PFI11'
        volumePulseRouteConnected = false
        lastError = ''
        patternPowerIndices = []
        patternPowerOriginal = []
        acquisitionEndListeners = {}
    end
    methods
        function obj = PhotoStimVolumeController(hSI)
            obj.hSI = hSI;
            obj.acquisitionEndListeners = { ...
                addlistener(hSI.hUserFunctions,'acqAbort',@(~,~)obj.stop()), ...
                addlistener(hSI.hUserFunctions,'acqDone',@(~,~)obj.stop())};
        end
        function s = setOutputMode(obj, mode)
            mode = lower(char(mode));
            assert(ismember(mode,{'imaging','stimulation'}), ...
                'Output mode must be imaging or stimulation.');
            assert(~obj.armed && ~obj.prepared, ...
                'Stop and release the current stimulation task before changing output mode.');
            obj.deleteStaticTask();
            obj.outputMode = mode;
            if strcmp(mode,'imaging')
                obj.createStaticHighTask();
            else
                obj.forceOutputLow();
            end
            s=obj.status();
        end
        function s = prep(obj, options)
            if nargin < 2 || isempty(options), options = struct(); end
            assert(strcmp(obj.outputMode,'stimulation'), ...
                'PREP is unavailable in imaging mode; switch to stimulation mode first.');
            assert(isfield(options,'stimDurationS') && isfinite(options.stimDurationS) && ...
                options.stimDurationS > 0, ...
                'prep requires a positive stimDurationS in seconds.');
            obj.validateRunningCounter();
            obj.stopStimTasks();
            obj.stimDurationS = options.stimDurationS;
            obj.completed = false;
            obj.validationReady = false;
            obj.validationError = '';
            obj.validationFrames = struct('zIndex',{},'zValue',{},'frameNumber',{},'imageData',{});
            obj.lastVolumeTriggerCount = 0;
            obj.lastGeneratedSamples = 0;
            if isfield(options,'sampleRateHz'), obj.sampleRateHz = options.sampleRateHz; end
            if isfield(options,'sampleClockMode'), obj.sampleClockMode = lower(char(options.sampleClockMode)); end
            if isfield(options,'sampleClockSource'), obj.sampleClockSource = char(options.sampleClockSource); end
            if isfield(options,'offGuardS'), obj.offGuardS = options.offGuardS; end
            if isfield(options,'frameStartOffsetS'), obj.frameStartOffsetS = options.frameStartOffsetS; end
            if isfield(options,'linePeriodCorrectionS'), obj.linePeriodCorrectionS = options.linePeriodCorrectionS; end
            if isfield(options,'framePeriodCorrectionS'), obj.framePeriodCorrectionS = options.framePeriodCorrectionS; end
            if isfield(options,'triggerSlot'), obj.triggerSlot = options.triggerSlot; end
            if isfield(options,'aomOpticalDelayS'), obj.aomOpticalDelayS = options.aomOpticalDelayS; end
            if isfield(options,'lineBlockSize'), obj.lineBlockSize = options.lineBlockSize; end
            if isfield(options,'everyNthVolume'), obj.everyNthVolume = options.everyNthVolume; end
            if isfield(options,'pattern'), obj.pattern = lower(char(options.pattern)); end
            if isfield(options,'checkerSizePixels'), obj.checkerSizePixels = options.checkerSizePixels; end
            if isfield(options,'customMask'), obj.customMask = logical(options.customMask); end
            if isfield(options,'externalArmSource'), obj.externalArmSource = char(options.externalArmSource); end
            assert(~isfield(options,'simulateExternalTTL') || ~options.simulateExternalTTL, ...
                'TTL simulation was removed; choose a physical TTL input or direct volume triggering.');
            obj.simulateExternalTTL=false;
            assert(isempty(obj.externalArmSource) || ...
                ~isempty(regexpi(obj.externalArmSource,'^(/[^/]+/)?PFI([0-9]|1[0-5])$','once')), ...
                'External arm source must be a physical PFI input terminal.');
            obj.simulatedTTLSent=false;
            previewTiming = capturePhotoStimVolumeTiming(obj.hSI,obj.sampleRateHz);
            phaseClock=rasterPhaseCorrectedClock('status');
            if strcmp(obj.sampleClockMode,'resonanttimebase') && strcmpi(obj.hSI.acqState,'grab')
                % A Grab started with ScanImage's own button bypasses the
                % Python queue_grab handshake. Its first sample edge is just
                % as acquisition-dependent as a remotely started Grab.
                % Verify the clock/start gate before any pattern power is
                % applied, rather than silently using the raw sample clock.
                if ~phaseClock.enabled
                    rasterPhaseCorrectedClock('enable');
                    phaseClock=rasterPhaseCorrectedClock('status');
                end
            end
            if phaseClock.enabled
                assert(strcmpi(obj.hSI.acqState,'grab'), ...
                    'Clock phase correction requires PREP during Grab, after scanner startup.');
                if ~phaseClock.ready || ~isfield(phaseClock.verification,'startClockAdvanceTicks')
                    fprintf('Raster playback: synchronizing clock and start gate for this Grab...\n');
                    calibrateRasterClockPhase();
                    phaseClock=rasterPhaseCorrectedClock('status');
                    fprintf('Raster playback: synchronized; start margin %.0f ns, advance %d sample(s).\n', ...
                        phaseClock.verification.startMarginMinS*1e9, ...
                        phaseClock.verification.startClockAdvanceTicks);
                end
                assert(phaseClock.ready,'Corrected sample clock has not been verified.');
                assert(strcmp(obj.sampleClockMode,'resonanttimebase'), ...
                    'Clock phase correction requires resonant timing.');
            end
            obj.requestedVolumes = max(1,ceil(obj.stimDurationS / previewTiming.volumeDurationS));
            buildOptions = struct('sampleRateHz',obj.sampleRateHz, ...
                'offGuardS',obj.offGuardS,'lineBlockSize',obj.lineBlockSize, ...
                'frameStartOffsetS',obj.frameStartOffsetS, ...
                'linePeriodCorrectionS',fieldOr(options,'linePeriodCorrectionS',0), ...
                'framePeriodCorrectionS',obj.framePeriodCorrectionS, ...
                'triggerSlot',obj.triggerSlot, ...
                'aomOpticalDelayS',obj.aomOpticalDelayS, ...
                'everyNthVolume',obj.everyNthVolume,'pattern',obj.pattern, ...
                'checkerSizePixels',obj.checkerSizePixels,'customMask',obj.customMask, ...
                'recordVolumes',obj.requestedVolumes,'stimDurationS',obj.stimDurationS);
            if strcmp(obj.sampleClockMode,'resonanttimebase')
                [newWaveform,newTiming] = buildPhotoStimResonantTTL(previewTiming,buildOptions);
            elseif strcmp(obj.sampleClockMode,'onboard')
                [newWaveform,newTiming] = buildPhotoStimPlaceholderVolumeTTL(previewTiming,buildOptions);
            else
                error('Unsupported sampleClockMode: %s',obj.sampleClockMode);
            end
            % Use one timing snapshot for duration and raster generation.
            % The independent volume divider/monitor survive replacement.
            obj.waveform = newWaveform;
            obj.timing = newTiming;
            if strcmp(obj.sampleClockMode,'resonanttimebase')
                obj.sampleClockSource = obj.timing.sampleClockSource;
                obj.sampleRateHz = obj.timing.sampleRateHz;
            end
            if phaseClock.enabled
                obj.sampleClockSource=phaseClock.source;
                obj.timing.clockPhaseCorrection=phaseClock.verification;
                obj.armGateDelayS=phaseClock.verification.startGateDelayS;
                % Account for clock edges deliberately passed by the start
                % gate. Keep pattern timing referenced to the volume edge.
                advance=phaseClock.verification.startClockAdvanceTicks;
                assert(advance<numel(obj.waveform),'Record is shorter than start compensation.');
                obj.waveform=[obj.waveform(advance+1:end); false(advance,1)];
                obj.timing.startClockAdvanceTicks=advance;
                obj.timing.waveformHighSamples=nnz(obj.waveform);
                obj.timing.waveformLowSamples=numel(obj.waveform)-nnz(obj.waveform);
            end
            obj.completionTriggerTarget = 1;
            obj.lastDividerSyncTime = now;
            obj.timing.stimDurationS = obj.stimDurationS;
            obj.timing.requestedVolumes = obj.requestedVolumes;
            obj.timing.counterDevice = obj.counterDevice;
            obj.timing.counterID = obj.counterID;
            obj.timing.volumePulseTerminal = obj.volumePulseTerminal;
            obj.timing.volumePulseRouteConnected = obj.volumePulseRouteConnected;
            obj.timing.outputChannel = [obj.outputDevice '/' obj.outputChannel];
            obj.timing.sampleClockMode = obj.sampleClockMode;
            obj.timing.sampleClockSource = obj.sampleClockSource;
            if isfield(options,'scanPhaseCorrectionS')
                obj.timing.scanPhaseCorrectionS = options.scanPhaseCorrectionS;
            else
                obj.timing.scanPhaseCorrectionS = 0;
            end
            obj.timing.externalArmSource = obj.externalArmSource;
            obj.timing.armGateDelayS = obj.armGateDelayS;
            obj.timing.retriggerable = false;
            obj.createTasks();
            obj.timing.counterOutput = obj.counterOutput;
            obj.timing.volumePulseRouteConnected = obj.volumePulseRouteConnected;
            obj.prepared = true;
            try
                obj.applyPatternPowers(options);
            catch ME
                obj.stopStimTasks();
                rethrow(ME);
            end
            obj.lastError = '';
            s = obj.status();
        end
        function arm(obj)
            assert(obj.prepared, 'Photostimulation must be prepared before ARM.');
            assert(~obj.armed, 'Photostimulation is already armed.');
            if isfield(obj.timing,'clockPhaseCorrection')
                phaseClock=rasterPhaseCorrectedClock('status');
                assert(phaseClock.enabled && phaseClock.ready, ...
                    'Grab changed since PREP; prepare again to recalibrate clock phase.');
            end
            obj.validateRunningCounter();
            assert(obj.timing.framesPerVolume == obj.hSI.hStackManager.numFramesPerVolumeWithFlyback, ...
                'Plane count changed after PREP; prepare the waveform again.');
            try
                if ~obj.dividerRunning
                    assert(strcmpi(obj.hSI.acqState,'idle'), ...
                        'The volume counter must be reset/started before acquisition.');
                    obj.startVolumeCounter();
                elseif ~obj.volumeCountRunning
                    assert(strcmpi(obj.hSI.acqState,'idle'), ...
                        'The volume counter monitor must be started before acquisition.');
                    obj.hMonitorTask.start();
                    obj.volumeCountRunning=true;
                end
                try
                    obj.armCountBaseline=obj.hMonitorTask.readCounterDataScalar();
                catch
                    obj.armCountBaseline=0;
                end
                % The counter is intentionally independent of stimulation.
                % It must already be running before the first frame trigger.
                % The persistent monitor was started by RESET COUNTER. Do
                % not start an already-running counter task a second time.
                obj.hOutputTask.start();
                % DO listens before the counter can emit its one-shot edge.
                if ~isempty(obj.hArmGateTask), obj.hArmGateTask.start(); end
                obj.completionTimer = timer('ExecutionMode','fixedSpacing', ...
                    'Period',0.01,'BusyMode','drop', ...
                    'TimerFcn',@(~,~)obj.checkCompletion());
                start(obj.completionTimer);
                obj.armed = true;
                obj.lastError = '';
            catch ME
                obj.lastError = ME.message;
                obj.stop();
                rethrow(ME);
            end
        end
        function simulateTrigger(obj)
            error('TTL simulation was removed; use a physical TTL input or direct volume triggering.');
        end
        function frames = getValidationFrames(obj)
            frames=obj.validationFrames;
        end
        function frames = getLiveDisplayFrames(obj)
            % Live display only; final validation remains completed-buffer
            % only so it cannot expose a partially updated frame as final.
            frames=capturePhotoStimDisplayFrames(obj.hSI,true);
        end
        function ready = updateValidationFrames(obj)
            % Capture only after ScanImage has published its completed
            % per-plane buffer. This avoids reading the live stripe buffer.
            if obj.validationReady
                ready=true;
                return
            end
            if ~strcmpi(obj.hSI.acqState,'idle') || ...
                    isempty(obj.hSI.hDisplay.lastAcqStripeDataBuffer)
                ready=false;
                return
            end
            obj.captureValidationFrames();
            ready=obj.validationReady;
        end
        function s = status(obj)
            s = struct('prepared',obj.prepared,'armed',obj.armed, ...
                'outputMode',obj.outputMode,'staticHigh',obj.staticHigh, ...
                'sampleRateHz',obj.sampleRateHz,'sampleCount',numel(obj.waveform), ...
                'sampleClockMode',obj.sampleClockMode,'sampleClockSource',obj.sampleClockSource, ...
                'outputDevice',obj.outputDevice,'outputChannel',obj.outputChannel, ...
                'counterDevice',obj.counterDevice,'counterID',obj.counterID, ...
                'monitorCounterID',obj.monitorCounterID,'armGateCounterID',obj.armGateCounterID, ...
                'armGateDelayS',obj.armGateDelayS, ...
                'outputTerminal',[obj.outputDevice '/' obj.outputChannel], ...
                'counterOutput',obj.counterOutput,'volumePulseTerminal',obj.volumePulseTerminal, ...
                'volumePulseRouteConnected',obj.volumePulseRouteConnected, ...
                'frameClockTerminal',obj.frameClockTerminal, ...
                'framesPerVolume',fieldOr(obj.timing,'framesPerVolume',NaN), ...
                'volumeDurationS',fieldOr(obj.timing,'volumeDurationS',NaN), ...
                'windowDurationS',fieldOr(obj.timing,'windowDurationS',NaN), ...
                'offGuardS',obj.offGuardS,'everyNthVolume',obj.everyNthVolume, ...
                'frameStartOffsetS',obj.frameStartOffsetS, ...
                'scanPhaseCorrectionS',fieldOr(obj.timing,'scanPhaseCorrectionS',0), ...
                'aomOpticalDelayS',obj.aomOpticalDelayS, ...
                'stimDurationS',obj.stimDurationS,'requestedVolumes',obj.requestedVolumes, ...
                'expectedWaveformPlays',obj.expectedWaveformPlays(), ...
                'expectedSamples',obj.expectedWaveformPlays()*numel(obj.waveform), ...
                'completionTriggerTarget',obj.completionTriggerTarget, ...
                'completed',obj.completed, ...
                'divideBy',fieldOr(obj.timing,'divideBy',NaN), ...
                'detectedPlanes',fieldOr(obj.timing,'framesPerVolume',NaN), ...
                'dividerPlanes',obj.dividerPlanes,'counterRunning',obj.dividerRunning, ...
                'counterResetDuringGrab',obj.counterResetDuringGrab, ...
                'forcedCounterResetCount',obj.forcedCounterResetCount, ...
                'volumeCountRunning',obj.volumeCountRunning, ...
                'counterStartLeadMs',1000*obj.counterStartLeadS, ...
                'lineBlockSize',obj.lineBlockSize,'lastError',obj.lastError);
            s.pattern=obj.pattern;
            s.externalArmSource=obj.externalArmSource;
            s.simulateExternalTTL=obj.simulateExternalTTL;
            s.simulatedTTLSent=obj.simulatedTTLSent;
            s.checkerSizePixels=obj.checkerSizePixels;
            s.validationReady=obj.validationReady;
            s.validationVersion=obj.validationVersion;
            s.validationFrameCount=numel(obj.validationFrames);
            s.validationError=obj.validationError;
            if obj.outputTaskConfigured && obj.armed && ~isempty(obj.hOutputTask)
                try
                    s.generatedSamples=obj.hOutputTask.get('writeTotalSampPerChanGenerated');
                    obj.lastGeneratedSamples=s.generatedSamples;
                catch
                    s.generatedSamples=obj.lastGeneratedSamples;
                end
            else
                s.generatedSamples=obj.lastGeneratedSamples;
            end
            % Hardware exposes completion of the arm+volume sequence, not
            % a separate software-readable latch for the external arm edge.
            s.waitingForExternalSequence=obj.armed && ~isempty(obj.externalArmSource) && ...
                isequal(s.generatedSamples,0);
            if isnumeric(s.generatedSamples) && isscalar(s.generatedSamples) && ...
                    isfinite(s.generatedSamples) && numel(obj.waveform)>0
                s.generatedWaveformPlays=s.generatedSamples/numel(obj.waveform);
            else
                s.generatedWaveformPlays=NaN;
            end
            s.outputTaskDone=false;
            if obj.outputTaskConfigured && obj.armed && ~isempty(obj.hOutputTask)
                try s.outputTaskDone=obj.hOutputTask.isTaskDone(); catch, end
            end
            try
                s.volumeCount=obj.hMonitorTask.readCounterDataScalar();
                s.volumeTriggerCount=max(0,s.volumeCount-obj.armCountBaseline);
            catch
                s.volumeCount=NaN;
                s.volumeTriggerCount=obj.lastVolumeTriggerCount;
            end
        end
        function stop(obj)
            obj.stopStimTasks();
        end
        function shutdown(obj)
            % Release every resource and leave the physical output low.
            % This is for GUI/ScanImage shutdown; STOP remains lightweight
            % and does not create a safe-low task unless output may be high.
            obj.stopStimTasks(false);
            obj.deleteStaticTask();
            obj.stopVolumeCounter();
            obj.forceOutputLow();
            rasterPhaseCorrectedClock('disable');
        end
        function n = expectedWaveformPlays(obj)
            if ~isfinite(obj.requestedVolumes) || obj.requestedVolumes <= 0, n=NaN; else, n=1; end
        end
        function resetVolumeCounter(obj,force)
            if nargin < 2, force=false; end
            validateattributes(force,{'logical','numeric'},{'scalar','binary'});
            duringGrab=strcmpi(obj.hSI.acqState,'grab');
            assert(strcmpi(obj.hSI.acqState,'idle') || (force && duringGrab), ...
                'Reset while idle, or explicitly force a diagnostic reset during Grab.');
            if force
                obj.stopStimTasks();
            else
                assert(~obj.armed,'Stop stimulation before resetting the volume counter.');
            end
            currentPlanes=obj.hSI.hStackManager.numFramesPerVolumeWithFlyback;
            if isempty(obj.timing) || ~isstruct(obj.timing) || ...
                    ~isfield(obj.timing,'framesPerVolume')
                obj.timing=capturePhotoStimVolumeTiming(obj.hSI,obj.sampleRateHz);
            elseif obj.timing.framesPerVolume ~= currentPlanes
                obj.timing=capturePhotoStimVolumeTiming(obj.hSI,obj.sampleRateHz);
            end
            obj.timing.divideBy=currentPlanes;
            obj.stopVolumeCounter();
            obj.configureDividerTask();
            obj.configureVolumeCountTask();
            obj.startVolumeCounter();
            obj.armCountBaseline=0;
            obj.counterResetDuringGrab=duringGrab;
            if duringGrab, obj.forcedCounterResetCount=obj.forcedCounterResetCount+1; end
            obj.lastError='';
        end
        function startVolumeCounter(obj)
            if isnan(obj.dividerPlanes) || (obj.dividerPlanes>1 && isempty(obj.hDividerTask))
                obj.configureDividerTask();
            end
            if ~isempty(obj.hMonitorTask) && ~obj.volumeCountRunning
                obj.hMonitorTask.start();
                obj.volumeCountRunning=true;
            end
            % Give the monitor a deterministic lead before enabling the
            % divider source. This prevents the first divided pulse from
            % arriving before ctr1 is listening.
            if ~obj.dividerRunning
                if obj.counterStartLeadS > 0, pause(obj.counterStartLeadS); end
                if ~isempty(obj.hDividerTask), obj.hDividerTask.start(); end
                obj.dividerRunning=true;
            end
        end
        function stopVolumeCounter(obj)
            obj.disconnectVolumePulseRoute();
            if ~isempty(obj.hDividerTask)
                obj.releaseTask(obj.hDividerTask);
            end
            obj.hDividerTask=[];
            obj.dividerRunning=false;
            if ~isempty(obj.hMonitorTask)
                obj.releaseTask(obj.hMonitorTask);
            end
            obj.hMonitorTask=[];
            obj.volumeCountRunning=false;
            obj.dividerPlanes=NaN;
        end
        function stopStimTasks(obj,forceSafeLow)
            if nargin < 2, forceSafeLow = true; end
            if ~isempty(obj.completionTimer)
                try stop(obj.completionTimer); catch, end
                try delete(obj.completionTimer); catch, end
            end
            obj.completionTimer=[];
            outputCouldStillBeHigh = obj.armed;
            if obj.outputTaskConfigured && ~isempty(obj.hOutputTask)
                try
                    obj.lastGeneratedSamples=obj.hOutputTask.get('writeTotalSampPerChanGenerated');
                    outputCouldStillBeHigh = outputCouldStillBeHigh && ...
                        ~obj.hOutputTask.isTaskDone();
                catch
                end
            end
            % Invalidate published state before DAQmx yields to timer callbacks.
            taskToRelease=obj.hOutputTask;
            armGateToRelease=obj.hArmGateTask;
            obj.hArmGateTask=[];
            obj.hOutputTask=[];
            obj.outputTaskConfigured=false;
            obj.prepared=false; obj.armed=false;
            obj.releaseTask(armGateToRelease);
            obj.releaseTask(taskToRelease);
            % The volume monitor intentionally survives PREP/ARM/STOP.
            % It is owned by stopVolumeCounter/delete.
            obj.hOutputTask=[];
            obj.outputTaskConfigured=false;
            obj.prepared=false; obj.armed=false;
            obj.restorePatternPowers();
            if forceSafeLow && outputCouldStillBeHigh && ~obj.staticHigh
                obj.forceOutputLow();
            end
        end
        function delete(obj)
            for k=1:numel(obj.acquisitionEndListeners)
                delete(obj.acquisitionEndListeners{k});
            end
            obj.acquisitionEndListeners={};
            obj.shutdown();
        end
        function [changed,s] = syncDividerIfIdle(obj)
            changed=false;
            s=obj.status();
            if isempty(obj.hSI) || obj.armed || ~obj.dividerRunning, return, end
            if ~strcmpi(obj.hSI.acqState,'idle'), return, end
            currentPlanes=obj.hSI.hStackManager.numFramesPerVolumeWithFlyback;
            configuredPlanes=fieldOr(obj.timing,'framesPerVolume',NaN);
            if isequal(currentPlanes,configuredPlanes) && ...
                    (~obj.dividerRunning || obj.dividerPlanes==currentPlanes), return, end
            if ~obj.prepared
                obj.resetVolumeCounter();
                s=obj.status();
                changed=true;
                return
            end
            options=struct('stimDurationS',obj.stimDurationS, ...
                'sampleRateHz',obj.sampleRateHz,'offGuardS',obj.offGuardS, ...
                'frameStartOffsetS',obj.frameStartOffsetS, ...
                'linePeriodCorrectionS',obj.linePeriodCorrectionS, ...
                'framePeriodCorrectionS',obj.framePeriodCorrectionS, ...
                'triggerSlot',obj.triggerSlot, ...
                'aomOpticalDelayS',obj.aomOpticalDelayS, ...
                'lineBlockSize',obj.lineBlockSize,'everyNthVolume',obj.everyNthVolume, ...
                'pattern',obj.pattern,'checkerSizePixels',obj.checkerSizePixels);
            for k=obj.patternPowerIndices
                options.(sprintf('laser%dPowerPct',k))=obj.hSI.hBeams.powers(k);
            end
            % Release the persistent counter before PREP changes its divider.
            obj.stopVolumeCounter();
            s=obj.prep(options);
            changed=true;
        end
        function checkCompletion(obj)
            if ~obj.armed || isempty(obj.hMonitorTask), return; end
            try
                n = obj.hMonitorTask.readCounterDataScalar();
                relativeCount=max(0,n-obj.armCountBaseline);
                obj.lastVolumeTriggerCount = relativeCount;
                generated = NaN;
                if obj.outputTaskConfigured && ~isempty(obj.hOutputTask)
                    try generated=obj.hOutputTask.get('writeTotalSampPerChanGenerated'); catch, end
                end
                samplesComplete = isnumeric(generated) && isscalar(generated) && ...
                    isfinite(generated) && ...
                    generated >= obj.expectedWaveformPlays()*numel(obj.waveform);
                triggerComplete = isnumeric(relativeCount) && isscalar(relativeCount) && ...
                    isfinite(relativeCount) && relativeCount >= obj.completionTriggerTarget;
                if triggerComplete && samplesComplete
                    obj.completed = true;
                    obj.stop();
                end
            catch ME
                obj.lastError = ME.message;
                obj.stop();
            end
        end
    end
    methods (Access=private)
        function applyPatternPowers(obj,options)
            indices=[]; values=[];
            for k=1:2
                key=sprintf('laser%dPowerPct',k);
                if isfield(options,key) && ~isempty(options.(key))
                    value=options.(key);
                    validateattributes(value,{'numeric'},{'scalar','finite','>=',0,'<=',100});
                    indices(end+1)=k; %#ok<AGROW>
                    values(end+1)=value; %#ok<AGROW>
                end
            end
            % Do not even write the beam property when both fields are blank.
            if isempty(indices), return; end
            powers=obj.hSI.hBeams.powers;
            assert(numel(powers)>=max(indices), ...
                'Requested pattern laser is not configured in ScanImage hBeams.powers.');
            obj.patternPowerIndices=indices;
            obj.patternPowerOriginal=powers(indices);
            powers(indices)=values;
            obj.hSI.hBeams.powers=powers;
        end
        function restorePatternPowers(obj)
            if isempty(obj.patternPowerIndices), return; end
            powers=obj.hSI.hBeams.powers;
            powers(obj.patternPowerIndices)=obj.patternPowerOriginal;
            % Keep the snapshot if ScanImage rejects the write so a later
            % STOP can retry restoring it rather than silently losing it.
            obj.hSI.hBeams.powers=powers;
            obj.patternPowerIndices=[];
            obj.patternPowerOriginal=[];
        end
        function validateRunningCounter(obj)
            if strcmpi(obj.hSI.acqState,'idle'), return; end
            assert(strcmpi(obj.hSI.acqState,'grab'), ...
                'PREP/ARM during acquisition requires Grab mode.');
            assert(obj.dividerRunning && obj.volumeCountRunning && ~isempty(obj.hMonitorTask), ...
                'Reset/start the volume counter while idle before beginning Grab.');
            assert(obj.dividerPlanes == obj.hSI.hStackManager.numFramesPerVolumeWithFlyback, ...
                'Volume divider does not match the current plane count; reset it while idle.');
        end
        function releaseTask(~,task)
            % DAQmx tasks must be stopped and unreserved before deletion.
            if isempty(task), return; end
            try task.abort(); catch, end
            try task.control('DAQmx_Val_Task_Unreserve'); catch, end
            try delete(task); catch, end
        end
        function captureValidationFrames(obj)
            try
                frames=capturePhotoStimDisplayFrames(obj.hSI);
                if isempty(frames)
                    obj.validationReady=false;
                    return
                end
                obj.validationFrames=frames;
                obj.validationReady=true;
                obj.validationVersion=obj.validationVersion+1;
                obj.validationError='';
            catch ME
                obj.validationError=ME.message;
            end
        end
        function createTasks(obj)
            taskMap = dabs.ni.daqmx.Task.getTaskMap();
            names = {'PhotoStim_VolumeDivider','PhotoStim_VolumeDO','PhotoStim_VolumeMonitor'};
            if taskMap.isKey(names{2}), obj.releaseTask(taskMap(names{2})); end
            divideBy = obj.timing.divideBy;
            % Divide-by-one uses the frame clock directly and has no ctr0 task.
            if obj.dividerPlanes ~= divideBy || (divideBy>1 && isempty(obj.hDividerTask))
                assert(~obj.dividerRunning || strcmpi(obj.hSI.acqState,'idle'), ...
                    'Cannot change the volume divider while it is running.');
                obj.stopVolumeCounter();
                obj.configureDividerTask();
            end
            obj.hOutputTask = dabs.ni.daqmx.Task(names{2});
            obj.outputTaskConfigured=false;
            if isempty(obj.hMonitorTask)
                obj.configureVolumeCountTask();
            end
            try
                obj.hOutputTask.createDOChan(obj.outputDevice,obj.outputChannel);
                startSource=obj.counterOutput;
                if ~isempty(obj.externalArmSource) || isfield(obj.timing,'clockPhaseCorrection')
                    obj.hArmGateTask=dabs.ni.daqmx.Task('PhotoStim_ExternalArmGate');
                    obj.hArmGateTask.createCOPulseChanTime(obj.counterDevice, ...
                        obj.armGateCounterID,'PhotoStimArmGate',1e-6,1e-6,obj.armGateDelayS);
                    obj.hArmGateTask.channels(1).set('ctrTimebaseSrc', ...
                        ['/' obj.counterDevice '/100MHzTimebase']);
                    obj.hArmGateTask.cfgImplicitTiming('DAQmx_Val_FiniteSamps',1);
                    obj.hArmGateTask.cfgDigEdgeStartTrig(obj.counterOutput,'DAQmx_Val_Rising');
                    if ~isempty(obj.externalArmSource)
                        obj.hArmGateTask.set('armStartTrigType','DAQmx_Val_DigEdge');
                        obj.hArmGateTask.set('digEdgeArmStartTrigSrc',obj.externalArmSource);
                        obj.hArmGateTask.set('digEdgeArmStartTrigEdge','DAQmx_Val_Rising');
                    end
                    obj.hArmGateTask.control('DAQmx_Val_Task_Verify');
                    startSource=sprintf('/%s/Ctr%dInternalOutput',obj.counterDevice,obj.armGateCounterID);
                end
                obj.hOutputTask.cfgDigEdgeStartTrig(startSource,'DAQmx_Val_Rising');
                if strcmp(obj.sampleClockMode,'resonanttimebase')
                    obj.hOutputTask.cfgSampClkTiming(obj.sampleRateHz, ...
                        'DAQmx_Val_FiniteSamps',numel(obj.waveform), ...
                        obj.sampleClockSource,'DAQmx_Val_Rising');
                else
                    obj.hOutputTask.cfgSampClkTiming(obj.sampleRateHz, ...
                        'DAQmx_Val_FiniteSamps',numel(obj.waveform));
                end
                obj.hOutputTask.cfgOutputBuffer(numel(obj.waveform));
                % Play the complete requested schedule as one finite record.
                % Later volume edges cannot extend the record.
                obj.hOutputTask.set('startTrigRetriggerable',false);
                obj.hOutputTask.writeDigitalData(uint8(obj.waveform)*uint8(128),inf,false);
                obj.hOutputTask.control('DAQmx_Val_Task_Verify');
                obj.outputTaskConfigured=true;
            catch ME
                obj.stop();
                rethrow(ME);
            end
        end
        function configureVolumeCountTask(obj)
            taskMap=dabs.ni.daqmx.Task.getTaskMap();
            taskName='PhotoStim_VolumeMonitor';
            if taskMap.isKey(taskName), obj.releaseTask(taskMap(taskName)); end
            obj.hMonitorTask=dabs.ni.daqmx.Task(taskName);
            obj.hMonitorTask.createCICountEdgesChan(obj.counterDevice,obj.monitorCounterID,...
                'PhotoStimVolumeTriggerCount','DAQmx_Val_CountUp','DAQmx_Val_Rising',0);
            obj.hMonitorTask.channels(1).set('countEdgesTerm',obj.counterOutput);
            obj.hMonitorTask.control('DAQmx_Val_Task_Verify');
            obj.volumeCountRunning=false;
            obj.lastVolumeTriggerCount=0;
        end
        function configureDividerTask(obj)
            taskMap=dabs.ni.daqmx.Task.getTaskMap();
            taskName='PhotoStim_VolumeDivider';
            if taskMap.isKey(taskName), obj.releaseTask(taskMap(taskName)); end
            divideBy=fieldOr(obj.timing,'divideBy',1);
            assert(isscalar(divideBy) && isfinite(divideBy) && ...
                divideBy >= 1 && divideBy == round(divideBy), ...
                'Frames per volume must be a positive integer.');
            if divideBy > 1
                assert(divideBy >= 4, ...
                    ['This counter requires at least two low and two high ticks. ' ...
                    'Two- and three-frame volumes need a different divider implementation.']);
                obj.hDividerTask=dabs.ni.daqmx.Task(taskName);
                lowTicks=divideBy-2;
                highTicks=2;
                % Skip the first complete volume. With no frame edges before
                % Grab, the first rising edge is on frame N+1, then every N
                % frames (five planes: 6, 11, 16, ...).
                initialDelayTicks=divideBy+1;
                obj.hDividerTask.createCOPulseChanTicks(obj.counterDevice,obj.counterID,...
                    taskName,obj.frameClockTerminal,lowTicks,highTicks,initialDelayTicks);
                obj.hDividerTask.cfgImplicitTiming('DAQmx_Val_ContSamps');
                obj.counterOutput=['/' obj.counterDevice '/Ctr' num2str(obj.counterID) 'InternalOutput'];
            else
                obj.hDividerTask=[];
                obj.counterOutput=obj.frameClockTerminal;
            end
            obj.dividerPlanes=divideBy;
            obj.connectVolumePulseRoute();
        end
        function connectVolumePulseRoute(obj)
            if obj.volumePulseRouteConnected, return; end
            daq = dabs.ni.daqmx.System();
            daq.connectTerms(obj.counterOutput,obj.volumePulseTerminal, ...
                'DAQmx_Val_DoNotInvertPolarity');
            obj.volumePulseRouteConnected=true;
        end
        function disconnectVolumePulseRoute(obj)
            if ~obj.volumePulseRouteConnected, return; end
            try
                daq = dabs.ni.daqmx.System();
                daq.disconnectTerms(obj.counterOutput,obj.volumePulseTerminal);
            catch ME
                obj.lastError=ME.message;
            end
            obj.volumePulseRouteConnected=false;
        end
        function forceOutputLow(obj)
            % Explicitly drive the stimulation line low before releasing it.
            % The finite waveform already contains a low guard, but task abort
            % or deletion alone is not a sufficient safe-state guarantee.
            taskName='PhotoStim_VolumeDO_SafeLow';
            hLow=[];
            try
                taskMap=dabs.ni.daqmx.Task.getTaskMap();
                if taskMap.isKey(taskName), obj.releaseTask(taskMap(taskName)); end
                hLow=dabs.ni.daqmx.Task(taskName);
                hLow.createDOChan(obj.outputDevice,obj.outputChannel);
                hLow.writeDigitalData(uint8(0),inf,true);
                obj.releaseTask(hLow);
            catch ME
                obj.lastError=ME.message;
                obj.releaseTask(hLow);
            end
        end
        function createStaticHighTask(obj)
            taskName='PhotoStim_ImagingHigh';
            taskMap=dabs.ni.daqmx.Task.getTaskMap();
            if taskMap.isKey(taskName), obj.releaseTask(taskMap(taskName)); end
            h=dabs.ni.daqmx.Task(taskName);
            h.createDOChan(obj.outputDevice,obj.outputChannel);
            h.writeDigitalData(uint8(128),inf,true);
            obj.hStaticTask=h;
            obj.staticHigh=true;
        end
        function deleteStaticTask(obj)
            if ~isempty(obj.hStaticTask)
                obj.releaseTask(obj.hStaticTask);
            end
            obj.hStaticTask=[];
            obj.staticHigh=false;
        end
    end
end

function value = fieldOr(s,name,defaultValue)
if isstruct(s) && isfield(s,name), value=s.(name); else, value=defaultValue; end
end
