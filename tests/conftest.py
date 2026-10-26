import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "demo"


@pytest.fixture
def demo(tmp_path) -> Path:
    """A writable copy of the demo episode (without renders)."""
    dest = tmp_path / "demo"
    shutil.copytree(DEMO, dest, ignore=shutil.ignore_patterns("media", "__pycache__"))
    return dest


def words(*items, paragraph=0):
    """words(("You", 0.0, 0.2), ...) -> word dicts."""
    return [{"word": w, "start": s, "end": e, "paragraph": paragraph} for w, s, e in items]
