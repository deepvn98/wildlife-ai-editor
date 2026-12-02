"""Stage 2: project-wide story map and narrative beats (skill step 3 and 4).

Claude reads every part's transcript, then groups consecutive transcript segments into beats. Python checks the
grouping covers each part completely and in order, then resolves each beat to source-audio timestamps.
"""
from app.build.pipeline import StageCtx, StageOutcome
from app.build.sentences import sentence_list
from app.build.stages import common
from app.build.store import fingerprint, read_optional
from app.media.sources import description_fingerprint as src_fingerprint
from app.sfx import narration as N
from app.storage.file_storage import write_json_atomic
from app.workspace.manager import now_iso

PROMPT_VERSION = "story-2"
PACING_CLASSES = ["establishing", "observational", "scientific_explainer", "anticipation", "stalking", "action", "aftermath", "reflection", "transition"]

SCHEMA = {
    "type": "object",
    "required": ["logline", "central_question", "parts"],
    "properties": {
        "logline": {"type": "string"},
        "central_question": {"type": "string"},
        "characters": {"type": "array", "items": {"type": "object", "properties": {"label": {"type": "string"}, "description": {"type": "string"}}, "required": ["label", "description"]}},
        "action_climax_beat_id": {"type": "string"},
        "structural_climax_beat_id": {"type": "string"},
        "cross_part_bridges": {"type": "array", "items": {"type": "object", "properties": {"from_part_id": {"type": "string"}, "to_part_id": {"type": "string"}, "bridge": {"type": "string"}}, "required": ["from_part_id", "to_part_id", "bridge"]}},
        "uncertain_claims": {"type": "array", "items": {"type": "string"}},
        "parts": {
            "type": "array",
            "items": {
                "type": "object", "required": ["part_id", "summary", "beats"],
                "properties": {
                    "part_id": {"type": "string"}, "summary": {"type": "string"},
                    "climax": {"type": "object", "required": ["from_sentence", "to_sentence", "rationale"], "properties": {
                        "from_sentence": {"type": "integer"}, "to_sentence": {"type": "integer"}, "rationale": {"type": "string"}, "confidence": {"type": "number"}}},
                    "beats": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["beat_id", "start_segment", "end_segment", "story_purpose", "action_or_claim", "tension_level", "pacing_class", "required_visuals"],
                            "properties": {
                                "beat_id": {"type": "string"}, "start_segment": {"type": "string"}, "end_segment": {"type": "string"},
                                "story_purpose": {"type": "string"}, "action_or_claim": {"type": "string"}, "emotional_state": {"type": "string"},
                                "tension_level": {"type": "integer"}, "pacing_class": {"type": "string", "enum": PACING_CLASSES},
                                "required_visuals": {"type": "string"}, "search_terms": {"type": "array", "items": {"type": "string"}},
                            },
                        },
                    },
                },
            },
        },
    },
}

TASK = """Read ALL part transcripts first, then produce the project story map and, for each part, its narrative beats.
- A beat is the smallest meaningful narrative action/change or sustained idea. It groups CONSECUTIVE transcript segments
  (start_segment..end_segment, inclusive). Do not split by punctuation or by a fixed length.
- Every segment of a part must belong to exactly one beat, in order, with no gaps and no overlaps.
- beat_id values must be unique across the whole project (for example b01, b02 ...).
- pacing_class is the rhythm the picture should follow for that beat; required_visuals says what the picture must show for the narration to be truthful.
- Track action climax and structural/answer climax separately. Describe cross-part bridges only where the story supports them.
- Use generic labels for animals ('a lioness'); do not assert individual identity you cannot know. Flag uncertain claims."""


CLIMAX_TASK = """
CLIMAX RANGE: the user described the action of the climax of some parts (`climax_guide.description`) but did not choose which voice sentences it covers. For each part whose
`climax_guide.needs_range` is true, return `climax`: from_sentence and to_sentence, the numbers (from that part's `sentences`) of the FIRST and LAST sentence that tell the
described action, and a one-sentence rationale. Use only numbers that appear in `sentences`; the range must be continuous and cover the whole described action, not the
introduction or the aftermath. If the description cannot be located in the narration, omit `climax` for that part. For parts without `needs_range` do not return `climax`.
The user confirms the range afterwards: you only propose."""


def own_input(svc, project_id: str) -> dict:
    out = {"claude": list(svc.runner.config()), "prompt": PROMPT_VERSION}
    status = svc.media.status(project_id)
    if status.mode == "milestone2":  # the guide the user wrote (never Claude's own proposal, so storing a proposal does not make this step stale)
        out["climax_guide"] = [[s.segment_id, s.climax.description.strip(), s.climax.from_sentence if s.climax.range_source == "user" else None,
                                s.climax.to_sentence if s.climax.range_source == "user" else None, s.climax.from_text.strip(), s.climax.to_text.strip()] for s in status.segments]
    return out


def has_output(svc, project_id: str) -> bool:
    return svc.paths(project_id).story_map.exists()


def _segments(svc, paths, parts) -> dict[str, list[dict]]:
    return {p.part_id: common.transcript(paths, p.part_id)["segments"] for p in parts}


def validate_story(data: dict, segments: dict[str, list[dict]], needs: dict[str, int] | None = None) -> None:
    """`needs`: part_id -> number of sentences, for the parts where Claude is asked to propose the climax range."""
    common.reject_duplicate_parts(data)
    for p in data.get("parts", []):
        c = p.get("climax")
        if c is not None and needs is not None and p.get("part_id") in needs:
            n = needs[p["part_id"]]
            a, z = int(c["from_sentence"]), int(c["to_sentence"])
            if not 1 <= a <= z <= n:
                raise ValueError(f"Part {p['part_id']}: climax must satisfy 1 <= from_sentence <= to_sentence <= {n} (the sentence numbers in `sentences`); you returned {a}-{z}.")
    seen_parts = {p["part_id"]: p for p in data.get("parts", [])}
    missing = [pid for pid in segments if pid not in seen_parts]
    if missing:
        raise ValueError(f"These parts are missing from your answer: {missing}")
    extra = [pid for pid in seen_parts if pid not in segments]
    if extra:
        raise ValueError(f"These part ids do not exist: {extra}")
    all_ids: set[str] = set()
    for pid, segs in segments.items():
        order = {s["segment_id"]: i for i, s in enumerate(segs)}
        beats = seen_parts[pid].get("beats", [])
        if not beats:
            raise ValueError(f"Part {pid} has no beats.")
        expected_next = 0
        for b in beats:
            bid = b["beat_id"]
            if bid in all_ids:
                raise ValueError(f"beat_id {bid!r} is used twice; ids must be unique across the project.")
            all_ids.add(bid)
            if b["start_segment"] not in order or b["end_segment"] not in order:
                raise ValueError(f"Beat {bid} refers to a segment that does not exist in part {pid} (valid ids: {segs[0]['segment_id']}..{segs[-1]['segment_id']}).")
            a, z = order[b["start_segment"]], order[b["end_segment"]]
            if a > z:
                raise ValueError(f"Beat {bid} ends before it starts.")
            if a != expected_next:
                raise ValueError(f"Part {pid}: beat {bid} starts at segment index {a} but the previous beat ended at {expected_next - 1}; beats must cover every segment in order without gaps or overlaps.")
            expected_next = z + 1
            if not 1 <= int(b["tension_level"]) <= 5:
                raise ValueError(f"Beat {bid}: tension_level must be 1-5.")
        if expected_next != len(segs):
            raise ValueError(f"Part {pid}: the beats stop before the last segment ({segs[-1]['segment_id']}); every segment must be covered.")
    for key in ("action_climax_beat_id", "structural_climax_beat_id"):
        v = data.get(key)
        if v and v not in all_ids:
            raise ValueError(f"{key} {v!r} is not one of the beat ids.")


def run(ctx: StageCtx) -> StageOutcome:
    svc, pid, paths = ctx.svc, ctx.project_id, ctx.paths
    parts = common.parts(svc, pid)
    segments = _segments(svc, paths, parts)
    ctx.progress(0.05, "Reading the transcripts", "story_reading", {})

    payload = {"parts": [
        {"part_id": p.part_id, "order_index": p.index, "name": p.name, "duration_seconds": common.transcript(paths, p.part_id)["duration_seconds"],
         "segments": [{"segment_id": s["segment_id"], "start_seconds": s["start_seconds"], "end_seconds": s["end_seconds"], "text": s["text"]} for s in segments[p.part_id]]}
        for p in parts
    ]}
    needs: dict[str, int] = {}
    if common.is_milestone2(svc, pid):
        for entry, p in zip(payload["parts"], parts):
            c = p.climax
            if c.from_text.strip() and c.to_text.strip():  # the user copied the first and the last sentence: matched exactly, Claude is not asked and cannot change the range
                span = common.climax_span(svc, pid, p)  # raises (climax_text_not_found / _ambiguous / _order) before any Claude call
                entry["climax_guide"] = {"description": c.description, "user_range": list(span) if span else None, "needs_range": False}
                continue
            fp = src_fingerprint(c.description)
            confirmed = c.range_source == "claude" and c.range_confirmed and c.proposal_for == fp and c.from_sentence is not None
            user_range = c.range_source == "user" and c.from_sentence is not None
            wants = bool(c.description.strip()) and not user_range and not confirmed
            entry["climax_guide"] = {"description": c.description, "user_range": [c.from_sentence, c.to_sentence] if c.range_source == "user" and c.from_sentence is not None else None,
                                     "needs_range": wants}
            if wants:
                sl = sentence_list(paths, p.part_id) or []
                if sl:
                    entry["sentences"] = [{"n": x["n"], "text": x["text"]} for x in sl]
                    needs[p.part_id] = len(sl)
                else:
                    entry["climax_guide"]["needs_range"] = False
    task = TASK + (CLIMAX_TASK if needs else "")
    prompt = common.make_prompt("story_map", task, payload, "references/story-and-beats.md", "references/editorial-style.md")
    ctx.check_cancel()
    ctx.progress(0.15, "Asking Claude for the story map", "claude_call", {"what": "story"})
    result = svc.runner.call(stage="story_map", prompt=prompt, schema=SCHEMA, validate=lambda d: validate_story(d, segments, needs), log_dir=paths.ai_calls)
    data = result.data

    stamp = now_iso()
    prov = common.provenance(svc, "story_map", PROMPT_VERSION, [result])
    resolved_beats: dict[str, list[dict]] = {}
    for part in parts:
        tr = common.transcript(paths, part.part_id)
        segs = {s["segment_id"]: s for s in tr["segments"]}
        order = [s["segment_id"] for s in tr["segments"]]
        words = tr["words"]
        first_word = {sid: next((w["word_id"] for w in words if w["segment_id"] == sid), None) for sid in order}
        last_word = {sid: next((w["word_id"] for w in reversed(words) if w["segment_id"] == sid), None) for sid in order}
        claude_part = next(p for p in data["parts"] if p["part_id"] == part.part_id)
        beats = []
        for b in claude_part["beats"]:
            sids = order[order.index(b["start_segment"]): order.index(b["end_segment"]) + 1]
            beats.append({
                "beat_id": b["beat_id"], "part_id": part.part_id, "source_segment_ids": sids,
                "source_audio_start_seconds": segs[sids[0]]["start_seconds"], "source_audio_end_seconds": segs[sids[-1]]["end_seconds"],
                "first_word_id": first_word[sids[0]], "last_word_id": last_word[sids[-1]],
                "text": " ".join(segs[s]["text"] for s in sids), "story_purpose": b["story_purpose"], "action_or_claim": b["action_or_claim"],
                "emotional_state": b.get("emotional_state", ""), "tension_level": int(b["tension_level"]), "pacing_class": b["pacing_class"],
                "required_visuals": b["required_visuals"], "search_terms": b.get("search_terms", []),
            })
        resolved_beats[part.part_id] = beats
        write_json_atomic(paths.beats(part.part_id), {
            "schema_version": 1, "project_id": pid, "part_id": part.part_id, "order_index": part.index, "created_at": stamp, "updated_at": stamp,
            "status": "completed", "review_state": "unreviewed", "revision": 1, "analysis_provenance": prov,
            "summary": claude_part["summary"], "beats": beats,
        })
    write_json_atomic(paths.story_map, {
        "schema_version": 1, "project_id": pid, "created_at": stamp, "updated_at": stamp, "status": "completed", "review_state": "unreviewed", "revision": 1,
        "analysis_provenance": prov, "logline": data["logline"], "central_question": data["central_question"], "characters": data.get("characters", []),
        "action_climax_beat_id": data.get("action_climax_beat_id", ""), "structural_climax_beat_id": data.get("structural_climax_beat_id", ""),
        "cross_part_bridges": data.get("cross_part_bridges", []), "uncertain_claims": data.get("uncertain_claims", []),
        "parts": [{"part_id": p["part_id"], "summary": p["summary"], "beat_ids": [b["beat_id"] for b in resolved_beats[p["part_id"]]]} for p in data["parts"]],
    })
    for p in data["parts"]:  # Claude's proposals wait for the user's confirmation; a range the user chose is never replaced
        if p.get("climax") and p["part_id"] in needs:
            c = p["climax"]
            svc.media.propose_climax(pid, p["part_id"], int(c["from_sentence"]), int(c["to_sentence"]), c.get("rationale", ""))
    ctx.progress(0.9, "Labelling the narration for the sound designer", "story_sfx_tags", {})
    tag_summary = tag_sfx_beats_safely(svc, pid, ctx)                      # best effort: Step 3 is done whatever happens here
    ctx.progress(1.0, "Story map saved", "stage_saved", {})
    content = {"logline": data["logline"], "beats": {pid_: [[b["beat_id"], b["source_segment_ids"][0], b["source_segment_ids"][-1], b["pacing_class"]] for b in bs] for pid_, bs in resolved_beats.items()}}
    return StageOutcome(output_fp=fingerprint(content), summary={"beats": sum(len(v) for v in resolved_beats.values()), "claude_calls": 1, "cost_usd": result.cost_usd, "sfx_tags": tag_summary})


SFX_TAGS_PROMPT_VERSION = N.TAGS_VERSION


def _tag_prompt(payload: dict) -> str:
    import json

    return chr(10).join([
        "### STAGE: story_sfx_tags",
        "You read the narration of documentary beats for a sound designer. Follow the task exactly. Never invent; if the text does not say it, do not list it.",
        "",
        "### TASK",
        N.TASK.strip(),
        "",
        "### INPUT_JSON",
        "```json",
        json.dumps(payload, ensure_ascii=False, indent=1),
        "```",
        "",
        "Return only the JSON object required by the schema.",
    ])


def tag_sfx_beats(svc, pid: str, ctx=None, force: bool = False) -> dict:
    """Labels the saved beats for the Sound Designer, one Claude call per part, into `narrative_beats_sfx.json` (a file of its own: narrative_beats.json, the step's fingerprints and every later step are untouched).
    A part whose labels are already current is skipped (no call) unless `force`; an accepted answer is kept on disk per part, so a failure of one part does not lose the others."""
    paths = svc.paths(pid)
    parts = [p for p in common.parts(svc, pid)]
    names = {p.part_id: p.name for p in parts}
    done = cached = 0
    cost = 0.0
    for i, part_id in enumerate(N.part_ids(paths)):
        beats = (read_optional(paths.beats(part_id)) or {}).get("beats", [])
        fp = N.beats_fp(beats)
        cur = read_optional(N.tags_path(paths, part_id))
        if not force and cur and cur.get("tags_version") == N.TAGS_VERSION and cur.get("beats_fp") == fp:
            cached += 1
            continue
        if ctx is not None:
            ctx.check_cancel()
            ctx.progress(0.9 + 0.09 * i / max(1, len(parts)), f"Labelling the narration of {names.get(part_id, part_id)}", "story_sfx_tags", {"part": part_id})
        sentences = sentence_list(paths, part_id) or []
        payload = N.make_input(part_id, names.get(part_id, part_id), beats, sentences)
        res, was_cached = common.call_cached(svc, paths, "story_sfx_tags", part_id, _tag_prompt(payload), N.schema(), lambda d, pid_=part_id, b=beats, s=sentences: N.validate(d, pid_, b, s), 600.0)
        entry = next(x for x in res.data["parts"] if x["part_id"] == part_id)
        write_json_atomic(N.tags_path(paths, part_id), {
            "schema_version": 1, "tags_version": N.TAGS_VERSION, "project_id": pid, "part_id": part_id, "beats_fp": fp, "created_at": now_iso(),
            "analysis_provenance": common.provenance(svc, "story_sfx_tags", SFX_TAGS_PROMPT_VERSION, [res]), "beats": entry["beats"]})
        done += 1
        cost += res.cost_usd
        cached += 1 if was_cached else 0
    common.clear_part_cache(paths, "story_sfx_tags")
    return {"labelled": done, "reused": cached, "cost_usd": round(cost, 4), "status": N.tag_status(paths)}


def tag_sfx_beats_safely(svc, pid: str, ctx=None) -> dict:
    """Used inside Step 3: any failure (usage limit, a bad answer, no connection) only leaves the labels missing; the step itself stays done and the labels can be made later from the Auto SFX card."""
    from app.build.jobs import JobCancelled

    try:
        return tag_sfx_beats(svc, pid, ctx)
    except JobCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        return {"labelled": 0, "error": getattr(e, "code", type(e).__name__), "message": str(getattr(e, "message", e))[:300]}


def output(svc, project_id: str) -> dict:
    paths = svc.paths(project_id)
    story = read_optional(paths.story_map)
    if story is None:
        return {}
    out_beats = {}
    for p in common.parts(svc, project_id):
        beats = (read_optional(paths.beats(p.part_id)) or {}).get("beats", [])
        tags = read_optional(N.tags_path(paths, p.part_id)) or {}
        fresh = tags.get("tags_version") == N.TAGS_VERSION and tags.get("beats_fp") == N.beats_fp(beats)
        by_id = {b["beat_id"]: b for b in tags.get("beats", [])} if fresh else {}
        out_beats[p.part_id] = [{**b, "sfx": {"species": by_id[b["beat_id"]]["species"], "events": by_id[b["beat_id"]]["events"]}} if b["beat_id"] in by_id else b for b in beats]
    return {"story_map": story, "beats": out_beats}
