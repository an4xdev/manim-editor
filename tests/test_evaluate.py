import pytest

from studio.anchors import Timing
from studio.evaluate import Evaluator, ease, point_along, smooth
from studio.model import Library

from .conftest import words

W = words(("one", 1.0, 1.5), ("two", 2.0, 2.5), ("three", 3.0, 3.5), ("four", 4.0, 4.5))
PINS = {
    "1": {"from": 0, "to": 1, "text": "one two"},
    "2": {"from": 2, "to": 3, "text": "three four"},
}
STYLE = {"text": "#FFFFFF", "colors": {"a": "#000000", "b": "#FFFFFF"}}


def ev(doc):
    return Evaluator(doc, Timing("S01", W, PINS, 5.0), Library.load(), STYLE)


def doc(**kw):
    base = {
        "id": "S01",
        "elements": [{"id": "d", "use": "dot", "props": {}}],
        "tracks": [],
        "actions": [],
    }
    base.update(kw)
    return base


def test_eases_match_manim():
    from manim.utils import rate_functions as rf

    for t in (0.0, 0.1, 0.33, 0.5, 0.8, 1.0):
        assert smooth(t) == pytest.approx(rf.smooth(t))
        assert ease("in", t) == pytest.approx(rf.rush_into(t))
        assert ease("out", t) == pytest.approx(rf.rush_from(t))
        assert ease("there_and_back", t) == pytest.approx(rf.there_and_back(t))


def test_interpolation_and_visibility():
    e = ev(
        doc(
            tracks=[
                {
                    "target": "d",
                    "keys": [
                        {"at": {"beat": 1}, "x": 0, "y": 1},
                        {"at": {"beat": 2}, "x": 4, "ease": "linear"},
                    ],
                }
            ]
        )
    )
    assert not e.state_at(0.5)["d"]["visible"]
    s = e.state_at(2.0)
    assert s["d"]["visible"] and s["d"]["x"] == pytest.approx(2.0) and s["d"]["y"] == 1
    assert e.state_at(10)["d"]["x"] == 4


def test_ease_on_arriving_key():
    e = ev(
        doc(
            tracks=[
                {
                    "target": "d",
                    "keys": [
                        {"at": {"seconds": 0}, "x": 0},
                        {"at": {"seconds": 2}, "x": 10, "ease": "smooth"},
                    ],
                }
            ]
        )
    )
    assert e.state_at(0.5)["d"]["x"] == pytest.approx(10 * smooth(0.25))
    assert e.state_at(0)["d"]["visible"]


def test_vertical_override_only_in_vertical():
    e = ev(
        doc(
            tracks=[
                {
                    "target": "d",
                    "keys": [
                        {"at": {"seconds": 0}, "x": -3, "y": 0, "vertical": {"x": 0, "scale": 0.5}},
                    ],
                }
            ]
        )
    )
    h, v = e.state_at(1, "horizontal")["d"], e.state_at(1, "vertical")["d"]
    assert (h["x"], h["scale"]) == (-3, 1.0)
    assert (v["x"], v["y"], v["scale"]) == (0, 0, 0.5)


def test_prop_first_set_later_starts_from_base():
    e = ev(
        doc(
            elements=[{"id": "d", "use": "dot", "props": {"radius": 0.1}}],
            tracks=[
                {
                    "target": "d",
                    "keys": [
                        {"at": {"seconds": 0}, "x": 0},
                        {"at": {"seconds": 2}, "radius": 0.5},
                    ],
                }
            ],
        )
    )
    assert e.state_at(1)["d"]["radius"] == pytest.approx(0.3)


def test_color_interpolation():
    e = ev(
        doc(
            tracks=[
                {
                    "target": "d",
                    "keys": [
                        {"at": {"seconds": 0}, "fill": "a"},
                        {"at": {"seconds": 2}, "fill": "b"},
                    ],
                }
            ]
        )
    )
    assert e.state_at(1)["d"]["fill"] == "#808080"


def test_actions_effects_and_counter():
    e = ev(
        {
            "id": "S01",
            "elements": [
                {"id": "d", "use": "dot", "props": {}},
                {"id": "t", "use": "mono", "props": {"text": "0.0 s"}},
                {"id": "p", "use": "path", "props": {"points": [[0, 0], [4, 0]]}},
            ],
            "actions": [
                {"at": {"beat": 1}, "do": "create", "target": "d", "run_time": 1},
                {"at": {"beat": 2}, "do": "fade_out", "target": "d", "run_time": "beat"},
                {
                    "at": {"seconds": 0},
                    "do": "counter",
                    "target": "t",
                    "from": 0,
                    "to": 0.2,
                    "run_time": 2,
                    "suffix": " s",
                },
                {"at": {"beat": 2}, "do": "move_along", "target": "t", "path": "p", "run_time": 1},
            ],
        }
    )
    assert not e.state_at(0.5)["d"]["visible"]
    assert e.state_at(1.5)["d"]["effects"] == [("create", 0.5)]
    assert e.state_at(2.5)["d"]["effects"] == []
    assert e.state_at(3.75)["d"]["effects"] == [("fade_out", 0.5)]
    assert not e.state_at(4.6)["d"]["visible"]
    assert e.state_at(0)["t"]["text"] == "0.0 s" and e.state_at(3)["t"]["text"] == "0.2 s"
    assert e.state_at(4.0)["t"]["x"] == pytest.approx(4.0)
    assert e.state_at(3.5)["t"]["x"] == pytest.approx(2.0)


def test_second_counter_waits_for_its_start():
    counter = {"do": "counter", "target": "t", "decimals": 1, "suffix": " s", "run_time": 1}
    e = ev(
        {
            "id": "S01",
            "elements": [{"id": "t", "use": "mono", "props": {"text": "0.0 s"}}],
            "actions": [
                {**counter, "at": {"seconds": 5}, "from": 0.2, "to": 0},
                {**counter, "at": {"seconds": 1}, "from": 0, "to": 0.2},
            ],
        }
    )
    assert [e.state_at(t)["t"]["text"] for t in (0, 3, 5, 7)] == [
        "0.0 s",
        "0.2 s",
        "0.2 s",
        "0.0 s",
    ]


def test_children_targets_and_world():
    e = ev(
        {
            "id": "S01",
            "elements": [{"id": "home", "use": "router", "props": {"x": 2, "scale": 2}}],
            "tracks": [{"target": "home.body", "keys": [{"at": {"seconds": 0}, "y": 1}]}],
        }
    )
    s = e.state_at(1)
    assert s["home.body"]["y"] == 1
    x, y, scale, _, _ = e.world(s, "home.body")
    assert (x, y, scale) == (2, 2, 2)


def test_camera():
    e = ev(
        doc(
            camera={
                "keys": [
                    {"at": {"seconds": 0}, "zoom": 1},
                    {"at": {"seconds": 2}, "zoom": 2, "x": 1},
                ]
            }
        )
    )
    assert e.camera_at(1)["zoom"] == pytest.approx(1.5)
    assert e.camera_at(1)["x"] == pytest.approx(0.5)


def test_point_along():
    assert point_along([(0, 0), (2, 0), (2, 2)], 0.75) == pytest.approx((2, 1))
