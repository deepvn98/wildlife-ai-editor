"""Pure functions: flatten a readback, compare before/after, derive a recommendation, write the report. No Premiere access here."""
import json
from collections import Counter
from typing import Any, Optional

PASS, FAIL, UNSUPPORTED, NOT_TESTED, MANUAL = "PASS", "FAIL", "UNSUPPORTED", "NOT_TESTED", "MANUAL_REQUIRED"


def _v(x: Any) -> Any:
    """A readback field: the value, or None when Premiere reported {"_err": ...} (the error itself stays in the raw file and in `field_errors`)."""
    if isinstance(x, dict) and "_err" in x:
        return None
    return x


def _tick(t: Any) -> Optional[str]:
    t = _v(t)
    if isinstance(t, dict):
        return _v(t.get("ticks"))
    return None


def _sec(t: Any) -> Optional[float]:
    t = _v(t)
    if isinstance(t, dict):
        s = _v(t.get("seconds"))
        return float(s) if s is not None else None
    return None


def flatten(snap: dict) -> list[dict]:
    """One flat record per clip. An unreadable field is None and is listed in `missing`; it is never replaced by a default."""
    out = []
    for tr in snap.get("tracks", []):
        for c in tr.get("clips", []):
            pi = c.get("project_item", {}) or {}
            rec = {
                "kind": tr["kind"], "track": tr["index"], "track_id": _v(tr.get("id")), "track_muted": _v(tr.get("muted")), "index": c.get("index"),
                "node_id": _v(c.get("node_id")), "name": _v(c.get("name")), "disabled": _v(c.get("disabled")), "speed": _v(c.get("speed")), "reversed": _v(c.get("reversed")),
                "start_ticks": _tick(c.get("start")), "end_ticks": _tick(c.get("end")), "in_ticks": _tick(c.get("in_point")), "out_ticks": _tick(c.get("out_point")),
                "duration_ticks": _tick(c.get("duration")), "start_s": _sec(c.get("start")), "end_s": _sec(c.get("end")), "in_s": _sec(c.get("in_point")), "out_s": _sec(c.get("out_point")),
                "media": (_v(pi.get("media_path")) or "").replace("\\", "/").lower() or None, "pi_node_id": _v(pi.get("node_id")),
            }
            rec["missing"] = (sorted(k for k in ("node_id", "name", "disabled", "speed", "reversed") if rec[k] is None)
                              + sorted(k for k in ("start_ticks", "end_ticks", "in_ticks", "out_ticks") if rec[k] is None) + (["media"] if rec["media"] is None else []))
            out.append(rec)
    return out


def signature(c: dict) -> tuple:
    return (c["media"], c["in_ticks"], c["out_ticks"])


def by_media(clips: list[dict], suffix: str) -> list[dict]:
    return [c for c in clips if c["media"] and c["media"].endswith(suffix)]


def readback_quality(snap: dict) -> dict:
    flat = flatten(snap)
    ids = [c["node_id"] for c in flat if c["node_id"] is not None]
    return {
        "clips_expected": snap.get("clips_expected"), "clips_read": snap.get("clips_read"), "complete": snap.get("complete"),
        "node_id_present": len(ids), "node_id_unique": len(set(ids)) == len(ids) and len(ids) == len(flat),
        "field_errors": snap.get("field_errors", {}), "clips_with_missing_fields": sum(1 for c in flat if c["missing"]),
        "elapsed_ms": snap.get("elapsed_ms"),
    }


def twin_report(flat: list[dict]) -> dict:
    """Video clips that share file + source In/Out: how many, and do they still have distinct node ids?"""
    groups: dict[tuple, list[dict]] = {}
    for c in flat:
        if c["kind"] == "V" and None not in signature(c):
            groups.setdefault(signature(c), []).append(c)
    twins = [g for g in groups.values() if len(g) > 1]
    if not twins:
        return {"groups": 0, "clips": 0, "node_ids_distinct": None, "same_signature_different_position": None}
    return {"groups": len(twins), "clips": sum(len(g) for g in twins),
            "node_ids_distinct": all(None not in {c["node_id"] for c in g} and len({c["node_id"] for c in g}) == len(g) for g in twins),
            "same_signature_different_position": all(len({c["start_ticks"] for c in g}) == len(g) for g in twins)}


def compare_target(before: dict, after_all: list[dict], media_suffix: str) -> dict:
    """What happened to ONE clip across an operation. `before` is its record before; clips of the same file are searched after."""
    cands = by_media(after_all, media_suffix)
    kept = [c for c in cands if before["node_id"] is not None and c["node_id"] == before["node_id"]]
    others = [c for c in cands if c not in kept]
    orig = kept[0] if kept else None
    rep: dict = {"before": {k: before[k] for k in ("node_id", "name", "track", "start_ticks", "in_ticks", "out_ticks")}, "clips_with_this_file_after": len(cands),
                 "node_id_kept": bool(kept), "node_id_after": orig["node_id"] if orig else None}
    if orig:
        rep["name_kept"] = orig["name"] == before["name"]
        rep["moved_start"] = orig["start_ticks"] != before["start_ticks"]
        rep["changed_in_out"] = (orig["in_ticks"], orig["out_ticks"]) != (before["in_ticks"], before["out_ticks"])
        rep["changed_track"] = orig["track"] != before["track"]
    rep["others"] = [{"node_id": c["node_id"], "name": c["name"], "track": c["track"], "start_ticks": c["start_ticks"], "in_ticks": c["in_ticks"], "out_ticks": c["out_ticks"],
                      "node_id_distinct_from_original": c["node_id"] != before["node_id"], "name_same_as_original": c["name"] == before["name"]} for c in others]
    if not kept:
        same_sig = [c for c in cands if signature(c) == signature(before)]
        rep["candidates_by_signature"] = len(same_sig)
        rep["ambiguous"] = len(same_sig) != 1
        if len(cands) == 1:  # the only clip of that file: identity by file is certain, but the node id and label did not follow
            rep["name_kept"] = cands[0]["name"] == before["name"]
    return rep


def compare_all(before: list[dict], after: list[dict]) -> dict:
    """Whole-timeline comparison (save/reopen, restart): how many node ids and names survive."""
    bi = {c["node_id"]: c for c in before if c["node_id"] is not None}
    ai = {c["node_id"]: c for c in after if c["node_id"] is not None}
    kept = [i for i in bi if i in ai]
    same_clip = [i for i in kept if signature(bi[i]) == signature(ai[i]) and bi[i]["start_ticks"] == ai[i]["start_ticks"] and bi[i]["track"] == ai[i]["track"]]
    sigs = Counter(signature(c) for c in before)

    def layout(L: list[dict]) -> list:
        return sorted((c["kind"], c["track"], c["start_ticks"], c["end_ticks"], signature(c)) for c in L)

    pos = lambda c: (c["kind"], c["track"], c["start_ticks"], signature(c))  # noqa: E731
    bn, an_ = {pos(c): c["name"] for c in before}, {pos(c): c["name"] for c in after}
    same_pos = [k for k in bn if k in an_]
    return {"clips_before": len(before), "clips_after": len(after), "node_ids_before": len(bi), "node_ids_kept": len(kept), "node_ids_kept_and_same_clip": len(same_clip),
            "node_id_kept": bool(bi) and len(same_clip) == len(before) == len(after),
            "names_kept": sum(1 for k in same_pos if bn[k] == an_[k]), "name_kept": bool(same_pos) and len(same_pos) == len(bn) and all(bn[k] == an_[k] for k in same_pos),
            "clips_unique_by_signature_before": sum(1 for c in before if sigs[signature(c)] == 1), "layout_identical": layout(before) == layout(after)}


def other_tracks_unchanged(before: list[dict], after: list[dict], except_track: tuple) -> bool:
    """True if every clip outside `except_track` = (kind, index) is identical before and after."""
    def key(c: dict) -> tuple:
        return (c["kind"], c["track"], c["node_id"], c["start_ticks"], c["end_ticks"], signature(c), c["name"], c["disabled"])

    def pick(L: list[dict]) -> list:
        return sorted(key(c) for c in L if (c["kind"], c["track"]) != except_track)

    return pick(before) == pick(after)


# ------------------------------------------------------------------ conclusion
def _st(results: dict, rid: str) -> str:
    return results.get(rid, {}).get("status", NOT_TESTED)


def conclude(results: dict) -> dict:
    """Which identification method the evidence supports. Only tested results count; the rest is listed as still open."""
    ops = {"move": "S13", "trim": "S14", "track change": "S15", "duplicate": "S16", "split": "S17", "save/reopen": "S18", "restart Premiere": "S19"}
    node_ok: list[str] = []
    node_bad: list[str] = []
    open_: list[str] = []
    label_ok: list[str] = []
    label_bad: list[str] = []
    for name, rid in ops.items():
        r = results.get(rid)
        if not r or r["status"] in (NOT_TESTED, MANUAL, UNSUPPORTED):
            open_.append(f"{name} ({rid}: {r['status'] if r else NOT_TESTED})")
            continue
        ev = r.get("evidence", {})
        nk, lk = ev.get("node_id_kept"), ev.get("name_kept")
        if nk is None:
            open_.append(f"{name} (no node id evidence)")
        else:
            (node_ok if nk else node_bad).append(name)
        if lk is not None:
            (label_ok if lk else label_bad).append(name)
    s11 = results.get("S11", {}).get("evidence", {})
    unique = _st(results, "S11") == PASS and bool(s11.get("node_id_unique"))
    twins_distinct = s11.get("twins", {}).get("node_ids_distinct")
    if not unique:
        rec = "Use signature matching with user confirmation: node ids were not proven unique (S11 not passed)."
    elif node_bad:
        rec = ("Do NOT use TrackItem.nodeId as a persistent key: it changed on " + ", ".join(node_bad) + ". "
               + ("Use a clip label (name) as the primary key, with signature + position as fallback and user confirmation when ambiguous."
                  if _st(results, "S12") == PASS and not label_bad else "Use signature (file + In/Out + position + order) with user confirmation when ambiguous."))
    elif open_:
        rec = ("nodeId survived everything that was tested (" + (", ".join(node_ok) or "nothing yet") + "); still open: " + "; ".join(open_) + ". "
               "Use nodeId only as a hint until these are tested, and keep signature + label as the persistent identity.")
    else:
        rec = "nodeId survived every tested operation: use nodeId as the primary key, with signature as a consistency check."
    return {"node_id_stable_on": node_ok, "node_id_changed_on": node_bad, "label_survived": label_ok, "label_lost_on": label_bad, "still_open": open_,
            "node_ids_unique_in_baseline": unique, "twins_have_distinct_node_ids": twins_distinct, "recommendation": rec}


# ------------------------------------------------------------------ report
def _row(*cells: Any) -> str:
    return "| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in cells) + " |"


def report_markdown(meta: dict, results: dict, conclusion: dict, perf: list[dict]) -> str:
    L = ["# Premiere probe report", "",
         f"- Run: {meta.get('started')}  |  probe {meta.get('probe_version')}  |  Premiere {meta.get('premiere_version')}",
         f"- Mode: {meta.get('mode')}  |  scratch: {meta.get('scratch')}", "",
         "Status key: PASS and FAIL were measured on the live Premiere in this run. UNSUPPORTED = the API member does not exist or threw. NOT_TESTED = not run (reason given). "
         "MANUAL_REQUIRED = waiting for a human step (run again with --resume).", ""]
    counts = Counter(r["status"] for r in results.values())
    L += ["## Summary", "", "  ".join(f"**{k}** {counts.get(k, 0)}" for k in (PASS, FAIL, UNSUPPORTED, NOT_TESTED, MANUAL)), "",
          "| id | test | kind | status | note |", "|---|---|---|---|---|"]
    for rid in sorted(results):
        r = results[rid]
        L.append(_row(rid, r["title"], r["kind"], r["status"], r.get("note", "")))
    L += ["", "## Conclusion: how to identify a clip", "", f"**{conclusion['recommendation']}**", "",
          f"- nodeId unique across clips in the baseline: {conclusion['node_ids_unique_in_baseline']}",
          f"- same file + same In/Out clips (twins) have distinct nodeIds: {conclusion['twins_have_distinct_node_ids']}",
          f"- nodeId stable on: {', '.join(conclusion['node_id_stable_on']) or '-'}", f"- nodeId changed on: {', '.join(conclusion['node_id_changed_on']) or '-'}",
          f"- clip label (name) kept on: {', '.join(conclusion['label_survived']) or '-'}", f"- clip label lost on: {', '.join(conclusion['label_lost_on']) or '-'}",
          f"- not tested yet: {'; '.join(conclusion['still_open']) or '-'}", ""]
    if perf:
        L += ["## Performance (readback)", "", "| clips | calls | seconds | bytes | complete | note |", "|---|---|---|---|---|---|"]
        for p in perf:
            L.append(_row(p["clips"], p["calls"], p["seconds"], p["bytes"], p["complete"], p.get("note", "")))
        L.append("")
    L += ["## Evidence per test", ""]
    for rid in sorted(results):
        r = results[rid]
        L += [f"### {rid} {r['title']} - {r['status']}", ""]
        if r.get("note"):
            L += [r["note"], ""]
        if r.get("instructions"):
            L += ["Manual steps:", "", r["instructions"], ""]
        if r.get("evidence"):
            L += ["```json", json.dumps(r["evidence"], indent=1, ensure_ascii=False)[:6000], "```", ""]
    L += ["## What is tested and what is not", "",
          "Everything marked PASS/FAIL above was measured in this run on a live Premiere. A test that is NOT_TESTED or MANUAL_REQUIRED, and any API behaviour not listed here, "
          "is still an assumption from the Adobe documentation and must not be relied on.", ""]
    return "\n".join(L)
