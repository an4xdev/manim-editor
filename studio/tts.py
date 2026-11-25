"""`studio-tts <episode> [S01 ...]`: lector.md -> audio/<scene>.wav + <scene>.json.

Kokoro on CPU on purpose: CUDA crashed intermittently on the author's machine.
Needs the optional extra: `uv sync --extra tts`.

An episode can use ElevenLabs instead: `"voice": "elevenlabs:Brian"` in style.json, with the
key in $ELEVENLABS_API_KEY. `"voice_shorts"` gives the vertical renders and clips their own
voice, written to audio_shorts/. Every call spends credits (one per character with the default model).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.request
from collections.abc import Iterable
from pathlib import Path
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

# ponytail: premade voices only; add an id here to use another one
ELEVENLABS_VOICES = {"Brian": "nPczCjzI2devNBz1zQrb", "Liam": "TX3LPaxmHKxFdv7VOQHJ"}
ELEVENLABS_MODEL = "eleven_v4"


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


class ElevenLabs:
    """Callable like a Kokoro pipeline: yields one result per paragraph, with one token per
    character of ElevenLabs' alignment, so merge_tokens turns them into words."""

    def __init__(self, voice: str) -> None:
        if voice not in ELEVENLABS_VOICES:
            raise SystemExit(f"unknown ElevenLabs voice {voice!r}: add it to ELEVENLABS_VOICES")
        self.key = os.environ.get("ELEVENLABS_API_KEY", "")
        if not self.key:
            raise SystemExit(
                "set ELEVENLABS_API_KEY (in .env next to the episodes) to use ElevenLabs"
            )
        self.voice_id = ELEVENLABS_VOICES[voice]

    def __call__(self, text: str, voice: str, speed: float) -> Iterable[Any]:
        from types import SimpleNamespace as NS

        url = (
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}/with-timestamps"
            f"?output_format=pcm_{SAMPLE_RATE}"
        )
        req = urllib.request.Request(
            url,
            data=json.dumps({"text": text, "model_id": ELEVENLABS_MODEL}).encode(),
            headers={"xi-api-key": self.key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            raise SystemExit(f"ElevenLabs: {e.code} {e.read().decode(errors='replace')}") from e
        pcm = np.frombuffer(base64.b64decode(data["audio_base64"]), dtype="<i2")
        a = data["alignment"]
        tokens = [
            NS(text="", start_ts=None, end_ts=None, whitespace=True)
            if c.isspace()
            else NS(text=c, start_ts=st, end_ts=en, whitespace=False)
            for c, st, en in zip(
                a["characters"],
                a["character_start_times_seconds"],
                a["character_end_times_seconds"],
                strict=True,
            )
        ]
        yield NS(audio=pcm.astype(np.float32) / 32768, tokens=tokens)


def load_env(path: Path) -> None:
    """KEY=value lines of a .env file into os.environ; variables already set win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def pipeline_for(episode: Episode, voice: str) -> Any:
    if voice.startswith("elevenlabs:"):
        load_env(episode.root.parent / ".env")
        return ElevenLabs(voice.split(":", 1)[1])
    return make_pipeline()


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
    style = episode.style()
    voices = [("horizontal", style.get("voice", ""))]
    if style.get("voice_shorts"):
        voices.append(("vertical", style["voice_shorts"]))
    for fmt, voice in voices:
        pipe = pipeline or pipeline_for(episode, voice)
        label = " (shorts)" if fmt == "vertical" else ""
        for scene in scenes:
            body = sections[scene]
            audio, words = synthesize(pipe, body)
            duration = round(len(audio) / SAMPLE_RATE, 2)
            wav = episode.audio_wav(scene, fmt)
            wav.parent.mkdir(parents=True, exist_ok=True)
            sf.write(wav, audio, SAMPLE_RATE)
            data = {"text": normalize(body), "duration": duration, "words": words}
            atomic_write(episode.audio_json(scene, fmt), dump_json(data))
            target = f" (target {targets[scene]} s)" if scene in targets else ""
            print(f"{scene}{label}: {duration:.2f} s{target}")
            off = length_off_target(duration, targets[scene]) if scene in targets else None
            if off is not None:
                print(
                    f"warning: {scene}{label} is {off_target_text(off, targets[scene])}: "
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
