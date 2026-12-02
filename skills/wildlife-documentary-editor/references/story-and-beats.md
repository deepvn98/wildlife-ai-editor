# Story understanding, narrative beats and handoff

## 1. Read everything first
Read ALL part transcripts and the user's description before segmenting anything. Establish: the unifying axis or central question; setting and the natural
constraints on survival; the characters or groups and what each wants; obstacles, actions, reactions and consequences; main thread versus side threads;
the action climax versus the structural (answer) climax; rest points; part-to-part transitions; claims that remain unresolved. Do not invent events or
causal links. Do not decide that two clips or scenes show the same animal because the species or the place is the same; use generic labels ("a lioness")
unless an identity is verified.

## 2. Beats
A beat is the smallest meaningful change of situation or sustained idea. It groups consecutive sentences (`start_segment`..`end_segment`, no gaps or
overlaps). Never split by punctuation or by a fixed length. Use only the fields the story schema has:

| Need | Where to put it |
|---|---|
| Beat function | `pacing_class`: **narrative** = anticipation, stalking, action, aftermath, transition; **information** (biology, behaviour, a scientific explanation) = scientific_explainer; **atmospheric** (place, weather, observation) = establishing, observational, reflection |
| What changes (narrative beats) | `action_or_claim`, written as "state before -> state after"; use `story_purpose` for why the beat is there |
| Link to the previous beat | start `story_purpose` with `causal:`, `parallel:` (comparison, same theme) or `transition:` (no direct causal link), then one sentence. Call it causal only when the narration supports it |
| Feeling and energy | `emotional_state`, `tension_level` |
| Pictures the narration needs | `required_visuals` (see 4), `search_terms` |

Across parts, describe the bridge in `cross_part_bridges` only where the story supports one; the last image idea of part N and the first of part N+1 need a
deliberate link (place, subject, action, theme or sound), not a reset at the file boundary. Keep the action climax and the structural climax distinct and
leave room for aftermath. Separate observed fact from dramatic narration or speculation; the picture must never overclaim.

## 3. The user's climax
When the stage input gives a user range, treat it as fixed. Still analyse the beats before, inside and after it to understand the build-up and the result.
You may name a structural climax of the whole film, but never replace or reshape the user's action climax, and never stretch it to hold more footage.
Only when `needs_range` is true and no user range exists: propose from/to sentence numbers that cover exactly the described action, with a rationale.

## 4. Handoff to the picture skill
The picture stage receives, per beat, only `text`, `pacing_class`, `required_visuals` and `search_terms` (plus the user's raw description and whether the beat is
inside the climax). `story_purpose`, `action_or_claim` and the feeling fields do not reach it. Therefore write `required_visuals` so that it stands alone:
- which subject is being introduced or is acting, and the picture it needs (place and group first, then individuals, when a new subject appears);
- the action or state that changes, in the order the narration tells it;
- scientific explanation, when the beat is one: what must be shown so it is not misleading;
- every visual intent from the user's description that this beat covers, prefixed `user cue:`, even when the narration never mentions it (for example a
  landscape detail the user wants seen). A user cue is an intent, never proof that such footage exists;
- whether the beat needs continuous picture (an action that must not be cut away from) or can let the picture rest during a gap.
Do not write a shot list or choose files.

## 5. Beat timing
Annotate beats on the source voice first; the app maps them to the edited voice after gaps are inserted. Keep each beat's identity on both clocks.
