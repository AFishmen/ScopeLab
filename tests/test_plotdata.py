from types import SimpleNamespace
import numpy as np
from scopeapp.plotdata import display_data


def test_peak_overview_and_zoom():
    y = np.zeros(1000003)
    y[511:513] = [42, -42]
    y[-3] = 15
    t = np.arange(y.size) * 1e-9
    waves = {1: SimpleNamespace(time=t, voltage=y)}
    x, v = display_data(waves)[1]
    assert len(x) <= 3074 and np.all(np.diff(x) > 0)
    assert x[0] == 0 and x[-1] == t[-1] * 1e6
    assert set(v) == {0, 42, -42, 15}
    x, v = display_data(waves, (.5015, .5255))[1]
    np.testing.assert_allclose(x, t[501:528]*1e6)
    np.testing.assert_array_equal(v, y[501:528])
    assert y.size == 1000003 and y[511] == 42
