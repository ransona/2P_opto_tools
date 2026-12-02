"""Stateful software test of the raster command lifecycle; no DAQ access."""
import math
from copy import deepcopy


class RasterSimulation:
    def __init__(self):
        self.state = dict(simulated=True, prepared=False, armed=False, completed=False,
                          simulatedTTLSent=False, generatedSamples=0, expectedSamples=0,
                          outputMode="stimulation", staticHigh=False, counterRunning=False)
        self.design = None

    def execute(self, action, design=None, duration=1.0, acquiring=False):
        s = self.state
        if action == "capture":
            return dict(pixelsPerLine=512, linesPerFrame=512, framesPerVolume=5,
                        framePeriodS=33264/997950, volumeDurationS=166320/997950, simulated=True)
        if action in ("prep", "stimulate"):
            if s["armed"]:
                raise ValueError("Stimulation is already armed/running; stop it before replacing it")
            if s["outputMode"] != "stimulation":
                raise ValueError("Switch to stimulation output before PREP")
            if design is None:
                raise ValueError("PREP needs a raster design")
            design.validate()
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("Duration must be positive and finite")
            self.design = deepcopy(design)
            effective = design.options()
            self.design.simulate_external_ttl = effective["simulateExternalTTL"]
            self.design.external_arm_source = effective["externalArmSource"]
            s.update(prepared=True, armed=False, completed=False, simulatedTTLSent=False,
                     generatedSamples=0, pattern=design.pattern, stimDurationS=duration,
                     simulateExternalTTL=self.design.simulate_external_ttl,
                     externalArmSource=self.design.external_arm_source,
                     expectedSamples=math.ceil(duration*997950), windowDurationS=duration)
        if action in ("arm", "stimulate"):
            if not s["prepared"] or s["armed"]:
                raise ValueError("PREP is required before ARM; stimulation must not already be armed")
            s["armed"] = True
        elif action == "trigger":
            if not s["armed"] or not self.design.simulate_external_ttl or s["simulatedTTLSent"]:
                raise ValueError("PREP and ARM in Trigger button mode before sending one Trigger")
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
            s.update(prepared=False, armed=False, outputMode=action, staticHigh=action == "imaging")
        if acquiring and s["armed"] and not self.design.external_arm_source and (
                not self.design.simulate_external_ttl or s["simulatedTTLSent"]):
            s.update(generatedSamples=s["expectedSamples"], completed=True, prepared=False, armed=False)
        s["waitingForExternalSequence"] = s["armed"] and (
            self.design.simulate_external_ttl or bool(self.design.external_arm_source))
        return dict(s, action=action)
