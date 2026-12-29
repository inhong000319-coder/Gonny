from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from add_busan_restaurants_expansion import (  # noqa: E402
    DEDUP_DISTANCE_KM,
    EXCLUDED_CANDIDATES,
    EXPECTED_NEW_RESTAURANT_COUNT,
    NEW_ID_PREFIX,
    NEW_RESTAURANTS,
    activate_added,
    build_new_place,
    compute_reference_fields,
    find_dedup_match,
    hash_places_by_id,
    nearest_area,
    resolve_additions,
    resolve_candidate_area,
    validate_before_write,
    validate_embedded_data,
)

from app.domains.destination_catalog.schemas import PlaceData  # noqa: E402
from app.domains.rule_planner.services.constants import BUSAN_AREA_ROUTE_ORDER  # noqa: E402

DESTINATIONS_DIR = PROJECT_ROOT / "app" / "data" / "destinations"


def build_place(**overrides) -> dict:
    place = {
        "id": "busan-restaurant-sample",
        "name": "샘플식당",
        "activity_type": ["미식"],
        "budget_level": ["medium"],
        "suitable_for": ["solo", "couple", "friend", "family"],
        "time_fit": ["evening"],
        "area": "nampo",
        "duration_hours": 1,
        "priority": 6,
        "pace": ["easy"],
        "mobility": ["walkable"],
        "summary": "샘플 요약",
        "latitude": 35.1,
        "longitude": 129.0,
        "is_active": True,
        "mood": [],
        "visual_feature": [],
    }
    place.update(overrides)
    return place


def build_gap_place(**overrides) -> dict:
    """fills_gap_place로 참조될, area를 가진 비식당 장소."""
    place = build_place(id="gap-place-sample", name="근처명소", activity_type=["문화·역사"])
    place.update(overrides)
    return place


def build_candidate(**overrides) -> dict:
    candidate = {
        "name": "신규식당",
        "content_id": "9999999",
        "latitude": 35.1001,
        "longitude": 129.0001,
        "firstmenu": "대표메뉴",
        "fills_gap_place": "근처명소",
        "evidence_source": "",
    }
    candidate.update(overrides)
    return candidate


# --- the embedded data itself -------------------------------------------------


def test_validate_embedded_data_passes_for_the_real_constant() -> None:
    validate_embedded_data()  # 예외 없이 통과해야 한다


def test_46_candidates_embedded() -> None:
    assert len(NEW_RESTAURANTS) == EXPECTED_NEW_RESTAURANT_COUNT == 46


def test_excluded_candidates_are_not_among_the_46() -> None:
    excluded_content_ids = {c["content_id"] for c in EXCLUDED_CANDIDATES}
    new_content_ids = {c["content_id"] for c in NEW_RESTAURANTS}
    assert len(EXCLUDED_CANDIDATES) == 2
    assert excluded_content_ids.isdisjoint(new_content_ids)


def test_46_candidates_have_unique_content_ids() -> None:
    content_ids = [c["content_id"] for c in NEW_RESTAURANTS]
    assert len(content_ids) == len(set(content_ids))


def test_validate_embedded_data_catches_wrong_count(monkeypatch) -> None:
    import add_busan_restaurants_expansion as mod

    monkeypatch.setattr(mod, "NEW_RESTAURANTS", NEW_RESTAURANTS[:-1])
    try:
        mod.validate_embedded_data()
        assert False, "ValueError가 올라와야 한다"
    except ValueError as exc:
        assert "46" in str(exc)


def test_validate_embedded_data_catches_a_leaked_excluded_content_id(monkeypatch) -> None:
    import add_busan_restaurants_expansion as mod

    leaked = list(NEW_RESTAURANTS)
    leaked[0] = {**leaked[0], "content_id": EXCLUDED_CANDIDATES[0]["content_id"]}
    monkeypatch.setattr(mod, "NEW_RESTAURANTS", leaked)
    try:
        mod.validate_embedded_data()
        assert False, "ValueError가 올라와야 한다"
    except ValueError as exc:
        assert "제외" in str(exc)


# --- compute_reference_fields() -----------------------------------------------


def test_compute_reference_fields_uses_most_common_and_median_among_food_meal_eligible_places() -> None:
    places = [
        build_place(id="busan-restaurant-a", budget_level=["medium"], suitable_for=["solo", "couple"], time_fit=["evening"], pace=["easy"], mobility=["walkable"], duration_hours=1, priority=6),
        build_place(id="busan-restaurant-b", budget_level=["medium"], suitable_for=["solo", "couple"], time_fit=["evening"], pace=["easy"], mobility=["walkable"], duration_hours=1, priority=8),
        build_place(id="busan-restaurant-c", budget_level=["high"], suitable_for=["friend"], time_fit=["afternoon"], pace=["easy"], mobility=["walkable"], duration_hours=3, priority=4),
        build_place(id="not-food-place", activity_type=["문화·역사"], budget_level=["low"], suitable_for=["family"], time_fit=["morning"], pace=["hard"], mobility=["taxi-needed"], duration_hours=5, priority=2),
        build_place(id="food-not-meal-eligible", meal_eligible=False, budget_level=["low"], suitable_for=["family"], time_fit=["morning"], pace=["hard"], mobility=["taxi-needed"], duration_hours=5, priority=2),
    ]
    reference = compute_reference_fields(places)

    assert reference["budget_level"] == ["medium"]
    assert reference["suitable_for"] == ["solo", "couple"]
    assert reference["time_fit"] == ["evening"]
    assert reference["pace"] == ["easy"]
    assert reference["mobility"] == ["walkable"]
    assert reference["duration_hours"] == 1
    assert reference["priority"] == 6


# --- nearest_area() / resolve_candidate_area() ---------------------------------


def test_nearest_area_picks_the_closest_single_place() -> None:
    places = [
        build_place(id="busan-restaurant-near", area="nampo", latitude=35.10, longitude=129.00),
        build_place(id="busan-restaurant-far", area="songdo", latitude=34.80, longitude=128.70),
    ]
    area, distance_km = nearest_area(35.1001, 129.0001, places)
    assert area == "nampo"
    assert distance_km < 1.0


def test_resolve_candidate_area_uses_nearest_area_when_it_agrees_with_fills_gap_place() -> None:
    gap_place = build_gap_place(area="nampo", latitude=35.10, longitude=129.00)
    places = [gap_place]
    candidate = build_candidate(latitude=35.1001, longitude=129.0001, fills_gap_place="근처명소")
    area, dist_km, mismatch = resolve_candidate_area(candidate, places)
    assert area == "nampo"
    assert mismatch is None


def test_resolve_candidate_area_falls_back_to_fills_gap_place_area_on_mismatch() -> None:
    # 후보 바로 옆엔 songdo 태그 장소가 더 가깝지만, fills_gap_place(근처명소)는 nampo다.
    gap_place = build_gap_place(id="gap-place-nampo", area="nampo", latitude=35.10, longitude=129.00)
    nearer_songdo_place = build_place(id="busan-songdo-attraction", name="송도 명소", area="songdo", latitude=35.1001, longitude=129.0001)
    places = [gap_place, nearer_songdo_place]
    candidate = build_candidate(latitude=35.10011, longitude=129.00011, fills_gap_place="근처명소")

    area, dist_km, mismatch = resolve_candidate_area(candidate, places)

    assert area == "nampo"  # fills_gap_place 쪽으로 대체됨
    assert mismatch is not None
    assert mismatch["nearest_area"] == "songdo"
    assert mismatch["fills_gap_place_area"] == "nampo"
    assert mismatch["resolved_area"] == "nampo"


def test_resolve_candidate_area_requires_exactly_one_fills_gap_place_match() -> None:
    places = [build_gap_place(id="dup-1"), build_gap_place(id="dup-2")]  # 이름이 "근처명소"로 동일, 2곳
    candidate = build_candidate(fills_gap_place="근처명소")
    try:
        resolve_candidate_area(candidate, places)
        assert False, "ValueError가 올라와야 한다"
    except ValueError as exc:
        assert "근처명소" in str(exc)


# --- find_dedup_match() ---------------------------------------------------------


def test_find_dedup_match_flags_close_and_similar_name() -> None:
    restaurants = [build_place(id="busan-restaurant-existing", name="부산흑돼지맛집", latitude=35.1, longitude=129.0)]
    candidate = build_candidate(name="부산흑돼지맛집", latitude=35.1005, longitude=129.0005)  # ~0.06km
    match = find_dedup_match(candidate, restaurants)
    assert match is not None
    assert match["existing_id"] == "busan-restaurant-existing"


def test_find_dedup_match_ignores_far_away_same_name() -> None:
    restaurants = [build_place(id="busan-restaurant-existing", name="부산흑돼지맛집", latitude=35.1, longitude=129.0)]
    candidate = build_candidate(name="부산흑돼지맛집", latitude=35.5, longitude=129.4)
    assert find_dedup_match(candidate, restaurants) is None


def test_find_dedup_match_ignores_close_but_dissimilar_name() -> None:
    restaurants = [build_place(id="busan-restaurant-existing", name="전혀다른이름식당", latitude=35.1, longitude=129.0)]
    candidate = build_candidate(name="부산흑돼지맛집", latitude=35.1005, longitude=129.0005)
    assert find_dedup_match(candidate, restaurants) is None


def test_dedup_distance_threshold_is_300_meters() -> None:
    assert DEDUP_DISTANCE_KM == 0.3


# --- build_new_place() ----------------------------------------------------------


def test_build_new_place_uses_tour_prefix_is_inactive_and_has_no_rating() -> None:
    candidate = build_candidate()
    reference = {"budget_level": ["medium"], "suitable_for": ["solo", "couple", "friend", "family"], "time_fit": ["evening"], "pace": ["easy"], "mobility": ["walkable"], "duration_hours": 1, "priority": 6}
    place = build_new_place(candidate, reference, "nampo")

    assert place["id"] == f"{NEW_ID_PREFIX}9999999"
    assert place["activity_type"] == ["미식"]
    assert place["budget_level"] == ["medium"]
    assert place["summary"] == "근처명소 인근, 대표 메뉴는 대표메뉴"
    assert place["is_active"] is False
    assert place["google_rating"] is None
    assert place["google_rating_count"] is None
    assert place["mood"] == []
    assert place["visual_feature"] == []
    assert place["content_id"] == "9999999"
    assert PlaceData.model_validate(place).id == place["id"]


def test_build_new_place_falls_back_to_generic_summary_when_firstmenu_is_blank() -> None:
    candidate = build_candidate(firstmenu="")
    reference = {"budget_level": ["medium"], "suitable_for": ["solo"], "time_fit": ["evening"], "pace": ["easy"], "mobility": ["walkable"], "duration_hours": 1, "priority": 6}
    place = build_new_place(candidate, reference, "nampo")
    assert place["summary"] == "근처명소 인근 식당"


def test_build_new_place_does_not_add_extra_wording_for_a_cafe_fallback_candidate() -> None:
    # 브리타니처럼 evidence_source에 "카페 대체 후보"가 있어도 summary는 다른 행과 완전히 같은 템플릿.
    candidate = build_candidate(name="브리타니", firstmenu="클래식 베녜", fills_gap_place="가덕도", evidence_source="카페 대체 후보 - 식사 적합성 확인 필요")
    reference = {"budget_level": ["medium"], "suitable_for": ["solo"], "time_fit": ["evening"], "pace": ["easy"], "mobility": ["walkable"], "duration_hours": 1, "priority": 6}
    place = build_new_place(candidate, reference, "gadeok")
    assert place["summary"] == "가덕도 인근, 대표 메뉴는 클래식 베녜"


# --- resolve_additions(): idempotency and dedup on a synthetic catalog ---------


def test_resolve_additions_adds_all_candidates_when_catalog_is_clean() -> None:
    gap_places = [build_gap_place(id=f"gap-{c['fills_gap_place']}", name=c["fills_gap_place"]) for c in {c["fills_gap_place"]: c for c in NEW_RESTAURANTS}.values()]
    base_restaurants = [build_place(id=f"busan-restaurant-base-{i}") for i in range(3)]
    catalog = {"places": gap_places + base_restaurants}

    to_add, already_merged, dedup_skipped, area_mismatches = resolve_additions(catalog)

    assert len(to_add) == len(NEW_RESTAURANTS)
    assert already_merged == []
    assert dedup_skipped == []


def test_resolve_additions_is_idempotent_on_rerun() -> None:
    gap_places = [build_gap_place(id=f"gap-{c['fills_gap_place']}", name=c["fills_gap_place"]) for c in {c["fills_gap_place"]: c for c in NEW_RESTAURANTS}.values()]
    base_restaurants = [build_place(id=f"busan-restaurant-base-{i}") for i in range(3)]
    catalog = {"places": gap_places + base_restaurants}
    to_add, _, _, _ = resolve_additions(catalog)
    catalog["places"].extend(to_add)

    to_add_second, already_merged_second, _, _ = resolve_additions(catalog)
    assert to_add_second == []
    assert len(already_merged_second) == len(NEW_RESTAURANTS)


def test_resolve_additions_skips_a_close_similarly_named_duplicate() -> None:
    gap_places = [build_gap_place(id=f"gap-{c['fills_gap_place']}", name=c["fills_gap_place"]) for c in {c["fills_gap_place"]: c for c in NEW_RESTAURANTS}.values()]
    sample = NEW_RESTAURANTS[0]
    dup_restaurant = build_place(id="busan-restaurant-dup", name=sample["name"], latitude=sample["latitude"], longitude=sample["longitude"])
    catalog = {"places": gap_places + [dup_restaurant]}

    to_add, already_merged, dedup_skipped, _ = resolve_additions(catalog)

    assert len(to_add) == len(NEW_RESTAURANTS) - 1
    assert len(dedup_skipped) == 1
    assert dedup_skipped[0]["name"] == sample["name"]


# --- validate_before_write() ----------------------------------------------------


def test_validate_before_write_passes_for_clean_additions() -> None:
    catalog = {"places": [build_place(id="busan-restaurant-existing", name="기존식당")]}
    to_add = [build_new_place(build_candidate(content_id="1", fills_gap_place="근처명소"), {"budget_level": ["medium"], "suitable_for": ["solo"], "time_fit": ["evening"], "pace": ["easy"], "mobility": ["walkable"], "duration_hours": 1, "priority": 6}, "nampo")]
    assert validate_before_write(catalog, to_add) == []


def test_validate_before_write_catches_id_collision_with_existing_catalog() -> None:
    place = build_new_place(build_candidate(content_id="1"), {"budget_level": ["medium"], "suitable_for": ["solo"], "time_fit": ["evening"], "pace": ["easy"], "mobility": ["walkable"], "duration_hours": 1, "priority": 6}, "nampo")
    catalog = {"places": [dict(place)]}  # 이미 같은 id가 카탈로그에 있음
    errors = validate_before_write(catalog, [place])
    assert any("id" in e for e in errors)


def test_validate_before_write_catches_duplicate_ids_within_the_new_batch() -> None:
    place = build_new_place(build_candidate(content_id="1"), {"budget_level": ["medium"], "suitable_for": ["solo"], "time_fit": ["evening"], "pace": ["easy"], "mobility": ["walkable"], "duration_hours": 1, "priority": 6}, "nampo")
    catalog = {"places": []}
    errors = validate_before_write(catalog, [place, dict(place)])
    assert any("중복됩니다" in e for e in errors)


def test_validate_before_write_catches_a_placedata_schema_violation() -> None:
    place = build_new_place(build_candidate(content_id="1"), {"budget_level": ["medium"], "suitable_for": ["solo"], "time_fit": ["evening"], "pace": ["easy"], "mobility": ["walkable"], "duration_hours": 1, "priority": 6}, "nampo")
    broken = {**place, "duration_hours": 999}  # PlaceData ge=1,le=12 위반
    catalog = {"places": []}
    errors = validate_before_write(catalog, [broken])
    assert any("PlaceData 검증 실패" in e for e in errors)


# --- hash_places_by_id() / activate_added() ------------------------------------


def test_hash_places_by_id_detects_a_changed_record() -> None:
    before = [build_place(id="p1", name="A")]
    after_unchanged = [build_place(id="p1", name="A")]
    after_changed = [build_place(id="p1", name="A(수정됨)")]

    before_hashes = hash_places_by_id(before)
    assert before_hashes == hash_places_by_id(after_unchanged)
    assert before_hashes != hash_places_by_id(after_changed)


def test_activate_added_only_flips_this_scripts_own_ids() -> None:
    catalog = {
        "places": [
            build_place(id=f"{NEW_ID_PREFIX}1", name="추가된 식당 1", is_active=False),
            build_place(id=f"{NEW_ID_PREFIX}2", name="추가된 식당 2", is_active=False),
            build_place(id="busan-restaurant-existing", name="기존 식당", is_active=False),
            build_place(id=f"{NEW_ID_PREFIX}3", name="이미 활성", is_active=True),
        ]
    }
    changed = activate_added(catalog)

    assert changed == 2
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id[f"{NEW_ID_PREFIX}1"]["is_active"] is True
    assert by_id[f"{NEW_ID_PREFIX}2"]["is_active"] is True
    assert by_id["busan-restaurant-existing"]["is_active"] is False  # 건드리지 않음
    assert by_id[f"{NEW_ID_PREFIX}3"]["is_active"] is True  # 원래부터 활성, 그대로


# --- real catalog sanity (addition already applied) ----------------------------


def test_real_busan_catalog_has_540_places_including_46_new_restaurants() -> None:
    # --activate-added --apply(이 식당 46곳 활성화 작업)로 is_active가
    # false->true가 됐다 - data 반영 당시의 "전부 비활성" 기대는 더는
    # 맞지 않는다(의도된 변경).
    payload = json.loads((DESTINATIONS_DIR / "busan.json").read_text(encoding="utf-8"))
    places = [PlaceData.model_validate(p) for p in payload["places"]]
    assert len(places) == 540
    assert len({p.id for p in places}) == 540

    new_restaurants = [p for p in places if p.id.startswith(NEW_ID_PREFIX)]
    assert len(new_restaurants) == 46

    for place in new_restaurants:
        assert place.activity_type == ["미식"]
        assert place.is_active is True
        assert place.google_rating is None
        assert place.google_rating_count is None
        assert place.area in BUSAN_AREA_ROUTE_ORDER
        assert place.mood == []
        assert place.visual_feature == []


def test_real_busan_catalog_excluded_content_ids_are_absent() -> None:
    payload = json.loads((DESTINATIONS_DIR / "busan.json").read_text(encoding="utf-8"))
    content_ids = {p.get("content_id") for p in payload["places"]}
    for candidate in EXCLUDED_CANDIDATES:
        assert candidate["content_id"] not in content_ids


def test_real_busan_catalog_active_place_count_and_recommended_max_days_after_activation() -> None:
    # 이 식당 46곳과 기장 46곳(add_busan_expansion_places.py --activate all)을
    # 모두 활성화한 뒤 - 비활성 장소가 하나도 안 남아 448->540.
    # recommended_max_days는 기장이 활동 후보를 늘려 48->54(162 // 3)가
    # 된다(식당 자체는 is_activity_candidate가 아니라서 영향 없음).
    # M1(2026.12.29)에서 명소 5곳(광안리·자갈치·국제시장·BIFF 광장·
    # Millac The Market)이 meal_eligible=false로 활동 후보가 돼 162->167,
    # 54->55(167 // 3).
    from app.domains.destination_catalog.services.repository import DestinationCatalogRepository, compute_recommended_max_days
    from app.domains.destination_catalog.schemas import ALTERNATE_TIER

    repository = DestinationCatalogRepository()
    catalog = repository.get_city_catalog(continent=None, country=None, city="busan", visible_only=True)
    active_count = sum(1 for place in catalog.places if place.is_active)
    assert active_count == 540

    activity_candidate_count = sum(
        1 for place in catalog.places if place.is_active and place.is_activity_candidate and place.mvp_tier != ALTERNATE_TIER
    )
    assert compute_recommended_max_days(activity_candidate_count) == 55


def test_real_busan_catalog_rerunning_resolve_additions_adds_nothing_more() -> None:
    """additive-only/idempotent at the real-catalog level too."""
    payload = json.loads((DESTINATIONS_DIR / "busan.json").read_text(encoding="utf-8"))
    to_add, already_merged, dedup_skipped, area_mismatches = resolve_additions(payload)
    assert to_add == []
    assert len(already_merged) == len(NEW_RESTAURANTS)
    assert dedup_skipped == []
