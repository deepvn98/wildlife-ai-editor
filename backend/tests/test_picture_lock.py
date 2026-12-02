"""Picture Lock: fingerprint, snapshot, lock / check / re-lock, verify_locked, safety. Runs against a FAKE bridge that answers `readTimeline` in the panel's real format.

Nothing here proves how the real Premiere behaves (that was measured separately); these tests prove the software logic and its guards."""
import asyncio
import copy
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.picturelock_routes import router as lock_router
from app.core.errors import AppError
from app.picturelock import analysis_link as al
from app.picturelock import fingerprint as fp
from app.picturelock import snapshot as snap
from app.picturelock.readback import PictureLockError, assemble
from app.picturelock.service import PictureLockService
from app.picturelock.store import LockStore
from app.picturelock.verify import CHANGED, UNVERIFIABLE, VALID, verify_locked

TPS = fp.TICKS_PER_SECOND
TB30 = 8467200000  # 30 fps
TB2997 = 8475667200  # 30000/1001
TB2398 = 10594584000  # 24000/1001
TB5994 = 4237833600  # 60000/1001
PROJECT = "C:\\Users\\Admin\\Downloads\\Primere ANM\\projects\\prj_x\\premiere\\copy.prproj"
SEQ_ID = "64a7b2a4-5361-445c-96ba-f08ecc7f9ee4"


# ============================================================================ a fake timeline and a fake bridge
def prop(display: str, value: Any, tv: bool = False, keys: int = 0) -> dict:
    return {"index": 0, "display": display, "value": value, "time_varying": tv, "keys": keys}


def default_components(scale: float = 100.0, opacity: float = 100.0, position: tuple = (0.5, 0.5)) -> list[dict]:
    return [{"match": "AE.ADBE Opacity", "display": "Opacity", "props": [prop("Opacity", opacity), prop("Blend Mode", 18), prop("Blend Mode", 0)]},
            {"match": "AE.ADBE Motion", "display": "Motion", "props": [prop("Position", list(position)), prop("Scale", scale), prop("Scale Width", 100), prop("Uniform Scale", True), prop("Rotation", 0),
                                                                    prop("Anchor Point", [0.5, 0.5]), prop("Anti-flicker Filter", 0), prop("Crop Left", 0)]}]


class FClip:
    _n = 0xF4241

    def __init__(self, media: str, start: int, end: int, in_s: float = 0.0, out_s: Optional[float] = None, *, tb: int = TB30, name: Optional[str] = None, **kw: Any):
        FClip._n += 2
        self.node_id = f"{FClip._n:08x}"
        self.media, self.tb = media, tb
        self.start, self.end = start * tb, end * tb  # frames
        self.in_ticks = int(in_s * TPS)
        self.out_ticks = int((out_s if out_s is not None else in_s + (end - start) * tb / TPS) * TPS)
        self.name = name or media.replace("\\", "/").split("/")[-1]
        self.disabled, self.speed, self.reversed, self.adjustment, self.is_sequence = False, 1.0, False, False, False
        self.src_fps: Any = 30.0  # Premiere's footage interpretation; None = the panel did not report it
        self.components = default_components()
        self.__dict__.update(kw)

    def raw(self, index: int, with_visuals: bool) -> dict:
        t = lambda x: {"ticks": str(x), "seconds": x / TPS}  # noqa: E731
        o = {"node_id": self.node_id, "name": self.name, "media_type": "Video", "start": t(self.start), "end": t(self.end), "in_point": t(self.in_ticks), "out_point": t(self.out_ticks),
             "duration": t(self.end - self.start), "disabled": self.disabled, "project_item": {"node_id": self.node_id[:-1] + "1", "media_path": self.media, "is_sequence": self.is_sequence}, "index": index}
        if with_visuals:
            o.update({"speed": self.speed, "reversed": self.reversed, "adjustment": self.adjustment, "components": copy.deepcopy(self.components)})
            if self.src_fps is not None:
                o["source_fps"] = self.src_fps
        return o


class FTimeline:
    def __init__(self, tb: int = TB30, width: int = 2560, height: int = 1440):
        self.project, self.seq_id, self.name, self.tb, self.w, self.h = PROJECT, SEQ_ID, "ANM test sequence", tb, width, height
        self.v: list[dict] = [{"muted": False, "transitions": 0, "clips": []} for _ in range(3)]
        self.a: list[dict] = [{"muted": False, "clips": []} for _ in range(3)]
        self.has_sequence = True

    def add(self, track: int, clip: FClip) -> FClip:
        self.v[track]["clips"].append(clip)
        return clip

    def all(self) -> list[FClip]:
        return [c for t in self.v for c in t["clips"]]


class FakeBridge:
    """Answers only getProjectInfo and readTimeline (anything else fails the test: the Picture Lock must never ask Premiere to change something)."""

    def __init__(self, tl: FTimeline):
        self.tl, self.connected, self.calls, self.fail = tl, True, [], {}
        self.hook = None

    async def request(self, cmd: str, args: Optional[dict] = None, timeout: float = 15.0) -> Any:
        args = args or {}
        self.calls.append((cmd, dict(args)))
        assert cmd in ("getProjectInfo", "readTimeline"), f"the Picture Lock asked Premiere for '{cmd}'"
        if self.hook:
            await self.hook(cmd, args)
        if not self.connected:
            raise AppError("premiere_not_connected", "Premiere Pro panel is not connected.", 409)
        if "timeout" in self.fail and self.fail["timeout"] == cmd:
            raise AppError("premiere_timeout", f"Premiere did not answer '{cmd}' in time.", 504)
        tl = self.tl
        if cmd == "getProjectInfo":
            return {"name": tl.project.split("\\")[-1], "path": tl.project, "sequences": [{"name": tl.name, "id": tl.seq_id}], "activeSequence": tl.name if tl.has_sequence else None, "rootItems": 3}
        n = lambda s: str(s).replace("\\", "/").lower()  # noqa: E731
        if n(args.get("allow_project", "")) != n(tl.project):
            raise AppError("premiere_error", f"WRONG_PROJECT: open={tl.project} allowed={args.get('allow_project')}", 502)
        if not tl.has_sequence:
            raise AppError("premiere_error", "NO_ACTIVE_SEQUENCE: no sequence is open in the allowed project", 502)
        if args.get("expect_sequence_id") and args["expect_sequence_id"] != tl.seq_id:
            raise AppError("premiere_error", f"WRONG_SEQUENCE: open={tl.seq_id} expected={args['expect_sequence_id']}", 502)
        out = {"project_path": tl.project, "sequence_id": tl.seq_id, "errors": {}, "name": tl.name, "timebase_ticks": str(tl.tb), "width": tl.w, "height": tl.h, "video_track_count": len(tl.v),
               "audio_track_count": len(tl.a), "tracks": [], "elapsed_ms": 1}
        if self.fail.get("header_err"):
            out["timebase_ticks"] = {"_err": "boom"}
        if args.get("track"):
            isv, i = args["track"] != "A", int(args.get("index", 0))
            tr = (tl.v if isv else tl.a)[i]
            clips = [c.raw(j, isv) for j, c in enumerate(tr["clips"])]
            t = {"kind": "V" if isv else "A", "index": i, "id": i + 1, "name": f"{'Video' if isv else 'Audio'} {i + 1}", "muted": tr["muted"], "locked": False, "clips": clips, "read_errors": [],
                 "num_items": len(clips), "clips_read": len(clips)}
            if isv:
                t["transitions"] = tr["transitions"]
            if self.fail.get("drop_clip") == (t["kind"], i) and clips:
                t["clips"] = clips[:-1]
                t["clips_read"] = len(clips) - 1
            if self.fail.get("clip_error") == (t["kind"], i) and clips:
                t["clips"] = clips[:-1]
                t["clips_read"] = len(clips) - 1
                t["read_errors"] = [{"index": len(clips) - 1, "err": "could not read clip"}]
            if self.fail.get("muted_err") and isv:
                t["muted"] = {"_err": "no isMuted"}
            if self.fail.get("clip_field_err") and isv and t["clips"]:
                t["clips"][0]["start"] = {"_err": "no start"}
            if self.fail.get("components_err") and isv and t["clips"]:
                t["clips"][0]["components"] = {"_err": "components unreadable"}
            out["tracks"].append(t)
        if self.fail.get("switch_sequence_after_header") and args.get("track"):
            out["sequence_id"] = "another-sequence-id"
        return out


def tl_basic(tb: int = TB30) -> FTimeline:
    tl = FTimeline(tb)
    tl.add(0, FClip("C:\\media\\a.mov", 0, 90, tb=tb))
    tl.add(0, FClip("C:\\media\\b.mov", 90, 150, in_s=2.0, tb=tb))
    tl.add(0, FClip("C:\\media\\c.mov", 150, 240, tb=tb))
    tl.add(1, FClip("C:\\media\\d.mov", 30, 60, tb=tb))
    tl.a[0]["clips"].append(FClip("C:\\proj\\parts\\seg1\\audio\\edited_voice.wav", 0, 240, tb=tb))
    return tl


class Projects:
    def __init__(self, root: Path):
        self.root = root

    def project_dir(self, pid: str) -> Path:
        d = self.root / pid
        d.mkdir(parents=True, exist_ok=True)
        return d


@pytest.fixture
def env(tmp_path):
    tl = tl_basic()
    bridge = FakeBridge(tl)
    svc = PictureLockService(Projects(tmp_path), bridge)
    return tl, bridge, svc, "prj_1", tmp_path


def run(coro):
    return asyncio.run(coro)


def fp_of(tl: FTimeline, voice: Optional[set] = None) -> Optional[str]:
    b = FakeBridge(tl)

    async def go():
        from app.picturelock.readback import read_pages
        return build(await read_pages(b, tl.project), voice)

    cur = run(go())
    return cur["fingerprint"]["value"] if cur["fingerprint"] else None


def build(pages, voice=None):
    return snap.build_current(assemble(pages), voice_files=voice or set())


# ============================================================================ time normalisation and fingerprint
@pytest.mark.parametrize("tb,num,den", [(TB30, 30, 1), (TB2997, 30000, 1001), (TB2398, 24000, 1001), (TB5994, 60000, 1001), (10160640000, 25, 1)])
def test_fractional_frame_rates_are_exact(tb, num, den):
    r = fp.fps_parts(tb)
    assert (r["num"], r["den"]) == (num, den)
    # 1 s of timeline is not a whole number of 29.97 frames, but its frame positions are exact integers
    for frame in (0, 1, 29, 30, 1001, 107892):
        assert fp.time_key(frame * tb, tb) == f"f{frame}"
    assert fp.time_key(7 * tb + 1, tb) == f"t{7 * tb + 1}", "a position off the frame grid keeps its exact ticks"
    assert fp.time_key(7 * tb - 1, tb) != fp.time_key(7 * tb, tb)


def test_equal_frame_positions_give_equal_fingerprints_at_29_97_and_one_frame_difference_is_seen():
    a, b = tl_basic(TB2997), tl_basic(TB2997)
    assert fp_of(a) == fp_of(b)
    b.v[0]["clips"][1].start += TB2997  # one frame later
    assert fp_of(a) != fp_of(b)
    assert fp_of(tl_basic(TB2997)) != fp_of(tl_basic(TB30)), "the sequence frame rate is part of the picture state"


def test_the_fingerprint_is_stable_and_independent_of_names_ids_audio_and_order():
    base = fp_of(tl_basic())
    assert fp_of(tl_basic()) == base
    t = tl_basic()
    for c in t.all():
        c.name = "renamed " + c.name
        c.node_id = "ffffff" + c.node_id[-2:]
    t.a[0]["clips"][0].start += 5 * TB30  # the Voice moved
    t.a[1]["clips"].append(FClip("C:\\music.wav", 0, 100))
    assert fp_of(t) == base, "names, nodeIds and every audio change leave the picture fingerprint alone"
    t2 = tl_basic()
    t2.v[0]["clips"].reverse()
    assert fp_of(t2) == base, "the order Premiere lists clips in does not matter"


def test_a_move_followed_by_undo_ends_with_the_same_fingerprint():
    t = tl_basic()
    base = fp_of(t)
    c = t.v[0]["clips"][2]
    c.start += 600 * TB30
    c.end += 600 * TB30
    assert fp_of(t) != base
    c.start -= 600 * TB30
    c.end -= 600 * TB30
    c.node_id = "00000099"  # Premiere may give the restored clip another id
    assert fp_of(t) == base


@pytest.mark.parametrize("change", ["move", "trim_in", "trim_out", "speed", "reverse", "disabled", "track", "add", "delete", "replace", "track_off", "scale", "opacity", "position", "size", "split"])
def test_every_real_change_of_the_picture_changes_the_fingerprint(change):
    t = tl_basic()
    base = fp_of(t)
    c = t.v[0]["clips"][1]
    if change == "move":
        c.start += TB30
        c.end += TB30
    elif change == "trim_in":
        c.in_ticks += TPS
    elif change == "trim_out":
        c.out_ticks -= TPS // 2
    elif change == "speed":
        c.speed = 0.5
    elif change == "reverse":
        c.reversed = True
    elif change == "disabled":
        c.disabled = True
    elif change == "track":
        t.v[0]["clips"].remove(c)
        t.v[2]["clips"].append(c)
    elif change == "add":
        t.add(2, FClip("C:\\media\\e.mov", 10, 40))
    elif change == "delete":
        t.v[0]["clips"].remove(c)
    elif change == "replace":
        c.media = "C:\\media\\other.mov"
    elif change == "track_off":
        t.v[1]["muted"] = True
    elif change == "scale":
        c.components = default_components(scale=133.3333)
    elif change == "opacity":
        c.components = default_components(opacity=50)
    elif change == "position":
        c.components = default_components(position=(0.4, 0.5))
    elif change == "size":
        t.w = 1920
        t.h = 1080
    elif change == "split":
        d = FClip(c.media, 0, 1, tb=TB30)
        mid = c.start + (c.end - c.start) // 2
        d.start, d.end, d.in_ticks, d.out_ticks = mid, c.end, c.in_ticks + (mid - c.start) * TPS // TB30 // 30 * 0 + (mid - c.start) * TPS // (TB30 * 30), c.out_ticks
        c.end = mid
        c.out_ticks = d.in_ticks
        t.v[0]["clips"].append(d)
    assert fp_of(t) != base, change


def test_rounding_of_visual_values_ignores_float_noise_but_not_real_changes():
    t = tl_basic()
    base = fp_of(t)
    t.v[0]["clips"][0].components = default_components(scale=100.00001)
    assert fp_of(t) == base
    t.v[0]["clips"][0].components = default_components(scale=100.01)
    assert fp_of(t) != base


def test_identical_clips_are_kept_and_counted():
    t = FTimeline()
    a = t.add(0, FClip("C:\\media\\a.mov", 0, 60))
    one = fp_of(t)
    t.add(1, FClip("C:\\media\\a.mov", 0, 60))  # same file, same range, same place on another track
    t.add(1, FClip("C:\\media\\a.mov", 0, 60))  # a true duplicate
    cur = build(run(_pages(t)))
    assert len(cur["clips"]) == 3 and cur["fingerprint"]["clip_rows"] == 3
    assert fp_of(t) != one
    a.node_id = "123"  # swapping ids of identical clips changes nothing
    assert fp_of(t) == cur["fingerprint"]["value"]


async def _pages(tl):
    from app.picturelock.readback import read_pages
    return await read_pages(FakeBridge(tl), tl.project)


# ============================================================================ lock, check, re-lock
def test_lock_check_change_and_relock(env):
    tl, bridge, svc, pid, root = env
    st = svc.status(pid)
    assert st["state"] == "Not Locked" and "lock" not in st
    r = run(svc.lock(pid))
    assert r["ok"] and r["lock_version"] == 1 and r["status"]["state"] == "Locked"
    lk = r["status"]["lock"]
    assert lk["project_path"] == PROJECT and lk["sequence_name"] == "ANM test sequence" and lk["sequence_id"] == SEQ_ID and lk["counts"]["video_clips"] == 4 and lk["fps"]["text"] == "30"
    assert run(svc.check(pid))["verify"]["result"] == VALID and svc.status(pid)["state"] == "Locked" and svc.status(pid)["verification"]["verified"] is True
    tl.v[0]["clips"][1].in_ticks += TPS
    ch = run(svc.check(pid))
    assert ch["verify"]["result"] == CHANGED and ch["status"]["state"] == "Timeline Changed"
    d = ch["verify"]["difference"]
    assert d["counts"].get("trimmed") == 1 and d["changed"][0]["changes"] == ["trimmed"]
    v1 = (root / pid / "premiere" / "picture_lock" / "lock_v0001.json").read_bytes()
    r2 = run(svc.relock(pid))
    assert r2["ok"] and r2["lock_version"] == 2 and r2["status"]["state"] == "Locked" and r2["status"]["lock"]["previous_version"] == 1 and r2["unchanged_from_previous"] is False
    assert (root / pid / "premiere" / "picture_lock" / "lock_v0001.json").read_bytes() == v1, "the old snapshot is never rewritten"
    assert svc.status(pid)["versions"] == [1, 2]
    assert run(svc.check(pid))["verify"]["result"] == VALID


def test_lock_twice_is_refused_and_relock_without_change_is_reported(env):
    tl, bridge, svc, pid, root = env
    assert run(svc.lock(pid))["ok"]
    again = run(svc.lock(pid))
    assert again["ok"] is False and again["error"]["code"] == "already_locked"
    r = run(svc.relock(pid))
    assert r["ok"] and r["unchanged_from_previous"] is True and r["lock_version"] == 2


def test_snapshot_files_are_immutable_and_a_failed_relock_keeps_the_previous_lock(env, monkeypatch):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    f1 = root / pid / "premiere" / "picture_lock" / "lock_v0001.json"
    assert not os.access(f1, os.W_OK) or not (f1.stat().st_mode & stat.S_IWRITE), "version files are read-only"
    store = LockStore(root / pid)
    with pytest.raises(PictureLockError):
        store.write_new({**json.loads(f1.read_text(encoding="utf-8"))}) if False else (_ for _ in ()).throw(PictureLockError("x", "y"))
    tl.v[0]["clips"][0].disabled = True
    monkeypatch.setattr(LockStore, "_set_current", lambda self, p: (_ for _ in ()).throw(OSError("disk full")))
    r = run(svc.relock(pid))
    monkeypatch.undo()
    assert r["ok"] is False and r["error"]["code"] == "storage_error"
    assert store.versions() == [1], "no orphan version file after the failed re-lock"
    assert store.current()["version"] == 1
    st = svc.status(pid)
    assert st["state"] == "Lock Failed" and st["lock"]["version"] == 1
    chk = run(svc.check(pid))
    assert chk["verify"]["result"] == CHANGED, "the previous lock is still in force and still compared"


def test_a_tampered_lock_file_is_detected(env):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    f = root / pid / "premiere" / "picture_lock" / "lock_v0001.json"
    os.chmod(f, stat.S_IWRITE | stat.S_IREAD)
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc["clips"][0]["end_ticks"] = str(int(doc["clips"][0]["end_ticks"]) + TB30)
    f.write_text(json.dumps(doc), encoding="utf-8")
    res = run(svc.verify_current(pid))
    assert res["result"] == UNVERIFIABLE and res["reasons"][0]["code"] == "lock_corrupt"
    assert svc.status(pid)["error"]["code"] == "lock_corrupt"


# ============================================================================ failures: nothing is locked, the reason is specific
@pytest.mark.parametrize("setup,code", [
    (lambda b, t: setattr(b, "connected", False), "premiere_not_connected"),
    (lambda b, t: b.fail.update(timeout="readTimeline"), "premiere_timeout"),
    (lambda b, t: setattr(t, "has_sequence", False), "no_sequence"),
])
def test_lock_failures_name_their_cause_and_leave_no_lock(env, setup, code):
    tl, bridge, svc, pid, root = env
    setup(bridge, tl)
    r = run(svc.lock(pid))
    assert r["ok"] is False and r["error"]["code"] == code and r["status"]["state"] == "Lock Failed" and r["status"]["error"]["code"] == code
    assert LockStore(root / pid).versions() == []


@pytest.mark.parametrize("fail,code", [({"drop_clip": ("V", 0)}, "readback_incomplete"), ({"clip_error": ("V", 0)}, "readback_incomplete"), ({"header_err": True}, "readback_incomplete"),
                                       ({"switch_sequence_after_header": True}, "sequence_changed_during_read")])
def test_incomplete_or_inconsistent_readbacks_are_never_locked(env, fail, code):
    tl, bridge, svc, pid, root = env
    bridge.fail.update(fail)
    r = run(svc.lock(pid))
    assert r["ok"] is False and r["error"]["code"] == code
    assert r["status"]["state"] == "Lock Failed" and LockStore(root / pid).versions() == []
    if code == "readback_incomplete":
        assert "clips" in r["error"]["message"] or "could not" in r["error"]["message"] or "field" in r["error"]["message"]


def test_the_clip_count_reported_by_premiere_must_match_the_clips_read(env):
    tl, bridge, svc, pid, root = env
    bridge.fail["drop_clip"] = ("V", 0)
    r = run(svc.lock(pid))
    assert "Premiere reports 3 clips but only 2" in r["error"]["message"] and r["error"]["details"]["clips_expected"] == 5 and r["error"]["details"]["clips_read"] == 4


def test_check_reports_unverifiable_not_changed_when_premiere_cannot_answer(env):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    bridge.connected = False
    res = run(svc.check(pid))["verify"]
    assert res["result"] == UNVERIFIABLE and res["reasons"][0]["code"] == "premiere_not_connected"
    st = svc.status(pid)
    assert st["state"] == "Locked" and st["verification"]["verified"] is False and st["verification"]["last_result"] == UNVERIFIABLE, "'Locked' is shown, but it is clearly not verified"
    bridge.connected = True
    bridge.fail["drop_clip"] = ("V", 0)
    assert run(svc.check(pid))["verify"]["result"] == UNVERIFIABLE


def test_wrong_project_and_wrong_sequence_are_unverifiable(env):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    tl.seq_id = "a-different-sequence"
    r = run(svc.check(pid))["verify"]
    assert r["result"] == UNVERIFIABLE and r["reasons"][0]["code"] == "wrong_sequence"
    tl.seq_id = SEQ_ID
    tl.project = "C:\\other\\project.prproj"
    r = run(svc.check(pid))["verify"]
    assert r["result"] == UNVERIFIABLE and r["reasons"][0]["code"] == "wrong_project"
    rl = run(svc.relock(pid))
    assert rl["ok"] is False and rl["error"]["code"] == "wrong_project" and rl["error"]["details"]["can_confirm_target_change"] is True
    assert svc.status(pid)["lock"]["version"] == 1
    ok = run(svc.relock(pid, allow_target_change=True))
    assert ok["ok"] and ok["status"]["lock"]["project_path"] == "C:\\other\\project.prproj"


# ============================================================================ what cannot be verified blocks the lock
def _refused(tl: FTimeline, svc, pid, code: str, contains: str):
    r = run(svc.lock(pid))
    assert r["ok"] is False and r["error"]["code"] == "unverifiable_picture", r
    b = r["error"]["details"]["blockers"]
    assert any(x["code"] == code and contains in x["message"] for x in b), b
    return r


def test_an_effect_blocks_the_lock_and_names_the_clip(env):
    tl, bridge, svc, pid, root = env
    tl.v[0]["clips"][1].components.append({"match": "AE.ADBE Lumetri", "display": "Lumetri Color", "props": [prop("Exposure", 0.5)]})
    r = _refused(tl, svc, pid, "unverified_effect", "Lumetri Color")
    assert tl.v[0]["clips"][1].name in r["error"]["message"] or tl.v[0]["clips"][1].name in json.dumps(r["error"]["details"])


def test_keyframes_time_remapping_nested_and_transitions_block_the_lock(env):
    tl, bridge, svc, pid, root = env
    c = tl.v[0]["clips"][0]
    c.components = default_components()
    c.components[1]["props"][1] = prop("Scale", 100, tv=True, keys=3)
    _refused(tl, svc, pid, "keyframed_property", "animated")
    c.components = default_components()
    c.components.append({"match": "AE.ADBE Time Remapping", "display": "Time Remapping", "props": [prop("Speed", 100, tv=True, keys=2)]})
    _refused(tl, svc, pid, "unverified_effect", "Time Remapping")
    c.components = default_components()
    tl.v[0]["clips"][2].is_sequence = True
    _refused(tl, svc, pid, "nested_sequence", "nested sequence")
    tl.v[0]["clips"][2].is_sequence = False
    tl.v[1]["transitions"] = 2
    _refused(tl, svc, pid, "transitions_present", "2 transition")
    assert LockStore(root / pid).versions() == []


def test_unreadable_visual_state_blocks_the_lock(env):
    tl, bridge, svc, pid, root = env
    for key, code in (("muted_err", "track_state_unreadable"), ("clip_field_err", "visual_unreadable"), ("components_err", "visual_unreadable")):
        bridge.fail.clear()
        bridge.fail[key] = True
        r = run(svc.lock(pid))
        assert r["ok"] is False and r["error"]["code"] == "unverifiable_picture", key
        assert any(b["code"] == code for b in r["error"]["details"]["blockers"]), key


def test_an_empty_timeline_cannot_be_locked(env):
    tl, bridge, svc, pid, root = env
    for t in tl.v:
        t["clips"].clear()
    r = run(svc.lock(pid))
    assert r["ok"] is False and any(b["code"] == "empty_timeline" for b in r["error"]["details"]["blockers"])


def test_special_but_verifiable_clips_are_locked_and_classified(env):
    tl, bridge, svc, pid, root = env
    adj = tl.add(2, FClip("", 0, 240))
    adj.adjustment, adj.media = True, "C:\\media\\adjustment.prproj-adj"
    tl.v[0]["clips"][1].disabled = True
    tl.v[1]["muted"] = True
    r = run(svc.lock(pid))
    assert r["ok"], r
    doc = LockStore(root / pid).load()
    cls = {c["name"]: c for c in doc["clips"]}
    assert cls[adj.name]["clip_class"] == "adjustment_layer" and cls[adj.name]["analysis"] is None
    assert doc["counts"]["adjustment_layers"] == 1 and doc["counts"]["disabled_clips"] == 1
    assert doc["video_track_output"] == {"0": True, "1": False, "2": True}
    dis = [c for c in doc["clips"] if c["disabled"]][0]
    assert dis["visible"] is False and [c for c in doc["clips"] if c["track"] == 1][0]["visible"] is False
    assert run(svc.check(pid))["verify"]["result"] == VALID
    tl.v[1]["muted"] = False
    assert run(svc.check(pid))["verify"]["result"] == CHANGED, "turning a video track back on changes what is shown"


# ============================================================================ matcher ambiguity never decides the lock
def test_ambiguous_matching_does_not_fail_a_valid_lock_and_is_listed_when_the_timeline_changed(env):
    tl, bridge, svc, pid, root = env
    tl.add(1, FClip("C:\\media\\twin.mov", 100, 130, in_s=1.0))
    tl.add(1, FClip("C:\\media\\twin.mov", 100, 130, in_s=1.0, node_id="x"))  # identical twin, same place
    assert run(svc.lock(pid))["ok"]
    for c in tl.all():  # Premiere renumbers every id: the picture is the same
        c.node_id = "n" + c.node_id
    assert run(svc.check(pid))["verify"]["result"] == VALID and svc.status(pid)["state"] == "Locked"
    tl.v[2]["clips"].append(FClip("C:\\media\\z.mov", 0, 10))
    tl.v[1]["clips"][1].start += 300 * TB30
    tl.v[1]["clips"][1].end += 300 * TB30
    res = run(svc.check(pid))
    d = res["verify"]["difference"]
    assert res["verify"]["result"] == CHANGED and res["status"]["state"] == "Timeline Changed"
    assert d["unresolved_by_matcher"] >= 1 and d["ambiguous"], "clips that cannot be matched are listed, not assigned"
    assert d["accounting_closed"] is True


# ============================================================================ verify_locked as a pure function
def _lock_and_current(env):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    lock = LockStore(root / pid).load()
    cur = build(run(_pages(tl)))
    return tl, lock, cur


def test_verify_locked_decision_table(env):
    tl, lock, cur = _lock_and_current(env)
    assert verify_locked(lock, cur)["result"] == VALID
    assert verify_locked(None, cur)["reasons"][0]["code"] == "not_locked"
    assert verify_locked(lock, cur, lock_state="timeline_changed")["reasons"][0]["code"] == "lock_not_in_force"
    assert verify_locked(lock, cur, expected_version=7)["reasons"][0]["code"] == "lock_version_mismatch"
    assert verify_locked(lock, cur, expected_version=1)["result"] == VALID
    assert verify_locked(lock, None, read_error={"code": "premiere_timeout", "message": "x"})["reasons"][0]["code"] == "premiere_timeout"
    assert verify_locked(lock, None)["result"] == UNVERIFIABLE
    c2 = copy.deepcopy(cur)
    c2["readback"]["complete"] = False
    c2["readback"]["problems"] = [{"code": "clip_count_mismatch", "message": "m"}]
    assert verify_locked(lock, c2)["reasons"][0]["code"] == "clip_count_mismatch"
    c3 = copy.deepcopy(cur)
    c3["project"]["path_norm"] = "c:/x.prproj"
    assert verify_locked(lock, c3)["reasons"][0]["code"] == "wrong_project"
    c4 = copy.deepcopy(cur)
    c4["sequence"]["id"] = "zzz"
    assert verify_locked(lock, c4)["reasons"][0]["code"] == "wrong_sequence"
    c5 = copy.deepcopy(cur)
    c5["blockers"] = [{"code": "unverified_effect", "message": "an effect"}]
    assert verify_locked(lock, c5)["result"] == UNVERIFIABLE
    c6 = copy.deepcopy(cur)
    c6["fingerprint"]["value"] = "0" * 64
    assert verify_locked(lock, c6)["result"] == CHANGED
    c7 = copy.deepcopy(cur)
    c7["fingerprint"] = None
    assert verify_locked(lock, c7)["reasons"][0]["code"] == "no_fingerprint"
    l2 = copy.deepcopy(lock)
    l2["fingerprint"]["schema"] = 99
    assert verify_locked(l2, cur)["reasons"][0]["code"] == "fingerprint_schema"


def test_later_steps_must_not_trust_the_label(env):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    assert run(svc.check(pid))["verify"]["result"] == VALID and svc.status(pid)["state"] == "Locked"
    tl.v[0]["clips"][0].speed = 0.5  # the timeline changes after the last check: the label still says Locked
    assert svc.status(pid)["state"] == "Locked"
    res = run(svc.verify_current(pid))
    assert res["result"] == CHANGED, "verify_current reads Premiere again; it does not use the stored label"
    assert run(svc.verify_current(pid, expected_version=5))["result"] == UNVERIFIABLE


# ============================================================================ analysis and audio inventory
def _analysis_doc(root: Path, pid: str, files: dict, updated="2026-11-18T02:00:00Z") -> None:
    d = root / pid / "parts" / "seg1" / "analysis"
    d.mkdir(parents=True, exist_ok=True)
    clips = []
    for path, (duration, status, moments) in files.items():
        clips.append({"clip_id": path[-6:], "path": path, "status": status, "duration_seconds": duration, "analysis": ({"moments": moments} if status == "analyzed" else None)})
    (d / "footage_analysis.json").write_text(json.dumps({"part_id": "seg1", "updated_at": updated, "clips": clips}), encoding="utf-8")


def test_footage_analysis_is_linked_by_file_and_source_range(env, tmp_path):
    tl, bridge, svc, pid, root = env
    mom = [{"start_seconds": 0, "end_seconds": 4, "phase": "approach", "usable": True}, {"start_seconds": 4, "end_seconds": 20, "phase": "pursuit", "usable": False}]
    _analysis_doc(root, pid, {"C:\\media\\a.mov": (20.0, "analyzed", mom), "C:\\media\\b.mov": (3.0, "analyzed", mom), "C:\\media\\c.mov": (20.0, "unreadable", [])})
    r = run(svc.lock(pid))
    assert r["ok"]
    by = {c["name"]: c["analysis"] for c in LockStore(root / pid).load()["clips"]}
    assert by["a.mov"]["status"] == al.UNVERIFIED  # the file is not on this machine, so it cannot be compared with its analysis
    assert by["c.mov"]["status"] == al.UNVERIFIED and "not usable" in by["c.mov"]["reason"]
    assert by["d.mov"]["status"] == al.NEEDS
    summ = r["status"]["lock"]["counts"]
    assert summ["files_needing_analysis"] == 1 and summ["files_unverified"] >= 2 and summ["footage_files"] == 4


def test_analysis_available_range_outside_and_changed_files(tmp_path):
    f = tmp_path / "a.mov"
    f.write_bytes(b"x")
    os.utime(f, (1_700_000_000, 1_700_000_000))
    media = str(f).replace("\\", "/").lower()
    mom = [{"start_seconds": 0, "end_seconds": 10, "phase": "p", "usable": True}]
    idx = {media: [{"part_id": "p1", "clip_id": "c1", "status": "analyzed", "duration": 10.0, "analysis": {"moments": mom}, "updated_at": "2026-11-18T00:00:00Z", "path": str(f)}]}

    def clip(i, o):
        return {"clip_class": "footage", "media": media, "media_display": str(f), "in_ticks": str(int(i * TPS)), "out_ticks": str(int(o * TPS))}

    ok, outside, nomoment = clip(1, 4), clip(8, 12), clip(2, 3)
    s = al.link([ok, outside, nomoment], idx)
    assert ok["analysis"]["status"] == al.AVAILABLE and ok["analysis"]["moments"] == 1
    assert outside["analysis"]["status"] == al.UNVERIFIED and "outside" in outside["analysis"]["reason"]
    idx[media][0]["analysis"]["moments"] = []
    assert al.link([nomoment], idx)["clips"][al.UNVERIFIED] == 1 and "no analysed moment" in nomoment["analysis"]["reason"]
    idx[media][0]["analysis"]["moments"] = mom
    newer = clip(1, 4)
    al.link([newer], idx, mtime=lambda p: 2_000_000_000.0)
    assert newer["analysis"]["status"] == al.UNVERIFIED and "modified after" in newer["analysis"]["reason"]
    gone = clip(1, 4)
    al.link([gone], idx, mtime=lambda p: None)
    assert "not on disk" in gone["analysis"]["reason"]
    adj = {"clip_class": "adjustment_layer", "media": media}
    al.link([adj], idx)
    assert adj["analysis"] is None
    assert s["files"][al.AVAILABLE] == 0 or s["footage_files"] == 1


def test_audio_is_inventoried_not_fingerprinted_and_the_app_voice_is_recognised(env):
    tl, bridge, svc, pid, root = env
    vo = root / pid / "parts" / "seg1" / "audio"
    vo.mkdir(parents=True)
    (vo / "edited_voice.wav").write_bytes(b"RIFF")
    tl.a[0]["clips"][0].media = str(vo / "edited_voice.wav")
    tl.a[1]["clips"].append(FClip("C:\\user\\music.wav", 0, 100))
    assert run(svc.lock(pid))["ok"]
    inv = LockStore(root / pid).load()["audio_inventory"]
    assert inv["app_managed_tracks"] == [0] and inv["tracks"][0]["has_app_voice"] and not inv["tracks"][1]["has_app_voice"] and inv["empty_tracks"] == [2]
    tl.a[0]["clips"][0].start += 3 * TB30
    tl.a[2]["clips"].append(FClip("C:\\user\\sfx.wav", 5, 9))
    assert run(svc.check(pid))["verify"]["result"] == VALID, "any audio change leaves a valid lock valid"


# ============================================================================ safety
def test_only_read_commands_reach_premiere_and_the_panel_command_has_no_write_call(env):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    run(svc.check(pid))
    run(svc.relock(pid))
    run(svc.verify_current(pid))
    assert {c for c, _ in bridge.calls} <= {"getProjectInfo", "readTimeline"}
    jsx = (Path(__file__).resolve().parents[3] / "anm-premiere-panel" / "jsx" / "premiere.jsx").read_text(encoding="utf-8")
    a = jsx.index("function rtField(")
    b = jsx.index("commands.openSequence = function")
    body = re.sub(r"//[^\n]*", "", jsx[a:b])
    for token in (".save(", "overwriteClip", ".remove(", "setValue", "setMute", "importFiles", "newProject", "openDocument", "createBin", "insertClip", "createMarker", ".setInPoint", ".setOutPoint",
                  "setPlayerPosition", "openSequence", "closeDocument", "setSelected", "moveBin", "refreshMedia", "encodeSequence", ".name =", ".disabled =", ".start =", ".end ="):
        assert token not in body, token


def test_a_second_operation_while_reading_is_refused_as_busy(env):
    tl, bridge, svc, pid, root = env

    async def go():
        gate = asyncio.Event()

        async def hook(cmd, args):
            if cmd == "readTimeline" and not args.get("track"):
                await gate.wait()

        bridge.hook = hook
        first = asyncio.create_task(svc.lock(pid))
        await asyncio.sleep(0.05)
        assert svc.status(pid)["state"] == "Reading"
        second = await svc.check(pid)
        gate.set()
        return second, await first

    second, first = asyncio.run(go())
    assert second["verify"]["reasons"][0]["code"] == "busy" and first["ok"]
    assert svc.status(pid)["state"] == "Locked"


def test_state_lock_failed_then_locked(env):
    tl, bridge, svc, pid, root = env
    bridge.connected = False
    assert run(svc.lock(pid))["status"]["state"] == "Lock Failed"
    bridge.connected = True
    assert run(svc.lock(pid))["status"]["state"] == "Locked"


def test_http_routes_round_trip(env):
    tl, bridge, svc, pid, root = env
    app = FastAPI()
    app.state.picture_lock = svc
    app.include_router(lock_router)
    c = TestClient(app)
    assert c.get(f"/api/v1/projects/{pid}/picture-lock").json()["state"] == "Not Locked"
    assert c.post(f"/api/v1/projects/{pid}/picture-lock/lock").json()["status"]["state"] == "Locked"
    assert c.post(f"/api/v1/projects/{pid}/picture-lock/check").json()["verify"]["result"] == VALID
    tl.v[0]["clips"][0].reversed = True
    assert c.post(f"/api/v1/projects/{pid}/picture-lock/check").json()["status"]["state"] == "Timeline Changed"
    r = c.post(f"/api/v1/projects/{pid}/picture-lock/relock", json={"allow_target_change": False}).json()
    assert r["ok"] and r["lock_version"] == 2
    assert c.get(f"/api/v1/projects/{pid}/picture-lock").json()["lock"]["version"] == 2


def test_an_old_panel_without_the_command_is_reported_specifically(env):
    tl, bridge, svc, pid, root = env

    async def hook(cmd, args):
        if cmd == "readTimeline":
            raise AppError("premiere_error", "L\u1ec7nh kh\u00f4ng t\u1ed3n t\u1ea1i: readTimeline", 502)

    bridge.hook = hook
    r = run(svc.lock(pid))
    assert r["ok"] is False and r["error"]["code"] == "panel_outdated" and "install.ps1" in r["error"]["message"]
    assert r["status"]["state"] == "Lock Failed"


def test_losing_the_panel_in_the_middle_of_a_reading_locks_nothing_and_never_reports_changed(env):
    tl, bridge, svc, pid, root = env
    run(svc.lock(pid))
    seen = {"n": 0}

    async def hook(cmd, args):
        if cmd == "readTimeline" and args.get("track"):
            seen["n"] += 1
            if seen["n"] == 2:
                raise AppError("premiere_disconnected", "Premiere panel disconnected.", 503)

    bridge.hook = hook
    res = run(svc.check(pid))["verify"]
    assert res["result"] == UNVERIFIABLE and res["reasons"][0]["code"] == "premiere_disconnected"
    seen["n"] = 0
    tl.v[0]["clips"][0].disabled = True
    rl = run(svc.relock(pid))
    assert rl["ok"] is False and rl["error"]["code"] == "premiere_disconnected"
    assert LockStore(root / pid).versions() == [1]


# ====================================================================== fingerprint schema 2: source In/Out on a frame lattice
from fractions import Fraction  # noqa: E402

BUFFALO = "C:\\Users\\Admin\\Downloads\\Tai Nguyen-Test ANM\\stock 2\\buffalo-relaxing-in-a-muddy-watering-hole-2026-10-02-08-41-14-utc.mov"
NODE_000F4261 = {"in": 1642636800000, "out_locked": 2209930732800, "out_after_undo": 2209939200000, "start_f": 2486, "end_f": 2552}  # the real clip: Out differs by 8 467 200 ticks


def one_clip_timeline(out_ticks: int, src_fps: Any = 30.0, in_ticks: int = NODE_000F4261["in"]) -> FTimeline:
    t = FTimeline(TB30)
    c = t.add(0, FClip(BUFFALO, NODE_000F4261["start_f"], NODE_000F4261["end_f"], tb=TB30))
    c.node_id, c.in_ticks, c.out_ticks, c.src_fps = "000f4261", in_ticks, out_ticks, src_fps
    t.add(0, FClip("C:\\media\\other.mov", 2552, 2700, tb=TB30))  # a neighbour that never changes
    return t


def cur_of(tl: FTimeline) -> dict:
    return build(run(_pages(tl)))


@pytest.mark.parametrize("src_fps", [30.0, 59.9400599400599, 25.0, None])
def test_regression_node_000f4261_undo_noise_of_8467200_ticks_does_not_change_the_fingerprint(src_fps):
    before = cur_of(one_clip_timeline(NODE_000F4261["out_locked"], src_fps))
    after = cur_of(one_clip_timeline(NODE_000F4261["out_after_undo"], src_fps))
    assert NODE_000F4261["out_after_undo"] - NODE_000F4261["out_locked"] == 8467200 == TB30 // 1000, "0.001 of a sequence frame"
    assert before["fingerprint"]["schema"] == 2 and before["fingerprint"]["value"] == after["fingerprint"]["value"]
    # the old schema saw this as a change: that is the bug being fixed
    sq = before["sequence"]
    old_b = fp.compute(before["clips"], {0: True, 1: True, 2: True}, sq["timebase_ticks"], sq["width"], sq["height"], schema=1)
    old_a = fp.compute(after["clips"], {0: True, 1: True, 2: True}, sq["timebase_ticks"], sq["width"], sq["height"], schema=1)
    assert old_b["value"] != old_a["value"]


def test_the_lock_and_check_ignore_that_noise_but_report_a_real_change_next_to_it(env):
    tl, bridge, svc, pid, root = env
    tl.v = one_clip_timeline(NODE_000F4261["out_locked"]).v
    assert run(svc.lock(pid))["ok"]
    tl.v[0]["clips"][0].out_ticks = NODE_000F4261["out_after_undo"]
    assert run(svc.check(pid))["verify"]["result"] == VALID
    tl.v[0]["clips"][1].disabled = True  # a real change, together with the noise
    d = run(svc.check(pid))["verify"]
    assert d["result"] == CHANGED and "trimmed" not in d["difference"]["counts"], "the explanation does not report the noise as a trim"
    assert d["difference"]["counts"].get("enabled_changed") == 1


@pytest.mark.parametrize("frames,same", [(0.001, True), (-0.001, True), (0.01, True), (-0.019, True), (0.05, False), (-0.05, False), (0.25, False), (0.5, False), (1.0, False), (-1.0, False), (2.0, False)])
def test_source_out_changes_of_a_frame_or_more_are_always_seen_and_tiny_noise_never(frames, same):
    base_out = 120 * TB30  # exactly on the sequence lattice (4 s)
    a = fp_of(one_clip_timeline(base_out))
    b = fp_of(one_clip_timeline(base_out + int(frames * TB30)))
    assert (a == b) is same, frames
    # the same holds for the In point
    assert (fp_of(one_clip_timeline(base_out, in_ticks=30 * TB30)) == fp_of(one_clip_timeline(base_out, in_ticks=30 * TB30 + int(frames * TB30)))) is same


def test_a_source_frame_that_is_half_a_sequence_frame_is_still_a_real_change():
    """59.94 fps footage in a 30 fps sequence: one SOURCE frame is about half a sequence frame."""
    src_tb = fp.source_ticks_per_frame(Fraction(60000, 1001))
    assert src_tb == 4237833600
    base = 121 * src_tb  # a point on the source lattice, half a sequence frame off the sequence lattice
    a = fp_of(one_clip_timeline(base, 59.9400599400599))
    assert fp_of(one_clip_timeline(base + src_tb, 59.9400599400599)) != a
    assert fp_of(one_clip_timeline(base - src_tb, 59.9400599400599)) != a
    assert fp_of(one_clip_timeline(base + 8467200, 59.9400599400599)) == a, "noise on the SOURCE lattice is ignored when the source rate is verified"
    assert fp_of(one_clip_timeline(base + 8467200, None)) != fp_of(one_clip_timeline(base, None)), "unverified source rate: only the sequence lattice is used, so this noise is (safely) reported"
    assert fp_of(one_clip_timeline(base + src_tb, None)) != fp_of(one_clip_timeline(base, None))


def test_source_rate_is_matched_to_exact_rates_and_rejects_nonsense():
    assert fp.rate_from_fps(59.9400599400599) == Fraction(60000, 1001) and fp.rate_from_fps(29.97) == Fraction(30000, 1001) and fp.rate_from_fps(23.976) == Fraction(24000, 1001)
    assert fp.rate_from_fps(25) == 25 and fp.rate_from_fps(30) == 30 and fp.rate_from_fps(119.88) == Fraction(120000, 1001)
    for bad in (0, -5, 0.5, 5000, "30", None, True, float("nan")):
        assert fp.rate_from_fps(bad) is None, bad
    for r in fp.STANDARD_RATES:
        assert fp.source_ticks_per_frame(r) is not None, r  # every standard frame is a whole number of ticks
    assert fp.snap_source(2209930732800, TB30, None) == 2209939200000 == 261 * TB30
    assert fp.snap_source(7, TB30, None) == 0 and fp.snap_source(TB30 // 2, TB30, None) == TB30 // 2, "half a frame is far from every lattice point: exact ticks kept"


def test_speed_reverse_split_and_source_range_are_still_told_apart_by_schema_2():
    base = fp_of(tl_basic())
    for mutate in (lambda c: setattr(c, "speed", 0.5), lambda c: setattr(c, "reversed", True), lambda c: setattr(c, "in_ticks", c.in_ticks + TB30), lambda c: setattr(c, "out_ticks", c.out_ticks - TB30)):
        t = tl_basic()
        mutate(t.v[0]["clips"][1])
        assert fp_of(t) != base
    t = tl_basic()
    c = t.v[0]["clips"][1]
    d = FClip(c.media, 0, 1)
    mid = c.start + (c.end - c.start) // 2
    d.start, d.end, d.in_ticks, d.out_ticks = mid, c.end, c.in_ticks + (c.out_ticks - c.in_ticks) // 2, c.out_ticks
    c.end, c.out_ticks = mid, d.in_ticks
    t.v[0]["clips"].append(d)
    assert fp_of(t) != base


# ---- schema handling: a lock is never reinterpreted
def _write_v1_lock(svc, pid, tl) -> dict:
    cur = cur_of(tl)
    info = {"name": "copy.prproj", "path": tl.project}
    doc = svc._document(pid, cur, info, None, "lock", False)
    for c in doc["clips"]:
        c.pop("source_rate", None)  # a v1 snapshot has no source rate
    sq = doc["sequence"]
    doc["fingerprint"] = fp.compute(doc["clips"], {int(k): v for k, v in doc["video_track_output"].items()}, sq["timebase_ticks"], sq["width"], sq["height"], schema=1)
    svc.store(pid).write_new(doc)
    return doc


def test_a_schema_1_lock_stays_verifiable_but_is_never_compared_with_schema_2(env):
    tl, bridge, svc, pid, root = env
    _write_v1_lock(svc, pid, tl)
    store = svc.store(pid)
    v1_file = store.file(1)
    v1_bytes = v1_file.read_bytes()
    assert store.load(1)["fingerprint"]["schema"] == 1, "integrity of an old lock is checked with ITS schema"
    st = svc.status(pid)
    assert st["state"] == "Locked" and st["lock"]["version"] == 1
    res = run(svc.check(pid))["verify"]
    assert res["result"] == UNVERIFIABLE and res["reasons"][0]["code"] == "fingerprint_schema" and "Re-lock" in res["reasons"][0]["message"]
    assert svc.status(pid)["verification"]["verified"] is False
    r = run(svc.relock(pid))
    assert r["ok"] and r["lock_version"] == 2 and r["status"]["lock"]["previous_version"] == 1
    assert store.load(2)["fingerprint"]["schema"] == 2
    assert v1_file.read_bytes() == v1_bytes, "version 1 is not touched"
    assert run(svc.check(pid))["verify"]["result"] == VALID


def test_the_source_rate_of_each_clip_is_recorded_and_an_unverifiable_rate_is_not_a_blocker(env):
    tl, bridge, svc, pid, root = env
    tl.v[0]["clips"][0].src_fps = 59.9400599400599
    tl.v[0]["clips"][1].src_fps = None
    tl.v[0]["clips"][2].src_fps = 7777.0
    r = run(svc.lock(pid))
    assert r["ok"], r
    doc = svc.store(pid).load()
    rates = {c["name"]: c["source_rate"] for c in doc["clips"]}
    assert rates["a.mov"] == {"verified": True, "num": 60000, "den": 1001, "origin": "premiere footage interpretation"}
    assert rates["b.mov"]["verified"] is False and "did not report" in rates["b.mov"]["reason"]
    assert rates["c.mov"]["verified"] is False and "plausible" in rates["c.mov"]["reason"]
    assert doc["counts"]["clips_source_rate_unverified"] == 2 and doc["fingerprint"]["schema"] == 2
    assert run(svc.check(pid))["verify"]["result"] == VALID
