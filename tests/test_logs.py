import logging
import sys

from studio import logs


def test_setup_writes_the_log_and_catches_uncaught_exceptions(tmp_path):
    folder = logs.setup("INFO", tmp_path)
    try:
        logging.getLogger("studio.test").info("hello log")
        try:
            raise RuntimeError("boom in a slot")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
        for h in logging.getLogger().handlers:
            h.flush()
        text = (folder / "studio.log").read_text(encoding="utf-8")
        assert "hello log" in text
        assert "uncaught exception" in text
        assert "RuntimeError: boom in a slot" in text
        assert (folder / "crash.log").exists()
    finally:
        logs.teardown()


def test_qt_warnings_go_to_the_log(tmp_path, qapp):
    from PySide6.QtCore import qWarning

    folder = logs.setup("INFO", tmp_path)
    try:
        qWarning("a qt warning")
        for h in logging.getLogger().handlers:
            h.flush()
        assert "a qt warning" in (folder / "studio.log").read_text(encoding="utf-8")
    finally:
        logs.teardown()
