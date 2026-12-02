# Quality Gates and Review Criteria

## Inputs / ASR
- [ ] UI part order preserved; 1..N parts; each selected MP3 and footage folder verified.
- [ ] One original-language transcript per MP3 from real ASR, not user-written requirement.
- [ ] Source speech boundaries aligned and uncertainty documented.
- [ ] Original MP3 recognized as **continuous/unpaced narration**, not finished editorial rhythm.

## Story and pacing
- [ ] All transcripts read before project-wide story map and local editing.
- [ ] Beats group meaning/actions, not automatically one sentence each.
- [ ] Action climax and structural/answer climax separately tracked; rests and cross-part bridges considered.
- [ ] Gaps follow the total-gap rule (`voice-pacing.md`): full gap at safe sentence boundaries, shorter only for grouped supporting sentences or rests, longer only by action hold within the backend limit; existing silence never shortened.
- [ ] Pause anchor acoustically safe; no chopped words/phonemes, clipped tails or unnatural breath breaks.
- [ ] `existing_gap_seconds` distinct from `additional_pause_seconds`; total duration arithmetic correct.
- [ ] Two-pass process documented: story-first and footage-refined.
- [ ] All original speech present in original order, without speed change, in edited timeline.
- [ ] Source → edited part → global mapping monotonic and accurate; project duration reflects inserted gaps.
- [ ] Preview rendered only when actual audio tool completed; original file never overwritten.

## Footage and sound
- [ ] Actual video evidence supports claimed action, source in/out and identity.
- [ ] Continuity of space, direction, action, light, season, individual identity and cause/effect.
- [ ] Last shot of part N and first shot of part N+1 checked.
- [ ] Missing visuals explicitly unfilled; no misleading replacement.
- [ ] Music/SFX optional and grounded in indexed shared folders; narration intelligible.

## Storage and review
- [ ] All business files in selected workspace; atomic writes; schema/revision/provenance.
- [ ] User locks and approvals preserved; original assets untouched.
- [ ] Premiere execution disabled unless approved and bridge verified.
- [ ] Clear states: verified, proposed, needs_review, blocked, approved, rendered.

## Scenarios
Test one part, many parts, reordering, replacement MP3, zero pauses, long dramatic pauses, unsafe cut, many accumulated pauses, full project duration, silence with room tone, no footage, wrong animal, ambiguous same animal, cross-part action, empty music/SFX, large media folder, ASR absent, vision absent, render failed, Premiere offline, partial JSON write, user-locked pause and shot.
