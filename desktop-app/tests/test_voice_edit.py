from array import array
import pytest
from voice_edit import normalize, trim_silence


def test_trim_edges_retains_internal_silence_and_cushion():
    data = array('h', [0] * 8 + [1000] + [0] * 6 + [-1000] + [0] * 8)
    assert trim_silence(data, threshold=500, keep_samples=2) == array('h', [0, 0, 1000] + [0] * 6 + [-1000, 0, 0])
    assert not trim_silence([0, 0])
    with pytest.raises(ValueError):
        trim_silence(data, threshold=-1)


def test_normalization_caps_gain_and_saturation():
    assert normalize([0, 0]) == array('h', [0, 0])
    assert normalize([100, -100], max_gain=2) == array('h', [200, -200])
    assert all(-32768 <= value <= 32767 for value in normalize([32767, -32768]))
