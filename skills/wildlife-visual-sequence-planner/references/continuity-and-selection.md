# Continuity-aware shot selection

Judge **pairs of neighbouring shots**, not shots alone. A shot whose content fits the narration perfectly can still be wrong
if its direction, moment or motion does not match the shot before it.

## The seven checks for every cut
| Check | Question |
|---|---|
| Action continuity | Does the action of this shot follow logically from the previous one? |
| Screen direction | Does the subject keep travelling the same way across the frame? A reversal reads as "turned around" unless the reversal is itself the story. |
| Spatial continuity | Are the positions of hunter and prey plausible after the cut (distance, who is ahead, terrain)? |
| Temporal continuity | Does the cut avoid going back to an earlier stage of the event? |
| Subject continuity | Is the animal the same one (or clearly a different one)? Do not swap one buffalo for another in a way that misleads. |
| Motion continuity | Do speed, posture and momentum match across the cut? |
| Emotional continuity | Is the tension kept, deliberately released, or accidentally broken? |

## How to select
- Candidates for a beat come from the beat's sequence steps first (see the action sequences). Follow the step order. Across
  beats, shots of one sequence must progress forward in time, never back.
- Prefer a shot whose phase and direction fit what came before. If two candidates are equal, take the one that continues
  motion in the same direction.
- A shot must lie inside one usable moment (or inside several adjacent usable moments of the same clip).
- Match the narration in meaning, but the picture may run ahead of, behind or beside the words. Never let narration tell an
  action before the picture could show it, and never let a shot illustrate something the narration contradicts.
- Use the narration-free gaps (`silent_intervals` of a beat window): the picture may carry the story alone there. A long
  gap suits the main action of a sequence, a reaction, or a held landscape, not a random cutaway.
- Vary shot length with the energy: quick during high-energy action, longer for calm.
- A sentence can have several shots; a shot can cover several sentences.
- If the pair you need does not exist, choose fewer shots or leave the rest of the window empty and write `unfilled_note`
  saying which stage is missing. An empty slot is better than a misleading cut.
- Each clip file may be used in only one shot in the whole film: choose its single best range. Never create a cause-and-effect link between shots that the evidence does not tie together.

## Story order of the files and the editor's rhythm
- The voice decides which clips a beat needs. Then choose the next clip by how it CONNECTS: its first frame (`start_state`) should continue the last frame
  (`end_state`) of the previous shot. File numbers are only a weak hint of the story order, never a rule.
- If the clips that belong to a beat are more than its window can hold, shorten every shot (keep its best part) before leaving a clip out.
- Shots last 2-6 s (about 4 s) with hard cuts. A short clip is used whole; do not stretch it. Leave the rest of the window empty for stock footage.

## `continuity_with_previous`
For every shot after the first in a sequence, write one sentence about how it connects to the previous shot (for example
"same left-to-right run, closer framing" or "reaction shot, herd scatters as the lioness commits"). If the connection is weak,
say so plainly.
