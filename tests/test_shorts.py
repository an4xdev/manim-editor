import numpy as np
import pytest

from studio.shorts import (
    PICTURE_TOP,
    Window,
    ass,
    ass_color,
    beat_windows,
    drawn_box,
    glide_expr,
    safe_zones,
    window_for,
)

from .conftest import words


def frames_with_box(n, x0, y0, x1, y1):
    f = np.full((n, 180, 320), 14, dtype=np.uint8)
    f[:, y0:y1, x0:x1] = 200
    return f


def test_drawn_box_uses_median_threshold():
    f = frames_with_box(3, 32, 18, 96, 72)
    assert drawn_box(f) == pytest.approx((0.1, 0.1, 0.3, 0.4))
    assert drawn_box(np.full((2, 180, 320), 30, dtype=np.uint8)) is None


def test_window_limits():
    w, h = 1920, 1080
    small = window_for((0.1, 0.1, 0.12, 0.12), w, h)
    assert small.side == pytest.approx(w * 9 / 16)  # never smaller than 9/16 of the width
    assert small.cx == pytest.approx(small.side / 2)  # kept inside the frame
    wide = window_for((0.0, 0.4, 1.0, 0.6), w, h)
    assert wide.side == w and wide.cy == h / 2  # never larger than the frame


def test_empty_beat_keeps_previous_framing():
    f = np.concatenate([frames_with_box(10, 0, 0, 50, 50), np.full((10, 180, 320), 14, np.uint8)])
    wins = beat_windows(f, [(0.0, 2.0), (2.8, 4.0)], 1920, 1080)
    assert wins[0] == wins[1]


def test_glide_expr_values():
    expr = glide_expr([1.0, 2.0], [0.0, 2.0])
    for t, want in ((0.0, 1.0), (1.2, 1.0), (1.6, 1.5), (2.0, 2.0), (5.0, 2.0)):
        got = eval(
            expr.replace("it", str(t)).replace("if(", "_if(").replace("lt(", "_lt("),
            {"_if": lambda c, a, b: a if c else b, "_lt": lambda a, b: a < b},
        )
        assert got == pytest.approx(want)


def test_ass_karaoke_and_safe_zones():
    w = words(("Hello", 0.0, 0.4), ("world.", 0.5, 1.0))
    text = ass("Title", w, 1.0, "Watch\\nmore", {"text": "#E6E6E6"}, karaoke=True)
    assert "\\t(500,620,\\1c&H00E6E6E6&)}world." in text  # brightens when spoken
    assert "\\move(" in text and "\\p1}m " in text  # the box glides to "world."
    assert "CTA,,0,0,0,,Watch\\Nmore" in text
    assert ass_color("#3DD68C") == "&H008CD63D"
    z = safe_zones()
    assert z["title"][1] == pytest.approx(4 - PICTURE_TOP / 240)
    assert isinstance(Window(0, 0, 1), Window)


def test_layout_wraps_centres_and_keeps_the_gap():
    from studio.shorts import CLIP_CAPTION_TOP, SAFE_X, WIDTH, WORD_GAP, layout

    w = words(*[("word", i, i + 0.5) for i in range(20)])
    pos = layout(w, lambda _s: 100.0)
    rows = sorted({y for _x, y, _w in pos})
    assert len(rows) > 1 and rows[0] > CLIP_CAPTION_TOP
    first = [x for x, y, _w in pos if y == rows[0]]
    assert first[1] - first[0] == 100 + WORD_GAP
    assert min(first) - 50 >= SAFE_X and WIDTH - (max(first) + 50) >= SAFE_X


def test_render_sources_only_missing_or_stale(demo, monkeypatch):
    import os

    from studio import render
    from studio.episode import Episode
    from studio.shorts import render_sources

    ep = Episode(demo)
    first, *rest = ep.scenes()
    rendered = []

    def fake(ep, jobs, quality):
        for j in jobs:
            p = render.scene_video(ep, j.scene, render.QUALITIES[quality], j.fmt, j.captions)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"")
        rendered.append([j.scene for j in jobs])
        return []

    monkeypatch.setattr(render, "render_many", fake)
    assert render_sources(ep, ep.scenes(), "l") == []
    assert rendered == [ep.scenes()]  # nothing rendered yet: all
    assert render_sources(ep, ep.scenes(), "l") == []
    assert len(rendered) == 1  # all fresh: none
    import time

    t = time.time() + 10
    os.utime(ep.scene_path(first), (t, t))
    render_sources(ep, ep.scenes(), "l")
    assert rendered[-1] == [first]  # the edited scene only
