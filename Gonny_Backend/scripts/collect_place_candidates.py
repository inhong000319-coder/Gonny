"""부산(기본)·서울 TourAPI 관광 활동 후보 장소를 읽기 전용으로 수집해
중간 산출물(JSON)을 local_only/reports/에 만든다 - destinations/*.json
카탈로그는 이 스크립트에서 전혀 수정하지 않는다. 수집·중간 산출물
생성까지만 하는 1단계 스크립트다.

배경: 부산 활동 후보가 25곳뿐이라 recommended_max_days가 8일로 짧다
(compute_recommended_max_days 참고). 이 스크립트가 만든 결과(신규 후보/
기존 중복/제외 사유/area 제안/품질 플래그)는 사람이 검토한 뒤 실제
카탈로그 반영 여부를 결정하는 원재료다.

서울(2026-12-04 추가)은 --list-only로 유형별 totalCount와 구별 후보
분포부터 먼저 보는 탐색 단계다. 좌표 범위(SEOUL_BOUNDS)·area 제안
(SEOUL_AREA_SUGGESTION_KEYWORDS, 시군구 코드 없이 addr1 키워드만 씀)·
품질 플래그(서울 전용 비관광 패턴 추가)·유형별 수집 상한
(CITY_COLLECTION_CONFIG["seoul"]["default_max_per_type"])이 부산과
다르다 - 자세한 내용은 각 상수·함수의 docstring 참고. 도시별 설정은
CITY_COLLECTION_CONFIG 한 곳에 모여 있다.

지역 파라미터: areaCode가 아니라 lDongRegnCd(법정동 시도 코드)를 쓴다 -
scripts/diagnose_area_based_list.py로 실제 호출해 확인한 결과, 부산
areaCode=6은 contentTypeId별 totalCount가 15/4/12/3 수준으로 극히
일부만 반환하지만 lDongRegnCd=26은 348/129/61/987을 반환한다(areaCode는
areacode 필드가 빈 레코드를 조용히 빠뜨리는 기존에 알려진 문제).

수집 대상: contentTypeId 12(관광지)·14(문화시설)·28(레포츠)·38(쇼핑).
39(음식점)·32(숙박)는 수집하지 않는다. 관광지/문화시설/레포츠는 totalCount
전체를, 쇼핑은 조회순 상위 60건을 목표로 한다 - totalCount를 먼저 알아낸
뒤 한 번의 큰 호출로 받고, 응답이 목표보다 적으면(서버 상한 가능성)
작은 페이지 크기로 페이지네이션 폴백한다. arrange="P" 정렬이 페이지를
넘기면 불안정해 같은 항목이 여러 페이지에 또 나올 수 있어, 어느 경로든
수집 후 contentid 기준 중복 제거를 항상 적용한다.

2단계 구조:
  1단계(목록): areaBasedList2 수집 + 좌표/범위 필터 + 기존 카탈로그 중복
    판정 + 품질 플래그 부여 + suggested_area 제안. 상세 호출 없음.
  2단계(상세): 중복·제외·품질 플래그가 있는 후보를 제외한 나머지에
    대해서만 detailIntro2/detailCommon2를 호출한다. 응답은
    local_only/reports/place_detail_cache_busan.json에 contentid별로
    캐시해 재실행 시 이미 받은 건 다시 호출하지 않는다(재개 가능).

Usage:
    python scripts/diagnose_area_based_list.py --help
    python scripts/collect_place_candidates.py --city busan
    python scripts/collect_place_candidates.py --city busan --list-only
    python scripts/collect_place_candidates.py --city busan --out local_only/reports/my_run.json
    python scripts/collect_place_candidates.py --city seoul --list-only
    python scripts/collect_place_candidates.py --city seoul --max-per-type "12=600,14=400,28=150,38=100"
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

# Windows 콘솔은 리다이렉트 시 cp949로 기본 인코딩되어 한글이 깨진다.
sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.core.settings import Settings  # noqa: E402
from app.domains.rule_planner.services.policies.city.jeju_zones import nearest_zone  # noqa: E402
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km  # noqa: E402
from app.services.external_clients import (  # noqa: E402
    DETAIL_INTRO_HOURS_FIELDS_BY_CONTENT_TYPE,
    TOUR_API_LDONG_REGN_CD_BY_CITY,
    TourApiClient,
    _collapse_whitespace,
    _normalize_tour_api_title,
)
from place_expansion.city_config import CITY_CONFIGS, get_city_config  # noqa: E402

DESTINATIONS_DIR = PROJECT_ROOT / "app" / "data" / "destinations"
ENV_FILE = REPO_ROOT / ".env"
DEFAULT_OUT_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_candidates_busan_raw.json"
DETAIL_CACHE_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_detail_cache_busan.json"

REQUEST_INTERVAL_SECONDS = 0.2
MAX_RETRIES_ON_API_ERROR = 5
RETRY_BACKOFF_SECONDS = 2.0
PAGE_SIZE = 100
DUPLICATE_DISTANCE_M = 300.0

# 수집 대상 contentTypeId - 39(음식점)·32(숙박)는 요구사항상 제외한다.
COLLECT_CONTENT_TYPE_LABELS: dict[str, str] = {
    "12": "관광지",
    "14": "문화시설",
    "28": "레포츠",
    "38": "쇼핑",
}

# 쇼핑(38)만 totalCount 전체가 아니라 조회순 상위 N건을 목표로 한다 -
# 987건 대부분이 약국·이불가게 같은 동네 상점이라(그중 상당수는 아래
# LCLS_SYSTM2_FLAG_RULES로도 걸러진다) 전체를 받을 필요가 없다.
SHOPPING_FIXED_TARGET = 60

# totalCount 확인 호출이 재시도까지 전부 실패했을 때만 쓰는 안전망 - 이
# 값이 실제 목표가 아니라, "totalCount를 아예 모를 때 그래도 뭔가는
# 받아야 한다"는 최후의 수단이다(쇼핑은 SHOPPING_FIXED_TARGET 자체가
# 이미 이 역할을 하므로 여기 없다).
FALLBACK_TARGET_IF_PROBE_FAILS: dict[str, int] = {
    "12": 120,
    "14": 60,
    "28": 40,
}

# 부산 대략 범위(작업 지시 Context 기준) - 이 범위 밖 좌표는 주소 오류나
# 다른 지역 체인점 등 실제로는 부산이 아닌 레코드로 보고 제외한다.
BUSAN_BOUNDS = {"lat_min": 34.9, "lat_max": 35.4, "lng_min": 128.7, "lng_max": 129.4}

# addr1 키워드 -> 기존 destinations/busan.json의 6개 area(nampo/songdo/
# haeundae/gwangalli/centum/dongnae) 제안용 매핑표 - lDongSignguCd가 없을
# 때만 쓰는 폴백이다(주 판정 기준은 아래 SIGUNGU_CODE_TO_AREA). scripts/
# fetch_accommodation_catalog.py의 AREA_MATCH_KEYWORDS["busan"]과 같은
# 키워드를 쓴다 - 엔진 코드가 아니라 이 스크립트 안의 제안용 표이므로
# 사람이 쉽게 고칠 수 있게 여기 그대로 둔다. 우선순위는 딕셔너리 순서
# (먼저 일치하는 키를 쓴다).
BUSAN_AREA_SUGGESTION_KEYWORDS: dict[str, list[str]] = {
    "nampo": ["남포"],
    "songdo": ["송도"],
    "gwangalli": ["광안리", "광안"],
    "haeundae": ["해운대"],
    "dongnae": ["동래"],
    "centum": ["센텀"],
}
AREA_NEEDS_REVIEW_NOTE = "새 area 필요 여부 검토"

# lDongSignguCd(시군구 코드) -> 한글 구/군 이름 - 작업 지시 Context의 16개
# 전부를 담아, area 매핑 성공 여부와 무관하게 sigungu_name에 항상 사람이
# 읽을 수 있는 이름을 남긴다.
SIGUNGU_NAME_BY_CODE: dict[str, str] = {
    "110": "중구",
    "140": "서구",
    "170": "동구",
    "200": "영도구",
    "230": "부산진구",
    "260": "동래구",
    "290": "남구",
    "320": "북구",
    "350": "해운대구",
    "380": "사하구",
    "410": "금정구",
    "440": "강서구",
    "470": "연제구",
    "500": "수영구",
    "530": "사상구",
    "710": "기장군",
}

# lDongSignguCd -> 기존 6개 area(구 단위 추정 - suggest_area가 돌려주는
# area_mapping="sigungu"로도 표시한다). "centum"은 해운대구(350) 안에
# 있지만 "haeundae"와 같은 구라서 시군구 코드만으로는 구분하지 않는다
# (요구사항 6: "센텀 vs 해운대처럼 나뉘는 경우는 판단하지 말고 구 단위
# 후보만 표시"). centum은 lDongSignguCd가 없을 때의 주소 키워드 폴백
# (BUSAN_AREA_SUGGESTION_KEYWORDS)에서만 쓰인다. 나머지 구(230 부산진구·
# 710 기장군·320 북구·440 강서구·530 사상구·470 연제구 등)는 이 표에
# 없으므로 suggested_area=None, area_note=AREA_NEEDS_REVIEW_NOTE로 남는다.
SIGUNGU_CODE_TO_AREA: dict[str, str] = {
    "110": "nampo",  # 중구 - 남포동
    "140": "songdo",  # 서구 - 송도해수욕장
    "170": "nampo",  # 동구
    "200": "nampo",  # 영도구
    "290": "gwangalli",  # 남구
    "350": "haeundae",  # 해운대구(센텀시티 포함, 구분하지 않음)
    "380": "songdo",  # 사하구
    "260": "dongnae",  # 동래구
    "410": "dongnae",  # 금정구
    "500": "gwangalli",  # 수영구 - 광안리해수욕장
}

# 품질 플래그 판정용 제목 패턴 - 삭제하지 않고 flags 배열로만 표시한다
# (요구사항 5). "등"으로 열려 있던 목록이라 같은 범주의 가까운 동의어를
# 몇 개 더 넣었지만, 의도적으로 좁게 유지했다 - 과도하게 넓히면 진짜
# 관광 후보까지 오검출할 수 있어서다.
NON_TOURIST_SUSPECT_PATTERNS = ["주식회사", "(주)", "약국", "안경", "부동산", "의원", "병원", "치과", "한의원", "공인중개사"]
LODGING_LIKE_PATTERNS = ["캠핑", "글램핑", "카라반", "펜션", "오토캠핑", "민박"]
FOOD_STREET_LIKE_PATTERNS = ["먹자골목", "맛집", "식당가", "포장마차"]
SPORTS_FACILITY_LIKE_PATTERNS = ["골프", "컨트리클럽", "수련원", "수련관", "야영장"]

QUALITY_FLAG_PATTERNS: dict[str, list[str]] = {
    "non_tourist_suspect": NON_TOURIST_SUSPECT_PATTERNS,
    "lodging_like": LODGING_LIKE_PATTERNS,
    "food_street_like": FOOD_STREET_LIKE_PATTERNS,
    "sports_facility_like": SPORTS_FACILITY_LIKE_PATTERNS,
}

# (contentTypeId, lclsSystm2) -> 플래그. 제목 패턴과 달리 TourAPI의 새
# 분류 코드로 판정한다(요구사항 2) - 쇼핑 27곳 중 17곳이 SH04(백화점 내
# 브랜드 매장)였던 걸 확인하고 추가했다. SH05(지하도상가)·SH06(거리·시장)은
# 유용하다고 판단해 플래그를 붙이지 않는다.
LCLS_SYSTM2_FLAG_RULES: list[tuple[str, str, str]] = [
    ("38", "SH04", "brand_store"),  # 쇼핑 - 백화점 내 브랜드 매장
    ("28", "AC05", "campground"),  # 레포츠 - 캠핑장
    ("28", "VE10", "public_facility"),  # 레포츠 - 수련관·경기장
    ("14", "VE09", "public_facility"),  # 문화시설 - 도서관
]

# --- 서울 확장 (2026-12-04) --------------------------------------------------
# 서울 대략 범위 - 작업 지시 Context 기준. 이 범위 밖 좌표는 부산과 같은
# 방식으로 제외한다(exclude_reason만 도시별 문구로 구분).
SEOUL_BOUNDS = {"lat_min": 37.41, "lat_max": 37.72, "lng_min": 126.76, "lng_max": 127.19}

# addr1 키워드 -> 기존 destinations/seoul.json의 13개 area 제안용 매핑표.
# 서울은 부산과 달리 lDongSignguCd(시군구 코드)를 기억에서 하드코딩하지
# 않는다(작업 지시 요구사항 3) - 이 표가 서울의 유일한 area 제안 경로다.
# 키워드로 안 잡히면 suggested_area=None, area_note=AREA_NEEDS_REVIEW_NOTE로
# 남는다(관악/광진처럼 아직 키워드가 없는 area도 마찬가지). 우선순위는
# 딕셔너리 순서(먼저 일치하는 키를 쓴다).
SEOUL_AREA_SUGGESTION_KEYWORDS: dict[str, list[str]] = {
    "seongsu": ["성수"],
    "itaewon": ["이태원", "한남"],
    "hongdae": ["홍대", "연남", "서교"],
    "jamsil": ["잠실", "신천"],
    "yeouido": ["여의도"],
    "gangnam": ["삼성", "대치", "역삼", "논현", "청담", "압구정"],
    "jongno": ["종로", "인사", "삼청", "북촌"],
    "euljiro": ["을지", "충무로"],
    "myeongdong": ["명동"],
    "dongdaemun": ["동대문", "창신"],
    "namsan": ["남산"],
}

# 서울에서만 더 보는 비관광 시설 제목 패턴(요구사항 5) - 삭제가 아니라
# non_tourist_suspect 플래그에 "서울에서만" 더 얹는 식으로 적용한다. 부산
# 산출물을 바꾸면 안 되므로 기존 QUALITY_FLAG_PATTERNS에는 절대 합치지
# 않고, compute_quality_flags가 city로 분기해서만 쓴다.
SEOUL_EXTRA_NON_TOURIST_SUSPECT_PATTERNS = [
    "도서관", "주민센터", "구청", "시청", "학교", "대학교", "교회", "성당", "아파트", "공연장",
]
CITY_EXTRA_QUALITY_FLAG_PATTERNS: dict[str, dict[str, list[str]]] = {
    "seoul": {"non_tourist_suspect": SEOUL_EXTRA_NON_TOURIST_SUSPECT_PATTERNS},
}

# 서울 유형별 수집 상한(요구사항 4) - resolve_target_count의 기존 로직
# (자연 목표와 max_cap 중 작은 쪽) 그대로, max_cap 값만 도시별로 다르게
# 넣는다. --max-per-type으로 덮어쓸 수 있다.
SEOUL_DEFAULT_MAX_PER_TYPE: dict[str, int] = {"12": 600, "14": 400, "28": 150, "38": 100}

SEOUL_DEFAULT_OUT_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_candidates_seoul_raw.json"
SEOUL_DETAIL_CACHE_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_detail_cache_seoul.json"

# --- 제주 확장 (2026-12-09) - 수집 설정과 탐색 출력까지만. 섬(우도/가파도/
# 마라도) 제외, 식당은 2단계(제주_장소_확장_설계안 결정 사항) --------------
# 좌표 범위는 scripts/place_expansion/city_config.py의 CITY_CONFIGS["jeju"].
# bounds를 그대로 참조한다(여기서 값을 다시 적지 않는다 - 요구사항 1). 그
# 모듈의 jeju bounds가 바뀌면 여기도 자동으로 같이 바뀐다.
JEJU_BOUNDS: dict[str, float] = get_city_config("jeju").bounds

# lDongSignguCd(시군구 코드) -> 제주시/서귀포시. 부산 SIGUNGU_NAME_BY_CODE와
# 달리 실제 TourAPI 응답으로 검증하지 못했다(이 작업은 네트워크 호출이
# 금지돼 있음) - 공개된 법정동코드 체계(제주시=50110, 서귀포시=50130에서
# 지역코드 "50"을 뗀 나머지)로 추정한 값이다. 화면 표시용일 뿐이라 틀려도
# 원본 lDongSignguCd 값은 raw에 그대로 남아 데이터 손실은 없다 - 실제 수집
# 실행 뒤 실측값과 다르면 이 표만 고치면 된다.
JEJU_SIGUNGU_NAME_BY_CODE: dict[str, str] = {
    "110": "제주시",
    "130": "서귀포시",
}

# 요구사항 2 - 제주는 주소 키워드로 area를 억지로 정하지 않는다. suggested_area는
# 항상 None이고, area_note에 "엔진이 좌표로 배정한다"는 취지만 남긴다.
JEJU_AREA_NOTE = "좌표 기준으로 엔진이 배정"

# 요구사항 1 - "서울과 같은 12=600, 14=400, 28=150, 38=100을 기본으로"를
# 값 복제가 아니라 참조로 구현한다(dict라서 복사본을 둬야 서울 쪽이
# 나중에 바뀌어도 이 시점의 의도된 기본값이 섞여 바뀌지 않는다).
JEJU_DEFAULT_MAX_PER_TYPE: dict[str, int] = dict(SEOUL_DEFAULT_MAX_PER_TYPE)

JEJU_DEFAULT_OUT_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_candidates_jeju_raw.json"
JEJU_DETAIL_CACHE_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_detail_cache_jeju.json"

# 요구사항 4 - 제주 탐색용 이름 키워드 그룹(도시별로 다를 수 있어 city ->
# {그룹명: 키워드 목록} 형태로 둔다). 비관광 의심 패턴(QUALITY_FLAG_PATTERNS)과
# 달리 삭제/플래그 목적이 아니라 순수 탐색/집계용이다 - 원자료를 본 뒤
# 비관광 패턴을 정할 예정이라 이번엔 추가하지 않는다(요구사항 3).
JEJU_NAME_KEYWORD_GROUPS: dict[str, list[str]] = {
    "오름": ["오름"],
    "올레": ["올레"],
    "한라산": ["한라산"],
    "해수욕장·해변": ["해수욕장", "해변"],
    "폭포": ["폭포"],
    "동굴": ["동굴"],
    "골프": ["골프"],
    "리조트·호텔·펜션": ["리조트", "호텔", "펜션"],
    "체험": ["체험"],
    "농장·목장": ["농장", "목장"],
    "우도·가파도·마라도": ["우도", "가파도", "마라도"],
}

CITY_EXPLORATION_NAME_KEYWORDS: dict[str, dict[str, list[str]]] = {
    "jeju": JEJU_NAME_KEYWORD_GROUPS,
}

# 경주(Gonny 경주 확장 K1, 2026.12.10) - 제주와 같은 이유(주소에 구·군
# 단위가 없음)로 주소 키워드 기반 area 제안을 쓰지 않는다. 경주 전용
# area 표는 만들지 않는다(요구사항 4) - 구역은 K2에서 원자료를 보고 정한다.
GYEONGJU_BOUNDS: dict[str, float] = get_city_config("gyeongju").bounds

# lDongSignguCd(시군구 코드) -> 경주시. 실제 TourAPI 응답으로 검증하지
# 못했다(네트워크 호출 금지) - 화면 표시용일 뿐이라 원본 ldong_signgu_cd
# 값은 raw에 그대로 남는다.
GYEONGJU_SIGUNGU_NAME_BY_CODE: dict[str, str] = {
    "130": "경주시",
}

GYEONGJU_AREA_NOTE = "구역 미배정(K2에서 결정)"

GYEONGJU_DEFAULT_OUT_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_candidates_gyeongju_raw.json"
GYEONGJU_DETAIL_CACHE_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_detail_cache_gyeongju.json"

# 요구사항 1 - 도시별 설정을 한 곳에 모은다. 부산 값은 기존 상수를 그대로
# 가리킨다(값 복제가 아니라 참조라서, 기존 상수를 바꾸는 코드가 있다면
# 여기도 자동으로 같이 바뀐다). "default_max_per_type"가 None이면
# --max-per-type이 없는 한 상한을 걸지 않는다(부산의 기존 동작).
CITY_COLLECTION_CONFIG: dict[str, dict] = {
    "busan": {
        "bounds": BUSAN_BOUNDS,
        "bounds_exclude_reason": "부산 대략 범위 밖",
        "area_suggestion_keywords": BUSAN_AREA_SUGGESTION_KEYWORDS,
        "out_path": DEFAULT_OUT_PATH,
        "default_max_per_type": None,
    },
    "seoul": {
        "bounds": SEOUL_BOUNDS,
        "bounds_exclude_reason": "서울 대략 범위 밖",
        "area_suggestion_keywords": SEOUL_AREA_SUGGESTION_KEYWORDS,
        "out_path": SEOUL_DEFAULT_OUT_PATH,
        "default_max_per_type": SEOUL_DEFAULT_MAX_PER_TYPE,
    },
    "jeju": {
        "bounds": JEJU_BOUNDS,
        "bounds_exclude_reason": "제주 대략 범위 밖",
        # 제주는 주소 키워드로 area를 제안하지 않는다(요구사항 2) - suggest_area_jeju가
        # 이 키 대신 suggested_zone(좌표 기반)을 쓴다.
        "area_suggestion_keywords": None,
        "out_path": JEJU_DEFAULT_OUT_PATH,
        "default_max_per_type": JEJU_DEFAULT_MAX_PER_TYPE,
    },
    "gyeongju": {
        "bounds": GYEONGJU_BOUNDS,
        "bounds_exclude_reason": "경주 대략 범위 밖",
        # 경주도 제주처럼 주소 키워드로 area를 제안하지 않는다(K1 요구사항 4) -
        # suggest_area_gyeongju는 항상 suggested_area=None을 돌려준다.
        "area_suggestion_keywords": None,
        "out_path": GYEONGJU_DEFAULT_OUT_PATH,
        "default_max_per_type": None,
    },
}


def get_detail_cache_path(city: str) -> Path:
    """도시별 상세 캐시 경로. 부산은 기존 전역 DETAIL_CACHE_PATH를 매번
    다시 읽는다(기존 동작·기존 테스트의 monkeypatch 방식을 그대로 유지하기
    위함 - get_detail_cache_path 자체가 매 호출 전역을 다시 보므로 패치가
    그대로 반영된다). 서울·제주·경주는 각각 별도 경로를 쓴다. 전주 J1
    (2026.12.17) 이전에는 이 네 도시가 아니면 전부 SEOUL_DETAIL_CACHE_PATH로
    떨어졌다(그때는 서울이 유일한 다섯 번째 도시가 아니었으므로 실제로
    문제가 된 적은 없었다) - 지금은 그 자리에 도시 이름을 넣은 일반 경로를
    쓴다(서울 자신은 여전히 SEOUL_DETAIL_CACHE_PATH라 바뀌지 않는다)."""
    if city == "busan":
        return DETAIL_CACHE_PATH
    if city == "jeju":
        return JEJU_DETAIL_CACHE_PATH
    if city == "gyeongju":
        return GYEONGJU_DETAIL_CACHE_PATH
    if city == "seoul":
        return SEOUL_DETAIL_CACHE_PATH
    return PROJECT_ROOT / "local_only" / "reports" / f"place_detail_cache_{city}.json"


AREA_NOT_YET_ASSIGNED_NOTE = "구역 미배정(설계 단계에서 결정)"


def get_city_collection_config(city: str) -> dict:
    """(전주 J1 요구사항 2) CITY_COLLECTION_CONFIG에 있는 도시(서울·부산·
    제주·경주)는 그 값을 그대로 돌려준다(동작 불변). 없는 도시는
    place_expansion.city_config.CITY_CONFIGS에서 설정을 만든다 - 범위는
    CityConfig.bounds, 구역 제안 키워드는 없음(구역 제안은
    suggest_area_generic이 경주와 같은 기본 동작을 쓴다), 출력 경로는
    기존 네 도시와 같은 형식(local_only/reports/place_candidates_<city>_
    raw.json - design_city_areas.py 기본 경로와 맞는다), default_max_per_
    type은 None(상한 없음). 도시 이름으로 새 분기를 추가하지 않는다 -
    CityConfig만 있으면 어떤 도시든 이 경로로 수집할 수 있다."""
    config = CITY_COLLECTION_CONFIG.get(city)
    if config is not None:
        return config
    city_config = get_city_config(city)
    return {
        "bounds": city_config.bounds,
        "bounds_exclude_reason": f"{city} 대략 범위 밖",
        "area_suggestion_keywords": None,
        "out_path": PROJECT_ROOT / "local_only" / "reports" / f"place_candidates_{city}_raw.json",
        "default_max_per_type": None,
    }


def extract_seoul_gu(addr1: str) -> str:
    """(요구사항 3) addr1 토큰 중 "OO구"로 끝나는 첫 토큰을 구 이름으로
    본다("서울특별시"처럼 "시"로 끝나는 토큰은 애초에 대상이 아니다). 못
    찾으면 'unknown'."""
    for token in addr1.split():
        if token.endswith("구"):
            return token
    return "unknown"


def suggest_area_seoul(addr1: str) -> tuple[str | None, str | None, str]:
    """(요구사항 3) 서울은 시군구 코드를 쓰지 않고 SEOUL_AREA_SUGGESTION_
    KEYWORDS만으로 area를 제안한다. Returns (suggested_area, area_note,
    suggested_gu)."""
    suggested_gu = extract_seoul_gu(addr1)
    for area, keywords in SEOUL_AREA_SUGGESTION_KEYWORDS.items():
        if any(keyword in addr1 for keyword in keywords):
            return area, None, suggested_gu
    return None, AREA_NEEDS_REVIEW_NOTE, suggested_gu


def suggest_zone_jeju(latitude: float | None, longitude: float | None) -> str | None:
    """(요구사항 2) app.domains.rule_planner.services.policies.city.jeju_zones의
    nearest_zone(위도, 경도)를 그대로 재사용한다(8구역 중심점을 여기서
    다시 정의하지 않는다). 좌표가 없으면 None."""
    if latitude is None or longitude is None:
        return None
    return nearest_zone(latitude, longitude)


def suggest_area_jeju(
    ldong_signgu_cd: str | None, latitude: float | None, longitude: float | None
) -> tuple[None, str, str | None, str | None]:
    """(요구사항 2) 제주는 주소 키워드로 area를 억지로 정하지 않는다 -
    suggested_area는 항상 None이고 area_note는 "좌표 기준으로 엔진이
    배정"이라는 취지만 남긴다. Returns (suggested_area=None, area_note,
    sigungu_name, suggested_zone)."""
    sigungu_name = JEJU_SIGUNGU_NAME_BY_CODE.get(ldong_signgu_cd) if ldong_signgu_cd else None
    suggested_zone = suggest_zone_jeju(latitude, longitude)
    return None, JEJU_AREA_NOTE, sigungu_name, suggested_zone


def suggest_area_gyeongju(ldong_signgu_cd: str | None) -> tuple[None, str, str | None]:
    """(K1 요구사항 4) 경주 전용 area 표를 만들지 않는다 - suggested_area는
    항상 None이고, 좌표만 저장한다(구역은 K2에서 원자료를 보고 정한다).
    제주와 달리 구역 시스템(8구역)이 없어 suggested_zone은 없다. Returns
    (suggested_area=None, area_note, sigungu_name)."""
    sigungu_name = GYEONGJU_SIGUNGU_NAME_BY_CODE.get(ldong_signgu_cd) if ldong_signgu_cd else None
    return None, GYEONGJU_AREA_NOTE, sigungu_name


def suggest_area_generic(city: str, ldong_signgu_cd: str | None) -> tuple[None, str, str | None]:
    """(전주 J1 요구사항 2) CityConfig는 있지만 기존 네 도시(서울·부산·
    제주·경주)가 아닌 도시의 기본 동작 - 경주(suggest_area_gyeongju)와
    동일하게 suggested_area는 항상 None이고, sigungu_name은
    CityConfig.signgu_names(없으면 코드 그대로)로 채운다. 구역 시스템이
    아직 없는 새 도시 전부가 이 공통 경로를 쓴다 - 도시 이름으로 새 분기를
    추가하지 않는다."""
    city_config = get_city_config(city)
    sigungu_name = city_config.signgu_names.get(ldong_signgu_cd, ldong_signgu_cd) if ldong_signgu_cd else None
    return None, AREA_NOT_YET_ASSIGNED_NOTE, sigungu_name


class QuotaExceeded(Exception):
    """TourAPI의 일일/전역 요청 한도를 넘겼을 때 수집 루프를 즉시 빠져
    나오기 위해 쓴다. 지금까지 실제로 호출한 횟수를 들고 있어, 잡는 쪽이
    부분 결과를 그대로 저장하고 명확한 메시지로 중단할 수 있게 한다."""

    def __init__(self, api_call_count: int) -> None:
        super().__init__("TourAPI 요청 한도 초과")
        self.api_call_count = api_call_count


def load_tour_api_key_from_env_file() -> str | None:
    """scripts/fetch_place_operating_hours.py 등과 같은 방식: docker-compose
    env_file을 거치지 않는 스크립트이므로 저장소 루트 .env를 직접 읽는다.
    이 함수는 "사용자가 스크립트를 실행할 때"만 호출되며, 검증(테스트)은
    이 함수를 호출하지 않는 가짜 클라이언트로 진행한다."""
    if not ENV_FILE.exists():
        return None
    match = re.search(r"^TOUR_API_KEY=(.*)$", ENV_FILE.read_text(encoding="utf-8"), re.MULTILINE)
    return match.group(1).strip() or None if match else None


def mask_service_key(url: str) -> str:
    """URL/쿼리 문자열에서 serviceKey 값을 지운다 - 출력·로그·산출물 어디에도
    실제 키 값이 남지 않게 하기 위한 방어적 유틸리티."""
    return re.sub(r"(serviceKey=)[^&]*", r"\1***", url)


def compute_lcls_systm2_flags(content_type_id: str | None, lcls_systm2: str | None) -> list[str]:
    """(요구사항 2) 제목이 아니라 TourAPI의 새 분류 코드(lclsSystm2)로
    판정하는 플래그. content_type_id나 lcls_systm2가 없으면 아무것도
    매치하지 않는다(KeyError 없이 그냥 빈 목록)."""
    if not content_type_id or not lcls_systm2:
        return []
    return [flag for ctid, code, flag in LCLS_SYSTM2_FLAG_RULES if ctid == content_type_id and lcls_systm2 == code]


def compute_quality_flags(
    title: str, content_type_id: str | None = None, lcls_systm2: str | None = None, city: str = "busan"
) -> list[str]:
    """(요구사항 2·5) 제목 패턴 플래그 + lclsSystm2 플래그를 합친다. 삭제
    하지 않고 그대로 두되, 2단계 상세 보강 대상에서는 제외하는 용도로
    쓴다. 한 항목이 여러 플래그에 동시에 걸릴 수 있다(중복 없이, 처음
    매치된 순서대로). city가 CITY_EXTRA_QUALITY_FLAG_PATTERNS에 추가
    패턴을 등록해 둔 경우에만 그 도시에서 더 넓게 본다 - city="busan"
    (기본값)은 추가 패턴이 없어 기존 동작과 완전히 같다."""
    extra_patterns_by_flag = CITY_EXTRA_QUALITY_FLAG_PATTERNS.get(city, {})
    flags = []
    for flag, patterns in QUALITY_FLAG_PATTERNS.items():
        combined_patterns = patterns + extra_patterns_by_flag.get(flag, [])
        if any(pattern in title for pattern in combined_patterns):
            flags.append(flag)
    for flag in compute_lcls_systm2_flags(content_type_id, lcls_systm2):
        if flag not in flags:
            flags.append(flag)
    return flags


def suggest_area_by_address(addr1: str) -> tuple[str | None, str | None]:
    """lDongSignguCd가 없을 때만 쓰는 폴백 - BUSAN_AREA_SUGGESTION_KEYWORDS 중
    addr1에 포함된 첫 키워드의 area를 제안한다. 아무 키워드도 맞지 않으면
    suggested_area=None, area_note=AREA_NEEDS_REVIEW_NOTE로 남긴다."""
    for area, keywords in BUSAN_AREA_SUGGESTION_KEYWORDS.items():
        if any(keyword in addr1 for keyword in keywords):
            return area, None
    return None, AREA_NEEDS_REVIEW_NOTE


def suggest_area(ldong_signgu_cd: str | None, addr1: str) -> tuple[str | None, str | None, str | None, str | None]:
    """(요구사항 3·6) (suggested_area, area_note, sigungu_name, area_mapping).
    lDongSignguCd를 1차 근거로 쓰고, 없을 때만 주소 키워드 폴백
    (suggest_area_by_address)을 쓴다. 시군구 코드가 있어도 기존 6개
    area표(SIGUNGU_CODE_TO_AREA)에 없으면(기장군·강서구 등)
    suggested_area=None, area_note로 남기고, sigungu_name에는 어느 경우든
    알고 있는 한글 구/군 이름을 보존한다. area_mapping은 suggested_area가
    실제로 어떤 방식으로 나왔는지 표시한다 - "sigungu"(구 단위 추정),
    "address_keyword"(주소 키워드 폴백), 또는 None(둘 다 실패)."""
    sigungu_name = SIGUNGU_NAME_BY_CODE.get(ldong_signgu_cd) if ldong_signgu_cd else None

    if ldong_signgu_cd:
        area = SIGUNGU_CODE_TO_AREA.get(ldong_signgu_cd)
        if area is not None:
            return area, None, sigungu_name, "sigungu"
        return None, AREA_NEEDS_REVIEW_NOTE, sigungu_name, None

    area, note = suggest_area_by_address(addr1)
    area_mapping = "address_keyword" if area is not None else None
    return area, note, sigungu_name, area_mapping


def is_within_city_bounds(lat: float, lng: float, city: str = "busan") -> bool:
    bounds = get_city_collection_config(city)["bounds"]
    return bounds["lat_min"] <= lat <= bounds["lat_max"] and bounds["lng_min"] <= lng <= bounds["lng_max"]


def normalize_raw_item(raw: dict, content_type_id: str, city: str = "busan") -> dict:
    """요구사항 3이 보존하라고 한 값만 꺼내고, 원본 응답 전체는 "raw"에
    그대로 둔다. lDongSignguCd·lclsSystm1~3은 가공 없이 그대로 복사한다
    (요구사항 5·6 - 이후 분류/지역 판정에 쓴다). 좌표/범위 필터는 여기서
    적용하지 않는다(필터 여부는 filter_by_coordinates가 결정) - 이 함수는
    아무것도 제외하지 않는다. city는 compute_quality_flags에 그대로
    전달한다(기본값 busan은 기존 동작과 같다)."""
    mapx = raw.get("mapx")
    mapy = raw.get("mapy")
    try:
        longitude = float(mapx) if mapx not in (None, "") else None
        latitude = float(mapy) if mapy not in (None, "") else None
    except (TypeError, ValueError):
        longitude = latitude = None

    title = str(raw.get("title", "")).strip()
    effective_content_type_id = str(raw.get("contenttypeid", "")).strip() or content_type_id
    lcls_systm2 = raw.get("lclsSystm2") or None

    return {
        "contentid": str(raw.get("contentid", "")).strip() or None,
        "contenttypeid": effective_content_type_id,
        "title": title,
        "addr1": str(raw.get("addr1", "")).strip(),
        "addr2": str(raw.get("addr2", "")).strip(),
        "latitude": latitude,
        "longitude": longitude,
        "cat1": raw.get("cat1") or None,
        "cat2": raw.get("cat2") or None,
        "cat3": raw.get("cat3") or None,
        "has_firstimage": bool(str(raw.get("firstimage", "")).strip()),
        "ldong_signgu_cd": str(raw.get("lDongSignguCd", "")).strip() or None,
        "lcls_systm1": raw.get("lclsSystm1") or None,
        "lcls_systm2": lcls_systm2,
        "lcls_systm3": raw.get("lclsSystm3") or None,
        "flags": compute_quality_flags(title, effective_content_type_id, lcls_systm2, city),
        "raw": raw,
    }


def filter_by_coordinates(items: list[dict], city: str = "busan") -> tuple[list[dict], list[dict]]:
    """정규화된 항목을 (통과, 제외)로 나눈다 - 제외 항목에는
    "exclude_reason"이 붙는다(요구사항 3). city="busan"(기본값)은 기존
    동작과 완전히 같다(같은 범위, 같은 exclude_reason 문구)."""
    kept: list[dict] = []
    excluded: list[dict] = []
    for item in items:
        if item["latitude"] is None or item["longitude"] is None:
            excluded.append({**item, "exclude_reason": "좌표 없음"})
            continue
        if not is_within_city_bounds(item["latitude"], item["longitude"], city):
            excluded.append({**item, "exclude_reason": get_city_collection_config(city)["bounds_exclude_reason"]})
            continue
        kept.append(item)
    return kept, excluded


def partition_signgu_mismatch(
    items: list[dict], expected_signgu_codes: tuple[str, ...]
) -> tuple[list[dict], list[dict]]:
    """(K1 요구사항 5, 전주 J1 요구사항 1 - 코드 여러 개로 일반화) TourAPI가
    lDongSignguCd 필터를 무시하고 더 넓은 지역(예: 경주 대신 경상북도
    전체)을 돌려줄 가능성에 대한 안전장치 - item["ldong_signgu_cd"]가 기대
    코드 목록 안에 없으면 제외한다. 좌표 범위 필터(filter_by_coordinates)와
    별개의 필터라 여기서는 좌표를 보지 않는다. 이 함수는 signgu_codes가
    있는 도시(경주·전주)에서만 호출되며, 없는 도시(서울·부산·제주)는
    호출조차 되지 않아 동작이 그대로다. 코드가 하나뿐일 때(경주)는 기존
    동작과 완전히 같다(멤버십 검사 결과가 같다)."""
    kept: list[dict] = []
    excluded: list[dict] = []
    expected_label = ", ".join(expected_signgu_codes)
    for item in items:
        if item.get("ldong_signgu_cd") in expected_signgu_codes:
            kept.append(item)
        else:
            excluded.append(
                {
                    **item,
                    "exclude_reason": f"시군구 불일치(기대 {expected_label}, 실제 {item.get('ldong_signgu_cd')})",
                }
            )
    return kept, excluded


def find_catalog_duplicate(item: dict, existing_places: list[dict]) -> dict | None:
    """(요구사항 5) 기존 destinations/busan.json의 places와 비교만 한다
    (읽기 전용 - 이 스크립트는 그 파일을 절대 쓰지 않는다). 두 방식 중
    하나라도 맞으면 중복으로 본다: ① 같은 content_id, ② 이름 정규화
    (_normalize_tour_api_title 재사용) 일치 + 좌표 거리 300m 이내."""
    content_id = item.get("contentid")
    if content_id:
        for place in existing_places:
            if str(place.get("content_id") or "") == content_id:
                return {
                    "matched_id": place["id"],
                    "matched_name": place["name"],
                    "reason": "같은 content_id",
                }

    candidate_title_collapsed = _collapse_whitespace(_normalize_tour_api_title(item["title"]))
    for place in existing_places:
        if place.get("latitude") is None or place.get("longitude") is None:
            continue
        place_title_collapsed = _collapse_whitespace(_normalize_tour_api_title(place["name"]))
        if place_title_collapsed != candidate_title_collapsed or not candidate_title_collapsed:
            continue
        distance_km = haversine_distance_km(
            item["latitude"], item["longitude"], place["latitude"], place["longitude"]
        )
        if distance_km * 1000 <= DUPLICATE_DISTANCE_M:
            return {
                "matched_id": place["id"],
                "matched_name": place["name"],
                "reason": f"이름 일치 + 좌표 {round(distance_km * 1000)}m 이내",
            }
    return None


def partition_duplicates(items: list[dict], existing_places: list[dict]) -> tuple[list[dict], list[dict]]:
    new_candidates: list[dict] = []
    already_in_catalog: list[dict] = []
    for item in items:
        duplicate = find_catalog_duplicate(item, existing_places)
        if duplicate is None:
            new_candidates.append(item)
        else:
            already_in_catalog.append({**item, "already_in_catalog": duplicate})
    return new_candidates, already_in_catalog


def probe_total_count(
    client: TourApiClient,
    ldong_regn_cd: str,
    content_type_id: str,
    call_counter: list[int],
    *,
    ldong_signgu_cd: str | None = None,
) -> int | None:
    """(요구사항 1) totalCount만 싸게 알아보는 호출(numOfRows=1). 재시도까지
    전부 실패하면 None(그래도 수집 자체는 FALLBACK_TARGET_IF_PROBE_FAILS로
    계속 진행한다 - resolve_target_count 참고).

    ldong_signgu_cd(K1 요구사항 4, 기본 None) - 있으면 lDongSignguCd까지
    같이 보낸다(경주처럼 시도 하나에 여러 시군구가 있을 때). None이면
    기존 도시(서울·부산·제주)와 호출이 글자 그대로 같다."""
    for attempt in range(MAX_RETRIES_ON_API_ERROR):
        call_counter[0] += 1
        _, total_count, status = client.fetch_area_based_list2(
            content_type_id, None, 1, 1, ldong_regn_cd=ldong_regn_cd, ldong_signgu_cd=ldong_signgu_cd
        )
        if status == "quota_exceeded":
            raise QuotaExceeded(call_counter[0])
        if status == "ok":
            time.sleep(REQUEST_INTERVAL_SECONDS)
            return total_count
        print(
            f"    [{content_type_id}] totalCount 확인 호출 실패(api_error) - 재시도 {attempt + 1}/{MAX_RETRIES_ON_API_ERROR}",
            flush=True,
        )
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
    time.sleep(REQUEST_INTERVAL_SECONDS)
    return None


def resolve_target_count(content_type_id: str, total_count: int | None, max_cap: int | None) -> int:
    """쇼핑(38)은 SHOPPING_FIXED_TARGET(조회순 상위 N건)이 목표고, 나머지는
    totalCount 전체가 목표다. totalCount를 못 알아냈으면
    FALLBACK_TARGET_IF_PROBE_FAILS로 대신한다. max_cap이 주어지면(기존
    --max-per-type 옵션의 의미를 이어받은 "타입별 상한") 그 값과 자연
    목표값 중 작은 쪽을 쓴다."""
    if content_type_id == "38":
        natural = SHOPPING_FIXED_TARGET if total_count is None else min(SHOPPING_FIXED_TARGET, total_count)
    else:
        natural = total_count if total_count is not None else FALLBACK_TARGET_IF_PROBE_FAILS.get(content_type_id, 0)
    if max_cap is not None:
        return min(natural, max_cap)
    return natural


def fetch_type_candidates_single_call(
    client: TourApiClient,
    ldong_regn_cd: str,
    content_type_id: str,
    num_rows: int,
    call_counter: list[int],
    *,
    ldong_signgu_cd: str | None = None,
) -> list[dict]:
    """(요구사항 1) "한 번의 호출로 크게 받는다" - numOfRows=num_rows,
    pageNo=1 딱 한 번. 실패 시 기존과 같은 백오프 재시도. ldong_signgu_cd는
    probe_total_count와 같은 의미(K1 요구사항 4)."""
    items: list[dict] = []
    for attempt in range(MAX_RETRIES_ON_API_ERROR):
        call_counter[0] += 1
        items, _, status = client.fetch_area_based_list2(
            content_type_id, None, 1, num_rows, ldong_regn_cd=ldong_regn_cd, ldong_signgu_cd=ldong_signgu_cd
        )
        if status == "quota_exceeded":
            raise QuotaExceeded(call_counter[0])
        if status == "ok":
            break
        print(
            f"    [{content_type_id}] 한 번에 받기(numOfRows={num_rows}) 호출 실패(api_error) - "
            f"재시도 {attempt + 1}/{MAX_RETRIES_ON_API_ERROR}",
            flush=True,
        )
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
    else:
        items = []
    time.sleep(REQUEST_INTERVAL_SECONDS)
    return items


def fetch_type_candidates_paginated_fallback(
    client: TourApiClient,
    ldong_regn_cd: str,
    content_type_id: str,
    target: int,
    call_counter: list[int],
    *,
    ldong_signgu_cd: str | None = None,
) -> list[dict]:
    """한 번에 받기가 목표보다 적게 와서(서버 상한 가능성) 쓰는 폴백 -
    작은 페이지 크기(PAGE_SIZE)로 다시 처음부터 페이지네이션한다. arrange=
    "P" 정렬이 페이지마다 불안정해 겹치는 항목이 섞일 수 있지만, 호출부
    (fetch_type_candidates)가 끝에 항상 contentid 중복 제거를 적용한다.
    ldong_signgu_cd는 probe_total_count와 같은 의미(K1 요구사항 4)."""
    collected: list[dict] = []
    page = 1
    while len(collected) < target:
        page_size = min(PAGE_SIZE, target - len(collected))
        items: list[dict] = []
        for attempt in range(MAX_RETRIES_ON_API_ERROR):
            call_counter[0] += 1
            items, _, status = client.fetch_area_based_list2(
                content_type_id, None, page, page_size, ldong_regn_cd=ldong_regn_cd, ldong_signgu_cd=ldong_signgu_cd
            )
            if status == "quota_exceeded":
                raise QuotaExceeded(call_counter[0])
            if status == "ok":
                break
            print(
                f"    [{content_type_id}] 폴백 page {page} 호출 실패(api_error) - 재시도 {attempt + 1}/{MAX_RETRIES_ON_API_ERROR}",
                flush=True,
            )
            time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
        else:
            items = []
        time.sleep(REQUEST_INTERVAL_SECONDS)
        if not items:
            break
        collected.extend(items)
        print(
            f"    [{content_type_id}] 폴백 page {page}: {len(items)}건 (누적 {len(collected)}, 총 API 호출 {call_counter[0]}회)",
            flush=True,
        )
        page += 1
    return collected


def dedupe_by_contentid(items: list[dict]) -> tuple[list[dict], int]:
    """(요구사항 1) contentid 기준 중복 제거(첫 항목 유지). contentid가
    없는 항목은 서로 절대 중복 처리하지 않는다(비교할 식별자가 없으므로).
    Returns (deduped_items, removed_count)."""
    seen: set[str] = set()
    deduped: list[dict] = []
    for item in items:
        content_id = str(item.get("contentid") or "")
        if content_id:
            if content_id in seen:
                continue
            seen.add(content_id)
        deduped.append(item)
    return deduped, len(items) - len(deduped)


def fetch_type_candidates(
    client: TourApiClient,
    ldong_regn_cd: str,
    content_type_id: str,
    call_counter: list[int],
    *,
    max_cap: int | None = None,
    ldong_signgu_cd: str | None = None,
) -> tuple[list[dict], int | None, int]:
    """contentTypeId 하나에 대해: ① totalCount를 알아내고 ② 그걸 목표로
    한 번의 큰 호출로 받은 뒤 ③ 부족하면 페이지네이션으로 폴백하고 ④
    contentid 기준 중복을 제거한다(요구사항 1). areaCode는 쓰지 않는다
    (모듈 docstring 참고). call_counter[0]는 실제 API 호출마다 늘어나며
    collect_place_candidates 전체에서 공유된다. quota_exceeded는 즉시
    QuotaExceeded로 올린다.

    ldong_signgu_cd(K1 요구사항 4, 기본 None) - 있으면 세 호출 전부에
    같이 넘긴다. None이면 기존 도시와 동작이 같다.

    Returns (deduped_items, total_count, duplicates_removed)."""
    total_count = probe_total_count(client, ldong_regn_cd, content_type_id, call_counter, ldong_signgu_cd=ldong_signgu_cd)
    target = resolve_target_count(content_type_id, total_count, max_cap)

    items = (
        fetch_type_candidates_single_call(
            client, ldong_regn_cd, content_type_id, target, call_counter, ldong_signgu_cd=ldong_signgu_cd
        )
        if target > 0
        else []
    )
    if target > 0 and len(items) < target:
        print(
            f"!! [{content_type_id}] 한 번에 받은 건수({len(items)})가 목표({target})보다 적습니다 - "
            "서버 상한일 수 있어 페이지네이션으로 폴백합니다.",
            flush=True,
        )
        items = fetch_type_candidates_paginated_fallback(
            client, ldong_regn_cd, content_type_id, target, call_counter, ldong_signgu_cd=ldong_signgu_cd
        )

    deduped, duplicates_removed = dedupe_by_contentid(items)
    return deduped, total_count, duplicates_removed


def fetch_type_candidates_for_signgu_codes(
    client: TourApiClient,
    ldong_regn_cd: str,
    content_type_id: str,
    call_counter: list[int],
    *,
    max_cap: int | None = None,
    signgu_codes: tuple[str, ...] = (),
) -> tuple[list[dict], int | None, int, dict[str, int]]:
    """(전주 J1 요구사항 1) 시군구 코드 여러 개를 각각 조회한 뒤 contentid
    기준으로 합친다. signgu_codes가 비어 있으면 코드 없이 한 번만 호출한다
    (서울·부산·제주와 완전히 같은 동작). 코드가 하나뿐이면(기존 경주)
    fetch_type_candidates를 그 코드로 한 번만 호출하는 것과 완전히 같다
    (합치는 단계에서 추가로 걸러지는 중복이 생기지 않는다 - 이미 그
    호출 안에서 contentid 중복 제거가 끝났으므로).

    Returns (합친 뒤 contentid 중복 제거까지 끝난 항목, totalCount 합
    (코드마다 None이 아닌 값만 더함, 전부 None이면 None), 중복 제거 총
    건수(코드별 제거 + 합치는 단계에서 추가로 제거된 건수), 코드별 수집
    건수(요약 출력용 - 코드가 하나뿐이면 호출부가 쓰지 않는다))."""
    codes: tuple[str | None, ...] = signgu_codes if signgu_codes else (None,)
    all_items: list[dict] = []
    total_count_sum: int | None = None
    duplicates_removed_total = 0
    per_code_collected: dict[str, int] = {}
    for code in codes:
        items, total_count, duplicates_removed = fetch_type_candidates(
            client, ldong_regn_cd, content_type_id, call_counter, max_cap=max_cap, ldong_signgu_cd=code
        )
        per_code_collected[code or "all"] = len(items)
        all_items.extend(items)
        duplicates_removed_total += duplicates_removed
        if total_count is not None:
            total_count_sum = (total_count_sum or 0) + total_count

    merged, cross_code_duplicates_removed = dedupe_by_contentid(all_items)
    duplicates_removed_total += cross_code_duplicates_removed
    return merged, total_count_sum, duplicates_removed_total, per_code_collected


def extract_known_hours_fields(detail_intro: dict | None, content_type_id: str | None) -> tuple[str | None, str | None]:
    """이용시간/휴무일만 따로 꺼내는 편의 필드 - 이미 실제 응답으로 검증된
    DETAIL_INTRO_HOURS_FIELDS_BY_CONTENT_TYPE 매핑만 재사용한다(주차·
    이용요금 필드명은 contentTypeId별로 검증된 매핑이 없어 여기서 추출하지
    않는다 - detail_intro의 raw 안에 그대로 남아있으니 사람이 직접 확인).
    매핑에 없는 contentTypeId나 없는 필드는 그냥 None - KeyError로 죽지
    않는다."""
    if detail_intro is None or content_type_id is None:
        return None, None
    fields = DETAIL_INTRO_HOURS_FIELDS_BY_CONTENT_TYPE.get(content_type_id)
    if fields is None:
        return None, None
    hours_field, closed_field = fields
    open_hours = str(detail_intro.get(hours_field, "") or "").strip() or None
    closed_days = str(detail_intro.get(closed_field, "") or "").strip() or None
    return open_hours, closed_days


def load_detail_cache(path: Path = DETAIL_CACHE_PATH) -> dict[str, dict]:
    """(요구사항 4) contentid -> {detail_intro, detail_common, open_hours,
    closed_days} 캐시를 읽는다. 파일이 없거나 깨져 있으면 빈 캐시로
    시작한다(캐시는 재개 가능성을 위한 최적화일 뿐, 없어도 정상 동작)."""
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_detail_cache(cache: dict[str, dict], path: Path = DETAIL_CACHE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def enrich_candidate(client: TourApiClient, item: dict, call_counter: list[int], cache: dict[str, dict]) -> dict:
    """(요구사항 4) detailIntro2/detailCommon2를 호출해 원문 그대로
    detail_intro/detail_common에 담는다(파싱·가공 금지). open_hours/
    closed_days는 이미 검증된 매핑만 재사용한 편의 추출(아래 함수 참고).
    content_id가 cache에 이미 있으면 호출 자체를 생략하고 캐시 값을
    그대로 쓴다(재개 가능성). content_id/content_type_id가 없으면 호출
    하지 않고 전부 None."""
    content_id = item.get("contentid")
    content_type_id = item.get("contenttypeid")

    if content_id and content_id in cache:
        return {**item, **cache[content_id]}

    detail_intro: dict | None = None
    detail_common: dict | None = None

    if content_id and content_type_id:
        for attempt in range(MAX_RETRIES_ON_API_ERROR):
            call_counter[0] += 1
            detail_intro, status = client.fetch_detail_intro2(content_id, content_type_id)
            if status == "quota_exceeded":
                raise QuotaExceeded(call_counter[0])
            if status == "ok":
                break
            print(
                f"    detailIntro2({content_id}) 호출 실패(api_error) - 재시도 {attempt + 1}/{MAX_RETRIES_ON_API_ERROR}",
                flush=True,
            )
            time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
        time.sleep(REQUEST_INTERVAL_SECONDS)

        for attempt in range(MAX_RETRIES_ON_API_ERROR):
            call_counter[0] += 1
            detail_common, status = client.fetch_detail_common2(content_id)
            if status == "quota_exceeded":
                raise QuotaExceeded(call_counter[0])
            if status == "ok":
                break
            print(
                f"    detailCommon2({content_id}) 호출 실패(api_error) - 재시도 {attempt + 1}/{MAX_RETRIES_ON_API_ERROR}",
                flush=True,
            )
            time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
        time.sleep(REQUEST_INTERVAL_SECONDS)

    open_hours, closed_days = extract_known_hours_fields(detail_intro, content_type_id)
    detail_fields = {
        "detail_intro": detail_intro,
        "detail_common": detail_common,
        "open_hours": open_hours,
        "closed_days": closed_days,
    }
    if content_id:
        cache[content_id] = detail_fields
    return {**item, **detail_fields}


def load_existing_places(city: str) -> list[dict]:
    path = DESTINATIONS_DIR / f"{city}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload["places"]


def compute_name_keyword_counts(
    items: list[dict], keyword_groups: dict[str, list[str]], example_limit: int = 5
) -> dict[str, dict]:
    """(요구사항 4) --list-only 탐색 요약용 - 이름에 그룹별 키워드 중
    하나라도 포함되면 그 그룹에 집계한다(한 항목이 여러 그룹에 동시에
    들어갈 수 있다). 그룹마다 이름 예시를 example_limit개까지 남긴다. 도시
    공통 함수라 keyword_groups가 비어 있으면 빈 dict를 돌려준다(부산·서울은
    이 함수를 호출하지 않거나 빈 결과를 받으므로 기존 출력이 바뀌지 않음)."""
    counts: dict[str, dict] = {}
    for group, keywords in keyword_groups.items():
        matched_titles = [item["title"] for item in items if any(keyword in item["title"] for keyword in keywords)]
        counts[group] = {"count": len(matched_titles), "examples": matched_titles[:example_limit]}
    return counts


def compute_suggested_zone_counts(items: list[dict]) -> dict[str, int]:
    """(요구사항 4) suggested_zone별 후보 수. suggested_zone 필드가 없는
    항목(제주가 아닌 도시)은 집계하지 않는다 - 결과가 빈 dict가 된다."""
    return dict(Counter(item["suggested_zone"] for item in items if item.get("suggested_zone") is not None))


def build_summary(
    *,
    per_type_collected: dict[str, int],
    per_type_total_count: dict[str, int | None],
    per_type_duplicates_removed: dict[str, int],
    excluded: list[dict],
    already_in_catalog: list[dict],
    new_candidates: list[dict],
    stage1_api_call_count: int,
    stage2_api_call_count: int,
    partial: bool,
    city: str = "busan",
    signgu_codes: tuple[str, ...] = (),
    signgu_mismatch_total: int = 0,
    per_type_signgu_collected: dict[str, dict[str, int]] | None = None,
) -> dict:
    exclude_reason_counts = Counter(item["exclude_reason"] for item in excluded)
    suggested_area_counts = Counter((item.get("suggested_area") or "(미정)") for item in new_candidates)
    sigungu_counts = Counter((item.get("sigungu_name") or "(미상)") for item in new_candidates)
    lcls_systm2_counts = Counter((item.get("lcls_systm2") or "(미상)") for item in new_candidates)
    flag_counts: Counter = Counter()
    for item in new_candidates:
        for flag in item.get("flags") or []:
            flag_counts[flag] += 1

    summary = {
        "collected_by_type": per_type_collected,
        "total_count_by_type": per_type_total_count,
        "duplicates_removed_by_type": per_type_duplicates_removed,
        "duplicates_removed_total": sum(per_type_duplicates_removed.values()),
        "excluded_total": len(excluded),
        "excluded_by_reason": dict(exclude_reason_counts),
        "already_in_catalog_total": len(already_in_catalog),
        "new_candidates_total": len(new_candidates),
        "new_candidates_by_suggested_area": dict(suggested_area_counts),
        "new_candidates_by_sigungu": dict(sigungu_counts),
        "new_candidates_by_lcls_systm2": dict(lcls_systm2_counts),
        "new_candidates_by_flag": dict(flag_counts),
        "stage1_api_call_count": stage1_api_call_count,
        "stage2_api_call_count": stage2_api_call_count,
        "api_call_count_total": stage1_api_call_count + stage2_api_call_count,
        "partial_due_to_quota": partial,
    }
    # K1 요구사항 5, 전주 J1 요구사항 1 - signgu_codes가 있는 도시(경주·
    # 전주)만 이 키가 생긴다. 서울·부산·제주는 signgu_codes가 빈 튜플이라
    # summary dict 모양이 기존과 한 글자도 다르지 않다. 코드가 하나뿐이면
    # (경주) "expected"가 기존처럼 문자열 하나다 - 여러 개면(전주) 목록과
    # 코드별 수집 건수(collected_by_type_and_code)를 더 담는다.
    if signgu_codes:
        summary["ldong_signgu_cd_filter"] = {
            "expected": signgu_codes[0] if len(signgu_codes) == 1 else list(signgu_codes),
            "mismatch_excluded_total": signgu_mismatch_total,
        }
        if len(signgu_codes) > 1 and per_type_signgu_collected:
            summary["ldong_signgu_cd_filter"]["collected_by_type_and_code"] = per_type_signgu_collected

    # 서울 전용 집계(요구사항 6·7) - 새 키를 통째로 묶어서만 추가한다.
    # city="busan"이면 이 블록이 전혀 실행되지 않아 summary dict 모양이
    # 기존과 한 글자도 다르지 않다.
    if city == "seoul":
        all_kept_combined = new_candidates + already_in_catalog
        all_kept_gu_counts = Counter(extract_seoul_gu(item.get("addr1", "")) for item in all_kept_combined)
        new_gu_counts = Counter((item.get("suggested_gu") or "unknown") for item in new_candidates)
        missing_area_gu_counts = Counter(
            (item.get("suggested_gu") or "unknown") for item in new_candidates if not item.get("suggested_area")
        )
        name_match_duplicates = [
            item for item in already_in_catalog if "이름 일치" in item["already_in_catalog"]["reason"]
        ]
        summary["seoul_extra"] = {
            "candidates_by_suggested_gu_before_catalog_dedup": dict(all_kept_gu_counts),
            "new_candidates_by_suggested_gu": dict(new_gu_counts),
            "new_candidates_missing_area_by_suggested_gu": dict(missing_area_gu_counts),
            "new_candidates_missing_area_total": sum(missing_area_gu_counts.values()),
            "name_match_duplicate_count": len(name_match_duplicates),
            "name_match_duplicate_examples": [
                {
                    "candidate_title": item["title"],
                    "matched_name": item["already_in_catalog"]["matched_name"],
                    "reason": item["already_in_catalog"]["reason"],
                }
                for item in name_match_duplicates[:10]
            ],
        }

    return summary


def collect_place_candidates(
    client: TourApiClient,
    city: str,
    *,
    skip_detail: bool = False,
    max_per_type_by_content_type: dict[str, int] | None = None,
) -> dict:
    """전체 오케스트레이션:
      1단계 - 수집(lDongRegnCd) -> 좌표 필터 -> 중복 판정 -> 품질 플래그
        (이미 normalize_raw_item에서 부여됨) -> area 제안.
      2단계 - 품질 플래그가 없는 신규 후보만 상세 보강(캐시 재사용).
        skip_detail=True면 2단계를 아예 건너뛴다(요구사항 3의
        --list-only/--skip-detail).
    어느 단계에서든 QuotaExceeded가 나면 그 단계까지 모은 결과로
    partial_due_to_quota=True를 세팅해 돌려준다 - 예외를 바깥으로 올리지
    않는다(요구사항 8)."""
    max_per_type = max_per_type_by_content_type or {}
    ldong_regn_cd = TOUR_API_LDONG_REGN_CD_BY_CITY[city]
    # K1 요구사항 4, 전주 J1 요구사항 1 - CityConfig에 시군구 코드가 있으면
    # (경주 하나, 전주 둘) 수집 호출에 같이 넘긴다. 서울·부산·제주는 빈
    # 튜플이라 동작이 그대로다(코드 없이 한 번만 호출).
    signgu_codes = get_city_config(city).signgu_codes
    existing_places = load_existing_places(city)

    call_counter = [0]
    per_type_collected: dict[str, int] = {}
    per_type_total_count: dict[str, int | None] = {}
    per_type_duplicates_removed: dict[str, int] = {}
    per_type_signgu_collected: dict[str, dict[str, int]] = {}
    all_kept: list[dict] = []
    all_excluded: list[dict] = []
    signgu_mismatch_total = 0
    partial = False

    for content_type_id, label in COLLECT_CONTENT_TYPE_LABELS.items():
        max_cap = max_per_type.get(content_type_id)
        print(f"=== {label}(contentTypeId={content_type_id}) 수집 시작 ===", flush=True)
        try:
            raw_items, total_count, duplicates_removed, per_code_collected = fetch_type_candidates_for_signgu_codes(
                client, ldong_regn_cd, content_type_id, call_counter, max_cap=max_cap, signgu_codes=signgu_codes
            )
        except QuotaExceeded:
            partial = True
            print("!! 요청 한도 초과 - 수집을 중단합니다.", flush=True)
            break
        per_type_total_count[label] = total_count
        per_type_duplicates_removed[label] = duplicates_removed
        if len(signgu_codes) > 1:
            per_type_signgu_collected[label] = per_code_collected
        normalized = [normalize_raw_item(raw, content_type_id, city) for raw in raw_items]
        if signgu_codes:
            normalized, signgu_mismatch = partition_signgu_mismatch(normalized, signgu_codes)
            if signgu_mismatch:
                print(
                    f"!! [{content_type_id}] 시군구 불일치 {len(signgu_mismatch)}건 제외"
                    f"(기대 {', '.join(signgu_codes)})",
                    flush=True,
                )
            all_excluded.extend(signgu_mismatch)
            signgu_mismatch_total += len(signgu_mismatch)
        kept, excluded = filter_by_coordinates(normalized, city)
        per_type_collected[label] = len(kept)
        all_kept.extend(kept)
        all_excluded.extend(excluded)
        print(
            f"{label}: totalCount={total_count}, 중복 제거 {duplicates_removed}건, "
            f"{len(kept)}건 통과, {len(excluded)}건 좌표 제외",
            flush=True,
        )

    stage1_api_call_count = call_counter[0]

    new_candidates, already_in_catalog = partition_duplicates(all_kept, existing_places)
    for item in new_candidates:
        if city == "seoul":
            area, note, suggested_gu = suggest_area_seoul(item["addr1"])
            item["suggested_area"] = area
            item["area_note"] = note
            item["suggested_gu"] = suggested_gu
            item["sigungu_name"] = suggested_gu
            item["area_mapping"] = "address_keyword" if area is not None else None
        elif city == "jeju":
            area, note, sigungu_name, suggested_zone = suggest_area_jeju(
                item["ldong_signgu_cd"], item["latitude"], item["longitude"]
            )
            item["suggested_area"] = area
            item["area_note"] = note
            item["sigungu_name"] = sigungu_name
            item["area_mapping"] = None
            item["suggested_zone"] = suggested_zone
        elif city == "gyeongju":
            area, note, sigungu_name = suggest_area_gyeongju(item["ldong_signgu_cd"])
            item["suggested_area"] = area
            item["area_note"] = note
            item["sigungu_name"] = sigungu_name
            item["area_mapping"] = None
        elif city == "busan":
            item["suggested_area"], item["area_note"], item["sigungu_name"], item["area_mapping"] = suggest_area(
                item["ldong_signgu_cd"], item["addr1"]
            )
        else:
            # 전주 J1 요구사항 2 - CityConfig는 있지만 기존 네 도시가 아닌
            # 도시의 기본 동작(경주와 동일). 도시 이름으로 새 분기를
            # 추가하지 않는다.
            area, note, sigungu_name = suggest_area_generic(city, item["ldong_signgu_cd"])
            item["suggested_area"] = area
            item["area_note"] = note
            item["sigungu_name"] = sigungu_name
            item["area_mapping"] = None

    print(
        f"\n1단계 완료: 기존 카탈로그 중복 {len(already_in_catalog)}건, 신규 후보 {len(new_candidates)}건 "
        f"(1단계 API 호출 {stage1_api_call_count}회)",
        flush=True,
    )

    stage2_api_call_count = 0
    if skip_detail:
        print("--list-only/--skip-detail 지정됨 - 상세 보강(2단계)을 건너뜁니다.", flush=True)
    elif not partial:
        # DETAIL_CACHE_PATH를 매번 모듈 전역에서 다시 읽는다(기본 인자로
        # 한 번만 바인딩하지 않음) - 테스트가 이 경로를 monkeypatch로
        # 바꿔치기할 수 있게 하기 위함이며, 실제 운영 동작은 그대로다.
        # 서울은 별도 캐시 경로(get_detail_cache_path)를 쓴다.
        detail_cache_path = get_detail_cache_path(city)
        cache = load_detail_cache(detail_cache_path)
        cache_hits = 0
        enrichable_count = sum(1 for item in new_candidates if not item["flags"])
        enriched_so_far = 0
        for index, item in enumerate(new_candidates):
            if item["flags"]:
                continue  # 의심 플래그가 있는 후보는 상세 호출을 하지 않는다(요구사항 3).
            enriched_so_far += 1
            if item.get("contentid") in cache:
                cache_hits += 1
            print(
                f"상세 보강 {enriched_so_far}/{enrichable_count}: {item['title']} "
                f"(총 API 호출 {call_counter[0]}회, 캐시 적중 {cache_hits}건)",
                flush=True,
            )
            try:
                new_candidates[index] = enrich_candidate(client, item, call_counter, cache)
                save_detail_cache(cache, detail_cache_path)
            except QuotaExceeded:
                partial = True
                print(
                    "!! 상세 보강 중 요청 한도 초과 - 지금까지 모은 결과와 상세 캐시를 저장했습니다. "
                    "다시 실행하면 이어서 진행됩니다.",
                    flush=True,
                )
                break
        stage2_api_call_count = call_counter[0] - stage1_api_call_count

    # 어느 경로를 거쳤든(건너뜀/정상 완료/quota 중단) 모든 후보가 같은
    # 스키마를 갖도록 빠진 상세 필드를 None으로 채운다.
    for item in new_candidates:
        item.setdefault("detail_intro", None)
        item.setdefault("detail_common", None)
        item.setdefault("open_hours", None)
        item.setdefault("closed_days", None)

    summary = build_summary(
        per_type_collected=per_type_collected,
        per_type_total_count=per_type_total_count,
        per_type_duplicates_removed=per_type_duplicates_removed,
        excluded=all_excluded,
        already_in_catalog=already_in_catalog,
        new_candidates=new_candidates,
        stage1_api_call_count=stage1_api_call_count,
        stage2_api_call_count=stage2_api_call_count,
        partial=partial,
        city=city,
        signgu_codes=signgu_codes,
        signgu_mismatch_total=signgu_mismatch_total,
        per_type_signgu_collected=per_type_signgu_collected,
    )

    return {
        "city": city,
        "candidates": new_candidates,
        "excluded": all_excluded,
        "already_in_catalog": already_in_catalog,
        "summary": summary,
    }


def parse_max_per_type_arg(value: str | None) -> dict[str, int]:
    """"12=600,14=400" 같은 문자열을 {"12": 600, "14": 400}으로 바꾼다.
    비어 있으면 빈 dict(덮어쓸 값 없음)."""
    if not value:
        return {}
    result: dict[str, int] = {}
    for pair in value.split(","):
        key, _, raw_value = pair.partition("=")
        result[key.strip()] = int(raw_value.strip())
    return result


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "TourAPI 관광 활동 후보 장소(관광지/문화시설/레포츠/쇼핑)를 읽기 전용으로 "
            "수집해 local_only/reports/에 중간 산출물 JSON을 만든다. "
            "destinations/*.json 카탈로그는 수정하지 않는다."
        )
    )
    parser.add_argument(
        "--city",
        default="busan",
        choices=sorted(set(CITY_COLLECTION_CONFIG) | set(CITY_CONFIGS)),
        help="수집할 도시 (기본: busan) - CITY_COLLECTION_CONFIG에 없어도 place_expansion.city_config.CITY_CONFIGS에 있으면 수집할 수 있다",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="1단계(목록 수집·좌표 필터·중복 판정·품질 플래그·area 제안)만 하고 상세 보강(2단계)은 건너뜀",
    )
    parser.add_argument(
        "--skip-detail",
        action="store_true",
        help="--list-only와 동일 - 상세 보강(2단계)을 건너뜀",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="결과 JSON 저장 경로 (기본: 도시별 CITY_COLLECTION_CONFIG[city]['out_path'])",
    )
    parser.add_argument(
        "--max-per-type",
        default=None,
        help='타입별 수집 상한을 덮어씀, 예: "12=600,14=400" (기본: 도시별 default_max_per_type)',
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
    skip_detail = args.list_only or args.skip_detail

    max_per_type = dict(get_city_collection_config(args.city).get("default_max_per_type") or {})
    max_per_type.update(parse_max_per_type_arg(args.max_per_type))

    result = collect_place_candidates(
        client, args.city, skip_detail=skip_detail, max_per_type_by_content_type=max_per_type or None
    )

    out_path = args.out if args.out is not None else get_city_collection_config(args.city)["out_path"]
    out_path = out_path if out_path.is_absolute() else PROJECT_ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = result["summary"]
    print(f"\n=== {args.city} 활동 후보 수집 결과 ===")
    print(f"타입별 totalCount: {summary['total_count_by_type']}")
    print(f"타입별 수집(좌표 필터 통과): {summary['collected_by_type']}")
    print(
        f"contentid 중복 제거: 총 {summary['duplicates_removed_total']}건 "
        f"{summary['duplicates_removed_by_type']}"
    )
    print(f"좌표 제외: {summary['excluded_total']}건 {summary['excluded_by_reason']}")
    signgu_filter = summary.get("ldong_signgu_cd_filter")
    if signgu_filter:
        print(f"시군구 필터 적용: {signgu_filter['expected']}, 응답 중 다른 시군구 {signgu_filter['mismatch_excluded_total']}건")
        collected_by_code = signgu_filter.get("collected_by_type_and_code")
        if collected_by_code:
            print(f"코드별 조회 건수: {collected_by_code}")
    print(f"기존 카탈로그 중복: {summary['already_in_catalog_total']}건")
    print(f"신규 후보: {summary['new_candidates_total']}건")
    print(f"신규 후보 suggested_area 분포: {summary['new_candidates_by_suggested_area']}")
    print(f"신규 후보 시군구 분포: {summary['new_candidates_by_sigungu']}")
    print(f"신규 후보 lclsSystm2 분포: {summary['new_candidates_by_lcls_systm2']}")
    print(f"신규 후보 품질 플래그 분포: {summary['new_candidates_by_flag']}")
    print(
        f"1단계 API 호출 {summary['stage1_api_call_count']}회, "
        f"2단계 API 호출 {summary['stage2_api_call_count']}회, "
        f"합계 {summary['api_call_count_total']}회"
    )
    seoul_extra = summary.get("seoul_extra")
    if seoul_extra:
        print(f"[서울] 구별 후보 분포(기존 카탈로그 중복 제외 전): {seoul_extra['candidates_by_suggested_gu_before_catalog_dedup']}")
        print(f"[서울] 신규 후보 구별 분포(중복 제외 후): {seoul_extra['new_candidates_by_suggested_gu']}")
        print(
            f"[서울] area 제안이 비어 있는 신규 후보: {seoul_extra['new_candidates_missing_area_total']}건 "
            f"{seoul_extra['new_candidates_missing_area_by_suggested_gu']}"
        )
        print(
            f"[서울] 이름 일치로 판정된 기존 카탈로그 중복: {seoul_extra['name_match_duplicate_count']}건 "
            f"(예시 최대 10건은 저장된 JSON의 summary.seoul_extra.name_match_duplicate_examples 참고)"
        )
    if summary["partial_due_to_quota"]:
        print("\n!! TourAPI 요청 한도를 초과해 중단했습니다. 다시 실행하면 이어서 진행됩니다.")

    # 요구사항 4 - --list-only 탐색 요약(도시 공통 함수지만, 제주 외 도시는
    # suggested_zone 필드도 없고 키워드 그룹도 없어 아무것도 추가로
    # 출력되지 않는다 - 부산·서울 기존 출력은 그대로다).
    if args.list_only:
        zone_counts = compute_suggested_zone_counts(result["candidates"])
        if zone_counts:
            print(f"\n[탐색] suggested_zone별 신규 후보 수: {zone_counts}")
        keyword_groups = CITY_EXPLORATION_NAME_KEYWORDS.get(args.city)
        if keyword_groups:
            keyword_counts = compute_name_keyword_counts(result["candidates"], keyword_groups)
            print("[탐색] 이름 키워드별 신규 후보 수:")
            for group, info in keyword_counts.items():
                print(f"  - {group}: {info['count']}건 (예시: {info['examples']})")

    print(f"\n저장 위치: {out_path}")


if __name__ == "__main__":
    main()
