"""The probe stages. Each stage records ONE result: PASS / FAIL / UNSUPPORTED / NOT_TESTED / MANUAL_REQUIRED, with raw evidence.

For the identity stages (S13-S19) PASS means "the clip kept its nodeId across the operation" and FAIL means "the nodeId CHANGED": both are measurements.
Stages that change the Timeline run only on the scratch project (probe.jsx refuses anything else).
"""
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Optional

import analysis as an
from analysis import FAIL, MANUAL, NOT_TESTED, PASS, UNSUPPORTED
from link import Link, ProbeError
from media import LAYOUT, make_media

CORE_FIELDS = ["node_id", "start", "end", "in_point", "out_point"]
ALL_FIELDS = ["node_id", "name", "start", "end", "in_point", "out_point", "duration", "disabled", "speed", "reversed", "media_type", "linked_count"]
PERF_SIZES = [50, 100, 200, 300]
SLOW_READ_SECONDS = 60.0  # a read slower than this stops the performance ladder: never wait it out


_TITLE_PS = (
    "Add-Type -AssemblyName UIAutomationClient; "
    "$ids = @(Get-Process 'Adobe Premiere Pro' -ErrorAction SilentlyContinue | ForEach-Object { $_.Id }); "
    "$root = [System.Windows.Automation.AutomationElement]::RootElement; "
    "foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)) { "
    "if ($ids -contains $w.Current.ProcessId -and $w.Current.ClassName -eq 'Premiere Pro' -and $w.Current.Name) { $w.Current.Name; break } }"
)


def premiere_window_title() -> Optional[str]:
    """Title of Premiere's main window (Windows UI Automation; Get-Process often returns an empty title for Premiere). Premiere appends a star while the project has unsaved changes."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", _TITLE_PS], capture_output=True, text=True, timeout=40).stdout.strip()
        return out or None
    except Exception:
        return None


def sha256_of(path: Path) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _norm(p: Optional[str]) -> str:
    return (p or "").replace(chr(92), "/").lower()


def switch_decision(project_path: Optional[str], scratch: Path, title: Optional[str], switch_project: bool, confirm_saved: bool) -> dict:
    """May the probe leave the open project for its scratch project? It never saves or discards anything, so the open project must have no unsaved changes."""
    sc = _norm(str(scratch)) + "/"
    pp = _norm(project_path)
    info: dict = {"project_path": project_path, "window_title": title, "dirty": None, "allowed": False, "reason": ""}
    if not pp:
        info.update(allowed=True, reason="no project is open")
        return info
    if pp.startswith(sc):
        info.update(allowed=True, reason="the scratch project is already open")
        return info
    if not switch_project:
        info["reason"] = "another project is open; pass --switch-project to run the writing tests (it is never saved, modified or closed by the probe)"
        return info
    if title is None:
        if confirm_saved:
            info.update(allowed=True, reason="window title unreadable; proceeding because --confirm-original-saved was given")
        else:
            info["reason"] = "cannot read Premiere's window title, so unsaved changes cannot be ruled out. Save the project yourself (Ctrl+S), then add --confirm-original-saved"
        return info
    dirty = title.rstrip().endswith("*")
    info["dirty"] = dirty
    if dirty:
        info["reason"] = ("the open project HAS UNSAVED CHANGES (the window title ends with a star). Save it or close it yourself in Premiere first; "
                          "the probe will not save or discard anything")
        return info
    info.update(allowed=True, reason="the open project has no unsaved changes; it will not be touched and is reopened at the end")
    return info


class Probe:
    def __init__(self, link: Link, out_dir: Path, scratch: Path, *, interactive: bool, mutating: bool, switch_project: bool, only: Optional[set[str]] = None, perf_max: int = 300,
                 window_title: Callable[[], Optional[str]] = premiere_window_title, confirm_saved: bool = False, restore_now: bool = False,
                 cue_plan: Optional[Path] = None, plan_action: Optional[str] = None, target_project: Optional[Path] = None, sequence_id: Optional[str] = None,
                 label_prefix: str = "ANMPROBE_CUE|", real_track: Optional[int] = None, own_unsaved: Optional[Path] = None):
        self.window_title, self.confirm_saved, self.restore_now = window_title, confirm_saved, restore_now
        self.target_project, self.sequence_id, self.label_prefix, self.real_track = target_project, sequence_id, label_prefix, real_track
        self.own_unsaved = own_unsaved      # sidecar of a placement made in this session: unsaved changes are accepted when they are exactly that placement
        self.cue_plan, self.plan_action = cue_plan, plan_action   # plan_action: 'place' | 'remove' (a real SFX plan on the scratch project, see run_plan)
        self.link, self.out, self.scratch = link, Path(out_dir), Path(scratch)
        self.raw = self.out / "raw"
        self.raw.mkdir(parents=True, exist_ok=True)
        self.interactive, self.mutating, self.switch_project, self.only, self.perf_max = interactive, mutating, switch_project, only, perf_max
        self.state_file = self.out / "state.json"
        self.state: dict[str, Any] = {"pending": {}, "original_project": None, "meta": {}}
        self.results: dict[str, dict] = {}
        self.perf: list[dict] = []
        self.media: dict[str, str] = {}
        if self.state_file.exists():
            saved = json.loads(self.state_file.read_text(encoding="utf-8"))
            self.state, self.results, self.perf = saved["state"], saved["results"], saved.get("perf", [])

    # ------------------------------------------------------------ bookkeeping
    def save(self) -> None:
        self.state_file.write_text(json.dumps({"state": self.state, "results": self.results, "perf": self.perf}, indent=1, ensure_ascii=False), encoding="utf-8")

    def rec(self, rid: str, title: str, kind: str, status: str, evidence: Optional[dict] = None, note: str = "", instructions: str = "") -> None:
        self.results[rid] = {"title": title, "kind": kind, "status": status, "evidence": evidence or {}, "note": note, "instructions": instructions}
        self.save()
        print(f"  [{status:<15}] {rid} {title}" + (f" - {note}" if note else ""))

    def done(self, rid: str) -> bool:
        return self.results.get(rid, {}).get("status") in (PASS, FAIL, UNSUPPORTED)

    def wanted(self, rid: str) -> bool:
        return (not self.only or rid in self.only) and not self.done(rid)

    def dump(self, name: str, data: Any) -> str:
        p = self.raw / f"{name}.json"
        p.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        return str(p)

    def call(self, cmd: str, args: Optional[dict] = None) -> Any:
        return self.link.call(cmd, {"scratch": str(self.scratch).replace("\\", "/"), **(args or {})})

    # ------------------------------------------------------------ reading
    def snapshot(self, label: str) -> tuple[dict, list[dict]]:
        """Read the whole active sequence one track per call (keeps each call small) and merge. The raw JSON is kept on disk."""
        first = self.link.call("readSequence", {"track": "V", "index": 0})
        merged = {k: first[k] for k in first if k != "tracks"}
        merged["tracks"] = list(first["tracks"])
        for kind, n in (("V", first["video_track_count"]), ("A", first["audio_track_count"])):
            for i in range(n):
                if kind == "V" and i == 0:
                    continue
                part = self.link.call("readSequence", {"track": kind, "index": i})
                merged["tracks"] += part["tracks"]
                for k, v in part.get("field_errors", {}).items():
                    merged.setdefault("field_errors", {})
                    merged["field_errors"][k] = merged["field_errors"].get(k, 0) + v
                merged["elapsed_ms"] = merged.get("elapsed_ms", 0) + part.get("elapsed_ms", 0)
        merged["clips_expected"] = sum(t["num_items"] for t in merged["tracks"] if isinstance(t["num_items"], int))
        merged["clips_read"] = sum(t["clips_read"] for t in merged["tracks"])
        merged["complete"] = merged["clips_expected"] == merged["clips_read"] and all(isinstance(t["num_items"], int) for t in merged["tracks"])
        self.dump(f"snapshot_{label}", merged)
        return merged, an.flatten(merged)

    def target(self, flat: list[dict], suffix: str = "target.mp4") -> dict:
        found = an.by_media(flat, suffix)
        if len(found) != 1:
            raise ProbeError("target_not_unique", f"expected exactly one clip of {suffix}, found {len(found)}")
        return found[0]

    def reconnect(self, seconds: float = 120.0) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            try:
                self.link.connect()
                self.link.call("ping")
                return True
            except Exception:
                time.sleep(3)
        return False

    def ask(self, instructions: str) -> bool:
        print("\n" + instructions + "\n")
        if not self.interactive:
            return False
        ans = input("Do the steps in Premiere, then press Enter to continue (type 'skip' to skip this test): ").strip().lower()
        return ans != "skip"

    def manual(self, rid: str, title: str, instructions: str, prepare: Callable[[], dict], evaluate: Callable[[dict], tuple[str, dict, str]]) -> None:
        """Take a 'before' state, let a human act, then evaluate. Without a terminal it stops as MANUAL_REQUIRED and is finished by --resume."""
        if not self.wanted(rid):
            return
        pend = self.state["pending"].get(rid)
        if pend:  # resumed: the human has acted since the 'before' state was taken
            before = json.loads(Path(pend["before"]).read_text(encoding="utf-8"))
        else:
            before = prepare()
            path = self.dump(f"before_{rid}", before)
            self.state["pending"][rid] = {"before": path}
            self.save()
            if not self.ask(instructions):
                if self.interactive:
                    self.state["pending"].pop(rid, None)
                    self.rec(rid, title, "manual", NOT_TESTED, note="skipped by the operator", instructions=instructions)
                else:
                    self.rec(rid, title, "manual", MANUAL, note="do the steps, then run again with --resume", instructions=instructions)
                return
        status, evidence, note = evaluate(before)
        self.state["pending"].pop(rid, None)
        self.rec(rid, title, "manual", status, evidence, note, instructions)

    # ------------------------------------------------------------ stages
    def run_all(self) -> None:
        self.s_connect()
        if self.plan_action:
            self.run_plan()
            return
        self.s_readonly()
        if not self.mutating:
            for rid, title in MUTATING_STAGES:
                if self.wanted(rid):
                    self.rec(rid, title, "auto", NOT_TESTED, note=self.state.get("why_not_mutating", "mutating tests are off"))
            return
        steps: list[Callable[[], None]] = [self.s_setup, self.s_baseline, self.recheck_capabilities, self.s_label, self.s_move, self.s_trim, self.s_track, self.s_duplicate, self.s_split, self.s_save_reopen,
                                           self.s_audio_tracks, self.s_cues, self.s_disabled, self.s_speed, self.s_perf, self.s_restart]  # S19 last: it needs every manual edit done
        for step in steps:
            try:
                step()
            except ProbeError as e:
                rid = step.__name__
                print(f"  [stage error] {rid}: {e}")
                self.state.setdefault("stage_errors", []).append({"stage": rid, "error": str(e)})
                self.save()
                if e.code in ("connection_lost", "timeout", "no_cep_page") and not self.reconnect(60):
                    print("  Premiere is no longer reachable; stopping. Fix it and run again with --resume.")
                    break
        self.s_restore()

    def s_connect(self) -> None:
        info = self.link.connect()  # always: a resumed run needs the link too
        ping = self.link.call("ping")
        self.state["meta"].update({"premiere_version": ping["version"], "probe_version": info["probe_version"], "project_path": ping["project_path"], "sequence": ping["sequence"]})
        if self.wanted("P00"):
            self.dump("ping", ping)
            self.rec("P00", "Connect to Premiere and load probe.jsx", "auto", PASS, {"ping": ping})
        if self.wanted("R02"):
            caps = self.link.call("capabilities")
            self.dump("capabilities", caps)
            ti = caps.get("track_item") or {}
            self.rec("R02", "API members present (feature detection, nothing called)", "readonly", PASS if ti else NOT_TESTED,
                     {"track_item": ti, "track": caps.get("track"), "sequence": caps.get("sequence"), "project_item": caps.get("project_item"), "qe": caps.get("qe"), "project": caps.get("project")},
                     "" if ti else "no clip on the active sequence to inspect")
        # The decision is taken on EVERY run (a resumed run may differ from the first one).
        if self.target_project:
            self.state["switch_decision"] = {"allowed": True, "reason": "explicit target project"}
            return                      # the target project / sequence guards in run_plan() and probe.jsx replace the scratch decision
        dec = switch_decision(ping.get("project_path"), self.scratch, self.window_title() if self.switch_project and ping.get("project_path") else None, self.switch_project, self.confirm_saved)
        self.state["switch_decision"] = dec
        if self.mutating and not dec["allowed"]:
            self.mutating = False
            self.state["why_not_mutating"] = dec["reason"]
        elif not self.mutating:
            self.state["why_not_mutating"] = "--readonly"
        elif dec["allowed"] and ping.get("project_path") and not self.state.get("original"):
            pp = Path(ping["project_path"])
            if not _norm(str(pp)).startswith(_norm(str(self.scratch)) + "/"):
                backup = self.out / "backup" / pp.name
                backup.parent.mkdir(parents=True, exist_ok=True)
                if pp.exists():
                    shutil.copy2(pp, backup)
                self.state["original"] = {"path": str(pp), "sha256": sha256_of(pp), "backup": str(backup), "backup_sha256": sha256_of(backup)}
                self.state["original_project"] = str(pp)
        self.state["mutating"] = self.mutating
        self.save()

    def s_readonly(self) -> None:
        if not self.wanted("R01"):
            return
        ping = self.link.call("ping")
        if not ping.get("sequence"):
            self.rec("R01", "Readback of the active sequence", "readonly", NOT_TESTED, note="no active sequence")
            self.rec("R03", "Per-field availability on the active sequence", "readonly", NOT_TESTED, note="no active sequence")
            return
        s1, f1 = self.snapshot("readonly_1")
        s2, f2 = self.snapshot("readonly_2")
        q1 = an.readback_quality(s1)
        same_ids = [c["node_id"] for c in f1] == [c["node_id"] for c in f2]
        a_clips = [c for c in f1 if c["kind"] == "A"]
        ev = {"sequence": {"name": s1.get("name"), "id": s1.get("sequence_id"), "project": s1.get("project_path")}, "quality_first_read": q1, "node_ids_identical_between_two_reads": same_ids,
              "tracks": [{"kind": t["kind"], "index": t["index"], "id": t.get("id"), "muted": t.get("muted"), "clips": t["num_items"]} for t in s1["tracks"]],
              "audio_clips_read": len(a_clips), "ticks_are_integers": all(str(c["start_ticks"]).isdigit() for c in f1 if c["start_ticks"] is not None),
              "twins_in_active_sequence": an.twin_report(f1), "elapsed_ms": [s1.get("elapsed_ms"), s2.get("elapsed_ms")],
              "read_errors": [t["read_errors"] for t in s1["tracks"] if t["read_errors"]]}
        ok = bool(q1["complete"]) and bool(q1["node_id_unique"]) and same_ids and not any(q1["field_errors"].get(f) for f in CORE_FIELDS)
        self.rec("R01", "Readback of the active sequence (read-only, nothing is changed)", "readonly", PASS if ok else FAIL, ev,
                 f"{q1['clips_read']}/{q1['clips_expected']} clips read" + ("" if ok else "; see evidence"))
        total = max(1, q1["clips_read"] or 1)
        fe = q1["field_errors"]
        per = {}
        for f in ALL_FIELDS:
            n = fe.get(f, 0)
            per[f] = "PASS" if n == 0 else ("UNSUPPORTED" if n >= total else "FAIL")
        self.rec("R03", "Per-field availability on the active sequence (PASS = readable on every clip)", "readonly", PASS if all(per[f] == "PASS" for f in CORE_FIELDS) else FAIL,
                 {"per_field": per, "error_counts": fe, "clips": total}, ", ".join(f"{f}:{v}" for f, v in per.items() if v != "PASS"))

    # ---------- scratch project
    def s_setup(self) -> None:
        if not self.wanted("S10"):
            return
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.media = make_media(self.scratch / "media")
        out = self.call("setupScratch", {"media": self.media, "layout": LAYOUT, "allow_switch": self.switch_project})
        if out.get("original_project"):
            self.state["original_project"] = out["original_project"]
        self.dump("setup", out)
        bad = [p for p in out["placed"] if not p["ok"]]
        self.rec("S10", "Create scratch project + sequence ANMPROBE_main (synthetic media)", "auto", PASS if not bad and out["voice_placed"] and out["music_placed"] else FAIL,
                 {"setup": out, "unplaced": bad}, f"left the open project untouched (not saved, not closed by the probe); it is reopened at the end: {out['original_project']}" if out.get("original_project") else "")

    def s_baseline(self) -> None:
        if not self.wanted("S11"):
            return
        snap, flat = self.snapshot("baseline")
        q = an.readback_quality(snap)
        tw = an.twin_report(flat)
        expect = len(LAYOUT) + 2
        ok = q["complete"] and q["node_id_unique"] and len(flat) == expect and tw["node_ids_distinct"] is True
        self.rec("S11", "Baseline: every clip has a unique nodeId, including two clips with the same file and same source In/Out (twins)", "auto", PASS if ok else FAIL,
                 {"quality": q, "twins": tw, "node_id_unique": q["node_id_unique"], "clips_found": len(flat), "clips_expected": expect,
                  "stock_a_clips": [{k: c[k] for k in ("node_id", "track", "start_ticks", "in_ticks", "out_ticks")} for c in an.by_media(flat, "stock_a.mp4")]},
                 "twins share file + In/Out: signature alone cannot tell them apart" if tw["groups"] else "")

    def recheck_capabilities(self) -> None:
        """R02 is repeated on the scratch sequence when the first look found no clip to inspect (nothing is called, members are only typeof-checked)."""
        if self.results.get("R02", {}).get("status") == PASS:
            return
        caps = self.link.call("capabilities")
        self.dump("capabilities_scratch", caps)
        ti = caps.get("track_item") or {}
        self.rec("R02", "API members present (feature detection, nothing called)", "readonly", PASS if ti else NOT_TESTED,
                 {"track_item": ti, "track": caps.get("track"), "sequence": caps.get("sequence"), "project_item": caps.get("project_item"), "qe": caps.get("qe"), "project": caps.get("project")},
                 "" if ti else "no clip to inspect", )

    def s_label(self) -> None:
        if not self.wanted("S12"):
            return
        _, flat = self.snapshot("pre_label")
        twins = [c for c in an.by_media(flat, "stock_a.mp4") if c["start_s"] is not None and (abs(c["start_s"] - 12.0) < 0.05 or abs(c["start_s"] - 18.0) < 0.05)]
        t = self.target(flat)
        written = []
        extra = [("D", self.target(flat, "dup.mp4")), ("SP", self.target(flat, "split.mp4"))]
        for tag, c in [("T", t)] + [(f"twin{i + 1}", c) for i, c in enumerate(sorted(twins, key=lambda c: c["start_s"]))] + extra:
            r = self.call("setName", {"track_kind": "V", "track_index": c["track"], "node_id": c["node_id"], "name": f"ANMPROBE|{tag}"})
            written.append({"tag": tag, **r})
        _, after = self.snapshot("post_label")
        names = {c["node_id"]: c["name"] for c in after}
        ok = all(w["written"] and names.get(w["node_id"]) == f"ANMPROBE|{w['tag']}" for w in written) and len(written) == 5
        self.rec("S12", "Write a label into TrackItem.name and read it back", "auto", PASS if ok else FAIL, {"written": written, "names_after": names},
                 "label writable" if ok else "label not written or not read back")

    def _op_result(self, rid: str, title: str, before_flat: list[dict], after_flat: list[dict], op_done: Callable[[dict], bool], extra: Optional[dict] = None) -> None:
        tb = self.target(before_flat)
        cmp_ = an.compare_target(tb, after_flat, "target.mp4")
        cmp_.update(extra or {})
        if not op_done(cmp_):
            self.rec(rid, title, "auto" if rid in ("S13", "S14") else "manual", NOT_TESTED, cmp_, "the operation was not detected in the timeline, so nothing can be concluded")
            return
        self.rec(rid, title, "auto" if rid in ("S13", "S14") else "manual", PASS if cmp_["node_id_kept"] else FAIL, cmp_,
                 ("nodeId KEPT" if cmp_["node_id_kept"] else "nodeId CHANGED") + (", label kept" if cmp_.get("name_kept") else ", label lost" if cmp_.get("name_kept") is False else ""))

    def s_move(self) -> None:
        if not self.wanted("S13"):
            return
        _, before = self.snapshot("pre_move")
        t = self.target(before)
        r = self.call("moveClip", {"track_kind": "V", "track_index": t["track"], "node_id": t["node_id"], "to_seconds": 26.0})
        self.dump("op_move", r)
        if not any(x.get("moved") for x in r["tried"]):
            self.rec("S13", "Move a clip on the timeline (API)", "auto", UNSUPPORTED, r, "neither clip.move(Time) nor setting start/end moved the clip; do it by hand (see S15)")
            return
        _, after = self.snapshot("post_move")
        self._op_result("S13", "Move a clip on the timeline (API)", before, after, lambda c: c.get("moved_start", False), {"api": r})

    def s_trim(self) -> None:
        if not self.wanted("S14"):
            return
        _, before = self.snapshot("pre_trim")
        t = self.target(before)
        new_in = (t["in_s"] or 0) + 1.0
        r = self.call("trimClip", {"track_kind": "V", "track_index": t["track"], "node_id": t["node_id"], "new_in": new_in})
        self.dump("op_trim", r)
        if not any(x.get("trimmed") for x in r["tried"]):
            self.rec("S14", "Change the source In/Out of a clip (API)", "auto", UNSUPPORTED, r, "setting inPoint/outPoint did not change the clip; trim it by hand")
            return
        _, after = self.snapshot("post_trim")
        self._op_result("S14", "Change the source In/Out of a clip (API)", before, after, lambda c: c.get("changed_in_out", False), {"api": r})

    def s_track(self) -> None:
        def prepare() -> dict:
            return self.snapshot("pre_track")[0]

        def evaluate(before: dict) -> tuple[str, dict, str]:
            _, after = self.snapshot("post_track")
            tb = self.target(an.flatten(before))
            cmp_ = an.compare_target(tb, after, "target.mp4")
            cands = an.by_media(after, "target.mp4")
            moved = bool(cands) and cands[0]["track"] != tb["track"]
            if not moved:
                return NOT_TESTED, cmp_, "the clip is still on its original track"
            return (PASS if cmp_["node_id_kept"] else FAIL), cmp_, ("nodeId KEPT" if cmp_["node_id_kept"] else "nodeId CHANGED")

        self.manual("S15", "Move a clip to another track", "MANUAL S15: in the timeline ANMPROBE_main drag the Mandelbrot clip (V1, about 26 s) up to track V3. Keep it where it is in time.",
                    prepare, evaluate)

    def s_duplicate(self) -> None:
        def prepare() -> dict:
            return self.snapshot("pre_dup")[0]

        def evaluate(before: dict) -> tuple[str, dict, str]:
            _, after = self.snapshot("post_dup")
            bf = an.flatten(before)
            tb = self.target(bf, "dup.mp4")
            cmp_ = an.compare_target(tb, after, "dup.mp4")
            if cmp_["clips_with_this_file_after"] < 2:
                return NOT_TESTED, cmp_, "no second copy of the clip was found"
            ok = cmp_["node_id_kept"]
            copy = cmp_["others"][0] if cmp_["others"] else {}
            cmp_["copy_has_distinct_node_id"] = copy.get("node_id_distinct_from_original")
            cmp_["copy_label_identical_to_original"] = copy.get("name_same_as_original")
            return (PASS if ok else FAIL), cmp_, f"original nodeId {'kept' if ok else 'CHANGED'}; copy nodeId distinct: {copy.get('node_id_distinct_from_original')}; copy carries the same label: {copy.get('name_same_as_original')}"

        self.manual("S16", "Duplicate (copy/paste) a clip", "MANUAL S16: in ANMPROBE_main select the colourful GRADIENT clip (V1, about 32 s), hold Alt (Option) and drag it to the right into the empty area after 44 s "
                    "(or Ctrl+C, move the playhead to an empty spot on V1 after 44 s, Ctrl+V). Leave both clips in place.", prepare, evaluate)

    def s_split(self) -> None:
        rid, title = "S17", "Razor / split a clip"
        if not self.wanted(rid):
            return
        pend = self.state["pending"].get(rid)
        if not pend:
            _, before = self.snapshot("pre_split")
            t = self.target(before, "split.mp4")
            r = self.call("razorQE", {"track_kind": "V", "track_index": t["track"], "at_seconds": (t["start_s"] + t["end_s"]) / 2})
            self.dump("op_split", r)
            self.state["qe_split_attempt"] = r
            if r.get("supported") and r.get("clips_after", 0) > r.get("clips_before", 0):
                _, after = self.snapshot("post_split")
                cmp_ = an.compare_target(t, after, "split.mp4")
                cmp_["api"] = r
                self.rec(rid, title + " (QE API)", "auto", PASS if cmp_["node_id_kept"] else FAIL, cmp_, "nodeId " + ("KEPT by one piece" if cmp_["node_id_kept"] else "CHANGED"))
                return

        def prepare() -> dict:
            return self.snapshot("pre_split_manual")[0]

        def evaluate(before_snap: dict) -> tuple[str, dict, str]:
            _, after = self.snapshot("post_split_manual")
            bf = an.flatten(before_snap)
            tb = self.target(bf, "split.mp4")
            cmp_ = an.compare_target(tb, after, "split.mp4")
            cmp_["qe_attempt"] = self.state.get("qe_split_attempt")
            if len(an.by_media(after, "split.mp4")) <= 1:
                return NOT_TESTED, cmp_, "the clip was not split"
            return (PASS if cmp_["node_id_kept"] else FAIL), cmp_, "nodeId " + ("KEPT by one piece" if cmp_["node_id_kept"] else "CHANGED")

        self.manual(rid, title + " (by hand)", "MANUAL S17 (the QE razor is not available): put the playhead in the middle of the PATTERN clip (V1, about 38-42 s), target V1 and press Ctrl+K (Add Edit).",
                    prepare, evaluate)

    def s_save_reopen(self) -> None:
        rid, title = "S18", "Save, close and reopen the project"
        if not self.wanted(rid):
            return
        _, before = self.snapshot("pre_reopen")
        self.state["restart_baseline"] = self.dump("restart_baseline", before)
        self.save()
        try:
            r = self.call("saveReopen", {})
            self.dump("op_reopen", r)
        except ProbeError as e:
            if e.code not in ("connection_lost", "timeout", "evalscript_error"):
                raise
            r = {"transport_lost": str(e)}
        if not self.reconnect(120):
            self.rec(rid, title, "auto", MANUAL, {"api": r}, "Premiere did not come back in time; reopen ANMPROBE.prproj and the sequence ANMPROBE_main, then run with --resume",
                     "Open ANMPROBE.prproj (File > Open) and the sequence ANMPROBE_main, then run again with --resume.")
            return
        ping = self.link.call("ping")
        if ping.get("sequence") != "ANMPROBE_main":
            try:
                self.call("openSequenceByName", {"name": "ANMPROBE_main"})
            except ProbeError:
                pass
        _, after = self.snapshot("post_reopen")
        cmp_ = an.compare_all(before, after)
        cmp_["api"] = r
        self.rec(rid, title, "auto", PASS if cmp_["node_id_kept"] else FAIL, cmp_,
                 f"{cmp_['node_ids_kept_and_same_clip']}/{cmp_['clips_before']} clips kept their nodeId; labels kept: {cmp_['names_kept']}")

    def s_restart(self) -> None:
        waiting = [r for r in ("S15", "S16", "S17", "S28") if self.results.get(r, {}).get("status") == MANUAL]
        self.state["s19_waiting"] = False
        if self.wanted("S19") and waiting and "S19" not in self.state["pending"]:
            # the snapshot taken before the restart must contain the manual edits, so it is taken only after they have been evaluated
            self.state["s19_waiting"] = True
            self.rec("S19", "Close and reopen Premiere itself", "manual", NOT_TESTED, note=f"waiting for {', '.join(waiting)}; after they are done run --resume: S19 then records the timeline and gives the restart steps")
            return

        def prepare() -> dict:
            return self.snapshot("pre_restart")[0]

        def evaluate(before: dict) -> tuple[str, dict, str]:
            if not self.reconnect(240):
                return NOT_TESTED, {}, "Premiere was not reachable after the restart"
            ping = self.link.call("ping")
            if ping.get("sequence") != "ANMPROBE_main":
                try:
                    self.call("openSequenceByName", {"name": "ANMPROBE_main"})
                except ProbeError as e:
                    return NOT_TESTED, {"ping": ping, "error": str(e)}, "open the scratch project and sequence ANMPROBE_main, then run again with --resume"
            _, after = self.snapshot("post_restart")
            cmp_ = an.compare_all(an.flatten(before), after)
            return (PASS if cmp_["node_id_kept"] else FAIL), cmp_, f"{cmp_['node_ids_kept_and_same_clip']}/{cmp_['clips_before']} clips kept their nodeId after a full restart"

        self.manual("S19", "Close and reopen Premiere itself", "MANUAL S19: (the probe has just recorded the timeline) in Premiere press Ctrl+S, quit Premiere completely, start it again, open ANMPROBE.prproj "
                    "(File > Open Project, in the _scratch folder) and the sequence ANMPROBE_main. Then run: run_probe.py --resume <this run folder>. "
                    "(interactive run: press Enter after the reopen; the probe waits up to 4 minutes for Premiere).", prepare, evaluate)

    # ---------- audio / SFX preview
    def s_audio_tracks(self) -> None:
        if not self.wanted("S20"):
            return
        r = self.call("audioTracks", {"try_create": True})
        self.dump("audio_tracks", r)
        created = r["after"] > r["before"]
        self.rec("S20", "Create an extra audio track from script (QE addTracks)", "auto", PASS if created else UNSUPPORTED, r,
                 "a new audio track was created" if created else f"no new track; the default sequence has {r['before']} audio tracks, A3 can be used if empty (the probe uses the last track)")

    def s_cues(self) -> None:
        if not any(self.wanted(x) for x in ("S21", "S22", "S23", "S24", "S25", "S26")):
            return
        _, b0 = self.snapshot("cue_before")
        n_audio = self.link.call("readSequence", {"track": "A", "index": 0})["audio_track_count"]
        idx = n_audio - 1
        occupied = [c for c in b0 if c["kind"] == "A" and c["track"] == idx]
        if occupied:
            self.rec("S21", "Place an SFX cue on a free audio track", "auto", NOT_TESTED, {"track": idx, "occupied_by": len(occupied)}, "the last audio track is not empty; not writing to it")
            return
        sfx = self.media["sfx"]
        cue = {"cue_id": "cue-001", "track_index": idx, "sfx": sfx, "duration": 1.0, "start": 5.0}
        placed = self.call("placeCue", cue)
        _, b1 = self.snapshot("cue_after_place")
        cues = [c for c in b1 if c["kind"] == "A" and c["track"] == idx and (c["name"] or "").startswith("ANMPROBE_CUE|")]
        self.rec("S21", "Place an SFX cue on a free audio track (overwriteClip, range checked empty first)", "auto", PASS if placed.get("placed") and len(cues) == 1 else FAIL,
                 {"track": idx, "placed": placed, "cues_found": len(cues)}, "cue placed and labelled" if placed.get("placed") else "not placed")
        same = an.other_tracks_unchanged(b0, b1, ("A", idx))
        self.rec("S22", "Placing the cue leaves V1/V2/V3, voice (A1) and user audio (A2) untouched", "auto", PASS if same else FAIL, {"others_identical_before_after": same})
        again = self.call("placeCue", cue)
        _, b2 = self.snapshot("cue_after_rerun")
        cues2 = [c for c in b2 if c["kind"] == "A" and c["track"] == idx and (c["name"] or "").startswith("ANMPROBE_CUE|")]
        self.rec("S23", "Writing the same cue again does not create a duplicate (guarded by the empty-range check)", "auto", PASS if len(cues2) == 1 and not again.get("placed") else FAIL,
                 {"second_call": again, "cues_after": len(cues2)})
        over = self.call("placeCue", {**cue, "cue_id": "cue-overlap", "track_index": 1, "start": 5.0})
        _, b3 = self.snapshot("cue_after_overlap")
        self.rec("S24", "A cue aimed at a track that already holds user audio (A2) is refused and nothing is overwritten", "auto", PASS if not over.get("placed") and an.other_tracks_unchanged(b2, b3, ("A", idx)) else FAIL,
                 {"result": over})
        m1 = self.call("setMute", {"track_kind": "A", "track_index": idx, "muted": True})
        m2 = self.call("setMute", {"track_kind": "A", "track_index": idx, "muted": False})
        self.rec("S25", "Mute / unmute the SFX track", "auto", PASS if m1.get("set_ok") and m1.get("muted_now") is True and m2.get("muted_now") is False else (UNSUPPORTED if not m1.get("set_ok") else FAIL), {"mute": m1, "unmute": m2},
                 "" if m1.get("set_ok") else "Track.setMute is not available")
        rm = self.call("removeCue", {"cue_id": "cue-001", "track_index": idx, "sfx": sfx})
        _, b4 = self.snapshot("cue_after_remove")
        self.rec("S26", "Remove only the App's cue (by label + file); everything else identical to before the cue", "auto",
                 PASS if len(rm["removed"]) == 1 and an.compare_all(b0, b4)["layout_identical"] else FAIL, {"removed": rm, "layout_identical_to_before_cue": an.compare_all(b0, b4)["layout_identical"]})

    # ---------- a REAL SFX plan: S30 place + timing, S31 level, S39 remove.
    # Two modes. SCRATCH (default): cues are laid one after another on the free last audio track of the scratch project (tests the mechanics).
    # TARGET (--target-project + --sequence-id): cues go at their own timeline positions on ONE named audio track of the person's real project; the project file and the sequence id must
    # match exactly, the file is backed up first, the track must be empty, nothing is saved, and every other track is compared before/after.
    def _read_plan(self) -> list[dict]:
        plan = json.loads(Path(self.cue_plan).read_text(encoding="utf-8"))
        cues = plan.get("cues") or []
        for c in cues:
            for k in ("cue_id", "sfx", "duration") + (("start",) if self.target_project else ()):
                if k not in c:
                    raise ProbeError(f"a cue of the plan has no '{k}': {c}")
        return cues

    def _target_args(self) -> dict:
        if not self.target_project:
            return {"label_prefix": self.label_prefix}
        return {"target_project": str(self.target_project).replace("\\", "/"), "sequence_id": self.sequence_id, "label_prefix": self.label_prefix, "bin": "AI SFX"}

    def run_plan(self) -> None:
        rid = "S39" if self.plan_action == "remove" else "S30"
        if not self.mutating:
            self.rec(rid, "Real SFX plan", "auto", NOT_TESTED, note=self.state.get("why_not_mutating", "mutating tests are off"))
            return
        if self.target_project and not self._target_ok(rid):
            return
        (self.plan_remove if self.plan_action == "remove" else self.plan_place)()

    def _target_ok(self, rid: str) -> bool:
        ping = self.link.call("ping")
        norm = lambda p: str(p or "").replace("\\", "/").lower()  # noqa: E731
        if norm(ping.get("project_path")) != norm(self.target_project):
            self.rec(rid, "Real SFX plan", "auto", NOT_TESTED, {"open_project": ping.get("project_path"), "target": str(self.target_project)}, "the project open in Premiere is not the target project: nothing written")
            return False
        if self.sequence_id and ping.get("sequence_id") != self.sequence_id:
            self.rec(rid, "Real SFX plan", "auto", NOT_TESTED, {"open_sequence": ping.get("sequence"), "open_sequence_id": ping.get("sequence_id"), "target_sequence_id": self.sequence_id},
                     "the active sequence is not the target sequence: nothing written")
            return False
        title = self.window_title()
        if self.plan_action != "remove":
            if title is None and not self.confirm_saved:
                self.rec(rid, "Real SFX plan", "auto", NOT_TESTED, note="cannot read Premiere's window title to see whether the project has unsaved changes; add --confirm-original-saved if you know it is saved")
                return False
            if title and title.rstrip().endswith("*") and not self._unsaved_is_only_ours():
                self.rec(rid, "Real SFX plan", "auto", NOT_TESTED, {"title": title}, "the project has unsaved changes: save it first (Ctrl+S), then run again. Nothing written")
                return False
            src = Path(str(self.target_project))
            if src.exists():
                backup = src.with_name(src.stem + f".BEFORE-SFX-{time.strftime('%Y%m%d-%H%M%S')}" + src.suffix)
                shutil.copy2(src, backup)
                self.state["target_backup"] = {"file": str(backup), "sha256": sha256_of(backup), "source_sha256": sha256_of(src)}
                self.save()
        return True

    def _unsaved_is_only_ours(self) -> bool:
        """True only when the live timeline equals (layout recorded before an earlier placement of ours) + (the cues that placement wrote): nothing of the person's was changed since."""
        if not self.own_unsaved or not Path(self.own_unsaved).exists():
            return False
        info = json.loads(Path(self.own_unsaved).read_text(encoding="utf-8"))
        key = lambda c: (c["kind"], c["track"], c["start_ticks"], c["end_ticks"], an.signature(c), c["name"])  # noqa: E731
        before = sorted(key(c) for c in info["layout_before"])
        prefix, tr = info.get("label_prefix", self.label_prefix), info["track"]
        _, live = self.snapshot("own_unsaved_check")
        theirs = sorted(key(c) for c in live if not (c["kind"] == "A" and c["track"] == tr and (c["name"] or "").startswith(prefix)))
        return theirs == before

    def _free_track(self, flat: list[dict]) -> tuple[int, list[dict]]:
        n_audio = self.link.call("readSequence", {"track": "A", "index": 0})["audio_track_count"]
        idx = (self.real_track if self.real_track is not None else n_audio - 1)
        return idx, [c for c in flat if c["kind"] == "A" and c["track"] == idx]

    def plan_place(self) -> None:
        cues = self._read_plan()
        snap0, b0 = self.snapshot("plan_before")
        idx, on_track = self._free_track(b0)
        prefix = self.label_prefix
        mine = [c for c in on_track if (c["name"] or "").startswith(prefix)]
        if len(on_track) != len(mine) or mine:
            why = f"audio track {idx + 1} already holds other audio" if len(on_track) != len(mine) else "cues of an earlier placement are still on the track: run --remove-plan first"
            self.rec("S30", "Place a real SFX plan on a free audio track", "auto", NOT_TESTED, {"track": idx, "clips_on_track": len(on_track)}, why)
            return
        frame = int(snap0["timebase_ticks"]) / 254016000000.0
        scheduled, cursor = [], 2.0
        for c in cues:
            if self.target_project:                                   # the cue's own timeline position
                start = round(round(float(c["start"]) / frame) * frame, 4)
            else:                                                     # scratch: one after another with a gap
                start = round(round(cursor / frame) * frame, 4)
                cursor = start + float(c["duration"]) + 0.5
            scheduled.append({**c, "start": start, "src_offset": float(c.get("src_offset", 0.0))})
        results: dict[str, dict] = {}
        for i in range(0, len(scheduled), 6):
            for r in self.call("placeCuePlan", {"track_index": idx, "cues": scheduled[i:i + 6], **self._target_args()})["results"]:
                results[r["cue_id"]] = r
        _, b1 = self.snapshot("plan_after")
        on = {c["name"]: c for c in b1 if c["kind"] == "A" and c["track"] == idx and (c["name"] or "").startswith(prefix)}
        rows = []
        for c in scheduled:
            got, res = on.get(prefix + c["cue_id"]), results.get(c["cue_id"], {})
            row = {"cue_id": c["cue_id"], "file": Path(c["sfx"]).name, "start": c["start"], "duration": c["duration"], "placed": bool(got), "reason": res.get("reason")}
            if got and got["start_s"] is not None and got["end_s"] is not None:
                row["start_err_frames"] = round((got["start_s"] - c["start"]) / frame, 2)
                row["duration_err_frames"] = round(((got["end_s"] - got["start_s"]) - float(c["duration"])) / frame, 2)
                row["file_ok"] = got["media"] == str(c["sfx"]).replace("\\", "/").lower()
                row["source_in_s"] = got["in_s"]
            rows.append(row)
        refused = [r for r in rows if not r["placed"] and r["reason"] == "DESTINATION_NOT_EMPTY"]
        timing_ok = all(r["placed"] and abs(r.get("start_err_frames", 99)) <= 1.0 and abs(r.get("duration_err_frames", 99)) <= 1.0 and r.get("file_ok") for r in rows if r not in refused)
        others = an.other_tracks_unchanged(b0, b1, ("A", idx))
        sidecar = Path(str(self.cue_plan) + ".placed.json")
        sidecar.write_text(json.dumps({"track": idx, "scheduled": scheduled, "layout_before": b0, "results": results, "label_prefix": prefix, "target_project": str(self.target_project or ""),
                                       "backup": self.state.get("target_backup")}, indent=1, ensure_ascii=False), encoding="utf-8")
        placed = sum(1 for r in rows if r["placed"])
        self.rec("S30", "Place a real SFX plan on a free audio track: position and length within 1 frame, right file, nothing else touched", "auto",
                 PASS if timing_ok and others and placed == len(on) and placed > 0 else FAIL,
                 {"track": idx, "rows": rows, "other_tracks_unchanged": others, "frame_s": frame, "placed": placed, "planned": len(rows), "refused_overlap": len(refused), "sidecar": str(sidecar),
                  "backup": self.state.get("target_backup")},
                 f"{placed}/{len(rows)} cues placed on audio track {idx + 1}; {len(refused)} refused because the destination was not empty. Nothing was saved. Remove them with --remove-plan")
        gains = [results[c["cue_id"]].get("gain") for c in scheduled if c["cue_id"] in results and results[c["cue_id"]].get("placed") and c.get("gain_db") is not None]
        if gains:
            def read_back_matches(g: dict) -> bool:
                if g.get("scale") == "premiere_ref":
                    want = g["before"] * 10 ** (g["requested_db"] / 20)     # 0 dB is the value the clip started with (0.17783 on Premiere 2025)
                else:
                    want = 10 ** (g["requested_db"] / 20) if g.get("scale") == "linear" else g["requested_db"]
                return abs(g["after"] - want) <= max(0.01 * abs(want), 0.05 if g.get("scale") == "db" else 1e-6)

            setok = [g for g in gains if g and g.get("set") and read_back_matches(g)]
            self.rec("S31", "Set each cue's level (Volume > Level) and read it back", "auto", PASS if len(setok) == len(gains) else (UNSUPPORTED if not any(g and g.get("set") for g in gains) else FAIL),
                     {"gains": gains}, "the evidence shows which scale Premiere uses; check one cue's level in Effect Controls to confirm it equals the planned dB")

    def plan_remove(self) -> None:
        self._read_plan()
        sidecar = Path(str(self.cue_plan) + ".placed.json")
        if not sidecar.exists():
            self.rec("S39", "Remove the plan's cues", "auto", NOT_TESTED, note=f"{sidecar.name} not found: nothing recorded as placed")
            return
        info = json.loads(sidecar.read_text(encoding="utf-8"))
        idx = info["track"]
        removed = []
        for c in info["scheduled"]:
            removed += self.call("removeCue", {"cue_id": c["cue_id"], "track_index": idx, "sfx": c["sfx"], **self._target_args()})["removed"]
        _, b2 = self.snapshot("plan_removed")
        prefix = info.get("label_prefix", self.label_prefix)
        left = [c for c in b2 if c["kind"] == "A" and c["track"] == idx and (c["name"] or "").startswith(prefix)]
        same = an.compare_all(info["layout_before"], b2)["layout_identical"]
        expected = sum(1 for r in info.get("results", {}).values() if r.get("placed")) if info.get("results") else len(info["scheduled"])
        self.rec("S39", "Remove only the plan's cues (label + file); everything else identical to before they were placed", "auto",
                 PASS if not left and same and len(removed) == expected else FAIL,
                 {"removed": len(removed), "expected": expected, "planned": len(info["scheduled"]), "cues_left": len(left), "layout_identical_to_before": same})

    def s_disabled(self) -> None:
        if not self.wanted("S27"):
            return
        _, flat = self.snapshot("pre_disable")
        tw = sorted(an.by_media(flat, "stock_a.mp4"), key=lambda c: c["start_s"] or 0)
        tw = [c for c in tw if c["start_s"] is not None and abs(c["start_s"] - 18.0) < 0.05]
        if not tw:
            self.rec("S27", "Disable / enable a clip", "auto", NOT_TESTED, note="test clip not found")
            return
        c = tw[0]
        d1 = self.call("setDisabled", {"track_kind": "V", "track_index": c["track"], "node_id": c["node_id"], "disabled": True})
        _, mid = self.snapshot("disabled_on")
        got = [x for x in mid if x["node_id"] == c["node_id"]]
        d2 = self.call("setDisabled", {"track_kind": "V", "track_index": c["track"], "node_id": c["node_id"], "disabled": False})
        self.rec("S27", "Disable / enable a clip and read it back (also: is the disabled flag part of the readback)", "auto",
                 PASS if d1.get("set_ok") and got and got[0]["disabled"] is True and d2.get("disabled_now") is False else (UNSUPPORTED if not d1.get("set_ok") else FAIL),
                 {"set_true": d1, "read_after_disable": got[0]["disabled"] if got else None, "set_false": d2})

    def s_speed(self) -> None:
        def prepare() -> dict:
            return self.snapshot("pre_speed")[0]

        def evaluate(before: dict) -> tuple[str, dict, str]:
            _, after = self.snapshot("post_speed")
            c05 = [c for c in after if c["kind"] == "V" and c["start_s"] is not None and abs(c["start_s"] - 15.0) < 0.3 and (c["media"] or "").endswith("stock_b.mp4")]
            c07 = [c for c in after if c["kind"] == "V" and c["start_s"] is not None and abs(c["start_s"] - 21.0) < 0.3 and (c["media"] or "").endswith("stock_b.mp4")]
            ev = {"clip_at_15s": [{"speed": c["speed"], "reversed": c["reversed"], "node_id": c["node_id"]} for c in c05], "clip_at_21s": [{"speed": c["speed"], "reversed": c["reversed"], "node_id": c["node_id"]} for c in c07]}
            if not c05 or not c07:
                return NOT_TESTED, ev, "the two test clips were not found where expected (do not move them)"
            if c05[0]["speed"] is None or c07[0]["reversed"] is None:
                return UNSUPPORTED, ev, "speed / reversed could not be read"
            ok = abs(float(c05[0]["speed"]) - 0.5) < 0.05 and c07[0]["reversed"] is True
            return (PASS if ok else FAIL), ev, "speed and reverse are visible in the readback" if ok else "speed/reverse changed in the UI but the readback does not show it"

        self.manual("S28", "Speed and reverse are visible in the readback", "MANUAL S28: in ANMPROBE_main right-click the SMPTE-bars clip at about 15 s > Speed/Duration > 50%; "
                    "right-click the SMPTE-bars clip at about 21 s > Speed/Duration > tick 'Reverse Speed'. Clips may get longer: that is fine.", prepare, evaluate)

    # ---------- performance
    def s_perf(self) -> None:
        if not self.wanted("S29"):
            return
        stock = self.media["stock_a"]
        sizes = [n for n in PERF_SIZES if n <= self.perf_max]
        have, rows, stopped = 0, [], None
        for n in sizes:
            while have < n:
                step = min(50, n - have)
                try:
                    b = self.call("buildPerf", {"stock": stock, "count": step})
                except ProbeError as e:
                    stopped = f"building {n} clips failed: {e}"
                    break
                have = b["clips_now"]
            if stopped:
                break
            before_calls = len(self.link.calls)
            t0 = time.time()
            try:
                full = self.link.call("readSequence", {})
            except ProbeError as e:
                rows.append({"clips": n, "calls": 1, "seconds": round(time.time() - t0, 3), "bytes": 0, "complete": False, "note": f"read failed: {e}"})
                stopped = f"read of {n} clips failed: {e}"
                break
            sec = round(time.time() - t0, 3)
            size = sum(c["bytes"] for c in self.link.calls[before_calls:])
            rows.append({"clips": n, "calls": 1, "seconds": sec, "bytes": size, "complete": bool(full.get("complete")), "note": f"in-Premiere read {full.get('elapsed_ms')} ms; errors: {full.get('field_errors') or '-'}"})
            if sec > SLOW_READ_SECONDS:
                stopped = f"a read of {n} clips took {sec} s (> {SLOW_READ_SECONDS:g} s): the ladder stops here"
                break
        for n in sizes:
            if n > have and not any(r["clips"] == n for r in rows):
                rows.append({"clips": n, "calls": 0, "seconds": "-", "bytes": "-", "complete": "-", "note": f"NOT_TESTED: {stopped or 'not reached'}"})
        self.perf = rows
        self.dump("perf", {"rows": rows, "calls": self.link.calls[-200:]})
        try:
            self.call("openSequenceByName", {"name": "ANMPROBE_main"})
        except ProbeError:
            pass
        reached = [r for r in rows if isinstance(r["seconds"], float)]
        ok = bool(reached) and all(r["complete"] for r in reached) and not stopped
        self.rec("S29", "Read time and data size at 50/100/200/300 clips", "auto", PASS if ok else (FAIL if reached else NOT_TESTED), {"rows": rows, "stopped": stopped},
                 stopped or ("the 300-clip read completed" if any(r["clips"] == 300 and isinstance(r["seconds"], float) for r in rows) else ""))

    def pending_manual(self) -> list[str]:
        return [rid for rid, r in self.results.items() if r["status"] == MANUAL]

    def s_restore(self) -> None:
        """Reopen the project that was open before, only when nothing is waiting for the scratch project any more (or --restore-now)."""
        orig = self.state.get("original_project")
        waiting = self.pending_manual() + (["S19"] if self.state.get("s19_waiting") else [])
        if orig and not self.state.get("restored") and (not waiting or self.restore_now):
            try:
                r = self.call("reopenOriginal", {"path": orig})
                self.state["restored"] = True
                self.save()
                print(f"  original project reopened: {r}")
            except ProbeError as e:
                print(f"  COULD NOT reopen your original project automatically ({e}). Open it in Premiere: {orig}")
        elif orig and waiting and not self.state.get("restored"):
            print(f"  The scratch project stays open for the manual steps ({', '.join(waiting)}). Your original project is NOT open; it is reopened when they are done "
                  f"(or reopen it yourself: {orig}).")
        o = self.state.get("original")
        if o and (self.state.get("restored") or not waiting):
            now = sha256_of(Path(o["path"]))
            ok = now is not None and now == o["sha256"]
            self.rec("S99", "The production project file is byte-for-byte unchanged (sha256 before/after)", "auto", PASS if ok else FAIL,
                     {"path": o["path"], "sha256_before": o["sha256"], "sha256_after": now, "backup_copy": o["backup"], "backup_sha256": o["backup_sha256"]},
                     "untouched" if ok else "THE FILE CHANGED: restore it from the backup copy")


MUTATING_STAGES = [
    ("S10", "Create scratch project + sequence"), ("S11", "Baseline identity incl. twins"), ("S12", "Write a label into TrackItem.name"), ("S13", "Move a clip (API)"),
    ("S14", "Change source In/Out (API)"), ("S15", "Move a clip to another track"), ("S16", "Duplicate a clip"), ("S17", "Razor / split a clip"), ("S18", "Save, close, reopen project"),
    ("S19", "Close and reopen Premiere"), ("S20", "Create an extra audio track"), ("S21", "Place an SFX cue"), ("S22", "Cue leaves other tracks untouched"), ("S23", "Same cue twice: no duplicate"),
    ("S24", "Cue refused on a track with user audio"), ("S25", "Mute / unmute SFX track"), ("S26", "Remove only the App's cue"), ("S27", "Disable / enable a clip"),
    ("S28", "Speed / reverse visible in readback"), ("S29", "Read time at 50-300 clips"),
]
