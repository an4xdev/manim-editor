# mypy: disable-error-code="union-attr,assignment,return-value,arg-type"
"""JsonScene: builds a Manim scene from a scene document.

Manim passes no parameters of ours to a scene, so it reads the environment:
SCENE_JSON (path to scenes/SNN.json or thumbnails/<id>.json), FORMAT (horizontal | vertical),
CAPTIONS (1 | 0), STILL_AT (seconds; stop there, for `manim -s`) and PIXELS (`WxH`, an exact
pixel size, for thumbnails).

Every frame, one updater asks evaluate.state_at for the scene time and rebuilds the
picture from cached primitives, so the canvas and Manim agree on where things are. Actions
are drawn with Manim's own animation classes, interpolated to the evaluator's progress.
"""

from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
from manim import (
    BOLD,
    NORMAL,
    ORIGIN,
    CapStyleType,
    Circle,
    Create,
    DashedLine,
    DashedVMobject,
    Dot,
    FadeIn,
    FadeOut,
    Group,
    GrowFromCenter,
    ImageMobject,
    Indicate,
    Line,
    Mobject,
    MovingCameraScene,
    Polygon,
    Rectangle,
    RoundedRectangle,
    SVGMobject,
    Text,
    VGroup,
    VMobject,
    Write,
    config,
)

from studio.anchors import Timing
from studio.episode import Episode
from studio.evaluate import Evaluator
from studio.geometry import cover_crop, polyline, trimmed
from studio.model import (
    FRAME_HEIGHT,
    FRAME_WIDTH,
    Library,
    Node,
    load_scene,
    resolve_color,
    stroke_width,
)
from studio.subtitles import cue_at, cue_text, group_words

log = logging.getLogger("studio")
CAPTION_LINE_CHARS = 42


def parse_pixels(text: str | None) -> tuple[int, int] | None:
    """`1280x720` -> (1280, 720); None when unset or malformed."""
    try:
        w, h = (int(v) for v in (text or "").lower().split("x"))
    except ValueError:
        return None
    return (w, h) if w > 0 and h > 0 else None


def configure(fmt: str) -> None:
    """Pixel size and frame width for the format; the quality flag set pixel_height, PIXELS
    (thumbnails) sets both."""
    pixels = parse_pixels(os.environ.get("PIXELS"))
    if pixels:
        config.pixel_width, config.pixel_height = pixels
    else:
        h = config.pixel_height
        if fmt == "vertical":
            config.pixel_width = int(round(h * 9 / 16 / 2) * 2)
        else:
            config.pixel_width = int(round(h * 16 / 9 / 2) * 2)
    config.frame_height = FRAME_HEIGHT
    config.frame_width = FRAME_WIDTH[fmt]


def wait_until(scene: Any, t: float) -> None:
    """Wait the remaining time if it is more than one frame; warn when already late."""
    now = scene.time
    frame = 1 / config.frame_rate
    if t - now > frame:
        scene.wait(t - now)
    elif now - t > 0.1:
        log.warning("%s is %.2f s late at %.2f s", type(scene).__name__, now - t, t)


# ---------------------------------------------------------------- primitives
# One function per primitive; canvas.py has its twin. When they disagree, this one is right.


def _vstyle(m: VMobject, props: dict, style: dict) -> VMobject:
    stroke = resolve_color(props.get("stroke"), style)
    fill = resolve_color(props.get("fill"), style)
    if stroke:
        m.set_stroke(stroke, width=stroke_width(props.get("stroke_width"), style), opacity=1)
    else:
        m.set_stroke(width=0, opacity=0)
    if fill:
        m.set_fill(fill, opacity=float(props.get("fill_opacity", 1.0)))
    else:
        m.set_fill(opacity=0)
    return m


def m_rect(p: dict, style: dict, root: Path) -> Mobject:
    if p.get("corner", 0) > 0:
        m = RoundedRectangle(corner_radius=p["corner"], width=p["width"], height=p["height"])
    else:
        m = Rectangle(width=p["width"], height=p["height"])
    return _vstyle(m, p, style)


def m_circle(p: dict, style: dict, root: Path) -> Mobject:
    return _vstyle(Circle(radius=p["radius"]), p, style)


def m_dot(p: dict, style: dict, root: Path) -> Mobject:
    return Dot(radius=p["radius"], color=resolve_color(p.get("fill"), style) or "#FFFFFF")


def _xyz(pt: list) -> np.ndarray:
    return np.array([float(pt[0]), float(pt[1]), 0.0])


def m_line(p: dict, style: dict, root: Path) -> Mobject:
    cls = DashedLine if p.get("dashed") else Line
    start, end = _xyz(p["start"]), _xyz(p["end"])
    if part := trimmed(p):
        start, end = start + (end - start) * part[0], start + (end - start) * part[1]
    m = cls(start, end)
    return _vstyle(m, {**p, "fill": None}, style)


def m_arrow(p: dict, style: dict, root: Path) -> Mobject:
    return m_path({**p, "points": [p["start"], p["end"]], "corner": 0.0}, style, root)


def m_polygon(p: dict, style: dict, root: Path) -> Mobject:
    return _vstyle(Polygon(*[_xyz(q) for q in p["points"]]), p, style)


def m_path(p: dict, style: dict, root: Path) -> Mobject:
    ops, triangle = polyline(
        p["points"], p.get("corner", 0.0), p.get("tip", 0.0), bool(p.get("closed"))
    )
    m = VMobject()
    if p.get("smooth"):
        m.set_points_smoothly([_xyz(op[-1]) for op in ops])
    else:
        m.start_new_path(_xyz(ops[0][1]))
        for op in ops[1:]:
            if op[0] == "quad":
                m.add_quadratic_bezier_curve_to(_xyz(op[1]), _xyz(op[2]))
            else:
                m.add_line_to(_xyz(op[1]))
    if part := trimmed(p):
        # by length, as the canvas does; Manim's own partials go by curve index
        n = 64
        whole = m
        m = VMobject()
        m.set_points_as_corners(
            [
                whole.point_from_proportion(part[0] + (part[1] - part[0]) * i / n)
                for i in range(n + 1)
            ]
        )
        if part[1] < 1:
            triangle = None
    _vstyle(m, {**p, "fill": None}, style)
    m.set_cap_style(CapStyleType.ROUND)
    if p.get("dashed"):
        length = sum(
            np.linalg.norm(_xyz(b[-1]) - _xyz(a[-1])) for a, b in zip(ops, ops[1:], strict=False)
        )
        m = DashedVMobject(m, num_dashes=max(2, int(length / 0.2)), dashed_ratio=0.55)
    if triangle is None:
        return m
    color = resolve_color(p.get("stroke"), style)
    head = Polygon(*[_xyz(q) for q in triangle], stroke_width=0)
    head.set_fill(color or "#FFFFFF", opacity=1 if color else 0)
    return VGroup(m, head)


def _text(p: dict, style: dict, font: str) -> Mobject:
    return Text(
        str(p.get("text", "")),
        font=style.get("fonts", {}).get(font, "sans-serif"),
        font_size=float(p.get("size", 36)),
        color=resolve_color(p.get("fill"), style) or "#FFFFFF",
        weight=BOLD if p.get("weight") == "bold" else NORMAL,
    )


def m_text(p: dict, style: dict, root: Path) -> Mobject:
    return _text(p, style, "sans")


def m_mono(p: dict, style: dict, root: Path) -> Mobject:
    return _text(p, style, "mono")


def _asset(root: Path, name: str) -> str:
    path = root / "assets" / name
    return str(path if path.exists() else root / name)


def m_image(p: dict, style: dict, root: Path) -> Mobject:
    if not p.get("width"):
        m = ImageMobject(_asset(root, p["file"]))
        m.height = p["height"]
        return m
    from PIL import Image

    photo = Image.open(_asset(root, p["file"])).convert("RGBA")
    left, top, w, h = cover_crop(*photo.size, p["width"] / p["height"], p.get("focus", 0.5))
    m = ImageMobject(np.array(photo.crop((left, top, left + w, top + h))))
    m.stretch_to_fit_width(p["width"])
    m.stretch_to_fit_height(p["height"])
    return m


def m_svg(p: dict, style: dict, root: Path) -> Mobject:
    m = SVGMobject(_asset(root, p["file"]))
    m.height = p["height"]
    fill = resolve_color(p.get("fill"), style)
    if fill:
        m.set_fill(fill, opacity=1)
    return m


BUILDERS = {
    "rect": m_rect,
    "circle": m_circle,
    "dot": m_dot,
    "line": m_line,
    "arrow": m_arrow,
    "polygon": m_polygon,
    "path": m_path,
    "text": m_text,
    "mono": m_mono,
    "image": m_image,
    "svg": m_svg,
}
EFFECTS = {
    "create": Create,
    "write": Write,
    "fade_in": FadeIn,
    "grow": GrowFromCenter,
    "indicate": Indicate,
    "fade_out": FadeOut,
}
TRANSFORM_KEYS = ("x", "y", "scale", "rotation", "opacity", "visible", "effects")


# ---------------------------------------------------------------- the scene


class JsonScene(MovingCameraScene):
    def __init__(self, **kwargs: Any) -> None:
        self.scene_path = Path(os.environ["SCENE_JSON"]).resolve()
        self.fmt = os.environ.get("FORMAT", "horizontal")
        self.captions_on = os.environ.get("CAPTIONS", "1") != "0"
        self.still_at = float(os.environ["STILL_AT"]) if os.environ.get("STILL_AT") else None
        self.episode = Episode(self.scene_path.parent.parent)
        self.doc = load_scene(self.scene_path)
        self.style = self.episode.style()
        configure(self.fmt)
        config.background_color = self.style.get("background", "#000000")
        super().__init__(**kwargs)

    def get_moving_and_static_mobjects(self, animations: Any) -> tuple[list, list]:
        # The picture is rebuilt every frame: nothing may be frozen into a static
        # background, and only top-level mobjects are listed so their families are
        # taken fresh at every frame (a family listed here would leave ghosts).
        return list(self.mobjects), []

    # cache of built primitives, keyed by their non-transform props
    def _template(self, node: Node, props: dict) -> Mobject:
        key = (
            node.kind,
            json.dumps(
                {k: v for k, v in props.items() if k not in TRANSFORM_KEYS},
                sort_keys=True,
                default=str,
            ),
        )
        if key not in self._templates:
            self._templates[key] = BUILDERS[node.kind](props, self.style, self.episode.root)
        return self._templates[key].copy()

    def _build(self, node: Node, state: dict) -> Mobject | None:
        props = state[node.path]
        if not props["visible"] or props["opacity"] <= 0.001:
            return None
        if node.kind == "group":
            parts = [p for c in node.children if (p := self._build(c, state)) is not None]
            if not parts:
                return None
            m: Mobject = (
                VGroup(*parts) if all(isinstance(q, VMobject) for q in parts) else Group(*parts)
            )
        else:
            m = self._template(node, props)
        m.scale(props["scale"], about_point=ORIGIN)
        m.rotate(math.radians(props["rotation"]), about_point=ORIGIN)
        m.shift(np.array([props["x"], props["y"], 0.0]))
        if props["opacity"] < 1:
            m.fade(1 - props["opacity"])
        for do, alpha in props["effects"]:
            m = self._effect(node, m, do, alpha, state)
        return m

    def _effect(self, node: Node, m: Mobject, do: str, alpha: float, state: dict) -> Mobject:
        if do == "transform_in":
            return Group()  # drawn by the source's morph
        if do == "transform_out":
            target = self._transform_target(node.path)
            if target is None:
                return m
            into_state = dict(state)
            into_state[target.path] = {**state[target.path], "visible": True, "effects": []}
            goal = self._build(target, into_state) or Group()
            return _morph(m, goal, alpha)
        anim_cls = EFFECTS.get(do)
        if anim_cls is None:
            return m
        try:
            anim = anim_cls(m)
            anim.begin()
            anim.interpolate(alpha)
            return anim.mobject
        except Exception as e:  # e.g. Create on an image: show it plainly
            log.debug("effect %s on %s: %s", do, node.path, e)
            return m

    def _transform_target(self, path: str) -> Node | None:
        for a in self.ev.actions:
            if a.target == path and a.action["do"] == "transform":
                return self.ev.nodes.get(a.action.get("into", ""))
        return None

    def _caption(self, t: float) -> Mobject | None:
        cue = cue_at(self.cues, t)
        if cue is None:
            return None
        text = cue_text(cue)
        if text not in self._caption_cache:
            sizes = self.style.get("sizes", {})
            m = Text(
                text,
                font=self.style.get("fonts", {}).get("sans", "sans-serif"),
                font_size=sizes.get("caption", 30),
                color=self.style.get("text", "#FFFFFF"),
            )
            m.move_to(
                np.array(
                    [0.0, -FRAME_HEIGHT / 2 + sizes.get("caption_buff", 0.4) + m.height / 2, 0.0]
                )
            )
            self._caption_cache[text] = m
        m = self._caption_cache[text].copy()
        if not self.captions_on:
            m.set_opacity(0)
        return m

    def _frame(self, t: float) -> None:
        state = self.ev.state_at(t, self.fmt)
        parts = [m for r in self.ev.roots if (m := self._build(r, state)) is not None]
        cam = self.ev.camera_at(t, self.fmt)
        frame = self.camera.frame
        frame.set(width=FRAME_WIDTH[self.fmt] / cam["zoom"])
        frame.move_to(np.array([cam["x"], cam["y"], 0.0]))
        if self.caption_mode == "line":
            cap = self._caption(t)
            if cap is not None:
                # the caption line stays on the frame, whatever the camera does
                cap.scale(1 / cam["zoom"], about_point=ORIGIN).shift(frame.get_center())
                parts.append(cap)
        self.world.submobjects = parts

    def construct(self) -> None:
        self._templates: dict[tuple, Mobject] = {}
        self._caption_cache: dict[str, Mobject] = {}
        scene = self.doc["id"]
        lib = Library.load(self.episode.root)
        timing = Timing.load(self.episode, scene, self.doc, self.fmt)
        self.ev = Evaluator(self.doc, timing, lib, self.style)
        for err in self.ev.errors:
            raise ValueError(err)
        self.cues = group_words(timing.words, CAPTION_LINE_CHARS)
        self.caption_mode = (
            self.doc.get("captions", {}).get("horizontal", "line")
            if self.fmt == "horizontal"
            else "none"
        )
        duration = timing.duration or 1.0
        end = min(self.still_at, duration) if self.still_at is not None else duration

        voice = self.episode.audio_wav(scene, self.fmt)
        if voice.exists() and self.still_at is None:
            self.add_sound(str(voice), time_offset=0)
        if self.still_at is None:
            for clip in self.doc.get("audio", []):
                self.add_sound(
                    str(self.episode.root / clip["file"]),
                    time_offset=timing.resolve(clip["at"]),
                    gain=clip.get("gain"),
                )

        self.clock = 0.0
        self.world = Group()

        def tick(_m: Mobject, dt: float) -> None:
            self.clock += dt
            self._frame(self.clock)

        self._frame(0.0)
        self.add(self.world)
        self.world.add_updater(tick)
        for t in sorted({a.start for a in self.ev.actions if 0 < a.start < end}):
            wait_until(self, t)
        wait_until(self, end)
        if self.still_at is not None:
            self.world.remove_updater(tick)
            self._frame(end)


def _morph(source: Mobject, goal: Mobject, alpha: float) -> Mobject:
    from manim import ReplacementTransform

    try:
        anim = ReplacementTransform(source, goal)
        anim.begin()
        anim.interpolate(alpha)
        return anim.mobject
    except Exception:
        return goal if alpha >= 0.5 else source
