"""`studio-check <episode> [S01 | thumbnail ...] [--stills]`: validation for Claude and the
author.

Prints one line per problem and exits 1 on any. With --stills it also renders one -ql still
per beat per format into media/studio/stills/ (for a thumbnail: its PNGs into
media/thumbnails/) and prints their paths.
"""

from __future__ import annotations

import argparse
import contextlib
import math
import sys
from pathlib import Path

from studio.anchors import Timing
from studio.episode import Episode, StalePinError, is_thumbnail
from studio.evaluate import Evaluator
from studio.geometry import inside, local_box, overlaps, text_em, transform_box, union
from studio.model import (
    FORMATS,
    FRAME_HEIGHT,
    FRAME_WIDTH,
    Library,
    ModelError,
    load_scene,
    resolve_color,
    schema_errors,
)
from studio.shorts import safe_zones

SAMPLE_STEP = 0.25
TOLERANCE = 0.05


def frame_box(fmt: str, camera: dict | None = None) -> tuple[float, float, float, float]:
    cam = camera or {"x": 0.0, "y": 0.0, "zoom": 1.0}
    w, h = FRAME_WIDTH[fmt] / cam["zoom"], FRAME_HEIGHT / cam["zoom"]
    return cam["x"] - w / 2, cam["y"] - h / 2, cam["x"] + w / 2, cam["y"] + h / 2


def caption_zone(style: dict) -> tuple[float, float, float, float]:
    """The film's caption line area at the bottom of the 16:9 frame."""
    sizes = style.get("sizes", {})
    top = (
        -FRAME_HEIGHT / 2 + sizes.get("caption_buff", 0.4) + text_em(sizes.get("caption", 30)) * 1.2
    )
    w = FRAME_WIDTH["horizontal"]
    return -w / 2, -FRAME_HEIGHT / 2, w / 2, top


def node_boxes(ev: Evaluator, state: dict) -> dict[str, tuple[float, float, float, float]]:
    """World boxes of every visible top-level element (union of its primitives)."""
    boxes: dict[str, list] = {}
    for path, node in ev.nodes.items():
        if node.kind == "group" or not ev.visible(state, path):
            continue
        box = local_box(node.kind, state[path])
        if box is None:
            continue
        x, y, s, r, o = ev.world(state, path)
        if o < 0.01:
            continue
        boxes.setdefault(path.split(".")[0], []).append(transform_box(box, x, y, s, r))
    return {k: b for k, v in boxes.items() if (b := union(v))}


def zones(fmt: str, doc: dict, style: dict) -> list[tuple[str, tuple]]:
    captions = doc.get("captions", {})
    if fmt == "horizontal":
        return (
            [("caption line", caption_zone(style))]
            if captions.get("horizontal", "line") == "line"
            else []
        )
    z = safe_zones()
    out = [("title area", z["title"])]
    if captions.get("vertical", "karaoke") == "karaoke":
        out.append(("caption area", z["caption"]))
    return out


def check_scene(ep: Episode, scene: str, lib: Library) -> list[str]:
    problems: list[str] = []
    path = ep.scene_path(scene)
    thumb = is_thumbnail(scene)
    if not path.exists():
        return [f"{scene}: no {path.parent.name}/{scene}.json"]
    try:
        doc = load_scene(path)
    except ValueError as e:
        return [f"{scene}: invalid JSON: {e}"]
    problems += [f"{scene}: schema: {e}" for e in schema_errors(doc)]
    if problems:
        return problems
    if doc["id"] != scene:
        problems.append(f"{scene}: id is {doc['id']!r}")
    if thumb:
        for field in ("actions", "audio"):
            if doc.get(field):
                problems.append(f"{scene}: a thumbnail is one frame: remove its {field}")
    else:
        if ep.audio_stale(scene) and not doc.get("duration"):
            problems.append(f"{scene}: audio is missing or stale (run studio-tts)")
        if ep.style().get("voice_shorts") and ep.audio_stale(scene, "vertical"):
            problems.append(f"{scene}: shorts audio is missing or stale (run studio-tts)")
        for n in ep.stale_pins(scene):
            problems.append(f"{scene} beat {n}: stale pin, re-pin it")
    try:
        timing = Timing.load(ep, scene, doc)
        ev = Evaluator(doc, timing, lib, ep.style())
    except (ModelError, KeyError) as e:
        return problems + [f"{scene}: {e}"]
    problems += [f"{scene}: {e}" for e in ev.errors]

    ids = set(ev.nodes)
    for track in doc.get("tracks", []):
        if track["target"] not in ids:
            problems.append(f"{scene}: track target {track['target']!r} is not an element")
        times = []
        for key in track["keys"]:
            with contextlib.suppress(ValueError, StalePinError):
                times.append(timing.resolve(key["at"]))
        if times != sorted(times):
            problems.append(f"{scene}: keys of {track['target']!r} are not in time order")
    for a in doc.get("actions", []):
        for field in ("target", "into", "path"):
            if field in a and a[field] not in ids:
                problems.append(f"{scene}: action {a['do']} {field} {a[field]!r} is not an element")
        if a["do"] == "transform" and "into" not in a:
            problems.append(f"{scene}: transform of {a['target']!r} needs `into`")
        if a["do"] == "move_along" and "path" not in a:
            problems.append(f"{scene}: move_along of {a['target']!r} needs `path`")
    for ca in ev.actions:
        try:
            beat = timing.anchoring_beat(ca.action["at"])
            _, end = timing.beat_range(beat)
            if ca.end > end + TOLERANCE and ca.action.get("run_time") != "beat":
                problems.append(
                    f"{scene}: action {ca.action['do']} {ca.target!r} overruns beat {beat} "
                    f"by {ca.end - end:.2f} s"
                )
        except (ValueError, StalePinError):
            pass
        if ev.duration and ca.end > ev.duration + TOLERANCE:
            problems.append(f"{scene}: action {ca.action['do']} {ca.target!r} ends after the scene")
    for clip in doc.get("audio", []):
        if not (ep.root / clip["file"]).exists():
            problems.append(f"{scene}: sound {clip['file']} not found")
    for node in ev.nodes.values():
        f = node.props.get("file")
        if (
            node.kind in ("image", "svg")
            and f
            and not (ep.root / "assets" / f).exists()
            and not (ep.root / f).exists()
        ):
            problems.append(f"{scene}: {node.path}: file {f} not found")
    style = ep.style()
    colours = [(n.path, n.props.get(k)) for n in ev.nodes.values() for k in ("fill", "stroke")]
    colours += [
        (t["target"], key.get(k))
        for t in doc.get("tracks", [])
        for key in t["keys"]
        for k in ("fill", "stroke")
    ]
    unknown: dict[str, str] = {}  # colour -> the first place it is used
    for where, value in colours:
        try:
            resolve_color(value, style)
        except ModelError:
            unknown.setdefault(str(value), where)
    for value, where in unknown.items():
        problems.append(f"{scene}: {where}: unknown colour {value!r} (not in style.json)")
    problems += check_layout(scene, doc, ev, style, thumb)
    return problems


def check_layout(
    scene: str, doc: dict, ev: Evaluator, style: dict, thumbnail: bool = False
) -> list[str]:
    """Elements inside the frame and off the caption / title zones (a thumbnail: frame 0,
    frame only)."""
    problems = []
    seen: set[tuple] = set()
    offscreen = {i["id"] for i in doc.get("elements", []) if i.get("offscreen")}
    steps = 0 if thumbnail else max(1, math.ceil((ev.duration or 1.0) / SAMPLE_STEP))
    for fmt in FORMATS:
        if fmt == "vertical" and "vertical" not in doc.get("formats", ["horizontal"]):
            continue
        fmt_zones = [] if thumbnail else zones(fmt, doc, style)
        for i in range(steps + 1):
            t = min(i * SAMPLE_STEP, max(ev.duration - 1e-3, 0))
            state = ev.state_at(t, fmt)
            frame = frame_box(fmt)  # camera moves crop on purpose
            for el, box in node_boxes(ev, state).items():
                if (
                    el not in offscreen
                    and not inside(box, frame, TOLERANCE)
                    and (el, fmt, "frame") not in seen
                ):
                    seen.add((el, fmt, "frame"))
                    problems.append(f"{scene}: {el} is partly outside the {fmt} frame at {t:.2f} s")
                for name, zone in fmt_zones:
                    if overlaps(box, zone) and (el, fmt, name) not in seen:
                        seen.add((el, fmt, name))
                        problems.append(f"{scene}: {el} is under the {fmt} {name} at {t:.2f} s")
    return problems


def stills(ep: Episode, scene: str) -> list[Path]:
    from studio.render import render_still

    doc = load_scene(ep.scene_path(scene))
    timing = Timing.load(ep, scene, doc)
    out = []
    for fmt in doc.get("formats", ["horizontal"]):
        for n in timing.beat_numbers():
            start, end = timing.beat_range(n)
            t = start + (end - start) * 0.75
            dest = ep.media / "studio" / "stills" / f"{scene}_b{n}_{fmt}.png"
            out.append(render_still(ep, scene, t, fmt, dest))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="studio-check", description=__doc__)
    ap.add_argument("episode")
    ap.add_argument("scenes", nargs="*")
    ap.add_argument("--stills", action="store_true")
    args = ap.parse_args(argv)
    ep = Episode(args.episode)
    lib = Library.load(ep.root)
    scenes = args.scenes or ep.scenes() + ep.thumbnails()
    problems: list[str] = []
    for scene in scenes:
        if is_thumbnail(scene):
            problems += check_scene(ep, scene, lib)
            continue
        if scene not in ep.scenes():
            problems.append(f"{scene}: needs a section in both lector.md and animations.md")
            continue
        problems += check_scene(ep, scene, lib)
    for p in problems:
        print(p)
    if args.stills and not problems:
        from studio.thumbnails import render_all

        for scene in scenes:
            for path in render_all(ep, scene) if is_thumbnail(scene) else stills(ep, scene):
                print(path)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
