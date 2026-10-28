"""Scene and element documents: load, validate, save with stable formatting, expand
library elements into trees of primitives."""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import jsonschema
from referencing import Registry, Resource

from studio.episode import atomic_write, dump_json

PACKAGE = Path(__file__).resolve().parent
SCHEMA_DIR = PACKAGE / "schema"
LIBRARY_DIR = PACKAGE / "library"

TRANSFORM = ("x", "y", "scale", "rotation", "opacity")
TRANSFORM_DEFAULTS = {"x": 0.0, "y": 0.0, "scale": 1.0, "rotation": 0.0, "opacity": 1.0}
FORMATS = ("horizontal", "vertical")
FRAME_HEIGHT = 8.0
FRAME_WIDTH = {"horizontal": 14.222, "vertical": 4.5}

# The fixed prop list of each primitive, with defaults. Colours are hex or style names.
PRIMITIVES: dict[str, dict[str, Any]] = {
    "rect": {
        "width": 2.0,
        "height": 1.0,
        "corner": 0.0,
        "fill": None,
        "fill_opacity": 1.0,
        "stroke": "text",
        "stroke_width": None,
    },
    "circle": {
        "radius": 0.5,
        "fill": None,
        "fill_opacity": 1.0,
        "stroke": "text",
        "stroke_width": None,
    },
    "dot": {"radius": 0.08, "fill": "text"},
    "line": {
        "start": [-1.0, 0.0],
        "end": [1.0, 0.0],
        "stroke": "text",
        "stroke_width": None,
        "dashed": False,
        "draw_from": 0.0,
        "draw_to": 1.0,
    },
    "arrow": {
        "start": [-1.0, 0.0],
        "end": [1.0, 0.0],
        "stroke": "text",
        "stroke_width": 6,
        "tip": 0.3,
        "draw_from": 0.0,
        "draw_to": 1.0,
    },
    "polygon": {
        "points": [[-0.5, -0.5], [0.5, -0.5], [0.0, 0.5]],
        "fill": None,
        "fill_opacity": 1.0,
        "stroke": "text",
        "stroke_width": None,
    },
    "path": {
        "points": [[-1.0, 0.0], [1.0, 0.0]],
        "closed": False,
        "dashed": False,
        "smooth": False,
        "corner": 0.0,
        "tip": 0.0,
        "draw_from": 0.0,
        "draw_to": 1.0,
        "stroke": "text",
        "stroke_width": None,
    },
    "text": {"text": "Text", "size": 36, "fill": "text", "weight": "normal"},
    "mono": {"text": "0.0", "size": 36, "fill": "text", "weight": "normal"},
    "image": {"file": "", "height": 2.0, "width": 0.0, "focus": 0.5},
    "svg": {"file": "", "height": 2.0, "fill": None},
    "group": {},
}

SCENE_KEY_ORDER = [
    "id",
    "formats",
    "duration",
    "elements",
    "tracks",
    "actions",
    "camera",
    "audio",
    "captions",
    "note",
]
INSTANCE_KEY_ORDER = ["id", "use", "props", "repeat", "spread", "children", "offscreen", "note"]
KEY_ORDER = [
    "at",
    "x",
    "y",
    "scale",
    "rotation",
    "opacity",
    "fill",
    "stroke",
    "stroke_width",
    "ease",
    "horizontal",
    "vertical",
    "note",
]
ACTION_KEY_ORDER = [
    "at",
    "do",
    "target",
    "run_time",
    "into",
    "path",
    "from",
    "to",
    "decimals",
    "suffix",
    "note",
]
ELEMENT_KEY_ORDER = ["id", "description", "params", "children", "note"]
ANCHOR_KEY_ORDER = ["seconds", "word", "beat", "phrase", "edge", "after_beat", "offset"]


class ModelError(ValueError):
    pass


# ---------------------------------------------------------------- schemas


@cache
def _schemas() -> tuple[dict, dict, Registry]:
    scene = json.loads((SCHEMA_DIR / "scene.schema.json").read_text())
    element = json.loads((SCHEMA_DIR / "element.schema.json").read_text())
    registry: Registry = Registry().with_resources(
        [
            ("scene.schema.json", Resource.from_contents(scene)),
            ("element.schema.json", Resource.from_contents(element)),
        ]
    )
    return scene, element, registry


def schema_errors(doc: dict, kind: str = "scene") -> list[str]:
    scene, element, registry = _schemas()
    schema = scene if kind == "scene" else element
    validator = jsonschema.Draft202012Validator(schema, registry=registry)
    out = []
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "(root)"
        out.append(f"{where}: {err.message}")
    return out


# ---------------------------------------------------------------- stable formatting


def _ordered(d: dict, order: list[str]) -> dict:
    out = {k: d[k] for k in order if k in d}
    out.update({k: v for k, v in d.items() if k not in out})
    return out


def _order_instance(inst: dict) -> dict:
    inst = _ordered(inst, INSTANCE_KEY_ORDER)
    if "children" in inst:
        inst["children"] = [_order_instance(c) for c in inst["children"]]
    return inst


def _order_key(key: dict) -> dict:
    key = _ordered(key, KEY_ORDER)
    key["at"] = _ordered(key["at"], ANCHOR_KEY_ORDER)
    return key


def order_scene(doc: dict) -> dict:
    doc = _ordered(doc, SCENE_KEY_ORDER)
    doc["elements"] = [_order_instance(e) for e in doc.get("elements", [])]
    if "tracks" in doc:
        doc["tracks"] = [
            {"target": t["target"], "keys": [_order_key(k) for k in t.get("keys", [])]}
            for t in doc["tracks"]
        ]
    if "actions" in doc:
        doc["actions"] = [_order_key(_ordered(a, ACTION_KEY_ORDER)) for a in doc["actions"]]
    if "camera" in doc:
        doc["camera"] = {"keys": [_order_key(k) for k in doc["camera"].get("keys", [])]}
    if "audio" in doc:
        doc["audio"] = [
            _order_key(_ordered(a, ["file", "at", "gain", "note"])) for a in doc["audio"]
        ]
    return doc


def scene_text(doc: dict) -> str:
    return dump_json(order_scene(doc))


def element_text(doc: dict) -> str:
    doc = _ordered(doc, ELEMENT_KEY_ORDER)
    doc["children"] = [_order_instance(c) for c in doc.get("children", [])]
    return dump_json(doc)


def load_scene(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_scene(path: Path | str, doc: dict) -> None:
    atomic_write(path, scene_text(doc))


def new_scene(scene_id: str) -> dict:
    return {
        "id": scene_id,
        "formats": ["horizontal"],
        "duration": None,
        "elements": [],
        "tracks": [],
        "actions": [],
        "camera": {"keys": []},
        "audio": [],
        "captions": {"horizontal": "line", "vertical": "karaoke"},
        "note": "",
    }


def new_thumbnail(thumb_id: str) -> dict:
    """A blank thumbnail: a one-frame document with no captions."""
    return {
        **new_scene(thumb_id),
        "duration": 1,
        "captions": {"horizontal": "none", "vertical": "none"},
    }


# ---------------------------------------------------------------- style


def resolve_color(value: Any, style: dict) -> str | None:
    """Hex or a name from style.json (`colors`, or `text` / `background`)."""
    if value is None:
        return None
    value = str(value)
    if value.startswith("#"):
        return value
    if value in style.get("colors", {}):
        return style["colors"][value]
    if value in ("text", "background") and value in style:
        return style[value]
    named = {
        "white": "#FFFFFF",
        "black": "#000000",
        "red": "#FC6255",
        "yellow": "#FFFF00",
        "blue": "#58C4DD",
        "green": "#83C167",
        "gray": "#888888",
        "grey": "#888888",
    }
    if value.lower() in named:
        return named[value.lower()]
    raise ModelError(f"unknown colour {value!r}")


def stroke_width(value: Any, style: dict) -> float:
    return float(value if value is not None else style.get("sizes", {}).get("stroke", 3))


# ---------------------------------------------------------------- elements


@dataclass
class Library:
    """Element definitions: the built-in library, overridden by the episode's elements/."""

    elements: dict[str, dict] = field(default_factory=dict)
    origin: dict[str, str] = field(default_factory=dict)  # id -> "library" | "episode"

    @classmethod
    def load(cls, episode_root: Path | str | None = None) -> Library:
        lib = cls()
        for p in sorted(LIBRARY_DIR.glob("*.json")):
            doc = json.loads(p.read_text(encoding="utf-8"))
            lib.elements[doc["id"]] = doc
            lib.origin[doc["id"]] = "library"
        if episode_root is not None:
            for p in sorted((Path(episode_root) / "elements").glob("*.json")):
                doc = json.loads(p.read_text(encoding="utf-8"))
                lib.elements[doc["id"]] = doc
                lib.origin[doc["id"]] = "episode"
        return lib

    def __contains__(self, name: str) -> bool:
        return name in self.elements

    def get(self, name: str) -> dict:
        return self.elements[name]


PARAM_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")


def substitute(value: Any, params: dict[str, Any]) -> Any:
    """Replace `$name` (a whole string) with the parameter's value, recursively."""
    if isinstance(value, str):
        m = PARAM_RE.match(value)
        if m:
            if m.group(1) not in params:
                raise ModelError(f"unknown parameter {value}")
            return params[m.group(1)]
        return value
    if isinstance(value, list):
        return [substitute(v, params) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, params) for k, v in value.items()}
    return value


def _spread(inst: dict, i: int, n: int) -> dict:
    props = dict(inst.get("props", {}))
    for axis, (a, b) in (inst.get("spread") or {}).items():
        props[axis] = a if n == 1 else a + (b - a) * i / (n - 1)
    return props


@dataclass
class Node:
    """An expanded element: a primitive, or a group of nodes, with a local transform."""

    path: str
    kind: str  # primitive name
    props: dict[str, Any]
    children: list[Node] = field(default_factory=list)
    use: str = ""

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


def expand(inst: dict, lib: Library, prefix: str = "", depth: int = 0) -> list[Node]:
    """Instance -> nodes (a list because of `repeat`). Library elements become groups whose
    children are expanded with the element's parameters substituted."""
    if depth > 16:
        raise ModelError("element nesting too deep (a cycle?)")
    path = f"{prefix}{inst['id']}"
    use = inst["use"]
    count = inst.get("repeat", 1)
    if not isinstance(count, int):
        raise ModelError(f"{path}: repeat must be an int after substitution, got {count!r}")
    nodes: list[Node] = []
    for i in range(count):
        p = path if count == 1 else f"{path}{i}"
        props = _spread(inst, i, count)
        if use in PRIMITIVES:
            full = {**TRANSFORM_DEFAULTS, **PRIMITIVES[use], **props}
            node = Node(p, use, full, use=use)
            for child in inst.get("children", []) if use == "group" else []:
                node.children += expand(child, lib, p + ".", depth + 1)
        elif use in lib:
            el = lib.get(use)
            params = {k: spec.get("default") for k, spec in el.get("params", {}).items()}
            params.update({k: v for k, v in props.items() if k in params})
            transform = {k: v for k, v in props.items() if k in TRANSFORM}
            node = Node(p, "group", {**TRANSFORM_DEFAULTS, **transform}, use=use)
            for child in el.get("children", []):
                node.children += expand(substitute(child, params), lib, p + ".", depth + 1)
            for child in inst.get("children", []):
                node.children += expand(child, lib, p + ".", depth + 1)
        else:
            raise ModelError(f"{path}: unknown element {use!r}")
        nodes.append(node)
    return nodes


def expand_scene(doc: dict, lib: Library) -> list[Node]:
    out: list[Node] = []
    for inst in doc.get("elements", []):
        out += expand(inst, lib)
    return out


def node_index(roots: list[Node]) -> dict[str, Node]:
    return {n.path: n for r in roots for n in r.walk()}


def element_from_instances(element_id: str, instances: list[dict]) -> dict:
    """'Make element from selection': the instances become children, centred on their mean."""
    insts = copy.deepcopy(instances)
    xs = [i.get("props", {}).get("x", 0.0) for i in insts]
    ys = [i.get("props", {}).get("y", 0.0) for i in insts]
    cx = sum(xs) / len(xs) if xs else 0.0
    cy = sum(ys) / len(ys) if ys else 0.0
    for i in insts:
        props = i.setdefault("props", {})
        props["x"] = round(props.get("x", 0.0) - cx, 3)
        props["y"] = round(props.get("y", 0.0) - cy, 3)
    return {"id": element_id, "params": {}, "children": insts, "note": ""}
