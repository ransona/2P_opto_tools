# Microscope GUI launch and live verification — 2026-12-02

The opto GUI is configured for machine `ar-lab-si1`, config/path `Raster`, with
Force Simulated Mode off. Its external configuration root is
`C:\Code\opto-raster-configs`. The selected folder is persisted using the
existing per-user ConfigRoot setting.

Before restarting the original MATLAB session, its current ScanImage
configuration was saved as `scanimage_current.cfg` in the external path folder.
The original MDF's ConfigData was copied there, and the raster commissioning
schema/library retained the current -9.95 µs offset, 1 µs AOM delay and 10 ms
guard. The prior source and settings are recorded in `pre_restart_snapshot.json`.

MATLAB R2019b was launched by the opto GUI via its UDP control endpoint on
1816. A second GUI `restart_path` check replaced the old process and returned
to ready with a new MATLAB PID. The new session reports the controller source
under `C:\Code\2P_opto_tools-raster\matlab\raster`, not the original raster
checkout. R2019b's teardown needed the bounded process-exit fallback after
raster tasks were shut down; the replacement launched only after that process
had exited.

Two launcher issues were corrected: Windows' successful launcher exit no
longer aborts readiness polling, and MATLAB exit is queued outside the .NET
receive callback. Restart monitors the exact MATLAB process, avoiding a
second hardware session while the first is alive.

## Live DAQ test

`scripts/test_raster_live_gui.py --run` exercised the running GUI's UDP API and
the physical NI output task. It commanded zero nominal beam power and disabled
TIFF logging temporarily; SI5.7 represents that zero command as its minimum
LUT index, displayed as 0.1%. PMTs were never enabled by the test.

After starting acquisition through the GUI/event endpoint, the test:

1. Captured live scan timing in the raster designer.
2. Used GUI PREP → ARM → TRIGGER for the one-second checkerboard record.
3. Verified hardware-generated samples equalled the expected finite record.
4. Sent a named UDP request for `alternating_stripes`, 0.25 seconds, with
   external triggering disabled.
5. Verified completion, sample count, pattern selection, cleared external
   terminal and record duration within one resonant tick of the request.
6. Stopped the acquisition and restored beam powers `[30 3]`, logging disabled,
   3000 acquisition volumes, and the prior logging path/stem. ScanImage was idle.

The test was repeated after the acquisition-readiness fix, which waits for
`startGrab` to finish initialization and for an aligned volume-clock edge
before reporting acquisition ready. Detailed records are saved locally under
`.test-output/live_gui_playback.json` and `.test-output/gui_restart.json`.

The user allowed the Python firewall prompt for lab-network access. The GUI
and path/raster listeners bind to all interfaces on 1816, 1813 and 8888;
MATLAB's authenticated workspace/event endpoints remain loopback-only on
5010/5011. The microscope address is `158.109.214.227`.

This verifies actual DAQ sample generation and the internally generated
hardware trigger. It does not independently measure optical output, spatial
alignment or a physical external input cable. The existing bvGUI opto_2p
feature remains unchanged.
