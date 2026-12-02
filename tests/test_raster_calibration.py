"""Known-delay TIFFs exercise the Python calibration fit and scan parity."""
import numpy as np
import pytest
import tifffile

from opto_schema_gui.scanimage_control import ScanImageControlWidget


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("drift_pixels", [0, 1])
@pytest.mark.parametrize("intensity", [20, 1000])
def test_known_bar_delay(tmp_path, reverse, drift_pixels, intensity):
    width, height = 512, 512
    path = tmp_path / "calibration.tif"
    with tifffile.TiffWriter(path) as writer:
        for frame in range(1, 21):
            image = np.random.default_rng(frame).normal(0, 3, (height, width))
            # Opposite displacement on alternating lines represents the
            # same physical delay in forward/reverse sweep directions.
            for row in range(height):
                backward = reverse ^ (row % 2 == 1)
                shift = 20 + (frame - 1) * drift_pixels
                center = 256 + (-shift if backward else shift)
                image[row, center - 50:center + 50] += intensity
            writer.write(image, description=f"frameNumberAcquisition = {frame}", metadata=None)
    timing = dict(bidirectional=True, mroiEnable=False, pixelsPerLine=width,
                  linesPerFrame=height, framesPerVolume=5, sampleRateAcq=1e7,
                  acquisitionMask=[1] * width, reverseLineRead=reverse)
    fit = ScanImageControlWidget._measure_raster_center_strip_python(str(path), 1, 20, 1, timing)
    expected_delay = (20 + 9.5 * drift_pixels) / 1e7
    assert fit["firstLineCenterDelayS"] == pytest.approx(expected_delay, abs=3e-8)
    assert fit["offsetDeltaS"] == pytest.approx(-expected_delay, abs=3e-8)
    assert fit["lineDeltaS"] == pytest.approx(0, abs=1e-12)
    assert fit["frameDeltaS"] == pytest.approx(0, abs=1e-12)
    assert fit["averagedVolumes"] == 4
    assert fit["activeSlots"] == [1, 2, 3, 4, 5]
    assert fit["fitPlane"] == 0
    assert fit["fitFrames"] == list(range(1, 21))
