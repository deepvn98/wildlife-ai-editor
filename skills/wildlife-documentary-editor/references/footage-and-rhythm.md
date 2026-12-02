# Footage selection, pacing, sound, continuity

## Verified media understanding
Metadata alone proves codec/duration/resolution, not content. For action claims inspect sufficient video frames/segments via a capable vision/video pipeline. Track candidate `media_id`, `part_id`, source path, source start/end, observed species/action, environment, movement, framing, confidence, evidence type (`verified_video`, `sampled_frames`, `filename_only`). `filename_only` is never enough to label an exact action as verified. Avoid extrapolating a whole chase from one frame.

## Editorial style
Default: **Cinematic Wildlife Documentary**. Reference principles from BBC Earth (observational patience, place, natural sound), National Geographic (stakes, character, consequences), and The Hunt (behavioral suspense and action geography). These are creative reference points, not measured network-specific shot durations or a mandate to imitate.

Pacing classes: `establishing`, `observational`, `scientific_explainer`, `anticipation`, `stalking`, `action`, `aftermath`, `reflection`, `transition`.
- Establishing: hold enough to understand habitat/subject.
- Observation/stalking: suspense can grow through longer shots, gaze/reaction and sound; do not reflexively cut faster.
- Action: cut on meaningful movement with geographic clarity; preserve continuous behavior; fast cuts are optional, not required.
- Aftermath/reflection: allow the result to register; use natural ambience or meaningful quiet.
- Scientific explanation: make mechanisms legible; avoid frantic illustrative montage.
No fixed shot duration, sentence-to-shot ratio or mandatory silence length. Treat actual MP3 pauses as opportunities, not obligatory cut markers.

## Pause interpretation
Measure audio intervals separately from narrative interpretation. Possible editorial labels: `breath`, `information_absorption`, `suspense`, `action_priority`, `emotional_reflection`, `story_transition`, `uncertain`. Keep picture through a pause when warranted. A 1.5s gap is not automatically a cut or a cue to add music.

## Selection hierarchy
Correct action and non-misleading evidence > character continuity > story logic > shot-to-shot geography > rhythm > beauty. Source folder of current part is first preference. Cross-part usage is optional and annotated with source part, reason, and impact on other parts. A candidate can be rejected even when its animal/keyword matches.

## Shot sequence
Plan a sequence, not isolated clips: establish spatial relationship when needed; subject action; reactions; consequence; purposeful transition. Choose source in/out only from verified footage analysis. No invented durations, motion, events or cutaways. Preserve voice-over; visual gaps allowed. An `unfilled_visual_slot` includes what is needed and why no acceptable match exists.

## Sound
Music/SFX folders are shared at project level. Only select existing indexed files; distinguish music from natural production sound and Foley. Keep voice intelligible. Do not fill every pause with music; do not fake an animal call as observed evidence. Sound cues require source file and valid source in/out or remain suggestions/pending. Cross-part music continuity should follow story arc rather than reset at each MP3.

## Visual transition audit
For every adjacent shot and every part boundary: subject identity, direction of travel, screen geography, action phase, light/weather/season, focal attention, shot size, emotional direction, cause/effect. Mark intentional discontinuity as a motivated transition; otherwise warn and propose bridge or gap.


## IMPORTANT v4 pacing rule
The source MP3 is **continuous and not editorially paced**. Build visual shot timing on the **proposed edited voice timeline**, not the source audio clock. Use story-first pause proposals and revise them against real footage before finalizing visual placement. A voice-free interval may carry a continuous shot or ambience; it does not demand a cut. See `voice-pacing.md`.
