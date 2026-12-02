"""Read-only test session on a COPY of a project you edit by hand (Phase 0, identity of clip instances).

    session_probe.py start --allow-project "C:\\path\\to\\copy.prproj"     lock the project + sequence, take the baseline
    session_probe.py status                                            tests and what to do next
    session_probe.py begin T01                                         snapshot BEFORE, shows what to do in Premiere
    session_probe.py done T01                                          snapshot AFTER, compares, saves the result
    session_probe.py report                                            REPORT.md + results.json

The probe never writes to Premiere: it reads the live Timeline only. See README.md.
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from link import Link, ProbeError  # noqa: E402
from session import ORDER, TESTS, FINAL, ReadOnlyLink, Session, SessionError, norm_path  # noqa: E402

OUT = HERE / "probe_out"
POINTER = OUT / "_current_session.txt"


def find_session_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    if POINTER.exists():
        return Path(POINTER.read_text(encoding="utf-8").strip())
    raise SessionError("no_session", "no session yet: run `start --allow-project <path>` first (or pass --session)")


def main(argv: list[str] | None = None, link: Link | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only Premiere identity session")
    ap.add_argument("--session", help="session folder (default: the current one)")
    ap.add_argument("--timeout", type=float, default=120.0, help="seconds allowed for one call into Premiere")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="start a session on an allowed project copy")
    s.add_argument("--allow-project", help="ABSOLUTE path of the project copy (File > Save As)")
    sub.add_parser("status")
    sub.add_parser("baseline", help="take another baseline snapshot")
    b = sub.add_parser("begin")
    b.add_argument("test", choices=ORDER)
    b.add_argument("--redo", action="store_true", help="start this test again (old snapshots are kept)")
    d = sub.add_parser("done")
    d.add_argument("test", choices=ORDER)
    d.add_argument("--expect", help='optional counts to check, e.g. "added=2,deleted=1,replaced=1,trimmed=1,moved=1,split=1,track_changed=1" (used by T18)')
    r = sub.add_parser("reeval", help="evaluate a two-step test again from its SAVED snapshots (no new reading of Premiere)")
    r.add_argument("test", choices=ORDER)
    k = sub.add_parser("skip")
    k.add_argument("test", choices=ORDER)
    k.add_argument("--reason", required=True)
    w = sub.add_parser("wait", help="wait until Premiere and the panel are back and the allowed project + locked sequence can be read")
    w.add_argument("--seconds", type=float, default=300.0)
    sub.add_parser("report")
    sub.add_parser("list", help="list the tests")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "list":
            for tid in ORDER:
                print(f"{tid}  {TESTS[tid]['title']}")
            return 0
        if a.cmd == "start":
            if not a.allow_project:
                print("REFUSED: --allow-project <absolute path of the project copy> is required. Open the original project, File > Save As to make a copy, and pass the copy's path.")
                return 2
            folder = Path(a.session) if a.session else OUT / f"session-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
            sess = Session(folder, link or ReadOnlyLink(HERE / "probe.jsx", timeout=a.timeout))
            snap = sess.start(a.allow_project)
            OUT.mkdir(parents=True, exist_ok=True)
            POINTER.write_text(str(folder), encoding="utf-8")
            r = snap["readback"]
            print(f"Session: {folder}\nProject (read-only): {sess.state['allowed_project']}\nSequence locked: {snap['sequence_name']}  {snap['sequence_id']}")
            print(f"Baseline: {r['clips_read']}/{r['clips_expected']} clips read live, readback_complete={r['readback_complete']}, nodeIds distinct: "
                  f"{len({c['node_id'] for c in snap['clips']}) == len(snap['clips'])}")
            print("\nThis is a COPY you may edit freely. Next: session_probe.py status   then   session_probe.py begin T01")
            return 0
        sess = Session(find_session_dir(a.session), link or ReadOnlyLink(HERE / "probe.jsx", timeout=a.timeout))
        if not sess.state:
            raise SessionError("no_session", f"{sess.dir} has no session.json")
        if a.cmd == "status":
            print(f"Session {sess.dir.name}  project {sess.state['allowed_project']}\nSequence {sess.state['sequence_name']}  {sess.state['sequence_id']}\n")
            for r in sess.status_rows():
                print(f"  {r['id']}  {r['status']:<16} {r['title']}" + (f"   <- {r['note']}" if r["note"] and r["status"] not in FINAL else ""))
            nxt = next((r["id"] for r in sess.status_rows() if r["status"] not in FINAL), None)
            print(f"\nNext: session_probe.py {'done' if any(r['status'] in ('MANUAL_REQUIRED', 'READBACK_ERROR') and r['stage'] for r in sess.status_rows() if r['id'] == nxt) else 'begin'} {nxt}" if nxt else "\nAll tests have a result: session_probe.py report")
            return 0
        if a.cmd == "baseline":
            snap = sess.read_live("baseline", "baseline")
            sess.state["baseline"] = snap["file"]
            sess.save()
            print(f"Baseline saved: {snap['file']}  ({snap['readback']['clips_read']}/{snap['readback']['clips_expected']} clips)")
            return 0
        if a.cmd == "begin":
            print(sess.begin(a.test, redo=a.redo))
            return 0
        if a.cmd == "done":
            expect = None
            if a.expect:
                import changes
                try:
                    expect = changes.parse_expect(a.expect)
                except ValueError as e:
                    print(f"[bad_expect] {e}")
                    return 2
            status, text = sess.done(a.test, expect=expect)
            print(f"\n{a.test}: {status}\n{text}" if status == "MANUAL_REQUIRED" and "waiting" in sess.state["tests"][a.test]["note"] else f"\n{a.test}: {status}\n{text}")
            if status == "NOT_TESTED" or status == "MANUAL_REQUIRED":
                print(f"\nNot a result yet. Do the operation (or undo the extra edits) and run `done {a.test}` again, or `begin {a.test} --redo` to start over.")
            return 0
        if a.cmd == "reeval":
            status, text = sess.reevaluate(a.test)
            print(f"\n{a.test}: {status}\n{text}")
            return 0
        if a.cmd == "skip":
            sess.skip(a.test, a.reason)
            return 0
        if a.cmd == "wait":
            snap = sess.wait_and_read("wait", "wait", a.seconds, allow_sequence_change=True)
            print(f"Premiere is back: {snap['readback']['clips_read']}/{snap['readback']['clips_expected']} clips of {snap['sequence_name']} read. Snapshot: {snap['file']}")
            return 0
        if a.cmd == "report":
            md, rj = sess.report()
            print(f"Report: {md}\nResults: {rj}")
            print("\nRecommendation:", sess.recommendation())
            return 0
    except SessionError as e:
        print(f"\n[{e.code}] {e.message}")
        return 3
    except ProbeError as e:
        print(f"\n[{e.code}] {e.message}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
