"""Adds 46 TourAPI-sourced Busan restaurants to app/data/destinations/busan.json
as new, inactive (is_active=false) PlaceData entries - these are the
restaurant_shortlist_busan_expansion.csv candidates (48 rows) collected by
scripts/collect_restaurant_candidates_busan.py, minus 2 cafes the user
confirmed cannot serve as a meal (content_id 3550346 그랜드하브,
2786008 다온나루). Google ratings were never researched for this batch
(unlike the Jeju restaurant batch) - google_rating/google_rating_count stay
None, which the rating-aware scoring bonus already treats as neutral (0),
not a penalty (verified against slot_scoring.google_rating_bonus_score
before writing this script).

All 46 rows' facts (name/addr1/content_id/lat/lng/firstmenu/fills_gap_place/
evidence_source) are embedded as NEW_RESTAURANTS below, generated once from
local_only/reports/restaurant_shortlist_busan_expansion.csv so this script
has no local_only runtime dependency - same reasoning as
add_tour_api_restaurants_jeju.py (the template for this script). The only
runtime dependency is the already-committed app/data/destinations/busan.json
itself (read to compute each candidate's area, run the dedup check, and
compute the reference field values).

Field rules (deterministic, nothing invented - same approach as
add_tour_api_restaurants_jeju.py):
- id: "busan-restaurant-tour-<content_id>" - shares the existing
  "busan-restaurant-" prefix (the 59 already-curated restaurants use
  "busan-restaurant-<area>-<slug>"), distinguished by the "tour-" marker so
  it never collides with a hand-curated id.
- activity_type: ["미식"] - these are restaurants, not attractions.
- budget_level/suitable_for/time_fit/pace/mobility/duration_hours/priority:
  no price_level or other per-place research exists for this batch (unlike
  Jeju, where price_level came from manual research), so every one of these
  fields is the most-common (list fields) or median (duration_hours/
  priority) value among the EXISTING busan restaurants that are food-tagged
  and meal_eligible (activity_type contains "미식" and meal_eligible is not
  False - the same "기존 부산 식당" definition the task gives for
  budget_level, applied uniformly to the rest for consistency), computed
  live from the catalog at run time (REFERENCE_FIELDS below), not hardcoded.
- area: the area of the single nearest existing Busan place (any place, not
  just restaurants) by haversine distance - EXCEPT when that disagrees with
  the candidate's own fills_gap_place's area, in which case the
  fills_gap_place's area is used instead (confirmed with the user for the
  2 cases this produced: 바보낙지 and 용궁해물야채쟁반짜장, both physically
  in Gijang-gun and meant to serve a Gijang-gun gap place, but whose single
  globally-nearest existing place happens to be "Skyline Luge Busan", which
  is tagged area=haeundae despite sitting right on the Gijang/Haeundae
  boundary). Every such disagreement is still reported (AREA_MISMATCHES
  in resolve_additions's return value) even though it's resolved
  automatically, so a future reviewer can see exactly where and why.
- summary: "{fills_gap_place} 인근, 대표 메뉴는 {firstmenu}" (or
  "{fills_gap_place} 인근 식당" if firstmenu is empty - none of the 46
  rows actually have an empty firstmenu, but the fallback is implemented
  per the task spec regardless). This is applied uniformly, including to
  브리타니 (the one cafe-fallback candidate the user chose to keep because
  it serves brunch) - no extra wording is appended for it, matching the
  task's explicit instruction not to.
- google_rating/google_rating_count: None - not researched for this batch.
- is_active: False always from this script's --apply - only --activate-added
  (a separate, idempotent run) flips is_active=True, and only for the ids
  this script itself added (busan-restaurant-tour-*), never touching any
  other record. Neither mode runs the other; running both in one invocation
  is rejected by argparse (mutually exclusive).
- mood/visual_feature: [] - no evidence basis to tag either (same as Jeju).

Dedup: before adding, each candidate is checked against the existing "기존
부산 식당"(activity_type에 "미식"이고 meal_eligible이 False가 아닌 곳, 55
곳) for <=300m distance AND difflib name-similarity >=0.45 - any match is
reported and NOT added. None of the 46 currently match.

Idempotent/additive-only: existing busan.json records (all 494 as of this
writing) are never modified by --apply - verified by comparing a sha256 of
every pre-existing record (by id) before and after the write, aborting
before writing if validation fails for any new record (PlaceData schema,
or a duplicate id/name among the new records or against an existing one).
Already-merged ids are skipped, not re-added. No network calls.

Usage:
    python scripts/add_busan_restaurants_expansion.py              # dry-run
    python scripts/add_busan_restaurants_expansion.py --apply       # write
    python scripts/add_busan_restaurants_expansion.py --activate-added --apply
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.schemas import PlaceData  # noqa: E402
from app.domains.rule_planner.services.constants import BUSAN_AREA_ROUTE_ORDER  # noqa: E402
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km  # noqa: E402

DESTINATIONS_DIR = PROJECT_ROOT / "app" / "data" / "destinations"
CITY = "busan"
JSON_PATH = DESTINATIONS_DIR / f"{CITY}.json"

RESTAURANT_ID_PREFIX = "busan-restaurant-"
NEW_ID_PREFIX = "busan-restaurant-tour-"
DEDUP_DISTANCE_KM = 0.3
DEDUP_NAME_SIMILARITY_THRESHOLD = 0.45
EXPECTED_NEW_RESTAURANT_COUNT = 46

# 수집 결과 48곳 중 식사가 안 되는 카페 2곳 - 기록용으로만 남기고 추가하지 않는다.
EXCLUDED_CANDIDATES = [
    {"name": "그랜드하브(GRAND HAV)", "content_id": "3550346", "reason": "카페 - 식사 불가"},
    {"name": "다온나루", "content_id": "2786008", "reason": "카페 - 식사 불가"},
]

# 46곳의 사실 - local_only/reports/restaurant_shortlist_busan_expansion.csv에서
# 그대로 생성(제외 2곳 제외). evidence_source는 기록용으로만 들고 있고
# build_new_place는 쓰지 않는다(브리타니의 summary도 다른 행과 똑같은
# 템플릿을 쓴다 - 과제가 명시한 대로 별도 문구를 붙이지 않는다).
NEW_RESTAURANTS: list[dict] = [
    {"name": "철마한우수목원", "addr1": "부산광역시 기장군 철마면 곰내길 308", "latitude": 35.2943538074, "longitude": 129.169311721, "content_id": "2852250", "firstmenu": "한우모듬", "fills_gap_place": "국립달음산자연휴양림", "evidence_source": ""},
    {"name": "해운대해물칼국수", "addr1": "부산광역시 기장군 장안읍 해맞이로 270", "latitude": 35.3220220198, "longitude": 129.2676929037, "content_id": "2852289", "firstmenu": "해물칼국수", "fills_gap_place": "임랑해수욕장", "evidence_source": ""},
    {"name": "미동암소정", "addr1": "부산광역시 기장군 철마면 미동길 19", "latitude": 35.2883099592, "longitude": 129.1708987183, "content_id": "2872395", "firstmenu": "생고기모듬", "fills_gap_place": "아홉산숲", "evidence_source": ""},
    {"name": "꺼먹동네", "addr1": "부산광역시 기장군 일광읍 문오성길 509", "latitude": 35.298547997, "longitude": 129.2595446354, "content_id": "850121", "firstmenu": "아나고 회", "fills_gap_place": "칠암항", "evidence_source": ""},
    {"name": "밤나무집", "addr1": "부산광역시 기장군 철마면 개좌로 763-25", "latitude": 35.2690173764, "longitude": 129.1487003269, "content_id": "2865941", "firstmenu": "추어탕", "fills_gap_place": "부산 치유의 숲", "evidence_source": ""},
    {"name": "풍원장시골밥상집", "addr1": "부산광역시 기장군 기장읍 기장해안로 250", "latitude": 35.1974101556, "longitude": 129.2232124556, "content_id": "2832642", "firstmenu": "돼지불고기정식", "fills_gap_place": "국립부산과학관", "evidence_source": ""},
    {"name": "바보낙지", "addr1": "부산광역시 기장군 기장읍 동암해안길 6", "latitude": 35.1949130176, "longitude": 129.2218930329, "content_id": "2845099", "firstmenu": "낙지볶음", "fills_gap_place": "오시리아 해안산책로", "evidence_source": ""},
    {"name": "용궁해물야채쟁반짜장", "addr1": "부산광역시 기장군 기장읍 기장해안로 208", "latitude": 35.1940032713, "longitude": 129.2207191826, "content_id": "850891", "firstmenu": "해물쟁반짜장", "fills_gap_place": "롯데월드 어드벤처 부산", "evidence_source": ""},
    {"name": "송정해녀집", "addr1": "부산광역시 기장군 공수해안길 57-2", "latitude": 35.1860096285, "longitude": 129.2133200952, "content_id": "2808104", "firstmenu": "해산물모듬", "fills_gap_place": "국립수산과학관", "evidence_source": ""},
    {"name": "제주항통갈치", "addr1": "부산광역시 기장군 공수2길 3-2", "latitude": 35.1861028359, "longitude": 129.2116665805, "content_id": "2844698", "firstmenu": "제주항스페셜", "fills_gap_place": "해동용궁사", "evidence_source": ""},
    {"name": "진품물회", "addr1": "부산광역시 기장군 기장읍 연화1길 65", "latitude": 35.2150026005, "longitude": 129.2236758504, "content_id": "2844643", "firstmenu": "물회", "fills_gap_place": "젖병등대", "evidence_source": ""},
    {"name": "고스락", "addr1": "부산광역시 기장군 장안읍 해맞이로 286", "latitude": 35.322138, "longitude": 129.269115, "content_id": "850018", "firstmenu": "돼지국밥", "fills_gap_place": "임랑해수욕장", "evidence_source": ""},
    {"name": "형제가든", "addr1": "부산광역시 기장군 철마면 석길길 16-6", "latitude": 35.2857321041, "longitude": 129.1648718248, "content_id": "2852301", "firstmenu": "생고기모듬", "fills_gap_place": "아홉산숲", "evidence_source": ""},
    {"name": "월화횟집", "addr1": "부산광역시 기장군 일광읍 문오성길 501-3", "latitude": 35.2982426937, "longitude": 129.2592904085, "content_id": "2872610", "firstmenu": "붕장어회", "fills_gap_place": "칠암항", "evidence_source": ""},
    {"name": "철마원조추어탕", "addr1": "부산광역시 기장군 철마면 개좌로 763", "latitude": 35.2683841323, "longitude": 129.1496613718, "content_id": "2875311", "firstmenu": "추어탕", "fills_gap_place": "부산 치유의 숲", "evidence_source": ""},
    {"name": "해풍가마솥", "addr1": "부산광역시 기장군 기장읍 연화1길 67", "latitude": 35.215202578, "longitude": 129.22364807, "content_id": "2759611", "firstmenu": "코스메뉴", "fills_gap_place": "국립부산과학관", "evidence_source": ""},
    {"name": "원조짚불곰장어 기장외가집", "addr1": "부산광역시 기장군 기장읍 공수2길 5-1", "latitude": 35.1857540735, "longitude": 129.2117535816, "content_id": "1805578", "firstmenu": "짚불곰장어", "fills_gap_place": "롯데월드 어드벤처 부산", "evidence_source": ""},
    {"name": "해변짚불곰장어", "addr1": "부산광역시 기장군 기장읍 공수2길 11", "latitude": 35.1853957788, "longitude": 129.2115647203, "content_id": "1805619", "firstmenu": "짚불곰장어", "fills_gap_place": "국립수산과학관", "evidence_source": ""},
    {"name": "기장종가집곰장어", "addr1": "부산광역시 기장군 기장읍 시랑리 571-4", "latitude": 35.1856346354, "longitude": 129.2113425121, "content_id": "2946078", "firstmenu": "짚불곰장어", "fills_gap_place": "해동용궁사", "evidence_source": ""},
    {"name": "고향연화", "addr1": "부산광역시 기장군 기장읍 연화길 33-8", "latitude": 35.2172003907, "longitude": 129.2245697189, "content_id": "2785272", "firstmenu": "스페셜 안심 카츠", "fills_gap_place": "젖병등대", "evidence_source": ""},
    {"name": "황토마루", "addr1": "부산광역시 기장군 정관읍 병산1길 74-18", "latitude": 35.3429147479, "longitude": 129.1928139784, "content_id": "2853031", "firstmenu": "황토마루 자유이용권", "fills_gap_place": "바모스승마클럽", "evidence_source": ""},
    {"name": "만선해물탕", "addr1": "부산광역시 기장군 구연로 18-8", "latitude": 35.3216704073, "longitude": 129.1810766062, "content_id": "2853079", "firstmenu": "만선해물탕", "fills_gap_place": "소두방공원", "evidence_source": ""},
    {"name": "부산조개창고", "addr1": "부산광역시 기장군 정관읍 구연3로 17", "latitude": 35.3214426643, "longitude": 129.181571014, "content_id": "2853131", "firstmenu": "무한리필", "fills_gap_place": "정관박물관", "evidence_source": ""},
    {"name": "가야포차선지국", "addr1": "부산광역시 기장군 정관읍 정관8로 28", "latitude": 35.3222845911, "longitude": 129.1788639361, "content_id": "2778443", "firstmenu": "선지국밥", "fills_gap_place": "윗골공원", "evidence_source": ""},
    {"name": "브리타니", "addr1": "부산광역시 강서구 가덕해안로 663 (천성동)", "latitude": 35.0375815671, "longitude": 128.8128719869, "content_id": "2847969", "firstmenu": "클래식 베녜", "fills_gap_place": "가덕도", "evidence_source": "카페 대체 후보 - 식사 적합성 확인 필요"},
    {"name": "초원농원", "addr1": "부산광역시 사상구 낙동대로 1498 주식회사 국제식품", "latitude": 35.1922351334, "longitude": 128.9829191816, "content_id": "1280921", "firstmenu": "왕갈비탕", "fills_gap_place": "대저생태공원", "evidence_source": ""},
    {"name": "사천게장집", "addr1": "부산광역시 사상구 낙동대로1518번길 27 (삼락동)", "latitude": 35.1934916281, "longitude": 128.9855682203, "content_id": "2785277", "firstmenu": "간장양념게장+재첩국", "fills_gap_place": "대저생태공원", "evidence_source": ""},
    {"name": "푸디1354", "addr1": "부산광역시 강서구 가락대로 1354 (봉림동)", "latitude": 35.1855710768, "longitude": 128.9029178872, "content_id": "2869249", "firstmenu": "특수모듬세트", "fills_gap_place": "두루팜", "evidence_source": ""},
    {"name": "장룡수산 본점", "addr1": "부산광역시 강서구 낙동남로 749 (녹산동)", "latitude": 35.1214496572, "longitude": 128.8965341924, "content_id": "2872496", "firstmenu": "민물장어 소금구이", "fills_gap_place": "부산자원순환협력센터", "evidence_source": ""},
    {"name": "박가네순두부", "addr1": "부산광역시 강서구 신호일로98번길 91 (신호동)", "latitude": 35.0807891429, "longitude": 128.87619968, "content_id": "2872574", "firstmenu": "박가네순두부", "fills_gap_place": "신호공원", "evidence_source": ""},
    {"name": "강호중마라도물회", "addr1": "부산광역시 강서구 녹산화전로 283 (녹산동)", "latitude": 35.1119654626, "longitude": 128.8722212431, "content_id": "2872626", "firstmenu": "마라도물회", "fills_gap_place": "화전공원", "evidence_source": ""},
    {"name": "정원오리촌", "addr1": "부산광역시 강서구 명지오션시티10로 127 (명지동)", "latitude": 35.0869029849, "longitude": 128.9099027967, "content_id": "2911100", "firstmenu": "오리소금구이", "fills_gap_place": "낙동아트센터", "evidence_source": ""},
    {"name": "합천일류돼지국밥", "addr1": "부산광역시 사상구 광장로 34", "latitude": 35.1622969434, "longitude": 128.9802313714, "content_id": "2911217", "firstmenu": "고기국밥", "fills_gap_place": "삼락생태공원", "evidence_source": ""},
    {"name": "툇마루", "addr1": "부산광역시 북구 금곡대로285번길 81 (화명동)", "latitude": 35.2342053444, "longitude": 129.0090032538, "content_id": "2838889", "firstmenu": "툇마루 한상세트", "fills_gap_place": "화명생태공원", "evidence_source": ""},
    {"name": "해물왕창칼국수", "addr1": "부산광역시 사상구 사상로 316 (덕포동)", "latitude": 35.1726983453, "longitude": 128.9837661395, "content_id": "2853156", "firstmenu": "해물칼국수", "fills_gap_place": "삼락생태공원", "evidence_source": ""},
    {"name": "신라농원", "addr1": "부산광역시 북구 기찰로 7 (덕천동)", "latitude": 35.2116726427, "longitude": 129.0059659703, "content_id": "2869439", "firstmenu": "즉석 철판돼지갈비", "fills_gap_place": "화명생태공원", "evidence_source": ""},
    {"name": "만드리곤드레밥", "addr1": "부산광역시 강서구 공항앞길85번길 13", "latitude": 35.1772224436, "longitude": 128.9523502271, "content_id": "2939476", "firstmenu": "돌솥 곤드레 정식", "fills_gap_place": "삼락수상레포츠타운", "evidence_source": ""},
    {"name": "부전돼지국밥", "addr1": "부산광역시 사상구 사상로 214", "latitude": 35.1641940107, "longitude": 128.9839087537, "content_id": "1855868", "firstmenu": "돼지국밥", "fills_gap_place": "사상생활사박물관", "evidence_source": ""},
    {"name": "초함", "addr1": "부산광역시 부산진구 성지로 101 (초읍동)", "latitude": 35.1791980283, "longitude": 129.0523488679, "content_id": "2865403", "firstmenu": "유황오리백숙", "fills_gap_place": "성지곡수원지", "evidence_source": ""},
    {"name": "주문진 막국수", "addr1": "부산광역시 동래구 사직로58번길 8 (사직동)", "latitude": 35.1960005813, "longitude": 129.0595347924, "content_id": "2838820", "firstmenu": "막국수", "fills_gap_place": "부산 어린이대공원", "evidence_source": ""},
    {"name": "엄마손팥칼국수", "addr1": "부산광역시 부산진구 동평로44번길 62-14", "latitude": 35.1636811397, "longitude": 129.0352234262, "content_id": "2938788", "firstmenu": "팥칼국수", "fills_gap_place": "삼광사", "evidence_source": ""},
    {"name": "금강만두", "addr1": "부산광역시 동래구 사직북로5번길 11", "latitude": 35.1961222312, "longitude": 129.060245193, "content_id": "2852685", "firstmenu": "충무세트", "fills_gap_place": "부산 어린이대공원", "evidence_source": ""},
    {"name": "남성관", "addr1": "부산광역시 부산진구 백양대로136번길 51", "latitude": 35.1621923982, "longitude": 129.0337263849, "content_id": "574250", "firstmenu": "짜장면", "fills_gap_place": "삼광사", "evidence_source": ""},
    {"name": "개금밀면", "addr1": "부산광역시 부산진구 가야공원로14번길 88-8 (개금동)", "latitude": 35.1524120806, "longitude": 129.0250732334, "content_id": "2784321", "firstmenu": "물밀면", "fills_gap_place": "개금벚꽃길", "evidence_source": ""},
    {"name": "한우고집 부산가야본점", "addr1": "부산광역시 부산진구 엄광로 134 (가야동)", "latitude": 35.1474261291, "longitude": 129.0294941326, "content_id": "3486625", "firstmenu": "한우특모둠", "fills_gap_place": "한국신발관", "evidence_source": ""},
    {"name": "공원집", "addr1": "부산광역시 부산진구 가야공원로 83-12 (가야동)", "latitude": 35.1456784239, "longitude": 129.0290568117, "content_id": "2869241", "firstmenu": "오리불고기", "fills_gap_place": "가야공원", "evidence_source": ""},
]


def validate_embedded_data() -> None:
    """(요구사항 1) 내장 데이터 자체의 자기 검증 - 행 수가 46이 아니거나
    제외 대상 2곳의 content_id가 섞여 있으면 즉시 멈춘다."""
    if len(NEW_RESTAURANTS) != EXPECTED_NEW_RESTAURANT_COUNT:
        raise ValueError(f"NEW_RESTAURANTS는 {EXPECTED_NEW_RESTAURANT_COUNT}곳이어야 하는데 {len(NEW_RESTAURANTS)}곳입니다.")
    excluded_content_ids = {c["content_id"] for c in EXCLUDED_CANDIDATES}
    leaked = [c["name"] for c in NEW_RESTAURANTS if c["content_id"] in excluded_content_ids]
    if leaked:
        raise ValueError(f"제외 대상 content_id가 NEW_RESTAURANTS에 섞여 있습니다: {leaked}")
    content_ids = [c["content_id"] for c in NEW_RESTAURANTS]
    if len(content_ids) != len(set(content_ids)):
        raise ValueError("NEW_RESTAURANTS 안에 중복된 content_id가 있습니다.")


def load_catalog() -> dict:
    with JSON_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_catalog(catalog: dict) -> None:
    with JSON_PATH.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write("\n")


def most_common_value(values: list) -> object:
    return Counter(tuple(v) if isinstance(v, list) else v for v in values).most_common(1)[0][0]


def compute_reference_fields(places: list[dict]) -> dict:
    """(요구사항 2) "기존 부산 식당"(activity_type에 "미식"이 있고
    meal_eligible이 False가 아닌 곳) 중 최빈값/중앙값 - 실행 시점에
    카탈로그에서 계산한다."""
    restaurants = [p for p in places if "미식" in p.get("activity_type", []) and p.get("meal_eligible", True)]
    return {
        "budget_level": list(most_common_value([p["budget_level"] for p in restaurants])),
        "suitable_for": list(most_common_value([p["suitable_for"] for p in restaurants])),
        "time_fit": list(most_common_value([p["time_fit"] for p in restaurants])),
        "pace": list(most_common_value([p["pace"] for p in restaurants])),
        "mobility": list(most_common_value([p["mobility"] for p in restaurants])),
        "duration_hours": int(statistics.median(p["duration_hours"] for p in restaurants)),
        "priority": int(statistics.median(p["priority"] for p in restaurants)),
    }


def nearest_area(lat: float, lng: float, places: list[dict]) -> tuple[str, float]:
    coords = [(p["latitude"], p["longitude"], p["area"]) for p in places if p.get("latitude") is not None]
    nearest = min(coords, key=lambda t: haversine_distance_km(lat, lng, t[0], t[1]))
    return nearest[2], haversine_distance_km(lat, lng, nearest[0], nearest[1])


def resolve_candidate_area(candidate: dict, places: list[dict]) -> tuple[str, float, dict | None]:
    """(요구사항 2) 전역 최근접 장소의 area를 기본값으로 쓰되, 그 값이
    fills_gap_place 자신의 area와 다르면 fills_gap_place의 area로
    대체한다(사용자 확인 완료 - 바보낙지/용궁해물야채쟁반짜장이 기장 경계의
    haeundae 태그 장소에 더 가까워 생긴 불일치). 어느 쪽이든 불일치
    자체는 mismatch로 돌려줘서 보고에 남긴다.

    Returns (area, nearest_dist_km, mismatch_or_None)."""
    nearest_area_value, dist_km = nearest_area(candidate["latitude"], candidate["longitude"], places)

    fills_gap_place_matches = [p for p in places if p["name"] == candidate["fills_gap_place"]]
    if len(fills_gap_place_matches) != 1:
        raise ValueError(
            f"{candidate['name']}: fills_gap_place {candidate['fills_gap_place']!r}가 "
            f"busan.json에서 정확히 1곳으로 안 찾아집니다(찾은 곳: {len(fills_gap_place_matches)}곳)."
        )
    gap_place_area = fills_gap_place_matches[0]["area"]

    if nearest_area_value == gap_place_area:
        return nearest_area_value, dist_km, None

    mismatch = {
        "name": candidate["name"],
        "content_id": candidate["content_id"],
        "fills_gap_place": candidate["fills_gap_place"],
        "nearest_area": nearest_area_value,
        "fills_gap_place_area": gap_place_area,
        "resolved_area": gap_place_area,
    }
    return gap_place_area, dist_km, mismatch


def find_dedup_match(candidate: dict, restaurants: list[dict]) -> dict | None:
    for existing in restaurants:
        if existing.get("latitude") is None:
            continue
        distance_km = haversine_distance_km(candidate["latitude"], candidate["longitude"], existing["latitude"], existing["longitude"])
        if distance_km > DEDUP_DISTANCE_KM:
            continue
        similarity = difflib.SequenceMatcher(None, candidate["name"], existing["name"]).ratio()
        if similarity >= DEDUP_NAME_SIMILARITY_THRESHOLD:
            return {"existing_name": existing["name"], "existing_id": existing["id"], "distance_km": round(distance_km, 3), "similarity": round(similarity, 3)}
    return None


def build_new_place(candidate: dict, reference: dict, area: str) -> dict:
    firstmenu = candidate.get("firstmenu") or ""
    summary = (
        f"{candidate['fills_gap_place']} 인근, 대표 메뉴는 {firstmenu}"
        if firstmenu
        else f"{candidate['fills_gap_place']} 인근 식당"
    )
    return {
        "id": f"{NEW_ID_PREFIX}{candidate['content_id']}",
        "name": candidate["name"],
        "activity_type": ["미식"],
        "budget_level": list(reference["budget_level"]),
        "suitable_for": list(reference["suitable_for"]),
        "time_fit": list(reference["time_fit"]),
        "area": area,
        "duration_hours": reference["duration_hours"],
        "priority": reference["priority"],
        "pace": list(reference["pace"]),
        "mobility": list(reference["mobility"]),
        "summary": summary,
        "latitude": candidate["latitude"],
        "longitude": candidate["longitude"],
        "content_id": candidate["content_id"],
        "google_rating": None,
        "google_rating_count": None,
        "is_active": False,
        "mood": [],
        "visual_feature": [],
    }


def resolve_additions(catalog: dict) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Pure (no file I/O) resolution - returns (to_add, already_merged,
    dedup_skipped, area_mismatches)."""
    places = catalog["places"]
    existing_ids = {p["id"] for p in places}
    existing_content_ids = {p["content_id"] for p in places if p.get("content_id")}
    restaurants = [p for p in places if "미식" in p.get("activity_type", []) and p.get("meal_eligible", True)]
    reference = compute_reference_fields(places)

    to_add: list[dict] = []
    already_merged: list[dict] = []
    dedup_skipped: list[dict] = []
    area_mismatches: list[dict] = []

    for candidate in NEW_RESTAURANTS:
        new_id = f"{NEW_ID_PREFIX}{candidate['content_id']}"
        if new_id in existing_ids or candidate["content_id"] in existing_content_ids:
            already_merged.append({"name": candidate["name"], "id": new_id})
            continue
        dup = find_dedup_match(candidate, restaurants)
        if dup is not None:
            dedup_skipped.append({"name": candidate["name"], "match": dup})
            continue
        area, dist_km, mismatch = resolve_candidate_area(candidate, places)
        if area not in BUSAN_AREA_ROUTE_ORDER:
            raise ValueError(f"{candidate['name']}: 계산된 area {area!r}가 BUSAN_AREA_ROUTE_ORDER에 없습니다.")
        if mismatch is not None:
            area_mismatches.append(mismatch)
        place = build_new_place(candidate, reference, area)
        to_add.append(place)
        print(f"  {candidate['name']:24s} -> area={area:10s} (nearest existing place {dist_km:.2f}km), id={place['id']}")

    return to_add, already_merged, dedup_skipped, area_mismatches


def validate_before_write(catalog: dict, to_add: list[dict]) -> list[str]:
    """(요구사항 4) PlaceData 검증 + 중복 id·이름 검사 - 하나라도 실패하면
    (빈 리스트가 아니면) 아무것도 쓰지 않는다. 오류 메시지 목록을 돌려준다."""
    errors: list[str] = []
    existing_ids = {p["id"] for p in catalog["places"]}
    existing_names = {p["name"] for p in catalog["places"]}

    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for place in to_add:
        try:
            PlaceData.model_validate(place)
        except Exception as exc:  # noqa: BLE001 - 어떤 검증 실패든 보고 대상
            errors.append(f"{place.get('name')}({place.get('id')}): PlaceData 검증 실패 - {exc}")
        if place["id"] in existing_ids:
            errors.append(f"{place['name']}: id {place['id']!r}가 이미 카탈로그에 있습니다.")
        if place["id"] in seen_ids:
            errors.append(f"{place['name']}: id {place['id']!r}가 추가 목록 안에서 중복됩니다.")
        seen_ids.add(place["id"])
        if place["name"] in existing_names:
            errors.append(f"{place['name']}: 이름이 이미 카탈로그에 있습니다.")
        if place["name"] in seen_names:
            errors.append(f"{place['name']}: 이름이 추가 목록 안에서 중복됩니다.")
        seen_names.add(place["name"])

    return errors


def hash_places_by_id(places: list[dict]) -> dict[str, str]:
    return {
        p["id"]: hashlib.sha256(json.dumps(p, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        for p in places
    }


def activate_added(catalog: dict) -> int:
    """(요구사항 4) 이 스크립트가 추가한 id(busan-restaurant-tour-*)만
    is_active=True로 바꾼다 - 다른 레코드는 절대 건드리지 않는다."""
    changed = 0
    for place in catalog["places"]:
        if place["id"].startswith(NEW_ID_PREFIX) and not place.get("is_active", True):
            place["is_active"] = True
            changed += 1
    return changed


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--activate-added",
        action="store_true",
        help=(
            "추가 모드(기본) 대신 활성화 모드로 실행한다 - 이 스크립트가 이미 추가한 "
            "id(busan-restaurant-tour-*)만 is_active=true로 바꾸고, 다른 레코드는 건드리지 않는다. "
            "추가 모드와 함께 쓸 수 없다(--activate-added는 그 자체로 추가 모드를 대체한다)."
        ),
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="실제로 busan.json에 쓴다(추가 모드는 46곳 추가, 활성화 모드는 is_active 반영). 기본은 두 모드 모두 dry-run.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    validate_embedded_data()
    args = parse_args(argv)
    catalog = load_catalog()
    before_count = len(catalog["places"])

    if args.activate_added:
        changed = activate_added(catalog)
        print(f"=== {CITY}: --activate-added 모드 ({'apply' if args.apply else 'dry-run'}) ===")
        print(f"활성화 대상(busan-restaurant-tour-* 중 비활성): {changed}곳")
        if not args.apply:
            print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
            return
        save_catalog(catalog)
        print(f"전체 장소 수: {before_count}(변동 없음), 활성화 반영: {changed}곳")
        return

    before_hashes = hash_places_by_id(catalog["places"])

    print(f"=== {CITY}: 신규 식당 {len(NEW_RESTAURANTS)}곳 후보 검토 ===")
    to_add, already_merged, dedup_skipped, area_mismatches = resolve_additions(catalog)

    if dedup_skipped:
        print("\n중복으로 건너뜀:")
        for row in dedup_skipped:
            print(f"  {row['name']} -> {row['match']}")

    if already_merged:
        print(f"\n이미 병합됨(건너뜀): {len(already_merged)}건")

    if area_mismatches:
        print("\narea 불일치(전역 최근접 장소 vs fills_gap_place 자신의 area - fills_gap_place 쪽을 썼다):")
        for row in area_mismatches:
            print(
                f"  {row['name']}: nearest_area={row['nearest_area']}, "
                f"fills_gap_place={row['fills_gap_place']}(area={row['fills_gap_place_area']}) -> {row['resolved_area']}"
            )

    if not args.apply:
        fills_gap_place_by_content_id = {c["content_id"]: c["fills_gap_place"] for c in NEW_RESTAURANTS}
        print(f"\n[dry-run] 추가될 {len(to_add)}곳:")
        for place in to_add:
            fills_gap_place = fills_gap_place_by_content_id.get(place["content_id"], "")
            print(f"  {place['id']:36s} {place['name']:20s} area={place['area']:10s} fills_gap_place={fills_gap_place}")
        print("\n--apply 없이 실행했으므로 파일에는 아무것도 쓰지 않았습니다.")
        return

    errors = validate_before_write(catalog, to_add)
    if errors:
        print("\n검증 실패 - 아무것도 쓰지 않습니다:")
        for error in errors:
            print(f"  - {error}")
        raise SystemExit(1)

    if to_add:
        catalog["places"].extend(to_add)
        save_catalog(catalog)

    after_catalog = load_catalog()
    after_hashes = hash_places_by_id(after_catalog["places"])
    changed_existing = [pid for pid, h in before_hashes.items() if after_hashes.get(pid) != h]
    if changed_existing:
        raise SystemExit(f"기존 레코드가 변경됐습니다(해시 불일치): {changed_existing}")

    after_count = len(after_catalog["places"])
    print(f"\n추가: {len(to_add)}건, 중복 건너뜀: {len(dedup_skipped)}건, 이미 병합됨: {len(already_merged)}건")
    print(f"전체 장소 수: {before_count} -> {after_count}")
    print(f"기존 레코드 해시 검증: 변경 없음 확인({len(before_hashes)}건)")
    print(f"제외 대상(식사 불가 카페, 추가 대상 아님): {len(EXCLUDED_CANDIDATES)}건 - {[c['name'] for c in EXCLUDED_CANDIDATES]}")


if __name__ == "__main__":
    main()
