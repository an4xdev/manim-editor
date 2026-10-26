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
