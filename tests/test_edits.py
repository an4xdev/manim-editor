"""The editor's operations without Qt (edits.py), shared by the app and the MCP server."""

import pytest

from studio import edits
from studio.anchors import Timing
from tests.conftest import words


def timing() -> Timing:
    w = words(("You", 0.0, 0.3), ("click", 0.4, 0.8), ("here", 1.0, 1.5))
    return Timing("S01", w, {}, 3.0)


def doc() -> dict:
    return {
        "id": "S01",
        "elements": [{"id": "box", "use": "rect", "props": {"x": 1.0, "y": 2.0}}],
        "tracks": [
            {"target": "box", "keys": [{"at": {"word": 0}, "x": 1.0}]},
            {"target": "box.label", "keys": [{"at": {"word": 1}, "opacity": 0.5}]},
        ],
        "actions": [{"at": {"word": 0}, "do": "fade_in", "target": "box"}],
        "camera": {"keys": []},
        "audio": [],
    }


def test_add_and_delete_instance():
    d = doc()
    assert edits.add_instance(d, "rect") == "rect"
    assert edits.add_instance(d, "rect", "box", {"x": 0.5}) == "box2"
    assert d["elements"][-1] == {"id": "box2", "use": "rect", "props": {"x": 0.5}}
    edits.delete_instance(d, "box")
    assert [e["id"] for e in d["elements"]] == ["rect", "box2"]
    assert d["tracks"] == [] and d["actions"] == []


def test_set_values_changes_the_key_at_t_or_adds_one_on_the_word():
    d, t = doc(), timing()
    assert edits.set_values(d, t, "box", 0.01, {"x": 2.5}) == 0
    assert d["tracks"][0]["keys"][0] == {"at": {"word": 0}, "x": 2.5}
    i = edits.set_values(d, t, "box", 1.2, {"y": 1.23456})
    assert i == 1 and d["tracks"][0]["keys"][1] == {"at": {"word": 2, "offset": 0.2}, "y": 1.235}
    edits.set_values(d, t, "box", 1.2, {"x": 0.0}, "vertical")
    assert d["tracks"][0]["keys"][1]["vertical"] == {"x": 0.0}
    edits.set_values(d, t, "box", 1.2, {"y": None})
    assert "y" not in d["tracks"][0]["keys"][1]
    # an earlier key goes first
    assert edits.set_values(d, t, "new", 0.5, {"x": 1}) == 0
    assert edits.set_values(d, t, "new", 0.0, {"x": 0}) == 0


def test_delete_key_drops_an_empty_track():
    d = doc()
    edits.delete_key(d, "box.label", 0)
    assert [tr["target"] for tr in d["tracks"]] == ["box"]


def test_camera_items_and_props():
    d, t = doc(), timing()
    assert edits.set_camera(d, t, 0.4, {"zoom": 1.5}) == 0
    assert edits.set_camera(d, t, 0.41, {"x": 1.0}) == 0
    assert d["camera"]["keys"] == [{"at": {"word": 1}, "zoom": 1.5, "x": 1.0}]
    assert edits.set_camera(d, t, 2.0, {"y": 1.0}, "vertical") == 1
    assert d["camera"]["keys"][1] == {"at": {"word": 2, "offset": 1.0}, "vertical": {"y": 1.0}}
    assert edits.add_action(d, t, "indicate", "box", 0.4, run_time="beat") == 1
    assert edits.add_clip(d, t, "sounds/click.wav", 0.0, -6) == 0
    edits.update_item(d, "action", 1, {"run_time": None, "note": "slower"})
    assert d["actions"][1] == {
        "at": {"word": 1},
        "do": "indicate",
        "target": "box",
        "note": "slower",
    }
    edits.delete_item(d, "camera_key", 0)
    assert len(d["camera"]["keys"]) == 1
    with pytest.raises(ValueError):
        edits.items(d, "track")
    edits.update_props(d["elements"][0], {"x": 3.0, "y": None})
    assert d["elements"][0]["props"] == {"x": 3.0}


def test_make_element_replaces_the_instances_at_their_centre():
    d = doc()
    edits.add_instance(d, "circle", "dot", {"x": 3.0, "y": 0.0})
    element = edits.make_element(d, "pair", ["box", "dot"])
    assert [c["props"] for c in element["children"]] == [
        {"x": -1.0, "y": 1.0},
        {"x": 1.0, "y": -1.0},
    ]
    assert d["elements"] == [{"id": "pair", "use": "pair", "props": {"x": 2.0, "y": 1.0}}]


def test_beat_lists_and_orders():
    beats = ["a", "b", "c"]
    assert edits.add_beat(beats, "x", 1) == (["a", "x", "b", "c"], [1, None, 2, 3])
    assert edits.add_beat(beats, "x") == (["a", "b", "c", "x"], [1, 2, 3, None])
    assert edits.delete_beat(beats, 2) == (["a", "c"], [1, 3])
    assert edits.move_beat(beats, 3, -1) == (["a", "c", "b"], [1, 3, 2])
    assert edits.move_beat(beats, 1, -1) is None
    assert edits.reword_beat(beats, 2, "B") == (["a", "B", "c"], [1, 2, 3])


def test_nudged_pins():
    pin = {"from": 2, "to": 4}
    assert edits.nudged(pin, "start", -1, 10) == (1, 4)
    assert edits.nudged(pin, "end", 2, 10) == (2, 6)
    assert edits.nudged(pin, "both", 5, 10) == (7, 9)
    assert edits.nudged(pin, "both", 6, 10) is None
    assert edits.nudged(pin, "start", 3, 10) is None
    assert edits.nudged({"from": None, "to": None}, "both", 1, 10) is None
