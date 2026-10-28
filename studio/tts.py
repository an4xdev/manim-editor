"""`studio-tts <episode> [S01 ...]`: lector.md -> audio/<scene>.wav + <scene>.json.

Kokoro on CPU on purpose: CUDA crashed intermittently on the author's machine.
Needs the optional extra: `uv sync --extra tts`.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from typing import Any

import numpy as np

from studio.episode import (
    Episode,
    atomic_write,
    dump_json,
    length_off_target,
    normalize,
    off_target_text,
    paragraphs,
)

VOICE = "am_michael"
SPEED = 1.0
SAMPLE_RATE = 24000
PARAGRAPH_GAP = 0.6


def make_pipeline() -> Any:
    from kokoro import KPipeline

    return KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M", device="cpu")


def merge_tokens(tokens: Iterable[Any], offset: float, paragraph: int) -> list[dict]:
    """Kokoro tokens -> words. A word ends at each token followed by whitespace; a word
    with no times takes the previous word's end."""
    words: list[dict] = []
    text, start, end = "", None, None
    prev_end = offset

    def close() -> None:
        nonlocal text, start, end, prev_end
        if text:
            s = start if start is not None else prev_end
            e = end if end is not None else s
            words.append(
                {"word": text, "start": round(s, 2), "end": round(e, 2), "paragraph": paragraph}
            )
            prev_end = e
        text, start, end = "", None, None

    for tok in tokens:
        text += tok.text
        if tok.start_ts is not None and start is None:
            start = offset + tok.start_ts
        if tok.end_ts is not None:
            end = offset + tok.end_ts
        if tok.whitespace:
            close()
    close()
    return words


def synthesize(pipeline: Any, body: str) -> tuple[np.ndarray, list[dict]]:
    chunks: list[np.ndarray] = []
    words: list[dict] = []
    written = 0
    paras = paragraphs(body)
    gap = np.zeros(int(PARAGRAPH_GAP * SAMPLE_RATE), dtype=np.float32)
    for i, para in enumerate(paras):
        for result in pipeline(para, voice=VOICE, speed=SPEED):
            audio = np.asarray(result.audio, dtype=np.float32).reshape(-1)
            words += merge_tokens(result.tokens or [], written / SAMPLE_RATE, i)
            chunks.append(audio)
            written += len(audio)
        if i < len(paras) - 1:
            chunks.append(gap)
            written += len(gap)
    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    return audio, words


def generate(episode: Episode, scenes: list[str], pipeline: Any = None) -> None:
    import soundfile as sf

    sections = episode.lector()
    targets = episode.targets()
    pipeline = pipeline or make_pipeline()
    for scene in scenes:
        body = sections[scene]
        audio, words = synthesize(pipeline, body)
        duration = round(len(audio) / SAMPLE_RATE, 2)
        wav = episode.audio_wav(scene)
        wav.parent.mkdir(parents=True, exist_ok=True)
        sf.write(wav, audio, SAMPLE_RATE)
        data = {"text": normalize(body), "duration": duration, "words": words}
        atomic_write(episode.audio_json(scene), dump_json(data))
        target = f" (target {targets[scene]} s)" if scene in targets else ""
        print(f"{scene}: {duration:.2f} s{target}")
        off = length_off_target(duration, targets[scene]) if scene in targets else None
        if off is not None:
            print(
                f"warning: {scene} is {off_target_text(off, targets[scene])}: "
                "shorten or lengthen its text in lector.md",
                file=sys.stderr,
            )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="studio-tts", description=__doc__)
    ap.add_argument("episode")
    ap.add_argument("scenes", nargs="*")
    args = ap.parse_args(argv)
    ep = Episode(args.episode)
    scenes = args.scenes or list(ep.lector())
    unknown = [s for s in scenes if s not in ep.lector()]
    if unknown:
        print(f"no section in lector.md: {', '.join(unknown)}", file=sys.stderr)
        return 1
    generate(ep, scenes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
