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

from normalize_existing_places import (  # noqa: E402
    build_area_updates,
    build_coordinate_updates,
    build_meal_review_candidates,
    build_vocabulary_updates,
    convert_activity_type,
    known_areas_for_city,
    resolve_reference_places,
    run,
    select_target_places,
)

DESTINATIONS_DIR = PROJECT_ROOT / "app" / "data" / "destinations"

# Gonny 공통 규칙 V2(2026.12.16) 요구사항 3 - 공통 정리 도구의 (a)~(e) 각
# 검사를 개별적으로, 그리고 --apply 경로의 바이트 보존·멱등성을 작은
# 가짜 카탈로그로 검증한다. 기존 4개 도시(seoul/busan/jeju/gyeongju)
# 실제 카탈로그 드라이런이 0건을 보이는지도 함께 확인한다.


# --- (a) 옛 어휘 변환 ---------------------------------------------------------


def test_convert_activity_type_converts_legacy_and_drops_unmapped() -> None:
    new_values, dropped = convert_activity_type(["food", "sightseeing"])
    assert new_values == ["미식"]
    assert dropped == ["sightseeing"]


def test_convert_activity_type_leaves_current_values_untouched() -> None:
    new_values, dropped = convert_activity_type(["문화·역사", "미식"])
    assert new_values == ["문화·역사", "미식"]
    assert dropped == []


def test_build_vocabulary_updates_skips_places_needing_no_change() -> None:
    target_places = [{"id": "already-current", "activity_type": ["문화·역사"]}]
    assert build_vocabulary_updates(target_places) == []


def test_build_vocabulary_updates_flags_all_dropped_as_needs_decision() -> None:
    target_places = [{"id": "only-legacy-unmapped", "activity_type": ["sightseeing", "local_experience"]}]
    updates = build_vocabulary_updates(target_places)
    assert len(updates) == 1
    assert updates[0].needs_decision is True
    assert updates[0].changed is False


# --- (c) 구역 이름 -------------------------------------------------------------


def test_known_areas_for_city_uses_area_center_overrides_for_gyeongju() -> None:
    known = known_areas_for_city("gyeongju")
    assert known == {"downtown", "bomun", "bulguksa", "donghae", "north", "west"}


def test_known_areas_for_city_uses_area_neighbors_when_no_overrides() -> None:
    known = known_areas_for_city("seoul")
    assert "gangnam" in known
    assert "jongno" in known


def test_known_areas_for_city_is_empty_for_unregistered_city() -> None:
    # 전주 J2(2026.12.21)에서 area_center_overrides가 생겨 더 이상 "구역이
    # 없는 도시" 예시로 못 쓴다 - CITY_CONFIGS/AREA_NEIGHBORS_BY_CITY 어디에도
    # 없는 이름("atlantis" - collect_city.py 등 다른 테스트에서도 쓰는
    # 미등록 도시 자리표시자)으로 바꾼다.
    assert known_areas_for_city("atlantis") == set()


def test_build_area_updates_reports_unknown_and_applies_given_map() -> None:
    target_places = [
        {"id": "a", "area": "known-area"},
        {"id": "b", "area": "mapped-old"},
        {"id": "c", "area": "unmapped-old"},
    ]
    known_areas = {"known-area"}
    area_map = {"mapped-old": "new-slug"}
    updates = build_area_updates(target_places, known_areas, area_map)
    assert {u.place_id for u in updates} == {"b", "c"}
    by_id = {u.place_id: u for u in updates}
    assert by_id["b"].mapped_value == "new-slug"
    assert by_id["c"].mapped_value is None


# --- (d) 좌표·content_id ------------------------------------------------------


def test_build_coordinate_updates_fills_only_mapped_and_reports_the_rest() -> None:
    target_places = [
        {"id": "has-coords", "latitude": 1.0, "longitude": 2.0, "content_id": "1"},
        {"id": "mapped", "latitude": None, "longitude": None, "content_id": None},
        {"id": "null-mapping", "latitude": None, "longitude": None, "content_id": None},
        {"id": "not-in-matches", "latitude": None, "longitude": None, "content_id": None},
    ]
    matches = {"mapped": {"content_id": "555"}, "null-mapping": {"content_id": None}}
    raw_by_content_id = {"555": {"latitude": 35.1, "longitude": 129.1}}

    updates, missing_ids = build_coordinate_updates(target_places, matches, raw_by_content_id)
    assert missing_ids == ["mapped", "null-mapping", "not-in-matches"]
    assert len(updates) == 1
    assert updates[0].place_id == "mapped"
    assert updates[0].content_id == "555"
    assert updates[0].latitude == 35.1


def test_build_coordinate_updates_without_matches_only_reports() -> None:
    target_places = [{"id": "missing", "latitude": None, "longitude": None, "content_id": None}]
    updates, missing_ids = build_coordinate_updates(target_places, None, None)
    assert updates == []
    assert missing_ids == ["missing"]


# --- (e) 미식 성격(보고만) -----------------------------------------------------


def test_build_meal_review_candidates_requires_food_plus_other_type_and_empty_meal_eligible() -> None:
    places = [
        {"id": "pure-restaurant", "activity_type": ["미식"], "meal_eligible": None},
        {"id": "food-and-culture-no-flag", "activity_type": ["미식", "문화·역사"], "meal_eligible": None},
        {"id": "food-and-culture-already-flagged", "activity_type": ["미식", "문화·역사"], "meal_eligible": False},
        {"id": "no-food", "activity_type": ["문화·역사"], "meal_eligible": None},
    ]
    assert build_meal_review_candidates(places) == ["food-and-culture-no-flag"]


# --- (b) 기준 모집단 선택 ------------------------------------------------------


def test_resolve_reference_places_prefers_own_sample_when_available() -> None:
    # MIN_OWN_CITY_SAMPLE(30) 이상이어야 own_city를 쓴다(Gonny 공통 규칙
    # V3) - 30곳의 own-with-bias-N으로 그 기준을 채운다.
    own_places = [
        {"id": f"own-with-bias-{i}", "is_active": True, "activity_type": ["문화·역사"], "slot_bias": {"morning": 5}}
        for i in range(30)
    ]
    own_places.append({"id": "fill-target", "is_active": True, "activity_type": ["문화·역사"], "slot_bias": {}})
    fallback_places = [{"id": "other-city-place"}]
    reference_places, basis = resolve_reference_places(own_places, fallback_places, {"fill-target"})
    assert basis == "own_city"
    assert reference_places == own_places


def test_resolve_reference_places_falls_back_when_no_own_sample() -> None:
    own_places = [{"id": "fill-target", "is_active": True, "activity_type": ["문화·역사"], "slot_bias": {}}]
    fallback_places = [{"id": "other-city-place"}]
    reference_places, basis = resolve_reference_places(own_places, fallback_places, {"fill-target"})
    assert basis == "fallback_combined"
    assert reference_places == fallback_places


# --- 대상 선택 -----------------------------------------------------------------


def test_select_target_places_excludes_tour_and_restaurant_tour_prefixed_ids() -> None:
    places = [
        {"id": "hand-curated"},
        {"id": "testcity-tour-123"},
        {"id": "testcity-restaurant-tour-456"},
    ]
    targets = select_target_places(places, "testcity")
    assert [p["id"] for p in targets] == ["hand-curated"]


# --- 기존 4개 도시: dry-run만(J3, 2026.12.28) -----------------------------------


def test_dry_run_shows_zero_vocabulary_changes_for_the_four_existing_cities(capsys) -> None:
    # (a) 옛 어휘 변환은 네 도시 전부 여전히 0곳(J3에서 바꾼 건 식당 판정
    # (slot_bias.is_restaurant)뿐, 어휘 변환 로직은 그대로다).
    for city in ("seoul", "busan", "jeju", "gyeongju"):
        catalog_path = DESTINATIONS_DIR / f"{city}.json"
        exit_code = run(city, apply=False, catalog_path=catalog_path)
        assert exit_code == 0
        output = capsys.readouterr().out
        assert "(a) 옛 어휘 변환: 0곳" in output


def test_dry_run_reports_meal_eligible_false_restaurants_as_slot_bias_fill_targets(capsys) -> None:
    # J3(2026.12.28) - slot_bias.is_restaurant가 meal_eligible=false를
    # 반영하도록 바뀌면서, 거리·시장형 활동 장소(미식 activity_type +
    # meal_eligible=false)가 처음으로 slot_bias 채움 대상에 잡힌다. 네
    # 도시 모두 노출 중이라 이번 라운드는 dry-run만 하고 적용하지
    # 않는다(요구사항 4) - 여기서는 그 보고 내용(대상 수)과 파일 불변만
    # 고정한다.
    expected_fill_counts = {"seoul": 3, "busan": 2, "jeju": 4, "gyeongju": 0}
    for city, count in expected_fill_counts.items():
        catalog_path = DESTINATIONS_DIR / f"{city}.json"
        catalog_before = catalog_path.read_bytes()
        exit_code = run(city, apply=False, catalog_path=catalog_path)
        assert exit_code == 0
        output = capsys.readouterr().out
        assert f"채울 대상(활성·비식당·비어 있음): {count}곳, 채워짐: {count}곳" in output, city
        # dry-run은 파일을 바꾸지 않는다(바이트 단위로 확인).
        assert catalog_path.read_bytes() == catalog_before, city


# --- --apply 경로: 바이트 보존·멱등성 -------------------------------------------


def build_fixture_catalog() -> dict:
    return {
        "city": "testcity",
        "places": [
            {
                "id": "legacy-attraction",
                "name": "레거시 명소",
                "activity_type": ["culture", "sightseeing"],
                "time_fit": ["morning", "afternoon"],
                "area": "옛구역",
                "summary": "fixture",
            },
            {
                "id": "legacy-restaurant",
                "name": "레거시 식당",
                "activity_type": ["food", "shopping"],
                "time_fit": ["evening"],
                "area": "다른옛구역",
                "summary": "fixture",
            },
            {
                "id": "testcity-tour-999",
                "name": "신규 확장 장소(건드리면 안 됨)",
                "activity_type": ["food"],
                "time_fit": ["morning"],
                "area": "옛구역",
                "summary": "fixture",
            },
        ],
    }


def write_fixture(tmp_path: Path) -> Path:
    catalog = build_fixture_catalog()
    text = json.dumps(catalog, ensure_ascii=False, indent=2) + "\n"
    path = tmp_path / "testcity.json"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_apply_converts_vocabulary_and_fills_slot_bias_only_for_target_places(tmp_path, capsys) -> None:
    catalog_path = write_fixture(tmp_path)
    original_text = catalog_path.read_text(encoding="utf-8")

    exit_code = run("testcity", apply=True, catalog_path=catalog_path)
    assert exit_code == 0

    new_text = catalog_path.read_text(encoding="utf-8")
    new_catalog = json.loads(new_text)
    by_id = {p["id"]: p for p in new_catalog["places"]}

    # 대상 장소: 옛 어휘가 바뀌고(sightseeing은 빠짐), 비식당이라 slot_bias도 채워진다.
    attraction = by_id["legacy-attraction"]
    assert attraction["activity_type"] == ["문화·역사"]
    assert attraction["slot_bias"]
    assert set(attraction["slot_bias"]).issubset({"morning", "afternoon", "evening"})
    # area는 --area-map 없이는 바뀌지 않는다(보고만).
    assert attraction["area"] == "옛구역"

    # 식당 성격이 된 장소는 어휘만 바뀌고 slot_bias는 채워지지 않는다.
    restaurant = by_id["legacy-restaurant"]
    assert restaurant["activity_type"] == ["미식", "쇼핑"]
    assert "slot_bias" not in restaurant

    # 신규 확장 장소(id 접두어로 제외 대상)는 바이트 하나도 바뀌지 않는다.
    tour_place = by_id["testcity-tour-999"]
    assert tour_place == build_fixture_catalog()["places"][2]

    # 원본 텍스트에서 신규 확장 장소 블록이 글자 그대로 새 텍스트에도 들어있다
    # (바이트 보존 확인 - 재직렬화돼도 내용이 같다).
    tour_block_start = original_text.index('"testcity-tour-999"')
    tour_block_original = original_text[tour_block_start : tour_block_start + 200]
    assert tour_block_original in new_text

    output = capsys.readouterr().out
    assert "곳을 바꿨습니다" in output


def test_apply_is_idempotent(tmp_path) -> None:
    catalog_path = write_fixture(tmp_path)
    run("testcity", apply=True, catalog_path=catalog_path)
    text_after_first_apply = catalog_path.read_text(encoding="utf-8")

    exit_code = run("testcity", apply=True, catalog_path=catalog_path)
    assert exit_code == 0
    text_after_second_apply = catalog_path.read_text(encoding="utf-8")
    assert text_after_second_apply == text_after_first_apply


def test_apply_preserves_crlf_line_endings(tmp_path) -> None:
    catalog = build_fixture_catalog()
    text = (json.dumps(catalog, ensure_ascii=False, indent=2) + "\n").replace("\n", "\r\n")
    path = tmp_path / "testcity_crlf.json"
    path.write_bytes(text.encode("utf-8"))

    run("testcity", apply=True, catalog_path=path)

    new_bytes = path.read_bytes()
    assert b"\r\n" in new_bytes
    # 내용 자체는 유효한 JSON으로 남아야 한다.
    json.loads(new_bytes.decode("utf-8"))


def test_apply_with_area_map_and_matches_fills_area_and_coordinates(tmp_path) -> None:
    catalog_path = write_fixture(tmp_path)
    area_map_path = tmp_path / "area_map.json"
    area_map_path.write_text(json.dumps({"옛구역": "new-slug"}, ensure_ascii=False), encoding="utf-8")

    matches_path = tmp_path / "matches.json"
    matches_path.write_text(
        json.dumps({"legacy-attraction": {"content_id": "999"}}, ensure_ascii=False), encoding="utf-8"
    )
    raw_path = tmp_path / "raw.json"
    raw_path.write_text(
        json.dumps({"candidates": [{"contentid": "999", "latitude": 35.5, "longitude": 129.5}]}, ensure_ascii=False),
        encoding="utf-8",
    )

    run(
        "testcity",
        apply=True,
        catalog_path=catalog_path,
        area_map_path=area_map_path,
        matches_path=matches_path,
        raw_path=raw_path,
    )

    new_catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    by_id = {p["id"]: p for p in new_catalog["places"]}
    attraction = by_id["legacy-attraction"]
    assert attraction["area"] == "new-slug"
    assert attraction["latitude"] == 35.5
    assert attraction["longitude"] == 129.5
    assert attraction["content_id"] == "999"

    # area-map에 없는 다른옛구역은 그대로 남는다(보고만).
    restaurant = by_id["legacy-restaurant"]
    assert restaurant["area"] == "다른옛구역"
