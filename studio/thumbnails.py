"""`studio-thumbnail <episode> [name ...]`: thumbnails/<name>.json → media/thumbnails/<name>.png
(1280x720, YouTube) and, for a thumbnail laid out for 9:16 too, <name>_vertical.png
(1080x1920, shorts). Exact Manim stills of frame 0, with the episode's elements and style."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from studio.episode import Episode, is_thumbnail
from studio.model import load_scene
from studio.render import Job, _run_manim

SIZES = {"horizontal": (1280, 720), "vertical": (1080, 1920)}
MAX_BYTES = 2 * 1024 * 1024  # YouTube's thumbnail limit


def formats(ep: Episode, thumb: str) -> list[str]:
    doc = load_scene(ep.scene_path(thumb))
    return [f for f in ("horizontal", "vertical") if f in doc.get("formats", ["horizontal"])]


def render_thumbnail(ep: Episode, thumb: str, fmt: str = "horizontal") -> Path:
    """Render one thumbnail in one format; returns the PNG."""
    w, h = SIZES[fmt]
    log = ep.media / "logs" / f"thumbnail_{thumb}_{fmt}.log"
    out = _run_manim(
        ep,
        Job(thumb, fmt, captions=False),
        "h",
        log,
        still_at=0.0,
        extra_env={"PIXELS": f"{w}x{h}"},
    )
    dest = ep.thumbnail_png(thumb, fmt)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(out, dest)
    return dest


def render_all(ep: Episode, thumb: str) -> list[Path]:
    return [render_thumbnail(ep, thumb, fmt) for fmt in formats(ep, thumb)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="studio-thumbnail", description=__doc__)
    ap.add_argument("episode")
    ap.add_argument("names", nargs="*", help="thumbnail names (default: all)")
    args = ap.parse_args(argv)
    ep = Episode(args.episode)
    names = args.names or ep.thumbnails()
    bad = [n for n in names if not is_thumbnail(n) or not ep.scene_path(n).exists()]
    if bad:
        print(f"no such thumbnail: {', '.join(bad)}", file=sys.stderr)
        return 2
    if not names:
        print("no thumbnails in thumbnails/", file=sys.stderr)
        return 1
    for name in names:
        for path in render_all(ep, name):
            print(path)
            if path.stat().st_size > MAX_BYTES:
                print(f"warning: {path.name} is over 2 MB (YouTube's limit)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
