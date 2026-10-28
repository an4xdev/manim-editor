# Studio: a desktop editor for animated scenes

A plan for the LLM that builds it, in a **new, empty repository**. Nothing from the project
this plan came from (an explainer YouTube channel animated with hand-written Manim code) is
available to you: no code, no episodes. Everything you need from it is described here: the
episode file formats, the voice-over, beat pinning, rendering and export. Where this plan
gives a format, a regex or a constant, use it exactly, so episodes stay portable between
the two projects. Build phase by phase; each phase ends with green tests and CI, a commit
and a push to `master`.

## Goal

A video is a series of **episodes**; an episode is a series of **scenes** (`S01`, `S02`, …),
each with its own voice-over. Studio makes every scene a **JSON document** that both the
author and Claude edit:

- **Claude** drafts the first version of a scene from its beats (`animations.md`) and pins
  (`timing.json`), as a file. The author tweaks it in the app.
- **The author** can also design a scene from nothing in the app: place elements, move
  them on a live canvas, set keyframes on a timeline under the voice-over.
- **The author's own elements** (a router, a browser window, a packet) are built once in
  the app from primitives and reused in every scene and episode.
- Every scene is laid out for **16:9 (the film) and 9:16 (Shorts)** from the same
  document; the vertical layout may override positions per keyframe.
- **Sound**: the voice-over per scene (generated locally with Kokoro), plus sound effects
  and music placed on the timeline.
- **Subtitles**: an `.srt` and chapters for the film, a caption line in the film, karaoke
  captions in the vertical clips.
- **Preview**: an approximate live canvas for editing, and a real **Manim low-quality
  render** (`-ql`) beside it, refreshed in the background, played with the sound.
  The final film is rendered by Manim.

Decisions already made by the author (do not reopen them):

| Question | Decision |
|---|---|
| Source of truth for a scene | declarative JSON (no code blocks inside it) |
| App | desktop, Python ≥ 3.12, uv environment |
| Preview | live canvas (approximate) + background Manim `-ql` render (exact) |
| Final render | Manim (Community Edition ≥ 0.22) |
| Voice | Kokoro (local, Apache 2.0), on CPU |
| AI | Claude Code edits the files; the app watches them and reloads. No API calls from the app |
| Episode files | the formats below, unchanged, so an episode folder can move between projects |
| Hand-written Manim scenes (`sNN_*.py`) | out of scope; every scene is a JSON document |

Stack: **PySide6** (Qt Widgets, a `QPainter` canvas widget, `QMediaPlayer` + `QAudioOutput`
for playback, `QFileSystemWatcher`, `QUndoStack`, `QProcess` for background renders; the
voice waveform is painted with `QPainter` using the timeline's own time-to-x mapping, so its
playhead lines up with the timeline's to the pixel — a separate pyqtgraph plot drifted),
**qtawesome** (icons), `manim`,
`soundfile`, `numpy`, `jsonschema`, `mcp` (the MCP server for Claude). Kokoro is the optional extra `[tts]` (torch is heavy;
CI never installs it). ffmpeg and ffprobe on `PATH`; Manim needs cairo and pango.
Dev: `pytest`, `pytest-qt`, `ruff`, `mypy`; build: `pyinstaller`.
Nothing else without asking.

## Repository layout

```
studio/                       repository root
├── CLAUDE.md                 written in phase 1 from "Rules for the builder" below
├── PLAN.md                   this file
├── PIPELINE.md               the author's cheat sheet: every command from text to upload; keep it true
├── pyproject.toml            uv; console scripts below
├── studio/
│   ├── episode.py            read/write the episode files (formats below); atomic writes; conflict check
│   ├── tts.py                `studio-tts <episode> [S01 ...]`: lector.md → audio/*.wav + *.json
│   ├── model.py              load/save/validate scene + element JSON; stable formatting
│   ├── anchors.py            anchor → seconds, stale-pin errors, wait_until
│   ├── evaluate.py           state_at(scene, t, format): every element's properties at time t
│   ├── manim_scene.py        JsonScene(Scene): builds a Manim scene from a scene document
│   ├── render.py             `studio-render <episode> [S01 ...] [-q l] [--format ...] [--no-captions]`
│   ├── shorts.py             `studio-shorts <episode> [S01 ...] [-q h] [--cta "..."]`
│   ├── build.py              `studio-build <episode> [-q l] [--cta "..."]`: missing audio + film + clips
│   ├── check.py              `studio-check <episode> [S01 ...] [--stills]`: validation for Claude
│   ├── mcp_server.py         `studio-mcp`: MCP server (stdio) with typed tools for Claude
│   ├── edits.py              the editor's operations on a document and its beats, without Qt
│   ├── bridge.py             the MCP server's way into a running window (client, no Qt)
│   ├── bridge_server.py      the window's side: a local TCP server for the app_* tools
│   ├── app.py                `studio <episode>`: the desktop app
│   ├── canvas.py             Qt drawing of state_at(); selection, drag, handles
│   ├── theme.py              colour tokens, QSS, icons (see *Look and feel*)
│   ├── subtitles.py          group_words, .srt, chapters, karaoke marks (shared by render and shorts)
│   ├── timeline.py           words, beats, keyframes, audio clips, playhead
│   ├── preview.py            background -ql render, cache, synced playback
│   ├── schema/scene.schema.json, element.schema.json
│   └── library/              built-in elements (JSON), one file each
├── demo/                     a small episode used by every phase (phase 1)
├── README.md
├── .mcp.json                 registers studio-mcp for Claude Code
├── .claude/skills/studio-scene/SKILL.md
├── .github/workflows/        ci.yml (lint, types, tests, demo render), release.yml (tag v*)
├── studio.spec               PyInstaller spec for the desktop build
└── tests/                    pytest: logic tests, pytest-qt smoke tests, `render`-marked tests
```

Episodes live wherever the author keeps them; every command takes the episode folder as
its first argument.

## The episode folder

```
<episode>/
├── lector.md        voice-over text, one section per scene (the author's; Studio reads it)
├── animations.md    what is on screen per scene; Studio reads and rewrites only the Beats lists
├── timing.json      which words each beat is pinned to, plus notes
├── audio/           <scene>.wav + <scene>.json (word times), generated
├── scenes/SNN.json  the scene documents
├── thumbnails/*.json  thumbnail documents (one frame, same format, lowercase names)
├── elements/*.json  the episode's own elements; override library/ by id
├── style.json       palette, fonts, sizes, standard durations, music bed
├── sounds/          sound effects and music; source and licence noted in animations.md
├── assets/          images and SVGs a scene uses
└── media/           renders (generated, git-ignored, as are *.wav)
```

The same scene ID means the same scene in every file. A scene exists for Studio when it
has a section in both `lector.md` and `animations.md`.

### lector.md

Free text, plus one section per scene. A section starts with a level-2 heading
`## SNN — Title` (an em dash) and runs to the next `## ` or the end of the file.

```python
sections = re.findall(
    r"^## (S\d\d) .*?\n(.*?)(?=^## |\Z)", text, flags=re.S | re.M
)  # {id: body.strip()}
titles = re.findall(r"^## (S\d\d) — (.+)$", text, flags=re.M)  # chapter titles
targets = re.findall(
    r"^\| (S\d\d) \| (\d+) s \|", text, flags=re.M
)  # optional table: target seconds
```

Paragraphs are separated by a blank line; a paragraph break is a pause in the voice-over.
`normalize(text) = " ".join(text.split())`.

### audio/SNN.json (word times)

```json
{"text": "<normalize(section)>", "duration": 37.45,
 "words": [{"word": "You", "start": 0.38, "end": 0.5, "paragraph": 0}, ...]}
```

Words are whitespace-separated with punctuation attached, times in seconds rounded to
0.01, `paragraph` is the index of the paragraph. The audio is **stale** when `text` differs
from `normalize` of the current section.

`tts.py`: `KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M", device="cpu")`, voice
and speed as constants at the top (`VOICE = "am_michael"`, `SPEED = 1.0`), 24 kHz.
Each paragraph is fed to the pipeline separately; 0.6 s of silence between paragraphs (not
after the last). Kokoro reports token times itself (`result.tokens`, `start_ts`/`end_ts`,
`whitespace`): merge tokens into words up to each token with whitespace; a word with no
times takes the previous word's end. Times are offset by the samples written so far.
Print each scene's real duration next to its target. CPU on purpose: CUDA crashed
intermittently on the author's machine.

### animations.md (beats)

Free text, plus one section per scene starting with `## SNN — Title`; a section ends at
the next `## ` or a line starting with `---`. Inside, a bullet `- Beats:` holds a numbered
list, indented two spaces; continuation lines are indented five; the list ends at the next
line starting with `- `.

```
- Beats:
  1. Fade from black, fast: the window must be readable by the first word.
     The cursor glides to the button and clicks on the word "click".
  2. A timer readout appears to the right of the window and counts `0.0 s` → `0.2 s`.
- On-screen text: ...
```

A beat is what the viewer sees while one stretch of words is spoken. Together the beats
of a scene cover its whole narration. Studio rewrites only these lists (renumbered from 1)
and never touches anything else in the file. Writing is atomic (temp file + `os.replace`).
A scene's **version** is `sha1(json.dumps(beat texts))`; a save carries the version it was
loaded at and is refused if the file changed since (see *Files are the state*).

### timing.json (pins and notes)

```json
{
 "S01": {
  "beats": {
   "1": {"from": 0, "to": 3, "text": "You click a button.", "note": ""},
   "2": {"from": null, "to": null, "text": "", "note": "make it slower"}
  },
  "note": ""
 }
}
```

`from`/`to` are inclusive word indexes into `audio/SNN.json`; `text` is the quoted words
joined by single spaces. Pins store indexes and words, never seconds, so regenerated audio
with the same text keeps them. A pin whose words no longer match is **stale**: it is an
error naming the scene and beat, and the scene refuses to render until re-pinned. `null`
means not pinned. Notes are requests to Claude. Written with `indent=1`,
`ensure_ascii=False`, trailing newline. When beats are added, removed or reordered, the
pins are renumbered with them.

## The scene document

Coordinates are Manim units, origin at the centre, y up. The frame is 8 units high:
16:9 is 14.222 wide, 9:16 is 4.5 wide. Colours are hex or a name from `style.json`.
Write JSON with `indent=1`, keys in schema order, `ensure_ascii=False`, so diffs stay
readable and git is the history of changes.

```json
{
 "id": "S07",
 "formats": ["horizontal", "vertical"],
 "duration": null,
 "elements": [
  {"id": "home", "use": "router", "props": {"color": "network"}, "note": ""},
  {"id": "title", "use": "text", "props": {"text": "Routing", "size": 36}}
 ],
 "tracks": [
  {"target": "home", "keys": [
   {"at": {"beat": 2}, "x": -3, "y": 0, "opacity": 0},
   {"at": {"beat": 2, "edge": "start", "offset": 0.4}, "opacity": 1, "ease": "smooth",
    "vertical": {"x": 0, "y": 1.5, "scale": 0.7}}
  ]}
 ],
 "actions": [
  {"at": {"phrase": "the router", "after_beat": 3}, "do": "indicate", "target": "home", "run_time": 0.6},
  {"at": {"beat": 4}, "do": "create", "target": "title", "run_time": "beat"}
 ],
 "camera": {"keys": [{"at": {"beat": 5}, "x": 2, "zoom": 1.5, "ease": "smooth"}]},
 "audio": [
  {"file": "sounds/click.wav", "at": {"word": 3}, "gain": -6}
 ],
 "captions": {"horizontal": "line", "vertical": "karaoke"},
 "note": ""
}
```

- **Elements** are instances: `use` names a primitive or a library element, `props` fill its
  parameters. A group primitive nests children (`children: [...]`) with local transforms.
- **Tracks** hold keyframes of animatable properties: `x, y, scale, rotation, opacity,
  fill, stroke, stroke_width` and any numeric prop of the element. Between keys the value is
  interpolated with `ease` (`linear`, `smooth`, `in`, `out`, `there_and_back`; the names of
  Manim's rate functions). Before the first key an element is not on screen unless its first
  key is at `{"seconds": 0}`.
- **Per-format overrides**: a key's `vertical` (or `horizontal`) object replaces any of its
  values for that format only. Nothing else differs between formats.
- **Actions** are the effects that are not property curves: `create`, `write`, `fade_in`,
  `fade_out`, `grow`, `indicate`, `transform` (into another element, `into: id`),
  `move_along` (a path element), `counter` (a number counting, e.g. a timer `0.0 s` →
  `0.2 s`). Each maps to one Manim animation; `run_time: "beat"` means until the end of the
  anchoring beat.
- **Anchors** (`at`): `{"seconds": 1.2}`, `{"word": 14}` (index into the scene's words),
  `{"beat": 3, "edge": "start"|"end", "offset": 0.2}` (default edge `start`),
  `{"phrase": "...", "after_beat": 2}`. A beat's start is its first word's `start`, its end
  its last word's `end`. A phrase resolves to the start of its first word-aligned
  occurrence in the joined words at or after the given beat's start; not found is an error.
  A stale pin is an error naming the beat.
- **Duration** is the voice-over's length; `duration` is only for a scene with no narration.
- **Notes**: `note` on the scene, an element or a key, for requests to Claude.

### How JsonScene draws

Every frame one updater rebuilds the picture from `state_at` (primitives are cached by their
props), and actions are drawn by Manim's own animation classes interpolated to the
evaluator's progress. So `wait_until` only splits the waits at action starts; the scene
tells Manim that nothing is static, so no frame is frozen into its background.

## Elements: primitives and the author's own

Primitives: `rect` (corner radius), `circle`, `dot`, `line`, `arrow`, `polygon`, `path`
(points, optional dashed), `text` (sans), `mono`, `image` (file in `assets/`), `svg`,
`group`. Each has a fixed prop list in `element.schema.json`, and one function in
`manim_scene.py` and one in `canvas.py` that draws it.

A **library element** is a group of primitives with declared parameters:

```json
{
 "id": "router",
 "params": {"color": {"type": "color", "default": "network"}, "lights": {"type": "int", "default": 3}},
 "children": [
  {"id": "body", "use": "rect", "props": {"width": 1.3, "height": 0.4, "corner": 0.08, "stroke": "$color"}},
  {"id": "light", "use": "dot", "repeat": "$lights", "spread": {"x": [-0.3, 0.3]}, "props": {"radius": 0.04, "fill": "$color"}}
 ]
}
```

`$name` substitutes a parameter; `repeat` + `spread` lays out copies evenly. Keep the
template language to these two; anything more is a new primitive. Tracks may target a
child (`"target": "home.body"`), so an element's parts can move on their own.

The app has an **element editor**: the same canvas on one element, a child list, a
parameter table, "Save to episode" / "Save to library". "Make element from selection"
turns selected instances in a scene into a new element.

## style.json

The episode's visual language as data; scenes refer to its names, never repeat values.

```json
{
 "background": "#0E1116",
 "text": "#E6E6E6",
 "colors": {"hardware": "#F28C28", "network": "#3DD68C", "panel": "#151A21"},
 "fonts": {"sans": "sans-serif", "mono": "monospace"},
 "sizes": {"label": 22, "caption": 30, "caption_buff": 0.4, "stroke": 3, "dim": 0.4},
 "durations": {"fade": 0.4, "move": 0.8, "zoom": 1.0},
 "music": {"file": "sounds/bed.mp3", "gain": -18, "duck": -12}
}
```

`demo/style.json` uses these values. `music` is optional.

## Evaluation: one function, two renderers

`evaluate.state_at(scene, t, format) -> {element path: properties}` is the only place
that interpolates keyframes. The canvas calls it every frame. `JsonScene` uses it too:
property tracks are applied by one updater driven by the scene time, so both renderers put
things in the same place at the same moment. Actions are native Manim animations in
`JsonScene` (scheduled at their resolved time with `wait_until`) and simple approximations
on the canvas (`create` = stroke drawn by progress, `write` = text revealed by
characters, `indicate` = scale pulse). Text metrics differ (Pango vs Qt): that is what the
`-ql` preview is for; say so in the app's status bar when the canvas shows text.

`wait_until(scene, t)`: wait the remaining time if it is more than one frame; if the scene
is already more than 0.1 s past `t`, log the warning `<Class> is <x> s late at <t> s`
(`render.py` collects these lines from the log and prints them).

`JsonScene` reads `SCENE_JSON`, `FORMAT` and `CAPTIONS` from the environment (Manim passes
no parameters of ours to a scene) and sets `config.pixel_width/pixel_height/frame_width`
for the format. Background from `style.json`. Voice: `add_sound(audio/SNN.wav)` at 0.
Effects: `add_sound(file, time_offset=..., gain=...)`. Caption line (`captions.horizontal:
"line"`): the subtitle cue being spoken (see *Subtitles*), sans, `sizes.caption`, at the
bottom edge with `sizes.caption_buff`; with `CAPTIONS=0` it is created with opacity 0, so
its animations and the timing are unchanged.

## The app

```
┌ scenes ┬──────────── canvas (16:9 | 9:16) ────────────┬ properties ┐
│ S01  ● │                                               │ id  home   │
│ S02    │        [Browser]        o                     │ use router │
│ ...    │                                               │ color  ... │
│ elements│                                              │ key @ b2   │
│ router  ├────────── Manim -ql preview (toggle/split) ──┤ x -3  y 0  │
├─────────┴──────────────────────────────────────────────┴────────────┤
│ words  You click a button. A fraction of a second later, ...        │
│ beats  |──1──|────2────|──3──|                                       │
│ home   ◆        ◆   ◆                                                │
│ camera      ◆                                                        │
│ audio  ▁▂▅▇▅▂ voice   ▌click                                         │
└──────────────────────────────────────────────────────────────────────┘
```

- **Scene list**: each scene with its title, its duration next to its target, a mark when
  its audio is stale or a pin is stale.
- **Canvas**: frame outline of the chosen format, safe zones of the vertical clip (title
  area above, caption area below: from the `shorts.py` constants) drawn as guides. Click to
  select, drag to move, handles to scale and rotate. Moving an element with the playhead
  on a key changes that key; elsewhere it adds a key at the playhead (anchored to the word
  under the playhead, so it survives regenerated audio). In 9:16 the change goes into the
  key's `vertical` override.
- **Timeline**: the scene's words on a time axis, beats as ranges, one row per element with
  its keys and actions, camera row, audio row with the voice waveform and effect clips. Keys
  snap to word starts and beat edges. Space plays voice and canvas together; scrubbing moves
  both. Beat editing:
  - select a range of words and pin a beat to it; resize a pin by dragging its edges or
    with start / end / move buttons (nudge by one word);
  - add, reword, reorder and delete beats (rewrites `animations.md` and renumbers the pins
    in `timing.json`); a beat may not be empty;
  - play a beat's range; follow the playhead while playing;
  - a note per beat and per scene;
  - stale pins flagged on the beat, with their old quoted words.
- **Properties**: the selected element's props and the selected key's values and ease,
  plus `note` fields.
- **Preview**: after each save, debounced 2 s (both switchable in Preferences; with auto
  preview off only the "Render preview" button renders, view buttons never do), a
  `QProcess` renders the scene with
  `manim -ql` into `<episode>/media/studio/` (cache keyed by a hash of the scene, the
  elements it uses, `style.json`, the pins and the audio json). The player shows it
  synced to the playhead. A "Still at playhead" button renders one frame (`manim -s` with the
  scene cut at t) for a fast exact look. Render errors and "late" warnings go to a log panel.
  Video frames are drawn through a `QVideoSink` into a label, never a `QVideoWidget` (its
  native window breaks canvas drags on Wayland).
- **Properties safety**: the wheel edits a field only when it has focus, a padlock makes the
  panel read-only, a changed field offers ↶ to put back its previous value (an undoable edit).
- **Preferences** (Edit → Preferences…, `QSettings`): auto preview, preview delay, export
  quality, wheel needs focus, scene backup interval, log level, log folder.
- **Logs**: `studio.log` (rotating) and `crash.log` (faulthandler) in the app data folder
  or the folder chosen in Preferences (applied at once; `STUDIO_LOG_DIR` overrides both); uncaught exceptions and Qt warnings go there, warnings also
  to the Log panel; Help → Open log folder.
- **Files are the state**: autosave each change (atomic write; no save command, no save
  prompt; the status bar shows when it was last written), `QUndoStack` for undo; a backup of
  the scene (document, beats, pins) before the first edit and every N edits (Preferences,
  default 10) in `media/studio/backups/<scene>/`, last 20 kept, File → Restore backup…,
  `QFileSystemWatcher` reloads a file Claude changed. If the author has unsaved edits to
  that scene, show a red banner: keep mine / take disk. Never merge silently.
- **"Ask Claude"** button: copies a ready prompt to the clipboard (episode, scene ID,
  selection, notes; e.g. "Draft S07.json from its beats" or "Apply the notes in S07").
  Nothing else talks to AI.
- **Voice**: "Regenerate audio" for the selected scene runs `tts.py` in a `QProcess`.
- **Export menu**: runs `render.py` / `shorts.py` / `build.py` with the chosen format and
  quality, shows their output.

## Look and feel

One dark theme, built in `theme.py` from a single dict of tokens and applied as a QSS
stylesheet plus a matching `QPalette`:

| token | value | use |
|---|---|---|
| `bg` | `#0E1116` | window, canvas surround |
| `panel` | `#151A21` | docks, timeline rows |
| `panel_alt` | `#1B222B` | headers, hovered rows |
| `border` | `#262E39` | 1 px separators |
| `text` | `#E6E6E6` | text |
| `muted` | `#8B95A3` | secondary text, unspoken words |
| `accent` | `#3DD68C` | selection, playhead, primary buttons |
| `warn` | `#F2B84B` | stale audio / stale pin marks |
| `error` | `#F25F5C` | conflict banner, errors |

UI font Inter → Noto Sans → system sans, 10 pt; mono for times and ids. 6 px corner radii,
flat buttons with `mdi6` icons from qtawesome, panels as `QDockWidget`s the author can
rearrange (layout remembered with `QSettings`). Beats are coloured from a fixed 6-colour
cycle so neighbours differ. The canvas surround is `bg`, the frame itself uses the episode's
`style.json` background, so what is seen is what Manim draws.

## Sound

- Voice-over: `tts.py`, one wav per scene.
- Effects: `audio` entries in the scene, anchored like keys, `gain` in dB; mixed by Manim's
  `add_sound`, so the scene's mp4 already has them.
- Music: one optional bed for the whole film, declared in `style.json`, mixed by
  `render.py` at the join with ffmpeg (`sidechaincompress` on the voice to duck it by
  `duck` dB). The vertical clips take the same bed cut to the scene's time.
- The app plays the voice and effects (`QMediaPlayer` per clip, started from the playhead);
  music is heard in the `-ql` preview only.

## Subtitles and captions

Cues come from the word times. `group_words(words, line_chars)`: add words to the current
cue; close it after a word when it is the last word, or the next word is in another
paragraph, or adding the next word would exceed `2 * line_chars`, or the word ends a
sentence (last character, ignoring trailing `"')`, is one of `.?!`) and the cue is at
least 25 characters long. A cue runs from its first word's `start` to its last word's `end`.

- **`.srt`**: `line_chars = 42`, text wrapped at 42 (`textwrap.fill`), times
  `HH:MM:SS,mmm`, every scene's cues shifted by the scene's start in the film.
- **Chapters**: `<episode>_<quality>.chapters.txt`, one line per scene `M:SS Title`
  (title from the `lector.md` heading), the first at `0:00`.
- **Film caption line**: per scene, `captions.horizontal`: `"line"` or `"none"`.
- **Vertical**: `captions.vertical`: `"karaoke"` or `"none"` (see below).
- The canvas draws the caption areas so nothing important is placed under them.
- In the 9:16 frame the vertical clip's title area is everything above the top of the
  `shorts.py` picture square (`PICTURE_Y - 540` px) and the caption area everything below its
  bottom plus `CAPTION_GAP`; a vertical render fills the whole 1080×1920 clip and the title
  and captions are drawn over those areas.

## Render and export

- `render.py`: Manim qualities `{"l": "480p15", "m": "720p30", "h": "1080p60", "p":
  "1440p60", "k": "2160p60"}`, default `k`. Renders the given scenes (default all) in
  parallel (8 jobs; one retry on failure, since parallel Manim renders now and then lose a
  file of the shared text cache), each with `--disable_caching`, Manim's output to
  `media/logs/<scene>_<quality>.log`. Then joins **every** rendered scene in order with
  ffmpeg concat (`-c copy`) into `media/<episode>_<quality>.mp4`, mixes the music bed, and
  writes the `.srt` and chapters beside it. A scene not rendered at that quality yet stops
  the join with a message naming it.
  - `--format vertical`: renders into `media/vertical/`, captions off, nothing joined.
  - `--no-captions`: renders into `media/no_captions/` with `CAPTIONS=0`, nothing joined.
- `shorts.py` makes a 1080×1920 clip per scene into `media/shorts/SNN.mp4`. Constants:
  `PICTURE_Y = 860` (middle of the picture, a little above the middle so captions clear the
  apps' buttons), `TITLE_GAP = 220`, `CAPTION_GAP = 70`, `MARGIN = 70`, font Noto Sans,
  sizes title 62 / caption 60 / CTA 76, `CAPTION_CHARS = 24`, colours from `style.json`
  (unspoken words `#6B7280`), `CTA = "Watch the full video\non YouTube"` (overridable with
  `--cta`, `\n` breaks the line), `CTA_SECONDS = 3.0`, 4 jobs. The text is an ASS overlay
  burned in by ffmpeg: the title (bold, centred, hanging `TITLE_GAP` above the picture),
  karaoke captions below the picture (`group_words(words, 24)`; each word tagged `{\kN}`
  with N centiseconds until the next word starts, marks rounded before subtracting so the
  fill does not drift; words to come in the dim colour), then a CTA card in the middle for
  `CTA_SECONDS` after the scene (picture and audio padded). x264 crf 18, yuv420p, AAC 192k,
  `+faststart`.
  - A scene with `"vertical"` in `formats` uses its vertical render: the picture fills
    the area between title and captions, no crop.
  - Any other scene is cropped from its `--no-captions` 16:9 render: a square window that,
    per beat, frames everything drawn during that beat (sampled with ffmpeg at 5 fps,
    320×180, gray; a pixel counts as drawn when brighter than the frame's median + 10;
    measured from 0.8 s before the beat starts; an empty beat keeps the previous framing),
    with 0.03 margin, never smaller than 9/16 of the width nor larger than the frame, kept
    inside it, and glides between beats with a smoothstep over 0.8 s ending as the beat
    begins (ffmpeg `zoompan` on a 2× canvas so whole-pixel steps do not show). The first
    beat's framing starts at 0. It never cuts anything off.
- `build.py`: runs `tts.py` for scenes without a wav, then `render.py`, the renders the
  vertical clips need (vertical or no-captions per scene), and `shorts.py`; stops at the
  first failure.

## Thumbnails

A thumbnail is a one-frame document in `thumbnails/<name>.json` (name: lowercase letters,
digits, `-`, `_`; several variants allowed), in the scene format and with the episode's
elements, text, arrows and `style.json`, so it shares the film's look. It has no beats, pins,
voice, actions or sounds; 9:16 placement goes into a key at `{"seconds": 0}` with a
`vertical` override, as in scenes. In the app it opens from the Thumbnails list (New… starts
a blank frame) on the same canvas, with the timeline disabled. `studio-thumbnail <episode>
[name ...]` (`thumbnails.py`) renders exact Manim stills of frame 0 (`PIXELS=WxH`):
`media/thumbnails/<name>.png` at 1280×720 and, when `"vertical"` is in `formats`,
`<name>_vertical.png` at 1080×1920; it warns over 2 MB. `studio-check` checks thumbnails
(schema, elements, inside the frame in each format; no caption zones) and `--stills`
renders them; the MCP server has `list_thumbnails` and `render_thumbnail`, and `get_scene`,
`write_scene`, `set_note` and `check` take thumbnail names.

## Claude's side

- Skill `.claude/skills/studio-scene/SKILL.md`: the schema, anchors, the element
  library and how to choose between a new element and primitives, the visual language as
  `style.json` names, and the loop: write `SNN.json` → `studio-check <episode> SNN` →
  render stills at each beat (`--stills`) and look at them → fix → commit with the beats it
  implements.
- `studio-mcp` (`mcp_server.py`, FastMCP from the `mcp` SDK, stdio; registered in
  `.mcp.json`): typed tools over the same code — `list_scenes`, `get_scene` (document, beats,
  pins with seconds, words, style, available elements), `write_scene` (schema-validated,
  stable formatting, returns the check problems), `set_beats` (pins renumbered), `pin_beat`,
  `set_note`, `get_element`, `save_element`, `check`, `render_still` (returns the frame as an
  image), `render`. Claude still changes the episode's files; the app still makes no AI calls.
- Every operation of the editor is a tool too, on the same code (`edits.py`, which the app's
  `Session` wraps in undoable edits): `add_element`, `update_element` (props, note),
  `delete_element`, `make_element`; `set_key` (values at `seconds` or an anchor `at`,
  `format` for the 9:16 override, ease, note), `move_key`, `delete_key`; `add_action`,
  `add_sound`, `set_camera_key`, `update_item` / `delete_item` (an action, sound or camera
  key); `update_scene` (formats, captions, duration, note); `add_beat`, `delete_beat`,
  `move_beat`, `reword_beat`, `nudge_pin`; `new_thumbnail_doc`; `scene_state` (the beat,
  word, anchor, camera and every element's values at a time); `list_elements`, `get_notes`,
  `ask_claude_prompt`; `list_backups`, `restore_backup`; `generate_audio` (studio-tts),
  `render_shorts`, `build`, `render_thumbnails`. Each edit validates, writes and returns the
  check problems; the app reloads the files.
- The running app: `MainWindow` starts a `BridgeServer` on 127.0.0.1 at a random port and
  writes `{port, token, pid}` to `<episode>/media/studio/app.json` (removed on close). One
  JSON line per request and per answer. The `app_*` tools use it: `app_launch` (starts
  `studio <episode>` when no window is open), `app_status` (scene, playhead, playing, format,
  view, guides, the author's selection, an edit in progress, conflict, undo/redo, running
  tools), `app_open`, `app_seek`, `app_play`, `app_view` (format, canvas/split/preview,
  guides, fit timeline), `app_select`, `app_undo`, `app_resolve_conflict`, `app_preview`,
  `app_still`, `app_screenshot` (the window or a panel, as an image), `app_log`. They show
  and drive; edits still go through the files.
- `check.py`: schema validation, unknown element/target ids, anchors that do not resolve
  or are stale, keys out of time order, actions that overrun their beat, elements
  partly outside the frame or under a caption/title area in either format. Prints one line
  per problem; exit code 1 on any. With `--stills` it renders one `-ql` still per beat per
  format into `media/studio/stills/` and prints their paths.
- The working order for an episode: `lector.md` → audio → beats in `animations.md` pinned
  in `timing.json` (Claude drafts, the author tweaks in the app) → Claude reviews the
  tweaked beats and asks about anything unclear → scene documents → render. When an earlier
  file changes, the later ones are updated in the same turn or named as stale.
- What is left to do in a scene is the diff of its beats, pins and narration since the
  commit that last touched `scenes/SNN.json`; change only what that diff calls for.

## Tests and CI/CD

- `tests/`, pytest, plain asserts: parsing round-trips, interpolation, overrides, anchors,
  stale pins, template substitution, cache keys, cue grouping, `.srt`, karaoke marks, crop
  framing, `tts.py` with a fake Kokoro pipeline.
- GUI smoke tests with `pytest-qt` under `QT_QPA_PLATFORM=offscreen`: open the demo, select a
  scene, move an element on the canvas → a key is written, undo restores the file, beat
  edits rewrite `animations.md` and renumber pins.
- `-m render` tests (excluded by default): `JsonScene` renders the demo at `-ql` in both
  formats; `studio-check demo` passes.
- The demo's audio (`demo/audio/*.wav` and `*.json`) is committed, so nothing needs Kokoro.
  It is a stand-in made word by word with espeak-ng (`demo/make_demo_audio.py`), because the
  build environment could not reach huggingface.co; `studio-tts demo` replaces it.
- `.github/workflows/ci.yml` on every push and PR to `master`: ruff (lint + format check),
  mypy, pytest, then the render tests; the demo film is uploaded as an artifact.
- `.github/workflows/release.yml` on a `v*` tag: PyInstaller build of `studio` for Linux
  and Windows, zipped and attached to a GitHub Release. Manim, ffmpeg and the Python
  environment for background renders are taken from the machine (`PATH`).

## Phases

Each phase ends with something the author can run, tests passing, `PIPELINE.md` and the
skill updated for what changed, a commit and a push to `master` with CI green.

1. **Episode files and resolver.** `pyproject.toml`, `CLAUDE.md`, `episode.py`, `tts.py`,
   schemas, `model.py`, `anchors.py`, `evaluate.py`, `check.py` without stills. The demo
   episode `demo/`: two short `lector.md` sections, their audio, beats, pins,
   `style.json`, `S01.json`. Test: section and beat parsing round-trip, interpolation,
   overrides, anchors, a stale pin raising.
2. **Manim backend.** `JsonScene` with all primitives, library elements, tracks, actions,
   camera, effects, caption line, both formats. `check.py --stills`. Done when the demo
   renders at `-ql` and `-qk` in both formats with voice and an effect.
3. **Export.** `render.py`, music bed, `.srt`, chapters, `shorts.py` (both paths),
   `build.py`. Done when `studio-build demo -q l` makes the film, `.srt`, chapters and a
   vertical clip per scene.
4. **App shell and timeline.** Window, scene list, timeline with words, beats and pins
   (everything under *Timeline* above), voice playback, regenerate audio, autosave, undo,
   file watching, conflict banner.
5. **Canvas.** Drawing `state_at`, play/scrub, select/drag/scale/rotate, keys from the
   canvas, format toggle with safe-zone guides, properties panel, actions on the timeline.
6. **Preview.** Background `-ql` render with cache, synced player, still at playhead, log panel.
7. **Elements.** Element editor, parameters, `repeat`/`spread`, make element from selection,
   episode vs library.
8. **Sound and captions in the app.** Waveform, effect clips (drag, gain), caption modes
   and their guides.
9. **Claude loop.** `studio-scene` skill complete, "Ask Claude" prompts, notes, end-to-end
   test: Claude drafts a scene of the demo from its beats, the author tweaks it in the app,
   Claude applies a note.

## Rules for the builder

Copy these into the new repository's `CLAUDE.md` in phase 1.

- English in code, UI, on-screen text and docs; the author writes in Polish, reply in Polish.
- Any open decision or ambiguity is asked with the interactive question tool, recommended
  option first, before or during the work; never parked as a paragraph at the end of a reply.
- No feature beyond this plan without asking.
- Git: commit after every finished step, scope first (`studio: canvas drag`, `S03: apply
  author's notes`); a scene document is committed together with the beats it implements;
  the author's own edits to beats and pins are committed separately (`S02: author's beat
  edits`); look at `git status` first. Never rewrite history. The repository is private
  and the author works on `master`: push to `master` after each finished phase and keep
  CI green. `media/` and `*.wav` are ignored (except the demo's audio).
- Tests in `tests/` with pytest and plain asserts for the logic that can break silently:
  parsing, interpolation, anchors, overrides, template substitution, cache keys, cue
  grouping, karaoke marks. GUI tests are smoke tests only (pytest-qt, offscreen).
- Keep the two renderers' drawing functions next to each other per primitive in the
  review so they do not drift; when they disagree, Manim is right.
- When a decision here turns out wrong in practice, ask, then update this file.
