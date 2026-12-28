from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.schemas import PlaceData
from app.domains.destination_catalog.services.repository import DestinationCatalogRepository

KOREAN_FOCUS_CITIES = {"seoul", "busan", "jeju", "gyeongju", "jeonju"}


def load_korean_focus_places() -> list[PlaceData]:
    repository = DestinationCatalogRepository()
    places: list[PlaceData] = []
    for catalog in repository.load_catalogs():
        if catalog.city in KOREAN_FOCUS_CITIES:
            places.extend(catalog.places)
    return places


def test_setting_and_rain_sensitive_light_fields_exist_on_place_data() -> None:
    place = PlaceData(
        id="sample-place",
        name="Sample Place",
        activity_type=["sightseeing"],
        budget_level=["low"],
        suitable_for=["solo"],
        time_fit=["morning"],
        area="city-center",
        duration_hours=2,
        priority=5,
        pace=["easy"],
        mobility=["walkable"],
        summary="sample summary",
        setting="outdoor",
        rain_sensitive_light=True,
    )

    assert place.setting == "outdoor"
    assert place.rain_sensitive_light is True


def test_setting_defaults_to_none_for_catalogs_without_classification_data() -> None:
    # Only the 109 Seoul/Busan/Jeju places have been classified so far -
    # every other catalog (e.g. bangkok, tokyo, paris) must still load
    # without error rather than failing validation, so setting has to stay
    # optional (rain_sensitive_light still defaults to False either way).
    repository = DestinationCatalogRepository()
    catalogs = repository.load_catalogs()
    non_korean_catalogs = [catalog for catalog in catalogs if catalog.city not in KOREAN_FOCUS_CITIES]
    assert non_korean_catalogs, "expected at least one non-Korean-focus catalog to exist"

    for catalog in non_korean_catalogs:
        for place in catalog.places:
            assert place.setting is None
            assert place.rain_sensitive_light is False


def test_seoul_busan_jeju_catalogs_have_unique_place_ids() -> None:
    # This used to cross-check against local_only/data/indoor_outdoor_
    # classification.csv, but local_only/ isn't committed to git, so that
    # comparison always failed on a fresh clone/CI. The place_id-level
    # match against that CSV was already verified once when the setting/
    # rain_sensitive_light data was applied (see feature/indoor-outdoor-
    # labels) - this just guards the count/uniqueness invariant going forward.
    #
    # 365 = the original 109 indoor/outdoor-classified places plus 201
    # individual restaurant entries merged in by
    # scripts/merge_restaurant_data.py (192 from the initial merge, see
    # feature/restaurant-recommendations, plus 9 more added once their
    # coordinates were confirmed, see chore/add-newly-geocoded-restaurants -
    # those restaurants predate the indoor/outdoor classification CSV, so
    # they're intentionally unclassified (setting=None), checked in
    # test_all_109_korean_focus_places_are_classified below) plus 24 Jeju
    # sightseeing/activity places merged in by scripts/merge_jeju_places.py
    # (feat/jeju-merge-places), which do carry a setting value from their
    # own CSV, plus 31 Jeju restaurants merged in by
    # scripts/add_tour_api_restaurants_jeju.py, which (being restaurants,
    # like the 201 above) are also unclassified (setting=None).
    #
    # 648 = 365 + 283 Busan expansion places added by PR-C's
    # scripts/add_busan_expansion_places.py (all is_active=false, but this
    # test counts every place regardless of active status) - see
    # test_all_109_korean_focus_places_are_classified below for why the
    # classified/unclassified split moves by +283/+0 (all 283 carry a real
    # setting value from their own TourAPI-based classification). PR-C's
    # original batch was 284 - yeongjusijang(영주시장) was removed by a
    # follow-up fix (user decision: it dominated "다른 추천" slots).
    #
    # 779 = 648 + 131 Busan phase-2 expansion places (#158) added by the
    # same add_busan_expansion_places.py script (new areas seomyeon/gijang/
    # gupo/gangseo/gadeok) - also all is_active=false, also all carrying a
    # real setting value (see test_all_109_korean_focus_places_are_classified
    # below).
    #
    # 825 = 779 + 46 Busan restaurant-gap-fill places added by
    # scripts/add_busan_restaurants_expansion.py (TourAPI restaurants for
    # gijang/gadeok/gangseo/gupo/seomyeon, is_active=false) - these are
    # restaurants like the 201+31 above, so they carry no setting value
    # (unclassified, see test_all_109_korean_focus_places_are_classified
    # below).
    #
    # 1043 = 825 + 218 Seoul expansion places added by
    # scripts/apply_place_expansion.py (mains 66/alternates 152, all
    # is_active=false) - see test_all_109_korean_focus_places_are_classified
    # below for why the classified side moves by +218/+0 (all 218 carry a
    # real setting value from R6's TourAPI-classification mapping table,
    # same as the Busan expansion batches above).
    #
    # 1255 = 1043 + 212 Jeju expansion places (J4) added by
    # scripts/apply_place_expansion.py (mains 60/alternates 152, all
    # is_active=false) - see test_all_109_korean_focus_places_are_classified
    # below for why the classified side moves by +212/+0 (all 212 carry a
    # real setting value from the same R6-style classification mapping,
    # same as the Seoul/Busan expansion batches above).
    #
    # 1273 = 1255 + 18 Jeju restaurant-gap-fill places added by
    # scripts/add_restaurants_from_selection_jeju.py (R1, is_active=true -
    # this test counts every place regardless of active status) - these
    # are restaurants like the 201+31+46 above, so they carry no setting
    # value (unclassified, see test_all_109_korean_focus_places_are_classified
    # below). The 212 J4 places above were activated in the same work (J5,
    # scripts/apply_place_expansion.py --city jeju --activate all), which
    # doesn't change this place-id count/uniqueness check.
    # 1493 = 1273 + 220 Gyeongju places (K4a, scripts/apply_place_expansion.py
    # --city gyeongju --apply): 13 original (predate any TourAPI
    # classification, setting=None, same as this file's other unclassified
    # buckets) + 207 new expansion places (mains 60/alternates 147, all
    # is_active=false) that DO carry a real setting value from the same
    # R6-style classification mapping as the Seoul/Busan/Jeju expansion
    # batches above (see test_all_109_korean_focus_places_are_classified
    # below). K4b (replacing the 207 with a different 207 via
    # --remove-inactive + apply) doesn't change this total. K5a
    # (2026.12.13) deletes 2 of the 13 original Gyeongju places entirely
    # (gyodong-ssambap, gyeongju-expo-grand-park - no coordinates, never
    # matched to TourAPI raw data) - 1493 - 2 = 1491.
    # K5b (2026.12.13) adds 70 new Gyeongju restaurants via
    # scripts/add_restaurants_from_selection_gyeongju.py (is_active=false,
    # same batch nature as every other city's restaurant-gap-fill additions
    # above - no setting value, see test_all_109_korean_focus_places_are_
    # classified below) - 1491 + 70 = 1561.
    # J2 (2026.12.21) adds Jeonju to KOREAN_FOCUS_CITIES: 11 original
    # places (pre-TourAPI-classification, setting=None, same reason as
    # Gyeongju's 13 original places above) + 95 new expansion places
    # (scripts/apply_place_expansion.py --city jeonju, mains 46/alternates
    # 49, all is_active=false) that DO carry a real setting value from the
    # same R6-style classification mapping - 1561 + 106 = 1667.
    # J3 (2026.12.28) adds 44 Jeonju restaurants via
    # scripts/add_restaurants_from_selection.py --city jeonju (is_active=
    # false) - restaurants like every other city's gap-fill batch above,
    # so they carry no setting value: 1667 + 44 = 1711.
    ids = [place.id for place in load_korean_focus_places()]

    assert len(ids) == 1711
    assert len(set(ids)) == len(ids), "duplicate place_id found across seoul/busan/jeju/gyeongju catalogs"


def test_all_109_korean_focus_places_are_classified() -> None:
    # Expected distribution was verified once against local_only/data/
    # indoor_outdoor_classification.csv when the setting/rain_sensitive_
    # light data was applied to the catalog JSON files (see feature/
    # indoor-outdoor-labels). local_only/ isn't committed to git, so this
    # test hardcodes the already-verified expectations instead of
    # re-reading that CSV - otherwise it would always fail on a fresh
    # clone/CI where local_only/ doesn't exist.
    #
    # The 201 restaurant entries merged in later (192 from
    # feature/restaurant-recommendations + 9 from
    # chore/add-newly-geocoded-restaurants) are deliberately excluded from
    # the classified set - that CSV predates them, so they're expected to
    # have setting=None rather than a guessed classification.
    #
    # The 24 Jeju places merged in by scripts/merge_jeju_places.py
    # (feat/jeju-merge-places) DO carry their own setting value (16
    # outdoor / 2 indoor / 6 mixed), added on top of the original 109:
    # outdoor 50+16=66, indoor 40+2=42, mixed 19+6=25. Only one of them
    # (pyoseon-haevichi-beach, a beach) matches the existing rain_sensitive_
    # light=True pattern (see merge_jeju_places.py's docstring), so
    # 23+1=24.
    #
    # The 31 Jeju restaurants merged in by
    # scripts/add_tour_api_restaurants_jeju.py carry no setting value
    # (restaurants, same as the 201 below) - 201+31=232 unclassified.
    #
    # PR-C's 283 Busan expansion places (scripts/add_busan_expansion_places.py,
    # after removing yeongjusijang - see above) all carry a real setting
    # value from their own TourAPI-based classification (outdoor 163 /
    # indoor 96 / mixed 24, 72 with rain_sensitive_light=True; yeongjusijang
    # itself was setting="mixed"/rain_sensitive_light=False) - added
    # entirely to the classified side, never to unclassified:
    # outdoor 66+163=229, indoor 42+96=138, mixed 25+24=49,
    # rain_sensitive_light 24+72=96.
    #
    # #158's 131 Busan phase-2 places also all carry a real setting value
    # (outdoor 84 / indoor 38 / mixed 9, 22 with rain_sensitive_light=True) -
    # again added entirely to the classified side: outdoor 229+84=313,
    # indoor 138+38=176, mixed 49+9=58, rain_sensitive_light 96+22=118.
    #
    # scripts/add_busan_restaurants_expansion.py's 46 TourAPI restaurants
    # carry no setting value (restaurants, same as the 201+31 above) -
    # 232+46=278 unclassified. Classified side (547) is unaffected.
    #
    # scripts/apply_place_expansion.py's 218 Seoul expansion places
    # (mains 66/alternates 152) all carry a real setting value from R6's
    # TourAPI-classification mapping table (outdoor 94 / indoor 77 /
    # mixed 47, 0 with rain_sensitive_light=True) - added entirely to the
    # classified side, never to unclassified: outdoor 313+94=407,
    # indoor 176+77=253, mixed 58+47=105, rain_sensitive_light 118+0=118.
    # Unclassified side (278) is unaffected.
    #
    # scripts/apply_place_expansion.py's 212 Jeju expansion places (J4,
    # mains 60/alternates 152) all carry a real setting value from the
    # same R6-style classification mapping (outdoor 151 / indoor 36 /
    # mixed 25, 0 with rain_sensitive_light=True) - added entirely to the
    # classified side, never to unclassified: outdoor 407+151=558,
    # indoor 253+36=289, mixed 105+25=130, rain_sensitive_light 118+0=118.
    # Unclassified side (278) is unaffected.
    #
    # scripts/add_restaurants_from_selection_jeju.py's 18 Jeju restaurants
    # (R1) carry no setting value (restaurants, same as the 201+31+46
    # above) - 278+18=296 unclassified. Classified side (977) and
    # rain_sensitive_light (118) are unaffected. Activating the 212 J4
    # places (J5, --activate all) doesn't change is_active-independent
    # setting/rain_sensitive_light counts either.
    # scripts/apply_place_expansion.py's 207 Gyeongju expansion places (K4a,
    # mains 60/alternates 147) all carry a real setting value from the same
    # R6-style classification mapping (outdoor 68 / indoor 32 / mixed 107,
    # 0 with rain_sensitive_light=True) - added entirely to the classified
    # side: outdoor 558+68=626, indoor 289+32=321, mixed 130+107=237,
    # rain_sensitive_light 118+0=118. Gyeongju's 13 original places (unlike
    # every other city's "original" batch in this file, which are all
    # pre-TourAPI-classification non-restaurants too) are also unclassified
    # (setting=None) - they predate any classification effort, same reason
    # as the restaurant entries, even though they aren't restaurants
    # themselves. Despite the variable's name (coined when every
    # unclassified place happened to be a restaurant), this bucket is really
    # "no setting value yet", not "is a restaurant" - 296+13=309 unclassified.
    # K5a (2026.12.13) deletes 2 of those 13 original places entirely
    # (gyodong-ssambap, gyeongju-expo-grand-park - no coordinates) - both
    # were unclassified (setting=None), so only the unclassified side
    # moves: 309-2=307. The classified side (1184) and
    # EXPECTED_SETTING_COUNTS/EXPECTED_RAIN_SENSITIVE_LIGHT_TRUE_COUNT are
    # unaffected.
    # K5b (2026.12.13) adds 70 new Gyeongju restaurants via
    # scripts/add_restaurants_from_selection_gyeongju.py (is_active=false) -
    # restaurants like every other city's gap-fill batch above, so they
    # carry no setting value: 307+70=377 unclassified. The classified side
    # (1184) and EXPECTED_SETTING_COUNTS/EXPECTED_RAIN_SENSITIVE_LIGHT_TRUE_
    # COUNT are unaffected.
    # J2 (2026.12.21) adds Jeonju: 95 new expansion places (mains 46/
    # alternates 49) all carry a real setting value (outdoor 29 / indoor 36
    # / mixed 30, 0 with rain_sensitive_light=True) - added entirely to the
    # classified side: outdoor 626+29=655, indoor 321+36=357,
    # mixed 237+30=267, rain_sensitive_light 118+0=118. Jeonju's 11 original
    # places are unclassified (setting=None), same reason as every other
    # city's "original" batch: 377+11=388 unclassified.
    # J3 (2026.12.28) adds 44 Jeonju restaurants via
    # add_restaurants_from_selection.py --city jeonju (is_active=false) -
    # restaurants like every other city's gap-fill batch above, so they
    # carry no setting value: 388+44=432 unclassified. The classified side
    # (1279) and EXPECTED_SETTING_COUNTS/EXPECTED_RAIN_SENSITIVE_LIGHT_TRUE_
    # COUNT are unaffected.
    EXPECTED_SETTING_COUNTS = {"outdoor": 655, "indoor": 357, "mixed": 267}
    EXPECTED_RAIN_SENSITIVE_LIGHT_TRUE_COUNT = 118
    EXPECTED_UNCLASSIFIED_RESTAURANT_COUNT = 432

    places = load_korean_focus_places()
    classified_places = [place for place in places if place.setting is not None]
    unclassified_places = [place for place in places if place.setting is None]

    assert len(classified_places) == 1279
    assert len(unclassified_places) == EXPECTED_UNCLASSIFIED_RESTAURANT_COUNT

    setting_counts: dict[str, int] = {}
    rain_sensitive_light_true_count = 0

    for place in classified_places:
        setting_counts[place.setting] = setting_counts.get(place.setting, 0) + 1
        if place.rain_sensitive_light:
            rain_sensitive_light_true_count += 1

    assert setting_counts == EXPECTED_SETTING_COUNTS
    assert rain_sensitive_light_true_count == EXPECTED_RAIN_SENSITIVE_LIGHT_TRUE_COUNT
    # New restaurant places should never silently gain a false classification.
    assert all(not place.rain_sensitive_light for place in unclassified_places)
