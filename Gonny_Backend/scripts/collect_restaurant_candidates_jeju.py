"""공통 도구로 대체됨(Gonny 공통 규칙 V3, 2026.12.17) - 새 도시의 식당
수집에는 scripts/collect_restaurant_candidates.py --city <city>를 쓴다.
이 파일은 삭제하지 않고 과거 제주 작업 기록으로 남겨둔다. 아래는 이
파일 자체의 원래 설명이다.

제주 신규 확장 후보(scripts/data/jeju_expansion_places.json의 메인 60곳,
#199/J4로 비활성 반영됨)와 기존 활성 비식당 장소를 대상으로 식당 공백을
분석하고, TourAPI 음식점(contentTypeId=39) 후보를 자동 필터만으로 선정한다
(R1). 사람이 평점을 채우는 shortlist CSV 단계는 없다 - 평점 대신 firstmenu
유무·체인/프랜차이즈·폐업류 이름·카페/바류 이름·좌표 유무라는 5개 자동
품질 필터로 대신한다. destinations/jeju.json은 전혀 수정하지 않는다(별도
스크립트 add_restaurants_from_selection_jeju.py가 이 결과를 읽어 반영한다).

collect_place_candidates.py의 공통 부분(TourApiClient, lDongRegnCd 기반
수집, 좌표 필터, 상세 캐시)과 collect_restaurant_candidates_busan.py의
제네릭 저수준 함수(_candidates_within_radius, _build_selection,
fetch_restaurant_detail, find_existing_restaurant_duplicate,
partition_existing_restaurant_duplicates, nearest_existing_restaurant_
distance_km, build_gap_summary)는 그대로 import해서 재사용한다 -
collect_restaurant_candidates_busan.py 자체는 한 글자도 바꾸지 않았다.

부산 스크립트의 analyze_gap_places/_pick_one_candidate/select_candidates_
for_gap_places는 TARGET_AREAS·GAP_DISTANCE_KM_THRESHOLD·CANDIDATE_SEARCH_
RADIUS_KM 등을 모듈 전역으로 읽어 제주 전용 상수로 바로 재사용할 수 없다
(부산 자체 테스트가 그 전역 읽기 동작에 의존하고 있어 부산 쪽을
매개변수화하는 것도 더 큰 변경이 된다) - 그래서 이 파일에 제주 전용
버전을 새로 둔다. 다른 점 두 가지:
  1) firstmenu가 하드 필터다(요구사항) - 부산의 _pick_best_from_pool은
     firstmenu 없어도 "그중 가장 가까운" 후보를 돌려주지만, 여기서는
     풀(DETAIL_POOL_SIZE_PER_GAP_PLACE) 안에 firstmenu 있는 후보가 하나도
     없으면 그 반경에서는 뽑지 않는다(_pick_best_from_pool_requiring_
     firstmenu).
  2) 카페 대체(cafe fallback)가 없다 - 요구사항에 "메인 1단계에서 카페로
     대체" 같은 언급이 없어, 반경 안에 FD05 아닌 후보가 하나도 없으면 그냥
     다음(더 넓은) 반경을 시도한다.

체인/프랜차이즈 판정: collect_place_candidates.py의 LCLS_SYSTM2_FLAG_RULES
(brand_store)는 contentTypeId=38(쇼핑)에만 걸리는 규칙이라 음식점(39)에는
한 번도 매치되지 않는다(코드로 확인됨) - "그 패턴 재사용"을 문자 그대로
적용하면 아무것도 걸러지지 않는 공백 규칙이 된다. 이 저장소 어디에도
음식점용 체인/프랜차이즈 키워드 목록이 없어, 전국 체인으로 널리 알려진
이름을 모은 새 목록(CHAIN_FRANCHISE_NAME_KEYWORDS)을 만들어 썼다 - 이
판단은 사용자 확인 없이 진행한 것이므로 결과 보고서에 그대로 남긴다.

네트워크 호출 없이 테스트 가능(FakeTourApiClient로 모든 네트워크 경계를
대체). 이 스크립트 자체는 실제로 실행하지 않았다(이번 작업 범위는 코드·
테스트까지).

Usage:
    python scripts/collect_restaurant_candidates_jeju.py --help
    python scripts/collect_restaurant_candidates_jeju.py --list-only
    python scripts/collect_restaurant_candidates_jeju.py
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from statistics import median

sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.core.settings import Settings  # noqa: E402
from app.domains.destination_catalog.schemas import ALTERNATE_TIER  # noqa: E402
from app.domains.rule_planner.services.policies.city.jeju_zones import nearest_zone  # noqa: E402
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
    save_detail_cache,
)
from collect_restaurant_candidates_busan import (  # noqa: E402
    CAFE_LCLS_SYSTM2,
    DETAIL_POOL_SIZE_PER_GAP_PLACE,
    EXISTING_RESTAURANT_DEDUP_DISTANCE_KM,
    EXISTING_RESTAURANT_DEDUP_SIMILARITY_THRESHOLD,
    RADIUS_EXPANDED_EVIDENCE_NOTE,
    RESTAURANT_CONTENT_TYPE_ID,
    _build_selection,
    _candidates_within_radius,
    build_gap_summary,
    fetch_restaurant_detail,
    nearest_existing_restaurant_distance_km,
    partition_existing_restaurant_duplicates,
)

CITY = "jeju"
DEFAULT_OUT_PATH = PROJECT_ROOT / "scripts" / "data" / "jeju_restaurant_expansion.json"
DEFAULT_RAW_PATH = PROJECT_ROOT / "local_only" / "reports" / "restaurant_candidates_jeju_raw.json"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "local_only" / "reports" / "restaurant_selection_jeju_report.md"
DETAIL_CACHE_PATH = PROJECT_ROOT / "local_only" / "reports" / "restaurant_detail_cache_jeju.json"
EXPANSION_MAINS_PATH = PROJECT_ROOT / "scripts" / "data" / "jeju_expansion_places.json"

# 식당 공백 판정 대상 구역 - 제주 카탈로그의 기존 4분류(area) 그대로 쓴다
# (jeju_zones.py의 8구역은 area_suggestion 표시용으로만 쓴다).
TARGET_AREAS = ["east-jeju", "seogwipo-west", "seongsan", "west-jeju"]
GAP_DISTANCE_KM_THRESHOLD = 5.0

# 공백 장소 하나당 찾는 후보 반경 - 제주는 부산보다 장소 밀도가 낮고
# 공백 기준(5km)도 더 넉넉해, 부산(2km->4km)의 1.5배인 3km->6km로 둔다
# (요구사항에 명시된 값).
CANDIDATE_SEARCH_RADIUS_KM = 3.0
EXPANDED_CANDIDATE_SEARCH_RADIUS_KM = 6.0

# 구역별 최종 후보 수 한도(요구사항에 명시된 값) - 넘으면 처리 순서(1단계
# 메인 1픽 -> 2단계 메인 2픽 -> 3단계 대안 1픽)의 뒤쪽부터 잘린다.
AREA_CANDIDATE_LIMITS: dict[str, int] = {
    "west-jeju": 16,
    "seongsan": 10,
    "east-jeju": 8,
    "seogwipo-west": 8,
}

CLOSED_BUSINESS_NAME_KEYWORDS = ["폐업", "휴업", "임시휴무", "휴점", "영업종료"]
CAFE_BAR_NAME_KEYWORDS_KO = ["카페", "커피", "베이커리", "디저트", "펍"]
CAFE_BAR_NAME_KEYWORDS_EN_LOWER = ["bar"]

# 이 저장소에 음식점용 체인/프랜차이즈 키워드 목록이 없어 새로 만든 목록
# (모듈 docstring 참고) - 전국적으로 잘 알려진 체인만 담아, 이름이 우연히
# 겹치는 제주 현지 식당을 잘못 거를 위험을 줄였다.
CHAIN_FRANCHISE_NAME_KEYWORDS = [
    "스타벅스", "투썸플레이스", "이디야", "메가MGC커피", "컴포즈커피",
    "빽다방", "커피빈", "할리스", "파스쿠찌", "공차",
    "맘스터치", "롯데리아", "맥도날드", "버거킹", "KFC", "서브웨이",
    "도미노피자", "피자헛", "미스터피자", "파파존스",
    "교촌치킨", "bhc", "굽네치킨", "BBQ", "네네치킨", "처갓집",
    "파리바게뜨", "뚜레쥬르", "배스킨라빈스", "던킨",
    "김밥천국", "본죽", "설빙",
]


def load_jeju_existing_restaurants() -> list[dict]:
    """activity_type에 "미식"이 있는 모든 장소(비활성 포함) - 부산
    load_existing_busan_restaurants와 같은 기준. destinations/jeju.json은
    읽기만 한다."""
    return [place for place in load_existing_places(CITY) if "미식" in (place.get("activity_type") or [])]


def load_jeju_active_non_restaurant_places() -> list[dict]:
    return [
        place
        for place in load_existing_places(CITY)
        if place.get("is_active") and "미식" not in (place.get("activity_type") or [])
    ]


def load_expansion_mains() -> list[dict]:
    """scripts/data/jeju_expansion_places.json의 메인 60곳(비활성, is_active
    는 아직 false)."""
    data = json.loads(EXPANSION_MAINS_PATH.read_text(encoding="utf-8"))
    return data["mains"]


def load_gap_target_places() -> list[dict]:
    """공백 분석 대상: (a) 활성 비식당 장소 전부 (b) 신규 메인 60곳."""
    targets: list[dict] = []
    for place in load_jeju_active_non_restaurant_places():
        targets.append(
            {
                "id": place["id"],
                "name": place["name"],
                "area": place.get("area"),
                "latitude": place.get("latitude"),
                "longitude": place.get("longitude"),
                "mvp_tier": place.get("mvp_tier"),
                "is_new_main": False,
            }
        )
    for place in load_expansion_mains():
        targets.append(
            {
                "id": place["id"],
                "name": place["name"],
                "area": place.get("area"),
                "latitude": place.get("latitude"),
                "longitude": place.get("longitude"),
                "mvp_tier": place.get("mvp_tier"),
                "is_new_main": True,
            }
        )
    return targets


def analyze_gap_places(target_places: list[dict], existing_restaurants: list[dict]) -> dict:
    """구역별 {장소 수, 공백 장소 목록(거리 포함), 거리 중앙값/최댓값,
    신규 메인 공백 수} - 공백 장소 = 가장 가까운 기존 식당까지 거리가
    GAP_DISTANCE_KM_THRESHOLD(5km)보다 먼 장소."""
    by_area: dict[str, dict] = {area: {"places": [], "gap_places": []} for area in TARGET_AREAS}
    for place in target_places:
        area = place.get("area")
        if area not in by_area:
            continue
        distance_km = nearest_existing_restaurant_distance_km(place, existing_restaurants)
        by_area[area]["places"].append({"id": place["id"], "name": place["name"], "distance_km": distance_km})
        if distance_km is not None and distance_km > GAP_DISTANCE_KM_THRESHOLD:
            by_area[area]["gap_places"].append(
                {
                    "id": place["id"],
                    "name": place["name"],
                    "area": area,
                    "latitude": place.get("latitude"),
                    "longitude": place.get("longitude"),
                    "gap_distance_km": distance_km,
                    "mvp_tier": place.get("mvp_tier"),
                    "is_new_main": place.get("is_new_main", False),
                }
            )
    return by_area


def build_new_main_gap_summary(gap_analysis: dict) -> dict:
    """구역별 신규 메인 공백 수(요구사항 - "신규 메인 중 공백 수")."""
    return {
        area: sum(1 for gp in data["gap_places"] if gp.get("is_new_main"))
        for area, data in gap_analysis.items()
    }


def is_closed_business_name(title: str) -> bool:
    return any(keyword in title for keyword in CLOSED_BUSINESS_NAME_KEYWORDS)


def is_cafe_bar_type_name(title: str) -> bool:
    if any(keyword in title for keyword in CAFE_BAR_NAME_KEYWORDS_KO):
        return True
    lowered = title.lower()
    return any(keyword in lowered for keyword in CAFE_BAR_NAME_KEYWORDS_EN_LOWER)


def is_chain_franchise_name(title: str) -> bool:
    return any(keyword in title for keyword in CHAIN_FRANCHISE_NAME_KEYWORDS)


def apply_quality_name_filters(candidates: list[dict]) -> tuple[list[dict], dict[str, list[dict]]]:
    """이름 기반 자동 품질 필터 3개를 순서대로 적용한다(체인/프랜차이즈 ->
    폐업류 -> 카페/바류) - 한 후보는 처음 걸린 사유 하나만 갖는다. 좌표
    없음은 이미 filter_by_coordinates에서, firstmenu 없음은 선정 단계에서
    각각 걸러진다(이 함수의 책임 밖)."""
    survivors: list[dict] = []
    excluded: dict[str, list[dict]] = {
        "chain_franchise": [],
        "closed_business": [],
        "cafe_bar_type_name": [],
    }
    for item in candidates:
        title = item["title"]
        if is_chain_franchise_name(title):
            excluded["chain_franchise"].append(item)
            continue
        if is_closed_business_name(title):
            excluded["closed_business"].append(item)
            continue
        if is_cafe_bar_type_name(title):
            excluded["cafe_bar_type_name"].append(item)
            continue
        survivors.append(item)
    return survivors, excluded


def _pick_best_from_pool_requiring_firstmenu(
    pool: list[tuple[float, dict]],
    claimed_content_ids: set[str],
    client: TourApiClient,
    call_counter: list[int],
    cache: dict[str, dict],
    no_firstmenu_log: dict[str, dict],
) -> tuple[float, dict, str] | None:
    """firstmenu 없는 후보는 선택하지 않는다(요구사항 - 자동 품질 필터,
    평점 수작업 없이 firstmenu 유무로 실제 식사 가능성을 가른다). 부산의
    _pick_best_from_pool(없어도 그중 가장 가까운 후보를 선택)과 다른 점."""
    enriched = []
    for distance_km, candidate in pool:
        content_id = candidate["contentid"]
        claimed_content_ids.add(content_id)
        detail_intro = fetch_restaurant_detail(client, candidate, call_counter, cache)
        firstmenu = (detail_intro or {}).get("firstmenu") or None
        enriched.append((distance_km, candidate, firstmenu))

    with_firstmenu = [row for row in enriched if row[2] is not None]
    if not with_firstmenu:
        for _distance_km, candidate, _firstmenu in enriched:
            claimed_content_ids.discard(candidate["contentid"])
            no_firstmenu_log[candidate["contentid"]] = candidate
        return None

    with_firstmenu.sort(key=lambda row: row[0])
    best = with_firstmenu[0]
    for distance_km, candidate, firstmenu in enriched:
        if candidate["contentid"] == best[1]["contentid"]:
            continue
        claimed_content_ids.discard(candidate["contentid"])
        if firstmenu is None:
            no_firstmenu_log[candidate["contentid"]] = candidate
    return best


def _pick_one_candidate(
    gap_place: dict,
    geocoded_candidates: list[dict],
    claimed_content_ids: set[str],
    client: TourApiClient,
    call_counter: list[int],
    cache: dict[str, dict],
    no_firstmenu_log: dict[str, dict],
    *,
    allow_radius_expansion: bool,
) -> dict | None:
    """공백 장소 하나에 대해 이번 단계의 픽 1곳을 고른다(없으면 None).
    카페(FD05)는 대체 없이 그냥 제외한다 - 반경 안에 FD05 아닌 후보가
    하나도 없으면 다음(더 넓은) 반경을 시도한다(부산과 달리 카페 대체
    없음 - 모듈 docstring 참고)."""
    if gap_place["latitude"] is None or gap_place["longitude"] is None:
        return None

    radii = [CANDIDATE_SEARCH_RADIUS_KM]
    if allow_radius_expansion:
        radii.append(EXPANDED_CANDIDATE_SEARCH_RADIUS_KM)

    for radius_index, radius_km in enumerate(radii):
        in_range = _candidates_within_radius(gap_place, geocoded_candidates, claimed_content_ids, radius_km)
        if not in_range:
            continue

        non_cafe = [pair for pair in in_range if pair[1].get("lcls_systm2") != CAFE_LCLS_SYSTM2]
        if not non_cafe:
            continue

        notes = [RADIUS_EXPANDED_EVIDENCE_NOTE] if radius_index > 0 else []
        pool = non_cafe[:DETAIL_POOL_SIZE_PER_GAP_PLACE]
        best = _pick_best_from_pool_requiring_firstmenu(pool, claimed_content_ids, client, call_counter, cache, no_firstmenu_log)
        if best is None:
            continue

        distance_km, candidate, firstmenu = best
        return _build_selection(candidate, gap_place, distance_km, firstmenu, notes)
    return None


def _build_main_place_coverage(main_gap_places: list[dict], selected: list[dict]) -> dict:
    selected_place_ids = {item["fills_gap_place_id"] for item in selected}
    coverage: dict[str, dict] = {
        area: {"main_gap_place_count": 0, "received_candidate_count": 0, "missing_main_place_names": []}
        for area in TARGET_AREAS
    }
    for gap_place in main_gap_places:
        area_coverage = coverage[gap_place["area"]]
        area_coverage["main_gap_place_count"] += 1
        if gap_place["id"] in selected_place_ids:
            area_coverage["received_candidate_count"] += 1
        else:
            area_coverage["missing_main_place_names"].append(gap_place["name"])
    return coverage


def select_candidates_for_gap_places(
    client: TourApiClient,
    gap_analysis: dict,
    new_candidates: list[dict],
    call_counter: list[int],
    cache: dict[str, dict],
) -> tuple[list[dict], list[dict], dict, dict[str, dict]]:
    """부산과 같은 3단계 방식(요구사항) - 1단계: 메인 공백 장소 각각 1곳씩
    (반경 확장 허용), 2단계: 메인 공백 장소 각각 두 번째 1곳씩(반경 고정),
    3단계: 대안 공백 장소 각각 1곳씩(반경 고정). 같은 단계 안에서는
    gap_distance_km 내림차순. 구역별 한도는 이 순서 그대로 앞에서부터
    남기므로, 한도를 넘으면 3단계 -> 2단계 -> 1단계 순으로 잘린다.

    Returns (selected, excluded, main_place_coverage, no_firstmenu_log)."""
    all_gap_places = [
        {**gap_place, "area": area} for area, data in gap_analysis.items() for gap_place in data["gap_places"]
    ]
    main_gap_places = sorted(
        (gp for gp in all_gap_places if gp.get("mvp_tier") != ALTERNATE_TIER),
        key=lambda p: p["gap_distance_km"],
        reverse=True,
    )
    alternate_gap_places = sorted(
        (gp for gp in all_gap_places if gp.get("mvp_tier") == ALTERNATE_TIER),
        key=lambda p: p["gap_distance_km"],
        reverse=True,
    )

    claimed_content_ids: set[str] = set()
    no_firstmenu_log: dict[str, dict] = {}
    per_area_selected: dict[str, list[dict]] = {area: [] for area in TARGET_AREAS}
    geocoded_candidates = [c for c in new_candidates if c.get("latitude") is not None and c.get("longitude") is not None]

    for gap_place in main_gap_places:
        pick = _pick_one_candidate(
            gap_place, geocoded_candidates, claimed_content_ids, client, call_counter, cache, no_firstmenu_log,
            allow_radius_expansion=True,
        )
        if pick is not None:
            per_area_selected[gap_place["area"]].append(pick)

    for gap_place in main_gap_places:
        pick = _pick_one_candidate(
            gap_place, geocoded_candidates, claimed_content_ids, client, call_counter, cache, no_firstmenu_log,
            allow_radius_expansion=False,
        )
        if pick is not None:
            per_area_selected[gap_place["area"]].append(pick)

    for gap_place in alternate_gap_places:
        pick = _pick_one_candidate(
            gap_place, geocoded_candidates, claimed_content_ids, client, call_counter, cache, no_firstmenu_log,
            allow_radius_expansion=False,
        )
        if pick is not None:
            per_area_selected[gap_place["area"]].append(pick)

    selected: list[dict] = []
    excluded: list[dict] = []
    for area, candidates in per_area_selected.items():
        limit = AREA_CANDIDATE_LIMITS[area]
        kept = candidates[:limit]
        dropped = candidates[limit:]
        selected.extend(kept)
        for item in dropped:
            claimed_content_ids.discard(item["contentid"])
            excluded.append({**item, "exclude_reason": "area_limit_exceeded"})

    main_place_coverage = _build_main_place_coverage(main_gap_places, selected)

    return selected, excluded, main_place_coverage, no_firstmenu_log


def build_selection_records(selected: list[dict]) -> list[dict]:
    """scripts/data/jeju_restaurant_expansion.json에 쓸 항목 형식(요구사항
    에 명시된 필드) - distance_km은 그 후보가 메운 공백 장소까지의 거리,
    filter_notes는 반경 확장 등 적용된 메모(evidence_source)다."""
    records = []
    for item in selected:
        records.append(
            {
                "name": item["title"],
                "content_id": item["contentid"],
                "latitude": item["latitude"],
                "longitude": item["longitude"],
                "firstmenu": item.get("firstmenu"),
                "fills_gap_place": item["fills_gap_place"],
                "area_suggestion": nearest_zone(item["latitude"], item["longitude"]),
                "distance_km": item["dist_to_nearest_existing_restaurant_gap_km"],
                "filter_notes": item.get("evidence_source") or "",
            }
        )
    return records


def compute_remaining_gaps(gap_analysis: dict, filled_place_ids: set[str]) -> dict:
    all_gap_places = [gp for data in gap_analysis.values() for gp in data["gap_places"]]
    remaining = [gp for gp in all_gap_places if gp["id"] not in filled_place_ids]
    distances = [gp["gap_distance_km"] for gp in remaining]
    return {
        "remaining_gap_place_count": len(remaining),
        "remaining_gap_distance_km_max": round(max(distances), 3) if distances else None,
        "remaining_gap_distance_km_median": round(median(distances), 3) if distances else None,
    }


def build_expected_effect_report(gap_analysis: dict, selected: list[dict]) -> dict:
    """"예상 효과"(요구사항) - 선정된 후보가 전부 추가된다고 가정할 때
    (100%)와, 공백 장소에 가장 가깝게 매칭된(dist_to_nearest_existing_
    restaurant_gap_km 오름차순) 70%만 채택된다고 가정할 때 남는 공백 수·
    거리 분포. 70%는 int(len * 0.7) 내림(소수점 버림)으로 정한다."""
    filled_100 = {item["fills_gap_place_id"] for item in selected}

    by_match_distance = sorted(selected, key=lambda item: item["dist_to_nearest_existing_restaurant_gap_km"])
    cutoff = int(len(by_match_distance) * 0.7)
    filled_70 = {item["fills_gap_place_id"] for item in by_match_distance[:cutoff]}

    return {
        "if_all_selected_added": compute_remaining_gaps(gap_analysis, filled_100),
        "if_closest_70pct_added": compute_remaining_gaps(gap_analysis, filled_70),
    }


def build_markdown_report(result: dict) -> str:
    lines = [f"# 제주 식당 공백 분석 및 후보 선정 결과 ({result['mode']})", ""]
    lines.append(f"생성일: {result.get('generated')}")
    lines.append("")
    lines.append("## 구역별 공백 요약")
    lines.append("")
    lines.append("| 구역 | 장소 수 | 공백 장소 수 | 신규 메인 공백 수 | 최근접 식당 거리 중앙값(km) | 최댓값(km) |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    new_main_gap_counts = result.get("new_main_gap_count_by_area", {})
    for area, stats in result["gap_place_summary"].items():
        lines.append(
            f"| {area} | {stats['place_count']} | {stats['gap_place_count']} | "
            f"{new_main_gap_counts.get(area, 0)} | {stats['nearest_restaurant_distance_km_median']} | "
            f"{stats['nearest_restaurant_distance_km_max']} |"
        )
    lines.append("")

    if result["mode"] == "list-only":
        lines.append("## list-only 모드 - 후보 선정 전 탐색 요약")
        lines.append("")
        lines.append(f"- totalCount: {result.get('total_count')}")
        lines.append(f"- contentid 중복 제거: {result.get('duplicates_removed_by_contentid')}건")
        lines.append(f"- 좌표 제외: {result.get('coordinate_excluded_count')}건")
        lines.append(f"- 기존 식당 중복 제외: {result.get('existing_restaurant_duplicate_count')}건")
        lines.append(f"- 신규 후보: {result.get('new_candidate_count')}건")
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
    lines.append(f"- 기존 식당 중복 제외: {summary['existing_restaurant_duplicate_count']}건")
    lines.append(f"- 신규 후보: {summary['new_candidate_count']}건")
    lines.append(f"- 최종 선정: {summary['selected_candidate_count']}건 (구역별 {summary['selected_by_area']})")
    lines.append("")

    lines.append("## 메인 공백 장소 커버리지")
    lines.append("")
    for area, coverage in summary.get("main_place_coverage", {}).items():
        lines.append(
            f"- {area}: 메인 공백 장소 {coverage['main_gap_place_count']}곳 중 "
            f"{coverage['received_candidate_count']}곳이 후보를 받음"
        )
        if coverage["missing_main_place_names"]:
            lines.append(f"  - 후보를 못 받은 메인 장소: {', '.join(coverage['missing_main_place_names'])}")
    lines.append("")

    lines.append("## 예상 효과")
    lines.append("")
    effect = result["expected_effect"]
    for label, key in [("선정 후보 전부 추가(100%)", "if_all_selected_added"), ("가장 가까운 후보 70%만 채택", "if_closest_70pct_added")]:
        stats = effect[key]
        lines.append(
            f"- {label}: 남는 공백 장소 {stats['remaining_gap_place_count']}곳 "
            f"(거리 중앙값 {stats['remaining_gap_distance_km_median']}km, 최댓값 {stats['remaining_gap_distance_km_max']}km)"
        )
    lines.append("")

    if result.get("partial_due_to_quota"):
        lines.append("!! TourAPI 요청 한도를 초과해 중단했습니다. 다시 실행하면 이어서 진행됩니다.")

    return "\n".join(lines) + "\n"


def collect_restaurant_candidates(client: TourApiClient, *, list_only: bool = False) -> dict:
    """전체 오케스트레이션. QuotaExceeded는 지금까지 모은 결과로
    partial_due_to_quota=True를 세팅해 돌려준다(예외를 밖으로 올리지 않음 -
    collect_place_candidates.py/부산 스크립트와 같은 방식)."""
    call_counter = [0]
    ldong_regn_cd = TOUR_API_LDONG_REGN_CD_BY_CITY[CITY]
    partial = False

    existing_restaurants = load_jeju_existing_restaurants()
    target_places = load_gap_target_places()
    gap_analysis = analyze_gap_places(target_places, existing_restaurants)
    gap_summary = build_gap_summary(gap_analysis)
    new_main_gap_count_by_area = build_new_main_gap_summary(gap_analysis)

    try:
        raw_items, total_count, duplicates_removed = fetch_type_candidates(
            client, ldong_regn_cd, RESTAURANT_CONTENT_TYPE_ID, call_counter
        )
    except QuotaExceeded:
        return {
            "city": CITY,
            "mode": "list-only" if list_only else "full",
            "generated": date.today().isoformat(),
            "gap_place_summary": gap_summary,
            "new_main_gap_count_by_area": new_main_gap_count_by_area,
            "partial_due_to_quota": True,
            "api_call_count_total": call_counter[0],
        }

    normalized = [normalize_raw_item(raw, RESTAURANT_CONTENT_TYPE_ID, city=CITY) for raw in raw_items]
    kept, coordinate_excluded = filter_by_coordinates(normalized, city=CITY)
    for item in coordinate_excluded:
        item["exclude_reason"] = item.get("exclude_reason") or "좌표 없음 또는 제주 범위 밖"

    new_candidates, existing_duplicates = partition_existing_restaurant_duplicates(kept, existing_restaurants)
    quality_survivors, quality_excluded = apply_quality_name_filters(new_candidates)

    stage1_api_call_count = call_counter[0]

    if list_only:
        return {
            "city": CITY,
            "mode": "list-only",
            "generated": date.today().isoformat(),
            "gap_place_summary": gap_summary,
            "new_main_gap_count_by_area": new_main_gap_count_by_area,
            "total_count": total_count,
            "duplicates_removed_by_contentid": duplicates_removed,
            "coordinate_excluded_count": len(coordinate_excluded),
            "existing_restaurant_duplicate_count": len(existing_duplicates),
            "new_candidate_count": len(new_candidates),
            "quality_filter_counts": {name: len(items) for name, items in quality_excluded.items()},
            "api_call_count_total": stage1_api_call_count,
            "partial_due_to_quota": False,
        }

    cache = load_detail_cache(DETAIL_CACHE_PATH)
    try:
        selected, selection_excluded, main_place_coverage, no_firstmenu_log = select_candidates_for_gap_places(
            client, gap_analysis, quality_survivors, call_counter, cache
        )
    except QuotaExceeded:
        partial = True
        selected, selection_excluded, main_place_coverage, no_firstmenu_log = [], [], {}, {}
    finally:
        save_detail_cache(cache, DETAIL_CACHE_PATH)

    stage2_api_call_count = call_counter[0] - stage1_api_call_count

    quality_excluded_flat = [item for items in quality_excluded.values() for item in items]
    all_excluded = coordinate_excluded + existing_duplicates + quality_excluded_flat + selection_excluded

    expected_effect = build_expected_effect_report(gap_analysis, selected)

    return {
        "city": CITY,
        "mode": "full",
        "generated": date.today().isoformat(),
        "gap_place_summary": gap_summary,
        "new_main_gap_count_by_area": new_main_gap_count_by_area,
        "area_candidate_limits": AREA_CANDIDATE_LIMITS,
        "total_count": total_count,
        "duplicates_removed_by_contentid": duplicates_removed,
        "selected_candidates": selected,
        "excluded": all_excluded,
        "quality_filter_counts": {name: len(items) for name, items in quality_excluded.items()},
        "expected_effect": expected_effect,
        "summary": {
            "coordinate_excluded_count": len(coordinate_excluded),
            "existing_restaurant_duplicate_count": len(existing_duplicates),
            "new_candidate_count": len(new_candidates),
            "no_firstmenu_excluded_count": len(no_firstmenu_log),
            "selected_candidate_count": len(selected),
            "selected_by_area": dict(Counter(_area_of_selected(item, gap_analysis) for item in selected)),
            "main_place_coverage": main_place_coverage,
            "stage1_api_call_count": stage1_api_call_count,
            "stage2_api_call_count": stage2_api_call_count,
            "api_call_count_total": call_counter[0],
        },
        "partial_due_to_quota": partial,
    }


def _area_of_selected(item: dict, gap_analysis: dict) -> str:
    for area, data in gap_analysis.items():
        for gap_place in data["gap_places"]:
            if gap_place["id"] == item.get("fills_gap_place_id"):
                return area
    return "(미상)"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "제주 신규 확장 메인 60곳과 활성 비식당 장소를 기준으로 식당 공백을 분석하고, "
            "TourAPI 음식점 후보를 자동 필터로만 선정해 scripts/data/jeju_restaurant_expansion.json "
            "과 local_only/reports/에 결과를 쓴다. destinations/jeju.json은 수정하지 않는다."
        )
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="목록 수집과 공백 장소 요약까지만 하고 후보 선정·상세 조회·출력 파일 작성은 건너뜀",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_PATH,
        help=f"선정 결과 JSON 저장 경로 (기본: {DEFAULT_OUT_PATH})",
    )
    parser.add_argument(
        "--raw-out",
        type=Path,
        default=DEFAULT_RAW_PATH,
        help=f"원자료 JSON 저장 경로 (기본: {DEFAULT_RAW_PATH})",
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help=f"요약 보고 마크다운 저장 경로 (기본: {DEFAULT_REPORT_PATH})",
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

    print(f"\n=== {CITY} 식당 공백 구역 후보 수집 결과 ({result['mode']}) ===")
    print("구역별 공백 요약:")
    for area, stats in result["gap_place_summary"].items():
        print(
            f"  {area}: 장소 {stats['place_count']}곳, 공백 장소 {stats['gap_place_count']}곳 "
            f"(신규 메인 공백 {result['new_main_gap_count_by_area'].get(area, 0)}곳), "
            f"최근접 식당 거리 중앙값 {stats['nearest_restaurant_distance_km_median']}km, "
            f"최댓값 {stats['nearest_restaurant_distance_km_max']}km"
        )

    if result["mode"] == "list-only":
        print(f"\ntotalCount: {result.get('total_count')}")
        print(f"contentid 중복 제거: {result.get('duplicates_removed_by_contentid')}건")
        print(f"좌표 제외: {result.get('coordinate_excluded_count')}건")
        print(f"기존 식당 중복 제외: {result.get('existing_restaurant_duplicate_count')}건")
        print(f"신규 후보: {result.get('new_candidate_count')}건")
        print(f"자동 품질 필터(이름 기반): {result.get('quality_filter_counts')}")
    else:
        summary = result["summary"]
        print(f"\n자동 품질 필터(이름 기반): {result['quality_filter_counts']}")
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
            "source": "scripts/collect_restaurant_candidates_jeju.py",
            "restaurants": build_selection_records(result["selected_candidates"]),
        }
        out_path.write_text(json.dumps(selection_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"선정 결과: {out_path}")

    if result.get("partial_due_to_quota"):
        print("\n!! TourAPI 요청 한도를 초과해 중단했습니다. 다시 실행하면 이어서 진행됩니다.")
    print(f"원자료: {raw_out_path}")
    print(f"요약 보고: {report_path}")


if __name__ == "__main__":
    main()
