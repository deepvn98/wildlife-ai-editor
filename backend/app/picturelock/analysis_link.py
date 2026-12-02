"""Link every locked clip to the footage analysis that already exists for its source file and source range. Nothing is analysed here.

ANALYSIS_AVAILABLE   the file has an analysis, the file has not changed since, and moments cover the clip's source range
ANALYSIS_UNVERIFIED  an analysis exists but it cannot be trusted for this clip (failed, file changed or missing, range outside it, no moment covers it)
NEEDS_ANALYSIS       no analysis exists for this file
Adjustment layers are not footage: they get no analysis status.
"""
import json
import os
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from app.picturelock.fingerprint import TICKS_PER_SECOND, norm_path

AVAILABLE, UNVERIFIED, NEEDS = "ANALYSIS_AVAILABLE", "ANALYSIS_UNVERIFIED", "NEEDS_ANALYSIS"
EPS = 0.05  # seconds of tolerance on the analysed duration


def load_index(project_dir: Path) -> dict[str, list[dict]]:
    """normalised media path -> the analysis records of the project (all parts), newest first."""
    index: dict[str, list[dict]] = defaultdict(list)
    for f in sorted(Path(project_dir).glob("parts/*/analysis/footage_analysis.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for c in doc.get("clips", []):
            p = norm_path(c.get("path"))
            if p:
                index[p].append({"part_id": doc.get("part_id"), "clip_id": c.get("clip_id"), "status": c.get("status"), "duration": c.get("duration_seconds"), "analysis": c.get("analysis"),
                                 "updated_at": doc.get("updated_at"), "path": c.get("path")})
    for v in index.values():
        v.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return index


def _epoch(iso: Optional[str]) -> Optional[float]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _stat(path: str) -> Optional[float]:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def link(clips: list[dict], index: dict[str, list[dict]], mtime: Callable[[str], Optional[float]] = _stat) -> dict:
    """Fills clip['analysis'] for every footage clip and returns the summary (counts per clip and per distinct file)."""
    per_file: dict[str, str] = {}
    counts = {AVAILABLE: 0, UNVERIFIED: 0, NEEDS: 0}
    for c in clips:
        if c["clip_class"] != "footage":
            c["analysis"] = None
            continue
        recs = index.get(c["media"], [])
        a: dict[str, Any]
        if not recs:
            a = {"status": NEEDS, "reason": "no analysis exists for this file"}
        else:
            r = next((x for x in recs if x["status"] == "analyzed" and x.get("analysis")), recs[0])
            in_s, out_s = int(c["in_ticks"]) / TICKS_PER_SECOND, int(c["out_ticks"]) / TICKS_PER_SECOND
            a = {"status": UNVERIFIED, "part_id": r["part_id"], "clip_id": r["clip_id"]}
            mt = mtime(c.get("media_display") or c["media"])
            done = _epoch(r.get("updated_at"))
            if r["status"] != "analyzed" or not r.get("analysis"):
                a["reason"] = f"the analysis of this file is not usable (status: {r['status']})"
            elif mt is None:
                a["reason"] = "the file is not on disk, so it cannot be compared with its analysis"
            elif done is not None and mt > done + 1:
                a["reason"] = "the file was modified after it was analysed"
            elif not isinstance(r.get("duration"), (int, float)) or in_s < -EPS or out_s > float(r["duration"]) + EPS or out_s <= in_s:
                a["reason"] = "the clip's source range lies outside the analysed duration of the file"
            else:
                ms = [m for m in (r["analysis"].get("moments") or []) if m.get("start_seconds", 0) < out_s and m.get("end_seconds", 0) > in_s]
                if not ms:
                    a["reason"] = "no analysed moment covers this source range"
                else:
                    a = {"status": AVAILABLE, "part_id": r["part_id"], "clip_id": r["clip_id"], "moments": len(ms), "usable": any(m.get("usable") for m in ms),
                         "moment_phases": sorted({str(m.get("phase")) for m in ms})[:8]}
        c["analysis"] = a
        counts[a["status"]] += 1
        prev = per_file.get(c["media"])
        order = {AVAILABLE: 0, UNVERIFIED: 1, NEEDS: 2}
        if prev is None or order[a["status"]] > order[prev]:
            per_file[c["media"]] = a["status"]
    files = {s: sum(1 for v in per_file.values() if v == s) for s in (AVAILABLE, UNVERIFIED, NEEDS)}
    return {"clips": counts, "files": files, "footage_files": len(per_file), "files_needing_analysis": files[NEEDS], "files_unverified": files[UNVERIFIED],
            "note": "Analysis is linked by source file and source In/Out. Nothing was analysed."}
