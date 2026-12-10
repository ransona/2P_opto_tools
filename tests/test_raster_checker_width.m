% Offline regression: exact pixel/tick equality and complementary rows.
repo=fileparts(fileparts(mfilename('fullpath')));
addpath(fullfile(repo,'matlab','raster'));
t=struct('mroiEnable',false,'bidirectional',true,'reverseLineRead',false, ...
    'pixelsPerLine',512,'linesPerFrame',512,'framesPerVolume',1, ...
    'resonantTimebaseTicksPerPeriod',1024,'resonantTimebaseRateHz',1e6, ...
    'framePeriodS',512*512/1e6,'triggerHoldOff',0,'stateMachineLoopRate',80e6, ...
    'acquisitionMask',80*ones(512,1),'sampleRateAcq',80e6, ...
    'resonantTimebaseTerminal','/PXI1Slot4/PXI_Trig6');
[x,y]=meshgrid(0:511,0:511);
expected=mod(floor(x/100)+floor(y/100),2)==0;
for reverse=[false true]
    t.reverseLineRead=reverse;
    [wave,meta]=buildPhotoStimResonantTTL(t,struct('pattern','checkerboard', ...
        'checkerSizePixels',100,'aomOpticalDelayS',0,'offGuardS',0));
    decoded=reshape(wave,512,512)';
    % Convert temporal ordering back to image ordering for alternating lines.
    backward=xor(reverse,mod((1:512)',2)==0);
    decoded(backward,:)=fliplr(decoded(backward,:));
    assert(isequal(decoded,expected), ...
        'Bright/dark checker widths differ from the requested pixel mask.');
end
% Realistic clock resolution: complementarity must survive edge rounding.
t.resonantTimebaseTicksPerPeriod=126; t.resonantTimebaseRateHz=997950;
t.acquisitionMask=7*ones(512,1); t.framePeriodS=33264/997950;
t.reverseLineRead=false;
[wave,meta]=buildPhotoStimResonantTTL(t,struct('pattern','checkerboard', ...
    'checkerSizePixels',100,'aomOpticalDelayS',0,'offGuardS',0));
n=round(512*7/80e6*997950);
row1=wave(1:n); row101=wave(100*meta.ticksPerLine+(1:n));
assert(all(xor(row1,row101)), ...
    'Complementary checks overlap or leave gaps at quantized output boundaries.');
% Sub-tick mask regions must not become one-tick illumination pulses.
tiny=false(512,512); tiny(1,1)=true;
[wave,~]=buildPhotoStimResonantTTL(t,struct('pattern','custom','customMask',tiny, ...
    'aomOpticalDelayS',0,'offGuardS',0));
assert(~any(wave),'Zero-duration quantized pulse unexpectedly illuminates a tick.');
% Quantize the final absolute edge, after adding the fractional offset and
% reversing continuous acquisition timing. Rounding components first can
% move a reverse-line boundary by a complete output tick.
t.acquisitionMask=7+mod((1:512)',5);
bar=false(512,512); bar(:,201:300)=true;
exactEdges=[0;cumsum(t.acquisitionMask)]/t.sampleRateAcq*t.resonantTimebaseRateHz;
for reverse=[false true]
    t.reverseLineRead=reverse;
    for offsetTicks=[-1.487 -.49 .25 .49 .75]
        [wave,meta]=buildPhotoStimResonantTTL(t,struct('pattern','custom','customMask',bar, ...
            'frameStartOffsetS',offsetTicks/t.resonantTimebaseRateHz, ...
            'aomOpticalDelayS',0,'offGuardS',0));
        for line=1:2
            edgePair=exactEdges([201 301]);
            if xor(reverse,mod(line,2)==0)
                edgePair=exactEdges(end)-flipud(edgePair);
            end
            absolute=round((line-1)*63+offsetTicks+edgePair);
            expectedIndices=(absolute(1)+1:absolute(2))';
            actualIndices=find(wave((line-1)*63+(1:63)))+(line-1)*63;
            assert(isequal(actualIndices,expectedIndices), ...
                'Fractional offset or reverse-line timing was rounded before composing the final edge.');
        end
    end
end
disp('OFFLINE CHECKER WIDTH TESTS PASS');
