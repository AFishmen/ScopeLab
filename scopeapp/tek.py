import math
import re
from uuid import uuid4
import numpy as np

from .models import CHANNELS
from .session import CommandError, Session, discover, normalize_resource, resource_manager


class TekCommands:
    models = {"DPO4104B", "DPO3034"}
    screenshot_drive = {"DPO4104B": "E:/", "DPO3034": "E:/"}

    @staticmethod
    def setup(trigger):
        if trigger.channel not in CHANNELS or trigger.slope not in {"RISE", "FALL"} or not math.isfinite(trigger.level):
            raise ValueError("触发参数无效")
        return [
            "ACQ:STATE STOP", *(f"SEL:CH{n} ON" for n in CHANNELS),
            "ACQ:MODE SAMPLE", "ACQ:STOPA SEQ", "TRIG:B:STATE OFF",
            "TRIG:A:TYPE EDGE", "TRIG:A:MODE NORM",
            "TRIG:A:EDGE:COUP DC", f"TRIG:A:EDGE:SOU CH{trigger.channel}",
            f"TRIG:A:EDGE:SLO {trigger.slope}", f"TRIG:A:LEV:CH{trigger.channel} {trigger.level:.12g}",
            "DATA:ENC RIB", "DATA:WIDTH 2", "DATA:START 1",
        ]


class TekScope:
    def __init__(self, address, backend="", timeout=5000, screen_drive="", manager=None, *, session=None):
        self.session = session or Session(address, backend, timeout, manager)
        self.resource = self.session.resource
        self.manager = self.session.manager
        self.io = self.session.io
        self.identity = self.session.identity
        self.status = ""
        self.length = 0
        self.record_setup = ""
        try:
            if not self.identity.vendor.upper().startswith("TEK") or self.identity.model not in TekCommands.models:
                raise ValueError(f"不支持的仪器标识 {self.identity}")
            self.drive = screen_drive.strip() or TekCommands.screenshot_drive[self.identity.model]
            if not re.fullmatch(r"[A-Za-z]:/[A-Za-z0-9_./ -]*", self.drive):
                raise ValueError("截图路径格式应类似 E:/ 或 E:/captures/")
            self.io.write("HEADER OFF")
        except Exception:
            self.close()
            raise

    def configure(self, trigger):
        commands = TekCommands.setup(trigger)
        self.io.write("*CLS;:" + ";:".join(commands))
        self.length = int(self.io.query("HOR:RECO?"))
        if self.length < 2:
            raise IOError(f"仪器记录长度异常 {self.length}")
        self.io.write(f"DATA:STOP {self.length}")
        self.record_setup = self.io.query("HOR:SCA?").strip()
        self._check_errors("配置采集")
        actual = float(self.io.query(f"TRIG:A:LEV:CH{trigger.channel}?"))
        if not math.isclose(actual, trigger.level, rel_tol=0.01, abs_tol=0.001):
            raise ValueError(f"仪器实际触发电平为 {actual:.6g} V，请调整垂直量程或设定值")

    def arm(self):
        self.io.write("ACQ:STATE RUN")
        self.status = "已布防"

    def force(self):
        self.io.write("TRIG FORCE")

    def ready(self):
        values = self.io.query("ACQ:STATE?;:TRIG:STATE?").strip().split(";")
        if len(values) != 2 or values[0] not in {"0", "1"}:
            raise IOError(f"无效的采集状态 {values}")
        if values[0] == "0":
            if int(self.io.query("ACQ:NUMACQ?")) != 1:
                raise IOError("采集停止，但没有恰好一条新记录")
            self.status = "已触发，记录锁定"
            return True
        self.status = values[1].strip().upper()
        return False

    def _binary(self):
        return self.io.query_binary_values(
            "CURVE?", datatype="h", is_big_endian=True, container=np.array,
            expect_termination=False,
        )

    def read_record(self):
        from .models import Wave
        preamble = ("NR_PT", "XINCR", "XZERO", "PT_OFF", "YMULT", "YOFF", "YZERO", "XUNIT", "YUNIT")
        query = ";:".join(f"WFMOUTPRE:{name}?" for name in preamble)
        waves, axes = {}, {}
        if self.io.query("ACQ:STATE?").strip() != "0":
            raise IOError("示波器正在运行，无法读取冻结记录")
        for channel in CHANNELS:
            reply = self.io.query(f"DATA:SOU CH{channel};:{query}")
            fields = [value.strip().strip('"') for value in reply.strip().split(";")]
            if len(fields) != len(preamble):
                raise IOError(f"CH{channel} 波形前导参数不完整")
            count = int(fields[0])
            dx, x0, point_offset, ym, yo, yz = map(float, fields[1:7])
            if count != self.length or dx <= 0 or ym == 0 or not np.isfinite([dx, x0, point_offset, ym, yo, yz]).all():
                raise IOError(f"CH{channel} 记录长度或比例参数异常")
            if point_offset != 0 or fields[7].lower() != "s" or fields[8].upper() != "V":
                raise IOError(f"CH{channel} 非标准秒/伏特模拟通道波形")
            raw = self._binary()
            if raw.size != count:
                raise IOError(f"CH{channel} 二进制数据点数不匹配")
            axis = (x0, dx, count)
            if axis not in axes:
                t = np.arange(count, dtype=np.float64)
                t *= dx
                t += x0
                axes[axis] = t
            y = raw.astype(np.float64)
            y -= yo
            y *= ym
            y += yz
            del raw
            meta = dict(zip(preamble, fields))
            meta.update(sample_rate_hz=1/dx, record_length=count, horizontal_scale=self.record_setup)
            waves[channel] = Wave(axes[axis], y, meta)
        if self.io.query("ACQ:STATE?").strip() != "0" or int(self.io.query("ACQ:NUMACQ?")) != 1:
            raise IOError("读取期间仪器采集状态改变，记录丢弃")
        return waves

    def _check_errors(self, task):
        if int(self.io.query("*ESR?")) & 0x3C:
            raise CommandError(f"{task}被仪器拒绝，请检查示波器状态或介质")

    def screenshot(self):
        path = f'{self.drive.rstrip("/")}/dposcope_{uuid4().hex[:16]}.png'
        self.io.write(f'*CLS;:SAVE:IMAGE:FILEF PNG;:SAVE:IMAGE "{path}"')
        if self.io.query("*OPC?").strip() != "1":
            raise IOError("仪器保存截图未完成")
        self._check_errors("保存原始屏幕 PNG（检查 U 盘与路径）")
        try:
            self.io.write(f'FILESYSTEM:READFILE "{path}"')
            data = self.io.read_raw()
            if data.startswith(b"#"):
                digits = int(data[1:2])
                start = 2 + digits
                size = int(data[2:start])
                data = data[start:start+size]
                if len(data) != size:
                    raise IOError("截图二进制块不完整")
            end = data.rfind(b"\x00\x00\x00\x00IEND\xaeB\x60\x82")
            if not data.startswith(b"\x89PNG\r\n\x1a\n") or end < 0:
                raise IOError("截图文件无效，请检查示波器 U 盘和路径")
            return data[:end+12]
        finally:
            self.io.write(f'FILESYSTEM:DELETE "{path}"')

    def autoscale(self):
        self.io.write("*CLS;:AUTOSET EXEC")
        if self.io.query("*OPC?").strip() != "1":
            raise IOError("示波器自动设置未完成")
        self._check_errors("自动设置")

    def stop(self):
        self.io.write("ACQ:STATE STOP")

    def close(self):
        self.session.close()
