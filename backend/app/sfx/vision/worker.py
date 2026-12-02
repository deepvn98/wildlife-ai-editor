"""Analysis worker: decodes clips, extracts YOLOv8 / optical-flow / SigLIP features and writes one compact JSON description per clip (events.py does the reasoning).

Run it with the ANALYSIS environment's Python, never inside the backend process:
    python worker.py --request request.json
request.json: {"clips": [{"key", "path", "in_s", "out_s"}], "out_dir": "...", "yolo_weights": "...", "max_s": 12.0}
stdout: one line per event, "PROGRESS {json}" (clip started / finished / failed). Everything stays on this machine; the only download is the SigLIP model on the first run (Hugging Face cache).
Same models, parameters and rules as the validated experiments: frames are resampled to a nominal 30 fps and each clip is cut at max_s seconds.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from app.sfx.vision import defs as D  # noqa: E402
from app.sfx.vision import events as E  # noqa: E402

ANIMAL_IDS = set(range(14, 24))                  # COCO: bird .. giraffe
FW, FH, GX, GY = 480, 270, 32, 18
NOM = 30.0


def emit(**kw):
    print("PROGRESS " + json.dumps(kw, ensure_ascii=False), flush=True)


def square(img, box):
    import cv2
    from PIL import Image
    h, w = img.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    c = img[y1:y2, x1:x2]
    if c.size == 0:
        c = img
    ch, cw = c.shape[:2]
    s = max(ch, cw)
    canvas = np.full((s, s, 3), 127, np.uint8)
    canvas[(s - ch) // 2:(s - ch) // 2 + ch, (s - cw) // 2:(s - cw) // 2 + cw] = c
    return Image.fromarray(cv2.cvtColor(cv2.resize(canvas, (224, 224), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB))


def crops_for(frame, dets, sx, sy):
    H, W = frame.shape[:2]
    an = [d for d in dets if d["animal"] and d["conf"] >= 0.25]
    if an:
        x1, y1 = min(d["box"][0] for d in an) * sx, min(d["box"][1] for d in an) * sy
        x2, y2 = max(d["box"][2] for d in an) * sx, max(d["box"][3] for d in an) * sy
    else:
        x1, y1, x2, y2 = 0, 0, W, H
    bw, bh = x2 - x1, y2 - y1
    pad = lambda f: (x1 - f * bw, y1 - f * bh, x2 + f * bw, y2 + f * bh)  # noqa: E731
    return {"full": (0, 0, W, H), "animals": pad(0.1), "ctx": pad(0.6), "lower": (0, 0.6 * H, W, H)}


class Models:
    def __init__(self, yolo_weights: str):
        import torch
        from transformers import AutoModel, AutoProcessor
        from ultralytics import YOLO
        self.torch = torch
        self.dev = "cuda" if torch.cuda.is_available() else "cpu"
        self.half = self.dev == "cuda"
        self.yolo = YOLO(yolo_weights)
        self.yolo.predict(np.zeros((640, 640, 3), np.uint8), device=0 if self.half else "cpu", half=self.half, verbose=False)
        self.proc = AutoProcessor.from_pretrained(D.MODEL_SIGLIP)
        dtype = torch.float16 if self.half else torch.float32
        self.sig = AutoModel.from_pretrained(D.MODEL_SIGLIP, torch_dtype=dtype).to(self.dev).eval()
        self.dtype = dtype
        self.te, self.scale = self._text()

    def _text(self):
        torch = self.torch
        labels = {"sp": (D.SPECIES_PROMPT, D.T_SP), "su": (D.SURF, D.T_SU), "ac": (D.ACT, D.T_AC), "pr": (D.PRESENCE_ANIMAL + D.PRESENCE_NONANIMAL, "{}"),
                  "tp": (D.WATER_PROMPTS, "{}"), "cub": (D.CUB_YOUNG + D.CUB_ADULT, "{}")}
        out = {}
        for key, (lab, tp) in labels.items():
            tok = self.proc(text=[tp.format(x) for x in lab], padding="max_length", return_tensors="pt", truncation=True).to(self.dev)
            with torch.no_grad():
                e = self.sig.get_text_features(**tok)
            out[key] = torch.nn.functional.normalize(e.float(), dim=-1).cpu().numpy()
        return out, float(self.sig.logit_scale.exp().item())

    def embed(self, imgs):
        torch = self.torch
        embs = []
        for j in range(0, len(imgs), 32):
            px = self.proc(images=imgs[j:j + 32], return_tensors="pt")["pixel_values"].to(self.dev, self.dtype)
            with torch.no_grad():
                e = self.sig.get_image_features(pixel_values=px)
            embs.append(torch.nn.functional.normalize(e.float(), dim=-1).cpu().numpy())
        return np.concatenate(embs) if embs else np.zeros((0, 768), np.float32)


def extract(m: Models, c: dict, max_s: float) -> tuple[list, np.ndarray, np.ndarray, dict, float]:
    import cv2
    cap = cv2.VideoCapture(c["path"])
    if not cap.isOpened():
        raise RuntimeError("the video file could not be opened")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    W, H = int(cap.get(3)), int(cap.get(4))
    sx, sy = W / FW, H / FH
    start_native = int(round(float(c["in_s"]) * fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_native)
    span = max(0.0, float(c["out_s"]) - float(c["in_s"]))
    ntarget = int(min(span, max_s) * NOM)
    xs, ys = np.meshgrid((np.arange(GX) + 0.5) * FW / GX, (np.arange(GY) + 0.5) * FH / GY)
    pts = np.stack([xs.ravel(), ys.ravel()], 1).astype(np.float32)
    flows, cams, rows, imgs, meta = [], [], [], [], []
    prev_g = prev_hist = None
    since = 1
    k, native, frame, ok = 0, start_native - 1, None, True
    while k < ntarget:
        want = start_native + int(round(k * fps / NOM))
        while native < want:
            ok, fr = cap.read()
            native += 1
            if not ok:
                break
            frame = fr
        if not ok:
            break
        fr = frame
        small = cv2.resize(fr, (FW, FH), interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        hist = cv2.normalize(cv2.calcHist([small], [0, 1, 2], None, [8, 8, 8], [0, 256] * 3), None).ravel()
        if prev_g is not None and float(np.mean(cv2.absdiff(g, prev_g))) < 0.35 and rows:
            last = dict(rows[-1])
            last.update({"i": k, "t": round(k / NOM, 4), "dup": True})
            rows.append(last)
            flows.append(np.zeros((36, 64, 2), np.float16))
            cams.append(np.zeros(7, np.float32))
            since += 1
            k += 1
            continue
        res = m.yolo.predict(fr, device=0 if m.half else "cpu", half=m.half, imgsz=640, conf=0.2, verbose=False)[0]
        dets = []
        for b in res.boxes:
            ci = int(b.cls)
            x1, y1, x2, y2 = (b.xyxy[0].cpu().numpy() * np.array([FW / W, FH / H, FW / W, FH / H])).tolist()
            dets.append({"cls": res.names[ci], "animal": ci in ANIMAL_IDS, "conf": round(float(b.conf), 3), "box": [round(v, 1) for v in (x1, y1, x2, y2)]})
        row = {"i": k, "t": round(k / NOM, 4), "dets": dets, "dup": False, "step": since}
        since = 1
        if prev_g is not None:
            row["cut"] = round(float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA)), 4)
            flow = cv2.calcOpticalFlowFarneback(prev_g, g, None, 0.5, 3, 15, 3, 5, 1.2, 0) / row["step"]
            fl = flow[pts[:, 1].astype(int), pts[:, 0].astype(int)]
            mask_animal = np.zeros(len(pts), bool)
            for d in dets:
                x1, y1, x2, y2 = d["box"]
                mg = 0.08
                mask_animal |= (pts[:, 0] > x1 - mg * FW) & (pts[:, 0] < x2 + mg * FW) & (pts[:, 1] > y1 - mg * FH) & (pts[:, 1] < y2 + mg * FH)
            bg = ~mask_animal
            use = bg if bg.sum() >= 40 else np.ones(len(pts), bool)
            row["bg_reliable"] = bool(bg.sum() >= 40)
            M, _ = cv2.estimateAffinePartial2D(pts[use], pts[use] + fl[use], method=cv2.RANSAC, ransacReprojThreshold=1.0)
            if M is None:
                M = np.array([[1, 0, 0], [0, 1, 0]], np.float64)
            flows.append(cv2.resize(flow, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float16))
            cams.append(np.array([M[0, 0], M[0, 1], M[0, 2], M[1, 0], M[1, 1], M[1, 2], float(row["bg_reliable"])], np.float32))
        else:
            flows.append(np.zeros((36, 64, 2), np.float16))
            cams.append(np.zeros(7, np.float32))
        rows.append(row)
        if k % 3 == 0:
            for cname, box in crops_for(fr, dets, sx, sy).items():
                imgs.append(square(fr, box))
                meta.append((row["t"], cname))
        prev_g, prev_hist = g, hist
        k += 1
    cap.release()
    if not rows:
        raise RuntimeError("no frame could be read from the requested range")
    emb = {"emb": m.embed(imgs), "t": np.array([x[0] for x in meta]), "crop": np.array([x[1] for x in meta])}
    return rows, np.stack(flows).astype(np.float32), np.stack(cams), emb, len(rows) / NOM


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True)
    a = ap.parse_args()
    req = json.loads(Path(a.request).read_text(encoding="utf-8"))
    out_dir = Path(req["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    max_s = float(req.get("max_s", 12.0))
    t0 = time.time()
    try:
        models = Models(req["yolo_weights"])
    except Exception as e:  # noqa: BLE001
        emit(event="fatal", error=f"{type(e).__name__}: {e}")
        return 2
    emit(event="models_ready", seconds=round(time.time() - t0, 1), device=models.dev)
    failed = 0
    for n, c in enumerate(req["clips"]):
        emit(event="clip_start", key=c["key"], n=n + 1, of=len(req["clips"]))
        t1 = time.time()
        try:
            rows, flow, cam, emb, dur = extract(models, c, max_s)
            res = E.analyse(rows, flow, cam, emb, models.te, models.scale)
            d = E.describe(res, rows, emb, models.te, models.scale)
            d.update({"key": c["key"], "analysis_version": D.ANALYSIS_VERSION, "analysed_s": round(dur, 2), "in_s": c["in_s"], "out_s": c["out_s"], "path": c["path"], "seconds_taken": round(time.time() - t1, 1)})
            (out_dir / f"{c['key']}.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            emit(event="clip_done", key=c["key"], seconds=d["seconds_taken"])
        except Exception as e:  # noqa: BLE001
            failed += 1
            emit(event="clip_failed", key=c["key"], error=f"{type(e).__name__}: {e}")
    emit(event="done", failed=failed, total=len(req["clips"]))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
