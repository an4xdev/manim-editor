"""The editor's operations on a scene document and its beats, without Qt: the app's Session
wraps each in an undoable, autosaved edit, and the MCP server applies them to the files.
Each function changes `doc` in place."""

from __future__ import annotations

from typing import Any

from studio.anchors import Timing
from studio.episode import StalePinError
from studio.model import element_from_instances

KEY_TOLERANCE = 1 / 30


def _when(timing: Timing, at: dict) -> float | None:
    try:
        return timing.resolve(at)
    except (ValueError, StalePinError):
        return None


def _merge(obj: dict, values: dict[str, Any]) -> None:
    """Set each value; None removes the field."""
    for k, v in values.items():
        if v is None:
            obj.pop(k, None)
        else:
            obj[k] = v


# ---------------------------------------------------------------- elements


def unique_id(doc: dict, base: str) -> str:
    ids = {e["id"] for e in doc.get("elements", [])}
    new_id, n = base, 2
    while new_id in ids:
        new_id, n = f"{base}{n}", n + 1
    return new_id


def instance(doc: dict, element_id: str) -> dict | None:
    """The top-level instance an element path belongs to."""
    root = element_id.split(".")[0]
    return next((e for e in doc.get("elements", []) if e["id"] == root), None)


def add_instance(
    doc: dict, use: str, element_id: str | None = None, props: dict | None = None
) -> str:
    new_id = unique_id(doc, element_id or use)
    doc.setdefault("elements", []).append({"id": new_id, "use": use, "props": props or {}})
    return new_id


def delete_instance(doc: dict, element_id: str) -> None:
    """An element with its tracks (its parts' too) and its actions."""
    doc["elements"] = [e for e in doc.get("elements", []) if e["id"] != element_id]
    doc["tracks"] = [
        t
        for t in doc.get("tracks", [])
        if t["target"] != element_id and not t["target"].startswith(element_id + ".")
    ]
    doc["actions"] = [a for a in doc.get("actions", []) if a["target"] != element_id]


def make_element(doc: dict, element_id: str, ids: list[str]) -> dict:
    """'Make element from selection': returns the new element and puts one instance of it,
    at the instances' mean, where the first of them was."""
    insts = [i for i in doc.get("elements", []) if i["id"] in ids]
    if not insts:
        raise ValueError("no such elements in the scene")
    element = element_from_instances(element_id, insts)
    cx = sum(i.get("props", {}).get("x", 0.0) for i in insts) / len(insts)
    cy = sum(i.get("props", {}).get("y", 0.0) for i in insts) / len(insts)
    first = doc["elements"].index(insts[0])
    doc["elements"] = [e for e in doc["elements"] if e["id"] not in ids]
    doc["elements"].insert(
        first,
        {"id": element_id, "use": element_id, "props": {"x": round(cx, 3), "y": round(cy, 3)}},
    )
    return element


# ---------------------------------------------------------------- keys


def track(doc: dict, target: str, create: bool = False) -> dict | None:
    for t in doc.setdefault("tracks", []):
        if t["target"] == target:
            return t
    if create:
        t = {"target": target, "keys": []}
        doc["tracks"].append(t)
        return t
    return None


def key_index_at(doc: dict, timing: Timing, target: str, t: float) -> int | None:
    tr = track(doc, target)
    if not tr:
        return None
    for i, key in enumerate(tr["keys"]):
        when = _when(timing, key["at"])
        if when is not None and abs(when - t) <= KEY_TOLERANCE:
            return i
    return None


def set_values(
    doc: dict,
    timing: Timing,
    target: str,
    t: float,
    values: dict[str, Any],
    fmt: str = "horizontal",
) -> int:
    """Change the key at t, or add one anchored to the word under t. In 9:16 the values go
    into the key's `vertical` override; None removes a value. Returns the key's index."""
    tr = track(doc, target, create=True)
    assert tr is not None
    i = key_index_at(doc, timing, target, t)
    if i is None:
        key: dict[str, Any] = {"at": timing.anchor_for_time(t)}
        tr["keys"].append(key)
        tr["keys"].sort(key=lambda k: _when(timing, k["at"]) or 0.0)
        i = tr["keys"].index(key)
    key = tr["keys"][i]
    rounded = {k: round(v, 3) if isinstance(v, float) else v for k, v in values.items()}
    _merge(key.setdefault("vertical", {}) if fmt == "vertical" else key, rounded)
    return i


def delete_key(doc: dict, target: str, index: int) -> None:
    tr = track(doc, target)
    if tr:
        del tr["keys"][index]
        if not tr["keys"]:
            doc["tracks"].remove(tr)


# ---------------------------------------------------------------- actions, sounds, camera


def add_action(doc: dict, timing: Timing, do: str, target: str, t: float, **extra: Any) -> int:
    action = {"at": timing.anchor_for_time(t), "do": do, "target": target, **extra}
    doc.setdefault("actions", []).append(action)
    return len(doc["actions"]) - 1


def add_clip(doc: dict, timing: Timing, file: str, t: float, gain: float = 0.0) -> int:
    doc.setdefault("audio", []).append(
        {"file": file, "at": timing.anchor_for_time(t), "gain": gain}
    )
    return len(doc["audio"]) - 1


def set_camera(
    doc: dict, timing: Timing, t: float, values: dict[str, Any], fmt: str = "horizontal"
) -> int:
    """Change the camera key at t, or add one. Returns its index."""
    keys = doc.setdefault("camera", {}).setdefault("keys", [])
    near = [
        i for i, k in enumerate(keys) if abs((_when(timing, k["at"]) or -1e9) - t) <= KEY_TOLERANCE
    ]
    if near:
        i = near[0]
    else:
        keys.append({"at": timing.anchor_for_time(t)})
        i = len(keys) - 1
    key = keys[i]
    if fmt == "vertical":
        key.setdefault("vertical", {}).update(values)
    else:
        key.update(values)
    return i


ITEMS = {"action": "actions", "sound": "audio", "camera_key": "camera"}


def items(doc: dict, kind: str) -> list[dict]:
    """The actions, sounds or camera keys of a document."""
    if kind not in ITEMS:
        raise ValueError(f"kind is one of {', '.join(ITEMS)}")
    if kind == "camera_key":
        return doc.setdefault("camera", {}).setdefault("keys", [])
    return doc.setdefault(ITEMS[kind], [])


def update_item(doc: dict, kind: str, index: int, fields: dict[str, Any]) -> dict:
    item = items(doc, kind)[index]
    _merge(item, fields)
    return item


def delete_item(doc: dict, kind: str, index: int) -> None:
    del items(doc, kind)[index]


def update_props(inst: dict, props: dict[str, Any]) -> None:
    _merge(inst.setdefault("props", {}), props)


# ---------------------------------------------------------------- beats


def add_beat(beats: list[str], text: str, after: int | None = None) -> tuple[list[str], list]:
    """(new beats, order) with `text` after beat `after` (at the end when None)."""
    n = len(beats) if after is None else after
    order: list[int | None] = list(range(1, len(beats) + 1))
    order.insert(n, None)
    out = list(beats)
    out.insert(n, text)
    return out, order


def delete_beat(beats: list[str], n: int) -> tuple[list[str], list]:
    order: list[int | None] = [i for i in range(1, len(beats) + 1) if i != n]
    return [b for i, b in enumerate(beats, 1) if i != n], order


def move_beat(beats: list[str], n: int, delta: int) -> tuple[list[str], list] | None:
    """None when the beat would leave the list."""
    m = n + delta
    if not 1 <= m <= len(beats):
        return None
    order: list[int | None] = list(range(1, len(beats) + 1))
    order[n - 1], order[m - 1] = order[m - 1], order[n - 1]
    out = list(beats)
    out[n - 1], out[m - 1] = out[m - 1], out[n - 1]
    return out, order


def reword_beat(beats: list[str], n: int, text: str) -> tuple[list[str], list]:
    out = list(beats)
    out[n - 1] = text
    return out, list(range(1, len(out) + 1))


def nudged(pin: dict, edge: str, delta: int, n_words: int) -> tuple[int, int] | None:
    """A pin's words moved by delta at its start, end or both; None when it would not fit."""
    if pin.get("from") is None:
        return None
    a, b = pin["from"], pin["to"]
    if edge == "start":
        a += delta
    elif edge == "end":
        b += delta
    else:
        a, b = a + delta, b + delta
    return (a, b) if 0 <= a <= b < n_words else None
