function result=rasterClockPhaseProbe(action,first,second,nSamples)
global rasterMarginMock
result=struct();
switch action
    case {'prepare','prepare_counts'}
        if nargin<4, nSamples=2500; end
        rasterMarginMock.first=first; rasterMarginMock.second=second;
        rasterMarginMock.n=nSamples;
        rasterMarginMock.counts=strcmp(action,'prepare_counts');
    case 'read'
        n=rasterMarginMock.n;
        if rasterMarginMock.counts
            data=(0:n-1)'*126;
        elseif strcmp(rasterMarginMock.first,'/PXI1Slot4/Ctr2InternalOutput')
            rasterMarginMock.marginReads=rasterMarginMock.marginReads+1;
            data=repmat(500e-9,n,1);
            if rasterMarginMock.marginReads<=rasterMarginMock.unsafeBatches
                data(1)=10e-9; % Median remains centered: reproduce premature exit.
            end
        elseif strcmp(rasterMarginMock.second,'/PXI1Slot4/Ctr2InternalOutput')
            data=repmat(590e-9,n,1);
        elseif n==8
            data=repmat(90e-9,n,1);
        else
            data=repmat(750e-9,n,1);
        end
        result=struct('seconds',data,'count',n);
        if isfield(rasterMarginMock,'incompleteBatches') && ...
                strcmp(rasterMarginMock.first,'/PXI1Slot4/Ctr2InternalOutput') && ...
                rasterMarginMock.marginReads<=rasterMarginMock.incompleteBatches
            result.seconds=data(1:end-1); result.count=n-1;
        end
    case 'stop'
        rasterMarginMock.probeStopped=true;
end
end
