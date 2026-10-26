"""Manim renders of the demo (slow): `uv run pytest -m render`."""

import subprocess

import pytest

from studio.check import main as check_main
from studio.episode import Episode
from studio.render import Job, duration_of, render_scene, render_still

pytestmark = pytest.mark.render


def probe(path):
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return out


@pytest.mark.parametrize("fmt,size", [("horizontal", "854,480"), ("vertical", "270,480")])
def test_render_formats(demo, fmt, size):
    ep = Episode(demo)
    video = render_scene(ep, Job("S01", fmt, fmt == "horizontal"), "l")
    streams = probe(video)
    assert f"video,{size}" in streams and "audio" in streams
    assert duration_of(video) == pytest.approx(ep.words("S01")["duration"], abs=0.2)


def test_still_and_check(demo, capsys):
    ep = Episode(demo)
    png = render_still(ep, "S02", 5.0, "horizontal", demo / "media" / "still.png")
    assert png.exists() and png.stat().st_size > 1000
    assert check_main([str(demo), "S01", "--stills"]) == 0
    assert "S01_b1_vertical.png" in capsys.readouterr().out
