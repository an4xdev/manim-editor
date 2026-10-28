"""`studio-mcp`: an MCP server (stdio) with typed tools for Claude to read and write an
episode's scenes, thumbnails, beats, pins and elements, check them, and look at renders.

Claude still edits the episode's files (through these tools); the app watches them and
reloads. Nothing here calls an AI. Every tool takes the episode folder as its first argument.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP, Image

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
    LIBRARY_DIR,
    Library,
    ModelError,
    element_text,
    expand,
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
        "write_scene and looked at with render_thumbnail. Follow the studio-scene skill."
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
    if len(order) != len(beats):
        raise ValueError("order must have one entry per beat")
    ep.save_beats(scene, beats, beats_version(current))
    timing = ep.timing()
    st = timing.get(scene) or {"beats": {}, "note": ""}
    st["beats"] = renumber_pins(st.get("beats", {}), order)
    st.setdefault("note", "")
    timing[scene] = st
    atomic_write(ep.timing_path, dump_json(timing))
    return {"beats": ep.beats(scene), "pins": st["beats"]}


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


@mcp.tool()
def save_element(episode: str, element: dict[str, Any], where: str = "episode") -> str:
    """Validate and write an element to the episode's elements/ (default) or the built-in
    library (`where="library"`)."""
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
    folder = LIBRARY_DIR if where == "library" else ep.root / "elements"
    path = folder / f"{element['id']}.json"
    atomic_write(path, element_text(element))
    return str(path)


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


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
