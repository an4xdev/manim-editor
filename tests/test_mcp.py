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
    assert path.endswith("elements/badge.json")
    assert m.get_element(str(demo), "badge")["origin"] == "episode"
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
