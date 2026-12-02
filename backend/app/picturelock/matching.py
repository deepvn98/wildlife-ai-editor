"""Clip matching between two live snapshots. Pure functions, no Premiere access.

`classify(before, after, trust_node_id=True)` follows one rule: a clip is paired only when exactly one candidate fits. When several clips have the same
signature the result is AMBIGUOUS with the candidates listed; nothing is picked at random. With `trust_node_id=False` the matcher behaves like an App that
does not trust Premiere's ids (signature + position only): it shows what would be ambiguous without them.
"""
from collections import defaultdict
from typing import Any, Optional

FIELDS = [("start_ticks", "moved"), ("track", "track_changed"), ("in_ticks", "trimmed"), ("out_ticks", "trimmed"), ("speed", "speed_changed"), ("reversed", "reverse_changed"),
          ("name", "renamed"), ("disabled", "enabled_changed"), ("media", "media_changed")]


def sig(c: dict) -> tuple:
    return (c.get("kind"), c.get("media"), c.get("in_ticks"), c.get("out_ticks"))


def full(c: dict) -> tuple:
    return sig(c) + (c.get("start_ticks"), c.get("track"))


def describe(c: dict) -> dict:
    return {k: c.get(k) for k in ("kind", "track", "node_id", "name", "media", "in_ticks", "out_ticks", "start_ticks", "end_ticks", "speed", "reversed")}


def changes(b: dict, a: dict) -> list[str]:
    out = []
    for f, label in FIELDS:
        if b.get(f) != a.get(f) and label not in out:
            out.append(label)
    if b.get("end_ticks") != a.get("end_ticks") and "moved" not in out and "trimmed" not in out and "speed_changed" not in out:
        out.append("duration_changed")
    return out


def classify(before: list[dict], after: list[dict], trust_node_id: bool = True) -> dict:
    nb, na = len(before), len(after)
    pairs: list[dict] = []
    ambiguous: list[dict] = []
    mb, ma = set(), set()  # matched indexes

    def pair(i: int, j: int, how: str, extra: Optional[list[str]] = None) -> None:
        mb.add(i)
        ma.add(j)
        ch = (extra or []) + changes(before[i], after[j])
        pairs.append({"before": i, "after": j, "how": how, "changes": ch or ["unchanged"], "node_id_before": before[i].get("node_id"), "node_id_after": after[j].get("node_id"),
                      "before_clip": describe(before[i]), "after_clip": describe(after[j])})

    if trust_node_id:
        ids_b, ids_a = defaultdict(list), defaultdict(list)
        for i, c in enumerate(before):
            if c.get("node_id") is not None:
                ids_b[c["node_id"]].append(i)
        for j, c in enumerate(after):
            if c.get("node_id") is not None:
                ids_a[c["node_id"]].append(j)
        for nid, bi in ids_b.items():
            aj = ids_a.get(nid, [])
            if len(bi) == 1 and len(aj) == 1:
                pair(bi[0], aj[0], "node_id")
            elif aj:  # an id shared by several clips: it cannot identify anything
                for i in bi:
                    mb.add(i)
                for j in aj:
                    ma.add(j)
                ambiguous.append({"reason": "the same nodeId is carried by several clips", "node_id": nid, "before": [describe(before[i]) for i in bi], "after": [describe(after[j]) for j in aj], "before_idx": list(bi), "after_idx": list(aj)})

    def stage(keyfn: Any, how: str, extra: list[str]) -> None:
        gb, ga = defaultdict(list), defaultdict(list)
        for i, c in enumerate(before):
            if i not in mb:
                gb[keyfn(c)].append(i)
        for j, c in enumerate(after):
            if j not in ma:
                ga[keyfn(c)].append(j)
        for k in list(gb):
            if k not in ga or None in k:
                continue
            bi, aj = gb[k], ga[k]
            if len(bi) == 1 and len(aj) == 1:
                pair(bi[0], aj[0], how, extra)
            else:
                for i in bi:
                    mb.add(i)
                for j in aj:
                    ma.add(j)
                ambiguous.append({"reason": f"{len(bi)} clip(s) before and {len(aj)} after share the same signature ({how}); they cannot be told apart",
                                  "before": [describe(before[i]) for i in bi], "after": [describe(after[j]) for j in aj], "before_idx": list(bi), "after_idx": list(aj)})

    stage(full, "signature_exact", ["node_id_changed"] if trust_node_id else [])
    stage(sig, "signature_moved", ["node_id_changed"] if trust_node_id else [])

    # what is left: pieces, duplicates, new and deleted clips
    left_b = [i for i in range(nb) if i not in mb]
    left_a = [j for j in range(na) if j not in ma]
    sigs_before: dict[tuple, list[int]] = defaultdict(list)
    for i, c in enumerate(before):
        sigs_before[sig(c)].append(i)
    duplicates, pieces, new = [], [], []
    for j in left_a:
        c = after[j]
        same = sigs_before.get(sig(c), [])
        if same and None not in sig(c):
            duplicates.append({"after": j, "clip": describe(c), "same_signature_as": [describe(before[i]) for i in same], "source_is_unique": len(same) == 1})
            continue
        host = [i for i, b in enumerate(before) if b.get("media") == c.get("media") and b.get("kind") == c.get("kind") and None not in (b.get("in_ticks"), b.get("out_ticks"), c.get("in_ticks"), c.get("out_ticks"))
                and int(b["in_ticks"]) <= int(c["in_ticks"]) and int(c["out_ticks"]) <= int(b["out_ticks"])]
        if host:
            pieces.append({"after": j, "clip": describe(c), "inside_before_clips": [describe(before[i]) for i in host]})
        else:
            new.append({"after": j, "clip": describe(c)})
    deleted = [{"before": i, "clip": describe(before[i])} for i in left_b]
    return {"pairs": pairs, "ambiguous": ambiguous, "duplicates": duplicates, "pieces": pieces, "new": new, "deleted": deleted,
            "summary": {"before": nb, "after": na, "paired": len(pairs), "unchanged": sum(1 for p in pairs if p["changes"] == ["unchanged"]),
                        "node_id_changed": sum(1 for p in pairs if "node_id_changed" in p["changes"]), "ambiguous_groups": len(ambiguous), "duplicates": len(duplicates),
                        "pieces": len(pieces), "new": len(new), "deleted": len(deleted),
                        "changed_by_id": [{"node_id": p["node_id_before"], "changes": p["changes"]} for p in pairs if p["how"] == "node_id" and p["changes"] != ["unchanged"]]}}


def twin_groups(clips: list[dict]) -> list[dict]:
    """Clips with the same kind, file and source In/Out (several instances of one signature)."""
    g: dict[tuple, list[dict]] = defaultdict(list)
    for c in clips:
        if None not in sig(c):
            g[sig(c)].append(c)
    return [{"signature": {"media": k[1], "in_ticks": k[2], "out_ticks": k[3]}, "count": len(v), "node_ids": [c.get("node_id") for c in v], "node_ids_distinct": len({c.get("node_id") for c in v}) == len(v) and None not in {c.get("node_id") for c in v},
             "positions": [{"track": c["track"], "start_ticks": c["start_ticks"]} for c in v]} for k, v in g.items() if len(v) > 1]


def adjacent_segments(clips: list[dict]) -> list[dict]:
    """Pairs of clips on one track, same file, consecutive on the timeline AND in the source (a.out == b.in and a.end == b.start)."""
    out = []
    for a in clips:
        for b in clips:
            if a is b or a.get("media") is None or a.get("kind") != b.get("kind") or a.get("track") != b.get("track") or a.get("media") != b.get("media"):
                continue
            if None in (a.get("out_ticks"), b.get("in_ticks"), a.get("end_ticks"), b.get("start_ticks")):
                continue
            if a["out_ticks"] == b["in_ticks"] and a["end_ticks"] == b["start_ticks"]:
                out.append({"first": describe(a), "second": describe(b)})
    return out


def split_pieces(before_clip: dict, after: list[dict]) -> list[dict]:
    """After a split: the clips of the same file whose source ranges lie inside the original range and together cover it without a gap."""
    inside = [c for c in after if c.get("media") == before_clip.get("media") and c.get("kind") == before_clip.get("kind") and None not in (c.get("in_ticks"), c.get("out_ticks"))
              and int(before_clip["in_ticks"]) <= int(c["in_ticks"]) and int(c["out_ticks"]) <= int(before_clip["out_ticks"])]
    inside.sort(key=lambda c: int(c["in_ticks"]))
    if len(inside) < 2:
        return []
    ok = int(inside[0]["in_ticks"]) == int(before_clip["in_ticks"]) and int(inside[-1]["out_ticks"]) == int(before_clip["out_ticks"]) and \
        all(int(a["out_ticks"]) == int(b["in_ticks"]) for a, b in zip(inside, inside[1:]))
    return inside if ok else []
