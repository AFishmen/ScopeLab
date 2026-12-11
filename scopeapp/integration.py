import numpy as np
from scipy.integrate import trapezoid
from .models import TIME_UNITS, Wave, Measurement


def section(t, y, start, end):
    """Interpolate the two boundaries of a fully recorded interval."""
    tol = max(abs(t[0]), abs(t[-1]), abs(start), abs(end)) * 1e-12
    if start >= end or start < t[0] - tol or end > t[-1] + tol:
        raise ValueError("窗口无效或超出记录范围")
    start, end = max(start, t[0]), min(end, t[-1])
    if start >= end:
        raise ValueError("窗口没有可积分的宽度")
    left = np.searchsorted(t, start, side="right")
    right = np.searchsorted(t, end)
    bounds = np.interp([start, end], t, y)
    return np.r_[start, t[left:right], end], np.r_[bounds[0], y[left:right], bounds[1]]


def crossing_times(t, y, level, rising):
    left, right = y[:-1], y[1:]
    mask = (left < level) & (right >= level) if rising else (left > level) & (right <= level)
    return t[:-1][mask] + np.diff(t)[mask] * (level - left[mask]) / (right[mask] - left[mask])


def pulse_window(wave, trigger):
    t, y = wave.time, wave.voltage
    rising = trigger.slope == "RISE"
    entries = crossing_times(t, y, trigger.level, rising)
    if not entries.size:
        raise ValueError("触发通道在记录内没有所选边沿")
    start = float(entries[np.argmin(np.abs(entries))])
    exits = crossing_times(t, y, trigger.level, not rising)
    following = exits[exits > start]
    if not following.size:
        raise ValueError("触发通道未记录到脉冲的结束边沿")
    return start, float(following[0])


def measure(wave: Wave, cfg: Measurement, window):
    t, y = wave.time, wave.voltage
    if (t.ndim != 1 or t.shape != y.shape or t.size < 2
            or not np.isfinite(t).all() or not np.isfinite(y).all() or np.any(np.diff(t) <= 0)):
        raise ValueError("波形含非有限数值或时间轴无效")
    baseline = 0.0
    if cfg.baseline in ("auto", "both"):
        if cfg.baseline_end > 0:
            raise ValueError("基线窗口必须在触发之前")
        bt, by = section(t, y, cfg.baseline_start, cfg.baseline_end)
        baseline = float(trapezoid(by, bt) / (bt[-1] - bt[0]))
    if cfg.baseline in ("manual", "both"):
        baseline += cfg.offset
    x, v = section(t, y, *window)
    v = (v - baseline) * cfg.scale * (cfg.probe if cfg.apply_probe else 1)
    if not np.isfinite(v).all():
        raise ValueError("转换后数值超出范围")
    dt = np.diff(x)
    a, b = v[:-1], v[1:]
    signed = float(trapezoid(v, x))
    # For a linear segment crossing zero, the positive portion is a triangle.
    crossing = (a < 0) & (b > 0) | (a > 0) & (b < 0)
    pos = (np.maximum(a, 0) + np.maximum(b, 0)) * 0.5
    pos[crossing] *= np.maximum(a[crossing], b[crossing]) / np.abs(b[crossing] - a[crossing])
    positive = float(np.dot(pos, dt))
    # Compute negative independently to preserve small areas on asymmetric pulses.
    neg = (np.maximum(-a, 0) + np.maximum(-b, 0)) * 0.5
    neg[crossing] *= -np.minimum(a[crossing], b[crossing]) / np.abs(b[crossing] - a[crossing])
    negative = -float(np.dot(neg, dt))
    areas = dict(signed=signed, absolute=positive - negative, positive=positive, negative=negative)
    peak_index = int(np.argmax(np.abs(v)))
    result = dict(
        area=areas[cfg.mode] * TIME_UNITS[cfg.time_unit], areas_si=areas,
        peak=float(v[peak_index]), peak_abs=float(abs(v[peak_index])),
        max=float(np.max(v)), min=float(np.min(v)), pp=float(np.ptp(v)),
        rms=float(np.sqrt(np.dot(dt, (a*a + a*b + b*b) / 3) / (x[-1] - x[0]))),
        baseline_v=baseline, unit=cfg.unit, time_unit=cfg.time_unit, mode=cfg.mode,
        area_unit=cfg.integral_unit or f"{cfg.unit}·{cfg.time_unit}",
        start_s=float(x[0]), end_s=float(x[-1]),
    )
    if any(not np.isfinite(result[key]) for key in ("area", "peak", "pp", "rms")):
        raise ValueError("测量结果超出数值范围")
    return result
