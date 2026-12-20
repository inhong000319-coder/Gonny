# 이 스크립트로 다시 받아오면 12곳의 유형 보정(scripts/fix_accommodation_types.py)이 덮어써지므로, 재실행 후 보정 스크립트를 다시 돌려야 한다.
#
# 경고: 서울·부산·제주는 재실행하지 않는다(areaBasedList2의 areaCode
# 필터는 areacode 필드가 빈 레코드를 조용히 빠뜨리고 - 기존 카탈로그 21곳
# (대형 체인 호텔 포함: 파라다이스 호텔 부산, 그랜드 하얏트 서울 등)이 이
# 사각지대에 있었다는 사실을 local_only/reports/
# accommodation_areacode_gap_access_paths.* 조사로 확인했다. 게다가
# 재실행하면 기존 45곳의 수작업 가격/유형 보정도 덮어쓴다). 이 세 도시에
# 신규 숙소를 추가할 때는 scripts/add_tour_api_lodging.py(areaCode 대신
# lDongRegnCd 사용, 허용 목록 기반 멱등 추가)를 쓴다.
#
# 경주 K6(2026.12.14): 아직 숙소 카탈로그가 없는 신규 도시(경주)는
# 겹쳐 쓸 기존 파일이 없으므로 이 경고가 적용되지 않는다 - `--city
# gyeongju`로 실행하면 (1) areaCode 대신 CityConfig.ldong_signgu_cd(시군구
# 코드)로 조회하고 (2) 주소 키워드 대신 CityConfig.area_center_overrides
# 좌표로 가장 가까운 구역을 배정하며 (3) 출력을 app/data/accommodations/
# 가 아니라 local_only/reports/accommodation_candidates_<city>.json에
# 쓴다(실제 카탈로그 파일 생성은 K7로 미룬다). 두 분기 모두 CityConfig에
# 해당 값이 없으면(서울·부산·제주는 전부 그렇다) 자동으로 기존 경로로
# 떨어지므로, 도시 이름으로 분기하지 않고도 서울·부산·제주 동작은
# 바뀌지 않는다(목킹 테스트로 확인, 네트워크 호출 없음).
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import time
from pathlib import Path

from pydantic import ValidationError

# On Windows, stdout defaults to the console codepage (cp949) rather than
# UTF-8 when redirected to a file, corrupting Korean output.
sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.core.settings import Settings
from app.domains.accommodation_catalog.schemas import AccommodationData, CityAccommodationCatalog
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km
from app.services.external_clients import (
    ACCOMMODATION_TYPE_LABELS_BY_LCLS2,
    TOUR_API_AREA_CODE_BY_CITY,
    TourApiClient,
    extract_lodging_amenities,
)
from place_expansion.city_config import CITY_CONFIGS, CityConfig

ACCOMMODATIONS_DIR = PROJECT_ROOT / "app" / "data" / "accommodations"
LOCAL_ONLY_REPORTS_DIR = PROJECT_ROOT / "local_only" / "reports"
ENV_FILE = REPO_ROOT / ".env"
REQUEST_INTERVAL_SECONDS = 0.2
MAX_RETRIES_ON_API_ERROR = 5
RETRY_BACKOFF_SECONDS = 2.0
CANDIDATES_PER_CITY = 50
MIN_SELECTED_PER_CITY = 10
# 상세 조회 캐시(Gonny 공통 규칙 V4 요구사항 2) - 선정 상한을 없애면서
# 상세 조회(fetch_lodging_details)가 후보 수만큼 늘어날 수 있다. 캐시가
# 없으면 TourAPI 호출 한도가 있는 개발 계정이 큰 도시를 한 번에 못 받고,
# 재실행마다 처음부터 다시 부르게 된다 - content_id -> 상세 응답을
# 캐시 파일에 저장해 다시 실행하면 캐시에 있는 건 건너뛴다.
LOCAL_ONLY_CACHE_DIR = PROJECT_ROOT / "local_only" / "cache"
# 상세 조회가 이 횟수만큼 연속 실패하면 호출 한도로 보고 멈춘다(그때까지
# 받은 결과는 그대로 쓴다) - 재실행하면 캐시 덕분에 이어서 받는다.
MAX_CONSECUTIVE_DETAIL_FAILURES = 10
# 중복 판정 기준(식당 공통 도구와 같은 값 -
# collect_restaurant_candidates.find_within_batch_duplicate).
DEDUP_DISTANCE_KM = 0.3
DEDUP_NAME_SIMILARITY_THRESHOLD = 0.45

# 기존에 이미 app/data/accommodations/<city>.json이 있는 도시 - "인자 없이
# 전체 순회"했을 때 도는 기본 도시 목록으로만 쓴다(Gonny 공통 규칙 V3
# 이후로는 이 목록이어도 기본 출력은 항상 local_only/reports/로만 가고,
# 실제 카탈로그는 --apply-catalog를 명시해야만 건드린다 - city_catalog_
# output_path/apply_catalog 참고).
EXISTING_CATALOG_CITIES = frozenset(TOUR_API_AREA_CODE_BY_CITY)

# Keyword match against addr1, in priority order (first match wins) per
# city. Built from the same area vocabulary/labels already used in
# app/data/destinations/*.json and rule_planner's AREA_LABEL_KO, plus a
# few well-known neighborhood/dong names for each area not otherwise
# distinguishable from addr1 alone. Deliberately conservative: no generic
# "구"-level fallback (e.g. bare "중구" would ambiguously match both
# myeongdong and euljiro in Seoul), so some real candidates in these
# cities won't match any area and are excluded rather than guessed at.
AREA_MATCH_KEYWORDS: dict[str, dict[str, list[str]]] = {
    "seoul": {
        "jongno": ["종로"],
        "euljiro": ["을지로"],
        "myeongdong": ["명동"],
        "dongdaemun": ["동대문"],
        "seongsu": ["성수"],
        "hongdae": ["홍대", "서교동", "합정"],
        "yeouido": ["여의도"],
        "gangnam": ["강남", "역삼", "테헤란로"],
        "jamsil": ["잠실"],
        "itaewon": ["이태원"],
        "namsan": ["남산"],
        "gwangjin": ["광진", "건대"],
        "gwanak": ["관악", "신림"],
    },
    "busan": {
        "nampo": ["남포"],
        "songdo": ["송도"],
        "gwangalli": ["광안리", "광안"],
        "haeundae": ["해운대"],
        "dongnae": ["동래"],
        "centum": ["센텀"],
    },
    "jeju": {
        "east-jeju": ["구좌", "조천", "함덕", "김녕"],
        "west-jeju": ["한림", "애월", "한경", "협재"],
        "seongsan": ["성산"],
        "seogwipo-west": ["안덕", "대정", "중문"],
    },
}


def load_tour_api_key_from_env_file() -> str | None:
    if not ENV_FILE.exists():
        return None
    match = re.search(r"^TOUR_API_KEY=(.*)$", ENV_FILE.read_text(encoding="utf-8"), re.MULTILINE)
    return match.group(1).strip() or None if match else None


def match_area(city: str, addr1: str) -> str | None:
    for area, keywords in AREA_MATCH_KEYWORDS.get(city, {}).items():
        if any(keyword in addr1 for keyword in keywords):
            return area
    return None


def match_area_by_coordinate(city_config: CityConfig, latitude: float, longitude: float) -> str | None:
    """area_center_overrides 중 가장 가까운 구역 중심의 slug를 돌려준다.
    주소 키워드(match_area) 대신 좌표로 구역을 배정하는 도시(경주 - K6,
    2026.12.14)에만 쓴다 - area_center_overrides가 비어 있으면 호출하지
    않는다(호출부 참고)."""
    nearest_slug: str | None = None
    nearest_distance: float | None = None
    for override in city_config.area_center_overrides:
        distance = haversine_distance_km(latitude, longitude, override.latitude, override.longitude)
        if nearest_distance is None or distance < nearest_distance:
            nearest_distance = distance
            nearest_slug = override.slug
    return nearest_slug


def resolve_area(city: str, city_config: CityConfig | None, item: dict) -> str | None:
    if city_config is not None and city_config.area_center_overrides and item.get("mapx") and item.get("mapy"):
        return match_area_by_coordinate(city_config, float(item["mapy"]), float(item["mapx"]))
    return match_area(city, str(item.get("addr1", "")))


def has_area_resolution(city: str, city_config: CityConfig | None) -> bool:
    """(전주 J1 요구사항 3) 이 도시가 구역을 배정할 방법이 있는지 -
    area_center_overrides(좌표 기반, 경주)나 AREA_MATCH_KEYWORDS(주소
    키워드, 서울·부산·제주) 중 하나라도 있으면 True. 둘 다 없으면(전주처럼
    구역이 아직 없는 신규 도시) False - process_city가 선정 대신 원자료
    저장 + 상세 전부 미리 받기 경로(process_city_no_area)로 빠진다."""
    if city_config is not None and city_config.area_center_overrides:
        return True
    return bool(AREA_MATCH_KEYWORDS.get(city))


def parse_room_count(roomcount_text: str) -> int | None:
    match = re.search(r"\d+", roomcount_text or "")
    return int(match.group()) if match else None


def estimate_budget_level(accommodation_type: str, roomcount_text: str) -> list[str]:
    """Best-effort tier from accommodation_type + scale (roomcount is a
    real TourAPI field used as a proxy - larger scale tends to track with
    mid/upper pricing in practice). TourAPI rarely exposes actual price,
    so this is always an estimate - see AccommodationData.budget_level_estimated."""
    if accommodation_type in {"캠핑", "모텔"}:
        return ["low"]
    if accommodation_type == "호스텔":
        return ["low", "medium"]
    if accommodation_type == "펜션·민박":
        return ["medium"]
    if accommodation_type == "콘도미니엄":
        return ["medium", "high"]
    if accommodation_type == "호텔":
        room_count = parse_room_count(roomcount_text)
        if room_count is not None and room_count >= 200:
            return ["medium", "high"]
        return ["medium"]
    return ["medium"]


def estimate_suitable_for(accommodation_type: str) -> list[str]:
    if accommodation_type == "호스텔":
        return ["solo", "friend"]
    if accommodation_type == "캠핑":
        return ["friend", "family"]
    if accommodation_type in {"펜션·민박", "콘도미니엄"}:
        return ["couple", "family", "friend"]
    if accommodation_type == "모텔":
        return ["solo", "couple"]
    return ["solo", "couple", "friend", "family"]


def _fetch_signgu_page_with_retry(
    client: TourApiClient, city_config: CityConfig, page_no: int, *, signgu_code: str
) -> tuple[list[dict] | None, int | None]:
    for attempt in range(MAX_RETRIES_ON_API_ERROR):
        items, total_count, status = client.fetch_area_based_list2(
            "32",
            None,
            page_no,
            num_rows=CANDIDATES_PER_CITY,
            ldong_regn_cd=city_config.ldong_regn_cd,
            ldong_signgu_cd=signgu_code,
        )
        if status == "ok":
            return items, total_count
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
    return None, None


def _fetch_signgu_code_all_pages(
    client: TourApiClient, city_config: CityConfig, signgu_code: str
) -> list[dict] | None:
    """한 시군구 코드에 대해 totalCount에 도달할 때까지 전체 페이지를
    모은다(Gonny 공통 규칙 V3 요구사항 3의 "한 번에 받기" 그대로, 코드
    하나짜리 호출로 분리한 것 - 전주 J1 요구사항 1)."""
    all_items: list[dict] = []
    page_no = 1
    while True:
        items, total_count = _fetch_signgu_page_with_retry(client, city_config, page_no, signgu_code=signgu_code)
        if items is None:
            return all_items if all_items else None
        all_items.extend(items)
        if not items or total_count is None or len(all_items) >= total_count:
            return all_items
        page_no += 1


def fetch_candidates_with_retry(client: TourApiClient, city: str, city_config: CityConfig | None) -> list[dict] | None:
    """city_config.signgu_codes가 있으면(경주 - K6, 2026.12.14 - 코드 하나,
    전주 J1 - 코드 둘) 그 시군구 코드들로 각각 areaBasedList2를 조회해
    contentid 기준으로 합치고, 없으면(서울·부산·제주는 전부 빈 튜플)
    fetch_lodging_candidates(areaCode)를 쓴다. 코드 기반 경로는 totalCount에
    도달할 때까지 전체 페이지를 모은다(Gonny 공통 규칙 V3 요구사항 3 -
    "한 번에 받기"의 서버 상한에 갇히지 않기 위함). 코드가 하나뿐이면(경주)
    기존 동작과 완전히 같다."""
    signgu_codes = city_config.signgu_codes if city_config is not None else ()
    if signgu_codes:
        merged: list[dict] = []
        seen_content_ids: set[str] = set()
        any_success = False
        for signgu_code in signgu_codes:
            items = _fetch_signgu_code_all_pages(client, city_config, signgu_code)
            if items is None:
                continue
            any_success = True
            for item in items:
                content_id = str(item.get("contentid") or "")
                if content_id and content_id in seen_content_ids:
                    continue
                if content_id:
                    seen_content_ids.add(content_id)
                merged.append(item)
        return merged if any_success else None

    for attempt in range(MAX_RETRIES_ON_API_ERROR):
        items = client.fetch_lodging_candidates(city, num_rows=CANDIDATES_PER_CITY, fetch_all_pages=True)
        if items is not None:
            return items
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
    return None


def fetch_details_with_retry(client: TourApiClient, content_id: str) -> dict | None:
    for attempt in range(MAX_RETRIES_ON_API_ERROR):
        detail = client.fetch_lodging_details(content_id)
        if detail is not None:
            return detail
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
    return None


def detail_cache_path(city: str) -> Path:
    return LOCAL_ONLY_CACHE_DIR / city / "lodging_details.json"


def load_detail_cache(city: str) -> dict[str, dict]:
    path = detail_cache_path(city)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def save_detail_cache(city: str, cache: dict[str, dict]) -> None:
    """한 건 받을 때마다(process_city가 매 성공 직후 호출) 전체를 다시
    써서, 상세 조회 중간에 멈춰도(호출 한도 등) 그때까지 받은 건 캐시에
    남는다."""
    path = detail_cache_path(city)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(cache, file, ensure_ascii=False, indent=2)
        file.write("\n")


def raw_candidates_path(city: str) -> Path:
    """(전주 J1 요구사항 3) 구역을 배정할 방법이 없는 도시가 1회차에서
    저장하는 원자료 경로 - 유형 매핑·좌표·시군구 일치를 통과하고 중복
    제거까지 끝난 후보 전부(선정 전)를 담는다. --from-raw가 이 파일과
    상세 캐시만으로 네트워크 없이 구역 배정·선정을 한다."""
    return LOCAL_ONLY_REPORTS_DIR / city / "accommodation_raw.json"


def save_raw_candidates(city: str, candidates: list[dict]) -> None:
    path = raw_candidates_path(city)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"city": city, "candidates": candidates}
    with path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)
        file.write("\n")


def load_raw_candidates(city: str) -> list[dict] | None:
    path = raw_candidates_path(city)
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("candidates", [])


def _normalize_name_for_dedup(name: str) -> str:
    """공백을 전부 지우고 괄호 문자만 벗겨 비교한다(괄호 안 내용은
    남긴다) - "호텔 (강남점)"과 "호텔(강남점)"을 같은 이름으로 본다."""
    return re.sub(r"\s+", "", name or "").replace("(", "").replace(")", "")


def find_duplicate_candidate(item: dict, kept: list[dict]) -> dict | None:
    """300m 이내 + 이름 유사도(공백/괄호 정규화 후) 0.45 이상이면 중복으로
    본다(식당 공통 도구의 같은 기준과 동일 - Gonny 공통 규칙 V3 요구사항 3)."""
    if not item.get("mapx") or not item.get("mapy"):
        return None
    for existing in kept:
        if not existing.get("mapx") or not existing.get("mapy"):
            continue
        distance_km = haversine_distance_km(
            float(item["mapy"]), float(item["mapx"]), float(existing["mapy"]), float(existing["mapx"])
        )
        if distance_km > DEDUP_DISTANCE_KM:
            continue
        similarity = difflib.SequenceMatcher(
            None,
            _normalize_name_for_dedup(item.get("title", "")),
            _normalize_name_for_dedup(existing.get("title", "")),
        ).ratio()
        if similarity >= DEDUP_NAME_SIMILARITY_THRESHOLD:
            return {
                "matched_title": existing.get("title"),
                "matched_contentid": existing.get("contentid"),
                "reason": f"이름 유사도 {round(similarity, 3)} + 거리 {round(distance_km * 1000)}m 이내",
            }
    return None


def partition_duplicate_candidates(candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    """입력 순서상 먼저 온 후보만 남기고 나머지는 제외한다."""
    kept: list[dict] = []
    duplicates: list[dict] = []
    for item in candidates:
        match = find_duplicate_candidate(item, kept)
        if match is None:
            kept.append(item)
        else:
            duplicates.append({**item, "exclude_reason": "duplicate", "matched": match})
    return kept, duplicates


def partition_lodging_signgu_mismatch(
    items: list[dict], expected_signgu_codes: tuple[str, ...]
) -> tuple[list[dict], int]:
    """(전주 J1 요구사항 3) TourAPI가 lDongSignguCd 필터를 무시했을 가능성에
    대한 안전장치 - collect_place_candidates.partition_signgu_mismatch와
    같은 판정이지만 숙소 원자료 dict 모양(원본 필드 "lDongSignguCd")에
    맞췄다. expected_signgu_codes가 비어 있으면(서울·부산·제주) 아무것도
    거르지 않는다. Returns (kept, 제외 건수)."""
    if not expected_signgu_codes:
        return items, 0
    kept = [item for item in items if str(item.get("lDongSignguCd") or "") in expected_signgu_codes]
    return kept, len(items) - len(kept)


def _round_robin_by_type(candidates: list[dict], limit: int) -> list[dict]:
    """유형 그룹(accommodation_type)을 라운드로빈으로 돌며 뽑는다(원래
    select_diverse_candidates의 로직 - 한 유형이 선정을 독점하지 않게
    한다). limit에 못 미쳐도 그대로 돌려준다(짧은 목록을 억지로 채우지
    않음)."""
    groups: dict[str, list[dict]] = {}
    for item in candidates:
        groups.setdefault(item["_accommodation_type"], []).append(item)
    for group in groups.values():
        group.sort(key=lambda item: item.get("title", ""))

    selected: list[dict] = []
    type_order = sorted(groups.keys())
    index = 0
    while len(selected) < limit and any(groups.values()):
        type_key = type_order[index % len(type_order)]
        if groups[type_key]:
            selected.append(groups[type_key].pop(0))
        index += 1
        if index > 10_000:  # safety valve, should never trigger
            break
    return selected


def select_diverse_candidates(candidates: list[dict], *, area_count: int | None = None) -> list[dict]:
    """구역 간 라운드로빈으로 한 곳씩 뽑되, 구역 안에서는 기존 유형
    다양성 로직(_round_robin_by_type)을 그대로 쓴다. 상한 없이 조건(구역
    배정·유형 매핑·좌표 필수·중복 제거)을 통과한 후보를 전부 돌려준다
    (Gonny 공통 규칙 V4 요구사항 1 - 예전 상한 min(40, 구역 수*6)은
    측정 근거 없는 제안값이었고, 경주를 다시 수집하니 36곳에서 잘렸는데
    84개 시나리오 지표는 숙소 14곳일 때와 36곳일 때 같았다. 한 구역
    몰림은 이 상한이 아니라 구역 배정 자체로 이미 막혀 있어, 상한을
    없애도 그 문제는 재발하지 않는다). area_count는 과거 호출 호환을
    위해 받지만 더는 쓰지 않는다(상한 계산에만 쓰던 인자였다). 후보가
    없는 구역은 이 라운드로빈에 끼지 않는다(돌 차례가 없을 뿐)."""
    by_area: dict[str, list[dict]] = {}
    for item in candidates:
        by_area.setdefault(item["_area"], []).append(item)
    if not by_area:
        return []

    per_area_queue = {area: _round_robin_by_type(items, limit=len(items)) for area, items in by_area.items()}
    area_order = sorted(per_area_queue.keys())
    total = len(candidates)

    selected: list[dict] = []
    index = 0
    while len(selected) < total and any(per_area_queue.values()):
        area = area_order[index % len(area_order)]
        if per_area_queue[area]:
            selected.append(per_area_queue[area].pop(0))
        index += 1
        if index > 1_000_000:  # safety valve, should never trigger
            break
    return selected


def build_accommodation(city: str, item: dict, detail: dict | None) -> AccommodationData:
    accommodation_type = item["_accommodation_type"]
    roomcount_text = str((detail or {}).get("roomcount", ""))
    amenities = extract_lodging_amenities(detail) if detail else []
    return AccommodationData(
        id=str(item["contentid"]),
        name=str(item.get("title", "")).strip(),
        city=city,
        area=item["_area"],
        latitude=float(item["mapy"]) if item.get("mapy") else None,
        longitude=float(item["mapx"]) if item.get("mapx") else None,
        content_id=str(item["contentid"]),
        accommodation_type=accommodation_type,
        amenities=amenities,
        budget_level=estimate_budget_level(accommodation_type, roomcount_text),
        budget_level_estimated=True,
        suitable_for=estimate_suitable_for(accommodation_type),
        checkin_time=(str((detail or {}).get("checkintime", "")).strip() or None),
        checkout_time=(str((detail or {}).get("checkouttime", "")).strip() or None),
    )


def _empty_process_city_stats() -> dict:
    return {
        "fetched": 0,
        "area_matched": 0,
        "type_classified": 0,
        "duplicates_removed": 0,
        "selected": 0,
        "detail_total": 0,
        "detail_cached": 0,
        "detail_fetched_new": 0,
        "detail_failed": 0,
        "detail_rate_limited": False,
    }


def process_city(client: TourApiClient, city: str) -> tuple[CityAccommodationCatalog, dict]:
    city_config = CITY_CONFIGS.get(city)
    raw_candidates = fetch_candidates_with_retry(client, city, city_config)
    if raw_candidates is None:
        return CityAccommodationCatalog(city=city, accommodations=[]), _empty_process_city_stats()

    # 전주 J1 요구사항 3 - 구역을 배정할 방법이 없는 도시(area_center_
    # overrides도 없고 AREA_MATCH_KEYWORDS에도 없음)는 선정 대신 원자료
    # 저장 + 상세 전부 미리 받기 경로로 보낸다. 구역이 있는 도시(서울·
    # 부산·제주·경주)는 has_area_resolution이 항상 True라 이 분기 자체가
    # 없는 것과 같다(동작 불변).
    if not has_area_resolution(city, city_config):
        return process_city_no_area(client, city, city_config, raw_candidates)

    area_matched: list[dict] = []
    for item in raw_candidates:
        area = resolve_area(city, city_config, item)
        accommodation_type = ACCOMMODATION_TYPE_LABELS_BY_LCLS2.get(str(item.get("lclsSystm2", "")))
        if area is None or accommodation_type is None or not item.get("mapx") or not item.get("mapy"):
            continue
        item["_area"] = area
        item["_accommodation_type"] = accommodation_type
        area_matched.append(item)

    deduped, duplicates = partition_duplicate_candidates(area_matched)
    selected = select_diverse_candidates(deduped)

    detail_cache = load_detail_cache(city)
    detail_cached = 0
    detail_fetched_new = 0
    detail_failed = 0
    consecutive_failures = 0
    detail_rate_limited = False

    accommodations: list[AccommodationData] = []
    for item in selected:
        content_id = str(item["contentid"])
        if content_id in detail_cache:
            detail = detail_cache[content_id]
            detail_cached += 1
            consecutive_failures = 0
        else:
            detail = fetch_details_with_retry(client, content_id)
            time.sleep(REQUEST_INTERVAL_SECONDS)
            if detail is None:
                detail_failed += 1
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_DETAIL_FAILURES:
                    detail_rate_limited = True
                    break
                continue
            detail_cache[content_id] = detail
            save_detail_cache(city, detail_cache)
            detail_fetched_new += 1
            consecutive_failures = 0
        accommodations.append(build_accommodation(city, item, detail))

    stats = {
        "fetched": len(raw_candidates),
        "area_matched": len(area_matched),
        "type_classified": len(area_matched),  # area_matched already requires a known type
        "duplicates_removed": len(duplicates),
        "selected": len(accommodations),
        # (전주 J1 요구사항 5) collect_city.py가 "상세 조회 남은 건수"를
        # 계산할 수 있게, 상세 조회를 시도할 예정이었던 전체 후보 수(선정
        # 직후, 상세 조회 전)를 남겨둔다 - detail_total - (detail_cached +
        # detail_fetched_new)가 남은 건수다(호출 한도로 멈췄으면 >0).
        "detail_total": len(selected),
        "detail_cached": detail_cached,
        "detail_fetched_new": detail_fetched_new,
        "detail_failed": detail_failed,
        "detail_rate_limited": detail_rate_limited,
    }
    return CityAccommodationCatalog(city=city, accommodations=accommodations), stats


def process_city_no_area(
    client: TourApiClient, city: str, city_config: CityConfig | None, raw_candidates: list[dict]
) -> tuple[CityAccommodationCatalog, dict]:
    """(전주 J1 요구사항 3) 구역을 배정할 방법이 없는 도시 - 유형 매핑·
    좌표·시군구 일치를 통과한 후보를 중복 제거까지 끝낸 뒤 원자료로
    저장하고, 그 후보 전부에 대해 상세 조회를 미리 해서 V4 캐시(detail_
    cache_path)에 채운다. 선정·accommodation_candidates.json은 만들지
    않는다 - 구역이 없으면 AccommodationData.area를 채울 수 없다(실제
    선정은 구역 확정 후 select_from_raw/--from-raw가 한다)."""
    signgu_codes = city_config.signgu_codes if city_config is not None else ()

    type_matched: list[dict] = []
    for item in raw_candidates:
        accommodation_type = ACCOMMODATION_TYPE_LABELS_BY_LCLS2.get(str(item.get("lclsSystm2", "")))
        if accommodation_type is None or not item.get("mapx") or not item.get("mapy"):
            continue
        item["_accommodation_type"] = accommodation_type
        type_matched.append(item)

    signgu_matched, signgu_mismatch_removed = partition_lodging_signgu_mismatch(type_matched, signgu_codes)
    deduped, duplicates = partition_duplicate_candidates(signgu_matched)

    save_raw_candidates(city, deduped)

    detail_cache = load_detail_cache(city)
    detail_cached = 0
    detail_fetched_new = 0
    detail_failed = 0
    consecutive_failures = 0
    detail_rate_limited = False

    for item in deduped:
        content_id = str(item["contentid"])
        if content_id in detail_cache:
            detail_cached += 1
            consecutive_failures = 0
            continue
        detail = fetch_details_with_retry(client, content_id)
        time.sleep(REQUEST_INTERVAL_SECONDS)
        if detail is None:
            detail_failed += 1
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_DETAIL_FAILURES:
                detail_rate_limited = True
                break
            continue
        detail_cache[content_id] = detail
        save_detail_cache(city, detail_cache)
        detail_fetched_new += 1
        consecutive_failures = 0

    stats = {
        "fetched": len(raw_candidates),
        "type_classified": len(type_matched),
        "signgu_mismatch_removed": signgu_mismatch_removed,
        "duplicates_removed": len(duplicates),
        "raw_candidate_count": len(deduped),
        "raw_path": str(raw_candidates_path(city)),
        "detail_total": len(deduped),
        "detail_cached": detail_cached,
        "detail_fetched_new": detail_fetched_new,
        "detail_failed": detail_failed,
        "detail_rate_limited": detail_rate_limited,
        "no_area_resolution": True,
    }
    return CityAccommodationCatalog(city=city, accommodations=[]), stats


def select_from_raw(city: str) -> tuple[CityAccommodationCatalog, dict]:
    """(전주 J1 요구사항 3) process_city_no_area가 저장한 원자료
    (raw_candidates_path)와 상세 캐시로 네트워크 없이 구역 배정 -> 선정을
    한다(--from-raw). 구역을 아직도 못 배정한 후보는 "area 미배정"으로,
    캐시에 상세가 없는 후보는 V4와 같이 "상세 미조회"로 빼고 센다."""
    city_config = CITY_CONFIGS.get(city)
    raw_candidates = load_raw_candidates(city)
    if raw_candidates is None:
        return (
            CityAccommodationCatalog(city=city, accommodations=[]),
            {"error": f"{raw_candidates_path(city)}가 없습니다 - 먼저 네트워크 수집(--city {city})을 실행하세요."},
        )

    area_matched: list[dict] = []
    for item in raw_candidates:
        area = resolve_area(city, city_config, item)
        if area is None:
            continue
        item["_area"] = area
        area_matched.append(item)

    selected = select_diverse_candidates(area_matched)

    detail_cache = load_detail_cache(city)
    accommodations: list[AccommodationData] = []
    detail_missing = 0
    for item in selected:
        content_id = str(item["contentid"])
        detail = detail_cache.get(content_id)
        if detail is None:
            detail_missing += 1
            continue
        accommodations.append(build_accommodation(city, item, detail))

    stats = {
        "raw_candidate_count": len(raw_candidates),
        "area_matched": len(area_matched),
        "area_unresolved": len(raw_candidates) - len(area_matched),
        "selected_before_detail_check": len(selected),
        "detail_missing": detail_missing,
        "selected": len(accommodations),
        "from_raw": True,
    }
    return CityAccommodationCatalog(city=city, accommodations=accommodations), stats


def city_catalog_output_path(city: str) -> Path:
    """항상 local_only/reports/<city>/accommodation_candidates.json를
    돌려준다(Gonny 공통 규칙 V3 요구사항 3) - 기존 카탈로그 파일(서울·
    부산·제주 포함)은 이 기본 경로로 더는 덮어쓰지 않는다. 실제
    app/data/accommodations/<city>.json에 쓰는 유일한 방법은
    --apply-catalog(catalog_path/apply_catalog)뿐이다."""
    return LOCAL_ONLY_REPORTS_DIR / city / "accommodation_candidates.json"


def catalog_path(city: str) -> Path:
    """실제 카탈로그 파일 경로 - --apply-catalog에서만 쓴다."""
    return ACCOMMODATIONS_DIR / f"{city}.json"


def save_city_catalog(city: str, catalog: CityAccommodationCatalog) -> None:
    path = city_catalog_output_path(city)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(catalog.model_dump(), file, ensure_ascii=False, indent=2)
        file.write("\n")


def apply_catalog(city: str, catalog: CityAccommodationCatalog, *, replace_existing: bool) -> tuple[bool, str]:
    """app/data/accommodations/<city>.json에 실제로 쓴다 - 그 파일이 이미
    있으면 replace_existing=True가 아닌 한 거부하고 아무것도 쓰지 않는다
    (Gonny 공통 규칙 V3 요구사항 3 - 서울·부산·제주를 실수로 다시 만들지
    않기 위한 가드). Returns (썼는지 여부, 사람이 읽을 메시지)."""
    path = catalog_path(city)
    if path.exists() and not replace_existing:
        return False, f"{path}가 이미 있습니다 - 덮어쓰려면 --replace-existing을 추가하세요. 아무것도 쓰지 않았습니다."
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(catalog.model_dump(), file, ensure_ascii=False, indent=2)
        file.write("\n")
    return True, f"{path}에 썼습니다."


def load_catalog_from_report(city: str) -> tuple[CityAccommodationCatalog | None, list[str]]:
    """local_only/reports/<city>/accommodation_candidates.json을 읽어
    검증한다(네트워크 없음 - Gonny 공통 규칙 V4 요구사항 3, --apply-catalog
    --from-report). 하나라도 실패하면 (None, 이유 목록)을 돌려주고
    호출부는 아무것도 쓰지 않는다: 스키마 검증 -> city 값 일치 ->
    content_id 중복 없음 -> 좌표 있음 순으로 검사한다."""
    report_path = city_catalog_output_path(city)
    if not report_path.exists():
        return None, [f"{report_path}가 없습니다 - 먼저 --city {city}로 수집하세요."]

    payload = json.loads(report_path.read_text(encoding="utf-8"))
    try:
        catalog = CityAccommodationCatalog.model_validate(payload)
    except ValidationError as exc:
        return None, [f"스키마 검증 실패: {exc}"]

    errors: list[str] = []
    if catalog.city != city:
        errors.append(f"city 값이 일치하지 않습니다: 보고서={catalog.city!r}, --city={city!r}")

    content_ids = [accommodation.content_id for accommodation in catalog.accommodations]
    duplicate_ids = sorted({cid for cid in content_ids if cid is not None and content_ids.count(cid) > 1})
    if duplicate_ids:
        errors.append(f"content_id 중복: {duplicate_ids}")

    missing_coords = [
        accommodation.id
        for accommodation in catalog.accommodations
        if accommodation.latitude is None or accommodation.longitude is None
    ]
    if missing_coords:
        errors.append(f"좌표 없는 숙소: {missing_coords}")

    if errors:
        return None, errors
    return catalog, []


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="TourAPI contentTypeId=32(숙박) 후보를 도시별로 수집·선정한다."
    )
    parser.add_argument(
        "--city",
        choices=sorted(set(TOUR_API_AREA_CODE_BY_CITY) | set(CITY_CONFIGS)),
        default=None,
        help="도시 하나만 실행한다. 생략하면 기존처럼 서울·부산·제주 전체를 순회한다(결과는 로컬 리포트로만 쓴다).",
    )
    parser.add_argument(
        "--apply-catalog",
        action="store_true",
        help=(
            "결과를 app/data/accommodations/<city>.json에도 쓴다(--city 필수). "
            "그 파일이 이미 있으면 --replace-existing 없이는 거부한다."
        ),
    )
    parser.add_argument(
        "--replace-existing",
        action="store_true",
        help="--apply-catalog와 함께 - 이미 있는 app/data/accommodations/<city>.json을 덮어쓴다.",
    )
    parser.add_argument(
        "--from-report",
        action="store_true",
        help=(
            "--apply-catalog와 함께 - 네트워크를 쓰지 않고 이미 만들어진 "
            "local_only/reports/<city>/accommodation_candidates.json을 그대로 읽어 반영한다."
        ),
    )
    parser.add_argument(
        "--from-raw",
        action="store_true",
        help=(
            "--city 필수(구역을 배정할 방법이 없어 process_city_no_area가 저장한 원자료가 있는 도시 - "
            "전주 등) - 네트워크를 쓰지 않고 accommodation_raw.json과 상세 캐시로 구역 배정·선정을 해서 "
            "accommodation_candidates.json을 쓴다. --apply-catalog와 함께 쓰면 실제 카탈로그에도 반영한다."
        ),
    )
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    if args.apply_catalog and args.city is None:
        print("--apply-catalog는 --city와 함께 써야 합니다 - 아무것도 하지 않았습니다.")
        return
    if args.from_report and not args.apply_catalog:
        print("--from-report는 --apply-catalog와 함께 써야 합니다 - 아무것도 하지 않았습니다.")
        return
    if args.from_raw and args.city is None:
        print("--from-raw는 --city와 함께 써야 합니다 - 아무것도 하지 않았습니다.")
        return

    if args.from_report:
        catalog, errors = load_catalog_from_report(args.city)
        if errors:
            for error in errors:
                print(error)
            return
        written, message = apply_catalog(args.city, catalog, replace_existing=args.replace_existing)
        print(message)
        if not written:
            print("(실제 카탈로그 파일은 그대로입니다.)")
        return

    if args.from_raw:
        catalog, stats = select_from_raw(args.city)
        if "error" in stats:
            print(stats["error"])
            return
        save_city_catalog(args.city, catalog)
        print(f"=== {args.city} (--from-raw) ===")
        print(f"  report: {city_catalog_output_path(args.city)}")
        print(
            f"  원자료: {stats['raw_candidate_count']}건, "
            f"구역 배정 {stats['area_matched']}건(미배정 {stats['area_unresolved']}건)"
        )
        print(f"  선정: {stats['selected']}건(상세 미조회로 제외 {stats['detail_missing']}건)")
        if args.apply_catalog:
            written, message = apply_catalog(args.city, catalog, replace_existing=args.replace_existing)
            print(f"  --apply-catalog: {message}")
            if not written:
                print("  (실제 카탈로그 파일은 그대로입니다.)")
        return

    api_key = load_tour_api_key_from_env_file()
    if not api_key:
        print("TOUR_API_KEY not found in .env - aborting without touching any files.")
        return

    settings = Settings(tour_api_key=api_key)
    client = TourApiClient(settings)

    cities = [args.city] if args.city is not None else list(TOUR_API_AREA_CODE_BY_CITY)
    for city in cities:
        catalog, stats = process_city(client, city)

        if stats.get("no_area_resolution"):
            # 전주 J1 요구사항 3 - 구역이 없는 도시는 accommodation_
            # candidates.json을 쓰지 않는다(선정을 하지 않았으므로). 원자료
            # 저장·상세 조회 결과만 보고하고, 구역 확정 후 --from-raw로
            # 선정하라고 안내한다.
            print(f"=== {city} (구역 미배정) ===")
            print(f"  수집(areaBasedList2, contentTypeId=32, 전체 페이지): {stats['fetched']}")
            print(f"  유형 매칭: {stats['type_classified']}, 시군구 불일치 제외: {stats['signgu_mismatch_removed']}")
            print(f"  중복 제거: {stats['duplicates_removed']}, 원자료 저장: {stats['raw_candidate_count']}건")
            print(f"  원자료 경로: {stats['raw_path']}")
            print(
                f"  상세 조회: 캐시 {stats['detail_cached']}, 새로 받음 {stats['detail_fetched_new']}, "
                f"실패 {stats['detail_failed']}(다시 실행하면 이어서 받음)"
            )
            if stats["detail_rate_limited"]:
                print(
                    f"  NOTE: 상세 조회가 {MAX_CONSECUTIVE_DETAIL_FAILURES}건 연속 실패해 "
                    "호출 한도로 보고 멈췄습니다 - 그때까지 받은 결과만 캐시에 반영됐습니다. 다시 실행하면 이어서 받습니다."
                )
            print(f"  이 도시는 구역이 아직 없습니다 - 구역을 정한 뒤 --city {city} --from-raw로 선정하세요.")
            print()
            continue

        save_city_catalog(city, catalog)

        print(f"=== {city} ===")
        print(f"  report: {city_catalog_output_path(city)}")
        print(f"  fetched (areaBasedList2, contentTypeId=32, 전체 페이지): {stats['fetched']}")
        print(f"  area+type matched (our area vocabulary): {stats['area_matched']}")
        print(f"  duplicates removed (300m + name similarity): {stats['duplicates_removed']}")
        print(f"  selected: {stats['selected']}")
        print(
            f"  상세 조회: 캐시 {stats['detail_cached']}, 새로 받음 {stats['detail_fetched_new']}, "
            f"실패 {stats['detail_failed']}(다시 실행하면 이어서 받음)"
        )
        if stats["detail_rate_limited"]:
            print(
                f"  NOTE: 상세 조회가 {MAX_CONSECUTIVE_DETAIL_FAILURES}건 연속 실패해 "
                "호출 한도로 보고 멈췄습니다 - 그때까지 받은 결과만 반영됐습니다. 다시 실행하면 이어서 받습니다."
            )
        if stats["selected"] < MIN_SELECTED_PER_CITY:
            print(f"  NOTE: below the {MIN_SELECTED_PER_CITY} target - reported as-is, not padded.")

        type_counts: dict[str, int] = {}
        for accommodation in catalog.accommodations:
            type_counts[accommodation.accommodation_type] = type_counts.get(accommodation.accommodation_type, 0) + 1
        print(f"  accommodation_type distribution: {type_counts}")

        area_counts: dict[str, int] = {}
        for accommodation in catalog.accommodations:
            area_counts[accommodation.area] = area_counts.get(accommodation.area, 0) + 1
        print(f"  area distribution: {area_counts}")

        if args.apply_catalog:
            written, message = apply_catalog(city, catalog, replace_existing=args.replace_existing)
            print(f"  --apply-catalog: {message}")
            if not written:
                print("  (실제 카탈로그 파일은 그대로입니다.)")
        print()


if __name__ == "__main__":
    main()
