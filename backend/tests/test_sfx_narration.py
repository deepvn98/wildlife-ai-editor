"""Auto SFX with the narration as context: the labels (validation, storage, status), the mapping onto the live Voice, what the narration changes in the plan and what it never changes."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from narr_helpers import narration
from test_sfx_calls import write_wav

from app.ai.claude_runner import ClaudeResult
from app.build.stages import story
from app.build.store import Paths
from app.sfx import narration as N
from app.sfx.ambience import AmbienceIndex
from app.sfx.library import SfxLibrary
from app.sfx.planner import PlannerConfig, TLClip, plan_sfx

TICKS = N.TICKS_PER_SECOND
BEATS = [
    {"beat_id": "b01", "text": "They raise their voices, sending powerful whoops across the plains.", "source_audio_start_seconds": 0.0, "source_audio_end_seconds": 10.0},
    {"beat_id": "b02", "text": "The wildebeest collapses. No scream, only the muffled sounds.", "source_audio_start_seconds": 12.0, "source_audio_end_seconds": 20.0},
]


def make_project(tmp_path: Path, tags=True, anchors=None, edited=25.0):
    root = tmp_path / "prj"
    paths = Paths(root)
    (root / "parts/seg/analysis").mkdir(parents=True)
    (root / "parts/seg/plans").mkdir(parents=True)
    (root / "parts/seg/analysis/narrative_beats.json").write_text(json.dumps({"order_index": 0, "part_id": "seg", "beats": BEATS}), encoding="utf-8")
    (root / "parts/seg/plans/voice_timeline.json").write_text(json.dumps({"anchors": anchors if anchors is not None else [{"anchor_source_seconds": 10.5, "pause_seconds": 5.0}], "edited_duration_seconds": edited}), encoding="utf-8")
    if tags:
        doc = {"tags_version": N.TAGS_VERSION, "beats_fp": N.beats_fp(BEATS), "part_id": "seg", "beats": [
            {"beat_id": "b01", "species": ["hyena"], "events": [{"event": "VOCALIZATION", "state": "AFFIRMED", "confidence": 0.9, "species": ["hyena"], "quote": "raise their voices"}]},
            {"beat_id": "b02", "species": ["wildebeest"], "events": [{"event": "VOCALIZATION", "state": "NEGATED", "confidence": 0.9, "species": ["wildebeest"], "quote": "No scream"}]}]}
        (root / "parts/seg/analysis/narrative_beats_sfx.json").write_text(json.dumps(doc), encoding="utf-8")
    return paths


def inventory(start=100.0, a=0.0, z=25.0, disabled=False, media="c:/users/x/projects/prj/parts/seg/audio/edited_voice.wav", length=None):
    length = (z - a) if length is None else length
    clip = {"media": media, "start_ticks": int(start * TICKS), "end_ticks": int((start + length) * TICKS), "in_ticks": int(a * TICKS), "out_ticks": int(z * TICKS), "disabled": disabled}
    return {"tracks": [{"index": 0, "clips": [clip]}]}


# ------------------------------------------------------------------ the labels
def test_a_label_must_quote_the_beat_exactly_and_use_known_species():
    good = {"parts": [{"part_id": "seg", "beats": [{"beat_id": "b01", "species": ["hyena"], "events": [{"event": "VOCALIZATION", "state": "AFFIRMED", "confidence": 0.9, "species": ["hyena"], "quote": "raise their voices"}]},
                                                      {"beat_id": "b02", "species": [], "events": []}]}]}
    N.validate(good, "seg", BEATS, [])
    import copy
    for mutate, why in ((lambda d: d["parts"][0]["beats"][0]["events"][0].update(quote="they scream loudly"), "quote"),
                        (lambda d: d["parts"][0]["beats"][0]["events"][0].update(confidence=0.3), "confidence"),
                        (lambda d: d["parts"][0]["beats"][0].update(species=["unicorn"]), "species"),
                        (lambda d: d["parts"][0]["beats"].pop(), "every beat"),
                        (lambda d: d["parts"][0]["beats"][0]["events"][0].update(sentences=[9]), "sentences")):
        bad = copy.deepcopy(good)
        mutate(bad)
        with pytest.raises(ValueError, match=why):
            N.validate(bad, "seg", BEATS, [{"n": 1, "text": "x", "start_seconds": 0.0, "end_seconds": 10.0}])


def test_status_tells_missing_stale_and_present(tmp_path):
    paths = make_project(tmp_path, tags=False)
    assert N.tag_status(paths)["parts"]["seg"]["state"] == "missing" and not N.tag_status(paths)["complete"]
    paths = make_project(tmp_path / "b")
    assert N.tag_status(paths)["parts"]["seg"]["state"] == "present" and N.tag_status(paths)["complete"]
    f = paths.beats("seg")
    d = json.loads(f.read_text(encoding="utf-8"))
    d["beats"][0]["text"] += " Changed."
    f.write_text(json.dumps(d), encoding="utf-8")
    assert N.tag_status(paths)["parts"]["seg"]["state"] == "stale", "a re-run of Step 3 that changes the beats makes the labels stale"


# ------------------------------------------------------------------ the voice on the timeline
def test_beats_are_mapped_through_the_pauses_and_the_live_position_of_the_voice(tmp_path):
    n = N.build(make_project(tmp_path), inventory(start=100.0))
    assert n.status["seg"] == {"tags": "present", "voice": "verified", "why": "", "covered_seconds": pytest.approx(9.98 + 7.98, abs=0.1)}
    assert n.beat_spans[0] == pytest.approx((100.0, 109.98), abs=0.01), "b01: source 0..10"
    assert n.beat_spans[1] == pytest.approx((117.0, 124.98), abs=0.01), "b02: source 12..20 plus the 5 s pause inserted at 10.5"
    moved = N.build(make_project(tmp_path / "m"), inventory(start=130.0))
    assert moved.beat_spans[0][0] == pytest.approx(130.0, abs=0.01), "the voice was moved in Premiere: the mapping follows it"


@pytest.mark.parametrize("audio,why", [
    (None, "could not be read"),
    ({"tracks": []}, "not on the timeline"),
    (inventory(disabled=True), "disabled"),
    (inventory(media="c:/x/other.wav"), "not on the timeline"),
    (inventory(length=20.0), "time-stretched"),
    (inventory(a=2.0, z=25.0), "start of the voice file"),
    (inventory(z=23.0), "length differs"),
])
def test_a_voice_that_cannot_be_verified_gives_vision_only_and_says_why(tmp_path, audio, why):
    n = N.build(make_project(tmp_path), audio)
    assert not n.usable() and n.status["seg"]["voice"] == "unverified" and why in n.status["seg"]["why"]


def test_missing_or_stale_labels_give_vision_only(tmp_path):
    n = N.build(make_project(tmp_path, tags=False), inventory())
    assert not n.usable() and n.status["seg"]["tags"] == "missing"
    paths = make_project(tmp_path / "s")
    d = json.loads(paths.beats("seg").read_text(encoding="utf-8"))
    d["beats"][1]["text"] = "Different words."
    paths.beats("seg").write_text(json.dumps(d), encoding="utf-8")
    assert N.build(paths, inventory()).status["seg"]["tags"] == "stale"


def test_evidence_is_affirmed_negated_absent_or_unknown(tmp_path):
    n = N.build(make_project(tmp_path), inventory(start=100.0))
    ev = lambda a, b, sp="hyena": n.evidence(a, b, ("VOCALIZATION",), sp)  # noqa: E731
    assert ev(102, 108).state == "AFFIRMED" and ev(102, 108).quote == "raise their voices"
    assert ev(102, 108, "lion").state == "ABSENT", "the narration covers the clip but names other animals: it says nothing about a lion"
    assert n.evidence(118, 123, ("VOCALIZATION",), "wildebeest").state == "NEGATED"
    assert ev(110.5, 116.5).state == "UNKNOWN", "the pause between the beats has no narration"
    assert ev(300, 305).state == "UNKNOWN"


# ------------------------------------------------------------------ what the narration changes in the plan (and what it never does)
@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    root = tmp_path_factory.mktemp("Kho sound")
    for rel in ("Sound/Hyena/HYENA_LAUGH_Call.wav", "Sound/Hyena/HyenaSpottedBarksM.wav", "Sound/Hyena/Hyena_Feeding_Sloppy_Eating.wav", "Sound/Lion/Lion eat.wav", "Sound/Lion/Lion fight_1.wav", "Sound/Lion/Lion roar_1.wav",
                "Sound/Lion/Lion snarl_1.aac", "Sound/Cubs/LionCubRoar_NhanA_03.wav", "Sound/Buffalo/buffalo cow4.wav", "Sound/Buffalo/buffalo cow9.wav", "Sound/Wildebeest/Wildebeest call_1.wav",
                "Sound/Wildebeest/Wildebeest call_2.wav", "Sound/Running/Animal run grass_1.wav", "Sound/Ambient/wind grass.wav"):
        write_wav(root / rel)
    return SfxLibrary.scan(root)


def an(species, p=0.9, dur=10.0, nbox=1.0, cub=0.0, items=()):
    return {"animals": True, "species": species, "species_p": p, "group": "GRASS", "surface": "dry grass", "surface_p": 0.9, "contra": 0.0, "event_s": 0.0, "gallop_s": 0.0, "clear_s": 0.0, "items": list(items), "p_run": 0.0,
            "nbox": nbox, "water_score": None, "duration": dur, "cub_score": cub, "foot": "PAW", "snarl_max": 0.0, "snarl_t": None}


def plan(lib, species, narr=None, n=1, length=10.0, **kw):
    clips = [TLClip(f"c{i}", f"{i}.mp4", i * length, (i + 1) * length, 0.0, length) for i in range(n)]
    return plan_sfx(clips, {f"c{i}": an(species, dur=length, **kw) for i in range(n)}, lib, AmbienceIndex.build(lib, None, stats_fn=lambda p: None), PlannerConfig(), seed="t", narration=narr)


def kinds(p):
    return [c["cue_id"].split("-")[0] for c in p["tracks"]["ANIMALS"]]


def test_young_animal_sounds_need_the_narration_the_picture_alone_is_not_trusted(lib):
    affirmed = narration(10.0, [("YOUNG", "AFFIRMED", ["lion"], 0.0, 10.0)])
    absent = narration(10.0, [])                                           # the narration covers the clip and says nothing about young animals
    negated = narration(10.0, [("YOUNG", "NEGATED", ["lion"], 0.0, 10.0)])
    assert "CUB" in kinds(plan(lib, "lion", affirmed, cub=0.4)), "narration and picture agree"
    assert "CUB" not in kinds(plan(lib, "lion", affirmed, cub=0.2)), "the narration alone does not place a sound: the picture score is too low"
    for narr, label in ((absent, "ABSENT"), (negated, "NEGATED"), (None, "UNKNOWN (Vision-only)")):
        p = plan(lib, "lion", narr, cub=0.88)
        assert "CUB" not in kinds(p), f"{label}: a 0.88 score was seen on a clip with no cubs"
    p = plan(lib, "lion", absent, cub=0.88)
    why = [d["why"] for d in p["narration"]["dropped"] if d["rule"] == "young"]
    assert why and "does not mention young animals" in why[0] and "detector" in why[0]
    assert p["narration"]["effects"]["removed"], "the plan says which cues the narration removed compared with the picture alone"


def test_a_call_that_only_rests_on_the_species_being_present_is_dropped_when_the_narration_says_no_sound(lib):
    negated = narration(10.0, [("VOCALIZATION", "NEGATED", ["wildebeest"], 0.0, 10.0)])
    base = plan(lib, "wildebeest", None, n=1)
    assert any(k in kinds(base) for k in ("CALL",)), "the picture alone places a call"
    p = plan(lib, "wildebeest", negated)
    assert "CALL" not in kinds(p) and any("narration says the animals make no sound" in d["why"] for d in p["narration"]["dropped"])


def test_the_narration_relaxes_the_threshold_but_never_replaces_the_picture(lib):
    aff = narration(10.0, [("VOCALIZATION", "AFFIRMED", ["hyena"], 0.0, 10.0)])
    assert "CALL" not in kinds(plan(lib, "hyena", None, p=0.62)), "0.62 is below the 0.7 threshold"
    assert "CALL" in kinds(plan(lib, "hyena", aff, p=0.62)), "affirmed by the narration: 0.1 lower"
    assert "CALL" not in kinds(plan(lib, "hyena", aff, p=0.4)), "still needs the species in the picture"
    nobody = {"animals": False, "species": None, "species_p": 0.0, "group": None, "surface": None, "surface_p": 0.0, "contra": 0.0, "event_s": 0.0, "gallop_s": 0.0, "clear_s": 0.0, "items": [], "p_run": 0.0, "nbox": 0.0,
              "water_score": None, "duration": 10.0, "cub_score": None, "foot": None, "snarl_max": 0.0, "snarl_t": None}
    clips = [TLClip("c0", "0.mp4", 0.0, 10.0, 0.0, 10.0)]
    p = plan_sfx(clips, {"c0": nobody}, lib, AmbienceIndex.build(lib, None, stats_fn=lambda q: None), PlannerConfig(), seed="t", narration=aff)
    assert not p["tracks"]["ANIMALS"], "the narration says the hyenas call, but nothing is in the picture: no sound"


def test_a_herd_the_narration_names_gets_a_denser_crowd_even_when_the_picture_counts_few(lib):
    aff = narration(10.0, [("HERD", "AFFIRMED", ["wildebeest"], 0.0, 10.0)])
    few = plan(lib, "wildebeest", aff, nbox=2.0, length=14.0)
    assert kinds(few).count("HERD") >= 3, "two animals in the picture are enough when the narration speaks of a herd"
    crowd = plan(lib, "wildebeest", None, nbox=6.0, length=14.0)
    denser = plan(lib, "wildebeest", narration(14.0, [("HERD", "AFFIRMED", ["wildebeest"], 0.0, 14.0)]), nbox=6.0, length=14.0)
    assert kinds(denser).count("HERD") >= kinds(crowd).count("HERD")
    assert all(-15.0 <= c["gain_db"] <= -10.0 for c in few["tracks"]["ANIMALS"]), "the volume rules are unchanged"


def test_a_growl_with_direct_visual_evidence_is_kept_even_if_the_narration_says_no_sound(lib):
    neg = narration(10.0, [("VOCALIZATION", "NEGATED", ["lion"], 0.0, 10.0)])
    p = plan(lib, "lion", neg, items=[{"type": "snarl", "window": [2.0, 3.5], "tier": "REVIEW", "p": 0.7}])
    snarls = [c for c in p["tracks"]["ANIMALS"] if c["cue_id"].startswith("SNARL")]
    assert snarls and "kept because the open mouth is seen" in snarls[0]["note"] and snarls[0]["narration"]["state"] == "NEGATED"


def test_feeding_and_contact_are_candidates_never_cues(lib):
    n = narration(10.0, [("FEEDING", "AFFIRMED", ["lion"], 0.0, 10.0), ("CONTACT", "AFFIRMED", ["lion"], 0.0, 10.0)])
    p = plan(lib, "lion", n)
    assert not [c for c in p["tracks"]["ANIMALS"] if "eat" in c["sfx"].lower() or "fight" in c["sfx"].lower()], "the narration alone never places an eating or fighting sound"
    cands = {c["event"]: c for c in p["narration"]["candidates"]}
    assert set(cands) == {"FEEDING", "CONTACT"} and "Lion eat.wav" in cands["FEEDING"]["suggested_sfx"][0] and "not placed" in cands["FEEDING"]["why"]


def test_where_there_is_no_verified_narration_the_picture_decides_as_before(lib):
    half = narration(20.0, [("VOCALIZATION", "NEGATED", ["wildebeest"], 0.0, 10.0)], covered=[(0.0, 10.0)])
    p = plan(lib, "wildebeest", half, n=2)
    calls = [c for c in p["tracks"]["ANIMALS"] if c["cue_id"].startswith("CALL")]
    assert calls and all(c["start"] >= 10.0 for c in calls), "the first clip is silenced by the narration; the second has no narration and keeps its call"
    assert plan(lib, "wildebeest", None, n=2)["narration"]["used"] is False


# ------------------------------------------------------------------ the labelling step: a file of its own, never Step 3's fingerprints
class TagRunner:
    def __init__(self, fail_part=None):
        self.calls, self.fail_part = [], fail_part

    def config(self, stage=None):
        return "m", "medium"

    def call(self, *, stage, prompt, schema, validate=None, log_dir=None, timeout=420.0, **_):
        part = json.loads(prompt.split("```json\n")[1].split("\n```")[0])["parts"][0]["part_id"]
        self.calls.append(part)
        if part == self.fail_part:
            raise RuntimeError("claude_timeout")
        data = {"parts": [{"part_id": part, "beats": [{"beat_id": b["beat_id"], "species": [], "events": []} for b in BEATS]}]}
        validate(data)
        return ClaudeResult(data=data, model="m", effort="medium", elapsed_ms=1, cost_usd=0.01, attempts=1)


def svc_for(tmp_path, runner, parts=("seg",)):
    paths = Paths(tmp_path / "prj")
    for p in parts:
        (paths.root / f"parts/{p}/analysis").mkdir(parents=True, exist_ok=True)
        (paths.root / f"parts/{p}/analysis/narrative_beats.json").write_text(json.dumps({"order_index": parts.index(p), "part_id": p, "beats": BEATS}), encoding="utf-8")
    paths.ai_calls.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(runner=runner, paths=lambda pid: paths, projects=None), paths


def test_labelling_writes_its_own_file_and_leaves_the_beats_untouched(tmp_path, monkeypatch):
    runner = TagRunner()
    svc, paths = svc_for(tmp_path, runner)
    monkeypatch.setattr("app.build.stages.common.parts", lambda s, pid: [SimpleNamespace(part_id="seg", name="Part 1", index=0)])
    before = paths.beats("seg").read_bytes()
    out = story.tag_sfx_beats(svc, "p")
    assert out["labelled"] == 1 and (paths.part("seg") / "analysis/narrative_beats_sfx.json").is_file()
    assert paths.beats("seg").read_bytes() == before, "narrative_beats.json is byte-identical"
    assert N.tag_status(paths)["complete"]
    story.tag_sfx_beats(svc, "p")
    assert runner.calls == ["seg"], "labels that are already current are not asked for again"


def test_one_failed_part_keeps_the_labels_of_the_others(tmp_path, monkeypatch):
    runner = TagRunner(fail_part="b")
    svc, paths = svc_for(tmp_path, runner, parts=("a", "b"))
    monkeypatch.setattr("app.build.stages.common.parts", lambda s, pid: [SimpleNamespace(part_id=p, name=p, index=i) for i, p in enumerate(("a", "b"))])
    with pytest.raises(RuntimeError):
        story.tag_sfx_beats(svc, "p")
    assert N.tag_status(paths)["parts"]["a"]["state"] == "present" and N.tag_status(paths)["parts"]["b"]["state"] == "missing"
    runner.fail_part, runner.calls = None, []
    story.tag_sfx_beats(svc, "p")
    assert runner.calls == ["b"], "only the failed part is asked again"


def test_step_3_fingerprint_inputs_are_unchanged():
    assert story.PROMPT_VERSION == "story-2", "changing it would make Step 3 and every later step outdated"


def test_step_3_stays_done_when_labelling_fails(tmp_path, monkeypatch):
    svc, _ = svc_for(tmp_path, TagRunner(fail_part="seg"))
    monkeypatch.setattr("app.build.stages.common.parts", lambda s, pid: [SimpleNamespace(part_id="seg", name="Part 1", index=0)])
    out = story.tag_sfx_beats_safely(svc, "p")
    assert out["labelled"] == 0 and out["error"], "the failure is reported in the step summary, the step itself is not failed"
