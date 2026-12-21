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
            "partial_due_to_quota": False,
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
        base["partial_due_to_quota"] = False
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
        "detail_total": 6, "detail_cached": 2, "detail_fetched_new": 4, "detail_failed": 0,
        "detail_rate_limited": False,
    }


def fake_no_area_accommodation_stats(*, detail_rate_limited: bool = False) -> dict:
    """(전주 J1 요구사항 3·5) process_city_no_area가 돌려주는 모양 - 구역
    배정 방법이 없는 도시(전주 등)."""
    return {
        "fetched": 5, "type_classified": 3, "signgu_mismatch_removed": 1, "duplicates_removed": 0,
        "raw_candidate_count": 2, "raw_path": "local_only/reports/jeonju/accommodation_raw.json",
        "detail_total": 2, "detail_cached": 0, "detail_fetched_new": 1, "detail_failed": 1,
        "detail_rate_limited": detail_rate_limited, "no_area_resolution": True,
    }


def patch_report_dirs(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(cc, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(crc, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "local_only" / "reports")
    # 전주 J2 요구사항 1 - run_place_step이 이제 get_city_collection_config
    # (city)["out_path"]에 쓴다. 네 도시(서울·부산·제주·경주)는 그 경로가
    # cpc.PROJECT_ROOT로 고정된 모듈 상수라 cpc.PROJECT_ROOT만 바꿔서는
    # 안 바뀐다 - CITY_COLLECTION_CONFIG의 out_path 자체를 tmp_path 밑으로
    # 돌려서 실제 저장소에 쓰지 않게 한다(파일 이름은 그대로 보존).
    monkeypatch.setattr(cpc, "PROJECT_ROOT", tmp_path)
    for city_config in cpc.CITY_COLLECTION_CONFIG.values():
        monkeypatch.setitem(
            city_config, "out_path", tmp_path / "local_only" / "reports" / city_config["out_path"].name,
        )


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
    out_path = cpc.get_city_collection_config(CITY)["out_path"]
    assert out_path.exists()
    assert result["place_raw_out_path"] == str(out_path)
    # 전주 J2 요구사항 1 - 예전 경로에는 더 이상 쓰지 않는다.
    assert not cc.default_place_out_path(CITY).exists()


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


def test_run_restaurant_step_saves_raw_candidates_even_when_downgraded_to_list_only(monkeypatch, tmp_path) -> None:
    # 전주 J1 요구사항 4 - 엔진 미실행이라 list-only로 낮아져도 원자료는
    # 기본 경로(crc.default_raw_path)에 저장해야 한다.
    patch_report_dirs(monkeypatch, tmp_path)

    def fake_collect(client, city, *, list_only=False, **kwargs):
        result = fake_restaurant_result(city, mode="list-only" if list_only else "full")
        result["_candidates"] = [{"contentid": "1", "title": "새 식당"}]
        return result

    monkeypatch.setattr(crc, "collect_restaurant_candidates", fake_collect)

    cc.run_restaurant_step(None, CITY, list_only=False, engine_has_run=False)

    raw_path = crc.default_raw_path(CITY)
    assert raw_path.exists()
    saved = json.loads(raw_path.read_text(encoding="utf-8"))
    assert [item["contentid"] for item in saved["candidates"]] == ["1"]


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


def test_run_accommodation_step_skips_save_for_no_area_resolution_city(monkeypatch, tmp_path) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    monkeypatch.setattr(
        fac, "process_city",
        lambda client, city: (fac.CityAccommodationCatalog(city=city, accommodations=[]), fake_no_area_accommodation_stats()),
    )

    _catalog, stats = cc.run_accommodation_step(None, "jeonju")

    assert stats["no_area_resolution"] is True
    assert not fac.city_catalog_output_path("jeonju").exists()


# --- print_accommodation_summary / accommodation_detail_remaining -----------


def test_print_accommodation_summary_no_area_resolution_shows_raw_and_guidance(capsys) -> None:
    cc.print_accommodation_summary(fake_no_area_accommodation_stats())
    captured = capsys.readouterr()
    assert "원자료 저장" in captured.out
    assert "--from-raw" in captured.out
    assert "선정" not in captured.out.split("원자료")[0]  # 선정 문구는 없어야 한다


def test_accommodation_detail_remaining_counts_untried_candidates() -> None:
    stats = fake_no_area_accommodation_stats()  # detail_total=2, cached=0, fetched_new=1 -> 남은 1건
    assert cc.accommodation_detail_remaining(stats) == 1


def test_accommodation_detail_remaining_zero_when_all_done() -> None:
    assert cc.accommodation_detail_remaining(fake_accommodation_stats()) == 0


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


# --- 전주 J1 요구사항 5: "상세 조회 남은 건수"·"다음에 할 일" ---------------


def test_build_collect_summary_markdown_fully_done_points_to_area_design() -> None:
    markdown = cc.build_collect_summary_markdown(
        CITY, fake_place_result(), fake_restaurant_result(mode="full"), fake_accommodation_stats(),
        engine_has_run=True,
    )
    assert "상세 조회 남은 건수: 0건" in markdown
    assert "구역 설계 단계로" in markdown
    assert "내일 같은 명령" not in markdown


def test_build_collect_summary_markdown_quota_stopped_suggests_retry_tomorrow() -> None:
    markdown = cc.build_collect_summary_markdown(
        CITY, fake_place_result(), fake_restaurant_result(mode="full"),
        fake_accommodation_stats() | {"detail_rate_limited": True},
        engine_has_run=True,
    )
    assert "내일 같은 명령을 다시 실행하세요" in markdown


def test_build_collect_summary_markdown_no_area_resolution_reports_raw_path() -> None:
    markdown = cc.build_collect_summary_markdown(
        CITY, fake_place_result(), fake_restaurant_result(mode="list-only"),
        fake_no_area_accommodation_stats(), engine_has_run=False,
    )
    assert "원자료 경로" in markdown
    assert "--from-raw" in markdown
    assert "상세 조회 남은 건수: 1건" in markdown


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


def test_main_prints_wrapup_guidance_to_stdout(monkeypatch, tmp_path, capsys) -> None:
    patch_report_dirs(monkeypatch, tmp_path)
    monkeypatch.setattr(cc, "TOUR_API_LDONG_REGN_CD_BY_CITY", {CITY: "47"})
    monkeypatch.setattr(cpc, "load_tour_api_key_from_env_file", lambda: "fake-key")
    monkeypatch.setattr(crc, "load_main_places", lambda city: [{"id": "1", "area": "downtown"}])
    monkeypatch.setattr(cpc, "collect_place_candidates", lambda client, city, **kwargs: fake_place_result(city))
    monkeypatch.setattr(
        crc, "collect_restaurant_candidates",
        lambda client, city, *, list_only=False, **kwargs: fake_restaurant_result(city, mode="full"),
    )
    monkeypatch.setattr(
        fac, "process_city", lambda client, city: (fake_accommodation_catalog(city), fake_accommodation_stats())
    )

    cc.main(["--city", CITY])

    captured = capsys.readouterr()
    assert "상세 조회 남은 건수: 0건" in captured.out
    assert "구역 설계 단계로" in captured.out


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
