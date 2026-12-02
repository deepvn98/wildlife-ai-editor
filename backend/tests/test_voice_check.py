"""Unit tests of Voice Check: it must find what is MISSING from the source, tell lost speech from removed silence, and flag unsafe cuts."""
import pytest

from app.build.scheduler import UNSAFE_VOICE_SPLIT
from app.build.voice_check import check_voice_items

# a voice of 40 s: speech 0-5, 10.5-15, 20.5-25, 30.5-35; silence in between
SPEECH = [{"start": 0.0, "end": 5.0}, {"start": 10.5, "end": 15.0}, {"start": 20.5, "end": 25.0}, {"start": 30.5, "end": 35.0}]
DUR = 40.0


def piece(src_in, src_out, start=None):
    return {"src_in": src_in, "src_out": src_out, "start": src_in if start is None else start, "end": (src_in if start is None else start) + (src_out - src_in)}


def types(r):
    return {f["type"] for f in r["findings"]}


def test_an_untouched_voice_passes():
    r = check_voice_items([piece(0, DUR)], DUR, SPEECH)
    assert r["verdict"] == "pass" and r["missing"] == [] and r["unsafe_splits"] == []


def test_dropping_silence_only_is_legitimate_and_measured():
    # the 5-10.5 gap is cut down: 5.5-9.5 s of silence are removed and the rest moves left
    items = [piece(0, 5.5), piece(9.5, DUR, start=5.5)]
    r = check_voice_items(items, DUR, SPEECH)
    assert r["verdict"] == "pass" and r["lost_speech_seconds"] == 0
    assert [m["classification"] for m in r["missing"]] == ["silence_removed"] and r["removed_silence_seconds"] == pytest.approx(4.0)


def test_dropped_narration_is_detected_even_when_the_pieces_look_complete():
    # a piece that cuts 12-14 out of the second sentence: all pieces are there, speech is missing
    items = [piece(0, 12.0), piece(14.0, DUR, start=12.0)]
    r = check_voice_items(items, DUR, SPEECH)
    assert r["verdict"] == "fail" and "speech_lost" in types(r)
    assert r["missing"][0]["classification"] == "speech_lost" and r["lost_speech_seconds"] == pytest.approx(2.0)
    assert UNSAFE_VOICE_SPLIT in types(r), "a cut inside spoken narration is an unsafe split"


def test_a_cut_that_touches_a_word_cannot_be_called_silence():
    items = [piece(0, 5.02), piece(9.0, DUR, start=5.02)]  # the cut at 5.02 s is 20 ms after a word ended
    r = check_voice_items(items, DUR, SPEECH)
    assert r["verdict"] == "needs_check"
    assert any(m["classification"] == "needs_check" for m in r["missing"])


def test_without_a_speech_map_nothing_can_be_confirmed():
    r = check_voice_items([piece(0, 20), piece(25, DUR, start=20)], DUR, None)
    assert r["verdict"] == "needs_check" and r["missing"][0]["classification"] == "needs_check"
    assert all(u["flag"] == UNSAFE_VOICE_SPLIT for u in r["unsafe_splits"])


def test_changed_speed_is_a_failure():
    r = check_voice_items([{"src_in": 0.0, "src_out": 20.0, "start": 0.0, "end": 19.0}, piece(20, DUR)], DUR, SPEECH)
    assert r["verdict"] == "fail" and "speed_changed" in types(r)


def test_changed_order_repeats_and_overlaps_are_failures():
    swapped = [piece(20.0, DUR, start=0.0), piece(0.0, 20.0, start=20.0)]
    assert "order_changed" in types(check_voice_items(swapped, DUR, SPEECH))
    repeated = [piece(0, 25), piece(20, DUR, start=25)]
    assert "source_repeated" in types(check_voice_items(repeated, DUR, SPEECH))
    overlapping = [piece(0, 25), {"src_in": 25.0, "src_out": DUR, "start": 24.0, "end": 24.0 + (DUR - 25.0)}]
    assert "pieces_overlap" in types(check_voice_items(overlapping, DUR, SPEECH))


def test_the_missing_tail_and_head_are_checked_too():
    r = check_voice_items([piece(0, 33.0)], DUR, SPEECH)  # the end of the last sentence (33-35) is not covered
    assert r["verdict"] == "fail" and r["missing"][-1]["classification"] == "speech_lost"
    r = check_voice_items([piece(7.0, DUR)], DUR, SPEECH)  # the first sentence is gone
    assert r["verdict"] == "fail" and r["missing"][0]["classification"] == "speech_lost"


def test_moving_pieces_later_for_longer_gaps_is_fine_when_nothing_is_missing():
    items = [piece(0, 7.5), piece(7.5, 27.5, start=30.0), piece(27.5, DUR, start=60.0)]  # silence between the pieces on the timeline, no source removed
    r = check_voice_items(items, DUR, SPEECH)
    assert r["verdict"] == "pass" and r["missing"] == []


def test_four_dropped_stretches_of_silence_total_11_76_seconds_and_are_each_classified():
    """The shape of the old hand-edited timeline: four stretches of the source dropped, 11.76 s in total. When each lies in silence it is only silence removed."""
    speech = [{"start": 0, "end": 172.0}, {"start": 176.9, "end": 193.5}, {"start": 198.9, "end": 248.3}, {"start": 251.1, "end": 257.7}, {"start": 262.5, "end": 295.4}]
    items = [piece(0, 173.83), piece(176.33, 194.20, start=177.0), piece(198.33, 248.93, start=200.0), piece(250.53, 258.37, start=252.0), piece(261.90, 295.43, start=262.0)]
    r = check_voice_items(items, 295.45, speech)
    assert r["verdict"] == "pass"
    assert [m["classification"] for m in r["missing"][:4]] == ["silence_removed"] * 4
    assert r["removed_silence_seconds"] == pytest.approx(2.5 + 4.13 + 1.6 + 3.53 + 0.02, abs=0.05)


def test_the_same_four_stretches_are_flagged_when_one_of_them_swallows_speech():
    speech = [{"start": 0, "end": 172.0}, {"start": 176.9, "end": 193.5}, {"start": 195.0, "end": 248.3}, {"start": 251.1, "end": 257.7}, {"start": 262.5, "end": 295.4}]  # 195-198.33 is spoken
    items = [piece(0, 173.83), piece(176.33, 194.20, start=177.0), piece(198.33, 248.93, start=200.0), piece(250.53, 258.37, start=252.0), piece(261.90, 295.43, start=262.0)]
    r = check_voice_items(items, 295.45, speech)
    assert r["verdict"] == "fail" and r["lost_speech_seconds"] == pytest.approx(3.33, abs=0.02)
