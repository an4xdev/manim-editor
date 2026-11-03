import json

import pytest

from studio.episode import (
    ConflictError,
    Episode,
    beats_version,
    length_off_target,
    normalize,
    parse_beats,
    parse_lector,
    parse_targets,
    parse_titles,
    pin_is_stale,
    renumber_pins,
    set_beats,
)

LECTOR = """# Ep

| Scene | Target |
|---|---|
| S01 | 12 s |

## S01 — A click

You click.

A page appears.

## S02 — Two
Second.
"""

ANIM = """# Animations

## S01 — A click

Intro text stays.
- Beats:
  1. First beat.
     continued here.
  2. Second beat.
- On-screen text: none.

## S02 — Two

- Beats:
  1. Only.

---
Footer.
"""


def test_lector_sections_titles_targets():
    assert parse_lector(LECTOR) == {"S01": "You click.\n\nA page appears.", "S02": "Second."}
    assert parse_titles(LECTOR) == {"S01": "A click", "S02": "Two"}
    assert parse_targets(LECTOR) == {"S01": 12}
    assert normalize(" a \n b  c ") == "a b c"


def test_beats_parse_and_round_trip():
    beats = parse_beats(ANIM)
    assert beats == {"S01": ["First beat.\ncontinued here.", "Second beat."], "S02": ["Only."]}
    assert set_beats(ANIM, "S01", beats["S01"]) == ANIM
    assert set_beats(ANIM, "S02", beats["S02"]) == ANIM


def test_set_beats_touches_only_the_list():
    out = set_beats(ANIM, "S01", ["New one.", "Two\nlines.", "Three."])
    assert "  1. New one.\n  2. Two\n     lines.\n  3. Three.\n- On-screen text: none." in out
    assert "Intro text stays." in out and out.endswith("Footer.\n")
    assert parse_beats(out)["S02"] == ["Only."]
    with pytest.raises(ValueError):
        set_beats(ANIM, "S01", ["ok", " "])


def test_set_beats_adds_missing_list():
    text = "## S03 — New\n\nSomething.\n\n## S04 — X\n"
    out = set_beats(text, "S03", ["A."])
    assert parse_beats(out)["S03"] == ["A."]


def test_pins_stale_and_renumber():
    w = [
        {"word": x, "start": 0, "end": 0, "paragraph": 0} for x in ["You", "click", "a", "button."]
    ]
    assert not pin_is_stale({"from": 0, "to": 1, "text": "You click"}, w)
    assert pin_is_stale({"from": 0, "to": 1, "text": "You clicked"}, w)
    assert pin_is_stale({"from": 2, "to": 9, "text": "a button."}, w)
    assert not pin_is_stale({"from": None, "to": None, "text": ""}, w)
    pins = {"1": {"from": 0, "to": 1, "text": "a"}, "2": {"from": 2, "to": 3, "text": "b"}}
    out = renumber_pins(pins, [2, None, 1])
    assert out["1"]["text"] == "b" and out["2"]["from"] is None and out["3"]["text"] == "a"


def test_episode_save_beats_conflict(demo):
    ep = Episode(demo)
    beats = ep.beats("S01")
    version = beats_version(beats)
    ep.save_beats("S01", beats + ["Added beat."], version)
    assert Episode(demo).beats("S01")[-1] == "Added beat."
    with pytest.raises(ConflictError):
        ep.save_beats("S01", beats, version)


def test_demo_episode(demo):
    ep = Episode(demo)
    assert ep.scenes() == ["S01", "S02"]
    assert not ep.audio_stale("S01")
    assert ep.stale_pins("S01") == []
    timing = json.loads((demo / "timing.json").read_text())
    timing["S01"]["beats"]["1"]["text"] = "something else"
    (demo / "timing.json").write_text(json.dumps(timing))
    assert ep.stale_pins("S01") == [1]
    (demo / "lector.md").write_text(
        (demo / "lector.md").read_text().replace("You click", "We click")
    )
    assert ep.audio_stale("S01")


def test_length_off_target_flags_beyond_15_percent():
    assert length_off_target(10.45, 14) == pytest.approx(-0.2536, abs=1e-3)
    assert length_off_target(13.0, 14) is None
    assert length_off_target(16.0, 14) is None
    assert length_off_target(16.5, 14) == pytest.approx(0.1786, abs=1e-3)
    assert length_off_target(5.0, 0) is None


def test_episode_length_warning(demo):
    ep = Episode(demo)
    assert ep.length_warning("S02") is None  # 13.13 s of 14 s
    data = json.loads(ep.audio_json("S02").read_text())
    data["duration"] = 10.45
    ep.audio_json("S02").write_text(json.dumps(data))
    assert ep.length_warning("S02") == "25% short of the 14 s target"


def test_thumbnail_ids_and_paths(demo):
    from studio.episode import is_thumbnail

    ep = Episode(demo)
    assert is_thumbnail("main") and is_thumbnail("ab-test_2")
    assert not is_thumbnail("S01") and not is_thumbnail("Main") and not is_thumbnail("1x")
    assert ep.scene_path("S01") == demo / "scenes" / "S01.json"
    assert ep.scene_path("main") == demo / "thumbnails" / "main.json"
    assert ep.thumbnail_png("main") == demo / "media" / "thumbnails" / "main.png"
    assert ep.thumbnail_png("main", "vertical").name == "main_vertical.png"
    (demo / "thumbnails").mkdir(exist_ok=True)
    (demo / "thumbnails" / "zeta.json").write_text("{}")
    (demo / "thumbnails" / "alpha.json").write_text("{}")
    assert ep.thumbnails()[:1] == ["alpha"] and "zeta" in ep.thumbnails()


def test_set_style_keeps_the_file_as_written(tmp_path):
    from studio.episode import Episode

    p = tmp_path / "style.json"
    p.write_text('{\n "text": "#E6E6E6",\n "cta": "old \\"one\\"",\n "fonts": {"sans": "x"}\n}\n')
    ep = Episode(tmp_path)
    ep.set_style(cta="Full video:\nTitle", caption_highlight="#FF0000")
    assert ep.style()["cta"] == "Full video:\nTitle"
    assert ep.style()["caption_highlight"] == "#FF0000"
    assert ' "fonts": {"sans": "x"}\n' in p.read_text()
