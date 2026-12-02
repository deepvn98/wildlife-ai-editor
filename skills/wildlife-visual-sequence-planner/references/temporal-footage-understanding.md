# Temporal footage understanding

Turn each clip into an ordered list of **moments** (what happens, when), so later stages know what each part of a clip contains. Own clips are analysed
to understand the action and align it with the narration (they are never cut); Stock is analysed to choose In/Out points.

## What a moment is
A continuous stretch of one clip with one dominant action. Illustrative only (use the real clip and real times):

| Source time | What happens | Phase |
|---|---|---|
| 00:00-00:07 | A predator lies low in grass | setup |
| 00:07-00:13 | It moves toward the herd | approach |
| 00:13-00:21 | It accelerates | attack |

## Rules
- Moments are in time order, do not overlap, and lie inside `[0, duration_seconds]`.
- Start a new moment when the action changes phase, the subject changes, the direction changes, the camera changes character (pan, zoom, cut) or the clip
  becomes unusable. `scene_cuts_seconds` are hints: a cut almost always ends a moment.
- Each cell of the contact sheet is one sampled time (`frame_times_seconds`, left to right, top to bottom). Compare neighbouring cells to read motion.
- `what_happens`: plain, observable, present tense; no guesses about intent or outcome.
- `screen_direction`: `left_to_right`, `right_to_left`, `toward_camera`, `away_from_camera`, `static`, `unclear`; judge it from consecutive cells.
- `energy`: `low`, `medium`, `high`.
- `shot_type` and `camera_motion` describe the clip; note very wide or extreme close framing, and a notable angle (high, low, point of view), in `notes`.
- `event_cues`: visible cues that tie a moment to the same event as another clip (markings, scars, number and arrangement of animals, terrain, light,
  weather, water level). Leave empty if nothing distinguishing is visible. Never name an individual; use generic labels ("a lioness").
- `usable=false` for blur, obstruction, black frames, bad framing or shake that would hurt the film.
- First cell = first frame, last cell = last frame. Write `start_state` and `end_state`: what is in frame (animals, where, shot size), which way they
  move, the light and the place. Later stages use them to judge which clip can follow which, as one cue among others.
- Give a confidence for each moment. Where the frames cannot show it (the moment of a bite, the end of a chase), say so; do not describe it.

## Avoid
One label for the whole file; an outcome that only the title or your expectation suggests; ignoring the order of the cells.
