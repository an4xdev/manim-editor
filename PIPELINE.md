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
10. **Music** (optional): `"music": {"file": "sounds/bed.mp3", "gain": -18, "duck": -12}` in
   `style.json`; mixed under the film and cut to each clip's time, ducked under the voice.
