"""`studio-shorts <episode> [S01 ...] [-q h] [--cta "..."] [--join | --join-only]`: a 1080x1920
clip per scene; --join also strings the clips into one film to watch them in a row."""

from __future__ import annotations

from studio.model import FRAME_HEIGHT, FRAME_WIDTH

WIDTH, HEIGHT = 1080, 1920
PICTURE_Y = 860
TITLE_GAP = 220
CAPTION_GAP = 70
MARGIN = 70
FONT = "Noto Sans"
TITLE_SIZE, CAPTION_SIZE, CTA_SIZE = 62, 60, 76
CAPTION_CHARS = 24
DIM = "#6B7280"
HIGHLIGHT = "#4C9AFF"  # the box behind the word being spoken; style.json's `caption_highlight`
CTA = "Watch the full video\non YouTube"
CTA_SECONDS = 3.0
JOBS = 4

PICTURE_TOP = PICTURE_Y - WIDTH // 2
PICTURE_BOTTOM = PICTURE_Y + WIDTH // 2
TITLE_TOP = PICTURE_TOP - TITLE_GAP
CAPTION_TOP = PICTURE_BOTTOM + CAPTION_GAP
CAPTION_PAD = round(0.05 * HEIGHT)  # the captions start this far into their area


def px_to_units_y(py: float) -> float:
    return FRAME_HEIGHT / 2 - py * FRAME_HEIGHT / HEIGHT


def safe_zones() -> dict[str, tuple[float, float, float, float]]:
    """Title and caption areas of the vertical clip in the 9:16 frame's Manim units."""
    w = FRAME_WIDTH["vertical"] / 2
    return {
        "title": (-w, px_to_units_y(PICTURE_TOP), w, FRAME_HEIGHT / 2),
        "caption": (-w, -FRAME_HEIGHT / 2, w, px_to_units_y(CAPTION_TOP)),
    }


# ---------------------------------------------------------------- the clip
# (imports below the constants: check.py and the app read the constants without ffmpeg)

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

from studio.episode import Episode  # noqa: E402
from studio.subtitles import group_words  # noqa: E402

SAMPLE_FPS = 5
SAMPLE_W, SAMPLE_H = 320, 180
LOOK_BEFORE = 0.8
CROP_MARGIN = 0.03
GLIDE = 0.8
THRESHOLD = 10


@dataclass
class Window:
    """A square crop window in source pixels: centre and side."""

    cx: float
    cy: float
    side: float


def sample_frames(video: Path) -> np.ndarray:
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(video),
            "-vf",
            f"fps={SAMPLE_FPS},scale={SAMPLE_W}:{SAMPLE_H},format=gray",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, SAMPLE_H, SAMPLE_W)


def drawn_box(frames: np.ndarray) -> tuple[float, float, float, float] | None:
    """Bounding box (fractions of the frame) of pixels brighter than their frame's median
    + 10, over the given frames."""
    if len(frames) == 0:
        return None
    medians = np.median(frames.reshape(len(frames), -1), axis=1)
    mask = (frames > (medians[:, None, None] + THRESHOLD)).any(axis=0)
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return (
        xs.min() / SAMPLE_W,
        ys.min() / SAMPLE_H,
        (xs.max() + 1) / SAMPLE_W,
        (ys.max() + 1) / SAMPLE_H,
    )


def window_for(box: tuple[float, float, float, float], w: int, h: int) -> Window:
    """Square window framing the box with a margin; never smaller than 9/16 of the width,
    never larger than the frame, kept inside it (vertically centred when taller than it)."""
    x0, y0, x1, y1 = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    m = CROP_MARGIN * w
    side = max(x1 - x0, y1 - y0) + 2 * m
    side = min(max(side, w * 9 / 16), w)
    cx = min(max((x0 + x1) / 2, side / 2), w - side / 2)
    cy = h / 2 if side >= h else min(max((y0 + y1) / 2, side / 2), h - side / 2)
    return Window(cx, cy, side)


def beat_windows(
    frames: np.ndarray, beats: list[tuple[float, float]], w: int, h: int
) -> list[Window]:
    out: list[Window] = []
    for start, end in beats:
        a = max(0, int((start - LOOK_BEFORE) * SAMPLE_FPS))
        b = max(a + 1, int(np.ceil(end * SAMPLE_FPS)))
        box = drawn_box(frames[a:b])
        if box is None:
            out.append(out[-1] if out else Window(w / 2, h / 2, h))
        else:
            out.append(window_for(box, w, h))
    return out


def glide_expr(values: list[float], starts: list[float], var: str = "it") -> str:
    """ffmpeg expression: values[0] from the start, then a smoothstep over GLIDE seconds
    ending as each later window's beat begins."""

    def seg(i: int) -> str:
        if i == len(values) - 1:
            return f"{values[i]:.3f}"
        a, b = starts[i + 1] - GLIDE, starts[i + 1]
        v0, v1 = values[i], values[i + 1]
        s = f"(({var}-{a:.3f})/{GLIDE})"
        ramp = f"({v0:.3f}+({v1 - v0:.3f})*{s}*{s}*(3-2*{s}))"
        return f"if(lt({var},{a:.3f}),{v0:.3f},if(lt({var},{b:.3f}),{ramp},{seg(i + 1)}))"

    return seg(0)


def zoompan_filter(
    windows: list[Window], starts: list[float], w: int, h: int, fps: float, bg: str
) -> str:
    """Pad to a square canvas, double it so whole-pixel steps do not show, zoompan."""
    pad_y = (w - h) / 2
    zs = [w / win.side for win in windows]
    xs = [2 * (win.cx - win.side / 2) for win in windows]
    ys = [2 * (win.cy + pad_y - win.side / 2) for win in windows]
    starts = [0.0] + starts[1:]
    return (
        f"pad={w}:{w}:0:{pad_y:.0f}:color={bg},scale={2 * w}:{2 * w},"
        f"zoompan=z='{glide_expr(zs, starts)}':x='{glide_expr(xs, starts)}':"
        f"y='{glide_expr(ys, starts)}':d=1:s={WIDTH}x{WIDTH}:fps={fps}"
    )


def ass_color(hex_color: str) -> str:
    r, g, b = hex_color[1:3], hex_color[3:5], hex_color[5:7]
    return f"&H00{b}{g}{r}".upper()


def ass_time(t: float) -> str:
    cs = round(t * 100)
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass(
    title: str, words: list[dict], duration: float, cta: str, style: dict, karaoke: bool
) -> str:
    from studio.model import resolve_color

    text = style.get("text", "#E6E6E6")
    box = resolve_color(style.get("caption_highlight", HIGHLIGHT), style) or HIGHLIGHT
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Title,{FONT},{TITLE_SIZE},{ass_color(text)},{ass_color(text)},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,8,{MARGIN},{MARGIN},{TITLE_TOP},1
Style: Caption,{FONT},{CAPTION_SIZE},{ass_color(text)},{ass_color(DIM)},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,8,{MARGIN},{MARGIN},{CAPTION_TOP + CAPTION_PAD},1
Style: Box,{FONT},{CAPTION_SIZE},{ass_color(text)},{ass_color(text)},{ass_color(box)},{ass_color(box)},0,0,0,0,100,100,0,0,3,8,0,8,{MARGIN},{MARGIN},{CAPTION_TOP + CAPTION_PAD},1
Style: CTA,{FONT},{CTA_SIZE},{ass_color(text)},{ass_color(text)},&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,5,{MARGIN},{MARGIN},0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [f"Dialogue: 0,{ass_time(0)},{ass_time(duration)},Title,,0,0,0,,{title}"]
    if karaoke:
        # one pair of events per word: spoken words in the text colour, later ones dim, and on
        # the layer below the same line, transparent but for the current word, whose glyphs
        # get the Box style's opaque box (libass boxes only the visible glyphs)
        hidden, shown, dim = "{\\alpha&HFF&}", "{\\alpha&H00&}", f"{{\\1c{ass_color(DIM)}&}}"
        for cue in group_words(words, CAPTION_CHARS):
            ws = [w["word"] for w in cue]
            for i, w in enumerate(cue):
                start = w["start"]
                end = cue[i + 1]["start"] if i + 1 < len(cue) else cue[-1]["end"]
                before, after = " ".join(ws[:i]), " ".join(ws[i + 1 :])
                boxed = (
                    (f"{hidden}{before} " if before else "")
                    + f"{shown}{ws[i]}"
                    + (f"{hidden} {after}" if after else "")
                )
                spoken = " ".join(ws[: i + 1]) + (f"{dim} {after}" if after else "")
                t = f"{ass_time(start)},{ass_time(end)}"
                lines.append(f"Dialogue: 0,{t},Box,,0,0,0,,{boxed}")
                lines.append(f"Dialogue: 1,{t},Caption,,0,0,0,,{spoken}")
    cta_text = cta.replace("\\n", "\\N").replace("\n", "\\N")
    lines.append(
        f"Dialogue: 0,{ass_time(duration)},{ass_time(duration + CTA_SECONDS)},CTA,,0,0,0,,{cta_text}"
    )
    return head + "\n".join(lines) + "\n"


def probe(video: Path) -> tuple[int, int, float, float]:
    out = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,r_frame_rate:format=duration",
                "-of",
                "json",
                str(video),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    st = out["streams"][0]
    num, den = st["r_frame_rate"].split("/")
    return st["width"], st["height"], float(num) / float(den), float(out["format"]["duration"])


def scene_start_in_film(ep: Episode, scene: str) -> float:
    t = 0.0
    for s in ep.scenes():
        if s == scene:
            return t
        data = ep.words(s)
        t += data["duration"] if data else 0.0
    return t


def make_short(ep: Episode, scene: str, quality: str, cta: str = CTA) -> Path:
    from studio.anchors import Timing
    from studio.model import load_scene
    from studio.render import QUALITIES, music_filter, scene_video

    doc = load_scene(ep.scene_path(scene))
    style = ep.style()
    bg = style.get("background", "#000000")
    vertical = "vertical" in doc.get("formats", [])

    def source(q: str) -> Path:
        if vertical:
            return scene_video(ep, scene, q, "vertical")
        return scene_video(ep, scene, q, captions=False)

    # the asked quality, else the best one rendered (the app asks at its preview quality)
    src = next(
        (p for p in map(source, [QUALITIES[quality], *reversed(QUALITIES.values())]) if p.exists()),
        source(QUALITIES[quality]),
    )
    if not src.exists():
        raise RuntimeError(f"{scene}: {src.relative_to(ep.root)} not rendered yet")
    if src != source(QUALITIES[quality]):
        print(f"{scene}: not rendered at {QUALITIES[quality]}, using {src.relative_to(ep.root)}")
    w, h, fps, duration = probe(src)
    timing = Timing.load(ep, scene, doc)
    total = duration + CTA_SECONDS
    out = ep.media / "shorts" / f"{scene}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    sub = out.with_suffix(".ass")
    karaoke = doc.get("captions", {}).get("vertical", "karaoke") == "karaoke"
    sub.write_text(
        ass(ep.titles().get(scene, scene), timing.words, duration, cta, style, karaoke),
        encoding="utf-8",
    )

    if vertical:
        pic, y = f"[0:v]scale={WIDTH}:{HEIGHT}[pic]", 0
    else:
        beats = [timing.beat_range(n) for n in timing.beat_numbers()] or [(0.0, duration)]
        windows = beat_windows(sample_frames(src), beats, w, h)
        pic, y = (
            f"[0:v]{zoompan_filter(windows, [b[0] for b in beats], w, h, fps, bg)}[pic]",
            PICTURE_TOP,
        )
    graph = [
        pic,
        f"color=c={bg}:s={WIDTH}x{HEIGHT}:r={fps}:d={total:.3f}[base]",
        f"[base][pic]overlay=0:{y}:eof_action=pass,ass={sub.name}[v]",
        f"[0:a]apad=whole_dur={total:.3f}[voice]",
    ]
    inputs = ["-i", str(src)]
    music = style.get("music")
    if music and (ep.root / music["file"]).exists():
        inputs += [
            "-stream_loop",
            "-1",
            "-ss",
            f"{scene_start_in_film(ep, scene):.3f}",
            "-i",
            str(ep.root / music["file"]),
        ]
        graph.append(music_filter(music.get("gain", -18), music.get("duck", -12), "voice", "1:a"))
    else:
        graph.append("[voice]anull[aout]")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            *inputs,
            "-filter_complex",
            ";".join(graph),
            "-map",
            "[v]",
            "-map",
            "[aout]",
            "-t",
            f"{total:.3f}",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            out.name,
        ],
        check=True,
        cwd=out.parent,
    )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="studio-shorts", description=__doc__)
    ap.add_argument("episode")
    ap.add_argument("scenes", nargs="*")
    ap.add_argument("-q", "--quality", default="h")
    ap.add_argument("--cta", help="closing card; default: style.json's `cta`")
    ap.add_argument("--join", action="store_true", help="also join the clips into one film")
    ap.add_argument("--join-only", action="store_true", help="join the clips already made")
    args = ap.parse_args(argv)
    ep = Episode(args.episode)
    cta = args.cta or ep.style().get("cta", CTA)
    scenes = args.scenes or ep.scenes()
    if args.join_only:
        return join(ep, scenes)
    errors: list[str] = []

    def one(scene: str) -> None:
        print(f"{scene}: making the clip…")
        try:
            print(f"{scene}: {make_short(ep, scene, args.quality, cta)}")
        except (RuntimeError, subprocess.CalledProcessError) as e:
            errors.append(f"{scene}: {e}")

    with ThreadPoolExecutor(max_workers=JOBS) as pool:
        list(pool.map(one, scenes))
    for e in errors:
        print(e, file=sys.stderr)
    if args.join:
        join(ep, scenes)
    return 1 if errors else 0


def join(ep: Episode, scenes: list[str]) -> int:
    """media/<episode>_shorts.mp4: the clips of `scenes` that exist, one after another."""
    from studio.render import concat

    clips = [ep.media / "shorts" / f"{s}.mp4" for s in scenes]
    found = [c for c in clips if c.exists()]
    if missing := [c.stem for c in clips if not c.exists()]:
        print(f"no clip yet, left out: {', '.join(missing)}")
    if not found:
        print("no clips to join", file=sys.stderr)
        return 1
    dest = ep.media / f"{ep.root.name}_shorts.mp4"
    print(f"joining {len(found)} clips…")
    concat(found, dest)
    print(f"shorts in a row: {dest}")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(main())
