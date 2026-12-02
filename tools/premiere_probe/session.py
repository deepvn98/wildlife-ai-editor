"""Read-only test session on a COPY of a project that the user edits by hand.

The probe only READS the live Timeline (through probe.jsx `readLive`), before and after each manual edit, and compares the two snapshots.
Nothing is saved, switched or changed by this module: `ReadOnlyLink` refuses every command that is not on the read-only list, and `readLive`
refuses to read unless the open project is exactly the one that was allowed on the command line. The scratch-mode guards in probe.jsx are untouched.

Everything lives on disk (session.json + snapshots/), so a session survives closing Premiere and Python.
"""
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import analysis as an
import changes as ch
import matching as mt
from changes import overwrite_explained  # noqa: F401  (moved to app.picturelock.changes; kept importable here)
from link import Link, ProbeError

PASS, FAIL, AMBIGUOUS, UNSUPPORTED, NOT_TESTED, MANUAL, READBACK_ERROR = "PASS", "FAIL", "AMBIGUOUS", "UNSUPPORTED", "NOT_TESTED", "MANUAL_REQUIRED", "READBACK_ERROR"
FINAL = (PASS, FAIL, AMBIGUOUS, UNSUPPORTED)
TPS = 254016000000
READONLY_COMMANDS = ("ping", "listSequences", "readLive")
CORE_FIELDS = ("node_id", "start", "end", "in_point", "out_point")


class SessionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


class ReadOnlyLink(Link):
    """The only link a session ever uses. Any command outside READONLY_COMMANDS is refused before it reaches Premiere."""

    def call(self, cmd: str, args: Optional[dict] = None) -> Any:
        if cmd not in READONLY_COMMANDS:
            raise ProbeError("readonly_violation", f"'{cmd}' is not a read-only command; a session never calls it")
        return super().call(cmd, args)


def norm_path(p: str) -> str:
    """Windows-normalised absolute path for comparison (case-insensitive, one separator, no '..')."""
    if not p:
        return ""
    return os.path.normcase(os.path.abspath(os.path.normpath(str(p).replace("/", os.sep)))).replace("\\", "/")


def premiere_process() -> Optional[dict]:
    try:
        cmd = "Get-Process 'Adobe Premiere Pro' -ErrorAction SilentlyContinue | Select-Object -First 1 Id, StartTime | ForEach-Object { '{0}|{1}' -f $_.Id, $_.StartTime.ToString('o') }"
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=30).stdout.strip()
        if "|" in out:
            pid, start = out.split("|", 1)
            return {"pid": int(pid), "start": start}
    except Exception:
        pass
    return None


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def sec(ticks: Any) -> float:
    return int(ticks) / TPS


def fmt(ticks: Any) -> str:
    s = sec(ticks)
    return f"{int(s // 60)}:{s % 60:04.1f}"


# ============================================================================ tests
def target_text(c: dict) -> str:
    return f"the clip \"{c['name']}\" on V{c['track'] + 1}, starting at {fmt(c['start_ticks'])} (lasts {sec(c['end_ticks']) - sec(c['start_ticks']):.1f} s)"


def pick(flat: list[dict], k: int, min_seconds: float = 2.0) -> Optional[dict]:
    """A suggested target: spread by test number so tests do not step on each other. Video clips on V1 that last long enough."""
    el = sorted((c for c in flat if c["kind"] == "V" and c["track"] == 0 and c["start_ticks"] is not None and c["end_ticks"] is not None and sec(c["end_ticks"]) - sec(c["start_ticks"]) >= min_seconds),
                key=lambda c: int(c["start_ticks"]))
    if not el:
        return None
    uniq = [c for c in el if sum(1 for x in flat if x["media"] == c["media"]) == 1] or el  # prefer a file that is used only once
    return uniq[(k * 4 + 1) % len(uniq)]


TESTS: dict[str, dict] = {}


def test(tid: str, title: str, phases: list[str], k: int, steps: list[str], hint: str = "") -> None:
    TESTS[tid] = {"title": title, "phases": phases, "k": k, "steps": steps, "hint": hint}


test("T01", "Move a clip (nodeId after a timeline move)", ["before", "after"], 0,
     ["Drag the target to the RIGHT, into empty space after the last clip of V1 (so it does not overwrite anything). Change nothing else."])
test("T02", "Trim a clip (source In/Out change)", ["before", "after"], 1,
     ["Drag the LEFT edge of the target to the right (or the right edge to the left) by about one second, so its source In or Out changes. Change nothing else."])
test("T03", "Change track", ["before", "after"], 2,
     ["Drag the target UP to V2 (empty) keeping the same time position (hold Shift if needed). Change nothing else."])
test("T04", "Alt-drag duplicate", ["before", "after"], 3,
     ["Hold Alt (Option) and drag the target UP onto V2 (empty) to make a copy; release. Keep BOTH clips. Change nothing else."])
test("T05", "Copy / paste duplicate (Ctrl+C, Ctrl+V)", ["before", "after"], 4,
     ["Click the target to select it, press Ctrl+C.", "Put the playhead on an empty spot of V3 (for example after the target's start), make V3 the only targeted video track, press Ctrl+V.",
      "Keep both clips. Change nothing else."])
test("T06", "Split (razor / Ctrl+K)", ["before", "after"], 5,
     ["Put the playhead in the middle of the target, target V1 only, press Ctrl+K (or use the Razor tool). Do not move or trim the two pieces."])
test("T07", "Two clips with identical file and identical source In/Out", ["before", "after"], 6,
     ["Hold Alt and drag the target UP onto V2 to make a copy. Do NOT trim or move either clip afterwards: the two must keep the same file and the same source In/Out."],
     "The probe checks that the two instances get different ids AND that a matcher that ignored ids would report AMBIGUOUS instead of picking one.")
test("T08", "Two adjacent segments of the same file (consecutive source ranges)", ["before", "after"], 7,
     ["Put the playhead in the middle of the target, target V1 only, press Ctrl+K. Leave the two pieces side by side (do not move them)."],
     "Same gesture as T06 on another clip; here the question is whether the two consecutive segments are told apart.")
test("T09", "Speed change (50%)", ["before", "after"], 8,
     ["Right-click the target > Speed/Duration > Speed 50% > OK. Leave 'Ripple Edit' off. Change nothing else."],
     "Only a constant speed is covered; speed ramps / time remapping with keyframes are NOT tested.")
test("T10", "Reverse", ["before", "after"], 9,
     ["Right-click the target > Speed/Duration > tick 'Reverse Speed' > OK. Change nothing else."],
     "Only a plain reverse is covered; speed ramps / time remapping with keyframes are NOT tested.")
test("T11", "Undo a move", ["before", "after_move", "after_undo"], 10,
     ["Drag the target to the RIGHT into empty space after the last clip of V1. Change nothing else.", "Press Ctrl+Z once (undo the move). Change nothing else."],
     "Run `done` twice: after the move, then after the undo.")
test("T12", "Undo a split", ["before", "after_split", "after_undo"], 11,
     ["Put the playhead in the middle of the target, target V1 only, press Ctrl+K. Change nothing else.", "Press Ctrl+Z once (undo the split). Change nothing else."],
     "Run `done` twice: after the split, then after the undo.")
test("T13", "Save, close and reopen the project", ["before", "after"], 0,
     ["Press Ctrl+S. File > Close Project (the project, not Premiere). Reopen the SAME project file (File > Open Project, the same path).",
      "Open the same sequence again (double-click it in the Project panel). Then run `done T13`."],
     "Do not edit anything between the snapshots.")
test("T14", "Restart Premiere", ["before", "after"], 0,
     ["Press Ctrl+S. Quit Premiere completely (File > Exit). Start it again, open the same project file and the same sequence.", "Then run `done T14` (it waits for Premiere and the panel to come back)."],
     "Do not edit anything between the snapshots.")
test("T15", "Add footage (new clips from the Project panel)", ["before", "after"], 12,
     ["Drag one or more clips from the PROJECT panel onto EMPTY space on V2 or V3 (or after the last clip of V1). Do not drop them on existing clips. Change nothing else."],
     "The probe lists every new clip with its nodeId, track, file, source In/Out and timeline position. Dropping onto occupied space overwrites what is under it; the probe explains that only when the overwritten part lies inside the new clip.")
test("T16", "Delete footage", ["before", "after"], 13,
     ["Select one or more clips on the timeline and press Delete (leaves a gap) OR Shift+Delete (ripple: later clips move left). Use only one of the two. Change nothing else."],
     "A clip counts as deleted only when it is gone and nothing identical appeared; a clip that merely got a new id would be reported AMBIGUOUS instead.")
test("T17", "Replace footage", ["before", "after"], 14,
     ["Replace the target with a DIFFERENT file: Alt+drag a clip from the PROJECT panel onto the target (Replace), or drag the other clip over the target so that it covers it. Replace one clip only. Change nothing else."],
     "Premiere may keep the nodeId when it replaces in place; the probe then reports the id as REUSED (same id, different file). If the id changed, the old clip and the new clip are paired by their place on the timeline.")
test("T18", "Several different changes at once", ["before", "after"], 15,
     ["Do ALL of these before `done` (different clips for each; any order): add 2 clips from the Project panel on empty space; delete 1 clip; replace 1 clip with another file; trim 1 clip; move 1 clip; split 1 clip (Ctrl+K); move 1 clip to another track.",
      "Then run:  session_probe.py done T18 --expect \"added=2,deleted=1,replaced=1,trimmed=1,moved=1,split=1,track_changed=1\"  (--expect is optional: the probe reports everything it finds either way; with it, the counts are checked)."],
     "Every clip of both snapshots must be accounted for exactly once. A clip with several changes (for example trimmed from the left, so also moved) counts under each label.")
ORDER = list(TESTS)
WAIT_TESTS = {"T13": 180.0, "T14": 420.0}  # seconds `done` may wait for Premiere to come back
SEQUENCE_ID_MAY_CHANGE = ("T13", "T14")  # the stability of the sequence id is itself a finding there


def instructions(tid: str, before: list[dict], phase_index: int) -> str:
    t = TESTS[tid]
    tgt = pick(before, t["k"]) if tid not in ("T13", "T14", "T15", "T18") else None
    out = [f"{tid} - {t['title']}", ""]
    if tid == "T18" and phase_index == 0:
        names = ["delete", "replace", "trim", "move", "split", "change track"]
        out.append("Suggested clips (any other clips are fine, but use a different clip for each operation):")
        for n, o in zip(range(16, 22), names):
            c = pick(before, n)
            out.append(f"  - {o}: {target_text(c)}" if c else f"  - {o}: (pick any clip)")
        out.append("")
    if tgt is not None and phase_index == 0:
        out.append(f"Suggested target: {target_text(tgt)}.")
        out.append("(Any clip that fits is fine; the probe finds what changed by comparing the two snapshots.)")
        out.append("")
    step = t["steps"][min(phase_index, len(t["steps"]) - 1)] if tid in ("T11", "T12") else None
    if tid in ("T11", "T12"):
        out.append(f"Now: {step}")
    else:
        for n, s in enumerate(t["steps"], 1):
            out.append(f"{n}. {s}")
    if t["hint"]:
        out += ["", t["hint"]]
    out += ["", f"When finished run:  session_probe.py done {tid}", "If you did something else by mistake: undo it, then run  session_probe.py begin " + tid + " --redo"]
    return "\n".join(out)


# ============================================================================ evaluation
def _unexpected(cls: dict, allowed: set[str], allow_new: bool = False) -> list[str]:
    """Differences that the manual operation does not explain."""
    out = []
    for p in cls["pairs"]:
        extra = [c for c in p["changes"] if c not in allowed and c != "unchanged"]
        if extra:
            out.append(f"clip {p['node_id_before']}: {extra}")
    if cls["deleted"]:
        out.append(f"{len(cls['deleted'])} clip(s) disappeared")
    if cls["ambiguous"]:
        out.append(f"{len(cls['ambiguous'])} ambiguous group(s)")
    if not allow_new and (cls["new"] or cls["duplicates"] or cls["pieces"]):
        out.append(f"{len(cls['new']) + len(cls['duplicates']) + len(cls['pieces'])} new clip(s)")
    return out


def _by_id(cls: dict, label: str) -> list[dict]:
    return [p for p in cls["pairs"] if p["how"] == "node_id" and label in p["changes"]]


def _lost_id(cls: dict, label: str) -> list[dict]:
    return [p for p in cls["pairs"] if "node_id_changed" in p["changes"] and (label in p["changes"] or label == "any")]


def eval_single(label: str, allowed: set[str], extra: Optional[Callable[[dict, dict], dict]] = None) -> Callable:
    def run(snaps: dict, flats: dict) -> tuple[str, dict, str]:
        cls = mt.classify(flats["before"], flats["after"])
        ev: dict = {"summary": cls["summary"]}
        hit = _by_id(cls, label)
        lost = _lost_id(cls, label)
        if lost and not hit:
            ev["node_id_changed_for"] = [{"before": p["node_id_before"], "after": p["node_id_after"], "changes": p["changes"], "how_paired": p["how"]} for p in lost]
            return FAIL, ev, f"the clip was {label}, but its nodeId CHANGED ({lost[0]['node_id_before']} -> {lost[0]['node_id_after']})"
        if not hit and cls["deleted"] and (cls["new"] or cls["pieces"] or cls["duplicates"]):
            ev["disappeared"] = [d["clip"] for d in cls["deleted"]]
            ev["appeared"] = [x["clip"] for x in cls["new"] + cls["pieces"] + cls["duplicates"]]
            return FAIL, ev, "a clip disappeared and a clip with a related range appeared: its identity (nodeId) was NOT kept, and it cannot be matched back with certainty"
        if not hit:
            return NOT_TESTED, ev, f"no '{label}' change was detected between the two snapshots: do the operation and run `done` again"
        bad = _unexpected(cls, allowed | {label})
        if len(hit) != 1 or bad:
            ev["unexpected"] = bad
            ev["changed"] = cls["summary"]["changed_by_id"]
            return MANUAL, ev, ("more changed than the operation explains (" + "; ".join(bad or [f"{len(hit)} clips '{label}'"]) + "): undo the extra edits and `begin` again with --redo")
        p = hit[0]
        ev["clip"] = {"node_id": p["node_id_before"], "name": p["before_clip"]["name"], "changes": p["changes"], "before": p["before_clip"], "after": p["after_clip"]}
        if extra:
            ev.update(extra(p, cls))
        return PASS, ev, f"nodeId KEPT ({p['node_id_before']}); changes read: {', '.join(p['changes'])}"
    return run


def _trim_extra(p: dict, cls: dict) -> dict:
    b, a = p["before_clip"], p["after_clip"]
    return {"source_region": {"in_before": b["in_ticks"], "in_after": a["in_ticks"], "out_before": b["out_ticks"], "out_after": a["out_ticks"],
                              "in_delta_s": sec(a["in_ticks"]) - sec(b["in_ticks"]), "out_delta_s": sec(a["out_ticks"]) - sec(b["out_ticks"])}, "probe_detected_source_change": True}


def _track_extra(p: dict, cls: dict) -> dict:
    b, a = p["before_clip"], p["after_clip"]
    return {"track": {"before": b["track"], "after": a["track"]}, "timeline_start": {"before": b["start_ticks"], "after": a["start_ticks"]}}


def eval_duplicate(name: str) -> Callable:
    def run(snaps: dict, flats: dict) -> tuple[str, dict, str]:
        b, a = flats["before"], flats["after"]
        cls = mt.classify(b, a)
        ev: dict = {"summary": cls["summary"], "blind_matching_summary": mt.classify(b, a, trust_node_id=False)["summary"]}
        dups = cls["duplicates"]
        shared = [x for x in cls["ambiguous"] if "same nodeId" in x["reason"]]
        if shared:
            ev["shared_node_id"] = shared
            return FAIL, ev, "the copy carries the SAME nodeId as the original: the id does not identify an instance after a duplicate"
        if not dups:
            return NOT_TESTED, ev, "no duplicate was detected (a new clip with the same file and source In/Out as an existing one)"
        over = overwrite_explained(cls, [d["clip"] for d in dups])
        explained_ids = {x["node_id"] for x in over["trimmed_by_overwrite"]}
        bad = [x for x in _unexpected(cls, set(), allow_new=True) if not any(f"clip {i}:" in x for i in explained_ids)]
        if cls["deleted"] and len(over["deleted_by_overwrite"]) == len(cls["deleted"]):
            bad = [x for x in bad if "disappeared" not in x]
        if len(dups) != 1 or cls["new"] or cls["pieces"] or bad:
            ev["unexpected"] = bad
            ev["new_clips"] = [{"kind": x["clip"]["kind"], "track": x["clip"]["track"], "node_id": x["clip"]["node_id"], "media": x["clip"]["media"], "in_s": sec(x["clip"]["in_ticks"]),
                                "out_s": sec(x["clip"]["out_ticks"]), "start_s": sec(x["clip"]["start_ticks"])} for x in cls["duplicates"] + cls["new"] + cls["pieces"]]
            ev["overwrite_check"] = over
            return MANUAL, ev, "more than one new clip, or changes that the paste does not explain (" + "; ".join(bad or [f"{len(dups)} duplicates"]) + "): undo the extra edits and `begin` again with --redo"
        if over["trimmed_by_overwrite"] or over["deleted_by_overwrite"]:
            ev["collateral_overwrite"] = over
        d = dups[0]
        src = d["same_signature_as"][0]
        before_ids = {c["node_id"] for c in b}
        ev.update({"original": {"node_id": src["node_id"], "name": src["name"]}, "copy": {"node_id": d["clip"]["node_id"], "name": d["clip"]["name"], "track": d["clip"]["track"], "start_ticks": d["clip"]["start_ticks"]},
                   "copy_has_new_id": d["clip"]["node_id"] not in before_ids, "copy_id_differs_from_original": d["clip"]["node_id"] != src["node_id"],
                   "copy_name_same_as_original": d["clip"]["name"] == src["name"], "original_unchanged": all(p["changes"] == ["unchanged"] for p in cls["pairs"] if p["node_id_before"] == src["node_id"]),
                   "source_is_unique": d["source_is_unique"]})
        if not ev["copy_has_new_id"] or not ev["copy_id_differs_from_original"]:
            return FAIL, ev, "the copy did NOT get its own nodeId"
        extra = ""
        if ev.get("collateral_overwrite"):
            n = len(ev["collateral_overwrite"]["trimmed_by_overwrite"]) + len(ev["collateral_overwrite"]["deleted_by_overwrite"])
            extra = f"; the new clip landed on occupied space and overwrote part of {n} neighbouring clip(s) (explained: the removed part lies inside the new clip; the neighbours kept their nodeId)"
        return PASS, ev, f"the copy has its own nodeId ({d['clip']['node_id']}); the original keeps {src['node_id']}; copy name identical to original: {ev['copy_name_same_as_original']}{extra}"
    return run


def eval_split(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    b, a = flats["before"], flats["after"]
    ev: dict = {}
    found = []
    for c in b:
        if c["kind"] != "V":
            continue
        pcs = mt.split_pieces(c, a)
        if pcs and not any(x["node_id"] == c["node_id"] and x["in_ticks"] == c["in_ticks"] and x["out_ticks"] == c["out_ticks"] for x in pcs):
            found.append((c, pcs))
    if not found:
        return NOT_TESTED, ev, "no split was detected (one clip replaced by consecutive pieces of the same file)"
    if len(found) > 1:
        ev["clips_split"] = [x[0]["node_id"] for x in found]
        return MANUAL, ev, "more than one clip was split: undo the extra edits and `begin` again with --redo"
    c, pcs = found[0]
    ids = [p["node_id"] for p in pcs]
    keeps = [p for p in pcs if p["node_id"] == c["node_id"]]
    ev.update({"original": {"node_id": c["node_id"], "name": c["name"], "in_ticks": c["in_ticks"], "out_ticks": c["out_ticks"]},
               "pieces": [{"node_id": p["node_id"], "name": p["name"], "in_ticks": p["in_ticks"], "out_ticks": p["out_ticks"], "start_ticks": p["start_ticks"], "end_ticks": p["end_ticks"],
                           "keeps_original_id": p["node_id"] == c["node_id"]} for p in pcs],
               "piece_ids_distinct": len(set(ids)) == len(ids), "other_changes": _unexpected(mt.classify(b, a), {"trimmed", "moved", "duration_changed"}, allow_new=True)})
    if not ev["piece_ids_distinct"]:
        return FAIL, ev, "both pieces carry the SAME nodeId: the id does not identify an instance after a split"
    if not keeps:
        return FAIL, ev, "NEITHER piece kept the original nodeId (both are new)"
    return PASS, ev, f"exactly one piece keeps the original nodeId ({c['node_id']}, the {'first' if pcs[0]['node_id'] == c['node_id'] else 'second'} piece) and the other has a new, distinct id"


def identify(clip: dict, clips: list[dict], trust_node_id: bool) -> dict:
    """How the App would find `clip` in `clips`: by nodeId when trusted, else by signature (kind, file, In, Out). Several candidates -> AMBIGUOUS, never a guess."""
    if trust_node_id and clip.get("node_id") is not None:
        c = [x for x in clips if x.get("node_id") == clip["node_id"]]
        return {"result": "FOUND" if len(c) == 1 else ("AMBIGUOUS" if c else "NOT_FOUND"), "candidates": [mt.describe(x) for x in c]}
    c = [x for x in clips if mt.sig(x) == mt.sig(clip)]
    return {"result": "FOUND" if len(c) == 1 else ("AMBIGUOUS" if c else "NOT_FOUND"), "candidates": [mt.describe(x) for x in c]}


def eval_identical(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    b, a = flats["before"], flats["after"]
    old = {tuple(sorted(g["node_ids"])) for g in mt.twin_groups(b)}
    new = [g for g in mt.twin_groups(a) if tuple(sorted(g["node_ids"])) not in old]
    ev: dict = {"new_twin_groups": new}
    if not new:
        return NOT_TESTED, ev, "no pair of clips with identical file and source In/Out was found"
    g = new[0]
    twins = [c for c in a if c["media"] == g["signature"]["media"] and c["in_ticks"] == g["signature"]["in_ticks"] and c["out_ticks"] == g["signature"]["out_ticks"]]
    ev["by_node_id"] = [identify(c, a, True) for c in twins]
    ev["by_signature_only"] = [identify(c, a, False) for c in twins]
    ev["blind_matcher_reports_ambiguous"] = all(x["result"] == "AMBIGUOUS" for x in ev["by_signature_only"])
    if not g["node_ids_distinct"]:
        return AMBIGUOUS, ev, "the two identical clips do NOT have distinct nodeIds: nothing reliable tells them apart; candidates are listed"
    if not ev["blind_matcher_reports_ambiguous"]:
        return FAIL, ev, "a matcher without ids did not report AMBIGUOUS for identical clips (it would have guessed)"
    ok_ids = all(x["result"] == "FOUND" for x in ev["by_node_id"])
    return (PASS if ok_ids else FAIL), ev, "the two instances have different nodeIds and each is FOUND by nodeId; by signature alone both are AMBIGUOUS (never guessed)"


def eval_adjacent(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    b, a = flats["before"], flats["after"]
    before_pairs = {(x["first"]["node_id"], x["second"]["node_id"]) for x in mt.adjacent_segments(b)}
    new = [x for x in mt.adjacent_segments(a) if (x["first"]["node_id"], x["second"]["node_id"]) not in before_pairs]
    ev: dict = {"new_adjacent_pairs": new}
    if not new:
        return NOT_TESTED, ev, "no two adjacent segments of one file (consecutive in the source and on the timeline) were found"
    x = new[0]
    f, s = x["first"], x["second"]
    clips = [f, s]
    ev["by_node_id"] = [identify(c, a, True)["result"] for c in clips]
    ev["by_signature_only"] = [identify(c, a, False)["result"] for c in clips]
    ev["node_ids_distinct"] = f["node_id"] != s["node_id"] and None not in (f["node_id"], s["node_id"])
    if not ev["node_ids_distinct"]:
        return AMBIGUOUS, ev, "the two segments do not have distinct nodeIds"
    ok = all(r == "FOUND" for r in ev["by_node_id"]) and all(r == "FOUND" for r in ev["by_signature_only"])
    return (PASS if ok else FAIL), ev, "the two consecutive segments have different nodeIds and are also told apart by their source ranges"


def eval_speed(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    cls = mt.classify(flats["before"], flats["after"])
    hit = _by_id(cls, "speed_changed")
    ev: dict = {"summary": cls["summary"]}
    unreadable = [c["node_id"] for c in flats["after"] if c["speed"] is None]
    if unreadable:
        ev["clips_with_unreadable_speed"] = unreadable[:10]
        return UNSUPPORTED, ev, f"getSpeed() could not be read on {len(unreadable)} clip(s): the speed cannot be verified through this API"
    if not hit:
        dur = [p for p in cls["pairs"] if "duration_changed" in p["changes"] or "trimmed" in p["changes"]]
        ev["clips_with_other_changes"] = [{"node_id": p["node_id_before"], "changes": p["changes"], "speed_after": p["after_clip"]["speed"]} for p in dur]
        if dur:
            return FAIL, ev, "the clip changed length but the READ speed did not change: the readback does not reflect the speed"
        return NOT_TESTED, ev, "no speed change was detected"
    p = hit[0]
    b, a = p["before_clip"], p["after_clip"]
    db, da = int(b["end_ticks"]) - int(b["start_ticks"]), int(a["end_ticks"]) - int(a["start_ticks"])
    ev.update({"clip": {"node_id": p["node_id_before"], "speed_before": b["speed"], "speed_after": a["speed"], "changes": p["changes"]},
               "source_in_out": {"before": [b["in_ticks"], b["out_ticks"]], "after": [a["in_ticks"], a["out_ticks"]]}, "timeline_duration_ticks": {"before": db, "after": da, "ratio": (da / db) if db else None},
               "note": "constant speed only; keyframed speed / time remapping is not covered"})
    ok = a["speed"] is not None and abs(float(a["speed"]) - 0.5) < 0.05
    return (PASS if ok else FAIL), ev, f"getSpeed() reads {a['speed']} after the change (expected 0.5); timeline duration x{ev['timeline_duration_ticks']['ratio']:.2f}"


def eval_reverse(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    cls = mt.classify(flats["before"], flats["after"])
    hit = _by_id(cls, "reverse_changed")
    ev: dict = {"summary": cls["summary"]}
    if any(c["reversed"] is None for c in flats["after"]):
        return UNSUPPORTED, ev, "isSpeedReversed() could not be read on every clip: reverse cannot be verified through this API"
    if not hit:
        return NOT_TESTED, ev, "no reverse change was detected"
    p = hit[0]
    ev["clip"] = {"node_id": p["node_id_before"], "reversed_before": p["before_clip"]["reversed"], "reversed_after": p["after_clip"]["reversed"], "speed_after": p["after_clip"]["speed"], "changes": p["changes"],
                  "note": "plain reverse only; keyframed speed / time remapping is not covered"}
    ok = p["after_clip"]["reversed"] is True
    return (PASS if ok else FAIL), ev, f"isSpeedReversed() reads {p['after_clip']['reversed']}; speed {p['after_clip']['speed']}"


def _undo_summary(cls: dict) -> dict:
    return {"summary": cls["summary"], "restored_by_id": sum(1 for p in cls["pairs"] if p["how"] == "node_id" and p["changes"] == ["unchanged"]), "id_changed": [{"before": p["node_id_before"], "after": p["node_id_after"]}
                                                                                                                                         for p in cls["pairs"] if "node_id_changed" in p["changes"]]}


def eval_undo_move(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    s1, ev1, n1 = eval_single("moved", {"moved"})({}, {"before": flats["before"], "after": flats["after_move"]})
    ev: dict = {"move": {"status": s1, "evidence": ev1, "note": n1}}
    if s1 not in (PASS, FAIL):
        return NOT_TESTED if s1 == NOT_TESTED else MANUAL, ev, "the move step was not clean: " + n1
    cls = mt.classify(flats["before"], flats["after_undo"])
    ev["after_undo"] = _undo_summary(cls)
    clean = cls["summary"]["unchanged"] == cls["summary"]["before"] == cls["summary"]["after"] and not (cls["new"] or cls["deleted"] or cls["ambiguous"])
    if clean:
        return PASS, ev, f"move: {'nodeId kept' if s1 == PASS else 'nodeId CHANGED'}; after Ctrl+Z every clip is back with its original nodeId and position"
    return FAIL, ev, f"move: {'nodeId kept' if s1 == PASS else 'nodeId CHANGED'}; after Ctrl+Z the timeline is NOT identical to before (ids or positions differ: see evidence)"


def eval_undo_split(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    s1, ev1, n1 = eval_split({}, {"before": flats["before"], "after": flats["after_split"]})
    ev: dict = {"split": {"status": s1, "evidence": ev1, "note": n1}}
    if s1 in (NOT_TESTED, MANUAL):
        return s1, ev, "the split step was not clean: " + n1
    cls = mt.classify(flats["before"], flats["after_undo"])
    ev["after_undo"] = _undo_summary(cls)
    clean = cls["summary"]["unchanged"] == cls["summary"]["before"] == cls["summary"]["after"] and not (cls["new"] or cls["deleted"] or cls["ambiguous"])
    orig = ev1.get("original", {}).get("node_id")
    back = [c for c in flats["after_undo"] if c["node_id"] == orig]
    ev["original_id_back"] = bool(back)
    if clean:
        return PASS, ev, f"split: {s1}; after Ctrl+Z the original clip is back with its original nodeId ({orig}) and the pieces are gone"
    return FAIL, ev, "after Ctrl+Z the clip is NOT identical to before (id or range differs: see evidence)"


def eval_reopen(restart: bool) -> Callable:
    def run(snaps: dict, flats: dict) -> tuple[str, dict, str]:
        b, a = flats["before"], flats["after"]
        cls = mt.classify(b, a)
        blind = mt.classify(b, a, trust_node_id=False)
        pb, pa = snaps["before"].get("process"), snaps["after"].get("process")
        ev: dict = {"summary": cls["summary"], "blind_matching_summary": blind["summary"], "sequence_id_before": snaps["before"]["sequence_id"], "sequence_id_after": snaps["after"]["sequence_id"],
                    "sequence_id_changed": snaps["before"]["sequence_id"] != snaps["after"]["sequence_id"], "process_before": pb, "process_after": pa,
                    "id_changed": [{"before": p["node_id_before"], "after": p["node_id_after"], "how_paired": p["how"]} for p in cls["pairs"] if "node_id_changed" in p["changes"]][:20]}
        if restart:
            if pb and pa and pb == pa:
                return NOT_TESTED, ev, "Premiere was NOT restarted (same process id and start time): quit it completely and run `done T14` again"
            ev["restart_verified"] = bool(pb and pa)
        elif pb and pa and pb != pa:
            ev["note_process"] = "Premiere was restarted during T13; the result is a restart result, see T14"
        edits = [p for p in cls["pairs"] if p["changes"] not in (["unchanged"], ["node_id_changed"]) and "node_id_changed" not in p["changes"]]
        if cls["new"] or cls["deleted"] or edits:
            ev["unexpected_edits"] = {"new": len(cls["new"]), "deleted": len(cls["deleted"]), "edited": len(edits)}
            return MANUAL, ev, "the timeline was edited between the snapshots: undo the edits and `begin` again with --redo"
        same = cls["summary"]["unchanged"] == cls["summary"]["before"] == cls["summary"]["after"]
        if same:
            return PASS, ev, f"all {cls['summary']['before']} clips kept their nodeId" + (" across a full restart" if restart else " across save / close / reopen") + (f"; the sequenceID CHANGED" if ev["sequence_id_changed"] else "")
        changed = cls["summary"]["node_id_changed"]
        if blind["ambiguous"]:
            ev["ambiguous_without_ids"] = blind["ambiguous"][:5]
        return FAIL, ev, f"{changed} of {cls['summary']['before']} clips CHANGED nodeId; by signature they were matched back: {blind['summary']['paired']} paired, {blind['summary']['ambiguous_groups']} ambiguous group(s)"
    return run


def _report(snaps: dict, flats: dict) -> dict:
    return ch.full_report(flats["before"], flats["after"], overwrite_explained)


def _clip_row(c: dict) -> dict:
    return {"node_id": c["node_id"], "kind": c["kind"], "track": c["track"], "name": c["name"], "media": c["media"], "in_s": sec(c["in_ticks"]) if c["in_ticks"] is not None else None,
            "out_s": sec(c["out_ticks"]) if c["out_ticks"] is not None else None, "start_s": sec(c["start_ticks"]) if c["start_ticks"] is not None else None,
            "end_s": sec(c["end_ticks"]) if c["end_ticks"] is not None else None}


def _ambiguity(r: dict) -> list[dict]:
    return r["ambiguous"] + [{"kind": "id_changed_unverified", **x} for x in r["ambiguous_identity"]]


def _base_ev(r: dict) -> dict:
    return {"counts": r["counts"], "accounting": r["accounting"]}


def _others(r: dict, allow: set[str]) -> list[str]:
    """Differences that the operation under test does not explain. `allow` names report parts that are fine for this test."""
    out = []
    for key, label in (("added", "added clips"), ("duplicates", "duplicated clips"), ("deleted", "deleted clips"), ("replaced", "replaced clips"), ("changed", "changed clips"), ("splits", "split clips")):
        if key not in allow and r[key]:
            out.append(f"{len(r[key])} {label}")
    return out


def eval_add(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    r = _report(snaps, flats)
    ev = _base_ev(r)
    if not r["accounting"]["closed"]:
        return FAIL, ev, "the probe could not account for every clip of both snapshots (a probe fault, not a result)"
    amb = _ambiguity(r)
    if amb:
        ev["ambiguous"] = amb
        return AMBIGUOUS, ev, f"{len(amb)} case(s) cannot be matched with certainty; see evidence (nothing was guessed)"
    added = r["added"] + r["duplicates"]
    if not added:
        ev["other_changes"] = _others(r, set())
        return NOT_TESTED, ev, "no new clip was detected"
    before_ids = {c["node_id"] for c in flats["before"]}
    ev["new_clips"] = [_clip_row({**a}) | {"copy_of_existing_clip": bool(a.get("copy_of"))} for a in added]
    ev["new_ids_not_seen_before"] = all(a["node_id"] not in before_ids for a in added)
    ev["new_ids_distinct"] = len({a["node_id"] for a in added}) == len(added) and None not in {a["node_id"] for a in added}
    bad = _others(r, {"added", "duplicates", "changed"})
    ev["collateral_overwrite"] = r["collateral_overwrite"]
    unexplained = [c for c in r["changed"]]
    if bad or unexplained or r["collateral_overwrite"]["unexplained_changes"]:
        ev["unexpected"] = bad + [f"clip {c['node_id']}: {c['changes']}" for c in unexplained]
        return MANUAL, ev, "other changes that adding clips does not explain (" + "; ".join(ev["unexpected"]) + "): undo them and `begin` again with --redo"
    if not ev["new_ids_not_seen_before"] or not ev["new_ids_distinct"]:
        return FAIL, ev, "a new clip carries a nodeId that already existed before, or two new clips share one: the id does not identify new clips"
    return PASS, ev, f"{len(added)} new clip(s) recognised, each with its own new nodeId: " + ", ".join(a["node_id"] for a in added)


def eval_delete(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    r = _report(snaps, flats)
    ev = _base_ev(r)
    if not r["accounting"]["closed"]:
        return FAIL, ev, "the probe could not account for every clip of both snapshots (a probe fault, not a result)"
    amb = _ambiguity(r)
    if amb:
        ev["ambiguous"] = amb
        return AMBIGUOUS, ev, "a clip lost its nodeId but an identical clip exists: it may have been moved or deleted+added; see evidence (nothing was guessed)"
    if not r["deleted"]:
        ev["other_changes"] = [{"node_id": c["node_id"], "changes": c["changes"]} for c in r["changed"]]
        return NOT_TESTED, ev, "no clip disappeared" + ("; the differences found are moves/trims, not deletions" if r["changed"] else "")
    bad = _others(r, {"deleted"})
    unexplained = r["changed"]
    if bad or unexplained:
        ev["unexpected"] = bad + [f"clip {c['node_id']}: {c['changes']}" for c in unexplained]
        return MANUAL, ev, "other changes that deleting does not explain (" + "; ".join(ev["unexpected"]) + "): undo them and `begin` again with --redo"
    after_ids = {c["node_id"] for c in flats["after"]}
    ev["deleted_clips"] = [_clip_row(d) for d in r["deleted"]]
    ev["deleted_ids_absent_after"] = all(d["node_id"] not in after_ids for d in r["deleted"])
    ev["ripple"] = {"later_clips_shifted": r["rippled"], "kind": "ripple delete" if r["rippled"] else "plain delete (gap left)"}
    return PASS, ev, f"{len(r['deleted'])} clip(s) disappeared ({', '.join(d['node_id'] for d in r['deleted'])}); " + ("ripple: " + str(len(r["rippled"])) + " later clip(s) shifted by the removed length" if r["rippled"] else "no other clip changed")


def eval_replace(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    r = _report(snaps, flats)
    ev = _base_ev(r)
    if not r["accounting"]["closed"]:
        return FAIL, ev, "the probe could not account for every clip of both snapshots (a probe fault, not a result)"
    amb = _ambiguity(r)
    if amb:
        ev["ambiguous"] = amb
        return AMBIGUOUS, ev, "which clip replaced which cannot be decided with certainty; see evidence (nothing was guessed)"
    if not r["replaced"]:
        ev["other_changes"] = _others(r, set())
        return NOT_TESTED, ev, "no replacement was detected (no clip changed its file in place, and no vanished clip has a new clip of another file over it)"
    bad = _others(r, {"replaced"})
    if bad:
        ev["unexpected"] = bad
        return MANUAL, ev, "other changes that a replacement does not explain (" + "; ".join(bad) + "): undo them and `begin` again with --redo"
    ev["replacements"] = [{"how": x["how"], "node_id_reused": x["node_id_reused"], "old": _clip_row(x["old"]), "new": _clip_row(x["new"])} for x in r["replaced"]]
    reused = [x for x in r["replaced"] if x["node_id_reused"]]
    ev["node_id_reused_by_premiere"] = bool(reused)
    ev["identity_key_must_include_media"] = bool(reused)
    note = f"{len(r['replaced'])} replacement(s) recognised: old file and new file told apart"
    if reused:
        note += f"; Premiere REUSED the nodeId ({reused[0]['old']['node_id']}) for the new footage: nodeId alone does not identify the footage, the key must also include the file and In/Out"
    else:
        note += "; the new clip has a new nodeId and was paired with the old one by its place on the timeline"
    return PASS, ev, note


def eval_multi(snaps: dict, flats: dict) -> tuple[str, dict, str]:
    r = _report(snaps, flats)
    c = r["counts"]
    ev = _base_ev(r)
    ev.update({"added": [_clip_row(a) | {"copy_of_existing_clip": bool(a.get("copy_of"))} for a in r["added"] + r["duplicates"]], "deleted": [_clip_row(d) for d in r["deleted"]],
               "replaced": [{"node_id_reused": x["node_id_reused"], "old": _clip_row(x["old"]), "new": _clip_row(x["new"])} for x in r["replaced"]],
               "changed": [{"node_id": x["node_id"], "changes": x["changes"], "before": _clip_row(x["before"]), "after": _clip_row(x["after"])} for x in r["changed"]],
               "splits": [{"original": _clip_row(s["original"]), "original_id_kept_by_a_piece": s["original_id_kept_by_a_piece"], "pieces": [_clip_row(p) for p in s["pieces"]], "piece_ids_distinct": s["piece_ids_distinct"]} for s in r["splits"]],
               "rippled": r["rippled"], "collateral_overwrite": r["collateral_overwrite"], "unchanged_clips": r["unchanged"]})
    if not r["accounting"]["closed"]:
        return FAIL, ev, f"{r['accounting']['before_clips'] - r['accounting']['before_accounted']} clip(s) of the first snapshot and {r['accounting']['after_clips'] - r['accounting']['after_accounted']} of the second could not be accounted for (a probe fault)"
    if not any(c.get(k) for k in ("added", "deleted", "replaced", "split", "moved", "trimmed", "track_changed", "speed_changed", "reverse_changed", "renamed", "rippled", "collateral_overwrite", "ambiguous")):
        return NOT_TESTED, ev, "no change was detected between the two snapshots"
    amb = _ambiguity(r)
    if amb:
        ev["ambiguous"] = amb
        return AMBIGUOUS, ev, f"{len(amb)} case(s) cannot be matched with certainty (listed in the evidence); all other changes are reported; nothing was guessed"
    exp = snaps.get("_expect")
    summary = ", ".join(f"{k}={v}" for k, v in c.items() if v and k not in ("duplicates", "id_changed_unverified"))
    if exp:
        diff = {k: {"expected": v, "found": c.get(k, 0)} for k, v in exp.items() if c.get(k, 0) != v}
        ev["expectation"] = {"given": exp, "mismatch": diff}
        if diff:
            return FAIL, ev, "the counts found differ from --expect: " + "; ".join(f"{k}: expected {d['expected']}, found {d['found']}" for k, d in diff.items()) + f"  (found: {summary})"
    return PASS, ev, f"every clip is accounted for ({r['accounting']['before_clips']} before, {r['accounting']['after_clips']} after); changes found: {summary}" + ("; matches --expect" if exp else "")


EVALUATORS: dict[str, Callable] = {
    "T15": eval_add, "T16": eval_delete, "T17": eval_replace, "T18": eval_multi,
    "T01": eval_single("moved", {"moved"}), "T02": eval_single("trimmed", {"trimmed", "moved", "duration_changed"}, _trim_extra), "T03": eval_single("track_changed", {"moved", "track_changed"}, _track_extra),
    "T04": eval_duplicate("alt"), "T05": eval_duplicate("paste"), "T06": eval_split, "T07": eval_identical, "T08": eval_adjacent, "T09": eval_speed, "T10": eval_reverse,
    "T11": eval_undo_move, "T12": eval_undo_split, "T13": eval_reopen(False), "T14": eval_reopen(True),
}


# ============================================================================ the session on disk
class Session:
    def __init__(self, folder: Path, link: Optional[Link] = None, *, process_info: Callable[[], Optional[dict]] = premiere_process, sleep: Callable[[float], None] = time.sleep):
        self.dir = Path(folder)
        self.file = self.dir / "session.json"
        self.link = link
        self.process_info = process_info
        self.sleep = sleep
        self.state: dict = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}

    # ---- disk
    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.file)

    def write_snapshot(self, test_id: str, phase: str, data: dict) -> str:
        folder = self.dir / "snapshots"
        folder.mkdir(parents=True, exist_ok=True)
        base = f"{now_utc()}_{test_id}_{phase}"
        path, n = folder / f"{base}.json", 1
        while path.exists():  # never overwrite
            path = folder / f"{base}_{n}.json"
            n += 1
        with open(path, "x", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
        return str(path)

    def load_snapshot(self, path: str) -> dict:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        d["file"] = str(path)
        return d

    # ---- live reading
    def _connect(self) -> None:
        if self.link is None:
            raise SessionError("no_link", "no link to Premiere")
        self.link.connect()

    def read_live(self, test_id: str, phase: str, *, allow_sequence_change: bool = False, lock: bool = False) -> dict:
        """One live snapshot of the allowed project. Raises SessionError (never returns a made-up or partial snapshot as good)."""
        allowed = self.state["allowed_project"]
        try:
            self._connect()
            ping = self.link.call("ping")
        except ProbeError as e:
            raise SessionError("premiere_unreachable", f"cannot reach Premiere / the ANM panel: {e.message}") from None
        if norm_path(ping.get("project_path") or "") != norm_path(allowed):
            raise SessionError("wrong_project", f"Premiere has {ping.get('project_path') or 'no project'} open; the session only reads {allowed}. Open the allowed project and run the command again")
        expect = None if (lock or allow_sequence_change or not self.state.get("sequence_id")) else self.state["sequence_id"]
        pages, header = [], None
        try:
            first = self.link.call("readLive", {"allow_project": allowed, "expect_sequence_id": expect, "track": "V", "index": 0})
            header = first
            pages.append(first)
            for kind, n in (("V", first["video_track_count"]), ("A", first["audio_track_count"])):
                for i in range(n):
                    if kind == "V" and i == 0:
                        continue
                    p = self.link.call("readLive", {"allow_project": allowed, "expect_sequence_id": first.get("sequence_id") if isinstance(first.get("sequence_id"), str) else expect, "track": kind, "index": i})
                    if p.get("sequence_id") != first.get("sequence_id"):
                        raise SessionError("sequence_changed_during_read", "the active sequence changed while the snapshot was being read")
                    pages.append(p)
        except ProbeError as e:
            msg = e.message
            if "WRONG_SEQUENCE" in msg:
                raise SessionError("wrong_sequence", f"the open sequence is not the locked one ({msg}). Open the locked sequence '{self.state.get('sequence_name')}' and run the command again") from None
            if "NO_ACTIVE_SEQUENCE" in msg:
                raise SessionError("no_sequence", f"no sequence is open in the allowed project. Open the sequence '{self.state.get('sequence_name')}' (double-click it in the Project panel)") from None
            if "WRONG_PROJECT" in msg or "NO_PROJECT" in msg:
                raise SessionError("wrong_project", msg) from None
            raise SessionError("readback_error", f"reading the timeline failed: {msg}") from None
        tracks = [t for p in pages for t in p["tracks"]]
        errors: dict[str, int] = {}
        for p in pages:
            for k, v in (p.get("field_errors") or {}).items():
                errors[k] = errors.get(k, 0) + v
        expected = sum(t["num_items"] for t in tracks if isinstance(t["num_items"], int))
        read = sum(t["clips_read"] for t in tracks)
        merged = {k: v for k, v in header.items() if k != "tracks"}
        merged.update({"tracks": tracks, "clips_expected": expected, "clips_read": read, "field_errors": errors})
        flat = an.flatten(merged)
        core_missing = sorted(k for k in errors if k in CORE_FIELDS)
        unreadable = sorted(errors)
        complete = (expected == read) and all(isinstance(t["num_items"], int) for t in tracks) and not core_missing and all(not t["read_errors"] for t in tracks)
        seq_id, seq_name = header.get("sequence_id"), header.get("name")
        if isinstance(seq_id, dict) or not seq_id:
            raise SessionError("readback_error", "the sequence id could not be read, so the snapshot cannot be tied to a sequence")
        changed_id = False
        locked = self.state.get("sequence_id")
        if locked and seq_id != locked and not lock:
            if allow_sequence_change and seq_name == self.state.get("sequence_name"):
                changed_id = True
            else:
                raise SessionError("wrong_sequence", f"the open sequence ({seq_name}, {seq_id}) is not the locked one ({self.state.get('sequence_name')}, {locked})")
        snap = {"meta": {"session": self.state.get("session_id"), "test_id": test_id, "phase": phase, "taken_at": datetime.now(timezone.utc).isoformat(), "source": "live Premiere API (readLive)",
                         "probe_version": header.get("probe_version"), "link_calls": self.link.calls[-(len(pages) + 2):]},
                "project_path": header.get("project_path"), "sequence_id": seq_id, "sequence_name": seq_name, "sequence_id_changed_from_lock": changed_id,
                "process": self.process_info(),
                "readback": {"clips_expected": expected, "clips_read": read, "readback_complete": complete, "unreadable_fields": unreadable, "core_fields_missing": core_missing,
                             "tracks": [{"kind": t["kind"], "index": t["index"], "id": t.get("id"), "muted": t.get("muted"), "clips": t["num_items"], "read": t["clips_read"], "read_errors": t["read_errors"]} for t in tracks]},
                "clips": flat, "raw_tracks": tracks}
        snap["file"] = self.write_snapshot(test_id, phase, snap)
        if not complete:
            raise SessionError("readback_incomplete", f"only {read} of {expected} clips were read, or core fields are missing {core_missing}; the snapshot was saved as {snap['file']} but is NOT used. Run the command again", )
        return snap

    def wait_and_read(self, test_id: str, phase: str, seconds: float, **kw: Any) -> dict:
        """Used after a close / restart: poll until the allowed project and a sequence can be read (Premiere and the panel take time to come back)."""
        end = time.time() + seconds
        last: Optional[SessionError] = None
        while True:
            try:
                return self.read_live(test_id, phase, **kw)
            except SessionError as e:
                last = e
                if e.code not in ("premiere_unreachable", "wrong_project", "no_sequence"):
                    raise
                if time.time() > end:
                    raise SessionError(e.code, f"{e.message} (waited {seconds:g} s)") from None
                print(f"  waiting for Premiere ({e.code}) ...")
                self.sleep(5)

    # ---- commands
    def start(self, allow_project: str) -> dict:
        if not allow_project or not os.path.isabs(allow_project):
            raise SessionError("allow_project_required", "--allow-project must be an ABSOLUTE path to the project copy (File > Save As)")
        if not Path(allow_project).exists():
            raise SessionError("project_not_found", f"{allow_project} does not exist")
        if self.state:
            raise SessionError("session_exists", f"a session already exists in {self.dir}")
        self.state = {"session_id": self.dir.name, "created": datetime.now(timezone.utc).isoformat(), "allowed_project": allow_project, "allowed_project_norm": norm_path(allow_project),
                      "sequence_id": None, "sequence_name": None, "tests": {}, "baseline": None, "notes": []}
        snap = self.read_live("baseline", "baseline", lock=True)
        self.state.update({"sequence_id": snap["sequence_id"], "sequence_name": snap["sequence_name"], "baseline": snap["file"]})
        self.save()
        return snap

    def status_rows(self) -> list[dict]:
        rows = []
        for tid in ORDER:
            t = self.state["tests"].get(tid)
            rows.append({"id": tid, "title": TESTS[tid]["title"], "status": t["status"] if t else NOT_TESTED, "stage": (t or {}).get("stage"), "note": (t or {}).get("note", "")})
        return rows

    def begin(self, tid: str, redo: bool = False) -> str:
        if tid not in TESTS:
            raise SessionError("unknown_test", f"unknown test {tid}; valid: {', '.join(ORDER)}")
        cur = self.state["tests"].get(tid)
        if cur and cur["status"] in FINAL and not redo:
            raise SessionError("already_done", f"{tid} already has a result ({cur['status']}); use --redo to repeat it (the old snapshots are kept)")
        if cur and cur.get("stage") not in (None, "done") and cur["status"] not in FINAL and not redo:
            raise SessionError("in_progress", f"{tid} is in progress; run `done {tid}`, or `begin {tid} --redo` to start it over")
        before = self.read_live(tid, TESTS[tid]["phases"][0])
        hist = (cur or {}).get("history", []) + ([{"status": cur["status"], "note": cur.get("note"), "snapshots": cur.get("snapshots")}] if cur else [])
        self.state["tests"][tid] = {"status": MANUAL, "stage": 1, "snapshots": {TESTS[tid]["phases"][0]: before["file"]}, "note": "waiting for the manual operation", "history": hist,
                                    "started": datetime.now(timezone.utc).isoformat()}
        self.save()
        return instructions(tid, before["clips"], 0)

    def done(self, tid: str, expect: Optional[dict] = None) -> tuple[str, str]:
        t = self.state["tests"].get(tid)
        if not t:
            raise SessionError("not_started", f"run `begin {tid}` first")
        phases = TESTS[tid]["phases"]
        idx = t["stage"]
        if idx >= len(phases):
            raise SessionError("already_done", f"{tid} is finished")
        phase = phases[idx]
        try:
            if tid in WAIT_TESTS:
                snap = self.wait_and_read(tid, phase, WAIT_TESTS[tid], allow_sequence_change=tid in SEQUENCE_ID_MAY_CHANGE)
            else:
                snap = self.read_live(tid, phase, allow_sequence_change=tid in SEQUENCE_ID_MAY_CHANGE)
        except SessionError as e:
            t["status"], t["note"] = READBACK_ERROR, e.message  # retryable: the before snapshot and the stage are kept
            self.save()
            raise
        t["snapshots"][phase] = snap["file"]
        if snap.get("sequence_id_changed_from_lock"):  # T13/T14: Premiere gave the sequence a new id; later snapshots lock to it, and the change is reported
            self.state["notes"].append(f"{tid}: sequenceID changed from {self.state['sequence_id']} to {snap['sequence_id']}")
            self.state["sequence_id"] = snap["sequence_id"]
        t["stage"] = idx + 1
        if t["stage"] < len(phases):
            t["status"], t["note"] = MANUAL, "waiting for the next manual step"
            self.save()
            first = self.load_snapshot(t["snapshots"][phases[0]])
            return MANUAL, instructions(tid, first["clips"], t["stage"])
        snaps = {ph: self.load_snapshot(p) for ph, p in t["snapshots"].items()}
        flats = {ph: s["clips"] for ph, s in snaps.items()}
        if expect:
            t["expect"] = expect
            snaps["_expect"] = expect
        status, evidence, note = EVALUATORS[tid](snaps, flats)
        if status in (NOT_TESTED, MANUAL):  # not a result yet: stay on the last stage so `done` can be repeated after the operation is (re)done
            t["stage"] = len(phases) - 1
            t["snapshots"].pop(phases[-1], None)
        t.update({"status": status, "note": note, "evidence": evidence, "finished": datetime.now(timezone.utc).isoformat()})
        self.save()
        return status, note

    def reevaluate(self, tid: str) -> tuple[str, str]:
        """Evaluate again from SAVED live snapshots (the test's 'before' and the newest complete 'after' file on disk). No new reading of Premiere; two-phase tests only."""
        t = self.state["tests"].get(tid)
        phases = TESTS[tid]["phases"]
        if not t or len(phases) != 2 or phases[0] not in t.get("snapshots", {}):
            raise SessionError("cannot_reevaluate", f"{tid} has no saved 'before' snapshot to evaluate from, or it is a multi-step test")
        before = self.load_snapshot(t["snapshots"][phases[0]])
        files = sorted((self.dir / "snapshots").glob(f"*_{tid}_{phases[1]}*.json"))
        after = None
        for f in reversed(files):
            cand = self.load_snapshot(str(f))
            if (cand["meta"]["taken_at"] >= before["meta"]["taken_at"] and cand["sequence_id"] == before["sequence_id"] and cand["project_path"] == before["project_path"]
                    and cand["readback"]["readback_complete"]):
                after = cand
                break
        if after is None:
            raise SessionError("no_saved_after", f"no complete saved '{phases[1]}' snapshot of {tid} newer than its 'before' snapshot")
        snaps = {phases[0]: before, phases[1]: after}
        flats = {k: v["clips"] for k, v in snaps.items()}
        if t.get("expect"):
            snaps["_expect"] = t["expect"]
        status, evidence, note = EVALUATORS[tid](snaps, flats)
        note += f"  [re-evaluated from saved snapshots {Path(before['file']).name} and {Path(after['file']).name}; Premiere was not read again]"
        t.setdefault("history", []).append({"status": t["status"], "note": t.get("note"), "snapshots": dict(t.get("snapshots", {}))})
        t["snapshots"][phases[1]] = after["file"]
        t.update({"status": status, "note": note, "evidence": evidence, "finished": datetime.now(timezone.utc).isoformat(), "stage": len(phases) if status in FINAL else len(phases) - 1})
        self.save()
        return status, note

    def skip(self, tid: str, reason: str) -> None:
        self.state["tests"][tid] = {"status": NOT_TESTED, "stage": None, "note": f"skipped: {reason}", "snapshots": {}, "history": []}
        self.save()

    # ---- report
    def answers(self) -> list[dict]:
        T = self.state["tests"]
        st = lambda i: T.get(i, {}).get("status", NOT_TESTED)  # noqa: E731
        ev = lambda i: T.get(i, {}).get("evidence", {})  # noqa: E731
        base = self.load_snapshot(self.state["baseline"]) if self.state.get("baseline") else None
        out = []
        uniq = base and all(c["node_id"] is not None for c in base["clips"]) and len({c["node_id"] for c in base["clips"]}) == len(base["clips"])
        out.append({"q": "1. Is nodeId unique for each clip instance?", "a": ("YES in the baseline: " + f"{len(base['clips'])} clips, {len({c['node_id'] for c in base['clips']})} distinct ids" if uniq else "NOT shown unique in the baseline") if base else "NOT_TESTED",
                    "tests": ["baseline", "T04", "T05", "T07"]})
        mv = [i for i in ("T01", "T02", "T03") if st(i) in FINAL]
        out.append({"q": "2. Does it survive Move, Trim and Change Track?", "a": "; ".join(f"{i}: {st(i)}" for i in ("T01", "T02", "T03")), "tests": ["T01", "T02", "T03"], "complete": len(mv) == 3})
        out.append({"q": "3. Do Alt-drag and Copy/Paste allocate new ids?", "a": f"T04 (Alt-drag): {st('T04')}, copy id new: {ev('T04').get('copy_has_new_id')}; T05 (Ctrl+C/V): {st('T05')}, copy id new: {ev('T05').get('copy_has_new_id')}; "
                    f"copy name identical to original: {ev('T04').get('copy_name_same_as_original')} / {ev('T05').get('copy_name_same_as_original')}", "tests": ["T04", "T05"]})
        out.append({"q": "4. How do Split and Undo affect ids?", "a": f"T06 split: {st('T06')} ({T.get('T06', {}).get('note', '-')}); T11 undo move: {st('T11')}; T12 undo split: {st('T12')}", "tests": ["T06", "T11", "T12"]})
        out.append({"q": "5. Does nodeId survive Save / Reopen?", "a": f"T13: {st('T13')} - {T.get('T13', {}).get('note', 'not run')}", "tests": ["T13"]})
        out.append({"q": "6. Does nodeId survive a Premiere restart?", "a": f"T14: {st('T14')} - {T.get('T14', {}).get('note', 'not run')}", "tests": ["T14"]})
        out.append({"q": "7. Can two clips with the same file and the same source In/Out be told apart?", "a": f"T07: {st('T07')} - {T.get('T07', {}).get('note', 'not run')}; T08 adjacent segments: {st('T08')}", "tests": ["T07", "T08"]})
        amb = [i for i in ORDER if st(i) == AMBIGUOUS]
        out.append({"q": "8. Is there a case that needs user confirmation because of ambiguity?", "a": ("YES: " + ", ".join(amb)) if amb else ("No ambiguity was recorded" if any(st(i) in FINAL for i in ORDER) else "NOT_TESTED"), "tests": amb})
        out.append({"q": "9. Are speed and reverse read correctly?", "a": f"T09 speed 50%: {st('T09')} - {T.get('T09', {}).get('note', 'not run')}; T10 reverse: {st('T10')} - {T.get('T10', {}).get('note', 'not run')}. Keyframed speed ramps / time remapping were NOT tested.", "tests": ["T09", "T10"]})
        out.append({"q": "10. Which identification method for the Picture Lock MVP?", "a": self.recommendation(), "tests": ORDER})
        return out

    def recommendation(self) -> str:
        T = self.state["tests"]
        st = lambda i: T.get(i, {}).get("status", NOT_TESTED)  # noqa: E731
        session_ops = ("T01", "T02", "T03", "T04", "T06")
        persist = ("T13", "T14")
        missing = [i for i in session_ops + persist + ("T07",) if st(i) not in FINAL]
        failed = [i for i in session_ops + persist if st(i) == FAIL]
        ambiguous = st("T07") == AMBIGUOUS
        if missing:
            return ("NOT DECIDED: these tests have no final result yet: " + ", ".join(missing) + ". Until then use signature (file + In/Out + position + order) with user confirmation, and treat nodeId only as a hint. "
                    "TrackItem.name cannot be judged by this read-only session (writing a name needs the scratch mode).")
        if ambiguous:
            return "Use signature + position + order with user confirmation: identical clips could not be told apart by nodeId."
        if failed:
            persist_failed = [i for i in failed if i in persist]
            if persist_failed and not [i for i in failed if i in session_ops]:
                return ("nodeId is reliable only WITHIN a Premiere session (it survives Move/Trim/Change Track/duplicate/split) but did not survive " + ", ".join(persist_failed) + ". "
                        "Picture Lock must therefore re-identify clips after a reopen/restart by signature (file + In/Out + position + order) with user confirmation when ambiguous, and use nodeId only inside one session. "
                        "TrackItem.name as a durable label is not judged here (needs the scratch write test).")
            return "Do not use nodeId as the key: it changed on " + ", ".join(failed) + ". Use signature + position + order with user confirmation. TrackItem.name is not judged here (needs the scratch write test)."
        return ("nodeId survived every tested operation including save/reopen and restart: use nodeId as the primary key of a clip instance with signature (file + In/Out + start + track) as a consistency check, "
                "and ask the user only when the two disagree. TrackItem.name is not judged here (needs the scratch write test).")

    def report(self) -> tuple[Path, Path]:
        rows = self.status_rows()
        results = {"session": self.state.get("session_id"), "allowed_project": self.state.get("allowed_project"), "sequence_id": self.state.get("sequence_id"), "sequence_name": self.state.get("sequence_name"),
                   "generated": datetime.now(timezone.utc).isoformat(), "tests": {tid: {k: v for k, v in self.state["tests"].get(tid, {"status": NOT_TESTED}).items() if k != "history"} for tid in ORDER},
                   "answers": self.answers(), "recommendation": self.recommendation()}
        rj = self.dir / "results.json"
        rj.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
        L = ["# Premiere read-only session report", "", f"- Session: {results['session']}  |  generated {results['generated']}", f"- Project (allowed, read-only): `{results['allowed_project']}`",
             f"- Sequence (locked): {results['sequence_name']} `{results['sequence_id']}`", "",
             "Every snapshot was read live from Premiere through the CEP panel; nothing was written, saved or switched. PASS/FAIL below were measured on the real Premiere in this session. "
             "Statuses: PASS, FAIL, AMBIGUOUS, UNSUPPORTED, NOT_TESTED, MANUAL_REQUIRED (waiting for you), READBACK_ERROR (the read failed; repeat `done`).", "",
             "## Tests", "", "| id | test | status | note |", "|---|---|---|---|"]
        for r in rows:
            L.append(f"| {r['id']} | {r['title']} | {r['status']} | {str(r['note']).replace('|', '/')} |")
        L += ["", "## Answers", ""]
        for a in results["answers"]:
            L += [f"**{a['q']}**", "", a["a"], ""]
        L += ["## Free editing (T15-T18)", ""]
        for tid in ("T15", "T16", "T17", "T18"):
            t = self.state["tests"].get(tid, {})
            c = (t.get("evidence") or {}).get("counts")
            L.append(f"- **{tid}** {TESTS[tid]['title']}: {t.get('status', NOT_TESTED)}" + (f" - {t['note']}" if t.get("note") else "") + (f"  (counts: { {k: v for k, v in c.items() if v} })" if c else ""))
        L += ["", "## Evidence", ""]
        for tid in ORDER:
            t = self.state["tests"].get(tid)
            if not t:
                continue
            L += [f"### {tid} {TESTS[tid]['title']} - {t['status']}", "", t.get("note", ""), ""]
            if t.get("snapshots"):
                L += ["Snapshots: " + ", ".join(f"{k}=`{Path(v).name}`" for k, v in t["snapshots"].items()), ""]
            if t.get("evidence"):
                L += ["```json", json.dumps(t["evidence"], indent=1, ensure_ascii=False)[:5000], "```", ""]
        L += ["## Limits", "", "- Read-only mode cannot show that a clip NAME can be written or that a written name survives; that needs the scratch write test.",
              "- SFX Preview (audio track, cues, mute) is not tested here: see the scratch mode.", "- Speed ramps and keyframed time remapping are not covered by T09/T10.", ""]
        md = self.dir / "REPORT.md"
        md.write_text("\n".join(L), encoding="utf-8")
        return md, rj
