"""Automatic backups of a scene (document, beats, pins) while it is edited, in
`<episode>/media/studio/backups/<scene>/` (git-ignored). Every edit is still saved at once;
backups are a way back further than the undo stack, also after the app was closed."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from studio.episode import Episode, atomic_write

KEEP = 20


@dataclass
class Backup:
    path: Path
    when: datetime
    edits: int
    doc: dict
    beats: list[str]
    timing: dict

    def summary(self) -> str:
        keys = sum(len(t.get("keys", [])) for t in self.doc.get("tracks", []))
        return (
            f"{self.when:%Y-%m-%d %H:%M:%S}  ·  after {self.edits} edits  ·  "
            f"{len(self.doc.get('elements', []))} elements, {keys} keys, "
            f"{len(self.doc.get('actions', []))} actions"
        )


def backup_dir(ep: Episode, scene: str) -> Path:
    return ep.media / "studio" / "backups" / scene


def write_backup(
    ep: Episode, scene: str, doc: dict, beats: list[str], timing: dict, edits: int, keep: int = KEEP
) -> Path:
    folder = backup_dir(ep, scene)
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    path = folder / f"{now:%Y%m%d-%H%M%S-%f}.json"
    data = {"scene": scene, "edits": edits, "doc": doc, "beats": beats, "timing": timing}
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    prune(ep, scene, keep)
    return path


def load_backup(path: Path) -> Backup:
    data = json.loads(path.read_text(encoding="utf-8"))
    when = datetime.strptime(path.stem, "%Y%m%d-%H%M%S-%f")
    return Backup(path, when, int(data.get("edits", 0)), data["doc"], data["beats"], data["timing"])


def list_backups(ep: Episode, scene: str) -> list[Backup]:
    """Newest first; unreadable files are skipped."""
    out = []
    for path in sorted(backup_dir(ep, scene).glob("*.json"), reverse=True):
        try:
            out.append(load_backup(path))
        except (OSError, ValueError, KeyError):
            continue
    return out


def prune(ep: Episode, scene: str, keep: int = KEEP) -> None:
    for path in sorted(backup_dir(ep, scene).glob("*.json"), reverse=True)[keep:]:
        path.unlink(missing_ok=True)
