"""Evidence-tiered picture events from per-frame features (numpy only). A port of the validated v2 logic (the experiments' v2.py + scenelib.descriptor), unchanged in its numbers, taking the
features in memory instead of from files. Every parameter is in P so it can be reported.

  CLEAR        object evidence + motion measured ON that object/body part + semantic consistency, nothing contradicting
  REVIEW       object evidence + motion on the object, but one required piece missing / low resolution / inferred sound
  INSUFFICIENT otherwise (SigLIP-only or flow-only evidence is never enough)
"""
from typing import Optional

import numpy as np

from . import defs as D

CELL = 7.5  # flow grid cell in the 480x270 analysis frame
P = {
    "yolo_strong": 0.5, "yolo_weak": 0.25, "sig_strong": 0.85, "sig_weak": 0.5,
    "L_thr_bw_s": 0.15, "L_clear_bw_s": 0.5, "L_run_bw_s": 0.9,
    "A_thr": 2.0, "A_abs": 0.3, "cad_thr": 0.30,
    "contra_p": 0.5, "support_p": 0.6, "weak_support_p": 0.3, "surf_p": 0.6, "drink_p": 0.8,
    "min_seg_s": 0.5, "merge_gap_s": 0.4, "win_s": 0.5,
    "snarl_p": 0.28, "snarl_min_s": 0.25,         # open-mouth growl evidence (new): share of the 'snarling with open mouth' prompt, smoothed. 0.28 separates the two clips with a seen growl (0.39, 0.30) from all 23 other lion clips (max 0.24)
}
NOMINAL_FPS = 30.0


def softmax(z):
    z = z - z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)


def smooth(x, n):
    x = np.asarray(x, float)
    if n <= 1:
        return x
    k = np.ones(n) / n
    pad = np.pad(np.where(np.isnan(x), np.nanmedian(x) if np.any(~np.isnan(x)) else 0, x), (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(pad, k, mode="valid")


def segments(t, mask, min_len, gap):
    out, s = [], None
    for k, f in enumerate(mask):
        if f and s is None:
            s = k
        if (not f or k == len(mask) - 1) and s is not None:
            e = k if not f else k + 1
            out.append([float(t[s]), float(t[e - 1] + (t[1] - t[0]))])
            s = None
    m = []
    for a in out:
        if m and a[0] - m[-1][1] <= gap:
            m[-1][1] = a[1]
        else:
            m.append(a)
    return [(round(a, 2), round(b, 2)) for a, b in m if b - a >= min_len]


def cadence(x, fs=30.0, win=60):
    """share of power (0.3-6 Hz) lying in 0.7-3.5 Hz over a sliding window"""
    n = len(x)
    out = np.full(n, np.nan)
    for i in range(0, n):
        a, b = max(0, i - win // 2), min(n, i + win // 2)
        if b - a < win // 2:
            continue
        seg = x[a:b] - np.nanmean(x[a:b])
        seg = np.nan_to_num(seg)
        f = np.fft.rfftfreq(len(seg), 1 / fs)
        pw = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
        tot = pw[(f >= 0.3) & (f <= 6)].sum()
        if tot > 1e-9:
            out[i] = pw[(f >= 0.7) & (f <= 3.5)].sum() / tot
    return out


def analyse(rows: list, flow: np.ndarray, cam: np.ndarray, emb: dict, te: dict, scale: float, p: dict = P) -> dict:
    """rows: per-frame dicts (dets, dup, cut ...) at 30 fps; flow (n,36,64,2); cam (n,7); emb {'emb','t','crop'}; te: text embeddings per task ('sp','su','ac','pr')."""
    n = len(rows)
    t = np.arange(n) / NOMINAL_FPS
    n_pa = len(D.PRESENCE_ANIMAL)

    def sig(task, crop):
        sel = emb["crop"] == crop
        E, T = emb["emb"][sel], emb["t"][sel]
        return T, softmax(scale * E @ te[task].T)

    Tf, Ppr = sig("pr", "full")
    P_animal = np.interp(t, Tf, Ppr[:, :n_pa].sum(1))
    Ta, Pac = sig("ac", "ctx")
    Ps = lambda lab: np.interp(t, Ta, Pac[:, D.ACT.index(lab)])  # noqa: E731
    walk_run = np.maximum(Ps("walking"), Ps("running"))
    run_p = Ps("running")
    contra = np.maximum(Ps("standing still"), Ps("lying down"))
    drink = Ps("drinking water")
    snarl = Ps("snarling with open mouth")
    Tl, Psu = sig("su", "lower")
    yconf = np.array([max([d["conf"] for d in r["dets"] if d["animal"]] or [0.0]) for r in rows])
    trans = np.full(n, np.nan)
    artic = np.full(n, np.nan)
    roi_mode = np.zeros(n, int)
    tiny = np.zeros(n, bool)
    noise_all = []
    for i in range(1, n):
        if rows[i]["dup"] or not np.any(flow[i]):
            continue
        F = flow[i]
        boxes = [d["box"] for d in rows[i]["dets"] if d["animal"] and d["conf"] >= p["yolo_weak"]]
        mask = np.zeros(F.shape[:2], bool)
        for b in boxes:
            mask[max(0, int(b[1] / CELL) - 1):int(b[3] / CELL) + 2, max(0, int(b[0] / CELL) - 1):int(b[2] / CELL) + 2] = True
        bgc = F[~mask]
        noise = float(np.median(np.linalg.norm(bgc - np.median(bgc, 0), axis=1))) if len(bgc) > 60 else np.nan
        noise_all.append(noise)
        Mc = cam[i]
        rel = Mc[6] > 0.5
        sp, ar, wts = [], [], []
        for b in sorted(boxes, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))[:4]:
            x1, y1, x2, y2 = int(b[0] / CELL), int(b[1] / CELL), int(np.ceil(b[2] / CELL)), int(np.ceil(b[3] / CELL))
            x1, y1, x2, y2 = max(0, x1), max(0, y1), min(64, x2), min(36, y2)
            if x2 - x1 < 1 or y2 - y1 < 1:
                continue
            R = F[y1:y2, x1:x2].reshape(-1, 2)
            med = np.median(R, 0)
            w = (b[2] - b[0]) * (b[3] - b[1])
            if rel:
                c = np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2])
                pred = np.array([[Mc[0], Mc[1]], [Mc[3], Mc[4]]]) @ c + np.array([Mc[2], Mc[5]]) - c
                sp.append(float(np.linalg.norm(med - pred)) * 30.0 / max(b[2] - b[0], 1.0))
            lo = F[y1 + int(0.6 * (y2 - y1)):y2, x1:x2].reshape(-1, 2)
            if len(lo) >= 6:
                ar.append(float(np.median(np.linalg.norm(lo - med, axis=1))))
                wts.append(w)
            else:
                tiny[i] = True
        if sp:
            trans[i] = float(np.median(sp))
        if ar:
            artic[i] = float(np.average(ar, weights=wts))
        if boxes:
            roi_mode[i] = 1
        if not boxes or (np.isnan(artic[i]) and np.isnan(trans[i])):
            if P_animal[i] >= p["sig_strong"]:
                lo = F[int(0.4 * 36):, :].reshape(-1, 2)
                med = np.median(F.reshape(-1, 2), 0)
                artic[i] = float(np.median(np.linalg.norm(lo - med, axis=1)))
                roi_mode[i] = 2
    nz = np.nanmedian(noise_all) if noise_all and not np.all(np.isnan(noise_all)) else np.nan
    floor = max(0.05, nz if not np.isnan(nz) else 0.05)

    def fill(x):
        x = x.copy()
        idx = np.where(~np.isnan(x))[0]
        if len(idx) == 0:
            return x
        return np.interp(np.arange(len(x)), idx, x[idx], left=np.nan, right=np.nan)

    transf, articf = fill(trans), fill(artic)
    W = int(p["win_s"] * 30)
    Ls = smooth(transf, W)
    Rs = smooth(articf / floor, W)
    cad = cadence(np.nan_to_num(articf / floor, nan=0.0))
    ys = smooth(yconf, 15)
    pas = smooth(P_animal, 15)
    strong = (ys >= p["yolo_strong"]) | (pas >= p["sig_strong"])
    weak = (ys >= p["yolo_weak"]) | (pas >= p["sig_weak"])
    L = (Ls >= p["L_thr_bw_s"]) & ~np.isnan(Ls)
    Lc = (Ls >= p["L_clear_bw_s"]) & ~np.isnan(Ls)
    A = (Rs >= p["A_thr"]) & (Rs * floor >= p["A_abs"]) & ~np.isnan(Rs)
    Acad = A & (cad >= p["cad_thr"])
    wr = smooth(walk_run, 15)
    sup = wr >= p["support_p"]
    wsup = wr >= p["weak_support_p"]
    con = smooth(contra, 15) >= p["contra_p"]
    drk = smooth(drink, 15) >= p["drink_p"]
    Tsp0, Psp0 = sig("sp", "animals")
    sp_mean = Psp0.mean(0)
    is_bird = D.SPECIES[int(sp_mean.argmax())] == "bird" and sp_mean.max() >= p["surf_p"]
    tier = np.zeros(n, int)
    for i in range(n):
        if not weak[i] or is_bird or con[i] or drk[i]:
            continue
        loco = L[i] and roi_mode[i] == 1
        limb = Acad[i] and wsup[i]
        if not (loco or limb):
            continue
        tier[i] = 2 if (strong[i] and Lc[i] and roi_mode[i] == 1 and sup[i]) else 1
    res = {"dur": n / 30.0, "floor": float(floor), "yolo_max": float(ys.max()), "P_animal_mean": float(pas.mean()),
           "series": {"t": t, "L": Ls, "R": Rs, "cad": cad, "yolo": ys, "pa": pas, "sup": wr, "contra": smooth(contra, 15), "tier": tier, "tiny": tiny, "roi": roi_mode, "snarl": smooth(snarl, 15)}}
    items = []
    for tier_v in (2, 1):
        m = tier == tier_v if tier_v == 2 else tier >= 1
        for a, b in segments(t, m, p["min_seg_s"], p["merge_gap_s"]):
            ia, ib = int(a * 30), min(n, int(b * 30))
            frac_clear = float((tier[ia:ib] == 2).mean())
            if tier_v == 1 and frac_clear >= 0.6:
                continue
            seg_t = (Tl >= a) & (Tl <= b)
            su = Psu[seg_t].mean(0) if seg_t.any() else Psu.mean(0)
            su_lab, su_p = D.SURF[int(su.argmax())], float(su.max())
            tier_name = "CLEAR" if (tier_v == 2 and su_p >= p["surf_p"]) else "REVIEW"
            kind = "gallop" if np.nanmean(Ls[ia:ib]) >= p["L_run_bw_s"] else "footsteps"
            items.append({"type": kind, "window": (a, b), "tier": tier_name, "surface": su_lab, "surface_p": round(su_p, 2),
                          "L": round(float(np.nanmean(Ls[ia:ib])), 2), "R": round(float(np.nanmean(Rs[ia:ib])), 1), "cad": round(float(np.nanmean(cad[ia:ib])), 2)})
    dm = (smooth(drink, 15) >= p["drink_p"]) & strong & (~np.nan_to_num(L, nan=0).astype(bool))
    for a, b in segments(t, dm, 1.0, p["merge_gap_s"]):
        seg_t = (Tl >= a) & (Tl <= b)
        su = Psu[seg_t].mean(0) if seg_t.any() else Psu.mean(0)
        if D.SURF[int(su.argmax())] in ("shallow water", "wet mud") and su.max() >= p["surf_p"]:
            items.append({"type": "drinking", "window": (a, b), "tier": "REVIEW", "surface": D.SURF[int(su.argmax())], "surface_p": round(float(su.max()), 2)})
    for r in rows:
        if r.get("cut", 0) > 0.35 and not r["dup"]:
            items.append({"type": "scene_cut", "window": (r["t"], r["t"]), "tier": "CLEAR"})
    # open-mouth growl windows (new): a candidate for ONE short growl sound, never a certainty
    sn = (smooth(snarl, 15) >= p["snarl_p"]) & strong
    for a, b in segments(t, sn, p["snarl_min_s"], p["merge_gap_s"]):
        items.append({"type": "snarl", "window": (a, b), "tier": "REVIEW", "p": round(float(np.mean(smooth(snarl, 15)[int(a * 30):max(int(a * 30) + 1, int(b * 30))])), 2)})
    res["items"] = items
    Tsp, Psp = sig("sp", "animals")
    sm = Psp.mean(0)
    res["species"] = (D.SPECIES[int(sm.argmax())], round(float(sm.max()), 2))
    res["_Psu_mean"], res["_Psp_mean"] = Psu.mean(0), sm
    return res


def describe(res: dict, rows: list, emb: dict, te: dict, scale: float, ) -> dict:
    """The compact per-clip description the planner uses (replaces scenelib.descriptor). Plain JSON types only."""
    S = res["series"]
    Psu = res["_Psu_mean"]
    Psp = res["_Psp_mean"]
    sel = emb["crop"] == "ctx"
    Pa = softmax(scale * emb["emb"][sel] @ te["ac"].T).mean(0)
    sp, spp = D.SPECIES[int(Psp.argmax())], float(Psp.max())
    su = D.SURF[int(Psu.argmax())]
    items = [i for i in res["items"] if i["type"] in ("footsteps", "gallop")]
    selw = emb["crop"] == "full"
    Pw = softmax(scale * emb["emb"][selw] @ te["tp"].T).mean(0) if "tp" in te else None
    sela = emb["crop"] == "animals"
    cub = None
    if "cub" in te and sela.any():
        sc = scale * emb["emb"][sela] @ te["cub"].T                      # rows x (young + adult prompts)
        pr = softmax(sc)
        cub = float(pr[:, :len(D.CUB_YOUNG)].sum(1).mean())
    d = {"animals": bool(np.mean(S["pa"]) >= 0.6 or res["yolo_max"] >= 0.5), "species": sp if sp != "no animal" and spp >= 0.5 else None, "species_p": round(spp, 3),
         "group": D.GROUP_OF.get(su) if Psu.max() >= 0.5 else None, "surface": su, "surface_p": round(float(Psu.max()), 3), "contra": round(float(np.mean(S["contra"] >= 0.5)), 3),
         "event_s": round(float(sum(i["window"][1] - i["window"][0] for i in items)), 3), "gallop_s": round(float(sum(i["window"][1] - i["window"][0] for i in items if i["type"] == "gallop")), 3),
         "clear_s": round(float(sum(i["window"][1] - i["window"][0] for i in items if i["tier"] == "CLEAR")), 3),
         "items": [{**i, "window": [float(i["window"][0]), float(i["window"][1])]} for i in res["items"]],
         "p_run": round(float(Pa[D.ACT.index("running")]), 3), "nbox": float(np.median([sum(1 for dd in q["dets"] if dd["animal"] and dd["conf"] >= 0.4) for q in rows])) if rows else 0.0,
         "water_score": round(float(Pw[0] + Pw[1] + Pw[2]), 3) if Pw is not None else None, "cub_score": round(cub, 3) if cub is not None else None, "duration": round(res["dur"], 3),
         "snarl_max": round(float(np.nanmax(S["snarl"])), 3), "snarl_t": round(float(S["t"][int(np.nanargmax(S["snarl"]))]), 2)}
    d["foot"] = "HOOF" if d["species"] in D.HOOF else ("PAW" if d["species"] in D.PAW else None)
    return d
