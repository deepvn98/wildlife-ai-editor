# Integrating with the Existing ANM App

## Read codebase before coding
Locate actual project manifest, part ordering, selected voice, footage folder, shared music/SFX, workspace path, existing `Kế hoạch dựng` screen, FastAPI routes and Electron backend process management. Reuse existing IDs and UI; do not assume guessed endpoint or field names. Produce a gap analysis and staged migration plan.

## Backend Python services
- `ProjectInputAdapter`: normalize actual saved project state; never require script upload.
- `TranscriptionService`: real ASR per voice, preserve raw text and source timing.
- `AlignmentService`: source word/phrase alignment and safe cut boundaries.
- `StoryAnalysisService`: read every part transcript before segment planning.
- `NarrativeBeatService`: beats and global story arc.
- `VoicePacingPlanner`: **Pass A** story-first grouping of sentence boundaries under the total-gap rule (`voice-pacing.md`).
- `FootageIndexService`: FFprobe, thumbnails, real action/subclip evidence.
- `VoicePacingRefiner`: **Pass B** revise pauses using actual footage and continuity.
- `VoiceTimelineBuilder`: non-destructive source→edited mapping, audio preview/render via real tooling.
- `VisualSequencePlanner`: shot/source/time assignments and explicit gaps.
- `ContinuityValidator`: shot-to-shot and part-to-part.
- `SoundPlanner`: optional shared music/SFX.
- `PlanStorage`: atomic JSON revisions, provenance, locks, approval.
- `PremiereBridgeAdapter`: optional future execution only after approval.

## Suggested asynchronous jobs
`preflight`, `transcribe`, `align`, `story_map`, `pacing_pass_a`, `footage_index`, `pacing_pass_b`, `voice_preview`, `visual_plan`, `validate`, `approve`, `export`. Jobs need progress, cancellation, retry, idempotency and clear errors. Long-running video scans and audio renders must not block the UI thread.

## UI: extend Kế hoạch dựng
1. Show parts in saved UI order, voice/footage statuses, no mandatory script field.
2. Show original transcript for each MP3, confidence flags and alignment warnings.
3. Show **original voice waveform vs proposed edited voice waveform** with new pause markers, added time, duration delta and pause rationale.
4. Allow user to accept/adjust/delete/lock pauses; preview actual rendered voice only when file exists.
5. Show beat/story timeline, verified shot previews, empty slots, continuity and global transition notes.
6. Show optional music/SFX suggestions and overall pacing arc.
7. Support review/approval, draft vs approved versions and replan without overriding locks.
8. Disable Premiere execution until an approved plan and operational bridge exist.

## Storage and runtime
All project data under selected workspace; source footage and voice untouched. No database, ORM, cloud requirement or browser storage as business source of truth. Python owns file operations; Electron handles native file/folder selection and backend lifecycle. If an ASR/video/Claude capability is missing, show `blocked` or `pending` instead of fake results.

## Acceptance tests
At minimum: 1, 2, 7+ parts; UI reorder; each MP3 distinct transcript; continuous MP3 requiring **new** pauses; pause at safe sentence boundary; unsafe boundary rejected; Pass B pause change; cumulative time mapping after 3 inserts; cross-part global offsets; preview WAV valid; source MP3 byte-identical; no footage and explicit gap; action continuity; user locks; project restart restores JSON; crash during write; no ASR/vision/Premiere; no database installed.
