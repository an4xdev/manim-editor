"""Cues from word times: the film's .srt, chapters, the caption line and karaoke marks."""

from __future__ import annotations

import textwrap

SENTENCE_END = ".?!"
MIN_SENTENCE_CUE = 25


def _ends_sentence(word: str) -> bool:
    w = word.rstrip("\"')")
    return bool(w) and w[-1] in SENTENCE_END


def group_words(words: list[dict], line_chars: int) -> list[list[dict]]:
    """Close a cue after a word when it is the last word, or the next word is in another
    paragraph, or adding the next word would exceed 2 * line_chars, or the word ends a
    sentence and the cue is at least 25 characters long."""
    cues: list[list[dict]] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        cur.append(w)
        text = " ".join(x["word"] for x in cur)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if (
            nxt is None
            or nxt.get("paragraph") != w.get("paragraph")
            or len(text) + 1 + len(nxt["word"]) > 2 * line_chars
            or (_ends_sentence(w["word"]) and len(text) >= MIN_SENTENCE_CUE)
        ):
            cues.append(cur)
            cur = []
    return cues


def cue_text(cue: list[dict]) -> str:
    return " ".join(w["word"] for w in cue)


def cue_span(cue: list[dict]) -> tuple[float, float]:
    return cue[0]["start"], cue[-1]["end"]


def cue_at(cues: list[list[dict]], t: float) -> list[dict] | None:
    for cue in cues:
        start, end = cue_span(cue)
        if start <= t < end:
            return cue
    return None


def srt_time(t: float) -> str:
    ms = round(t * 1000)
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt(scenes: list[tuple[float, list[dict]]], line_chars: int = 42) -> str:
    """scenes: (start of the scene in the film, its words)."""
    out: list[str] = []
    n = 0
    for offset, words in scenes:
        for cue in group_words(words, line_chars):
            n += 1
            start, end = cue_span(cue)
            text = textwrap.fill(cue_text(cue), line_chars)
            out.append(f"{n}\n{srt_time(start + offset)} --> {srt_time(end + offset)}\n{text}\n")
    return "\n".join(out)


def chapter_time(t: float) -> str:
    m, s = divmod(int(t), 60)
    return f"{m}:{s:02d}"


def chapters(entries: list[tuple[float, str]]) -> str:
    """entries: (start in the film, title); the first chapter is at 0:00."""
    lines = []
    for i, (start, title) in enumerate(entries):
        lines.append(f"{chapter_time(0 if i == 0 else start)} {title}")
    return "\n".join(lines) + "\n"


def karaoke_marks(cue: list[dict]) -> list[tuple[str, int]]:
    """(word, centiseconds until the next word starts) for an ASS `{\\kN}` line. Marks are
    rounded before subtracting so the fill does not drift."""
    marks = [round(w["start"] * 100) for w in cue] + [round(cue[-1]["end"] * 100)]
    return [(w["word"], marks[i + 1] - marks[i]) for i, w in enumerate(cue)]
