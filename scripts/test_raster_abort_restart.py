"""Explicit rig test: manual Grab -> PAT, abort and repeat without rebinding.

Uses the existing ScanImage session and restores powers/logging/volume count.
Run only when the rig is idle. No optical calibration values are written.
"""
import json
import socket
import time
from datetime import datetime
from pathlib import Path

from scipy.io import loadmat
import numpy as np
from matplotlib.figure import Figure


def evaluate(code, timeout=45):
    token = Path(r'C:\temp\mlkey.txt').read_text().strip()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto((token+' '+code).encode(), ('127.0.0.1',5010))
        reply=sock.recv(65535).decode()
    if not reply.startswith('OK '):
        raise RuntimeError(reply)
    return reply[3:].strip()


def event(code):
    token=Path(r'C:\temp\mlkey.txt').read_text().strip()
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.sendto((token+' NOWAIT '+code).encode(),('127.0.0.1',5011))


def main():
    folder=Path(r'V:\temp\raster_scan_calib')/('abort_restart_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir(parents=True)
    evaluate("assert(strcmpi(hSI.acqState,'idle'),'Rig must be idle'); "
             "abortTestOriginal=struct('powers',hSI.hBeams.powers,'logging',hSI.hChannels.loggingEnable,"
             "'volumes',hSI.hStackManager.numVolumes); "
             "abortTestBasis=photoStimVolumeController.timing; "
             "photoStimVolumeController.shutdown(); delete(photoStimVolumeController); "
             "clear photoStimVolumeController; clear PhotoStimVolumeController; "
             "global photoStimVolumeController; photoStimVolumeController=PhotoStimVolumeController(hSI); "
             "hSI.hChannels.loggingEnable=false; hSI.hStackManager.numVolumes=400;")
    rows=[]
    try:
        for cycle in range(4):
            evaluate("photoStimVolumeController.resetVolumeCounter(); abortTestGrabReturned=false;")
            event("hSI.startGrab; abortTestGrabReturned=true;")
            deadline=time.monotonic()+15
            while True:
                ready=evaluate("disp(jsonencode(struct('returned',abortTestGrabReturned,'state',hSI.acqState)));")
                ready=json.loads(ready)
                if ready['returned'] and ready['state']=='grab':break
                if time.monotonic()>deadline:raise RuntimeError('Manual Grab did not start')
                time.sleep(.1)
            text=evaluate("abortTestOptions=struct('scanBasis',abortTestBasis,'pattern','checkerboard',"
                "'checkerSizePixels',103,'lineBlockSize',10,'everyNthVolume',1,"
                "'frameStartOffsetS',0,'aomOpticalDelayS',1e-6,'offGuardS',.01,"
                "'externalArmSource','','simulateExternalTTL',false,'laser1PowerPct',0,'laser2PowerPct',6); "
                "optoRasterCommand('prep',5,abortTestOptions); "
                "abortTestClock=rasterPhaseCorrectedClock('status'); disp(['TEST_CLOCK ' jsonencode(abortTestClock)]);")
            print(f'Cycle {cycle+1}: '+text,flush=True)
            evaluate("optoRasterCommand('arm',1,struct());")
            time.sleep(2)
            evaluate("hSI.abort();")
            path=str(folder/f'cycle_{cycle+1}.mat').replace('\\','/')
            evaluate("frames=capturePhotoStimDisplayFrames(hSI); timing=photoStimVolumeController.timing; "
                     f"save('{path}','frames','timing','abortTestClock','-v7');")
            data=loadmat(path,simplify_cells=True)
            clock=data['abortTestClock']; verification=clock['verification']
            images=[]
            for frame in np.atleast_1d(data['frames']):
                cells=frame['imageData']
                image=cells if isinstance(cells,np.ndarray) and cells.dtype!=object and cells.ndim==2 else cells[0]
                images.append(np.rot90(np.asarray(image,dtype=float),1))
            # Compare the first bright row block: adjacent scan directions
            # must put each checkerboard edge at the same image position.
            image=images[0]
            a=np.median(image[10:90:2],axis=0); b=np.median(image[11:90:2],axis=0)
            a=np.diff(a); b=np.diff(b)
            lags=np.arange(-40,41)
            scores=[np.corrcoef(a[50:450],np.roll(b,int(lag))[50:450])[0,1] for lag in lags]
            lag=int(lags[np.nanargmax(scores)])
            row=dict(cycle=cycle+1,zoom=float(data['timing']['scanZoomFactor']),
                parityShiftPixels=lag,clockReady=bool(clock['ready']),
                rawPhaseNs=verification['rawPhaseS']*1e9,
                startMarginNs=verification['startMarginMinS']*1e9,
                advanceTicks=verification['startClockAdvanceTicks'])
            rows.append(row)
            fig=Figure(figsize=(7,5),layout='constrained'); ax=fig.subplots()
            ax.imshow(image,cmap='gray',vmin=np.percentile(image,5),vmax=np.percentile(image,99))
            ax.set_title(f'Cycle {cycle+1}: zoom {row["zoom"]:g}; parity shift {lag} px\n'
                         f'Raw clock {row["rawPhaseNs"]:.0f} ns; start margin {row["startMarginNs"]:.0f} ns')
            fig.savefig(folder/f'cycle_{cycle+1}.png',dpi=120)
            (folder/'results.json').write_text(json.dumps(rows,indent=2))
            print(json.dumps(row),flush=True)
    finally:
        evaluate("if ~strcmpi(hSI.acqState,'idle'), hSI.abort(); end; photoStimVolumeController.stop(); "
                 "hSI.hBeams.powers=abortTestOriginal.powers; hSI.hChannels.loggingEnable=abortTestOriginal.logging; "
                 "hSI.hStackManager.numVolumes=abortTestOriginal.volumes;")
    print(folder,flush=True)
    assert all(row['clockReady'] and abs(row['parityShiftPixels']) <= 1 for row in rows), 'Restart alignment failed; inspect saved images'


if __name__=='__main__':main()
