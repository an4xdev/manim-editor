import asyncio
import json

import pytest

from studio import mcp_server as m
from studio.episode import Episode


def test_tools_are_registered():
    names = {t.name for t in asyncio.run(m.mcp.list_tools())}
    assert {
        "list_scenes",
        "get_scene",
        "write_scene",
        "set_beats",
        "pin_beat",
        "set_note",
        "get_element",
        "save_element",
        "check",
        "render_still",
        "render",
        "list_thumbnails",
        "render_thumbnail",
        "list_elements",
        "scene_state",
        "get_notes",
        "ask_claude_prompt",
        "list_backups",
        "restore_backup",
        "new_thumbnail_doc",
        "update_scene",
        "add_element",
        "update_element",
        "delete_element",
        "make_element",
        "set_key",
        "move_key",
        "delete_key",
        "add_action",
        "add_sound",
        "set_camera_key",
        "update_item",
        "delete_item",
        "add_beat",
        "delete_beat",
        "move_beat",
        "reword_beat",
        "nudge_pin",
        "generate_audio",
        "render_shorts",
        "build",
        "render_thumbnails",
        "app_launch",
        "app_status",
        "app_open",
        "app_seek",
        "app_play",
        "app_view",
        "app_select",
        "app_undo",
        "app_resolve_conflict",
        "app_preview",
        "app_still",
        "app_screenshot",
        "app_log",
    } <= names


def test_list_and_get(demo):
    scenes = m.list_scenes(str(demo))
    assert [s["id"] for s in scenes] == ["S01", "S02"]
    assert scenes[0]["target"] == 12 and not scenes[0]["audio_stale"] and scenes[0]["has_scene"]
    info = m.get_scene(str(demo), "S01")
    assert info["scene"]["id"] == "S01" and len(info["beats"]) == 3
    assert info["words"][1][:2] == [1, "click"]
    assert info["pins"]["1"]["seconds"][0] == info["words"][0][2]
    assert "router" in info["elements"]
    with pytest.raises(ValueError):
        m.get_scene(str(demo), "S09")


def test_write_scene_validates_and_formats(demo):
    doc = json.loads((demo / "scenes" / "S02.json").read_text())
    with pytest.raises(ValueError, match="schema"):
        m.write_scene(str(demo), "S02", {**doc, "elements": [{"id": "x"}]})
    out = m.write_scene(str(demo), "S02", dict(reversed(list(doc.items()))))
    assert out["problems"] == []
    assert (demo / "scenes" / "S02.json").read_text().startswith('{\n "id": "S02",')
    doc["elements"][0]["props"]["x"] = -7.5
    assert any("outside" in p for p in m.write_scene(str(demo), "S02", doc)["problems"])


def test_beats_pins_notes(demo):
    old2 = Episode(demo).scene_timing("S01")["beats"]["2"]["text"]
    beats = Episode(demo).beats("S01")
    out = m.set_beats(str(demo), "S01", [beats[1], beats[0], beats[2], "New."], [2, 1, 3, None])
    assert out["pins"]["1"]["text"] == old2 and out["pins"]["4"]["from"] is None
    pin = m.pin_beat(str(demo), "S01", 4, 20, 24, note="slower")
    assert pin["text"] == "small journey across the network." and pin["note"] == "slower"
    m.set_note(str(demo), "S01", "scene note")
    assert Episode(demo).scene_timing("S01")["note"] == "scene note"
    with pytest.raises(ValueError):
        m.pin_beat(str(demo), "S01", 1, 5, 99)


def test_elements_and_check(demo):
    assert m.get_element(str(demo), "router")["origin"] == "library"
    path = m.save_element(
        str(demo),
        {"id": "badge", "params": {}, "children": [{"id": "c", "use": "circle", "props": {}}]},
    )
    assert path.endswith("library/badge.json")
    assert m.get_element(str(demo), "badge")["origin"] == "library"
    with pytest.raises(ValueError):
        m.save_element(str(demo), {"id": "bad", "children": [{"id": "c", "use": "nothing"}]})
    assert m.check(str(demo)) == []


@pytest.mark.render
def test_render_still_returns_image(demo):
    img = m.render_still(str(demo), "S01", beat=2)
    assert img.path is not None and img.path.exists() and img.path.suffix == ".png"


def test_thumbnails_through_mcp(demo):
    from studio.model import new_thumbnail

    assert [t["id"] for t in m.list_thumbnails(str(demo))] == ["main"]
    got = m.get_scene(str(demo), "main")
    assert got["thumbnail"] and got["scene"]["id"] == "main" and "browser" in got["elements"]
    with pytest.raises(ValueError, match="no thumbnail"):
        m.set_note(str(demo), "nope", "x")
    doc = new_thumbnail("cover")
    doc["elements"] = [{"id": "title", "use": "text", "props": {"text": "Hi", "size": 64}}]
    out = m.write_scene(str(demo), "cover", doc)
    assert out["problems"] == [] and (demo / "thumbnails" / "cover.json").exists()
    doc["actions"] = [{"do": "fade_in", "target": "title", "at": {"seconds": 0}}]
    doc["elements"][0]["props"]["x"] = 9.0
    problems = m.write_scene(str(demo), "cover", doc)["problems"]
    assert any("remove its actions" in p for p in problems)
    assert any("outside the horizontal frame" in p for p in problems)
    assert m.set_note(str(demo), "cover", "bigger title") == "ok"
    assert json.loads((demo / "thumbnails" / "cover.json").read_text())["note"] == "bigger title"
    with pytest.raises(ValueError, match="no beats"):
        m.set_beats(str(demo), "cover", ["x"])
    assert any(p.startswith("cover:") for p in m.check(str(demo)))


@pytest.mark.render
def test_render_thumbnail_returns_image(demo):
    img = m.render_thumbnail(str(demo), "main", "vertical")
    assert img.path is not None and img.path.name == "main_vertical.png"


def doc_of(demo, scene="S01"):
    return json.loads((demo / "scenes" / f"{scene}.json").read_text())


def test_element_tools(demo):
    ep = str(demo)
    out = m.add_element(ep, "S01", "rect", props={"x": 1.0, "y": -1.0, "width": 1, "height": 1})
    assert out["result"] == "rect" and out["problems"] == []
    m.update_element(ep, "S01", "rect", props={"x": 0.5, "y": None}, note="smaller")
    inst = next(e for e in doc_of(demo)["elements"] if e["id"] == "rect")
    assert inst["props"]["x"] == 0.5 and "y" not in inst["props"] and inst["note"] == "smaller"
    with pytest.raises(ValueError, match="no element"):
        m.update_element(ep, "S01", "nope", note="x")
    with pytest.raises(ValueError, match="schema"):
        m.add_element(ep, "S01", "rect", props="big")  # type: ignore[arg-type]
    m.delete_element(ep, "S01", "timer")
    d = doc_of(demo)
    assert "timer" not in [e["id"] for e in d["elements"]]
    assert all(a["target"] != "timer" for a in d["actions"])
    out = m.make_element(ep, "S01", "pair", ["rect", "pointer"])
    assert (
        out["result"].endswith("library/pair.json")
        and (demo.parent / "library" / "pair.json").exists()
    )
    assert any(e["id"] == "pair" for e in doc_of(demo)["elements"])
    with pytest.raises(ValueError, match="exists"):
        m.make_element(ep, "S01", "pair", ["title"])


def test_key_action_sound_camera_tools(demo):
    ep = str(demo)
    words = m.get_scene(ep, "S01")["words"]
    t = words[5][2]
    out = m.set_key(ep, "S01", "title", {"opacity": 0.5}, seconds=t + 0.1, ease="smooth")
    i = out["result"]
    keys = next(tr for tr in doc_of(demo)["tracks"] if tr["target"] == "title")["keys"]
    assert keys[i] == {"at": {"word": 5, "offset": 0.1}, "opacity": 0.5, "ease": "smooth"}
    n = len(keys)
    m.set_key(ep, "S01", "title", {"y": 1.0}, at={"word": 5, "offset": 0.1}, format="vertical")
    keys = next(tr for tr in doc_of(demo)["tracks"] if tr["target"] == "title")["keys"]
    assert keys[i]["vertical"] == {"y": 1.0} and len(keys) == n
    j = m.move_key(ep, "S01", "title", i, at={"seconds": 0})["result"]
    assert j == 0
    m.delete_key(ep, "S01", "title", 0)
    with pytest.raises(ValueError, match="no such item"):
        m.delete_key(ep, "S01", "title", 9)
    with pytest.raises(ValueError, match="seconds or at"):
        m.set_key(ep, "S01", "title", {"x": 0})
    a = m.add_action(ep, "S01", "indicate", "timer", seconds=t, fields={"run_time": "beat"})
    assert doc_of(demo)["actions"][a["result"]] == {
        "at": {"word": 5},
        "do": "indicate",
        "target": "timer",
        "run_time": "beat",
    }
    m.update_item(ep, "S01", "action", a["result"], {"run_time": None, "note": "later"})
    assert doc_of(demo)["actions"][a["result"]]["note"] == "later"
    m.delete_item(ep, "S01", "action", a["result"])
    s = m.add_sound(ep, "S01", "sounds/click.wav", at={"beat": 2}, gain=-3)
    assert doc_of(demo)["audio"][s["result"]] == {
        "file": "sounds/click.wav",
        "at": {"beat": 2},
        "gain": -3,
    }
    with pytest.raises(ValueError, match="no file"):
        m.add_sound(ep, "S01", "sounds/none.wav", seconds=1)
    c = m.set_camera_key(ep, "S01", {"zoom": 1.2}, seconds=t)
    assert doc_of(demo)["camera"]["keys"][c["result"]]["zoom"] == 1.2
    with pytest.raises(ValueError, match="kind"):
        m.delete_item(ep, "S01", "track", 0)
    m.update_scene(ep, "S01", formats=["horizontal", "vertical"], duration=0, note="tighter")
    d = doc_of(demo)
    assert d["formats"] == ["horizontal", "vertical"] and d["duration"] is None
    assert d["note"] == "tighter"


def test_beat_tools(demo):
    ep = str(demo)
    beats = Episode(demo).beats("S01")
    out = m.add_beat(ep, "S01", "Zoom out.", after=1)
    assert (
        out["beats"][1] == "Zoom out."
        and out["pins"]["3"]["text"] == "A fraction of a second later, a new page appears."
    )
    assert m.move_beat(ep, "S01", 2, -1)["beats"][:2] == ["Zoom out.", beats[0]]
    assert m.reword_beat(ep, "S01", 1, "Zoom.")["beats"][0] == "Zoom."
    out = m.delete_beat(ep, "S01", 1)
    assert out["beats"] == beats and out["pins"]["1"]["from"] == 0
    assert m.nudge_pin(ep, "S01", 1, 1, "end")["to"] == 4
    with pytest.raises(ValueError, match="no beat"):
        m.delete_beat(ep, "S01", 9)
    with pytest.raises(ValueError, match="cannot move"):
        m.move_beat(ep, "S01", 1, -1)
    with pytest.raises(ValueError, match="would leave"):
        m.nudge_pin(ep, "S01", 3, 5)


def test_state_notes_prompt_and_backups(demo):
    from studio.backups import write_backup

    ep = str(demo)
    state = m.scene_state(ep, "S01", 5.0)
    assert state["beat"] == 2 and state["word"][0] >= 4 and state["camera"]["zoom"] == 1.0
    assert state["elements"]["timer"]["visible"] and "window.button" in state["elements"]
    assert m.get_notes(ep, "S01") == []
    m.set_note(ep, "S01", "faster", beat=2)
    m.update_element(ep, "S01", "title", note="bigger")
    assert m.get_notes(ep, "S01") == ["beat 2: faster", "element title: bigger"]
    prompt = m.ask_claude_prompt(ep, "S01")
    assert "Apply the notes in S01" in prompt and "- beat 2: faster" in prompt
    assert "Lay out thumbnails/new.json" in m.ask_claude_prompt(ep, "new", "draft")
    e = Episode(demo)
    old = doc_of(demo)
    write_backup(e, "S01", old, e.beats("S01"), e.scene_timing("S01"), 3)
    m.delete_element(ep, "S01", "title")
    backups = m.list_backups(ep, "S01")
    assert len(backups) == 1 and backups[0]["edits"] == 3
    assert m.restore_backup(ep, "S01", backups[0]["file"])["problems"] == []
    assert doc_of(demo) == old
    with pytest.raises(ValueError, match="no backup"):
        m.restore_backup(ep, "S01", "../S01.json")


def test_new_thumbnail_and_tools_without_the_app(demo):
    ep = str(demo)
    assert m.new_thumbnail_doc(ep, "cover").endswith("thumbnails/cover.json")
    with pytest.raises(ValueError, match="exists"):
        m.new_thumbnail_doc(ep, "cover")
    with pytest.raises(ValueError, match="not running"):
        m.app_status(ep)
    with pytest.raises(ValueError, match="quality"):
        m.build(ep, "z")
