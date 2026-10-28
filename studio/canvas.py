"""The live canvas: draws evaluate.state_at() with Qt, approximately (text metrics differ
from Pango: the -ql preview is the exact look). Click to select, drag to move, corner
handles to scale, the top handle to rotate. Moving an element with the playhead on a key
changes that key; elsewhere it adds a key anchored to the word under the playhead; in 9:16
the change goes into the key's `vertical` override."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from studio import theme
from studio.check import caption_zone
from studio.evaluate import Evaluator, there_and_back
from studio.geometry import cover_crop, local_box, polyline, text_em, transform_box, trimmed, union
from studio.model import FRAME_HEIGHT, FRAME_WIDTH, ModelError, Node, resolve_color, stroke_width
from studio.session import Session
from studio.shorts import safe_zones
from studio.subtitles import cue_at, cue_text, group_words

HANDLE = 7
MARGIN = 28
# Manim stroke widths are in 1/100 of a unit at 8 units per frame height (roughly)
STROKE_SCALE = 0.01


def qcolor(value: Any, style: dict, opacity: float = 1.0) -> QColor | None:
    try:
        hexv = resolve_color(value, style)
    except ModelError:
        hexv = "#FF00FF"
    if not hexv:
        return None
    c = QColor(hexv)
    c.setAlphaF(max(0.0, min(1.0, opacity)))
    return c


def _pen(
    props: dict, style: dict, opacity: float, progress: float | None = None, length: float = 0.0
) -> QPen:
    c = qcolor(props.get("stroke"), style, opacity)
    if c is None:
        return QPen(Qt.PenStyle.NoPen)
    w = stroke_width(props.get("stroke_width"), style) * STROKE_SCALE
    pen = QPen(c, w)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    if props.get("dashed"):
        pen.setDashPattern([0.2 * 0.55 / w, 0.2 * 0.45 / w])
    if progress is not None and progress < 1 and length > 0:
        pen.setDashPattern([max(progress * length / w, 0.001), length / w + 1])
    return pen


def _brush(props: dict, style: dict, opacity: float) -> QBrush:
    c = qcolor(props.get("fill"), style, opacity * float(props.get("fill_opacity", 1.0)))
    return QBrush(c) if c is not None else QBrush(Qt.BrushStyle.NoBrush)


def _path_length(path: QPainterPath) -> float:
    return path.length()


# ---------------------------------------------------------------- primitives
# One function per primitive; manim_scene.py has its twin. When they disagree, Manim is right.
# The painter is in Manim units with y up; each function draws at the node's origin.


def q_rect(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    w, h, r = props["width"], props["height"], props.get("corner", 0)
    path = QPainterPath()
    path.addRoundedRect(QRectF(-w / 2, -h / 2, w, h), r, r)
    p.setBrush(_brush(props, style, o * (prog if prog is not None else 1)))
    p.setPen(_pen(props, style, o, prog, _path_length(path)))
    p.drawPath(path)


def q_circle(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    r = props["radius"]
    path = QPainterPath()
    path.addEllipse(QPointF(0, 0), r, r)
    p.setBrush(_brush(props, style, o * (prog if prog is not None else 1)))
    p.setPen(_pen(props, style, o, prog, _path_length(path)))
    p.drawPath(path)


def q_dot(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    r = props["radius"]
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_brush({**props, "fill_opacity": 1}, style, o))
    p.drawEllipse(QPointF(0, 0), r, r)


def _poly_path(points: list, closed: bool = False) -> QPainterPath:
    path = QPainterPath()
    if not points:
        return path
    path.moveTo(QPointF(*points[0]))
    for pt in points[1:]:
        path.lineTo(QPointF(*pt))
    if closed:
        path.closeSubpath()
    return path


def q_line(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    (x0, y0), (x1, y1) = props["start"], props["end"]
    if part := trimmed(props):
        a, b = part
        x0, y0, x1, y1 = (
            x0 + (x1 - x0) * a,
            y0 + (y1 - y0) * a,
            x0 + (x1 - x0) * b,
            y0 + (y1 - y0) * b,
        )
    path = _poly_path([[x0, y0], [x1, y1]])
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(_pen(props, style, o, prog, _path_length(path)))
    p.drawPath(path)


def q_arrow(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    q_path(p, {**props, "points": [props["start"], props["end"]], "corner": 0.0}, style, o, prog)


def q_polygon(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    path = _poly_path(props["points"], closed=True)
    p.setBrush(_brush(props, style, o * (prog if prog is not None else 1)))
    p.setPen(_pen(props, style, o, prog, _path_length(path)))
    p.drawPath(path)


def q_path(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    ops, triangle = polyline(
        props["points"], props.get("corner", 0.0), props.get("tip", 0.0), bool(props.get("closed"))
    )
    path = QPainterPath()
    for op in ops:
        if op[0] == "move":
            path.moveTo(QPointF(*op[1]))
        elif op[0] == "quad":
            path.quadTo(QPointF(*op[1]), QPointF(*op[2]))
        else:
            path.lineTo(QPointF(*op[1]))
    if part := trimmed(props):
        n = 64
        pts = [path.pointAtPercent(part[0] + (part[1] - part[0]) * i / n) for i in range(n + 1)]
        path = QPainterPath(pts[0])
        for q in pts[1:]:
            path.lineTo(q)
        if part[1] < 1:
            triangle = None
    p.setBrush(Qt.BrushStyle.NoBrush)
    if prog is not None and prog < 1:
        # dashed paths: draw the dashes only up to the progress
        sub = QPainterPath()
        n = 200
        pts = [path.pointAtPercent(min(1.0, i / n * prog)) for i in range(n + 1)]
        sub.moveTo(pts[0])
        for q in pts[1:]:
            sub.lineTo(q)
        path = sub
    p.setPen(_pen(props, style, o))
    p.drawPath(path)
    c = qcolor(props.get("stroke"), style, o)
    if triangle and c is not None and (prog is None or prog >= 1):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(*q) for q in triangle]))


def _q_text(
    p: QPainter, props: dict, style: dict, o: float, prog: float | None, mono: bool
) -> None:
    text = str(props.get("text", ""))
    if prog is not None and prog < 1:
        text = text[: int(len(text) * prog)]
    em = text_em(float(props.get("size", 36)))
    family = (theme.MONO_STACK if mono else theme.FONT_STACK).split(",")[0].strip().strip('"')
    font = QFont(family)
    font.setPixelSize(100)
    font.setBold(props.get("weight") == "bold")
    if mono:
        font.setStyleHint(QFont.StyleHint.Monospace)
    fm = QFontMetricsF(font)
    full = str(props.get("text", ""))
    k = em / 100 * 1.08
    c = qcolor(props.get("fill"), style, o)
    if c is None:
        return
    p.save()
    p.scale(k, -k)  # text is drawn with y down
    p.setFont(font)
    p.setPen(c)
    lines = full.split("\n")
    shown = text.split("\n")
    h = fm.height()
    top = -h * len(lines) / 2
    for i, line in enumerate(lines):
        w = fm.horizontalAdvance(line)
        part = shown[i] if i < len(shown) else ""
        p.drawText(QPointF(-w / 2, top + i * h + fm.ascent()), part)
    p.restore()


def q_text(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    _q_text(p, props, style, o, prog, mono=False)


def q_mono(p: QPainter, props: dict, style: dict, o: float, prog: float | None) -> None:
    _q_text(p, props, style, o, prog, mono=True)


_IMAGES: dict[str, QImage] = {}


def _asset_image(root: Path, name: str) -> QImage | None:
    path = root / "assets" / name
    if not path.exists():
        path = root / name
    key = str(path)
    if key not in _IMAGES:
        img = QImage(key)
        if img.isNull():
            return None
        _IMAGES[key] = img
    return _IMAGES[key]


def q_image(
    p: QPainter, props: dict, style: dict, o: float, prog: float | None, root: Path = Path()
) -> None:
    img = _asset_image(root, props.get("file", ""))
    h = props["height"]
    if img is None:
        p.setPen(QPen(QColor(theme.TOKENS["muted"]), 0.02, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(-h / 2, -h / 2, h, h))
        return
    if props.get("width"):
        w = props["width"]
        left, top, cw, ch = cover_crop(img.width(), img.height(), w / h, props.get("focus", 0.5))
        img = img.copy(left, top, cw, ch)
    else:
        w = h * img.width() / max(1, img.height())
    p.save()
    p.setOpacity(p.opacity() * o)
    p.scale(1, -1)
    p.drawImage(QRectF(-w / 2, -h / 2, w, h), img)
    p.restore()


def q_svg(
    p: QPainter, props: dict, style: dict, o: float, prog: float | None, root: Path = Path()
) -> None:
    from PySide6.QtSvg import QSvgRenderer

    path = root / "assets" / props.get("file", "")
    if not path.exists():
        path = root / props.get("file", "")
    r = QSvgRenderer(str(path))
    h = props["height"]
    if not r.isValid():
        q_image(p, props, style, o, prog, root)
        return
    size = r.defaultSize()
    w = h * size.width() / max(1, size.height())
    p.save()
    p.setOpacity(p.opacity() * o)
    p.scale(1, -1)
    r.render(p, QRectF(-w / 2, -h / 2, w, h))
    p.restore()


PAINTERS = {
    "rect": q_rect,
    "circle": q_circle,
    "dot": q_dot,
    "line": q_line,
    "arrow": q_arrow,
    "polygon": q_polygon,
    "path": q_path,
    "text": q_text,
    "mono": q_mono,
}


# ---------------------------------------------------------------- the widget


@dataclass
class CanvasDrag:
    kind: str  # move | scale | rotate | pan
    target: str
    start: QPointF
    values: dict
    before: Any
    center: QPointF
    moved: bool = False


class Canvas(QWidget):
    edited = Signal()

    def __init__(self, session: Session, parent: QWidget | None = None):
        super().__init__(parent)
        self.s = session
        self.t = 0.0
        self.fmt = "horizontal"
        self.show_guides = True
        self.drag: CanvasDrag | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 200)
        session.changed.connect(lambda _w: self.update())
        session.selection_changed.connect(self.update)
        self._cues: list = []
        self._cue_words: int = -1

    # ------------------------------------------------------------ transforms

    def frame_size(self) -> tuple[float, float]:
        return FRAME_WIDTH[self.fmt], FRAME_HEIGHT

    def view(self) -> QTransform:
        """Frame units (y up, centre 0) -> widget pixels, through the camera."""
        fw, fh = self.frame_size()
        k = min((self.width() - 2 * MARGIN) / fw, (self.height() - 2 * MARGIN) / fh)
        ev = self.s.evaluator()
        cam = ev.camera_at(self.t, self.fmt) if ev else {"x": 0.0, "y": 0.0, "zoom": 1.0}
        tr = QTransform()
        tr.translate(self.width() / 2, self.height() / 2)
        tr.scale(k * cam["zoom"], -k * cam["zoom"])
        tr.translate(-cam["x"], -cam["y"])
        return tr

    def frame_rect(self) -> QRectF:
        fw, fh = self.frame_size()
        k = min((self.width() - 2 * MARGIN) / fw, (self.height() - 2 * MARGIN) / fh)
        return QRectF(self.width() / 2 - fw * k / 2, self.height() / 2 - fh * k / 2, fw * k, fh * k)

    def to_units(self, pt: QPointF) -> QPointF:
        inv, _ = self.view().inverted()
        return inv.map(pt)

    # ------------------------------------------------------------ painting

    def paintEvent(self, _e: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.fillRect(self.rect(), QColor(theme.TOKENS["bg"]))
        frame = self.frame_rect()
        p.fillRect(frame, QColor(self.s.style.get("background", "#000000")))
        ev = self.s.evaluator()
        if ev is not None:
            p.save()
            p.setClipRect(frame)
            p.setTransform(self.view())
            state = ev.state_at(self.t, self.fmt)
            for root in ev.roots:
                self._draw(p, ev, root, state, 1.0)
            p.restore()
            self._draw_caption(p, frame)
            self._draw_selection(p, ev, state)
        else:
            p.setPen(QColor(theme.TOKENS["error"]))
            p.drawText(
                frame,
                Qt.AlignmentFlag.AlignCenter,
                self.s.evaluator_error or "cannot draw this scene",
            )
        if self.show_guides:
            self._draw_guides(p, frame)
        p.setPen(QPen(QColor(theme.TOKENS["border"]), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(frame)
        p.end()

    def _draw(self, p: QPainter, ev: Evaluator, node: Node, state: dict, opacity: float) -> None:
        props = state[node.path]
        if not props["visible"]:
            return
        o = opacity * props["opacity"]
        scale = props["scale"]
        prog: float | None = None
        for do, a in props["effects"]:
            if do in ("create", "write"):
                prog = a
            elif do == "fade_in" or do == "transform_in":
                o *= a
            elif do in ("fade_out", "transform_out"):
                o *= 1 - a
            elif do == "grow":
                scale *= a
            elif do == "indicate":
                scale *= 1 + 0.2 * there_and_back(a)
        if o <= 0.001 or scale == 0:
            return
        p.save()
        p.translate(props["x"], props["y"])
        p.rotate(props["rotation"])
        p.scale(scale, scale)
        if node.kind == "group":
            for c in node.children:
                if prog is not None:
                    state[c.path] = {
                        **state[c.path],
                        "effects": state[c.path]["effects"] + [("create", prog)],
                    }
                self._draw(p, ev, c, state, o)
        elif node.kind in ("image", "svg"):
            (q_image if node.kind == "image" else q_svg)(
                p, props, self.s.style, o, prog, self.s.episode.root
            )
        else:
            PAINTERS[node.kind](p, props, self.s.style, o, prog)
        p.restore()

    def _draw_caption(self, p: QPainter, frame: QRectF) -> None:
        if (
            self.fmt != "horizontal"
            or self.s.doc.get("captions", {}).get("horizontal", "line") != "line"
        ):
            return
        if self._cue_words != id(self.s.words):
            self._cues = group_words(self.s.words, 42)
            self._cue_words = id(self.s.words)
        cue = cue_at(self._cues, self.t)
        if not cue:
            return
        sizes = self.s.style.get("sizes", {})
        k = frame.height() / FRAME_HEIGHT
        font = QFont(theme.FONT_STACK.split(",")[0].strip('" '))
        font.setPixelSize(max(6, int(text_em(sizes.get("caption", 30)) * k)))
        p.setFont(font)
        p.setPen(QColor(self.s.style.get("text", "#E6E6E6")))
        h = text_em(sizes.get("caption", 30)) * 1.2 * k
        rect = QRectF(
            frame.left(), frame.bottom() - sizes.get("caption_buff", 0.4) * k - h, frame.width(), h
        )
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, cue_text(cue))

    def _zone_rect(self, frame: QRectF, z: tuple) -> QRectF:
        fw, fh = self.frame_size()
        k = frame.width() / fw
        return QRectF(
            frame.center().x() + z[0] * k,
            frame.center().y() - z[3] * k,
            (z[2] - z[0]) * k,
            (z[3] - z[1]) * k,
        )

    def _draw_guides(self, p: QPainter, frame: QRectF) -> None:
        warn = QColor(theme.TOKENS["warn"])
        p.setPen(QPen(warn, 1, Qt.PenStyle.DashLine))
        fill = QColor(warn)
        fill.setAlpha(22)
        p.setBrush(fill)
        zones = []
        captions = self.s.doc.get("captions", {})
        if self.fmt == "horizontal":
            if captions.get("horizontal", "line") == "line":
                zones.append(("caption line", caption_zone(self.s.style)))
        else:
            z = safe_zones()
            zones.append(("title", z["title"]))
            if captions.get("vertical", "karaoke") == "karaoke":
                zones.append(("captions", z["caption"]))
        f = QFont(p.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        for name, zone in zones:
            r = self._zone_rect(frame, zone)
            p.drawRect(r)
            p.drawText(
                r.adjusted(6, 2, 0, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, name
            )
        # centre cross
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        c = frame.center()
        p.drawLine(QPointF(c.x() - 8, c.y()), QPointF(c.x() + 8, c.y()))
        p.drawLine(QPointF(c.x(), c.y() - 8), QPointF(c.x(), c.y() + 8))

    # ------------------------------------------------------------ hit testing

    def node_box(self, ev: Evaluator, state: dict, path: str) -> tuple | None:
        boxes = []
        for p, node in ev.nodes.items():
            if (
                (p == path or p.startswith(path + "."))
                and node.kind != "group"
                and ev.visible(state, p)
            ):
                box = local_box(node.kind, state[p])
                if box:
                    x, y, s, r, _ = ev.world(state, p)
                    boxes.append(transform_box(box, x, y, s, r))
        return union(boxes)

    def screen_rect(self, box: tuple) -> QRectF:
        tr = self.view()
        a = tr.map(QPointF(box[0], box[1]))
        b = tr.map(QPointF(box[2], box[3]))
        return QRectF(a, b).normalized()

    def hit(self, pt: QPointF) -> str | None:
        ev = self.s.evaluator()
        if ev is None:
            return None
        state = ev.state_at(self.t, self.fmt)
        u = self.to_units(pt)
        sel = self.s.selection.element
        # drill into the selected element's parts on a second click
        if sel and "." not in sel:
            for path in sorted(
                (p for p in ev.nodes if p.startswith(sel + ".") and p.count(".") == 1), reverse=True
            ):
                b = self.node_box(ev, state, path)
                if b and b[0] <= u.x() <= b[2] and b[1] <= u.y() <= b[3]:
                    sb = self.node_box(ev, state, sel)
                    if sb and sb[0] <= u.x() <= sb[2] and sb[1] <= u.y() <= sb[3]:
                        return path
        for root in reversed(ev.roots):
            b = self.node_box(ev, state, root.path)
            if b and b[0] - 0.05 <= u.x() <= b[2] + 0.05 and b[1] - 0.05 <= u.y() <= b[3] + 0.05:
                return root.path
        return None

    def _handles(self, rect: QRectF) -> dict[str, QPointF]:
        return {
            "tl": rect.topLeft(),
            "tr": rect.topRight(),
            "bl": rect.bottomLeft(),
            "br": rect.bottomRight(),
            "rot": QPointF(rect.center().x(), rect.top() - 22),
        }

    def _draw_selection(self, p: QPainter, ev: Evaluator, state: dict) -> None:
        sel = self.s.selection.element
        if not sel or sel not in ev.nodes:
            return
        box = self.node_box(ev, state, sel)
        if not box:
            return
        rect = self.screen_rect(box)
        accent = QColor(theme.TOKENS["accent"])
        p.setPen(QPen(accent, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect)
        hs = self._handles(rect)
        p.drawLine(QPointF(rect.center().x(), rect.top()), hs["rot"])
        p.setBrush(QColor(theme.TOKENS["bg"]))
        for name, pt in hs.items():
            if name == "rot":
                p.drawEllipse(pt, HANDLE / 2 + 1, HANDLE / 2 + 1)
            else:
                p.drawRect(QRectF(pt.x() - HANDLE / 2, pt.y() - HANDLE / 2, HANDLE, HANDLE))
        on_key = self.s.key_index_at(sel, self.t) is not None
        f = QFont(p.font())
        f.setPointSizeF(8)
        p.setFont(f)
        p.setPen(accent)
        label = f"{sel}  {'◆ key' if on_key else '◇ new key'}" + (
            "  · 9:16" if self.fmt == "vertical" else ""
        )
        p.drawText(QPointF(rect.left(), rect.bottom() + 14), label)

    # ------------------------------------------------------------ editing

    def current_values(self, path: str) -> dict:
        ev = self.s.evaluator()
        if ev is None:
            return {}
        st = ev.state_at(self.t, self.fmt)[path]
        return {k: st[k] for k in ("x", "y", "scale", "rotation")}

    def mousePressEvent(self, e: Any) -> None:
        self.setFocus()
        pt = e.position()
        sel = self.s.selection.element
        ev = self.s.evaluator()
        if ev is None:
            return
        if e.button() == Qt.MouseButton.MiddleButton:
            return
        if sel and sel in ev.nodes:
            box = self.node_box(ev, ev.state_at(self.t, self.fmt), sel)
            if box:
                rect = self.screen_rect(box)
                for name, hp in self._handles(rect).items():
                    if abs(hp.x() - pt.x()) <= HANDLE and abs(hp.y() - pt.y()) <= HANDLE:
                        kind = "rotate" if name == "rot" else "scale"
                        self.drag = CanvasDrag(
                            kind, sel, pt, self.current_values(sel), self.s.begin(), rect.center()
                        )
                        return
        hit = self.hit(pt)
        if hit is None:
            self.s.select()
            return
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier and sel and hit != sel:
            extra = (
                [*self.s.selection.extra, hit]
                if hit not in self.s.selection.extra
                else self.s.selection.extra
            )
            self.s.select(element=sel, extra=extra)
            return
        if hit != sel:
            self.s.select(element=hit, key=self.s.key_index_at(hit, self.t))
        center = self.screen_rect(
            self.node_box(ev, ev.state_at(self.t, self.fmt), hit) or (0, 0, 0, 0)
        ).center()
        self.drag = CanvasDrag("move", hit, pt, self.current_values(hit), self.s.begin(), center)

    def _apply(self, target: str, values: dict) -> None:
        """Write values for the element at the playhead (see the module docstring)."""
        if "." not in target and not self.s.track(target) and self.fmt == "horizontal":
            inst = self.s.instance(target)
            if inst is not None:
                inst.setdefault("props", {}).update({k: round(v, 3) for k, v in values.items()})
                self.s._ev = None
                return
        t = self.t
        if not self.s.track(target):
            ev = self.s.evaluator()
            t = ev.appear.get(target, 0.0) if ev else 0.0
            t = 0.0 if not math.isfinite(t) else t
        self.s.selection.key = self.s.set_values(target, t, values, self.fmt)

    def mouseMoveEvent(self, e: Any) -> None:
        d = self.drag
        if d is None:
            hit = self.hit(e.position())
            self.setCursor(Qt.CursorShape.SizeAllCursor if hit else Qt.CursorShape.ArrowCursor)
            return
        d.moved = True
        pt = e.position()
        tr = self.view()
        k = abs(tr.m11())
        parent_scale, parent_rot = self._parent_transform(d.target)
        if d.kind == "move":
            dx, dy = (pt.x() - d.start.x()) / k, -(pt.y() - d.start.y()) / k
            r = math.radians(-parent_rot)
            lx = (dx * math.cos(r) - dy * math.sin(r)) / parent_scale
            ly = (dx * math.sin(r) + dy * math.cos(r)) / parent_scale
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                lx, ly = (lx, 0.0) if abs(lx) > abs(ly) else (0.0, ly)
            values = {"x": d.values["x"] + lx, "y": d.values["y"] + ly}
            if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
                values = {a: round(v * 10) / 10 for a, v in values.items()}
        elif d.kind == "scale":
            d0 = math.dist((d.start.x(), d.start.y()), (d.center.x(), d.center.y()))
            d1 = math.dist((pt.x(), pt.y()), (d.center.x(), d.center.y()))
            values = {"scale": max(0.01, d.values["scale"] * d1 / max(d0, 1))}
        else:
            a0 = math.atan2(-(d.start.y() - d.center.y()), d.start.x() - d.center.x())
            a1 = math.atan2(-(pt.y() - d.center.y()), pt.x() - d.center.x())
            rot = d.values["rotation"] + math.degrees(a1 - a0)
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                rot = round(rot / 15) * 15
            values = {"rotation": rot}
        self._apply(d.target, values)
        self.s.live()

    def _parent_transform(self, path: str) -> tuple[float, float]:
        ev = self.s.evaluator()
        parent = ev.parent.get(path) if ev else None
        if not parent or ev is None:
            return 1.0, 0.0
        _, _, s, r, _ = ev.world(ev.state_at(self.t, self.fmt), parent)
        return s, r

    def mouseReleaseEvent(self, _e: Any) -> None:
        d, self.drag = self.drag, None
        if d is None:
            return
        if d.moved:
            self.s.commit(
                d.before,
                {"move": "Move", "scale": "Scale", "rotate": "Rotate"}[d.kind] + f" {d.target}",
            )
            self.edited.emit()
        else:
            self.s.dirty = False

    def keyPressEvent(self, e: Any) -> None:
        sel = self.s.selection.element
        if sel and "." in sel and e.key() == Qt.Key.Key_Escape:
            root = sel.split(".")[0]
            self.s.select(element=root, key=self.s.key_index_at(root, self.t))
            return
        if sel and e.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = 0.5 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.05
            v = self.current_values(sel)
            dx = {Qt.Key.Key_Left: -step, Qt.Key.Key_Right: step}.get(e.key(), 0.0)
            dy = {Qt.Key.Key_Down: -step, Qt.Key.Key_Up: step}.get(e.key(), 0.0)
            self.s.edit(
                f"Nudge {sel}", lambda: self._apply(sel, {"x": v["x"] + dx, "y": v["y"] + dy})
            )
            return
        super().keyPressEvent(e)

    def set_time(self, t: float) -> None:
        self.t = t
        self.update()

    def set_format(self, fmt: str) -> None:
        self.fmt = fmt
        self.update()
