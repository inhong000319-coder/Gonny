from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import collect_city as cc  # noqa: E402
import collect_place_candidates as cpc  # noqa: E402
import collect_restaurant_candidates as crc  # noqa: E402
import fetch_accommodation_catalog as fac  # noqa: E402
from app.domains.accommodation_catalog.schemas import AccommodationData, CityAccommodationCatalog  # noqa: E402

CITY = "gyeongju"


def fake_place_result(city: str = CITY) -> dict:
    return {
        "city": city,
        "candidates": [],
        "excluded": [],
        "already_in_catalog": [],
        "summary": {
            "new_candidates_total": 3,
            "already_in_catalog_total": 1,
            "excluded_total": 2,
            "excluded_by_reason": {"좌표 없음": 2},
            "new_candidates_by_suggested_area": {"downtown": 3},
        },
    }


def fake_restaurant_result(city: str = CITY, *, mode: str = "full") -> dict:
    base = {
        "city": city,
        "mode": mode,
        "generated": "2026-12-17",
        "area_targets": {"downtown": {"activity_place_count": 10, "existing_restaurant_count": 2, "target_count": 8, "shortfall": 6}},
    }
    if mode == "list-only":
        base["quality_candidate_count"] = 5
        return base
    base.update(
        {
            "candidates": [],
            "selection_records": [],
            "selected_by_area": {"downtown": 1},
            "summary": {
                "selected_candidate_count": 1,
                "selected_by_area": {"downtown": 1},
                "no_firstmenu_excluded_count": 0,
            },
            "partial_due_to_quota": False,
        }
    )
    return base


def fake_accommodation_catalog(city: str = CITY) -> CityAccommodationCatalog:
    return CityAccommodationCatalog(
        city=city,
        accommodations=[
            AccommodationData(
                id="1", name="샘플 숙소", city=city, area="downtown", latitude=35.8, longitude=129.2,
                content_id="1", accommodation_type="호텔", amenities=[], budget_level=["medium"],
                budget_level_estimated=True, suitable_for=["couple"],
            )
        ],
    )


def fake_accommodation_stats() -> dict:
    return {
        "fetched": 10, "area_matched": 8, "duplicates_removed": 1, "selected": 6,
        "detail_cached": 2, "detail_fetched_new": 4, "detail_failed": 0, "detail_rate_limited": False,
    }


def patch_report_dirs(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cc, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(crc, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "local_only" / "reports")


# --- has_main_places (엔진 실행 여부 판정) -----------------------------------


def test_has_main_places_true_when_city_has_activity_places(monkeypatch) -> None:
    monkeypatch.setattr(crc, "load_main_places", lambda city: [{"id": "1", "area": "downtown"}])
    assert cc.has_main_places(CITY) is True


def test_has_main_places_false_when_city_has_none(monkeypatch) -> None:
    monkeypatch.setattr(crc, "load_main_places", lambda city: [])
    assert cc.has_main_places(CITY) is False


# --- run_place_step: 산출물 파일 쓰기 -----------------------------------------


def test_run_place_step_writes_place_candidates_json(monkeypatch, tmp_path) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    monkeypatch.setattr(cpc, "collect_place_candidates", lambda client, city, **kwargs: fake_place_result(city))

    result = cc.run_place_step(None, CITY, list_only=False)

    assert result["summary"]["new_candidates_total"] == 3
    out_path = cc.default_place_out_path(CITY)
    assert out_path.exists()


# --- run_restaurant_step: 엔진 미실행이면 list-only로 강등 -------------------


def test_run_restaurant_step_downgrades_to_list_only_when_engine_has_not_run(monkeypatch, tmp_path) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    calls = []

    def fake_collect(client, city, *, list_only=False, **kwargs):
        calls.append(list_only)
        return fake_restaurant_result(city, mode="list-only" if list_only else "full")

    monkeypatch.setattr(crc, "collect_restaurant_candidates", fake_collect)

    result = cc.run_restaurant_step(None, CITY, list_only=False, engine_has_run=False)

    assert calls == [True]
    assert result["mode"] == "list-only"


def test_run_restaurant_step_runs_full_when_engine_has_run_and_not_list_only(monkeypatch, tmp_path) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    calls = []

    def fake_collect(client, city, *, list_only=False, **kwargs):
        calls.append(list_only)
        return fake_restaurant_result(city, mode="list-only" if list_only else "full")

    monkeypatch.setattr(crc, "collect_restaurant_candidates", fake_collect)

    result = cc.run_restaurant_step(None, CITY, list_only=False, engine_has_run=True)

    assert calls == [False]
    assert result["mode"] == "full"
    # full 모드에서는 선정 결과 파일도 써야 한다.
    assert crc.default_out_path(CITY).exists()


def test_run_restaurant_step_respects_explicit_list_only_even_when_engine_has_run(monkeypatch, tmp_path) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    calls = []

    def fake_collect(client, city, *, list_only=False, **kwargs):
        calls.append(list_only)
        return fake_restaurant_result(city, mode="list-only" if list_only else "full")

    monkeypatch.setattr(crc, "collect_restaurant_candidates", fake_collect)

    cc.run_restaurant_step(None, CITY, list_only=True, engine_has_run=True)

    assert calls == [True]


# --- run_accommodation_step ---------------------------------------------------


def test_run_accommodation_step_saves_catalog_via_report_path(monkeypatch, tmp_path) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    monkeypatch.setattr(fac, "process_city", lambda client, city: (fake_accommodation_catalog(city), fake_accommodation_stats()))

    catalog, stats = cc.run_accommodation_step(None, CITY)

    assert stats["selected"] == 6
    assert fac.city_catalog_output_path(CITY).exists()


# --- build_collect_summary_markdown ------------------------------------------


def test_build_collect_summary_markdown_includes_engine_not_run_notice() -> None:
    markdown = cc.build_collect_summary_markdown(
        CITY, fake_place_result(), fake_restaurant_result(mode="list-only"), fake_accommodation_stats(),
        engine_has_run=False,
    )
    assert "엔진" in markdown
    assert "downtown" in markdown


def test_build_collect_summary_markdown_full_mode_reports_selection_counts() -> None:
    markdown = cc.build_collect_summary_markdown(
        CITY, fake_place_result(), fake_restaurant_result(mode="full"), fake_accommodation_stats(),
        engine_has_run=True,
    )
    assert "최종 선정" in markdown
    assert "6건" in markdown  # 숙소 선정 수


# --- main(): 전체 순서와 카탈로그 미접촉 -------------------------------------


def test_main_runs_all_three_steps_in_order_and_touches_no_catalog_files(monkeypatch, tmp_path) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    call_order: list[str] = []

    monkeypatch.setattr(cc, "TOUR_API_LDONG_REGN_CD_BY_CITY", {CITY: "47"})
    monkeypatch.setattr(cpc, "load_tour_api_key_from_env_file", lambda: "fake-key")
    monkeypatch.setattr(crc, "load_main_places", lambda city: [{"id": "1", "area": "downtown"}])

    def fake_place(client, city, **kwargs):
        call_order.append("place")
        return fake_place_result(city)

    def fake_restaurant(client, city, *, list_only=False, **kwargs):
        call_order.append("restaurant")
        return fake_restaurant_result(city, mode="list-only" if list_only else "full")

    def fake_process_city(client, city):
        call_order.append("accommodation")
        return fake_accommodation_catalog(city), fake_accommodation_stats()

    monkeypatch.setattr(cpc, "collect_place_candidates", fake_place)
    monkeypatch.setattr(crc, "collect_restaurant_candidates", fake_restaurant)
    monkeypatch.setattr(fac, "process_city", fake_process_city)

    real_destinations_dir = PROJECT_ROOT / "app" / "data" / "destinations"
    real_accommodations_dir = PROJECT_ROOT / "app" / "data" / "accommodations"
    destinations_before = {p: p.read_bytes() for p in real_destinations_dir.glob("*.json")}
    accommodations_before = {p: p.read_bytes() for p in real_accommodations_dir.glob("*.json")}

    cc.main(["--city", CITY])

    assert call_order == ["place", "restaurant", "accommodation"]
    destinations_after = {p: p.read_bytes() for p in real_destinations_dir.glob("*.json")}
    accommodations_after = {p: p.read_bytes() for p in real_accommodations_dir.glob("*.json")}
    assert destinations_before == destinations_after
    assert accommodations_before == accommodations_after

    assert cc.default_summary_path(CITY).exists()


def test_main_rejects_city_without_tour_api_config(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cc, "TOUR_API_LDONG_REGN_CD_BY_CITY", {})
    cc.main(["--city", "atlantis"])
    captured = capsys.readouterr()
    assert "atlantis" in captured.out


def test_main_aborts_without_api_key(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cc, "TOUR_API_LDONG_REGN_CD_BY_CITY", {CITY: "47"})
    monkeypatch.setattr(cpc, "load_tour_api_key_from_env_file", lambda: None)
    cc.main(["--city", CITY])
    captured = capsys.readouterr()
    assert "TOUR_API_KEY" in captured.out


# --- parse_args ----------------------------------------------------------------


def test_parse_args_requires_city() -> None:
    try:
        cc.parse_args([])
        assert False, "--city 없이는 실패해야 한다"
    except SystemExit as exc:
        assert exc.code != 0


def test_help_flag_does_not_raise(capsys) -> None:
    try:
        cc.parse_args(["--help"])
        assert False, "argparse --help는 SystemExit을 던진다"
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert "--list-only" in captured.out
    assert "--city" in captured.out
