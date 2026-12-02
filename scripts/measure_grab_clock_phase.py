"""Finite electrical ctr3 phase trials, with no stimulation playback."""
import json
import socket
import time
from datetime import datetime
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'diagnostics'/'clock_phase'
OUTPUT.mkdir(parents=True,exist_ok=True)
file=OUTPUT/(datetime.now().strftime('%Y%m%d_%H%M%S')+'.json')
def query(code):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.settimeout(8)
        key=Path(r'C:\temp\mlkey.txt').read_text().strip()
        sock.sendto((key+' '+code).encode(),('127.0.0.1',5010))
        reply=sock.recv(65000).decode()
    if not reply.startswith('OK '): raise RuntimeError(reply)
    return reply[3:]
def state():
    return json.loads(query("fprintf('%s',jsonencode(struct('state',hSI.acqState,"
        "'volumes',hSI.hStackManager.volumesDone,'returned',phaseGrabReturned,"
        "'event',grabListener.status())));"))
report={'runs':[],'purpose':'Resonant period reference to next sample-clock edge; no stimulation'}
assert query('disp(hSI.acqState);').strip()=='idle'
try:
    query("phaseOldVolumes=hSI.hStackManager.numVolumes; phaseOldLogging=hSI.hChannels.loggingEnable; "
          "hSI.hStackManager.numVolumes=20; hSI.hChannels.loggingEnable=0; phaseGrabReturned=false;")
    for i in range(5):
        assert state()['state']=='idle'
        setup=query("global photoStimVolumeController; if ~isempty(photoStimVolumeController), "
             "photoStimVolumeController.resetVolumeCounter(); end; "
             "rasterClockPhaseProbe('prepare'); rasterClockPhaseProbe('start'); phaseGrabReturned=false;")
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            key=Path(r'C:\temp\mlkey.txt').read_text().strip()
            sock.sendto((key+' NOWAIT hSI.startGrab; phaseGrabReturned=true;').encode(),('127.0.0.1',5011))
        deadline=time.monotonic()+180
        progress=time.monotonic()
        while True:
            time.sleep(.5)
            s=state()
            if s['event']['lastError']: raise RuntimeError(s['event']['lastError'])
            if s['returned'] and s['state']=='idle' and s['volumes']==20: break
            if time.monotonic()>deadline: raise TimeoutError(s)
            if time.monotonic()-progress>25:
                print('WAIT '+str(i+1)+' '+json.dumps(s),flush=True); progress=time.monotonic()
        result=json.loads(query("pp=rasterClockPhaseProbe('read'); fprintf('%s',jsonencode(pp));"))
        settings=json.loads(query("pt=capturePhotoStimVolumeTiming(hSI); "
            "[pw,pt]=buildPhotoStimResonantTTL(pt,struct('frameStartOffsetS',-9.95e-6,"
            "'pattern','center_strip_all_frames')); md=java.security.MessageDigest.getInstance('SHA-256'); "
            "md.update(typecast(uint8(pw),'int8')); "
            "ph=lower(reshape(dec2hex(typecast(md.digest(),'uint8'),2)',1,[])); "
            "fprintf('%s',jsonencode(struct('rate',pt.sampleRateHz,'offsetTicks',pt.scanOffsetTicks,"
            "'holdoff',pt.triggerHoldOff,'linePhase',pt.linePhase,'hash',ph)));"))
        a=np.asarray(result['seconds'])
        assert len(a)==2500 and np.all(a>0), result
        run={'grab':i+1,'settings':settings,'samples_s':a.tolist(),
             'median_ns':float(np.median(a)*1e9),'std_ns':float(np.std(a)*1e9),
             'min_ns':float(a.min()*1e9),'max_ns':float(a.max()*1e9),
             'block_medians_ns':[float(np.median(b)*1e9) for b in np.array_split(a,10)]}
        report['runs'].append(run)
        file.write_text(json.dumps(report,indent=2))
        print(json.dumps({k:v for k,v in run.items() if k!='samples_s'}),flush=True)
        query("rasterClockPhaseProbe('stop');")
    report['complete']=True
finally:
    print(query("if ~strcmpi(hSI.acqState,'idle'), hSI.abort(); end; rasterClockPhaseProbe('stop'); "
                "hSI.hStackManager.numVolumes=phaseOldVolumes; hSI.hChannels.loggingEnable=phaseOldLogging; "
                "disp('CLEANED');"),flush=True)
    file.write_text(json.dumps(report,indent=2))
print('REPORT '+str(file),flush=True)
