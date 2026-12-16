"""Explicit idle-rig test of the startup handshake used by bvGUI.

Runs electrical calibration only, with lasers at zero and acquisition logging
disabled. Restores powers, logging and volume count even after a failure.
Does not emit a visual stimulus, trial trigger or stimulation waveform.
"""
import json
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from opto_schema_gui.workspace_udp import UdpWorkspace


def main():
    workspace=UdpWorkspace(SimpleNamespace(workspace_token_file=r'C:\temp\mlkey.txt',
        workspace_port=5010, workspace_event_port=5011, raster_enabled=True,
        command_timeout_s=60))
    workspace.eval("assert(strcmpi(hSI.acqState,'idle'),'Rig must be idle'); "
        "assert(~photoStimVolumeController.armed,'Stimulation must be stopped'); "
        "startupTestOriginal=struct('powers',hSI.hBeams.powers,'logging',hSI.hChannels.loggingEnable,"
        "'volumes',hSI.hStackManager.numVolumes); "
        "hSI.hBeams.powers=zeros(size(hSI.hBeams.powers)); "
        "hSI.hChannels.loggingEnable=false; hSI.hStackManager.numVolumes=400;")
    folder=Path(r'V:\temp\raster_scan_calib')/('startup_retry_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
    rows=[]
    diagnostics=[]
    real_eval=workspace.eval
    def traced_eval(code,timeout_s=30):
        lines=real_eval(code,timeout_s)
        for line in lines:
            if line.startswith(('START_MARGIN','START_LATENCY')):
                diagnostics.append(line)
                print(line,flush=True)
        return lines
    workspace.eval=traced_eval
    try:
        folder.mkdir(parents=True)
        for cycle in range(1,7):
            messages=[]
            diagnostics=[]
            started=time.monotonic()
            def feedback(message):
                messages.append(dict(elapsedS=time.monotonic()-started,message=message))
                print(f'Cycle {cycle}: {message}',flush=True)
            try:
                workspace.queue_grab(status_callback=feedback)
                returned=time.monotonic()-started
                lines=workspace.eval("st=rasterPhaseCorrectedClock('status'); v=st.verification; "
                    "disp(['TEST_STARTUP ' jsonencode(struct('state',hSI.acqState,'ready',st.ready,"
                    "'armed',photoStimVolumeController.armed,'attempts',v.startMarginMeasurementAttempts,"
                    "'minNs',v.startMarginMinS*1e9,'maxNs',v.startMarginMaxS*1e9,"
                    "'periodNs',1e9/(hSI.hScan2D.scannerFrequency*hSI.hScan2D.resonantTimebaseTicksPerPeriod),"
                    "'clockErrorNs',v.errorS*1e9,'advanceTicks',v.startClockAdvanceTicks))]);")
                state=json.loads(next(line[len('TEST_STARTUP '):] for line in lines if line.startswith('TEST_STARTUP ')))
                assert state['ready'] and state['state']=='grab' and not state['armed']
                assert state['minNs']>200 and state['maxNs']<state['periodNs']-200
                assert abs(state['clockErrorNs'])<=20.001
                assert messages[-1]['message'].endswith('READY allowed')
                rows.append(dict(cycle=cycle,status='passed',returnElapsedS=returned,**state,messages=messages,diagnostics=diagnostics))
                print(json.dumps({key:value for key,value in rows[-1].items() if key not in ('messages','diagnostics')}),flush=True)
            except Exception as exc:
                rows.append(dict(cycle=cycle,status='failed',error=str(exc),messages=messages))
                raise
            finally:
                workspace.eval("if ~strcmpi(hSI.acqState,'idle'), hSI.abort(); end; photoStimVolumeController.stop();")
                (folder/'results.json').write_text(json.dumps(rows,indent=2))
    finally:
        workspace.eval("if ~strcmpi(hSI.acqState,'idle'), hSI.abort(); end; photoStimVolumeController.stop(); "
            "hSI.hBeams.powers=startupTestOriginal.powers; hSI.hChannels.loggingEnable=startupTestOriginal.logging; "
            "hSI.hStackManager.numVolumes=startupTestOriginal.volumes;")
    print(str(folder),flush=True)


if __name__=='__main__':main()
