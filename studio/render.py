"""`studio-render <episode> [S01 ...] [-q l] [--format ...] [--no-captions]`

Renders scenes with Manim in parallel, then joins every rendered scene in order into
media/<episode>_<quality>.mp4, mixes the music bed, and writes the .srt and chapters.
"""

from __future__ import annotations

import argparse
import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from studio.episode import Episode
from studio.subtitles import chapters, srt

QUALITIES = {"l": "480p15", "m": "720p30", "h": "1080p60", "p": "1440p60", "k": "2160p60"}
JOBS = 8
SCENE_FILE = Path(__file__).resolve().parent / "manim_scene.py"
LATE_RE = re.compile(r"\S+ is [\d.]+ s late at [\d.]+ s")


@dataclass
class Job:
    scene: str
    fmt: str = "horizontal"
    captions: bool = True


def scene_dir(ep: Episode, quality: str, fmt: str = "horizontal", captions: bool = True) -> Path:
    if fmt == "vertical":
        return ep.media / "vertical" / quality
    if not captions:
        return ep.media / "no_captions" / quality
    return ep.media / "scenes" / quality


def scene_video(
    ep: Episode, scene: str, quality: str, fmt: str = "horizontal", captions: bool = True
) -> Path:
    return scene_dir(ep, quality, fmt, captions) / f"{scene}.mp4"


def film_path(ep: Episode, quality: str) -> Path:
    return ep.media / f"{ep.name}_{quality}.mp4"


def python_exe() -> str:
    """The Python that runs Manim and the command-line tools. In the frozen desktop build
    the app is not a Python: take STUDIO_PYTHON, else python3 / python from PATH."""
    if not getattr(sys, "frozen", False):
        return sys.executable
    return (
        os.environ.get("STUDIO_PYTHON")
        or shutil.which("python3")
        or shutil.which("python")
        or "python"
    )


def manim_command(quality: str, media_dir: Path, name: str, still: bool = False) -> list[str]:
    cmd = [
        python_exe(),
        "-m",
        "manim",
        "render",
        f"-q{quality}",
        "--disable_caching",
        "--media_dir",
        str(media_dir),
        "-o",
        name,
        "--progress_bar",
        "none",
    ]
    if still:
        cmd.append("-s")
    return cmd + [str(SCENE_FILE), "JsonScene"]


def manim_env(
    ep: Episode, scene: str, fmt: str, captions: bool, still_at: float | None = None
) -> dict:
    env = dict(os.environ)
    env.update(SCENE_JSON=str(ep.scene_path(scene)), FORMAT=fmt, CAPTIONS="1" if captions else "0")
    env.pop("STILL_AT", None)
    if still_at is not None:
        env["STILL_AT"] = f"{still_at:.3f}"
    return env


def _run_manim(
    ep: Episode,
    job: Job,
    quality: str,
    log: Path,
    still_at: float | None = None,
    extra_env: dict[str, str] | None = None,
) -> Path:
    log.parent.mkdir(parents=True, exist_ok=True)
    (ep.media / "studio").mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"{job.scene}_", dir=ep.media / "studio"))
    try:
        with open(log, "w", encoding="utf-8") as f:
            proc = subprocess.run(
                manim_command(quality, tmp, job.scene, still=still_at is not None),
                env={
                    **manim_env(ep, job.scene, job.fmt, job.captions, still_at),
                    **(extra_env or {}),
                },
                stdout=f,
                stderr=subprocess.STDOUT,
                cwd=ep.root,
            )
        if proc.returncode != 0:
            raise RuntimeError(f"{job.scene}: manim failed, see {log}")
        pattern = "*.png" if still_at is not None else "*.mp4"
        found = [p for p in tmp.rglob(pattern) if "partial_movie_files" not in p.parts]
        if not found:
            raise RuntimeError(f"{job.scene}: manim wrote no {pattern}, see {log}")
        out = tmp.parent / f".{job.scene}_{os.getpid()}_{id(job)}{found[0].suffix}"
        shutil.move(found[0], out)
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def render_scene(ep: Episode, job: Job, quality: str) -> Path:
    """Render one scene (one retry: parallel renders now and then lose a text cache file)."""
    q = QUALITIES[quality]
    suffix = (
        ""
        if job.fmt == "horizontal" and job.captions
        else ("_vertical" if job.fmt == "vertical" else "_nocap")
    )
    log = ep.media / "logs" / f"{job.scene}{suffix}_{q}.log"
    dest = scene_video(ep, job.scene, q, job.fmt, job.captions)
    try:
        out = _run_manim(ep, job, quality, log)
    except RuntimeError:
        out = _run_manim(ep, job, quality, log)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(out, dest)
    return dest


def render_still(
    ep: Episode,
    scene: str,
    t: float,
    fmt: str,
    dest: Path,
    quality: str = "l",
    captions: bool = True,
) -> Path:
    log = ep.media / "logs" / f"{scene}_still.log"
    out = _run_manim(ep, Job(scene, fmt, captions), quality, log, still_at=t)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(out, dest)
    return dest


def late_warnings(log: Path) -> list[str]:
    return (
        LATE_RE.findall(log.read_text(encoding="utf-8", errors="replace")) if log.exists() else []
    )


def render_many(ep: Episode, jobs: list[Job], quality: str, workers: int = JOBS) -> list[str]:
    """Render in parallel; returns error lines (empty when all went well)."""
    errors: list[str] = []
    counter = itertools.count(1)  # next() is atomic across the worker threads

    def one(job: Job) -> None:
        name = f"{job.scene} ({job.fmt}{'' if job.captions else ', no captions'})"
        print(f"{name}: rendering…")
        try:
            dest = render_scene(ep, job, quality)
            print(f"[{next(counter)}/{len(jobs)}] {name}: {dest}")
        except RuntimeError as e:
            print(f"[{next(counter)}/{len(jobs)}] {name}: failed")
            errors.append(str(e))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, jobs))
    for log in sorted((ep.media / "logs").glob("*.log")):
        for line in late_warnings(log):
            print(f"{log.stem}: {line}")
    return errors


# ---------------------------------------------------------------- joining


def duration_of(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return float(out.strip())


def concat(files: list[Path], dest: Path) -> None:
    lst = dest.with_suffix(".txt")
    lst.write_text("".join(f"file '{f.resolve().as_posix()}'\n" for f in files), encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(lst),
            "-c",
            "copy",
            str(dest),
        ],
        check=True,
    )
    lst.unlink()


def duck_ratio(duck_db: float) -> float:
    """Compressor ratio that pulls the bed down by ~|duck| dB while a voice ~15 dB above
    the threshold speaks."""
    over = 15.0
    return max(1.0, min(20.0, 1 / max(1e-3, 1 - min(abs(duck_db), over - 0.5) / over)))


def music_filter(
    gain: float, duck: float, voice_label: str = "0:a", music_label: str = "1:a"
) -> str:
    return (
        f"[{music_label}]volume={gain}dB[bed];"
        f"[{voice_label}]asplit=2[voice][sc];"
        f"[bed][sc]sidechaincompress=threshold=0.03:ratio={duck_ratio(duck):.2f}:attack=20:release=400[ducked];"
        f"[voice][ducked]amix=inputs=2:duration=first:normalize=0[aout]"
    )


def mix_music(ep: Episode, film: Path, start: float = 0.0) -> None:
    music = ep.style().get("music")
    if not music:
        return
    bed = ep.root / music["file"]
    if not bed.exists():
        print(f"music bed {music['file']} not found, skipped")
        return
    tmp = film.with_name(film.stem + ".music.mp4")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(film),
            "-stream_loop",
            "-1",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(bed),
            "-filter_complex",
            music_filter(music.get("gain", -18), music.get("duck", -12)),
            "-map",
            "0:v",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(tmp),
        ],
        check=True,
    )
    os.replace(tmp, film)


def join(ep: Episode, quality: str) -> Path:
    q = QUALITIES[quality]
    scenes = ep.scenes()
    files = [scene_video(ep, s, q) for s in scenes]
    missing = [s for s, f in zip(scenes, files, strict=True) if not f.exists()]
    if missing:
        raise RuntimeError(f"not rendered at {q} yet: {', '.join(missing)}")
    film = film_path(ep, q)
    concat(files, film)
    mix_music(ep, film)
    starts, t = [], 0.0
    for f in files:
        starts.append(t)
        t += duration_of(f)
    titles = ep.titles()
    entries = []
    for s, start in zip(scenes, starts, strict=True):
        data = ep.words(s)
        entries.append((start, data["words"] if data else []))
    film.with_suffix(".srt").write_text(srt(entries), encoding="utf-8")
    film.with_name(f"{film.stem}.chapters.txt").write_text(
        chapters([(start, titles.get(s, s)) for s, start in zip(scenes, starts, strict=True)]),
        encoding="utf-8",
    )
    return film


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="studio-render", description=__doc__)
    ap.add_argument("episode")
    ap.add_argument("scenes", nargs="*")
    ap.add_argument("-q", "--quality", default="k", choices=list(QUALITIES))
    ap.add_argument("--format", default="horizontal", choices=["horizontal", "vertical"])
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("-j", "--jobs", type=int, default=JOBS)
    args = ap.parse_args(argv)
    ep = Episode(args.episode)
    scenes = args.scenes or ep.scenes()
    captions = not args.no_captions and args.format == "horizontal"
    errors = render_many(
        ep, [Job(s, args.format, captions) for s in scenes], args.quality, args.jobs
    )
    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        return 1
    if args.format == "horizontal" and captions:
        print("joining the scenes into the film…")
        try:
            film = join(ep, args.quality)
        except RuntimeError as e:
            print(e, file=sys.stderr)
            return 1
        print(f"film: {film}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
