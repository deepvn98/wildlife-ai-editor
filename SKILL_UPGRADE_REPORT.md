# Skill upgrade report (Pha 2) — 2026-11-17

Status: **Pha 2 (skills) done; Pha 3 (integration, section 8) done in code and covered by tests, but not yet run on a real project with real Claude calls.** Pha 2 itself changed no runtime file; Pha 3 changed only the files listed in section 8 (no Scheduler, Premiere Bridge, JSX or UI file). Backup of the original state: `skills-backup-20261117/` (21 files).

## 1. Changes by file
| File | Action | Summary |
|---|---|---|
| documentary-editor/SKILL.md (v4.0.0 -> 4.1.0) | MODIFY | Scope narrowed to story + beats + pacing; locked climax; decision hierarchy; 13-step pipeline kept as one orientation line; app-contract and artifact-contract prose removed |
| story-and-beats.md | MODIFY | Beat functions mapped to existing `pacing_class`; "before -> after" in `action_or_claim`; relation tags in `story_purpose`; locked climax; handoff rules via `required_visuals`; fields not in the schema removed |
| voice-pacing.md | REWRITE | Total-gap rule (5.5 s, band 5-6), supporting/rest, action_hold up to backend limit, never shorten existing silence, Pass A/B kept; budget, exploration ranges, 16-field record removed |
| editorial-style.md | MODIFY (shorter) | Rhythm modes kept |
| footage-and-rhythm.md | MODIFY | Evidence, what to record (shot size, angle in `notes`), Own vs Stock analysis, soft rhythm |
| visual SKILL.md (v1.1.0 -> 1.2.0) | REWRITE | Priorities, understanding footage, phases as reference, visual grammar (variety, establish-before-isolate, families, similar-shot avoidance with priority order, continuity), soft rhythm, honesty |
| own-stock.md | REWRITE | Own hard constraints (100%), conflict reporting, voice-picture alignment, semantic reveal, Stock selection, missing footage, reporting |
| sequence-review.md | MODIFY | New checklist mapped to the existing `ISSUE_TYPES`; no Own edits proposed; says when data is insufficient |
| temporal-footage-understanding.md | MODIFY | Own vs Stock purpose, shot size/angle, confidence |
| continuity-and-selection.md, passage-to-picture.md, action-sequence-planner.md | MODIFY | Marked legacy; "first frame must match" and fixed 2-6 s removed; once-per-clip kept as a legacy rule the application enforces |
| README.md, integration.md, quality-gates.md | MODIFY (small) | Pacing wording synced; not loaded into prompts |
| input-and-transcription.md, output-contract.md, examples/* | KEEP | No contradictions found (example JSON already labelled illustrative) |

## 2. Contradictions resolved
Own 90% / may leave out (own-stock) · "Use whole unless editorial reason" · "2-7 s clips / 2-6 s shots / >half Stock / runs of 7 shots" (visual SKILL.md, loaded at Mốc 2) ·
file numbers as order hint · "first frame continues last frame" as a rule · Stock reuse ban in the Mốc 2 path · budget / 0-0.3 s...3-8 s ranges / "no pause after every
sentence" vs the 5.5 s override (voice-pacing, SKILL.md) · 16-field pause record vs real schema · `story_state_*`, `relation_to_*` that the schema lacks · phase chain as a fixed
sequence · variety vs shot-family grouping (priority order added).
Intentional remaining exception: the three legacy files still say a clip file is used once, because legacy code rejects reuse ([visual.py:143](backend/app/build/stages/visual.py#L143)).

## 3. Still depends on backend code (not changed)
| # | Where | Problem |
|---|---|---|
| 1 | [action_m2.py:50](backend/app/build/stages/action_m2.py#L50) TASK | "Aim to use at least 90% … leave a clip out". Prompt order is SKILL then TASK ([common.py:153](backend/app/build/stages/common.py#L153)), so Claude may follow TASK. **Must change.** |
| 2 | [action_m2.py:25-35](backend/app/build/stages/action_m2.py#L25) schema | `include:false` + `unused_reason` still allowed; validation does not reject an excluded Own clip |
| 3 | [visual_m2.py:29,367-370](backend/app/build/stages/visual_m2.py#L29) | `OWN_TARGET_PERCENT = 90.0`, `usage.met` |
| 4 | [visual_m2.py:353,448](backend/app/build/stages/visual_m2.py#L353) | A clip that does not fit before the climax end stays out as `unused` (reported, not blocked) |
| 5 | [sequence_review.py:205](backend/app/build/stages/sequence_review.py#L205) | `own_usage` warns only below 90% |
| 6 | validate / review | No gate found that blocks a plan with an open Own conflict; conflicts are reported only |
| 7 | [sequence_review.py:247](backend/app/build/stages/sequence_review.py#L247) | Review gets the beat's text (220 chars), not the sentence playing under each shot |
| 8 | [visual_m2.py:258](backend/app/build/stages/visual_m2.py#L258) | Only `text`, `pacing_class`, `required_visuals`, `search_terms` reach the picture stage; `story_purpose`, `action_or_claim`, `emotional_state`, `tension_level` do not. Skill 1 compensates through `required_visuals` text |
| 9 | [story.py:66-70](backend/app/build/stages/story.py#L66) | Claude proposes a climax range when the user gave a description only; the skill allows this only for `needs_range` |
| 10 | [visual.py:70](backend/app/build/stages/visual.py#L70), legacy TASK | "shots mostly 2-6 s (about 4 s)" lives in code, soft in the skill |
| 11 | footage schema | No camera-angle field and no "extreme" shot size; skill uses `notes` |
| 12 | [pipeline.py:160](backend/app/build/pipeline.py#L160) | Skill text and version are not in any fingerprint (see 5) |

## 4. Integration map (what is loaded)
| Stage | Loads (SKILL.md + references) |
|---|---|
| story_map | doc SKILL, story-and-beats, editorial-style |
| pacing A / B | doc SKILL, voice-pacing, editorial-style |
| footage_index | visual SKILL, footage-and-rhythm, temporal-footage-understanding |
| action_sequence, visual_plan (Mốc 2) | visual SKILL, own-stock only |
| sequence_review | visual SKILL, sequence-review |
| Legacy visual_plan / action_sequence | visual SKILL + continuity-and-selection, passage-to-picture, footage-and-rhythm / action-sequence-planner |
Never loaded: input-and-transcription, output-contract, quality-gates, integration, README, examples.
Skill files are read from disk on every Claude call, so edits apply to the next call without restart. Not checked: whether a packaged Electron build uses a copy of `skills/`.

## 5. Effect on finished stages
Editing skills does **not** mark any stage stale. To make the app re-run with the new skills, bump `PROMPT_VERSION` (and re-run): story-1, pacing-3, footage-3, action-m2-3,
visual-m2-2, seqreview-4 (and legacy action-6, visual-10). Each bump makes its dependents stale too. Not done; your decision after testing.

## 6. Token estimate (characters / 4, same method before and after; task text from code unchanged)
| Stage | Before (skill + task) | After | Approved cap |
|---|---|---|---|
| story_map | 3,74k + 0,41k = 4,15k | 2,26k + 0,41k = 2,67k | 3,8k |
| pacing A/B | 4,58k + task | 2,04k + task | 3,6k |
| footage_index | 3,55k | 2,58k | 3,6k |
| action_sequence M2 | 2,69k + 0,99k = 3,68k | 2,66k + 0,99k = 3,65k | 3,7k |
| visual_plan M2 | 2,69k + 0,57k = 3,26k | 2,66k + 0,57k = 3,23k | 4,2k |
| sequence_review | 2,32k + 0,52k = 2,84k | 2,12k + 0,52k = 2,64k | 3,4k |
| legacy visual_plan | 4,38k | 3,20k | n/a |
| legacy action_sequence | 2,69k | 2,10k | n/a |
All within the cap. M2 stayed flat because the new rules replaced duplicated text in the same two files.

## 7. Checks
Every `references/*.md` named in the skills exists; both SKILL.md front matters parse (4.1.0, 1.2.0); 21 files before and after; no leftover "90%", "2-6 s", "never reused" (outside the
legacy exception), "budget" or ANM-29-k1 text. Examples are neutral and labelled illustrative. These are text and structure checks only: no Claude call or build was run, so the new
rules are untested at runtime.

## 8. Pha 3: integration (backend), 2026-11-17
Scope: only the five items you listed. Tests: `backend` full suite, 302 passed (3 old tests rewritten, 3 added; see below). No real Claude call and no Premiere build was run.

| Item | Change |
|---|---|
| 1. Own 100% | [action_m2.py](backend/app/build/stages/action_m2.py): TASK no longer says 90% or "leave a clip out"; `validate` rejects `include:false` (Claude must keep the clip, give the best anchor and report in `order_conflict`). [visual_m2.py](backend/app/build/stages/visual_m2.py): `OWN_TARGET_PERCENT = 100`, `usage.met` = every Own file placed, a clip missing from the chain (unreadable or unusable) becomes a major `own_not_used` conflict next to the existing `own_no_time`. [sequence_review.py](backend/app/build/stages/sequence_review.py): `own_usage` is `major` and states the 100% policy. [validate.py](backend/app/build/stages/validate.py) message updated. |
| 2. Own-Voice alignment | Already in code: `own_anchor.place_chain` starts each clip at Claude's `anchor_sentence` (or after the previous clip), grows gaps before that sentence, and never starts a clip before its sentence (validated by `own_at_narration_*`). Not changed. The existing tests cover it; the fix for "Claude gives bad anchors" is the stricter TASK/skill, which cannot be proven without a real call. |
| 3. Semantic alignment | Picture step: each window now carries `sentences` (n, start, end, text on the final voice) instead of one joined text; the neighbouring Own clip carries `shot_type`, `start_state`, `end_state`; Own chain carries `placed_end_seconds`. The plan stores `sentence_timeline` and each shot its `sentences`. Review: each shot lists the sentences under it (or `during_silence`), TASK asks to flag a picture before its narration (`narration_mismatch`). Old plans without `sentence_timeline` fall back to the beat text and the review is told to say the check was not possible. |
| 4. Visual grammar | Picture TASK now carries the priority order (voice/action, continuity, families, variety), establish-before-isolate and look-alike avoidance; `stock_clips` has `camera_motion` next to `shot_type`; shots store `shot_type` and `subject`. Review: new code checks `grammar_findings` (neighbouring Stock shots from the same moment, 4+ shots of one size in a row, a close/detail shot as the first picture of a subject) plus the Claude review asks for the same. These are reports, not blocks. |
| 5. Cache / packaging | `PROMPT_VERSION`: story-1 -> story-2, pacing-3 -> pacing-4, action-m2-3 -> action-m2-4, visual-m2-2 -> visual-m2-3, seqreview-4 -> seqreview-5. Story bump makes everything downstream stale, so a project re-runs from story_map. The app has no packaging step in this repo (`package.json` has no builder; `scripts/run-electron.cjs` runs from the source tree) and [skill.py](backend/app/build/skill.py) reads `<root>/skills/` on every call, so it uses the new skills. A future installer that copies `skills/` is not covered. |

Not bumped on purpose: footage-3 (re-analysing every clip is the costly stage and its skill change only touches notes) and legacy action-6 / visual-10 (legacy projects keep their results). Change the string and re-run if you want them re-done.
Tests changed: `test_leaving_a_clip_out...` -> `test_own_is_100_percent_claude_may_not_leave_a_clip_out`; `test_under_90_percent...` -> `test_an_own_clip_that_does_not_fit_is_a_major_conflict...`; `test_the_footage_list...` now forces non-placement through a tiny climax; version test 4.0.0 -> 4.1.0. Added: sentences reach picture step and review; `grammar_findings`.
Still open: an unresolved Own conflict is reported (major in review, validation warn, `approval_requests`) but does not stop the build; the stock-layout step ([visual_m2.py](backend/app/build/stages/visual_m2.py) `scheduler.layout`) still decides the final Stock placement, so Shot Family and variety rely on Claude following the TASK plus the code report afterwards. Token (chars/4): action TASK 1.03k, picture TASK 0.86k, review TASK 0.54k; with skill text action 3.69k, picture 3.52k, review 2.66k, all within the caps.
