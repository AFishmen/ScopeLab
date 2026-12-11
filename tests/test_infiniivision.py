"""A fake VISA endpoint and a separate real TCP loopback. Neither is a hardware test."""
from io import BytesIO
from pathlib import Path
import json
import socketserver
import struct
import threading
import time

import numpy as np
from PIL import Image
import pytest

from scopeapp.acquisition import Controller, Connection
from scopeapp.infiniivision import InfiniiVision, payload
from scopeapp.instruments import open_scope
from scopeapp.integration import measure
from scopeapp.models import Trigger, Measurement, Run
from scopeapp.session import CommandError


def block(data):
    return b"#8%08d" % len(data) + data + b"\r\n"


class Bench:
    def __init__(self, idn="AGILENT TECHNOLOGIES,DSO-X 3034A,MY000123,02.66.0000"):
        self.idn = idn
        self.log, self.reads = [], []
        self.running = self.closed = self.released = False
        self.armed = self.triggered = True  # stale, destructive reads must clear them
        self.error = self.fault = ""
        self.channel = self.generation = 0
        self.source, self.slope, self.level = "CHAN1", "POS", "0.5"
        buf = BytesIO()
        Image.new("RGB", (4, 4), "blue").save(buf, format="PNG")
        self.png = buf.getvalue()

    def open_resource(self, address, **kwargs):
        self.resource = address
        return self

    def close(self):
        self.closed = True

    def trigger(self):
        assert self.running
        self.running, self.triggered = False, True

    def write(self, cmd):
        self.log.append(cmd)
        if cmd.startswith(":TRIG:MODE"):
            parts = cmd.split(";")
            self.source, self.slope, self.level = (parts[k].split()[-1] for k in (2, 4, 5))
        elif cmd == ":SING":
            assert not self.triggered and not self.armed
            self.running = self.armed = True
            self.generation += 1
        elif cmd == ":TRIG:FORC":
            self.trigger()
        elif cmd == ":STOP":
            self.running = False
        elif cmd.startswith(":WAV:SOUR CHAN"):
            self.channel = int(cmd.split(";")[0][-1])
            assert cmd.endswith(":WAV:FORM WORD;:WAV:BYT LSBF;:WAV:UNS 1;:WAV:POIN MAX;:WAV:POIN:MODE RAW")
        elif cmd.startswith("*CLS;:STOP;"):
            assert all(f":CHAN{ch}:DISP ON" in cmd for ch in range(1, 5))
        else:
            assert cmd in (":WAV:DATA?", ":DISP:DATA? PNG,COL", ":HARD:INKS OFF",
                           ":HARD:INKS ON", "*CLS;:AUTOSCALE")

    def query(self, cmd):
        self.log.append(cmd)
        if cmd == ":RSTate?":
            return "SING" if self.running else "STOP"
        if cmd == "*IDN?":
            return self.idn
        if cmd == ":CHAN1:UNIT?;:CHAN2:UNIT?;:CHAN3:UNIT?;:CHAN4:UNIT?":
            return "VOLT;VOLT;AMP;VOLT" if self.fault == "units" else "VOLT;VOLT;VOLT;VOLT"
        if cmd == ":SYST:ERR?":
            return self.error or '+0,"No error"'
        if cmd == ":TRIG:EDGE:SOUR?;:TRIG:EDGE:SLOP?;:TRIG:EDGE:LEV?":
            return f"{self.source};{self.slope};" + ("5" if self.fault == "level" else self.level)
        if cmd == ":AER?;:TER?":
            reply = f"{int(self.armed)};{int(self.triggered)}"
            self.armed = self.triggered = False
            return reply
        if cmd == ":OPER:COND?;:AER?":
            reply = f"{8*int(self.running)};{int(self.armed)}"
            self.armed = False
            return reply
        if cmd in (":OPER:COND?;:TER?", ":TER?"):
            prefix = f"{8*int(self.running)};" if ";" in cmd else ""
            reply = prefix + str(int(self.triggered))
            self.triggered = False
            return reply
        if cmd == ":WAV:SOUR?;:WAV:BYT?;:WAV:UNS?;:WAV:POIN:MODE?;:WAV:PRE?":
            ch = self.channel
            dx = "2e-6" if self.fault == "axis" and ch == 3 else "1e-6"
            channel = 1 if self.fault == "source" else ch
            pre = f"1,0,4,1,{dx},0,1,0.001953125,{.25*(ch-1)},32768"
            if self.fault == "disjoint" and ch == 2:
                pre = pre.replace(",0,1,0.001953125", ",1,1,0.001953125")
            if self.fault == "preamble":
                pre = pre.replace(dx, "NaN")
            return f"CHAN{channel};LSBF;1;RAW;{pre}"
        assert cmd in ("*OPC?", ":HARD:INKS?")
        return "1"

    def read_raw(self):
        if self.log[-1] == ":DISP:DATA? PNG,COL":
            return block(self.png if self.fault != "png" else self.png[:-2])
        assert self.log[-1] == ":WAV:DATA?" and not self.running
        self.reads.append((self.generation, self.channel))
        if self.fault == "retrigger" and self.channel == 4:
            self.triggered = True
        if self.fault == "restart" and self.channel == 4:
            self.running = True
        first = {"hole": 0, "clip": 0xff00}.get(self.fault, 0x0a00 if self.channel == 4 else 0x7e00)
        data = struct.pack("<4H", first, 0x8000, 0x8200, 0x8400)
        return block(data[:6] if self.fault == "short" else data)


@pytest.mark.parametrize("brand,model", [("Agilent Technologies", "DSO-X 3034A"),
                                          ("KEYSIGHT TECHNOLOGIES", "DSOX3034A")])
def test_visa_dispatch_rearm_integration_and_png(brand, model):
    fake = Bench(f"{brand},{model},MY000123,02.66.0000")
    scope = open_scope("USB0::123::456::MY000123::INSTR", manager=fake, screen_drive="ignored")
    assert fake.log == ["*IDN?"] and isinstance(scope, InfiniiVision)
    assert scope.identity.serial == "MY000123" and scope.identity.firmware == "02.66.0000"
    scope.autoscale()
    for i in range(1, 5):
        scope.configure(Trigger(i, "RISE" if i % 2 else "FALL", .25))
        assert fake.source == f"CHAN{i}" and fake.slope == ("POS" if i % 2 else "NEG")
        scope.arm()
        if i % 2:
            fake.trigger()
        else:
            assert not scope.ready() and scope.status == "READY"
            scope.force()
        assert scope.ready()
        waves = scope.read_record()
        assert fake.reads[-4:] == [(i, ch) for ch in range(1, 5)]
        np.testing.assert_allclose(waves[2].time, [-1e-6, 0, 1e-6, 2e-6], atol=1e-18)
        np.testing.assert_allclose(waves[2].voltage, [-.75, .25, 1.25, 2.25])
        assert waves[2].metadata["sample_rate_hz"] == 1e6
        assert measure(waves[2], Measurement(), (0, 2e-6))["area"] == pytest.approx(2.5)
        with pytest.raises(CommandError):
            scope.read_record()
    assert scope.screenshot() == fake.png
    assert fake.log[-2] == ":HARD:INKS ON"
    scope.close()
    assert fake.closed


@pytest.mark.parametrize("idn", ["TEKTRONIX,DSO-X 3034A,MY1,1", "AGILENT,DSO-X 3034T,S,2",
                                 "KEYSIGHT,MSO-X 3034A,S,2", "Keysight,DSOX3034A"])
def test_unsupported_identity_sends_no_vendor_setup(idn):
    fake = Bench(idn)
    with pytest.raises(ValueError):
        open_scope("192.168.1.20", manager=fake)
    assert fake.log == ["*IDN?"] and fake.closed


@pytest.mark.parametrize("fault", ["disjoint", "short", "preamble", "restart", "retrigger",
                                   "hole", "clip", "source", "level", "units", "scpi", "stale"])
def test_invalid_record_never_accepted(fault):
    fake = Bench()
    fake.fault = fault
    if fault == "scpi":
        fake.error = '-113,"Undefined header"'
    scope = open_scope("192.168.1.20", manager=fake)
    with pytest.raises((CommandError, IOError)):
        scope.configure(Trigger())
        scope.arm()
        if fault == "stale":
            fake.running = False
        else:
            fake.trigger()
        assert scope.ready()
        scope.read_record()
    scope.close()


def test_bad_png_still_restores_ink_and_malformed_blocks():
    fake = Bench()
    fake.fault = "png"
    scope = open_scope("localhost", manager=fake)
    with pytest.raises(CommandError):
        scope.screenshot()
    assert ":HARD:INKS ON" in fake.log
    for data in (b"#0", b"#18short", b"#11ab", b"#2+1a", b"x00000", b"#9999999999"):
        with pytest.raises(IOError):
            payload(data, 32)
    scope.close()


def test_manual_controller_file_roundtrip(tmp_path):
    class NoTer(Bench):
        def trigger(self):
            super().trigger()
            self.triggered = False
    fake = NoTer()
    notices = []
    ctl = Controller(lambda *e: notices.append(e), factory=lambda _: open_scope("localhost", manager=fake))
    try:
        ctl.send("connect", Connection("visa", "localhost", "", "", 3000, ""))
        cfg = Measurement(end=2e-6)
        plan = Run(Trigger(), {2: cfg, 3: cfg, 4: cfg}, "shared", tmp_path, "both", True, False)
        ctl.send("start", (plan, "manual"))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not list(tmp_path.glob("*/*/measurement.json")):
            time.sleep(.04)
    finally:
        ctl.send("close")
        ctl.thread.join(5)
    assert fake.closed and not ctl.thread.is_alive()
    files = list(tmp_path.glob("*/*/measurement.json"))
    assert len(files) == 1, notices
    path = files[0].parent
    data = json.loads(files[0].read_text(encoding="utf8"))
    assert data["instrument"]["model"] == "DSO-X 3034A"
    assert "TER=0" in data["completion"]
    assert data["results"]["2"]["area"] == pytest.approx(2.5)
    assert (path / "scope.png").read_bytes() == fake.png
    with np.load(path / "waveforms.npz") as arrays:
        assert len(arrays.files) == 8 and arrays["ch2_voltage_v"][1] == .25
    assert (path / "CH4.csv").is_file()


def test_tcp_fragmented_binary_and_embedded_lf():
    fake = Bench()

    class Server(socketserver.StreamRequestHandler):
        def handle(self):
            while line := self.rfile.readline():
                cmd = line.decode().strip()
                if cmd in (":WAV:DATA?", ":DISP:DATA? PNG,COL"):
                    fake.write(cmd)
                    raw = fake.read_raw()
                    self.request.sendall(raw[:3])
                    time.sleep(.001)
                    self.request.sendall(raw[3:])
                elif "?" in cmd:
                    self.request.sendall((fake.query(cmd)+"\n").encode())
                else:
                    fake.write(cmd)

    with socketserver.TCPServer(("127.0.0.1", 0), Server) as server:
        th = threading.Thread(target=server.handle_request, daemon=True)
        th.start()
        scope = open_scope("127.0.0.1", direct=True, port=server.server_address[1], timeout=2000)
        try:
            scope.configure(Trigger())
            scope.arm()
            assert not scope.ready()
            scope.force()
            assert scope.ready()
            assert scope.read_record()[4].voltage[0] == -58.25
            assert scope.screenshot() == fake.png
        finally:
            scope.close()
            th.join(3)
        assert not th.is_alive()


def test_reconnect_rejects_a_different_instrument():
    devices = [Bench(), Bench("AGILENT TECHNOLOGIES,DSO-X 3034A,MY999999,02.66.0000")]
    ctl = Controller(lambda *e: None, factory=lambda _: open_scope("localhost", manager=devices.pop(0)))
    try:
        # Both direct calls use a fake session, with the worker queue idle.
        ctl._open()
        ctl._close_device()
        other = devices[0]
        with pytest.raises(CommandError, match="仪器身份改变"):
            ctl._open()
        assert other.log == ["*IDN?"] and other.closed and ctl.connection is None
    finally:
        ctl.send("close")
        ctl.thread.join(3)


@pytest.mark.parametrize("scenario", ["missing", "late", "timeout", "error", "wait_bit"])
def test_manual_missing_arm_event(scenario):
    class Quiet(Bench):
        def query(self, cmd):
            if scenario == "wait_bit" and self.running and cmd == ":OPER:COND?;:AER?":
                return "40;0"
            return super().query(cmd)

        def write(self, cmd):
            if cmd == ":TRIG:FORC":
                if scenario == "error":
                    self.error = '-113,"Undefined header"'
                if scenario in ("timeout", "error") or scenario == "late" and not self.log.count(cmd):
                    self.log.append(cmd)
                    return
            super().write(cmd)

    fake = Quiet()
    d = open_scope("localhost", manager=fake)
    d.configure(Trigger())
    d.arm()
    fake.armed = False
    assert not d.ready()
    d.manual_tick(.1, 10)
    if scenario != "wait_bit":
        assert ":TRIG:FORC" not in fake.log
        if scenario == "error":
            with pytest.raises(CommandError, match="-113"):
                d.manual_tick(.4, 10)
            d.stop()
            return
        d.manual_tick(.4, 10)
    if scenario == "timeout":
        assert not d.ready()
        d.manual_tick(5, 10)
        with pytest.raises(CommandError, match="OPER=8"):
            d.manual_tick(10, 10)
        assert fake.log.count(":TRIG:FORC") == 1
        d.stop()
        return
    if scenario == "late":
        fake.armed = True
        assert not d.ready()
        d.manual_tick(1, 10)
    assert d.ready()
    assert len(d.read_record()) == 4
    assert fake.log.count(":TRIG:FORC") == (2 if scenario == "late" else 1)
    d.close()


@pytest.mark.parametrize("case",["manual","next","no_force","early","legacy","changed","error"])
def test_force_without_ter(case):
    fake = Bench()
    if case == "legacy":
        fake.idn = "AGILENT,DSO-X 3034A,MY00001,02.50"
    d = open_scope("localhost", manager=fake)
    try:
        d.configure(Trigger())
        d.arm()
        fake.armed = case not in ("early", "legacy")
        assert not d.ready()
        if case != "no_force":
            d.manual_tick(.45, 10)
        fake.running = fake.triggered = False
        if case == "error":
            fake.error = '-222,"Data out of range"'
        if case in ("no_force", "legacy", "error"):
            with pytest.raises(CommandError):
                d.ready()
            return
        assert d.ready() and "TER=0" in d.completion
        if case == "changed":
            fake.fault = "retrigger"
            with pytest.raises(CommandError):
                d.read_record()
            return
        assert len(d.read_record()) == 4
        if case == "next":
            d.arm()
            assert not d.ready()
            fake.running = False
            with pytest.raises(CommandError):
                d.ready()
    finally:
        d.close()


@pytest.mark.parametrize("fault", ["axis", "offset", "length", "usb"])
def test_per_channel_time(fault):
    class Different(Bench):
        def query(self, cmd):
            s = super().query(cmd)
            if self.channel == 2 and cmd.endswith(":WAV:PRE?"):
                if fault == "offset":
                    return s.replace(",0,1,0.001953125",",5e-8,1,0.001953125")
                if fault == "length":
                    return s.replace("1,0,4,1,", "1,0,3,1,")
            return s

        def read_raw(self):
            if self.channel == 2:
                if fault == "usb":
                    raise OSError(5, "Input/Output Error")
                if fault == "length":
                    return block(struct.pack("<3H", 0x7e00,0x8000,0x8200))
            return super().read_raw()
    fake = Different()
    fake.fault = fault
    d = open_scope("USB0::2391::6052::MY000123::INSTR", manager=fake)
    try:
        d.configure(Trigger())
        d.arm()
        assert not d.ready()
        d.manual_tick(.05, 10)
        fake.triggered = False
        assert d.ready()
        if fault == "usb":
            with pytest.raises(IOError, match="CH2.*WAV:DATA.*Errno 5"):
                d.read_record()
            return
        w = d.read_record()
        assert w[1].time[-1] == pytest.approx(2e-6)
        if fault == "offset":
            assert w[2].time[1] == pytest.approx(5e-8,abs=1e-17)
            assert measure(w[2], Measurement(),(0,1e-6))["area"] == pytest.approx(.7)
        elif fault == "length":
            assert len(w[2].time) == 3
            with pytest.raises(ValueError):
                measure(w[2], Measurement(), (0,2e-6))
        else:
            assert measure(w[3],Measurement(),(0,2e-6))["area"] == pytest.approx(2.)
    finally:
        d.close()
