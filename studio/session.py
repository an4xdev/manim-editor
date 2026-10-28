"""The app's state for one episode: the open scene, its beats and pins, undo, autosave and
file watching. Files are the state: every finished edit is written at once (atomically);
a file changed by someone else (Claude) is reloaded, unless the author has an edit in
progress on that scene, in which case `conflict` is emitted and nothing is merged."""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from studio.anchors import Timing
from studio.episode import (
    ConflictError,
    Episode,
    StalePinError,
    atomic_write,
    beats_version,
    dump_json,
    is_thumbnail,
    pin_is_stale,
    pin_text,
    renumber_pins,
)
from studio.evaluate import Evaluator
from studio.model import (
    Library,
    ModelError,
    element_from_instances,
    element_text,
    new_scene,
    new_thumbnail,
    scene_text,
)

KEY_TOLERANCE = 1 / 30


@dataclass
class Snapshot:
    doc: dict
    beats: list[str]
    timing: dict

    def copy(self) -> Snapshot:
        return Snapshot(copy.deepcopy(self.doc), list(self.beats), copy.deepcopy(self.timing))


class SnapshotCommand(QUndoCommand):
    """Undo/redo between two whole states of a scene (document, beats, pins)."""

    def __init__(self, session: Session, scene: str, before: Snapshot, after: Snapshot, text: str):
        super().__init__(text)
        self.session, self.scene, self.before, self.after = session, scene, before, after
        self.first = True

    def redo(self) -> None:
        if self.first:  # the edit is already applied and saved
            self.first = False
            return
        self.session._restore(self.scene, self.after)

    def undo(self) -> None:
        self.session._restore(self.scene, self.before)


@dataclass
class Selection:
    element: str | None = None  # node path
    key: int | None = None  # index into the element's track keys
    action: int | None = None
    beat: int | None = None
    words: tuple[int, int] | None = None
    clip: int | None = None
    camera_key: int | None = None
    extra: list[str] = field(default_factory=list)  # other selected elements


log = logging.getLogger("studio.session")


class Session(QObject):
    changed = Signal(str)  # "scene" | "beats" | "pins" | "audio" | "style" | "elements" | "episode"
    conflict = Signal(str)  # message; the banner offers keep mine / take disk
    selection_changed = Signal()
    message = Signal(str)
    saved = Signal()  # the open scene's files on disk match memory

    def __init__(self, root: Path | str):
        super().__init__()
        self.episode = Episode(root)
        self.undo = QUndoStack(self)
        self.scene: str | None = None
        self.doc: dict = {}
        self.beats: list[str] = []
        self.timing_data: dict = {"beats": {}, "note": ""}
        self.words_data: dict = {"text": "", "duration": 0.0, "words": []}
        self.selection = Selection()
        self.dirty = False  # an edit in progress (a drag) not yet written
        self.backup_every = 10  # edits between backups (0: no backups); set from Preferences
        self._edits = 0  # edits committed since the scene was opened
        self._written: dict[str, str] = {}
        self._beats_version = ""
        self._ev: Evaluator | None = None
        self._ev_error: str | None = None
        self.lib = Library.load(self.episode.root)
        self.style = self.episode.style()
        self.conflict.connect(lambda m: log.warning(f"conflict: {m}"))
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._on_file_changed)
        self.watcher.directoryChanged.connect(self._on_dir_changed)
        self._watch()

    # ------------------------------------------------------------ files

    def _watch(self) -> None:
        ep = self.episode
        paths = [ep.lector_path, ep.animations_path, ep.timing_path, ep.root / "style.json"]
        paths += list((ep.root / "scenes").glob("*.json"))
        paths += list((ep.root / "thumbnails").glob("*.json"))
        paths += list((ep.root / "audio").glob("*.json"))
        paths += list((ep.root / "elements").glob("*.json"))
        files = [str(p) for p in paths if p.exists()]
        dirs = [
            str(d)
            for d in (
                ep.root,
                ep.root / "scenes",
                ep.root / "thumbnails",
                ep.root / "audio",
                ep.root / "elements",
            )
            if d.exists()
        ]
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        if files:
            self.watcher.addPaths(files)
        if dirs:
            self.watcher.addPaths(dirs)

    def _write(self, path: Path, text: str) -> None:
        atomic_write(path, text)
        self._written[str(path)] = text

    def _ours(self, path: str) -> bool:
        p = Path(path)
        try:
            return p.exists() and self._written.get(path) == p.read_text(encoding="utf-8")
        except OSError:
            return False

    def _on_dir_changed(self, _path: str) -> None:
        # atomic replaces drop file watches: re-add, and pick up new files
        before = set(self.watcher.files())
        self._watch()
        for f in set(self.watcher.files()) - before:
            self._on_file_changed(f)

    def _on_file_changed(self, path: str) -> None:
        if str(Path(path)) not in self.watcher.files() and Path(path).exists():
            self.watcher.addPath(path)
        if self._ours(path):
            return
        self.external_change(Path(path))

    def external_change(self, path: Path) -> None:
        """A file changed on disk by someone else."""
        log.info(f"changed on disk: {path}")
        ep = self.episode
        name = path.name
        if path.parent.name == "elements" or name == "style.json":
            self.lib = Library.load(ep.root)
            self.style = ep.style()
            self._ev = None
            self.changed.emit("elements" if path.parent.name == "elements" else "style")
            return
        if name == "lector.md":
            self.changed.emit("episode")
            return
        if self.scene is None:
            self.changed.emit("episode")
            return
        mine = {
            ep.scene_path(self.scene): "scene",
            ep.animations_path: "beats",
            ep.timing_path: "pins",
            ep.audio_json(self.scene): "audio",
        }
        what = mine.get(path)
        if what is None:
            self.changed.emit("episode")
            return
        if what == "beats" and ep.all_beats().get(self.scene, []) == self.beats:
            return
        if what == "pins" and ep.scene_timing(self.scene) == self.timing_data:
            return
        if self.dirty:
            self.conflict.emit(f"{path.name} changed on disk while you were editing {self.scene}")
            return
        self.reload()

    def reload(self) -> None:
        """Take disk: reload the open scene, dropping any edit in progress."""
        self.dirty = False
        if self.scene:
            self.open_scene(self.scene, keep_selection=True)

    def keep_mine(self) -> None:
        """Keep mine: write the in-memory state over what is on disk."""
        self.dirty = False
        self._save(force=True)

    # ------------------------------------------------------------ scenes

    def scenes(self) -> list[str]:
        return self.episode.scenes()

    def open_scene(self, scene: str, keep_selection: bool = False) -> None:
        ep = self.episode
        self.scene = scene
        path = ep.scene_path(scene)
        if path.exists():
            text = path.read_text(encoding="utf-8")
            self.doc = json.loads(text)
        else:
            self.doc = new_thumbnail(scene) if is_thumbnail(scene) else new_scene(scene)
        self.beats = ep.all_beats().get(scene, [])
        self._beats_version = beats_version(self.beats)
        self.timing_data = ep.scene_timing(scene)
        self.words_data = ep.words(scene) or {"text": "", "duration": 0.0, "words": []}
        self.lib = Library.load(ep.root)
        self.style = ep.style()
        self._ev = None
        self.dirty = False
        self._edits = 0
        if not keep_selection:
            self.selection = Selection()
            self.undo.clear()
        self.changed.emit("scene")
        self.selection_changed.emit()

    @property
    def is_thumbnail(self) -> bool:
        """A thumbnail is open: one frame, no beats, pins or voice."""
        return self.scene is not None and is_thumbnail(self.scene)

    def new_thumbnail(self, thumb: str) -> None:
        """Create a blank thumbnail document and open it."""
        if not is_thumbnail(thumb):
            raise ValueError(f"{thumb!r}: lowercase letters, digits, - and _ (start with a letter)")
        path = self.episode.scene_path(thumb)
        if path.exists():
            raise ValueError(f"thumbnail {thumb!r} exists")
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write(path, scene_text(new_thumbnail(thumb)))
        self.open_scene(thumb)

    @property
    def words(self) -> list[dict]:
        return self.words_data.get("words", [])

    def timing(self) -> Timing:
        duration = float(self.words_data.get("duration") or 0.0)
        if self.doc.get("duration"):
            duration = max(duration, float(self.doc["duration"]))
        return Timing(self.scene or "", self.words, self.timing_data["beats"], duration or 5.0)

    def evaluator(self) -> Evaluator | None:
        if self._ev is None:
            try:
                self._ev = Evaluator(self.doc, self.timing(), self.lib, self.style)
                self._ev_error = None
            except (ModelError, KeyError, ValueError, StalePinError) as e:
                self._ev_error = str(e)
                return None
        return self._ev

    @property
    def evaluator_error(self) -> str | None:
        return self._ev_error

    @property
    def duration(self) -> float:
        return self.timing().duration

    def audio_stale(self, scene: str | None = None) -> bool:
        return self.episode.audio_stale(scene or self.scene or "")

    def stale_pins(self) -> list[int]:
        return sorted(
            int(n) for n, p in self.timing_data["beats"].items() if pin_is_stale(p, self.words)
        )

    # ------------------------------------------------------------ editing

    def snapshot(self) -> Snapshot:
        return Snapshot(self.doc, self.beats, self.timing_data).copy()

    def begin(self) -> Snapshot:
        """Start an interactive edit (a drag): changes go to memory until commit()."""
        self.dirty = True
        return self.snapshot()

    def live(self) -> None:
        """The document changed in memory during an interactive edit."""
        self._ev = None
        self.changed.emit("live")

    def commit(self, before: Snapshot, text: str) -> None:
        self.dirty = False
        after = self.snapshot()
        if (after.doc, after.beats, after.timing) == (before.doc, before.beats, before.timing):
            return
        log.info(f"edit {self.scene}: {text}")
        self._backup(before, after)
        self._save()
        self.undo.push(SnapshotCommand(self, self.scene or "", before, after, text))
        self._ev = None
        self.changed.emit("scene")

    def _backup(self, before: Snapshot, after: Snapshot) -> None:
        """A backup of the state before the first edit, then one every backup_every edits."""
        if not self.backup_every or self.scene is None:
            return
        from studio.backups import write_backup

        try:
            if self._edits == 0:
                write_backup(self.episode, self.scene, before.doc, before.beats, before.timing, 0)
            self._edits += 1
            if self._edits % self.backup_every == 0:
                write_backup(
                    self.episode, self.scene, after.doc, after.beats, after.timing, self._edits
                )
        except OSError as e:
            log.warning(f"backup of {self.scene} failed: {e}")

    def restore_backup(self, path: Path) -> None:
        """Put a backup's document, beats and pins back, as one undoable edit."""
        from studio.backups import load_backup

        b = load_backup(path)

        def fn() -> None:
            self.doc, self.beats = b.doc, list(b.beats)
            self.timing_data = b.timing

        self.edit(f"Restore backup {b.when:%H:%M:%S}", fn)
        self.changed.emit("beats")
        self.selection_changed.emit()

    def edit(self, text: str, fn: Any) -> Any:
        """Apply fn() to the in-memory state as one undoable, autosaved edit."""
        before = self.snapshot()
        result = fn()
        self.commit(before, text)
        return result

    def _restore(self, scene: str, snap: Snapshot) -> None:
        if scene != self.scene:
            self.open_scene(scene)
        s = snap.copy()
        self.doc, self.beats, self.timing_data = s.doc, s.beats, s.timing
        self._save(force=True)
        self._ev = None
        self.changed.emit("scene")
        self.selection_changed.emit()

    def _save(self, force: bool = False) -> None:
        ep, scene = self.episode, self.scene
        if scene is None:
            return
        path = ep.scene_path(scene)
        text = scene_text(self.doc)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            self._write(path, text)
            if str(path) not in self.watcher.files():
                self.watcher.addPath(str(path))
        if is_thumbnail(scene):  # a thumbnail has no beats or pins
            self.saved.emit()
            return
        on_disk = ep.all_beats().get(scene, [])
        if on_disk != self.beats:
            if not force and beats_version(on_disk) != self._beats_version:
                self.conflict.emit("animations.md changed on disk since it was loaded")
                return
            try:
                ep.save_beats(scene, self.beats, beats_version(on_disk))
            except ConflictError as e:
                self.conflict.emit(str(e))
                return
            self._written[str(ep.animations_path)] = ep.animations_path.read_text(encoding="utf-8")
        self._beats_version = beats_version(self.beats)
        timing = ep.timing()
        if timing.get(scene) != self.timing_data:
            timing[scene] = self.timing_data
            self._write(ep.timing_path, dump_json(timing))
        self.saved.emit()

    # ------------------------------------------------------------ beats and pins

    def set_beats(
        self, beats: list[str], order: list[int | None], text: str = "Edit beats"
    ) -> None:
        """New beat list; order[i] is the old number of new beat i+1 (None when added)."""
        if any(not b.strip() for b in beats):
            raise ValueError("a beat may not be empty")

        def fn() -> None:
            self.beats = list(beats)
            self.timing_data["beats"] = renumber_pins(self.timing_data["beats"], order)

        self.edit(text, fn)
        self.changed.emit("beats")

    def add_beat(self, text: str = "New beat.", after: int | None = None) -> int:
        n = len(self.beats) if after is None else after
        order: list[int | None] = list(range(1, len(self.beats) + 1))
        order.insert(n, None)
        beats = list(self.beats)
        beats.insert(n, text)
        self.set_beats(beats, order, "Add beat")
        return n + 1

    def delete_beat(self, n: int) -> None:
        order: list[int | None] = [i for i in range(1, len(self.beats) + 1) if i != n]
        self.set_beats([b for i, b in enumerate(self.beats, 1) if i != n], order, "Delete beat")

    def move_beat(self, n: int, delta: int) -> int:
        m = n + delta
        if not 1 <= m <= len(self.beats):
            return n
        order: list[int | None] = list(range(1, len(self.beats) + 1))
        order[n - 1], order[m - 1] = order[m - 1], order[n - 1]
        beats = list(self.beats)
        beats[n - 1], beats[m - 1] = beats[m - 1], beats[n - 1]
        self.set_beats(beats, order, "Reorder beats")
        return m

    def reword_beat(self, n: int, text: str) -> None:
        beats = list(self.beats)
        beats[n - 1] = text
        self.set_beats(beats, list(range(1, len(beats) + 1)), "Reword beat")

    def pin(self, n: int, start: int, end: int) -> None:
        if start > end:
            start, end = end, start
        start = max(0, start)
        end = min(len(self.words) - 1, end)

        def fn() -> None:
            pin = self.timing_data["beats"].setdefault(
                str(n), {"from": None, "to": None, "text": "", "note": ""}
            )
            pin.update({"from": start, "to": end, "text": pin_text(self.words, start, end)})

        self.edit(f"Pin beat {n}", fn)
        self.changed.emit("pins")

    def nudge_pin(self, n: int, edge: str, delta: int) -> None:
        pin = self.timing_data["beats"].get(str(n)) or {}
        if pin.get("from") is None:
            return
        a, b = pin["from"], pin["to"]
        if edge == "start":
            a += delta
        elif edge == "end":
            b += delta
        else:
            a, b = a + delta, b + delta
        if 0 <= a <= b < len(self.words):
            self.pin(n, a, b)

    def set_note(self, note: str, beat: int | None = None) -> None:
        def fn() -> None:
            if beat is None:
                self.timing_data["note"] = note
            else:
                pin = self.timing_data["beats"].setdefault(
                    str(beat), {"from": None, "to": None, "text": "", "note": ""}
                )
                pin["note"] = note

        self.edit("Edit note", fn)

    # ------------------------------------------------------------ elements, keys, actions

    def track(self, target: str, create: bool = False) -> dict | None:
        for t in self.doc.setdefault("tracks", []):
            if t["target"] == target:
                return t
        if create:
            t = {"target": target, "keys": []}
            self.doc["tracks"].append(t)
            return t
        return None

    def key_index_at(self, target: str, t: float) -> int | None:
        track = self.track(target)
        if not track:
            return None
        timing = self.timing()
        for i, key in enumerate(track["keys"]):
            try:
                if abs(timing.resolve(key["at"]) - t) <= KEY_TOLERANCE:
                    return i
            except (ValueError, StalePinError):
                continue
        return None

    def set_values(
        self, target: str, t: float, values: dict[str, Any], fmt: str = "horizontal"
    ) -> int:
        """Change the key at t, or add one anchored to the word under t. In 9:16 the values
        go into the key's `vertical` override. In memory; wrap in edit() or begin/commit."""
        track = self.track(target, create=True)
        assert track is not None
        i = self.key_index_at(target, t)
        if i is None:
            key: dict[str, Any] = {"at": self.timing().anchor_for_time(t)}
            track["keys"].append(key)
            timing = self.timing()

            def when(k: dict) -> float:
                try:
                    return timing.resolve(k["at"])
                except (ValueError, StalePinError):
                    return 0.0

            track["keys"].sort(key=when)
            i = track["keys"].index(key)
        key = track["keys"][i]
        rounded = {k: round(v, 3) if isinstance(v, float) else v for k, v in values.items()}
        if fmt == "vertical":
            key.setdefault("vertical", {}).update(rounded)
        else:
            key.update(rounded)
        self._ev = None
        return i

    def move_key(self, target: str, index: int, at: dict) -> None:
        track = self.track(target)
        if track:
            track["keys"][index]["at"] = at
            self._ev = None

    def delete_key(self, target: str, index: int) -> None:
        def fn() -> None:
            track = self.track(target)
            if track:
                del track["keys"][index]
                if not track["keys"]:
                    self.doc["tracks"].remove(track)

        self.edit("Delete key", fn)
        self.selection.key = None
        self.selection_changed.emit()

    def add_element(
        self, use: str, element_id: str | None = None, props: dict | None = None
    ) -> str:
        ids = {e["id"] for e in self.doc.get("elements", [])}
        base = element_id or use
        new_id, n = base, 2
        while new_id in ids:
            new_id, n = f"{base}{n}", n + 1
        inst = {"id": new_id, "use": use, "props": props or {}}
        self.edit(f"Add {use}", lambda: self.doc.setdefault("elements", []).append(inst))
        return new_id

    def delete_element(self, element_id: str) -> None:
        def fn() -> None:
            self.doc["elements"] = [e for e in self.doc["elements"] if e["id"] != element_id]
            self.doc["tracks"] = [
                t
                for t in self.doc.get("tracks", [])
                if t["target"] != element_id and not t["target"].startswith(element_id + ".")
            ]
            self.doc["actions"] = [
                a for a in self.doc.get("actions", []) if a["target"] != element_id
            ]

        self.edit(f"Delete {element_id}", fn)
        self.selection = Selection()
        self.selection_changed.emit()

    def instance(self, element_id: str) -> dict | None:
        root = element_id.split(".")[0]
        return next((e for e in self.doc.get("elements", []) if e["id"] == root), None)

    def add_action(self, do: str, target: str, t: float, **extra: Any) -> int:
        action = {"at": self.timing().anchor_for_time(t), "do": do, "target": target, **extra}

        def fn() -> int:
            self.doc.setdefault("actions", []).append(action)
            return len(self.doc["actions"]) - 1

        return self.edit(f"Add {do}", fn)

    def add_clip(self, file: str, t: float, gain: float = 0.0) -> int:
        clip = {"file": file, "at": self.timing().anchor_for_time(t), "gain": gain}

        def fn() -> int:
            self.doc.setdefault("audio", []).append(clip)
            return len(self.doc["audio"]) - 1

        return self.edit("Add sound", fn)

    def set_camera(self, t: float, values: dict[str, float], fmt: str = "horizontal") -> None:
        def fn() -> None:
            keys = self.doc.setdefault("camera", {}).setdefault("keys", [])
            timing = self.timing()
            for key in keys:
                try:
                    if abs(timing.resolve(key["at"]) - t) <= KEY_TOLERANCE:
                        break
                except (ValueError, StalePinError):
                    continue
            else:
                key = {"at": timing.anchor_for_time(t)}
                keys.append(key)
            if fmt == "vertical":
                key.setdefault("vertical", {}).update(values)
            else:
                key.update(values)

        self.edit("Camera key", fn)

    # ------------------------------------------------------------ element library

    def save_element(self, element: dict, where: str = "episode") -> Path:
        from studio.model import LIBRARY_DIR

        folder = self.episode.root / "elements" if where == "episode" else LIBRARY_DIR
        path = folder / f"{element['id']}.json"
        self._write(path, element_text(element))
        self.lib = Library.load(self.episode.root)
        self._ev = None
        self.changed.emit("elements")
        return path

    def make_element(self, element_id: str, ids: list[str], where: str = "episode") -> Path:
        insts = [i for i in self.doc["elements"] if i["id"] in ids]
        element = element_from_instances(element_id, insts)
        path = self.save_element(element, where)
        cx = sum(i.get("props", {}).get("x", 0.0) for i in insts) / max(1, len(insts))
        cy = sum(i.get("props", {}).get("y", 0.0) for i in insts) / max(1, len(insts))

        def fn() -> None:
            first = self.doc["elements"].index(insts[0])
            self.doc["elements"] = [e for e in self.doc["elements"] if e["id"] not in ids]
            self.doc["elements"].insert(
                first,
                {
                    "id": element_id,
                    "use": element_id,
                    "props": {"x": round(cx, 3), "y": round(cy, 3)},
                },
            )

        self.edit(f"Make element {element_id}", fn)
        return path

    # ------------------------------------------------------------ helpers for the UI

    def select(self, **kw: Any) -> None:
        self.selection = Selection(**kw)
        self.selection_changed.emit()

    def scene_note(self) -> str:
        return self.doc.get("note", "")

    def ask_claude_prompt(self, kind: str = "auto") -> str:
        from studio.prompts import prompt_for

        return prompt_for(self, kind)
