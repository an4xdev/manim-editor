"""GUI smoke tests (pytest-qt, offscreen): open the demo, edit, undo, beats, watcher."""

import json

import pytest
from PySide6.QtCore import QPointF, Qt

from studio.app import MainWindow
from studio.episode import Episode
from studio.session import Session


@pytest.fixture
def win(qtbot, demo):
    w = MainWindow(demo)
    qtbot.addWidget(w)
    w.resize(1400, 900)
    w.show()
    qtbot.waitExposed(w)
    return w


def scene_json(demo, scene="S01"):
    return json.loads((demo / "scenes" / f"{scene}.json").read_text())


def test_opens_demo(win):
    assert win.s.scene == "S01"
    assert win.scene_list.count() == 2
    assert win.element_list.count() >= 6
    win.open_scene("S02")
    assert win.s.scene == "S02" and win.timeline.rows()[3].target == "pc"


def test_drag_on_canvas_writes_a_key_and_undo_restores(win, qtbot, demo):
    before = (demo / "scenes" / "S01.json").read_text()
    win.set_time(5.0)
    canvas = win.canvas
    ev = win.s.evaluator()
    box = canvas.node_box(ev, ev.state_at(5.0), "timer")
    start = canvas.screen_rect(box).center()
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start.toPoint())
    canvas.mouseMoveEvent(_move_event(start + QPointF(40, -20)))
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=(start + QPointF(40, -20)).toPoint())
    track = next(t for t in scene_json(demo)["tracks"] if t["target"] == "timer")
    assert len(track["keys"]) == 2
    new_key = track["keys"][1]
    assert "word" in new_key["at"] and new_key["x"] > 2.6 and new_key["y"] > 0
    win.s.undo.undo()
    assert (demo / "scenes" / "S01.json").read_text() == before


def test_vertical_edit_goes_into_override(win, demo):
    win.set_format("vertical")
    win.set_time(5.0)
    win.s.edit("move", lambda: win.canvas._apply("timer", {"x": 0.5, "y": -1.0}))
    track = next(t for t in scene_json(demo)["tracks"] if t["target"] == "timer")
    key = track["keys"][-1]
    assert key["vertical"] == {"x": 0.5, "y": -1.0}
    assert "x" not in key


def test_beat_edits_rewrite_animations_and_renumber_pins(win, demo):
    s = win.s
    pins_before = s.timing_data["beats"]["2"]["text"]
    s.move_beat(2, -1)
    ep = Episode(demo)
    assert ep.all_beats()["S01"][0].startswith("A timer readout")
    assert ep.scene_timing("S01")["beats"]["1"]["text"] == pins_before
    s.add_beat("A brand new beat.")
    assert ep.all_beats()["S01"][-1] == "A brand new beat."
    assert ep.scene_timing("S01")["beats"]["4"]["from"] is None
    s.pin(4, 20, 24)
    assert ep.scene_timing("S01")["beats"]["4"]["text"] == "small journey across the network."
    s.undo.undo()
    assert Episode(demo).scene_timing("S01")["beats"]["4"]["from"] is None
    with pytest.raises(ValueError):
        s.reword_beat(1, "  ")


def test_external_change_reloads_or_conflicts(qtbot, demo):
    s = Session(demo)
    s.open_scene("S01")
    doc = scene_json(demo)
    doc["note"] = "make it slower"
    (demo / "scenes" / "S01.json").write_text(json.dumps(doc))
    s.external_change(demo / "scenes" / "S01.json")
    assert s.doc["note"] == "make it slower"
    s.begin()  # an edit in progress
    doc["note"] = "changed again"
    (demo / "scenes" / "S01.json").write_text(json.dumps(doc))
    with qtbot.waitSignal(s.conflict, timeout=1000):
        s.external_change(demo / "scenes" / "S01.json")
    assert s.doc["note"] == "make it slower"  # never merged silently
    s.reload()
    assert s.doc["note"] == "changed again"


def test_ask_claude_prompt(win):
    win.s.set_note("make it slower", 2)
    text = win.s.ask_claude_prompt("auto")
    assert "Apply the notes in S01" in text and "beat 2: make it slower" in text
    assert "studio-check" in text


def test_element_editor_saves_to_library(win, demo, qtbot):
    from studio.elements import ElementEditor

    ed = ElementEditor(win.s, None, win)
    qtbot.addWidget(ed)
    ed.id_edit.setText("badge")
    ed._rename()
    ed.add_kind.setCurrentText("circle")
    ed._add_child()
    ed._add_child()
    ed._moved(1, 0.5, 0.0)
    ed._save()
    saved = json.loads((demo.parent / "library" / "badge.json").read_text())
    assert [c["id"] for c in saved["children"]] == ["circle", "circle2"]
    assert "badge" in win.s.lib.elements


def test_make_element_from_selection(win, demo):
    win.open_scene("S02")
    win.s.make_element("pair", ["pc", "srv"])
    doc = scene_json(demo, "S02")
    assert [e["id"] for e in doc["elements"]][:1] == ["pair"]
    assert (demo.parent / "library" / "pair.json").exists()


def _move_event(pos):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent

    return QMouseEvent(
        QEvent.Type.MouseMove,
        pos,
        pos,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def test_preview_has_no_native_windows_and_shows_video_frames(win, qtbot, tmp_path):
    import shutil
    import subprocess

    from PySide6.QtWidgets import QWidget

    native = [
        w for w in win.findChildren(QWidget) if w.testAttribute(Qt.WidgetAttribute.WA_NativeWindow)
    ]
    assert native == []
    if shutil.which("ffmpeg") is None or win.preview.player is None:
        pytest.skip("no ffmpeg or no Qt multimedia")
    mp4 = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=160x90:r=15"]
        + ["-pix_fmt", "yuv420p", str(mp4)],
        check=True,
    )
    win.preview.show_video(str(mp4))
    win.preview.seek(0.5)
    qtbot.waitUntil(
        lambda: win.preview._pix is not None and not win.preview._pix.isNull(), timeout=5000
    )
    assert win.preview.stack.currentWidget() is win.preview.image


def test_clicking_a_key_puts_the_playhead_on_it_so_the_canvas_edits_that_key(win, qtbot, demo):
    tl = win.timeline
    win.set_time(0.0)
    row = next(r for r in tl.rows() if r.kind == "element" and r.target == "timer")
    key_t = tl.resolve(win.s.track("timer")["keys"][0]["at"])
    tl.fit()
    pos = QPointF(tl.x_of(key_t), row.y + row.h / 2).toPoint()
    qtbot.mousePress(tl, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseRelease(tl, Qt.MouseButton.LeftButton, pos=pos)
    assert win.s.selection.key == 0
    assert abs(win.canvas.t - key_t) < 1e-6
    canvas = win.canvas
    ev = win.s.evaluator()
    start = canvas.screen_rect(canvas.node_box(ev, ev.state_at(key_t), "timer")).center()
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start.toPoint())
    canvas.mouseMoveEvent(_move_event(start + QPointF(40, 0)))
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=(start + QPointF(40, 0)).toPoint())
    keys = next(t for t in scene_json(demo)["tracks"] if t["target"] == "timer")["keys"]
    assert len(keys) == 1


def _prop_box(win, name):
    from PySide6.QtWidgets import QAbstractSpinBox, QWidget

    row = win.props.widget().findChild(QWidget, f"field_{name}")
    return row, row.findChild(QAbstractSpinBox)


def test_wheel_changes_a_field_only_when_it_has_focus(win, qtbot):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    win.s.select(element="timer")
    _, box = _prop_box(win, "x")
    before = box.value()

    def wheel():
        ev = QWheelEvent(
            QPointF(5, 5),
            QPointF(box.mapToGlobal(QPoint(5, 5))),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(box, ev)

    win.canvas.setFocus()
    wheel()
    assert box.value() == before
    box.setFocus()
    qtbot.waitUntil(box.hasFocus, timeout=1000)
    wheel()
    assert box.value() != before


def test_lock_makes_the_properties_read_only(win):
    win.s.select(element="timer")
    try:
        win.props.lock_button.setChecked(True)
        _, box = _prop_box(win, "x")
        assert not box.isEnabled()
        win.props.lock_button.setChecked(False)
        _, box = _prop_box(win, "x")
        assert box.isEnabled()
    finally:
        win.props.set_locked(False)


def test_revert_button_puts_back_the_previous_value(win, demo):
    from PySide6.QtWidgets import QToolButton

    win.s.select(element="timer")
    _, box = _prop_box(win, "opacity")
    assert box.value() == 1.0
    box.setValue(0.25)
    box.editingFinished.emit()
    inst = next(e for e in scene_json(demo)["elements"] if e["id"] == "timer")
    assert inst["props"]["opacity"] == 0.25
    row, _ = _prop_box(win, "opacity")
    revert = row.findChild(QToolButton, "revert")
    assert revert is not None and "0.25" not in revert.toolTip()
    revert.click()
    inst = next(e for e in scene_json(demo)["elements"] if e["id"] == "timer")
    assert inst["props"]["opacity"] == 1.0
    win.s.undo.undo()  # the revert is an ordinary undoable edit
    inst = next(e for e in scene_json(demo)["elements"] if e["id"] == "timer")
    assert inst["props"]["opacity"] == 0.25


def test_auto_preview_off_never_starts_a_render(win, tmp_path):
    from PySide6.QtCore import QSettings

    from studio.preferences import Prefs

    win.prefs = Prefs(QSettings(str(tmp_path / "studio.ini"), QSettings.Format.IniFormat))
    win.prefs.set("auto_preview", False)
    win.apply_prefs()
    win.view_group.button(2).click()
    win.s.edit("move", lambda: win.canvas._apply("timer", {"x": 0.5, "y": -1.0}))
    assert win.renderer.pending is None and win.renderer.proc is None
    assert "Render preview" in win.preview.status.text()


def test_preferences_dialog_writes_the_settings(win, tmp_path):
    from PySide6.QtCore import QSettings

    from studio.preferences import PreferencesDialog, Prefs

    prefs = Prefs(QSettings(str(tmp_path / "studio.ini"), QSettings.Format.IniFormat))
    dlg = PreferencesDialog(prefs, win)
    dlg.auto_preview.setChecked(False)
    dlg.delay.setValue(4.0)
    dlg.quality.setCurrentIndex(2)
    dlg.accept()
    assert prefs.auto_preview is False
    assert prefs.preview_delay_s == 4.0
    assert prefs.export_quality == "h"


def test_waveform_playhead_lines_up_with_the_timeline(win, qtbot):
    from PySide6.QtCore import QPoint

    tl, wf = win.timeline, win.waveform
    for pps in (20.0, 80.0, 400.0):
        tl.set_view(0.5, pps)
        for t in (0.7, 2.3, 4.1):
            win.set_time(t)
            a = tl.mapTo(win, QPoint(0, 0)).x() + tl.x_of(t)
            b = wf.mapTo(win, QPoint(0, 0)).x() + wf.x_of(t)
            assert abs(a - b) < 1e-6
    # a click on the waveform seeks to the time under the cursor
    tl.set_view(0.0, 100.0)
    x = int(wf.x_of(3.0))
    with qtbot.waitSignal(wf.clicked) as sig:
        qtbot.mouseClick(wf, Qt.MouseButton.LeftButton, pos=QPoint(x, 30))
    assert abs(sig.args[0] - 3.0) < 0.02


def test_second_click_selects_a_part_and_esc_goes_back(win, qtbot):
    from studio.help import CONTROLS, ControlsDialog

    win.set_time(5.0)
    canvas = win.canvas
    ev = win.s.evaluator()
    part = next(p for p in ev.nodes if p.startswith("window."))
    centre = canvas.screen_rect(canvas.node_box(ev, ev.state_at(5.0), part)).center()
    for _ in range(2):
        qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=centre.toPoint())
    assert win.s.selection.element.startswith("window.")
    assert "Esc selects window" in win.statusBar().currentMessage()
    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    assert win.s.selection.element == "window"
    dlg = ControlsDialog(win)
    assert dlg.table.rowCount() == len(CONTROLS) > 20


def test_save_indicator(win):
    win.s.edit("move", lambda: win.canvas._apply("timer", {"x": 0.5, "y": -1.0}))
    assert win.save_label.text().startswith("Saved ")
    win.s.conflict.emit("test")
    assert "not saved" in win.save_label.text()


def test_thumbnails_in_the_app(win, qtbot, demo, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    assert [win.thumb_list.item(i).text() for i in range(win.thumb_list.count())] == ["main"]
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("cover", True))
    win.new_thumbnail()
    assert win.s.scene == "cover" and (demo / "thumbnails" / "cover.json").exists()
    assert win.thumb_list.currentItem().text() == "cover"
    assert win.scene_list.currentRow() == -1
    assert not win.dock_timeline.widget().isEnabled()
    win.seek(3.0)
    assert win.timeline.t == 0.0
    animations = (demo / "animations.md").read_text()
    win.add_element("text")
    canvas = win.canvas
    ev = win.s.evaluator()
    start = canvas.screen_rect(canvas.node_box(ev, ev.state_at(0.0), "text")).center()
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start.toPoint())
    canvas.mouseMoveEvent(_move_event(start + QPointF(60, 0)))
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=(start + QPointF(60, 0)).toPoint())
    doc = json.loads((demo / "thumbnails" / "cover.json").read_text())
    assert doc["elements"][0]["props"]["x"] > 0.5
    assert (demo / "animations.md").read_text() == animations
    assert "Thumbnail: cover" in win.s.ask_claude_prompt()
    win.scene_list.setCurrentRow(0)
    assert win.s.scene == "S01" and win.dock_timeline.widget().isEnabled()


def test_voice_plays_from_the_playhead(win, qtbot):
    # Qt ignores setPosition until the media has loaded: the voice used to start at 0
    win.seek(5.0)
    win.toggle_play()
    voice = win.player._voice
    if voice is None:
        win.toggle_play()
        pytest.skip("no audio output here")
    qtbot.waitUntil(lambda: voice.position() > 0, timeout=5000)
    position = voice.position()
    win.toggle_play()
    assert position > 4500


def test_switching_scenes_keeps_the_list_items(win):
    # rebuilding the list during a click reset its scroll and opened another scene
    before = [win.scene_list.item(i) for i in range(win.scene_list.count())]
    win.open_scene("S02")
    assert [win.scene_list.item(i) for i in range(win.scene_list.count())] == before
    assert win.scene_list.currentItem().data(Qt.ItemDataRole.UserRole) == "S02"
    assert win.scene_list.currentItem().font().bold()
    assert not win.scene_list.item(0).font().bold()


def test_bridge_drives_the_window(win, qtbot, demo):
    import threading

    from studio import bridge

    def call(cmd, **args):
        out = {}

        def run():
            try:
                out["result"] = bridge.call(demo, cmd, timeout=10, **args)
            except Exception as e:  # noqa: BLE001
                out["error"] = e

        threading.Thread(target=run).start()
        qtbot.waitUntil(lambda: bool(out), timeout=10000)
        if "error" in out:
            raise out["error"]
        return out["result"]

    assert bridge.connection_file(demo).exists()
    st = call("status")
    assert st["scene"] == "S01" and st["format"] == "horizontal" and st["view"] == "canvas"
    assert call("open", scene="S02")["scene"] == "S02" and win.s.scene == "S02"
    assert call("seek", seconds=2.5)["seconds"] == 2.5 and win.timeline.t == 2.5
    st = call("view", format="vertical", view="split", guides=False)
    assert (st["format"], st["view"], st["guides"]) == ("vertical", "split", False)
    call("select", element="pc")
    assert win.s.selection.element == "pc"
    win.s.edit("Add", lambda: win.s.doc["elements"].append({"id": "r", "use": "rect"}))
    assert call("status")["undo"] == "Add"
    call("undo")
    assert all(e["id"] != "r" for e in win.s.doc["elements"])
    assert call("undo", redo=True)["undo"] == "Add"
    png = call("screenshot", part="canvas")
    assert (
        png.endswith("canvas.png")
        and (demo / "media" / "studio" / "screens" / "canvas.png").exists()
    )
    assert isinstance(call("log", lines=5), list)
    assert "Scene: S02" in call("prompt", kind="review")
    with pytest.raises(ValueError, match="no scene"):
        call("open", scene="S09")
    win.close()
    assert not bridge.connection_file(demo).exists()


def test_captions_combo_rebuilds_the_panel_without_crashing(win, qtbot, demo):
    from PySide6.QtWidgets import QComboBox

    win.s.select()
    box = next(b for b in win.props.findChildren(QComboBox) if b.findText("karaoke") >= 0)
    box.showPopup()
    view = box.view()
    qtbot.waitExposed(view)
    rect = view.visualRect(view.model().index(box.findText("none"), 0))
    # the click picks the item; `activated` rebuilds the panel while the popup still runs
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    qtbot.wait(100)
    assert scene_json(demo)["captions"]["vertical"] == "none"


def test_shorts_dialog_saves_cta_and_highlight(win, demo, monkeypatch):
    from PySide6.QtWidgets import QDialog, QPlainTextEdit

    calls = []
    monkeypatch.setattr(win, "run_tool", lambda *a: calls.append(a))

    def accept(dlg):
        dlg.findChild(QPlainTextEdit).setPlainText("See more")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", accept)
    win.run_with_cta("studio.shorts")
    style = json.loads((demo / "style.json").read_text())
    assert style["cta"] == "See more" and style["caption_highlight"].startswith("#")
    assert calls == [("studio.shorts", "-q", win.quality)]


def test_bottom_dock_can_be_made_short(win):
    assert win.dock_timeline.minimumSizeHint().height() < 150


def test_window_and_panel_sizes_survive_a_restart(win, qtbot, demo):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QSplitter

    from studio.preferences import keep_geometry, keep_splitter

    win.resize(700, 600)
    size = (win.width(), win.height())
    assert size != (1500, 920)                     # not the default size
    split = win.dock_timeline.widget()
    split.setSizes([900, 500])
    split.splitterMoved.emit(900, 1)              # what a drag emits
    qtbot.wait(2300)                               # the periodic save, without closing the window
    settings = QSettings("Studio", "Studio")
    assert settings.value("layout/main") and settings.value("layout/main_state")
    again = MainWindow(demo)
    qtbot.addWidget(again)
    assert (again.width(), again.height()) == size
    other = QSplitter()
    other.addWidget(QSplitter())
    other.addWidget(QSplitter())
    keep_splitter(other, "timeline_split")
    saved = [int(x) for x in settings.value("layout/timeline_split")]
    a, b = other.sizes()
    assert abs(a / b - saved[0] / saved[1]) < 0.05    # the split keeps its proportion
