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


def test_own_is_100_percent_claude_may_not_leave_a_clip_out(m2):
    o = m2
    o.mp.setenv("FAKE_OWN_SKIP", "2")  # the fake Claude tries to drop clip 2: the answer is rejected, nothing is dropped quietly
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "failed"
    err = o.stage("action_sequence")["error"]
    assert "All Own clips are used" in json.dumps(err), err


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
def test_the_own_clips_start_at_their_sentences_whole_and_stock_fills_the_rest(m2):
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
    tl = o.load(f"parts/{o.sid}/plans/voice_timeline.json")
    maps = tl["speech_mappings"]  # one spoken stretch per sentence in this voice
    al = vp["own_alignment"]
    assert [x["anchor_sentence"] for x in al] == [3, 4, 5], "the fake Claude spreads the clips over the climax sentences, in order"
    for s, x in zip(own, al):
        assert s["anchor_sentence"] == x["anchor_sentence"]
        assert s["edited_part_start_seconds"] == pytest.approx(maps[x["anchor_sentence"] - 1]["edited_start_seconds"], abs=0.05), "each clip starts where its sentence starts, not right after the clip before"
    assert own[1]["edited_part_start_seconds"] - own[0]["edited_part_end_seconds"] > 1.0, "the narration is longer than the clip: the rest is free"
    inside_stock = [s for s in stock if s.get("in_climax")]
    assert inside_stock, "the free stretches between the Own clips are filled with Stock"
    for s in inside_stock:
        assert z["start"] - 1e-3 <= s["edited_part_start_seconds"] and s["edited_part_end_seconds"] <= z["end"] + 0.05
        assert not any(o_["edited_part_start_seconds"] < s["edited_part_end_seconds"] - 0.01 and s["edited_part_start_seconds"] < o_["edited_part_end_seconds"] - 0.01 for o_ in own), "Stock never overlaps Own"
    clip_len = {c["clip_id"]: c["duration_seconds"] for c in o.load(f"parts/{o.sid}/analysis/footage_analysis.json")["clips"]}
    for s in own:
        assert s["verified_source_out_seconds"] == pytest.approx(clip_len[s["media_id"]], abs=0.05)
    assert all(s["edited_part_end_seconds"] <= z["start"] + 0.05 or s["edited_part_start_seconds"] >= z["end"] - 0.05 or s.get("in_climax") for s in stock), "outside the climax only Stock"
    assert vp["own_usage"]["own_used"] == 3 and vp["own_usage"]["percent"] == 100.0 and vp["own_usage"]["met"] and vp["own_usage"]["unused"] == []
    assert vp["own_usage"]["input_order"] == [[1, "clip0.mp4"], [2, "clip1.mp4"], [3, "clip2.mp4"]]
    assert vp["own_usage"]["plan_order"] == vp["own_usage"]["input_order"]
    assert o.load(f"parts/{o.sid}/plans/gap_schedule.json")["decisions"] == [], "nothing had to grow: each clip fits before the next sentence"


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
    own = sorted((s for s in vp["shots"] if s["kind"] == "own"), key=lambda s: s["edited_part_start_seconds"])
    no_time = [u for u in vp["own_usage"]["unused"] if u["reason"] == "no_time_in_climax"]
    assert len(own) + len(no_time) == 9 and len(own) >= 6, "most of the chain fits once the gaps grow; the rest is named, never squeezed in"
    assert [s["own_order"] for s in own] == list(range(1, len(own) + 1)), "in order, and the clips that stay out are the last ones"
    types = {c["type"] for c in vp["conflicts"]}
    assert ("own_no_time" in types) == bool(no_time) and all(c["detail"] for c in vp["conflicts"]), "every clash is reported with its reason (a supporting run of sentences does not let its gaps grow)"
    z = vp["climax_zone"]
    assert all(s["edited_part_end_seconds"] <= z["end"] + 0.05 for s in own)
    tl = o.load(f"parts/{o.sid}/plans/voice_timeline.json")
    assert tl["revision"] >= 2 and tl["render_status"] in ("final_rendered", "approved_rendered")
    sp = o.load(f"parts/{o.sid}/transcription/audio_alignment.json")["speech_intervals"]
    assert check_rendered_voice(tl, sp, 25.0, 1.0, deep=True)["verdict"] == "pass"
    assert vp["own_usage"]["plan_order"] == vp["own_usage"]["input_order"][:len(own)], "the placed clips are the first ones of the input order"
    # running the picture step again does not stretch twice
    before = tl["edited_duration_seconds"]
    assert o.run(force="visual_plan")["state"] == "done"
    assert o.load(f"parts/{o.sid}/plans/voice_timeline.json")["edited_duration_seconds"] == pytest.approx(before, abs=0.02)
    assert o.states()["validate"] == "done"


def test_a_gap_grows_only_where_a_clip_overruns_and_just_before_its_sentence(m2):
    o = m2
    o.mp.setenv("FAKE_ANCHORS", "1:3,2:4,3:5")
    add_own(o, n=1, secs=14)  # clip0 (4 s), clip1 (6 s), clip2 (5 s), clip3 (14 s)
    o.mp.setenv("FAKE_ANCHORS", "1:3,2:3,3:3,4:4")  # three clips on sentence 3 (15 s) and the next one on sentence 4: the gap before sentence 4 must grow
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done", o.stage("validate")
    vp = plan(o)
    ds = o.load(f"parts/{o.sid}/plans/gap_schedule.json")["decisions"]
    assert len(ds) == 1 and ds[0]["stretched"] and ds[0]["final_gap_seconds"] <= 30.0 + 1e-6, "one gap grows: the one right before the sentence that has to wait for the clips"
    al = vp["own_alignment"]
    assert [x["anchor_sentence"] for x in al] == [3, 3, 3, 4]
    assert al[3]["start_seconds"] == pytest.approx(al[3]["anchor_start_seconds"], abs=0.05) and al[3]["late_seconds"] == pytest.approx(0.0, abs=0.05), "the narration waited, the clip is not late"
    assert al[1]["start_seconds"] == pytest.approx(al[0]["end_seconds"], abs=0.001) and al[2]["start_seconds"] == pytest.approx(al[1]["end_seconds"], abs=0.001), "clips that share a sentence follow each other"
    tl = o.load(f"parts/{o.sid}/plans/voice_timeline.json")
    from app.build.voice_check import check_rendered_voice
    sp = o.load(f"parts/{o.sid}/transcription/audio_alignment.json")["speech_intervals"]
    assert check_rendered_voice(tl, sp, 25.0, 1.0, deep=True)["verdict"] == "pass"


def test_a_chain_that_cannot_fit_is_reported_not_shortened_or_reordered(m2):
    o = m2
    add_own(o, n=12, secs=10)  # 15 clips, 135 s: more than the gaps of the climax can give
    add_stock(o, n=2)
    set_range(o, 3, 4)  # a tiny climax: two sentences and the gap after the second
    assert o.run()["state"] == "done"
    vp = plan(o)
    plan_o = o.load("plans/draft/master_editing_plan.json")
    assert any(r["type"] == "own_no_time" for r in plan_o["approval_requests"])
    own = sorted((s for s in vp["shots"] if s["kind"] == "own"), key=lambda s: s["edited_part_start_seconds"])
    orders = [s["own_order"] for s in own]
    assert orders == sorted(orders) and orders == list(range(1, len(orders) + 1)), "the clips that fit are the first ones, in order: nothing is skipped to make room"
    unplaced = [u for u in vp["own_usage"]["unused"] if u["reason"] == "no_time_in_climax"]
    assert unplaced and len(own) + len(unplaced) == 15
    assert all(abs(s["verified_source_out_seconds"] - 10.0) < 0.1 for s in own if s["media_path"].endswith(".mp4") and "clip" in s["media_path"] and s["own_order"] > 3)
    report = o.load("plans/draft/review_report.json")
    assert any(c["id"].startswith("own_usage") and c["status"] == "warn" for c in report["checks"]) and report["summary"]["failed"] == 0


def test_an_own_clip_that_does_not_fit_is_a_major_conflict_in_the_review_and_validation(m2):
    o = m2
    add_own(o, n=12, secs=10)
    add_stock(o, n=2)
    set_range(o, 3, 4)
    assert o.run()["state"] == "done"
    u = plan(o)["own_usage"]
    assert u["target_percent"] == 100.0 and not u["met"] and u["unused"] and all(x["reason"] == "no_time_in_climax" for x in u["unused"])
    report = o.load("plans/draft/review_report.json")
    assert any(c["id"].startswith("own_usage") and c["status"] == "warn" and "policy is 100%" in c["detail"] for c in report["checks"])
    review = o.load("plans/draft/sequence_review.json")
    assert any(i["type"] == "own_usage" and i["severity"] == "major" for i in review["issues"])


def test_an_order_suggestion_from_claude_goes_to_the_review_and_changes_nothing(m2):
    o = m2
    o.mp.setenv("FAKE_ORDER_SUGGESTION", "Clip 3 might read better before clip 2.")
    add_stock(o, n=2)
    set_range(o)
    assert o.run()["state"] == "done"
    assert [c["file_name"] for c in action_plan(o)["own_chain"]] == ["clip0.mp4", "clip1.mp4", "clip2.mp4"]
    review = o.load("plans/draft/sequence_review.json")
    assert any(i["type"] == "own_order_suggestion" and "Clip 3" in i["detail"] for i in review["issues"])


def test_nothing_is_forced_into_a_free_stretch_when_no_stock_fits_it(m2):
    o = m2
    o.mp.setenv("FAKE_NO_STOCK_SHOTS", "1")
    add_stock(o, n=2)
    set_range(o, 3, 6)
    assert o.run()["state"] == "done"
    vp = plan(o)
    z = vp["climax_zone"]
    assert not [s for s in vp["shots"] if s["kind"] == "stock"]
    free = [u for u in vp["unfilled_slots"] if u["window_id"].startswith("c")]
    assert free and all(z["start"] - 1e-3 <= u["edited_part_start_seconds"] and u["edited_part_end_seconds"] <= z["end"] + 0.05 for u in free), "the video stays empty between the Own clips"
    assert [s["own_order"] for s in vp["shots"] if s["kind"] == "own"] == [1, 2, 3]
    pay = o.premiere.requests[-1][1]
    assert [m["name"] for m in pay["markers"]].count("MISSING_FOOTAGE") >= len(free)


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


def test_a_rest_part_with_no_climax_and_no_own_footage_builds_from_stock_only(m2):
    o = m2
    add_stock(o, n=2)
    ids = [s["source_id"] for s in media(o)["sources"]]
    o.c.put(f"/api/v1/projects/{o.pid}/segments/{o.sid}/sources/{ids[0]}", json={"kind": "stock"})  # nothing is Own any more
    assert o.c.put(f"/api/v1/projects/{o.pid}/segments/{o.sid}/climax", json={"no_climax": True}).status_code == 200
    assert media(o)["climax_provided"] and not media(o)["climax_ready"]
    assert o.run()["state"] == "done", o.states()
    vp = plan(o)
    assert vp["climax_zone"]["sentences"] is None and vp["shots"] and all(s["kind"] == "stock" for s in vp["shots"])
    assert action_plan(o)["own_chain"] == [] and vp["own_usage"]["own_files"] == 0


def test_a_no_climax_part_that_has_own_footage_is_refused_before_claude_reads_it(m2):
    o = m2
    assert o.c.put(f"/api/v1/projects/{o.pid}/segments/{o.sid}/climax", json={"no_climax": True}).status_code == 200
    assert o.run()["state"] == "failed"
    err = o.stage("action_sequence")["error"]
    assert err["code"] == "no_climax_has_own" and err["details"]["parts"], "the message names the part"
    assert o.counts().get("action_sequence", 0) == 0, "Claude was not asked"
