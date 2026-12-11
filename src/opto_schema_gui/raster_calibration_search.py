"""Quantized strip candidates and confirmation decisions, without rig I/O."""
import math
import numpy as np


def bar_center(profile):
    smooth = np.convolve(np.pad(profile, (3, 3), mode='edge'), np.ones(7) / 7, mode='valid')
    level = np.median(smooth) + (np.max(smooth) - np.median(smooth)) / 2
    left = right = int(np.argmax(smooth))
    while left > 0 and smooth[left - 1] > level:
        left -= 1
    while right < len(smooth) - 1 and smooth[right + 1] > level:
        right += 1
    lo, hi = left + .5, right + .5
    if left > 0 and smooth[left] != smooth[left - 1]:
        lo = left - .5 + (level - smooth[left - 1]) / (smooth[left] - smooth[left - 1])
    if right < len(smooth) - 1 and smooth[right] != smooth[right + 1]:
        hi = right + .5 + (smooth[right] - level) / (smooth[right] - smooth[right + 1])
    return (lo + hi) / 2


def parity_metrics(image, pixel_edges):
    odd = bar_center(np.median(image[0::2], axis=0))
    even = bar_center(np.median(image[1::2], axis=0))
    times = np.interp([odd, even], np.arange(len(pixel_edges)), pixel_edges)
    return dict(oddLineCenterPixels=float(odd), evenLineCenterPixels=float(even),
                lineSeparationS=float(abs(times[0] - times[1])))


def validate_capture_context(baseline, current):
    for key in ('scanZoomFactor', 'linePhase', 'pixelsPerLine', 'linesPerFrame',
                'framesPerVolume', 'configFileHash', 'scanRotation',
                'scanAngleMultiplierFast', 'scanAngleMultiplierSlow',
                'scanAngleShiftFast', 'scanAngleShiftSlow', 'planeZOffsets',
                'numDiscardFlybackFrames'):
        if baseline.get(key) != current.get(key):
            raise ValueError(f'ScanImage {key} changed during the zoom search; previous offset retained')


def strip_edge_ticks(scan, offset):
    """Match compose-then-round MATLAB edges for the 100-pixel centre strip.

    Integer line/frame starts repeat these two parity edge pairs. Comparing
    these pairs therefore distinguishes complete all-plane strip waveforms.
    """
    rate = float(scan['resonantTimebaseRateHz'])
    edges = np.r_[0., np.cumsum(scan['acquisitionMask'])] / float(scan['sampleRateAcq']) * rate
    width = int(scan['pixelsPerLine'])
    first, end = (width - 100) // 2, (width - 100) // 2 + 100
    if first < 0:
        raise ValueError('Calibration needs at least 100 pixels per line')
    forward = edges[[first, end]]
    backward = edges[-1] - edges[[width - first, width - end]]
    reverse = bool(scan.get('reverseLineRead', False))
    if not scan.get('bidirectional', True):
        backward = forward
    elif reverse:
        forward, backward = backward, forward
    shift = (float(scan['triggerHoldOff']) / float(scan['stateMachineLoopRate'])
             + offset - float(scan.get('aomOpticalDelayS', 1e-6))) * rate
    values = np.r_[forward, backward] + shift
    return tuple((np.sign(values) * np.floor(abs(values) + .5)).astype(int))


def candidate_offsets(scan, baseline, prediction, limit=4):
    rate = float(scan['resonantTimebaseRateHz'])
    low, high = prediction - 1 / rate, prediction + 1 / rate
    # Discontinuities of round(base + offset*rate) define distinct waveforms.
    # Obtain continuous bases, avoiding any rounding of the source timing.
    edges = np.r_[0., np.cumsum(scan['acquisitionMask'])] / float(scan['sampleRateAcq']) * rate
    width = int(scan['pixelsPerLine']); first = (width - 100) // 2; end = first + 100
    bases = [edges[first], edges[end]]
    if scan.get('bidirectional', True):
        bases += [edges[-1] - edges[width - first], edges[-1] - edges[width - end]]
    shift = (float(scan['triggerHoldOff']) / float(scan['stateMachineLoopRate'])
             - float(scan.get('aomOpticalDelayS', 1e-6))) * rate
    bounds = [low, high]
    for base in bases:
        base += shift
        for k in range(math.floor(base + low * rate) - 1, math.ceil(base + high * rate) + 1):
            value = (k + .5 - base) / rate
            if low < value < high:
                bounds.append(value)
    bounds = sorted(set(bounds))
    choices = [prediction] + [(a + b) / 2 for a, b in zip(bounds, bounds[1:]) if b - a > 1e-15]
    seen = {strip_edge_ticks(scan, baseline)}; selected = []
    for offset in sorted(choices, key=lambda x: abs(x - prediction)):
        signature = strip_edge_ticks(scan, offset)
        if signature not in seen:
            selected.append(float(offset)); seen.add(signature)
        if len(selected) == limit:
            break
    return selected


def confirmation_decision(baselines, candidates, floor_s):
    """Require improvement beyond repeatability and no worse parity alignment."""
    for r in baselines + candidates:
        if not all(math.isfinite(r['fit'][key]) for key in ('firstLineCenterDelayS', 'lineSeparationS')):
            raise ValueError('Nonfinite confirmation measurement; previous offset retained')
    errors = lambda records: [abs(r['fit']['firstLineCenterDelayS']) for r in records]
    parity = lambda records: [r['fit']['lineSeparationS'] for r in records]
    b, c, bp, cp = errors(baselines), errors(candidates), parity(baselines), parity(candidates)
    spread = lambda records: np.ptp([r['fit']['firstLineCenterDelayS'] for r in records])
    tolerance = float(max(floor_s, spread(baselines), spread(candidates)))
    parity_tolerance = max(floor_s, max(bp) - min(bp), max(cp) - min(cp))
    if min(b) - max(c) <= tolerance:
        return False, 'No repeatable centring improvement', tolerance
    if max(cp) > min(bp) + parity_tolerance:
        return False, 'Alternating-line alignment worsened', tolerance
    return True, 'Repeatable centring improvement; line alignment preserved', tolerance


def search_zoom(acquire, persist, progress):
    """Every acquire is temporary. Persist is called only after confirmation."""
    baseline = acquire(None, 'baseline')
    fit, scan = baseline['fit'], baseline['scan']
    original = fit['appliedOffsetS']
    record = dict(zoom=scan['scanZoomFactor'], outcome='Previous retained',
                  selectedOffsetS=original, baseline=baseline, trials=[])
    progress(record)  # Make the baseline/report available even after a later failure.
    options = candidate_offsets(scan, original, fit['netOffsetS'])
    for index, offset in enumerate(options, 1):
        trial = acquire(offset, f'candidate {index}/{len(options)}')
        record['trials'].append(trial)
        progress(record)
    baseline_repeat = acquire(original, 'baseline repeat')
    record['baselineRepeat'] = baseline_repeat
    floor_s = 1 / float(scan['sampleRateAcq'])
    eligible = [r for r in record['trials']
                if r['fit']['lineSeparationS'] <= max(fit['lineSeparationS'], baseline_repeat['fit']['lineSeparationS']) + floor_s]
    best = min(eligible, key=lambda r: abs(r['fit']['firstLineCenterDelayS']), default=baseline)
    if best is baseline or abs(best['fit']['firstLineCenterDelayS']) >= abs(fit['firstLineCenterDelayS']):
        record.update(reason='No better candidate; original offset retained', selected=baseline_repeat)
    else:
        repeat = acquire(best['fit']['appliedOffsetS'], 'candidate confirmation')
        record['candidateConfirmation'] = repeat
        accepted, reason, tolerance = confirmation_decision([baseline, baseline_repeat], [best, repeat], floor_s)
        record.update(reason=reason, repeatabilityToleranceS=tolerance,
                      selected=repeat if accepted else baseline_repeat)
        if accepted:
            persist(best['fit']['appliedOffsetS'])
            record.update(outcome='Improved', selectedOffsetS=best['fit']['appliedOffsetS'])
    progress(record)
    return record
