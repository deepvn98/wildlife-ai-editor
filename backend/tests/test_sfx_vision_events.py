"""events.py on synthetic features (numpy only): the reasoning around the picture evidence, without any model."""
import numpy as np

from app.sfx.vision import defs as D
from app.sfx.vision import events as E

N = 90


def world(act_hot: str, with_animal=True):
    dim = 8
    rows = [{"i": i, "t": round(i / 30, 4), "dup": False, "dets": [{"cls": "lion", "animal": True, "conf": 0.9, "box": [100, 60, 300, 220]}] if with_animal else []} for i in range(N)]
    flow = np.zeros((N, 36, 64, 2), np.float32)
    cam = np.zeros((N, 7), np.float32)
    emb = {"emb": np.tile(np.eye(dim)[0], (4 * 30, 1)).astype(np.float32), "t": np.repeat(np.arange(30) / 10.0, 4), "crop": np.tile(np.array(["full", "animals", "ctx", "lower"]), 30)}
    def text(labels, hot):
        m = np.tile(np.eye(dim)[3], (len(labels), 1)).astype(np.float32)
        if hot in labels:
            m[labels.index(hot)] = np.eye(dim)[0]
        return m
    te = {"ac": text(D.ACT, act_hot), "su": text(D.SURF, "dry grass"), "sp": text(D.SPECIES, "lion"), "pr": text(D.PRESENCE_ANIMAL + D.PRESENCE_NONANIMAL, "a photo of a wild animal"),
          "tp": text(D.WATER_PROMPTS, "dry land with no water"), "cub": text(D.CUB_YOUNG + D.CUB_ADULT, "a photo of an adult lion")}
    return rows, flow, cam, emb, te


def test_open_mouth_evidence_gives_one_growl_window_and_still_never_footsteps():
    rows, flow, cam, emb, te = world("snarling with open mouth")
    res = E.analyse(rows, flow, cam, emb, te, 100.0)
    d = E.describe(res, rows, emb, te, 100.0)
    sn = [i for i in d["items"] if i["type"] == "snarl"]
    assert len(sn) == 1 and sn[0]["p"] > 0.9 and d["snarl_max"] > 0.9
    assert not [i for i in d["items"] if i["type"] in ("footsteps", "gallop")]                      # no measured motion: no footsteps from a still picture
    assert d["species"] == "lion" and d["foot"] == "PAW" and d["cub_score"] < 0.5


def test_a_standing_animal_gets_no_growl_and_no_events():
    rows, flow, cam, emb, te = world("standing still")
    d = E.describe(E.analyse(rows, flow, cam, emb, te, 100.0), rows, emb, te, 100.0)
    assert not d["items"] and d["contra"] > 0.9 and d["snarl_max"] < 0.1


def test_the_description_is_plain_json():
    import json
    rows, flow, cam, emb, te = world("walking")
    d = E.describe(E.analyse(rows, flow, cam, emb, te, 100.0), rows, emb, te, 100.0)
    assert json.loads(json.dumps(d))["duration"] == 3.0
