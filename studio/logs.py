"""The app's log: a rotating `studio.log`, a `crash.log` for hard crashes (faulthandler),
uncaught Python exceptions and Qt's own warnings, all in one place. The folder is the
platform's app data folder (`logs/`), the folder chosen in Preferences, or `STUDIO_LOG_DIR`
when set (in that order of precedence, last wins)."""

from __future__ import annotations

import contextlib
import faulthandler
import logging
import os
import platform
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, TextIO

from PySide6.QtCore import QObject, QStandardPaths, QtMsgType, Signal, qInstallMessageHandler

log = logging.getLogger("studio")

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_crash_file: TextIO | None = None
_current: Path | None = None


def default_log_dir() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return Path(base or Path.home()) / "Studio" / "logs"


def log_dir(custom: str = "") -> Path:
    """STUDIO_LOG_DIR, else the folder chosen in Preferences, else the default."""
    env = os.environ.get("STUDIO_LOG_DIR")
    if env:
        return Path(env)
    return Path(custom).expanduser() if custom else default_log_dir()


def current_dir() -> Path | None:
    """The folder setup() is writing to (None before setup)."""
    return _current


class LogBridge(QObject):
    """Log records as a Qt signal, for the Log dock."""

    record = Signal(str, int)


class QtLogHandler(logging.Handler):
    def __init__(self, bridge: LogBridge):
        super().__init__(logging.WARNING)
        self.bridge = bridge
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(RuntimeError):  # the bridge was deleted with the window
            self.bridge.record.emit(self.format(record), record.levelno)


_QT_LEVELS = {
    QtMsgType.QtDebugMsg: logging.DEBUG,
    QtMsgType.QtInfoMsg: logging.INFO,
    QtMsgType.QtWarningMsg: logging.WARNING,
    QtMsgType.QtCriticalMsg: logging.ERROR,
    QtMsgType.QtFatalMsg: logging.CRITICAL,
}


def _qt_message(kind: QtMsgType, context: Any, message: str) -> None:
    where = f" ({context.file}:{context.line})" if context and context.file else ""
    logging.getLogger("qt").log(_QT_LEVELS.get(kind, logging.WARNING), f"{message}{where}")


def _excepthook(kind: type[BaseException], value: BaseException, tb: Any) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, value, tb)
        return
    log.critical("uncaught exception", exc_info=(kind, value, tb))


def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    if args.exc_type is SystemExit or args.exc_value is None:
        return
    log.critical(
        f"uncaught exception in thread {args.thread.name if args.thread else '?'}",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def setup(level: str = "INFO", directory: Path | None = None) -> Path:
    """Configure logging, or move it to another folder; returns the log folder. Raises
    OSError (and changes nothing) when the folder cannot be written."""
    global _crash_file, _current
    folder = directory or log_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "studio.log").open("a", encoding="utf-8").close()
    if _current is not None and _current != folder:
        log.info(f"log folder -> {folder}")
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_studio", False):
            root.removeHandler(h)
            h.close()
    file = RotatingFileHandler(
        folder / "studio.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file.setFormatter(logging.Formatter(FORMAT))
    file._studio = True  # type: ignore[attr-defined]
    stderr = logging.StreamHandler()
    stderr.setFormatter(logging.Formatter(FORMAT))
    stderr.setLevel(logging.WARNING)
    stderr._studio = True  # type: ignore[attr-defined]
    root.addHandler(file)
    root.addHandler(stderr)
    set_level(level)
    if _crash_file is not None:
        _crash_file.close()
    _crash_file = open(folder / "crash.log", "a", encoding="utf-8")  # noqa: SIM115
    faulthandler.enable(_crash_file, all_threads=True)
    previous, _current = _current, folder
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    qInstallMessageHandler(_qt_message)
    from PySide6 import __version__ as pyside

    if previous is not None:
        log.info(f"log folder moved here from {previous}")
        return folder
    log.info(
        f"start: Python {platform.python_version()}, PySide6 {pyside}, {platform.platform()}, "
        f"QT_QPA_PLATFORM={os.environ.get('QT_QPA_PLATFORM', '')}, "
        f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '')}"
    )
    return folder


def set_level(level: str) -> None:
    logging.getLogger().setLevel(getattr(logging, level.upper(), logging.INFO))


def attach(bridge: LogBridge) -> QtLogHandler:
    handler = QtLogHandler(bridge)
    logging.getLogger().addHandler(handler)
    return handler


def detach(handler: logging.Handler) -> None:
    logging.getLogger().removeHandler(handler)


def teardown() -> None:
    """Undo setup() (tests)."""
    global _crash_file, _current
    _current = None
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_studio", False):
            root.removeHandler(h)
            h.close()
    qInstallMessageHandler(None)
    sys.excepthook = sys.__excepthook__
    threading.excepthook = threading.__excepthook__
    faulthandler.disable()
    if _crash_file is not None:
        _crash_file.close()
        _crash_file = None
