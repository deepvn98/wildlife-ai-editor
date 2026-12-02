"""Local picture analysis for the automatic Sound Designer.

events.py   numpy only: turns per-frame features (YOLO boxes, optical flow, SigLIP embeddings) into evidence-tiered events and a compact per-clip description. Unit-tested.
worker.py   torch + OpenCV + ultralytics: decodes a clip, extracts the features, calls events.py. It runs in a SEPARATE Python (the "analysis environment"), never inside the backend process,
            so the backend itself needs none of these heavy packages.
"""
