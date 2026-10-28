"""The one place that interpolates keyframes.

`Evaluator(doc, timing, lib, style).state_at(t, format)` -> {node path: properties}.
The canvas calls it every frame and JsonScene's updater calls it every frame, so both
renderers put things in the same place at the same moment. Action progress is reported as
raw linear alpha in `effects`; each renderer applies its own drawing of the effect.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from studio.anchors import Timing
from studio.model import (
    TRANSFORM_DEFAULTS,
    Library,
    Node,
    expand_scene,
    node_index,
    resolve_color,
)

APPEARING = ("create", "write", "fade_in", "grow")
DEFAULT_RUN_TIME = {
    "create": 1.0,
    "write": 1.0,
    "fade_in": "fade",
    "fade_out": "fade",
    "grow": 0.8,
    "indicate": 0.6,
    "transform": "move",
    "move_along": "move",
    "counter": 1.0,
}
COLOR_PROPS = ("fill", "stroke")
NON_ANIMATABLE = ("at", "ease", "horizontal", "vertical", "note")


# ---------------------------------------------------------------- rate functions
# Manim's, reimplemented so the canvas needs no Manim import.


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def smooth(t: float, inflection: float = 10.0) -> float:
    error = sigmoid(-inflection / 2)
    return min(max((sigmoid(inflection * (t - 0.5)) - error) / (1 - 2 * error), 0.0), 1.0)


def rush_into(t: float) -> float:
    return 2 * smooth(t / 2.0)


def rush_from(t: float) -> float:
    return 2 * smooth(t / 2.0 + 0.5) - 1


def there_and_back(t: float) -> float:
    return smooth(2 * t if t < 0.5 else 2 * (1 - t))


EASES = {
    "linear": lambda t: t,
    "smooth": smooth,
    "in": rush_into,
    "out": rush_from,
    "there_and_back": there_and_back,
}


def ease(name: str | None, t: float) -> float:
    return EASES[name or "linear"](min(max(t, 0.0), 1.0))


# ---------------------------------------------------------------- colours


def mix_hex(a: str, b: str, t: float) -> str:
    ca = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(ca, cb, strict=True))


# ---------------------------------------------------------------- compiled curves


@dataclass
class Curve:
    points: list[tuple[float, Any, str | None]]  # (time, value, ease of the segment arriving)

    def at(self, t: float, style: dict) -> Any:
        pts = self.points
        if t <= pts[0][0]:
            return pts[0][1]
        for (t0, v0, _), (t1, v1, e) in zip(pts, pts[1:], strict=False):
            if t < t1:
                a = ease(e, (t - t0) / (t1 - t0)) if t1 > t0 else 1.0
                return _lerp(v0, v1, a, style)
        return pts[-1][1]


def _lerp(a: Any, b: Any, t: float, style: dict) -> Any:
    if isinstance(a, int | float) and isinstance(b, int | float) and not isinstance(a, bool):
        return a + (b - a) * t
    if isinstance(a, str) and isinstance(b, str):
        ca, cb = resolve_color(a, style), resolve_color(b, style)
        if ca and cb and len(ca) == 7 and len(cb) == 7:
            return mix_hex(ca, cb, t)
    return a if t < 1 else b


def key_values(key: dict, fmt: str) -> dict:
    vals = {k: v for k, v in key.items() if k not in NON_ANIMATABLE}
    vals.update(key.get(fmt) or {})
    return vals


def build_curves(keys: list[tuple[float, dict]], base: dict) -> dict[str, Curve]:
    """keys: (time, values incl. ease) sorted by time."""
    curves: dict[str, list] = {}
    if not keys:
        return {}
    first_t = keys[0][0]
    for t, vals in keys:
        e = vals.get("ease")
        for prop, v in vals.items():
            if prop == "ease":
                continue
            pts = curves.setdefault(prop, [])
            if not pts and t > first_t:
                pts.append((first_t, base.get(prop, v), None))
            pts.append((t, v, e))
    return {p: Curve(pts) for p, pts in curves.items()}


@dataclass
class CompiledAction:
    action: dict
    target: str
    start: float
    end: float

    def alpha(self, t: float) -> float:
        if self.end <= self.start:
            return 1.0 if t >= self.start else 0.0
        return min(max((t - self.start) / (self.end - self.start), 0.0), 1.0)


@dataclass
class Evaluator:
    doc: dict
    timing: Timing
    lib: Library
    style: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.roots: list[Node] = expand_scene(self.doc, self.lib)
        self.nodes: dict[str, Node] = node_index(self.roots)
        self.parent: dict[str, str | None] = {}
        for r in self.roots:
            self._parents(r, None)
        self.key_times: dict[str, list[float]] = {}
        self.track_keys: dict[str, list[tuple[float, dict]]] = {}
        for track in self.doc.get("tracks", []):
            timed = []
            for key in track.get("keys", []):
                try:
                    timed.append((self.timing.resolve(key["at"]), key))
                except ValueError as e:
                    self.errors.append(f"track {track['target']}: {e}")
            timed.sort(key=lambda tk: tk[0])
            self.track_keys.setdefault(track["target"], []).extend(timed)
            self.key_times[track["target"]] = [t for t, _ in timed]
        self.actions: list[CompiledAction] = []
        for action in self.doc.get("actions", []):
            try:
                start = self.timing.resolve(action["at"])
                rt = action.get("run_time", DEFAULT_RUN_TIME.get(action["do"], 1.0))
                if isinstance(rt, str) and rt != "beat":
                    rt = self.style.get("durations", {}).get(rt, 1.0)
                run = self.timing.run_time({**action, "run_time": rt})
                self.actions.append(CompiledAction(action, action["target"], start, start + run))
            except ValueError as e:
                self.errors.append(f"action {action.get('do')} {action.get('target')}: {e}")
        self.actions.sort(key=lambda a: a.start)
        self.appear: dict[str, float] = {}
        self.vanish: dict[str, float] = {}
        for path in self.nodes:
            self.appear[path] = self._appear_time(path)
        for a in self.actions:
            if a.action["do"] in ("fade_out", "transform"):
                self.vanish[a.target] = min(self.vanish.get(a.target, math.inf), a.end)
            if a.action["do"] == "transform" and a.action.get("into"):
                into = a.action["into"]
                self.appear[into] = min(self.appear.get(into, math.inf), a.start)
        self._curves: dict[str, dict[str, dict[str, Curve]]] = {}
        cam = []
        for key in self.doc.get("camera", {}).get("keys", []):
            try:
                cam.append((self.timing.resolve(key["at"]), key))
            except ValueError as e:
                self.errors.append(f"camera: {e}")
        self.camera_keys = sorted(cam, key=lambda tk: tk[0])

    def _parents(self, node: Node, parent: str | None) -> None:
        self.parent[node.path] = parent
        for c in node.children:
            self._parents(c, node.path)

    def _appear_time(self, path: str) -> float:
        times = []
        # keys decide when a top-level element appears; a part comes with its element
        if "." not in path and self.key_times.get(path):
            times.append(self.key_times[path][0])
        for a in self.actions:
            if a.target == path and a.action["do"] in APPEARING:
                times.append(a.start)
        transformed_into = any(a.action.get("into") == path for a in self.actions)
        if not times and not transformed_into:
            return 0.0
        return min(times) if times else math.inf

    @property
    def duration(self) -> float:
        return self.timing.duration

    def curves(self, path: str, fmt: str) -> dict[str, Curve]:
        per = self._curves.setdefault(path, {})
        if fmt not in per:
            keys = [
                (t, {**key_values(k, fmt), "ease": k.get("ease")})
                for t, k in self.track_keys.get(path, [])
            ]
            per[fmt] = build_curves(keys, self.nodes[path].props)
        return per[fmt]

    # ------------------------------------------------------------ the state

    def state_at(self, t: float, fmt: str = "horizontal") -> dict[str, dict[str, Any]]:
        state: dict[str, dict[str, Any]] = {}
        for path, node in self.nodes.items():
            props = dict(node.props)
            for prop, curve in self.curves(path, fmt).items():
                props[prop] = curve.at(t, self.style)
            props["visible"] = self.appear.get(path, 0.0) <= t + 1e-9 and t < self.vanish.get(
                path, math.inf
            )
            props["effects"] = []
            state[path] = props
        # before it starts, only a target's earliest counter shows its `from`
        first: dict[str, CompiledAction] = {}
        for a in self.actions:
            if a.action["do"] == "counter" and (
                a.target not in first or a.start < first[a.target].start
            ):
                first[a.target] = a
        for a in self.actions:
            if t < a.start - 1e-9 and first.get(a.target) is not a:
                continue
            self._apply_action(state, a, t, fmt)
        return state

    def _apply_action(self, state: dict, a: CompiledAction, t: float, fmt: str) -> None:
        do, p = a.action["do"], a.alpha(t)
        target = state.get(a.target)
        if target is None:
            return
        if do == "counter":
            lo, hi = float(a.action.get("from", 0)), float(a.action.get("to", 1))
            d = int(a.action.get("decimals", 1))
            value = lo + (hi - lo) * smooth(p) if t >= a.start else lo
            target["text"] = f"{value:.{d}f}{a.action.get('suffix', '')}"
            return
        active = p < 1.0
        if do in APPEARING + ("indicate", "fade_out") and active:
            target["effects"].append((do, p))
        elif do == "transform":
            into = state.get(a.action.get("into", ""))
            if active:
                target["effects"].append(("transform_out", p))
                if into is not None:
                    into["effects"].append(("transform_in", p))
        elif do == "move_along":
            next_key = next((k for k in self.key_times.get(a.target, []) if k > a.end), math.inf)
            if t < next_key:
                pts = self.path_points(state, a.action.get("path", ""))
                if pts:
                    x, y = point_along(pts, smooth(p))
                    px, py = self._to_local(state, a.target, x, y)
                    target["x"], target["y"] = px, py

    # ------------------------------------------------------------ world transforms

    def chain(self, path: str) -> list[str]:
        out = []
        cur: str | None = path
        while cur is not None:
            out.append(cur)
            cur = self.parent.get(cur)
        return out[::-1]

    def world(self, state: dict, path: str) -> tuple[float, float, float, float, float]:
        """(x, y, scale, rotation in degrees, opacity) of a node in frame coordinates."""
        x = y = rot = 0.0
        scale = opacity = 1.0
        for p in self.chain(path):
            s = state[p]
            lx, ly = s["x"] * scale, s["y"] * scale
            r = math.radians(rot)
            x += lx * math.cos(r) - ly * math.sin(r)
            y += lx * math.sin(r) + ly * math.cos(r)
            scale *= s["scale"]
            rot += s["rotation"]
            opacity *= s["opacity"]
        return x, y, scale, rot, opacity

    def visible(self, state: dict, path: str) -> bool:
        return all(state[p]["visible"] for p in self.chain(path))

    def _to_local(self, state: dict, path: str, x: float, y: float) -> tuple[float, float]:
        parent = self.parent.get(path)
        if parent is None:
            return x, y
        px, py, ps, pr, _ = self.world(state, parent)
        dx, dy = (x - px) / ps, (y - py) / ps
        r = math.radians(-pr)
        return dx * math.cos(r) - dy * math.sin(r), dx * math.sin(r) + dy * math.cos(r)

    def path_points(self, state: dict, path: str) -> list[tuple[float, float]]:
        node = self.nodes.get(path)
        if node is None:
            return []
        props = state[path]
        if node.kind in ("path", "polygon"):
            local = props["points"]
        elif node.kind in ("line", "arrow"):
            local = [props["start"], props["end"]]
        else:
            return []
        wx, wy, ws, wr, _ = self.world(state, path)
        r = math.radians(wr)
        return [
            (
                wx + ws * (px * math.cos(r) - py * math.sin(r)),
                wy + ws * (px * math.sin(r) + py * math.cos(r)),
            )
            for px, py in local
        ]

    def camera_at(self, t: float, fmt: str = "horizontal") -> dict[str, float]:
        base = {"x": 0.0, "y": 0.0, "zoom": 1.0}
        keys = [(tk, {**key_values(k, fmt), "ease": k.get("ease")}) for tk, k in self.camera_keys]
        out = dict(base)
        for prop, curve in build_curves(keys, base).items():
            if prop in base:
                out[prop] = float(curve.at(t, self.style))
        return out


def point_along(points: list[tuple[float, float]], p: float) -> tuple[float, float]:
    segs = [math.dist(a, b) for a, b in zip(points, points[1:], strict=False)]
    total = sum(segs)
    if total == 0:
        return points[0]
    d = p * total
    for (a, b), s in zip(zip(points, points[1:], strict=False), segs, strict=True):
        if d <= s or s == segs[-1] and b == points[-1]:
            f = d / s if s else 0.0
            return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
        d -= s
    return points[-1]


def state_at(
    doc: dict, t: float, fmt: str, timing: Timing, lib: Library, style: dict | None = None
) -> dict:
    return Evaluator(doc, timing, lib, style or {}).state_at(t, fmt)


__all__ = ["TRANSFORM_DEFAULTS", "Evaluator", "state_at", "ease", "smooth", "point_along"]
