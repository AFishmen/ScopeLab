"""Identify through the already opened connection. No cross-vendor setup commands."""
from .session import Session
from .tek import TekScope
from .infiniivision import InfiniiVision


def open_scope(address, backend="", timeout=5000, screen_drive="", manager=None, *, direct=False, port=5025):
    session = Session(address, backend, timeout, manager, direct=direct, port=port)
    try:
        if InfiniiVision.matches(session.identity):
            return InfiniiVision(session)
        if direct:
            raise ValueError(f"5025 专用模式要求 DSO-X 3034A，收到 {session.identity.model}")
        return TekScope(address, screen_drive=screen_drive, session=session)
    except Exception:
        session.close()
        raise
