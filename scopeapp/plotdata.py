import numpy as np


def peak_indices(voltage, bins_target):
    """Keep original time order, endpoint samples and extrema, including the tail."""
    n = voltage.size
    if n <= 2 * bins_target:
        return slice(None)
    size = (n + bins_target - 1) // bins_target
    end = n - n % size
    bins = voltage[:end].reshape(-1, size)
    starts = np.arange(0, end, size)
    pair = np.sort(np.stack([starts + bins.argmin(axis=1), starts + bins.argmax(axis=1)], axis=1), axis=1)
    tail = voltage[end:]
    extra = sorted([end + tail.argmin(), end + tail.argmax()]) if tail.size else []
    indices = np.r_[0, pair.ravel(), np.asarray(extra, dtype=np.intp), n - 1]
    return indices[np.r_[True, np.diff(indices) > 0]]


def display_data(waves, window_us=None, bins=1536):
    """Sample only for display. Preserve original timestamps and boundary neighbours."""
    if bins < 1:
        raise ValueError("显示分段数必须大于零")
    curves = {}
    for channel, wave in waves.items():
        t, y = wave.time, wave.voltage
        if window_us is not None:
            lo, hi = np.searchsorted(t, np.asarray(window_us) * 1e-6)
            section = slice(max(0, lo - 1), hi + 2)
            t, y = t[section], y[section]
        indices = peak_indices(y, bins)
        curves[channel] = t[indices] * 1e6, y[indices]
    return curves
