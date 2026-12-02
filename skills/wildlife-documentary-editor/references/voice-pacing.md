# Voice Pacing — Mandatory Two-Pass Design

> **PROJECT OVERRIDE (this app, set by the user — supersedes the budget / exploration ranges below).**
> Two consecutive sentences are separated by a total gap of **5.5 seconds** in the edited voice. The application inserts that gap at every
> sentence boundary the audio proved silent. The only exception is a run of closely linked *supporting* sentences, which Claude groups and gives
> a shorter total gap (0 to 5.5 s). Pass A (story-first) chooses the groups; pass B (footage-informed) may only retune the gaps inside those groups.
> There is no percentage budget and no 6 s ceiling any more; do not add pauses inside a sentence. Everything else below (safe cuts, no changes to the
> narration, mapping of speech to the edited clock) still applies.

## Fundamental assumption
Original MP3/WAV files are continuous narration, **not finished cinematic voice tracks**. Existing short gaps are measurement data, not a pacing plan. The editor must deliberately create new narration-free spaces without changing the spoken words, order, speaker identity or natural phonetics.

## Source analysis
- Per part: run real ASR with word/phrase timecodes; use VAD, waveform/spectrogram and optional forced alignment to refine boundaries.
- Record source duration, sample rate, channel layout, speech ranges, existing silence, breathing/noise and uncertain boundaries.
- Preserve raw transcript and corrected transcript separately; human text corrections must not silently change audio. If alignment drifts, mark the span and block precision cuts.
- Detect sentence/phrase ends but choose insertion points by **acoustic safety and semantic intent**, not punctuation alone.

## PASS A: Narrative-driven proposal
For each narrative beat, consider: audience comprehension, environmental establishing, threat anticipation, real-time animal action, aftermath, character transition, tension/rest balance, and whether narration would spoil the picture. Propose `additional_pause_seconds >= 0` at verified anchors; zero is valid. Track existing gap separately. A beat may have no pauses or multiple. Avoid monotonous spacing, excessively frequent gaps, and artificial dramatic delay after every sentence. The default project profile should have a configurable **maximum total added narration-free time** (absolute or percent); this is a budget requiring user approval, not a hard editorial optimum.

Illustrative non-binding exploration ranges: tightly connected phrases 0–0.3s extra; new thought 0.4–0.9s; introduction 0.8–1.5s; suspense 1–3s; aftermath 2–5s; visual action 3–8s or more if real footage supports it. These are design examples, NOT measurements of BBC/NatGeo or universal rules. If no verified footage yet, mark duration as provisional.

## PASS B: Footage-informed refinement
After actual video/subclip analysis, revisit proposals. Extend a pause to preserve an important observable behavior; shorten/remove a pause if the source action cannot support it or the overall rhythm drags. Do not insert fake footage or make narration tell an action before it occurs. Track revisions and rationales. Review global duration and balance across all parts, including boundary transitions.

## Safe non-destructive editing
- Cut only at aligned, acoustically safe boundaries. Never truncate phonemes, breaths needed for intelligibility, reverberation tails or words. If no safe point exists, mark `needs_review` and propose a nearby alternative.
- Use frame/sample accurate Python audio tooling as appropriate; avoid lossy repeated MP3 encodes. Prefer an intermediate WAV/PCM timeline and optional final encode. Preserve original media untouched.
- New intervals are **narration-free**, not necessarily digital zero. Use consistent room tone/ambience as justified; prevent clicks with short fades and level matching. Never manufacture misleading wildlife sound evidence.
- Separate `existing_gap_seconds`, `additional_pause_seconds`, and `resulting_gap_seconds`; the last is their sum (subject to exact boundary handling).
- Preserve the original order and completeness of spoken material. If a proposed pause is within an utterance, require explicit review.
- Maintain mapping from each source speech interval `[source_start,source_end)` to `[edited_part_start,edited_part_end)` and then to `[global_start,global_end)`. A pause is an inserted interval with **no source speech mapping**.
- A new part may have a user-approved inter-part pause; keep it distinct from part-local pauses. Concatenate in the exact UI order.
- `new_duration = source_duration + sum(additional_pauses) + approved_interpart_extra` (for an unchanged source with inserted pauses; other edits must be explicit). Reject negative values, out-of-range anchors, double-counting and unexplained duration drift.
- No speed changes, time-stretch, voice synthesis, deletions, reorderings, or voice replacements by default.

## Pause record minimum
`pause_id`, `part_id`, `anchor_source_seconds`, `after_word_id` (when applicable), `existing_gap_seconds`, `additional_pause_seconds`, `resulting_gap_seconds`, `pause_type`, `narrative_beat_id`, `editorial_purpose`, `boundary_confidence`, `acoustic_safety`, `evidence`, `status`, `locked`, `revision`.

## Approval and UI
Show source and proposed waveforms, original/edited duration, cumulative added time, voice preview if rendered, reason for every pause, per-part and global timeline, and audio-video preview. Users can accept, adjust, remove or lock individual pauses. Store drafts and approved plans separately; never overwrite user locks. Never label a proposed voice track as a rendered track.
