"""도시 공통 식당 후보 수집·선정 도구(Gonny 공통 규칙 V3, 2026.12.17).

경주 전용 도구(collect_restaurant_candidates_gyeongju.py)의 "구역별 목표 수"
선정 방식을 --city로 어떤 도시든 받는 공통 도구로 합친다. 부산·제주 전용
도구(기존 식당까지의 거리로 "공백 장소"를 찾는 방식)는 식당이 이미 많은
도시에서 쓰는 다른 접근이라 이번에 합치지 않는다 - 셋 다 지우지 않고
파일 머리에 "공통 도구로 대체됨" 안내만 남긴다.

[선정 방식]
구역별 목표 = max(4, round(0.8 * 그 구역의 활동 장소 수)) (경주 도구와 동일
공식, MIN_AREA_TARGET=4·AREA_TARGET_RATIO=0.8). 여기서 그 구역 기존 식당
수를 뺀 **부족분만** 채운다(0 미만이면 0) - 경주처럼 기존 식당이 0곳인
도시에서는 부족분=목표라 결과가 그대로지만, 부산·제주처럼 식당이 이미
있는 도시에 이 도구를 쓸 때 기존 식당 수만큼 과잉 수집하지 않기 위한
일반화다.

구역 중심은 CityConfig.area_center_overrides가 있으면 그것, 없으면
compute_extreme_distance_threshold.compute_area_centers_for_city와 같은
규칙(구역당 활성 장소 3곳 이상의 좌표 평균, engine.run_engine과 동일).

[필터] 순서대로: 좌표 없음 제외 -> 기존 식당 중복 제외(300m + 이름 유사도
0.45, collect_restaurant_candidates_busan.partition_existing_restaurant_
duplicates 재사용) -> 같은 배치 안 중복 제외(같은 거리·유사도 기준, 이
도구가 새로 추가 - 먼저 온 후보만 남긴다) -> FD05 카페 분류 제외 -> 이름
필터(체인/프랜차이즈 -> 폐업류 -> 카페/바류, collect_restaurant_
candidates_jeju.apply_quality_name_filters 재사용) -> (선정 단계) 대표
메뉴(firstmenu) 없음 제외(하드 필터, 경주 도구와 동일).

[채움 순서] 구역 안 메인 장소(mvp_tier != alternate, 비식당) 3km 이내를
메인 장소 라운드로빈으로 먼저 채우고(coverage_round_robin), 모자라면
조회순(TourAPI arrange="P" 응답 순서)으로 채운다(popularity_order_fill) -
경주 도구의 select_candidates_for_area 그대로.

[--from-raw] 이 도구 자신이 --raw-out으로 저장한 후보 풀(좌표·중복·품질
필터까지 전부 통과한 전체 후보, "candidates" 키)과 상세 캐시로 TourAPI
호출 없이 다시 선정한다. 기존 경주 전용 도구가 이미 만들어 둔
local_only/reports/restaurant_candidates_gyeongju_raw.json은 이 스키마가
아니다 - 그 파일은 최종 선정 결과(selection_records)와 "걸러진" 후보
(excluded)만 남기고, 선정되지 않았지만 걸러지지도 않은 후보(이번 경주
실행에서 165개 중 71개만 선정되고 나머지 94개)는 애초에 저장하지 않아
이 플래그로 완전히 재구성할 수 없다 - 재현 비교 결과는 docs/
장소_확장_자동화_규칙_v1_20261204.md §27(V3)에 한계와 함께 남긴다.

네트워크 호출 없이 테스트 가능(FakeTourApiClient로 대체). destinations/
*.json 카탈로그는 전혀 수정하지 않는다(반영은 add_restaurants_from_
selection.py가 한다).

Usage:
    python scripts/collect_restaurant_candidates.py --city gyeongju --list-only
    python scripts/collect_restaurant_candidates.py --city gyeongju
    python scripts/collect_restaurant_candidates.py --city gyeongju --from-raw local_only/reports/gyeongju/restaurant_candidates_raw.json
"""
from __future__ import annotations

import argparse
import difflib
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
    fetch_type_candidates_for_signgu_codes,
    filter_by_coordinates,
    load_detail_cache,
    load_existing_places,
    load_tour_api_key_from_env_file,
    normalize_raw_item,
    save_detail_cache,
)
from collect_restaurant_candidates_busan import (  # noqa: E402
    CAFE_LCLS_SYSTM2,
    EXISTING_RESTAURANT_DEDUP_DISTANCE_KM,
    EXISTING_RESTAURANT_DEDUP_SIMILARITY_THRESHOLD,
    RESTAURANT_CONTENT_TYPE_ID,
    fetch_restaurant_detail,
    partition_existing_restaurant_duplicates,
)
from collect_restaurant_candidates_jeju import apply_quality_name_filters  # noqa: E402
from compute_extreme_distance_threshold import compute_area_centers_for_city  # noqa: E402
from place_expansion.city_config import get_city_config  # noqa: E402

# 구역 안에서 "메인 장소 근처"로 치는 반경(경주 도구와 동일, 요구사항에
# 명시된 값).
MAIN_PLACE_PROXIMITY_RADIUS_KM = 3.0
# 구역별 목표 수 하한(경주 도구와 동일).
MIN_AREA_TARGET = 4
# 목표 = max(MIN_AREA_TARGET, round(이 비율 * 그 구역 활동 장소 수)).
AREA_TARGET_RATIO = 0.8


def default_report_dir(city: str) -> Path:
    return PROJECT_ROOT / "local_only" / "reports" / city


def default_raw_path(city: str) -> Path:
    return default_report_dir(city) / "restaurant_candidates_raw.json"


def default_out_path(city: str) -> Path:
    return default_report_dir(city) / "restaurant_selection.json"


def default_report_path(city: str) -> Path:
    return default_report_dir(city) / "restaurant_selection_report.md"


def default_detail_cache_path(city: str) -> Path:
    return default_report_dir(city) / "restaurant_detail_cache.json"


def area_slugs(city: str) -> list[str]:
    """CityConfig.area_center_overrides가 있으면 그 slug 목록, 없으면
    compute_area_centers_for_city(구역당 활성 장소 3곳 이상의 좌표 평균)가
    낸 구역 목록 - 하드코딩하지 않는다."""
    city_config = get_city_config(city)
    if city_config.area_center_overrides:
        return [override.slug for override in city_config.area_center_overrides]
    return sorted(compute_area_centers_for_city(city).keys())


def load_main_places(city: str) -> list[dict]:
    """"메인 장소" = 카탈로그 전체에서 mvp_tier가 "alternate"가 아닌 활동
    장소 전부(is_active와 무관). 식당(activity_type에 "미식")은 제외한다
    (경주 도구와 동일)."""
    places = load_existing_places(city)
    return [
        p for p in places
        if p.get("mvp_tier") != ALTERNATE_TIER and "미식" not in (p.get("activity_type") or [])
    ]


def load_existing_restaurants(city: str) -> list[dict]:
    """activity_type에 "미식"이 있는 모든 장소(비활성 포함)."""
    return [place for place in load_existing_places(city) if "미식" in (place.get("activity_type") or [])]


def nearest_area_slug(city: str, latitude: float, longitude: float) -> str:
    centers = compute_area_centers_for_city(city)
    overrides = get_city_config(city).area_center_overrides
    if overrides:
        candidates = [(o.slug, o.latitude, o.longitude) for o in overrides]
    else:
        candidates = [(area, c.latitude, c.longitude) for area, c in centers.items()]
    best = min(candidates, key=lambda t: haversine_distance_km(latitude, longitude, t[1], t[2]))
    return best[0]


def compute_area_targets(city: str, main_places: list[dict], existing_restaurants: list[dict]) -> dict[str, dict]:
    """구역별 {활동_장소_수, 기존_식당_수, 목표_수, 부족분} - 부족분 =
    max(0, 목표 - 기존 식당 수)(요구사항 - 과잉 수집 방지)."""
    activity_counts: Counter = Counter(p.get("area") for p in main_places if p.get("area"))
    restaurant_counts: Counter = Counter(p.get("area") for p in existing_restaurants if p.get("area"))
    result = {}
    for area in area_slugs(city):
        activity_count = activity_counts.get(area, 0)
        existing_restaurant_count = restaurant_counts.get(area, 0)
        target = max(MIN_AREA_TARGET, round(AREA_TARGET_RATIO * activity_count))
        shortfall = max(0, target - existing_restaurant_count)
        result[area] = {
            "activity_place_count": activity_count,
            "existing_restaurant_count": existing_restaurant_count,
            "target_count": target,
            "shortfall": shortfall,
        }
    return result


def assign_candidates_to_areas(city: str, candidates: list[dict]) -> dict[str, list[dict]]:
    """각 후보를 가장 가까운 구역 중심으로 묶는다. 입력 순서를 그대로
    보존한다(조회순 유지, 재정렬하지 않음)."""
    by_area: dict[str, list[dict]] = {area: [] for area in area_slugs(city)}
    for candidate in candidates:
        area = nearest_area_slug(city, candidate["latitude"], candidate["longitude"])
        by_area[area].append(candidate)
    return by_area


def apply_cafe_classification_filter(candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    """카페 분류(lcls_systm2 == "FD05")인 후보를 선정 전에 제외한다 -
    부산·제주 식당 도구에 이미 있는 공통 규칙(경주 도구 K5a와 동일)."""
    survivors = [c for c in candidates if c.get("lcls_systm2") != CAFE_LCLS_SYSTM2]
    excluded = [c for c in candidates if c.get("lcls_systm2") == CAFE_LCLS_SYSTM2]
    return survivors, excluded


def find_within_batch_duplicate(candidate: dict, kept: list[dict]) -> dict | None:
    """같은 수집 배치 안에서 이미 살아남은 후보(kept)와 300m 이내 + 이름
    유사도 0.45 이상이면 중복으로 본다(기존 식당 중복 판정과 같은 기준,
    collect_restaurant_candidates_busan.EXISTING_RESTAURANT_DEDUP_*) - 같은
    물리적 식당이 TourAPI에 서로 다른 contentid로 중복 등록된 경우를
    걸러낸다(요구사항 2 - 이 공통 도구가 새로 추가)."""
    for existing in kept:
        distance_km = haversine_distance_km(
            candidate["latitude"], candidate["longitude"], existing["latitude"], existing["longitude"]
        )
        if distance_km > EXISTING_RESTAURANT_DEDUP_DISTANCE_KM:
            continue
        similarity = difflib.SequenceMatcher(None, candidate["title"], existing["title"]).ratio()
        if similarity >= EXISTING_RESTAURANT_DEDUP_SIMILARITY_THRESHOLD:
            return {
                "matched_title": existing["title"],
                "matched_contentid": existing.get("contentid"),
                "reason": f"이름 유사도 {round(similarity, 3)} + 거리 {round(distance_km * 1000)}m 이내",
            }
    return None


def partition_within_batch_duplicates(candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    """입력 순서상 먼저 온 후보만 남기고, 같은 배치 안에서 중복인 뒤의
    후보는 제외한다(find_within_batch_duplicate 기준)."""
    kept: list[dict] = []
    excluded: list[dict] = []
    for candidate in candidates:
        duplicate = find_within_batch_duplicate(candidate, kept)
        if duplicate is None:
            kept.append(candidate)
        else:
            excluded.append({**candidate, "exclude_reason": "within_batch_duplicate", "matched": duplicate})
    return kept, excluded


def _check_firstmenu(
    candidate: dict, client: TourApiClient, call_counter: list[int], cache: dict[str, dict],
    no_firstmenu_log: dict[str, dict],
) -> str | None:
    """firstmenu가 있으면 그 값을, 없으면 None을 돌려주고
    no_firstmenu_log에 기록한다(대표 메뉴 없음 하드 필터, 경주 도구와
    동일)."""
    detail_intro = fetch_restaurant_detail(client, candidate, call_counter, cache)
    firstmenu = (detail_intro or {}).get("firstmenu") or None
    if firstmenu is None:
        no_firstmenu_log[candidate["contentid"]] = candidate
    return firstmenu


_NO_MAIN_PLACE_IN_AREA = {"id": None, "name": "(그 구역에 메인 장소 없음)"}


def _nearest_main_place(candidate: dict, main_places: list[dict]) -> tuple[dict, float]:
    if not main_places:
        return _NO_MAIN_PLACE_IN_AREA, 0.0
    best = min(
        main_places,
        key=lambda m: haversine_distance_km(candidate["latitude"], candidate["longitude"], m["latitude"], m["longitude"]),
    )
    distance_km = haversine_distance_km(candidate["latitude"], candidate["longitude"], best["latitude"], best["longitude"])
    return best, distance_km


def _build_selection(candidate: dict, main_place: dict, distance_km: float, firstmenu: str | None, notes: list[str]) -> dict:
    return {
        **candidate,
        "firstmenu": firstmenu,
        "fills_gap_place": main_place["name"],
        "fills_gap_place_id": main_place["id"],
        "dist_to_nearest_existing_restaurant_gap_km": round(distance_km, 3),
        "evidence_source": " + ".join(notes),
    }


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
    """(a) 메인 장소 라운드로빈으로 3km 이내 후보를 커버리지 넓게 우선
    선정하고, (b) 목표에 못 미치면 남은 후보를 조회순(입력 순서 그대로)
    으로 채운다 - 경주 도구의 select_candidates_for_area와 동일. 둘 다
    firstmenu가 없으면 선택하지 않는다(하드 필터)."""
    claimed_ids: set[str] = set()
    selected: list[dict] = []
    ordered_mains = sorted(main_places_in_area, key=lambda p: p["id"])

    progressed = True
    while progressed and len(selected) < target_count and ordered_mains:
        progressed = False
        for main_place in ordered_mains:
            if len(selected) >= target_count:
                break
            in_range = sorted(
                (
                    (haversine_distance_km(main_place["latitude"], main_place["longitude"], c["latitude"], c["longitude"]), c)
                    for c in area_candidates
                    if c["contentid"] not in claimed_ids
                ),
                key=lambda pair: pair[0],
            )
            in_range = [(d, c) for d, c in in_range if d <= MAIN_PLACE_PROXIMITY_RADIUS_KM]
            for distance_km, candidate in in_range:
                claimed_ids.add(candidate["contentid"])
                firstmenu = _check_firstmenu(candidate, client, call_counter, cache, no_firstmenu_log)
                if firstmenu is None:
                    claimed_ids.discard(candidate["contentid"])
                    continue
                selected.append(_build_selection(candidate, main_place, distance_km, firstmenu, ["coverage_round_robin"]))
                progressed = True
                break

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
            selected.append(_build_selection(candidate, nearest_main, nearest_distance_km, firstmenu, ["popularity_order_fill"]))

    return selected


def build_selection_records(selected: list[dict]) -> list[dict]:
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


def load_raw_candidates(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    candidates = data.get("candidates")
    if not isinstance(candidates, list):
        raise SystemExit(f"[collect_restaurant_candidates] 'candidates' 배열이 없습니다: {path}")
    return candidates


def collect_restaurant_candidates(
    client: TourApiClient | None,
    city: str,
    *,
    list_only: bool = False,
    from_raw_candidates: list[dict] | None = None,
    detail_cache_path: Path | None = None,
    ignore_existing_restaurants: bool = False,
) -> dict:
    """전체 오케스트레이션. from_raw_candidates가 주어지면(--from-raw)
    1단계(목록 수집·필터)를 건너뛰고 그 후보 풀로 바로 2단계(선정)부터
    한다 - client는 그 경우 상세 캐시 미스가 없는 한 호출되지 않는다.
    QuotaExceeded는 지금까지 모은 결과로 partial_due_to_quota=True를
    세팅해 돌려준다(예외를 밖으로 올리지 않음).

    ignore_existing_restaurants=True면(--ignore-existing-restaurants)
    구역 목표의 부족분 계산과 기존 식당 중복 제외 둘 다에서 기존 식당을
    0곳으로 친다 - 테스트/재현 전용(예: 과거 경주 실행처럼 기존 식당이
    0곳이던 시점의 선정을 다시 재현해 보는 용도). 운영 수집에는 쓰지
    않는다."""
    call_counter = [0]
    city_config = get_city_config(city)
    main_places = load_main_places(city)
    existing_restaurants = [] if ignore_existing_restaurants else load_existing_restaurants(city)
    area_targets = compute_area_targets(city, main_places, existing_restaurants)
    # 전주 J1 사후 수정 - 기존 레거시 메인 장소(좌표 없음, 예: destinations/
    # jeonju.json의 14곳)가 있어 load_main_places()는 비어 있지 않아도
    # compute_area_centers_for_city가 구역 중심을 하나도 못 내는 도시가
    # 있다(area_center_overrides도 없고, 기존 장소에 좌표도 없는 경우).
    # 이럴 때 list_only=False로 들어오면 assign_candidates_to_areas가
    # 빈 구역 목록으로 min()을 호출해 터진다 - 호출자의 list_only 값과
    # 무관하게 area_slugs(city)가 비어 있으면 list-only로 강제 전환한다.
    has_resolvable_areas = bool(area_slugs(city))
    effective_list_only = list_only or not has_resolvable_areas

    if from_raw_candidates is not None:
        quality_survivors = from_raw_candidates
        stage1_summary = {"from_raw": True, "candidate_count": len(quality_survivors)}
    else:
        ldong_regn_cd = TOUR_API_LDONG_REGN_CD_BY_CITY[city]
        signgu_codes = city_config.signgu_codes
        try:
            raw_items, total_count, duplicates_removed, _per_code_collected = fetch_type_candidates_for_signgu_codes(
                client, ldong_regn_cd, RESTAURANT_CONTENT_TYPE_ID, call_counter, signgu_codes=signgu_codes,
            )
        except QuotaExceeded:
            return {
                "city": city,
                "mode": "list-only" if effective_list_only else "full",
                "generated": date.today().isoformat(),
                "area_targets": area_targets,
                "partial_due_to_quota": True,
                "api_call_count_total": call_counter[0],
            }

        normalized = [normalize_raw_item(raw, RESTAURANT_CONTENT_TYPE_ID, city=city) for raw in raw_items]
        kept, coordinate_excluded = filter_by_coordinates(normalized, city=city)
        for item in coordinate_excluded:
            item["exclude_reason"] = item.get("exclude_reason") or "좌표 없음 또는 범위 밖"

        new_candidates, existing_duplicates = partition_existing_restaurant_duplicates(kept, existing_restaurants)
        non_dup_candidates, within_batch_duplicates = partition_within_batch_duplicates(new_candidates)
        non_cafe_candidates, cafe_classification_excluded = apply_cafe_classification_filter(non_dup_candidates)
        quality_survivors, quality_excluded = apply_quality_name_filters(non_cafe_candidates)
        quality_excluded["cafe_classification"] = cafe_classification_excluded
        quality_excluded["within_batch_duplicate"] = within_batch_duplicates

        stage1_summary = {
            "from_raw": False,
            "total_count": total_count,
            "duplicates_removed_by_contentid": duplicates_removed,
            "coordinate_excluded_count": len(coordinate_excluded),
            "existing_restaurant_duplicate_count": len(existing_duplicates),
            "new_candidate_count": len(new_candidates),
            "quality_filter_counts": {name: len(items) for name, items in quality_excluded.items()},
        }
        all_excluded_stage1 = coordinate_excluded + existing_duplicates + [
            item for items in quality_excluded.values() for item in items
        ]
        stage1_summary["_excluded"] = all_excluded_stage1

    stage1_api_call_count = call_counter[0]

    if effective_list_only:
        result = {
            "city": city,
            "mode": "list-only",
            "generated": date.today().isoformat(),
            "area_targets": area_targets,
            **{k: v for k, v in stage1_summary.items() if not k.startswith("_")},
            "quality_candidate_count": len(quality_survivors),
            "api_call_count_total": stage1_api_call_count,
            "partial_due_to_quota": False,
            # 전주 J1 요구사항 4 - list-only여도 원자료 저장을 기본으로
            # 한다(collect_city.py의 식당 단계가 엔진 미실행 도시에서
            # list-only로 낮아질 때도 1회차에서 원자료를 받아 두기 위함).
            # 밑줄 접두는 build_markdown_report의 list-only 요약에서
            # 빠진다(값이 큰 목록이라 사람이 읽는 보고서엔 안 맞는다).
            "_candidates": quality_survivors,
        }
        if not has_resolvable_areas:
            # 호출자가 list_only=False를 줬어도 구역 중심을 계산할 방법이
            # 없어 강제로 낮춘 경우를 구분한다(메시지 안내용).
            result["no_area_resolution"] = True
        return result

    candidates_by_area = assign_candidates_to_areas(city, quality_survivors)
    for area, area_candidates in candidates_by_area.items():
        for c in area_candidates:
            c["_area"] = area

    main_places_by_area: dict[str, list[dict]] = {area: [] for area in area_slugs(city)}
    for place in main_places:
        area = place.get("area")
        if area in main_places_by_area and place.get("latitude") is not None and place.get("longitude") is not None:
            main_places_by_area[area].append(place)

    cache_path = detail_cache_path if detail_cache_path is not None else default_detail_cache_path(city)
    cache = load_detail_cache(cache_path)
    no_firstmenu_log: dict[str, dict] = {}
    partial = False
    selected: list[dict] = []
    try:
        for area in area_slugs(city):
            target_count = area_targets[area]["shortfall"]
            picks = select_candidates_for_area(
                area, candidates_by_area.get(area, []), main_places_by_area.get(area, []),
                target_count, client, call_counter, cache, no_firstmenu_log,
            )
            selected.extend(picks)
    except QuotaExceeded:
        partial = True
    finally:
        save_detail_cache(cache, cache_path)

    stage2_api_call_count = call_counter[0] - stage1_api_call_count

    selected_by_area: Counter = Counter(item.get("_area") for item in selected)
    selection_records = build_selection_records(selected)

    result = {
        "city": city,
        "mode": "full",
        "generated": date.today().isoformat(),
        "area_targets": area_targets,
        "candidates": quality_survivors,
        "selection_records": selection_records,
        "selected_by_area": dict(selected_by_area),
        "summary": {
            **{k: v for k, v in stage1_summary.items() if not k.startswith("_")},
            "no_firstmenu_excluded_count": len(no_firstmenu_log),
            "selected_candidate_count": len(selected),
            "selected_by_area": dict(selected_by_area),
            "stage1_api_call_count": stage1_api_call_count,
            "stage2_api_call_count": stage2_api_call_count,
            "api_call_count_total": call_counter[0],
        },
        "partial_due_to_quota": partial,
    }
    if not from_raw_candidates:
        result["excluded"] = stage1_summary["_excluded"]
    return result


def build_markdown_report(result: dict) -> str:
    city = result["city"]
    lines = [f"# {city} 식당 후보 선정 결과 ({result['mode']})", ""]
    lines.append(f"생성일: {result.get('generated')}")
    lines.append("")
    lines.append("## 구역별 목표·기존 식당·부족분")
    lines.append("")
    lines.append("| 구역 | 활동 장소 수 | 기존 식당 수 | 목표 수 | 부족분 | 선정 수 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for area, stats in result["area_targets"].items():
        selected_count = result.get("selected_by_area", {}).get(area, 0)
        lines.append(
            f"| {area} | {stats['activity_place_count']} | {stats['existing_restaurant_count']} | "
            f"{stats['target_count']} | {stats['shortfall']} | {selected_count} |"
        )
    lines.append("")

    if result["mode"] == "list-only":
        lines.append("## list-only 모드 - 후보 선정 전 탐색 요약")
        lines.append("")
        for key, value in result.items():
            if key in ("city", "mode", "generated", "area_targets") or key.startswith("_"):
                continue
            lines.append(f"- {key}: {value}")
        return "\n".join(lines) + "\n"

    summary = result["summary"]
    lines.append("## 선정 결과")
    lines.append("")
    lines.append(f"- 후보 풀(필터 통과): {len(result['candidates'])}건")
    lines.append(f"- no_firstmenu(선정 단계 하드 필터): {summary['no_firstmenu_excluded_count']}건 제외")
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


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "도시 공통 식당 후보 수집·선정 도구 - 구역별 목표(활동 장소 수 기준)에서 기존 식당 수를 뺀 "
            "부족분만 TourAPI 음식점 후보로 채운다. destinations/*.json 카탈로그는 수정하지 않는다."
        )
    )
    parser.add_argument("--city", required=True, help="대상 도시(place_expansion.city_config.CITY_CONFIGS에 설정이 있어야 함)")
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="목록 수집과 구역별 목표 요약까지만 하고 후보 선정·상세 조회·출력 파일 작성은 건너뜀",
    )
    parser.add_argument(
        "--from-raw",
        type=Path,
        default=None,
        help="이 도구가 --raw-out으로 저장한 후보 풀 JSON 경로 - 주어지면 TourAPI 목록 수집 없이 그 후보로 다시 선정한다",
    )
    parser.add_argument(
        "--ignore-existing-restaurants",
        action="store_true",
        help="구역 부족분 계산·기존 식당 중복 제외에서 기존 식당을 0곳으로 친다 (테스트/재현 전용, 운영 수집에는 쓰지 않음)",
    )
    parser.add_argument("--out", type=Path, default=None, help="선정 결과 JSON 저장 경로 (기본: local_only/reports/<city>/restaurant_selection.json)")
    parser.add_argument("--raw-out", type=Path, default=None, help="후보 풀 JSON 저장 경로 (기본: local_only/reports/<city>/restaurant_candidates_raw.json)")
    parser.add_argument("--report-out", type=Path, default=None, help="요약 보고 마크다운 저장 경로 (기본: local_only/reports/<city>/restaurant_selection_report.md)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    city = args.city

    from_raw_candidates = load_raw_candidates(args.from_raw) if args.from_raw else None

    api_key = load_tour_api_key_from_env_file()
    if not api_key and from_raw_candidates is None:
        print("TOUR_API_KEY not found in .env - aborting without calling TourAPI.")
        return
    # --from-raw면 상세 캐시 적중만으로 끝날 수 있어 키가 없어도 일단
    # 진행한다 - 캐시 미스가 실제로 나면 그때 호출 실패로 알 수 있다.
    client = TourApiClient(Settings(tour_api_key=api_key)) if api_key else None

    result = collect_restaurant_candidates(
        client, city, list_only=args.list_only, from_raw_candidates=from_raw_candidates,
        ignore_existing_restaurants=args.ignore_existing_restaurants,
    )

    report_dir = default_report_dir(city)
    report_dir.mkdir(parents=True, exist_ok=True)

    # 전주 J1 요구사항 4 - list-only("_candidates")든 full 모드("candidates")든
    # --from-raw가 아닌 한 원자료를 기본 경로에 저장한다(이전에는 list-only일
    # 때 저장하지 않았다 - 엔진 미실행 도시의 1회차 수집에서 원자료가 전혀
    # 안 남는 문제가 있었다).
    raw_candidates = result.get("candidates", result.get("_candidates"))
    if raw_candidates is not None and not from_raw_candidates:
        raw_out_path = args.raw_out if args.raw_out is not None else default_raw_path(city)
        raw_out_path = raw_out_path if raw_out_path.is_absolute() else PROJECT_ROOT / raw_out_path
        raw_out_path.parent.mkdir(parents=True, exist_ok=True)
        raw_payload = {"city": city, "generated": result["generated"], "candidates": raw_candidates}
        raw_out_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"후보 풀(원자료): {raw_out_path}")

    report_path = args.report_out if args.report_out is not None else default_report_path(city)
    report_path = report_path if report_path.is_absolute() else PROJECT_ROOT / report_path
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_markdown_report(result), encoding="utf-8")

    print(f"\n=== {city} 식당 후보 수집 결과 ({result['mode']}) ===")
    print("구역별 목표(부족분):")
    for area, stats in result["area_targets"].items():
        print(
            f"  {area}: 활동 장소 {stats['activity_place_count']}곳, 기존 식당 {stats['existing_restaurant_count']}곳, "
            f"목표 {stats['target_count']}곳, 부족분 {stats['shortfall']}곳"
        )

    if result["mode"] == "list-only":
        print(f"\n후보 풀(필터 통과): {result.get('quality_candidate_count')}건")
    else:
        summary = result["summary"]
        print(f"\n후보 풀(필터 통과): {len(result['candidates'])}건")
        print(f"no_firstmenu 제외: {summary['no_firstmenu_excluded_count']}건")
        print(f"최종 선정: {summary['selected_candidate_count']}건 (구역별 {summary['selected_by_area']})")
        print(f"API 호출 합계: {summary['api_call_count_total']}회")

        out_path = args.out if args.out is not None else default_out_path(city)
        out_path = out_path if out_path.is_absolute() else PROJECT_ROOT / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        selection_payload = {
            "city": city,
            "generated": result["generated"],
            "source": "scripts/collect_restaurant_candidates.py",
            "restaurants": result["selection_records"],
        }
        out_path.write_text(json.dumps(selection_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"선정 결과: {out_path}")

    if result.get("partial_due_to_quota"):
        print("\n!! TourAPI 요청 한도를 초과해 중단했습니다. 다시 실행하면 이어서 진행됩니다.")
    print(f"요약 보고: {report_path}")


if __name__ == "__main__":
    main()
