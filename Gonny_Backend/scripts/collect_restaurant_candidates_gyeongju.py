"""공통 도구로 대체됨(Gonny 공통 규칙 V3, 2026.12.17) - 새 도시의 식당
수집에는 scripts/collect_restaurant_candidates.py --city <city>를 쓴다
(이 파일의 구역별 목표 선정 방식을 그 공통 도구가 그대로 일반화했다).
이 파일은 삭제하지 않고 과거 경주 작업 기록으로 남겨둔다. 아래는 이
파일 자체의 원래 설명이다.

경주 식당 후보 수집·선정 도구(Gonny 경주 확장 K4a, 2026.12.12, 요구사항 4).

경주 카탈로그(destinations/gyeongju.json)는 지금 식당이 0곳이다(기존
13곳 + K4a로 비활성 반영된 신규 메인 60·대안 147, 전부 활동 장소). 식당이
하나도 없으므로 부산·제주 도구처럼 "기존 식당까지 거리가 N km보다 먼
장소"를 공백으로 보는 방식(공백 분석)을 쓸 수 없다(거리 자체가 항상
무한대가 되어 전부가 공백이 된다) - 대신 **구역별 목표 수**로 선정한다:

    구역별 목표 = max(4, round(0.8 * 그 구역의 (기존 13곳 + 신규 메인 60곳)
    활동 장소 수))

구역 안에서는 (a) 그 구역의 메인 장소(기존 13 + 신규 메인)들 근처 3km
안의 후보를 우선순위로 삼아, 메인 장소를 한 바퀴씩 순환하며(라운드로빈)
한 메인 장소에 후보가 몰리지 않고 여러 메인 장소 근처에 퍼지게 고르고,
(b) 그래도 목표에 못 미치면 남은 후보를 조회순(TourAPI arrange="P" 응답
순서 그대로, 재정렬하지 않음)으로 채운다.

collect_place_candidates.py의 공통 부분(TourApiClient 수집, 좌표/시군구
필터, 상세 캐시)과 collect_restaurant_candidates_busan.py의 제네릭
저수준 함수(_candidates_within_radius, _build_selection,
fetch_restaurant_detail, RESTAURANT_CONTENT_TYPE_ID), 그리고
collect_restaurant_candidates_jeju.py의 이름 기반 자동 품질 필터(체인/
프랜차이즈·폐업류·카페/바류 키워드 목록과 판정 함수, firstmenu 하드
필터와 같은 "평점 없이 자동 필터만" 방식)를 그대로 import해서 재사용한다
- 두 스크립트 모두 한 글자도 바꾸지 않았다. 구역별 목표 수 계산·라운드
로빈 커버리지·조회순 채움은 경주 전용이라 이 파일에 새로 둔다.

자동 필터: 대표 메뉴(firstmenu) 없음 제외, 카페 분류(lcls_systm2=="FD05")
제외(부산·제주 도구에 이미 있는 공통 규칙 - 경주 K5a, 2026.12.13 요구사항
1에서 뺀 걸 뒤늦게 추가했다), 체인·브랜드점 이름 제외, 폐업 의심 이름
제외, 카페·베이커리·펍류 이름 제외(제주와 동일), 좌표 없음 제외. 평점은
수집하지 않는다(2026.12.10 결정, 제주와 동일).

네트워크 호출 없이 테스트 가능(FakeTourApiClient로 모든 네트워크 경계를
대체). 이번 K5a 작업 자체는 실제로 실행하지 않았다(코드·테스트까지만 -
실행은 사용자가 로컬에서 한다, K4a 이후 실제 1차 실행에서 카페 분류 필터
누락과 좌표 없는 메인 장소 2곳의 KeyError가 드러났다).

Usage:
    python scripts/collect_restaurant_candidates_gyeongju.py --help
    python scripts/collect_restaurant_candidates_gyeongju.py --list-only
    python scripts/collect_restaurant_candidates_gyeongju.py
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.core.settings import Settings  # noqa: E402
from app.domains.destination_catalog.schemas import ALTERNATE_TIER  # noqa: E402
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km  # noqa: E402
from app.services.external_clients import TOUR_API_LDONG_REGN_CD_BY_CITY, TourApiClient  # noqa: E402

from collect_place_candidates import (  # noqa: E402
    QuotaExceeded,
    fetch_type_candidates,
    filter_by_coordinates,
    load_detail_cache,
    load_existing_places,
    load_tour_api_key_from_env_file,
    normalize_raw_item,
    partition_signgu_mismatch,
    save_detail_cache,
)
from collect_restaurant_candidates_busan import (  # noqa: E402
    CAFE_LCLS_SYSTM2,
    RESTAURANT_CONTENT_TYPE_ID,
    _build_selection,
    fetch_restaurant_detail,
)
from collect_restaurant_candidates_jeju import (  # noqa: E402
    apply_quality_name_filters,
)
from place_expansion.city_config import get_city_config  # noqa: E402

CITY = "gyeongju"
DEFAULT_OUT_PATH = PROJECT_ROOT / "local_only" / "reports" / "gyeongju_restaurant_expansion.json"
DEFAULT_RAW_PATH = PROJECT_ROOT / "local_only" / "reports" / "restaurant_candidates_gyeongju_raw.json"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "local_only" / "reports" / "restaurant_selection_gyeongju_report.md"
DETAIL_CACHE_PATH = PROJECT_ROOT / "local_only" / "reports" / "restaurant_detail_cache_gyeongju.json"

# 구역 안에서 "메인 장소 근처"로 치는 반경(요구사항에 명시된 값).
MAIN_PLACE_PROXIMITY_RADIUS_KM = 3.0
# 구역별 목표 수 하한(요구사항에 명시된 값) - 활동 장소가 아무리 적어도
# 최소 이만큼은 목표로 삼는다.
MIN_AREA_TARGET = 4
# 목표 = max(MIN_AREA_TARGET, round(이 비율 * 그 구역 활동 장소 수)).
AREA_TARGET_RATIO = 0.8


def area_slugs() -> list[str]:
    """CityConfig.area_center_overrides에서 구역 slug 목록을 읽는다(경주
    6개 - downtown·bomun·bulguksa·donghae·north·west) - 하드코딩하지
    않는다."""
    return [override.slug for override in get_city_config(CITY).area_center_overrides]


def load_gyeongju_existing_restaurants() -> list[dict]:
    """activity_type에 "미식"이 있는 장소(비활성 포함) - 제주와 같은
    기준. 지금은 0곳일 것으로 예상되지만(모듈 docstring) 나중에 식당이
    생겨도 깨지지 않게 실제로 계산한다."""
    return [place for place in load_existing_places(CITY) if "미식" in (place.get("activity_type") or [])]


def load_main_places() -> list[dict]:
    """"메인 장소" = 카탈로그 전체에서 mvp_tier가 "alternate"가 아닌 활동
    장소 전부(기존 13곳 + 신규 메인) - is_active와 무관하다(신규 메인은
    아직 is_active=false). 식당(activity_type에 "미식")은 제외한다.
    load_existing_places(CITY)가 매번 카탈로그 파일을 새로 읽으므로, 신규
    메인 배치가 바뀌어도(경주 K4b, 2026.12.12 - 60곳에서 78곳으로 교체)
    이 함수는 코드 수정 없이 그 시점의 카탈로그를 그대로 반영한다."""
    places = load_existing_places(CITY)
    return [
        p for p in places
        if p.get("mvp_tier") != ALTERNATE_TIER and "미식" not in (p.get("activity_type") or [])
    ]


def nearest_area_slug(latitude: float, longitude: float) -> str:
    """후보 좌표에서 가장 가까운 area_center_overrides 중심의 slug."""
    overrides = get_city_config(CITY).area_center_overrides
    best = min(
        overrides,
        key=lambda o: haversine_distance_km(latitude, longitude, o.latitude, o.longitude),
    )
    return best.slug


def compute_area_targets(main_places: list[dict]) -> dict[str, dict]:
    """구역별 {활동_장소_수, 목표_수} - 요구사항 공식 그대로."""
    counts: Counter = Counter(p.get("area") for p in main_places if p.get("area"))
    result = {}
    for area in area_slugs():
        activity_count = counts.get(area, 0)
        target = max(MIN_AREA_TARGET, round(AREA_TARGET_RATIO * activity_count))
        result[area] = {"activity_place_count": activity_count, "target_count": target}
    return result


def assign_candidates_to_areas(candidates: list[dict]) -> dict[str, list[dict]]:
    """각 후보를 가장 가까운 area_center_overrides 중심으로 묶는다(요구사항
    - "구역: 후보의 가장 가까운 area_center_overrides 중심"). 입력 순서를
    그대로 보존한다(조회순 유지, 재정렬하지 않음)."""
    by_area: dict[str, list[dict]] = {area: [] for area in area_slugs()}
    for candidate in candidates:
        area = nearest_area_slug(candidate["latitude"], candidate["longitude"])
        by_area[area].append(candidate)
    return by_area


def apply_cafe_classification_filter(candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    """카페 분류(lcls_systm2 == CAFE_LCLS_SYSTM2, "FD05")인 후보를 선정 전에
    제외한다 - 부산·제주 식당 도구에 이미 있는 공통 규칙인데 K4a에서 경주
    도구를 만들 때 빠졌다(경주 K5a, 2026.12.13 요구사항 1). 부산 도구의
    CAFE_LCLS_SYSTM2를 그대로 재사용한다(부산·제주 도구 자체는 수정하지
    않는다). lcls_systm2는 목록 조회(areaBasedList2) 응답의 lclsSystm2를
    normalize_raw_item이 그대로 복사한 값이라 상세 조회 없이 걸러진다.
    이름 키워드 필터(cafe_bar_type_name)보다 먼저 적용해 같은 후보가 두
    사유로 동시에 집계되지 않게 한다."""
    survivors = [c for c in candidates if c.get("lcls_systm2") != CAFE_LCLS_SYSTM2]
    excluded = [c for c in candidates if c.get("lcls_systm2") == CAFE_LCLS_SYSTM2]
    return survivors, excluded


def _check_firstmenu(
    candidate: dict, client: TourApiClient, call_counter: list[int], cache: dict[str, dict],
    no_firstmenu_log: dict[str, dict],
) -> str | None:
    """firstmenu가 있으면 그 값을, 없으면 None을 돌려주고
    no_firstmenu_log에 기록한다(요구사항 - 대표 메뉴 없음 하드 필터,
    제주와 동일)."""
    detail_intro = fetch_restaurant_detail(client, candidate, call_counter, cache)
    firstmenu = (detail_intro or {}).get("firstmenu") or None
    if firstmenu is None:
        no_firstmenu_log[candidate["contentid"]] = candidate
    return firstmenu


def select_candidates_for_area(
    area: str,
    area_candidates: list[dict],
    main_places_in_area: list[dict],
    target_count: int,
    client: TourApiClient,
    call_counter: list[int],
    cache: dict[str, dict],
    no_firstmenu_log: dict[str, dict],
) -> list[dict]:
    """(요구사항) (a) 메인 장소 라운드로빈으로 3km 이내 후보를 커버리지
    넓게 우선 선정하고, (b) 목표에 못 미치면 남은 후보를 조회순(입력
    순서 그대로)으로 채운다. main_places_in_area는 id 오름차순으로 돌아
    같은 입력에 항상 같은 결과를 낸다(결정성)."""
    claimed_ids: set[str] = set()
    selected: list[dict] = []
    ordered_mains = sorted(main_places_in_area, key=lambda p: p["id"])

    # (a) 메인 장소 라운드로빈, 3km 이내 우선.
    progressed = True
    while progressed and len(selected) < target_count and ordered_mains:
        progressed = False
        for main_place in ordered_mains:
            if len(selected) >= target_count:
                break
            in_range = sorted(
                (
                    (haversine_distance_km(main_place["latitude"], main_place["longitude"],
                                            c["latitude"], c["longitude"]), c)
                    for c in area_candidates
                    if c["contentid"] not in claimed_ids
                ),
                key=lambda pair: pair[0],
            )
            in_range = [(d, c) for d, c in in_range if d <= MAIN_PLACE_PROXIMITY_RADIUS_KM]
            for distance_km, candidate in in_range:
                claimed_ids.add(candidate["contentid"])  # 임시 선점(다른 메인 장소가 동시에 집어가지 않게)
                firstmenu = _check_firstmenu(candidate, client, call_counter, cache, no_firstmenu_log)
                if firstmenu is None:
                    claimed_ids.discard(candidate["contentid"])
                    continue
                selected.append(_build_selection(
                    candidate, main_place, distance_km, firstmenu, ["coverage_round_robin"],
                ))
                progressed = True
                break

    # (b) 남은 후보를 조회순(입력 순서 그대로)으로 채운다.
    if len(selected) < target_count:
        for candidate in area_candidates:
            if len(selected) >= target_count:
                break
            if candidate["contentid"] in claimed_ids:
                continue
            claimed_ids.add(candidate["contentid"])
            firstmenu = _check_firstmenu(candidate, client, call_counter, cache, no_firstmenu_log)
            if firstmenu is None:
                claimed_ids.discard(candidate["contentid"])
                continue
            nearest_main, nearest_distance_km = _nearest_main_place(candidate, ordered_mains)
            selected.append(_build_selection(
                candidate, nearest_main, nearest_distance_km, firstmenu, ["popularity_order_fill"],
            ))

    return selected


_NO_MAIN_PLACE_IN_AREA = {"id": None, "name": "(그 구역에 메인 장소 없음)"}


def _nearest_main_place(candidate: dict, main_places: list[dict]) -> tuple[dict, float]:
    """(b) 단계에서 선정된 후보도 보고서에 "가장 가까운 메인 장소"를
    적기 위해 거리만 계산한다(선정 자체에는 영향 없음). main_places가
    비어 있으면(그 구역에 메인 장소가 전혀 없는 경우) _build_selection이
    요구하는 "name"/"id" 키를 가진 자리표시 값을 돌려준다(후보 자신에는
    "name" 키가 없어 그대로 넘기면 KeyError가 난다)."""
    if not main_places:
        return _NO_MAIN_PLACE_IN_AREA, 0.0
    best = min(
        main_places,
        key=lambda m: haversine_distance_km(candidate["latitude"], candidate["longitude"],
                                             m["latitude"], m["longitude"]),
    )
    distance_km = haversine_distance_km(candidate["latitude"], candidate["longitude"],
                                         best["latitude"], best["longitude"])
    return best, distance_km


def build_selection_records(selected: list[dict]) -> list[dict]:
    """local_only/reports/gyeongju_restaurant_expansion.json에 쓸 항목
    형식(요구사항 - 이름·구역·대표 메뉴·가장 가까운 메인 장소와 거리)."""
    records = []
    for item in selected:
        records.append(
            {
                "name": item["title"],
                "content_id": item["contentid"],
                "area": item.get("_area"),
                "latitude": item["latitude"],
                "longitude": item["longitude"],
                "firstmenu": item.get("firstmenu"),
                "nearest_main_place": item["fills_gap_place"],
                "distance_km_to_nearest_main": item["dist_to_nearest_existing_restaurant_gap_km"],
                "selection_method": item.get("evidence_source") or "",
            }
        )
    return records


def build_markdown_report(result: dict) -> str:
    lines = [f"# 경주 식당 후보 선정 결과 ({result['mode']})", ""]
    lines.append(f"생성일: {result.get('generated')}")
    lines.append("")
    lines.append("## 구역별 목표·선정·부족")
    lines.append("")
    lines.append("| 구역 | 활동 장소 수(기존13+신규메인) | 목표 수 | 선정 수 | 부족 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for area, stats in result["area_targets"].items():
        selected_count = result.get("selected_by_area", {}).get(area, 0)
        shortfall = max(0, stats["target_count"] - selected_count)
        lines.append(
            f"| {area} | {stats['activity_place_count']} | {stats['target_count']} | "
            f"{selected_count} | {shortfall if shortfall else ''} |"
        )
    lines.append("")

    if result["mode"] == "list-only":
        lines.append("## list-only 모드 - 후보 선정 전 탐색 요약")
        lines.append("")
        lines.append(f"- totalCount: {result.get('total_count')}")
        lines.append(f"- contentid 중복 제거: {result.get('duplicates_removed_by_contentid')}건")
        lines.append(f"- 시군구 불일치 제외: {result.get('signgu_mismatch_count')}건")
        lines.append(f"- 좌표 제외: {result.get('coordinate_excluded_count')}건")
        lines.append(f"- 기존 식당 중복 제외: {result.get('existing_restaurant_duplicate_count')}건")
        lines.append(f"- 신규 후보: {result.get('new_candidate_count')}건")
        lines.append(f"- 자동 품질 필터(이름·분류 기반): {result.get('quality_filter_counts')}")
        return "\n".join(lines) + "\n"

    summary = result["summary"]
    lines.append("## 자동 품질 필터")
    lines.append("")
    for name, count in result["quality_filter_counts"].items():
        lines.append(f"- {name}: {count}건 제외")
    lines.append(f"- no_firstmenu(선정 단계 하드 필터): {summary['no_firstmenu_excluded_count']}건 제외")
    lines.append("")

    lines.append("## 선정 결과")
    lines.append("")
    lines.append(f"- 좌표 제외: {summary['coordinate_excluded_count']}건")
    lines.append(f"- 시군구 불일치 제외: {summary['signgu_mismatch_count']}건")
    lines.append(f"- 기존 식당 중복 제외: {summary['existing_restaurant_duplicate_count']}건")
    lines.append(f"- 신규 후보: {summary['new_candidate_count']}건")
    lines.append(f"- 최종 선정: {summary['selected_candidate_count']}건 (구역별 {summary['selected_by_area']})")
    lines.append("")

    lines.append("## 선정 식당 목록")
    lines.append("")
    lines.append("| 이름 | 구역 | 대표 메뉴 | 가장 가까운 메인 장소 | 거리(km) |")
    lines.append("| --- | --- | --- | --- | --- |")
    for record in result["selection_records"]:
        lines.append(
            f"| {record['name']} | {record['area']} | {record['firstmenu'] or ''} | "
            f"{record['nearest_main_place']} | {record['distance_km_to_nearest_main']} |"
        )
    lines.append("")

    if result.get("partial_due_to_quota"):
        lines.append("!! TourAPI 요청 한도를 초과해 중단했습니다. 다시 실행하면 이어서 진행됩니다.")

    return "\n".join(lines) + "\n"


def collect_restaurant_candidates(client: TourApiClient, *, list_only: bool = False) -> dict:
    """전체 오케스트레이션. QuotaExceeded는 지금까지 모은 결과로
    partial_due_to_quota=True를 세팅해 돌려준다(제주·부산과 같은 방식)."""
    call_counter = [0]
    city_config = get_city_config(CITY)
    ldong_regn_cd = TOUR_API_LDONG_REGN_CD_BY_CITY[CITY]
    ldong_signgu_cd = city_config.ldong_signgu_cd

    main_places = load_main_places()
    area_targets = compute_area_targets(main_places)
    existing_restaurants = load_gyeongju_existing_restaurants()  # 지금은 0곳일 것으로 예상(모듈 docstring)

    try:
        raw_items, total_count, duplicates_removed = fetch_type_candidates(
            client, ldong_regn_cd, RESTAURANT_CONTENT_TYPE_ID, call_counter, ldong_signgu_cd=ldong_signgu_cd,
        )
    except QuotaExceeded:
        return {
            "city": CITY,
            "mode": "list-only" if list_only else "full",
            "generated": date.today().isoformat(),
            "area_targets": area_targets,
            "partial_due_to_quota": True,
            "api_call_count_total": call_counter[0],
        }

    normalized = [normalize_raw_item(raw, RESTAURANT_CONTENT_TYPE_ID, city=CITY) for raw in raw_items]

    signgu_mismatch_count = 0
    if ldong_signgu_cd is not None:
        normalized, signgu_mismatch = partition_signgu_mismatch(normalized, ldong_signgu_cd)
        signgu_mismatch_count = len(signgu_mismatch)

    kept, coordinate_excluded = filter_by_coordinates(normalized, city=CITY)
    for item in coordinate_excluded:
        item["exclude_reason"] = item.get("exclude_reason") or "좌표 없음 또는 경주 범위 밖"

    new_candidates, existing_duplicates = _partition_existing_restaurant_duplicates(kept, existing_restaurants)
    non_cafe_candidates, cafe_classification_excluded = apply_cafe_classification_filter(new_candidates)
    quality_survivors, quality_excluded = apply_quality_name_filters(non_cafe_candidates)
    quality_excluded["cafe_classification"] = cafe_classification_excluded

    stage1_api_call_count = call_counter[0]

    if list_only:
        return {
            "city": CITY,
            "mode": "list-only",
            "generated": date.today().isoformat(),
            "area_targets": area_targets,
            "total_count": total_count,
            "duplicates_removed_by_contentid": duplicates_removed,
            "signgu_mismatch_count": signgu_mismatch_count,
            "coordinate_excluded_count": len(coordinate_excluded),
            "existing_restaurant_duplicate_count": len(existing_duplicates),
            "new_candidate_count": len(new_candidates),
            "quality_filter_counts": {name: len(items) for name, items in quality_excluded.items()},
            "api_call_count_total": stage1_api_call_count,
            "partial_due_to_quota": False,
        }

    candidates_by_area = assign_candidates_to_areas(quality_survivors)
    for area, area_candidates in candidates_by_area.items():
        for c in area_candidates:
            c["_area"] = area

    # select_candidates_for_area는 메인 장소 좌표로 3km 이내 후보를 찾는다
    # (라운드로빈 단계) - 기존 13곳 중 좌표가 전혀 없는 2곳(교동 쌈밥 골목,
    # Gyeongju Expo Grand Park - K2b에서 이미 알려진 한계)은 area 집계
    # (compute_area_targets)에는 그대로 들어가지만, 좌표가 없어 거리를 잴 수
    # 없으므로 이 라운드로빈 대상에서는 제외한다.
    main_places_by_area: dict[str, list[dict]] = {area: [] for area in area_slugs()}
    for place in main_places:
        area = place.get("area")
        if area in main_places_by_area and place.get("latitude") is not None and place.get("longitude") is not None:
            main_places_by_area[area].append(place)

    cache = load_detail_cache(DETAIL_CACHE_PATH)
    no_firstmenu_log: dict[str, dict] = {}
    partial = False
    selected: list[dict] = []
    try:
        for area in area_slugs():
            target_count = area_targets[area]["target_count"]
            picks = select_candidates_for_area(
                area, candidates_by_area.get(area, []), main_places_by_area.get(area, []),
                target_count, client, call_counter, cache, no_firstmenu_log,
            )
            selected.extend(picks)
    except QuotaExceeded:
        partial = True
    finally:
        save_detail_cache(cache, DETAIL_CACHE_PATH)

    stage2_api_call_count = call_counter[0] - stage1_api_call_count

    quality_excluded_flat = [item for items in quality_excluded.values() for item in items]
    all_excluded = coordinate_excluded + existing_duplicates + quality_excluded_flat

    selected_by_area: Counter = Counter(item.get("_area") for item in selected)
    selection_records = build_selection_records(selected)

    return {
        "city": CITY,
        "mode": "full",
        "generated": date.today().isoformat(),
        "area_targets": area_targets,
        "total_count": total_count,
        "duplicates_removed_by_contentid": duplicates_removed,
        "selection_records": selection_records,
        "excluded": all_excluded,
        "quality_filter_counts": {name: len(items) for name, items in quality_excluded.items()},
        "selected_by_area": dict(selected_by_area),
        "summary": {
            "coordinate_excluded_count": len(coordinate_excluded),
            "signgu_mismatch_count": signgu_mismatch_count,
            "existing_restaurant_duplicate_count": len(existing_duplicates),
            "new_candidate_count": len(new_candidates),
            "no_firstmenu_excluded_count": len(no_firstmenu_log),
            "selected_candidate_count": len(selected),
            "selected_by_area": dict(selected_by_area),
            "stage1_api_call_count": stage1_api_call_count,
            "stage2_api_call_count": stage2_api_call_count,
            "api_call_count_total": call_counter[0],
        },
        "partial_due_to_quota": partial,
    }


def _partition_existing_restaurant_duplicates(
    items: list[dict], existing_restaurants: list[dict]
) -> tuple[list[dict], list[dict]]:
    """경주는 기존 식당이 0곳일 것으로 예상되지만(모듈 docstring), 구조를
    busan/jeju와 맞추려고 호출은 그대로 둔다 - existing_restaurants가
    비어 있으면 이 함수는 항상 (items 그대로, []) 를 돌려준다."""
    from collect_restaurant_candidates_busan import partition_existing_restaurant_duplicates
    return partition_existing_restaurant_duplicates(items, existing_restaurants)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "경주 신규 확장 메인 장소 + 기존 장소를 기준으로 구역별 목표 수를 계산하고, "
            "TourAPI 음식점 후보를 자동 필터로만 선정해 local_only/reports/gyeongju_restaurant_expansion.json "
            "과 local_only/reports/에 결과를 쓴다(K5b, 2026.12.13 - TourAPI 수집 결과물은 더는 git에 "
            "커밋하지 않는다). destinations/gyeongju.json은 수정하지 않는다."
        )
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="목록 수집과 구역별 목표 요약까지만 하고 후보 선정·상세 조회·출력 파일 작성은 건너뜀",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH, help=f"선정 결과 JSON 저장 경로 (기본: {DEFAULT_OUT_PATH})")
    parser.add_argument("--raw-out", type=Path, default=DEFAULT_RAW_PATH, help=f"원자료 JSON 저장 경로 (기본: {DEFAULT_RAW_PATH})")
    parser.add_argument(
        "--report-out", type=Path, default=DEFAULT_REPORT_PATH, help=f"요약 보고 마크다운 저장 경로 (기본: {DEFAULT_REPORT_PATH})"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    api_key = load_tour_api_key_from_env_file()
    if not api_key:
        print("TOUR_API_KEY not found in .env - aborting without calling TourAPI.")
        return

    settings = Settings(tour_api_key=api_key)
    client = TourApiClient(settings)

    result = collect_restaurant_candidates(client, list_only=args.list_only)

    raw_out_path = args.raw_out if args.raw_out.is_absolute() else PROJECT_ROOT / args.raw_out
    raw_out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report_path = args.report_out if args.report_out.is_absolute() else PROJECT_ROOT / args.report_out
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_markdown_report(result), encoding="utf-8")

    print(f"\n=== {CITY} 식당 후보 수집 결과 ({result['mode']}) ===")
    print("구역별 목표:")
    for area, stats in result["area_targets"].items():
        print(f"  {area}: 활동 장소 {stats['activity_place_count']}곳, 목표 {stats['target_count']}곳")

    if result["mode"] == "list-only":
        print(f"\ntotalCount: {result.get('total_count')}")
        print(f"contentid 중복 제거: {result.get('duplicates_removed_by_contentid')}건")
        print(f"시군구 불일치 제외: {result.get('signgu_mismatch_count')}건")
        print(f"좌표 제외: {result.get('coordinate_excluded_count')}건")
        print(f"기존 식당 중복 제외: {result.get('existing_restaurant_duplicate_count')}건")
        print(f"신규 후보: {result.get('new_candidate_count')}건")
        print(f"자동 품질 필터(이름·분류 기반): {result.get('quality_filter_counts')}")
    else:
        summary = result["summary"]
        print(f"\n자동 품질 필터(이름·분류 기반): {result['quality_filter_counts']}")
        print(f"no_firstmenu 제외: {summary['no_firstmenu_excluded_count']}건")
        print(f"최종 선정: {summary['selected_candidate_count']}건 (구역별 {summary['selected_by_area']})")
        print(
            f"1단계 API 호출 {summary['stage1_api_call_count']}회, "
            f"2단계 API 호출 {summary['stage2_api_call_count']}회, "
            f"합계 {summary['api_call_count_total']}회"
        )

        out_path = args.out if args.out.is_absolute() else PROJECT_ROOT / args.out
        out_path.parent.mkdir(parents=True, exist_ok=True)
        selection_payload = {
            "city": CITY,
            "generated": result["generated"],
            "source": "scripts/collect_restaurant_candidates_gyeongju.py",
            "restaurants": result["selection_records"],
        }
        out_path.write_text(json.dumps(selection_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"선정 결과: {out_path}")

    if result.get("partial_due_to_quota"):
        print("\n!! TourAPI 요청 한도를 초과해 중단했습니다. 다시 실행하면 이어서 진행됩니다.")
    print(f"원자료: {raw_out_path}")
    print(f"요약 보고: {report_path}")


if __name__ == "__main__":
    main()
