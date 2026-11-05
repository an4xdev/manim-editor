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


def test_elevenlabs_alignment_becomes_words(monkeypatch):
    import base64
    import io

    from studio import tts

    text = "Hi, you."
    starts = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]
    body = {
        "audio_base64": base64.b64encode(np.zeros(SAMPLE_RATE, dtype="<i2").tobytes()).decode(),
        "alignment": {
            "characters": list(text),
            "character_start_times_seconds": starts,
            "character_end_times_seconds": [s + 0.1 for s in starts],
        },
    }
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test")
    monkeypatch.setattr(
        tts.urllib.request, "urlopen", lambda req, timeout: io.BytesIO(json.dumps(body).encode())
    )
    audio, words = tts.synthesize(tts.ElevenLabs("Brian"), text)
    assert len(audio) == SAMPLE_RATE
    assert words == [
        {"word": "Hi,", "start": 0.0, "end": 0.3, "paragraph": 0},
        {"word": "you.", "start": 0.4, "end": 0.8, "paragraph": 0},
    ]


def test_load_env(tmp_path, monkeypatch):
    from studio.tts import load_env

    monkeypatch.delenv("STUDIO_TEST_A", raising=False)
    monkeypatch.setenv("STUDIO_TEST_B", "kept")
    (tmp_path / ".env").write_text('# key\nSTUDIO_TEST_A="secret"\nSTUDIO_TEST_B=new\n')
    load_env(tmp_path / ".env")
    import os

    assert os.environ["STUDIO_TEST_A"] == "secret"
    assert os.environ["STUDIO_TEST_B"] == "kept"


def test_shorts_voice_writes_its_own_audio(demo):
    ep = Episode(demo)
    ep.set_style(voice_shorts="elevenlabs:Liam")
    generate(ep, ["S01"], FakePipeline())
    assert ep.audio_dir("vertical") == demo / "audio_shorts"
    assert ep.audio_dir("horizontal") == demo / "audio"
    assert (demo / "audio" / "S01.wav").exists() and (demo / "audio_shorts" / "S01.wav").exists()
    assert not ep.audio_stale("S01", "vertical")
