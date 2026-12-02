"""The Own clips are placed at the narration they illustrate (not just one after the other), in the editor's order, and nothing is forced where it does not fit."""
import shutil

import pytest
from test_pipeline import w, m2  # noqa: F401  (the shared worlds)
from test_milestone2 import action_plan, add_own, add_stock, plan, prompt_input, set_range

from app.build import own_anchor

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe are required")

FPS = 25.0


def starts(*pairs):
    return {n: t for n, t in pairs}


def bnd(**caps):
    """bnd(j3=24.5) -> the gap after sentence 3 may grow by 24.5 s"""
    return {int(k[1:]): {"gap_id": f"g{int(k[1:]):04d}", "capacity": v} for k, v in caps.items()}


# ------------------------------------------------------------------ the arithmetic
def test_clips_that_fit_before_the_next_sentence_need_no_extra_time_and_leave_the_rest_free():
    S = starts((3, 10.0), (4, 18.52), (5, 27.04), (6, 35.56))
    assert own_anchor.plan_extensions([4.0, 6.0], [3, 4], S, bnd(j3=24.5, j4=24.5), FPS, 5, 35.56) == {}
    out = own_anchor.place_chain([4.0, 6.0], [3, 4], lambda n: {3: 10.0, 4: 18.52, 5: 27.04, 6: 35.56}[n], 35.56, FPS)
    assert [(p["start"], p["end"], p["late"]) for p in out["placed"]] == [(10.0, 14.0, 0.0), (18.52, 24.52, 0.0)] and out["unplaced"] == []
    assert own_anchor.free_intervals(out["placed"], 10.0, 35.56) == [(14.0, 18.52, 0, 1), (24.52, 35.56, 1, None)]


def test_a_clip_that_overruns_makes_the_gap_before_the_next_sentence_grow_and_nothing_else():
    S = starts((3, 10.0), (4, 18.52), (5, 27.04), (6, 35.56))
    ext = own_anchor.plan_extensions([12.0, 6.0], [3, 4], S, bnd(j2=24.5, j3=24.5, j4=24.5, j5=24.5), FPS, 5, 35.56)
    assert list(ext) == ["g0003"], "the gap right before sentence 4 (after sentence 3), not an earlier or later one"
    assert ext["g0003"] == pytest.approx(22.0 - 18.52 + 1 / FPS, abs=1e-6)


def test_an_extension_beyond_a_gap_limit_spills_to_the_gap_before_it_never_past_the_limit():
    S = starts((3, 10.0), (4, 18.52), (5, 27.04), (6, 35.56))
    ext = own_anchor.plan_extensions([3.0, 3.0, 40.0, 5.0], [3, 3, 3, 5], S, bnd(j3=10.0, j4=24.5), FPS, 5, 35.56)
    assert ext["g0004"] == pytest.approx(24.5) and ext["g0003"] > 0 and ext["g0003"] <= 10.0 + 1e-9


def test_a_gap_that_may_not_grow_leaves_the_clip_late_and_it_is_said_so():
    S = {3: 10.0, 4: 18.52, 5: 27.04, 6: 35.56}
    ext = own_anchor.plan_extensions([20.0, 5.0], [3, 4], starts(*S.items()), bnd(), FPS, 5, 35.56)
    assert ext == {}
    out = own_anchor.place_chain([20.0, 5.0], [3, 4], lambda n: S[n], 35.56, FPS)
    late = out["placed"][1]
    assert late["start"] == pytest.approx(30.0) and late["late"] == pytest.approx(11.48) and late["after_sentence"] is True, "starts after its sentence has ended"


def test_a_clip_that_does_not_fit_before_the_end_of_the_climax_stays_out_with_every_clip_after_it():
    S = {3: 10.0, 4: 18.52, 5: 27.04}
    out = own_anchor.place_chain([8.0, 30.0, 2.0], [3, 4, 4], lambda n: S[n], 27.04, FPS)
    assert [p["index"] for p in out["placed"]] == [0] and out["unplaced"] == [1, 2], "the small last clip does not jump the queue: the order is never changed"


def test_two_clips_on_one_sentence_follow_each_other_without_a_gap_or_a_complaint():
    S = {3: 10.0, 4: 40.0}
    out = own_anchor.place_chain([4.0, 5.0], [3, 3], lambda n: S[n], 40.0, FPS)
    assert out["placed"][1]["start"] == out["placed"][0]["end"] and out["placed"][1]["after_sentence"] is False


# ------------------------------------------------------------------ in the pipeline
def test_the_action_step_asks_for_the_sentence_of_each_clip_and_the_plan_keeps_it(m2):
    o = m2
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    p = prompt_input(o, "action_sequence")["parts"][0]
    assert [s["n"] for s in p["climax"]["sentences"]] == [3, 4, 5, 6] and all(s["speech_seconds"] > 0 for s in p["climax"]["sentences"]) and p["climax"]["gap_after_seconds"] == 5.5
    chain = action_plan(o)["own_chain"]
    assert [c["anchor_sentence"] for c in chain] == [3, 4, 5] and all(c["anchor_reason"] for c in chain)
    assert action_plan(o)["climax_range"] == [3, 6]


def test_anchors_that_go_backwards_are_refused_because_the_order_is_final(m2):
    o = m2
    o.mp.setenv("FAKE_ANCHORS", "1:5,2:3")  # clip 2 would show before clip 1 in the story
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "failed"
    e = o.stage("action_sequence")["error"]
    assert "never decrease" in (e["message"] + str(e.get("details"))), e


def test_an_order_conflict_is_reported_with_its_words_and_nothing_is_reordered(m2):
    o = m2
    o.mp.setenv("FAKE_ORDER_CONFLICT", "Clip 3 (the kill) is filmed before clip 2 (the chase) but the narration tells the chase first.")
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    vp = plan(o)
    assert [s["own_order"] for s in sorted((s for s in vp["shots"] if s["kind"] == "own"), key=lambda s: s["edited_part_start_seconds"])] == [1, 2, 3]
    cf = [c for c in vp["conflicts"] if c["type"] == "own_order_conflict"]
    assert cf and "the narration tells the chase first" in cf[0]["detail"]
    review = o.load("plans/draft/sequence_review.json")
    assert any(i["type"] == "own_order_conflict" and i["severity"] == "major" for i in review["issues"])
    assert any(r["type"] == "own_order_conflict" for r in o.load("plans/draft/master_editing_plan.json")["approval_requests"])


def test_stock_choice_sees_the_users_description_the_windows_inside_the_climax_and_all_stock_metadata(m2):
    o = m2
    add_stock(o, n=3)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    p = prompt_input(o, "visual_plan")["parts"][0]
    assert p["story_description"].startswith("The pride stalks"), "the description of step 1 reaches the picture step, for every window"
    inside = [x for x in p["windows"] if x.get("inside_climax")]
    assert inside and all(x["after_own"] is not None or x["before_own"] is not None for x in inside)
    assert any(x["sentences"] and all(t["text"] and t["end"] > t["start"] for t in x["sentences"]) for x in inside), "each free stretch carries the sentences that play during it, with their timing"
    assert len(p["stock_clips"]) == 3 and all(c["subject"] and c["action"] and c["environment"] and c["moments"] for c in p["stock_clips"])
    assert p["climax"]["own_chain"][0]["placed_start_seconds"] is not None


def test_a_clip_never_starts_before_its_sentence(m2):
    o = m2
    add_own(o, n=3, secs=6)
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    al = plan(o)["own_alignment"]
    assert al and all(x["start_seconds"] >= x["anchor_start_seconds"] - 1 / 25 for x in al)
    assert o.stage("validate")["state"] == "done"
    assert any(c["id"].startswith("own_at_narration") and c["status"] == "pass" for c in o.load("plans/draft/review_report.json")["checks"])


# ------------------------------------------------------------------ the footage list
def report(o):
    return o.load("plans/draft/master_editing_plan.json")["footage_report"]


def test_the_footage_list_accounts_for_every_file_and_names_who_decided(m2):
    o = m2
    add_own(o, n=9, secs=10)  # 12 Own clips for a tiny climax: the last ones cannot be placed
    add_stock(o, n=3)
    set_range(o, 3, 4)
    assert o.run()["state"] == "done"
    rows = report(o)
    assert len(rows) == 12 + 3 and {r["kind"] for r in rows} == {"own", "stock"}
    own = {r["file_name"]: r for r in rows if r["kind"] == "own"}
    assert own["clip0.mp4"]["status"] == "used" and own["clip0.mp4"]["uses"][0]["sentences"] and own["clip0.mp4"]["anchor_sentence"] == 3 and own["clip0.mp4"]["uses"][0]["project_start_seconds"] >= 0
    gone = [r for r in own.values() if r["status"] == "unused"]
    assert gone and all((r["decided_by"], r["reason_code"]) == ("scheduler", "no_time_in_climax") for r in gone), "no clip is dropped by Claude any more; what does not fit is named by the scheduler"
    stock_used = [r for r in rows if r["kind"] == "stock" and r["status"] == "used"]
    assert stock_used and all(u["project_end_seconds"] > u["project_start_seconds"] for r in stock_used for u in r["uses"])


def test_a_stock_file_claude_never_chose_is_told_apart_from_one_the_scheduler_dropped(m2):
    o = m2
    o.mp.setenv("FAKE_NO_STOCK_SHOTS", "1")
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    stock = [r for r in report(o) if r["kind"] == "stock"]
    assert stock and all((r["status"], r["decided_by"], r["reason_code"]) == ("unused", "claude", "claude_not_chosen") for r in stock)
    assert all(r["what_it_shows"] for r in stock)


def test_what_claude_chose_but_the_layout_had_no_room_for_is_marked_as_the_schedulers_decision(m2):
    o = m2
    o.mp.setenv("FAKE_STOCK_OVERFLOW", "1")
    add_stock(o, n=4)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    stock = [r for r in report(o) if r["kind"] == "stock"]
    dropped = [r for r in stock if r["dropped_in"]]
    assert dropped, "Claude asked for more footage than a window holds: the extra shots are recorded as dropped by the layout, even for a file that is used elsewhere"
    assert all(r["decided_by"] == "scheduler" and "window" in r["reason"] for r in dropped if r["status"] == "unused")
    assert all(r["status"] == "used" or r["decided_by"] in ("claude", "scheduler") for r in stock)


def test_an_own_clip_that_does_not_fit_is_the_schedulers_decision_not_claudes(m2):
    o = m2
    add_own(o, n=12, secs=10)
    add_stock(o, n=2)
    set_range(o, 3, 4)
    assert o.run()["state"] == "done"
    rows = [r for r in report(o) if r["kind"] == "own" and r["status"] == "unused"]
    assert rows and all((r["decided_by"], r["reason_code"]) == ("scheduler", "no_time_in_climax") for r in rows)
    assert o.load(f"parts/{o.sid}/plans/visual_plan.json")["footage_report"] == [r for r in report(o)]


def test_a_clash_between_the_description_and_the_narration_is_reported_not_built(m2):
    o = m2
    o.mp.setenv("FAKE_STORY_CONFLICT", "The description wants the wind before the lioness lifts her head; the narration tells the hunt first.")
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    cf = [c for c in plan(o)["conflicts"] if c["type"] == "description_conflict"]
    assert cf and "narration tells the hunt first" in cf[0]["detail"]
    assert any(i["type"] == "description_conflict" for i in o.load("plans/draft/sequence_review.json")["issues"])


# ------------------------------------------------------------------ voice sentences reach the review; visual grammar checks
def test_the_review_and_the_picture_step_get_the_sentences_under_each_shot_with_timestamps(m2):
    o = m2
    add_stock(o, n=3)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    vp = plan(o)
    assert vp["sentence_timeline"] and all(t["end"] > t["start"] and t["text"] for t in vp["sentence_timeline"])
    assert all("sentences" in s for s in vp["shots"]) and any(s["sentences"] for s in vp["shots"]), "every shot records the sentences playing under it (none when it sits in a silent gap)"
    import json as _j, re as _re
    pat = _re.compile(r"### INPUT_JSON" + chr(10) + "```json" + chr(10) + "(.*?)" + chr(10) + "```", _re.S)
    inputs = [_j.loads(pat.search(_j.loads(f.read_text(encoding="utf-8"))["prompt"]).group(1)) for f in sorted((o.dir / "ai" / "calls").glob("sequence_review_*.json"))]
    film = next(i for i in inputs if "film" in i)["film"][0]["items"]
    shots = [x for x in film if "shot_id" in x]
    assert shots and all(x["sentences"] or x["during_silence"] for x in shots)
    assert any(x["sentences"] and {"n", "start", "end", "text"} <= set(x["sentences"][0]) for x in shots)
    stock = prompt_input(o, "visual_plan")["parts"][0]["stock_clips"]
    assert all("camera_motion" in c and "shot_type" in c for c in stock)


def _shot(i, media, a, z, shot_type="wide", subject="a lioness", kind="stock"):
    return {"shot_id": f"s{i}", "media_id": media, "media_path": f"{media}.mp4", "kind": kind, "verified_source_in_seconds": a, "verified_source_out_seconds": z, "shot_type": shot_type, "subject": subject}


def test_grammar_findings_flag_lookalikes_long_runs_and_a_close_shot_before_the_subject_is_established():
    from app.build.stages.sequence_review import grammar_findings

    shots = [_shot(1, "a", 0, 4, "close"), _shot(2, "a", 3.8, 7), _shot(3, "b", 0, 3, "wide", "a zebra"), _shot(4, "b", 10, 13, "wide", "a zebra"),
             _shot(5, "c", 0, 3, "wide", "a zebra"), _shot(6, "d", 0, 3, "wide", "a zebra")]
    out = grammar_findings("p1", shots)
    kinds = [(f["type"], tuple(f["shot_ids"])) for f in out]
    assert ("repeated_shot", ("s1", "s2")) in kinds, "same moment twice in a row"
    assert any(f["type"] == "broken_flow" and f["shot_ids"] == ["s1"] and "established" in f["detail"] for f in out), "a close shot opens the subject"
    assert any(f["type"] == "broken_flow" and len(f["shot_ids"]) >= 4 for f in out), "a run of wide shots"
    assert grammar_findings("p1", [_shot(1, "a", 0, 4), _shot(2, "a", 20, 24, "medium")]) == [], "different parts of one file are fine"
