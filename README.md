# Studio

[![CI](https://github.com/an4xdev/manim-editor/actions/workflows/ci.yml/badge.svg)](https://github.com/an4xdev/manim-editor/actions/workflows/ci.yml)

A desktop editor for explainer videos animated with [Manim](https://www.manim.community/).
Every scene is a declarative JSON document that both the author (in the app) and Claude
(through files or the MCP server) edit. Scenes are timed to the voice-over word by word, laid
out for 16:9 and 9:16 from the same document, and rendered by Manim into the film, its
subtitles and chapters, and a vertical clip per scene.

![Studio](docs/screenshot.png)

## Features

- **Live canvas** of any moment of a scene: select, drag, scale and rotate. Edits become
  keyframes anchored to words, so they survive regenerated audio. Switch between 16:9 and 9:16
  with the safe zones shown as guides.
- **Timeline** with the words, beats and their pins, keys and actions per element, camera,
  sounds and the voice waveform. Space plays the voice-over with the canvas.
- **Exact preview**: a background Manim `-ql` render after every change, plus a still at the
  playhead.
- **Your own elements** (a router, a browser window, a packet…) built from primitives with
  parameters, in an element editor, reused across scenes and episodes.
- **Voice-over** with [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) on CPU, with word
  timings.
- **Export**: the film with a music bed ducked under the voice, an `.srt` and chapters, and
  1080×1920 clips with karaoke captions, either cropped per beat or from a vertical render.
- **Claude in the loop**: a skill for writing scenes, an MCP server with typed tools, "Ask
  Claude" prompts, and notes on scenes, beats, elements and keys. The app reloads files when
  Claude changes them and never merges silently.

## Requirements

- Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/)
- ffmpeg and ffprobe on `PATH`
- cairo and pango, with dev headers (Manim builds `manimpango`), e.g. on Ubuntu
  `sudo apt install ffmpeg libcairo2-dev libpango1.0-dev pkg-config`
- for Qt on Linux: `libegl1 libxkbcommon-x11-0 libxcb-cursor0`

## Quick start

```bash
uv sync                      # add --extra tts for Kokoro and its spaCy model
uv run studio demo           # open the demo episode in the app
uv run studio-check demo     # validate it (silent when clean)
uv run studio-build demo -q l
```

`studio-build` writes `demo/media/demo_480p15.mp4` with its `.srt` and `.chapters.txt`, and
`demo/media/shorts/S01.mp4`, `S02.mp4`.

## Command line

| Command | What it does |
|---|---|
| `studio <episode>` | the desktop app |
| `studio-tts <episode> [S01 …]` | voice-over from `lector.md` with Kokoro (`--extra tts`) |
| `studio-check <episode> [S01 \| name …] [--stills]` | one line per problem (scenes and thumbnails); `--stills` renders a frame per beat |
| `studio-render <episode> [S01 …] [-q l\|m\|h\|p\|k] [--format vertical] [--no-captions]` | Manim renders, then the joined film with `.srt` and chapters |
| `studio-shorts <episode> [S01 …] [-q h] [--cta "…"] [--join \| --join-only]` | 1080×1920 clips with title, karaoke captions and a CTA card; `--join` strings them into one film |
| `studio-build <episode> [-q l]` | missing audio, the film, the renders the clips need, the clips |
| `studio-thumbnail <episode> [name …]` | thumbnails from `thumbnails/*.json`: 1280×720 PNG (and 1080×1920 for 9:16) |
| `studio-mcp` | the MCP server (stdio) |

The whole workflow, from text to upload, is in [PIPELINE.md](PIPELINE.md).

## An episode

```
<episode>/
├── lector.md        voice-over, one "## SNN — Title" section per scene
├── animations.md    what is on screen; Studio rewrites only the "- Beats:" lists
├── timing.json      which words each beat is pinned to, plus notes
├── audio/           SNN.wav + SNN.json (word times)
├── scenes/SNN.json  the scene documents
├── elements/        (old) the episode's own elements; still read, overriding the library
├── style.json       palette, fonts, sizes, durations, music bed, shorts' `cta` and `caption_highlight`
├── sounds/  assets/
└── media/           renders (git-ignored)
```

The formats are specified in [PLAN.md](PLAN.md) and kept exactly, so episodes stay portable.
A scene document looks like this:

```json
{
 "id": "S02",
 "formats": ["horizontal"],
 "elements": [{"id": "home", "use": "router", "props": {"color": "network"}}],
 "tracks": [{"target": "home", "keys": [
  {"at": {"beat": 1}, "x": -3, "opacity": 0},
  {"at": {"phrase": "the router", "after_beat": 1}, "x": 0, "opacity": 1, "ease": "smooth"}
 ]}],
 "actions": [{"at": {"beat": 2}, "do": "indicate", "target": "home", "run_time": 0.6}]
}
```

## Working with Claude

- **Skill**: `.claude/skills/studio-scene/SKILL.md` teaches the scene format, anchors,
  elements and the loop: write the scene, check it, look at the stills, fix, commit.
- **MCP server**: `.mcp.json` registers `studio-mcp` for Claude Code in this repository. Its
  tools take the episode folder first:

  | Tool | |
  |---|---|
  | `list_scenes` | scenes with duration, target, stale audio and pins |
  | `get_scene` | document, beats, pins with seconds, words with times, style, available elements |
  | `write_scene` | validate, write with stable formatting, return the check problems |
  | `set_beats`, `pin_beat`, `set_note` | edit `animations.md` and `timing.json` (pins are renumbered) |
  | `get_element`, `save_element` | read and write elements (saved to the library) |
  | `check` | `studio-check` |
  | `render_still` | an exact Manim frame, returned as an image |
  | `render` | `studio-render`, returns the output paths |
  | `add_element`, `update_element`, `delete_element`, `make_element` | instances on the scene |
  | `set_key`, `move_key`, `delete_key` | keys (at seconds or an anchor; 9:16 overrides) |
  | `add_action`, `add_sound`, `set_camera_key`, `update_item`, `delete_item` | actions, sounds, camera keys |
  | `update_scene`, `new_thumbnail_doc` | formats, captions, duration, note; a blank thumbnail |
  | `add_beat`, `delete_beat`, `move_beat`, `reword_beat`, `nudge_pin` | beats as in the Beats panel |
  | `scene_state`, `list_elements`, `get_notes`, `ask_claude_prompt` | reading |
  | `list_backups`, `restore_backup` | the app's automatic backups |
  | `generate_audio`, `render_shorts`, `build`, `render_thumbnails` | the Export menu's tools |
  | `app_launch`, `app_status`, `app_open`, `app_seek`, `app_play`, `app_view`, `app_select`, `app_undo`, `app_resolve_conflict`, `app_preview`, `app_still`, `app_screenshot`, `app_log` | the running window |

  Claude Code starts the server itself (stdio) when it opens the repository; it does not start
  with the app. The `app_*` tools reach a Studio window open on the same episode through a
  local port it writes to `media/studio/app.json`; `app_launch` opens one.

  To use it elsewhere: `claude mcp add studio -- uv --directory /path/to/manim-editor run studio-mcp`.
- **In the app**, "Ask Claude" copies a ready prompt (draft the scene from its beats, apply
  the notes, review against beats and pins).

## Development

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy studio
QT_QPA_PLATFORM=offscreen uv run pytest   # logic and GUI smoke tests
uv run pytest -m render                   # Manim renders of the demo (slow)
```

CI runs all of these on every push to `master` and uploads the demo film and clips as an
artifact. Pushing a tag `v*` builds the desktop app with PyInstaller for Linux and Windows
and attaches it to a GitHub Release. The build runs renders and exports with the Python on
`PATH` (or `STUDIO_PYTHON`) that has `studio` and Manim installed.

The demo's voice-over is a stand-in made with espeak-ng (`demo/make_demo_audio.py`); run
`uv run --extra tts studio-tts demo` to replace it with Kokoro.

## Layout

```
studio/
├── episode.py  model.py  anchors.py  evaluate.py   files, documents, timing, interpolation
├── manim_scene.py  render.py  shorts.py  build.py  Manim backend and export
├── check.py  tts.py  subtitles.py  mcp_server.py   tools
├── edits.py  bridge.py                             editor operations; the way into the app
├── app.py  session.py  canvas.py  timeline.py      the desktop app
├── properties.py  preview.py  elements.py  theme.py  bridge_server.py
├── schema/   library/
demo/         a small episode used by the tests
tests/        pytest
```
