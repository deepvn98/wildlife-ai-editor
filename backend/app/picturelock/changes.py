"""A complete account of what changed between two live snapshots, for free editing (several different operations on several clips at once).

Every clip of the first snapshot and every clip of the second one is put in exactly one category (`accounting` proves it). Nothing is guessed:
when two readings are equally possible (a clip that "moved and got a new id" versus "was deleted and an identical clip was added", several candidates for a
replacement, identical twins) the clips go to `ambiguous` with all candidates. Pure functions, no Premiere access.
"""
from collections import defaultdict
from typing import Any, Callable, Optional

from app.picturelock import matching as mt

TPS = 254016000000
LABELS = ("moved", "trimmed", "track_changed", "speed_changed", "reverse_changed", "renamed", "enabled_changed", "duration_changed")


def _i(x: Any) -> Optional[int]:
    return None if x is None else int(x)


def _span(c: dict) -> Optional[tuple[int, int]]:
    s, e = _i(c.get("start_ticks")), _i(c.get("end_ticks"))
    return (s, e) if s is not None and e is not None else None


def _sec(ticks: Any) -> float:
    return int(ticks) / TPS



def overwrite_explained(cls: dict, new_clips: list[dict]) -> dict:
    """Premiere pastes / drops a clip by OVERWRITING what lies under it. A change to another clip is a valid side effect of that only if it is exactly the part
    that the new clip now covers: same track, the removed timeline part lies entirely inside the new clip's span, and (speed 1) the source In/Out moved by the same amount.
    Anything else stays unexplained and is still reported as an unexpected change."""
    spans = [(int(c["start_ticks"]), int(c["end_ticks"]), c["track"], c["kind"]) for c in new_clips if c.get("start_ticks") is not None and c.get("end_ticks") is not None]

    def covered(a: int, b: int, track: int, kind: str) -> bool:
        return a >= b or any(s <= a and b <= e and t == track and k == kind for s, e, t, k in spans)

    explained, unexplained = [], []
    for p in cls["pairs"]:
        if p["how"] != "node_id" or p["changes"] == ["unchanged"]:
            continue
        b, a = p["before_clip"], p["after_clip"]
        ok = (set(p["changes"]) <= {"trimmed", "moved", "duration_changed"} and b["track"] == a["track"] and b["speed"] == a["speed"] == 1 and b["reversed"] is False and a["reversed"] is False
              and all(b.get(k) is not None and a.get(k) is not None for k in ("start_ticks", "end_ticks", "in_ticks", "out_ticks")))
        removed_start = removed_end = None
        if ok:
            bs, be, as_, ae = int(b["start_ticks"]), int(b["end_ticks"]), int(a["start_ticks"]), int(a["end_ticks"])
            left, right = as_ - bs, be - ae
            ok = (left >= 0 and right >= 0 and (left > 0 or right > 0) and int(a["in_ticks"]) - int(b["in_ticks"]) == left and int(b["out_ticks"]) - int(a["out_ticks"]) == right
                  and covered(bs, as_, b["track"], b["kind"]) and covered(ae, be, b["track"], b["kind"]))
            removed_start, removed_end = left / TPS, right / TPS
        row = {"node_id": p["node_id_before"], "name": b["name"], "track": b["track"], "changes": p["changes"], "node_id_kept": True,
               "before_s": [_sec(b["start_ticks"]), _sec(b["end_ticks"])], "after_s": [_sec(a["start_ticks"]), _sec(a["end_ticks"])], "removed_from_start_s": removed_start, "removed_from_end_s": removed_end}
        (explained if ok else unexplained).append(row)
    deleted_ok = [d["clip"] for d in cls["deleted"] if d["clip"].get("start_ticks") is not None and covered(int(d["clip"]["start_ticks"]), int(d["clip"]["end_ticks"]), d["clip"]["track"], d["clip"]["kind"])]
    return {"trimmed_by_overwrite": explained, "unexplained_changes": unexplained, "deleted_by_overwrite": deleted_ok}


def overlap_ticks(a: dict, b: dict) -> int:
    sa, sb = _span(a), _span(b)
    if not sa or not sb or a.get("track") != b.get("track") or a.get("kind") != b.get("kind"):
        return 0
    return max(0, min(sa[1], sb[1]) - max(sa[0], sb[0]))


def brief(c: dict) -> dict:
    return {"node_id": c.get("node_id"), "kind": c.get("kind"), "track": c.get("track"), "media": c.get("media"), "name": c.get("name"), "in_ticks": c.get("in_ticks"), "out_ticks": c.get("out_ticks"),
            "start_ticks": c.get("start_ticks"), "end_ticks": c.get("end_ticks"), "speed": c.get("speed"), "reversed": c.get("reversed")}


def full_report(before: list[dict], after: list[dict], overwrite_fn: Optional[Callable] = None) -> dict:
    cls = mt.classify(before, after)
    cb: dict[int, dict] = {}
    ca: dict[int, dict] = {}
    ambiguous: list[dict] = []
    ambiguous_identity: list[dict] = []
    changed: list[dict] = []
    replaced: list[dict] = []

    # 1. clips that kept their nodeId, and clips paired only by signature (their id changed: never certain)
    for p in cls["pairs"]:
        i, j = p["before"], p["after"]
        ch = p["changes"]
        if p["how"] == "node_id":
            if "media_changed" in ch:
                cb[i], ca[j] = {"category": "replaced_same_id"}, {"category": "replaced_same_id"}
                replaced.append({"how": "same nodeId, different media", "node_id_reused": True, "old": brief(before[i]), "new": brief(after[j]), "changes": ch,
                                 "overlap_ticks": overlap_ticks(before[i], after[j])})
            elif ch == ["unchanged"]:
                cb[i], ca[j] = {"category": "unchanged"}, {"category": "unchanged"}
            else:
                cb[i], ca[j] = {"category": "changed"}, {"category": "changed"}
                changed.append({"node_id": p["node_id_before"], "changes": [c for c in ch if c != "unchanged"], "before": brief(before[i]), "after": brief(after[j]), "_i": i, "_j": j})
        else:
            cb[i], ca[j] = {"category": "id_changed_unverified"}, {"category": "id_changed_unverified"}
            ambiguous_identity.append({"reason": "this clip lost its nodeId and was paired with a new clip by signature only: it is either the same clip that Premiere gave a new id (possibly moved), "
                                                  "or a deleted clip plus an identical clip that was added. Nothing can tell these apart", "old": brief(before[i]), "new": brief(after[j]), "changes": ch})
    for g in cls["ambiguous"]:
        for i in g.get("before_idx", []):
            cb[i] = {"category": "ambiguous"}
        for j in g.get("after_idx", []):
            ca[j] = {"category": "ambiguous"}
        ambiguous.append({"kind": "matcher", "reason": g["reason"], "before": g["before"], "after": g["after"]})

    left_a = [j for j in range(len(after)) if j not in ca]
    left_b = [i for i in range(len(before)) if i not in cb]
    by_obj = {id(c): j for j, c in enumerate(after)}

    # 2. splits: one clip replaced by consecutive pieces of the same file that cover its source range exactly
    splits: list[dict] = []
    used_after: set[int] = set()
    for i in [k for k, v in cb.items() if v["category"] == "changed"] + left_b:
        pcs = mt.split_pieces(before[i], after)
        idx = [by_obj[id(c)] for c in pcs]
        if len(idx) < 2 or any(j in used_after for j in idx):
            continue
        orig_kept = [j for j in idx if ca.get(j, {}).get("category") == "changed" and after[j].get("node_id") == before[i].get("node_id")]
        new_pieces = [j for j in idx if j in left_a]
        if not (new_pieces and len(orig_kept) + len(new_pieces) == len(idx)):
            continue
        used_after.update(idx)
        cb[i] = {"category": "split_original"}
        for j in idx:
            ca[j] = {"category": "split_piece"}
        changed = [c for c in changed if c["_i"] != i]
        splits.append({"original": brief(before[i]), "original_id_kept_by_a_piece": bool(orig_kept), "pieces": [brief(after[j]) for j in idx],
                       "piece_ids_distinct": len({after[j].get("node_id") for j in idx}) == len(idx)})
    left_a = [j for j in left_a if j not in used_after]
    left_b = [i for i in left_b if cb.get(i, {}).get("category") != "split_original"]

    # 3. replacements: a vanished clip and a new clip over the same place on the same track
    cand_b: dict[int, list[int]] = defaultdict(list)
    cand_a: dict[int, list[int]] = defaultdict(list)
    for i in left_b:
        d = _span(before[i])
        for j in left_a:
            ov = overlap_ticks(before[i], after[j])
            if d and ov * 2 >= (d[1] - d[0]) and ov > 0:  # the new clip covers at least half of the old one
                cand_b[i].append(j)
                cand_a[j].append(i)
    handled_b: set[int] = set()
    handled_a: set[int] = set()
    for i, js in cand_b.items():
        if len(js) == 1 and len(cand_a[js[0]]) == 1 and i not in handled_b:
            j = js[0]
            if before[i].get("media") == after[j].get("media"):
                cb[i], ca[j] = {"category": "ambiguous"}, {"category": "ambiguous"}
                ambiguous.append({"kind": "same_file_replacement", "reason": "a clip vanished and a clip of the SAME file appeared over it: either a trim/move with a new id or a replacement by another part of the file",
                                  "before": [brief(before[i])], "after": [brief(after[j])]})
            else:
                cb[i], ca[j] = {"category": "replaced"}, {"category": "replacement"}
                replaced.append({"how": "old clip vanished, new clip over the same place (different media, new nodeId)", "node_id_reused": False, "old": brief(before[i]), "new": brief(after[j]),
                                 "overlap_ticks": overlap_ticks(before[i], after[j]), "new_covers_whole_old": overlap_ticks(before[i], after[j]) >= (_span(before[i])[1] - _span(before[i])[0])})
            handled_b.add(i)
            handled_a.add(j)
    seen_groups: set[tuple] = set()
    for i, js in cand_b.items():
        if i in handled_b:
            continue
        bi = sorted({k for j in js for k in cand_a[j]} | {i})
        aj = sorted({j for k in bi for j in cand_b[k]})
        key = (tuple(bi), tuple(aj))
        if key in seen_groups:
            continue
        seen_groups.add(key)
        for k in bi:
            cb[k] = {"category": "ambiguous"}
            handled_b.add(k)
        for j in aj:
            ca[j] = {"category": "ambiguous"}
            handled_a.add(j)
        ambiguous.append({"kind": "replacement", "reason": f"{len(bi)} vanished clip(s) and {len(aj)} new clip(s) overlap each other: which clip replaced which cannot be decided",
                          "before": [brief(before[k]) for k in bi], "after": [brief(after[j]) for j in aj]})

    # 4. what is left: deleted and added clips
    deleted = [brief(before[i]) | {"_i": i} for i in left_b if i not in handled_b]
    for d in deleted:
        cb[d["_i"]] = {"category": "deleted"}
    added, duplicates = [], []
    same_sig: dict[tuple, list[int]] = defaultdict(list)
    for i, c in enumerate(before):
        same_sig[mt.sig(c)].append(i)
    for j in left_a:
        if j in handled_a:
            continue
        c = after[j]
        twins = same_sig.get(mt.sig(c), []) if None not in mt.sig(c) else []
        row = brief(c) | {"_j": j}
        if twins:
            row["copy_of"] = [brief(before[i]) for i in twins]
            row["source_is_unique"] = len(twins) == 1
            duplicates.append(row)
            ca[j] = {"category": "added_duplicate"}
            if len(twins) > 1:
                ambiguous.append({"kind": "copy_source", "reason": f"the new clip is identical to {len(twins)} existing clips: which of them it was copied from cannot be decided", "before": row["copy_of"], "after": [brief(c)]})
        else:
            added.append(row)
            ca[j] = {"category": "added"}

    # 5. overwrite collateral of the new clips (explained only when the removed part lies inside a new clip)
    new_clips = [after[r["_j"]] for r in added + duplicates] + [after[j] for j in handled_a if ca[j]["category"] == "replacement"] + \
                [after[j] for j in range(len(after)) if ca.get(j, {}).get("category") == "replacement_same_id"]
    collateral: dict = {"trimmed_by_overwrite": [], "unexplained_changes": [], "deleted_by_overwrite": []}
    if overwrite_fn and new_clips:
        shim = {"pairs": [{"how": "node_id", "changes": c["changes"], "node_id_before": c["node_id"], "before_clip": c["before"], "after_clip": c["after"]} for c in changed], "deleted": [{"clip": d} for d in deleted]}
        collateral = overwrite_fn(shim, new_clips)
    over_ids = {x["node_id"] for x in collateral["trimmed_by_overwrite"]}
    rippled, plain = [], []
    dels_by_track: dict[tuple, int] = defaultdict(int)
    for d in deleted:
        dels_by_track[(d["kind"], d["track"])] += int(d["end_ticks"]) - int(d["start_ticks"])
    adds_by_track: dict[tuple, int] = defaultdict(int)
    for r in added + duplicates:
        adds_by_track[(r["kind"], r["track"])] += int(r["end_ticks"]) - int(r["start_ticks"])
    for c in changed:
        if c["node_id"] in over_ids:
            cb[c["_i"]] = {"category": "collateral_overwrite"}
            ca[c["_j"]] = {"category": "collateral_overwrite"}
            continue
        if c["changes"] == ["moved"]:
            delta = int(c["after"]["start_ticks"]) - int(c["before"]["start_ticks"])
            key = (c["before"]["kind"], c["before"]["track"])
            if (delta < 0 and delta == -sum(int(d["end_ticks"]) - int(d["start_ticks"]) for d in deleted if (d["kind"], d["track"]) == key and int(d["start_ticks"]) < int(c["before"]["start_ticks"]))) or \
               (delta > 0 and delta == sum(int(r["end_ticks"]) - int(r["start_ticks"]) for r in added + duplicates if (r["kind"], r["track"]) == key and int(r["start_ticks"]) <= int(c["after"]["start_ticks"]))):
                cb[c["_i"]] = {"category": "rippled"}
                ca[c["_j"]] = {"category": "rippled"}
                rippled.append({"node_id": c["node_id"], "shift_s": delta / TPS, "track": key[1]})
                continue
        plain.append(c)
    changed = plain
    for lst in (deleted, added, duplicates, changed):
        for r in lst:
            for k in ("_i", "_j"):
                r.pop(k, None)

    counts = {"added": len(added) + len(duplicates), "duplicates": len(duplicates), "deleted": len(deleted), "replaced": len(replaced), "split": len(splits), "rippled": len(rippled),
              "collateral_overwrite": len(over_ids) + len(collateral["deleted_by_overwrite"]), "ambiguous": len(ambiguous) + len(ambiguous_identity), "id_changed_unverified": len(ambiguous_identity)}
    for lab in LABELS:
        counts[lab] = sum(1 for c in changed if lab in c["changes"])
    accounting = {"before_clips": len(before), "before_accounted": len(cb), "after_clips": len(after), "after_accounted": len(ca), "closed": len(cb) == len(before) and len(ca) == len(after),
                  "categories_before": _tally(cb), "categories_after": _tally(ca)}
    return {"counts": counts, "unchanged": sum(1 for v in cb.values() if v["category"] == "unchanged"), "added": added, "duplicates": duplicates, "deleted": deleted, "replaced": replaced, "changed": changed,
            "rippled": rippled, "splits": splits, "ambiguous": ambiguous, "ambiguous_identity": ambiguous_identity, "collateral_overwrite": collateral, "accounting": accounting}


def _tally(m: dict[int, dict]) -> dict:
    out: dict[str, int] = defaultdict(int)
    for v in m.values():
        out[v["category"]] += 1
    return dict(out)


def parse_expect(text: str) -> dict[str, int]:
    """'added=2,deleted=1' -> {'added': 2, 'deleted': 1}. Unknown keys are rejected so a typo cannot silently pass."""
    valid = {"added", "duplicates", "deleted", "replaced", "split", "rippled", "moved", "trimmed", "track_changed", "speed_changed", "reverse_changed", "renamed", "ambiguous", "collateral_overwrite"}
    out: dict[str, int] = {}
    for part in [p.strip() for p in text.split(",") if p.strip()]:
        k, _, v = part.partition("=")
        if k.strip() not in valid or not v.strip().isdigit():
            raise ValueError(f"bad --expect item {part!r}; use key=number with key in {sorted(valid)}")
        out[k.strip()] = int(v)
    return out
