% Machine settings belong in this external configuration directory.
% Python adds the 2P_opto_tools MATLAB directory before running this file.
global hSI hSICtl
legacyHelpers = 'C:\Code\siListen';
scanConfig = 'C:\Users\ScanImage\Documents\SI\Ruben\fastz-5-planes_sparse_30.cfg';
assert(isfolder(legacyHelpers),'Required siListen dependency is missing.');
addpath(legacyHelpers);
% No legacy siListener: Python owns the bvGUI acquisition UDP endpoint.
% Start control first; readiness is published only after cfgLoadConfig.
optoRasterReady = false;
listener = startUdpEvalListener(5010);
grabListener = startUdpGrabListener(5011);
try
    [hSI,hSICtl] = scanimage(fullfile(pwd,'Machine_Data_File_PhotoStimulation.m'));
    hSI.hConfigurationSaver.cfgLoadConfig(scanConfig);
    zfocus;
    setBeamCalibration();
    optoRasterReady = true;
    disp('Raster ScanImage workspace ready');
catch ME
    grabListener.stop();
    listener.stop();
    rethrow(ME);
end
