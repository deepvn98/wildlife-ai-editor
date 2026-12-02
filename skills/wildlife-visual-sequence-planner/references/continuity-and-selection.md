# Continuity-aware shot selection (legacy projects: footage not labelled Own/Stock)

Projects with Own/Stock labels follow `own-stock.md` instead. The visual grammar in `SKILL.md` applies to both.

Judge **pairs of neighbouring shots**, not shots alone. A shot that fits the narration can still be wrong if its direction, moment or motion does not fit the
shot before it.

## The seven checks for every cut
| Check | Question |
|---|---|
| Action | Does this shot follow logically from the previous one? |
| Screen direction | Does the subject keep travelling the same way? A reversal reads as "turned around" unless that is the story. |
| Space | Are positions (distance, who is ahead, terrain) plausible after the cut? |
| Time | Does the cut avoid going back to an earlier stage of the event? |
| Subject | Same animal, or clearly a different one? Do not swap animals in a way that misleads. |
| Motion | Do speed, posture and momentum match? |
| Emotion | Is tension kept, deliberately released, or accidentally broken? |

## How to select
- Candidates for a beat come from its sequence steps first; within one event follow the step order and keep moving forward in time.
- Prefer a shot whose phase and direction fit what came before; if equal, the one that continues the motion. A first frame that continues the previous
  last frame (`start_state` after `end_state`) is a good sign, not a requirement: motivated reaction, viewpoint, establishing and cutaway cuts are fine.
- A shot lies inside one usable moment (or adjacent usable moments of the same clip). The picture may run ahead of, behind or beside the words but never
  before the picture could show the action, and never against what the narration says.
- Use the narration-free gaps (`silent_intervals`): a long gap suits the main action, a reaction or a held landscape, not a random cutaway.
- If the pair you need does not exist, choose fewer shots or leave the window empty and write `unfilled_note` naming the missing stage.
- **Legacy rule enforced by the application:** each clip file is used in only one shot in the whole film, so choose its single best range. Never create
  cause and effect between shots the evidence does not tie together.
- Shot length is a soft suggestion that follows energy (shorter in high energy, longer in calm). A short clip is used whole; do not stretch it. If the
  clips of a beat exceed its window, shorten shots (keep the best part) before leaving a clip out. File numbers are only a weak hint of story order.

## `continuity_with_previous`
For every shot after the first in a sequence write one sentence on how it connects ("same left-to-right run, closer framing"; "reaction shot, herd
scatters as the lioness commits"). If the connection is weak, say so.
