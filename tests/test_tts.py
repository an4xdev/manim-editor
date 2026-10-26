import json
from types import SimpleNamespace as NS

import numpy as np

from studio.episode import Episode, normalize
from studio.tts import SAMPLE_RATE, generate, merge_tokens


def tok(text, start, end, ws=True):
    return NS(text=text, start_ts=start, end_ts=end, whitespace=ws)


def test_merge_tokens():
    words = merge_tokens(
        [
            tok("You", 0.1, 0.3),
            tok("click", 0.3, 0.6, False),
            tok(".", None, None),
            tok("Next", None, None),
        ],
        offset=1.0,
        paragraph=2,
    )
    assert words == [
        {"word": "You", "start": 1.1, "end": 1.3, "paragraph": 2},
        {"word": "click.", "start": 1.3, "end": 1.6, "paragraph": 2},
        {"word": "Next", "start": 1.6, "end": 1.6, "paragraph": 2},
    ]


class FakePipeline:
    """One second of audio per paragraph, one token per word, 0.2 s apart."""

    def __call__(self, text, voice, speed):
        words = text.split()
        tokens = [tok(w, i * 0.2, i * 0.2 + 0.15) for i, w in enumerate(words)]
        yield NS(audio=np.zeros(SAMPLE_RATE, dtype=np.float32), tokens=tokens)


def test_generate_offsets_paragraphs(demo, capsys):
    ep = Episode(demo)
    generate(ep, ["S01"], FakePipeline())
    data = json.loads((demo / "audio" / "S01.json").read_text())
    assert data["text"] == normalize(ep.lector()["S01"])
    assert data["duration"] == 2.6  # two paragraphs + 0.6 s between
    second = [w for w in data["words"] if w["paragraph"] == 1]
    assert second[0]["start"] == 1.6 and second[1]["start"] == 1.8
    assert "S01: 2.60 s (target 12 s)" in capsys.readouterr().out
