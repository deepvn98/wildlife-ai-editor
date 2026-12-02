"""Unit tests of the scheduler (the only component that decides final timestamps) and of the frame grid."""
import random

import pytest

from app.build import scheduler as sc
from app.build.scheduler import Config

CFG = Config()
FPS = [23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 59.94, 60.0]


# ------------------------------------------------------------------ the frame grid
@pytest.mark.parametrize("fps", FPS)
def test_snap_lands_on_the_frame_grid_and_never_moves_a_time_more_than_half_a_frame(fps):
    rnd = random.Random(7)
    for _ in range(300):
        t = rnd.uniform(0, 3600)
        s = sc.snap(t, fps)
        assert sc.frame_error(s, fps) < 1e-6
        assert abs(s - t) * fps <= 0.5 + 1e-9
    assert sc.snap(0.0, fps) == 0.0


@pytest.mark.parametrize("fps", FPS)
def test_check_frames_flags_only_what_is_further_than_the_tolerance(fps):
    one_frame = 1.0 / fps
    on_grid = [("a", 10 * one_frame), ("b", 99 * one_frame)]
    assert sc.check_frames(on_grid, fps, 1.0) == []
    off = [("half", 10.5 * one_frame)]
    assert sc.check_frames(off, fps, 1.0) == []  # half a frame is the most any time can be off the grid
    assert [x["label"] for x in sc.check_frames(off, fps, 0.25)] == ["half"]  # a stricter tolerance does catch it


@pytest.mark.parametrize("fps", FPS)
def test_compare_timestamps_allows_one_frame_of_drift_and_no_more(fps):
    f = 1.0 / fps
    planned = [("x", 12.0), ("y", 30.0)]
    assert sc.compare_timestamps(planned, [12.0 + 0.9 * f, 30.0 - 1.0 * f], fps)["ok"]
    bad = sc.compare_timestamps(planned, [12.0 + 1.2 * f, 30.0], fps)
    assert not bad["ok"] and bad["drifts"][0]["label"] == "x" and bad["drifts"][0]["error_frames"] == pytest.approx(1.2, abs=0.01)
    assert sc.compare_timestamps(planned, [12.0], fps)["count_mismatch"] == [2, 1]


# ------------------------------------------------------------------ gaps
def test_independent_sentences_get_the_users_rule_inside_the_band():
    d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_INDEPENDENT, CFG)
    assert d.final == 5.5 and d.additional == pytest.approx(4.9) and not d.stretched and not d.needs_approval
    assert CFG.band_low <= d.final <= CFG.band_high


def test_a_gap_the_recording_already_has_is_never_shortened():
    d = sc.resolve_gap("g1", 7.2, True, sc.ROLE_INDEPENDENT, CFG)
    assert d.final == 7.2 and d.additional == 0.0


def test_supporting_and_rest_gaps_follow_claude_inside_their_limits():
    d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_SUPPORTING, CFG, proposed=1.0)
    assert d.final == 1.0 and d.additional == pytest.approx(0.4)
    d = sc.resolve_gap("g2", 0.6, True, sc.ROLE_REST, CFG, proposed=9.0, max_gap=3.0)  # above its own max: clamped
    assert d.final == 3.0
    d = sc.resolve_gap("g3", 0.6, True, sc.ROLE_SUPPORTING, CFG, proposed=0.2)
    assert d.final == 0.6 and d.additional == 0.0, "grouped below the existing gap means no extra pause"
    d = sc.resolve_gap("g4", 0.6, True, sc.ROLE_REST, CFG, proposed=0.1, min_gap=2.0)
    assert d.final == 2.0


def test_an_unsafe_boundary_is_never_cut_and_is_flagged():
    d = sc.resolve_gap("g1", 0.2, False, sc.ROLE_INDEPENDENT, CFG)
    assert d.final == 0.2 and d.additional == 0.0 and sc.UNSAFE_VOICE_SPLIT in d.flags and not d.safe


def test_action_hold_stays_at_the_rule_without_real_action():
    for need in (None, 0.0, 0.4):  # none, or less than the minimum extension
        d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_ACTION_HOLD, CFG, max_gap=30.0, hold_need=need)
        assert d.final == 5.5 and not d.stretched


def test_action_hold_grows_by_what_the_real_action_needs():
    d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_ACTION_HOLD, CFG, max_gap=30.0, hold_need=12.0)
    assert d.final == pytest.approx(17.5) and d.stretched and not d.needs_approval and d.additional == pytest.approx(16.9)


def test_30_seconds_is_a_limit_and_not_a_default():
    assert CFG.action_hold_max_seconds >= 30.0
    d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_ACTION_HOLD, CFG, max_gap=30.0, hold_need=None)
    assert d.final == 5.5


def test_action_hold_beyond_the_maximum_is_capped_and_waits_for_approval():
    d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_ACTION_HOLD, CFG, max_gap=30.0, hold_need=40.0)
    assert d.final == 30.0 and d.needs_approval and d.requested == pytest.approx(45.5) and d.stretched
    d = sc.resolve_gap("g2", 0.6, True, sc.ROLE_ACTION_HOLD, CFG, max_gap=12.0, hold_need=10.0)  # Claude's own max is lower than the configured one
    assert d.final == 12.0 and d.needs_approval


def test_the_configured_maximum_can_be_raised_but_claude_cannot_exceed_it():
    big = Config(action_hold_max_seconds=45.0)
    d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_ACTION_HOLD, big, max_gap=45.0, hold_need=30.0)
    assert d.final == pytest.approx(35.5) and not d.needs_approval
    d = sc.resolve_gap("g2", 0.6, True, sc.ROLE_ACTION_HOLD, big, max_gap=100.0, hold_need=60.0)  # a larger max than the configured one is ignored
    assert d.final == 45.0 and d.needs_approval


def test_roles_follow_claude_first_then_the_pause_type():
    assert sc.role_for("supporting_continuation") == sc.ROLE_SUPPORTING
    assert sc.role_for("breath") == sc.ROLE_REST and sc.role_for("suspense") == sc.ROLE_REST
    assert sc.role_for(None) == sc.ROLE_INDEPENDENT and sc.role_for("sentence_gap") == sc.ROLE_INDEPENDENT
    assert sc.role_for("breath", "supporting") == sc.ROLE_SUPPORTING
    assert sc.role_for("breath", "nonsense") == sc.ROLE_REST


# ------------------------------------------------------------------ shots
def _shots(*lengths):
    return [{"clip_id": f"c{i}", "source_in_seconds": 10.0, "source_out_seconds": 10.0 + n} for i, n in enumerate(lengths)]


def test_layout_is_back_to_back_on_the_frame_grid_and_trims_the_last_shot():
    cfg = Config(fps=25.0, min_shot_seconds=0.4)
    placed, until = sc.layout(_shots(3.0, 4.0), 5.0, 9.0, cfg)
    assert [(s["edited_start"], s["edited_end"]) for s in placed] == [(5.0, 8.0), (8.0, 9.0)] and until == 9.0
    assert placed[1]["source_out_seconds"] == pytest.approx(11.0)  # in 10.0 + 1.0 s that fitted
    for s in placed:
        assert sc.frame_error(s["edited_start"], 25.0) < 1e-6 and sc.frame_error(s["edited_end"], 25.0) < 1e-6
    for a, b in zip(placed, placed[1:]):
        assert a["edited_end"] == b["edited_start"], "no gap and no overlap between shots"


def test_layout_leaves_a_slot_empty_rather_than_filling_it_with_a_sliver():
    cfg = Config(fps=25.0, min_shot_seconds=1.0)
    placed, until = sc.layout(_shots(3.0, 5.0), 0.0, 3.5, cfg)  # 0.5 s left is below the minimum shot: the second shot is not placed
    assert len(placed) == 1 and until == 3.0
    assert sc.layout(_shots(3.0), 0.0, 0.2, cfg) == ([], 0.0)


def test_layout_may_run_past_the_window_only_by_the_allowed_overflow():
    cfg = Config(fps=24.0, min_shot_seconds=1.0)
    shots = _shots(4.0, 4.0, 4.0, 4.0)
    placed, until = sc.layout(shots, 0.0, 6.0, cfg)
    assert until == 6.0 and len(placed) == 2  # the second is trimmed at the window end
    placed, until = sc.layout(shots, 0.0, 6.0, cfg, allow_overflow=8.0)
    assert until == 14.0 and len(placed) == 4 and placed[-1]["edited_end"] == 14.0


def test_a_shot_can_start_inside_the_narration_and_run_over_a_long_gap():
    """The window of a beat is narration plus its gap: a single shot is free to start at the window start (while the voice speaks) and last through the gap."""
    cfg = Config(fps=24.0, min_shot_seconds=1.0)
    window = (100.0, 130.0)  # 6 s of speech followed by a 24 s gap
    placed, until = sc.layout(_shots(25.0), window[0], window[1], cfg)
    assert placed[0]["edited_start"] == 100.0 and placed[0]["edited_end"] == 125.0  # crosses from the speech into the gap


def test_the_extension_comes_from_the_cluster_interval_not_from_a_sum_of_lengths():
    # three shots with holes between them: their lengths add up to 9 s, but the cluster occupies 20 s of the timeline
    cluster = [{"edited_start": 100.0, "edited_end": 103.0}, {"edited_start": 110.0, "edited_end": 113.0}, {"edited_start": 117.0, "edited_end": 120.0}]
    assert sc.plan_extension(110.0, cluster) == pytest.approx(10.0)
    assert sc.plan_extension(125.0, cluster) == 0.0 and sc.plan_extension(110.0, []) == 0.0


def test_a_hold_extension_leaves_the_voice_alone_and_only_asks_for_silence():
    """The decision is only 'how much digital silence is inserted at a safe boundary': no speed, no content, no cut inside speech."""
    d = sc.resolve_gap("g1", 0.6, True, sc.ROLE_ACTION_HOLD, CFG, max_gap=30.0, hold_need=20.0)
    assert set(d.as_dict()) >= {"additional_pause_seconds", "final_gap_seconds"} and d.additional == pytest.approx(24.9)
