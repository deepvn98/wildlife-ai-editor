"""Phase 0 probe: one command, raw JSON + a Markdown report.

    backend\\.venv\\Scripts\\python.exe tools\\premiere_probe\\run_probe.py            (Premiere open; see README.md)

Independent of the app and its Bridge: it talks to Premiere through the DevTools port of any ANM CEP page (see link.py).
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import analysis as an  # noqa: E402
from link import Link, ProbeError  # noqa: E402
from stages import Probe  # noqa: E402


def finish(p: Probe, out: Path) -> int:
    conclusion = an.conclude(p.results)
    meta = {"started": p.state.get("meta", {}).get("started"), "probe_version": p.state["meta"].get("probe_version"), "premiere_version": p.state["meta"].get("premiere_version"),
            "mode": "mutating (scratch project)" if p.state.get("mutating") else f"read-only ({p.state.get('why_not_mutating', '')})", "scratch": str(p.scratch)}
    (out / "results.json").write_text(json.dumps({"meta": meta, "results": p.results, "conclusion": conclusion, "perf": p.perf, "link_calls": p.link.calls[-500:],
                                                  "stage_errors": p.state.get("stage_errors", [])}, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "REPORT.md").write_text(an.report_markdown(meta, p.results, conclusion, p.perf), encoding="utf-8")
    counts: dict[str, int] = {}
    for r in p.results.values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("\nResult:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print("Recommendation so far:", conclusion["recommendation"])
    print(f"Report: {out / 'REPORT.md'}\nRaw data: {out / 'results.json'} and {out / 'raw'}")
    if any(r["status"] == an.MANUAL for r in p.results.values()):
        print(f"Manual steps are waiting. After doing them: run_probe.py --resume \"{out}\"")
    return 0


def check_switch(a: argparse.Namespace) -> int:
    from stages import premiere_window_title, sha256_of, switch_decision

    link = Link(HERE / "probe.jsx", timeout=a.timeout)
    link.connect()
    ping = link.call("ping")
    scratch = Path(a.scratch) if a.scratch else HERE / "probe_out" / "_scratch"
    dec = switch_decision(ping.get("project_path"), scratch, premiere_window_title(), True, a.confirm_original_saved)
    print(json.dumps({**dec, "sha256_of_project_file": sha256_of(Path(ping["project_path"])) if ping.get("project_path") else None}, indent=1, ensure_ascii=False))
    print("\nWould --switch-project be allowed?", "YES" if dec["allowed"] else "NO: " + dec["reason"])
    return 0 if dec["allowed"] else 3


def main() -> int:
    ap = argparse.ArgumentParser(description="Premiere identity / readback / SFX-track probe (Phase 0)")
    ap.add_argument("--readonly", action="store_true", help="only read the active sequence; change nothing, create no project")
    ap.add_argument("--switch-project", action="store_true", help="allow the probe to SAVE the project that is open and switch to its scratch project (reopened at the end)")
    ap.add_argument("--confirm-original-saved", action="store_true", help="only if the window title cannot be read: you state the open project has no unsaved changes")
    ap.add_argument("--restore-now", action="store_true", help="reopen the original project now, even if manual steps are still waiting")
    ap.add_argument("--check-switch", action="store_true", help="read-only: show whether --switch-project would be allowed for the project that is open now, and do nothing else")
    ap.add_argument("--resume", metavar="OUT_DIR", help="continue a previous run (finishes manual steps, skips finished tests)")
    ap.add_argument("--only", help="comma separated test ids, e.g. R01,S13")
    ap.add_argument("--non-interactive", action="store_true", help="never wait for Enter; manual tests are recorded as MANUAL_REQUIRED")
    ap.add_argument("--scratch", help="scratch folder (default: tools/premiere_probe/probe_out/_scratch)")
    ap.add_argument("--perf-max", type=int, default=300, help="largest clip count of the read-time ladder (50/100/200/300)")
    ap.add_argument("--place-plan", metavar="PLAN.json", help="place the cues of a real SFX plan on the free audio track of the OPEN scratch project (they stay for listening)")
    ap.add_argument("--remove-plan", metavar="PLAN.json", help="remove exactly the cues a previous --place-plan put there (label + file), then verify the layout is as before")
    ap.add_argument("--target-project", metavar="FILE.prproj", help="with --place-plan/--remove-plan: write into THIS real project (must be the open one) instead of the scratch project")
    ap.add_argument("--sequence-id", help="with --target-project: the id of the sequence that must be active")
    ap.add_argument("--audio-track", type=int, help="with --target-project: 1-based audio track that must be empty (cues go there)")
    ap.add_argument("--own-unsaved", metavar="PLAN.json.placed.json", help="with --target-project: accept the unsaved-changes marker when the only unsaved change is the placement recorded in this sidecar (checked clip by clip)")
    ap.add_argument("--label-prefix", default=None, help="clip-name prefix that marks the cues (default ANMPROBE_CUE| for scratch, ANMSFX| for a target project)")
    ap.add_argument("--timeout", type=float, default=120.0, help="seconds allowed for ONE call into Premiere (never extended automatically)")
    a = ap.parse_args()

    if a.check_switch:
        return check_switch(a)
    if a.target_project and not (a.place_plan or a.remove_plan):
        ap.error("--target-project is only used together with --place-plan or --remove-plan")
    if a.target_project and not a.sequence_id:
        ap.error("--target-project needs --sequence-id")
    out = Path(a.resume) if a.resume else HERE / "probe_out" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    scratch = Path(a.scratch) if a.scratch else HERE / "probe_out" / "_scratch"
    link = Link(HERE / "probe.jsx", timeout=a.timeout)
    p = Probe(link, out, scratch, interactive=not a.non_interactive and sys.stdin.isatty(), mutating=not a.readonly, switch_project=a.switch_project,
              only=set(a.only.split(",")) if a.only else None, perf_max=a.perf_max, confirm_saved=a.confirm_original_saved, restore_now=a.restore_now,
              cue_plan=Path(a.place_plan or a.remove_plan) if (a.place_plan or a.remove_plan) else None,
              target_project=Path(a.target_project) if a.target_project else None, sequence_id=a.sequence_id, real_track=(a.audio_track - 1) if a.audio_track else None, own_unsaved=Path(a.own_unsaved) if a.own_unsaved else None,
              label_prefix=a.label_prefix or ("ANMSFX|" if a.target_project else "ANMPROBE_CUE|"), plan_action="place" if a.place_plan else ("remove" if a.remove_plan else None))
    p.state["meta"].setdefault("started", datetime.now().isoformat(timespec="seconds"))
    print(f"Output: {out}")
    try:
        p.run_all()
        if p.plan_action:
            keys = {k: v["status"] for k, v in p.results.items() if k in ("S30", "S31", "S39")}
            print("\nPlan result:", keys)
            return 0 if all(v in ("PASS", "UNSUPPORTED") for v in keys.values()) and keys else 1
    except ProbeError as e:
        print(f"\nCannot continue: {e}")
        p.save()
        if p.results:
            finish(p, out)
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted. Progress is saved; run again with --resume.")
        p.save()
        finish(p, out)
        return 130
    return finish(p, out)


if __name__ == "__main__":
    sys.exit(main())
