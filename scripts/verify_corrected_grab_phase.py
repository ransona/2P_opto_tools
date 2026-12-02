"""Verify corrected electrical clock phase and zero-only DO across Grabs."""
import json
import socket
import time
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
output=ROOT/'diagnostics'/'clock_phase'
output.mkdir(parents=True,exist_ok=True)
file=output/('corrected_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.json')
def query(code):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.settimeout(12)
        key=Path(r'C:\temp\mlkey.txt').read_text().strip()
        sock.sendto((key+' '+code).encode(),('127.0.0.1',5010))
        result=sock.recv(65000).decode()
    if not result.startswith('OK '): raise RuntimeError(result)
    return result[3:]
def state():
    return json.loads(query("global photoStimVolumeController; vs=photoStimVolumeController.status(); "
        "fprintf('%s',jsonencode(struct('state',hSI.acqState,'counter',vs.volumeCount,"
        "'moving',any(hSI.hMotors.moveInProgress),"
        "'volumes',hSI.hStackManager.volumesDone,'event',grabListener.status())));"))
def wait(predicate,seconds=180):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        s=state()
        if s['event']['lastError']: raise RuntimeError(s['event']['lastError'])
        if predicate(s): return s
        time.sleep(.2)
    raise TimeoutError(s)
report={'runs':[],'target_ns':750,'output':'all-low waveform; no optical stimulation'}
assert state()['state']=='idle'
# Clear a previous event error with an authenticated harmless event command.
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
    key=Path(r'C:\temp\mlkey.txt').read_text().strip()
    sock.sendto((key+' NOWAIT phaseTestEventReady=true;').encode(),('127.0.0.1',5011))
time.sleep(.2)
try:
    query("correctedOldVolumes=hSI.hStackManager.numVolumes; correctedOldLogging=hSI.hChannels.loggingEnable; "
          "hSI.hStackManager.numVolumes=100; hSI.hChannels.loggingEnable=0; rasterPhaseCorrectedClock('enable');")
    for i in range(5):
        wait(lambda s:s['state']=='idle' and not s['moving'],60)
        time.sleep(2)
        query("global photoStimVolumeController; photoStimVolumeController.resetVolumeCounter();")
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            key=Path(r'C:\temp\mlkey.txt').read_text().strip()
            sock.sendto((key+' NOWAIT hSI.startGrab;').encode(),('127.0.0.1',5011))
        wait(lambda s:s['state']=='grab' and s['counter'] is not None and s['counter']>=5)
        # PREP automatically calibrates, verifies clock phase/tick counts,
        # and selects PXI_Trig7. Keep every output sample low for this test.
        text=query("global photoStimVolumeController; photoStimPrep(.8,struct('pattern','custom',"
            "'customMask',false(512,512,5),'externalArmSource','','simulateExternalTTL',false,"
            "'frameStartOffsetS',-9.95e-6)); "
            "assert(~any(photoStimVolumeController.waveform)); photoStimVolumeController.arm(); "
            "fprintf('RESULT %s',jsonencode(photoStimVolumeController.timing.clockPhaseCorrection));")
        fit=json.loads(text.split('RESULT ',1)[1])
        print('CORRECTED '+str(i+1)+' '+json.dumps(fit),flush=True)
        time.sleep(1.2)
        done=json.loads(query("ss=photoStimVolumeController.status(); fprintf('%s',jsonencode(ss));"))
        assert done['completed'] and done['generatedSamples']==done['expectedSamples'],done
        assert done['sampleClockSource']=='/PXI1Slot4/PXI_Trig7',done
        # Independent ctr3 remeasurement after actual zero-only playback.
        later=json.loads(query("rasterClockPhaseProbe('prepare','/PXI1Slot4/PXI_Trig0',"
            "'/PXI1Slot4/PXI_Trig7'); rasterClockPhaseProbe('start'); "
            "pp=rasterClockPhaseProbe('read'); fprintf('%s',jsonencode(struct("
            "'median',median(pp.seconds),'std',std(pp.seconds),'count',pp.count))); "
            "rasterClockPhaseProbe('stop');"))
        assert later['count']==2500 and abs(later['median']-750e-9)<=20e-9,later
        wait(lambda s:s['state']=='idle',60)
        invalid=json.loads(query("fprintf('%s',jsonencode(rasterPhaseCorrectedClock('status')));"))
        assert not invalid['ready'],'Phase calibration was not invalidated when Grab ended'
        run={'grab':i+1,'correction':fit,'post_playback_phase':later,
             'generated':done['generatedSamples'],'expected':done['expectedSamples'],
             'invalidated_after_grab':True}
        report['runs'].append(run)
        file.write_text(json.dumps(report,indent=2))
        print('VERIFIED '+str(i+1)+' '+json.dumps(later),flush=True)
    report['complete']=True
finally:
    print(query("if ~strcmpi(hSI.acqState,'idle'), hSI.abort(); end; global photoStimVolumeController; "
        "if hSI.hStackManager.active || hSI.hChannels.active, hSI.zzzShutdown(false); end; "
        "photoStimVolumeController.stop(); rasterClockPhaseProbe('stop'); rasterPhaseCorrectedClock('disable'); "
        "hSI.hStackManager.numVolumes=correctedOldVolumes; hSI.hChannels.loggingEnable=correctedOldLogging; "
        "disp('CLEANED');"),flush=True)
    file.write_text(json.dumps(report,indent=2))
print('REPORT '+str(file),flush=True)
