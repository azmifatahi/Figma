"""Offline, non-destructive PCM16 clip editing for the isolated voice feature."""
from array import array
from voice_engine import levels


def trim_silence(samples, *, threshold=500, keep_samples=2400):
    """Trim only the edges, preserving a short cushion and all internal pauses."""
    if not 0 <= threshold <= 32767 or keep_samples < 0:
        raise ValueError('Invalid trim settings')
    data = array('h', samples)
    start = next((i for i, value in enumerate(data) if abs(value) > threshold), None)
    if start is None:
        return array('h')
    end = next(i for i in range(len(data) - 1, -1, -1) if abs(data[i]) > threshold)
    return data[max(0, start - keep_samples):min(len(data), end + 1 + keep_samples)]


def normalize(samples, *, target_peak=0.85, max_gain=3.0):
    """Apply capped linear peak normalization; preserve silence without clipping."""
    if not 0 < target_peak <= 1 or not 1 <= max_gain <= 20:
        raise ValueError('Invalid normalization settings')
    data = array('h', samples)
    peak, _ = levels(data)
    if peak == 0:
        return data
    gain = min(max_gain, target_peak / peak)
    return array('h', (max(-32768, min(32767, round(sample * gain))) for sample in data))
