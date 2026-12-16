function test_raster_start_margin()
% Offline: exercise actual margin decisions without DAQ or a live ScanImage.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
period=1e-6; delay=100e-9;
good=[480 490 500 500 510 510 520 520]*1e-9;
outlier=good; outlier(1)=10e-9;
d=rasterStartMarginDecision(outlier,period,delay);
assert(d.centered && ~d.safe && ~d.accept);
assert(d.nextDelayS==delay,'Do not adjust a centered delay because of an outlier');
d=rasterStartMarginDecision(good,period,d.nextDelayS);
assert(d.accept && d.safe,'The next safe batch must recover within the same Grab');
wrapped=[10 10 20 20 990 990 1000 1000]*1e-9;
d=rasterStartMarginDecision(wrapped,period,delay);
assert(abs(d.medianS-period/2)<30e-9,'Reproduce deceptively centered ordinary median');
assert(d.wrapped && ~d.centered && ~d.accept);
assert(d.nextDelayS>590e-9 && d.nextDelayS<630e-9,'Move the edge cluster toward mid-period');
for edge=[200e-9 period-200e-9]
    bad=good; bad(1)=edge;
    d=rasterStartMarginDecision(bad,period,delay);
    assert(~d.safe && ~d.accept,'Boundary pulses must remain rejected');
end
d=rasterStartMarginDecision(repmat(850e-9,8,1),period,delay);
assert(~d.accept && abs(d.nextDelayS-450e-9)<1e-15);
d=rasterStartMarginDecision(repmat(50e-9,8,1),period,delay);
assert(~d.safe && abs(d.nextDelayS-650e-9)<1e-15);
% Persistently unsafe batches must never become acceptable through retries.
for attempt=1:6
    d=rasterStartMarginDecision(outlier,period,delay);
    assert(~d.accept && ~d.safe);
    delay=d.nextDelayS;
end
try
    rasterStartMarginDecision([NaN good(2:end)],period,delay);
    error('Test:MissingError','Nonfinite samples must be rejected');
catch ME
    assert(~strcmp(ME.identifier,'Test:MissingError'));
end
disp('OFFLINE START MARGIN PASS: centered outlier retries, recovery, strict boundaries, adjustment, persistent failure');
end
