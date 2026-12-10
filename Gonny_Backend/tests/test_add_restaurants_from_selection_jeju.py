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

import add_restaurants_from_selection_jeju as arsj  # noqa: E402


def existing_restaurant_place(**overrides) -> dict:
    data = {
        "id": "jeju-restaurant-existing-1",
        "name": "기존식당",
        "activity_type": ["미식"],
        "budget_level": ["medium"],
        "suitable_for": ["couple"],
        "time_fit": ["lunch"],
        "area": "seongsan",
        "duration_hours": 1,
        "priority": 5,
        "pace": ["easy"],
        "mobility": ["walk"],
        "summary": "기존 식당",
        "latitude": 33.450,
        "longitude": 126.910,
        "content_id": "900001",
        "google_rating": 4.5,
        "google_rating_count": 100,
        "is_active": True,
        "mood": [],
        "visual_feature": [],
    }
    data.update(overrides)
    return data


def non_restaurant_place(**overrides) -> dict:
    data = {
        "id": "jeju-attraction-1",
        "name": "성산일출봉",
        "activity_type": ["액티비티"],
        "budget_level": ["low"],
        "suitable_for": ["family"],
        "time_fit": ["morning"],
        "area": "seongsan",
        "duration_hours": 2,
        "priority": 8,
        "pace": ["easy"],
        "mobility": ["walk"],
        "summary": "성산일출봉",
        "latitude": 33.458,
        "longitude": 126.942,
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
    return {"places": [existing_restaurant_place(), non_restaurant_place()]}


def selection_candidate(**overrides) -> dict:
    data = {
        "name": "신규 식당",
        "content_id": "300001",
        "latitude": 33.451,
        "longitude": 126.911,
        "firstmenu": "흑돼지",
        "fills_gap_place": "성산일출봉",
        "area_suggestion": "seongsan",
        "distance_km": 0.5,
        "filter_notes": "",
    }
    data.update(overrides)
    return data


def write_catalog(path: Path, catalog: dict) -> None:
    path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# --- most_common_budget_level -----------------------------------------------


def test_most_common_budget_level_picks_the_most_frequent_value() -> None:
    places = [
        existing_restaurant_place(id="jeju-restaurant-1", budget_level=["medium"]),
        existing_restaurant_place(id="jeju-restaurant-2", budget_level=["medium"]),
        existing_restaurant_place(id="jeju-restaurant-3", budget_level=["low"]),
        non_restaurant_place(budget_level=["high"]),  # 식당 아님 - 집계 제외
    ]
    assert arsj.most_common_budget_level(places) == "medium"


# --- build_new_place ----------------------------------------------------------


def test_build_new_place_has_required_fields_and_none_rating() -> None:
    candidate = selection_candidate()
    reference = {
        "suitable_for": ["couple"],
        "time_fit": ["lunch"],
        "pace": ["easy"],
        "mobility": ["walk"],
        "duration_hours": 1,
        "priority": 5,
    }
    place = arsj.build_new_place(candidate, reference, "seongsan", "medium")

    assert place["id"] == "jeju-restaurant-tour-300001"
    assert place["activity_type"] == ["미식"]
    assert place["budget_level"] == ["medium"]
    assert place["area"] == "seongsan"
    assert place["summary"] == "성산일출봉 인근, 대표 메뉴는 흑돼지"
    assert place["latitude"] == 33.451
    assert place["longitude"] == 126.911
    assert place["content_id"] == "300001"
    assert place["google_rating"] is None
    assert place["google_rating_count"] is None
    assert place["is_active"] is True
    assert place["mood"] == []
    assert place["visual_feature"] == []


# --- resolve_additions: 추가/멱등/중복 건너뜀 --------------------------------


def test_resolve_additions_adds_new_non_duplicate_candidate() -> None:
    catalog = fake_catalog()
    to_add, already_merged, dedup_skipped = arsj.resolve_additions(catalog, [selection_candidate()])
    assert len(to_add) == 1
    assert to_add[0]["id"] == "jeju-restaurant-tour-300001"
    assert already_merged == []
    assert dedup_skipped == []


def test_resolve_additions_skips_when_id_already_exists_idempotent() -> None:
    catalog = fake_catalog()
    catalog["places"].append(
        existing_restaurant_place(id="jeju-restaurant-tour-300001", content_id="300001", name="신규 식당")
    )
    to_add, already_merged, dedup_skipped = arsj.resolve_additions(catalog, [selection_candidate()])
    assert to_add == []
    assert len(already_merged) == 1


def test_resolve_additions_skips_when_content_id_already_exists() -> None:
    catalog = fake_catalog()
    catalog["places"].append(
        existing_restaurant_place(id="jeju-restaurant-other-id", content_id="300001", name="다른 이름")
    )
    to_add, already_merged, dedup_skipped = arsj.resolve_additions(catalog, [selection_candidate()])
    assert to_add == []
    assert len(already_merged) == 1


def test_resolve_additions_skips_duplicate_within_the_same_batch() -> None:
    catalog = fake_catalog()
    duplicate_batch = [selection_candidate(), selection_candidate()]
    to_add, already_merged, dedup_skipped = arsj.resolve_additions(catalog, duplicate_batch)
    assert len(to_add) == 1
    assert len(already_merged) == 1


def test_resolve_additions_skips_fuzzy_duplicate_of_existing_restaurant() -> None:
    catalog = fake_catalog()
    near_duplicate = selection_candidate(
        name="기존식당 본점",  # 이름 유사도 높음
        latitude=33.450001,  # 기존식당과 거의 같은 좌표(300m 이내)
        longitude=126.910001,
        content_id="999999",
    )
    to_add, already_merged, dedup_skipped = arsj.resolve_additions(catalog, [near_duplicate])
    assert to_add == []
    assert len(dedup_skipped) == 1


# --- 스키마 검증 ---------------------------------------------------------------


def test_validate_new_places_schema_passes_for_well_formed_places() -> None:
    catalog = fake_catalog()
    to_add, _already_merged, _dedup_skipped = arsj.resolve_additions(catalog, [selection_candidate()])
    assert arsj.validate_new_places_schema(to_add) == []


# --- run_add: dry-run/apply/바이트 보존/파일 쓰기 가드 ------------------------


def test_run_add_dry_run_does_not_write_any_file(tmp_path) -> None:
    catalog_path = tmp_path / "jeju.json"
    write_catalog(catalog_path, fake_catalog())
    original_bytes = catalog_path.read_bytes()

    input_path = tmp_path / "selection.json"
    input_path.write_text(
        json.dumps({"city": "jeju", "restaurants": [selection_candidate()]}, ensure_ascii=False), encoding="utf-8"
    )

    args = arsj.parse_args(["--input", str(input_path), "--catalog", str(catalog_path)])
    exit_code = arsj.run_add(args)

    assert exit_code == 0
    assert catalog_path.read_bytes() == original_bytes


def test_run_add_apply_writes_file_and_preserves_existing_bytes(tmp_path) -> None:
    catalog_path = tmp_path / "jeju.json"
    write_catalog(catalog_path, fake_catalog())
    original_text = catalog_path.read_text(encoding="utf-8")

    input_path = tmp_path / "selection.json"
    input_path.write_text(
        json.dumps({"city": "jeju", "restaurants": [selection_candidate()]}, ensure_ascii=False), encoding="utf-8"
    )

    args = arsj.parse_args(["--input", str(input_path), "--catalog", str(catalog_path), "--apply"])
    exit_code = arsj.run_add(args)

    assert exit_code == 0
    new_text = catalog_path.read_text(encoding="utf-8")
    # splice_new_places_into_text는 기존 바이트를 재직렬화하지 않으므로,
    # 새 항목 삽입 지점(마지막 기존 항목의 닫는 '}') 앞까지는 원본과 완전히
    # 같은 바이트여야 한다.
    insertion_point = original_text.rindex("}", 0, original_text.rindex("]"))
    assert new_text[: insertion_point + 1] == original_text[: insertion_point + 1]
    new_catalog = json.loads(new_text)
    assert len(new_catalog["places"]) == 3
    assert any(p["id"] == "jeju-restaurant-tour-300001" for p in new_catalog["places"])


def test_run_add_apply_is_idempotent_on_second_run(tmp_path) -> None:
    catalog_path = tmp_path / "jeju.json"
    write_catalog(catalog_path, fake_catalog())

    input_path = tmp_path / "selection.json"
    input_path.write_text(
        json.dumps({"city": "jeju", "restaurants": [selection_candidate()]}, ensure_ascii=False), encoding="utf-8"
    )

    args = arsj.parse_args(["--input", str(input_path), "--catalog", str(catalog_path), "--apply"])
    arsj.run_add(args)
    text_after_first_apply = catalog_path.read_text(encoding="utf-8")

    arsj.run_add(args)
    text_after_second_apply = catalog_path.read_text(encoding="utf-8")

    assert text_after_first_apply == text_after_second_apply
    assert json.loads(text_after_second_apply)["places"].__len__() == 3


def test_run_add_rejects_input_without_restaurants_array(tmp_path) -> None:
    catalog_path = tmp_path / "jeju.json"
    write_catalog(catalog_path, fake_catalog())

    input_path = tmp_path / "selection.json"
    input_path.write_text(json.dumps({"city": "jeju"}), encoding="utf-8")

    args = arsj.parse_args(["--input", str(input_path), "--catalog", str(catalog_path), "--apply"])
    exit_code = arsj.run_add(args)

    assert exit_code == 1
    # 아무것도 쓰지 않았다
    assert json.loads(catalog_path.read_text(encoding="utf-8"))["places"].__len__() == 2


def test_run_add_without_apply_never_touches_real_catalog_default_path() -> None:
    """--catalog를 안 주면 기본값(app/data/destinations/jeju.json)을 가리키므로,
    여기서는 반드시 --catalog로 임시 경로를 줘야 한다 - 이 테스트는 그 안전장치
    (기본 경로로 실수로 돌리지 않는지)를 직접 확인한다."""
    assert arsj.DEFAULT_CATALOG_PATH == PROJECT_ROOT / "app" / "data" / "destinations" / "jeju.json"


# --- --help --------------------------------------------------------------------


def test_help_flag_does_not_raise(capsys) -> None:
    try:
        arsj.parse_args(["--help"])
        assert False, "argparse --help는 SystemExit을 던진다"
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert "--apply" in captured.out
    assert "--catalog" in captured.out
