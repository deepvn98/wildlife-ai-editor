"""Offline tests of the read-only session. probe.jsx runs inside a FAKE Premiere (mock_premiere.js): these tests prove the software logic and the safety
guards. They prove nothing about how the real Premiere behaves; that is what the manual session on a project copy is for."""
import json
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import matching as mt  # noqa: E402
import session as ss  # noqa: E402
import session_probe  # noqa: E402
from link import ProbeError  # noqa: E402
from session import FAIL, AMBIGUOUS, MANUAL, NOT_TESTED, PASS, READBACK_ERROR, ReadOnlyLink, Session, SessionError  # noqa: E402
from test_probe_offline import JSX, MockPremiere  # noqa: E402

FILES = ["c:/m/a.mov", "c:/m/b.mov", "c:/m/c.mov"]


@pytest.fixture
def mock():
    made = []

    def make(opts=None):
        m = MockPremiere(opts)
        made.append(m)
        return m
    yield make
    for m in made:
        m.close()


def project(tmp_path, m, n=14, name="copy.prproj"):
    f = tmp_path / "copy" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"A COPY OF THE PROJECT")
    m.human(op="build", path=str(f).replace("\\", "/"), n=n, files=FILES, v2=True)
    return f


def new_session(tmp_path, m, folder="session"):
    return Session(tmp_path / folder, ReadOnlyLink(JSX, evaluate=m), process_info=lambda: {"pid": int(m("__pid__")), "start": "t"}, sleep=lambda s: None)


def reload_session(tmp_path, m, folder="session"):
    """A new Python process: only what is on disk survives."""
    return new_session(tmp_path, m, folder)


def started(tmp_path, m, **kw):
    f = project(tmp_path, m, **kw)
    s = new_session(tmp_path, m)
    s.start(str(f))
    return f, s


def op(m, **kw):
    m.human(v2=True, **kw)


def run_test(tmp_path, m, tid, *ops, undo_after=False):
    s = reload_session(tmp_path, m)
    s.begin(tid, redo=True)
    for o in ops:
        op(m, **o)
    s = reload_session(tmp_path, m)
    return s.done(tid)


# ------------------------------------------------------------------ guards
def test_start_requires_allow_project_and_an_absolute_existing_path(mock, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(session_probe, "OUT", tmp_path / "out")
    monkeypatch.setattr(session_probe, "POINTER", tmp_path / "out" / "_current_session.txt")
    m = mock()
    project(tmp_path, m)
    rc = session_probe.main(["--session", str(tmp_path / "s1"), "start"], link=ReadOnlyLink(JSX, evaluate=m))
    assert rc == 2 and "--allow-project" in capsys.readouterr().out
    assert not (tmp_path / "s1" / "session.json").exists()
    with pytest.raises(SessionError, match="ABSOLUTE"):
        new_session(tmp_path, m, "s2").start("relative/copy.prproj")
    with pytest.raises(SessionError, match="does not exist"):
        new_session(tmp_path, m, "s3").start(str(tmp_path / "nope.prproj"))


def test_start_refuses_when_premiere_has_a_different_project_open(mock, tmp_path):
    m = mock()
    project(tmp_path, m)
    other = tmp_path / "allowed" / "other.prproj"
    other.parent.mkdir()
    other.write_bytes(b"x")
    s = new_session(tmp_path, m)
    with pytest.raises(SessionError) as e:
        s.start(str(other))
    assert e.value.code == "wrong_project" and "copy.prproj" in e.value.message
    assert not (tmp_path / "session" / "session.json").exists()


def test_path_comparison_is_normalised_for_windows(mock, tmp_path):
    m = mock()
    f = project(tmp_path, m)
    odd = str(f).upper().replace("\\", "/")  # other case, other separators
    s = new_session(tmp_path, m)
    s.start(odd)
    assert s.state["sequence_id"]
    assert ss.norm_path("C:\\A\\b\\..\\C.prproj") == ss.norm_path("c:/a/c.PRPROJ")


def test_a_session_never_calls_a_writing_command_and_the_fake_sees_no_write(mock, tmp_path):
    m = mock()
    f = project(tmp_path, m)
    w0 = m("__writes__")
    link = ReadOnlyLink(JSX, evaluate=m)
    link.connect()
    for cmd in ("setName", "moveClip", "trimClip", "setupScratch", "saveReopen", "placeCue", "removeCue", "setMute", "setDisabled", "buildPerf", "reopenOriginal", "razorQE", "capabilities"):
        with pytest.raises(ProbeError, match="readonly_violation"):
            link.call(cmd, {"scratch": "x"})
    s = new_session(tmp_path, m)
    s.start(str(f))
    for tid in ("T01", "T04", "T13"):
        s.begin(tid, redo=True)
    s.report()
    assert m("__writes__") == w0, "no write API was touched by the session"


def test_the_scratch_guards_are_unchanged_readlive_does_not_open_them(mock, tmp_path):
    m = mock()
    f = project(tmp_path, m)
    link = ReadOnlyLink(JSX, evaluate=m)
    link.connect()
    from link import Link
    plain = Link(JSX, evaluate=m)
    plain.connect()
    with pytest.raises(ProbeError, match="GUARD"):
        plain.call("setName", {"scratch": str(tmp_path / "scratch"), "node_id": "x", "name": "n"})  # a project outside the scratch folder: still refused
    with pytest.raises(ProbeError, match="GUARD"):
        plain.call("setName", {"node_id": "x", "name": "n"})
    r = plain.call("readLive", {"allow_project": str(f)})
    assert r["complete"] is True
    with pytest.raises(ProbeError, match="WRONG_PROJECT"):
        plain.call("readLive", {"allow_project": str(tmp_path / "other.prproj")})
    with pytest.raises(ProbeError, match="READONLY"):
        plain.call("readLive", {})


def test_wrong_sequence_or_project_is_refused_after_the_lock(mock, tmp_path):
    m = mock()
    f, s = started(tmp_path, m)
    m("app.project.createNewSequenceFromClips('Another'); 0")  # becomes the active sequence
    s = reload_session(tmp_path, m)
    with pytest.raises(SessionError) as e:
        s.begin("T01")
    assert e.value.code == "wrong_sequence" and "Main" in e.value.message
    assert "T01" not in s.state["tests"], "nothing was recorded"
    op(m, op="open_sequence")
    s = reload_session(tmp_path, m)
    s.begin("T01")
    m("app.newProject('c:/elsewhere/production.prproj'); 0")  # a different project
    with pytest.raises(SessionError) as e2:
        reload_session(tmp_path, m).done("T01")
    assert e2.value.code == "wrong_project" and "production.prproj" in e2.value.message
    assert reload_session(tmp_path, m).state["tests"]["T01"]["status"] in (MANUAL, READBACK_ERROR)


# ------------------------------------------------------------------ readback quality
def test_an_incomplete_readback_is_saved_but_never_used_or_passed(mock, tmp_path):
    m = mock({"bad_start": True})
    f = project(tmp_path, m)
    s = new_session(tmp_path, m)
    with pytest.raises(SessionError) as e:
        s.start(str(f))
    assert e.value.code == "readback_incomplete"
    snaps = list((tmp_path / "session" / "snapshots").glob("*.json"))
    assert snaps and not (tmp_path / "session" / "session.json").exists()


def test_a_lost_connection_is_a_retryable_readback_error_not_a_pass(mock, tmp_path):
    m = mock()
    f, s = started(tmp_path, m)
    s.begin("T01")
    op(m, op="move", idx=3, to=200.0)
    broken = ReadOnlyLink(JSX, evaluate=lambda script, t=0: (_ for _ in ()).throw(OSError("panel closed")))
    s2 = Session(tmp_path / "session", broken, process_info=lambda: None, sleep=lambda x: None)
    with pytest.raises(SessionError) as e:
        s2.done("T01")
    assert e.value.code == "premiere_unreachable"
    st = reload_session(tmp_path, m).state["tests"]["T01"]
    assert st["status"] == READBACK_ERROR and "before" in st["snapshots"]
    status, note = reload_session(tmp_path, m).done("T01")  # the same command, once Premiere answers again
    assert status == PASS


def test_snapshots_are_never_overwritten(mock, tmp_path):
    m = mock()
    f, s = started(tmp_path, m)
    for _ in range(3):
        reload_session(tmp_path, m).begin("T01", redo=True)
    files = sorted((tmp_path / "session" / "snapshots").glob("*_T01_before*.json"))
    assert len(files) == 3 and len({p.name for p in files}) == 3
    snap = json.loads(files[0].read_text())
    assert snap["meta"]["source"].startswith("live Premiere") and snap["readback"]["readback_complete"] is True and snap["sequence_id"] and snap["project_path"]
    assert {"node_id", "name", "pi_node_id", "media", "in_ticks", "out_ticks", "start_ticks", "end_ticks", "duration_ticks", "disabled", "speed", "reversed", "track", "kind"} <= set(snap["clips"][0])


# ------------------------------------------------------------------ the manual tests
def test_move_trim_and_change_track_keep_the_node_id(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    assert run_test(tmp_path, m, "T01", dict(op="move", idx=3, to=300.0))[0] == PASS
    st, note = run_test(tmp_path, m, "T02", dict(op="trim", idx=6, delta=1.0))
    assert st == PASS and reload_session(tmp_path, m).state["tests"]["T02"]["evidence"]["source_region"]["in_delta_s"] == pytest.approx(1.0)
    st, note = run_test(tmp_path, m, "T03", dict(op="to_track", idx=9, track=1))
    ev = reload_session(tmp_path, m).state["tests"]["T03"]["evidence"]
    assert st == PASS and ev["track"] == {"before": 0, "after": 1}


def test_a_changed_node_id_after_a_move_is_a_fail_with_the_ids(mock, tmp_path):
    m = mock({"move_renumbers": True})
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T01", dict(op="move", idx=3, to=300.0))
    assert st == FAIL and "CHANGED" in note


def test_extra_edits_are_not_hidden_inside_a_result(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T01", dict(op="move", idx=3, to=300.0), dict(op="move", idx=5, to=400.0))
    assert st == MANUAL and "more changed" in note
    assert reload_session(tmp_path, m).state["tests"]["T01"]["status"] == MANUAL
    st, note = run_test(tmp_path, m, "T03")  # nothing done
    assert st == NOT_TESTED


def test_duplicates_get_their_own_ids_and_a_shared_id_is_a_fail(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    for tid, o in (("T04", "alt_drag"), ("T05", "paste")):
        st, note = run_test(tmp_path, m, tid, dict(op=o, idx=2 if tid == "T04" else 8, track=1))
        ev = reload_session(tmp_path, m).state["tests"][tid]["evidence"]
        assert st == PASS and ev["copy_has_new_id"] and ev["copy_name_same_as_original"] is True
    m2 = mock({"copy_keeps_id": True})
    started(tmp_path / "b", m2)
    assert run_test(tmp_path / "b", m2, "T04", dict(op="alt_drag", idx=2, track=1))[0] == FAIL


def test_split_gives_one_piece_the_old_id_and_the_other_a_new_one(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T06", dict(op="split", idx=4))
    ev = reload_session(tmp_path, m).state["tests"]["T06"]["evidence"]
    assert st == PASS and ev["piece_ids_distinct"] and sum(p["keeps_original_id"] for p in ev["pieces"]) == 1
    for opt, word in (({"split_keeps_id_on_both": True}, "SAME nodeId"), ({"split_loses_id": True}, "NEITHER")):
        m2 = mock(opt)
        started(tmp_path / word.split()[0], m2)
        st, note = run_test(tmp_path / word.split()[0], m2, "T06", dict(op="split", idx=4))
        assert st == FAIL and word in note


def test_identical_ranges_are_distinguished_by_id_and_ambiguous_without_ids(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T07", dict(op="alt_drag", idx=3, track=1))
    ev = reload_session(tmp_path, m).state["tests"]["T07"]["evidence"]
    assert st == PASS and ev["blind_matcher_reports_ambiguous"] is True
    assert [x["result"] for x in ev["by_node_id"]] == ["FOUND", "FOUND"] and [x["result"] for x in ev["by_signature_only"]] == ["AMBIGUOUS", "AMBIGUOUS"]
    m2 = mock({"copy_keeps_id": True})
    started(tmp_path / "b", m2)
    st, note = run_test(tmp_path / "b", m2, "T07", dict(op="alt_drag", idx=3, track=1))
    assert st == AMBIGUOUS and "do NOT have distinct" in note


def test_adjacent_segments_are_told_apart(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T08", dict(op="split", idx=5))
    ev = reload_session(tmp_path, m).state["tests"]["T08"]["evidence"]
    assert st == PASS and ev["by_signature_only"] == ["FOUND", "FOUND"]


def test_speed_and_reverse_are_read_from_the_live_clip(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T09", dict(op="speed", idx=2, speed=0.5))
    ev = reload_session(tmp_path, m).state["tests"]["T09"]["evidence"]
    assert st == PASS and ev["clip"]["speed_after"] == 0.5 and ev["timeline_duration_ticks"]["ratio"] == pytest.approx(2.0) and "keyframed" in ev["note"]
    assert run_test(tmp_path, m, "T10", dict(op="reverse", idx=7))[0] == PASS
    m2 = mock({"no_speed": True})  # getSpeed missing: unreadable, so the speed test cannot pass
    started(tmp_path / "b", m2)
    assert run_test(tmp_path / "b", m2, "T09", dict(op="speed", idx=2, speed=0.5))[0] == ss.UNSUPPORTED


def test_undo_move_and_undo_split_are_three_state_tests(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    s = reload_session(tmp_path, m)
    s.begin("T11", redo=True)
    op(m, op="move", idx=4, to=250.0)
    status, text = reload_session(tmp_path, m).done("T11")
    assert status == MANUAL and "Ctrl+Z" in text
    op(m, op="undo")
    status, note = reload_session(tmp_path, m).done("T11")
    assert status == PASS and "back" in note
    s = reload_session(tmp_path, m)
    s.begin("T12", redo=True)
    op(m, op="split", idx=6)
    assert reload_session(tmp_path, m).done("T12")[0] == MANUAL
    op(m, op="undo")
    assert reload_session(tmp_path, m).done("T12")[0] == PASS
    m2 = mock({"undo_renumbers": True})
    started(tmp_path / "b", m2)
    s = reload_session(tmp_path / "b", m2)
    s.begin("T11", redo=True)
    op(m2, op="move", idx=4, to=250.0)
    reload_session(tmp_path / "b", m2).done("T11")
    op(m2, op="undo")
    st, note = reload_session(tmp_path / "b", m2).done("T11")
    assert st == FAIL and "NOT identical" in note


def test_save_reopen_and_restart_survive_a_new_python_process(mock, tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "WAIT_TESTS", {"T13": 0.5, "T14": 0.5})
    m = mock()
    started(tmp_path, m)
    reload_session(tmp_path, m).begin("T13", redo=True)
    op(m, op="reopen")
    op(m, op="open_sequence")
    st, note = reload_session(tmp_path, m).done("T13")
    assert st == PASS and "all" in note
    reload_session(tmp_path, m).begin("T14", redo=True)
    op(m, op="restart")
    op(m, op="open_project", path=reload_session(tmp_path, m).state["allowed_project"])
    op(m, op="open_sequence")
    st, note = reload_session(tmp_path, m).done("T14")
    assert st == PASS and reload_session(tmp_path, m).state["tests"]["T14"]["evidence"]["restart_verified"] is True


def test_restart_that_did_not_restart_is_not_a_result(mock, tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "WAIT_TESTS", {"T13": 0.5, "T14": 0.5})
    m = mock()
    started(tmp_path, m)
    reload_session(tmp_path, m).begin("T14", redo=True)
    st, note = reload_session(tmp_path, m).done("T14")
    assert st == NOT_TESTED and "NOT restarted" in note


def test_waiting_for_premiere_after_a_restart_reports_instead_of_passing(mock, tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "WAIT_TESTS", {"T13": 0.3, "T14": 0.3})
    m = mock()
    started(tmp_path, m)
    reload_session(tmp_path, m).begin("T14", redo=True)
    op(m, op="restart")  # Premiere is back but no project is open
    s = reload_session(tmp_path, m)
    s.sleep = lambda x: time.sleep(0.05)
    with pytest.raises(SessionError) as e:
        s.done("T14")
    assert e.value.code == "wrong_project" and "waited" in e.value.message
    assert reload_session(tmp_path, m).state["tests"]["T14"]["status"] == READBACK_ERROR


def test_ids_that_change_on_reopen_are_a_fail_and_the_recommendation_says_session_only(mock, tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "WAIT_TESTS", {"T13": 0.5, "T14": 0.5})
    m = mock({"renumber_on_reopen": True, "renumber_on_restart": True})
    started(tmp_path, m)
    for tid, ops in (("T01", [dict(op="move", idx=3, to=300.0)]), ("T02", [dict(op="trim", idx=6, delta=1.0)]), ("T03", [dict(op="to_track", idx=9, track=1)]),
                     ("T04", [dict(op="alt_drag", idx=2, track=1)]), ("T06", [dict(op="split", idx=4)]), ("T07", [dict(op="alt_drag", idx=11, track=2)])):
        assert run_test(tmp_path, m, tid, *ops)[0] == PASS, tid
    reload_session(tmp_path, m).begin("T13", redo=True)
    op(m, op="reopen")
    op(m, op="open_sequence")
    st, note = reload_session(tmp_path, m).done("T13")
    assert st == FAIL and "CHANGED nodeId" in note
    reload_session(tmp_path, m).begin("T14", redo=True)
    op(m, op="restart")
    op(m, op="open_project", path=reload_session(tmp_path, m).state["allowed_project"])
    op(m, op="open_sequence")
    assert reload_session(tmp_path, m).done("T14")[0] == FAIL
    s = reload_session(tmp_path, m)
    assert "only WITHIN a Premiere session" in s.recommendation()
    md, rj = s.report()
    text = md.read_text(encoding="utf-8")
    assert "## Answers" in text and "READ-ONLY".lower() in text.lower() and "TrackItem.name" in text


def test_the_recommendation_is_not_decided_until_the_key_tests_have_results(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    s = reload_session(tmp_path, m)
    assert "NOT DECIDED" in s.recommendation()
    md, rj = s.report()
    data = json.loads(rj.read_text(encoding="utf-8"))
    assert all(v["status"] == NOT_TESTED for v in data["tests"].values()) and len(data["answers"]) == 10


# ------------------------------------------------------------------ the matcher
def clip(nid, media="a", i=0, o=10, start=0, track=0, name="n"):
    return {"kind": "V", "track": track, "node_id": nid, "name": name, "media": media, "in_ticks": str(i), "out_ticks": str(o), "start_ticks": str(start), "end_ticks": str(start + o - i),
            "speed": 1, "reversed": False, "disabled": False}


def test_matcher_marks_identical_candidates_ambiguous_instead_of_choosing():
    before = [clip("1", start=0), clip("2", start=100)]
    after = [clip("9", start=100), clip("8", start=0)]  # ids all changed and positions swapped relative to nothing: same signature everywhere
    blind = mt.classify(before, after, trust_node_id=False)
    assert blind["summary"]["paired"] == 2  # distinct positions: each full signature is unique
    twins_before = [clip("1", start=0), clip("2", start=0, track=1)]
    twins_after = [clip("7", start=0), clip("6", start=0, track=1)]
    r = mt.classify(twins_before, twins_after, trust_node_id=False)
    assert r["summary"]["paired"] == 2  # different tracks make them distinct
    same_pos_before = [clip("1", start=5), clip("2", start=5)]
    same_pos_after = [clip("3", start=5), clip("4", start=5)]
    r2 = mt.classify(same_pos_before, same_pos_after, trust_node_id=False)
    assert r2["summary"]["ambiguous_groups"] == 1 and r2["summary"]["paired"] == 0 and len(r2["ambiguous"][0]["before"]) == 2


def test_matcher_treats_a_shared_node_id_as_ambiguous():
    before = [clip("1", start=0), clip("2", start=50)]
    after = [clip("1", start=0), clip("1", start=50)]
    r = mt.classify(before, after)
    assert any("same nodeId" in a["reason"] for a in r["ambiguous"])


def test_old_scratch_mode_tests_still_exist_and_are_separate():
    assert (HERE / "test_probe_offline.py").exists() and (HERE.parent / "run_probe.py").exists()


# ------------------------------------------------------------------ T05 regression: a paste that overwrites the end of a neighbour
def test_a_paste_that_overwrites_a_neighbour_is_explained_only_when_the_removed_part_is_inside_the_new_clip(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    # clips are 4 s long, back to back: pasting clip 8 at 11.9 s on V1 overwrites the END of clip 2 (0.1 s) and the START of clip 3 (3.9 s)
    st, note = run_test(tmp_path, m, "T05", dict(op="paste_over", idx=8, at=11.9, track=0))
    s = reload_session(tmp_path, m)
    ev = s.state["tests"]["T05"]["evidence"]
    assert st == PASS and ev["copy_has_new_id"] is True and "overwrote" in note
    t = ev["collateral_overwrite"]["trimmed_by_overwrite"]
    assert len(t) == 2 and all(x["node_id_kept"] for x in t)
    assert sorted((round(x["removed_from_start_s"], 3), round(x["removed_from_end_s"], 3)) for x in t) == [(0.0, 0.1), (3.9, 0.0)]


def test_extra_changes_next_to_a_paste_are_still_reported(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T05", dict(op="paste_over", idx=8, at=11.9, track=0), dict(op="move", idx=12, to=500.0))
    ev = reload_session(tmp_path, m).state["tests"]["T05"]["evidence"]
    assert st == MANUAL and "paste does not explain" in note and ev["unexpected"], "an unrelated move is not excused by the paste"
    st, note = run_test(tmp_path, m, "T05", dict(op="paste_over", idx=8, at=11.9, track=0), dict(op="trim", idx=2, delta=0.0), dict(op="split", idx=9))
    assert st == MANUAL


def test_a_neighbour_trimmed_by_more_than_the_new_clip_covers_is_not_explained(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    # paste overwrites 0.1 s of clip 2's end; then the user ALSO trims clip 2's end by one more second: the extra second is not under the new clip
    m_ops = [dict(op="paste_over", idx=8, at=11.9, track=0)]
    s = reload_session(tmp_path, m)
    s.begin("T05", redo=True)
    for o in m_ops:
        op(m, **o)
    # shorten clip 2 (index 2, ends at 11.9 after the paste) by 1 s on its end side
    m("""(function(){ var c = app.project.activeSequence.videoTracks[0].clips.slice().sort(function(a,b){return a._s-b._s;})[2]; c._e -= 1; c._out -= 1; })(); 0""")
    st, note = reload_session(tmp_path, m).done("T05")
    assert st == MANUAL


def test_reevaluate_uses_saved_snapshots_only_and_leaves_other_results_alone(mock, tmp_path, monkeypatch):
    m = mock()
    started(tmp_path, m)
    assert run_test(tmp_path, m, "T01", dict(op="move", idx=3, to=300.0))[0] == PASS
    before_other = json.dumps(reload_session(tmp_path, m).state["tests"]["T01"], sort_keys=True)
    monkeypatch.setitem(ss.EVALUATORS, "T05", lambda snaps, flats: (MANUAL, {"stub": True}, "old logic said: more than one new clip"))
    st, _ = run_test(tmp_path, m, "T05", dict(op="paste_over", idx=8, at=11.9, track=0))
    assert st == MANUAL
    monkeypatch.undo()  # the fixed evaluator is back
    dead = ReadOnlyLink(JSX, evaluate=lambda script, t=0: (_ for _ in ()).throw(OSError("Premiere must not be read")))
    s = Session(tmp_path / "session", dead, process_info=lambda: None, sleep=lambda x: None)
    st, note = s.reevaluate("T05")
    assert st == PASS and "Premiere was not read again" in note
    assert json.dumps(reload_session(tmp_path, m).state["tests"]["T01"], sort_keys=True) == before_other, "other results untouched"
    assert len(reload_session(tmp_path, m).state["tests"]["T05"]["history"]) >= 1, "the earlier result is kept in the history"
    snaps = list((tmp_path / "session" / "snapshots").glob("*_T05_*.json"))
    assert len(snaps) == 2, "no snapshot was added or removed"
    with pytest.raises(SessionError):
        s.reevaluate("T11")


# ====================================================================== T15 - T18: free editing
import changes as chg  # noqa: E402
import random  # noqa: E402

NEW_FILES = ["c:/m/new1.mov", "c:/m/new2.mov", "c:/m/new3.mov"]


def test_t15_new_clips_are_recognised_with_their_node_ids(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T15", dict(op="add_clip", track=1, at=100.0, file=NEW_FILES[0], len=4), dict(op="add_clip", track=2, at=110.0, file=NEW_FILES[1], len=3))
    ev = reload_session(tmp_path, m).state["tests"]["T15"]["evidence"]
    assert st == PASS and len(ev["new_clips"]) == 2 and ev["new_ids_not_seen_before"] and ev["new_ids_distinct"]
    assert sorted(c["media"] for c in ev["new_clips"]) == NEW_FILES[:2] and {c["track"] for c in ev["new_clips"]} == {1, 2}
    assert all(c["node_id"] for c in ev["new_clips"]) and ev["counts"]["added"] == 2 and ev["accounting"]["closed"]


def test_t15_a_new_clip_that_overwrites_neighbours_is_explained_but_other_edits_are_not(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T15", dict(op="add_clip", track=0, at=11.9, file=NEW_FILES[0], len=4))
    ev = reload_session(tmp_path, m).state["tests"]["T15"]["evidence"]
    assert st == PASS and len(ev["collateral_overwrite"]["trimmed_by_overwrite"]) == 2
    st, note = run_test(tmp_path, m, "T15", dict(op="add_clip", track=1, at=100.0, file=NEW_FILES[0], len=4), dict(op="move", idx=5, to=400.0))
    assert st == MANUAL and "move" in note.lower() or "changed" in note
    assert run_test(tmp_path, m, "T15")[0] == NOT_TESTED


def test_t16_a_deleted_clip_is_identified_and_not_confused_with_move_or_trim(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    before_ids = [c["node_id"] for c in json.loads(Path(reload_session(tmp_path, m).state["baseline"]).read_text())["clips"]]
    st, note = run_test(tmp_path, m, "T16", dict(op="delete", idx=4, ripple=False))
    ev = reload_session(tmp_path, m).state["tests"]["T16"]["evidence"]
    assert st == PASS and len(ev["deleted_clips"]) == 1 and ev["deleted_ids_absent_after"] and ev["deleted_clips"][0]["node_id"] in before_ids
    assert ev["counts"]["moved"] == 0 and ev["counts"]["trimmed"] == 0 and ev["ripple"]["kind"].startswith("plain")
    st, note = run_test(tmp_path, m, "T16", dict(op="delete", idx=2, ripple=True))
    ev = reload_session(tmp_path, m).state["tests"]["T16"]["evidence"]
    assert st == PASS and ev["ripple"]["later_clips_shifted"] and ev["counts"]["moved"] == 0, "a ripple delete is not reported as many moves"
    st, note = run_test(tmp_path, m, "T16", dict(op="delete", idx=6), dict(op="move", idx=9, to=500.0))
    assert st == MANUAL and "does not explain" in note


def test_t16_a_clip_that_only_got_a_new_id_is_ambiguous_not_deleted(mock, tmp_path):
    m = mock({"move_renumbers": True})
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T16", dict(op="move", idx=4, to=300.0))
    ev = reload_session(tmp_path, m).state["tests"]["T16"]["evidence"]
    assert st == AMBIGUOUS and ev["ambiguous"][0]["kind"] == "id_changed_unverified"


def test_t17_replacement_with_a_reused_node_id_is_reported_as_reused(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T17", dict(op="replace", idx=3, file=NEW_FILES[0], reuse_id=True))
    ev = reload_session(tmp_path, m).state["tests"]["T17"]["evidence"]
    assert st == PASS and ev["node_id_reused_by_premiere"] is True and ev["identity_key_must_include_media"] is True and "REUSED" in note
    r = ev["replacements"][0]
    assert r["old"]["node_id"] == r["new"]["node_id"] and r["old"]["media"] != r["new"]["media"] == NEW_FILES[0]


def test_t17_replacement_with_a_new_id_pairs_old_and_new_by_place(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    st, note = run_test(tmp_path, m, "T17", dict(op="replace", idx=3, file=NEW_FILES[1]))
    ev = reload_session(tmp_path, m).state["tests"]["T17"]["evidence"]
    r = ev["replacements"][0]
    assert st == PASS and ev["node_id_reused_by_premiere"] is False and r["old"]["node_id"] != r["new"]["node_id"] and r["new"]["media"] == NEW_FILES[1]
    assert ev["counts"]["deleted"] == 0 and ev["counts"]["added"] == 0, "not also counted as a deletion plus an addition"


def test_t17_cases_that_cannot_be_decided_are_ambiguous(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    # two neighbouring clips vanish and ONE new clip lies over both: which one it replaced cannot be decided
    st, note = run_test(tmp_path, m, "T17", dict(op="delete", idx=5), dict(op="delete", idx=5), dict(op="add_clip", track=0, at=20.0, file=NEW_FILES[0], len=8))
    assert st == AMBIGUOUS
    # a clip of the SAME file over a vanished clip: trim-with-new-id or replacement by another part of the file
    st, note = run_test(tmp_path, m, "T17", dict(op="replace", idx=4, file=FILES[1]))
    ev = reload_session(tmp_path, m).state["tests"]["T17"]["evidence"]
    assert st == AMBIGUOUS and any(a["kind"] == "same_file_replacement" for a in ev["ambiguous"])


def test_t18_many_changes_are_all_reported_and_checked_against_expectations(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    ops = [dict(op="add_clip", track=1, at=100.0, file=NEW_FILES[0], len=4), dict(op="add_clip", track=2, at=110.0, file=NEW_FILES[1], len=3), dict(op="delete", idx=1),
           dict(op="replace", idx=3, file=NEW_FILES[2]), dict(op="trim", idx=5, delta=1.0), dict(op="move", idx=7, to=300.0), dict(op="split", idx=9), dict(op="to_track", idx=11, track=2)]
    s = reload_session(tmp_path, m)
    s.begin("T18", redo=True)
    for o in ops:
        op(m, **o)
    exp = chg.parse_expect("added=2,deleted=1,replaced=1,trimmed=1,moved=2,split=1,track_changed=1")
    st, note = reload_session(tmp_path, m).done("T18", expect=exp)
    ev = reload_session(tmp_path, m).state["tests"]["T18"]["evidence"]
    assert st == PASS and "matches --expect" in note and ev["accounting"]["closed"], note
    assert len(ev["added"]) == 2 and len(ev["deleted"]) == 1 and len(ev["replaced"]) == 1 and len(ev["splits"]) == 1 and ev["splits"][0]["piece_ids_distinct"]
    assert {c["node_id"] for c in ev["changed"]} and ev["unchanged_clips"] >= 1
    # the same snapshots against wrong expectations: a FAIL that names the counts; evaluated from the saved snapshots
    s2 = reload_session(tmp_path, m)
    s2.state["tests"]["T18"]["expect"] = chg.parse_expect("added=3,deleted=1")
    st, note = s2.reevaluate("T18")
    assert st == FAIL and "added: expected 3, found 2" in note
    with pytest.raises(ValueError):
        chg.parse_expect("addd=1")


def test_t18_the_same_clip_changed_several_ways_and_nothing_changed(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    assert run_test(tmp_path, m, "T18")[0] == NOT_TESTED
    st, note = run_test(tmp_path, m, "T18", dict(op="trim", idx=5, delta=1.0), dict(op="to_track", idx=5, track=1))
    ev = reload_session(tmp_path, m).state["tests"]["T18"]["evidence"]
    assert st == PASS and ev["changed"][0]["changes"] == ["moved", "trimmed", "track_changed"] or set(ev["changed"][0]["changes"]) == {"moved", "trimmed", "track_changed"}


def test_t18_ambiguity_is_reported_not_resolved(mock, tmp_path):
    m = mock()
    started(tmp_path, m)
    op(m, op="alt_drag", idx=2, track=1)  # twins exist before the test
    st, note = run_test(tmp_path, m, "T18", dict(op="alt_drag", idx=2, track=2), dict(op="delete", idx=7))
    ev = reload_session(tmp_path, m).state["tests"]["T18"]["evidence"]
    assert st == AMBIGUOUS and any(a["kind"] == "copy_source" for a in ev["ambiguous"]) and len(ev["deleted"]) == 1, "other changes are still reported"
    m2 = mock({"move_renumbers": True})
    started(tmp_path / "b", m2)
    st, note = run_test(tmp_path / "b", m2, "T18", dict(op="move", idx=4, to=300.0), dict(op="delete", idx=7))
    assert st == AMBIGUOUS


def test_t15_to_t18_never_write_and_support_redo_report_and_cli(mock, tmp_path, capsys):
    m = mock()
    f, s = started(tmp_path, m)
    w0 = m("__writes__")
    for tid, ops in (("T15", [dict(op="add_clip", track=1, at=100.0, file=NEW_FILES[0], len=4)]), ("T16", [dict(op="delete", idx=3)]), ("T17", [dict(op="replace", idx=6, file=NEW_FILES[1], reuse_id=True)])):
        assert run_test(tmp_path, m, tid, *ops)[0] == PASS
    s = reload_session(tmp_path, m)
    s.begin("T15", redo=True)
    assert len(s.state["tests"]["T15"]["history"]) == 1
    md, rj = reload_session(tmp_path, m).report()
    text = md.read_text(encoding="utf-8")
    assert "## Free editing (T15-T18)" in text and "T16" in text
    assert m("__writes__") == w0
    rc = session_probe.main(["--session", str(tmp_path / "session"), "done", "T18", "--expect", "bogus=1"], link=ReadOnlyLink(JSX, evaluate=m))
    assert rc == 2 and "bad --expect" in capsys.readouterr().out
    rc = session_probe.main(["--session", str(tmp_path / "session"), "begin", "T18", "--redo"], link=ReadOnlyLink(JSX, evaluate=m))
    out = capsys.readouterr().out
    assert rc == 0 and "T18" in out and "--expect" in out and "Suggested clips" in out


def test_the_accounting_closes_for_random_edits():
    """Whatever mix of operations happened, every clip of both snapshots lands in exactly one category."""
    rnd = random.Random(7)
    for case in range(300):
        before = [clip(str(i), media=rnd.choice("abc"), i=(i % 3) * 5, o=(i % 3) * 5 + 4, start=i * 4, track=0, name=f"n{i}") for i in range(rnd.randint(3, 14))]
        after = [dict(c) for c in before]
        for _ in range(rnd.randint(1, 6)):
            kind = rnd.choice(["delete", "move", "newid", "add", "trim", "track", "dup", "replace"])
            if kind == "add" or not after:
                after.append(clip(f"x{case}{rnd.random()}", media=rnd.choice("defg"), i=0, o=4, start=rnd.randint(0, 80), track=rnd.randint(0, 2)))
                continue
            c = rnd.choice(after)
            if kind == "delete":
                after.remove(c)
            elif kind == "move":
                c["start_ticks"] = str(int(c["start_ticks"]) + rnd.randint(1, 50))
                c["end_ticks"] = str(int(c["end_ticks"]) + 0)
            elif kind == "newid":
                c["node_id"] = f"n{rnd.random()}"
            elif kind == "trim":
                c["in_ticks"] = str(int(c["in_ticks"]) + 1)
            elif kind == "track":
                c["track"] = rnd.randint(0, 2)
            elif kind == "dup":
                d = dict(c)
                d["node_id"] = f"d{rnd.random()}"
                d["start_ticks"] = str(rnd.randint(100, 200))
                d["end_ticks"] = str(int(d["start_ticks"]) + 4)
                after.append(d)
            elif kind == "replace":
                c["media"] = rnd.choice("hij")
        rep = chg.full_report(before, after, ss.overwrite_explained)
        assert rep["accounting"]["closed"], (case, rep["accounting"])
