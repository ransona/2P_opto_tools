function hFig = openPhotoStimGui(hSI)
%OPENPHOTOSTIMGUI Control and inspect the software-first volume stimulator.
% The GUI uses the existing PhotoStimVolumeController and does not create a
% second DAQ task.  It is intended for laser/PMT-off commissioning.

if nargin < 1 || isempty(hSI)
    global hSI
end
assert(~isempty(hSI) && isa(hSI,'scanimage.SI'), ...
    'A live ScanImage hSI handle is required.');

old = findall(0,'Type','figure','Tag','PhotoStimVolumeGUI');
if ~isempty(old)
    figure(old(1));
    hFig = old(1);
    return
end

ui = struct();
global photoStimVolumeController
hFig = figure('Name','PhotoStimulation Volume Controller', ...
    'Tag','PhotoStimVolumeGUI','NumberTitle','off','MenuBar','none', ...
    'ToolBar','figure','HandleVisibility','callback', ...
    'Position',[80 80 1650 720], 'CloseRequestFcn',@closeGui);

% Controls and action history.
uicontrol(hFig,'Style','text','String','Stimulation duration (s)', ...
    'HorizontalAlignment','left','Position',[20 675 150 22]);
ui.duration = uicontrol(hFig,'Style','edit','String','0.500', ...
    'BackgroundColor','white','Position',[175 674 90 25]);
uicontrol(hFig,'Style','text','String','Stimulation schedule', ...
    'HorizontalAlignment','left','Position',[20 638 150 22]);
ui.schedule = uicontrol(hFig,'Style','popupmenu', ...
    'String',{'Every volume','Every other volume'},'Value',1, ...
    'Tag','PhotoStimGuiSchedule','BackgroundColor','white','Position',[175 637 125 25]);
uicontrol(hFig,'Style','text','String','Spatial pattern', ...
    'HorizontalAlignment','left','Position',[20 604 150 22]);
ui.pattern = uicontrol(hFig,'Style','popupmenu', ...
    'String',{'Stripes','Checkerboard (100 px)','Center strip 100 px (frames 1,3,5)', ...
    'All high','TEST: constant high'},'Value',1, ...
    'Tag','PhotoStimGuiPattern','BackgroundColor','white','Position',[175 603 170 25]);
uicontrol(hFig,'Style','text','String','Output mode', ...
    'HorizontalAlignment','left','Position',[20 570 150 22]);
ui.outputMode = uicontrol(hFig,'Style','popupmenu', ...
    'String',{'Imaging: constant high','Stimulation: waveform'},'Value',2, ...
    'Tag','PhotoStimGuiOutputMode','BackgroundColor','white','Position',[175 569 190 25], ...
    'Callback',@outputModeCallback);
ui.resetCounter = uicontrol(hFig,'Style','pushbutton','String','RESET COUNTER', ...
    'Tag','PhotoStimGuiResetCounter','Position',[320 634 130 30], ...
    'Callback',@resetCounterCallback);
ui.prep = uicontrol(hFig,'Style','pushbutton','String','PREP', ...
    'Tag','PhotoStimGuiPrep','Position',[320 672 90 30],'Callback',@prepCallback);
ui.arm = uicontrol(hFig,'Style','pushbutton','String','ARM', ...
    'Tag','PhotoStimGuiArm','Position',[420 672 90 30],'Callback',@armCallback);
ui.stop = uicontrol(hFig,'Style','pushbutton','String','STOP', ...
    'Tag','PhotoStimGuiStop','Position',[520 672 90 30],'Callback',@stopCallback);
ui.trigger = uicontrol(hFig,'Style','pushbutton','String','Trigger', ...
    'Tag','PhotoStimGuiTrigger','Position',[460 634 110 30], ...
    'Enable','off','Callback',@triggerCallback);
ui.triggerMode = uicontrol(hFig,'Style','popupmenu', ...
    'String',{'Next volume on ARM','Wait for Trigger button'},'Value',2, ...
    'Tag','PhotoStimGuiTriggerMode','Position',[380 569 190 25], ...
    'TooltipString','Select before PREP. Trigger sends a hardware TTL; playback starts on the next volume.');
uicontrol(hFig,'Style','pushbutton','String','CALIBRATE', ...
    'Position',[410 601 130 29],'Callback',@calibrateCallback);
ui.statusText = uicontrol(hFig,'Style','text','String','Not prepared', ...
    'HorizontalAlignment','left','Position',[620 672 470 28]);

ui.infoPanel = uipanel(hFig,'Title','Status','Units','pixels', ...
    'Position',[20 420 550 145], ...
    'BackgroundColor','white');
infoCount = 20;
ui.infoLabels = gobjects(infoCount,1);
for k=1:infoCount
    col = 1 + (k > 10);
    row = mod(k-1,10);
    x = 8 + (col-1)*270;
    y = 116 - row*13;
    ui.infoLabels(k) = uicontrol(ui.infoPanel,'Style','text','Units','pixels', ...
        'String','','HorizontalAlignment','left','FontName','Consolas', ...
        'FontSize',8,'BackgroundColor','white', ...
        'Position',[x y 265 14]);
end
ui.log = uicontrol(hFig,'Style','listbox','String',{'Action log'}, ...
    'Max',2,'Min',0,'Position',[20 365 550 45], ...
    'BackgroundColor','white','FontName','Consolas');

ui.frameAxes = axes('Parent',hFig,'Units','pixels','Position',[610 80 470 570]);
uicontrol(hFig,'Style','text','String','Frame preview', ...
    'HorizontalAlignment','left','Position',[610 625 135 22]);
ui.previewMode = uicontrol(hFig,'Style','popupmenu', ...
    'String',{'Ideal spatial mask','Effective 1 MHz sampled mask'},'Value',1, ...
    'Tag','PhotoStimGuiPreviewMode','BackgroundColor','white','Position',[745 623 235 25], ...
    'Callback',@previewModeCallback);
title(ui.frameAxes,'Requested frame content');
xlabel(ui.frameAxes,'pixel'); ylabel(ui.frameAxes,'line');
ui.frameImage = imagesc(ui.frameAxes,false(512,512));
colormap(ui.frameAxes,[0 0 0; 1 0.7 0]);
axis(ui.frameAxes,'image');

ui.observedAxes = axes('Parent',hFig,'Units','pixels','Position',[1100 80 500 570]);
title(ui.observedAxes,'Observed rolling average (after stimulation)');
axis(ui.observedAxes,'image');
ui.observedImage = imagesc(ui.observedAxes,zeros(512,512));
axis(ui.observedAxes,'image','off');
colormap(ui.observedAxes,gray(256));

ui.waveAxes = axes('Parent',hFig,'Units','pixels','Position',[20 80 550 330]);
title(ui.waveAxes,'Generated TTL preview');
xlabel(ui.waveAxes,'time (ms)'); ylabel(ui.waveAxes,'TTL');
ui.waveLine = plot(ui.waveAxes,NaN,NaN,'LineWidth',1);
% These axes are previews, not interactive image viewers. Avoid MATLAB's
% default hover/interaction callbacks surviving repeated preview updates.
disableDefaultInteractivity(ui.frameAxes);
disableDefaultInteractivity(ui.observedAxes);
disableDefaultInteractivity(ui.waveAxes);
ui.frameMarkers = [];
ui.guardMarker = [];
ui.volumeMarker = [];
ylim(ui.waveAxes,[-0.1 1.1]); grid(ui.waveAxes,'on');

ui.timer = timer('ExecutionMode','fixedSpacing','Period',0.1, ...
    'BusyMode','drop','TimerFcn',@refreshStatus);
lastPlaneCheck = -Inf;
lastLoggedCompletionCount = NaN;
lastValidationVersion = 0;
lastLivePreviewTime = -Inf;
calibration = struct('frameStartOffsetS',0,'framePeriodCorrectionS',0, ...
    'linePeriodCorrectionS',0,'triggerSlot',1);
% Retain the timing actually used by an automated calibration run when the
% GUI is reopened. Otherwise its next PREP would silently restore zeros.
if ~isempty(photoStimVolumeController) && isstruct(photoStimVolumeController.timing)
    currentTiming=photoStimVolumeController.timing;
    timingFields=fieldnames(calibration);
    for k=1:numel(timingFields)
        if isfield(currentTiming,timingFields{k})
            calibration.(timingFields{k})=currentTiming.(timingFields{k});
        end
    end
end
startingGrab = false;
guidata(hFig,ui);
start(ui.timer);
refreshStatus();
if ~isempty(photoStimVolumeController) && ...
        ~isempty(photoStimVolumeController.waveform) && ...
        isfield(photoStimVolumeController.timing,'framesPerVolume')
    updatePreview(photoStimVolumeController.status());
end

    function prepCallback(~,~)
        ui=guidata(hFig);
        durationS=str2double(get(ui.duration,'String'));
        if ~isfinite(durationS) || durationS <= 0
            set(ui.statusText,'String','Invalid duration');
            return
        end
        scheduleValue=get(ui.schedule,'Value');
        everyNthVolume=1;
        if scheduleValue == 2, everyNthVolume=2; end
        patternValue=get(ui.pattern,'Value');
        pattern='stripes';
        if patternValue == 2, pattern='checkerboard'; end
        if patternValue == 3, pattern='center_strip_frames_1_3_5'; end
        if patternValue == 4, pattern='allhigh'; end
        if patternValue == 5, pattern='constant_high_test'; end
        try
            set(ui.statusText,'String',sprintf('PREP requested for %.6g s, every %d volume(s)...', ...
                durationS,everyNthVolume));
            drawnow;
            addLog(sprintf('%s  PREP button pressed (%s, %s)', ...
                datestr(now,'HH:MM:SS.FFF'),getScheduleLabel(everyNthVolume), ...
                getPatternLabel(pattern)));
            options=calibration;
            options.everyNthVolume=everyNthVolume;
            options.pattern=pattern;
            options.checkerSizePixels=100;
            options.simulateExternalTTL=get(ui.triggerMode,'Value')==2;
            options.externalArmSource='';
            s=photoStimPrep(durationS,options);
            updatePreview(s);
            addLog(sprintf('%s  PREP requested: %.6g s -> %d volumes, every %d, %s', ...
                datestr(now,'HH:MM:SS.FFF'),durationS,s.requestedVolumes,everyNthVolume, ...
                getPatternLabel(pattern)));
        catch ME
            addLog(['PREP ERROR: ' ME.message]);
            set(ui.statusText,'String',['PREP error: ' ME.message]);
        end
    end

    function calibrateCallback(~,~)
        action=questdlg('Prepare and arm the center strip before a calibration Grab. Use a short, logged acquisition on a uniform fluorescent target.', ...
            'Center strip calibration','Start Grab','Analyze TIFF','Edit timing','Analyze TIFF');
        try
            switch action
                case 'Start Grab'
                    assert(strcmpi(hSI.acqState,'idle'),'ScanImage must be idle.');
                    s=photoStimStatus();
                    assert(s.armed && strcmp(s.pattern,'center_strip_frames_1_3_5'), ...
                        'Prepare and arm the center strip first.');
                    assert(isequal(double(hSI.hChannels.loggingEnable),1), ...
                        'Enable logging for this calibration Grab.');
                    t=photoStimVolumeController.timing;
                    volumesNeeded=t.recordVolumes+(t.leadingFrames>0);
                    assert(hSI.hStackManager.actualNumVolumes >= volumesNeeded, ...
                        'Set ScanImage to at least %d volumes for the prepared record.',volumesNeeded);
                    global hSICtl
                    assert(isa(hSICtl,'scanimage.SIController'),'ScanImage controls are unavailable.');
                    startingGrab=true;
                    resetGuard=onCleanup(@endGrabCallback); %#ok<NASGU>
                    hSICtl.grabButton();
                    addLog('Calibration Grab requested via ScanImage controls');
                case 'Analyze TIFF'
                    assert(strcmpi(hSI.acqState,'idle'),'Wait for Grab and TIFF logging to finish.');
                    assert(~isempty(photoStimVolumeController) && ...
                        strcmp(photoStimVolumeController.pattern,'center_strip_frames_1_3_5'), ...
                        'Prepare the calibration pattern to capture its ScanImage geometry.');
                    [file,folder]=uigetfile('*.tif','Select original single-channel ScanImage TIFF');
                    if isequal(file,0), return, end
                    fields=inputdlg({'First TIFF page','Last TIFF page','Acquired frame at the DO start edge'}, ...
                        'Calibration interval',1,{'1','',''});
                    if isempty(fields), return, end
                    values=str2double(fields);
                    t=photoStimVolumeController.timing;
                    fit=measurePhotoStimCenterStrip(fullfile(folder,file),values(1:2),values(3),t);
                    expected=intersect([1 3 5],1:t.framesPerVolume);
                    summary=sprintf(['Offset correction %+.3f us\nFrame period correction %+.3f us\n' ...
                        'Line period correction %+.3f ns\nFit residual %.3f us\n' ...
                        'Trigger slot %d (configured %d)\nDetected slots %s (expected %s)'], ...
                        1e6*fit.offsetDeltaS,1e6*fit.frameDeltaS,1e9*fit.lineDeltaS, ...
                        1e6*fit.fitResidualS,fit.triggerSlot,t.triggerSlot, ...
                        mat2str(fit.activeSlots),mat2str(expected));
                    if fit.triggerSlot~=t.triggerSlot || ~isequal(fit.activeSlots,expected) || fit.fitResidualS>1e-6
                        warndlg(summary,'Calibration requires trigger verification');
                        return
                    end
                    response=questdlg(summary,'Use timing for next PREP?', ...
                        'Use for next PREP','Cancel','Cancel');
                    if strcmp(response,'Use for next PREP')
                        calibration.frameStartOffsetS=t.frameStartOffsetS+fit.offsetDeltaS;
                        calibration.framePeriodCorrectionS=t.framePeriodCorrectionS+fit.frameDeltaS;
                        calibration.linePeriodCorrectionS=t.linePeriodCorrectionS+fit.lineDeltaS;
                        addLog('Calibration timing saved for next PREP');
                    end
                case 'Edit timing'
                    fields=inputdlg({'Trigger-to-first period edge (us)','Frame period correction (us)', ...
                        'Line period correction (ns)','Acquired slot at DO trigger'},'Timing for next PREP',1, ...
                        {num2str(1e6*calibration.frameStartOffsetS), ...
                        num2str(1e6*calibration.framePeriodCorrectionS), ...
                        num2str(1e9*calibration.linePeriodCorrectionS),num2str(calibration.triggerSlot)});
                    if isempty(fields), return, end
                    values=str2double(fields);
                    assert(all(isfinite(values)),'Enter finite timing values and a trigger slot.');
                    validateattributes(values(4),{'numeric'},{'integer','>=',1, ...
                        '<=',hSI.hStackManager.numFramesPerVolumeWithFlyback});
                    calibration.frameStartOffsetS=values(1)*1e-6;
                    calibration.framePeriodCorrectionS=values(2)*1e-6;
                    calibration.linePeriodCorrectionS=values(3)*1e-9;
                    calibration.triggerSlot=values(4);
                    addLog('Timing overrides saved for next PREP');
            end
        catch ME
            addLog(['CALIBRATION ERROR: ' ME.message]);
            errordlg(ME.message,'PhotoStim calibration');
        end
    end

    function endGrabCallback()
        startingGrab=false;
    end

    function resetCounterCallback(~,~)
        ui=guidata(hFig);
        try
            set(ui.statusText,'String','Resetting volume counter before acquisition...');
            drawnow;
            s=photoStimResetVolumeCounter(hSI);
            addLog(sprintf('%s  VOLUME COUNTER RESET (%d planes)', ...
                datestr(now,'HH:MM:SS.FFF'),s.detectedPlanes));
            updateStatusFields(s);
        catch ME
            addLog(['COUNTER RESET ERROR: ' ME.message]);
            set(ui.statusText,'String',['Counter reset error: ' ME.message]);
        end
    end

    function armCallback(~,~)
        ui=guidata(hFig);
        try
            s=photoStimArm();
            addLog(sprintf('%s  ARM requested',datestr(now,'HH:MM:SS.FFF')));
            updateStatusFields(s);
        catch ME
            addLog(['ARM ERROR: ' ME.message]);
            set(ui.statusText,'String',['ARM error: ' ME.message]);
        end
    end

    function triggerCallback(~,~)
        ui=guidata(hFig);
        try
            photoStimVolumeController.simulateTrigger();
            addLog(sprintf('%s  Trigger: hardware TTL sent; waiting for next volume', ...
                datestr(now,'HH:MM:SS.FFF')));
            updateStatusFields(photoStimVolumeController.status());
        catch ME
            addLog(['TRIGGER ERROR: ' ME.message]);
            set(ui.statusText,'String',['Trigger error: ' ME.message]);
        end
    end

    function stopCallback(~,~)
        ui=guidata(hFig);
        try
            s=photoStimStop();
            addLog(sprintf('%s  STOP requested',datestr(now,'HH:MM:SS.FFF')));
            updateStatusFields(s);
        catch ME
            addLog(['STOP ERROR: ' ME.message]);
            set(ui.statusText,'String',['STOP error: ' ME.message]);
        end
    end

    function outputModeCallback(~,~)
        ui=guidata(hFig);
        value=get(ui.outputMode,'Value');
        mode='stimulation';
        if value == 1, mode='imaging'; end
        try
            s=photoStimSetOutputMode(mode);
            addLog(sprintf('%s  OUTPUT MODE: %s',datestr(now,'HH:MM:SS.FFF'),mode));
            set(ui.prep,'Enable',onOff(strcmp(mode,'stimulation')));
            set(ui.arm,'Enable',onOff(strcmp(mode,'stimulation')));
            updateStatusFields(s);
        catch ME
            addLog(['OUTPUT MODE ERROR: ' ME.message]);
            set(ui.statusText,'String',['Output mode error: ' ME.message]);
            try
                s=photoStimStatus();
                set(ui.outputMode,'Value',1+strcmp(s.outputMode,'stimulation'));
            catch
                set(ui.outputMode,'Value',2);
            end
        end
    end

    function refreshStatus(varargin)
        if ~ishandle(hFig) || startingGrab, return, end
        ui=guidata(hFig);
        try
            if now*86400-lastPlaneCheck >= 1
                lastPlaneCheck=now*86400;
                if ~isempty(photoStimVolumeController)
                    [changed,syncStatus]=photoStimVolumeController.syncDividerIfIdle();
                    if changed
                        addLog(sprintf('%s  Divider updated to %d planes', ...
                            datestr(now,'HH:MM:SS.FFF'),syncStatus.detectedPlanes));
                        updatePreview(syncStatus);
                    end
                end
            end
            s=photoStimStatus();
            if isfield(s,'completed') && s.completed && ...
                    ~s.validationReady && ~isempty(photoStimVolumeController)
                photoStimVolumeController.updateValidationFrames();
                s=photoStimStatus();
            end
            updateStatusFields(s);
            if ~s.validationReady && ~isempty(photoStimVolumeController) && ...
                    strcmpi(hSI.acqState,'grab') && s.volumeTriggerCount > 0 && ...
                    now*86400-lastLivePreviewTime >= 0.5
                lastLivePreviewTime=now*86400;
                liveFrames=photoStimVolumeController.getLiveDisplayFrames();
                if ~isempty(liveFrames)
                    updateObservedPreview(liveFrames,s,false);
                end
            end
            if isfield(s,'validationReady') && s.validationReady && ...
                    s.validationVersion ~= lastValidationVersion
                updateObservedPreview(photoStimVolumeController.getValidationFrames(),s);
                lastValidationVersion=s.validationVersion;
            end
            if isfield(s,'completed') && s.completed && ...
                    (~isfinite(lastLoggedCompletionCount) || ...
                    s.volumeTriggerCount ~= lastLoggedCompletionCount)
                addLog(sprintf('%s  COMPLETE: %d volume triggers', ...
                    datestr(now,'HH:MM:SS.FFF'),s.volumeTriggerCount));
                lastLoggedCompletionCount=s.volumeTriggerCount;
            end
        catch ME
            set(ui.statusText,'String',['Status error: ' ME.message]);
        end
    end

    function updateStatusFields(s)
        set(ui.trigger,'Enable',onOff(isfield(s,'simulateExternalTTL') && ...
            s.simulateExternalTTL && s.armed && ~s.simulatedTTLSent));
        ui=guidata(hFig);
        if isfield(s,'outputMode')
            set(ui.outputMode,'Value',1+strcmp(s.outputMode,'stimulation'));
            set(ui.prep,'Enable',onOff(strcmp(s.outputMode,'stimulation')));
            set(ui.arm,'Enable',onOff(strcmp(s.outputMode,'stimulation')));
        end
        state=sprintf('mode=%s  prepared=%d  armed=%d  volumeCount=%s  target=%s', ...
            valueText(s,'outputMode'), ...
            logicalValue(s,'prepared'),logicalValue(s,'armed'), ...
            valueText(s,'volumeCount'),valueText(s,'requestedVolumes'));
        set(ui.statusText,'String',state);
        info={sprintf('outputMode: %s',valueText(s,'outputMode')), ...
            sprintf('staticHigh: %d',logicalValue(s,'staticHigh')), ...
            sprintf('prepared: %d',logicalValue(s,'prepared')), ...
            sprintf('armed: %d',logicalValue(s,'armed')), ...
            sprintf('detectedPlanes: %s',valueText(s,'detectedPlanes')), ...
            sprintf('divider: %s',valueText(s,'divideBy')), ...
            sprintf('counterRunning: %s',valueText(s,'counterRunning')), ...
            sprintf('counterStartLeadMs: %s',valueText(s,'counterStartLeadMs')), ...
            sprintf('stimDurationS: %s',valueText(s,'stimDurationS')), ...
            sprintf('requestedVolumes: %s',valueText(s,'requestedVolumes')), ...
            sprintf('completionTriggerTarget: %s',valueText(s,'completionTriggerTarget')), ...
            sprintf('volumeTriggerCount: %s',valueText(s,'volumeTriggerCount')), ...
            sprintf('volumeCount: %s',valueText(s,'volumeCount')), ...
            sprintf('expectedWaveformPlays: %s',valueText(s,'expectedWaveformPlays')), ...
            sprintf('expectedSamples: %s',valueText(s,'expectedSamples')), ...
            sprintf('waveformSamples: %s',valueText(s,'sampleCount')), ...
            sprintf('generatedSamples: %s',valueText(s,'generatedSamples')), ...
            sprintf('generatedWaveformPlays: %s',valueText(s,'generatedWaveformPlays')), ...
            sprintf('completed: %d',logicalValue(s,'completed')), ...
            sprintf('lastError: %s',valueText(s,'lastError'))};
        for k=1:numel(ui.infoLabels)
            if k <= numel(info)
                set(ui.infoLabels(k),'String',info{k});
            else
                set(ui.infoLabels(k),'String','');
            end
        end
    end

    function updateObservedPreview(frames,s,isCompleted)
        if nargin < 3, isCompleted = logicalValue(s,'validationReady'); end
        ui=guidata(hFig);
        if isempty(frames)
            title(ui.observedAxes,'No ScanImage display frames captured');
            axis(ui.observedAxes,'off');
            return
        end
        selected={};
        for k=1:numel(frames)
            if numel(frames(k).imageData) >= 1 && ...
                    ~isempty(frames(k).imageData{1})
                selected{end+1}=frames(k).imageData{1}; %#ok<AGROW>
            end
        end
        if isempty(selected)
            title(ui.observedAxes,'No channel-1 display frames captured');
            axis(ui.observedAxes,'off');
            return
        end
        imageSize=size(selected{1});
        nCols=ceil(sqrt(numel(selected)));
        nRows=ceil(numel(selected)/nCols);
        gap=10;
        canvas=zeros(nRows*imageSize(1)+(nRows-1)*gap, ...
            nCols*imageSize(2)+(nCols-1)*gap,'single');
        for k=1:numel(selected)
            row=floor((k-1)/nCols);
            col=mod(k-1,nCols);
            y=(row*imageSize(1)+row*gap)+(1:imageSize(1));
            x=(col*imageSize(2)+col*gap)+(1:imageSize(2));
            image=selected{k};
            if ndims(image) > 2, image=image(:,:,1); end
            canvas(y,x)=single(image);
        end
        if isgraphics(ui.observedImage,'image')
            set(ui.observedImage,'CData',canvas, ...
                'XData',[1 size(canvas,2)],'YData',[1 size(canvas,1)]);
            set(ui.observedAxes,'CLimMode','auto');
        else
            ui.observedImage=imagesc(ui.observedAxes,canvas);
            disableDefaultInteractivity(ui.observedAxes);
            guidata(hFig,ui);
        end
        xlim(ui.observedAxes,[0.5 size(canvas,2)+0.5]);
        ylim(ui.observedAxes,[0.5 size(canvas,1)+0.5]);
        axis(ui.observedAxes,'image','off');
        colormap(ui.observedAxes,gray(256));
        if isCompleted
            titleText='Observed completed frames';
        else
            titleText='Live rolling preview';
        end
        title(ui.observedAxes,sprintf('%s: %d planes, version %d', ...
            titleText,numel(selected),s.validationVersion));
    end

    function previewModeCallback(~,~)
        s=photoStimStatus();
        updatePreview(s);
    end

    function updatePreview(s)
        ui=guidata(hFig);
        if isempty(photoStimVolumeController), return, end
        t=photoStimVolumeController.timing;
        p=t.pixelsPerLine; l=t.linesPerFrame;
        f=max(1,round(t.framesPerVolume));
        previewValue=get(ui.previewMode,'Value');
        if previewValue == 2
            oneFrameMask=[];
            previewLabel='effective 1 MHz sampled mask';
        elseif strcmpi(photoStimVolumeController.pattern,'allhigh') || ...
                strcmpi(photoStimVolumeController.pattern,'constant_high_test')
            oneFrameMask=true(l,p);
            if strcmpi(photoStimVolumeController.pattern,'constant_high_test')
                previewLabel='TEST: constant high';
            else
                previewLabel='all high';
            end
        elseif strcmpi(photoStimVolumeController.pattern,'checkerboard')
            [xx,yy]=meshgrid(0:(p-1),0:(l-1));
            oneFrameMask=mod(floor(xx/photoStimVolumeController.checkerSizePixels) + ...
                floor(yy/photoStimVolumeController.checkerSizePixels),2)==0;
            previewLabel='ideal checkerboard (100 px)';
        elseif strcmpi(photoStimVolumeController.pattern,'center_strip_frames_1_3_5')
            oneFrameMask=false(l,p);
            stripStart=floor((p-100)/2)+1;
            oneFrameMask(:,stripStart:stripStart+99)=true;
            previewLabel='center strip 100 px on frames 1, 3, 5';
        else
            lineState=mod(floor((0:l-1)'/photoStimVolumeController.lineBlockSize),2)==0;
            oneFrameMask=repmat(lineState,1,p);
            previewLabel='ideal stripes';
        end
        panel=[610 80 470 535];
        panelAspect=panel(3)/panel(4);
        candidates=1:f;
        candidateRows=ceil(f./candidates);
        valid=candidates./candidateRows <= panelAspect;
        if any(valid)
            nCols=max(candidates(valid));
        else
            nCols=1;
        end
        nRows=ceil(f/nCols);
        tileGap=16;
        montageHeight=nRows*l+(nRows+1)*tileGap;
        montageWidth=nCols*p+(nCols+1)*tileGap;
        % Use an explicit gap value rather than NaN transparency. MATLAB can
        % transiently render transparent image CData as a blank axes during
        % timer/task redraws.
        montage=-ones(montageHeight,montageWidth);
        if isfield(ui,'frameLabels') && ~isempty(ui.frameLabels)
            oldLabels=ui.frameLabels(isgraphics(ui.frameLabels));
            if ~isempty(oldLabels), delete(oldLabels); end
        end
        needNewAxes=~isfield(ui,'frameAxes') || numel(ui.frameAxes)~=1 || ...
            ~isgraphics(ui.frameAxes) || ~isfield(ui,'frameImage') || ...
            ~isgraphics(ui.frameImage);
        if needNewAxes
            oldAxes=[];
            if isfield(ui,'frameAxes')
                oldAxes=ui.frameAxes(isgraphics(ui.frameAxes));
            end
            if ~isempty(oldAxes), delete(oldAxes); end
            ui.frameAxes=axes('Parent',hFig,'Units','pixels','Position',panel, ...
                'Color',[0.88 0.88 0.88]);
            ui.frameImage=imagesc(ui.frameAxes,montage);
        else
            set(ui.frameAxes,'Position',panel,'Color',[0.88 0.88 0.88]);
        end
        ui.frameLabels=gobjects(f,1);
        for frameIdx=1:f
            col=mod(frameIdx-1,nCols);
            row=floor((frameIdx-1)/nCols);
            x0=tileGap+col*(p+tileGap)+1;
            y0=tileGap+row*(l+tileGap)+1;
            if previewValue == 2
                frameMask=buildEffectivePreviewMask(t,p,l,frameIdx);
            elseif strcmpi(photoStimVolumeController.pattern,'center_strip_frames_1_3_5')
                frameMask=false(l,p);
                if any(frameIdx == [1 3 5])
                    stripStart=floor((p-100)/2)+1;
                    frameMask(:,stripStart:stripStart+99)=true;
                end
            else
                frameMask=oneFrameMask;
            end
            montage(y0:y0+l-1,x0:x0+p-1)=frameMask;
            ui.frameLabels(frameIdx)=text(ui.frameAxes,x0+p/2,max(1,y0-5), ...
                sprintf('Frame %d',frameIdx),'HorizontalAlignment','center', ...
                'FontWeight','bold','Color','black');
        end
        set(ui.frameImage,'CData',montage,'AlphaData',1);
        axis(ui.frameAxes,'image');
        axis(ui.frameAxes,'off');
        caxis(ui.frameAxes,[-1 1]);
        colormap(ui.frameAxes,[0.82 0.82 0.82; 0 0 0; 1 0.7 0]);
        title(ui.frameAxes,sprintf('Full volume pattern: %s, %d frames', ...
            previewLabel,f));
        w=photoStimVolumeController.waveform;
        sampleRate=photoStimVolumeController.sampleRateHz;
        volumeSamples=max(1,round(t.volumeDurationS*sampleRate));
        if isfield(t,'recordVolumes')
            recordVolumes=max(1,round(t.recordVolumes));
        else
            recordVolumes=max(1,round(numel(w)/volumeSamples));
        end
        displayWaveform=w(:);
        n=numel(displayWaveform);
        tt=(0:n-1)'/sampleRate*1000;
        set(ui.waveLine,'XData',tt,'YData',double(displayWaveform));
        for h={ui.frameMarkers,ui.guardMarker,ui.volumeMarker}
            if ~isempty(h{1}), try delete(h{1}); catch, end, end
        end
        volumeMs=t.volumeDurationS*1000;
        totalMs=n/sampleRate*1000;
        frameMs=t.framePeriodS*1000;
        leadingMs=0;
        if isfield(t,'leadingTimeS'), leadingMs=t.leadingTimeS*1000; end
        hold(ui.waveAxes,'on');
        internalFrameStarts=frameMs:frameMs:(totalMs-frameMs/2);
        if isempty(internalFrameStarts)
            ui.frameMarkers=[];
        else
            x=repmat(internalFrameStarts,2,1);
            y=repmat([-0.1;1.1],1,numel(internalFrameStarts));
            ui.frameMarkers=plot(ui.waveAxes,x,y,'Color',[0.35 0.35 0.35], ...
                'LineStyle','--','LineWidth',0.8);
        end
        if isfield(t,'singleVolumeWindowDurationS')
            windowMs=t.singleVolumeWindowDurationS*1000;
        else
            windowMs=min(numel(w),volumeSamples)/sampleRate*1000;
        end
        guardMs=leadingMs+windowMs;
        ui.guardMarker=plot(ui.waveAxes,[guardMs guardMs],[-0.1 1.1], ...
            'Color',[0.9 0.55 0.05],'LineStyle',':','LineWidth',1.3);
        volumeStarts=leadingMs+(0:recordVolumes-1)*volumeMs;
        volumeStarts=volumeStarts(volumeStarts>0);
        xv=repmat(volumeStarts,2,1);
        yv=repmat([-0.1;1.1],1,numel(volumeStarts));
        ui.volumeMarker=plot(ui.waveAxes,xv,yv, ...
            'Color',[0.85 0.1 0.1],'LineStyle','-','LineWidth',1.5);
        uistack(ui.waveLine,'top');
        xlim(ui.waveAxes,[0 totalMs]);
        title(ui.waveAxes,sprintf('Full %d-volume schedule (%.3f ms/volume; %.3f ms frame)', ...
            recordVolumes,volumeMs,frameMs));
        hold(ui.waveAxes,'off');
        guidata(hFig,ui);
        drawnow;
    end

    function mask=buildEffectivePreviewMask(t,p,l,frameIdx)
        mask=false(l,p);
        if ~isfield(t,'pixelEdgesS'), return, end
        w=photoStimVolumeController.waveform;
        centers=(t.pixelEdgesS(1:end-1)+t.pixelEdgesS(2:end))/2;
        for lineIdx=1:l
            sweepCenters=centers;
            if t.bidirectional && xor(t.reverseLineRead,~mod(lineIdx,2))
                sweepCenters=t.pixelEdgesS(end)-centers;
            end
            lineStart=t.leadingTimeS+(frameIdx-1)*t.framePeriodS+ ...
                (lineIdx-1)*t.linePeriodS+t.scanOffsetS;
            indices=floor((lineStart+sweepCenters)*t.sampleRateHz)+1;
            valid=indices>=1 & indices<=numel(w);
            mask(lineIdx,valid)=w(indices(valid));
        end
    end

    function addLog(line)
        if ~ishandle(hFig), return, end
        ui=guidata(hFig);
        old=get(ui.log,'String');
        if ischar(old), old={old}; end
        old=[{line};old(:)];
        set(ui.log,'String',old(1:min(4,numel(old))),'Value',1);
    end

    function closeGui(~,~)
        ui=guidata(hFig);
        try stop(ui.timer); catch, end
        try delete(ui.timer); catch, end
        if ~isempty(photoStimVolumeController)
            try photoStimVolumeController.shutdown(); catch ME
                warning('openPhotoStimGui:Shutdown','%s',ME.message);
            end
        end
        delete(hFig);
    end
end

function label=getScheduleLabel(everyNthVolume)
if everyNthVolume == 2
    label='every other volume';
else
    label='every volume';
end
end

function label=getPatternLabel(pattern)
if strcmpi(pattern,'constant_high_test')
    label='TEST: constant high';
elseif strcmpi(pattern,'allhigh')
    label='all high';
elseif strcmpi(pattern,'checkerboard')
    label='checkerboard (100 px)';
elseif strcmpi(pattern,'center_strip_frames_1_3_5')
    label='center strip 100 px (frames 1, 3, 5)';
else
    label='stripes';
end
end

function x=logicalValue(s,name)
if isfield(s,name), x=double(logical(s.(name))); else, x=0; end
end

function state=onOff(tf)
if tf, state='on'; else, state='off'; end
end

function x=valueText(s,name)
if ~isfield(s,name) || isempty(s.(name)), x='NaN'; return, end
v=s.(name);
if isnumeric(v) && isscalar(v)
    if isnan(v), x='NaN'; else, x=num2str(v,'%.6g'); end
elseif ischar(v), x=v;
else, x='[value]';
end
end
