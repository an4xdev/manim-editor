import json

import pytest

from studio.model import (
    Library,
    ModelError,
    element_from_instances,
    expand,
    load_scene,
    node_index,
    resolve_color,
    scene_text,
    schema_errors,
    substitute,
)

STYLE = {"text": "#E6E6E6", "background": "#0E1116", "colors": {"network": "#3DD68C"}}


def test_substitute():
    assert substitute({"a": "$x", "b": ["$y", "z$x"], "c": 1}, {"x": 2, "y": "q"}) == {
        "a": 2,
        "b": ["q", "z$x"],
        "c": 1,
    }
    with pytest.raises(ModelError):
        substitute("$nope", {})


def test_library_expand_repeat_spread():
    lib = Library.load()
    nodes = expand({"id": "home", "use": "router", "props": {"lights": 5, "x": 2}}, lib)
    idx = node_index(nodes)
    lights = [p for p in idx if p.startswith("home.light")]
    assert lights == [f"home.light{i}" for i in range(5)]
    assert idx["home.light0"].props["x"] == -0.3 and idx["home.light4"].props["x"] == 0.3
    assert idx["home.light2"].props["x"] == pytest.approx(0.0)
    assert idx["home.body"].props["stroke"] == "network"
    assert idx["home"].props["x"] == 2 and idx["home"].kind == "group"
    single = node_index(expand({"id": "r", "use": "router", "props": {"lights": 1}}, lib))
    assert "r.light" in single


def test_unknown_use():
    with pytest.raises(ModelError):
        expand({"id": "a", "use": "teleporter"}, Library.load())


def test_colors():
    assert resolve_color("network", STYLE) == "#3DD68C"
    assert resolve_color("#123456", STYLE) == "#123456"
    assert resolve_color("text", STYLE) == "#E6E6E6"
    with pytest.raises(ModelError):
        resolve_color("nope", STYLE)


def test_stable_formatting(demo):
    doc = load_scene(demo / "scenes" / "S01.json")
    shuffled = dict(reversed(list(doc.items())))
    assert scene_text(shuffled) == (demo / "scenes" / "S01.json").read_text()
    assert scene_text(doc).startswith('{\n "id": "S01",\n "formats"')


def test_schema():
    assert schema_errors({"id": "S01", "elements": []}) == []
    errs = schema_errors({"id": "X1", "elements": [{"id": "a"}]})
    assert any("use" in e for e in errs) and any("id" in e for e in errs)
    errs = schema_errors(
        {
            "id": "S01",
            "elements": [],
            "actions": [{"at": {"beat": 1}, "do": "explode", "target": "a"}],
        }
    )
    assert errs
    for p in Library.load().elements.values():
        assert schema_errors(json.loads(json.dumps(p)), "element") == []


def test_element_from_selection():
    el = element_from_instances(
        "pair",
        [
            {"id": "a", "use": "dot", "props": {"x": 1, "y": 1}},
            {"id": "b", "use": "dot", "props": {"x": 3, "y": 1}},
        ],
    )
    assert [c["props"]["x"] for c in el["children"]] == [-1, 1]
    assert [c["props"]["y"] for c in el["children"]] == [0, 0]
