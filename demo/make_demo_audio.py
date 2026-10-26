"""Stand-in voice-over and sound effect for the demo episode, without Kokoro.

The demo's audio was made with espeak-ng, word by word, so the word times are exact.
Run `studio-tts demo` (needs the `[tts]` extra and access to huggingface.co) to replace it
with Kokoro's voice; the files have the same format.

    uv run python demo/make_demo_audio.py
"""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from studio.episode import Episode, atomic_write, dump_json, normalize, paragraphs
from studio.tts import PARAGRAPH_GAP, SAMPLE_RATE

HERE = Path(__file__).resolve().parent
WORD_GAP = 0.06
SENTENCE_GAP = 0.25


def say(word: str) -> np.ndarray:
    wav = subprocess.run(
        ["espeak-ng", "-v", "en-us", "-s", "165", "--stdout", word],
        check=True,
        capture_output=True,
    ).stdout
    audio, rate = sf.read(io.BytesIO(wav), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    # resample to 24 kHz
    n = int(len(audio) * SAMPLE_RATE / rate)
    audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)
    # trim leading/trailing silence
    loud = np.nonzero(np.abs(audio) > 0.01)[0]
    return audio[loud[0] : loud[-1] + 1].astype(np.float32) if len(loud) else audio


def scene_audio(body: str) -> tuple[np.ndarray, list[dict]]:
    chunks: list[np.ndarray] = [np.zeros(int(0.3 * SAMPLE_RATE), np.float32)]
    written = len(chunks[0])
    words: list[dict] = []
    paras = paragraphs(body)
    for i, para in enumerate(paras):
        for w in para.split():
            audio = say(w) * 0.8
            start = written / SAMPLE_RATE
            chunks.append(audio)
            written += len(audio)
            words.append(
                {
                    "word": w,
                    "start": round(start, 2),
                    "end": round(written / SAMPLE_RATE, 2),
                    "paragraph": i,
                }
            )
            gap = SENTENCE_GAP if w[-1] in ".?!," else WORD_GAP
            chunks.append(np.zeros(int(gap * SAMPLE_RATE), np.float32))
            written += len(chunks[-1])
        if i < len(paras) - 1:
            chunks.append(np.zeros(int(PARAGRAPH_GAP * SAMPLE_RATE), np.float32))
            written += len(chunks[-1])
    return np.concatenate(chunks), words


def click() -> np.ndarray:
    t = np.arange(int(0.08 * 44100)) / 44100
    tone = np.sin(2 * np.pi * 2200 * t) * np.exp(-t * 90)
    noise = np.random.default_rng(1).normal(0, 1, len(t)) * np.exp(-t * 300) * 0.3
    return ((tone + noise) * 0.6).astype(np.float32)


def main() -> None:
    ep = Episode(HERE)
    for scene, body in ep.lector().items():
        audio, words = scene_audio(body)
        ep.audio_wav(scene).parent.mkdir(exist_ok=True)
        sf.write(ep.audio_wav(scene), audio, SAMPLE_RATE)
        duration = round(len(audio) / SAMPLE_RATE, 2)
        atomic_write(
            ep.audio_json(scene),
            dump_json({"text": normalize(body), "duration": duration, "words": words}),
        )
        print(f"{scene}: {duration:.2f} s")
    (HERE / "sounds").mkdir(exist_ok=True)
    sf.write(HERE / "sounds" / "click.wav", click(), 44100)


if __name__ == "__main__":
    main()
