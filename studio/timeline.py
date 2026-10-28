"""The timeline: words, beats and pins, one row per element with its keys and actions, the
camera, the audio (voice waveform, effect clips), the playhead. Plus the
beat panel (add, reword, reorder, delete, pin, nudge, notes) and the player."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from studio import theme
from studio.episode import StalePinError
from studio.session import Session

LABEL_W = 120
RULER_H = 22
WORDS_H = 40
BEATS_H = 28
ROW_H = 22
SNAP_PX = 6
EDGE_PX = 5


def C(token: str, alpha: int = 255) -> QColor:
    c = QColor(theme.TOKENS.get(token, token))
    c.setAlpha(alpha)
    return c


@dataclass
class Row:
    kind: str  # ruler | words | beats | element | camera | audio
    y: int
    h: int
    label: str
    target: str = ""


@dataclass
class Drag:
    kind: str  # scrub | words | pin_start | pin_end | key | action | camera | clip
    beat: int = 0
    target: str = ""
    index: int = 0
    anchor_word: int = 0
    before: Any = None
    moved: bool = False


def media_seek(player: Any, ms: Any, play: bool = False, wanted: Any = lambda: True) -> None:
    """Seek a QMediaPlayer (and play it). Before its media has loaded, Qt ignores setPosition, so
    the seek waits for the load; `ms` may be a function, read then, and `wanted()` says whether
    the seek is still asked for by then."""
    from PySide6.QtMultimedia import QMediaPlayer

    status = QMediaPlayer.MediaStatus
    loaded = (status.LoadedMedia, status.BufferingMedia, status.BufferedMedia, status.EndOfMedia)

    def go() -> None:
        player.setPosition(int(ms() if callable(ms) else ms))
        if play:
            player.play()

    if player.mediaStatus() in loaded:
        go()
        return

    def on_status(s: Any) -> None:
        if s in loaded or s == status.InvalidMedia:
            player.mediaStatusChanged.disconnect(on_status)
            if s != status.InvalidMedia and wanted():
                go()

    player.mediaStatusChanged.connect(on_status)


class TimelineView(QWidget):
    playhead_moved = Signal(float)
    view_changed = Signal(float, float)  # start, end seconds visible

    def __init__(self, session: Session, parent: QWidget | None = None):
        super().__init__(parent)
        self.s = session
        self.t = 0.0
        self.px_per_s = 80.0
        self.offset = 0.0
        self.drag: Drag | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        session.changed.connect(lambda _w: self._relayout())
        session.selection_changed.connect(self.update)
        self._relayout()

    # ------------------------------------------------------------ geometry

    def rows(self) -> list[Row]:
        rows = [
            Row("ruler", 0, RULER_H, ""),
            Row("words", RULER_H, WORDS_H, "words"),
            Row("beats", RULER_H + WORDS_H, BEATS_H, "beats"),
        ]
        y = RULER_H + WORDS_H + BEATS_H
        targets = [e["id"] for e in self.s.doc.get("elements", [])]
        for t in self.s.doc.get("tracks", []):
            if t["target"] not in targets:
                targets.append(t["target"])
        for a in self.s.doc.get("actions", []):
            if a["target"] not in targets:
                targets.append(a["target"])
        for target in targets:
            rows.append(Row("element", y, ROW_H, target, target))
            y += ROW_H
        rows.append(Row("camera", y, ROW_H, "camera"))
        y += ROW_H
        rows.append(Row("audio", y, ROW_H, "sounds"))
        return rows

    def _relayout(self) -> None:
        rows = self.rows()
        self.setMinimumHeight(rows[-1].y + rows[-1].h + 4)
        self.update()

    def x_of(self, t: float) -> float:
        return LABEL_W + (t - self.offset) * self.px_per_s

    def t_of(self, x: float) -> float:
        return max(0.0, (x - LABEL_W) / self.px_per_s + self.offset)

    def visible_range(self) -> tuple[float, float]:
        return self.offset, self.t_of(self.width())

    def set_view(self, offset: float, px_per_s: float | None = None) -> None:
        if px_per_s is not None:
            self.px_per_s = min(max(px_per_s, 8.0), 2000.0)
        self.offset = max(0.0, offset)
        self.view_changed.emit(*self.visible_range())
        self.update()

    def fit(self) -> None:
        d = max(self.s.duration, 1.0)
        self.set_view(0.0, max(8.0, (self.width() - LABEL_W - 20) / d))

    def set_playhead(self, t: float, follow: bool = False) -> None:
        self.t = min(max(t, 0.0), self.s.duration)
        if follow:
            start, end = self.visible_range()
            if self.t > end - (end - start) * 0.1 or self.t < start:
                self.set_view(self.t - (end - start) * 0.1)
        self.update()

    def row_at(self, y: float) -> Row | None:
        return next((r for r in self.rows() if r.y <= y < r.y + r.h), None)

    # ------------------------------------------------------------ snapping and anchors

    def snap_points(self) -> list[tuple[float, dict]]:
        pts: list[tuple[float, dict]] = [
            (w["start"], {"word": i}) for i, w in enumerate(self.s.words)
        ]
        timing = self.s.timing()
        for n in timing.beat_numbers():
            try:
                a, b = timing.beat_range(n)
            except (ValueError, StalePinError):
                continue
            pts.append((a, {"beat": n}))
            pts.append((b, {"beat": n, "edge": "end"}))
        return pts

    def anchor_at(self, x: float) -> tuple[float, dict]:
        t = self.t_of(x)
        best = None
        for pt, anchor in self.snap_points():
            d = abs(self.x_of(pt) - x)
            if d <= SNAP_PX and (best is None or d < best[0]):
                best = (d, pt, anchor)
        if best:
            return best[1], dict(best[2])
        return t, self.s.timing().anchor_for_time(t)

    def word_at_x(self, x: float) -> int | None:
        t = self.t_of(x)
        words = self.s.words
        for i, w in enumerate(words):
            nxt = words[i + 1]["start"] if i + 1 < len(words) else w["end"] + 0.3
            if w["start"] - 0.05 <= t < nxt:
                return i
        return None

    def resolve(self, at: dict) -> float | None:
        try:
            return self.s.timing().resolve(at)
        except (ValueError, StalePinError):
            return None

    # ------------------------------------------------------------ painting

    def paintEvent(self, _e: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), C("panel"))
        rows = self.rows()
        p.setClipRect(QRectF(LABEL_W, 0, self.width() - LABEL_W, self.height()))
        for r in rows:
            if r.kind == "element" and r.target == self.s.selection.element:
                p.fillRect(QRectF(LABEL_W, r.y, self.width(), r.h), C("panel_alt"))
            p.setPen(QPen(C("border"), 1))
            p.drawLine(LABEL_W, r.y + r.h, self.width(), r.y + r.h)
        self._paint_ruler(p)
        self._paint_words(p, rows[1])
        self._paint_beats(p, rows[2])
        for r in rows[3:]:
            if r.kind == "element":
                self._paint_element(p, r)
            elif r.kind == "camera":
                self._paint_camera(p, r)
            elif r.kind == "audio":
                self._paint_clips(p, r)
        end_x = self.x_of(self.s.duration)
        p.fillRect(QRectF(end_x, RULER_H, self.width(), self.height()), C("bg", 120))
        x = self.x_of(self.t)
        p.setPen(QPen(C("accent"), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        p.setBrush(C("accent"))
        p.drawPolygon(QPolygonF([QPointF(x - 5, 0), QPointF(x + 5, 0), QPointF(x, 8)]))
        p.setClipping(False)
        p.fillRect(QRectF(0, 0, LABEL_W, self.height()), C("panel_alt"))
        p.setPen(QPen(C("border"), 1))
        p.drawLine(LABEL_W, 0, LABEL_W, self.height())
        f = QFont(p.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        for r in rows:
            if not r.label:
                continue
            selected = r.kind == "element" and r.target == self.s.selection.element
            p.setPen(C("text") if selected else C("muted"))
            p.drawText(QRectF(10, r.y, LABEL_W - 14, r.h), Qt.AlignmentFlag.AlignVCenter, r.label)
        p.setPen(C("text"))
        mono = QFont(theme.MONO_STACK.split(",")[0].strip('"'))
        mono.setPointSizeF(8.5)
        p.setFont(mono)
        p.drawText(
            QRectF(10, 0, LABEL_W - 14, RULER_H), Qt.AlignmentFlag.AlignVCenter, f"{self.t:6.2f} s"
        )
        p.end()

    def _paint_ruler(self, p: QPainter) -> None:
        start, end = self.visible_range()
        step = next(s for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60) if s * self.px_per_s >= 60)
        p.setPen(C("muted"))
        f = QFont(p.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        t = math.floor(start / step) * step
        while t <= end:
            x = self.x_of(t)
            p.setPen(QPen(C("border"), 1))
            p.drawLine(QPointF(x, RULER_H - 6), QPointF(x, RULER_H))
            p.setPen(C("muted"))
            p.drawText(QPointF(x + 3, RULER_H - 8), f"{t:g}")
            t += step

    def _paint_words(self, p: QPainter, r: Row) -> None:
        """Each word as a bar where it is spoken; its text alternates between two lanes and is left
        out when it would run into the previous text in its lane (zoom in to see it; hover shows it)."""
        sel = self.s.selection.words
        f = QFont(p.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        fm = QFontMetricsF(f)
        lane_h = (r.h - 6) / 2
        lane_end = [-1e9, -1e9]  # where the last text drawn in each lane ends
        start, end = self.visible_range()
        shown = [
            (i, w) for i, w in enumerate(self.s.words) if w["end"] >= start and w["start"] <= end
        ]

        def inside(i: int) -> bool:
            return sel is not None and min(sel) <= i <= max(sel)

        p.setPen(Qt.PenStyle.NoPen)
        for i, w in shown:  # all the bars first, so no bar covers a word's text
            x0, x1 = self.x_of(w["start"]), self.x_of(w["end"])
            p.setBrush(C("accent_dim") if inside(i) else C("panel_alt"))
            p.drawRoundedRect(QRectF(x0, r.y + 3, max(x1 - x0, 2), r.h - 6), 3, 3)
        for i, w in shown:
            x0 = self.x_of(w["start"])
            spoken = w["start"] <= self.t
            lane = i % 2
            width = fm.horizontalAdvance(w["word"])
            if x0 + 2 < lane_end[lane] + 4:
                continue
            lane_end[lane] = x0 + 2 + width
            p.setPen(C("text") if spoken or inside(i) else C("muted"))
            p.drawText(
                QRectF(x0 + 2, r.y + 3 + lane * lane_h, width + 2, lane_h),
                Qt.AlignmentFlag.AlignVCenter,
                w["word"],
            )

    def _paint_beats(self, p: QPainter, r: Row) -> None:
        words = self.s.words
        stale = set(self.s.stale_pins())
        f = QFont(p.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        for n_str, pin in self.s.timing_data["beats"].items():
            n = int(n_str)
            if pin.get("from") is None:
                continue
            if n in stale or pin["to"] >= len(words):
                a = min(pin["from"], len(words) - 1) if words else 0
                x0 = self.x_of(words[a]["start"]) if words else LABEL_W
                rect = QRectF(x0, r.y + 4, 60, r.h - 8)
                p.setPen(QPen(C("warn"), 1, Qt.PenStyle.DashLine))
                p.setBrush(QBrush(C("warn", 50), Qt.BrushStyle.BDiagPattern))
                p.drawRoundedRect(rect, 4, 4)
                p.setPen(C("warn"))
                p.drawText(
                    rect.adjusted(4, 0, 300, 0),
                    Qt.AlignmentFlag.AlignVCenter,
                    f"{n} stale: “{pin.get('text', '')}”",
                )
                continue
            x0, x1 = self.x_of(words[pin["from"]]["start"]), self.x_of(words[pin["to"]]["end"])
            rect = QRectF(x0, r.y + 4, max(x1 - x0, 4), r.h - 8)
            color = QColor(theme.beat_color(n))
            selected = self.s.selection.beat == n
            fill = QColor(color)
            fill.setAlpha(110 if selected else 60)
            p.setPen(QPen(color, 2 if selected else 1))
            p.setBrush(fill)
            p.drawRoundedRect(rect, 4, 4)
            p.setPen(C("text"))
            p.drawText(rect.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, str(n))

    def _diamond(self, p: QPainter, x: float, y: float, selected: bool, color: QColor) -> None:
        s = 6 if selected else 5
        poly = QPolygonF(
            [QPointF(x, y - s), QPointF(x + s, y), QPointF(x, y + s), QPointF(x - s, y)]
        )
        p.setPen(QPen(C("text") if selected else C("bg"), 1.5 if selected else 1))
        p.setBrush(color)
        p.drawPolygon(poly)

    def _paint_element(self, p: QPainter, r: Row) -> None:
        sel = self.s.selection
        mid = r.y + r.h / 2
        ev = self.s.evaluator()
        for a_i, ca in enumerate(ev.actions if ev else []):
            if ca.target != r.target:
                continue
            x0, x1 = self.x_of(ca.start), self.x_of(ca.end)
            rect = QRectF(x0, r.y + 3, max(x1 - x0, 6), r.h - 6)
            idx = (
                self.s.doc["actions"].index(ca.action)
                if ca.action in self.s.doc["actions"]
                else a_i
            )
            selected = sel.action == idx
            p.setPen(QPen(C("hardware"), 1.5 if selected else 1))
            p.setBrush(C("hardware", 120 if selected else 60))
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(C("text"))
            f = QFont(p.font())
            f.setPointSizeF(7.5)
            f.setBold(False)
            p.setFont(f)
            p.drawText(rect.adjusted(4, 0, 80, 0), Qt.AlignmentFlag.AlignVCenter, ca.action["do"])
        track = self.s.track(r.target)
        if not track:
            return
        times = [self.resolve(k["at"]) for k in track["keys"]]
        valid = [t for t in times if t is not None]
        if len(valid) > 1:
            p.setPen(QPen(C("accent", 90), 2))
            p.drawLine(QPointF(self.x_of(min(valid)), mid), QPointF(self.x_of(max(valid)), mid))
        for i, t in enumerate(times):
            if t is None:
                continue
            selected = sel.element == r.target and sel.key == i
            color = C("warn") if "vertical" in track["keys"][i] else C("accent")
            self._diamond(p, self.x_of(t), mid, selected, color)

    def _paint_camera(self, p: QPainter, r: Row) -> None:
        mid = r.y + r.h / 2
        for i, k in enumerate(self.s.doc.get("camera", {}).get("keys", [])):
            t = self.resolve(k["at"])
            if t is not None:
                self._diamond(
                    p, self.x_of(t), mid, self.s.selection.camera_key == i, QColor("#58C4DD")
                )

    def _paint_clips(self, p: QPainter, r: Row) -> None:
        f = QFont(p.font())
        f.setPointSizeF(7.5)
        p.setFont(f)
        for i, clip in enumerate(self.s.doc.get("audio", [])):
            t = self.resolve(clip["at"])
            if t is None:
                continue
            length = clip_length(self.s.episode.root / clip["file"])
            rect = QRectF(self.x_of(t), r.y + 3, max(length * self.px_per_s, 8), r.h - 6)
            selected = self.s.selection.clip == i
            p.setPen(QPen(QColor("#C792EA"), 1.5 if selected else 1))
            p.setBrush(QColor(199, 146, 234, 120 if selected else 60))
            p.drawRoundedRect(rect, 3, 3)
            p.setPen(C("text"))
            p.drawText(
                rect.adjusted(4, 0, 120, 0),
                Qt.AlignmentFlag.AlignVCenter,
                f"{Path(clip['file']).stem} {clip.get('gain', 0):+g} dB",
            )

    # ------------------------------------------------------------ mouse

    def _hit_key(self, r: Row, x: float) -> int | None:
        track = self.s.track(r.target)
        for i, k in enumerate(track["keys"] if track else []):
            t = self.resolve(k["at"])
            if t is not None and abs(self.x_of(t) - x) <= 7:
                return i
        return None

    def _hit_action(self, r: Row, x: float) -> int | None:
        ev = self.s.evaluator()
        for ca in ev.actions if ev else []:
            if ca.target == r.target and self.x_of(ca.start) - 3 <= x <= max(
                self.x_of(ca.end), self.x_of(ca.start) + 6
            ):
                return self.s.doc["actions"].index(ca.action)
        return None

    def mousePressEvent(self, e: Any) -> None:
        self.setFocus()
        x, y = e.position().x(), e.position().y()
        if x < LABEL_W:
            r = self.row_at(y)
            if r and r.kind == "element":
                self.s.select(element=r.target)
            return
        r = self.row_at(y)
        if r is None or r.kind == "ruler" or e.button() != Qt.MouseButton.LeftButton:
            self.drag = Drag("scrub")
            self._scrub(x)
            return
        if r.kind == "words":
            i = self.word_at_x(x)
            if i is not None:
                self.drag = Drag("words", anchor_word=i)
                self.s.select(words=(i, i), beat=self.s.selection.beat)
            return
        if r.kind == "beats":
            hit = self._hit_pin(x)
            if hit:
                n, part = hit
                if part in ("start", "end"):
                    self.drag = Drag(f"pin_{part}", beat=n)
                else:
                    pin = self.s.timing_data["beats"][str(n)]
                    self.s.select(beat=n, words=(pin["from"], pin["to"]))
                    self.drag = Drag("scrub")
                    self._scrub(x)
            return
        if r.kind == "element":
            k = self._hit_key(r, x)
            if k is not None:
                self.s.select(element=r.target, key=k)
                self._go_to((self.s.track(r.target) or {})["keys"][k]["at"])
                self.drag = Drag("key", target=r.target, index=k, before=self.s.begin())
                return
            a = self._hit_action(r, x)
            if a is not None:
                self.s.select(element=r.target, action=a)
                self.drag = Drag("action", target=r.target, index=a, before=self.s.begin())
                return
            self.s.select(element=r.target)
            self.drag = Drag("scrub")
            self._scrub(x)
            return
        if r.kind == "camera":
            for i, k in enumerate(self.s.doc.get("camera", {}).get("keys", [])):
                t = self.resolve(k["at"])
                if t is not None and abs(self.x_of(t) - x) <= 7:
                    self.s.select(camera_key=i)
                    self._go_to(k["at"])
                    self.drag = Drag("camera", index=i, before=self.s.begin())
                    return
        if r.kind == "audio":
            for i, clip in enumerate(self.s.doc.get("audio", [])):
                t = self.resolve(clip["at"])
                if t is not None and self.x_of(t) - 3 <= x <= self.x_of(t) + max(
                    clip_length(self.s.episode.root / clip["file"]) * self.px_per_s, 8
                ):
                    self.s.select(clip=i)
                    self.drag = Drag("clip", index=i, before=self.s.begin())
                    return
        self.drag = Drag("scrub")
        self._scrub(x)

    def _hit_pin(self, x: float) -> tuple[int, str] | None:
        words = self.s.words
        stale = set(self.s.stale_pins())
        for n_str, pin in self.s.timing_data["beats"].items():
            if pin.get("from") is None or int(n_str) in stale or pin["to"] >= len(words):
                continue
            x0, x1 = self.x_of(words[pin["from"]]["start"]), self.x_of(words[pin["to"]]["end"])
            if abs(x - x0) <= EDGE_PX:
                return int(n_str), "start"
            if abs(x - x1) <= EDGE_PX:
                return int(n_str), "end"
            if x0 < x < x1:
                return int(n_str), "body"
        return None

    def _go_to(self, at: Any) -> None:
        """Put the playhead on a key, so the canvas edits that key."""
        t = self.resolve(at)
        if t is not None:
            self.set_playhead(t)
            self.playhead_moved.emit(self.t)

    def _scrub(self, x: float) -> None:
        self.set_playhead(self.t_of(x))
        self.playhead_moved.emit(self.t)

    def event(self, e: Any) -> bool:
        """Hovering a word shows it whole, with its time (the row leaves out words that do not fit)."""
        if e.type() == QEvent.Type.ToolTip:
            r = self.row_at(e.pos().y())
            i = self.word_at_x(e.pos().x()) if r is not None and r.kind == "words" else None
            if i is not None:
                w = self.s.words[i]
                QToolTip.showText(e.globalPos(), f"{w['word']}  ·  {w['start']:.2f} s", self)
            else:
                QToolTip.hideText()
            return True
        return super().event(e)

    def mouseMoveEvent(self, e: Any) -> None:
        x = e.position().x()
        d = self.drag
        if d is None:
            r = self.row_at(e.position().y())
            edge = (
                r is not None
                and r.kind == "beats"
                and (h := self._hit_pin(x)) is not None
                and h[1] != "body"
            )
            self.setCursor(Qt.CursorShape.SizeHorCursor if edge else Qt.CursorShape.ArrowCursor)
            return
        d.moved = True
        if d.kind == "scrub":
            self._scrub(x)
        elif d.kind == "words":
            i = self.word_at_x(x)
            if i is not None:
                self.s.selection.words = (d.anchor_word, i)
                self.update()
        elif d.kind in ("pin_start", "pin_end"):
            i = self.word_at_x(x)
            pin = self.s.timing_data["beats"][str(d.beat)]
            if i is not None:
                self.s.selection.words = (
                    (i, pin["to"]) if d.kind == "pin_start" else (pin["from"], i)
                )
                self.update()
        elif d.kind == "key":
            _, at = self.anchor_at(x)
            self.s.move_key(d.target, d.index, at)
            self.s.live()
            self.update()
        elif d.kind == "action":
            _, at = self.anchor_at(x)
            self.s.doc["actions"][d.index]["at"] = at
            self.s.live()
            self.update()
        elif d.kind == "camera":
            _, at = self.anchor_at(x)
            self.s.doc["camera"]["keys"][d.index]["at"] = at
            self.s.live()
            self.update()
        elif d.kind == "clip":
            _, at = self.anchor_at(x)
            self.s.doc["audio"][d.index]["at"] = at
            self.s.live()
            self.update()

    def mouseReleaseEvent(self, _e: Any) -> None:
        d, self.drag = self.drag, None
        if d is None:
            return
        if d.kind in ("pin_start", "pin_end") and d.moved and self.s.selection.words:
            a, b = self.s.selection.words
            self.s.pin(d.beat, a, b)
            self.s.select(beat=d.beat, words=(min(a, b), max(a, b)))
        elif d.kind == "words":
            self.s.selection_changed.emit()
        elif d.kind in ("key", "action", "camera", "clip") and d.before is not None:
            if d.moved:
                self.s.commit(d.before, f"Move {d.kind}")
            else:
                self.s.dirty = False

    def mouseDoubleClickEvent(self, e: Any) -> None:
        r = self.row_at(e.position().y())
        if r and r.kind == "element" and e.position().x() > LABEL_W:
            t, _ = self.anchor_at(e.position().x())
            self.s.edit("Add key", lambda: self.s.set_values(r.target, t, {}))
            self.s.select(element=r.target, key=self.s.key_index_at(r.target, t))

    def wheelEvent(self, e: Any) -> None:
        dy = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            t = self.t_of(e.position().x())
            factor = 1.15 if dy > 0 else 1 / 1.15
            new = self.px_per_s * factor
            self.set_view(t - (e.position().x() - LABEL_W) / min(max(new, 8.0), 2000.0), new)
        else:
            self.set_view(self.offset - dy / self.px_per_s * 0.5)

    def keyPressEvent(self, e: Any) -> None:
        sel = self.s.selection
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if sel.element and sel.key is not None:
                self.s.delete_key(sel.element, sel.key)
            elif sel.action is not None:
                i = sel.action
                self.s.edit("Delete action", lambda: self.s.doc["actions"].pop(i))
                self.s.select(element=sel.element)
            elif sel.clip is not None:
                i = sel.clip
                self.s.edit("Delete sound", lambda: self.s.doc["audio"].pop(i))
                self.s.select()
            elif sel.camera_key is not None:
                i = sel.camera_key
                self.s.edit("Delete camera key", lambda: self.s.doc["camera"]["keys"].pop(i))
                self.s.select()
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, _e: Any) -> None:
        self.view_changed.emit(*self.visible_range())


_LENGTHS: dict[str, float] = {}


def clip_length(path: Path) -> float:
    key = str(path)
    if key not in _LENGTHS:
        try:
            import soundfile as sf

            info = sf.info(str(path))
            _LENGTHS[key] = info.frames / info.samplerate
        except Exception:
            _LENGTHS[key] = 0.3
    return _LENGTHS[key]


# ---------------------------------------------------------------- waveform


def envelope(path: Path, buckets: int = 4000) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(times, mins, maxs) of a wav, downsampled for drawing."""
    import soundfile as sf

    audio, rate = sf.read(str(path), dtype="float32", always_2d=True)
    mono = audio.mean(axis=1)
    n = max(1, len(mono) // buckets)
    usable = mono[: len(mono) // n * n].reshape(-1, n)
    times = (np.arange(len(usable)) * n + n / 2) / rate
    return times, usable.min(axis=1), usable.max(axis=1)


class WaveformView(QWidget):
    """The voice waveform under the timeline, drawn with the timeline's own x_of() so the
    two playheads line up to the pixel (a separate plot with its own scale drifted)."""

    clicked = Signal(float)

    def __init__(self, session: Session, timeline: TimelineView, parent: QWidget | None = None):
        super().__init__(parent)
        self.s = session
        self.timeline = timeline
        self.t = 0.0
        self.setFixedHeight(64)
        self._env: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
        self._peak = 1.0
        self._loaded = ""
        session.changed.connect(self._reload)
        timeline.view_changed.connect(lambda *_: self.update())
        self._reload("scene")

    def _reload(self, what: str) -> None:
        if what not in ("scene", "audio") or self.s.scene is None:
            return
        wav = self.s.episode.audio_wav(self.s.scene)
        key = f"{wav}:{wav.stat().st_mtime if wav.exists() else 0}"
        if key == self._loaded:
            return
        self._loaded = key
        self._env = envelope(wav) if wav.exists() else None
        if self._env is not None:
            _, lo, hi = self._env
            self._peak = max(float(np.abs(lo).max()), float(np.abs(hi).max()), 1e-6)
        self.update()

    def dx(self) -> float:
        """Where the timeline's x = 0 is in this widget."""
        return float(self.mapFromGlobal(self.timeline.mapToGlobal(QPointF(0, 0))).x())

    def x_of(self, t: float) -> float:
        return self.timeline.x_of(t) + self.dx()

    def set_range(self, _start: float, _end: float) -> None:
        self.update()

    def set_playhead(self, t: float) -> None:
        self.t = t
        self.update()

    def paintEvent(self, _e: Any) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), C("panel"))
        dx = self.dx()
        left = dx + LABEL_W
        p.setClipRect(QRectF(left, 0, self.width() - left, self.height()))
        mid, half = self.height() / 2, self.height() / 2 - 3
        if self._env is not None:
            times, lo, hi = self._env
            xs = self.timeline.x_of(0.0) + dx + times * self.timeline.px_per_s
            vis = np.nonzero((xs >= left - 2) & (xs <= self.width() + 2))[0]
            if len(vis):
                a, b = max(int(vis[0]) - 1, 0), min(int(vis[-1]) + 2, len(xs))
                xs, lo, hi = xs[a:b], lo[a:b] / self._peak, hi[a:b] / self._peak
                top = [QPointF(x, mid - y * half) for x, y in zip(xs, hi, strict=True)]
                bottom = [QPointF(x, mid - y * half) for x, y in zip(xs, lo, strict=True)]
                fill = C("accent", 90)
                p.setPen(QPen(C("accent"), 1))
                p.setBrush(fill)
                p.drawPolygon(QPolygonF(top + bottom[::-1]))
        x = self.x_of(self.t)
        p.setPen(QPen(C("accent"), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        p.setClipping(False)
        p.fillRect(QRectF(0, 0, left, self.height()), C("panel_alt"))
        p.setPen(QPen(C("border"), 1))
        p.drawLine(QPointF(left, 0), QPointF(left, self.height()))
        p.setPen(C("muted"))
        p.drawText(
            QRectF(dx + 10, 0, LABEL_W - 10, self.height()), Qt.AlignmentFlag.AlignVCenter, "voice"
        )

    def mousePressEvent(self, e: Any) -> None:
        x = e.position().x() - self.dx()
        if x > LABEL_W:
            self.clicked.emit(self.timeline.t_of(x))


# ---------------------------------------------------------------- player


class Player(QObject):
    """Plays the voice and the effect clips from the playhead. The clock is an elapsed
    timer, so playback runs (silently) even where there is no audio device."""

    position = Signal(float)
    state = Signal(bool)

    def __init__(self, session: Session, parent: QObject | None = None):
        super().__init__(parent)
        self.s = session
        self.playing = False
        self.start_t = 0.0
        self.stop_at: float | None = None
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self._voice: Any = None
        self._effects: list[tuple[float, Any, Any]] = []
        self._fired: set[int] = set()
        self._audio_ok = True

    def _media(self, path: Path, gain_db: float = 0.0) -> Any:
        if not self._audio_ok:
            return None
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            player = QMediaPlayer(self)
            out = QAudioOutput(self)
            out.setVolume(min(1.0, 10 ** (gain_db / 20)))
            player.setAudioOutput(out)
            player.setSource(QUrl.fromLocalFile(str(path)))
            player.setProperty("studio_out", out)  # keep the output alive
            return player
        except Exception:
            self._audio_ok = False
            return None

    def play(self, t: float, stop_at: float | None = None) -> None:
        self.stop()
        self.start_t, self.stop_at = t, stop_at
        wav = self.s.episode.audio_wav(self.s.scene or "")
        if wav.exists():
            self._voice = self._media(wav)
            if (voice := self._voice) is not None:
                media_seek(
                    voice, lambda: self.now() * 1000, play=True, wanted=lambda: self._voice is voice
                )
        timing = self.s.timing()
        self._effects = []
        for clip in self.s.doc.get("audio", []):
            try:
                at = timing.resolve(clip["at"])
            except (ValueError, StalePinError):
                continue
            if at >= t - 0.01:
                self._effects.append(
                    (at, self.s.episode.root / clip["file"], clip.get("gain", 0.0))
                )
        self._fired = set()
        self.clock.start()
        self.playing = True
        self.timer.start()
        self.state.emit(True)

    def now(self) -> float:
        return self.start_t + self.clock.elapsed() / 1000 if self.playing else self.start_t

    def _tick(self) -> None:
        t = self.now()
        for i, (at, path, gain) in enumerate(self._effects):
            if i not in self._fired and t >= at:
                self._fired.add(i)
                m = self._media(path, gain)
                if m is not None:
                    m.play()
        end = self.stop_at if self.stop_at is not None else self.s.duration
        if t >= end:
            self.position.emit(end)
            self.stop()
            return
        self.position.emit(t)

    def stop(self) -> None:
        if self._voice is not None:
            self._voice.stop()
            self._voice = None
        was = self.playing
        self.playing = False
        self.timer.stop()
        if was:
            self.state.emit(False)

    def toggle(self, t: float) -> None:
        if self.playing:
            self.start_t = self.now()
            self.stop()
        else:
            self.play(t)


# ---------------------------------------------------------------- beat panel


class BeatPanel(QWidget):
    play_range = Signal(float, float)

    def __init__(self, session: Session, parent: QWidget | None = None):
        super().__init__(parent)
        self.s = session
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        head = QLabel("Beats")
        head.setObjectName("heading")
        lay.addWidget(head)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setMinimumHeight(110)
        self.list.currentRowChanged.connect(self._row_changed)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        self.btn_add = self._tool("plus", "Add a beat after the selected one", self._add)
        self.btn_del = self._tool("delete-outline", "Delete the beat", self._delete)
        self.btn_up = self._tool("arrow-up", "Move up", lambda: self._move(-1))
        self.btn_down = self._tool("arrow-down", "Move down", lambda: self._move(1))
        self.btn_play = self._tool("play-outline", "Play the beat's range", self._play)
        for b in (self.btn_add, self.btn_del, self.btn_up, self.btn_down, self.btn_play):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("What the viewer sees while these words are spoken")
        self.text.setFixedHeight(70)
        lay.addWidget(self.text)
        save_row = QHBoxLayout()
        self.btn_save = QPushButton("Save wording")
        self.btn_save.clicked.connect(self._reword)
        self.btn_pin = QPushButton("Pin to selected words")
        self.btn_pin.setObjectName("primary")
        self.btn_pin.clicked.connect(self._pin)
        save_row.addWidget(self.btn_save)
        save_row.addWidget(self.btn_pin)
        lay.addLayout(save_row)

        nudge = QHBoxLayout()
        for label, edge, delta in (
            ("start −", "start", -1),
            ("start +", "start", 1),
            ("end −", "end", -1),
            ("end +", "end", 1),
            ("◀ move", "move", -1),
            ("move ▶", "move", 1),
        ):
            b = QToolButton()
            b.setText(label)
            b.clicked.connect(lambda _=False, e=edge, d=delta: self._nudge(e, d))
            nudge.addWidget(b)
        lay.addLayout(nudge)

        self.pin_label = QLabel("")
        self.pin_label.setObjectName("muted")
        self.pin_label.setWordWrap(True)
        lay.addWidget(self.pin_label)
        self.beat_note = QLineEdit()
        self.beat_note.setPlaceholderText("Note on this beat, for Claude")
        self.beat_note.editingFinished.connect(self._beat_note)
        lay.addWidget(self.beat_note)
        self.scene_note = QLineEdit()
        self.scene_note.setPlaceholderText("Note on the scene, for Claude")
        self.scene_note.editingFinished.connect(self._scene_note)
        lay.addWidget(self.scene_note)
        session.changed.connect(self._refresh)
        session.selection_changed.connect(self._sync_selection)
        self._refresh("scene")

    def _tool(self, icon: str, tip: str, fn: Any) -> QToolButton:
        b = QToolButton()
        b.setIcon(theme.icon(icon))
        b.setToolTip(tip)
        b.clicked.connect(fn)
        return b

    def current(self) -> int | None:
        row = self.list.currentRow()
        return row + 1 if row >= 0 else None

    def _refresh(self, what: str) -> None:
        if what == "live":
            return
        keep = self.current()
        self.list.blockSignals(True)
        self.list.clear()
        stale = set(self.s.stale_pins())
        for n, text in enumerate(self.s.beats, 1):
            pin = self.s.timing_data["beats"].get(str(n)) or {}
            mark = (
                " ⚠ stale"
                if n in stale
                else ("" if pin.get("from") is not None else " · not pinned")
            )
            item = QListWidgetItem(f"{n}. {text.splitlines()[0] if text else ''}{mark}")
            item.setToolTip(text)
            item.setForeground(QColor(theme.TOKENS["warn"] if n in stale else theme.beat_color(n)))
            self.list.addItem(item)
        if keep and keep <= self.list.count():
            self.list.setCurrentRow(keep - 1)
        self.list.blockSignals(False)
        if self.scene_note.text() != self.s.timing_data.get("note", ""):
            self.scene_note.setText(self.s.timing_data.get("note", ""))
        self._row_changed(self.list.currentRow())

    def _sync_selection(self) -> None:
        n = self.s.selection.beat
        if n and n != self.current() and n <= self.list.count():
            self.list.setCurrentRow(n - 1)

    def _row_changed(self, row: int) -> None:
        n = row + 1 if row >= 0 else None
        has = n is not None
        for w in (
            self.btn_del,
            self.btn_up,
            self.btn_down,
            self.btn_play,
            self.btn_save,
            self.btn_pin,
            self.beat_note,
            self.text,
        ):
            w.setEnabled(has)
        if n is None:
            self.text.setPlainText("")
            self.pin_label.setText("")
            return
        self.text.setPlainText(self.s.beats[n - 1])
        pin = self.s.timing_data["beats"].get(str(n)) or {}
        if pin.get("from") is None:
            self.pin_label.setText("Not pinned: select words on the timeline, then Pin.")
        elif n in self.s.stale_pins():
            self.pin_label.setText(f"Stale pin, was “{pin.get('text', '')}”: re-pin it.")
        else:
            self.pin_label.setText(f"Words {pin['from']}–{pin['to']}: “{pin.get('text', '')}”")
        self.beat_note.setText(pin.get("note", ""))
        if self.s.selection.beat != n:
            sel = (
                (pin["from"], pin["to"])
                if pin.get("from") is not None and n not in self.s.stale_pins()
                else None
            )
            self.s.selection.beat = n
            if sel:
                self.s.selection.words = sel
            self.s.selection_changed.emit()

    def _add(self) -> None:
        n = self.s.add_beat("New beat.", self.current())
        self.list.setCurrentRow(n - 1)

    def _delete(self) -> None:
        n = self.current()
        if n:
            self.s.delete_beat(n)

    def _move(self, delta: int) -> None:
        n = self.current()
        if n:
            m = self.s.move_beat(n, delta)
            self.list.setCurrentRow(m - 1)

    def _reword(self) -> None:
        n = self.current()
        text = self.text.toPlainText().strip()
        if n and text:
            self.s.reword_beat(n, text)

    def _pin(self) -> None:
        n = self.current()
        if n and self.s.selection.words:
            a, b = self.s.selection.words
            self.s.pin(n, min(a, b), max(a, b))

    def _nudge(self, edge: str, delta: int) -> None:
        n = self.current()
        if n:
            self.s.nudge_pin(n, edge, delta)

    def _play(self) -> None:
        n = self.current()
        if n:
            try:
                a, b = self.s.timing().beat_range(n)
            except (ValueError, StalePinError):
                return
            self.play_range.emit(a, b)

    def _beat_note(self) -> None:
        n = self.current()
        pin = self.s.timing_data["beats"].get(str(n)) or {}
        if n and self.beat_note.text() != pin.get("note", ""):
            self.s.set_note(self.beat_note.text(), n)

    def _scene_note(self) -> None:
        if self.scene_note.text() != self.s.timing_data.get("note", ""):
            self.s.set_note(self.scene_note.text())


def painter_path_round(rect: QRectF, r: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    return path
