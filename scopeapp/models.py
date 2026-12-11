from dataclasses import dataclass, field
from pathlib import Path
import numpy as np

CHANNELS = (1, 2, 3, 4)
TIME_UNITS = {"s": 1.0, "ms": 1e3, "μs": 1e6}

@dataclass(frozen=True)
class Identity:
    vendor: str
    model: str
    serial: str
    firmware: str

@dataclass(frozen=True)
class Trigger:
    channel: int = 1
    slope: str = "RISE"
    level: float = 0.5

@dataclass(frozen=True)
class Wave:
    time: np.ndarray
    voltage: np.ndarray
    metadata: dict = field(default_factory=dict)

@dataclass(frozen=True)
class Measurement:
    enabled: bool = True
    start: float = 0
    end: float = 0.0005
    baseline: str = "off"
    baseline_start: float = -0.0004
    baseline_end: float = -0.00005
    offset: float = 0
    probe: float = 1
    apply_probe: bool = False
    scale: float = 1
    unit: str = "V"
    integral_unit: str = ""
    mode: str = "signed"
    alarm_metric: str = "area"
    low: float | None = None
    high: float | None = None
    time_unit: str = "μs"

@dataclass(frozen=True)
class Run:
    trigger: Trigger
    channels: dict[int, Measurement]
    window: str
    root: Path
    waveform_format: str
    screen: bool
    plot: bool

@dataclass
class Event:
    key: str
    timestamp: str
    identity: Identity
    waves: dict[int, Wave]
    results: dict
    alarms: list[str]
    capture_ms: float
    dead_ms: float | None = None
    screen: bytes | None = None
    warnings: list[str] = field(default_factory=list)
    acquisition_mode: str = ""
    completion: str = ""
    compute_ms: float = 0.0
