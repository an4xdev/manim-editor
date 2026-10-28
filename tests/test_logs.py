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


def test_moving_the_log_folder_switches_the_files(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    logs.setup("INFO", old)
    try:
        assert logs.current_dir() == old
        logs.setup("INFO", new)
        assert logs.current_dir() == new
        logging.getLogger("studio.test").info("after the move")
        for h in logging.getLogger().handlers:
            h.flush()
        assert f"log folder -> {new}" in (old / "studio.log").read_text(encoding="utf-8")
        assert "after the move" not in (old / "studio.log").read_text(encoding="utf-8")
        text = (new / "studio.log").read_text(encoding="utf-8")
        assert "after the move" in text and f"moved here from {old}" in text
        assert (new / "crash.log").exists()
    finally:
        logs.teardown()


def test_log_dir_precedence(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_LOG_DIR", raising=False)
    assert logs.log_dir("") == logs.default_log_dir()
    assert logs.log_dir(str(tmp_path)) == tmp_path
    monkeypatch.setenv("STUDIO_LOG_DIR", str(tmp_path / "env"))
    assert logs.log_dir(str(tmp_path)) == tmp_path / "env"
