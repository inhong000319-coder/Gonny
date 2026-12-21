"""도시 하나의 장소 -> 식당 -> 숙소 후보 수집을 한 번에 실행하는 단일
명령 도구(Gonny 공통 규칙 V3, 2026.12.17, 요구사항 4).

세 단계 모두 읽기 전용이다 - destinations/*.json, accommodations/*.json
카탈로그는 전혀 수정하지 않는다. 실제로 카탈로그에 반영하는 건 각
단계의 별도 적용 도구다: 장소는 apply_place_expansion.py(추가 모드),
식당은 add_restaurants_from_selection.py, 숙소는 fetch_accommodation_
catalog.py --apply-catalog.

[순서]
1) collect_place_candidates.collect_place_candidates - 장소 후보.
2) collect_restaurant_candidates.collect_restaurant_candidates - 식당
   후보. 단, 이 도시에 메인 장소(비식당, mvp_tier != alternate)가 아직
   하나도 없으면(1단계에서 막 받은 장소 후보를 place_expansion 엔진으로
   카탈로그에 반영하기 전) 구역별 목표·메인 장소 근접 선정 자체가
   의미가 없으므로, 식당 단계는 --list-only 규모로만 돌리고 엔진을 먼저
   돌린 뒤 다시 실행하라는 안내를 출력한다.
3) fetch_accommodation_catalog.process_city - 숙소 후보.

[출력] 화면 출력과 함께 local_only/reports/<city>/collect_summary.md에
단계별 요약(후보 수, 필터별 제외 수, 구역별 선정 수)을 남긴다. 각
단계의 원래 산출물(place_candidates.json, restaurant_selection*.json,
accommodation_candidates.json)도 그대로 local_only/reports/<city>/
아래에 남는다.

Usage:
    python scripts/collect_city.py --city gyeongju --list-only
    python scripts/collect_city.py --city gyeongju
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.core.settings import Settings  # noqa: E402
from app.services.external_clients import TOUR_API_LDONG_REGN_CD_BY_CITY, TourApiClient  # noqa: E402

import collect_place_candidates as cpc  # noqa: E402
import collect_restaurant_candidates as crc  # noqa: E402
import fetch_accommodation_catalog as fac  # noqa: E402


def default_report_dir(city: str) -> Path:
    return PROJECT_ROOT / "local_only" / "reports" / city


def default_place_out_path(city: str) -> Path:
    return default_report_dir(city) / "place_candidates.json"


def default_summary_path(city: str) -> Path:
    return default_report_dir(city) / "collect_summary.md"


def has_main_places(city: str) -> bool:
    """메인 장소(비식당, mvp_tier != alternate)가 하나라도 있으면 True -
    없으면 이번이 그 도시의 첫 수집이라 place_expansion 엔진이 아직
    안 돌았다는 뜻이다(식당 단계를 --list-only 규모로 낮추는 기준)."""
    return len(crc.load_main_places(city)) > 0


def run_place_step(client: TourApiClient, city: str, *, list_only: bool) -> dict:
    """전주 J2 요구사항 1 - collect_place_candidates.py 단독 실행과 같은
    경로(get_city_collection_config(city)["out_path"])에 쓴다. 예전 경로
    (default_place_out_path - local_only/reports/<city>/place_candidates.json)
    에는 더 이상 쓰지 않는다(design_city_areas.py가 그 경로를 못 찾는 문제가
    있었다 - resolve_raw_path가 이제 그 예전 경로를 폴백으로 찾는다)."""
    result = cpc.collect_place_candidates(client, city, skip_detail=list_only)
    out_path = cpc.get_city_collection_config(city)["out_path"]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result["place_raw_out_path"] = str(out_path)
    return result


def run_restaurant_step(
    client: TourApiClient | None, city: str, *, list_only: bool, engine_has_run: bool
) -> dict:
    """engine_has_run=False면(1단계에서 막 받은 후보가 아직 엔진으로
    카탈로그에 반영되지 않음) list_only와 무관하게 --list-only 규모로
    낮춘다."""
    effective_list_only = list_only or not engine_has_run
    result = crc.collect_restaurant_candidates(client, city, list_only=effective_list_only)

    report_path = crc.default_report_path(city)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(crc.build_markdown_report(result), encoding="utf-8")

    # 전주 J1 요구사항 4 - list-only로 낮아져도(엔진 미실행 도시의 1회차
    # 수집) 원자료는 기본 경로에 저장한다(collect_restaurant_candidates.py
    # main()의 같은 동작을 collect_city.py 경로에서도 재현한다).
    raw_candidates = result.get("candidates", result.get("_candidates"))
    if raw_candidates is not None:
        raw_out_path = crc.default_raw_path(city)
        raw_out_path.parent.mkdir(parents=True, exist_ok=True)
        raw_payload = {"city": city, "generated": result["generated"], "candidates": raw_candidates}
        raw_out_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if result["mode"] == "full":
        out_path = crc.default_out_path(city)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        selection_payload = {
            "city": city,
            "generated": result["generated"],
            "source": "scripts/collect_city.py",
            "restaurants": result["selection_records"],
        }
        out_path.write_text(json.dumps(selection_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return result


def run_accommodation_step(client: TourApiClient, city: str) -> tuple[fac.CityAccommodationCatalog, dict]:
    catalog, stats = fac.process_city(client, city)
    # 전주 J1 요구사항 3·5 - 구역을 배정할 방법이 없는 도시(전주 등)는
    # process_city가 선정을 하지 않으므로(process_city_no_area), 빈
    # accommodation_candidates.json을 쓰지 않는다 - fetch_accommodation_
    # catalog.py main()의 같은 분기를 여기서도 재현한다.
    if not stats.get("no_area_resolution"):
        fac.save_city_catalog(city, catalog)
    return catalog, stats


def print_place_summary(result: dict) -> None:
    summary = result["summary"]
    print(f"신규 후보: {summary['new_candidates_total']}건 (기존 카탈로그 중복 {summary['already_in_catalog_total']}건 제외)")
    print(f"좌표 제외: {summary['excluded_total']}건 {summary['excluded_by_reason']}")
    print(f"신규 후보 suggested_area 분포: {summary['new_candidates_by_suggested_area']}")
    if result.get("place_raw_out_path"):
        print(f"저장 경로: {result['place_raw_out_path']}")


def print_restaurant_summary(result: dict) -> None:
    for area, stats in result["area_targets"].items():
        print(
            f"  {area}: 활동 장소 {stats['activity_place_count']}곳, 기존 식당 {stats['existing_restaurant_count']}곳, "
            f"목표 {stats['target_count']}곳, 부족분 {stats['shortfall']}곳"
        )
    if result["mode"] == "list-only":
        print(f"후보 풀(필터 통과): {result.get('quality_candidate_count')}건 (list-only - 선정은 하지 않음)")
        if result.get("no_area_resolution"):
            print("이 도시는 구역 중심을 계산할 방법이 없습니다(구역 설계 전) - 구역을 정한 뒤 다시 실행하면 선정까지 진행됩니다.")
    else:
        summary = result["summary"]
        print(f"최종 선정: {summary['selected_candidate_count']}건 (구역별 {summary['selected_by_area']})")


def print_accommodation_summary(stats: dict) -> None:
    if stats.get("no_area_resolution"):
        # 전주 J1 요구사항 3·5 - 구역이 없어 선정을 안 한 도시는 원자료
        # 저장·상세 조회 결과만 보여준다(fetch_accommodation_catalog.py
        # main()의 같은 분기와 같은 문구).
        print(f"수집(전체 페이지): {stats['fetched']}건")
        print(f"유형 매칭: {stats['type_classified']}건, 시군구 불일치 제외: {stats['signgu_mismatch_removed']}건")
        print(f"중복 제거: {stats['duplicates_removed']}건, 원자료 저장: {stats['raw_candidate_count']}건")
        print(f"원자료 경로: {stats['raw_path']}")
        print(
            f"상세 조회: 캐시 {stats['detail_cached']}, 새로 받음 {stats['detail_fetched_new']}, "
            f"실패 {stats['detail_failed']}(다시 실행하면 이어서 받음)"
        )
        print("이 도시는 구역이 아직 없습니다 - 구역을 정한 뒤 --from-raw로 선정하세요.")
        return

    print(f"수집(전체 페이지): {stats['fetched']}건")
    print(f"구역+유형 매칭: {stats['area_matched']}건")
    print(f"중복 제거: {stats['duplicates_removed']}건")
    print(f"선정: {stats['selected']}건")
    print(
        f"상세 조회: 캐시 {stats['detail_cached']}, 새로 받음 {stats['detail_fetched_new']}, "
        f"실패 {stats['detail_failed']}(다시 실행하면 이어서 받음)"
    )


def accommodation_detail_remaining(accommodation_stats: dict) -> int:
    """(전주 J1 요구사항 5) 숙소 상세 조회가 아직 안 끝난 건수 - 구역이
    있든 없든 process_city/process_city_no_area 둘 다 detail_total(상세를
    시도할 예정이었던 전체 후보 수)을 돌려준다."""
    return (
        accommodation_stats["detail_total"]
        - accommodation_stats["detail_cached"]
        - accommodation_stats["detail_fetched_new"]
    )


def build_collect_summary_markdown(
    city: str,
    place_result: dict,
    restaurant_result: dict,
    accommodation_stats: dict,
    *,
    engine_has_run: bool,
) -> str:
    lines = [f"# {city} 수집 요약 (collect_city.py)", ""]

    place_summary = place_result["summary"]
    lines.append("## 1단계 - 장소 후보")
    lines.append("")
    lines.append(f"- 신규 후보: {place_summary['new_candidates_total']}건")
    lines.append(f"- 기존 카탈로그 중복: {place_summary['already_in_catalog_total']}건")
    lines.append(f"- 좌표 제외: {place_summary['excluded_total']}건 {place_summary['excluded_by_reason']}")
    lines.append(f"- suggested_area 분포: {place_summary['new_candidates_by_suggested_area']}")
    lines.append("")

    lines.append("## 2단계 - 식당 후보")
    lines.append("")
    if not engine_has_run:
        lines.append(
            "이 도시는 아직 메인 장소가 없어(엔진 미실행) list-only 규모로만 실행했습니다. "
            "1단계 장소 후보를 place_expansion 엔진으로 카탈로그에 반영한 뒤 다시 실행하면 "
            "실제 선정까지 진행됩니다."
        )
        lines.append("")
    lines.append("| 구역 | 활동 장소 수 | 기존 식당 수 | 목표 수 | 부족분 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for area, stats in restaurant_result["area_targets"].items():
        lines.append(
            f"| {area} | {stats['activity_place_count']} | {stats['existing_restaurant_count']} | "
            f"{stats['target_count']} | {stats['shortfall']} |"
        )
    lines.append("")
    if restaurant_result["mode"] == "list-only":
        lines.append(f"- 후보 풀(필터 통과): {restaurant_result.get('quality_candidate_count')}건 (list-only - 선정은 하지 않음)")
        if restaurant_result.get("no_area_resolution"):
            lines.append("- 이 도시는 구역 중심을 계산할 방법이 없습니다(구역 설계 전) - 구역을 정한 뒤 다시 실행하면 선정까지 진행됩니다.")
    else:
        restaurant_summary = restaurant_result["summary"]
        lines.append(
            f"- 최종 선정: {restaurant_summary['selected_candidate_count']}건 "
            f"(구역별 {restaurant_summary['selected_by_area']})"
        )
    lines.append("")

    lines.append("## 3단계 - 숙소 후보")
    lines.append("")
    if accommodation_stats.get("no_area_resolution"):
        lines.append(f"- 수집(전체 페이지): {accommodation_stats['fetched']}건")
        lines.append(
            f"- 유형 매칭: {accommodation_stats['type_classified']}건, "
            f"시군구 불일치 제외: {accommodation_stats['signgu_mismatch_removed']}건"
        )
        lines.append(
            f"- 중복 제거: {accommodation_stats['duplicates_removed']}건, "
            f"원자료 저장: {accommodation_stats['raw_candidate_count']}건"
        )
        lines.append(f"- 원자료 경로: {accommodation_stats['raw_path']}")
        lines.append(
            f"- 상세 조회: 캐시 {accommodation_stats['detail_cached']}, "
            f"새로 받음 {accommodation_stats['detail_fetched_new']}, "
            f"실패 {accommodation_stats['detail_failed']}(다시 실행하면 이어서 받음)"
        )
        lines.append("- 이 도시는 구역이 아직 없습니다 - 구역을 정한 뒤 --from-raw로 선정하세요.")
    else:
        lines.append(f"- 수집(전체 페이지): {accommodation_stats['fetched']}건")
        lines.append(f"- 구역+유형 매칭: {accommodation_stats['area_matched']}건")
        lines.append(f"- 중복 제거: {accommodation_stats['duplicates_removed']}건")
        lines.append(f"- 선정: {accommodation_stats['selected']}건")
        lines.append(
            f"- 상세 조회: 캐시 {accommodation_stats['detail_cached']}, "
            f"새로 받음 {accommodation_stats['detail_fetched_new']}, "
            f"실패 {accommodation_stats['detail_failed']}(다시 실행하면 이어서 받음)"
        )
    lines.append("")

    detail_remaining = accommodation_detail_remaining(accommodation_stats)
    any_quota_stopped = (
        place_result["summary"]["partial_due_to_quota"]
        or restaurant_result["partial_due_to_quota"]
        or accommodation_stats["detail_rate_limited"]
    )
    lines.append("## 마무리")
    lines.append("")
    lines.append(f"- 숙소 상세 조회 남은 건수: {detail_remaining}건")
    if any_quota_stopped:
        lines.append("- 다음에 할 일: 호출 한도로 멈춘 단계가 있습니다 - 내일 같은 명령을 다시 실행하세요.")
    elif not engine_has_run:
        lines.append(
            "- 다음에 할 일: 1단계 장소 후보를 place_expansion 엔진으로 카탈로그에 반영한 뒤, "
            "구역 설계 단계로 넘어가세요."
        )
    else:
        lines.append("- 다음에 할 일: 수집이 끝났습니다 - 구역 설계 단계로 넘어가세요.")
    lines.append("")
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "도시 하나의 장소 -> 식당 -> 숙소 후보 수집을 순서대로 실행한다. "
            "destinations/*.json, accommodations/*.json 카탈로그는 수정하지 않는다."
        )
    )
    parser.add_argument("--city", required=True, help="대상 도시")
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="세 단계 모두 목록 수집·요약까지만 하고(상세 보강·선정 단계는 건너뜀)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    city = args.city

    if city not in TOUR_API_LDONG_REGN_CD_BY_CITY:
        print(
            f"{city}는 TourAPI 수집 설정이 없습니다(TOUR_API_LDONG_REGN_CD_BY_CITY에 없음) - "
            "먼저 그 도시의 CityConfig/지역 코드를 추가해야 합니다. 아무것도 하지 않았습니다."
        )
        return

    api_key = cpc.load_tour_api_key_from_env_file()
    if not api_key:
        print("TOUR_API_KEY not found in .env - aborting without calling TourAPI.")
        return
    client = TourApiClient(Settings(tour_api_key=api_key))

    print(f"=== 1단계: 장소 후보 수집 ({city}) ===")
    place_result = run_place_step(client, city, list_only=args.list_only)
    print_place_summary(place_result)

    engine_has_run = has_main_places(city)
    print(f"\n=== 2단계: 식당 후보 수집 ({city}) ===")
    if not engine_has_run and not args.list_only:
        print(
            "이 도시는 아직 메인 장소가 없습니다(엔진 미실행) - 식당 단계는 list-only 규모로만 실행합니다. "
            "1단계 장소 후보를 엔진으로 반영한 뒤 다시 실행하면 실제 선정까지 진행됩니다."
        )
    restaurant_result = run_restaurant_step(client, city, list_only=args.list_only, engine_has_run=engine_has_run)
    print_restaurant_summary(restaurant_result)

    print(f"\n=== 3단계: 숙소 후보 수집 ({city}) ===")
    _accommodation_catalog, accommodation_stats = run_accommodation_step(client, city)
    print_accommodation_summary(accommodation_stats)

    # 전주 J1 요구사항 5 - "상세 조회 남은 건수"와 "다음에 할 일"을
    # 화면에도 출력한다(collect_summary.md와 같은 내용).
    detail_remaining = accommodation_detail_remaining(accommodation_stats)
    any_quota_stopped = (
        place_result["summary"]["partial_due_to_quota"]
        or restaurant_result["partial_due_to_quota"]
        or accommodation_stats["detail_rate_limited"]
    )
    print("\n=== 마무리 ===")
    print(f"숙소 상세 조회 남은 건수: {detail_remaining}건")
    if any_quota_stopped:
        print("다음에 할 일: 호출 한도로 멈춘 단계가 있습니다 - 내일 같은 명령을 다시 실행하세요.")
    elif not engine_has_run:
        print(
            "다음에 할 일: 1단계 장소 후보를 place_expansion 엔진으로 카탈로그에 반영한 뒤, "
            "구역 설계 단계로 넘어가세요."
        )
    else:
        print("다음에 할 일: 수집이 끝났습니다 - 구역 설계 단계로 넘어가세요.")

    summary_markdown = build_collect_summary_markdown(
        city, place_result, restaurant_result, accommodation_stats, engine_has_run=engine_has_run,
    )
    summary_path = default_summary_path(city)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(summary_markdown, encoding="utf-8")
    print(f"\n요약 보고: {summary_path}")


if __name__ == "__main__":
    main()
