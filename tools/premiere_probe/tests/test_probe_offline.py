"""Offline tests of the probe: probe.jsx runs inside a fake Premiere (mock_premiere.js, node) and the whole Python side runs against it.
These prove the probe's logic and its safety guards. They do NOT prove anything about the real Premiere: that is what run_probe.py is for."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import analysis as an  # noqa: E402
from link import Link, ProbeError  # noqa: E402
from stages import Probe  # noqa: E402

JSX = HERE.parent / "probe.jsx"


class MockPremiere:
    def __init__(self, opts=None):
        env = {**os.environ, "MOCK_OPTS": json.dumps(opts or {})}
        self.p = subprocess.Popen(["node", str(HERE / "mock_premiere.js")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, bufsize=1)

    def __call__(self, script: str, timeout: float = 0) -> str:
        self.p.stdin.write(json.dumps({"script": script}) + "\n")
        self.p.stdin.flush()
        reply = json.loads(self.p.stdout.readline())
        if "error" in reply:
            raise OSError(reply["error"])
        return reply["value"]

    def human_raw(self, script: str):
        self(script)

    def human(self, **op):
        self("__human__:" + json.dumps(op))

    def close(self):
        self.p.kill()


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


def media_stub(monkeypatch, tmp_path):
    import stages

    names = {"stock_a": "stock_a.mp4", "stock_b": "stock_b.mp4", "target": "target.mp4", "dup": "dup.mp4", "split": "split.mp4", "voice": "voice.wav", "music": "music.wav", "sfx": "sfx.wav"}
    monkeypatch.setattr(stages, "make_media", lambda folder: {k: str(tmp_path / "media" / n).replace("\\", "/") for k, n in names.items()})


def probe(m, tmp_path, **kw):
    link = Link(JSX, evaluate=m)
    kw.setdefault("window_title", lambda: None)
    return Probe(link, tmp_path / "out", tmp_path / "scratch", interactive=False, mutating=kw.pop("mutating", True), switch_project=kw.pop("switch_project", False), **kw)


def test_jsx_defines_the_namespace_and_unknown_commands_fail_cleanly(mock):
    link = Link(JSX, evaluate=mock())
    assert link.connect()["probe_version"] == "0.1.0"
    with pytest.raises(ProbeError, match="UNKNOWN_COMMAND"):
        link.call("nope")


def test_mutating_commands_are_refused_outside_the_scratch_project(mock, tmp_path):
    m = mock()
    link = Link(JSX, evaluate=m)
    link.connect()
    m("app.newProject('C:/Users/someone/real_project.prproj'); app.project.createNewSequenceFromClips('ANMPROBE_main'); 0")
    for cmd, args in [("setName", {"node_id": "x", "name": "n"}), ("moveClip", {"node_id": "x", "to_seconds": 1}), ("placeCue", {"cue_id": "c", "track_index": 2, "sfx": "s", "duration": 1, "start": 0}),
                      ("removeCue", {"cue_id": "c", "track_index": 2, "sfx": "s"}), ("setMute", {"track_index": 2, "muted": True}), ("saveReopen", {})]:
        with pytest.raises(ProbeError, match="GUARD"):
            link.call(cmd, {"scratch": str(tmp_path / "scratch"), **args})
    with pytest.raises(ProbeError, match="GUARD"):
        link.call("setName", {"node_id": "x", "name": "n"})  # no scratch argument at all


def test_a_scratch_project_with_a_non_probe_sequence_is_also_refused(mock, tmp_path):
    m = mock()
    link = Link(JSX, evaluate=m)
    link.connect()
    scratch = str(tmp_path / "scratch").replace("\\", "/")
    m(f"app.newProject('{scratch}/ANMPROBE.prproj'); app.project.createNewSequenceFromClips('Real edit'); 0")
    with pytest.raises(ProbeError, match="not an ANMPROBE_"):
        link.call("setName", {"scratch": scratch, "node_id": "x", "name": "n"})


def test_setup_refuses_to_switch_away_from_another_project_without_permission(mock, tmp_path, monkeypatch):
    media_stub(monkeypatch, tmp_path)
    m = mock()
    m("app.newProject('C:/Users/someone/real_project.prproj'); 0")
    p = probe(m, tmp_path)
    p.run_all()
    assert p.mutating is False and "another project is open" in p.state["why_not_mutating"]
    assert all(p.results[r]["status"] == an.NOT_TESTED for r in ("S10", "S13", "S29"))
    assert m("app.project.path") == "c:/users/someone/real_project.prproj", "the user's project is still the active one"


def test_readonly_readback_reports_unreadable_fields_instead_of_defaults(mock, tmp_path, monkeypatch):
    media_stub(monkeypatch, tmp_path)
    m = mock({"no_speed": True})
    m("app.newProject('c:/elsewhere/x.prproj'); app.project.createNewSequenceFromClips('real'); 0")
    p = probe(m, tmp_path, mutating=False)
    p.run_all()
    r01, r03 = p.results["R01"], p.results["R03"]
    assert r01["status"] == an.PASS and r01["evidence"]["quality_first_read"]["complete"]
    assert r03["evidence"]["per_field"]["speed"] == "UNSUPPORTED" and r03["evidence"]["per_field"]["node_id"] == "PASS"
    flat = an.flatten(json.loads((p.raw / "snapshot_readonly_1.json").read_text()))
    assert flat and flat[0]["speed"] is None and "speed" in flat[0]["missing"], "an unreadable speed is None, never 1.0"


def full_run(mock, tmp_path, monkeypatch, opts=None):
    media_stub(monkeypatch, tmp_path)
    m = mock(opts)
    p = probe(m, tmp_path, perf_max=100)
    p.run_all()
    return m, p


def test_full_run_on_a_fake_premiere_reaches_the_manual_steps(mock, tmp_path, monkeypatch):
    m, p = full_run(mock, tmp_path, monkeypatch)
    st = {k: v["status"] for k, v in p.results.items()}
    for rid in ("P00", "R02", "S10", "S11", "S12", "S13", "S14", "S20", "S21", "S22", "S23", "S24", "S25", "S26", "S27", "S29"):
        assert st[rid] == an.PASS, (rid, p.results[rid])
    assert st["S17"] == an.PASS, "the fake supports the QE razor"
    for rid in ("S15", "S16", "S28"):
        assert st[rid] == an.MANUAL and p.results[rid]["instructions"], rid
    assert st["S19"] == an.NOT_TESTED and "waiting for" in p.results["S19"]["note"], "S19 records the timeline only after the manual edits were evaluated"
    assert p.results["S11"]["evidence"]["twins"]["groups"] == 1 and p.results["S11"]["evidence"]["twins"]["node_ids_distinct"] is True
    assert p.results["S18"]["status"] in (an.PASS, an.MANUAL)
    assert [r["clips"] for r in p.perf] == [50, 100] and all(r["complete"] for r in p.perf)


def test_cue_tests_never_touch_other_tracks_and_refuse_a_track_with_user_audio(mock, tmp_path, monkeypatch):
    m, p = full_run(mock, tmp_path, monkeypatch)
    assert p.results["S22"]["evidence"]["others_identical_before_after"] is True
    assert p.results["S24"]["evidence"]["result"]["reason"] == "DESTINATION_NOT_EMPTY"
    assert p.results["S23"]["evidence"]["second_call"]["placed"] is False
    assert p.results["S26"]["evidence"]["removed"]["removed"] and p.results["S26"]["evidence"]["layout_identical_to_before_cue"] is True


def test_manual_steps_resume_and_finish(mock, tmp_path, monkeypatch):
    m, p = full_run(mock, tmp_path, monkeypatch)
    m("app.project.openSequence(app.project.sequences[0].sequenceID); 0")  # the perf stage left the main sequence open already; harmless
    m.human(op="move_track", media="target.mp4", track=0, to=2)
    m.human(op="duplicate", media="dup.mp4", track=0, at=46.0)
    m.human(op="speed", at=15.0, speed=0.5)
    m.human(op="speed", at=21.0, reverse=True)
    p2 = Probe(Link(JSX, evaluate=m), tmp_path / "out", tmp_path / "scratch", interactive=False, mutating=True, switch_project=False, perf_max=100, window_title=lambda: None)
    p2.run_all()
    assert p2.results["S15"]["status"] == an.PASS and p2.results["S15"]["evidence"]["changed_track"] is True
    assert p2.results["S16"]["status"] == an.PASS and p2.results["S16"]["evidence"]["copy_label_identical_to_original"] is True
    assert p2.results["S16"]["evidence"]["copy_has_distinct_node_id"] is True
    assert p2.results["S28"]["status"] == an.PASS


def test_a_changed_node_id_is_reported_as_fail_and_changes_the_recommendation(mock, tmp_path, monkeypatch):
    m, p = full_run(mock, tmp_path, monkeypatch, {"renumber_on_reopen": True})
    s18 = p.results["S18"]
    assert s18["status"] == an.FAIL and s18["evidence"]["node_ids_kept"] == 0
    c = an.conclude(p.results)
    assert "save/reopen" in c["node_id_changed_on"] and "Do NOT use TrackItem.nodeId" in c["recommendation"]
    assert "save/reopen" in c["label_survived"], "the label survives a reopen in this fake"


def test_missing_api_members_are_reported_unsupported(mock, tmp_path, monkeypatch):
    m, p = full_run(mock, tmp_path, monkeypatch, {"no_move": True, "no_trim": True, "no_qe_razor": True})
    assert p.results["S14"]["status"] == an.UNSUPPORTED
    assert p.results["S13"]["status"] == an.PASS, "the start/end fallback worked even though move() did not"
    assert p.results["S17"]["status"] == an.MANUAL, "no QE razor: asks for the human step"


def test_name_not_writable_is_a_failed_label_test(mock, tmp_path, monkeypatch):
    m, p = full_run(mock, tmp_path, monkeypatch, {"name_not_writable": True})
    assert p.results["S12"]["status"] == an.FAIL


def test_report_is_written_and_marks_untested_parts(mock, tmp_path, monkeypatch):
    m, p = full_run(mock, tmp_path, monkeypatch)
    conc = an.conclude(p.results)
    md = an.report_markdown({"started": "t", "probe_version": "0.1.0", "premiere_version": "mock", "mode": "mutating", "scratch": "x"}, p.results, conc, p.perf)
    assert "MANUAL_REQUIRED" in md and "still open" in conc["recommendation"] and "Evidence per test" in md
    assert any("track change" in x for x in conc["still_open"])


def test_flatten_and_compare_unit():
    snap = {"tracks": [{"kind": "V", "index": 0, "id": 1, "muted": False, "clips": [
        {"index": 0, "node_id": "a", "name": "n", "start": {"ticks": "0", "seconds": 0}, "end": {"ticks": "5", "seconds": 1}, "in_point": {"ticks": "0", "seconds": 0}, "out_point": {"ticks": "5", "seconds": 1},
         "disabled": False, "speed": {"_err": "x"}, "reversed": False, "project_item": {"media_path": "C:\\a\\T.MP4", "node_id": "p"}}]}]}
    f = an.flatten(snap)
    assert f[0]["speed"] is None and "speed" in f[0]["missing"] and f[0]["media"] == "c:/a/t.mp4"
    twin = f + [{**f[0], "node_id": "b", "start_ticks": "9"}]
    assert an.twin_report(twin) == {"groups": 1, "clips": 2, "node_ids_distinct": True, "same_signature_different_position": True}
    r = an.compare_target(f[0], [{**f[0], "node_id": "z"}], "t.mp4")
    assert r["node_id_kept"] is False and r["ambiguous"] is False


# ------------------------------------------------------------------ protecting the project that is open
def real_project(tmp_path, m, name="production.prproj"):
    f = tmp_path / "prod" / name
    f.parent.mkdir(parents=True)
    f.write_bytes(b"PRODUCTION PROJECT BYTES")
    m(f"app.newProject('{str(f).replace(chr(92), '/')}'); app.project.createNewSequenceFromClips('Production edit'); 0")
    return f


def test_switch_is_refused_when_the_open_project_has_unsaved_changes(mock, tmp_path, monkeypatch):
    media_stub(monkeypatch, tmp_path)
    m = mock()
    f = real_project(tmp_path, m)
    before = f.read_bytes()
    p = probe(m, tmp_path, switch_project=True, window_title=lambda: "Adobe Premiere Pro 2025 - C:/x/production.prproj *")
    p.run_all()
    assert p.mutating is False and "UNSAVED CHANGES" in p.state["why_not_mutating"]
    assert p.results["S10"]["status"] == an.NOT_TESTED
    assert m("app.project.path").endswith("production.prproj") and m("String(app.project._saves || 0)") == "0", "still open, never saved"
    assert f.read_bytes() == before


def test_switch_is_refused_when_the_window_title_cannot_be_read_unless_the_user_confirms(mock, tmp_path, monkeypatch):
    media_stub(monkeypatch, tmp_path)
    m = mock()
    real_project(tmp_path, m)
    p = probe(m, tmp_path, switch_project=True, window_title=lambda: None)
    p.run_all()
    assert p.mutating is False and "--confirm-original-saved" in p.state["why_not_mutating"]
    from stages import switch_decision
    assert switch_decision("C:/p/a.prproj", tmp_path / "scratch", None, True, True)["allowed"] is True
    assert switch_decision("C:/p/a.prproj", tmp_path / "scratch", "Adobe Premiere Pro 2025 - C:/p/a.prproj", True, False)["allowed"] is True
    assert switch_decision("C:/p/a.prproj", tmp_path / "scratch", "Adobe Premiere Pro 2025 - C:/p/a.prproj", False, False)["allowed"] is False
    assert switch_decision(None, tmp_path / "scratch", None, False, False)["allowed"] is True


def drive_to_the_end(m, tmp_path, monkeypatch, tamper=None):
    """First run (manual steps pending) -> human edits -> --resume (S19 takes its snapshot) -> restart -> --resume (S19 evaluated, original restored)."""
    media_stub(monkeypatch, tmp_path)
    f = real_project(tmp_path, m)
    clean = lambda: "Adobe Premiere Pro 2025 - C:/x/production.prproj"  # noqa: E731
    p1 = probe(m, tmp_path, switch_project=True, window_title=clean, perf_max=50)
    p1.run_all()
    assert p1.mutating and p1.results["S10"]["status"] == an.PASS
    assert not m("app.project.path").endswith("production.prproj"), "the scratch project is open for the manual steps"
    assert p1.state.get("restored") is None, "the original is NOT reopened while manual steps are waiting"
    m.human(op="move_track", media="target.mp4", track=0, to=2)
    m.human(op="duplicate", media="dup.mp4", track=0, at=46.0)
    m.human(op="split", media="split.mp4", track=0)
    m.human(op="speed", at=15.0, speed=0.5)
    m.human(op="speed", at=21.0, reverse=True)
    p2 = probe(m, tmp_path, switch_project=True, window_title=clean, perf_max=50)
    p2.run_all()
    assert p2.results["S19"]["status"] == an.MANUAL and p2.state["pending"].get("S19"), "S19 recorded the timeline WITH the manual edits"
    m.human_raw("__restart__")
    sp = str(tmp_path / "scratch" / "ANMPROBE.prproj").replace(chr(92), "/").lower()
    m.human_raw("__openproject__:" + sp)
    if tamper:
        tamper(f)
    p3 = probe(m, tmp_path, switch_project=True, window_title=clean, perf_max=50)
    p3.run_all()
    return f, p3


def test_switch_never_saves_the_original_and_the_whole_flow_restores_it(mock, tmp_path, monkeypatch):
    m = mock()
    f, p3 = drive_to_the_end(m, tmp_path, monkeypatch)
    assert p3.results["S19"]["status"] == an.PASS and p3.results["S19"]["evidence"]["node_id_kept"] is True
    assert p3.results["S15"]["status"] == an.PASS and p3.results["S16"]["status"] == an.PASS and p3.results["S17"]["status"] in (an.PASS, an.FAIL)
    assert p3.results["S99"]["status"] == an.PASS and p3.state["restored"] is True
    assert m("app.project.path").endswith("production.prproj"), "the production project is open again at the end"
    assert m("String(app.project._saves || 0)") == "0", "the probe never saved it"
    assert f.read_bytes() == b"PRODUCTION PROJECT BYTES"
    assert (tmp_path / "out" / "backup" / "production.prproj").read_bytes() == b"PRODUCTION PROJECT BYTES"


def test_a_changed_production_file_is_reported_as_fail(mock, tmp_path, monkeypatch):
    m = mock()
    f, p3 = drive_to_the_end(m, tmp_path, monkeypatch, tamper=lambda f: f.write_bytes(b"CHANGED"))
    assert p3.results["S99"]["status"] == an.FAIL and "restore it from the backup" in p3.results["S99"]["note"]



# ----------------------------------------------------------------------------- a real SFX plan (place / level / remove)
PLAN = {"cues": [
    {"cue_id": "c-001", "sfx": "c:/lib/Herd run grass.wav", "duration": 5.0, "src_offset": 3.0, "gain_db": -6.0},
    {"cue_id": "c-002", "sfx": "c:/lib/Footsteps In Water 3.mp3", "duration": 2.5, "src_offset": 0.0, "gain_db": 3.0},
    {"cue_id": "c-003", "sfx": "c:/lib/Herd run grass.wav", "duration": 8.0, "src_offset": 10.0, "gain_db": -9.0},
]}


def plan_probe(m, tmp_path, action, name="plan.json"):
    f = tmp_path / name
    if not f.exists():
        f.write_text(json.dumps(PLAN), encoding="utf-8")
    return probe(m, tmp_path, cue_plan=f, plan_action=action)


def place(m, tmp_path):
    p = plan_probe(m, tmp_path, "place")
    p.out = tmp_path / "out_place"
    p.run_all()
    return p


def test_a_real_plan_is_placed_trimmed_labelled_and_leaves_everything_else_alone(mock, tmp_path, monkeypatch):
    m, _ = full_run(mock, tmp_path, monkeypatch)
    p = ensure_out(plan_probe(m, tmp_path, "place"), tmp_path, "place")
    p.run_all()
    r = p.results["S30"]
    assert r["status"] == an.PASS, r
    rows = r["evidence"]["rows"]
    assert [x["duration"] for x in rows] == [5.0, 2.5, 8.0] and all(x["placed"] and x["file_ok"] for x in rows)
    assert all(abs(x["start_err_frames"]) <= 1 and abs(x["duration_err_frames"]) <= 1 for x in rows)
    assert [x["start"] for x in rows] == [2.0, 7.52, 10.52]                               # sequential with ~0.5 s gaps, each start snapped to the 25 fps frame grid
    assert [x["source_in_s"] for x in rows] == [3.0, 0.0, 10.0]                           # the source offset was honoured
    assert r["evidence"]["other_tracks_unchanged"] is True
    assert p.results["S31"]["status"] == an.PASS and all(g["scale"] == "linear" for g in p.results["S31"]["evidence"]["gains"])


def test_the_plan_is_removed_exactly_and_the_layout_returns_to_before(mock, tmp_path, monkeypatch):
    m, _ = full_run(mock, tmp_path, monkeypatch)
    ensure_out(plan_probe(m, tmp_path, "place"), tmp_path, "place").run_all()
    q = ensure_out(plan_probe(m, tmp_path, "remove"), tmp_path, "remove")
    q.run_all()
    assert q.results["S39"]["status"] == an.PASS and q.results["S39"]["evidence"]["cues_left"] == 0 and q.results["S39"]["evidence"]["layout_identical_to_before"] is True


def test_placing_twice_is_refused_until_the_first_placement_is_removed(mock, tmp_path, monkeypatch):
    m, _ = full_run(mock, tmp_path, monkeypatch)
    ensure_out(plan_probe(m, tmp_path, "place"), tmp_path, "place").run_all()
    again = ensure_out(plan_probe(m, tmp_path, "place"), tmp_path, "place2")
    again.run_all()
    assert again.results["S30"]["status"] == an.NOT_TESTED and "--remove-plan" in again.results["S30"]["note"]


def test_level_scale_is_detected_and_a_level_that_does_not_stick_is_a_failure(mock, tmp_path, monkeypatch):
    m, _ = full_run(mock, tmp_path, monkeypatch, {"level_in_db": True})
    p = ensure_out(plan_probe(m, tmp_path, "place"), tmp_path, "place")
    p.run_all()
    g = p.results["S31"]["evidence"]["gains"]
    assert p.results["S31"]["status"] == an.PASS and all(x["scale"] == "db" for x in g) and g[0]["after"] == -6.0
    t2 = tmp_path / "t2"
    t2.mkdir()
    m2, _ = full_run(mock, t2, monkeypatch, {"level_read_only": True})
    p2 = ensure_out(plan_probe(m2, t2, "place"), t2, "place")
    p2.run_all()
    assert p2.results["S30"]["status"] == an.PASS and p2.results["S31"]["status"] == an.FAIL      # placement fine, the level did not take


def test_no_volume_property_is_reported_unsupported_not_guessed(mock, tmp_path, monkeypatch):
    m, _ = full_run(mock, tmp_path, monkeypatch, {"no_volume": True})
    p = ensure_out(plan_probe(m, tmp_path, "place"), tmp_path, "place")
    p.run_all()
    assert p.results["S30"]["status"] == an.PASS and p.results["S31"]["status"] == an.UNSUPPORTED
    assert all(g["reason"] == "NO_VOLUME_LEVEL_PROPERTY" for g in p.results["S31"]["evidence"]["gains"])


def ensure_out(p, tmp_path, name):
    p.out = tmp_path / ("out_" + name)
    p.raw = p.out / "raw"
    p.raw.mkdir(parents=True, exist_ok=True)
    p.state_file = p.out / "state.json"
    return p


def test_starts_off_the_frame_grid_are_snapped_and_the_clip_is_still_found_and_labelled(mock, tmp_path, monkeypatch):
    m, _ = full_run(mock, tmp_path, monkeypatch, {"snap_frames": True})
    f = tmp_path / "off_grid.json"
    f.write_text(json.dumps({"cues": [{"cue_id": "g-%d" % i, "sfx": "c:/lib/Herd run grass.wav", "duration": d, "src_offset": 1.0, "gain_db": -3.0} for i, d in enumerate((5.07, 1.8, 1.43, 1.36, 9.97, 3.6))]}), encoding="utf-8")
    p = ensure_out(probe(m, tmp_path, cue_plan=f, plan_action="place"), tmp_path, "grid")
    p.run_all()
    r = p.results["S30"]
    assert r["status"] == an.PASS and r["evidence"]["placed"] == 6, r
    assert all(abs(x["start_err_frames"]) <= 1 for x in r["evidence"]["rows"])


def test_premiere_level_scale_zero_db_is_the_value_the_clip_started_with(mock, tmp_path, monkeypatch):
    m, _ = full_run(mock, tmp_path, monkeypatch, {"level_premiere": True})
    p = ensure_out(plan_probe(m, tmp_path, "place"), tmp_path, "place")
    p.run_all()
    g = p.results["S31"]["evidence"]["gains"]
    assert p.results["S31"]["status"] == an.PASS and all(x["scale"] == "premiere_ref" for x in g)
    assert abs(g[0]["after"] - 0.17782793939114 * 10 ** (-6 / 20)) < 1e-6



# ----------------------------------------------------------------------------- a REAL project named explicitly (--target-project)
REAL = "c:/prod/Real.prproj"
TL_PLAN = {"cues": [
    {"cue_id": "t-001", "sfx": "c:/lib/Herd run grass.wav", "start": 3.1, "duration": 4.0, "src_offset": 2.0, "gain_db": -6.0},
    {"cue_id": "t-002", "sfx": "c:/lib/Footsteps In Water 3.mp3", "start": 9.0, "duration": 2.5, "src_offset": 0.0, "gain_db": -3.0},
    {"cue_id": "t-003", "sfx": "c:/lib/Herd run grass.wav", "start": 10.0, "duration": 3.0, "src_offset": 5.0, "gain_db": 0.0},        # overlaps t-002: must be refused, not squeezed in
]}


def open_real_project(mock):
    m = mock()
    m.human(op="build", path=REAL, n=4, files=["c:/x/a.mp4"])
    seq = Link(JSX, evaluate=m)
    seq.connect()
    return m, seq.call("ping")["sequence_id"]


def target_probe(m, tmp_path, seq_id, action="place", track=3, title=None, plan=TL_PLAN, name="tl.json", **kw):
    tag = kw.pop("tag", "")
    f = tmp_path / name
    if not f.exists():
        f.write_text(json.dumps(plan), encoding="utf-8")
    p = probe(m, tmp_path, cue_plan=f, plan_action=action, target_project=Path(REAL), sequence_id=seq_id, real_track=track - 1, label_prefix="ANMSFX|", window_title=lambda: title, **kw)
    return ensure_out(p, tmp_path, action + tag)


def test_target_mode_places_at_timeline_positions_with_its_own_label_and_leaves_other_tracks_alone(mock, tmp_path):
    m, sid = open_real_project(mock)
    p = target_probe(m, tmp_path, sid, confirm_saved=True)
    p.run_all()
    r = p.results["S30"]
    assert r["status"] == an.PASS, r
    ev = r["evidence"]
    assert ev["placed"] == 2 and ev["refused_overlap"] == 1 and ev["other_tracks_unchanged"] is True
    assert [x["start"] for x in ev["rows"] if x["placed"]] == [3.12, 9.0] and all(abs(x["start_err_frames"]) <= 1 for x in ev["rows"] if x["placed"])
    names = m("(function(){var t=app.project.activeSequence.audioTracks[2],o=[];for(var i=0;i<t.clips.numItems;i++)o.push(t.clips[i].name);return o.join(',')})()")
    assert names == "ANMSFX|t-001,ANMSFX|t-002"


def test_target_mode_refuses_the_wrong_project_or_sequence_and_writes_nothing(mock, tmp_path):
    m, sid = open_real_project(mock)
    w0 = int(m("__writes__"))
    wrong_seq = target_probe(m, tmp_path, "not-the-sequence", confirm_saved=True, tag="a")
    wrong_seq.run_all()
    assert wrong_seq.results["S30"]["status"] == an.NOT_TESTED and "not the target sequence" in wrong_seq.results["S30"]["note"]
    f = tmp_path / "other.json"
    f.write_text(json.dumps(TL_PLAN), encoding="utf-8")
    other = ensure_out(probe(m, tmp_path, cue_plan=f, plan_action="place", target_project=Path("c:/prod/Other.prproj"), sequence_id=sid, label_prefix="ANMSFX|", confirm_saved=True), tmp_path, "b")
    other.run_all()
    assert other.results["S30"]["status"] == an.NOT_TESTED and "not the target project" in other.results["S30"]["note"]
    assert int(m("__writes__")) == w0


def test_target_mode_refuses_unsaved_changes_unreadable_title_and_a_track_that_is_not_empty(mock, tmp_path):
    m, sid = open_real_project(mock)
    w0 = int(m("__writes__"))
    dirty = target_probe(m, tmp_path, sid, title="Adobe Premiere Pro 2025 - c:\\prod\\Real.prproj *", tag="d")
    dirty.run_all()
    assert dirty.results["S30"]["status"] == an.NOT_TESTED and "unsaved" in dirty.results["S30"]["note"]
    unreadable = target_probe(m, tmp_path, sid, tag="u")
    unreadable.run_all()
    assert unreadable.results["S30"]["status"] == an.NOT_TESTED and "window title" in unreadable.results["S30"]["note"]
    busy = target_probe(m, tmp_path, sid, track=1, confirm_saved=True, tag="b")                    # A1 holds the voice
    busy.run_all()
    assert busy.results["S30"]["status"] == an.NOT_TESTED and "already holds other audio" in busy.results["S30"]["note"]
    assert int(m("__writes__")) == w0


def test_target_mode_removes_exactly_its_own_cues(mock, tmp_path):
    m, sid = open_real_project(mock)
    target_probe(m, tmp_path, sid, confirm_saved=True, tag="p").run_all()
    q = target_probe(m, tmp_path, sid, action="remove", tag="r")
    q.run_all()
    assert q.results["S39"]["status"] == an.PASS and q.results["S39"]["evidence"]["cues_left"] == 0 and q.results["S39"]["evidence"]["layout_identical_to_before"] is True



def test_second_placement_may_follow_the_first_without_saving_only_if_nothing_else_changed(mock, tmp_path):
    m, sid = open_real_project(mock)
    dirty = "Adobe Premiere Pro 2025 - c:\\prod\\Real.prproj *"
    first = target_probe(m, tmp_path, sid, confirm_saved=True, tag="p1")
    first.run_all()
    sidecar = Path(str(first.cue_plan) + ".placed.json")
    plan2 = {"cues": [{"cue_id": "u-001", "sfx": "c:/lib/Herd run grass.wav", "start": 20.0, "duration": 3.0, "src_offset": 1.0, "gain_db": 0.0}]}
    f2 = tmp_path / "second.json"
    f2.write_text(json.dumps(plan2), encoding="utf-8")

    def second(track, own):
        p = probe(m, tmp_path, cue_plan=f2, plan_action="place", target_project=Path(REAL), sequence_id=sid, real_track=track - 1, label_prefix="ANMSFX|", window_title=lambda: dirty, own_unsaved=own)
        return ensure_out(p, tmp_path, f"s{track}{bool(own)}")

    refused = second(2, None)
    refused.run_all()
    assert refused.results["S30"]["status"] == an.NOT_TESTED and "unsaved" in refused.results["S30"]["note"]          # without the flag the dirty title is still a refusal
    ok = second(2, sidecar)
    ok.run_all()
    assert ok.results["S30"]["status"] == an.PASS, ok.results["S30"]
    m.human(op="add_clip", track=1, file="c:/x/user_added.mp4", at=50.0)                                              # the person edits something meanwhile
    f2.write_text(json.dumps({"cues": [{**plan2["cues"][0], "cue_id": "u-002", "start": 30.0}]}), encoding="utf-8")
    w0 = int(m("__writes__"))
    changed = second(1, sidecar)
    changed.run_all()
    assert changed.results["S30"]["status"] == an.NOT_TESTED and int(m("__writes__")) == w0
