function timing = capturePhotoStimVolumeTiming(hSI, sampleRateHz)
%CAPTUREPHOTOSTIMVOLUMETIMING Capture plain ScanImage timing metadata.
if nargin < 2 || isempty(sampleRateHz), sampleRateHz = 1e6; end
assert(isa(hSI,'scanimage.SI'), 'A live ScanImage handle is required.');
timing = struct();
timing.sampleRateHz = sampleRateHz;
timing.pixelsPerLine = hSI.hRoiManager.pixelsPerLine;
timing.linesPerFrame = hSI.hRoiManager.linesPerFrame;
timing.framePeriodS = hSI.hRoiManager.scanFramePeriod;
timing.linePeriodS = hSI.hRoiManager.linePeriod;
timing.mroiEnable = hSI.hRoiManager.mroiEnable;
timing.scannerFrequencyHz = hSI.hScan2D.scannerFrequency;
timing.fillFractionSpatial = hSI.hScan2D.fillFractionSpatial;
timing.bidirectional = hSI.hScan2D.bidirectional;
timing.reverseLineRead = hSI.hScan2D.mdfData.reverseLineRead;
timing.linePhase = hSI.hScan2D.linePhase;
timing.sampleRateAcq = hSI.hScan2D.hAcq.sampleRateAcq;
timing.acquisitionMask = hSI.hScan2D.hAcq.mask;
timing.stateMachineLoopRate = hSI.hScan2D.hAcq.stateMachineLoopRate;
timing.triggerHoldOff = hSI.hScan2D.hAcq.triggerHoldOff;
timing.resonantTimebaseNominalRate = hSI.hScan2D.resonantTimebaseNominalRate;
timing.resonantTimebaseTicksPerPeriod = hSI.hScan2D.resonantTimebaseTicksPerPeriod;
timing.resonantTimebaseRateHz = hSI.hScan2D.scannerFrequency * ...
    timing.resonantTimebaseTicksPerPeriod;
timing.resonantTimebaseTerminal = hSI.hScan2D.hTrig.getPXITerminal('resonantTimebaseOut');
timing.framesPerVolume = hSI.hStackManager.numFramesPerVolumeWithFlyback;
timing.volumeDurationS = timing.framesPerVolume * timing.framePeriodS;
timing.scanMode = char(hSI.hScan2D.scanMode);
timing.capturedAt = now;
end
