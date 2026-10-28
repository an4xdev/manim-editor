"""The exact preview: after each save, debounced 2 s, a QProcess renders the scene with
`manim -ql` into <episode>/media/studio/preview/, cached by a hash of everything the render
depends on. The player shows it synced to the playhead. "Still at playhead" renders one
frame (`manim -s` with the scene cut at t)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from studio import theme
from studio.episode import Episode
from studio.model import Library, Node, expand_scene
from studio.render import SCENE_FILE, python_exe
from studio.timeline import media_seek

DEBOUNCE_MS = 2000

log = logging.getLogger("studio.preview")


def used_elements(doc: dict, lib: Library) -> list[str]:
    names: set[str] = set()

    def walk(nodes: list[Node]) -> None:
        for n in nodes:
            if n.use and n.use in lib.elements:
                names.add(n.use)
            walk(n.children)

    with contextlib.suppress(Exception):
        walk(expand_scene(doc, lib))
    return sorted(names)


def cache_key(ep: Episode, scene: str, doc: dict, fmt: str, lib: Library | None = None) -> str:
    """Hash of the scene, the elements it uses, style.json, the pins and the audio json."""
    lib = lib or Library.load(ep.root)
    h = hashlib.sha1()
    h.update(json.dumps(doc, sort_keys=True).encode())
    for name in used_elements(doc, lib):
        h.update(json.dumps(lib.elements[name], sort_keys=True).encode())
    h.update(json.dumps(ep.style(), sort_keys=True).encode())
    h.update(json.dumps(ep.scene_timing(scene).get("beats", {}), sort_keys=True).encode())
    audio = ep.audio_json(scene)
    h.update(audio.read_bytes() if audio.exists() else b"")
    for clip in doc.get("audio", []):
        f = ep.root / clip["file"]
        h.update(f"{clip['file']}:{f.stat().st_mtime if f.exists() else 0}".encode())
    h.update(fmt.encode())
    return h.hexdigest()[:16]


class PreviewRenderer(QObject):
    """Background renders; one at a time, the newest request wins."""

    ready = Signal(str)  # path of the mp4
    still_ready = Signal(str)
    started = Signal(str)
    log = Signal(str)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.proc: QProcess | None = None
        self.pending: tuple | None = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(DEBOUNCE_MS)
        self.timer.timeout.connect(self._start_pending)
        self._current: tuple | None = None

    def cached(
        self, ep: Episode, scene: str, doc: dict, fmt: str, lib: Library | None = None
    ) -> str | None:
        """The rendered preview for this exact state, if there is one."""
        out = (
            ep.media
            / "studio"
            / "preview"
            / f"{scene}_{fmt}_{cache_key(ep, scene, doc, fmt, lib)}.mp4"
        )
        return str(out) if out.exists() else None

    def request(
        self,
        ep: Episode,
        scene: str,
        doc: dict,
        fmt: str,
        lib: Library | None = None,
        debounce: bool = True,
    ) -> str | None:
        """Returns the cached path at once if it exists, else schedules a render."""
        key = cache_key(ep, scene, doc, fmt, lib)
        out = ep.media / "studio" / "preview" / f"{scene}_{fmt}_{key}.mp4"
        if out.exists():
            self.ready.emit(str(out))
            return str(out)
        self.pending = ("video", ep, scene, fmt, out, None)
        if debounce:
            self.timer.start()
        else:
            self._start_pending()
        return None

    def still(self, ep: Episode, scene: str, fmt: str, t: float) -> None:
        out = ep.media / "studio" / "preview" / f"{scene}_{fmt}_still.png"
        self.pending = ("still", ep, scene, fmt, out, t)
        self.timer.stop()
        self._start_pending()

    def _start_pending(self) -> None:
        if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
            return  # started again when the running one finishes
        if self.pending is None:
            return
        kind, ep, scene, fmt, out, t = self._current = self.pending
        self.pending = None
        tmp = out.parent / f"tmp_{scene}_{fmt}_{kind}"
        tmp.mkdir(parents=True, exist_ok=True)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("SCENE_JSON", str(ep.scene_path(scene)))
        env.insert("FORMAT", fmt)
        env.insert("CAPTIONS", "1")
        env.insert("COLUMNS", "200")
        if t is not None:
            env.insert("STILL_AT", f"{t:.3f}")
        else:
            env.remove("STILL_AT")
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(env)
        self.proc.setWorkingDirectory(str(ep.root))
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        args = [
            "-m",
            "manim",
            "render",
            "-ql",
            "--disable_caching",
            "--progress_bar",
            "none",
            "--media_dir",
            str(tmp),
            "-o",
            scene,
        ]
        if kind == "still":
            args.append("-s")
        args += [str(SCENE_FILE), "JsonScene"]
        self.started.emit(f"{'still' if kind == 'still' else 'preview'} {scene} ({fmt})")
        log.info(f"render {kind} {scene} ({fmt}) -> {out.name}")
        self.proc.start(python_exe(), args)

    def _read(self) -> None:
        if self.proc is not None:
            text = bytes(self.proc.readAllStandardOutput().data()).decode(errors="replace")
            for line in text.splitlines():
                if line.strip():
                    self.log.emit(line.rstrip())

    def _finished(self, code: int, _status: Any) -> None:
        kind, ep, scene, fmt, out, t = self._current or (None,) * 6
        log.log(
            logging.INFO if code == 0 else logging.WARNING,
            f"render {kind} {scene} ({fmt}) finished with exit code {code}",
        )
        tmp = out.parent / f"tmp_{scene}_{fmt}_{kind}" if out else None
        if code == 0 and tmp is not None:
            pattern = "*.png" if kind == "still" else "*.mp4"
            found = [p for p in tmp.rglob(pattern) if "partial_movie_files" not in p.parts]
            if found:
                os.replace(found[0], out)
                (self.still_ready if kind == "still" else self.ready).emit(str(out))
            else:
                self.failed.emit(f"{scene}: manim wrote no file")
        elif tmp is not None:
            self.failed.emit(f"{scene}: manim exited with {code}")
        if tmp is not None:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)
        self._current = None
        if self.pending is not None:
            self._start_pending()

    def busy(self) -> bool:
        return self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning


class PreviewPanel(QWidget):
    """The -ql render, synced to the playhead; a still replaces it until the next render.

    Video frames go through a QVideoSink into a plain QLabel: QVideoWidget embeds a native
    window, which on Wayland turns its siblings (the canvas) native too and breaks their
    mouse grabs ("This plugin supports grabbing the mouse only for popup windows")."""

    render_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 2, 6, 0)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        bar.addWidget(self.status, 1)
        self.render_button = QPushButton("Render preview")
        self.render_button.setIcon(theme.icon("refresh"))
        self.render_button.setToolTip("Render the Manim -ql preview of the current state")
        self.render_button.clicked.connect(self.render_requested)
        bar.addWidget(self.render_button)
        lay.addLayout(bar)
        self.stack = QStackedWidget()
        self.label = QLabel("Manim -ql preview: press Render preview")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setObjectName("muted")
        self.label.setStyleSheet(f"background: {theme.TOKENS['bg']};")
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet(f"background: {theme.TOKENS['bg']};")
        self.stack.addWidget(self.label)
        self.stack.addWidget(self.image)
        self.player: Any = None
        self.sink: Any = None
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QVideoSink

            self.player = QMediaPlayer(self)
            self.sink = QVideoSink(self)
            self.player.setVideoSink(self.sink)
            self.sink.videoFrameChanged.connect(self._frame)
            self.player.errorOccurred.connect(lambda _e, msg: log.warning(f"preview player: {msg}"))
        except Exception:
            log.exception("no video playback for the preview")
            self.player = None
        lay.addWidget(self.stack)
        self.path: str | None = None
        self._pix: QPixmap | None = None
        self._showing_video = False
        self._playing = False

    def show_video(self, path: str) -> None:
        self.path = path
        self.set_stale(False)
        if self.player is None:
            self.label.setText(f"Rendered: {Path(path).name}")
            self.stack.setCurrentWidget(self.label)
            return
        self._showing_video = True
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.pause()
        self.stack.setCurrentWidget(self.image)

    def _frame(self, frame: Any) -> None:
        if not self._showing_video or not frame.isValid():
            return
        img = frame.toImage()
        if not img.isNull():
            self._pix = QPixmap.fromImage(img)
            self._fit()

    def show_still(self, path: str) -> None:
        self._showing_video = False
        if self.player is not None:
            self.player.pause()
        self._pix = QPixmap(path)
        self._fit()
        self.stack.setCurrentWidget(self.image)

    def _fit(self) -> None:
        if self._pix is not None and not self._pix.isNull():
            self.image.setPixmap(
                self._pix.scaled(
                    self.image.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def resizeEvent(self, _e: Any) -> None:
        self._fit()

    def seek(self, t: float) -> None:
        if self.player is not None and self.path and self._showing_video:
            media_seek(self.player, int(t * 1000))

    def play(self, t: float) -> None:
        if self.player is not None and self.path and self._showing_video:
            self._playing = True
            media_seek(self.player, int(t * 1000), play=True, wanted=lambda: self._playing)

    def pause(self) -> None:
        self._playing = False
        if self.player is not None:
            self.player.pause()

    def show_message(self, text: str) -> None:
        """Clear the picture and show a message instead."""
        self._showing_video = False
        if self.player is not None:
            self.player.pause()
        self.label.setText(text)
        self.stack.setCurrentWidget(self.label)

    def message(self, text: str) -> None:
        self.status.setText(text)
        if self.stack.currentWidget() is self.label:
            self.label.setText(text)

    def set_stale(self, stale: bool) -> None:
        """Show whether the picture matches the scene as it is now."""
        self.status.setText("Out of date — press Render preview" if stale else "")
