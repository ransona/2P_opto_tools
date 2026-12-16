function result=rasterPhaseCorrectedClock(action,varargin)
% Offline calibration fixture: never constructs a real hardware task.
global rasterMarginMock
if strcmp(action,'verified'), rasterMarginMock.verified=true; end
result=struct();
end
