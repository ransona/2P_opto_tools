classdef Task < handle
    % Minimal offline DAQ fixture for the actual calibration retry loop.
    methods
        function obj=Task(varargin)
            global rasterMarginMock
            rasterMarginMock.liveTasks=rasterMarginMock.liveTasks+1;
        end
        function channel=createCOPulseChanTime(obj,varargin), channel=obj; end
        function set(varargin), end
        function cfgImplicitTiming(varargin), end
        function cfgDigEdgeStartTrig(varargin), end
        function start(varargin), end
        function abort(varargin), end
        function control(varargin), end
        function delete(~)
            global rasterMarginMock
            rasterMarginMock.liveTasks=rasterMarginMock.liveTasks-1;
        end
    end
end
