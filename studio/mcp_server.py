"""`studio-mcp`: an MCP server (stdio) with typed tools for Claude to read and write an
episode's scenes, thumbnails, beats, pins and elements, check them, and look at renders.

Claude still edits the episode's files (through these tools); the app watches them and
reloads. Nothing here calls an AI. Every tool takes the episode folder as its first argument.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from mcp.server.fastmcp import FastMCP, Image

from studio import edits, model
from studio.anchors import Timing
from studio.check import check_scene
from studio.episode import (
    Episode,
    atomic_write,
    beats_version,
    dump_json,
    is_thumbnail,
    pin_is_stale,
    pin_text,
    renumber_pins,
)
from studio.model import (
    Library,
    ModelError,
    element_text,
    expand,
    new_scene,
    new_thumbnail,
    save_scene,
    schema_errors,
)

mcp = FastMCP(
    "studio",
    instructions=(
        "Tools for Studio episodes (scene documents rendered by Manim). Read a scene with "
        "get_scene, write it with write_scene (validated and formatted; returns the check "
        "problems), then look at render_still for each beat. Beats live in animations.md and "
        "pins in timing.json: change them with set_beats and pin_beat. Thumbnails "
        "(list_thumbnails) are one-frame documents in thumbnails/<name>.json, written with "
        "write_scene and looked at with render_thumbnail. The editor's operations are tools "
        "too (add_element, set_key, add_action, add_sound, set_camera_key, update_item, "
        "add_beat, nudge_pin, scene_state, backups, audio, shorts, build); each writes the "
        "files and returns the check problems. The app_* tools drive a running Studio window "
        "(app_launch starts one). Follow the studio-scene skill."
    ),
)


def _episode(episode: str) -> Episode:
    ep = Episode(episode)
    if not ep.lector_path.exists():
        raise ValueError(f"{ep.root} is not an episode folder (no lector.md)")
    return ep


def _known(ep: Episode, scene: str, create: bool = False) -> None:
    """A scene of the episode, or an existing thumbnail (a new one when create)."""
    if is_thumbnail(scene):
        if not create and not ep.scene_path(scene).exists():
            raise ValueError(f"no thumbnail {scene!r} (write_scene creates one)")
        return
    if scene not in ep.scenes():
        raise ValueError(f"{scene}: needs a section in both lector.md and animations.md")


def _thumbnail_only(scene: str, what: str) -> None:
    if is_thumbnail(scene):
        raise ValueError(f"{scene} is a thumbnail: it has no {what}")


def _elements(ep: Episode) -> dict[str, Any]:
    lib = Library.load(ep.root)
    return {
        name: {
            "origin": lib.origin[name],
            "params": el.get("params", {}),
            "description": el.get("description", ""),
        }
        for name, el in sorted(lib.elements.items())
    }


# ---------------------------------------------------------------- reading


@mcp.tool()
def list_scenes(episode: str) -> list[dict[str, Any]]:
    """The episode's scenes: title, voice-over duration and target, whether the audio or any
    pin is stale, and whether scenes/SNN.json exists."""
    ep = _episode(episode)
    titles, targets = ep.titles(), ep.targets()
    out = []
    for scene in ep.scenes():
        words = ep.words(scene)
        out.append(
            {
                "id": scene,
                "title": titles.get(scene, ""),
                "duration": words["duration"] if words else None,
                "target": targets.get(scene),
                "audio_stale": ep.audio_stale(scene),
                "stale_pins": ep.stale_pins(scene),
                "has_scene": ep.scene_path(scene).exists(),
            }
        )
    return out


@mcp.tool()
def list_thumbnails(episode: str) -> list[dict[str, Any]]:
    """The episode's thumbnails (thumbnails/<name>.json): name, formats, and the rendered
    PNGs if any (media/thumbnails/)."""
    ep = _episode(episode)
    out = []
    for thumb in ep.thumbnails():
        doc = json.loads(ep.scene_path(thumb).read_text(encoding="utf-8"))
        fmts = doc.get("formats", ["horizontal"])
        out.append(
            {
                "id": thumb,
                "formats": fmts,
                "pngs": [str(p) for f in fmts if (p := ep.thumbnail_png(thumb, f)).exists()],
            }
        )
    return out


@mcp.tool()
def get_scene(episode: str, scene: str) -> dict[str, Any]:
    """Everything needed to write a scene: the document (or null), its beats, pins (with
    their resolved seconds), the words with times, the voice-over text, style.json and the
    elements available (library and episode). For a thumbnail id: the document, style.json
    and the elements (a thumbnail has no beats, pins or voice)."""
    ep = _episode(episode)
    _known(ep, scene, create=True)
    path = ep.scene_path(scene)
    if is_thumbnail(scene):
        return {
            "scene": json.loads(path.read_text(encoding="utf-8")) if path.exists() else None,
            "thumbnail": True,
            "sizes": {"horizontal": [1280, 720], "vertical": [1080, 1920]},
            "style": ep.style(),
            "elements": _elements(ep),
        }
    words = (ep.words(scene) or {}).get("words", [])
    timing = ep.scene_timing(scene)
    t = Timing(scene, words, timing["beats"], (ep.words(scene) or {}).get("duration", 0.0))
    pins = {}
    for n, pin in timing["beats"].items():
        info = dict(pin)
        info["stale"] = pin_is_stale(pin, words)
        try:
            info["seconds"] = list(t.beat_range(int(n)))
        except ValueError:
            info["seconds"] = None
        pins[n] = info
    return {
        "scene": json.loads(path.read_text(encoding="utf-8")) if path.exists() else None,
        "title": ep.titles().get(scene, ""),
        "narration": ep.lector().get(scene, ""),
        "beats": ep.beats(scene),
        "pins": pins,
        "scene_note": timing.get("note", ""),
        "words": [[i, w["word"], w["start"], w["end"]] for i, w in enumerate(words)],
        "duration": t.duration,
        "style": ep.style(),
        "elements": _elements(ep),
    }


@mcp.tool()
def get_element(episode: str, element: str) -> dict[str, Any]:
    """A library or episode element's definition (the episode's overrides the library's)."""
    lib = Library.load(_episode(episode).root)
    if element not in lib.elements:
        raise ValueError(f"no element {element!r}")
    return {"origin": lib.origin[element], "element": lib.elements[element]}


@mcp.tool()
def list_elements(episode: str) -> dict[str, Any]:
    """The elements available to the episode (library and elements/): origin, params and
    description; the episode's override the library's."""
    return _elements(_episode(episode))


@mcp.tool()
def scene_state(
    episode: str, scene: str, seconds: float, format: str = "horizontal"
) -> dict[str, Any]:
    """What the canvas shows at a time: the beat and word there, the anchor a key set there
    gets, the camera, and every element and part with its evaluated values (visible or not)."""
    from studio.evaluate import Evaluator

    ep = _episode(episode)
    _known(ep, scene)
    _format(format)
    doc = json.loads(ep.scene_path(scene).read_text(encoding="utf-8"))
    timing = Timing.load(ep, scene, doc)
    try:
        ev = Evaluator(doc, timing, Library.load(ep.root), ep.style())
    except (ModelError, KeyError, ValueError) as e:
        raise ValueError(str(e)) from e
    word = timing.word_at(seconds)
    return {
        "seconds": seconds,
        "duration": timing.duration,
        "beat": timing.beat_at(seconds),
        "word": [word, timing.words[word]["word"]] if word is not None else None,
        "anchor": timing.anchor_for_time(seconds),
        "camera": ev.camera_at(seconds, format),
        "elements": json.loads(json.dumps(ev.state_at(seconds, format), default=str)),
        "errors": ev.errors,
    }


@mcp.tool()
def get_notes(episode: str, scene: str) -> list[str]:
    """The author's notes on a scene or thumbnail: on the document, the scene and beats
    (timing.json), elements, keys and actions. Clear each once applied."""
    from studio.prompts import collect_notes

    ep = _episode(episode)
    _known(ep, scene)
    path = ep.scene_path(scene)
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    timing = {} if is_thumbnail(scene) else ep.scene_timing(scene)
    return collect_notes(doc, timing)


@mcp.tool()
def ask_claude_prompt(episode: str, scene: str, kind: str = "auto") -> str:
    """The prompt the app's Ask Claude button copies (kind: auto | draft | notes | review).
    When Studio runs with this scene open, it includes the author's selection."""
    from studio import bridge
    from studio.prompts import prompt_for

    if kind not in ("auto", "draft", "notes", "review"):
        raise ValueError("kind is auto, draft, notes or review")
    ep = _episode(episode)
    _known(ep, scene, create=True)
    try:
        if bridge.call(ep.root, "status")["scene"] == scene:
            return str(bridge.call(ep.root, "prompt", kind=kind))
    except bridge.NotRunning:
        pass
    path = ep.scene_path(scene)
    thumb = is_thumbnail(scene)
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    view = SimpleNamespace(
        episode=ep,
        scene=scene,
        doc=doc,
        timing_data={} if thumb else ep.scene_timing(scene),
        selection=SimpleNamespace(element=None, key=None),
        is_thumbnail=thumb,
    )
    return prompt_for(view, kind)


@mcp.tool()
def list_backups(episode: str, scene: str) -> list[dict[str, Any]]:
    """The app's automatic backups of a scene (document, beats, pins), newest first."""
    from studio.backups import list_backups as backups

    ep = _episode(episode)
    _known(ep, scene)
    return [
        {"file": b.path.name, "when": b.when.isoformat(), "edits": b.edits, "summary": b.summary()}
        for b in backups(ep, scene)
    ]


# ---------------------------------------------------------------- writing


@mcp.tool()
def write_scene(episode: str, scene: str, doc: dict[str, Any]) -> dict[str, Any]:
    """Validate and write scenes/SNN.json, or thumbnails/<name>.json for a thumbnail id
    (lowercase; creates it), with stable formatting: indent 1, keys in schema order. Refused
    on schema errors. Returns the studio-check problems of the written document; an empty
    list means clean."""
    ep = _episode(episode)
    _known(ep, scene, create=True)
    if doc.get("id") != scene:
        raise ValueError(f"doc id is {doc.get('id')!r}, expected {scene!r}")
    errors = schema_errors(doc)
    if errors:
        raise ValueError("schema: " + "; ".join(errors))
    save_scene(ep.scene_path(scene), doc)
    return {
        "path": str(ep.scene_path(scene)),
        "problems": check_scene(ep, scene, Library.load(ep.root)),
    }


@mcp.tool()
def set_beats(
    episode: str, scene: str, beats: list[str], order: list[int | None] | None = None
) -> dict[str, Any]:
    """Rewrite a scene's Beats list in animations.md (nothing else in the file changes) and
    renumber its pins in timing.json. `order[i]` is the old number of new beat i+1, or null for
    an added beat; omitted, beats keep their numbers (new ones at the end are unpinned)."""
    ep = _episode(episode)
    _thumbnail_only(scene, "beats")
    _known(ep, scene)
    current = ep.beats(scene)
    if order is None:
        order = [i if i <= len(current) else None for i in range(1, len(beats) + 1)]
    return _save_beats(ep, scene, beats, order)


def _save_beats(ep: Episode, scene: str, beats: list[str], order: list[int | None]) -> dict:
    if len(order) != len(beats):
        raise ValueError("order must have one entry per beat")
    if any(not b.strip() for b in beats):
        raise ValueError("a beat may not be empty")
    ep.save_beats(scene, beats, beats_version(ep.beats(scene)))
    timing = ep.timing()
    st = timing.get(scene) or {"beats": {}, "note": ""}
    st["beats"] = renumber_pins(st.get("beats", {}), order)
    st.setdefault("note", "")
    timing[scene] = st
    atomic_write(ep.timing_path, dump_json(timing))
    return {"beats": ep.beats(scene), "pins": st["beats"]}


def _beats(episode: str, scene: str) -> tuple[Episode, list[str]]:
    ep = _episode(episode)
    _thumbnail_only(scene, "beats")
    _known(ep, scene)
    return ep, ep.beats(scene)


def _beat(beats: list[str], n: int, scene: str) -> None:
    if not 1 <= n <= len(beats):
        raise ValueError(f"{scene} has no beat {n}")


@mcp.tool()
def add_beat(episode: str, scene: str, text: str, after: int | None = None) -> dict[str, Any]:
    """Insert a beat after beat `after` (0: first; omitted: at the end), unpinned; later
    beats and their pins are renumbered."""
    ep, beats = _beats(episode, scene)
    if after is not None and not 0 <= after <= len(beats):
        raise ValueError(f"after is 0..{len(beats)}")
    return _save_beats(ep, scene, *edits.add_beat(beats, text, after))


@mcp.tool()
def delete_beat(episode: str, scene: str, beat: int) -> dict[str, Any]:
    """Delete a beat and its pin; later beats and their pins are renumbered."""
    ep, beats = _beats(episode, scene)
    _beat(beats, beat, scene)
    return _save_beats(ep, scene, *edits.delete_beat(beats, beat))


@mcp.tool()
def move_beat(episode: str, scene: str, beat: int, delta: int) -> dict[str, Any]:
    """Swap a beat with the one `delta` places away (-1 up, 1 down); pins move with them."""
    ep, beats = _beats(episode, scene)
    _beat(beats, beat, scene)
    moved = edits.move_beat(beats, beat, delta)
    if moved is None:
        raise ValueError(f"beat {beat} cannot move by {delta}")
    return _save_beats(ep, scene, *moved)


@mcp.tool()
def reword_beat(episode: str, scene: str, beat: int, text: str) -> dict[str, Any]:
    """Change one beat's text; its pin stays."""
    ep, beats = _beats(episode, scene)
    _beat(beats, beat, scene)
    return _save_beats(ep, scene, *edits.reword_beat(beats, beat, text))


@mcp.tool()
def pin_beat(
    episode: str, scene: str, beat: int, from_word: int, to_word: int, note: str | None = None
) -> dict[str, Any]:
    """Pin a beat to words from_word..to_word (inclusive indexes into the scene's words)."""
    ep = _episode(episode)
    _thumbnail_only(scene, "beats")
    _known(ep, scene)
    words = (ep.words(scene) or {}).get("words", [])
    if not 0 <= from_word <= to_word < len(words):
        raise ValueError(f"word range {from_word}..{to_word} outside 0..{len(words) - 1}")
    if not 1 <= beat <= len(ep.beats(scene)):
        raise ValueError(f"{scene} has no beat {beat}")
    timing = ep.timing()
    st = timing.setdefault(scene, {"beats": {}, "note": ""})
    pin = st["beats"].setdefault(str(beat), {"from": None, "to": None, "text": "", "note": ""})
    pin.update({"from": from_word, "to": to_word, "text": pin_text(words, from_word, to_word)})
    if note is not None:
        pin["note"] = note
    atomic_write(ep.timing_path, dump_json(timing))
    return pin


@mcp.tool()
def nudge_pin(
    episode: str, scene: str, beat: int, delta: int, edge: str = "both"
) -> dict[str, Any]:
    """Move a pinned beat's start, end or both edges by `delta` words."""
    ep, beats = _beats(episode, scene)
    _beat(beats, beat, scene)
    if edge not in ("start", "end", "both"):
        raise ValueError("edge is start, end or both")
    words = (ep.words(scene) or {}).get("words", [])
    pin = ep.scene_timing(scene)["beats"].get(str(beat)) or {}
    moved = edits.nudged(pin, edge, delta, len(words))
    if moved is None:
        raise ValueError(f"beat {beat} is unpinned or would leave the words")
    return pin_beat(episode, scene, beat, *moved)


@mcp.tool()
def set_note(episode: str, scene: str, note: str, beat: int | None = None) -> str:
    """Set (or clear, with "") the note on a beat or, without `beat`, on the scene in
    timing.json (on a thumbnail: its document's note). Notes are the author's requests; clear
    them once applied."""
    ep = _episode(episode)
    _known(ep, scene)
    if is_thumbnail(scene):
        if beat is not None:
            raise ValueError(f"{scene} is a thumbnail: it has no beats")
        path = ep.scene_path(scene)
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["note"] = note
        save_scene(path, doc)
        return "ok"
    timing = ep.timing()
    st = timing.setdefault(scene, {"beats": {}, "note": ""})
    if beat is None:
        st["note"] = note
    else:
        st["beats"].setdefault(str(beat), {"from": None, "to": None, "text": "", "note": ""})[
            "note"
        ] = note
    atomic_write(ep.timing_path, dump_json(timing))
    return "ok"


# ---------------------------------------------------------------- editing a document


def _edit(episode: str, scene: str, fn: Callable[[dict, Timing], Any]) -> dict[str, Any]:
    """Load the document (a new one when missing), apply fn(doc, timing), validate, write;
    returns fn's result and the check problems."""
    ep = _episode(episode)
    _known(ep, scene, create=True)
    path = ep.scene_path(scene)
    if path.exists():
        doc = json.loads(path.read_text(encoding="utf-8"))
    else:
        doc = new_thumbnail(scene) if is_thumbnail(scene) else new_scene(scene)
    try:
        result = fn(doc, Timing.load(ep, scene, doc))
    except (IndexError, KeyError) as e:
        raise ValueError(f"no such item: {e}") from e
    errors = schema_errors(doc)
    if errors:
        raise ValueError("schema: " + "; ".join(errors))
    save_scene(path, doc)
    return {"result": result, "problems": check_scene(ep, scene, Library.load(ep.root))}


def _when(timing: Timing, seconds: float | None, at: dict[str, Any] | None) -> float:
    if at is not None:
        return timing.resolve(at)
    if seconds is None:
        raise ValueError("give seconds or at (an anchor)")
    return float(seconds)


def _format(fmt: str) -> None:
    if fmt not in ("horizontal", "vertical"):
        raise ValueError("format is horizontal or vertical")


@mcp.tool()
def new_thumbnail_doc(episode: str, thumbnail: str) -> str:
    """Create a blank thumbnail document thumbnails/<name>.json (lowercase name)."""
    ep = _episode(episode)
    if not is_thumbnail(thumbnail):
        raise ValueError(f"{thumbnail!r}: lowercase letters, digits, - and _ (start with a letter)")
    path = ep.scene_path(thumbnail)
    if path.exists():
        raise ValueError(f"thumbnail {thumbnail!r} exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    save_scene(path, new_thumbnail(thumbnail))
    return str(path)


@mcp.tool()
def update_scene(
    episode: str,
    scene: str,
    formats: list[str] | None = None,
    captions: dict[str, str] | None = None,
    duration: float | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """The document's settings, as in the Properties panel with nothing selected: formats
    (["horizontal"] or ["horizontal", "vertical"]), captions per format (horizontal: line |
    none, vertical: karaoke | none), duration (0: from the voice-over) and the note."""

    def fn(doc: dict, _t: Timing) -> None:
        if formats is not None:
            doc["formats"] = formats
        if captions is not None:
            doc.setdefault("captions", {}).update(captions)
        if duration is not None:
            doc["duration"] = round(duration, 2) or None
        if note is not None:
            doc["note"] = note

    return _edit(episode, scene, fn)


@mcp.tool()
def add_element(
    episode: str,
    scene: str,
    use: str,
    id: str | None = None,
    props: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Add an instance of a primitive or element (`use`); the id is made unique (from `id`
    or `use`). Returns the id."""
    return _edit(episode, scene, lambda doc, _t: edits.add_instance(doc, use, id, props))


@mcp.tool()
def update_element(
    episode: str,
    scene: str,
    element: str,
    props: dict[str, Any] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Change an instance's props (merged; null removes one) and/or its note. These are the
    values before any key; animate with set_key."""

    def fn(doc: dict, _t: Timing) -> None:
        inst = next((e for e in doc.get("elements", []) if e["id"] == element), None)
        if inst is None:
            raise ValueError(f"no element {element!r} in {scene}")
        if props:
            edits.update_props(inst, props)
        if note is not None:
            inst["note"] = note

    return _edit(episode, scene, fn)


@mcp.tool()
def delete_element(episode: str, scene: str, element: str) -> dict[str, Any]:
    """Delete an instance with its tracks (its parts' too) and its actions."""

    def fn(doc: dict, _t: Timing) -> None:
        if not any(e["id"] == element for e in doc.get("elements", [])):
            raise ValueError(f"no element {element!r} in {scene}")
        edits.delete_instance(doc, element)

    return _edit(episode, scene, fn)


@mcp.tool()
def make_element(episode: str, scene: str, element: str, ids: list[str]) -> dict[str, Any]:
    """'Make element from selection': the instances `ids` become the children of a new
    element (saved to the library), replaced in the scene by one instance of it at their
    centre."""
    ep = _episode(episode)
    if element in Library.load(ep.root).elements:
        raise ValueError(f"element {element!r} exists")
    made: dict[str, Any] = {}

    def fn(doc: dict, _t: Timing) -> str:
        made.update(edits.make_element(doc, element, ids))
        return save_element(episode, made)

    return _edit(episode, scene, fn)


@mcp.tool()
def set_key(
    episode: str,
    scene: str,
    target: str,
    values: dict[str, Any],
    seconds: float | None = None,
    at: dict[str, Any] | None = None,
    format: str = "horizontal",
    ease: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Set values (x, y, scale, rotation, opacity, color, ...; null removes one) on the key of
    `target` (an element or part path) at a time: the key within 1/30 s, or a new one
    anchored to the word under `seconds` (or exactly at the anchor `at`). With
    format="vertical" the values go into the key's 9:16 override. Returns the key's index."""
    _format(format)

    def fn(doc: dict, timing: Timing) -> int:
        i = edits.set_values(doc, timing, target, _when(timing, seconds, at), values, format)
        tr = edits.track(doc, target)
        assert tr is not None
        key = tr["keys"][i]
        if at is not None:
            key["at"] = at
        if ease is not None:
            if ease:
                key["ease"] = ease
            else:
                key.pop("ease", None)
        if note is not None:
            key["note"] = note
        return i

    return _edit(episode, scene, fn)


@mcp.tool()
def move_key(
    episode: str,
    scene: str,
    target: str,
    index: int,
    seconds: float | None = None,
    at: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Move key `index` of `target` to `seconds` (anchored to the word there) or the anchor
    `at`; the keys stay in time order."""

    def fn(doc: dict, timing: Timing) -> int:
        tr = edits.track(doc, target)
        if tr is None:
            raise ValueError(f"{target} has no keys")
        key = tr["keys"][index]
        key["at"] = at if at is not None else timing.anchor_for_time(_when(timing, seconds, at))
        tr["keys"].sort(key=lambda k: timing.resolve(k["at"]))
        return tr["keys"].index(key)

    return _edit(episode, scene, fn)


@mcp.tool()
def delete_key(episode: str, scene: str, target: str, index: int) -> dict[str, Any]:
    """Delete key `index` of `target` (the track goes with its last key)."""

    def fn(doc: dict, _t: Timing) -> None:
        tr = edits.track(doc, target)
        if tr is None:
            raise ValueError(f"{target} has no keys")
        tr["keys"][index]  # noqa: B018 - IndexError when there is no such key
        edits.delete_key(doc, target, index)

    return _edit(episode, scene, fn)


@mcp.tool()
def add_action(
    episode: str,
    scene: str,
    do: str,
    target: str,
    seconds: float | None = None,
    at: dict[str, Any] | None = None,
    fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Add an action (create, fade_in, fade_out, transform, move_along, counter, ...) on
    `target` at `seconds` (anchored to the word there) or the anchor `at`; `fields` are the
    rest (run_time, into, path, from, to, decimals, suffix, note). Returns its index."""

    def fn(doc: dict, timing: Timing) -> int:
        i = edits.add_action(doc, timing, do, target, _when(timing, seconds, at), **(fields or {}))
        if at is not None:
            doc["actions"][i]["at"] = at
        return i

    return _edit(episode, scene, fn)


@mcp.tool()
def add_sound(
    episode: str,
    scene: str,
    file: str,
    seconds: float | None = None,
    at: dict[str, Any] | None = None,
    gain: float = 0.0,
) -> dict[str, Any]:
    """Add a sound clip (a path inside the episode, e.g. sounds/click.wav) at `seconds`
    (anchored to the word there) or the anchor `at`, with a gain in dB. Returns its index."""
    ep = _episode(episode)
    if not (ep.root / file).is_file():
        raise ValueError(f"no file {file} in the episode")

    def fn(doc: dict, timing: Timing) -> int:
        i = edits.add_clip(doc, timing, file, _when(timing, seconds, at), gain)
        if at is not None:
            doc["audio"][i]["at"] = at
        return i

    return _edit(episode, scene, fn)


@mcp.tool()
def set_camera_key(
    episode: str,
    scene: str,
    values: dict[str, Any],
    seconds: float | None = None,
    at: dict[str, Any] | None = None,
    format: str = "horizontal",
) -> dict[str, Any]:
    """Set camera values (x, y, zoom, ease, note) on the camera key at a time, or a new one
    anchored to the word under `seconds` (or at the anchor `at`); format="vertical" writes
    the 9:16 override. Returns the key's index."""
    _format(format)

    def fn(doc: dict, timing: Timing) -> int:
        i = edits.set_camera(doc, timing, _when(timing, seconds, at), values, format)
        if at is not None:
            doc["camera"]["keys"][i]["at"] = at
        return i

    return _edit(episode, scene, fn)


@mcp.tool()
def update_item(
    episode: str, scene: str, kind: str, index: int, fields: dict[str, Any]
) -> dict[str, Any]:
    """Change fields of an action, sound or camera key (`kind`: action | sound |
    camera_key; null removes a field), e.g. {"at": {...}}, {"run_time": "beat"},
    {"gain": -6}, {"note": ""}."""
    return _edit(episode, scene, lambda doc, _t: edits.update_item(doc, kind, index, fields))


@mcp.tool()
def delete_item(episode: str, scene: str, kind: str, index: int) -> dict[str, Any]:
    """Delete an action, sound or camera key (`kind`: action | sound | camera_key)."""
    return _edit(episode, scene, lambda doc, _t: edits.delete_item(doc, kind, index))


@mcp.tool()
def save_element(episode: str, element: dict[str, Any]) -> str:
    """Validate and write an element to the library, shared by every episode (an episode's
    old elements/ folder is still read and overrides it)."""
    ep = _episode(episode)
    errors = schema_errors(element, "element")
    if errors:
        raise ValueError("schema: " + "; ".join(errors))
    lib = Library.load(ep.root)
    lib.elements[element["id"]] = element
    try:
        expand({"id": "probe", "use": element["id"]}, lib)
    except ModelError as e:
        raise ValueError(str(e)) from e
    path = model.LIBRARY_DIR / f"{element['id']}.json"
    atomic_write(path, element_text(element))
    return str(path)


@mcp.tool()
def restore_backup(episode: str, scene: str, file: str) -> dict[str, Any]:
    """Put a backup (a `file` from list_backups) back: the document, and for a scene its
    beats and pins."""
    from studio.backups import backup_dir, load_backup

    ep = _episode(episode)
    _known(ep, scene)
    path = backup_dir(ep, scene) / file
    if not path.is_file() or path.parent != backup_dir(ep, scene):
        raise ValueError(f"no backup {file!r} of {scene}")
    b = load_backup(path)
    save_scene(ep.scene_path(scene), b.doc)
    if not is_thumbnail(scene):
        ep.save_beats(scene, b.beats, beats_version(ep.beats(scene)))
        ep.save_scene_timing(scene, b.timing)
    return {"restored": b.summary(), "problems": check_scene(ep, scene, Library.load(ep.root))}


# ---------------------------------------------------------------- checking and rendering


@mcp.tool()
def check(episode: str, scenes: list[str] | None = None) -> list[str]:
    """studio-check: one line per problem (schema, ids, anchors, stale pins, keys out of
    order, actions overrunning their beat, layout outside the frame or under captions)."""
    ep = _episode(episode)
    lib = Library.load(ep.root)
    problems: list[str] = []
    for scene in scenes or ep.scenes() + ep.thumbnails():
        if is_thumbnail(scene):
            problems += (
                check_scene(ep, scene, lib)
                if ep.scene_path(scene).exists()
                else [f"no thumbnail {scene!r}"]
            )
        elif scene not in ep.scenes():
            problems.append(f"{scene}: needs a section in both lector.md and animations.md")
        else:
            problems += check_scene(ep, scene, lib)
    return problems


@mcp.tool()
def render_still(
    episode: str,
    scene: str,
    seconds: float | None = None,
    beat: int | None = None,
    format: str = "horizontal",
) -> Image:
    """Render one exact -ql frame with Manim and return it as an image. Give `seconds`, or
    `beat` for a frame three quarters into that beat."""
    from studio.render import render_still as still

    ep = _episode(episode)
    _known(ep, scene)
    if format not in ("horizontal", "vertical"):
        raise ValueError("format is horizontal or vertical")
    if is_thumbnail(scene):
        return render_thumbnail(episode, scene, format)
    if beat is not None:
        timing = ep.scene_timing(scene)
        words = (ep.words(scene) or {}).get("words", [])
        start, end = Timing(scene, words, timing["beats"]).beat_range(beat)
        seconds = start + (end - start) * 0.75
    if seconds is None:
        raise ValueError("give seconds or beat")
    dest = ep.media / "studio" / "stills" / f"{scene}_{seconds:.2f}_{format}.png"
    try:
        path = still(ep, scene, float(seconds), format, dest)
    except RuntimeError as e:
        raise ValueError(str(e)) from e
    return Image(path=str(path))


@mcp.tool()
def render_thumbnail(episode: str, thumbnail: str, format: str = "horizontal") -> Image:
    """Render a thumbnail exactly with Manim (1280x720, or 1080x1920 for `vertical`) into
    media/thumbnails/ and return it as an image."""
    from studio.thumbnails import render_thumbnail as render_png

    ep = _episode(episode)
    if not is_thumbnail(thumbnail):
        raise ValueError(f"{thumbnail!r} is not a thumbnail id")
    _known(ep, thumbnail)
    if format not in ("horizontal", "vertical"):
        raise ValueError("format is horizontal or vertical")
    try:
        path = render_png(ep, thumbnail, format)
    except RuntimeError as e:
        raise ValueError(str(e)) from e
    return Image(path=str(path))


@mcp.tool()
def render(
    episode: str,
    scenes: list[str] | None = None,
    quality: str = "l",
    format: str = "horizontal",
    captions: bool = True,
) -> dict[str, Any]:
    """studio-render: render scenes with Manim (quality l|m|h|p|k). Horizontal with captions
    also joins the film with its .srt and chapters. Returns output paths and errors."""
    from studio import render as r

    ep = _episode(episode)
    if quality not in r.QUALITIES:
        raise ValueError(f"quality is one of {', '.join(r.QUALITIES)}")
    scenes = scenes or ep.scenes()
    captions = captions and format == "horizontal"
    errors = r.render_many(ep, [r.Job(s, format, captions) for s in scenes], quality)
    q = r.QUALITIES[quality]
    out: dict[str, Any] = {
        "scenes": [str(r.scene_video(ep, s, q, format, captions)) for s in scenes],
        "errors": errors,
    }
    if not errors and format == "horizontal" and captions:
        try:
            film = r.join(ep, quality)
            out["film"] = str(film)
        except RuntimeError as e:
            out["errors"].append(str(e))
    return out


def _run(ep: Episode, module: str, *args: str) -> dict[str, Any]:
    """Run a Studio tool as the app's Export menu does; the end of its output."""
    from studio.render import python_exe

    proc = subprocess.run(
        [python_exe(), "-m", module, str(ep.root), *args],
        cwd=ep.root,
        capture_output=True,
        text=True,
        errors="replace",
    )
    out = (proc.stdout + proc.stderr).strip()
    return {"exit": proc.returncode, "output": out[-4000:]}


@mcp.tool()
def generate_audio(episode: str, scenes: list[str] | None = None) -> dict[str, Any]:
    """studio-tts: (re)generate the voice-over of scenes (all when omitted) from lector.md
    with Kokoro, or ElevenLabs when style.json has "voice": "elevenlabs:<name>" (spends
    credits): audio/<scene>.wav and the word times; with "voice_shorts" also
    audio_shorts/ for the vertical renders and clips. Needs the [tts] extra. Pins whose
    words changed become stale (list_scenes)."""
    ep = _episode(episode)
    for scene in scenes or []:
        _thumbnail_only(scene, "voice")
        _known(ep, scene)
    return _run(ep, "studio.tts", *(scenes or []))


@mcp.tool()
def render_shorts(
    episode: str,
    scenes: list[str] | None = None,
    quality: str = "l",
    cta: str | None = None,
    join: bool = False,
    cover: float | None = None,
) -> dict[str, Any]:
    """studio-shorts: vertical clips of scenes (all when omitted) from the rendered film:
    title on top, karaoke captions below, then a closing card with `cta` (default:
    style.json's `cta`; a newline breaks the line). `join` also writes
    media/<episode>_shorts.mp4, the clips one after another. `cover` (seconds into the
    scene) makes only media/shorts/<scene>_cover.png: that frame, title on, no captions."""
    from studio.render import QUALITIES

    if quality not in QUALITIES:
        raise ValueError(f"quality is one of {', '.join(QUALITIES)}")
    return _run(
        _episode(episode),
        "studio.shorts",
        *(scenes or []),
        "-q",
        quality,
        *(["--cta", cta] if cta else []),
        *(["--join"] if join else []),
        *(["--cover", str(cover)] if cover is not None else []),
    )


@mcp.tool()
def build(episode: str, quality: str = "l", cta: str | None = None) -> dict[str, Any]:
    """studio-build: missing audio, the film with captions, the vertical renders and the
    shorts (slow); `cta` is the shorts' closing card, as in render_shorts."""
    from studio.render import QUALITIES

    if quality not in QUALITIES:
        raise ValueError(f"quality is one of {', '.join(QUALITIES)}")
    return _run(_episode(episode), "studio.build", "-q", quality, *(["--cta", cta] if cta else []))


@mcp.tool()
def render_thumbnails(episode: str, thumbnails: list[str] | None = None) -> dict[str, Any]:
    """studio-thumbnail: render thumbnails (all when omitted) in each of their formats;
    returns the PNG paths."""
    from studio.thumbnails import render_all

    ep = _episode(episode)
    out: dict[str, Any] = {"pngs": [], "errors": []}
    for thumb in thumbnails or ep.thumbnails():
        _known(ep, thumb)
        try:
            out["pngs"] += [str(p) for p in render_all(ep, thumb)]
        except RuntimeError as e:
            out["errors"].append(f"{thumb}: {e}")
    return out


# ---------------------------------------------------------------- the running app


def _app(episode: str, cmd: str, **args: Any) -> Any:
    from studio import bridge

    try:
        return bridge.call(_episode(episode).root, cmd, **args)
    except bridge.NotRunning as e:
        raise ValueError(str(e)) from e


@mcp.tool()
def app_launch(episode: str, wait: float = 30.0) -> dict[str, Any]:
    """Start the Studio window on the episode (unless one is open) and return its status.
    The app_* tools drive it; it reloads every file the other tools write."""
    import sys
    import time

    from studio import bridge
    from studio.render import python_exe

    ep = _episode(episode)
    try:
        return dict(bridge.call(ep.root, "status"))
    except bridge.NotRunning:
        pass
    subprocess.Popen(
        [python_exe(), "-m", "studio.app", str(ep.root)],
        cwd=ep.root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **(
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
            if sys.platform == "win32"
            else {"start_new_session": True}
        ),
    )
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.5)
        try:
            return dict(bridge.call(ep.root, "status"))
        except bridge.NotRunning:
            continue
    raise ValueError(f"Studio did not start within {wait:.0f} s (see its log folder)")


@mcp.tool()
def app_status(episode: str) -> dict[str, Any]:
    """The running window: open scene, playhead, playing, format, view (canvas | split |
    preview), guides, the author's selection, an edit in progress, a conflict, undo/redo,
    running tools and the status bar."""
    return dict(_app(episode, "status"))


@mcp.tool()
def app_open(episode: str, scene: str) -> dict[str, Any]:
    """Open a scene or thumbnail in the window."""
    return dict(_app(episode, "open", scene=scene))


@mcp.tool()
def app_seek(episode: str, seconds: float) -> dict[str, Any]:
    """Move the playhead (canvas, timeline and preview follow)."""
    return dict(_app(episode, "seek", seconds=seconds))


@mcp.tool()
def app_play(episode: str, play: bool = True, seconds: float | None = None) -> dict[str, Any]:
    """Play (with the voice) or pause, from `seconds` when given."""
    return dict(_app(episode, "play", play=play, seconds=seconds))


@mcp.tool()
def app_view(
    episode: str,
    format: str | None = None,
    view: str | None = None,
    guides: bool | None = None,
    fit_timeline: bool = False,
) -> dict[str, Any]:
    """Lay out for a format (horizontal | vertical), switch the view (canvas | split |
    preview), show or hide the safe-zone guides, fit the timeline."""
    return dict(
        _app(episode, "view", format=format, view=view, guides=guides, fit_timeline=fit_timeline)
    )


@mcp.tool()
def app_select(
    episode: str,
    element: str | None = None,
    key: int | None = None,
    action: int | None = None,
    beat: int | None = None,
    words: list[int] | None = None,
    clip: int | None = None,
    camera_key: int | None = None,
) -> dict[str, Any]:
    """Select in the window (to show the author something): an element or part with one of
    its keys, an action, a beat, a word range [from, to], a sound or a camera key. Nothing
    given clears the selection."""
    return dict(
        _app(
            episode,
            "select",
            element=element,
            key=key,
            action=action,
            beat=beat,
            words=words,
            clip=clip,
            camera_key=camera_key,
        )
    )


@mcp.tool()
def app_undo(episode: str, steps: int = 1, redo: bool = False) -> dict[str, Any]:
    """Undo (or redo) the author's edits in the window, as Ctrl+Z / Ctrl+Shift+Z."""
    return dict(_app(episode, "undo", steps=steps, redo=redo))


@mcp.tool()
def app_resolve_conflict(episode: str, keep: str) -> dict[str, Any]:
    """Answer the conflict banner: keep="mine" writes the window's state over the disk,
    keep="disk" reloads the files. Ask the author which first."""
    return dict(_app(episode, "conflict", keep=keep))


@mcp.tool()
def app_preview(episode: str) -> dict[str, Any]:
    """Start the window's -ql preview render of the open scene (or the thumbnail render)."""
    return dict(_app(episode, "preview"))


@mcp.tool()
def app_still(episode: str) -> dict[str, Any]:
    """Start the window's exact still at the playhead (shown in its preview)."""
    return dict(_app(episode, "still"))


@mcp.tool()
def app_screenshot(episode: str, part: str = "window") -> Image:
    """A screenshot of the window or a part of it (window | canvas | timeline | preview |
    properties): what the author sees, the Qt canvas included (its text is approximate;
    render_still is exact)."""
    return Image(path=str(_app(episode, "screenshot", part=part)))


@mcp.tool()
def app_log(episode: str, lines: int = 100) -> list[str]:
    """The last lines of the window's Log panel (tool runs, renders, errors)."""
    return list(_app(episode, "log", lines=lines))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
