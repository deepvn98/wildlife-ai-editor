# Own and Stock footage (projects whose footage folders are labelled by the user)

These rules govern such projects and override any ordering, trimming or reuse rule elsewhere. Projects without Own/Stock labels use the legacy references.

## Own: hard constraints
Own is the action footage the editor already chose, cut and put in order. The application places each Own clip whole, in that order, at the narration it
illustrates. You decide what each clip shows, where in the voice it belongs, and you report every collision.
1. **Use 100% of the Own clips.** None left out, none repeated; each Own file once.
2. **Whole length, user's order.** First to last frame. Never cut, trim, reorder, speed up, slow down or stretch.
3. **Only inside the user's climax range**, which is locked.
4. **Each clip is aligned with the sentence or group of sentences whose narration tells what the clip shows** (`anchor_sentence`; anchors never decrease because
   the order is fixed). A clip may run across several sentences; several clips may share one anchor. Do not stack clips on a sentence that cannot hold them:
   spread them over the sentences they illustrate.
5. Own clips are not simply laid back to back because they are in order: Stock or an empty window may sit between them when the story needs it.

**When 1-4 cannot all hold, report; do not repair silently.** Do not leave a clip out, reorder, shorten or move a clip earlier than the voice reaches it.
Keep the clip included, give the best anchor you can, and describe the collision in `order_conflict`: which clips and sentences, and the kind: *order* (the fixed
order contradicts the story the narration tells), *timing* (the clips need more time than their sentences and growable gaps give) or *evidence* (the frames do not
show what the narration tells there). If the task text still offers leaving a clip out or accepting less than 100%, this rule governs: report instead of dropping.
An order that seems wrong goes in `order_suggestion`; the user decides. A plan with an unresolved conflict is not valid and must not be called so.

## Voice-picture alignment (the highest priority)
- Align by meaning, not by keywords. Read each clip's moments, `start_state` and `end_state` against what each sentence tells, and check WHEN the key
  action happens inside the clip relative to the sentences it spans.
- **Semantic reveal.** The picture arrives when the voice reveals the information. It may prepare or hint (a place, a reaction, a landscape detail) but must
  not disclose an outcome before the voice reaches it: no kill before the narration kills, no result before its cause. Word-by-word or frame sync is not
  needed; the order of information and action is.
- Illustrative only, not real footage: if the voice first says a herd must reach water before the dry season peaks and then says a faint wind carries
  the scent of the river, show the herd (wide, then medium) during the first sentence and grass moving or a lifted head during the second. Do not run all
  the wind footage before the voice mentions the wind, nor show the herd's reaction to the scent before it.

## Stock: flexible editing
Stock is supporting footage, often long and uncut. It fills everything outside the climax, and inside the climax the stretches with no Own clip (before the
first, between two, after the last) when that truly helps: a reaction, a viewpoint, a place, a transition, a detail the user described. In the climax it
must not break the Own action.
- Not all Stock has to be used. Choose by what the narration says (`text`, `required_visuals`), the user's description (`story_description`) and the
  clip's metadata and moments; never by a keyword alone. The description names details of the story in order; where a Stock moment shows one and the
  moment fits, use it. If description and narration contradict each other, do not build a false event: choose what the narration supports and write the clash in
  `story_conflicts`.
- Choose In/Out inside usable moments. One file may give several shots from different parts of it. Avoid repeating the same moment or look-alike pictures
  without purpose (the reuse ban applies to Own, not to Stock).
- Shot length follows content and rhythm: long for observation or establishing, shortened when a long clip would slow the film. No fixed duration.
- Do not use Stock of the wrong subject or action just to cover time. An imperfect but close shot may be used with fit `approximate_needs_review`.
- Never speed up, slow down or stretch footage. Describe only what the frames support.

## Missing footage
When no footage fits a window, return no shots for it and say what is needed in `missing` (subject, scene type, action, setting, how long). A stage the story
needs but no footage shows stays a stated gap; never invent the footage or the event.

## Reporting
Unresolved collisions go in `order_conflict` (Own) or `story_conflicts` (description versus narration); gaps go in `missing`. Leaving Stock unused is allowed and
needs no report. If the data given is not enough to check something, say so instead of claiming it was checked.
