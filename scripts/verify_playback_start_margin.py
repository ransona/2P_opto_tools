"""Repeated all-low playback: measure actual ctr2-start to corrected clock."""
import json
import socket
import time
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
file=ROOT/'diagnostics'/'clock_phase'/('start_margin_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.json')
def query(code):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.settimeout(15)
        key=Path(r'C:\temp\mlkey.txt').read_text().strip()
        sock.sendto((key+' '+code).encode(),('127.0.0.1',5010))
        r=sock.recv(65000).decode()
    if not r.startswith('OK '): raise RuntimeError(r)
    return r[3:]
def state():
    return json.loads(query("global photoStimVolumeController; ss=photoStimVolumeController.status(); "
        "fprintf('%s',jsonencode(struct('state',hSI.acqState,'count',ss.volumeCount,"
        "'moving',any(hSI.hMotors.moveInProgress),'event',grabListener.status())));"))
def wait(predicate,seconds=180):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        s=state()
        if s['event']['lastError']: raise RuntimeError(s['event']['lastError'])
        if predicate(s): return s
        time.sleep(.15)
    raise TimeoutError(s)
report={'runs':[],'output':'all-low; no illumination requested'}
assert state()['state']=='idle'
try:
    query("marginOldVolumes=hSI.hStackManager.numVolumes; marginOldLogging=hSI.hChannels.loggingEnable; "
          "hSI.hStackManager.numVolumes=200; hSI.hChannels.loggingEnable=0; rasterPhaseCorrectedClock('enable');")
    for grab in range(2):
        wait(lambda s:s['state']=='idle' and not s['moving'],60)
        time.sleep(2)
        query('photoStimVolumeController.resetVolumeCounter();')
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            key=Path(r'C:\temp\mlkey.txt').read_text().strip()
            sock.sendto((key+' NOWAIT hSI.startGrab;').encode(),('127.0.0.1',5011))
        wait(lambda s:s['state']=='grab' and s['count']>=5)
        run={'grab':grab+1,'plays':[]}
        # Verify nonzero mask compensation without ever arming this record.
        query("photoStimPrep(.25,struct('pattern','center_strip_all_frames','externalArmSource','',"
            "'simulateExternalTTL',false,'frameStartOffsetS',-9.95e-6)); "
            "at=photoStimVolumeController.timing; an=at.startClockAdvanceTicks; "
            "[aw,ax]=buildPhotoStimResonantTTL(hSI,struct('pattern','center_strip_all_frames',"
            "'stimDurationS',.25,'recordVolumes',at.recordVolumes,'frameStartOffsetS',-9.95e-6)); "
            "assert(isequal(photoStimVolumeController.waveform,[aw(an+1:end);false(an,1)])); "
            "photoStimVolumeController.stop();")
        run['nonzero_buffer_compensation_verified_without_playback']=True
        for play in range(12):
            text=query("photoStimPrep(.25,struct('pattern','custom','customMask',false(512,512,5),"
                "'externalArmSource','','simulateExternalTTL',false,'frameStartOffsetS',-9.95e-6)); "
                "assert(~any(photoStimVolumeController.waveform)); "
                "rasterClockPhaseProbe('prepare','/PXI1Slot4/Ctr2InternalOutput','/PXI1Slot4/PXI_Trig7',1); "
                "rasterClockPhaseProbe('start'); photoStimVolumeController.arm(); "
                "mp=rasterClockPhaseProbe('read'); rasterClockPhaseProbe('stop'); "
                "fprintf('RESULT %s',jsonencode(struct('gap',mp.seconds,'count',mp.count,"
                "'calibration',photoStimVolumeController.timing.clockPhaseCorrection)));" )
            value=json.loads(text.split('RESULT ',1)[1])
            assert value['count']==1 and 200e-9<value['gap']<800e-9,value
            time.sleep(.35)
            done=json.loads(query("ds=photoStimVolumeController.status(); "
                "fprintf('%s',jsonencode(struct('done',ds.completed,'samples',ds.generatedSamples,'expected',ds.expectedSamples)));"))
            assert done['done'] and done['samples']==done['expected'],done
            run['plays'].append(dict(play=play+1,**value,**done))
            print(f'GRAB {grab+1} PLAY {play+1} GAP {value["gap"]*1e9:.0f} ns',flush=True)
        report['runs'].append(run)
        file.write_text(json.dumps(report,indent=2))
        wait(lambda s:s['state']=='idle',60)
    report['complete']=True
finally:
    print(query("if ~strcmpi(hSI.acqState,'idle'), hSI.abort(); end; "
        "photoStimVolumeController.stop(); rasterClockPhaseProbe('stop'); rasterPhaseCorrectedClock('disable'); "
        "hSI.hStackManager.numVolumes=marginOldVolumes; hSI.hChannels.loggingEnable=marginOldLogging; disp('CLEANED');"),flush=True)
    file.write_text(json.dumps(report,indent=2))
print('REPORT '+str(file),flush=True)
