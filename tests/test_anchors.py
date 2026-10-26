import pytest

from studio.anchors import AnchorError, Timing
from studio.episode import StalePinError

from .conftest import words

W = words(
    ("You", 0.3, 0.5),
    ("click", 0.6, 0.9),
    ("a", 1.0, 1.1),
    ("button.", 1.2, 1.6),
    ("A", 2.0, 2.1),
    ("new", 2.2, 2.4),
    ("page", 2.5, 2.8),
    ("appears.", 2.9, 3.4),
)
PINS = {
    "1": {"from": 0, "to": 3, "text": "You click a button."},
    "2": {"from": 4, "to": 7, "text": "A new page appears."},
    "3": {"from": None, "to": None, "text": ""},
}


def timing():
    return Timing("S01", W, PINS, 3.6)


def test_seconds_word_beat():
    t = timing()
    assert t.resolve({"seconds": 1.2}) == 1.2
    assert t.resolve({"word": 1}) == 0.6
    assert t.resolve({"word": 1, "offset": 0.1}) == pytest.approx(0.7)
    assert t.resolve({"beat": 2}) == 2.0
    assert t.resolve({"beat": 2, "edge": "end"}) == 3.4
    assert t.resolve({"beat": 1, "edge": "end", "offset": 0.2}) == pytest.approx(1.8)


def test_phrase():
    t = timing()
    assert t.resolve({"phrase": "a button"}) == 1.0
    assert t.resolve({"phrase": "A", "after_beat": 2}) == 2.0  # first match at or after beat 2
    assert t.resolve({"phrase": "new page"}) == 2.2
    with pytest.raises(AnchorError):
        t.resolve({"phrase": "router"})


def test_unpinned_and_stale():
    t = timing()
    with pytest.raises(AnchorError):
        t.resolve({"beat": 3})
    stale = Timing("S01", W, {"1": {"from": 0, "to": 1, "text": "We click"}}, 3.6)
    with pytest.raises(StalePinError) as e:
        stale.resolve({"beat": 1})
    assert e.value.beat == 1 and "S01" in str(e.value)


def test_run_time_beat_and_anchor_for_time():
    t = timing()
    assert t.run_time({"at": {"beat": 1, "offset": 0.5}, "run_time": "beat"}) == pytest.approx(0.8)
    assert t.run_time({"at": {"phrase": "new"}, "run_time": "beat"}) == pytest.approx(1.2)
    assert t.anchor_for_time(0.6) == {"word": 1}
    assert t.anchor_for_time(0.75) == {"word": 1, "offset": 0.15}
    assert t.anchor_for_time(0.1) == {"seconds": 0.1}
    assert t.beat_at(2.5) == 2 and t.beat_at(0.1) is None
