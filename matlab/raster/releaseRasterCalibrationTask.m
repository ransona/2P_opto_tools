function releaseRasterCalibrationTask(task)
%RELEASERASTERCALIBRATIONTASK Release only the supplied owned probe handle.
% Use onCleanup(@()releaseRasterCalibrationTask(task)) to capture by value;
% nested cleanup functions can lose their parent workspace during errors.
if isempty(task), return; end
try task.abort(); catch, end
try task.control('DAQmx_Val_Task_Unreserve'); catch, end
try delete(task); catch, end
end
