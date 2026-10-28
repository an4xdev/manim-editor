import json

import pytest

from studio.session import Session


def test_editing_a_thumbnail_touches_only_its_document(qapp, demo):
    s = Session(demo)
    animations = (demo / "animations.md").read_text()
    timing = (demo / "timing.json").read_text()
    s.new_thumbnail("cover")
    assert s.is_thumbnail and s.scene == "cover"
    assert s.beats == [] and s.words == []
    i = s.add_element("text")
    s.edit("move", lambda: s.set_values(i, 0.0, {"x": 1.0}, "vertical"))
    doc = json.loads((demo / "thumbnails" / "cover.json").read_text())
    assert doc["id"] == "cover" and doc["elements"][0]["use"] == "text"
    key = doc["tracks"][0]["keys"][0]
    assert key["at"] == {"seconds": 0.0} and key["vertical"] == {"x": 1.0}
    assert (demo / "animations.md").read_text() == animations
    assert (demo / "timing.json").read_text() == timing


def test_new_thumbnail_rejects_bad_or_taken_names(qapp, demo):
    s = Session(demo)
    with pytest.raises(ValueError):
        s.new_thumbnail("S03")
    s.new_thumbnail("cover")
    with pytest.raises(ValueError):
        s.new_thumbnail("cover")


def test_parse_pixels():
    from studio.manim_scene import parse_pixels

    assert parse_pixels("1280x720") == (1280, 720)
    assert parse_pixels("1080X1920") == (1080, 1920)
    assert parse_pixels("") is None and parse_pixels(None) is None
    assert parse_pixels("12x") is None and parse_pixels("0x5") is None


def test_formats_follow_the_document(demo):
    from studio.episode import Episode
    from studio.thumbnails import formats

    assert formats(Episode(demo), "main") == ["horizontal", "vertical"]


def test_cli_rejects_unknown_names(demo, capsys):
    from studio.thumbnails import main

    assert main([str(demo), "nope"]) == 2
    assert "no such thumbnail" in capsys.readouterr().err


@pytest.mark.render
def test_render_demo_thumbnails(demo):
    from PySide6.QtGui import QImage

    from studio.episode import Episode
    from studio.thumbnails import render_all

    paths = render_all(Episode(demo), "main")
    sizes = [(QImage(str(p)).width(), QImage(str(p)).height()) for p in paths]
    assert sizes == [(1280, 720), (1080, 1920)]
