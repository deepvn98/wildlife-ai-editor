"""A Narration built by hand for tests: the labels of a few beats already placed on the timeline (no Claude, no Premiere)."""
from app.sfx.narration import Narration, TagEvent


def narration(total: float, events=(), covered=None) -> Narration:
    """`events`: (event, state, species list, start, end[, confidence]). `covered`: timeline stretches with verified narration (default: all of 0..total)."""
    n = Narration()
    n.beat_spans = list(covered) if covered is not None else [(0.0, total)]
    for i, e in enumerate(events):
        ev, state, sp, a, b = e[:5]
        n.events.append(TagEvent(ev, state, e[5] if len(e) > 5 else 0.9, list(sp), f"quote {i}", f"b{i + 1:02d}", "seg", [(a, b)]))
    n.status = {"seg": {"tags": "present", "voice": "verified", "why": ""}}
    return n
