"""The production panel's read-only `readTimeline` command, run (from the real premiere.jsx) inside the fake Premiere, and its output fed to the backend's Picture Lock code.
Proves: it reads, it refuses the wrong project/sequence, it never calls a writing API, and the backend accepts its format. It says nothing about the real Premiere
(the same command was run on the real one separately)."""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "backend"))

from test_probe_offline import MockPremiere  # noqa: E402

from app.picturelock import snapshot as snap  # noqa: E402
from app.picturelock.readback import assemble  # noqa: E402

PANEL_JSX = (HERE.parents[3] / "anm-premiere-panel" / "jsx" / "premiere.jsx").resolve()
FILES = ["c:/m/a.mov", "c:/m/b.mov", "c:/m/c.mov"]


@pytest.fixture
def mock():
    made = []

    def make(opts=None):
        m = MockPremiere(opts)
        made.append(m)
        return m
    yield make
    for m in made:
        m.close()


def setup(m, tmp_path):
    f = tmp_path / "copy.prproj"
    f.write_bytes(b"x")
    m.human(op="build", path=str(f).replace("\\", "/"), n=6, files=FILES, v2=True)
    m("$.evalFile(" + json.dumps(str(PANEL_JSX).replace("\\", "/")) + "); typeof ANM")
    return str(f)


def call(m, **args):
    raw = m("ANM.call(" + json.dumps("readTimeline") + "," + json.dumps(json.dumps(args)) + ")")
    return json.loads(raw)


def pages(m, path, expect=None):
    head = call(m, allow_project=path, expect_sequence_id=expect)
    assert head["ok"], head
    out = [head["data"]]
    for kind, n in (("V", head["data"]["video_track_count"]), ("A", head["data"]["audio_track_count"])):
        for i in range(n):
            p = call(m, allow_project=path, expect_sequence_id=head["data"]["sequence_id"], track=kind, index=i)
            assert p["ok"], p
            out.append(p["data"])
    return out


def test_it_reads_the_timeline_and_the_backend_accepts_the_format(mock, tmp_path):
    m = mock()
    path = setup(m, tmp_path)
    w0 = m("__writes__")
    pgs = pages(m, path)
    rb = assemble(pgs)
    assert rb["complete"] and rb["clips_expected"] == 7 == rb["clips_read"]
    cur = snap.build_current(rb)
    assert not cur["blockers"] and cur["fingerprint"] and len(cur["clips"]) == 6
    c = cur["clips"][0]
    assert c["node_id"] and str(int(c["start_ticks"])) == c["start_ticks"] and c["visual"][0][0] == "AE.ADBE Motion" and c["clip_class"] == "footage"
    assert pgs[1]["tracks"][0]["transitions"] == 0 and pgs[1]["tracks"][0]["muted"] is False
    assert m("__writes__") == w0, "readTimeline called no writing API"
    assert snap.build_current(assemble(pages(m, path)))["fingerprint"]["value"] == cur["fingerprint"]["value"], "two readings, one fingerprint"


def test_it_refuses_the_wrong_project_sequence_and_missing_permission(mock, tmp_path):
    m = mock()
    path = setup(m, tmp_path)
    assert "WRONG_PROJECT" in call(m, allow_project=str(tmp_path / "other.prproj"))["error"]
    assert "READONLY" in call(m)["error"]
    good = call(m, allow_project=path)["data"]
    assert "WRONG_SEQUENCE" in call(m, allow_project=path, expect_sequence_id="not-it")["error"]
    assert call(m, allow_project=path, expect_sequence_id=good["sequence_id"])["ok"]
    m("app.project.activeSequence = null; 0")
    assert "NO_ACTIVE_SEQUENCE" in call(m, allow_project=path)["error"]
    m("app.project = null; 0")
    assert "NO_PROJECT" in call(m, allow_project=path)["error"]


def test_unverifiable_visuals_are_reported_so_the_backend_refuses_to_lock(mock, tmp_path):
    for opts, code in (({"effect": True}, "unverified_effect"), ({"keyframed": True}, "keyframed_property"), ({"nested": True}, "nested_sequence"), ({"transitions": 2}, "transitions_present"),
                       ({"no_getvalue": True}, "visual_unreadable")):
        m = mock(opts)
        path = setup(m, tmp_path / code if (tmp_path / code).mkdir() is None else tmp_path)
        cur = snap.build_current(assemble(pages(m, path)))
        assert any(b["code"] == code for b in cur["blockers"]), (opts, cur["blockers"][:2])
