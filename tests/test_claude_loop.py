"""The Claude loop, end to end without Claude: Claude drafts a scene as a file, the app
reloads it, the author tweaks it and leaves a note, Claude applies the note."""

import json

from studio.check import main as check
from studio.model import load_scene, save_scene
from studio.session import Session


def test_draft_tweak_note(qtbot, demo, capsys):
    s = Session(demo)
    draft_path = demo / "scenes" / "S02.json"
    claude_draft = load_scene(draft_path)
    draft_path.unlink()
    s.open_scene("S02")
    assert "Draft scenes/S02.json" in s.ask_claude_prompt()

    # Claude writes the draft; the app picks it up
    save_scene(draft_path, claude_draft)
    s.external_change(draft_path)
    assert [e["id"] for e in s.doc["elements"]] == ["pc", "home", "srv", "wire", "pkt"]
    assert check([str(demo), "S02"]) == 0

    # the author moves the server and leaves a note
    s.edit("Move srv", lambda: s.instance("srv")["props"].update({"x": 4.5}))
    s.edit("Note", lambda: s.instance("srv").__setitem__("note", "make the server bigger"))
    prompt = s.ask_claude_prompt()
    assert "Apply the notes in S02" in prompt and "element srv: make the server bigger" in prompt

    # Claude applies the note and clears it
    doc = json.loads(draft_path.read_text())
    srv = next(e for e in doc["elements"] if e["id"] == "srv")
    srv["props"]["scale"] = 1.3
    srv["note"] = ""
    save_scene(draft_path, doc)
    s.external_change(draft_path)
    assert s.instance("srv")["props"] == {"x": 4.5, "y": 0.0, "scale": 1.3}
    assert check([str(demo), "S02"]) == 0
    assert capsys.readouterr().out == ""
