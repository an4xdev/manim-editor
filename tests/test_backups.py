import json

from studio.backups import list_backups, prune, write_backup
from studio.episode import Episode
from studio.session import Session


def test_write_list_and_prune(demo):
    ep = Episode(demo)
    for i in range(5):
        write_backup(ep, "S01", {"elements": [], "i": i}, ["b"], {"beats": {}}, i, keep=3)
    items = list_backups(ep, "S01")
    assert [b.doc["i"] for b in items] == [4, 3, 2]  # newest first, only 3 kept
    assert items[0].edits == 4 and items[0].beats == ["b"]
    prune(ep, "S01", keep=1)
    assert len(list_backups(ep, "S01")) == 1
    assert list_backups(ep, "S02") == []


def _move(s, x):
    s.edit("move", lambda: s.instance("timer").setdefault("props", {}).__setitem__("x", x))


def test_session_backs_up_before_the_first_edit_and_every_n(qapp, demo):
    s = Session(demo)
    s.open_scene("S01")
    s.backup_every = 3
    original = json.loads((demo / "scenes" / "S01.json").read_text())
    for i in range(7):
        _move(s, float(i))
    items = list_backups(s.episode, "S01")
    assert [b.edits for b in items] == [6, 3, 0]
    assert items[-1].doc == original
    assert items[0].doc["elements"] != original["elements"]


def test_restore_is_one_undoable_edit(qapp, demo):
    s = Session(demo)
    s.open_scene("S01")
    original = (demo / "scenes" / "S01.json").read_text()
    _move(s, 1.5)
    edited = (demo / "scenes" / "S01.json").read_text()
    first = list_backups(s.episode, "S01")[-1]
    s.restore_backup(first.path)
    assert (demo / "scenes" / "S01.json").read_text() == original
    s.undo.undo()
    assert (demo / "scenes" / "S01.json").read_text() == edited


def test_no_backups_when_off(qapp, demo):
    s = Session(demo)
    s.open_scene("S01")
    s.backup_every = 0
    _move(s, 2.0)
    assert list_backups(s.episode, "S01") == []
