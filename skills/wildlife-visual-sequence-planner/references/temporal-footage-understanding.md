# Temporal footage understanding

Goal: turn each clip into an ordered list of **moments** (what happens, when), so later stages can cut inside a clip and know
what each cut contains.

## What a moment is
A continuous stretch of one clip with one dominant action. A 45-second clip of a hunt might contain:

| Source time | What happens | Phase |
|---|---|---|
| 00:00-00:07 | Lioness lies low in the grass | setup |
| 00:07-00:13 | She moves toward the herd | approach |
| 00:13-00:21 | She accelerates | attack |
| 00:21-00:34 | She chases one buffalo | pursuit |
| 00:34-00:45 | The buffalo turns; she keeps chasing | pursuit |

(Illustration only. Always describe the clip you are actually given, with the real times.)

## Rules
- Moments are in time order, do not overlap, and lie inside `[0, duration_seconds]`.
- Start a new moment when the action changes phase, the subject changes, the direction of travel changes, the camera
  changes character (pan, zoom, cut) or the clip becomes unusable (blur, obstruction, black).
- Use `scene_cuts_seconds` as hints: a cut almost always ends a moment.
- Each cell of the contact sheet is one sampled time (`frame_times_seconds`, left to right, top to bottom). Compare
  neighbouring cells to read motion: position changes, posture changes, distance between subjects, who is in frame.
- `what_happens`: plain, observable, present tense. No guessing at intent or outcome that the frames do not show.
- `screen_direction`: the main subject's travel across the frame: `left_to_right`, `right_to_left`, `toward_camera`,
  `away_from_camera`, `static`, or `unclear`. Judge it from consecutive cells, not from a single cell.
- `energy`: `low` (resting, slow), `medium`, `high` (running, fighting, panic).
- `event_cues`: visible cues that would tell a later stage whether this moment belongs to the same event as another clip
  (markings, scars, number and arrangement of animals, terrain, vegetation, light, weather, water level). Leave empty if
  nothing distinguishing is visible. Do not name an individual.
- `usable=false` for blur, obstruction, black frames, badly framed or shaky moments that would hurt the film.
- Use generic labels ("a lioness", "an adult buffalo"). Never claim an animal's identity.

## First and last frame of a clip
The first cell of the contact sheet is the very first frame and the last cell is the very last frame. Write `start_state` and `end_state`: what is in frame
(animals, where, shot size), which way they move, the light and the place. They are what a later stage uses to decide which clip can follow which.

## What to avoid
- One label for the whole file ("lions hunting").
- Describing an outcome (a kill) that only the title or your expectation suggests.
- Ignoring the order of the cells.
