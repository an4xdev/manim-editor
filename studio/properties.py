"""The properties panel: the selected element's props, the selected key's values and ease,
the selected action or sound, the scene's settings, and `note` fields.

Guards against accidental edits: the wheel changes a spin box or combo box only when it has
focus (otherwise it scrolls the panel), a padlock makes the whole panel read-only, and a
field changed in this session shows a ↶ button that puts its previous value back."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSettings, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from studio import theme
from studio.evaluate import EASES
from studio.model import PRIMITIVES, TRANSFORM_DEFAULTS
from studio.session import Session

ACTIONS = [
    "create",
    "write",
    "fade_in",
    "fade_out",
    "grow",
    "indicate",
    "transform",
    "move_along",
    "counter",
]
KEY_FIELDS = ["x", "y", "scale", "rotation", "opacity", "fill", "stroke", "stroke_width"]


class PropertiesPanel(QScrollArea):
    def __init__(self, session: Session, parent: QWidget | None = None):
        super().__init__(parent)
        self.s = session
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.t = 0.0
        self.fmt = "horizontal"
        self.wheel_needs_focus = True
        self.locked = bool(QSettings("Studio", "Studio").value("properties_locked", False, bool))
        self.previous: dict[tuple, Any] = {}  # (selection, field) -> value before the last edit
        session.selection_changed.connect(self.rebuild)
        session.changed.connect(lambda w: self.rebuild() if w not in ("live",) else None)
        self.rebuild()

    def set_context(self, t: float, fmt: str) -> None:
        self.t, self.fmt = t, fmt

    # ------------------------------------------------------------ building

    def rebuild(self) -> None:
        if self.s.dirty:
            return
        body = QWidget()
        body.setObjectName("panel")
        outer = QVBoxLayout(body)
        outer.setContentsMargins(10, 6, 10, 10)
        outer.setSpacing(4)
        top = QHBoxLayout()
        top.addStretch(1)
        self.lock_button = QToolButton()
        self.lock_button.setCheckable(True)
        self.lock_button.setChecked(self.locked)
        self.lock_button.setIcon(theme.icon("lock-outline" if self.locked else "lock-open-outline"))
        self.lock_button.setToolTip(
            "Unlock the properties" if self.locked else "Lock the properties (read-only)"
        )
        self.lock_button.toggled.connect(self.set_locked)
        top.addWidget(self.lock_button)
        outer.addLayout(top)
        self.content = QWidget()
        lay = QVBoxLayout(self.content)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        outer.addWidget(self.content)
        sel = self.s.selection
        if self.s.scene is None:
            lay.addWidget(QLabel("Open a scene"))
        elif sel.element:
            self._element(lay, sel.element)
            if sel.key is not None:
                self._key(lay, sel.element, sel.key)
            if sel.action is not None and sel.action < len(self.s.doc.get("actions", [])):
                self._action(lay, sel.action)
        elif sel.action is not None and sel.action < len(self.s.doc.get("actions", [])):
            self._action(lay, sel.action)
        elif sel.clip is not None and sel.clip < len(self.s.doc.get("audio", [])):
            self._clip(lay, sel.clip)
        elif sel.camera_key is not None:
            self._camera(lay, sel.camera_key)
        else:
            self._scene(lay)
        outer.addStretch(1)
        self.content.setEnabled(not self.locked)
        for w in self.content.findChildren(QWidget):
            if isinstance(w, QAbstractSpinBox | QComboBox):
                w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            if isinstance(w, QAbstractSpinBox | QComboBox | QLineEdit):
                w.installEventFilter(self)
        # setWidget would delete the old panel at once, possibly from inside the signal of
        # one of its own widgets (a combo box's `activated`), which crashes Qt
        old = self.takeWidget()
        self.setWidget(body)
        if old is not None:
            old.deleteLater()

    def set_locked(self, on: bool) -> None:
        self.locked = on
        QSettings("Studio", "Studio").setValue("properties_locked", on)
        self.rebuild()

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        if (
            e.type() == QEvent.Type.Wheel
            and self.wheel_needs_focus
            and isinstance(obj, QAbstractSpinBox | QComboBox)
            and not obj.hasFocus()
        ):
            QCoreApplication.sendEvent(self.verticalScrollBar(), e)
            return True
        if (
            e.type() == QEvent.Type.ShortcutOverride
            and isinstance(e, QKeyEvent)
            and (
                e.matches(QKeySequence.StandardKey.Undo) or e.matches(QKeySequence.StandardKey.Redo)
            )
        ):
            e.ignore()  # the app's undo / redo, not the text field's own
            return True
        return super().eventFilter(obj, e)

    def _sel_key(self) -> tuple:
        sel = self.s.selection
        return (self.s.scene, sel.element, sel.key, sel.action, sel.clip, sel.camera_key, self.fmt)

    def _heading(self, lay: QVBoxLayout, text: str) -> None:
        h = QLabel(text)
        h.setObjectName("heading")
        lay.addWidget(h)

    def _field(
        self, value: Any, on_change: Any, kind: str | None = None, name: str = ""
    ) -> QWidget:
        """An editor for a JSON value with a ↶ revert button; on_change(new_value) is called
        when it is finished."""
        if not name:
            return self._editor(value, on_change, kind)
        key = (self._sel_key(), name)

        def changed(new: Any) -> None:
            if new != value:
                self.previous[key] = value
                on_change(new)

        row = QWidget()
        row.setObjectName(f"field_{name}")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(2)
        h.addWidget(self._editor(value, changed, kind), 1)
        if key in self.previous and self.previous[key] != value:
            prev = self.previous[key]
            b = QToolButton()
            b.setObjectName("revert")
            b.setIcon(theme.icon("undo-variant"))
            shown = json.dumps(prev, ensure_ascii=False)
            b.setToolTip(f"Put back the previous value: {shown}")
            b.clicked.connect(lambda: changed(prev))
            h.addWidget(b)
        return row

    def _editor(self, value: Any, on_change: Any, kind: str | None = None) -> QWidget:
        kind = kind or (
            "bool"
            if isinstance(value, bool)
            else "int"
            if isinstance(value, int)
            else "number"
            if isinstance(value, float)
            else "text"
            if isinstance(value, str) or value is None
            else "json"
        )
        if kind == "bool":
            w: Any = QCheckBox()
            w.setChecked(bool(value))
            w.toggled.connect(on_change)
            return w
        if kind == "int":
            w = QSpinBox()
            w.setRange(-100000, 100000)
            w.setValue(int(value or 0))
            w.editingFinished.connect(lambda: on_change(w.value()))
            return w
        if kind == "number":
            w = QDoubleSpinBox()
            w.setRange(-1000, 1000)
            w.setDecimals(3)
            w.setSingleStep(0.05)
            w.setValue(float(value or 0))
            w.editingFinished.connect(lambda: on_change(round(w.value(), 3)))
            return w
        if kind == "color":
            w = QComboBox()
            w.setEditable(True)
            names = ["text", "background", *self.s.style.get("colors", {}).keys()]
            w.addItems(names)
            w.setCurrentText("" if value is None else str(value))
            w.lineEdit().editingFinished.connect(lambda: on_change(w.currentText() or None))
            w.activated.connect(lambda _i: on_change(w.currentText() or None))
            return w
        if kind == "text":
            w = QLineEdit("" if value is None else str(value))
            w.editingFinished.connect(lambda: on_change(w.text()))
            return w
        w = QLineEdit(json.dumps(value, ensure_ascii=False))
        w.setObjectName("mono")

        def finish() -> None:
            try:
                on_change(json.loads(w.text()))
                w.setStyleSheet("")
            except json.JSONDecodeError:
                w.setStyleSheet(f"border-color: {theme.TOKENS['error']};")

        w.editingFinished.connect(finish)
        return w

    def _kind_of(self, name: str, value: Any) -> str | None:
        if name in ("fill", "stroke", "color") or name.endswith("_color"):
            return "color"
        if isinstance(value, int | float) and not isinstance(value, bool):
            return "number"
        return None

    # ------------------------------------------------------------ sections

    def _element(self, lay: QVBoxLayout, path: str) -> None:
        ev = self.s.evaluator()
        node = ev.nodes.get(path) if ev else None
        inst = self.s.instance(path)
        self._heading(lay, "Element")
        form = QFormLayout()
        form.addRow("id", QLabel(path))
        form.addRow("use", QLabel(node.use if node else (inst or {}).get("use", "?")))
        lay.addLayout(form)
        if inst is None or "." in path:
            hint = QLabel(
                "A part of a library element: move it with keys, edit it in the element editor."
            )
            hint.setObjectName("muted")
            hint.setWordWrap(True)
            lay.addWidget(hint)
            return
        use = inst["use"]
        if use in PRIMITIVES:
            params: dict[str, Any] = {**PRIMITIVES[use]}
        else:
            spec = self.s.lib.elements.get(use, {}).get("params", {})
            params = {k: v.get("default") for k, v in spec.items()}
            kinds = {k: v.get("type") for k, v in spec.items()}
        params.update({k: v for k, v in TRANSFORM_DEFAULTS.items()})
        props = inst.get("props", {})
        self._heading(lay, "Props")
        form = QFormLayout()
        for name, default in params.items():
            value = props.get(name, default)
            kind = self._kind_of(name, default)
            if use not in PRIMITIVES:
                k = kinds.get(name)
                kind = {
                    "color": "color",
                    "int": "int",
                    "number": "number",
                    "bool": "bool",
                    "string": "text",
                }.get(k or "", kind)

            def setter(v: Any, n: str = name, iid: str = inst["id"]) -> None:
                def fn() -> None:
                    i = self.s.instance(iid)
                    if i is not None:
                        i.setdefault("props", {})[n] = v

                self.s.edit(f"Set {n}", fn)

            form.addRow(name, self._field(value, setter, kind, name))
        lay.addLayout(form)
        note = QLineEdit(inst.get("note", ""))
        note.setPlaceholderText("Note on this element, for Claude")

        def set_note() -> None:
            if note.text() != inst.get("note", ""):
                self.s.edit("Element note", lambda: inst.__setitem__("note", note.text()))

        note.editingFinished.connect(set_note)
        lay.addWidget(note)
        row = QHBoxLayout()
        b_del = QPushButton("Delete element")
        b_del.setIcon(theme.icon("delete-outline"))
        b_del.clicked.connect(lambda: self.s.delete_element(inst["id"]))
        row.addWidget(b_del)
        add = QComboBox()
        add.addItem("Add action at playhead…")
        add.addItems(ACTIONS)

        def add_action(i: int) -> None:
            if i <= 0:
                return
            do = ACTIONS[i - 1]
            extra: dict[str, Any] = {}
            if do == "counter":
                extra = {"from": 0, "to": 1, "decimals": 1, "suffix": ""}
            idx = self.s.add_action(do, inst["id"], self.t, **extra)
            self.s.select(element=inst["id"], action=idx)

        add.activated.connect(add_action)
        row.addWidget(add)
        lay.addLayout(row)

    def _key(self, lay: QVBoxLayout, target: str, index: int) -> None:
        track = self.s.track(target)
        if not track or index >= len(track["keys"]):
            return
        key = track["keys"][index]
        self._heading(lay, f"Key {index + 1} of {len(track['keys'])}")
        form = QFormLayout()

        def set_at(v: Any) -> None:
            self.s.edit("Move key", lambda: key.__setitem__("at", v))

        form.addRow("at", self._field(key["at"], set_at, "json", "at"))
        try:
            when = self.s.timing().resolve(key["at"])
            form.addRow("", QLabel(f"= {when:.2f} s"))
        except ValueError as e:
            err = QLabel(str(e))
            err.setStyleSheet(f"color: {theme.TOKENS['error']};")
            form.addRow("", err)
        values = key.get(self.fmt, {}) if self.fmt == "vertical" else key
        for name in KEY_FIELDS:
            present = name in values or (self.fmt == "vertical" and name in key)
            if not present:
                continue
            v = values.get(name, key.get(name))

            def setter(val: Any, n: str = name) -> None:
                def fn() -> None:
                    if self.fmt == "vertical":
                        key.setdefault("vertical", {})[n] = val
                    else:
                        key[n] = val

                self.s.edit(f"Set {n}", fn)

            form.addRow(
                name
                + (" (9:16)" if self.fmt == "vertical" and name in key.get("vertical", {}) else ""),
                self._field(v, setter, self._kind_of(name, v), name),
            )
        ease = QComboBox()
        ease.addItems(["(none)", *EASES.keys()])
        ease.setCurrentText(key.get("ease") or "(none)")

        def set_ease(_i: int) -> None:
            v = ease.currentText()

            def fn() -> None:
                if v == "(none)":
                    key.pop("ease", None)
                else:
                    key["ease"] = v

            self.s.edit("Set ease", fn)

        ease.activated.connect(set_ease)
        form.addRow("ease", ease)
        lay.addLayout(form)
        add = QComboBox()
        add.addItem("Add value…")
        add.addItems([f for f in KEY_FIELDS if f not in values])

        def add_value(i: int) -> None:
            if i <= 0:
                return
            name = add.itemText(i)
            ev = self.s.evaluator()
            cur = ev.state_at(self.t, self.fmt)[target].get(name) if ev else None
            self.s.edit(
                f"Add {name}",
                lambda: self.s.set_values(
                    target,
                    self.s.timing().resolve(key["at"]),
                    {name: cur if cur is not None else 0},
                    self.fmt,
                ),
            )

        add.activated.connect(add_value)
        lay.addWidget(add)
        note = QLineEdit(key.get("note", ""))
        note.setPlaceholderText("Note on this key, for Claude")
        note.editingFinished.connect(
            lambda: (
                note.text() != key.get("note", "")
                and self.s.edit("Key note", lambda: key.__setitem__("note", note.text()))
            )
        )
        lay.addWidget(note)
        b = QPushButton("Delete key")
        b.setIcon(theme.icon("delete-outline"))
        b.clicked.connect(lambda: self.s.delete_key(target, index))
        lay.addWidget(b)

    def _generic(
        self,
        lay: QVBoxLayout,
        title: str,
        obj: dict,
        order: list[str],
        kinds: dict[str, str],
        on_delete: Any,
    ) -> None:
        self._heading(lay, title)
        form = QFormLayout()
        for name in order:
            if name not in obj and name not in kinds:
                continue

            def setter(v: Any, n: str = name) -> None:
                def fn() -> None:
                    if v in ("", None):
                        obj.pop(n, None)
                    else:
                        obj[n] = v

                self.s.edit(f"Set {n}", fn)

            form.addRow(name, self._field(obj.get(name), setter, kinds.get(name), name))
        lay.addLayout(form)
        b = QPushButton("Delete")
        b.setIcon(theme.icon("delete-outline"))
        b.clicked.connect(on_delete)
        lay.addWidget(b)

    def _action(self, lay: QVBoxLayout, index: int) -> None:
        a = self.s.doc["actions"][index]
        kinds = {"at": "json", "run_time": "json", "into": "text", "path": "text", "note": "text"}
        if a["do"] == "counter":
            kinds.update({"from": "number", "to": "number", "decimals": "int", "suffix": "text"})

        def delete() -> None:
            self.s.edit("Delete action", lambda: self.s.doc["actions"].pop(index))
            self.s.select()

        self._generic(
            lay,
            f"Action: {a['do']} {a['target']}",
            a,
            ["at", "run_time", "into", "path", "from", "to", "decimals", "suffix", "note"],
            kinds,
            delete,
        )

    def _clip(self, lay: QVBoxLayout, index: int) -> None:
        clip = self.s.doc["audio"][index]

        def delete() -> None:
            self.s.edit("Delete sound", lambda: self.s.doc["audio"].pop(index))
            self.s.select()

        self._generic(
            lay,
            "Sound",
            clip,
            ["file", "at", "gain", "note"],
            {"file": "text", "at": "json", "gain": "number", "note": "text"},
            delete,
        )

    def _camera(self, lay: QVBoxLayout, index: int) -> None:
        keys = self.s.doc.get("camera", {}).get("keys", [])
        if index >= len(keys):
            return
        key = keys[index]

        def delete() -> None:
            self.s.edit("Delete camera key", lambda: keys.pop(index))
            self.s.select()

        self._generic(
            lay,
            "Camera key",
            key,
            ["at", "x", "y", "zoom", "ease", "vertical", "note"],
            {
                "at": "json",
                "x": "number",
                "y": "number",
                "zoom": "number",
                "ease": "text",
                "vertical": "json",
                "note": "text",
            },
            delete,
        )

    def _scene(self, lay: QVBoxLayout) -> None:
        doc = self.s.doc
        thumb = self.s.is_thumbnail
        self._heading(lay, f"{'Thumbnail' if thumb else 'Scene'} {self.s.scene}")
        form = QFormLayout()
        vert = QCheckBox("laid out for 9:16 too")
        vert.setChecked("vertical" in doc.get("formats", ["horizontal"]))

        def set_formats(on: bool) -> None:
            self.s.edit(
                "Formats",
                lambda: doc.__setitem__(
                    "formats", ["horizontal", "vertical"] if on else ["horizontal"]
                ),
            )

        vert.toggled.connect(set_formats)
        form.addRow("formats", vert)
        for fmt, options in (
            [] if thumb else (("horizontal", ["line", "none"]), ("vertical", ["karaoke", "none"]))
        ):
            box = QComboBox()
            box.addItems(options)
            box.setCurrentText(doc.get("captions", {}).get(fmt, options[0]))

            def set_cap(_i: int, f: str = fmt, b: QComboBox = box) -> None:
                self.s.edit(
                    "Captions",
                    lambda: doc.setdefault("captions", {}).__setitem__(f, b.currentText()),
                )

            box.activated.connect(set_cap)
            form.addRow(f"captions {fmt}", box)
        dur = QDoubleSpinBox()
        dur.setRange(0, 3600)
        dur.setValue(float(doc.get("duration") or 0))
        dur.setSpecialValueText("from the voice-over")
        dur.editingFinished.connect(
            lambda: self.s.edit(
                "Duration", lambda: doc.__setitem__("duration", round(dur.value(), 2) or None)
            )
        )
        if not thumb:
            form.addRow("duration", dur)
        lay.addLayout(form)
        note = QLineEdit(doc.get("note", ""))
        note.setPlaceholderText(
            f"Note on the {'thumbnail' if thumb else 'scene document'}, for Claude"
        )
        note.editingFinished.connect(
            lambda: (
                note.text() != doc.get("note", "")
                and self.s.edit("Scene note", lambda: doc.__setitem__("note", note.text()))
            )
        )
        lay.addWidget(note)
        add_sound = QPushButton("Add sound at playhead…")
        add_sound.setIcon(theme.icon("music-note-plus"))
        add_sound.clicked.connect(self._add_sound)
        if not thumb:
            lay.addWidget(add_sound)
        hint = QLabel(
            "Add elements with Add or from the Elements list; the camera button renders the "
            "PNGs (1280x720, and 1080x1920 when laid out for 9:16 too)."
            if thumb
            else "Select an element on the canvas or a key on the timeline."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)

    def _add_sound(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        root = self.s.episode.root
        start = root / "sounds"
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Sound",
            str(start if start.exists() else root),
            "Audio (*.wav *.mp3 *.ogg *.flac)",
        )
        if not path:
            return
        try:
            rel = Path(path).resolve().relative_to(root)
        except ValueError:
            self.s.message.emit("Put the sound inside the episode folder (sounds/) first")
            return
        i = self.s.add_clip(rel.as_posix(), self.t, 0.0)
        self.s.select(clip=i)
