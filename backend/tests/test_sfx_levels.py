from app.sfx.levels import ACTION_RANGE, ANIMAL_RANGE, VOICE_DB, action_level, ambience_level, animal_level


def test_ambience_defaults_follow_the_user_rule():
    for rel, db, cat in (("Ambient/Summer crickets.mp3", -20.0, "CRICKET"), ("Ambient/night cricket2.mp3", -20.0, "CRICKET"),
                         ("Ambient/Water Stream.mp3", -20.0, "WATER"), ("Forest/River Water Stream.aac", -20.0, "WATER"),
                         ("Ambient/Sea Waves.wav", -20.0, "WATER"), ("Bird/Mountain Forest Birds.wav", -15.0, "MOUNTAIN_BIRD"),
                         ("Ambient/Frog Swam ambient.mp3", -20.0, "FROG")):
        assert ambience_level(rel)[:2] == (db, cat), rel
    assert ambience_level("Ambient/Cicada loop.wav")[:2] == (-20.0, "CICADA")


def test_unlisted_ambience_uses_a_flagged_fallback_not_a_silent_guess():
    db, cat, matched = ambience_level("Ambient/wind grass.mp3")
    assert (db, cat, matched) == (-20.0, "FALLBACK", False)


def test_action_and_animal_levels_stay_in_their_ranges():
    for a in ("WALK", "RUN"):
        for t in ("CLEAR", "REVIEW"):
            for h in (False, True):
                assert ACTION_RANGE[0] <= action_level(a, t, h) <= ACTION_RANGE[1]
    assert action_level("RUN", "CLEAR") > action_level("WALK", "CLEAR") > action_level("WALK", "REVIEW")
    for loud in (False, True):
        for t in ("CLEAR", "REVIEW"):
            assert ANIMAL_RANGE[0] <= animal_level(loud, t) <= ANIMAL_RANGE[1]
    assert VOICE_DB == 10.0
