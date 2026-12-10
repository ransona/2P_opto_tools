function snapshot=captureRasterPlaybackSnapshot(c)
% Read slow status outside the counter/sample/counter coherence bracket.
status=c.status();
timing=c.timing;
snapshot=struct('before',status.volumeCount,'after',status.volumeCount,'samples',status.generatedSamples, ...
    'expected',status.expectedSamples,'armed',status.armed,'completed',status.completed, ...
    'planes',timing.framesPerVolume,'volumeTicks',timing.volumeTicks, ...
    'frameTicks',timing.frameTicks,'guardTicks',timing.offGuardTicks, ...
    'state',c.hSI.acqState,'readAttempts',0,'counterReadSpanS',0,'readError','');
if ~status.armed || status.completed, return; end
for attempt=1:8
    snapshot.readAttempts=attempt;
    try
        started=tic;
        before=c.hMonitorTask.readCounterDataScalar();
        samples=c.hOutputTask.get('writeTotalSampPerChanGenerated');
        after=c.hMonitorTask.readCounterDataScalar();
        snapshot.counterReadSpanS=toc(started);
        snapshot.before=before; snapshot.after=after; snapshot.samples=samples;
        % No status(), JSON encoding, or other DAQ queries inside the bracket.
        % Keep the original edge guard and retry briefly if a boundary crossed.
        if before==after && samples>0 && samples<snapshot.expected
            remainder=mod(samples,snapshot.volumeTicks);
            if remainder>=64 && remainder<=snapshot.volumeTicks-64, return; end
        end
    catch ME
        % Completion may release the output task between reads. Return the
        % final status without treating the truncated record as a valid sample.
        final=c.status();
        snapshot.armed=final.armed; snapshot.completed=final.completed;
        snapshot.samples=final.generatedSamples; snapshot.readError=ME.message;
        return;
    end
end
end
