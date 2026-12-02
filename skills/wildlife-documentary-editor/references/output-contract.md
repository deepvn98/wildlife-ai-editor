# Output Contract — File-Based, Three Timebases

No database. Save all business artifacts under the **selected project's workspace directory**, not alongside original source media. Use atomic writes, schema versioning, stable IDs, source fingerprints, revisions and approval states. Suggested layout:

```text
project/
  analysis/master_story_map.json
  parts/<part_id>/transcription/{transcript.json,script.txt,audio_alignment.json}
  parts/<part_id>/analysis/{narrative_beats.json,footage_analysis.json}
  parts/<part_id>/plans/{voice_pacing_plan.json,voice_timeline.json,visual_plan.json}
  plans/draft/{master_voice_timeline.json,master_editing_plan.json,review_report.json,missing_footage.json}
  plans/approved/
  cache/{thumbnails,waveforms,proxies}/
  logs/
```

## Mandatory shared fields
`schema_version`, `project_id`, `created_at`, `updated_at`, `status`, `source_fingerprints`, `analysis_provenance`, `review_state`, `revision`. Per-part files add `part_id` and `order_index`.

## Three clocks (do not confuse)
- `source_seconds`: offset into **unchanged original MP3**.
- `edited_part_seconds`: offset into that part **after added pauses**.
- `project_seconds`: offset into the concatenated documentary, including approved boundary gaps.

## Voice pacing plan
`source_duration_seconds`, `proposed_added_duration_seconds`, `proposed_edited_duration_seconds`, `pauses[]`. Every pause: `pause_id`, `anchor_source_seconds`, `after_word_id`, `existing_gap_seconds`, `additional_pause_seconds`, `resulting_gap_seconds`, `type`, `beat_id`, `reason`, `acoustic_safety`, `confidence`, `review_state`, `locked`. Existing silence is **not** counted again as new duration.

## Voice timeline
`source_duration_seconds`, `edited_duration_seconds`, `speech_mappings[]` each with `source_start_seconds`, `source_end_seconds`, `edited_start_seconds`, `edited_end_seconds`; `insertions[]` with `edited_start_seconds`, `edited_end_seconds`, `pause_id`, `narration_free:true`; `render_status` (`not_rendered`, `preview_rendered`, `approved_rendered`), `rendered_file` only if file really exists.

## Master timeline
`parts[]` in UI order, each with `part_id`, `global_start_seconds`, `global_end_seconds`, `edited_part_duration_seconds`, `voice_timeline_ref`; `interpart_intervals[]`; `total_duration_seconds`. Global starts are cumulative **edited** part lengths plus approved interpart gaps, NOT sums of original voice durations.

## Narrative and picture
Each beat: `beat_id`, `part_id`, `source_audio_start_seconds`, `source_audio_end_seconds`, `edited_part_start_seconds`, `edited_part_end_seconds`, `story_purpose`, `characters`, `action`, `emotional_state`, `previous/next_context`. Each planned shot: `shot_id`, `beat_id`, `media_id`, `verified_source_in_seconds`, `verified_source_out_seconds`, `edited_part_start_seconds`, `edited_part_end_seconds`, `project_start_seconds`, `project_end_seconds`, `match_type`, `continuity_notes`, `confidence`, `review_state`. If media is missing, use `type:unfilled_visual_slot`, timing, why, desired visual and search terms; do not invent media ID/timecodes.

## Sound
`music_cues[]` and `sfx_cues[]` can be empty. Verified cues reference existing project-shared files; provisional cues remain `proposed` with no invented asset IDs. Preserve voice clarity and avoid fabricated wildlife action sound.

## Invariants
- Every original spoken interval appears exactly once, in original order, unchanged speed/content unless an explicit separate approved edit exists.
- All pause durations nonnegative; safe anchors in source duration; inserted time never overlaps mapped speech.
- Edited part duration = source duration + **sum of new inserted pause time** (unless a separately documented approved transformation changes it).
- Project duration = sum edited part durations + approved interpart additions.
- Speech mapping is monotonic and preserves duration of source speech intervals.
- All shot source ranges exist within probed source video and do not claim evidence unavailable to analyzer.
- Each moment of planned visual timeline is either a verified shot or explicit unfilled slot; no accidental overlaps, no silent fake coverage.
- Locked or approved choices are preserved through replanning.
