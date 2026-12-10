function test_raster_playback_snapshot()
% Offline call-order and edge-crossing regression: no ScanImage or DAQ tasks.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
calls={}; reads=0; crossing=false; done=false;
c=struct('status',@status,'timing',struct('framesPerVolume',1, ...
    'volumeTicks',33264,'frameTicks',33264,'offGuardTicks',9977), ...
    'hSI',struct('acqState','grab'), ...
    'hMonitorTask',struct('readCounterDataScalar',@counter), ...
    'hOutputTask',struct('get',@generated));
s=captureRasterPlaybackSnapshot(c);
assert(isequal(calls,{'status','counter','samples','counter'}));
assert(s.before==s.after && s.samples==1000 && s.readAttempts==1);
% A crossed boundary is retried using only the short hardware-read bracket.
calls={}; reads=0; crossing=true;
s=captureRasterPlaybackSnapshot(c);
assert(s.before==s.after && s.readAttempts==2);
assert(sum(strcmp(calls,'status'))==1);
% Completion does not access a released output task or invent an interval.
calls={}; done=true;
s=captureRasterPlaybackSnapshot(c);
assert(s.completed && ~s.armed && s.samples==4988292 && s.readAttempts==0);
assert(isequal(calls,{'status'}));
disp('OFFLINE PLAYBACK SNAPSHOT PASS');

    function s=status()
        calls{end+1}='status';
        s=struct('armed',~done,'completed',done,'generatedSamples',0, ...
            'expectedSamples',4988292,'volumeCount',132);
        if done, s.generatedSamples=s.expectedSamples; end
    end
    function n=counter()
        calls{end+1}='counter'; reads=reads+1;
        n=132+double(crossing && reads>=2);
    end
    function n=generated(~)
        calls{end+1}='samples'; n=1000;
    end
end
