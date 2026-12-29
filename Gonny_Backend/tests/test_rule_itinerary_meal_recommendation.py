from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.schemas import CityPlaceCatalog, PlaceData
from app.domains.destination_catalog.services.provider import PlaceCatalogProvider
from app.domains.rule_planner.schemas import CatalogCityOption, RuleItineraryRequest
from app.domains.rule_planner.services.service import RuleItineraryService


def _place(
    place_id: str,
    *,
    priority: int,
    activity_type: list[str],
    latitude: float | None = None,
    longitude: float | None = None,
    full_day_recommended: bool = False,
    duration_hours: int = 1,
    closed_days: str | None = None,
    meal_eligible: bool = True,
) -> PlaceData:
    return PlaceData(
        id=place_id,
        name=place_id,
        activity_type=activity_type,
        budget_level=["low", "medium", "high"],
        suitable_for=["solo", "couple", "friend", "family"],
        time_fit=["morning", "afternoon", "evening"],
        area="test-area",
        duration_hours=duration_hours,
        priority=priority,
        pace=["easy", "tight"],
        mobility=["walkable"],
        summary=f"{place_id} summary",
        latitude=latitude,
        longitude=longitude,
        full_day_recommended=full_day_recommended,
        closed_days=closed_days,
        meal_eligible=meal_eligible,
    )


class _FakeCatalogProvider(PlaceCatalogProvider):
    """Deterministic in-memory catalog - same pattern used throughout this
    test suite (see test_rule_itinerary_closed_days.py), so meal
    recommendation is testable without depending on the real (much larger,
    trained-model-scored) Seoul catalog."""

    def __init__(self, places: list[PlaceData]):
        self._catalog = CityPlaceCatalog(
            continent="asia",
            country="korea",
            city="testcity",
            default_days=3,
            places=places,
        )

    def get_city_catalog(self, *, continent, country, city, visible_only=False) -> CityPlaceCatalog:
        return self._catalog

    def list_city_options(self, *, visible_only=False) -> list[CatalogCityOption]:
        return [CatalogCityOption(continent="asia", country="korea", city="testcity", aliases=[])]


def _generate(places: list[PlaceData], *, days: int = 3, concepts: list[str] | None = None, start_date=None):
    service = RuleItineraryService(catalog_provider=_FakeCatalogProvider(places))
    request = RuleItineraryRequest(
        continent="asia",
        country="korea",
        city="testcity",
        nights=max(days - 1, 1),
        days=days,
        budget_band="medium",
        concepts=concepts or ["culture"],
        style="easy",
        companion_type="friend",
        start_date=start_date,
    )
    return service.generate(request)


def test_every_non_full_day_gets_lunch_and_dinner_when_the_city_has_enough_food():
    # 20 high-priority non-food fillers dominate the 3 activity slots
    # entirely (food is no longer part of SLOT_CATEGORY_PREFERENCE, so
    # these never compete with food places for a slot at all), and 8
    # food places exist for a 3-day trip (2 meals/day x 3 days = 6 needed,
    # 8 available so there's no exhaustion).
    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(8)]

    response = _generate([*food_places, *fillers], days=3)

    by_day: dict[int, set[str]] = {}
    for meal in response.meal_recommendations:
        by_day.setdefault(meal.day_number, set()).add(meal.meal_type)

    for day_number in range(1, 4):
        assert by_day.get(day_number) == {"lunch", "dinner"}, f"day {day_number}: {by_day.get(day_number)}"

    # No food place leaked into the 3 activity slots themselves - it's a
    # fully independent recommendation now, not a slot competitor.
    for item in response.items:
        assert item.category != "food"


def test_meal_recommendation_and_alternatives_copy_coordinates_from_place_data():
    # 식사 추천과 그 대안 모두 원본 PlaceData의 좌표를 그대로 복사하고,
    # 좌표가 없는 식당은 null로 남는다.
    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    food_places = [
        _place(f"food-{i}", priority=5, activity_type=["미식"], latitude=37.5 + i * 0.01, longitude=127.0 + i * 0.01)
        for i in range(6)
    ]
    food_places.append(_place("food-no-coords", priority=5, activity_type=["미식"]))

    response = _generate([*food_places, *fillers], days=3)

    assert response.meal_recommendations
    seen_no_coords = False
    for meal in response.meal_recommendations:
        if meal.place_name == "food-no-coords":
            seen_no_coords = True
            assert meal.latitude is None
            assert meal.longitude is None
        else:
            place_index = int(meal.place_name.removeprefix("food-"))
            assert meal.latitude == 37.5 + place_index * 0.01
            assert meal.longitude == 127.0 + place_index * 0.01
        for alt in meal.alternatives:
            if alt.place_name == "food-no-coords":
                seen_no_coords = True
                assert alt.latitude is None
                assert alt.longitude is None
            else:
                alt_index = int(alt.place_name.removeprefix("food-"))
                assert alt.latitude == 37.5 + alt_index * 0.01
                assert alt.longitude == 127.0 + alt_index * 0.01
    assert seen_no_coords, "fixture should surface the coordinate-less restaurant somewhere (meal or alternative)"


def test_meal_alternative_carries_image_when_place_images_catalog_has_one(tmp_path, monkeypatch):
    # B-3: 식사 대안도 offline 수집된 place_images/{city}.json을 그대로
    # 반영한다(선택된 메인 식사 자체는 image 필드가 없다 - "사진은 고르는
    # 순간에만", RuleSlotAlternative 쪽만 노출). 어느 food-i가 메인으로
    # 뽑히고 어느 게 대안으로 남는지는 스코어링에 달려 있어 고정하지
    # 않는다 - 그래서 모든 food-i에 이미지를 주고, 실제로 대안으로
    # 나타나는 것들이 자기 자신의 place_id에 맞는 이미지를 들고 있는지만
    # 확인한다.
    import json

    from app.domains.rule_planner.services import place_images as place_images_module

    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(7)]

    images_payload = {
        place.id: {"url": f"https://tong.visitkorea.or.kr/{place.id}.jpg", "license": "kogl1"}
        for place in food_places
    }
    (tmp_path / "testcity.json").write_text(json.dumps(images_payload), encoding="utf-8")
    monkeypatch.setattr(place_images_module, "PLACE_IMAGES_DIR", tmp_path)

    response = _generate([*food_places, *fillers], days=3)

    assert response.meal_recommendations
    saw_alternative = False
    for meal in response.meal_recommendations:
        assert not hasattr(meal, "image")
        for alt in meal.alternatives:
            saw_alternative = True
            assert alt.image is not None
            assert alt.image.url == f"https://tong.visitkorea.or.kr/{alt.place_id}.jpg"
            assert alt.image.license == "kogl1"
    assert saw_alternative, "fixture should produce at least one meal alternative"


def test_full_day_place_still_gets_lunch_and_dinner():
    # "activity" concept + a full_day_recommended place makes day 2 of a
    # 3-day trip (the "middle" phase) a full-day day - see
    # RuleItineraryService._pick_full_day_place. The traveler still needs
    # to eat that day even though the day's single activity doesn't
    # itself include meals.
    full_day_place = _place(
        "theme-park", priority=10, activity_type=["액티비티"], full_day_recommended=True,
    )
    fillers = [_place(f"culture-{i}", priority=5, activity_type=["문화·역사"]) for i in range(20)]
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(8)]

    response = _generate([full_day_place, *food_places, *fillers], days=3, concepts=["activity"])

    full_day_number = next(
        item.day_number for item in response.items if item.place_name == full_day_place.name
    )
    day_meal_types = {
        meal.meal_type for meal in response.meal_recommendations if meal.day_number == full_day_number
    }
    assert day_meal_types == {"lunch", "dinner"}


def test_no_restaurant_repeats_within_the_same_trip():
    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    # Exactly 6 food places for a 3-day trip needing exactly 6 meals -
    # every single one must get used exactly once for all 6 to be filled,
    # which only works if none of them repeat.
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(6)]

    response = _generate([*food_places, *fillers], days=3)

    place_names = [meal.place_name for meal in response.meal_recommendations]
    assert len(place_names) == 6
    assert len(set(place_names)) == 6, f"a restaurant repeated: {place_names}"


def test_meals_run_out_gracefully_when_the_city_has_too_few_food_entities():
    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    # Only 2 food places for a 3-day trip needing 6 meals - the rest must
    # be gracefully omitted (no exception, no fabricated recommendation).
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(2)]

    response = _generate([*food_places, *fillers], days=3)

    assert len(response.meal_recommendations) == 2
    place_names = {meal.place_name for meal in response.meal_recommendations}
    assert place_names == {"food-0", "food-1"}


def test_lunch_prefers_a_food_place_close_to_the_surrounding_activities():
    # morning/afternoon anchor points sit right next to each other.
    # close_food is right there too; far_food is ~40km away (well outside
    # the city). Identical priority/activity_type on both food candidates
    # isolates the choice to coordinate proximity (meal_candidate_score's
    # coordinate bonuses), not base_score or rating.
    morning_place = _place("morning-spot", priority=8, activity_type=["문화·역사"], latitude=37.5665, longitude=126.9780)
    afternoon_place = _place("afternoon-spot", priority=8, activity_type=["문화·역사"], latitude=37.5670, longitude=126.9785)
    close_food = _place("close-food", priority=5, activity_type=["미식"], latitude=37.5667, longitude=126.9782)
    far_food = _place("far-food", priority=5, activity_type=["미식"], latitude=37.9000, longitude=127.3000)
    fillers = [_place(f"culture-{i}", priority=1, activity_type=["문화·역사"]) for i in range(10)]

    response = _generate(
        [morning_place, afternoon_place, close_food, far_food, *fillers], days=1
    )

    lunch = next((meal for meal in response.meal_recommendations if meal.meal_type == "lunch"), None)
    assert lunch is not None
    assert lunch.place_name == "close-food"


def test_day_duration_warning_accounts_for_meal_time():
    # 3 activity slots at 3h each = 9h, under the 10h threshold on its
    # own (see DAY_DURATION_WARNING_THRESHOLD_HOURS) - only once lunch
    # and dinner (1h each, the default) are added does the day cross it.
    activity_places = [
        _place(f"activity-{i}", priority=9, activity_type=["문화·역사"], duration_hours=3) for i in range(3)
    ]
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(4)]

    response = _generate([*activity_places, *food_places], days=1)

    assert any(meal.day_number == 1 for meal in response.meal_recommendations)
    assert any(warning.day_number == 1 for warning in response.day_duration_warnings)


def test_meal_place_names_never_overlap_with_activity_item_place_names():
    # A stronger cross-check of used_ids sharing between activity slots and
    # meals: the exact same restaurant must never show up both as one of
    # the 3 activity items *and* as a meal recommendation.
    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(8)]

    response = _generate([*food_places, *fillers], days=3)

    item_place_names = {item.place_name for item in response.items}
    meal_place_names = {meal.place_name for meal in response.meal_recommendations}
    assert item_place_names.isdisjoint(meal_place_names)


def test_meal_eligible_defaults_to_true():
    place = _place("food-0", priority=5, activity_type=["미식"])
    assert place.meal_eligible is True


def test_meal_ineligible_place_is_never_picked_for_a_meal():
    # Only 2 food places for a 1-day trip (needs exactly 2 meals) - if the
    # ineligible one could still be picked, both meals would be filled;
    # with it excluded, only 1 of the 2 needed meals can be filled.
    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    eligible_food = _place("eligible-food", priority=5, activity_type=["미식"], meal_eligible=True)
    ineligible_food = _place("ineligible-food", priority=10, activity_type=["미식"], meal_eligible=False)

    response = _generate([eligible_food, ineligible_food, *fillers], days=1)

    place_names = {meal.place_name for meal in response.meal_recommendations}
    assert place_names == {"eligible-food"}
    assert "ineligible-food" not in place_names


def test_meal_eligible_false_does_not_change_activity_slot_selection():
    # meal_eligible only gates _pick_meal_place's food_candidates filter -
    # it must never affect which places win the 3 activity slots. A place
    # tagged purely "food" is excluded from activity competition either
    # way (service.py's "food" not in concept_tags filter), so toggling
    # meal_eligible on it must produce byte-identical response.items.
    fillers = [_place(f"culture-{i}", priority=9, activity_type=["문화·역사"]) for i in range(20)]
    food_places = [_place(f"food-{i}", priority=5, activity_type=["미식"]) for i in range(8)]

    response_eligible = _generate([*food_places, *fillers], days=3)
    ineligible_food_places = [
        _place(f"food-{i}", priority=5, activity_type=["미식"], meal_eligible=False) for i in range(8)
    ]
    response_ineligible = _generate([*ineligible_food_places, *fillers], days=3)

    items_eligible = [(item.day_number, item.time_slot, item.place_name) for item in response_eligible.items]
    items_ineligible = [(item.day_number, item.time_slot, item.place_name) for item in response_ineligible.items]
    assert items_eligible == items_ineligible


def test_meal_ineligible_mixed_tag_place_is_excluded_from_meals_but_eligible_for_activities():
    # The real-world shape this field targets: a place with "food" plus
    # another activity_type tag (e.g. 오설록 티뮤지엄's ["미식", "문화·역사"]).
    # As of the non-restaurant-food-places-activity-candidates fix, a
    # meal_eligible=False "food" place CAN win an activity slot
    # (PlaceData.is_activity_candidate) - only the meal side stays
    # excluded, so with too few other food places, a meal slot should go
    # unfilled rather than fall back to it.
    fillers = [_place(f"culture-{i}", priority=1, activity_type=["문화·역사"]) for i in range(20)]
    mixed_ineligible = _place(
        "cafe-museum", priority=10, activity_type=["미식", "문화·역사"], meal_eligible=False
    )

    response = _generate([mixed_ineligible, *fillers], days=1)

    # Highest priority of the whole pool, so it wins its activity slot.
    cafe_museum_item = next(item for item in response.items if item.place_name == "cafe-museum")
    assert cafe_museum_item.category != "food"
    assert all(meal.place_name != "cafe-museum" for meal in response.meal_recommendations)
    assert response.meal_recommendations == []


def test_real_catalogs_have_exactly_the_9_meal_ineligible_places():
    # The 9 non-restaurant "food"-tagged places confirmed unsuitable as a
    # meal (cafe/dessert/tea-only - see
    # local_only/reports/non_restaurant_meal_investigation.md). Originally
    # 10 (PR #97) - gukje-market (국제시장) was reinstated after TourAPI's
    # detailCommon2 overview turned out to explicitly describe a "먹자골목"
    # (food-stall alley) inside the market, see
    # local_only/reports/meal_eligibility_undetermined_places.md. Every
    # other place in the 3 catalogs must still default to meal_eligible=True.
    #
    # busan grew from 2 to 25 once PR-C's scripts/add_busan_expansion_places.py
    # added 283 reviewed expansion places (scripts/data/busan_expansion_
    # places.json) - 23 of them are food-tagged alleys/markets/cafe streets
    # the user's own review already marked meal_eligible=False, same pattern
    # as the original 2. All 283 are is_active=false, so this has no effect
    # on real recommendations yet (is_activity_candidate/_pick_meal_place
    # only ever see active places) - this test just tracks the raw catalog
    # data, not recommendation behavior.
    #
    # yeongjusijang(영주시장) was part of PR-C's initial 284 but is excluded
    # from the final 283 - user decision (it dominated "다른 추천" slots),
    # see the dedicated removal fix after PR #155.
    #
    # busan grew from 25 to 28 once #158's 131 phase-2 expansion places
    # (scripts/data/busan_expansion_places_phase2.json) were added - 3 of
    # them (jeonpo-cafe-street, obangmatgil, woljeonjangeoguichon) are the
    # same kind of food-tagged alley/cafe-street the user's review already
    # marked meal_eligible=False. All 131 are is_active=false.
    #
    # M1(2026.12.29): 18 street/market landmarks that were only ever used as
    # a meal place were switched to meal_eligible=False activity places
    # (scripts/normalize_existing_places.py --meal-ineligible, rule doc §33) -
    # seoul +11, busan +5 (gukje-market included), jeju +2.
    import json

    EXPECTED_INELIGIBLE_IDS = {
        "seoul": {
            "insadong",
            "seongsu",
            "apgujeong-rodeo",
            "myeongdong",
            "hongdae",
            "gangnam",
            "ikseon-dong",
            "mangwon-market",
            "itaewon",
            "euljiro",
            "dongdaemun-shopping-town",
            "lotte-world-mall",
            "the-hyundai-seoul",
            "euljiro-nogari-alley",
        },
        "busan": {
            "millak-waterfront",
            "onjeoncheon-cafe",
            "bukmatgol",
            "bupyeong-kkangtong-market",
            "bupyeongdonghanbokgeori",
            "bupyeongjokbalgolmok",
            "busan-jagalchi-yanggopchang-golmok",
            "busanyeok-pungmulgeori",
            "chaekbangbombom",
            "chaekbangowol",
            "cheongsapo-hoetjipchon",
            "dongju-chaekbang",
            "geumjeongsanseongmaeul-meokgeorichon",
            "gwangbok-jihadosangga",
            "haeridan-gil",
            "mangmidangil",
            "marinsiti",
            "munhwagolmok",
            "ppangcheondong",
            "sindonga-susanmulsijang",
            "sinsegyebaekhwajeom-senteomsitijeom",
            "sseudabukseu-x-wondeoreoseuteukeopi",
            "the-bay-101",
            "urigeulbang-bukkape",
            "y-z-park",
            "jeonpo-cafe-street",
            "obangmatgil",
            "woljeonjangeoguichon",
            "gwangalli-beach",
            "jagalchi-market",
            "gukje-market",
            "biff-square",
            "millac-the-market",
        },
        "jeju": {
            "woljeongri",
            "aewol-cafe",
            "osulloc",
            "delmoondo-gimnyeong",
            "dongmun-market",
            "seogwipo-maeil-olle-market",
        },
    }
    for city, expected_ids in EXPECTED_INELIGIBLE_IDS.items():
        payload = json.loads((PROJECT_ROOT / "app" / "data" / "destinations" / f"{city}.json").read_text(encoding="utf-8"))
        places = [PlaceData.model_validate(p) for p in payload["places"]]
        ineligible_ids = {p.id for p in places if not p.meal_eligible}
        assert ineligible_ids == expected_ids, (city, ineligible_ids)
        assert all(p.meal_eligible for p in places if p.id not in expected_ids)


def test_gukje_market_is_an_activity_place_after_m1():
    # gukje-market was once reinstated as a meal candidate (its TourAPI
    # overview describes a "먹자골목" inside the market). M1(2026.12.29)
    # switched it - with 17 other street/market landmarks - to a
    # meal_eligible=False activity place, the same precedent as Gyeongju/
    # Jeonju (rule doc §33). It keeps "food" in concept_tags; only the
    # meal flag changes, which makes it an activity candidate.
    import json

    payload = json.loads((PROJECT_ROOT / "app" / "data" / "destinations" / "busan.json").read_text(encoding="utf-8"))
    raw = next(p for p in payload["places"] if p["id"] == "gukje-market")
    assert raw["meal_eligible"] is False

    place = PlaceData.model_validate(raw)
    assert place.meal_eligible is False
    assert "food" in place.concept_tags
    assert place.is_activity_candidate is True
