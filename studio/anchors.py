"""Anchors -> seconds. An anchor (`at`) is `{"seconds"}`, `{"word"}`, `{"beat", "edge",
"offset"}` or `{"phrase", "after_beat"}`; every form takes an optional `offset`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from studio.episode import Episode, StalePinError, pin_is_stale


class AnchorError(ValueError):
    pass


def _norm(word: str) -> str:
    return re.sub(r"[^\w']+", "", word.lower())


@dataclass
class Timing:
    """What anchors resolve against: one scene's words, pins and duration."""

    scene: str
    words: list[dict] = field(default_factory=list)
    pins: dict[str, dict] = field(default_factory=dict)
    duration: float = 0.0

    @classmethod
    def load(
        cls, episode: Episode, scene: str, doc: dict | None = None, fmt: str = "horizontal"
    ) -> Timing:
        data = episode.words(scene, fmt) or {"words": [], "duration": 0.0}
        duration = data.get("duration") or 0.0
        if doc and doc.get("duration"):
            duration = max(duration, float(doc["duration"]))
        return cls(scene, data["words"], episode.scene_timing(scene)["beats"], float(duration))

    # beats
    def beat_numbers(self) -> list[int]:
        return sorted(int(n) for n in self.pins)

    def pin(self, beat: int) -> dict:
        pin = self.pins.get(str(beat))
        if pin is None or pin.get("from") is None or pin.get("to") is None:
            raise AnchorError(f"{self.scene} beat {beat} is not pinned")
        if pin_is_stale(pin, self.words):
            raise StalePinError(self.scene, beat)
        return pin

    def beat_range(self, beat: int) -> tuple[float, float]:
        pin = self.pin(beat)
        return self.words[pin["from"]]["start"], self.words[pin["to"]]["end"]

    def beat_at(self, t: float) -> int | None:
        """The pinned beat whose range holds t (the last one starting at or before t)."""
        found = None
        for n in self.beat_numbers():
            try:
                start, _ = self.beat_range(n)
            except (AnchorError, StalePinError):
                continue
            if start <= t + 1e-9:
                found = n
        return found

    def word_at(self, t: float) -> int | None:
        found = None
        for i, w in enumerate(self.words):
            if w["start"] <= t + 1e-9:
                found = i
        return found

    def find_phrase(self, phrase: str, from_word: int = 0) -> int:
        target = [_norm(w) for w in phrase.split()]
        target = [w for w in target if w]
        if not target:
            raise AnchorError("empty phrase")
        norm = [_norm(w["word"]) for w in self.words]
        for i in range(from_word, len(norm) - len(target) + 1):
            if norm[i : i + len(target)] == target:
                return i
        raise AnchorError(f"{self.scene}: phrase {phrase!r} not found")

    # anchors
    def resolve(self, at: dict[str, Any]) -> float:
        offset = float(at.get("offset", 0.0))
        if "seconds" in at:
            return float(at["seconds"]) + offset
        if "word" in at:
            i = at["word"]
            if not 0 <= i < len(self.words):
                raise AnchorError(f"{self.scene}: word {i} out of range ({len(self.words)} words)")
            return self.words[i]["start"] + offset
        if "beat" in at:
            start, end = self.beat_range(int(at["beat"]))
            return (end if at.get("edge") == "end" else start) + offset
        if "phrase" in at:
            from_word = 0
            if "after_beat" in at:
                from_word = self.pin(int(at["after_beat"]))["from"]
            return self.words[self.find_phrase(at["phrase"], from_word)]["start"] + offset
        raise AnchorError(f"bad anchor {at!r}")

    def anchoring_beat(self, at: dict[str, Any]) -> int:
        if "beat" in at:
            return int(at["beat"])
        beat = self.beat_at(self.resolve(at))
        if beat is None:
            raise AnchorError(f"{self.scene}: {at!r} is in no beat")
        return beat

    def run_time(self, action: dict[str, Any], default: float = 1.0) -> float:
        rt = action.get("run_time", default)
        if rt == "beat":
            _, end = self.beat_range(self.anchoring_beat(action["at"]))
            return max(end - self.resolve(action["at"]), 1 / 60)
        return float(rt)

    def anchor_for_time(self, t: float) -> dict[str, Any]:
        """The anchor a key set at t gets: the word under t plus an offset, so it survives
        regenerated audio with the same text."""
        i = self.word_at(t)
        if i is None:
            return {"seconds": round(t, 2)}
        off = round(t - self.words[i]["start"], 2)
        return {"word": i, "offset": off} if off else {"word": i}
