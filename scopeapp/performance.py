"""Display-only rate policy and non-blocking, single-flight frame preparation."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging
import math
import time

from PySide6 import QtCore as C, QtGui as G

from .plotdata import display_data


@dataclass
class RatePolicy:
    target: int = 30
    automatic: bool = True
    level: int = 0
    hot: int = 0
    cool: int = 0

    @property
    def limit(self):
        return max(1, self.target // (1 << self.level))

    def bins(self, width, pixel_ratio):
        # Quantize to avoid resampling for every pixel of a resize or axis label change.
        pixels = max(1, width) * max(1, pixel_ratio)
        normal = max(256, min(4096, round(pixels / 64) * 64))
        return max(128, int(normal * (1., .75, .5)[self.level]))

    def observe(self, cpu):
        """One system CPU reading per second, with hysteresis on both transitions."""
        if not self.automatic or cpu is None:
            self.level = self.hot = self.cool = 0
            return
        self.hot = self.hot + 1 if cpu >= 85 else 0
        self.cool = self.cool + 1 if cpu <= 70 else 0
        if self.hot >= 2:
            self.level = max(self.level, 2 if cpu >= 95 else 1)
        elif self.cool >= 3:
            self.level = self.hot = self.cool = 0


@dataclass(frozen=True)
class View:
    window_us: tuple | None
    bins: int


def prepare(event, view, need_screen):
    curves = display_data(event.waves, view.window_us, view.bins)
    image = None
    if need_screen and event.screen:
        image = G.QImage.fromData(event.screen, "PNG")
    return curves, image


class FrameScheduler(C.QObject):
    """One timer, one in-flight task, one latest slot in Controller. No frame queue."""
    completed = C.Signal(object)

    def __init__(self, parent, source, view, render, report):
        super().__init__(parent)
        self.source, self.view, self.render, self.report = source, view, render, report
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scope-view")
        self.timer = C.QTimer(self)
        self.timer.setTimerType(C.Qt.TimerType.PreciseTimer)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._begin)
        self.completed.connect(self._finish, C.Qt.ConnectionType.QueuedConnection)
        self.current = self.prepared = None
        self.busy = self.dirty = self.closed = False
        self.last_present = -math.inf
        self.fps = 30

    def set_rate(self, fps):
        self.fps = max(1, fps)
        if self.timer.isActive():
            self.timer.stop()
            self.request()

    def request(self, *_):
        if self.closed:
            return
        self.dirty = True
        if self.busy or self.timer.isActive():
            return
        remaining = self.last_present + 1 / self.fps - time.perf_counter()
        self.timer.start(math.ceil(max(0., remaining) * 1000))

    def _begin(self):
        self.dirty = False
        latest = self.source()
        if latest is not None:
            self.current = latest
        if self.current is None:
            return
        view = self.view()
        event, _, seq = self.current
        if self.prepared == (seq, view):
            return
        self.busy = True
        self.requested = view
        need_screen = not self.prepared or self.prepared[0] != seq
        future = self.pool.submit(prepare, event, view, need_screen)
        future.add_done_callback(self._done)

    def _done(self, future):
        if not self.closed:
            self.completed.emit(future)

    def _finish(self, future):
        if self.closed:
            return
        self.busy = False
        try:
            curves, image = future.result()
            # A zoom/resize may supersede this slice while the worker is running.
            if self.requested != self.view():
                self.dirty = True
            else:
                event, run, seq = self.current
                self.render(event, run, seq, curves, image)
                self.prepared = (seq, self.requested)
                self.last_present = time.perf_counter()
        except Exception as exc:
            logging.getLogger("scopeapp").exception("显示波形失败")
            self.report(f"显示波形失败，原始数据仍按设置处理：{exc}")
        if self.dirty:
            self.request()

    def shutdown(self):
        self.closed = True
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.current = None
