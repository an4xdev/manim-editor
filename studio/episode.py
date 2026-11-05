"""Read and write the episode files: lector.md, animations.md, timing.json, audio/*.json.

Formats are fixed by PLAN.md so an episode folder stays portable between projects.
Every write is atomic (temp file + os.replace); beat saves carry the version they were
loaded at and are refused when the file changed since.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SECTION_RE = re.compile(r"^## (S\d\d) .*?\n(.*?)(?=^## |\Z)", flags=re.S | re.M)
TITLE_RE = re.compile(r"^## (S\d\d) — (.+)$", flags=re.M)
TARGET_RE = re.compile(r"^\| (S\d\d) \| (\d+) s \|", flags=re.M)
HEADING_RE = re.compile(r"^## (S\d\d) .*$")
THUMB_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")  # thumbnails/<id>.json; scenes are SNN
TARGET_TOLERANCE = 0.15  # a recording further off its target than this is flagged


class ConflictError(RuntimeError):
    """The file changed on disk since it was loaded."""


class StalePinError(ValueError):
    """A pin's quoted words no longer match the scene's words."""

    def __init__(self, scene: str, beat: int | str, message: str = ""):
        self.scene = scene
        self.beat = int(beat)
        super().__init__(message or f"{scene} beat {beat}: stale pin, re-pin it")


def normalize(text: str) -> str:
    return " ".join(text.split())


def atomic_write(path: Path | str, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def dump_json(data: Any) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------- lector.md


def parse_lector(text: str) -> dict[str, str]:
    """Scene id -> section body (stripped)."""
    return {sid: body.strip() for sid, body in SECTION_RE.findall(text)}


def parse_titles(text: str) -> dict[str, str]:
    return {sid: title.strip() for sid, title in TITLE_RE.findall(text)}


def parse_targets(text: str) -> dict[str, int]:
    return {sid: int(sec) for sid, sec in TARGET_RE.findall(text)}


def paragraphs(body: str) -> list[str]:
    """Paragraphs of a section, each normalized; a blank line separates them."""
    return [normalize(p) for p in re.split(r"\n\s*\n", body) if p.strip()]


# ---------------------------------------------------------------- animations.md


@dataclass
class _Section:
    scene: str
    start: int  # line index of the heading
    end: int  # line index after the last line of the section


def _animation_sections(lines: list[str]) -> list[_Section]:
    sections: list[_Section] = []
    current: _Section | None = None
    for i, line in enumerate(lines):
        if line.startswith("## ") or line.startswith("---"):
            if current:
                current.end = i
                sections.append(current)
                current = None
            m = HEADING_RE.match(line)
            if m:
                current = _Section(m.group(1), i, len(lines))
    if current:
        sections.append(current)
    return sections


def _beats_block(lines: list[str], sec: _Section) -> tuple[int, int] | None:
    """(first list line, end) of the Beats list inside a section, or None."""
    for i in range(sec.start + 1, sec.end):
        if lines[i].rstrip() == "- Beats:":
            j = i + 1
            while j < sec.end and not lines[j].startswith("- "):
                j += 1
            # trailing blank lines are not part of the list
            while j > i + 1 and not lines[j - 1].strip():
                j -= 1
            return i + 1, j
    return None


def parse_beats(text: str) -> dict[str, list[str]]:
    """Scene id -> beat texts; continuation lines are joined with newlines."""
    lines = text.split("\n")
    out: dict[str, list[str]] = {}
    for sec in _animation_sections(lines):
        block = _beats_block(lines, sec)
        beats: list[str] = []
        if block:
            for line in lines[block[0] : block[1]]:
                m = re.match(r"^  \d+\. (.*)$", line)
                if m:
                    beats.append(m.group(1).rstrip())
                elif line.startswith("     ") and beats:
                    beats[-1] += "\n" + line[5:].rstrip()
        out[sec.scene] = beats
    return out


def format_beats(beats: list[str]) -> list[str]:
    lines: list[str] = []
    for n, beat in enumerate(beats, 1):
        first, *rest = beat.split("\n")
        lines.append(f"  {n}. {first}")
        lines.extend(f"     {r}" for r in rest)
    return lines


def set_beats(text: str, scene: str, beats: list[str]) -> str:
    """Rewrite only the Beats list of one scene; everything else is kept byte for byte."""
    if any(not b.strip() for b in beats):
        raise ValueError(f"{scene}: a beat may not be empty")
    lines = text.split("\n")
    for sec in _animation_sections(lines):
        if sec.scene != scene:
            continue
        block = _beats_block(lines, sec)
        if block:
            lines[block[0] : block[1]] = format_beats(beats)
        else:
            end = sec.end
            while end > sec.start + 1 and not lines[end - 1].strip():
                end -= 1
            lines[end:end] = ["- Beats:", *format_beats(beats)]
        return "\n".join(lines)
    raise KeyError(f"{scene} has no section in animations.md")


def beats_version(beats: list[str]) -> str:
    return hashlib.sha1(json.dumps(beats).encode()).hexdigest()


# ---------------------------------------------------------------- timing.json


def pin_text(words: list[dict], start: int, end: int) -> str:
    return " ".join(w["word"] for w in words[start : end + 1])


def pin_is_stale(pin: dict, words: list[dict]) -> bool:
    if pin.get("from") is None or pin.get("to") is None:
        return False
    a, b = pin["from"], pin["to"]
    if a < 0 or b < a or b >= len(words):
        return True
    return pin_text(words, a, b) != pin.get("text", "")


def renumber_pins(pins: dict[str, dict], order: list[int | None]) -> dict[str, dict]:
    """New pins after a beat edit. `order[i]` is the old number (1-based) of new beat i+1,
    or None for an added beat."""
    out: dict[str, dict] = {}
    for i, old in enumerate(order, 1):
        if old is not None and str(old) in pins:
            out[str(i)] = pins[str(old)]
        else:
            out[str(i)] = {"from": None, "to": None, "text": "", "note": ""}
    return out


# ---------------------------------------------------------------- the episode


@dataclass
class Episode:
    root: Path
    _versions: dict[str, str] = field(default_factory=dict)

    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self._versions = {}

    # paths
    @property
    def name(self) -> str:
        return self.root.name

    @property
    def lector_path(self) -> Path:
        return self.root / "lector.md"

    @property
    def animations_path(self) -> Path:
        return self.root / "animations.md"

    @property
    def timing_path(self) -> Path:
        return self.root / "timing.json"

    @property
    def media(self) -> Path:
        return self.root / "media"

    def scene_path(self, scene: str) -> Path:
        """scenes/SNN.json, or thumbnails/<id>.json for a thumbnail id."""
        if is_thumbnail(scene):
            return self.root / "thumbnails" / f"{scene}.json"
        return self.root / "scenes" / f"{scene}.json"

    def thumbnails(self) -> list[str]:
        """Thumbnail documents in thumbnails/, sorted."""
        folder = self.root / "thumbnails"
        return sorted(p.stem for p in folder.glob("*.json") if is_thumbnail(p.stem))

    def thumbnail_png(self, thumb: str, fmt: str = "horizontal") -> Path:
        suffix = "" if fmt == "horizontal" else f"_{fmt}"
        return self.media / "thumbnails" / f"{thumb}{suffix}.png"

    def audio_dir(self, fmt: str = "horizontal") -> Path:
        """audio/, or audio_shorts/ for the vertical format when style.json has `voice_shorts`."""
        if fmt == "vertical" and self.style().get("voice_shorts"):
            return self.root / "audio_shorts"
        return self.root / "audio"

    def audio_wav(self, scene: str, fmt: str = "horizontal") -> Path:
        return self.audio_dir(fmt) / f"{scene}.wav"

    def audio_json(self, scene: str, fmt: str = "horizontal") -> Path:
        return self.audio_dir(fmt) / f"{scene}.json"

    def _read(self, path: Path) -> str:
        return path.read_text(encoding="utf-8") if path.exists() else ""

    # lector
    def lector(self) -> dict[str, str]:
        return parse_lector(self._read(self.lector_path))

    def titles(self) -> dict[str, str]:
        return parse_titles(self._read(self.lector_path))

    def targets(self) -> dict[str, int]:
        return parse_targets(self._read(self.lector_path))

    # scenes
    def scenes(self) -> list[str]:
        """Scenes with a section in both lector.md and animations.md, in lector order."""
        beats = self.all_beats()
        return [s for s in self.lector() if s in beats]

    # beats
    def all_beats(self) -> dict[str, list[str]]:
        return parse_beats(self._read(self.animations_path))

    def beats(self, scene: str) -> list[str]:
        beats = self.all_beats().get(scene, [])
        self._versions[scene] = beats_version(beats)
        return beats

    def save_beats(self, scene: str, beats: list[str], version: str | None = None) -> str:
        current = self.all_beats().get(scene, [])
        expected = version if version is not None else self._versions.get(scene)
        if expected is not None and beats_version(current) != expected:
            raise ConflictError(f"{scene}: animations.md changed on disk since it was loaded")
        atomic_write(
            self.animations_path, set_beats(self._read(self.animations_path), scene, beats)
        )
        self._versions[scene] = beats_version(beats)
        return self._versions[scene]

    # timing
    def timing(self) -> dict[str, Any]:
        text = self._read(self.timing_path)
        return json.loads(text) if text.strip() else {}

    def scene_timing(self, scene: str) -> dict[str, Any]:
        t = self.timing().get(scene) or {}
        t.setdefault("beats", {})
        t.setdefault("note", "")
        return t

    def save_scene_timing(self, scene: str, data: dict[str, Any]) -> None:
        timing = self.timing()
        timing[scene] = data
        atomic_write(self.timing_path, dump_json(timing))

    # audio
    def words(self, scene: str, fmt: str = "horizontal") -> dict[str, Any] | None:
        p = self.audio_json(scene, fmt)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def audio_stale(self, scene: str, fmt: str = "horizontal") -> bool:
        data = self.words(scene, fmt)
        if data is None:
            return True
        return data.get("text") != normalize(self.lector().get(scene, ""))

    def length_warning(self, scene: str) -> str | None:
        """'25% short of the 14 s target' when the voice is off its target, else None."""
        data, target = self.words(scene), self.targets().get(scene)
        if data is None or not target:
            return None
        off = length_off_target(float(data["duration"]), target)
        return None if off is None else off_target_text(off, target)

    def stale_pins(self, scene: str) -> list[int]:
        data = self.words(scene)
        words = data["words"] if data else []
        pins = self.scene_timing(scene)["beats"]
        return sorted(int(n) for n, p in pins.items() if pin_is_stale(p, words))

    # style
    def style(self) -> dict[str, Any]:
        p = self.root / "style.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def set_style(self, **values: str) -> None:
        """Set top-level string values in style.json, keeping the rest of the file as written."""
        p = self.root / "style.json"
        text = p.read_text(encoding="utf-8") if p.exists() else "{\n}\n"
        for key, value in values.items():
            pair = f"{json.dumps(key)}: {json.dumps(value)}"
            pattern = re.compile(
                rf'^(\s*){re.escape(json.dumps(key))}\s*:\s*"(?:[^"\\]|\\.)*"', re.M
            )
            m = pattern.search(text)
            if m:
                text = text[: m.start()] + m.group(1) + pair + text[m.end() :]
            else:
                comma = "," if json.loads(text) else ""
                brace = text.index("{") + 1
                text = f"{text[:brace]}\n {pair}{comma}{text[brace:]}"
        json.loads(text)  # still valid
        p.write_text(text, encoding="utf-8")


def length_off_target(duration: float, target: float) -> float | None:
    """The relative difference (-0.25 = 25 % short) when beyond TARGET_TOLERANCE, else None."""
    if target <= 0:
        return None
    off = (duration - target) / target
    return off if abs(off) > TARGET_TOLERANCE else None


def off_target_text(off: float, target: float) -> str:
    return f"{abs(off):.0%} {'short of' if off < 0 else 'over'} the {target:g} s target"


def is_thumbnail(doc_id: str) -> bool:
    return bool(THUMB_ID_RE.match(doc_id))
