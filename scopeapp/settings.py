import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths


def application_settings():
    return QSettings("ScopeLab", "DPO ScopeLab")


def default_data():
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)) / "DPO ScopeLab"


def configure_logging():
    path = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    path.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path / "scope.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("scopeapp")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger
