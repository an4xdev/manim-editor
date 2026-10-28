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
