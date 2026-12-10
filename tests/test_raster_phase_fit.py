import numpy as np
import pytest
from opto_schema_gui.raster_phase_fit import fit_scanimage_phase


def internal():
    return dict(zooms=[1, 2, 3, 4], phaseS=[-1e-6, -2e-6, -100e-6, -4e-6],
                recorded=[True, True, False, True], sampleRateHz=80e6)


def test_fit_uses_only_recorded_phase_entries_and_extrapolates():
    result = fit_scanimage_phase(internal(), 1, 4, 6, 8)
    assert result["sourceZooms"] == [1, 2, 4]
    assert result["zooms"] == [6, 7, 8]
    np.testing.assert_allclose(result["phaseS"], [-6e-6, -7e-6, -8e-6])
    assert result["expected"] == internal()


@pytest.mark.parametrize("ranges", [(3, 3, 6, 8), (2, 1, 6, 8), (1, 4, 8, 6), (8, 9, 6, 8)])
def test_fit_rejects_bad_ranges_or_insufficient_recorded_data(ranges):
    with pytest.raises(ValueError):
        fit_scanimage_phase(internal(), *ranges)
