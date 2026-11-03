import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"


@pytest.fixture(autouse=True, scope="session")
def private_settings(tmp_path_factory):
    """QSettings("Studio", "Studio") goes to a temporary folder: tests never touch the
    author's window layout or preferences."""
    from PySide6.QtCore import QSettings

    for fmt in (QSettings.Format.NativeFormat, QSettings.Format.IniFormat):
        QSettings.setPath(fmt, QSettings.Scope.UserScope, str(tmp_path_factory.mktemp("settings")))


@pytest.fixture
def demo(tmp_path, monkeypatch) -> Path:
    """A writable copy of the demo episode (without renders), with a copy of the element
    library, so tests that save elements leave the real one alone."""
    from studio import model

    dest = tmp_path / "demo"
    shutil.copytree(DEMO, dest, ignore=shutil.ignore_patterns("media", "__pycache__"))
    lib = tmp_path / "library"
    shutil.copytree(model.LIBRARY_DIR, lib)
    monkeypatch.setattr(model, "LIBRARY_DIR", lib)
    return dest


def words(*items, paragraph=0):
    """words(("You", 0.0, 0.2), ...) -> word dicts."""
    return [{"word": w, "start": s, "end": e, "paragraph": paragraph} for w, s, e in items]
