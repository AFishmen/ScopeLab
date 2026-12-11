from dataclasses import replace

import numpy as np
import pytest

from scopeapp.integration import measure, pulse_window
from scopeapp.models import Measurement, Trigger, Wave


def wave(t, v):
    return Wave(np.array(t, dtype=float), np.array(v, dtype=float))


def test_boundary_interpolation_and_crossing_on_nonuniform_grid():
    t = [-2, -0.1, 0.2, 0.8, 2.5]
    cfg = Measurement(time_unit="s")
    result = measure(wave(t, t), cfg, (-1, 2))
    assert result["areas_si"] == pytest.approx(
        {"signed": 1.5, "positive": 2, "negative": -0.5, "absolute": 2.5}, abs=1e-14)
    assert result["rms"] == pytest.approx(1, abs=1e-14)
    assert result["peak"] == pytest.approx(2)
    assert result["pp"] == pytest.approx(3)


def test_sign_modes_and_baseline_probe_sensor_units():
    samples = wave([-3, -2, -1, 0, 1, 2], [2, 2, 2, 3, 5, 5])
    cfg = Measurement(baseline="both", baseline_start=-2.5, baseline_end=-1.5,
                      offset=1, probe=10, scale=2, unit="A", time_unit="ms")
    result = measure(samples, cfg, (0.25, 0.75))
    assert result["baseline_v"] == pytest.approx(3)
    assert result["area"] == pytest.approx(1000)
    assert result["area_unit"] == "A·ms"
    changed = measure(samples, replace(cfg, apply_probe=True, mode="positive",
                                       integral_unit="mC"), (0.25, 0.75))
    assert changed["area"] == pytest.approx(10000)
    assert changed["area_unit"] == "mC"


def test_precision_against_sine_integral():
    t = np.linspace(0, 1, 10001)
    w = Wave(t, np.sin(np.pi*t))
    m = measure(w, Measurement(time_unit="s"), (0, 1))
    assert m["area"] == pytest.approx(2/np.pi, rel=9e-9)


def test_rise_and_fall_width():
    t = [-1, 0, 1, 2]
    high = [0, 2, 2, 0]
    assert pulse_window(wave(t, high), Trigger(level=1)) == pytest.approx((-0.5, 1.5))
    assert pulse_window(wave(t, -np.array(high)), Trigger(slope="FALL", level=-1)) == pytest.approx((-0.5, 1.5))


@pytest.mark.parametrize("t,y,window", [
    ([0, 1], [0, 1], (-0.1, 0.9)),
    ([0, 1], [0, 1], (0.7, 0.7)),
    ([0, 0], [1, 2], (0, 1)),
    ([0, 1], [float("nan"), 1], (0, 1)),
])
def test_invalid_window_or_wave(t, y, window):
    with pytest.raises(ValueError):
        measure(wave(t, y), Measurement(), window)
