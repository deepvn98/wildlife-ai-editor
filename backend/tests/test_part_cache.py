"""One Claude call per part, and an accepted answer survives a failure of a later part (the step is re-run: only the failed part is asked again)."""
from types import SimpleNamespace

import pytest

from app.ai.claude_runner import ClaudeResult
from app.build.stages import common
from app.build.store import Paths


class FakeRunner:
    def __init__(self, fail_on=()):
        self.calls, self.fail_on = [], set(fail_on)

    def config(self, stage):
        return "m", "high"

    def call(self, *, stage, prompt, schema, validate=None, log_dir=None, timeout=420.0, **_):
        self.calls.append((prompt, timeout))
        if prompt in self.fail_on:
            raise RuntimeError("claude_timeout")
        data = {"parts": [{"part_id": prompt}]}
        validate(data)
        return ClaudeResult(data=data, model="m", effort="high", elapsed_ms=5, cost_usd=0.5, attempts=1)


def make(tmp_path, runner):
    paths = Paths(tmp_path)
    paths.ai_calls.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(runner=runner), paths


def ok(d):
    if not d["parts"]:
        raise ValueError("empty")


def test_only_the_failed_part_is_asked_again(tmp_path):
    r = FakeRunner(fail_on={"p3"})
    svc, paths = make(tmp_path, r)
    for pid in ("p1", "p2"):
        res, cached = common.call_cached(svc, paths, "action_sequence", pid, pid, {}, ok, 900.0)
        assert not cached and res.cost_usd == 0.5
    with pytest.raises(RuntimeError):
        common.call_cached(svc, paths, "action_sequence", "p3", "p3", {}, ok, 900.0)
    r.fail_on.clear()
    r.calls.clear()
    out = [common.call_cached(svc, paths, "action_sequence", pid, pid, {}, ok, 900.0) for pid in ("p1", "p2", "p3")]
    assert [c for _, c in out] == [True, True, False] and [p for p, _ in r.calls] == ["p3"]
    assert out[0][0].cost_usd == 0.0, "a reused answer costs nothing"


def test_a_changed_input_or_a_finished_step_asks_claude_again(tmp_path):
    r = FakeRunner()
    svc, paths = make(tmp_path, r)
    common.call_cached(svc, paths, "visual_plan", "p1", "p1", {}, ok, 900.0)
    assert common.call_cached(svc, paths, "visual_plan", "p1", "p1", {}, ok, 900.0)[1] is True
    r2 = FakeRunner()
    svc.runner = r2
    # same part, different prompt (the input changed): never reuse
    assert common.call_cached(svc, paths, "visual_plan", "p1", "p1 changed", {}, ok, 900.0)[1] is False
    common.clear_part_cache(paths, "visual_plan")
    assert common.call_cached(svc, paths, "visual_plan", "p1", "p1 changed", {}, ok, 900.0)[1] is False
