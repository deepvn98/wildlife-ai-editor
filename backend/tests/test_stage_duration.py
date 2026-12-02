"""The processing time of a pipeline step: the last attempt, started to finished."""
from app.build.pipeline import _duration


def test_duration_of_the_last_attempt():
    assert _duration("2026-11-21T08:16:09Z", "2026-11-21T08:23:09Z") == 420.0


def test_no_duration_while_the_step_runs_again_or_when_a_time_is_missing():
    assert _duration("2026-11-21T08:16:09Z", "2026-11-21T08:06:27Z") is None, "finished_at belongs to an earlier attempt"
    assert _duration(None, "2026-11-21T08:06:27Z") is None and _duration("2026-11-21T08:16:09Z", None) is None and _duration("x", "y") is None
