---
name: studio-scene
description: Write or change a Studio scene document (scenes/SNN.json) from its beats and pins, apply the author's notes, and check it with studio-check and stills. Use for any work on an episode's scenes, beats, pins or elements.
---

# Studio scenes

A scene is a JSON document in `<episode>/scenes/SNN.json`. The author edits it in the app
(`uv run studio <episode>`), you edit the file; the app reloads it. `PLAN.md` is the full
spec; this is what you need to write scenes.

## The working order

`lector.md` → audio (`studio-tts`) → beats in `animations.md` pinned in `timing.json` (you
draft, the author tweaks in the app) → you review the tweaked beats and ask about anything
unclear → scene documents → render. When an earlier file changes, update the later ones in
the same turn or name them as stale.

What is left to do in a scene is the diff of its beats, pins and narration since the commit
that last touched `scenes/SNN.json`:

```
git log -1 --format=%H -- <episode>/scenes/SNN.json
git diff <that commit> -- <episode>/animations.md <episode>/timing.json <episode>/lector.md
```

Change only what that diff calls for.

## Tools

When the `studio` MCP server is connected (`.mcp.json`), use its tools: `get_scene` to read
everything a scene needs, `write_scene` to write it (validated, formatted, returns the check
problems), `set_beats` / `pin_beat` / `set_note` for beats, pins and notes, `check`, and
`render_still` (by `beat` or `seconds`) to look at exact frames. For small changes, the
editor's operations are tools too (`set_key`, `add_action`, `update_element`, `update_item`,
`add_beat`, `nudge_pin`, ...; each returns the check problems), and `scene_state` gives every
element's values at a time. When the author has Studio open, `app_status` shows their scene,
playhead and selection, and `app_screenshot` what they see. Without the server, use the files
and the `studio-*` commands below.

## The loop

1. Read the scene's beats (`animations.md`, `- Beats:` under `## SNN — Title`), its pins
   (`timing.json` → `SNN.beats`), the words (`audio/SNN.json`), `style.json`, the library
   (`../manim-editor/studio/library/*.json`).
2. Write `scenes/SNN.json` (format below).
3. `uv run studio-check <episode> SNN` — fix every line it prints; it exits 0 when clean.
4. `uv run studio-check <episode> SNN --stills` — one still per beat per format in
   `media/studio/stills/`. **Look at every still** (Read the PNGs). Fix and repeat.
5. Commit the scene together with the beats it implements: `SNN: <what>`.

## The document

```json
{
 "id": "S07",
 "formats": ["horizontal", "vertical"],
 "duration": null,
 "elements": [
  {"id": "home", "use": "router", "props": {"color": "network", "x": 0, "y": 0}, "note": ""}
 ],
 "tracks": [
  {"target": "home", "keys": [
   {"at": {"beat": 2}, "x": -3, "y": 0, "opacity": 0},
   {"at": {"beat": 2, "offset": 0.4}, "opacity": 1, "ease": "smooth",
    "vertical": {"x": 0, "y": 1.5, "scale": 0.7}}
  ]}
 ],
 "actions": [
  {"at": {"phrase": "the router", "after_beat": 3}, "do": "indicate", "target": "home", "run_time": 0.6}
 ],
 "camera": {"keys": []},
 "audio": [{"file": "sounds/click.wav", "at": {"word": 3}, "gain": -6}],
 "captions": {"horizontal": "line", "vertical": "karaoke"},
 "note": ""
}
```

- Units are Manim's: origin at the centre, y up, the frame is 8 high; 16:9 is 14.222 wide,
  9:16 is 4.5 wide. Keep clear of the caption line at the bottom of 16:9 (y < −3.0) and, in
  9:16, of the title area (y > 2.67) and the caption area (y < −2.13). `studio-check` tells you.
  An element that leaves the frame on purpose (a long strip scrolling under masks, a zoom
  that grows past the edges) gets `"offscreen": true` on its instance: no frame check for it.
- JSON is written with `indent=1`, keys in schema order, `ensure_ascii=False`. The app
  rewrites files in that form; write them the same way so diffs stay small.
- **Anchors** (`at`): `{"seconds": 1.2}`, `{"word": 14}` (index into the scene's words),
  `{"beat": 3, "edge": "start"|"end", "offset": 0.2}`, `{"phrase": "...", "after_beat": 2}`;
  all take `offset`. Prefer beats, phrases and words over seconds: they survive regenerated
  audio. A phrase is matched word by word, case and punctuation ignored.
- **Tracks** animate `x, y, scale, rotation, opacity, fill, stroke, stroke_width` and any
  numeric prop. The `ease` on a key shapes the segment arriving at it (`linear`, `smooth`,
  `in`, `out`, `there_and_back`). An element appears at its first key (or its first
  `create`/`write`/`fade_in`/`grow`); with neither it is on screen from the start. Tracks
  may target a part: `"target": "home.body"`.
- **9:16**: put `"vertical"` in `formats` and give keys a `vertical` object with the values
  that differ. Nothing else differs between formats.
- **Actions**: `create`, `write`, `fade_in`, `fade_out`, `grow`, `indicate`, `transform`
  (`into`: another element), `move_along` (`path`: a path/line element), `counter` (`from`,
  `to`, `decimals`, `suffix`, on a `text`/`mono` element). `run_time` in seconds or `"beat"`
  (until the end of the anchoring beat). An action may not overrun its beat.
- **Camera**: keys with `x`, `y`, `zoom`.
- **Notes**: `note` on the scene, an element or a key, and on beats in `timing.json`, are
  the author's requests to you. Apply them, then clear them.

## Elements: primitives or a new element?

Primitives: `rect` (width, height, corner, fill, fill_opacity, stroke, stroke_width),
`circle` (radius, …), `dot` (radius, fill), `line` / `arrow` (start, end, stroke,
stroke_width, dashed / tip; an arrow is thick, 6, with a 0.3 filled tip by default),
`polygon` (points, fill, stroke), `path` (points, closed, dashed, smooth, corner: radius of
rounded joins, tip: the length of a filled arrow tip at the end, 0.3 like an arrow's; `true` means 1 and is huge, stroke), `text` / `mono` (text, size, fill, weight), `image` / `svg` (file
in `assets/`, height; an image with `width` is cropped to fill width × height, its middle
`focus` of the way down the picture), `group` (children). `line`, `arrow` and `path` draw only the part from `draw_from` to
`draw_to` (fractions of their length, keyable): key both forward on a bright copy of a line
for a flash running along it, `draw_to` 0 → 1 to draw a line over a long stretch, a short
window behind a moving dot for a trail.

Use a library element when the thing exists (`browser`, `card`, `code_card`, `badge`,
`chip`, `tag`, `router`, `cursor`, `computer`, `server`, and from layer-on-layer `packet`
(the sealed Packet), `padlock`, `page`, `nic`, `click_token`, `client_column`, `depth_bar`,
`frame_compact`, `frame_stored`, `frame_tagged`). The look is flat and filled: dark rounded bodies (`#232428`) with a thick coloured
outline (4), bold labels, filled arrow tips; build new elements the same way. Text is
centred on its x, and `$param` substitutes whole values only, so layouts are fixed: resize
an element with `scale`, not with width parameters. When a thing appears in more than one
scene, or has parts that move on their own, make it an element in the library,
`../manim-editor/studio/library/<id>.json` (`save_element`; Studio saves nowhere else). The
library is shared by every episode: changing an element changes it everywhere, so check
the other episodes and the demo (`studio-check`) after, and give colour params defaults
that are names every episode's `style.json` has (they all start from layer-on-layer's):

```json
{"id": "router",
 "params": {"color": {"type": "color", "default": "network"}, "lights": {"type": "int", "default": 3}},
 "children": [
  {"id": "body", "use": "rect", "props": {"width": 1.3, "height": 0.4, "corner": 0.08, "stroke": "$color"}},
  {"id": "light", "use": "dot", "repeat": "$lights", "spread": {"x": [-0.3, 0.3]}, "props": {"radius": 0.04, "fill": "$color"}}
 ]}
```

`$name` substitutes a parameter; `repeat` + `spread` lay out copies evenly. Nothing more:
anything else is a new primitive (ask the author).

## The visual language

Colours are names from `style.json` (`colors`, plus `text` and `background`), never hex in
a scene. Sizes: `sizes.label` for labels, standard durations in `durations` (`fade`, `move`,
`zoom`). One idea per beat; the first beat must be readable by the first word.

## Beats and pins

Beats live in `animations.md` as a numbered list under `- Beats:` (two-space indent,
continuation lines five spaces). Pins live in `timing.json`:
`{"SNN": {"beats": {"1": {"from": 0, "to": 3, "text": "<the words joined by spaces>", "note": ""}}, "note": ""}}`,
`from`/`to` inclusive word indexes into `audio/SNN.json`. When beats are added, removed or
reordered, renumber the pins with them. A pin whose words no longer match is stale: the
scene will not render until it is re-pinned.

## Thumbnails

A thumbnail is `thumbnails/<name>.json` (lowercase name): the scene format for one frame, no
beats, pins, voice, actions or sounds. Build it from library elements, text and arrows
in `style.json`'s colours: a short, large title (readable at 320x180), one or two elements, an
arrow. For 9:16 add `"vertical"` to `formats` and a key at `{"seconds": 0}` per element with a
`vertical` override. Write it with `write_scene` (or the file), check with
`studio-check <episode> <name>`, look with `render_thumbnail` (or
`studio-thumbnail <episode> <name>` and read the PNGs), then commit the thumbnail.

## Learnings
- 2026-10-28: lay a scene out for both formats from the start (`"formats": ["horizontal", "vertical"]`, `vertical` on the keys). A scene written for 16:9 alone shows its 16:9 positions in 9:16, cut to the middle 4.5 units.
- 2026-10-28: a value in `vertical` glides from one key that has it to the next across everything between, even while the element is on screen; repeat the value on a key where it must stop. To fill the 9:16 width with a wide thing, key its own `width` in `vertical` rather than scaling it up (scale grows the height too).
- 2026-10-28: mono text renders a little wider than `size / 120` per character when it is long (a URL measured about `size / 108`); size a panel around mono text from `size / 108` plus padding. Never split one line into several mono elements to colour part of it, nor lay a coloured piece over a whole string: Manim (Pango) and the app's canvas (Qt) measure text differently, so pieces drift apart or double in one of them (tcp-ip S04's preamble). Where characters must line up (digit rows, ticks over digits, one digit recoloured), make each character its own mono element at a fixed pitch, e.g. a group of `d0`…`d7` (`digits()` in `tools/scene_gen/tcpip/s04.py`): one glyph is centred on its x in both.
- 2026-10-28: a label inside a 3.2-wide Map box is size 22 at most; "Operating system" at 24 touches the outline.
- 2026-10-29: `scale` shrinks an arrow's tip with its shaft. Give an `arrow` (or a path with `tip`) its real length in `end` and place it with `scale` 1; where 9:16 needs a much shorter arrow, use a second element shown only in 9:16.
- 2026-10-29: a value glides from one key to the next even while nothing else happens, so a label keyed at 0 s and again at the start of a later beat drifts through everything between. Repeat the value on a key where it must start moving (the same as for `vertical`).
- 2026-11-03: the episode's elements moved to the library; an episode's `elements/` is still read (and overrides the library) but nothing is saved there. `studio-check` now reports colour names missing from `style.json` (a library element's default colour can be one an episode lacks).
- 2026-11-03: `scale` thickens a line's stroke too: lines placed as a unit segment with `seg()` (scale = length) came out in different thicknesses (cores S01 beat 10). Give a `line` its real `start` / `end` at scale 1; when 9:16 needs other endpoints, use a second line shown only in 9:16.
- 2026-11-03: masks that hide a scrolling strip outside a box must reach past the frame edge (16:9 is ±7.11 wide); a mask ending inside the frame left a sliver of strip at the edge (cores S03). A program block swapped on a box's top edge fades and scales in place: sliding it up ran into the 9:16 title area.
- 2026-11-03: a `counter` action eases (smooth), so counters that must run at one steady rate and stop at different values (cores S04's wait counters) are one action per step of 1, each lasting the step's time. After a block drains or leaves, key its position again where it vanished, or it glides, invisible, towards its next key and shows up mid-way when it reappears.
- 2026-11-03: elements are drawn in list order; a guide line that blocks travel along (cores S06's loop arrow) goes before the blocks in `elements`, or it covers them as they pass.
- 2026-11-03: before its first key that names a prop, an element takes that key's value, not the default: labels placed without `scale` showed at the 0.55 of a later shrink for the whole scene (cores S07 beat 9). Give `scale` (and any prop keyed later) on the first key. Likewise `opacity` 0 then 1 a few ms apart where a thing must pop in; 0 at 0 s and 1 at a later key fades it in across everything between.
- 2026-11-03: a 9:16 still at full size is too small to see whether two things touch (cores S08: the keyboard icon sat on the core's outline and passed two looks). Crop the area around anything placed near another element and enlarge it ×4 before calling it clear.
- 2026-11-25: a Frame that travels small (on the Map, along a wire) is `frame_stored` (one sand border, a larger padlock), never the three-border Frame scaled down: cross-fade the two (0.3 s) where it shrinks or grows (tcp-ip S01).
- 2026-11-25: `indicate` flashes Manim's default yellow, a colour from no `style.json`: on a filled element it covered the price tag whole (tcp-ip S05). Mark a change with `swell_keys` (scale) and, for a flash, `flash_keys` on `fill` to a style colour.
- 2026-11-25: a background-coloured mask next to the Stack bar cut its labels in the app's canvas (tcp-ip S10); keep a long strip clear of the bar instead (above it in 16:9, rows starting right of it in 9:16). In 9:16, a wide thing in the middle (Frame bar, a row of bit cells, a long bit string) is split into two or three centred rows at a larger scale, not shrunk into one thin line.
