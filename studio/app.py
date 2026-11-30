"""`studio <episode>`: the desktop app."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from studio import logs, theme
from studio.bridge_server import BridgeServer
from studio.canvas import Canvas
from studio.elements import ElementEditor
from studio.model import PRIMITIVES
from studio.preferences import PreferencesDialog, Prefs, keep_geometry, keep_splitter
from studio.preview import PreviewPanel, PreviewRenderer
from studio.properties import PropertiesPanel
from studio.render import QUALITIES, python_exe
from studio.session import Session
from studio.timeline import BeatPanel, Player, TimelineView, WaveformView

log = logging.getLogger("studio")


class Banner(QFrame):
    """The red conflict banner: keep mine / take disk. Never merge silently."""

    def __init__(self, session: Session, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 8, 6)
        self.label = QLabel("")
        lay.addWidget(self.label, 1)
        keep = QPushButton("Keep mine")
        keep.clicked.connect(lambda: (session.keep_mine(), self.hide()))
        take = QPushButton("Take disk")
        take.clicked.connect(lambda: (session.reload(), self.hide()))
        lay.addWidget(keep)
        lay.addWidget(take)
        self.hide()
        session.conflict.connect(self.show_message)

    def show_message(self, text: str) -> None:
        self.label.setText(text)
        self.show()


class MainWindow(QMainWindow):
    def __init__(self, episode: Path | str):
        super().__init__()
        self.s = Session(episode)
        self.prefs = Prefs()
        self.setWindowTitle(f"Studio — {self.s.episode.name}")
        self.resize(1500, 920)
        self.player = Player(self.s, self)
        self.renderer = PreviewRenderer(self)
        self.procs: list[QProcess] = []
        self.fmt = "horizontal"

        # centre: banner + canvas | preview
        centre = QWidget()
        centre.setObjectName("centre")
        cl = QVBoxLayout(centre)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.setSpacing(6)
        self.banner = Banner(self.s)
        cl.addWidget(self.banner)
        self.canvas = Canvas(self.s)
        self.preview = PreviewPanel()
        self.view_split = QSplitter(Qt.Orientation.Vertical)
        self.view_split.addWidget(self.canvas)
        self.view_split.addWidget(self.preview)
        self.view_split.setSizes([620, 0])
        cl.addWidget(self.view_split, 1)
        self.setCentralWidget(centre)

        self._toolbar()
        self._docks()
        self._menus()
        self._wire()
        self.log_bridge = logs.LogBridge(self)
        self.log_bridge.record.connect(self._log_record)
        self._log_handler = logs.attach(self.log_bridge)
        log.info(f"open episode {self.s.episode.root}")
        self.apply_prefs()
        self.save_label = QLabel("")
        self.save_label.setObjectName("muted")
        self.save_label.setToolTip("Every change is saved at once; Ctrl+Z undoes")
        self.statusBar().addPermanentWidget(self.save_label)
        self.s.saved.connect(
            lambda: (
                self.save_label.setStyleSheet(""),
                self.save_label.setText(f"Saved {time.strftime('%H:%M:%S')}"),
            )
        )
        self.s.conflict.connect(
            lambda _m: (
                self.save_label.setStyleSheet(f"color: {theme.TOKENS['error']};"),
                self.save_label.setText("Conflict — not saved"),
            )
        )
        self.statusBar().showMessage("Ready")
        settings = QSettings("Studio", "Studio")
        if not settings.value("layout/main") and settings.value(
            "geometry"
        ):  # from before keep_geometry
            settings.setValue("layout/main", settings.value("geometry"))
            settings.setValue("layout/main_state", settings.value("state"))
        keep_geometry(self, "main")
        scenes = self.s.scenes()
        if scenes:
            self.open_scene(scenes[0])
        QTimer.singleShot(0, self.timeline.fit)
        # the MCP server's way into this window (app_* tools)
        self.bridge = BridgeServer(self)

    # ------------------------------------------------------------ building

    def _tool(
        self, icon: str, tip: str, fn: Any, checkable: bool = False, text: str = ""
    ) -> QToolButton:
        b = QToolButton()
        b.setIcon(theme.icon(icon))
        b.setToolTip(tip)
        if text:
            b.setText(text)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setCheckable(checkable)
        if fn:
            b.clicked.connect(fn)
        return b

    def _toolbar(self) -> None:
        tb = self.addToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        self.btn_play = self._tool("play", "Play / pause (Space)", self.toggle_play)
        tb.addWidget(self.btn_play)
        self.time_label = QLabel("0.00 / 0.00 s")
        self.time_label.setObjectName("mono")
        self.time_label.setMinimumWidth(120)
        tb.addWidget(self.time_label)
        tb.addSeparator()
        self.fmt_group = QButtonGroup(self)
        for i, (_fmt, label, icon) in enumerate(
            (("horizontal", "16:9", "monitor"), ("vertical", "9:16", "cellphone"))
        ):
            b = self._tool(icon, f"Lay out for {label}", None, checkable=True, text=label)
            b.setChecked(i == 0)
            self.fmt_group.addButton(b, i)
            tb.addWidget(b)
        self.fmt_group.idClicked.connect(lambda i: self.set_format(("horizontal", "vertical")[i]))
        self.btn_guides = self._tool(
            "border-outside", "Safe-zone guides", lambda on: self._guides(on), checkable=True
        )
        self.btn_guides.setChecked(True)
        tb.addWidget(self.btn_guides)
        self.view_group = QButtonGroup(self)
        for i, (label, icon) in enumerate(
            (
                ("Canvas", "vector-square"),
                ("Split", "view-split-horizontal"),
                ("Preview", "movie-open-outline"),
            )
        ):
            b = self._tool(icon, f"{label} view", None, checkable=True)
            b.setChecked(i == 0)
            self.view_group.addButton(b, i)
            tb.addWidget(b)
        self.view_group.idClicked.connect(self.set_view_mode)
        tb.addSeparator()
        self.act_undo = undo = self.s.undo.createUndoAction(self, "Undo")
        undo.setIcon(theme.icon("undo"))
        undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.act_redo = redo = self.s.undo.createRedoAction(self, "Redo")
        redo.setIcon(theme.icon("redo"))
        redo.setShortcut(QKeySequence.StandardKey.Redo)
        for act in (undo, redo):  # also while a dock floats or a field has focus
            act.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        tb.addAction(undo)
        tb.addAction(redo)
        tb.addSeparator()
        add = self._tool("shape-plus-outline", "Add an element at the centre", None, text="Add")
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add_menu = QMenu(add)
        add.setMenu(self.add_menu)
        tb.addWidget(add)
        tb.addWidget(
            self._tool("puzzle-edit-outline", "Element editor", self.edit_element, text="Element")
        )
        tb.addWidget(
            self._tool(
                "group",
                "Make element from selection (shift-click to select several)",
                self.make_element,
            )
        )
        tb.addSeparator()
        tb.addWidget(
            self._tool(
                "account-voice",
                "Regenerate the scene's audio (style.json's voice)",
                self.regenerate_audio,
            )
        )
        tb.addWidget(self._tool("camera-iris", "Still at playhead (manim -s)", self.still))
        tb.addWidget(
            self._tool("refresh", "Render the -ql preview now", lambda: self.request_preview(False))
        )
        tb.addSeparator()
        ask = self._tool(
            "robot-outline", "Ask Claude: copy a ready prompt", None, text="Ask Claude"
        )
        ask.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        ask.clicked.connect(lambda: self.ask_claude("auto"))
        menu = QMenu(ask)
        for kind, label in (
            ("draft", "Draft this scene from its beats"),
            ("notes", "Apply the notes"),
            ("review", "Review against beats and pins"),
        ):
            menu.addAction(label, lambda k=kind: self.ask_claude(k))
        ask.setMenu(menu)
        tb.addWidget(ask)
        export = self._tool("export", "Render and export", None, text="Export")
        export.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        export.setMenu(self._export_menu())
        tb.addWidget(export)

    def _export_menu(self) -> QMenu:
        menu = QMenu(self)
        q_menu = menu.addMenu("Quality")
        self.quality = self.prefs.export_quality
        group = QActionGroup(self)
        self.quality_actions: dict[str, QAction] = {}
        for q, name in QUALITIES.items():
            act = QAction(f"{q} — {name}", self, checkable=True)
            act.setChecked(q == self.quality)
            self.quality_actions[q] = act
            act.triggered.connect(lambda _=False, qq=q: setattr(self, "quality", qq))
            group.addAction(act)
            q_menu.addAction(act)
        menu.addSeparator()
        menu.addAction(
            "Render film (all scenes)", lambda: self.run_tool("studio.render", "-q", self.quality)
        )
        menu.addAction(
            "Render this scene",
            lambda: self.run_tool("studio.render", self.s.scene, "-q", self.quality),
        )
        menu.addAction(
            "Render this scene, vertical",
            lambda: self.run_tool(
                "studio.render", self.s.scene, "-q", self.quality, "--format", "vertical"
            ),
        )
        menu.addAction(
            "Render this scene, no captions",
            lambda: self.run_tool(
                "studio.render", self.s.scene, "-q", self.quality, "--no-captions"
            ),
        )
        menu.addAction("Vertical clips (shorts)…", lambda: self.run_with_cta("studio.shorts"))
        menu.addAction(
            "Shorts cover at playhead",
            lambda: self.run_tool(
                "studio.shorts",
                self.s.scene,
                "-q",
                self.quality,
                "--cover",
                f"{self.timeline.t:.2f}",
            ),
        )
        menu.addAction(
            "Join vertical clips into one film",
            lambda: self.run_tool("studio.shorts", "--join-only"),
        )
        menu.addAction("Build everything…", lambda: self.run_with_cta("studio.build"))
        menu.addAction("Render thumbnails", lambda: self.run_tool("studio.thumbnails"))
        menu.addSeparator()
        menu.addAction("Check episode", lambda: self.run_tool("studio.check"))
        menu.addAction("Open media folder", self.open_media)
        return menu

    def _dock(self, title: str, widget: QWidget, area: Qt.DockWidgetArea) -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(title.lower())
        d.setWidget(widget)
        d.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self.addDockWidget(area, d)
        return d

    def _docks(self) -> None:
        left = QWidget()
        left.setObjectName("panel")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(6, 6, 6, 6)
        h = QLabel("Scenes")
        h.setObjectName("heading")
        ll.addWidget(h)
        self.scene_list = QListWidget()
        self.scene_list.currentItemChanged.connect(
            lambda cur, _prev: (
                cur is not None
                and cur.data(Qt.ItemDataRole.UserRole) != self.s.scene
                and self.open_scene(cur.data(Qt.ItemDataRole.UserRole))
            )
        )
        ll.addWidget(self.scene_list, 3)
        row = QHBoxLayout()
        h = QLabel("Thumbnails")
        h.setObjectName("heading")
        row.addWidget(h, 1)
        new_thumb = self._tool("plus", "New thumbnail (a blank frame in the episode's style)", None)
        new_thumb.clicked.connect(self.new_thumbnail)
        row.addWidget(new_thumb)
        ll.addLayout(row)
        self.thumb_list = QListWidget()
        self.thumb_list.setToolTip(
            "Thumbnails: one frame from the episode's elements and style; "
            "render 1280x720 (and 1080x1920 for 9:16) with the camera button"
        )
        self.thumb_list.currentItemChanged.connect(
            lambda cur, _prev: (
                cur is not None
                and cur.data(Qt.ItemDataRole.UserRole) != self.s.scene
                and self.open_scene(cur.data(Qt.ItemDataRole.UserRole))
            )
        )
        ll.addWidget(self.thumb_list, 1)
        h = QLabel("Elements")
        h.setObjectName("heading")
        ll.addWidget(h)
        self.element_list = QListWidget()
        self.element_list.setToolTip("Double-click to add to the scene; right-click to edit")
        self.element_list.itemDoubleClicked.connect(
            lambda it: self.add_element(it.data(Qt.ItemDataRole.UserRole))
        )
        self.element_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.element_list.customContextMenuRequested.connect(self._element_context)
        ll.addWidget(self.element_list, 2)
        self.dock_scenes = self._dock("Scenes", left, Qt.DockWidgetArea.LeftDockWidgetArea)

        self.props = PropertiesPanel(self.s)
        self.dock_props = self._dock(
            "Properties", self.props, Qt.DockWidgetArea.RightDockWidgetArea
        )

        tl = QWidget()
        tl.setObjectName("panel")
        tll = QVBoxLayout(tl)
        tll.setContentsMargins(0, 0, 0, 0)
        tll.setSpacing(0)
        self.timeline = TimelineView(self.s)
        scroll = QScrollArea()
        scroll.setWidget(self.timeline)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumHeight(28)  # a row or so; the dock can shrink to the waveform
        tll.addWidget(scroll, 1)
        self.waveform = WaveformView(self.s, self.timeline)
        tll.addWidget(self.waveform)
        self.hscroll = QScrollBar(Qt.Orientation.Horizontal)
        tll.addWidget(self.hscroll)
        self.beats = BeatPanel(self.s)
        # the beat panel needs ~400 px; scrolled, it no longer holds the dock that tall
        beats_scroll = QScrollArea()
        beats_scroll.setWidget(self.beats)
        beats_scroll.setWidgetResizable(True)
        beats_scroll.setFrameShape(QFrame.Shape.NoFrame)
        beats_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        split = QSplitter()
        split.addWidget(tl)
        split.addWidget(beats_scroll)
        split.setSizes([1100, 380])
        keep_splitter(split, "timeline_split")
        self.dock_timeline = self._dock("Timeline", split, Qt.DockWidgetArea.BottomDockWidgetArea)

        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.dock_log = self._dock("Log", self.log, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.tabifyDockWidget(self.dock_timeline, self.dock_log)
        self.dock_timeline.raise_()
        self.resizeDocks([self.dock_timeline], [340], Qt.Orientation.Vertical)
        self.resizeDocks([self.dock_scenes, self.dock_props], [230, 320], Qt.Orientation.Horizontal)

    def _menus(self) -> None:
        m = self.menuBar().addMenu("&File")
        m.addAction("Open episode…", self.open_episode, QKeySequence.StandardKey.Open)
        m.addAction("Restore backup…", self.restore_backup)
        m.addAction("Quit", self.close, QKeySequence.StandardKey.Quit)
        e = self.menuBar().addMenu("&Edit")
        e.addAction(self.act_undo)
        e.addAction(self.act_redo)
        e.addSeparator()
        prefs = e.addAction("Preferences…", self.edit_prefs)
        prefs.setShortcut(QKeySequence("Ctrl+,"))
        prefs.setMenuRole(QAction.MenuRole.PreferencesRole)
        v = self.menuBar().addMenu("&View")
        for d in (self.dock_scenes, self.dock_props, self.dock_timeline, self.dock_log):
            v.addAction(d.toggleViewAction())
        v.addSeparator()
        v.addAction("Fit timeline", self.timeline.fit, "Ctrl+0")
        h = self.menuBar().addMenu("&Help")
        h.addAction("Controls…", self.show_controls, QKeySequence(Qt.Key.Key_F1))
        h.addAction("Open log folder", self.open_logs)
        play = QAction("Play / pause", self)
        play.setShortcut(Qt.Key.Key_Space)
        play.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        play.triggered.connect(self.toggle_play)
        self.addAction(play)
        for key, fn in (
            (Qt.Key.Key_Home, lambda: self.seek(0)),
            (Qt.Key.Key_End, lambda: self.seek(self.s.duration)),
            ("Ctrl+1", lambda: self.set_format("horizontal")),
            ("Ctrl+2", lambda: self.set_format("vertical")),
        ):
            a = QAction(self)
            a.setShortcut(QKeySequence(key))
            a.triggered.connect(fn)
            self.addAction(a)

    def _wire(self) -> None:
        self.timeline.playhead_moved.connect(self.seek)
        self.waveform.clicked.connect(self.seek)
        self.timeline.view_changed.connect(self._view_changed)
        self.hscroll.valueChanged.connect(lambda v: self.timeline.set_view(v / 100))
        self.player.position.connect(lambda t: self.set_time(t, follow=True))
        self.player.state.connect(self._play_state)
        self.beats.play_range.connect(lambda a, b: (self.player.play(a, b), self.preview.play(a)))
        self.s.changed.connect(self._changed)
        self.s.message.connect(self.statusBar().showMessage)
        self.preview.render_requested.connect(lambda: self.request_preview(False))
        self.renderer.ready.connect(self._preview_ready)
        self.renderer.still_ready.connect(self._still_ready)
        self.renderer.started.connect(
            lambda m: (
                self.statusBar().showMessage(f"Rendering {m}…"),
                self.preview.message(f"Rendering {m}…"),
            )
        )
        self.renderer.log.connect(self._log)
        self.renderer.failed.connect(lambda m: (self._log(m), self.statusBar().showMessage(m)))
        self.s.selection_changed.connect(self._status)

    # ------------------------------------------------------------ scenes and lists

    def refresh_scenes(self) -> None:
        ep = self.s.episode
        titles, targets = ep.titles(), ep.targets()
        self.scene_list.blockSignals(True)
        scenes = self.s.scenes()
        # Rebuilding the list while it handles a click resets its scroll and lands the click on
        # another scene: when the scenes are the same, update the items in place.
        same = [
            self.scene_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.scene_list.count())
        ] == scenes
        if not same:
            self.scene_list.clear()
        for row, scene in enumerate(scenes):
            data = ep.words(scene)
            dur = f"{data['duration']:.1f} s" if data else "no audio"
            target = f" / {targets[scene]} s" if scene in targets else ""
            marks = []
            if ep.audio_stale(scene):
                marks.append("● audio")
            if ep.stale_pins(scene):
                marks.append("⚠ pins")
            length = ep.length_warning(scene)
            if length:
                marks.append("⚠ length")
            if not ep.scene_path(scene).exists():
                marks.append("○ no scene")
            text = f"{scene}  {titles.get(scene, '')}\n{dur}{target}  {'  '.join(marks)}"
            item = self.scene_list.item(row) if same else QListWidgetItem()
            item.setText(text)
            item.setData(Qt.ItemDataRole.UserRole, scene)
            item.setToolTip(f"The voice-over is {length}" if length else "")
            item.setForeground(QColor(theme.TOKENS["warn"] if marks else theme.TOKENS["text"]))
            font = item.font()
            font.setBold(scene == self.s.scene)
            item.setFont(font)
            if not same:
                self.scene_list.addItem(item)
            if scene == self.s.scene:
                self.scene_list.setCurrentItem(item)
        self.scene_list.blockSignals(False)
        self.thumb_list.blockSignals(True)
        self.thumb_list.clear()
        for thumb in ep.thumbnails():
            item = QListWidgetItem(theme.icon("image-outline"), thumb)
            item.setData(Qt.ItemDataRole.UserRole, thumb)
            self.thumb_list.addItem(item)
            if thumb == self.s.scene:
                self.thumb_list.setCurrentItem(item)
        if not self.s.is_thumbnail:
            self.thumb_list.setCurrentRow(-1)
        else:
            self.scene_list.blockSignals(True)
            self.scene_list.setCurrentRow(-1)
            self.scene_list.blockSignals(False)
        self.thumb_list.blockSignals(False)

    def refresh_elements(self) -> None:
        self.element_list.clear()
        self.add_menu.clear()
        prim = self.add_menu.addMenu("Primitive")
        for name in PRIMITIVES:
            if name != "group":
                prim.addAction(name, lambda n=name: self.add_element(n))
        self.add_menu.addSeparator()
        for name in sorted(self.s.lib.elements):
            origin = self.s.lib.origin.get(name, "library")
            item = QListWidgetItem(
                theme.icon("puzzle-outline" if origin == "library" else "puzzle"),
                f"{name}  ·  {origin}",
            )
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(self.s.lib.elements[name].get("description", ""))
            self.element_list.addItem(item)
            self.add_menu.addAction(f"{name} ({origin})", lambda n=name: self.add_element(n))

    def open_scene(self, scene: str) -> None:
        log.info(f"open scene {scene}")
        self.player.stop()
        self.s.open_scene(scene)
        thumb = self.s.is_thumbnail
        self.dock_timeline.widget().setEnabled(not thumb)
        self.btn_play.setEnabled(not thumb)
        self.dock_timeline.setWindowTitle(
            "Timeline (a thumbnail is one frame)" if thumb else "Timeline"
        )
        self.refresh_scenes()
        self.refresh_elements()
        self.set_time(0.0)
        self.timeline.fit()
        self.request_preview(True)

    def new_thumbnail(self) -> None:
        name, ok = QInputDialog.getText(
            self,
            "New thumbnail",
            "Name (lowercase letters, digits, - and _), e.g. main or variant-b:",
        )
        if not ok or not name.strip():
            return
        try:
            self.s.new_thumbnail(name.strip())
        except ValueError as e:
            QMessageBox.warning(self, "New thumbnail", str(e))
            return
        self.open_scene(name.strip())

    def open_episode(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Open episode", str(self.s.episode.root.parent)
        )
        if path:
            w = MainWindow(path)
            w.show()
            self.close()

    def _element_context(self, pos: Any) -> None:
        item = self.element_list.itemAt(pos)
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction("Add to scene", lambda: self.add_element(name))
        menu.addAction("Edit…", lambda: self.edit_element(name))
        menu.exec(self.element_list.mapToGlobal(pos))

    # ------------------------------------------------------------ time and playback

    def set_time(self, t: float, follow: bool = False) -> None:
        if self.s.is_thumbnail:
            t = 0.0  # a thumbnail is frame 0
        self.timeline.set_playhead(t, follow)
        t = self.timeline.t
        self.canvas.set_time(t)
        self.waveform.set_playhead(t)
        self.props.set_context(t, self.fmt)
        self.time_label.setText(f"{t:6.2f} / {self.s.duration:.2f} s")

    def seek(self, t: float) -> None:
        playing = self.player.playing
        if playing:
            self.player.play(t)
            self.preview.play(t)
        else:
            self.player.start_t = t
            self.preview.seek(t)
        self.set_time(t)

    def toggle_play(self) -> None:
        if self.s.is_thumbnail:
            return
        if self.player.playing:
            self.player.toggle(self.timeline.t)
            self.preview.pause()
        else:
            t = self.timeline.t if self.timeline.t < self.s.duration - 0.05 else 0.0
            self.player.play(t)
            self.preview.play(t)

    def _play_state(self, playing: bool) -> None:
        self.btn_play.setIcon(theme.icon("pause" if playing else "play"))
        if not playing:
            self.preview.pause()

    def _view_changed(self, start: float, end: float) -> None:
        self.waveform.set_range(start, end)
        total = max(self.s.duration, end - start)
        self.hscroll.blockSignals(True)
        self.hscroll.setRange(0, max(0, int((total - (end - start)) * 100)))
        self.hscroll.setPageStep(int((end - start) * 100))
        self.hscroll.setValue(int(start * 100))
        self.hscroll.blockSignals(False)

    # ------------------------------------------------------------ editing

    def set_format(self, fmt: str) -> None:
        self.fmt = fmt
        self.fmt_group.button(0 if fmt == "horizontal" else 1).setChecked(True)
        self.canvas.set_format(fmt)
        self.props.set_context(self.timeline.t, fmt)
        self.props.rebuild()
        self.request_preview(True)

    def set_view_mode(self, i: int) -> None:
        total = sum(self.view_split.sizes()) or 800
        self.view_split.setSizes([[total, 0], [total // 2, total // 2], [0, total]][i])
        if i:
            self.request_preview(True)  # renders only when auto preview is on

    def _guides(self, on: bool) -> None:
        self.canvas.show_guides = on
        self.canvas.update()

    def add_element(self, use: str) -> None:
        if self.s.scene is None:
            return
        new_id = self.s.add_element(use)
        self.s.select(element=new_id)

    def edit_element(self, name: str | None = None) -> None:
        if not name:
            sel = self.s.selection.element
            inst = self.s.instance(sel) if sel else None
            name = inst["use"] if inst and inst["use"] in self.s.lib.elements else None
        element = self.s.lib.elements.get(name) if name else None
        ElementEditor(self.s, element, self).exec()
        self.refresh_elements()

    def make_element(self) -> None:
        sel = self.s.selection
        ids = [i for i in [sel.element, *sel.extra] if i and "." not in i]
        if not ids:
            QMessageBox.information(
                self, "Make element", "Select elements on the canvas (shift-click for several)."
            )
            return
        name, ok = QInputDialog.getText(self, "Make element", "Element id:")
        if ok and name.strip():
            self.s.make_element(name.strip(), ids)
            self.refresh_elements()

    def _changed(self, what: str) -> None:
        if what == "live":
            return
        if what in ("episode", "audio", "pins", "beats", "scene"):
            self.refresh_scenes()
        if what in ("elements", "style"):
            self.refresh_elements()
        self.set_time(self.timeline.t)
        self.request_preview(True)

    def _status(self) -> None:
        ev = self.s.evaluator()
        has_text = ev is not None and any(n.kind in ("text", "mono") for n in ev.nodes.values())
        note = (
            "  ·  Text on the canvas is approximate (Qt vs Pango): check the -ql preview."
            if has_text
            else ""
        )
        sel = self.s.selection.element or "nothing selected"
        if "." in sel:
            root = sel.split(".")[0]
            sel += f" (a part of {root}: a drag moves only this part; Esc selects {root})"
        self.statusBar().showMessage(f"{self.s.scene}: {sel}{note}")

    # ------------------------------------------------------------ preview and processes

    def request_preview(self, debounce: bool = True) -> None:
        """debounce=True is an automatic request (after a change); False is the button."""
        if self.s.scene is None or not self.s.episode.scene_path(self.s.scene).exists():
            return
        if self.s.is_thumbnail:
            self.thumbnail_preview(render=not debounce)
            return
        if debounce and (self.view_split.sizes()[1] == 0 or not self.prefs.auto_preview):
            # preview hidden or auto preview off: show a matching render, never start one
            cached = self.renderer.cached(
                self.s.episode, self.s.scene, self.s.doc, self.fmt, self.s.lib
            )
            if cached:
                self._preview_ready(cached)
            else:
                self.preview.set_stale(True)
            return
        self.renderer.request(
            self.s.episode, self.s.scene, self.s.doc, self.fmt, self.s.lib, debounce
        )

    def _preview_ready(self, path: str) -> None:
        if Path(path).name.startswith(f"{self.s.scene}_{self.fmt}_"):
            self.preview.show_video(path)
            self.preview.seek(self.timeline.t)
            self.statusBar().showMessage(f"Preview ready: {Path(path).name}")

    def _still_ready(self, path: str) -> None:
        self.preview.show_still(path)
        if self.view_split.sizes()[1] == 0:
            self.set_view_mode(1)
            self.view_group.button(1).setChecked(True)

    def thumbnail_preview(self, render: bool = False) -> None:
        """Show the thumbnail's PNG for the current format; render it first when asked."""
        ep, thumb = self.s.episode, self.s.scene or ""
        png = ep.thumbnail_png(thumb, self.fmt)
        doc = ep.scene_path(thumb)
        if render:
            proc = self.run_tool("studio.thumbnails", thumb)
            proc.finished.connect(lambda code, _s: code == 0 and self.thumbnail_preview())
            self.preview.message(f"Rendering thumbnail {thumb}…")
            return
        if png.exists():
            self.preview.show_still(str(png))
            stale = doc.exists() and doc.stat().st_mtime > png.stat().st_mtime
            self.preview.set_stale(stale)
        else:
            self.preview.show_message("No render yet — press Render preview")
            self.preview.set_stale(True)

    def still(self) -> None:
        if self.s.is_thumbnail:
            self.thumbnail_preview(render=True)
            if self.view_split.sizes()[1] == 0:
                self.set_view_mode(1)
                self.view_group.button(1).setChecked(True)
            return
        if self.s.scene:
            self.renderer.still(self.s.episode, self.s.scene, self.fmt, self.timeline.t)

    def _log_record(self, text: str, level: int) -> None:
        self.log.appendPlainText(text)
        if level >= logging.ERROR:
            self.statusBar().showMessage(
                f"{text.splitlines()[0]}  (details: Help → Open log folder)"
            )

    def _log(self, line: str) -> None:
        self.log.appendPlainText(line)
        if " late at " in line or "Error" in line or "error" in line:
            self.statusBar().showMessage(line)

    def run_with_cta(self, module: str) -> None:
        """Shorts and build: edit the closing card and the caption highlight first; both are
        saved to style.json, where the tools read them."""
        from studio.model import resolve_color
        from studio.shorts import CTA, HIGHLIGHT

        ep = self.s.episode
        style = ep.style()
        dlg = QDialog(self)
        dlg.setWindowTitle("Vertical clips")
        form = QFormLayout(dlg)
        cta = QPlainTextEdit(style.get("cta", CTA))
        form.addRow("Closing card", cta)
        color = QColor(resolve_color(style.get("caption_highlight", HIGHLIGHT), style) or HIGHLIGHT)
        swatch = QPushButton()

        def show(c: QColor) -> None:
            nonlocal color
            color = c
            swatch.setText(c.name().upper())
            swatch.setStyleSheet(f"background: {c.name()}")

        def pick() -> None:
            c = QColorDialog.getColor(color, dlg, "Spoken word highlight")
            if c.isValid():
                show(c)

        show(color)
        swatch.clicked.connect(pick)
        form.addRow("Spoken word highlight", swatch)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        ep.set_style(cta=cta.toPlainText(), caption_highlight=color.name().upper())
        self.run_tool(module, "-q", self.quality)

    def run_tool(self, module: str, *args: str | None) -> QProcess:
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.setWorkingDirectory(str(self.s.episode.root))
        argv = ["-m", module, str(self.s.episode.root), *[a for a in args if a]]
        self._log(f"$ {module} {' '.join(argv[2:])}")
        log.info(f"run {module} {' '.join(argv[2:])}")
        proc.readyReadStandardOutput.connect(
            lambda: [
                self._log(x)
                for x in bytes(proc.readAllStandardOutput().data())
                .decode(errors="replace")
                .splitlines()
            ]
        )
        proc.finished.connect(
            lambda code, _s: (
                log.log(
                    logging.INFO if code == 0 else logging.WARNING,
                    f"{module} finished with exit code {code}",
                ),
                self._log(f"{module} finished with exit code {code}"),
                self.statusBar().showMessage(f"{module}: exit {code}"),
                self.procs.remove(proc) if proc in self.procs else None,
            )
        )
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUNBUFFERED", "1")  # lines reach the log as they are printed
        proc.setProcessEnvironment(env)
        self.procs.append(proc)
        self.dock_log.raise_()
        proc.start(python_exe(), argv)
        return proc

    def regenerate_audio(self) -> None:
        if self.s.scene:
            self.run_tool("studio.tts", self.s.scene)

    def ask_claude(self, kind: str) -> None:
        text = self.s.ask_claude_prompt(kind)
        QGuiApplication.clipboard().setText(text)
        self.statusBar().showMessage("Prompt for Claude copied to the clipboard")
        self._log(text)

    def open_media(self) -> None:
        self.s.episode.media.mkdir(exist_ok=True)
        open_folder(self.s.episode.media)

    def restore_backup(self) -> None:
        from studio.backups import list_backups

        if self.s.scene is None:
            return
        items = list_backups(self.s.episode, self.s.scene)
        if not items:
            QMessageBox.information(
                self,
                "Restore backup",
                f"No backups of {self.s.scene} yet. One is kept before the first edit and "
                "every N edits (Preferences).",
            )
            return
        choice, ok = QInputDialog.getItem(
            self,
            "Restore backup",
            f"Put {self.s.scene} back as it was (Ctrl+Z undoes the restore):",
            [b.summary() for b in items],
            0,
            False,
        )
        if ok:
            b = items[[x.summary() for x in items].index(choice)]
            self.s.restore_backup(b.path)

    def show_controls(self) -> None:
        from studio.help import ControlsDialog

        ControlsDialog(self).exec()

    def open_logs(self) -> None:
        folder = logs.current_dir() or logs.log_dir(self.prefs.log_dir)
        folder.mkdir(parents=True, exist_ok=True)
        open_folder(folder)

    def apply_prefs(self) -> None:
        p = self.prefs
        self.renderer.timer.setInterval(int(p.preview_delay_s * 1000))
        self.props.wheel_needs_focus = p.wheel_needs_focus
        self.s.backup_every = p.backup_every
        logs.set_level(p.log_level)
        folder = logs.log_dir(p.log_dir)
        if logs.current_dir() is not None and folder != logs.current_dir():
            try:
                logs.setup(p.log_level, folder)
            except OSError as e:
                QMessageBox.warning(
                    self,
                    "Log folder",
                    f"Cannot write logs to {folder}:\n{e}\n\nKeeping {logs.current_dir()}.",
                )
        self.quality = p.export_quality
        self.quality_actions[self.quality].setChecked(True)

    def edit_prefs(self) -> None:
        if PreferencesDialog(self.prefs, self).exec():
            self.apply_prefs()
            log.info("preferences changed")
            self.request_preview(True)

    def closeEvent(self, e: Any) -> None:
        log.info("close window")
        logs.detach(self._log_handler)
        self.bridge.close()
        self.player.stop()
        settings = QSettings("Studio", "Studio")
        settings.setValue("layout/main", self.saveGeometry())
        settings.setValue("layout/main_state", self.saveState())
        super().closeEvent(e)


def open_folder(path: Path) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="studio", description="Studio: a desktop editor for animated scenes"
    )
    ap.add_argument("episode", nargs="?", default=".")
    args = ap.parse_args(argv)
    prefs = Prefs()
    try:
        logs.setup(prefs.log_level, logs.log_dir(prefs.log_dir))
    except OSError:
        logs.setup(prefs.log_level, logs.log_dir())
    # keep native windows from spreading to siblings (Wayland refuses their mouse grabs)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Studio")
    theme.apply(app)
    win = MainWindow(args.episode)
    win.show()
    code = app.exec()
    log.info(f"exit {code}")
    return code


if __name__ == "__main__":
    sys.exit(main())
