from datetime import date, timedelta
import time

import numpy as np
import pytest

from scopeapp.acquisition import Connection, Controller
from scopeapp.models import Measurement, Run, Trigger
from scopeapp.simulator import Simulator
from scopeapp.storage import query_events


@pytest.mark.parametrize("shape", ["pulse", "sine", "exp", "bipolar", "noise"])
def test_wave_shapes_and_trigger_channel(shape):
    scope = Simulator(shape)
    scope.configure(Trigger(3, "FALL", 0.5))
    scope.arm()
    assert not scope.ready()
    scope.force()
    assert scope.ready()
    waves = scope.read_record()
    assert set(waves) == {1, 2, 3, 4}
    assert all(np.isfinite(wave.voltage).all() for wave in waves.values())
    assert waves[3].voltage[0] == 1 and waves[3].voltage[1400] == 0
    assert not scope.ready()


def wait_for(check, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.025)
    raise AssertionError("等待结果超时")


def test_repeat_manual_stop_and_alarm_files(tmp_path):
    seen = []
    ctl = Controller(lambda topic, value: seen.append((topic, value)))
    cfg = Measurement(high=10)
    run = Run(Trigger(4), {1: cfg, 2: Measurement(), 3: Measurement()}, "pulse", tmp_path,
              "both", False, True)
    ctl.send("connect", Connection("sim", "", "", "pulse", 5000, ""))
    try:
        wait_for(lambda: any(topic == "identity" and value for topic, value in seen))
        ctl.send("start", (run, "repeat"))
        one, _, _ = wait_for(ctl.take_latest)
        two, _, _ = wait_for(ctl.take_latest)
        assert one.key != two.key and two.dead_ms is not None
        assert set(two.results) == {1, 2, 3}
        assert two.alarms
        ctl.send("stop")
        wait_for(lambda: seen[-1] == ("status", "停止"))
        ctl.take_latest()
        no_natural_trigger = Run(Trigger(4, level=3), run.channels, "independent",
                                 tmp_path, "none", False, False)
        ctl.send("start", (no_natural_trigger, "manual"))
        three, _, _ = wait_for(ctl.take_latest)
        assert three.acquisition_mode == "manual"
        assert three.dead_ms is None
        ctl.send("save", (three, no_natural_trigger))
    finally:
        ctl.send("close")
        ctl.thread.join(10)
    assert not ctl.thread.is_alive()
    assert not ctl.saved.is_alive()
    today = date.today()
    events = query_events(tmp_path, today.isoformat(), (today + timedelta(days=1)).isoformat())
    assert {one.key, two.key, three.key} <= {event["id"] for event in events}
    folder = tmp_path / two.timestamp[:10] / two.key
    assert all((folder / name).is_file() for name in ("CH1.csv", "CH4.csv", "plot.png", "waveforms.npz"))
    with np.load(folder / "waveforms.npz") as npz:
        assert len(npz.files) == 8
        np.testing.assert_array_equal(npz["ch4_voltage_v"], two.waves[4].voltage)
    assert not (folder / "scope.png").exists()
    manual = tmp_path / three.timestamp[:10] / three.key
    assert (manual / "waveforms.npz").is_file()
    assert (manual / "plot.png").is_file()


def test_repeat_recovers_after_transport_error(tmp_path):
    attempts = []
    states = []

    class BrokenSimulator(Simulator):
        def ready(self):
            raise TimeoutError("模拟连接超时")

    def factory(_):
        device = BrokenSimulator() if not attempts else Simulator()
        attempts.append(device)
        return device

    ctl = Controller(lambda topic, value: states.append((topic, value)), factory=factory)
    run = Run(Trigger(), {2: Measurement()}, "independent", tmp_path, "none", False, False)
    try:
        ctl.send("connect", Connection("sim", "", "", "pulse", 5000, ""))
        wait_for(lambda: any(topic == "identity" and value for topic, value in states))
        ctl.send("start", (run, "repeat"))
        event, _, _ = wait_for(ctl.take_latest)
        assert len(attempts) == 2
        assert event.dead_ms is not None
        assert any("等待重连" in value for topic, value in states if topic == "status")
    finally:
        ctl.send("close")
        ctl.thread.join(8)
    assert not ctl.thread.is_alive()


def test_disk_error_stops_repeat(tmp_path):
    def fail(*_):
        raise OSError("模拟磁盘已满")

    states = []
    ctl = Controller(lambda topic, value: states.append((topic, value)), persist=fail)
    run = Run(Trigger(), {2: Measurement()}, "independent", tmp_path, "none", False, False)
    try:
        ctl.send("connect", Connection("sim", "", "", "pulse", 5000, ""))
        wait_for(lambda: any(topic == "identity" and value for topic, value in states))
        ctl.send("start", (run, "repeat"))
        wait_for(lambda: ("status", "写盘失败，采集已暂停") in states)
        assert not ctl.armed
    finally:
        ctl.send("close")
        ctl.thread.join(8)
    assert not ctl.thread.is_alive()
