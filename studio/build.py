"""`studio-build <episode> [-q l] [--cta "..."]`: missing audio, the film, the vertical clips.

Runs studio-tts for scenes without a wav, then studio-render and studio-shorts (which renders
the vertical sources it needs); stops at the first failure.
"""

from __future__ import annotations

import argparse
import sys

from studio import render, shorts
from studio.episode import Episode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="studio-build", description=__doc__)
    ap.add_argument("episode")
    ap.add_argument("-q", "--quality", default="k", choices=list(render.QUALITIES))
    ap.add_argument("--cta", help="closing card of the shorts; default: style.json's `cta`")
    args = ap.parse_args(argv)
    ep = Episode(args.episode)
    scenes = ep.scenes()

    # ponytail: a scene missing either voice regenerates both; split if credits matter
    fmts = ["horizontal"] + (["vertical"] if ep.style().get("voice_shorts") else [])
    missing = [s for s in scenes if any(not ep.audio_wav(s, f).exists() for f in fmts)]
    if missing:
        try:
            from studio import tts
        except ImportError:
            print(f"no audio for {', '.join(missing)}; install the [tts] extra", file=sys.stderr)
            return 1
        tts.generate(ep, missing)

    q = args.quality
    if render.main([str(ep.root), "-q", q]) != 0:
        return 1
    return shorts.main([str(ep.root), "-q", q, *(["--cta", args.cta] if args.cta else [])])


if __name__ == "__main__":
    sys.exit(main())
