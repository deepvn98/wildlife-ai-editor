"""Milestone 2b/2c: the climax guide and its confirmation, Own / Stock footage, the Own chain in the user's order, the scheduler sizing the climax, MISSING_FOOTAGE."""
import json
import re
import shutil
from pathlib import Path

import pytest
from test_pipeline import GAP, make_clip, w, m2  # noqa: F401  (the shared worlds)

from app.media import sources as src
from app.schemas.models import FootageSource, Segment

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe are required")


# ------------------------------------------------------------------ helpers
def add_own(o, n=6, secs=10):
    folder = o.tp / "footage" / "one"
    for i in range(n):
        make_clip(folder / f"clip{3 + i}.mp4", secs, ["red", "blue", "gray", "white", "orange", "purple"][i % 6])


def add_stock(o, n=3, secs=8):
    folder = o.tp / "footage" / "stock"
    for i in range(n):
        make_clip(folder / f"stock{i}.mp4", secs, ["cyan", "magenta", "teal"][i % 3])
    r = o.c.post(f"/api/v1/projects/{o.pid}/segments/{o.sid}/sources", json={"path": str(folder), "kind": "stock"})
    assert r.status_code == 200, r.text


def media(o):
    return o.c.get(f"/api/v1/projects/{o.pid}/media").json()["segments"][0]


def set_range(o, a=3, b=6):
    assert o.c.put(f"/api/v1/projects/{o.pid}/segments/{o.sid}/climax", json={"description": "The pride stalks and takes down the prey.", "from_sentence": a, "to_sentence": b}).status_code == 200


def plan(o):
    return o.load(f"parts/{o.sid}/plans/visual_plan.json")


def action_plan(o):
    return o.load(f"parts/{o.sid}/plans/action_sequences.json")


def prompt_input(o, stage):
    files = sorted((o.dir / "ai" / "calls").glob(f"{stage}_*.json"))
    d = json.loads(files[-1].read_text(encoding="utf-8"))
    return json.loads(re.search(r"### INPUT_JSON\n```json\n(.*?)\n```", d["prompt"], re.S).group(1))


def confirm(o):
    r = o.c.post(f"/api/v1/projects/{o.pid}/segments/{o.sid}/climax/confirm")
    assert r.status_code == 200, r.text


# ------------------------------------------------------------------ 2b: the order of the Own clips
def test_the_own_order_is_natural_stable_and_never_the_file_system_order(tmp_path):
    for n in (10, 2, 1, 3, 20):
        (tmp_path / f"{n}.mp4").write_bytes(b"x")
    seg = Segment(segment_id="s", footage_folder=str(tmp_path))
    o = src.own_order(seg)
    assert [f["name"] for f in o["files"]] == ["1.mp4", "2.mp4", "3.mp4", "10.mp4", "20.mp4"], "1, 2, 3, 10, 20 and not 1, 10, 2, 20, 3"
    assert o["clear"] and o["confirmed"] and src.own_order(seg)["fingerprint"] == o["fingerprint"]


def test_the_order_runs_through_the_sources_in_the_order_they_were_added(tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    for d, names in ((a, ["3.mp4", "1.mp4"]), (b, ["2.mp4"])):
        d.mkdir()
        for n in names:
            (d / n).write_bytes(b"x")
    seg = Segment(segment_id="s", footage_folder=str(a), sources=[FootageSource(source_id="x", path=str(a)), FootageSource(source_id="y", path=str(b))])
    assert [f["name"] for f in src.own_order(seg)["files"]] == ["1.mp4", "3.mp4", "2.mp4"]  # folder A first (1, 3), then folder B


def test_stock_files_never_enter_the_own_order(tmp_path):
    root = tmp_path / "lib"
    (root / "stock").mkdir(parents=True)
    (root / "1.mp4").write_bytes(b"x")
    (root / "stock" / "2.mp4").write_bytes(b"x")
    from app.schemas.models import KindOverride

    seg = Segment(segment_id="s", footage_folder=str(root), sources=[FootageSource(source_id="x", path=str(root), overrides=[KindOverride(path=str(root / "stock"), kind="stock")])])
    assert [f["name"] for f in src.own_order(seg)["files"]] == ["1.mp4"]


def test_an_unclear_order_needs_the_users_confirmation(tmp_path):
    for n in ("intro.mp4", "chase.mp4", "kill.mp4"):
        (tmp_path / n).write_bytes(b"x")
    seg = Segment(segment_id="s", footage_folder=str(tmp_path))
    o = src.own_order(seg)
    assert not o["clear"] and not o["confirmed"], "names without numbers do not make an order"
    seg.own_order_confirmed_for = o["fingerprint"]
    assert src.own_order(seg)["confirmed"]
    (tmp_path / "extra.mp4").write_bytes(b"x")
    assert not src.own_order(seg)["confirmed"], "a changed set of files needs a new confirmation"
    other = tmp_path / "numbers"
    other.mkdir()
    (other / "7.mp4").write_bytes(b"x")
    (other / "7.mov").write_bytes(b"x")  # two files with the same number: also unclear
    assert not src.own_order(Segment(segment_id="s", footage_folder=str(other)))["clear"]


def test_the_own_order_can_be_read_and_confirmed_through_the_api(m2):
    o = m2
    r = o.c.get(f"/api/v1/projects/{o.pid}/segments/{o.sid}/own-order").json()
    assert [f["name"] for f in r["files"]] == ["clip0.mp4", "clip1.mp4", "clip2.mp4"] and r["clear"] and r["confirmed"]
    assert o.c.post(f"/api/v1/projects/{o.pid}/segments/{o.sid}/own-order/confirm").status_code == 200


# ------------------------------------------------------------------ 2b: the climax proposal and its confirmation
def test_a_description_only_gets_a_proposed_range_that_the_user_confirms_once(m2):
    o = m2
    t = o.run()
    assert t["state"] == "failed" and o.stage("visual_plan")["error"]["code"] == "climax_unconfirmed", "the picture plan waits for the confirmation"
    assert o.states()["story_map"] == "done" and o.counts()["story_map"] == 1
    seg = media(o)
    assert seg["climax"]["range_source"] == "claude" and (seg["climax"]["from_sentence"], seg["climax"]["to_sentence"]) == (3, 6)
    assert seg["climax"]["range_confirmed"] is False and seg["climax_ready"] is False and seg["climax"]["proposal_note"]
    sent = prompt_input(o, "story_map")["parts"][0]
    assert sent["climax_guide"]["needs_range"] and len(sent["sentences"]) == 10 and sent["climax_guide"]["user_range"] is None

    confirm(o)
    assert media(o)["climax_ready"] is True
    assert o.run()["state"] == "done"
    assert o.counts()["story_map"] == 1, "confirming does not make the story step run again"
    # the same description and range: nothing to confirm again, even when the story step runs again
    o.run(force="story_map")
    assert media(o)["climax_ready"] is True and media(o)["climax"]["range_confirmed"] is True


def test_a_range_the_user_chose_is_used_as_it_is_and_claude_is_not_asked_for_one(m2):
    o = m2
    set_range(o, 4, 7)
    assert o.run()["state"] == "done"
    sent = prompt_input(o, "story_map")["parts"][0]
    assert sent["climax_guide"]["user_range"] == [4, 7] and sent["climax_guide"]["needs_range"] is False and "sentences" not in sent
    seg = media(o)
    assert (seg["climax"]["from_sentence"], seg["climax"]["to_sentence"]) == (4, 7) and seg["climax"]["range_source"] == "user"
    assert plan(o)["climax_zone"]["sentences"] == [4, 7]


def test_changing_the_description_drops_the_old_proposal(m2):
    o = m2
    o.run()
    assert media(o)["climax"]["from_sentence"] == 3
    o.c.put(f"/api/v1/projects/{o.pid}/segments/{o.sid}/climax", json={"description": "Something else entirely."})
    seg = media(o)
    assert seg["climax"]["from_sentence"] is None and seg["climax_ready"] is False
    assert o.c.post(f"/api/v1/projects/{o.pid}/segments/{o.sid}/climax/confirm").status_code == 409


def test_a_proposal_cannot_replace_the_users_own_range_and_a_missing_proposal_is_not_invented(m2):
    o = m2
    set_range(o, 2, 5)
    o.run()
    assert (media(o)["climax"]["from_sentence"], media(o)["climax"]["to_sentence"]) == (2, 5)

    from app.media.manager import ProjectMediaManager  # noqa: F401

    o.app.state.media.propose_climax(o.pid, o.sid, 8, 9, "x")
    assert (media(o)["climax"]["from_sentence"], media(o)["climax"]["to_sentence"]) == (2, 5), "the user's range wins"


def test_without_a_proposal_the_picture_plan_asks_the_user_to_choose(m2, monkeypatch):
    o = m2
    o.mp.setenv("FAKE_NO_CLIMAX_PROPOSAL", "1")
    assert o.run()["state"] == "failed" and o.stage("visual_plan")["error"]["code"] == "climax_unconfirmed"
    assert media(o)["climax"]["from_sentence"] is None


# ------------------------------------------------------------------ 2b: Footage Index reads every source
def test_the_footage_index_reads_own_and_stock_with_their_labels(m2):
    o = m2
    add_stock(o, n=3)
    set_range(o)
    assert o.run()["state"] == "done"
    fa = o.load(f"parts/{o.sid}/analysis/footage_analysis.json")
    kinds = sorted(c["kind"] for c in fa["clips"])
    assert kinds == ["own"] * 3 + ["stock"] * 3 and all(c["file_key"] and c["source_id"] for c in fa["clips"])
    assert len({c["clip_id"] for c in fa["clips"]}) == 6
    assert all(c["clip_id"] == src.clip_id_v2(c["path"]) for c in fa["clips"]), "ids come from the full path"


def test_relabelling_a_folder_makes_the_footage_step_run_again(m2):
    o = m2
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    calls = o.counts()["footage_index"]
    stock_id = media(o)["sources"][1]["source_id"]
    o.c.put(f"/api/v1/projects/{o.pid}/segments/{o.sid}/sources/{stock_id}", json={"kind": "own"})
    assert o.states()["footage_index"] == "stale"
    o.run()
    assert o.counts()["footage_index"] == calls, "the analysis is cached by file: only the label changed, Claude is not asked again"
    kinds = sorted(c["kind"] for c in o.load(f"parts/{o.sid}/analysis/footage_analysis.json")["clips"])
    assert kinds == ["own"] * 5


# ------------------------------------------------------------------ 2b: the Own chain keeps the order
def test_the_own_chain_keeps_the_input_order_whatever_claude_lists(m2):
    o = m2
    o.mp.setenv("FAKE_OWN_SHUFFLE", "1")
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    chain = action_plan(o)["own_chain"]
    assert [c["file_name"] for c in chain] == ["clip0.mp4", "clip1.mp4", "clip2.mp4"] and [c["order"] for c in chain] == [1, 2, 3]
    assert action_plan(o)["own_input_order"] == [[1, "clip0.mp4"], [2, "clip1.mp4"], [3, "clip2.mp4"]]
    assert o.counts()["action_sequence"] == 1


def test_leaving_a_clip_out_keeps_the_others_in_order_and_states_the_reason(m2):
    o = m2
    o.mp.setenv("FAKE_OWN_SKIP", "2")
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    ap = action_plan(o)
    assert [c["file_name"] for c in ap["own_chain"]] == ["clip0.mp4", "clip2.mp4"]
    assert ap["unused_own"] == [{"order": 2, "clip_id": ap["unused_own"][0]["clip_id"], "file_name": "clip1.mp4", "reason": "It repeats the picture of the clip before it."}]
    own = [s for s in plan(o)["shots"] if s["kind"] == "own"]
    assert [s["own_order"] for s in sorted(own, key=lambda s: s["edited_part_start_seconds"])] == [1, 3]


def test_an_unclear_own_order_stops_the_action_step_until_it_is_confirmed(m2):
    o = m2
    folder = o.tp / "footage" / "one"
    for i in range(3):
        (folder / f"clip{i}.mp4").rename(folder / (["intro", "chase", "kill"][i] + ".mp4"))
    set_range(o)
    assert o.run()["state"] == "failed" and o.stage("action_sequence")["error"]["code"] == "own_order_unconfirmed"
    o.c.post(f"/api/v1/projects/{o.pid}/segments/{o.sid}/own-order/confirm")
    assert o.run()["state"] == "done"
    assert [c["file_name"] for c in action_plan(o)["own_chain"]] == ["chase.mp4", "intro.mp4", "kill.mp4"], "the confirmed order is the one shown: natural order of the names"


# ------------------------------------------------------------------ 2c: the picture plan
def test_the_own_chain_fills_the_climax_whole_and_stock_covers_the_rest(m2):
    o = m2
    add_stock(o, n=3)
    set_range(o)
    assert o.run()["state"] == "done"
    assert o.states()["validate"] == "done"
    vp = plan(o)
    z = vp["climax_zone"]
    own = sorted((s for s in vp["shots"] if s["kind"] == "own"), key=lambda s: s["edited_part_start_seconds"])
    stock = [s for s in vp["shots"] if s["kind"] == "stock"]
    assert [s["own_order"] for s in own] == [1, 2, 3] and len(own) == 3 and stock
    for s in own:  # whole clips, never trimmed, inside the climax
        assert s["verified_source_in_seconds"] == 0.0 and z["start"] - 1e-3 <= s["edited_part_start_seconds"] and s["edited_part_end_seconds"] <= z["end"] + 0.05
    assert own[0]["edited_part_start_seconds"] == pytest.approx(z["start"], abs=0.05)
    assert all(a["edited_part_end_seconds"] == pytest.approx(b["edited_part_start_seconds"], abs=0.001) for a, b in zip(own, own[1:])), "the clips run back to back"
    clip_len = {c["clip_id"]: c["duration_seconds"] for c in o.load(f"parts/{o.sid}/analysis/footage_analysis.json")["clips"]}
    for s in own:
        assert s["verified_source_out_seconds"] == pytest.approx(clip_len[s["media_id"]], abs=0.05)
    assert all(s["edited_part_end_seconds"] <= z["start"] + 0.05 or s["edited_part_start_seconds"] >= z["end"] - 0.05 for s in stock), "outside the climax only Stock"
    assert vp["own_usage"]["own_used"] == 3 and vp["own_usage"]["percent"] == 100.0 and vp["own_usage"]["met"] and vp["own_usage"]["unused"] == []
    assert vp["own_usage"]["input_order"] == [[1, "clip0.mp4"], [2, "clip1.mp4"], [3, "clip2.mp4"]]
    assert vp["own_usage"]["plan_order"] == vp["own_usage"]["input_order"]


def test_stock_may_be_used_for_several_shots_and_own_only_once(m2):
    o = m2
    add_stock(o, n=1)  # one Stock file for the whole film
    set_range(o)
    assert o.run()["state"] == "done", o.stage("validate")
    vp = plan(o)
    stock = [s for s in vp["shots"] if s["kind"] == "stock"]
    assert len(stock) > 1 and len({s["media_id"] for s in stock}) == 1, "one file, several shots from different parts of it"
    assert all(a["verified_source_in_seconds"] != b["verified_source_in_seconds"] for a, b in zip(stock, stock[1:])), "different In points: no repeated frames"
    assert len({s["media_id"] for s in vp["shots"] if s["kind"] == "own"}) == 3


def test_no_stock_means_missing_footage_and_never_own_outside_the_climax(m2):
    o = m2
    set_range(o)
    assert o.run()["state"] == "done"
    vp = plan(o)
    z = vp["climax_zone"]
    assert all(s["kind"] == "own" for s in vp["shots"]) and len(vp["shots"]) == 3
    assert all(s["edited_part_start_seconds"] >= z["start"] - 1e-3 and s["edited_part_end_seconds"] <= z["end"] + 0.05 for s in vp["shots"]), "Own never fills the rest of the film"
    missing = [u for u in vp["unfilled_slots"] if u.get("missing_spec")]
    assert missing and all(u["missing_spec"]["subject"] == "a lioness" and u["missing_spec"]["needed_seconds"] > 0 for u in missing if u["window_id"] != "climax")
    pay = o.premiere.requests[-1][1]
    names = [m["name"] for m in pay["markers"]]
    assert names.count("MISSING_FOOTAGE") == len(missing) and "EMPTY - add footage" not in names
    marker = next(m for m in pay["markers"] if m["name"] == "MISSING_FOOTAGE")
    assert "subject: a lioness" in marker["comment"] and "needed:" in marker["comment"]


def test_the_scheduler_stretches_the_climax_gaps_once_for_a_long_chain(m2):
    from app.build.voice_check import check_rendered_voice

    o = m2
    add_own(o, n=6, secs=10)  # 3 + 6 clips: 75 s of Own for a climax of about 25 s
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done", o.stage("validate")
    vp = plan(o)
    sched = o.load(f"parts/{o.sid}/plans/gap_schedule.json")
    ds = sched["decisions"]
    assert ds and all(d["stretched"] and d["role"] == "action_hold" and d["final_gap_seconds"] <= 30.0 + 1e-6 for d in ds)
    own_total = sum(s["edited_part_end_seconds"] - s["edited_part_start_seconds"] for s in vp["shots"] if s["kind"] == "own")
    assert len([s for s in vp["shots"] if s["kind"] == "own"]) == 9 and vp["own_usage"]["percent"] == 100.0
    z = vp["climax_zone"]
    assert z["end"] - z["start"] >= own_total - 0.1, "the climax now has room for the whole chain"
    tl = o.load(f"parts/{o.sid}/plans/voice_timeline.json")
    assert tl["revision"] >= 2 and tl["render_status"] in ("final_rendered", "approved_rendered")
    sp = o.load(f"parts/{o.sid}/transcription/audio_alignment.json")["speech_intervals"]
    assert check_rendered_voice(tl, sp, 25.0, 1.0, deep=True)["verdict"] == "pass"
    assert vp["own_usage"]["plan_order"] == vp["own_usage"]["input_order"]
    # running the picture step again does not stretch twice
    before = tl["edited_duration_seconds"]
    assert o.run(force="visual_plan")["state"] == "done"
    assert o.load(f"parts/{o.sid}/plans/voice_timeline.json")["edited_duration_seconds"] == pytest.approx(before, abs=0.02)
    assert o.states()["validate"] == "done"


def test_the_extra_time_goes_to_the_gaps_the_pacing_step_marked_first(m2):
    o = m2
    o.mp.setenv("FAKE_HOLD", "30")  # pass B marks the gap after sentence 3 as a hold
    add_own(o, n=2, secs=10)  # 5 clips, 35 s of Own: needs a little more than the climax has
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    ds = o.load(f"parts/{o.sid}/plans/gap_schedule.json")["decisions"]
    pre = [d for d in ds if d["preferred"]]
    assert pre and ds[0]["preferred"], "the marked hold is filled first, up to its limit, before any other gap is used"


def test_a_chain_that_cannot_fit_is_reported_not_shortened_or_reordered(m2):
    o = m2
    add_own(o, n=12, secs=10)  # 15 clips, 135 s: more than the gaps of the climax can give
    add_stock(o, n=2)
    set_range(o, 3, 4)  # a tiny climax: two sentences and the gap after the second
    assert o.run()["state"] == "done"
    vp = plan(o)
    plan_o = o.load("plans/draft/master_editing_plan.json")
    assert plan_o["approval_requests"] and plan_o["approval_requests"][0]["type"] == "own_chain_needs_more_time"
    own = sorted((s for s in vp["shots"] if s["kind"] == "own"), key=lambda s: s["edited_part_start_seconds"])
    orders = [s["own_order"] for s in own]
    assert orders == sorted(orders) and orders == list(range(1, len(orders) + 1)), "the clips that fit are the first ones, in order: nothing is skipped to make room"
    unplaced = [u for u in vp["own_usage"]["unused"] if u["reason"] == "no_time_in_climax"]
    assert unplaced and len(own) + len(unplaced) == 15
    assert all(abs(s["verified_source_out_seconds"] - 10.0) < 0.1 for s in own if s["media_path"].endswith(".mp4") and "clip" in s["media_path"] and s["own_order"] > 3)
    report = o.load("plans/draft/review_report.json")
    assert any(c["id"].startswith("own_usage") and c["status"] == "warn" for c in report["checks"]) and report["summary"]["failed"] == 0


def test_under_90_percent_is_a_warning_with_the_reasons_not_an_error(m2):
    o = m2
    o.mp.setenv("FAKE_OWN_SKIP", "1,3")
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    u = plan(o)["own_usage"]
    assert u["own_used"] == 1 and u["percent"] < 90 and not u["met"] and [x["file_name"] for x in u["unused"]] == ["clip0.mp4", "clip2.mp4"] and all(x["reason"] for x in u["unused"])
    report = o.load("plans/draft/review_report.json")
    assert any(c["id"].startswith("own_usage") and c["status"] == "warn" and "clip0.mp4" in c["detail"] for c in report["checks"]) and report["summary"]["failed"] == 0
    review = o.load("plans/draft/sequence_review.json")
    assert any(i["type"] == "own_usage" and i["severity"] == "warn" for i in review["issues"])
    assert o.states()["execute"] == "done", "not a technical error: the build goes on"


def test_an_order_suggestion_from_claude_goes_to_the_review_and_changes_nothing(m2):
    o = m2
    o.mp.setenv("FAKE_ORDER_SUGGESTION", "Clip 3 might read better before clip 2.")
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    assert [c["file_name"] for c in action_plan(o)["own_chain"]] == ["clip0.mp4", "clip1.mp4", "clip2.mp4"]
    review = o.load("plans/draft/sequence_review.json")
    assert any(i["type"] == "own_order_suggestion" and "Clip 3" in i["detail"] for i in review["issues"])


def test_stock_inserts_in_the_climax_fit_only_in_the_slack_and_keep_the_own_order(m2):
    o = m2
    o.mp.setenv("FAKE_CLIMAX_STOCK", "1")
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    vp = plan(o)
    z = vp["climax_zone"]
    inside = sorted((s for s in vp["shots"] if z["start"] - 1e-3 <= s["edited_part_start_seconds"] and s["edited_part_end_seconds"] <= z["end"] + 0.05), key=lambda s: s["edited_part_start_seconds"])
    kinds = [s["kind"] for s in inside]
    assert kinds[:3] == ["own", "stock", "own"], "the insert sits after the first Own clip"
    assert [s["own_order"] for s in inside if s["kind"] == "own"] == [1, 2, 3]
    assert vp["own_usage"]["stock_inserts_in_climax"] == {"proposed": 1, "placed": 1}
    assert o.states()["validate"] == "done"


def test_approximate_stock_is_marked_for_review(m2):
    o = m2
    o.mp.setenv("FAKE_STOCK_FIT", "approximate_needs_review")
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    pay = o.premiere.requests[-1][1]
    assert any(m["name"] == "REVIEW - approximate Stock" for m in pay["markers"])
    review = o.load("plans/draft/sequence_review.json")
    assert any(i["type"] == "stock_to_review" for i in review["issues"])


def test_the_validator_catches_what_it_can_prove(m2):
    o = m2
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    p = o.dir / "parts" / o.sid / "plans" / "visual_plan.json"
    vp = json.loads(p.read_text(encoding="utf-8"))
    own = [s for s in vp["shots"] if s["kind"] == "own"]
    own[0]["own_order"], own[1]["own_order"] = 2, 1  # the order of the Own clips was changed
    p.write_text(json.dumps(vp), encoding="utf-8")
    t = o.run(force="validate")
    assert t["state"] == "failed" and any(f["id"].startswith("own_order") for f in o.stage("validate")["error"]["details"]["failed"])
    vp = json.loads(p.read_text(encoding="utf-8"))
    for s in vp["shots"]:
        if s.get("own_order") == 2:
            s["own_order"] = 1
        elif s.get("own_order") == 1:
            s["own_order"] = 2
    vp["climax_zone"]["end"] = vp["climax_zone"]["start"] + 1.0  # Own outside the climax
    p.write_text(json.dumps(vp), encoding="utf-8")
    t = o.run(force="validate")
    assert t["state"] == "failed" and any(f["id"].startswith("own_inside_climax") for f in o.stage("validate")["error"]["details"]["failed"])


def test_the_claude_calls_of_a_milestone2_run(m2):
    o = m2
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    c = o.counts()
    assert c["story_map"] == 1 and c["action_sequence"] == 1 and c["visual_plan"] == 1 and c["pacing_pass_a"] == 1, "no extra call for the Own order, the sizing or the confirmation"


def test_a_legacy_project_does_not_see_any_of_it(w):
    assert w.run()["state"] == "done"
    assert "kind" not in w.load(f"parts/{w.sid}/plans/visual_plan.json")["shots"][0]
    assert w.load(f"parts/{w.sid}/plans/action_sequences.json").get("mode") is None
