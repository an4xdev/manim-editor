# Studio — rules for the builder

Studio is a desktop editor for animated scenes rendered by Manim. `PLAN.md` is the spec:
formats, regexes and constants there are used exactly. `PIPELINE.md` is the author's cheat
sheet; keep it true.

- English in code, UI, on-screen text and docs; the author writes in Polish, reply in Polish.
- Any open decision or ambiguity is asked with the interactive question tool, recommended
  option first, before or during the work; never parked as a paragraph at the end of a reply.
- No feature beyond the plan without asking.
- Git: commit after every finished step, scope first (`studio: canvas drag`, `S03: apply
  author's notes`); a scene document is committed together with the beats it implements;
  the author's own edits to beats and pins are committed separately (`S02: author's beat
  edits`); look at `git status` first. Never rewrite history. The repository is private and
  the author works on `master`: push to `master` after each finished phase and keep CI green.
  `media/` and `*.wav` are ignored (except the demo's audio and sounds).
- Tests in `tests/` with pytest and plain asserts for the logic that can break silently:
  parsing, interpolation, anchors, overrides, template substitution, cache keys, cue
  grouping, karaoke marks. GUI tests are smoke tests only (pytest-qt, offscreen).
- Keep the two renderers' drawing functions next to each other per primitive in the
  review so they do not drift (`manim_scene.py` and `canvas.py`); when they disagree,
  Manim is right.
- When a decision in PLAN.md turns out wrong in practice, ask, then update PLAN.md.

## Commands

```
uv sync                                  # environment (add --extra tts for Kokoro)
uv run ruff check . && uv run ruff format --check .
uv run mypy studio
QT_QPA_PLATFORM=offscreen uv run pytest  # logic + GUI smoke tests
uv run pytest -m render                  # Manim renders of the demo (slow)
uv run studio-mcp                        # the MCP server (stdio), see .mcp.json
```

System packages: ffmpeg, cairo and pango (dev headers to build manimpango), and for Qt on
Linux libegl1 and libxkbcommon-x11-0.
