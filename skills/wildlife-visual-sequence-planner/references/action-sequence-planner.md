# Action sequence planner (legacy projects: footage not labelled Own/Stock)

Goal: before choosing shots, decide which **sequences** the real footage can support and in what causal order. Own/Stock projects use `own-stock.md`.

## Example of the thinking (illustrative only, not footage that exists)
A predator and a herd: stalk (setup) -> herd unaware (reaction) -> closing in (approach) -> chase (pursuit) -> herd scatters (reaction) -> chase again (pursuit) ->
prey brought down (outcome) -> surviving herd (reaction) -> feeding (aftermath). A chain of cause and effect, not nine random shots. A real event can differ:
several approaches, a failed attack, prey reactions between chases. Choose the chain the footage supports, then the shots.

## Procedure
1. Read the beats (what the narration is about, in order, with the time each has).
2. Read every usable moment of the part (phase, direction, energy, event cues, duration).
3. Group moments into **sequences**: an event told as a chain (a hunt, a fight, a crossing, a courtship) or a thread of behaviour or environment. Give each a title.
4. Rate how sure you are that its moments belong to ONE event: `same_event_confirmed` (visible cues tie them), `same_event_likely` (consistent, no decisive cue),
   `unverified` (they only look compatible, for example a folder mixing several hunts; say so in `verification_note`).
5. Order the steps causally. Each step has a phase, moment ids and a role: `main_action`, `reaction`, `establishing`, `bridge`, `b_roll`. Ranked phases
   (setup, approach, attack, pursuit, outcome, aftermath) move forward along `main_action` steps; do not insert a phase the footage lacks.
6. Write `missing_phases`: stages the story needs but no real moment shows. Never invent a moment.
7. Assign sequences to beats (`beat_ids`); a sequence may span several beats and a beat may use parts of several sequences.
8. Legacy rule enforced by the application: a moment used in one step is not used in another, and no clip file is reused. Leave unassigned what does not serve the story.

## What the sequence should do for the story
Alternate hunter and prey side to build tension; reaction shots widen scale and give rhythm; hold a long shot while the action is clear and continuous,
cut when it changes; give calm after a climax; cause precedes effect unless the narration deliberately opens with the result.

## Connect the clips
Build each sequence so each clip continues the one before in subject, place, light and direction; a start state that follows the previous end state is a good
sign. The voice decides which beat a sequence serves; file numbers (`story_order`) are only a weak hint.

## Limits to state, not hide
A folder with several events: separate sequences, and mark any joined sequence `unverified`. Thin footage: describe the shorter chain that really exists.
