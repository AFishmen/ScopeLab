"""InfiniiVision 3000 X-Series (A), Programmer's Guide 9018-06894, ch. 6, 31, 32, 38."""
import math
import re

import numpy as np

from .models import CHANNELS, Wave
from .session import CommandError

RUN = 1 << 3
PREAMBLE = ("format", "type", "points", "count", "xincrement", "xorigin",
            "xreference", "yincrement", "yorigin", "yreference")


def payload(raw, limit):
    """Read one definite-length block, preserving leading/trailing whitespace in binary data."""
    if len(raw) < 3 or raw[:1] != b"#" or not 49 <= raw[1] <= 57:
        raise IOError("DSO-X 返回的 IEEE 块头无效")
    start = raw[1] - 48 + 2
    if len(raw) < start or not raw[2:start].isdigit():
        raise IOError("IEEE 块长字段无效")
    n = int(raw[2:start])
    if n < 1 or n > limit or start + n > len(raw) or raw[start+n:] not in (b"", b"\n", b"\r\n"):
        raise IOError("DSO-X 二进制数据长度或结束符异常")
    return memoryview(raw)[start:start+n]


def parameters(text):
    fields = text.split(",")
    if len(fields) != 10:
        raise IOError("DSO-X 波形前导字段不完整")
    try:
        fmt, mode, n, count = map(int, fields[:4])
        dx, x0, xr, dy, y0, yr = map(float, fields[4:])
    except ValueError as exc:
        raise IOError("DSO-X 波形前导不是有效数字") from exc
    if (fmt, mode, count) != (1, 0, 1) or not 2 <= n <= 4_000_000:
        raise CommandError("要求 WORD 普通采样，单次记录 2 至 400 万点")
    if (not all(map(math.isfinite, (dx, x0, xr, dy, y0, yr, x0-xr*dx)))
            or dx <= 0 or dy <= 0 or not 0 <= yr <= 65535):
        raise CommandError("DSO-X 时间或电压比例无效")
    return n, dx, x0-xr*dx, dy, y0, yr, dict(zip(PREAMBLE, fields))


class InfiniiVision:
    @staticmethod
    def matches(identity):
        brand = identity.vendor.upper().split()[0]
        model = re.sub(r"[\s-]", "", identity.model.upper())
        return brand in {"AGILENT", "KEYSIGHT"} and model == "DSOX3034A"

    def __init__(self, session):
        self.session = session
        self.io, self.manager = session.io, session.manager
        self.identity = session.identity
        fw = re.match(r"(\d+)\.(\d+)", self.identity.firmware)
        self.supports_state = bool(fw and tuple(map(int, fw.groups())) >= (2, 60))
        if session.resource.upper().startswith("USB"):
            self.io.chunk_size = 64 * 1024
        self.status = ""
        self.pending = self.frozen = self.armed = False

    def _query(self, cmd):
        return self.io.query(cmd).strip()

    def _fields(self, cmd, expected):
        values = [x.strip().upper() for x in self._query(cmd).split(";")]
        if len(values) != expected:
            raise IOError(f"DSO-X 应答字段数异常 {cmd} → {values}")
        return values

    def _check(self, operation):
        result = self._query(":SYST:ERR?")
        if int(result.split(",", 1)[0]):
            raise CommandError(f"{operation}失败，示波器返回 {result}")

    def configure(self, trigger):
        if trigger.channel not in CHANNELS or trigger.slope not in {"RISE", "FALL"} or not math.isfinite(trigger.level):
            raise CommandError("无效的边沿触发参数")
        self.pending = self.frozen = self.armed = False
        source = f"CHAN{trigger.channel}"
        slope = "POS" if trigger.slope == "RISE" else "NEG"
        self.io.write("*CLS;:STOP;:TIM:MODE MAIN;:ACQ:MODE RTIM;:ACQ:TYPE NORM;"
                      ":CHAN1:DISP ON;:CHAN2:DISP ON;:CHAN3:DISP ON;:CHAN4:DISP ON")
        units = self._fields(":CHAN1:UNIT?;:CHAN2:UNIT?;:CHAN3:UNIT?;:CHAN4:UNIT?", 4)
        self._check("四通道配置")
        for ch, unit in zip(CHANNELS, units):
            if unit != "VOLT":
                raise CommandError(f"CH{ch} 仪器单位是 {unit}，当前版本要求电压输入 VOLT")
        self.io.write(f":TRIG:MODE EDGE;:TRIG:SWE NORM;:TRIG:EDGE:SOUR {source};"
                      f":TRIG:EDGE:COUP DC;:TRIG:EDGE:SLOP {slope};:TRIG:EDGE:LEV {trigger.level:.12g}")
        self._check("触发配置")
        src, edge, level = self._fields(":TRIG:EDGE:SOUR?;:TRIG:EDGE:SLOP?;:TRIG:EDGE:LEV?", 3)
        if src != source or edge != slope or not math.isclose(float(level), trigger.level, rel_tol=.01, abs_tol=.001):
            raise CommandError(f"触发回读为 {src} {edge} {level} V，请检查通道、量程和电平")

    def arm(self):
        # The two event queries are destructive reads. Discard previous events first.
        self.pending = self.armed = self.frozen = False
        self._fields(":AER?;:TER?", 2)
        self.io.write(":SING")
        self.attempts = 0
        self.confirmed_force = False
        self.sing_seen = False
        self.completion = ""
        self.early_force = False
        self.pending = True
        self.status = "预触发采样"

    def ready(self):
        if not self.pending:
            return self.frozen
        condition, event = self._fields(":OPER:COND?;:AER?", 2)
        self.condition, self.arm_event = int(condition), int(event)
        self.armed |= self.arm_event == 1 or bool(self.condition & 32)
        if int(condition) & RUN:
            self.status = "READY" if self.armed else "预触发采样"
            return False
        self.pending = False
        ter = int(self._query(":TER?"))
        if ter != 1:
            self._check("单次触发")
            if ter == 0 and not self.confirmed_force and self.sing_seen and self.attempts:
                self.confirmed_force = self._query(":RSTate?").upper() == "STOP"
                self._check("单次停止状态")
            if (ter != 0 or not self.confirmed_force or self.condition < 0
                    or self.arm_event not in (0, 1)):
                raise CommandError(f"已停，TER={ter}，缺少本轮触发证据，拒绝旧记录")
            self.completion = ("手动强制 SING→STOP，TER=0" if self.sing_seen
                               else "手动强制 RUN→STOP，TER=0，按布防与停止状态判定")
        else:
            self.completion = "TER=1"
        self.frozen = True
        self.status = "已触发，记录锁定"
        return True

    def force(self):
        if not (self.pending and self.armed):
            raise CommandError("触发系统尚未就绪")
        self._send_force()

    def _send_force(self):
        self.io.write(":TRIG:FORC")
        self.attempts += 1
        self._check("强制触发 :TRIG:FORC")
        self.confirmed_force = bool(self.pending and self.armed and self.condition & RUN)

    def manual_tick(self, elapsed, budget):
        """Only after ready() reports RUN in manual mode. Never re-arm here."""
        if not self.pending or not self.condition & RUN:
            raise CommandError("示波器未在采集")
        diagnostic = f"OPER={self.condition} AER={self.arm_event} 已发送={self.attempts}"
        if elapsed >= budget:
            self._check("手动采集")
            raise CommandError(f"手动采集等待超时，{diagnostic}。请检查时基和触发位置")
        if not self.attempts:
            if not self.armed and elapsed < .35:
                return "正在预触发采样"
            if not self.armed and self.supports_state:
                state = self._query(":RSTate?").upper()
                if state == "STOP":
                    return "已停止，复查触发状态"
                if state != "SING":
                    raise CommandError(f"未确认单次采集，仪器状态 {state}")
                self.sing_seen = True
            self.early_force = not self.armed
        elif self.early_force and self.armed:
            # A very slow pretrigger fill can ignore an early request.
            self.early_force = False
        else:
            return ""
        self._send_force()
        return (f"已发强制触发 #{self.attempts}，等待采集完成 "
                f"OPER={self.condition} AER={self.arm_event}")

    def _verify_frozen(self):
        condition, triggered = self._fields(":OPER:COND?;:TER?", 2)
        if int(condition) & RUN or int(triggered):
            raise CommandError("读取期间采集状态改变，整组记录已丢弃")

    def read_record(self):
        if not self.frozen:
            raise CommandError("没有待读取的冻结记录")
        self.frozen = False
        self.stage = "冻结状态复查"
        try:
            return self._read_channels()
        except CommandError as exc:
            raise CommandError(f"{self.stage} · {exc}") from exc
        except Exception as exc:
            raise IOError(f"{self.stage} · {type(exc).__name__} {exc}") from exc

    def _read_channels(self):
        self._verify_frozen()
        waves, axes = {}, {}
        left, right = -math.inf, math.inf
        for ch in CHANNELS:
            self.stage = f"CH{ch} :WAV:SOUR"
            self.io.write(f":WAV:SOUR CHAN{ch};:WAV:FORM WORD;:WAV:BYT LSBF;:WAV:UNS 1;"
                          ":WAV:POIN MAX;:WAV:POIN:MODE RAW")
            self.stage = f"CH{ch} :WAV:PRE?"
            src, order, unsigned, mode, pre = self._fields(
                ":WAV:SOUR?;:WAV:BYT?;:WAV:UNS?;:WAV:POIN:MODE?;:WAV:PRE?", 5)
            if src != f"CHAN{ch}" or order != "LSBF" or int(unsigned) != 1 or mode != "RAW":
                raise CommandError(f"CH{ch} 波形源或二进制传输设置不符")
            n, dx, t0, dy, y0, yr, meta = parameters(pre)
            axis = n, dx, t0
            self.stage = f"CH{ch} N={n} dt={dx:.15g} s t0={t0:.15g} s"
            if axis not in axes:
                t = np.arange(n, dtype=np.float64)
                t *= dx
                t += t0
                if not math.isfinite(t[-1]) or np.any(t[1:] <= t[:-1]):
                    raise CommandError("采样时间轴无效")
                axes[axis] = t
            time = axes[axis]
            left, right = max(left, t0), min(right, time[-1])
            if left >= right:
                raise CommandError(f"四路无共同时间段，交集边界 {left:.15g}, {right:.15g} s")
            self.stage += f" :WAV:DATA? 预计 {2*n} 字节"
            self.io.write(":WAV:DATA?")
            block = payload(self.io.read_raw(), 2*n)
            if len(block) != 2*n:
                raise IOError(f"CH{ch} 波形字节数与前导不符")
            raw = np.frombuffer(block, dtype="<u2")
            if np.any(raw == 0):
                raise CommandError(f"CH{ch} 含未采集点，请检查时基和触发位置")
            if np.any(raw == 0x0100) or np.any(raw == 0xff00):
                raise CommandError(f"CH{ch} 波形削顶，请调整垂直量程或偏置后重试")
            y = raw.astype(np.float64)
            y -= yr
            y *= dy
            y += y0
            meta.update(record_length=n, sample_rate_hz=1/dx, encoding="WORD LSBF UNS", points_mode="RAW")
            waves[ch] = Wave(time, y, meta)
            del raw, block
        self.stage = "波形回读 :SYST:ERR? 和冻结复查"
        self._check("波形回读")
        self._verify_frozen()
        return waves

    def screenshot(self):
        restore = int(self._query(":HARD:INKS?")) == 1
        if restore:
            self.io.write(":HARD:INKS OFF")
        try:
            self.io.write(":DISP:DATA? PNG,COL")
            data = bytes(payload(self.io.read_raw(), 16*1024*1024))
        finally:
            if restore:
                self.io.write(":HARD:INKS ON")
        self._check("仪器截图")
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or not data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"):
            raise CommandError("DSO-X 返回的 PNG 不完整")
        return data

    def autoscale(self):
        self.io.write("*CLS;:AUTOSCALE")
        if int(self._query("*OPC?")) != 1:
            raise CommandError("自动设置未完成")
        self._check("自动设置")

    def stop(self):
        self.pending = self.armed = self.frozen = False
        self.io.write(":STOP")

    def close(self):
        self.session.close()
