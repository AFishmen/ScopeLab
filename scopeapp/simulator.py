import time
import numpy as np
from .models import CHANNELS, Identity, Wave


class Simulator:
    identity = Identity("Tektronix（模拟）", "DPO4104B-SIM", "SIM0001", "1.0")
    status = "空闲"

    def __init__(self, shape="pulse", seed=4104):
        self.shape = shape
        self.rng = np.random.default_rng(seed)
        self.trigger = None
        self.armed = None
        self.forced = False
        self.sequence = 0
        self.complete = False

    def configure(self, trigger):
        self.trigger = trigger

    def arm(self):
        self.armed = time.monotonic()
        self.forced = self.complete = False
        self.status = "等待触发"

    def force(self):
        self.forced = self.armed is not None

    def ready(self):
        if self.armed is None:
            return False
        if self.forced or (0 < self.trigger.level <= 1 and time.monotonic() - self.armed >= 0.22):
            self.status = "已触发"
            self.complete = True
        return self.complete

    def read_record(self):
        if not self.complete:
            raise RuntimeError("没有可读取的冻结记录")
        self.armed = None
        self.complete = False
        self.sequence += 1
        t = np.arange(-1000, 3001, dtype=float) * 1e-6
        positive = t >= 0
        gate = ((t >= 0) & (t < 0.0005)).astype(float)
        envelope = np.exp(-np.maximum(t, 0) / 0.0002) * positive
        shapes = {
            "pulse": gate, "sine": np.sin(2*np.pi*2000*t),
            "exp": envelope, "bipolar": gate - ((t >= 0.0005) & (t < 0.001)).astype(float),
            "noise": gate + self.rng.normal(0, 0.035, t.size),
        }
        signals = {}
        for channel in CHANNELS:
            volts = 0.025 * channel + 0.35 * channel * shapes[self.shape]
            if channel == self.trigger.channel:
                volts = gate if self.trigger.slope == "RISE" else 1 - gate
            signals[channel] = Wave(t, volts, {"sample_rate_hz": 1e6, "record_length": t.size})
        return signals

    def screenshot(self):
        return None

    def stop(self):
        self.armed = None
        self.complete = False
        self.status = "停止"

    def close(self):
        self.stop()

    def autoscale(self):
        pass
