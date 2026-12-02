# Voice pacing: the gap rule and the two passes

The source recording is continuous narration, not a finished track. Its tiny gaps are measurements, not a pacing plan. The application builds the edited
voice by lengthening silences at sentence boundaries; the words, their order and their speed never change.

## The rule (set by the user, configurable in settings)
- Two consecutive sentences are separated by a **total gap of 5.5 s** (`sentence_gap_seconds`; the scheduler keeps it inside a 5.0-6.0 s band), at every
  sentence boundary the audio proved silent.
- The gap is a TOTAL, not an addition. `resulting_gap = existing_gap + additional_pause`. A silence the recording already has is never shortened or
  removed to reach the target; when the existing gap is already at or above the target, nothing is added.
- **Supporting sentences** (a sentence that closely completes the one before) may be grouped by you and given a shorter total gap, 0 to 5.5 s. A value
  below `existing_gap_seconds` simply means no extra pause. A `rest` boundary (a breath, a moment to take in, suspense, a transition) may likewise take
  its own shorter total.
- **Action hold** is the exception that is longer than 5.5 s: where real action in the picture needs time, the scheduler may lengthen a gap up to the
  backend limit (30 s by default, configurable; more needs the user's approval). You may point out where a hold would help; you never set it.
- Never place a pause inside a sentence. Never cut where the audio shows no clear silence (flag the boundary as unsafe instead). Never change the speed,
  order or completeness of the speech. No time-stretching, synthesis or re-recording.

## Pass A: story-first
For each beat decide which boundaries are full-gap boundaries and which belong to a group of closely linked sentences (supporting) or are a rest.
Judge by meaning: does the second sentence complete the first, or start a new thought? Return the groups and, for each, the TOTAL gap you want
(`resulting_gap_seconds`), a pause type, the reason and your confidence, exactly as the stage asks.

## Pass B: footage-informed
After the footage has been analysed, retune only the gaps inside the groups Pass A made (a group member may move within 0 to 5.5 s) so the narration
does not run ahead of the picture or leave a visible action without time. Boundaries that keep the full gap stay as they are. Never promise footage
that does not exist. Record why each change was made.

## Clocks
Original source time, edited-part time and global project time are different. All picture timing uses the edited or global clock. A pause is an inserted
interval with no source speech; the speech intervals map monotonically from source to edited time.

## Safe editing
Cut only at aligned, acoustically safe boundaries; keep breaths needed for intelligibility and reverberation tails. A narration-free interval is not
necessarily digital silence: ambience may continue. If alignment is unreliable, mark `needs_review` and do not propose a precise cut. Draft plans are
proposals until the app has rendered the voice.
