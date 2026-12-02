function result = optoRasterCommand(action, durationS, options)
%OPTORASTERCOMMAND R2019b-compatible entry point for the Python raster tab.
global hSI photoStimVolumeController
assert(~isempty(hSI) && isa(hSI,'scanimage.SI'), 'ScanImage hSI is unavailable.');
if nargin < 3, options=struct(); end
if strcmp(action,'capture')
    result=capturePhotoStimVolumeTiming(hSI);
    return;
end
if isempty(photoStimVolumeController) || ~isa(photoStimVolumeController,'PhotoStimVolumeController') || ...
        ~isvalid(photoStimVolumeController)
    photoStimVolumeController=PhotoStimVolumeController(hSI);
end
c=photoStimVolumeController;
switch action
    case {'prep','stimulate'}
        current=c.status();
        assert(~current.armed,'Stimulation is already armed/running; stop it before replacing it.');
        timing=capturePhotoStimVolumeTiming(hSI);
        assert(isfield(options,'scanBasis'),'Raster schema has no associated scan configuration.');
        validateRasterScanBinding(options.scanBasis,timing);
        % ScanImage's automatic line-alignment correction is expressed by
        % hScan2D.linePhase (seconds).  The schema offset is an additional
        % user timing adjustment, so apply both corrections to the waveform
        % start rather than silently ignoring the live ScanImage phase.
        scanPhaseCorrectionS=0;
        if isfield(timing,'linePhase') && isnumeric(timing.linePhase) && ...
                isscalar(timing.linePhase) && isfinite(timing.linePhase)
            scanPhaseCorrectionS=double(timing.linePhase);
        end
        options.frameStartOffsetS=options.frameStartOffsetS+scanPhaseCorrectionS;
        options.scanPhaseCorrectionS=scanPhaseCorrectionS;
        calibrationOffsetS=0;
        calibrationLineS=0;
        calibrationZoomKey=['z_' regexprep(num2str(timing.scanZoomFactor,'%.6g'),'[^0-9A-Za-z_]','_')];
        if evalin('base','exist(''optoRasterCalibrationByZoom'',''var'')')
            calibrationByZoom=evalin('base','optoRasterCalibrationByZoom');
            if isfield(calibrationByZoom,calibrationZoomKey)
                calibrationOffsetS=calibrationByZoom.(calibrationZoomKey).offsetDeltaS;
                calibrationLineS=calibrationByZoom.(calibrationZoomKey).lineDeltaS;
            end
        end
        if isfinite(calibrationOffsetS), options.frameStartOffsetS=options.frameStartOffsetS+calibrationOffsetS; end
        if isfinite(calibrationLineS), options.linePeriodCorrectionS=calibrationLineS; end
        if strcmp(options.pattern,'custom')
            assert(isprop(c,'customMask'), ...
                'Existing raster controller predates custom masks. Restart MATLAB using this configuration.');
            assert(~isempty(options.rectangles),'Custom patterns require rectangles.');
            mask=false(timing.linesPerFrame,timing.pixelsPerLine,timing.framesPerVolume);
            rects=options.rectangles;
            assert(size(rects,2)==5 && all(isfinite(rects(:))) && all(rects(:)==round(rects(:))), ...
                'Invalid rectangle coordinates.');
            for k=1:size(rects,1)
                r=rects(k,:);
                assert(r(1)>=0 && r(2)>=0 && r(3)>r(1) && r(4)>r(2) && ...
                    r(3)<=timing.pixelsPerLine && r(4)<=timing.linesPerFrame && ...
                    r(5)>=0 && r(5)<=timing.framesPerVolume,'Rectangle is outside current scan.');
                planes=r(5); if planes==0, planes=1:timing.framesPerVolume; end
                mask(r(2)+1:r(4),r(1)+1:r(3),planes)=true;
            end
            options.customMask=mask;
        else
            options.customMask=[];
        end
        options.stimDurationS=durationS;
        options.sampleClockMode='resonanttimebase';
        c.prep(options);
        assignin('base','optoRasterPreparedScanBasis',options.scanBasis);
        if strcmp(action,'stimulate')
            try
                c.arm();
            catch ME
                c.stop();
                rethrow(ME);
            end
        end
    case 'arm'
        assert(evalin('base','exist(''optoRasterPreparedScanBasis'',''var'')')==1, ...
            'PREP a raster schema before ARM.');
        validateRasterScanBinding(evalin('base','optoRasterPreparedScanBasis'),capturePhotoStimVolumeTiming(hSI));
        c.arm();
    case 'reset'
        c.resetVolumeCounter();
    case 'stop'
        c.stop();
    case 'shutdown'
        c.shutdown();
    case {'imaging','stimulation'}
        c.setOutputMode(action);
    case 'trigger'
        assert(evalin('base','exist(''optoRasterPreparedScanBasis'',''var'')')==1, ...
            'PREP a raster schema before Trigger.');
        validateRasterScanBinding(evalin('base','optoRasterPreparedScanBasis'),capturePhotoStimVolumeTiming(hSI));
        c.simulateTrigger();
    case 'status'
        % No state changes.
    otherwise
        error('Unknown raster command: %s',action);
end
result=c.status();
end
