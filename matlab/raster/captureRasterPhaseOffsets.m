function result=captureRasterPhaseOffsets(hSI,zooms)
% Read ScanImage's internal phase curve without changing scanner settings.
scan=hSI.hScan2D;
result=struct('zooms',[],'phaseS',[],'currentZoom',hSI.hRoiManager.scanZoomFactor, ...
    'currentPhaseS',scan.linePhase,'mode',char(scan.linePhaseMode),'error','', ...
    'mapVoltages',cell2mat(keys(scan.linePhaseMap)), ...
    'mapPhaseS',cell2mat(values(scan.linePhaseMap)), ...
    'sampleRateHz',scan.hAcq.stateMachineLoopRate, ...
    'configFile',char(hSI.hConfigurationSaver.cfgFilename), ...
    'scannerName',char(scan.name),'scannerClass',class(scan));
if hSI.hRoiManager.mroiEnable
    result.error='Internal phase versus zoom is unavailable for MROI scanning.';
    return;
end
if isempty(keys(scan.linePhaseMap))
    result.error='ScanImage has no saved internal scan-phase map.';
end
% For this fixed full-field geometry, resonant FOV scales inversely with zoom.
% Use ScanImage's own FOV/voltage calibration and phase lookup, including its
% configured nearest-neighbour/interpolation policy; do not infer phases from
% the opto GUI's independent raster timing corrections.
fovAtZoomOne=scan.hCtl.nextResonantFov()*result.currentZoom;
result.fovAtZoomOne=fovAtZoomOne;
zooms=unique([double(zooms(:)') 1:ceil(max([zooms(:)' result.currentZoom])) result.currentZoom]);
phases=nan(size(zooms));
recorded=false(size(zooms));
voltages=nan(size(zooms));
for k=1:numel(zooms)
    fov=fovAtZoomOne/zooms(k);
    if fov>=0 && fov<=1
        voltage=scan.zzzResonantFov2Volts(fov);
        voltages(k)=voltage;
        if ~isempty(result.mapVoltages), phases(k)=scan.zzzEstimateLinePhase(voltage); end
        recorded(k)=isKey(scan.linePhaseMap,round(voltage*1000)/1000);
    end
end
valid=isfinite(phases);
result.zooms=zooms(valid);
result.phaseS=phases(valid);
result.recorded=recorded(valid);
result.lookupZooms=zooms(isfinite(voltages));
result.lookupVoltages=voltages(isfinite(voltages));
end
