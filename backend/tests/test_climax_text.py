"""Step 1: the climax is given as two sentences copied from the voice script (plus the description). They are matched exactly against the transcript and are the range."""
import shutil
from types import SimpleNamespace

import pytest
import test_pipeline as tp
from test_pipeline import SENTENCES, m2, w  # noqa: F401  (the shared worlds)
from test_milestone2 import media, plan, prompt_input

from app.media import sources as src

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg/ffprobe are required")

NAMES = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet"]


def sentence(i: int, names=NAMES) -> str:
    return f"The lion {names[i - 1]} rests."  # sentence number i (1-based)


def script_with(names):
    def script(sentences: int = SENTENCES):
        out = []
        for i in range(sentences):
            s = i * 3.5
            ws = ["The", "lion", names[i], "rests."]
            words = [SimpleNamespace(start=s + 0.05 + 0.75 * k, end=s + 0.7 + 0.75 * k, word=" " + t, probability=0.95) for k, t in enumerate(ws)]
            out.append(SimpleNamespace(start=s + 0.05, end=s + 2.9, text=" " + " ".join(ws), avg_logprob=-0.1, no_speech_prob=0.01, words=words))
        return out
    return script


@pytest.fixture()
def tx(m2):
    """A milestone-2 world whose ten sentences all differ, so a sentence can be named."""
    m2.mp.setattr(tp, "speech_script", script_with(NAMES))
    return m2


def put(o, body):
    return o.c.put(f"/api/v1/projects/{o.pid}/segments/{o.sid}/climax", json=body)


def set_texts(o, a: str, b: str, description="The pride stalks and takes down the prey."):
    r = put(o, {"description": description, "from_text": a, "to_text": b})
    assert r.status_code == 200, r.text


def sentences(o):
    return o.c.get(f"/api/v1/projects/{o.pid}/segments/{o.sid}/sentences").json()


# ------------------------------------------------------------------ the match
def test_two_copied_sentences_give_the_exact_range_and_timestamps(tx):
    o = tx
    set_texts(o, sentence(4), sentence(7))
    assert media(o)["climax_provided"] and media(o)["climax_ready"], "the two sentences alone are a complete climax guide: no numbers, no confirmation"
    assert o.run()["state"] == "done"
    s = sentences(o)
    assert s["resolved"] == {"from_sentence": 4, "to_sentence": 7, "from_seconds": pytest.approx(s["sentences"][3]["start_seconds"]), "to_seconds": pytest.approx(s["sentences"][6]["end_seconds"])}
    assert s["error"] is None
    z = plan(o)["climax_zone"]
    assert z["sentences"] == [4, 7], "the picture plan uses exactly the sentences the user named"
    tl = o.load(f"parts/{o.sid}/plans/voice_timeline.json")  # each sentence is one spoken stretch in this voice
    assert z["start"] == pytest.approx(tl["speech_mappings"][3]["edited_start_seconds"], abs=0.05), "the climax starts where sentence 4 starts on the edited voice"
    c = media(o)["climax"]
    assert (c["range_source"], c["range_confirmed"]) == ("user", True) and (c["from_sentence"], c["to_sentence"]) == (None, None), "nothing is stored as a number: the match is made on the current transcript"


def test_claude_is_not_asked_for_the_range_and_receives_the_resolved_one(tx):
    o = tx
    set_texts(o, sentence(3), sentence(6))
    assert o.run()["state"] == "done"
    g = prompt_input(o, "story_map")["parts"][0]["climax_guide"]
    assert g["needs_range"] is False and g["user_range"] == [3, 6] and g["description"]
    prompt = (o.dir / "ai" / "calls").glob("story_map_*.json")
    assert all("CLIMAX RANGE:" not in __import__("json").loads(f.read_text(encoding="utf-8"))["prompt"] for f in prompt), "the climax-proposal task is not even in the prompt"
    assert o.counts()["story_map"] == 1 and media(o)["climax"]["proposal_note"] == ""
    assert prompt_input(o, "action_sequence")["parts"][0]["climax"]["range"] == [3, 6]


def test_case_punctuation_and_spacing_do_not_matter_but_the_words_do():
    sl = [{"n": i + 1, "text": sentence(i + 1)} for i in range(10)]
    assert src.resolve_texts("THE LION   delta rests", " the lion golf  rests!! ", sl) == (4, 7)
    assert src.resolve_texts("lion delta", "lion golf", sl) == (4, 7), "a copied part of a sentence finds the sentence that holds it"
    assert src.resolve_texts(sentence(5), sentence(5), sl) == (5, 5), "a climax of one sentence"
    with pytest.raises(Exception) as e:
        src.resolve_texts("The lion delta sleeps.", sentence(7), sl)
    assert e.value.code == "climax_text_not_found"


def test_an_unknown_sentence_stops_at_the_story_step_before_any_claude_call(tx):
    o = tx
    set_texts(o, "The buffalo breaks away from the herd.", sentence(7))
    t = o.run()
    assert t["state"] == "failed"
    e = o.stage("story_map")["error"]
    assert e["code"] == "climax_text_not_found" and e["details"]["which"] == "from" and e["details"]["parts"]
    assert "story_map" not in o.counts(), "no Claude call was spent"
    assert sentences(o)["error"]["code"] == "climax_text_not_found" and sentences(o)["resolved"] is None


def test_a_sentence_that_appears_several_times_is_never_picked_for_the_user(m2):
    o = m2  # the default fake voice says "The lion rests." ten times
    set_texts(o, "The lion rests.", "The lion rests.")
    assert o.run()["state"] == "failed"
    e = o.stage("story_map")["error"]
    assert e["code"] == "climax_text_ambiguous" and len(e["details"]["sentences"]) == 10 and "story_map" not in o.counts()


def test_the_last_sentence_cannot_come_before_the_first(tx):
    o = tx
    set_texts(o, sentence(8), sentence(3))
    assert o.run()["state"] == "failed" and o.stage("story_map")["error"]["code"] == "climax_text_order"


def test_only_one_of_the_two_sentences_is_refused(tx):
    r = put(tx, {"description": "x", "from_text": sentence(2), "to_text": ""})
    assert r.status_code == 422 and r.json()["error"]["code"] == "climax_text_incomplete"


# ------------------------------------------------------------------ the steps use the range, and only the current one
def test_changing_the_sentences_after_a_build_makes_the_picture_steps_run_again_and_keeps_the_footage_analysis(tx):
    o = tx
    set_texts(o, sentence(3), sentence(6))
    assert o.run()["state"] == "done"
    first = plan(o)["climax_zone"]
    n = dict(o.counts())
    set_texts(o, sentence(6), sentence(9))
    st = o.states()
    assert st["action_sequence"] == "stale" and st["visual_plan"] == "stale" and st["execute"] == "stale"
    assert o.run()["state"] == "done"
    assert plan(o)["climax_zone"]["sentences"] == [6, 9] and plan(o)["climax_zone"] != first
    c = o.counts()
    assert c["footage_index"] == n["footage_index"], "the valid footage analysis is kept"
    assert c["action_sequence"] == n["action_sequence"] + 1 and c["visual_plan"] == n["visual_plan"] + 1


def test_a_changed_description_also_makes_the_picture_steps_stale(tx):
    o = tx
    set_texts(o, sentence(3), sentence(6), "First wording.")
    assert o.run()["state"] == "done"
    set_texts(o, sentence(3), sentence(6), "A different description of the same climax.")
    assert o.states()["visual_plan"] == "stale"


def test_a_changed_voice_is_never_read_with_the_old_range(tx):
    o = tx
    set_texts(o, sentence(4), sentence(7))
    assert o.run()["state"] == "done"
    other = ["kilo", "lima", "mike", "november", "oscar", "papa", "quebec", "romeo", "sierra", "tango"]
    o.mp.setattr(tp, "speech_script", script_with(other))  # the transcript of the same voice file now says something else
    t = o.run(force="transcribe")
    assert t["state"] == "failed" and o.stage("story_map")["error"]["code"] == "climax_text_not_found", "the old sentence numbers are not reused: the sentences are looked for again"
    assert o.states()["execute"] != "done"


def test_the_same_sentences_on_a_moved_voice_follow_to_their_new_numbers(tx):
    o = tx
    set_texts(o, sentence(4), sentence(7))
    assert o.run()["state"] == "done"
    shifted = NAMES[2:] + NAMES[:2]  # the same sentences, two places earlier
    o.mp.setattr(tp, "speech_script", script_with(shifted))
    assert o.run(force="transcribe")["state"] == "done"
    assert sentences(o)["resolved"]["from_sentence"] == 2 and plan(o)["climax_zone"]["sentences"] == [2, 5]


def test_running_again_without_any_change_costs_nothing(tx):
    o = tx
    set_texts(o, sentence(3), sentence(6))
    assert o.run()["state"] == "done"
    before = dict(o.counts())
    assert o.run()["state"] == "done"
    assert o.counts() == before


# ------------------------------------------------------------------ the rest of the rules are untouched
def test_the_own_order_and_the_climax_rules_still_hold(tx):
    o = tx
    set_texts(o, sentence(3), sentence(6))
    assert o.run()["state"] == "done"
    names = [c["file_name"] for c in o.load(f"parts/{o.sid}/plans/action_sequences.json")["own_chain"]]
    assert names == sorted(names, key=lambda n: int("".join(ch for ch in n if ch.isdigit()))), "the Own order is the input order"
    z = plan(o)["climax_zone"]
    own = [s for s in plan(o)["shots"] if s.get("kind") == "own"]
    assert own and all(s["edited_part_start_seconds"] >= z["start"] - 0.001 for s in own), "Own stays inside the climax the user chose"


def test_an_older_range_of_sentence_numbers_still_works_and_a_description_alone_is_still_proposed(m2):
    o = m2
    assert put(o, {"description": "The pride stalks.", "from_sentence": 3, "to_sentence": 6}).status_code == 200
    assert o.run()["state"] == "done" and plan(o)["climax_zone"]["sentences"] == [3, 6]
    assert put(o, {"description": "Only a description."}).status_code == 200
    assert o.run()["state"] == "failed" and o.stage("visual_plan")["error"]["code"] == "climax_unconfirmed", "a description alone still waits for the user's confirmation"


def test_a_legacy_project_keeps_its_fingerprints(w):
    svc = w.app.state.pipeline.svc
    mods = w.app.state.pipeline.mods
    assert set(mods["action_sequence"].own_input(svc, w.pid)) == {"claude", "prompt"}
    assert set(mods["visual_plan"].own_input(svc, w.pid)) == {"claude", "prompt", "policy", "min_shot"}
