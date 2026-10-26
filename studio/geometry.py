"""Approximate extents of primitives in Manim units, shared by the canvas and check.py."""

from __future__ import annotations

import math
from typing import Any

# Manim's Text at font_size 48 has a cap height of ~0.485 units: one em is ~0.67 units.
EM_PER_SIZE = 0.67 / 48
CHAR_WIDTH = {"text": 0.49, "mono": 0.6}  # in ems, average


def text_em(size: float) -> float:
    return size * EM_PER_SIZE


def text_size(kind: str, props: dict) -> tuple[float, float]:
    lines = str(props.get("text", "")).split("\n")
    em = text_em(float(props.get("size", 36)))
    width = max((len(line) for line in lines), default=0) * em * CHAR_WIDTH.get(kind, 0.5)
    return width, em * 1.2 * len(lines)


def local_box(kind: str, props: dict[str, Any]) -> tuple[float, float, float, float] | None:
    """(xmin, ymin, xmax, ymax) in the node's own coordinates, before its transform."""
    if kind == "rect":
        w, h = props["width"], props["height"]
        return -w / 2, -h / 2, w / 2, h / 2
    if kind in ("circle", "dot"):
        r = props["radius"]
        return -r, -r, r, r
    if kind in ("line", "arrow"):
        (x0, y0), (x1, y1) = props["start"], props["end"]
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
    if kind in ("polygon", "path"):
        xs = [p[0] for p in props["points"]]
        ys = [p[1] for p in props["points"]]
        return min(xs), min(ys), max(xs), max(ys)
    if kind in ("text", "mono"):
        w, h = text_size(kind, props)
        return -w / 2, -h / 2, w / 2, h / 2
    if kind in ("image", "svg"):
        h = props["height"]
        return -h / 2, -h / 2, h / 2, h / 2  # aspect unknown without the file
    return None


def transform_box(
    box: tuple[float, float, float, float], x: float, y: float, scale: float, rotation: float
) -> tuple[float, float, float, float]:
    r = math.radians(rotation)
    corners = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]
    pts = [
        (
            x + scale * (cx * math.cos(r) - cy * math.sin(r)),
            y + scale * (cx * math.sin(r) + cy * math.cos(r)),
        )
        for cx, cy in corners
    ]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def union(
    boxes: list[tuple[float, float, float, float]],
) -> tuple[float, float, float, float] | None:
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def inside(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float], tol: float = 1e-6
) -> bool:
    return a[0] >= b[0] - tol and a[1] >= b[1] - tol and a[2] <= b[2] + tol and a[3] <= b[3] + tol
