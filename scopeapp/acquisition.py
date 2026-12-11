from dataclasses import dataclass
from datetime import datetime
import logging
import queue
import threading
import time
from uuid import uuid4

from .alarms import analyze
from .device import Scope
from .models import Event
from .simulator import Simulator
from .storage import save_event
from .session import CommandError, discover
from .instruments import open_scope

LOG = logging.getLogger("scopeapp")


@dataclass(frozen=True)
class Connection:
    kind: str
    address: str
    backend: str
    shape: str
    timeout: int
    screen_drive: str


def open_device(connection: Connection) -> Scope:
    if connection.kind == "sim":
        return Simulator(connection.shape)
    return open_scope(connection.address, connection.backend, connection.timeout, connection.screen_drive,
                      direct=connection.kind == "dsox")


class Controller:
    """VISA and waveform analysis run on one thread. Disk writes use a bounded queue."""

    def __init__(self, notify, factory=open_device, persist=save_event):
        self.notify, self.factory, self.persist = notify, factory, persist
        self.commands = queue.Queue()
        self.disk = queue.Queue(maxsize=1)
        self.lock = threading.Lock()
        self.latest = None
        self.published = 0
        self.cancel = threading.Event()
        self.shutdown = threading.Event()
        self.device: Scope | None = None
        self.connection = self.run = self.mode = None
        self.expected_identity = None
        self.armed = False
        self.force_pending = False
        self.reconnect_at = 0.0
        self.retry_delay = 1.0
        self.count = 0
        self.disk_error = threading.Event()
        self.saved = threading.Thread(target=self._disk_loop, name="scope-storage")
        self.thread = threading.Thread(target=self._loop, name="scope-acquisition")
        self.saved.start()
        self.thread.start()

    def send(self, command, argument=None):
        if command in {"stop", "disconnect", "close"}:
            self.cancel.set()
        if command == "close":
            self.shutdown.set()
        self.commands.put((command, argument))

    def take_latest(self):
        """Take the newest (event, run, sequence); display never owns the instrument."""
        with self.lock:
            latest, self.latest = self.latest, None
        return latest

    def _info(self, message, level=logging.INFO):
        LOG.log(level, message)
        self.notify("log", message)

    def _disk_loop(self):
        while True:
            item = self.disk.get()
            if item is None:
                return
            event, run, manual = item
            try:
                failures = self.persist(event, run, manual) or []
                if failures:
                    self.disk_error.set()
                for failure in failures:
                    self._info(failure, logging.ERROR)
                if not failures and manual:
                    self._info(f"手动保存完成 {event.key}")
            except Exception:
                LOG.exception("保存失败 %s", event.key)
                self.disk_error.set()
                self.notify("log", f"保存失败 {event.key}，详见日志")

    def _stop(self, announce=True):
        self.mode = None
        self.force_pending = False
        if self.armed and self.device is not None:
            self.device.stop()
        self.armed = False
        if announce:
            self.notify("status", "停止")

    def _close_device(self):
        device, self.device = self.device, None
        self.armed = False
        if device is not None:
            try:
                device.close()
            except Exception:
                LOG.exception("关闭仪器会话失败")

    def _open(self):
        self.device = self.factory(self.connection)
        if self.expected_identity is not None and self.device.identity != self.expected_identity:
            self._close_device()
            self.connection = self.mode = None
            self.notify("status", "停止")
            raise CommandError("重连时仪器身份改变，请核对地址和序列号后重新连接")
        self.expected_identity = self.device.identity
        self.notify("identity", self.device.identity)
        self._info(f"已连接 {self.device.identity.model} / {self.device.identity.serial}")
        self.notify("status", "已连接，空闲")

    def _command(self, command, argument):
        if command in {"connect", "disconnect"}:
            self.expected_identity = None
            self.connection = argument if command == "connect" else None
            try:
                self._stop()
            finally:
                self._close_device()
                self.notify("identity", None)
            if self.connection:
                self.retry_delay = 1.0
                self._open()
        elif command == "search":
            shared = getattr(self.device, "manager", None) if self.connection and self.connection.backend == argument else None
            self.notify("resources", discover(argument, shared))
        elif command == "stop":
            self._stop()
        elif command == "start":
            if self.device is None:
                self._info("请先连接仪器")
                self.notify("status", "等待连接")
                return
            self._stop(announce=False)
            self.disk_error.clear()
            self.cancel.clear()
            self.run, self.mode = argument
            self.device.configure(self.run.trigger)
            self.retry_delay = 1.0
        elif command == "autoscale":
            if self.device is not None and self.mode is None:
                self.device.autoscale()
                self._info("示波器自动设置完成")
        elif command == "save":
            event, run = argument
            self._enqueue(event, run, True)
        elif command == "preview":
            event, run, token = argument
            results, _ = analyze(event.waves, run)
            self.notify("preview", (event.key, token, results, run))

    def _enqueue(self, event, run, manual=False):
        if self.disk.full():
            self.notify("status", "等待写盘")
        # Backpressure bounds waveform memory and never drops a completed recording.
        self.disk.put((event, run, manual))

    def _arm(self):
        self.device.arm()
        self.armed = True
        self.arm_time = time.monotonic()
        self.last_status = ""
        self.force_pending = self.mode == "manual"
        self.notify("status", "已布防，等待触发")

    def _step(self):
        if self.cancel.is_set():
            return
        if self.disk_error.is_set():
            self._stop()
            self.notify("status", "写盘失败，采集已暂停")
            return
        if not self.armed:
            self._arm()
            return
        if not self.device.ready():
            if self.mode == "manual" and hasattr(self.device, "manual_tick"):
                if self.cancel.is_set():
                    return
                message = self.device.manual_tick(time.monotonic()-self.arm_time,
                                                  max(10.0, self.connection.timeout/1000))
                if message and message != self.last_status:
                    self.last_status = message
                    self.notify("status", message)
                    self._info(message)
                return
            if self.force_pending and (self.device.status == "READY"
                                      or isinstance(self.device, Simulator) and time.monotonic() - self.arm_time >= 0.1):
                self.device.force()
                self.force_pending = False
            if self.last_status != self.device.status:
                self.last_status = self.device.status
                self.notify("status", "等待触发" if self.last_status == "等待触发" else f"等待触发 · {self.last_status}")
            return

        mark = time.monotonic()
        self.notify("status", "记录已冻结，读取四通道")
        completion = getattr(self.device, "completion", "")
        if completion and self.mode == "manual":
            self._info(completion + "，开始校验四通道")
        read_start = time.perf_counter()
        waves = self.device.read_record()
        capture_ms = (time.perf_counter() - read_start) * 1e3
        if completion and self.mode == "manual":
            for ch, wave in waves.items():
                self._info(f"CH{ch} N={wave.time.size} dt={float(wave.metadata['xincrement']):.15g} s "
                           f"t0={wave.time[0]:.15g} s")
            self._info("手动采集四通道校验通过")
        self.armed = False
        stamp = datetime.now().astimezone()
        self.count += 1
        key = f"{stamp:%Y%m%d_%H%M%S_%f}_{self.count:06d}_{uuid4().hex[:8]}"
        mode = self.mode
        screen_possible = self.run.screen or any(
            cfg.enabled and (cfg.low is not None or cfg.high is not None)
            for cfg in self.run.channels.values()
        )
        screen_error = rearm_error = None
        dead_ms = None

        def rearm():
            nonlocal dead_ms, rearm_error
            if mode == "repeat" and not self.cancel.is_set():
                try:
                    self._arm()
                    dead_ms = (time.monotonic() - mark) * 1e3
                except Exception as exc:
                    rearm_error = exc

        if not screen_possible:
            rearm()
        compute_start = time.perf_counter()
        results, alarms = analyze(waves, self.run)
        compute_ms = (time.perf_counter() - compute_start) * 1e3
        event = Event(key, stamp.isoformat(timespec="microseconds"), self.device.identity,
                      waves, results, alarms, capture_ms, acquisition_mode=mode, completion=completion,
                      compute_ms=compute_ms)
        if self.run.screen or alarms:
            try:
                event.screen = self.device.screenshot()
                if event.screen is None:
                    event.warnings.append("模拟仪器无原始屏幕截图")
            except Exception as exc:
                if not isinstance(exc, CommandError):
                    screen_error = exc
                event.warnings.append(f"仪器截图失败：{exc}")
                self._info(event.warnings[-1], logging.WARNING)
        if screen_possible and screen_error is None:
            rearm()
        event.dead_ms = dead_ms
        repeat = mode == "repeat" and not self.cancel.is_set()
        if not repeat:
            self.mode = None
        self._enqueue(event, self.run)
        # Only the display can skip records. The full result already owns a disk slot.
        with self.lock:
            previous = self.latest
            self.published += 1
            self.latest = (event, self.run, self.published)
        if previous is None:
            self.notify("available", None)
        del previous
        if alarms:
            self.notify("alarm", f"{key} · {', '.join(alarms)}")
            LOG.warning("%s %s", key, alarms)
        if not repeat:
            self.notify("status", "采集完成")
        if screen_error or rearm_error:
            raise screen_error or rearm_error

    def _failure(self, exc):
        self._info(f"操作失败：{exc}", logging.ERROR)
        LOG.exception("仪器操作异常")
        if self.armed:
            try:
                self.device.stop()
            except Exception:
                LOG.debug("异常后尝试停止仪器失败", exc_info=True)
        self._close_device()
        self.notify("identity", None)
        if self.mode != "repeat":
            self.mode = None
            self.notify("status", "停止")
        if self.connection and not self.cancel.is_set():
            self.notify("status", "连接中断，等待重连")
            self.reconnect_at = time.monotonic() + self.retry_delay
            self.retry_delay = min(self.retry_delay * 2, 30.0)

    def _loop(self):
        try:
            while True:
                try:
                    command, arg = self.commands.get(timeout=0.035)
                except queue.Empty:
                    if self.shutdown.is_set():
                        break
                    if self.connection and self.device is None and time.monotonic() >= self.reconnect_at:
                        try:
                            self._open()
                            if self.mode == "repeat" and not self.cancel.is_set():
                                try:
                                    self.device.configure(self.run.trigger)
                                except ValueError as exc:
                                    self._stop()
                                    self._info(f"重连成功，需重新配置采集：{exc}", logging.ERROR)
                            self.retry_delay = 1.0
                        except Exception as exc:
                            self._failure(exc)
                    if self.device is not None and self.mode:
                        try:
                            self._step()
                        except CommandError as exc:
                            try:
                                self._stop()
                                self._info(f"采集暂停：{exc}", logging.ERROR)
                            except Exception as stop_error:
                                self._failure(stop_error)
                        except Exception as exc:
                            self._failure(exc)
                    continue
                if command == "close":
                    break
                if self.shutdown.is_set() and command != "save":
                    continue
                try:
                    self._command(command, arg)
                except Exception as exc:
                    if command in {"search", "save", "preview"} or isinstance(exc, ValueError):
                        if command == "start":
                            self._stop()
                        if command == "connect":
                            self.connection = None
                            self.notify("status", "连接参数或型号无效")
                        self._info(f"操作失败：{exc}", logging.ERROR)
                    else:
                        self._failure(exc)
        finally:
            try:
                self._stop()
            except Exception:
                LOG.exception("退出时停止仪器失败")
            self._close_device()
            self.disk.put(None)
            self.saved.join()
            self.notify("closed", None)
