"""The numbered sentences of a part's voice, as the user sees them when choosing the climax range.

A sentence ends where the audio alignment marks a gap that ends a sentence, exactly as the pacing step splits them, so sentence N here is sentence N there.
Nothing is computed from Claude: it only needs the saved transcript and alignment of the transcription step.
"""
from typing import Any, Optional

from app.build.store import read_optional


def sentence_list(paths, part_id: str) -> Optional[list[dict[str, Any]]]:
    """[{n, text, start_seconds, end_seconds}] (1-based), or None when the part has not been transcribed yet."""
    tr, al = read_optional(paths.transcript(part_id)), read_optional(paths.alignment(part_id))
    if not tr or not al or not tr.get("words"):
        return None
    gap_after = {g["after_word_id"]: g for g in al.get("gaps", [])}
    out: list[dict[str, Any]] = []
    cur: list[dict] = []
    for w in tr["words"]:
        cur.append(w)
        g = gap_after.get(w["word_id"])
        if g is not None and g.get("sentence_end"):
            out.append({"n": len(out) + 1, "text": " ".join(x["text"].strip() for x in cur), "start_seconds": cur[0]["start_seconds"], "end_seconds": w["end_seconds"]})
            cur = []
    if cur:
        out.append({"n": len(out) + 1, "text": " ".join(x["text"].strip() for x in cur), "start_seconds": cur[0]["start_seconds"], "end_seconds": cur[-1]["end_seconds"]})
    return out
