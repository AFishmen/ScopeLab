from datetime import date, timedelta
import time

import numpy as np

from scopeapp.acquisition import Connection, Controller
from scopeapp.models import Measurement, Run, Trigger, Wave
from scopeapp.performance import RatePolicy
from scopeapp.plotdata import display_data
from scopeapp.storage import query_events


def test_rate_hysteresis_disable_and_bounds():
    policy = RatePolicy(60)
    assert policy.bins(900, 2) > policy.bins(900, 1)
    assert policy.bins(10000, 1) == 4096
    policy.observe(95)
    assert policy.limit == 60
    policy.observe(85)
    assert policy.limit == 30
    assert policy.bins(1024, 1) == 768
    policy.observe(99)
    assert policy.limit == 15
    for value in (75, 60, 68, 71, 69, 65):
        policy.observe(value)
        assert policy.limit == 15
    policy.observe(70)
    assert policy.limit == 60
    policy.target = 1
    policy.observe(99)
    policy.observe(99)
    assert policy.limit == 1
    policy.automatic = False
    policy.observe(100)
    assert policy.level == 0


def test_bins_preserve_extremes_per_channel_and_adjacent_zoom_points():
    waves = {}
    for ch in range(1, 5):
        t = np.arange(100_031 + ch)*1e-9 + ch*1e-7
        y = np.zeros_like(t)
        y[111:113] = [ch, -ch]
        y[-4] = 0.5
        waves[ch] = Wave(t, y)
    for bins in (128, 256, 1536, 4096):
        for ch, (x, v) in display_data(waves, bins=bins).items():
            assert len(x) <= 2 * bins + 2
            assert set(v) == {-ch, ch, .5, 0.}
            assert np.all(np.diff(x) > 0)
            assert x[v == ch][0] == waves[ch].time[111]*1e6
    for ch, (x, v) in display_data(waves, (.5002, .5141), 128).items():
        assert len(v) == 17
        assert x[0] < .5002 < x[1] and x[-1] > .5141


def test_all_results_persist_even_without_display_consumer(tmp_path):
    from scopeapp.simulator import Simulator

    class Fast(Simulator):
        def ready(self):
            self.force()
            return super().ready()

    ctl = Controller(lambda *_: None, factory=lambda _: Fast())
    run = Run(Trigger(), {i: Measurement() for i in (2, 3, 4)}, "independent",
              tmp_path, "npz", False, False)
    try:
        ctl.send("connect", Connection("sim", "", "", "pulse", 5000, ""))
        ctl.send("start", (run, "repeat"))
        end = time.monotonic() + 5
        while ctl.published < 12 and time.monotonic() < end:
            time.sleep(.005)
    finally:
        ctl.send("close")
        ctl.thread.join(8)
    assert not ctl.thread.is_alive() and not ctl.saved.is_alive()
    event, _, number = ctl.take_latest()
    assert number == ctl.count >= 12
    assert ctl.take_latest() is None
    d = date.today()
    rows = query_events(tmp_path, str(d-timedelta(days=1)), str(d+timedelta(days=1)))
    assert len(rows) == number and event.key == rows[0]["id"]
    for row in rows:
        assert len(row["results"]) == 3 and row["compute_ms"] > 0 and row["capture_ms"] > 0
        folder = tmp_path / row["timestamp"][:10] / row["id"]
        with np.load(folder / "waveforms.npz") as data:
            for ch in (1, 2, 3, 4):
                np.testing.assert_array_equal(data[f"ch{ch}_voltage_v"], event.waves[ch].voltage)
