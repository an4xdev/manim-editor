"""Ready prompts for "Ask Claude": the app copies them to the clipboard. Nothing in the app
talks to an AI; Claude Code edits the files and the app reloads them."""

from __future__ import annotations

from typing import Any


def collect_notes(doc: dict, timing: dict) -> list[str]:
    notes = []
    if doc.get("note"):
        notes.append(f"scene: {doc['note']}")
    if timing.get("note"):
        notes.append(f"scene (timing.json): {timing['note']}")
    for n, pin in sorted(timing.get("beats", {}).items(), key=lambda kv: int(kv[0])):
        if pin.get("note"):
            notes.append(f"beat {n}: {pin['note']}")

    def walk(insts: list[dict], prefix: str = "") -> None:
        for inst in insts:
            if inst.get("note"):
                notes.append(f"element {prefix}{inst['id']}: {inst['note']}")
            walk(inst.get("children", []), f"{prefix}{inst['id']}.")

    walk(doc.get("elements", []))
    for track in doc.get("tracks", []):
        for i, key in enumerate(track.get("keys", [])):
            if key.get("note"):
                notes.append(f"key {i} of {track['target']} at {key['at']}: {key['note']}")
    for i, action in enumerate(doc.get("actions", [])):
        if action.get("note"):
            notes.append(f"action {i} ({action['do']} {action['target']}): {action['note']}")
    return notes


def prompt_for(session: Any, kind: str = "auto") -> str:
    ep = session.episode
    scene = session.scene
    doc = session.doc
    notes = collect_notes(doc, session.timing_data)
    has_scene = ep.scene_path(scene).exists() and bool(doc.get("elements"))
    if kind == "auto":
        kind = "notes" if notes and has_scene else ("draft" if not has_scene else "review")
    if session.is_thumbnail:
        return _thumbnail_prompt(session, kind, notes)
    where = f"Episode folder: {ep.root}. Scene: {scene}."
    loop = (
        f"Use the studio-scene skill. When done, run `uv run studio-check {ep.root} {scene}` until it "
        f"prints nothing, then `--stills` and look at every still; commit the scene with the beats "
        f"it implements."
    )
    sel = session.selection
    focus = ""
    if sel.element:
        focus = f" The author has selected `{sel.element}`"
        if sel.key is not None:
            focus += f" (key {sel.key})"
        focus += "."
    if kind == "draft":
        body = (
            f"Draft scenes/{scene}.json from its beats in animations.md and its pins in timing.json. "
            f"Reuse elements from the library and elements/ where they fit."
        )
    elif kind == "notes":
        body = f"Apply the notes in {scene} and clear each note you have applied:\n" + "\n".join(
            f"- {n}" for n in notes
        )
    else:
        body = (
            f"Review {scene} against its beats and pins: what is left to do is the diff of its beats, "
            f"pins and narration since the commit that last touched scenes/{scene}.json; change only "
            f"what that diff calls for."
        )
    return f"{where}{focus}\n\n{body}\n\n{loop}\n"


def _thumbnail_prompt(session: Any, kind: str, notes: list[str]) -> str:
    ep, thumb, doc = session.episode, session.scene, session.doc
    path = f"thumbnails/{thumb}.json"
    if kind == "auto":
        kind = "notes" if notes else ("draft" if not doc.get("elements") else "review")
    where = f"Episode folder: {ep.root}. Thumbnail: {thumb} ({path})."
    if kind == "draft":
        body = (
            f"Lay out {path}: a video thumbnail for this episode in the scene format (one frame, "
            f"no tracks other than keys at 0 s for 9:16 overrides, no actions), built from the "
            f"episode's elements, text and arrows in style.json's colours. A short, large title; "
            f"readable at 320x180."
        )
    elif kind == "notes":
        body = f"Apply the notes in {path} and clear each note you have applied:\n" + "\n".join(
            f"- {n}" for n in notes
        )
    else:
        body = (
            f"Review {path}: is it readable at 320x180, does it match the film's look, does "
            f"everything sit inside the frame in each of its formats?"
        )
    loop = (
        f"Use the studio-scene skill (Thumbnails). When done, run `uv run studio-check {ep.root} "
        f"{thumb}` until it prints nothing, then `uv run studio-thumbnail {ep.root} {thumb}` and "
        f"look at the PNGs; commit the thumbnail."
    )
    return f"{where}\n\n{body}\n\n{loop}\n"
