"""The window's side of the bridge (`bridge.py`): a local TCP server that lets the MCP server
see and drive the open window: scene, playhead, playback, format, view, selection, undo,
the conflict banner, previews, screenshots and the log. Edits still go through the files."""

from __future__ import annotations

import json
import logging
import os
import secrets
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket

from studio.bridge import connection_file
from studio.episode import atomic_write

if TYPE_CHECKING:
    from studio.app import MainWindow

log = logging.getLogger("studio.bridge")

VIEWS = ("canvas", "split", "preview")


class BridgeServer(QObject):
    def __init__(self, win: MainWindow):
        super().__init__(win)
        self.win = win
        self.token = secrets.token_hex(16)
        self.server = QTcpServer(self)
        self.server.newConnection.connect(self._connection)
        self.path = connection_file(win.s.episode.root)
        if not self.server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            log.warning(f"bridge: cannot listen: {self.server.errorString()}")
            return
        info = {"port": self.server.serverPort(), "token": self.token, "pid": os.getpid()}
        try:
            atomic_write(self.path, json.dumps(info) + "\n")
            self.path.chmod(0o600)
        except OSError as e:
            log.warning(f"bridge: cannot write {self.path}: {e}")
        log.info(f"bridge on 127.0.0.1:{self.server.serverPort()}")

    def close(self) -> None:
        """Stop listening; remove the connection file when it is still this window's."""
        self.server.close()
        try:
            if json.loads(self.path.read_text(encoding="utf-8")).get("token") == self.token:
                self.path.unlink()
        except (OSError, ValueError):
            pass

    # ------------------------------------------------------------ the protocol

    def _connection(self) -> None:
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            buf = bytearray()

            def read(sock: QTcpSocket = sock, buf: bytearray = buf) -> None:
                buf += bytes(sock.readAll().data())
                while b"\n" in buf:
                    i = buf.index(b"\n")
                    line, buf[:] = bytes(buf[:i]), buf[i + 1 :]
                    sock.write(json.dumps(self.handle(line), default=str).encode() + b"\n")
                    sock.flush()

            sock.readyRead.connect(read)
            sock.disconnected.connect(sock.deleteLater)

    def handle(self, line: bytes) -> dict[str, Any]:
        try:
            req = json.loads(line)
            if req.get("token") != self.token:
                return {"ok": False, "error": "bad token"}
            fn = getattr(self, f"cmd_{req.get('cmd')}", None)
            if fn is None:
                return {"ok": False, "error": f"unknown command {req.get('cmd')!r}"}
            log.info(f"bridge: {req['cmd']} {req.get('args') or ''}")
            return {"ok": True, "result": fn(**(req.get("args") or {}))}
        except Exception as e:  # noqa: BLE001 - every failure goes back to the caller
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ------------------------------------------------------------ commands

    def cmd_status(self) -> dict[str, Any]:
        w, s = self.win, self.win.s
        sel = s.selection
        sizes = w.view_split.sizes()
        view = "canvas" if sizes[1] == 0 else ("preview" if sizes[0] == 0 else "split")
        return {
            "episode": str(s.episode.root),
            "scene": s.scene,
            "thumbnail": s.is_thumbnail,
            "seconds": round(w.timeline.t, 3),
            "duration": s.duration if s.scene else 0.0,
            "playing": w.player.playing,
            "format": w.fmt,
            "view": view,
            "guides": w.canvas.show_guides,
            "selection": {k: v for k, v in vars(sel).items() if v not in (None, [])},
            "dirty": s.dirty,
            "conflict": w.banner.label.text() if w.banner.isVisible() else None,
            "undo": s.undo.undoText() if s.undo.canUndo() else None,
            "redo": s.undo.redoText() if s.undo.canRedo() else None,
            "evaluator_error": s.evaluator_error,
            "quality": w.quality,
            "running": [p.arguments()[1] for p in w.procs if len(p.arguments()) > 1],
            "status_bar": w.statusBar().currentMessage(),
        }

    def cmd_open(self, scene: str) -> dict[str, Any]:
        s = self.win.s
        if scene not in s.scenes() + s.episode.thumbnails():
            raise ValueError(f"no scene or thumbnail {scene!r}")
        self.win.open_scene(scene)
        return self.cmd_status()

    def cmd_seek(self, seconds: float) -> dict[str, Any]:
        self.win.seek(max(0.0, min(float(seconds), self.win.s.duration)))
        return self.cmd_status()

    def cmd_play(self, play: bool = True, seconds: float | None = None) -> dict[str, Any]:
        w = self.win
        if seconds is not None:
            w.seek(float(seconds))
        if play != w.player.playing:
            w.toggle_play()
        return self.cmd_status()

    def cmd_view(
        self,
        format: str | None = None,
        view: str | None = None,
        guides: bool | None = None,
        fit_timeline: bool = False,
    ) -> dict[str, Any]:
        w = self.win
        if format is not None:
            if format not in ("horizontal", "vertical"):
                raise ValueError("format is horizontal or vertical")
            w.set_format(format)
        if view is not None:
            if view not in VIEWS:
                raise ValueError(f"view is one of {', '.join(VIEWS)}")
            w.view_group.button(VIEWS.index(view)).setChecked(True)
            w.set_view_mode(VIEWS.index(view))
        if guides is not None:
            w.btn_guides.setChecked(guides)
            w._guides(guides)
        if fit_timeline:
            w.timeline.fit()
        return self.cmd_status()

    def cmd_select(self, **kw: Any) -> dict[str, Any]:
        if kw.get("words") is not None:
            kw["words"] = tuple(kw["words"])
        self.win.s.select(**{k: v for k, v in kw.items() if v is not None})
        return self.cmd_status()

    def cmd_undo(self, steps: int = 1, redo: bool = False) -> dict[str, Any]:
        stack = self.win.s.undo
        for _ in range(max(1, steps)):
            if redo and stack.canRedo():
                stack.redo()
            elif not redo and stack.canUndo():
                stack.undo()
        return self.cmd_status()

    def cmd_conflict(self, keep: str) -> dict[str, Any]:
        s = self.win.s
        if keep == "mine":
            s.keep_mine()
        elif keep == "disk":
            s.reload()
        else:
            raise ValueError("keep is mine or disk")
        self.win.banner.hide()
        return self.cmd_status()

    def cmd_preview(self) -> dict[str, Any]:
        self.win.request_preview(False)
        return self.cmd_status()

    def cmd_still(self) -> dict[str, Any]:
        self.win.still()
        return self.cmd_status()

    def cmd_screenshot(self, part: str = "window") -> str:
        w = self.win
        widgets = {
            "window": w,
            "canvas": w.canvas,
            "timeline": w.dock_timeline,
            "preview": w.preview,
            "properties": w.dock_props,
        }
        if part not in widgets:
            raise ValueError(f"part is one of {', '.join(widgets)}")
        dest = w.s.episode.media / "studio" / "screens" / f"{part}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not widgets[part].grab().save(str(dest)):
            raise RuntimeError(f"cannot save {dest}")
        return str(dest)

    def cmd_log(self, lines: int = 100) -> list[str]:
        return self.win.log.toPlainText().splitlines()[-max(1, lines) :]

    def cmd_prompt(self, kind: str = "auto") -> str:
        return self.win.s.ask_claude_prompt(kind)
