"""Stateful software test of the raster command lifecycle; no DAQ access."""

import math
from copy import deepcopy
from .raster_schema import validate_scan_binding


class RasterSimulation:
    def __init__(self):
        self.state = dict(
            simulated=True,
            prepared=False,
            armed=False,
            completed=False,
            simulatedTTLSent=False,
            generatedSamples=0,
            expectedSamples=0,
            outputMode="stimulation",
            staticHigh=False,
            counterRunning=False,
            outputDevice="PXI1Slot4",
            outputChannel="port0/line7",
            counterDevice="PXI1Slot4",
            counterID=0,
            monitorCounterID=1,
            armGateCounterID=2,
            counterOutput="/PXI1Slot4/Ctr0InternalOutput",
            frameClockTerminal="/PXI1Slot3/PXI_Trig1",
            volumePulseTerminal="/PXI1Slot4/PFI11",
            sampleClockSource="/PXI1Slot4/PXI_Trig6",
        )
        self.design = None
        self.scan_config = dict(
            pixelsPerLine=512,
            linesPerFrame=512,
            framesPerVolume=5,
            framePeriodS=33264 / 997950,
            volumeDurationS=166320 / 997950,
            simulated=True,
            configFile="simulated_scan.cfg",
            configFileHash="simulated",
            mroiEnable=False,
            bidirectional=True,
            reverseLineRead=False,
            fillFractionSpatial=0.9,
            linePhase=0,
            scanZoomFactor=1,
            scanRotation=0,
            scanAngleMultiplierFast=1,
            scanAngleMultiplierSlow=1,
            scanAngleShiftFast=0,
            scanAngleShiftSlow=0,
            planeZOffsets=[0, 10, 20, 30, 40],
            numDiscardFlybackFrames=0,
        )

    def execute(self, action, design=None, duration=1.0, acquiring=False):
        s = self.state
        if action == "capture":
            return deepcopy(self.scan_config)
        if action in ("prep", "stimulate"):
            if s["armed"]:
                raise ValueError(
                    "Stimulation is already armed/running; stop it before replacing it"
                )
            if s["outputMode"] != "stimulation":
                raise ValueError("Switch to stimulation output before PREP")
            if design is None:
                raise ValueError("PREP needs a raster design")
            design.validate()
            validate_scan_binding(design.scan, self.scan_config)
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("Duration must be positive and finite")
            self.design = deepcopy(design)
            effective = design.options()
            self.design.simulate_external_ttl = effective["simulateExternalTTL"]
            self.design.external_arm_source = effective["externalArmSource"]
            s.update(
                prepared=True,
                armed=False,
                completed=False,
                simulatedTTLSent=False,
                generatedSamples=0,
                pattern=design.pattern,
                stimDurationS=duration,
                simulateExternalTTL=self.design.simulate_external_ttl,
                externalArmSource=self.design.external_arm_source,
                expectedSamples=math.ceil(duration * 997950),
                windowDurationS=duration,
            )
        if action in ("arm", "stimulate"):
            if not s["prepared"] or s["armed"]:
                raise ValueError(
                    "PREP is required before ARM; stimulation must not already be armed"
                )
            validate_scan_binding(self.design.scan, self.scan_config)
            s["armed"] = True
        elif action == "trigger":
            if (
                not s["armed"]
                or not self.design.simulate_external_ttl
                or s["simulatedTTLSent"]
            ):
                raise ValueError(
                    "PREP and ARM in Trigger button mode before sending one Trigger"
                )
            validate_scan_binding(self.design.scan, self.scan_config)
            s["simulatedTTLSent"] = True
        elif action in ("stop", "shutdown"):
            s.update(prepared=False, armed=False)
            if action == "shutdown":
                s["counterRunning"] = False
        elif action == "reset":
            if acquiring or s["armed"]:
                raise ValueError("Reset the counter while idle, before ARM")
            s["counterRunning"] = True
        elif action in ("imaging", "stimulation"):
            s.update(
                prepared=False,
                armed=False,
                outputMode=action,
                staticHigh=action == "imaging",
            )
        if (
            acquiring
            and s["armed"]
            and not self.design.external_arm_source
            and (not self.design.simulate_external_ttl or s["simulatedTTLSent"])
        ):
            s.update(
                generatedSamples=s["expectedSamples"],
                completed=True,
                prepared=False,
                armed=False,
            )
        s["waitingForExternalSequence"] = s["armed"] and (
            self.design.simulate_external_ttl or bool(self.design.external_arm_source)
        )
        return dict(s, action=action)
