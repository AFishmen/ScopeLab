"""Transport ownership and one read-only identity probe, before driver selection."""
import ipaddress
import re
import socket
from .models import Identity


class CommandError(ValueError):
    """A command or record was rejected. Stop acquisition without retrying it."""


def normalize_resource(address):
    address = address.strip()
    if not address:
        raise ValueError("请输入仪器 IP 或 VISA 资源")
    if "::" in address and address.upper().startswith(("TCPIP", "USB")):
        if not address.upper().endswith("::INSTR"):
            raise ValueError("请选择 VXI-11 或 USBTMC 的 VISA INSTR 资源")
        return address
    host = address.strip("[]")
    try:
        ip = ipaddress.ip_address(host)
        host = f"[{ip}]" if ip.version == 6 else str(ip)
    except ValueError:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
            raise ValueError("请输入 IP、主机名或完整 VISA 资源") from None
    return f"TCPIP0::{host}::inst0::INSTR"


def resource_manager(backend):
    import pyvisa
    return pyvisa.ResourceManager(backend or "@ivi")


def discover(backend, shared_manager=None):
    manager = shared_manager or resource_manager(backend)
    try:
        return [r for r in manager.list_resources()
                if r.upper().startswith(("TCPIP", "USB")) and r.upper().endswith("::INSTR")]
    finally:
        if shared_manager is None:
            manager.close()


class SocketIO:
    """SCPI port 5025. Text is line framed, arbitrary binary data is length framed."""
    def __init__(self, host, timeout, port=5025):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
            raise ValueError("DSO-X 直连请输入 IPv4 地址或主机名，无需填写端口")
        self.sock = socket.create_connection((host, port), timeout=timeout / 1000)
        self.reader = self.sock.makefile("rb")

    def write(self, command):
        self.sock.sendall(command.encode("ascii") + b"\n")

    def query(self, command):
        self.write(command)
        line = self.reader.readline(8192)
        if not line.endswith(b"\n"):
            raise IOError("LAN 文本响应不完整")
        return line.decode("ascii").strip()

    def read_raw(self):
        header = self.reader.read(2)
        if len(header) != 2 or header[:1] != b"#" or not 49 <= header[1] <= 57:
            raise IOError("LAN IEEE 块头无效")
        digits = header[1] - 48
        size = self.reader.read(digits)
        if len(size) != digits or not size.isdigit() or not 0 < int(size) <= 16*1024*1024:
            raise IOError("LAN IEEE 块长异常")
        data = self.reader.read(int(size))
        if len(data) != int(size) or self.reader.readline(2) not in (b"\n", b"\r\n"):
            raise IOError("LAN 二进制响应不完整")
        return header + size + data

    def close(self):
        try:
            self.reader.close()
        finally:
            self.sock.close()


class Session:
    def __init__(self, address, backend="", timeout=5000, manager=None, *, direct=False, port=5025):
        self.io = self.manager = None
        try:
            if direct:
                self.resource = address.strip()
                self.io = SocketIO(self.resource, timeout, port)
            else:
                self.resource = normalize_resource(address)
                self.manager = manager or resource_manager(backend)
                self.io = self.manager.open_resource(self.resource, open_timeout=timeout)
                self.io.timeout = timeout
                self.io.chunk_size = 1024 * 1024
                self.io.write_termination = "\n"
                self.io.read_termination = None  # use EOM, not embedded LF
            fields = [p.strip() for p in self.io.query("*IDN?").strip().lstrip(":").split(",", 3)]
            if len(fields) != 4 or not all(fields):
                raise ValueError(f"不支持的仪器标识 {fields}")
            if fields[0].upper().startswith("TEK"):
                firmware = re.search(r"FV:\s*([^\s,]+)", fields[3], re.I)
                if firmware:
                    fields[3] = firmware.group(1)
            self.identity = Identity(*fields)
        except Exception:
            self.close()
            raise

    def close(self):
        io, manager = self.io, self.manager
        self.io = self.manager = None
        try:
            if io is not None:
                io.close()
        finally:
            if manager is not None:
                manager.close()
