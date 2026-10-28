# Pipeline: from text to upload

Every command takes the episode folder first. `demo/` is a small episode to try things on.

1. **Write the voice-over** in `<episode>/lector.md`, one `## SNN — Title` section per scene.
2. **Generate the voice**: `uv run --extra tts studio-tts <episode> [S01 ...]`
   (Kokoro on CPU; prints each scene's duration next to its target). The demo's audio is a
   stand-in made with espeak-ng by `uv run python demo/make_demo_audio.py`.
3. **Beats**: in `animations.md` under `- Beats:` per scene, pinned to words in
   `timing.json` (Claude drafts, the author tweaks).
4. **Scenes**: `scenes/SNN.json` (Claude drafts from the beats, the author edits).
5. **Check**: `uv run studio-check <episode> [S01 ...]` — one line per problem, exit 1 on any.
6. **Stills**: `uv run studio-check <episode> [S01 ...] --stills` — one `-ql` still per beat
   per format into `media/studio/stills/`; look at them.
7. **Render**: `uv run studio-render <episode> [S01 ...] -q l|m|h|p|k` (default `k`).
   Scenes go to `media/scenes/<quality>/`, the film to `media/<episode>_<quality>.mp4` with
   `.srt` and `.chapters.txt` beside it. Logs in `media/logs/`; "late" warnings are printed.
   - `--format vertical` → `media/vertical/<quality>/`, captions off, nothing joined.
   - `--no-captions` → `media/no_captions/<quality>/`, nothing joined.
8. **Vertical clips**: `uv run studio-shorts <episode> [S01 ...] -q h [--cta "..."]` →
   `media/shorts/SNN.mp4` (1080×1920). Needs, per scene, its vertical render (scenes with
   `"vertical"` in `formats`) or its `--no-captions` render (the rest, cropped per beat).
9. **Everything at once**: `uv run studio-build <episode> -q l` — missing audio, the film with
   `.srt` and chapters, the renders the clips need, and the clips; stops at the first failure.
10. **Thumbnails**: in the app, Thumbnails → **+** makes a blank frame in the episode's style;
   lay it out with the same elements, text and arrows (9:16 too if wanted), then the camera
   button, or `uv run studio-thumbnail <episode> [name ...]` → `media/thumbnails/<name>.png`
   (1280×720) and `<name>_vertical.png` (1080×1920).
11. **Music** (optional): `"music": {"file": "sounds/bed.mp3", "gain": -18, "duck": -12}` in
   `style.json`; mixed under the film and cut to each clip's time, ducked under the voice.

## The app

`uv run studio <episode>` opens the editor. Scenes on the left (duration next to target,
● stale audio, ⚠ stale pins), the canvas in the middle (16:9 / 9:16, safe-zone guides),
properties on the right, the timeline below (words, beats, keys, actions, camera, sounds,
voice waveform) with the beat panel beside it.

- **Space** plays voice and canvas together; click or drag on the timeline to scrub.
- Select words on the timeline, then **Pin to selected words** in the beat panel; drag a
  pin's edges to resize it; start/end/move buttons nudge it by one word.
- **Help → Controls** (F1) lists every gesture and shortcut.
- Click an element to select it; click it again to select the part under the cursor (e.g.
  `window.frame`, shown in the status bar): a drag then moves only that part. Esc goes back
  to the whole element.
- Drag on the canvas to move, corner handles to scale, top handle to rotate (shift snaps to
  15°). With the playhead on a key it changes that key, elsewhere it adds one anchored to the
  word under the playhead; in 9:16 it goes into the key's `vertical` override.
- Click a key's diamond on the timeline to select it and put the playhead on it, then drag
  on the canvas to change that key.
- Double-click an element row on the timeline to add a key; Delete removes the selected key,
  action or sound. Keys snap to word starts and beat edges.
- **Preview** / **Split** shows the Manim `-ql` render (cached in `media/studio/preview/`;
  re-rendered 2 s after a change while auto preview is on, otherwise only with **Render
  preview**); the camera button renders a still at the playhead.
- Properties: the wheel changes a field only when it has focus; the padlock makes the panel
  read-only; ↶ next to a field you changed puts its previous value back.
- **Edit → Preferences…** (Ctrl+,): auto preview and its delay, export quality, wheel needs
  focus, scene backup interval, log level, log folder.
- **Element** opens the element editor; shift-click several elements and use the group
  button to make an element from the selection.
- **Ask Claude** copies a ready prompt (draft from beats / apply the notes / review).
- **Export** runs studio-render / studio-shorts / studio-build with the chosen quality; output
  goes to the Log tab.
- The scene list marks `⚠ length` when the voice-over is more than 15% off its target in
  `lector.md` (studio-tts prints the same warning).
- Problems: **Help → Open log folder** has `studio.log` (actions, renders, errors, Qt
  warnings) and `crash.log` (hard crashes).
- Every change is saved at once (no Save, no prompt; the status bar shows "Saved hh:mm:ss");
  Ctrl+Z undoes. A backup of the scene is kept before the first edit and every 10 edits
  (Preferences): **File → Restore backup…** puts one back (Ctrl+Z undoes the restore). When Claude changes a file the app reloads
  it; if you were in the middle of an edit, a red banner asks: keep mine / take disk.

## Claude

- **Ask Claude** in the app copies a prompt; paste it into Claude Code in the repository.
- Claude follows `.claude/skills/studio-scene/SKILL.md`: write `scenes/SNN.json` →
  `studio-check <episode> SNN` → `--stills` and look at them → fix → commit with the beats.
- Notes (scene, beat, element, key) are requests to Claude; Claude clears them when applied.
- The `studio` MCP server (`uv run studio-mcp`, registered in `.mcp.json`) gives Claude typed
  tools: get/write scenes, beats, pins, notes, elements, check, stills as images, render, and
  every editor operation (elements, keys, actions, sounds, camera, beats, backups, audio,
  shorts, build). Claude Code starts it by itself; it does not start with the app.
- With Studio open on the episode, the `app_*` tools see and drive the window (scene,
  playhead, play, 16:9/9:16, view, selection, undo, conflict, preview, screenshots, log);
  `app_launch` opens the window when it is not running.

## Desktop build and CI

- CI (`.github/workflows/ci.yml`) on every push to `master`: ruff, mypy, pytest (with GUI
  smoke tests offscreen), the render tests and `studio-build demo -q l` (artifact: the demo film
  and clips).
- Release: `git tag v0.1.0 && git push origin v0.1.0` builds the app with PyInstaller for
  Linux and Windows and attaches the zips to a GitHub Release. Locally:
  `uv run --group build pyinstaller studio.spec` → `dist/studio/`. The build runs renders and
  exports with the Python on PATH (or `STUDIO_PYTHON`) that has `studio` and Manim installed.
