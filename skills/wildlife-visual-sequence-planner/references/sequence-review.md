# Sequence-level editorial review

Look at the finished cut as a whole (shots, narration, silences, empty slots) and report what a picture editor would fix. You only report; nothing is changed
here. Never suggest cutting, trimming, dropping or reordering an Own clip to fix a problem: say what is wrong and what footage or Stock change would help.

## Issue types (use only these)
- `action_jump`: the action skips or reverses a stage, or jumps to an unrelated state.
- `repeated_shot`: the same view, subject and moment twice, or near-identical shots adjacent with no new information.
- `broken_flow`: tension collapses or the sequence stops making sense; related clips scattered without reason.
- `illogical_outcome`: a result appears before its cause or does not follow from it.
- `false_causality`: shots of different or unverified events joined so they read as one event.
- `screen_direction`: an unmotivated reversal of travel direction.
- `missing_bridge`: an important linking shot, or footage for a need, is absent (name it); also a described detail with no footage.
- `narration_mismatch`: the picture contradicts or misleads against the narration, or appears too early or too late for what the voice says.
- `pacing`: shots too long or too short for the energy; a silent gap wasted or overloaded; a Stock shot used only to fill time.
- `strength`: use sparingly.

## Checklist (check what the data allows)
- Own: all of them used, in order, whole, inside the climax, at the sentence they illustrate and the right action stage. Python findings `own_usage` and
  `own_order_suggestion` already report usage and order; add what they cannot see.
- Stock: matches the narration and the user's description; not too early or too late; not filling a gap with the wrong content; unused footage has a reason.
- New subject: was a sensible shot size used (wide before close)? Were related clips (same subject, action, place, different angle) scattered without
  reason? Are near-identical shots adjacent? Jump cuts, reversed motion, jumps of action state? Result before cause? Invented causality?
- Every gap in footage reported? Prefer the sentence actually playing under the shot. The data may give only the text of the beat: then say with `info` that the
  exact sentence at that moment could not be verified. If a check cannot be done with the data given, report the missing data; never pretend it was verified.

## Severity and verdict
`major`: the audience would be misled or confused. `warn`: noticeable weakness. `info`: a suggestion or a limit of the evidence. Verdict: `good`,
`acceptable` (small fixes), `needs_work` (major problems).

## Rules
Cite only `shot_ids` that exist. Base each finding on the data given. Give a concrete suggestion (swap in other Stock, trim a Stock shot, leave empty, add
footage of the missing stage), not a general complaint. Do not praise to be polite; an empty list is valid for a clean cut.
