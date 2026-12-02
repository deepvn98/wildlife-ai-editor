"""Scenes by MOVEMENT CHAIN (port of the validated experiment code, unchanged logic).

A scene starts and ends on clips that show movement; clips in between must still show animals that are not at rest, with at most `bridge` consecutive weak clips.
Surface and species do NOT split scenes (they are noisy per clip); they only vote on which sound the whole scene gets.
PARAMS are the ones that produced the scene plan the user listened to and approved on the real project (movement = at least 0.5 s of detected footsteps, no run-share gate). A later retuning for another
reference project (motion_s 1.0, motion_p_run 0.2) finds NO water scene in the approved film, so it is not used."""
from typing import Optional

PARAMS = {"motion_s": 0.5, "bridge": 1, "need_motion_clips": 2, "rest": 0.5, "gap_s": 0.3, "min_scene_s": 4.0, "bridge_needs_animals": True,
          "split_species_conf": None, "split_surface_conf": None, "max_scene_s": None, "min_density": 0.0, "motion_p_run": 0.0}
RUN_THRESHOLD = 0.4          # share of the 'running' prompt over a scene's movement clips: at or above = run, below = walk (decided per scene: event-level labels are close to chance)


def _conflict(a: dict, b: dict, p: dict) -> bool:
    c = p.get("split_species_conf")
    if c and a.get("foot") and b.get("foot") and a["foot"] != b["foot"] and a.get("species_p", 0) >= c and b.get("species_p", 0) >= c:
        return True
    c = p.get("split_surface_conf")
    if c and a.get("group") and b.get("group") and a["group"] != b["group"] and a.get("surface_p", 0) >= c and b.get("surface_p", 0) >= c:
        return True
    return False


def build_scenes(desc: list[dict], p: Optional[dict] = None) -> list[list[int]]:
    """desc: clip descriptions sorted by timeline start, each with t0, t1, ok, reversed, animals, contra, event_s, p_run. Returns lists of indices into desc."""
    p = p or PARAMS

    def motion(d):
        return d.get("ok", True) and d["event_s"] >= p["motion_s"] and d.get("p_run", 1.0) >= p.get("motion_p_run", 0.0) and not d.get("reversed")

    def weak(d):
        return d.get("ok", True) and not d.get("reversed") and d["animals"] and d["contra"] < p["rest"]

    n, i, scenes = len(desc), 0, []
    while i < n:
        if not motion(desc[i]):
            i += 1
            continue
        members, j, last_motion, weak_run = [i], i + 1, i, 0
        while j < n and desc[j]["t0"] - desc[j - 1]["t1"] <= p["gap_s"]:
            if _conflict(desc[members[-1]], desc[j], p):
                break
            if motion(desc[j]):
                members.append(j)
                last_motion, weak_run = j, 0
            elif weak(desc[j]) and weak_run < p["bridge"]:
                members.append(j)
                weak_run += 1
            else:
                break
            j += 1
        members = [m for m in members if m <= last_motion]
        chunks = [members]
        mx = p.get("max_scene_s")
        if mx and desc[members[-1]]["t1"] - desc[members[0]]["t0"] > mx:
            chunks, cur = [], []
            for m in members:
                if cur and desc[m]["t1"] - desc[cur[0]]["t0"] > mx:
                    chunks.append(cur)
                    cur = []
                cur.append(m)
            if cur:
                chunks.append(cur)
        for ch in chunks:
            while ch and not motion(desc[ch[-1]]):
                ch = ch[:-1]
            while ch and not motion(desc[ch[0]]):
                ch = ch[1:]
            if not ch:
                continue
            nm = sum(1 for m in ch if motion(desc[m]))
            if nm >= p["need_motion_clips"] and desc[ch[-1]]["t1"] - desc[ch[0]]["t0"] >= p["min_scene_s"] and nm / len(ch) >= p.get("min_density", 0.0):
                scenes.append(ch)
        i = max(j, i + 1)
    return scenes
