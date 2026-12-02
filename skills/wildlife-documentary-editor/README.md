# Wildlife Documentary AI Editor v4.1 — Claude Skill

## What changed
v4.1 narrows this skill to story understanding, narrative beats and voice pacing (picture planning belongs to `wildlife-visual-sequence-planner`), keeps the user-locked climax range as a hard constraint, and states the gap rule as a TOTAL gap (default 5.5 s) per sentence boundary. Older text about pause budgets and exploration ranges is gone.

**Continuous original MP3s are not considered finished narration pacing.** Each part's voice is transcribed automatically, then the editor designs *new* narration-free intervals in two passes: story-first, footage-informed. The final visual plan is timed to the revised voice timeline, not the original continuous MP3. Original voice files are never overwritten.

## Install in existing app repository
Copy the entire `wildlife-documentary-editor-v4` folder to `.claude/skills/wildlife-documentary-editor/` in your existing Claude Code project (the `SKILL.md` must be directly inside that directory). Restart/reload Claude Code if necessary. The Skill is **instructions and schemas**, not a substitute for real ASR, FFmpeg/FFprobe, video vision, Python API or Premiere bridge.

## Project input
Existing UI: ordered 1..N parts; each part has one selected MP3/WAV and one primary footage folder; project-wide music and SFX folders. **No script field required.** Use the saved project state; do not ask the user to re-enter file paths.

## Process
Preflight → real ASR per MP3 → all-part story map → narrative beats → source speech/alignment → group sentence boundaries under the total-gap rule (pass A) → analyze real footage → retune grouped gaps (pass B) → non-destructive edited voice timeline → visual plan → music/SFX suggestions → continuity/quality gates → user review → optional approved Premiere execution.

## Files
- `SKILL.md`: authoritative workflow.
- `references/voice-pacing.md`: mandatory audio pacing and source→edited time mapping.
- `references/editorial-style.md`: rhythm profiles and project-wide pacing.
- Other `references/`: input, story, footage, output, QA and integration.
- `examples/`: illustrative manifests and plans. Sample values are **not actual analyzed media**.

## Copy-paste instruction for Claude Code
> Read `.claude/skills/wildlife-documentary-editor/SKILL.md` and its references. Inspect the existing Electron/React + Python/FastAPI app and its real saved project model. Integrate the complete skill into the existing **Kế hoạch dựng** workflow, without adding a database or changing project input UI. Each selected MP3 is continuous narration and MUST first be transcribed into its own script; then propose new meaningful voice pauses, refine them after analyzing real footage, build a non-destructive edited voice timeline, and plan visual sequences across all parts. Implement honest capability/status gates, preview, human approval, and file-based output. Do not fabricate ASR/vision results or execute Premiere before explicit approval. First present an integration gap analysis, then implement and test stage by stage.
