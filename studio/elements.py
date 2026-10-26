"""The element editor: the same drawing on one element, a child list, a parameter table,
"Save to episode" / "Save to library"."""

from __future__ import annotations

import contextlib
import copy
import json
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTransform
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from studio import theme
from studio.canvas import PAINTERS, q_image, q_svg
from studio.geometry import local_box, transform_box, union
from studio.model import PRIMITIVES, Library, ModelError, Node, expand, schema_errors
from studio.session import Session

PARAM_TYPES = ["color", "number", "int", "string", "bool"]
ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")


class ElementView(QWidget):
    """Draws an element with its parameter defaults, centred; drag a part to move it."""

    moved = Signal(int, float, float)  # child index, new x, new y
    picked = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.element: dict = {"id": "x", "children": []}
        self.lib = Library()
        self.ep_style: dict = {}
        self.root = Path()
        self.selected: int | None = None
        self.zoom = 120.0
        self._drag: tuple[int, QPointF, float, float] | None = None
        self.setMinimumSize(360, 300)

    def set_element(self, element: dict, lib: Library, style: dict, root: Any) -> None:
        self.element, self.lib, self.ep_style, self.root = element, lib, style, root
        self.update()

    def nodes(self) -> list[Node]:
        lib = Library(dict(self.lib.elements), dict(self.lib.origin))
        lib.elements[self.element["id"]] = self.element
        try:
            return expand({"id": "el", "use": self.element["id"]}, lib)[0].children
        except (ModelError, KeyError, RecursionError):
            return []

    def view(self) -> QTransform:
        tr = QTransform()
        tr.translate(self.width() / 2, self.height() / 2)
        tr.scale(self.zoom, -self.zoom)
        return tr

    def paintEvent(self, _e: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(self.ep_style.get("background", theme.TOKENS["bg"])))
        p.setPen(QPen(QColor(255, 255, 255, 25), 1))
        step = self.zoom * 0.5
        cx, cy = self.width() / 2, self.height() / 2
        for i in range(-40, 41):
            p.drawLine(QPointF(cx + i * step, 0), QPointF(cx + i * step, self.height()))
            p.drawLine(QPointF(0, cy + i * step), QPointF(self.width(), cy + i * step))
        p.setPen(QPen(QColor(255, 255, 255, 60), 1))
        p.drawLine(QPointF(cx, 0), QPointF(cx, self.height()))
        p.drawLine(QPointF(0, cy), QPointF(self.width(), cy))
        p.setTransform(self.view())
        for node in self.nodes():
            self._draw(p, node)
        p.resetTransform()
        if self.selected is not None:
            box = self.child_box(self.selected)
            if box:
                tr = self.view()
                r = QRectF(
                    tr.map(QPointF(box[0], box[1])), tr.map(QPointF(box[2], box[3]))
                ).normalized()
                p.setPen(QPen(QColor(theme.TOKENS["accent"]), 1.2))
                p.drawRect(r)
        p.end()

    def _draw(self, p: QPainter, node: Node) -> None:
        props = node.props
        p.save()
        p.translate(props["x"], props["y"])
        p.rotate(props["rotation"])
        p.scale(props["scale"], props["scale"])
        if node.kind == "group":
            for c in node.children:
                self._draw(p, c)
        elif node.kind in ("image", "svg"):
            (q_image if node.kind == "image" else q_svg)(
                p, props, self.ep_style, props["opacity"], None, self.root
            )
        else:
            with contextlib.suppress(KeyError, TypeError, ValueError):
                PAINTERS[node.kind](p, props, self.ep_style, props["opacity"], None)
        p.restore()

    def _box(self, node: Node, x: float = 0, y: float = 0, s: float = 1) -> list:
        props = node.props
        nx, ny, ns = x + props["x"] * s, y + props["y"] * s, s * props["scale"]
        if node.kind == "group":
            return [b for c in node.children for b in self._box(c, nx, ny, ns)]
        box = local_box(node.kind, props)
        return [transform_box(box, nx, ny, ns, props["rotation"])] if box else []

    def child_box(self, index: int) -> tuple | None:
        if index >= len(self.element["children"]):
            return None
        pattern = re.compile(rf"el\.{re.escape(self.element['children'][index]['id'])}\d*")
        return union([b for n in self.nodes() if pattern.fullmatch(n.path) for b in self._box(n)])

    def mousePressEvent(self, e: Any) -> None:
        inv, _ = self.view().inverted()
        u = inv.map(e.position())
        for i in reversed(range(len(self.element["children"]))):
            b = self.child_box(i)
            if b and b[0] - 0.05 <= u.x() <= b[2] + 0.05 and b[1] - 0.05 <= u.y() <= b[3] + 0.05:
                self.selected = i
                self.picked.emit(i)
                props = self.element["children"][i].get("props", {})
                x, y = props.get("x", 0.0), props.get("y", 0.0)
                self._drag = (
                    i,
                    e.position(),
                    float(x) if isinstance(x, int | float) else 0.0,
                    float(y) if isinstance(y, int | float) else 0.0,
                )
                self.update()
                return

    def mouseMoveEvent(self, e: Any) -> None:
        if self._drag is None:
            return
        i, start, x, y = self._drag
        dx = (e.position().x() - start.x()) / self.zoom
        dy = -(e.position().y() - start.y()) / self.zoom
        self.moved.emit(i, round(x + dx, 3), round(y + dy, 3))

    def mouseReleaseEvent(self, _e: Any) -> None:
        self._drag = None

    def wheelEvent(self, e: Any) -> None:
        self.zoom = min(max(self.zoom * (1.1 if e.angleDelta().y() > 0 else 1 / 1.1), 20), 800)
        self.update()


class ElementEditor(QDialog):
    def __init__(
        self, session: Session, element: dict | None = None, parent: QWidget | None = None
    ):
        super().__init__(parent)
        self.s = session
        self.setWindowTitle("Element editor")
        self.resize(1100, 680)
        self.element: dict[str, Any] = (
            copy.deepcopy(element)
            if element
            else {"id": "my_element", "params": {}, "children": [], "note": ""}
        )
        self.element.setdefault("params", {})
        self.element.setdefault("children", [])
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("id"))
        self.id_edit = QLineEdit(self.element["id"])
        self.id_edit.editingFinished.connect(self._rename)
        top.addWidget(self.id_edit)
        self.desc = QLineEdit(self.element.get("description", ""))
        self.desc.setPlaceholderText("description")
        self.desc.editingFinished.connect(
            lambda: self.element.__setitem__("description", self.desc.text())
        )
        top.addWidget(self.desc, 2)
        lay.addLayout(top)

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        h = QLabel("Children")
        h.setObjectName("heading")
        ll.addWidget(h)
        self.child_list = QListWidget()
        self.child_list.currentRowChanged.connect(self._pick)
        ll.addWidget(self.child_list, 1)
        row = QHBoxLayout()
        self.add_kind = QComboBox()
        self.add_kind.addItems(
            [k for k in PRIMITIVES if k != "group"] + sorted(self.s.lib.elements)
        )
        row.addWidget(self.add_kind, 1)
        b_add = QToolButton()
        b_add.setIcon(theme.icon("plus"))
        b_add.setToolTip("Add a child")
        b_add.clicked.connect(self._add_child)
        row.addWidget(b_add)
        for icon, tip, fn in (
            ("arrow-up", "Up", lambda: self._move(-1)),
            ("arrow-down", "Down", lambda: self._move(1)),
            ("delete-outline", "Delete", self._delete),
        ):
            b = QToolButton()
            b.setIcon(theme.icon(icon))
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        ll.addLayout(row)
        split.addWidget(left)

        self.view = ElementView()
        self.view.moved.connect(self._moved)
        self.view.picked.connect(self.child_list.setCurrentRow)
        split.addWidget(self.view)

        right = QWidget()
        rl = QVBoxLayout(right)
        h = QLabel("Child")
        h.setObjectName("heading")
        rl.addWidget(h)
        self.child_form = QFormLayout()
        rl.addLayout(self.child_form)
        h2 = QLabel("Parameters")
        h2.setObjectName("heading")
        rl.addWidget(h2)
        self.params = QTableWidget(0, 3)
        self.params.setHorizontalHeaderLabels(["name", "type", "default"])
        self.params.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.params.verticalHeader().hide()
        self.params.itemChanged.connect(self._params_changed)
        rl.addWidget(self.params, 1)
        prow = QHBoxLayout()
        bp = QPushButton("Add parameter")
        bp.clicked.connect(self._add_param)
        prow.addWidget(bp)
        bp = QPushButton("Remove")
        bp.clicked.connect(self._remove_param)
        prow.addWidget(bp)
        rl.addLayout(prow)
        hint = QLabel(
            "Use $name in a child's prop to substitute a parameter; repeat + spread "
            'lay out copies evenly, e.g. repeat "$lights", spread {"x": [-0.3, 0.3]}.'
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        rl.addWidget(hint)
        split.addWidget(right)
        split.setSizes([220, 520, 360])
        lay.addWidget(split, 1)

        bottom = QHBoxLayout()
        self.status = QLabel("")
        self.status.setObjectName("muted")
        bottom.addWidget(self.status, 1)
        b_ep = QPushButton("Save to episode")
        b_ep.setObjectName("primary")
        b_ep.clicked.connect(lambda: self._save("episode"))
        b_lib = QPushButton("Save to library")
        b_lib.clicked.connect(lambda: self._save("library"))
        b_close = QPushButton("Close")
        b_close.clicked.connect(self.reject)
        for w in (b_lib, b_ep, b_close):
            bottom.addWidget(w)
        lay.addLayout(bottom)
        self._refresh()

    # ------------------------------------------------------------ state

    def _refresh(self, keep: int | None = None) -> None:
        row = self.child_list.currentRow() if keep is None else keep
        self.child_list.blockSignals(True)
        self.child_list.clear()
        for c in self.element["children"]:
            rep = f" ×{c['repeat']}" if "repeat" in c else ""
            self.child_list.addItem(f"{c['id']}  ·  {c['use']}{rep}")
        self.child_list.blockSignals(False)
        if 0 <= row < self.child_list.count():
            self.child_list.setCurrentRow(row)
        else:
            self._pick(-1)
        self.params.blockSignals(True)
        self.params.setRowCount(0)
        for name, spec in self.element["params"].items():
            r = self.params.rowCount()
            self.params.insertRow(r)
            self.params.setItem(r, 0, QTableWidgetItem(name))
            self.params.setItem(r, 1, QTableWidgetItem(spec.get("type", "number")))
            self.params.setItem(r, 2, QTableWidgetItem(json.dumps(spec.get("default"))))
        self.params.blockSignals(False)
        self.view.set_element(self.element, self.s.lib, self.s.style, self.s.episode.root)
        errs = schema_errors(self.element, "element")
        self.status.setText("; ".join(errs[:2]) if errs else "valid")

    def _rename(self) -> None:
        new = self.id_edit.text().strip()
        if ID_RE.match(new):
            self.element["id"] = new
            self._refresh()

    def _pick(self, row: int) -> None:
        while self.child_form.rowCount():
            self.child_form.removeRow(0)
        self.view.selected = row if row >= 0 else None
        self.view.update()
        if row < 0 or row >= len(self.element["children"]):
            return
        child = self.element["children"][row]
        for key in ("id", "use", "props", "repeat", "spread", "note"):
            value = child.get(key, {} if key in ("props", "spread") else "")
            edit = QLineEdit(
                value
                if isinstance(value, str) and key in ("id", "use", "note", "repeat")
                else json.dumps(value, ensure_ascii=False)
            )
            edit.editingFinished.connect(lambda k=key, w=edit, r=row: self._child_field(r, k, w))
            self.child_form.addRow(key, edit)

    def _child_field(self, row: int, key: str, w: QLineEdit) -> None:
        child = self.element["children"][row]
        text = w.text().strip()
        try:
            if key in ("id", "use", "note"):
                value: Any = text
            elif key == "repeat":
                value = json.loads(text) if text and not text.startswith("$") else text
            else:
                value = json.loads(text) if text else {}
        except json.JSONDecodeError:
            w.setStyleSheet(f"border-color: {theme.TOKENS['error']};")
            return
        w.setStyleSheet("")
        if value in ("", {}, None) and key in ("repeat", "spread", "note"):
            child.pop(key, None)
        else:
            child[key] = value
        self._refresh(row)

    def _add_child(self) -> None:
        use = self.add_kind.currentText()
        ids = {c["id"] for c in self.element["children"]}
        n, cid = 2, use
        while cid in ids:
            cid, n = f"{use}{n}", n + 1
        self.element["children"].append({"id": cid, "use": use, "props": {}})
        self._refresh(len(self.element["children"]) - 1)

    def _move(self, delta: int) -> None:
        r = self.child_list.currentRow()
        m = r + delta
        ch = self.element["children"]
        if 0 <= r < len(ch) and 0 <= m < len(ch):
            ch[r], ch[m] = ch[m], ch[r]
            self._refresh(m)

    def _delete(self) -> None:
        r = self.child_list.currentRow()
        if 0 <= r < len(self.element["children"]):
            del self.element["children"][r]
            self._refresh(min(r, len(self.element["children"]) - 1))

    def _moved(self, i: int, x: float, y: float) -> None:
        props = self.element["children"][i].setdefault("props", {})
        props["x"], props["y"] = x, y
        self.view.update()
        if self.child_list.currentRow() == i:
            item = self.child_form.itemAt(2, QFormLayout.ItemRole.FieldRole)
            if item and isinstance(item.widget(), QLineEdit):
                item.widget().setText(json.dumps(props, ensure_ascii=False))

    def _params_changed(self, _item: QTableWidgetItem) -> None:
        params: dict[str, dict] = {}
        for r in range(self.params.rowCount()):
            name = (self.params.item(r, 0) or QTableWidgetItem("")).text().strip()
            kind = (self.params.item(r, 1) or QTableWidgetItem("number")).text().strip()
            raw = (self.params.item(r, 2) or QTableWidgetItem("null")).text().strip()
            if not name:
                continue
            try:
                default = json.loads(raw)
            except json.JSONDecodeError:
                default = raw
            params[name] = {"type": kind if kind in PARAM_TYPES else "string", "default": default}
        self.element["params"] = params
        self.view.set_element(self.element, self.s.lib, self.s.style, self.s.episode.root)

    def _add_param(self) -> None:
        n = 1
        while f"param{n}" in self.element["params"]:
            n += 1
        self.element["params"][f"param{n}"] = {"type": "number", "default": 1}
        self._refresh()

    def _remove_param(self) -> None:
        r = self.params.currentRow()
        if r >= 0:
            name = self.params.item(r, 0).text()
            self.element["params"].pop(name, None)
            self._refresh()

    def _save(self, where: str) -> None:
        errs = schema_errors(self.element, "element")
        if errs:
            QMessageBox.warning(self, "Element", "\n".join(errs[:5]))
            return
        try:
            expand(
                {"id": "probe", "use": self.element["id"]},
                Library({**self.s.lib.elements, self.element["id"]: self.element}, {}),
            )
        except ModelError as e:
            QMessageBox.warning(self, "Element", str(e))
            return
        path = self.s.save_element(self.element, where)
        self.status.setText(f"saved {path}")
