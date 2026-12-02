# Action sequence planner

Goal: before choosing individual shots, decide which **sequences** the real footage can support and in what causal order.

## Example of the thinking (illustration, not footage that exists)
Lion vs buffalo:
1. lion stalks (setup) -> 2. herd unaware (reaction) -> 3. lion closes in (approach) -> 4. chase A->B (pursuit) ->
5. herd scatters (reaction) -> 6. chase C->D (pursuit) -> 7. prey brought down (outcome) -> 8. surviving herd (reaction) ->
9. lion feeds (aftermath).
This is a chain of cause and effect, not nine random shots. Choose the chain first, then the shots.

## Procedure
1. Read the beats (what the narration is about, in order, with the time each beat has).
2. Read every usable moment of the part (phase, direction, energy, event cues, duration).
3. Group moments into **sequences**: an event that can be told as a chain (a hunt, a fight, a river crossing, a courtship) or
   a thread of behaviour / environment (a calm morning, the landscape). Give each a short title.
4. For each sequence decide how sure you are that its moments belong to ONE event:
   - `same_event_confirmed`: visible cues tie the moments together (same markings, same place and light, continuous motion).
   - `same_event_likely`: consistent, but no decisive cue.
   - `unverified`: the moments only look compatible (for example the folder mixes several hunts). Say so in
     `verification_note`; the plan will carry the warning.
5. Order the steps of the sequence in causal order. Each step has a phase, one or more moment ids, and a role:
   `main_action`, `reaction`, `establishing`, `bridge`, `b_roll`.
   Ranked phases (setup, approach, attack, pursuit, outcome, aftermath) must only move forward along `main_action` steps.
6. Write `missing_phases`: stages that the story needs but no real moment shows (for example the footage has the chase and
   the feeding but nothing of the kill). Never invent a moment to fill them.
7. Assign sequences to beats (`beat_ids`): which beats the sequence will illustrate. A sequence may span several beats; a
   beat may be illustrated by parts of several sequences.
8. Moments used in one step cannot be used in another (footage is never reused). Leave a moment unassigned if it does not
   serve the story.

## Choosing what the sequence should do for the story
- Show the hunter, then the prey's side, then return to the main action: this alternation builds tension.
- Reaction shots (herd, bystanders) widen the scale of an event and give rhythm between chase shots.
- Hold a long shot when the action is clear and continuous; cut when the action changes.
- After a climax give a moment of calm (aftermath / reaction) before moving on.
- Cause must precede effect. Do not show the consequence before the event unless the narration deliberately opens that way.

## Connect the clips
Build each sequence so that every clip continues the one before it: its start state follows the previous clip's end state. The voice decides which beat a
sequence serves. File numbers (`story_order`) are only a weak hint; do not follow them against the voice or the picture connection.

## Limits to state, not hide
- A folder with several events: separate them into different sequences, mark any joined sequence `unverified`.
- Footage may be too thin for a full chain: describe the shorter chain that really exists.
