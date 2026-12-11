from io import BytesIO
import struct

import numpy as np
import pytest
from PIL import Image
from pyvisa.util import from_ieee_block

from scopeapp.models import Trigger
from scopeapp.tek import TekScope, normalize_resource


class FakeVisa:
    def __init__(self, model):
        self.io = FakeInstrument(model)
        self.closed = False

    def open_resource(self, resource, **kwargs):
        self.resource = resource
        return self.io

    def close(self):
        self.closed = True


class FakeInstrument:
    def __init__(self, model):
        self.model = model
        self.commands = []
        self.running = False
        self.count = 0
        self.triggers = 0
        self.closed = False
        self.channel = None
        self.capture_order = []
        self.bad_count = False
        self.restart_during_read = False
        stream = BytesIO()
        Image.new("RGB", (5, 5), "red").save(stream, format="PNG")
        self.png = stream.getvalue()

    def write(self, text):
        self.commands.append(text)
        if text == "ACQ:STATE RUN":
            self.running = True
            self.count = 0
            self.triggers += 1
        elif text == "TRIG FORCE":
            self.running = False
            self.count = 1
        elif "ACQ:STATE STOP" in text:
            self.running = False

    def query(self, text):
        self.commands.append(text)
        if text.startswith("DATA:SOU CH"):
            assert not self.running
            self.channel = int(text[11])
            self.capture_order.append((self.triggers, self.channel))
            return f'{3 if self.bad_count else 4};0.0001;-0.0001;0;0.01;2;0.1;"s";"V"'
        responses = {
            "*IDN?": f":TEKTRONIX,{self.model},C123456,CF:91.1CT FV:v1.12",
            "HOR:RECO?": "4",
            "HOR:SCA?": "1.0E-4",
            "TRIG:A:LEV:CH2?": "0.25",
            "ACQ:STATE?;:TRIG:STATE?": f"{int(self.running)};" + ("READY" if self.running else "SAVE"),
            "ACQ:STATE?": str(int(self.running)),
            "ACQ:NUMACQ?": str(self.count),
            "*OPC?": "1",
            "*ESR?": "0",
        }
        return responses[text]

    def query_binary_values(self, text, *, datatype, is_big_endian, container, expect_termination):
        assert text == "CURVE?" and not self.running
        assert not expect_termination
        payload = struct.pack(">hhhh", -2*self.channel, 2, 12, 32)
        if self.restart_during_read and self.channel == 4:
            self.running = True
        return from_ieee_block(b"#18" + payload + b"\n", datatype=datatype,
                               is_big_endian=is_big_endian, container=container)

    def read_raw(self):
        size = str(len(self.png)).encode()
        return b"#" + str(len(size)).encode() + size + self.png + b"\n"

    def close(self):
        self.closed = True


@pytest.mark.parametrize("model,address", [
    ("DPO4104B", "192.168.1.20"),
    ("DPO3034", "USB0::0x0699::0x0413::C123456::INSTR"),
])
def test_full_scpi_sequence_with_both_identities(model, address):
    visa = FakeVisa(model)
    scope = TekScope(address, manager=visa)
    scope.configure(Trigger(2, "FALL", 0.25))
    assert scope.identity.model == model
    assert scope.identity.serial == "C123456"
    assert scope.identity.firmware == "v1.12"
    assert not scope.io.read_termination
    for attempt in (1, 2):
        scope.arm()
        assert not scope.ready()
        assert scope.status == "READY"
        scope.force()
        assert scope.ready()
        waves = scope.read_record()
        assert visa.io.capture_order[-4:] == [(attempt, n) for n in range(1, 5)]
        np.testing.assert_allclose(waves[3].time, [-0.0001, 0, 0.0001, 0.0002])
        np.testing.assert_allclose(waves[3].voltage, [0.02, 0.1, 0.2, 0.4])
        assert waves[3].metadata["sample_rate_hz"] == pytest.approx(10000)
    assert scope.screenshot() == visa.io.png
    assert any("TRIG:B:STATE OFF" in command and "TRIG:A:EDGE:SLO FALL" in command
               for command in visa.io.commands)
    assert visa.io.commands[-1].startswith("FILESYSTEM:DELETE ")
    scope.close()
    assert visa.closed and visa.io.closed


def test_reject_stale_bad_length_and_changed_acquisition():
    visa = FakeVisa("DPO4104B")
    scope = TekScope("192.168.1.20", manager=visa)
    scope.configure(Trigger(2, "FALL", 0.25))
    with pytest.raises(IOError, match="没有恰好"):
        scope.ready()
    scope.arm()
    scope.force()
    assert scope.ready()
    visa.io.bad_count = True
    with pytest.raises(IOError, match="记录长度"):
        scope.read_record()
    visa.io.bad_count = False
    visa.io.restart_during_read = True
    with pytest.raises(IOError, match="状态改变"):
        scope.read_record()
    scope.close()


def test_reject_unknown_model_and_bad_address():
    visa = FakeVisa("OTHER")
    with pytest.raises(ValueError, match="不支持"):
        TekScope("192.168.1.20", manager=visa)
    assert visa.closed and visa.io.closed
    assert normalize_resource("192.168.1.20") == "TCPIP0::192.168.1.20::inst0::INSTR"
    with pytest.raises(ValueError):
        normalize_resource("TCPIP::192.168.1.20::4000::SOCKET")
