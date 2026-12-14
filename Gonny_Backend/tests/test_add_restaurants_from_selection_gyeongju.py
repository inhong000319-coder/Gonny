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

import add_restaurants_from_selection_gyeongju as arsg  # noqa: E402


def existing_restaurant_place(**overrides) -> dict:
    data = {
        "id": "gyeongju-restaurant-existing-1",
        "name": "기존식당",
        "activity_type": ["미식"],
        "budget_level": ["medium"],
        "suitable_for": ["couple"],
        "time_fit": ["lunch"],
        "area": "downtown",
        "duration_hours": 1,
        "priority": 5,
        "pace": ["easy"],
        "mobility": ["walk"],
        "summary": "기존 식당",
        "latitude": 35.8335,
        "longitude": 129.2187,
        "content_id": "900001",
        "google_rating": None,
        "google_rating_count": None,
        "is_active": False,
        "mood": [],
        "visual_feature": [],
    }
    data.update(overrides)
    return data


def non_restaurant_place(**overrides) -> dict:
    data = {
        "id": "gyeongju-attraction-1",
        "name": "경주역사유적지구",
        "activity_type": ["역사"],
        "budget_level": ["low"],
        "suitable_for": ["family"],
        "time_fit": ["morning"],
        "area": "downtown",
        "duration_hours": 2,
        "priority": 8,
        "pace": ["easy"],
        "mobility": ["walk"],
        "summary": "경주역사유적지구",
        "latitude": 35.8350,
        "longitude": 129.2200,
        "content_id": "900100",
        "google_rating": None,
        "google_rating_count": None,
        "is_active": True,
        "mood": [],
        "visual_feature": [],
    }
    data.update(overrides)
    return data


def fake_catalog() -> dict:
    return {"places": [non_restaurant_place()]}  # 경주는 식당이 아직 0곳(기본 시나리오)


def selection_candidate(**overrides) -> dict:
    data = {
        "name": "신규 식당",
        "content_id": "500001",
        "area": "downtown",
        "latitude": 35.8336,
        "longitude": 129.2188,
        "firstmenu": "한정식",
        "nearest_main_place": "경주역사유적지구",
        "distance_km_to_nearest_main": 0.5,
        "selection_method": "coverage_round_robin",
    }
    data.update(overrides)
    return data


def write_catalog(path: Path, catalog: dict) -> None:
    path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fallback_restaurant(**overrides) -> dict:
    data = {
        "id": "jeju-restaurant-tour-1",
        "name": "타지 식당",
        "activity_type": ["미식"],
        "budget_level": ["medium"],
        "suitable_for": ["couple"],
        "time_fit": ["lunch"],
        "area": "seongsan",
        "duration_hours": 1,
        "priority": 5,
        "pace": ["easy"],
        "mobility": ["walk"],
        "summary": "타지 식당",
        "latitude": 33.45,
        "longitude": 126.91,
    }
    data.update(overrides)
    return data


# --- compute_reference_fields / most_common_budget_level (경주 0곳 폴백) ---


def test_most_common_budget_level_falls_back_to_other_cities_when_gyeongju_has_none(monkeypatch) -> None:
    monkeypatch.setattr(
        arsg,
        "load_existing_places",
        lambda city: {
            "seoul": [fallback_restaurant(budget_level=["medium"])],
            "busan": [fallback_restaurant(budget_level=["medium"])],
            "jeju": [fallback_restaurant(budget_level=["low"])],
        }[city],
    )
    assert arsg.most_common_budget_level([non_restaurant_place()]) == "medium"


def test_most_common_budget_level_uses_gyeongju_own_restaurants_when_present() -> None:
    places = [
        existing_restaurant_place(id="gyeongju-restaurant-1", budget_level=["high"]),
        existing_restaurant_place(id="gyeongju-restaurant-2", budget_level=["high"]),
        non_restaurant_place(budget_level=["low"]),  # 식당 아님 - 집계 제외
    ]
    assert arsg.most_common_budget_level(places) == "high"


def test_compute_reference_fields_falls_back_when_gyeongju_has_no_restaurants(monkeypatch) -> None:
    monkeypatch.setattr(
        arsg,
        "load_existing_places",
        lambda city: {
            "seoul": [fallback_restaurant()],
            "busan": [fallback_restaurant()],
            "jeju": [fallback_restaurant()],
        }[city],
    )
    reference = arsg.compute_reference_fields([non_restaurant_place()])
    assert reference["suitable_for"] == ["couple"]
    assert reference["duration_hours"] == 1
    assert reference["priority"] == 5


# --- build_new_place (is_active=False가 제주 도구와의 유일한 차이) -----------


def test_build_new_place_has_required_fields_and_is_inactive() -> None:
    candidate = selection_candidate()
    reference = {
        "suitable_for": ["couple"],
        "time_fit": ["lunch"],
        "pace": ["easy"],
        "mobility": ["walk"],
        "duration_hours": 1,
        "priority": 5,
    }
    place = arsg.build_new_place(candidate, reference, "downtown", "medium")

    assert place["id"] == "gyeongju-restaurant-tour-500001"
    assert place["activity_type"] == ["미식"]
    assert place["budget_level"] == ["medium"]
    assert place["area"] == "downtown"
    assert place["summary"] == "경주역사유적지구 인근, 대표 메뉴는 한정식"
    assert place["latitude"] == 35.8336
    assert place["longitude"] == 129.2188
    assert place["content_id"] == "500001"
    assert place["google_rating"] is None
    assert place["google_rating_count"] is None
    assert place["is_active"] is False  # 요구사항 - 제주 도구와의 유일한 차이
    assert place["mood"] == []
    assert place["visual_feature"] == []


# --- resolve_additions: 추가/멱등/중복 건너뜀 --------------------------------


def test_resolve_additions_adds_new_non_duplicate_candidate() -> None:
    catalog = fake_catalog()
    to_add, already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, [selection_candidate()])
    assert len(to_add) == 1
    assert to_add[0]["id"] == "gyeongju-restaurant-tour-500001"
    assert to_add[0]["is_active"] is False
    assert already_merged == []
    assert dedup_skipped == []


def test_resolve_additions_skips_when_id_already_exists_idempotent() -> None:
    catalog = fake_catalog()
    catalog["places"].append(
        existing_restaurant_place(id="gyeongju-restaurant-tour-500001", content_id="500001", name="신규 식당")
    )
    to_add, already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, [selection_candidate()])
    assert to_add == []
    assert len(already_merged) == 1


def test_resolve_additions_skips_when_content_id_already_exists() -> None:
    catalog = fake_catalog()
    catalog["places"].append(
        existing_restaurant_place(id="gyeongju-restaurant-other-id", content_id="500001", name="다른 이름")
    )
    to_add, already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, [selection_candidate()])
    assert to_add == []
    assert len(already_merged) == 1


def test_resolve_additions_skips_duplicate_within_the_same_batch() -> None:
    catalog = fake_catalog()
    duplicate_batch = [selection_candidate(), selection_candidate()]
    to_add, already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, duplicate_batch)
    assert len(to_add) == 1
    assert len(already_merged) == 1


def test_resolve_additions_skips_fuzzy_duplicate_of_existing_restaurant() -> None:
    catalog = fake_catalog()
    catalog["places"].append(existing_restaurant_place())
    near_duplicate = selection_candidate(
        name="기존식당 본점",  # 이름 유사도 높음
        latitude=35.833501,  # 기존식당과 거의 같은 좌표(300m 이내)
        longitude=129.218701,
        content_id="999999",
    )
    to_add, already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, [near_duplicate])
    assert to_add == []
    assert len(dedup_skipped) == 1


# --- resolve_additions: 배치 내부 중복(서로 다른 content_id, K5b 요구사항 1) ---


def test_resolve_additions_skips_fuzzy_duplicate_within_same_batch_different_content_ids() -> None:
    """content_id는 다르지만(갈치조림 토박이식당/토박이식당처럼) 30m 거리에
    이름 유사도가 높은 두 입력 순서상 먼저 온 쪽만 남는다(실제 K5b 데이터에서
    발견된 사례)."""
    catalog = fake_catalog()
    first = selection_candidate(name="토박이식당", content_id="600001", latitude=35.8524, longitude=129.2633)
    second = selection_candidate(
        name="갈치조림 토박이식당", content_id="600002", latitude=35.85243, longitude=129.26336
    )
    to_add, already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, [first, second])
    assert [p["content_id"] for p in to_add] == ["600001"]
    assert already_merged == []
    assert len(dedup_skipped) == 1
    assert dedup_skipped[0]["name"] == "갈치조림 토박이식당"
    assert dedup_skipped[0]["match"]["existing_id"] == "gyeongju-restaurant-tour-600001"


def test_resolve_additions_keeps_both_batch_candidates_when_far_apart() -> None:
    catalog = fake_catalog()
    first = selection_candidate(name="식당가", content_id="600003", latitude=35.8524, longitude=129.2633)
    far_away = selection_candidate(name="식당나", content_id="600004", latitude=35.90, longitude=129.40)
    to_add, _already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, [first, far_away])
    assert {p["content_id"] for p in to_add} == {"600003", "600004"}
    assert dedup_skipped == []


def test_resolve_additions_keeps_both_batch_candidates_when_name_dissimilar() -> None:
    catalog = fake_catalog()
    first = selection_candidate(name="국밥집", content_id="600005", latitude=35.8524, longitude=129.2633)
    nearby_different_name = selection_candidate(
        name="커피전문점", content_id="600006", latitude=35.85241, longitude=129.26331
    )
    to_add, _already_merged, dedup_skipped, _area_discrepancies = arsg.resolve_additions(
        catalog, [first, nearby_different_name]
    )
    assert {p["content_id"] for p in to_add} == {"600005", "600006"}
    assert dedup_skipped == []


# --- resolve_additions: area는 선정 결과 자체 값(K5b 요구사항 2) -------------


def catalog_with_two_areas() -> dict:
    return {
        "places": [
            non_restaurant_place(id="gyeongju-attraction-downtown", area="downtown", latitude=35.8350, longitude=129.2200),
            non_restaurant_place(
                id="gyeongju-attraction-bomun", content_id="900101", area="bomun", latitude=35.8500, longitude=129.2800
            ),
        ]
    }


def test_resolve_additions_uses_selection_record_area_even_when_nearest_area_differs() -> None:
    catalog = catalog_with_two_areas()
    # downtown 장소 바로 옆이라 nearest_area는 downtown을 계산하지만, 선정
    # 결과 자체의 area는 bomun - bomun을 써야 한다.
    candidate = selection_candidate(area="bomun", latitude=35.835001, longitude=129.220001)
    to_add, _already_merged, _dedup_skipped, area_discrepancies = arsg.resolve_additions(catalog, [candidate])
    assert len(to_add) == 1
    assert to_add[0]["area"] == "bomun"
    assert len(area_discrepancies) == 1
    assert area_discrepancies[0]["selection_area"] == "bomun"
    assert area_discrepancies[0]["nearest_area"] == "downtown"


def test_resolve_additions_reports_no_discrepancy_when_areas_agree() -> None:
    catalog = catalog_with_two_areas()
    candidate = selection_candidate(area="downtown", latitude=35.835001, longitude=129.220001)
    _to_add, _already_merged, _dedup_skipped, area_discrepancies = arsg.resolve_additions(catalog, [candidate])
    assert area_discrepancies == []


def test_resolve_additions_raises_when_area_not_in_known_set() -> None:
    catalog = fake_catalog()
    candidate = selection_candidate(area="atlantis")
    try:
        arsg.resolve_additions(catalog, [candidate])
        assert False, "알려지지 않은 area는 PreflightError를 던져야 한다"
    except arsg.PreflightError as error:
        assert "atlantis" in str(error)


# --- 스키마 검증 ---------------------------------------------------------------


def test_validate_new_places_schema_passes_for_well_formed_places() -> None:
    catalog = fake_catalog()
    to_add, _already_merged, _dedup_skipped, _area_discrepancies = arsg.resolve_additions(catalog, [selection_candidate()])
    assert arsg.validate_new_places_schema(to_add) == []


# --- run_add: dry-run/apply/바이트 보존/파일 쓰기 가드 ------------------------


def test_run_add_dry_run_does_not_write_any_file(tmp_path) -> None:
    catalog_path = tmp_path / "gyeongju.json"
    write_catalog(catalog_path, fake_catalog())
    original_bytes = catalog_path.read_bytes()

    input_path = tmp_path / "selection.json"
    input_path.write_text(
        json.dumps({"city": "gyeongju", "restaurants": [selection_candidate()]}, ensure_ascii=False), encoding="utf-8"
    )

    args = arsg.parse_args(["--input", str(input_path), "--catalog", str(catalog_path)])
    exit_code = arsg.run_add(args)

    assert exit_code == 0
    assert catalog_path.read_bytes() == original_bytes


def test_run_add_apply_writes_file_and_preserves_existing_bytes(tmp_path) -> None:
    catalog_path = tmp_path / "gyeongju.json"
    write_catalog(catalog_path, fake_catalog())
    original_text = catalog_path.read_text(encoding="utf-8")

    input_path = tmp_path / "selection.json"
    input_path.write_text(
        json.dumps({"city": "gyeongju", "restaurants": [selection_candidate()]}, ensure_ascii=False), encoding="utf-8"
    )

    args = arsg.parse_args(["--input", str(input_path), "--catalog", str(catalog_path), "--apply"])
    exit_code = arsg.run_add(args)

    assert exit_code == 0
    new_text = catalog_path.read_text(encoding="utf-8")
    insertion_point = original_text.rindex("}", 0, original_text.rindex("]"))
    assert new_text[: insertion_point + 1] == original_text[: insertion_point + 1]
    new_catalog = json.loads(new_text)
    assert len(new_catalog["places"]) == 2
    added = next(p for p in new_catalog["places"] if p["id"] == "gyeongju-restaurant-tour-500001")
    assert added["is_active"] is False


def test_run_add_apply_is_idempotent_on_second_run(tmp_path) -> None:
    catalog_path = tmp_path / "gyeongju.json"
    write_catalog(catalog_path, fake_catalog())

    input_path = tmp_path / "selection.json"
    input_path.write_text(
        json.dumps({"city": "gyeongju", "restaurants": [selection_candidate()]}, ensure_ascii=False), encoding="utf-8"
    )

    args = arsg.parse_args(["--input", str(input_path), "--catalog", str(catalog_path), "--apply"])
    arsg.run_add(args)
    text_after_first_apply = catalog_path.read_text(encoding="utf-8")

    arsg.run_add(args)
    text_after_second_apply = catalog_path.read_text(encoding="utf-8")

    assert text_after_first_apply == text_after_second_apply
    assert json.loads(text_after_second_apply)["places"].__len__() == 2


def test_run_add_rejects_input_without_restaurants_array(tmp_path) -> None:
    catalog_path = tmp_path / "gyeongju.json"
    write_catalog(catalog_path, fake_catalog())

    input_path = tmp_path / "selection.json"
    input_path.write_text(json.dumps({"city": "gyeongju"}), encoding="utf-8")

    args = arsg.parse_args(["--input", str(input_path), "--catalog", str(catalog_path), "--apply"])
    exit_code = arsg.run_add(args)

    assert exit_code == 1
    assert json.loads(catalog_path.read_text(encoding="utf-8"))["places"].__len__() == 1


def test_run_add_without_apply_never_touches_real_catalog_default_path() -> None:
    assert arsg.DEFAULT_CATALOG_PATH == PROJECT_ROOT / "app" / "data" / "destinations" / "gyeongju.json"


# --- --help --------------------------------------------------------------------


def test_help_flag_does_not_raise(capsys) -> None:
    try:
        arsg.parse_args(["--help"])
        assert False, "argparse --help는 SystemExit을 던진다"
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert "--apply" in captured.out
    assert "--catalog" in captured.out
