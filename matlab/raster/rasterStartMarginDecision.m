function decision=rasterStartMarginDecision(gaps,periodS,gateDelayS)
%RASTERSTARTMARGINDECISION Choose a retry without relaxing sample-edge guards.
validateattributes(periodS,{'numeric'},{'scalar','finite','>',400e-9});
validateattributes(gateDelayS,{'numeric'},{'scalar','finite','>=',20e-9});
gaps=double(gaps(:));
assert(numel(gaps)==8 && all(isfinite(gaps)),'Incomplete/nonfinite start-margin measurement.');
gap=median(gaps);
safe=all(gaps>200e-9 & gaps<periodS-200e-9);
steeringGap=gap;
% A batch straddling zero/one period is clustered at an edge, although its
% ordinary median can be half a period. Use circular phase for steering in
% that case; acceptance still requires every raw interval to be safe.
wrapped=false;
if ~safe && min(gaps)<=200e-9 && max(gaps)>=periodS-200e-9
    vector=mean(exp(2*pi*1i*gaps/periodS));
    if abs(vector)>.8
        steeringGap=mod(angle(vector)*periodS/(2*pi),periodS);
        wrapped=true;
    end
end
centered=abs(steeringGap-periodS/2)<=30e-9;
nextDelay=gateDelayS;
if ~centered
    % A larger gate delay shortens its interval to the next sample edge.
    % Keep an equivalent positive counter delay when crossing a clock period.
    nextDelay=mod(gateDelayS+steeringGap-periodS/2-20e-9,periodS)+20e-9;
    nextDelay=max(20e-9,round(nextDelay/10e-9)*10e-9);
end
decision=struct('medianS',gap,'minS',min(gaps),'maxS',max(gaps), ...
    'safe',safe,'centered',centered,'accept',safe && centered,'nextDelayS',nextDelay, ...
    'steeringGapS',steeringGap,'wrapped',wrapped);
end
