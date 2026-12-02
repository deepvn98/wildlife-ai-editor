# Input and automatic transcription contract

## Project input from current UI
`project_id`, `project_name`, `workspace_root`, ordered `parts[]`, `music_folders[]`, `sfx_folders[]`.
Each `parts[]`: `part_id`, `display_name`, `voice_path` (exactly one selected MP3/WAV), `footage_folder` (exactly one primary folder), `order_index` assigned by UI. Preserve original paths; optional project-level cross-part search is an explicit policy, not an assumption.

No user script is required. Each voice produces exactly one **part script** via speech-to-text. Script order is part order. Do not treat filename as content. On new/changed audio (size/mtime/hash) invalidate stale transcript and dependent analyses; preserve reviewed versions separately.

## ASR pipeline (Python orchestrates)
1. Verify audio decodes and probe sample rate, channels, duration. Store source fingerprint.
2. Choose real installed/local ASR adapter (e.g. faster-whisper or another configured provider); do not claim it exists unless tested. Record engine, version, model, language, options. Detect language or respect configured language. Long files can be chunked with overlap; merge with time offsets, deduplicate boundaries.
3. Produce original-language word/segment timings where supported. If timings are approximate, mark alignment quality. Keep raw recognized text and confidence/uncertainty; do not silently rewrite species or names.
4. Optionally normalize punctuation in `script.txt` without changing lexical content. Maintain raw transcript in JSON. Optional translation is a *separate* derivative with source alignment, not the primary script.
5. If precise timing is required and ASR is not aligned, run a real forced-aligner; verify offsets and pauses against audio. Unreliable spans -> `needs_review`.
6. Extract speech/silence intervals using actual waveform/VAD, with configurable thresholds; keep raw measurements separate from Claude's semantic pause labels.
7. Save under project/parts/<part_id>/transcription/ and analysis/audio_rhythm/.

## Timing rules
- `part_audio_time`: seconds from start of the selected MP3; no fabricated estimates.
- `project_time`: `sum(previous verified part durations) + part_audio_time`; offsets recomputed on reordering or audio replacement.
- Keep original MP3 and its measured gaps intact as source media. **Original MP3 is continuous narration without final pacing.** Design NEW pauses in a non-destructive proposed timeline, then seek approval before rendering/finalizing. Never speed up, shorten or overwrite source voice by default.
- Do not cut at every word/sentence boundary; sentences are transcript units, beats are editorial units.
- Transcript words may overlap slightly from ASR; validate monotonicity and flag anomalies.

## Preflight errors
Missing/invalid voice, unreadable folder, unsupported codec, no ASR, ASR failure, low-confidence transcription, alignment unavailable, duplicate part ID, unavailable workspace. Fail part-locally when possible, but **global story map is provisional until all required transcripts are ready**.
