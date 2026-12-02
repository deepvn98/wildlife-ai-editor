from pathlib import Path

from app.sfx.library import SfxLibrary
from app.sfx.policy import Event
from app.sfx.report import CATEGORY_LIBRARY, CATEGORY_PICTURE, CATEGORY_SHORT, build_rows, shopping_list, to_csv
from tests.test_sfx_library_policy import f, lib


def ev(**k):
    d = dict(type="footsteps", start=2.0, end=6.0, tier="REVIEW", surface="dry grass", surface_p=0.9, species="lion", species_p=0.9)
    d.update(k)
    return Event(**d)


def test_placed_events_produce_no_gap_row_and_scene_cuts_are_ignored():
    rows = build_rows("clipA", [ev(type="gallop", tier="CLEAR", species="wildebeest", end=10.0), Event("scene_cut", 5.0, 5.0, "CLEAR")], lib())
    assert rows == []


def test_library_gap_row_has_position_need_keywords_and_prompt():
    rows = build_rows("clipB", [ev()], lib())          # lion = PAW, the library has no PAW file
    assert len(rows) == 1
    r = rows[0]
    assert r.category == CATEGORY_LIBRARY and (r.start, r.end) == (2.0, 6.0)
    assert "lion walking on dry grass" in r.need and "lion" in r.soundgen_prompt and "no music" in r.soundgen_prompt
    assert r.envato_search_url.startswith("https://elements.envato.com/sound-effects/") and "lion" in r.envato_search_url and " " not in r.envato_search_url


def test_categories_picture_uncertain_and_too_short():
    rows = build_rows("c", [ev(surface="sand", surface_p=0.4), ev(end=2.5, species="zebra")], lib())
    assert [r.category for r in rows] == [CATEGORY_PICTURE, CATEGORY_SHORT]


def test_drinking_nearest_files_are_not_footsteps():
    lb = SfxLibrary(Path("."), [f("Running/Footsteps In Water 2.wav"), f("dog/BOOM - Dog Drinking Water Licking Lapping .wav")])
    r = build_rows("d", [Event("drinking", 0, 3, "REVIEW", "shallow water", 0.9, "buffalo", 0.9)], lb)[0]
    assert "Dog Drinking" in r.closest_in_folder and "Footsteps" not in r.closest_in_folder


def test_csv_and_shopping_list():
    rows = build_rows("x", [ev(), ev(start=10.0, end=15.0), Event("drinking", 0, 3, "REVIEW", "shallow water", 0.9, "buffalo", 0.9)], lib())
    text = to_csv(rows)
    assert text.splitlines()[0].startswith("clip,start,end,event,category,need")
    assert shopping_list(rows)[0] == ("lion walking on dry grass", 2)
