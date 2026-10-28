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
    if kind == "image" and props.get("width"):
        w, h = props["width"], props["height"]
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


TIP_WIDTH = 0.9  # a tip's width as a fraction of its length


def polyline(
    points: list, corner: float = 0.0, tip: float = 0.0, closed: bool = False
) -> tuple[list[tuple], list[tuple[float, float]] | None]:
    """A polyline with joins rounded to `corner` and, when `tip` > 0, a filled tip of that length
    at the end, shared by both renderers. Returns the drawing ops (("move", p), ("line", p),
    ("quad", control, p)) and the tip's triangle (or None); the line stops at the tip's base."""
    pts = [(float(p[0]), float(p[1])) for p in points]
    if closed and pts:
        pts.append(pts[0])
    if len(pts) < 2:
        return [("move", pts[0])] if pts else [], None
    triangle = None
    if tip > 0 and not closed:
        (x0, y0), (x1, y1) = pts[-2], pts[-1]
        d = math.hypot(x1 - x0, y1 - y0)
        if d > 1e-9:
            ux, uy = (x1 - x0) / d, (y1 - y0) / d
            length = min(tip, d)
            bx, by = x1 - ux * length, y1 - uy * length
            half = length * TIP_WIDTH / 2
            triangle = [
                (x1, y1),
                (bx - uy * half, by + ux * half),
                (bx + uy * half, by - ux * half),
            ]
            # a hair into the tip so the round cap does not poke past it nor leave a gap
            pts[-1] = (bx + ux * length * 0.1, by + uy * length * 0.1)
    ops: list[tuple] = [("move", pts[0])]
    for i in range(1, len(pts) - 1):
        (ax, ay), (vx, vy), (cx, cy) = pts[i - 1], pts[i], pts[i + 1]
        d0, d1 = math.hypot(vx - ax, vy - ay), math.hypot(cx - vx, cy - vy)
        r = min(corner, d0 / 2, d1 / 2)
        if r <= 1e-9:
            ops.append(("line", (vx, vy)))
            continue
        ops.append(("line", (vx + (ax - vx) * r / d0, vy + (ay - vy) * r / d0)))
        ops.append(("quad", (vx, vy), (vx + (cx - vx) * r / d1, vy + (cy - vy) * r / d1)))
    ops.append(("line", pts[-1]))
    return ops, triangle


def cover_crop(
    width: int, height: int, aspect: float, focus: float = 0.5
) -> tuple[int, int, int, int]:
    """(left, top, w, h) of the largest `aspect` (w / h) window of a width × height picture:
    centred across, and down the picture with its middle at `focus` (0 top, 1 bottom)."""
    if width / height > aspect:
        w = round(height * aspect)
        return (width - w) // 2, 0, w, height
    h = round(width / aspect)
    top = round(height * focus - h / 2)
    return 0, max(0, min(height - h, top)), width, h


def trimmed(props: dict) -> tuple[float, float] | None:
    """The drawn part of a line or path as fractions of its length, or None when it is whole."""
    a = max(0.0, min(1.0, float(props.get("draw_from", 0.0))))
    b = max(a, min(1.0, float(props.get("draw_to", 1.0))))
    return None if a <= 0 and b >= 1 else (a, b)
