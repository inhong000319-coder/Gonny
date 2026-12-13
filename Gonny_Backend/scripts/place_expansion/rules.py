"""공통 규칙(R1~R6) - 도시 이름·구역 이름·장소 수를 하드코딩하지 않는다.
전부 city_config(좌표 범위 등)나 대상 도시 카탈로그에서 계산한다.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.domains.destination_catalog.schemas import ALTERNATE_TIER, PlaceData
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km

from .city_config import CityConfig, ThemeMainCap
from .mapping import (
    LCLS_SYSTM2_MAPPING,
    RELIGION_PERFORMANCE_CAP_PER_AREA,
    RELIGION_PERFORMANCE_CODES,
    classification_cap_key,
    classification_cap_ratio,
)

def contentid_sort_key(record: dict) -> tuple[bool, str]:
    """정렬 키로 그대로 쓰기 안전한 (None 여부, 문자열). TourAPI 원자료에는
    간혹 contentid가 빈 문자열이라 None으로 정규화된 레코드가 섞여 있다
    (collect_place_candidates.py의 normalize_raw_item 참고 - 실측: 제주
    원자료에 1건). contentid 기준으로 그냥 정렬하면(key=lambda r:
    r["contentid"]) None과 str을 비교하려다 TypeError가 난다(요구사항
    1(e) - force_exclude override 사용 중 report.decision_rows에서 실제로
    재현됨). 이 키로 바꾸면 None인 레코드는 항상 맨 앞으로 모이고, 나머지는
    기존처럼 contentid 오름차순을 유지한다."""
    contentid = record.get("contentid")
    return (contentid is None, contentid or "")


def score_sort_key(item: dict) -> tuple:
    """점수 내림차순 + contentid 오름차순(동점 결정성) 정렬 키 - contentid가
    None이어도 TypeError 없이 비교된다(contentid_sort_key와 같은 이유,
    요구사항 1(e))."""
    contentid_is_none, contentid_value = contentid_sort_key(item)
    return (-item["score"], contentid_is_none, contentid_value)


# --- R1: 제외 ----------------------------------------------------------------

# 이름 패턴 제외(국내 공통 비관광 시설, 규칙서 §4 R1 그대로).
# "원자력홍보관"·"축구공원"·"산림환경연구원"은 경주 K3/K4a에서 경주만의
# 도시별 예외(CityConfig.name_exclusion_patterns)로 추가했던 값인데, K4b
# (2026.12.12, 요구사항 2)에서 여기로 옮겼다 - 비관광 시설 제외는 성격상
# 이미 있는 다른 항목들과 같은 공통 규칙이지 경주만의 예외가 아니라는
# 판단. 옮긴 뒤 서울·부산·제주 raw로 엔진을 다시 돌려(mains_ids·
# alternates_ids 전체 비교) 결과가 완전히 같음을 확인했다 - 부산 raw에
# "고리원자력홍보관"(contentid 3015483)이 실제로 "원자력홍보관" 패턴에
# 걸리지만, 이 후보는 cpyrhtDivCd=Type3(1유형 사진 없음)이라 이동 전부터
# 이미 사진 정책(not_type1_photo)으로 메인·대안 양쪽 다 빠져 있었다 -
# 제외 사유만 바뀌고(사진 정책 -> 이름 패턴) 최종 메인·대안 구성에는
# 영향이 없다. 서울·제주 raw에는 이 세 이름과 같은 후보가 없었다.
EXCLUDE_NAME_PATTERNS: list[str] = [
    "근린공원", "어린이공원", "소공원", "체육공원", "놀이터", "배수지", "정수장", "정수센터",
    "교통안전", "안전체험", "생활체육", "복지관", "청소년", "수련", "주민센터", "도서관",
    "구민", "나눔누리", "위령비", "충혼", "초등학교", "중학교", "고등학교",
    "원자력홍보관", "축구공원", "산림환경연구원",
]

# 후보끼리 이름 유사도 임계값 - scripts/add_busan_restaurants_expansion.py 등
# 식당용 중복 판정의 0.45를 처음에 그대로 썼었는데, 관광지 이름은 식당보다
# 짧고 "공원·박물관·화랑·갤러리·시장" 같은 흔한 접미사를 훨씬 많이 공유해
# 0.45에서는 완전히 다른 장소(예: "선화랑"/"가람화랑", "덕수궁 돌담길"/
# "덕수궁 중명전")가 대량으로 묶였다(서울 raw에서 실측 79건). 실제 raw
# 데이터에서 진짜 다른 장소끼리의 최고 유사도가 0.842(부산 "부산요트투어
# 고고요트"/"부산 요트투어 요트야", 둘 다 다른 업체)였던 것까지 확인하고
# 0.9로 올렸다 - 정규화 이름이 완전히 같은 경우(공백 차이 등)는 별도로
# 항상 중복으로 본다. "종묘"/"종묘광장공원"처럼 한쪽이 다른 쪽에 포함되는
# 관계는 중복으로 보지 않는다(요구사항 그대로).
CANDIDATE_DUPLICATE_SIMILARITY_THRESHOLD = 0.9
CANDIDATE_DUPLICATE_DISTANCE_M = 300.0

# 괄호(모든 종류) 내용과 공백·특수문자를 지운 이름 - 후보끼리 중복 판정에만
# 쓴다. "[유네스코 세계유산]" 같은 꼬리표 하나만 지우는 _normalize_tour_api_
# title보다 더 적극적으로 지운다(요구사항 "공백·괄호 내용·특수문자 제거").
_BRACKET_CONTENT_PATTERN = re.compile(r"[\(\[\{（［｛].*?[\)\]\}）］｝]")
_NON_WORD_CHAR_PATTERN = re.compile(r"[^\w]")


def normalize_candidate_name_for_duplicate(title: str) -> str:
    without_brackets = _BRACKET_CONTENT_PATTERN.sub("", title)
    return _NON_WORD_CHAR_PATTERN.sub("", without_brackets)


# --- 선정 품질 개선 규칙(도시 공통, PR #186/#187 보정 검증 결과 반영) -----------

# 하위 시설: 정규화한 이름이 다른 장소(기존 카탈로그 또는 이번 배치의 다른
# 후보) 이름으로 시작하고 300m 이내면 그 장소의 하위 시설로 보고 대안으로
# 내린다("경희궁 숭정전" -> "경희궁", "덕수궁 돈덕전" -> "덕수궁" 등). 상위
# 시설 이름이 너무 짧으면(1글자) 우연한 접두어 일치가 날 수 있어 최소
# 길이를 둔다. 궁궐처럼 부지가 넓은 시설은 건물별 좌표가 300m를 넘는 경우가
# 있어(실측: "경복궁 건청궁" 805m, "덕수궁 중명전" 402m) 이 거리 안에서는
# 못 잡는다 - 임의로 거리를 늘리지 않고 보고서에 그대로 남긴다.
SUB_FACILITY_DISTANCE_M = 300.0
SUB_FACILITY_MIN_PARENT_NAME_LENGTH = 2


# 접두어+거리는 맞아도 접미 부분이 독자적인 명소 이름(거리·시장·마을 등)
# 이면 "하위 시설"로 보지 않는다 - "국제시장 젊음의거리"(국제시장의 하위
# 시설이 아니라 그 옆의 독립된 번화가 이름)가 오탐되는 것을 실측으로
# 확인했다. "궁/전/당/각/문/관" 같은 건물 단위 접미(경희궁 숭정전 등)나
# 상위 시설 이름 뒤에 단일 건물명만 붙는 형태(덕수궁 돈덕전 등)는 이
# 목록에 없으므로 그대로 하위 시설로 남는다(과적합 방지 - 요구사항에 없는
# 접미사까지 임의로 추가하지 않았다).
SUB_FACILITY_INDEPENDENT_LANDMARK_SUFFIXES = ["거리", "길", "골목", "시장", "광장", "마을", "단지"]


def is_independent_landmark_name(normalized_name: str) -> bool:
    return any(normalized_name.endswith(suffix) for suffix in SUB_FACILITY_INDEPENDENT_LANDMARK_SUFFIXES)


def find_sub_facility_parent(
    item_contentid: str,
    normalized_name: str,
    latitude: float,
    longitude: float,
    parent_pool: list[tuple[str, str, float, float]],
) -> str | None:
    """parent_pool: (식별자, 정규화이름, 위도, 경도) 목록. 일치하는 상위
    시설이 여럿이면 가장 긴(구체적인) 이름을, 길이가 같으면 식별자
    오름차순을 택한다(결정성)."""
    if is_independent_landmark_name(normalized_name):
        return None
    best: tuple[str, str] | None = None
    for parent_id, parent_name, parent_lat, parent_lng in parent_pool:
        if parent_id == item_contentid or len(parent_name) < SUB_FACILITY_MIN_PARENT_NAME_LENGTH:
            continue
        if parent_name == normalized_name or not normalized_name.startswith(parent_name):
            continue
        if abs(latitude - parent_lat) > 0.01 or abs(longitude - parent_lng) > 0.01:
            continue
        distance_km = haversine_distance_km(latitude, longitude, parent_lat, parent_lng)
        if distance_km * 1000 > SUB_FACILITY_DISTANCE_M:
            continue
        if best is None or len(parent_name) > len(best[1]) or (len(parent_name) == len(best[1]) and parent_id < best[0]):
            best = (parent_id, parent_name)
    return best[0] if best else None


def compute_sub_facility_parents(annotated: list[dict], existing_places: list[dict]) -> dict[str, str]:
    """annotated(score/area 배정이 끝난 이번 배치 후보)의 contentid ->
    하위 시설이면 상위 시설 식별자(카탈로그면 "catalog:<id>", 이번 배치
    후보면 그 contentid), 아니면 키 없음."""
    parent_pool: list[tuple[str, str, float, float]] = []
    for place in existing_places:
        if not place.get("is_active", True):
            continue
        if place.get("latitude") is None or place.get("longitude") is None:
            continue
        parent_pool.append((
            f"catalog:{place['id']}",
            normalize_candidate_name_for_duplicate(place["name"]),
            place["latitude"],
            place["longitude"],
        ))
    for item in annotated:
        parent_pool.append((
            item["contentid"],
            normalize_candidate_name_for_duplicate(item["title"]),
            item["latitude"],
            item["longitude"],
        ))

    result: dict[str, str] = {}
    for item in annotated:
        normalized_name = normalize_candidate_name_for_duplicate(item["title"])
        parent = find_sub_facility_parent(item["contentid"], normalized_name, item["latitude"], item["longitude"], parent_pool)
        if parent is not None:
            result[item["contentid"]] = parent
    return result


def common_prefix_length(a: str, b: str) -> int:
    length = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        length += 1
    return length


def compute_shared_name_cluster_losers(
    annotated: list[dict], classification_codes: tuple[str, ...], min_prefix_len: int, distance_km: float
) -> set[str]:
    """(요구사항 2, J3) lcls_systm2가 classification_codes 중 하나인
    후보들 중, 이름 앞 min_prefix_len자 이상이 같고 distance_km 이내인
    묶음에서 점수가 가장 높은 하나만 남기고 나머지의 contentid를 돌려준다
    (그 묶음은 메인 자격을 잃는다, 사유 "shared_name_cluster").
    classification_codes가 비어 있으면(기본값) 빈 집합 - 서울·부산 영향
    없음. R2-1 하위 시설 독립 명소 접미사 예외(거리·길·골목·시장·광장·
    마을·단지)는 이 군집 판정과는 별개다 - 이 규칙은 그 예외와 무관하게
    "금능돌담해변길"처럼 "길"로 끝나는 이름도 군집 대상으로 본다(작업
    지시가 요구한 사례)."""
    if not classification_codes:
        return set()

    candidates = [item for item in annotated if item["lcls_systm2"] in classification_codes]

    # union-find로 묶음을 만든다(결정성: contentid 오름차순으로 순회).
    candidates.sort(key=lambda item: item["contentid"])
    parent: dict[str, str] = {item["contentid"]: item["contentid"] for item in candidates}

    def find(x: str) -> str:
        while parent[x] != x:
            x = parent[x]
        return x

    def union(x: str, y: str) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[max(rx, ry)] = min(rx, ry)

    for i, a in enumerate(candidates):
        for b in candidates[i + 1:]:
            if common_prefix_length(a["title"], b["title"]) < min_prefix_len:
                continue
            if haversine_distance_km(a["latitude"], a["longitude"], b["latitude"], b["longitude"]) > distance_km:
                continue
            union(a["contentid"], b["contentid"])

    clusters: dict[str, list[dict]] = {}
    for item in candidates:
        clusters.setdefault(find(item["contentid"]), []).append(item)

    losers: set[str] = set()
    for members in clusters.values():
        if len(members) < 2:
            continue
        members.sort(key=score_sort_key)
        for loser in members[1:]:
            losers.add(loser["contentid"])
    return losers


# 소형 갤러리: VE07(박물관·전시) 중 "갤러리"/"대안공간"/"아트스페이스"가
# 있고 "박물관"/"미술관"이 없으면 대안 전용 - 실측(서울 raw)에서 이런
# 이름의 장소는 대부분 개인 화랑 규모라 메인급 랜드마크가 아니었다(유엠
# 갤러리, 갤러리 나우, 갤러리JJ, 대안공간 루프 등).
SMALL_GALLERY_KEYWORDS = ["갤러리", "대안공간", "아트스페이스"]
GALLERY_MAIN_EXCEPTION_KEYWORDS = ["박물관", "미술관"]


def is_small_gallery(lcls_systm2: str, title: str) -> bool:
    if lcls_systm2 != "VE07":
        return False
    if any(keyword in title for keyword in GALLERY_MAIN_EXCEPTION_KEYWORDS):
        return False
    return any(keyword in title for keyword in SMALL_GALLERY_KEYWORDS)


# 이름 패턴상 메인 제외(대안 허용) - EXCLUDE_NAME_PATTERNS(R1, 완전 제외)와
# 다르게 대안 전용으로만 둔다. "사당"은 일반 명사로 쓰지 않는다 - 실측
# 데이터에 "국회의사당"(VE01, 어엿한 랜드마크)이 "사당"을 포함해 오탐이
# 나는 것을 직접 확인했다 - 대신 구체적인 이름("의열사")만 쓴다.
NAME_PATTERN_ALTERNATE_ONLY: list[str] = [
    "기념탑", "충렬탑", "의용단", "의열사", "가옥", "고택", "생가", "문화회관", "경모궁지",
]
# "기념관"은 일괄 제외하지 않는다 - 안중근의사기념관·백범김구기념관처럼
# VE07(박물관류)로 분류되고 Type1 사진이 있는 기념관은 실제 메인급
# 랜드마크인 경우가 많아서다(실측 확인). 그 조건을 못 채우는 기념관만
# 대안 전용으로 내린다.
MEMORIAL_HALL_PATTERN = "기념관"

# 이름 "끝" 기준 패턴(요구사항 3: "오탐 방지를 위해 패턴은 이름 끝/단어
# 경계 기준으로 구현") - 위 NAME_PATTERN_ALTERNATE_ONLY(부분 일치)와 달리
# 끝에 붙은 "(부산)" 같은 꼬리표는 떼고 비교한다.
_TRAILING_BRACKET_TAG_PATTERN = re.compile(r"[\(\[\{（［｛][^\(\[\{（［｛]*?[\)\]\}）］｝]\s*$")


def strip_trailing_bracket_tag(title: str) -> str:
    return _TRAILING_BRACKET_TAG_PATTERN.sub("", title).strip()


# 조각상·동상류 - "백마고지 3용사의 상"·"유관순열사상" 실측 확인. "상" 한
# 글자만 보면 오탐이 흔해 실제 쓰이는 전체 접미사만 끝 기준으로 본다.
STATUE_NAME_SUFFIXES = ["의 상", "사의 상", "열사상", "동상"]
# 스케이트장류·상가류 - 레저 시설/상가라 관광 메인감이 아니다("롯데월드
# 아이스링크"·"세운전자상가" 등 실측 확인).
RINK_AND_MARKET_SUFFIXES = ["아이스링크", "스케이트장", "전자상가"]
# 둘레길 전체가 아니라 그 중 한 구간 표기("2코스 2구간")일 때만 잡는다.
TRAIL_SEGMENT_PATTERN = re.compile(r"\d+코스\s*\d+구간$")
# 소형 사찰류(선원·암자·정사) - 대개 소규모 부속 시설이라 "대표 사찰"급이
# 아니다("옥련선원" 등 실측 확인, 전부 HS03). compute_religion_
# representative_ids도 이 목록으로 대표 예외 대상에서 제외한다(요구사항4).
SMALL_TEMPLE_SUFFIXES = ["선원", "암자", "정사"]
# 기념 구조물(비석·탑) - 이름 "끝"이 비/탑으로 끝나는 경우만 잡는다(끝
# 기준이라 "비원"·"비봉"·"비석골"처럼 "비"가 접두·중간에 오는 실제 지명은
# 애초에 걸리지 않는다 - endswith이므로 단어 경계를 따로 구현할 필요가
# 없다). "위령비"는 이미 R1(EXCLUDE_NAME_PATTERNS)에서 완전히 제외되지만,
# 요구사항에 나열된 항목이라 이 목록에도 그대로 남긴다(실제로는 R1에서
# 먼저 걸려 도달하지 않는다). 더 구체적인 접미를 먼저 검사해 사유 코드가
# 더 설명적으로 남게 한다(예: "불굴의 기념비" -> "기념비", 그 외 "~비"
# 전부 -> "비").
MEMORIAL_STRUCTURE_SUFFIXES = ["기념비", "추모비", "위령비", "탑", "비"]


def is_small_temple(title: str) -> bool:
    end_trimmed = strip_trailing_bracket_tag(title)
    return any(end_trimmed.endswith(suffix) for suffix in SMALL_TEMPLE_SUFFIXES)


def match_alternate_only_name_pattern(candidate: dict) -> str | None:
    title = candidate["title"]
    for pattern in NAME_PATTERN_ALTERNATE_ONLY:
        if pattern in title:
            return pattern
    if MEMORIAL_HALL_PATTERN in title:
        if candidate["lcls_systm2"] == "VE07" and is_type1_photo(candidate):
            return None
        return MEMORIAL_HALL_PATTERN
    end_trimmed = strip_trailing_bracket_tag(title)
    for suffix in STATUE_NAME_SUFFIXES:
        if end_trimmed.endswith(suffix):
            return suffix
    for suffix in RINK_AND_MARKET_SUFFIXES:
        if end_trimmed.endswith(suffix):
            return suffix
    if TRAIL_SEGMENT_PATTERN.search(end_trimmed):
        return "N코스 N구간"
    for suffix in SMALL_TEMPLE_SUFFIXES:
        if end_trimmed.endswith(suffix):
            return suffix
    for suffix in MEMORIAL_STRUCTURE_SUFFIXES:
        if end_trimmed.endswith(suffix):
            return suffix
    return None


# 자연 대표지(NATURE 분류군: NA01~05, VE01, VE03) 거리 초과 예외 - 같은
# 분류군 후보가 2km 이내에 2곳 이상 모이면("묶음") 신규 구역 제안으로
# 돌리고 메인 자동 편입은 금지한다. 혼자면("단독") 기존처럼 거리 초과로
# 대안 처리한다.
NATURE_CLUSTER_MAX_DISTANCE_KM = 2.0
NATURE_CLUSTER_MIN_SIZE = 2


def compute_nature_distance_clusters(candidates: list[dict]) -> dict[str, dict]:
    """candidates는 NATURE 분류군이면서 구역 배정 거리 조건을 못 채운
    항목만 넘긴다. 반환: contentid -> {"cluster_id", "cluster_size", "members"}.

    같은 행정구역(administrative_area_name)인 후보끼리만 묶는다(2026.12.06
    수정) - 순수 거리 기준으로만 묶으면 구를 가로질러 섞인다(실측: 노원구
    묶음에 거리상 가까운 중랑구 "봉화산"이 섞여 들어옴). 행정구역이 다른
    후보는 이 조건 때문에 애초에 같은 묶음으로 union되지 않으므로, 자기
    행정구역 안에서만(같은 union-find를 그대로 쓰므로 자동으로) 다시
    평가된다 - 동반 후보가 없으면 묶음 크기 1로 남아 기존처럼 "단독"
    (distance_exceeded)으로 처리된다. 후보를 더 제외하거나 추가하지
    않는다 - 모든 후보가 그대로 cluster_id를 받는다(중복·누락 없음)."""
    ids = [c["contentid"] for c in candidates]
    parent = {cid: cid for cid in ids}

    def find(x: str) -> str:
        while parent[x] != x:
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(len(candidates)):
        a = candidates[i]
        for j in range(i + 1, len(candidates)):
            b = candidates[j]
            if a["administrative_area_name"] != b["administrative_area_name"]:
                continue
            if abs(a["latitude"] - b["latitude"]) > 0.02 or abs(a["longitude"] - b["longitude"]) > 0.02:
                continue
            distance_km = haversine_distance_km(a["latitude"], a["longitude"], b["latitude"], b["longitude"])
            if distance_km <= NATURE_CLUSTER_MAX_DISTANCE_KM:
                union(a["contentid"], b["contentid"])

    members_by_root: dict[str, list[str]] = {}
    for cid in ids:
        members_by_root.setdefault(find(cid), []).append(cid)

    result: dict[str, dict] = {}
    for root, members in members_by_root.items():
        sorted_members = sorted(members)
        for cid in members:
            result[cid] = {"cluster_id": root, "cluster_size": len(members), "members": sorted_members}
    return result


# 종교·공연장(HS03·VE06) 구역당 대표 1곳 메인 허용(옵션, 기본 True) - 공공
# 누리 1유형 사진이 있는 후보 중 구역별 점수 최고 1곳만 "메인 불가" 분류
# 규칙(및 거리 조건, 2026.12.06 추가 - 범어사가 분류 예외는 받고도 거리
# 조건에서 다시 떨어지던 문제)을 적용하지 않는다. 소형 사찰류(선원·암자·
# 정사)는 대표 후보 풀에서 제외한다("옥련선원"이 단순 동점 1순위라는
# 이유만으로 구역 대표가 되어, 정작 그 구역의 더 대표성 있는 종교시설이
# 예외를 못 받던 문제 - 실측 확인). 나머지는 기존처럼 RELIGION_
# PERFORMANCE_CAP_PER_AREA(구역당 2곳)로 대안 전용 상한을 그대로 적용한다.
# 부산 보정 검증에서 범어사·해동용궁사 같은 대표 사찰이 사람 판단으로는
# 메인인데 규칙상 항상 대안으로 빠지는 것을 확인하고 옵션으로 추가했다 -
# 서울 raw의 종교 분류는 전부 HS03/VE06이 아니라 HS01(역사유적, 메인
# 허용)이라 이 옵션이 서울 결과에는 영향을 주지 않는다(직접 확인).
def compute_religion_representative_ids(annotated: list[dict]) -> set[str]:
    best_by_area: dict[str, tuple[tuple, str]] = {}
    for item in annotated:
        if item["lcls_systm2"] not in RELIGION_PERFORMANCE_CODES:
            continue
        if item["area"] is None or not is_type1_photo(item):
            continue
        if is_small_temple(item["title"]):
            continue
        key = score_sort_key(item)
        current = best_by_area.get(item["area"])
        if current is None or key < current[0]:
            best_by_area[item["area"]] = (key, item["contentid"])
    return {contentid for (_, contentid) in best_by_area.values()}


def match_name_pattern(title: str) -> str | None:
    for pattern in EXCLUDE_NAME_PATTERNS:
        if pattern in title:
            return pattern
    return None


def has_no_image(candidate: dict) -> bool:
    return not candidate.get("has_firstimage")


def is_type1_photo(candidate: dict) -> bool:
    """공공누리 1유형 사진 여부. collect_place_candidates.py는
    detailImage2를 부르지 않으므로(1단계는 areaBasedList2의 대표 이미지
    cpyrhtDivCd, 2단계는 detailCommon2의 대표 이미지 cpyrhtDivCd), 2단계가
    돌았으면 detail_common 쪽을, 아니면(--list-only) raw(areaBasedList2)
    쪽을 쓴다 - 둘 다 "대표 이미지 1장" 기준이라 같은 의미다."""
    detail_common = candidate.get("detail_common") or {}
    code = detail_common.get("cpyrhtDivCd") or (candidate.get("raw") or {}).get("cpyrhtDivCd")
    return code == "Type1"


def resolve_classification(lcls_systm2: str | None):
    if lcls_systm2 is None:
        return None
    return LCLS_SYSTM2_MAPPING.get(lcls_systm2)


@dataclass
class ExclusionResult:
    excluded: list[dict]  # 각 항목에 "exclusion_reason" 키가 붙는다
    survivors: list[dict]


def apply_already_in_catalog_exclusion(candidates: list[dict], existing_places: list[dict]) -> ExclusionResult:
    """(Gonny 경주 확장 K3 요구사항 1) raw 후보의 contentid가 기존 카탈로그
    장소의 content_id와 같으면 사유 "already_in_catalog"로 제외한다 -
    engine.run_engine이 R1보다 먼저 돌린다.

    collect_place_candidates.py는 수집 시점에 이미 같은 방식(content_id
    비교)으로 already_in_catalog를 걸러 raw json의 candidates에서 뺀다 -
    보통은 이 함수에 들어오는 입력에 중복이 전혀 없다. 하지만 raw 파일이
    기존 카탈로그가 content_id를 받기 전에 수집됐다면(경주 K1 원자료가
    K2b에서 기존 장소에 content_id를 채우기 전에 수집된 경우가 실제
    사례다) 그 시점엔 비교 대상이 없어 걸러지지 않은 항목이 남아 있을 수
    있다 - 이 함수는 그런 "낡은 원자료" 상황에 대한 안전망이다."""
    existing_content_ids = {p["content_id"] for p in existing_places if p.get("content_id")}
    if not existing_content_ids:
        return ExclusionResult(excluded=[], survivors=list(candidates))
    excluded: list[dict] = []
    survivors: list[dict] = []
    for candidate in candidates:
        if candidate["contentid"] in existing_content_ids:
            excluded.append({**candidate, "exclusion_reason": "already_in_catalog"})
        else:
            survivors.append(candidate)
    return ExclusionResult(excluded=excluded, survivors=survivors)


def apply_r1_exclusions(candidates: list[dict], force_include: frozenset[str] = frozenset()) -> ExclusionResult:
    """R1 - flags/이름 패턴/분류 unmapped/이미지 없음을 차례로 검사한다.
    카탈로그 중복은 collect_place_candidates.py가 이미 걸러서 보통 여기
    입력에는 안 들어있다고 가정한다(engine.run_engine이 이 함수보다 먼저
    apply_already_in_catalog_exclusion으로 다시 한번 안전망을 건다 - K3).
    후보끼리 중복은 이 함수가 끝난 뒤 apply_candidate_duplicate_
    exclusion으로 별도 처리한다(좌표가 있어야 비교할 수 있어서).

    force_include(요구사항 7)는 이름 패턴·플래그 제외만 해제한다 - 분류
    unmapped·이미지 없음·좌표 없음은 force_include로도 해제되지 않는다."""
    excluded: list[dict] = []
    survivors: list[dict] = []

    for candidate in candidates:
        overridden = candidate["contentid"] in force_include
        flags = candidate.get("flags") or []
        if flags and not overridden:
            excluded.append({**candidate, "exclusion_reason": f"quality_flag:{flags[0]}"})
            continue

        name_pattern = match_name_pattern(candidate["title"])
        if name_pattern is not None and not overridden:
            excluded.append({**candidate, "exclusion_reason": f"name_pattern:{name_pattern}"})
            continue

        rule = resolve_classification(candidate.get("lcls_systm2"))
        if rule is None:
            excluded.append({**candidate, "exclusion_reason": "unmapped"})
            continue

        if has_no_image(candidate):
            excluded.append({**candidate, "exclusion_reason": "no_image"})
            continue

        if candidate.get("latitude") is None or candidate.get("longitude") is None:
            excluded.append({**candidate, "exclusion_reason": "coord_missing"})
            continue

        survivors.append(candidate)

    return ExclusionResult(excluded=excluded, survivors=survivors)


def apply_candidate_duplicate_exclusion(candidates: list[dict]) -> ExclusionResult:
    """후보끼리 중복 - R1 마지막 bullet. 정규화 이름이 완전히 같거나
    (공백 차이 등), 유사도가 0.9 이상이면서 둘 다 300m 이내일 때만
    중복으로 본다 - 포함 관계("종묘"/"종묘광장공원")는 중복이 아니다.
    결정성 보장을 위해 정렬 순서(contentid 오름차순)대로 훑으면서, 이미
    살아남은 후보와만 비교한다(먼저 나온 content_id가 낮은 쪽이 남는다).
    O(n^2) 비교를 피하려고 거리(싼 연산)를 먼저 걸러 좌표가 300m보다 먼
    쌍은 문자열 유사도 계산 자체를 안 한다."""
    ordered = sorted(candidates, key=contentid_sort_key)
    kept: list[dict] = []
    excluded: list[dict] = []
    normalized_cache = {c["contentid"]: normalize_candidate_name_for_duplicate(c["title"]) for c in ordered}

    for candidate in ordered:
        lat, lng = candidate["latitude"], candidate["longitude"]
        normalized_title = normalized_cache[candidate["contentid"]]
        duplicate_of = None
        for kept_candidate in kept:
            k_lat, k_lng = kept_candidate["latitude"], kept_candidate["longitude"]
            # 대략적인 위경도 차이로 먼저 거르고(0.01도 ~= 1.1km, 300m보다
            # 넉넉히 크게 잡아 거짓 음성 없이 걸러낸다), 통과한 쌍만 정확한
            # haversine 거리를 계산한다.
            if abs(lat - k_lat) > 0.01 or abs(lng - k_lng) > 0.01:
                continue
            distance_km = haversine_distance_km(lat, lng, k_lat, k_lng)
            if distance_km * 1000 > CANDIDATE_DUPLICATE_DISTANCE_M:
                continue
            kept_title = normalized_cache[kept_candidate["contentid"]]
            if not normalized_title or not kept_title:
                continue
            if normalized_title == kept_title:
                duplicate_of = kept_candidate["contentid"]
                break
            similarity = SequenceMatcher(None, normalized_title, kept_title).ratio()
            if similarity >= CANDIDATE_DUPLICATE_SIMILARITY_THRESHOLD:
                duplicate_of = kept_candidate["contentid"]
                break
        if duplicate_of is not None:
            excluded.append({**candidate, "exclusion_reason": f"candidate_duplicate_of:{duplicate_of}"})
        else:
            kept.append(candidate)

    return ExclusionResult(excluded=excluded, survivors=kept)


# --- 도시 전용 제외(§7 CityConfig 확장, 제주 엔진 보강 J2) ---------------------
#
# city_config의 값이 비어 있으면(기본값) 아무것도 제외하지 않아 서울·부산
# 동작에 영향이 없다 - 이 함수들은 도시 이름을 하드코딩하지 않는다.


def find_island_exclusion(candidate: dict, island_exclusions: tuple) -> str | None:
    """후보 좌표가 섬 제외 원형 중 하나에 들어가면 그 섬 이름을 돌려준다
    (여러 원에 겹치면 island_exclusions 순서상 먼저 나오는 쪽). 좌표가
    없으면 애초에 비교할 수 없으므로 None(이미 R1에서 coord_missing으로
    따로 처리된다).

    이름이 섬 이름과 완전히 같은 후보는 좌표와 무관하게 같이 제외한다 -
    TourAPI가 섬 자체를 대표하는 항목(예: "비양도")의 좌표를 실제 섬이
    아니라 인근 본섬 좌표로 잘못 등록해 두는 경우가 있어(실측 확인 -
    local_only/reports/place_candidates_jeju_raw.json의 비양도, 본섬 한림항
    근방 좌표), 좌표 원형만으로는 이런 항목을 못 잡는다."""
    title = candidate.get("title", "")
    for island in island_exclusions:
        if title == island.name:
            return island.name
    lat, lng = candidate.get("latitude"), candidate.get("longitude")
    if lat is None or lng is None:
        return None
    for island in island_exclusions:
        distance_km = haversine_distance_km(lat, lng, island.center_latitude, island.center_longitude)
        if distance_km <= island.radius_km:
            return island.name
    return None


def match_any_pattern(title: str, patterns: tuple[str, ...]) -> str | None:
    """patterns 중 title에 포함된 첫 패턴(이름 포함 여부만 보는 단순
    매칭). sea_tour_transport_name_patterns·alternate_only_name_patterns
    둘 다 이 함수로 판정한다."""
    for pattern in patterns:
        if pattern in title:
            return pattern
    return None


def apply_city_specific_exclusions(candidates: list[dict], city_config: CityConfig) -> ExclusionResult:
    """(요구사항 2) 섬 좌표 원형 제외(사유 island_ferry:<섬 이름>) + 해상
    교통/투어 이름 패턴 제외(사유 sea_tour_transport:<패턴>) + 이름 패턴
    완전 제외(사유 name_exclusion:<패턴>, Gonny 경주 확장 K3 요구사항 3 -
    원자력 홍보관류처럼 비관광 시설인데 R1 전국 공통 패턴(EXCLUDE_NAME_
    PATTERNS)에는 없는 경우를 도시 설정으로만 추가한다). city_config에 세
    목록이 모두 비어 있으면(기본값) survivors==candidates로 아무 것도
    빠지지 않는다."""
    if (
        not city_config.island_exclusions
        and not city_config.sea_tour_transport_name_patterns
        and not city_config.name_exclusion_patterns
    ):
        return ExclusionResult(excluded=[], survivors=list(candidates))

    excluded: list[dict] = []
    survivors: list[dict] = []
    for candidate in candidates:
        island = find_island_exclusion(candidate, city_config.island_exclusions)
        if island is not None:
            excluded.append({**candidate, "exclusion_reason": f"island_ferry:{island}"})
            continue
        pattern = match_any_pattern(candidate["title"], city_config.sea_tour_transport_name_patterns)
        if pattern is not None:
            excluded.append({**candidate, "exclusion_reason": f"sea_tour_transport:{pattern}"})
            continue
        name_exclusion_pattern = match_any_pattern(candidate["title"], city_config.name_exclusion_patterns)
        if name_exclusion_pattern is not None:
            excluded.append({**candidate, "exclusion_reason": f"name_exclusion:{name_exclusion_pattern}"})
            continue
        survivors.append(candidate)
    return ExclusionResult(excluded=excluded, survivors=survivors)


def apply_market_duplicate_exclusion(
    candidates: list[dict], existing_places: list[dict], city_config: CityConfig
) -> ExclusionResult:
    """(요구사항 2) 이름에 market_duplicate_keywords 중 하나가 있는 후보가
    기존 카탈로그에서 같은 키워드를 포함한 장소와 market_duplicate_
    distance_km 이내면 중복 제외(사유 candidate_duplicate_market:<기존
    장소 이름>). 특정 장소 이름(예: "동문시장")을 하드코딩하지 않고
    키워드로 기존 카탈로그에서 비교 대상을 매번 찾는다. 키워드가 비어
    있으면(기본값) 아무것도 제외하지 않는다."""
    keywords = city_config.market_duplicate_keywords
    if not keywords:
        return ExclusionResult(excluded=[], survivors=list(candidates))

    def has_keyword(name: str) -> bool:
        return any(keyword in name for keyword in keywords)

    existing_markets = [
        p for p in existing_places
        if has_keyword(p.get("name") or "") and p.get("latitude") is not None and p.get("longitude") is not None
    ]

    excluded: list[dict] = []
    survivors: list[dict] = []
    for candidate in candidates:
        if not has_keyword(candidate["title"]) or candidate.get("latitude") is None:
            survivors.append(candidate)
            continue
        matched_name = None
        for market in existing_markets:
            distance_km = haversine_distance_km(
                candidate["latitude"], candidate["longitude"], market["latitude"], market["longitude"]
            )
            if distance_km <= city_config.market_duplicate_distance_km:
                matched_name = market["name"]
                break
        if matched_name is not None:
            excluded.append({**candidate, "exclusion_reason": f"candidate_duplicate_market:{matched_name}"})
        else:
            survivors.append(candidate)
    return ExclusionResult(excluded=excluded, survivors=survivors)


def match_theme_main_cap(candidate_item: dict, theme_main_caps: tuple[ThemeMainCap, ...]) -> ThemeMainCap | None:
    """후보가 어느 테마 상한(§7 ThemeMainCap)에 속하는지 - 분류 코드
    (classification_codes, J4) 또는 이름 키워드/패턴 중 하나라도 맞으면
    그 테마다. 여러 테마에 동시에 맞으면 theme_main_caps 순서상 먼저
    나오는 테마를 쓴다(결정성)."""
    title = candidate_item["title"]
    lcls_systm2 = candidate_item["lcls_systm2"]
    for theme in theme_main_caps:
        if theme.classification_codes and lcls_systm2 in theme.classification_codes:
            return theme
        if any(keyword in title for keyword in theme.keywords):
            return theme
        if theme.paren_suffix_pattern and re.search(theme.paren_suffix_pattern, title):
            return theme
    return None


# --- R3: 점수 ------------------------------------------------------------------

KEYWORD_BONUS_PLUS4 = [
    "궁", "성곽", "한옥마을", "유네스코", "세계유산", "전망대", "타워", "한강공원", "국립공원",
    "시장", "숲", "식물원", "박물관", "미술관", "해변", "해수욕장", "폭포", "올레", "둘레길",
]
KEYWORD_BONUS_MINUS3 = ["기념비", "동상", "터"]
KEYWORD_BONUS_MINUS6 = ["홍보관"]


def keyword_bonus(title: str) -> int:
    bonus = 0
    bonus += 4 * sum(1 for kw in KEYWORD_BONUS_PLUS4 if kw in title)
    bonus -= 3 * sum(1 for kw in KEYWORD_BONUS_MINUS3 if kw in title)
    bonus -= 6 * sum(1 for kw in KEYWORD_BONUS_MINUS6 if kw in title)
    return bonus


def compute_landmark_score_bonus(title: str, city_config: CityConfig | None) -> int:
    """(요구사항 3, J3) city_config.landmark_score_bonus_names 중 하나가
    제목에 부분 포함되면 고정 보너스를 더한다 - R3 키워드 가산과는 별개로
    더해지며(중복 적용 가능), 메인 자격(R2-1 등)을 우회하지 않고 점수만
    바꾼다. city_config가 없거나 목록이 비어 있으면(기본값) 0."""
    if city_config is None or not city_config.landmark_score_bonus_names:
        return 0
    if any(name in title for name in city_config.landmark_score_bonus_names):
        return city_config.landmark_score_bonus_points
    return 0


def compute_score(candidate: dict) -> int:
    rule = resolve_classification(candidate["lcls_systm2"])
    classification_weight = rule.weight if rule is not None else 0
    return 6 * (1 if is_type1_photo(candidate) else 0) + classification_weight + keyword_bonus(candidate["title"])


# --- R4: 상한 ------------------------------------------------------------------

SLOTS_PER_DAY = 3
MAX_NIGHTS = 30
MAIN_TARGET_SAFETY_FACTOR = 1.2
ALTERNATE_CAP_FACTOR = 1.4
AREA_CAP_MIN_RATIO = 0.15
AREA_CAP_REFERENCE = 1.5


def compute_main_target_t(main_target_t_override: int | None = None) -> int:
    if main_target_t_override is not None:
        return main_target_t_override
    return math.ceil(MAX_NIGHTS * SLOTS_PER_DAY * MAIN_TARGET_SAFETY_FACTOR)


def compute_new_main_target(t: int, existing_main_count: int) -> int:
    return max(t - existing_main_count, 0)


def compute_alternate_cap(t: int) -> int:
    return math.ceil(ALTERNATE_CAP_FACTOR * t)


def compute_area_cap(t: int, area_count: int) -> int:
    if area_count <= 0:
        return 0
    return math.ceil(t * max(AREA_CAP_MIN_RATIO, AREA_CAP_REFERENCE / area_count))


def compute_classification_cap(t: int, lcls_systm2: str) -> int:
    cap_key = classification_cap_key(lcls_systm2)
    ratio = classification_cap_ratio(cap_key)
    return math.ceil(t * ratio)


# --- R5: 구역 배정 -------------------------------------------------------------

GU_SUFFIXES = ("구", "군")


def extract_administrative_area_name(addr1: str) -> str:
    """addr1 토큰 중 "OO구"·"OO군"으로 끝나는 첫 토큰. 없으면 'unknown'
    (collect_place_candidates.py의 extract_seoul_gu를 도시에 상관없이 쓸 수
    있게 일반화한 버전 - 부산 주소에는 "기장군"처럼 군도 나온다)."""
    for token in addr1.split():
        if token.endswith(GU_SUFFIXES):
            return token
    return "unknown"


@dataclass
class AreaCenter:
    area: str
    latitude: float
    longitude: float


def compute_area_centers(existing_places: list[dict], min_places: int) -> list[AreaCenter]:
    """기존 장소가 min_places곳 이상인 구역만 중심(평균 좌표)을 계산한다."""
    by_area: dict[str, list[dict]] = {}
    for place in existing_places:
        if place.get("latitude") is None or place.get("longitude") is None:
            continue
        by_area.setdefault(place["area"], []).append(place)

    centers = []
    for area, places in by_area.items():
        if len(places) < min_places:
            continue
        lat = statistics.fmean(p["latitude"] for p in places)
        lng = statistics.fmean(p["longitude"] for p in places)
        centers.append(AreaCenter(area=area, latitude=lat, longitude=lng))
    return sorted(centers, key=lambda c: c.area)


def compute_area_assignment_distance_km(centers: list[AreaCenter], override: float | None) -> float:
    """D = override가 있으면 그 값, 없으면 max(3, 구역 중심 간 최근접 거리
    중앙값 x 0.6). 구역이 2개 미만이면 "최근접 거리"를 정의할 수 없으므로
    기본값 3km만 쓴다."""
    if override is not None:
        return override
    if len(centers) < 2:
        return 3.0
    nearest_distances = []
    for i, center in enumerate(centers):
        others = centers[:i] + centers[i + 1 :]
        nearest = min(haversine_distance_km(center.latitude, center.longitude, o.latitude, o.longitude) for o in others)
        nearest_distances.append(nearest)
    return max(3.0, statistics.median(nearest_distances) * 0.6)


@dataclass
class AreaAssignment:
    area: str | None  # None이면 가장 가까운 구역조차 없다(중심 계산된 구역이 0개)
    distance_km: float | None
    within_distance: bool
    administrative_area_name: str


def assign_area(
    candidate: dict, centers: list[AreaCenter], distance_threshold_km: float
) -> AreaAssignment:
    admin_name = extract_administrative_area_name(candidate["addr1"])
    if not centers:
        return AreaAssignment(area=None, distance_km=None, within_distance=False, administrative_area_name=admin_name)

    lat, lng = candidate["latitude"], candidate["longitude"]
    nearest = min(centers, key=lambda c: haversine_distance_km(lat, lng, c.latitude, c.longitude))
    distance_km = haversine_distance_km(lat, lng, nearest.latitude, nearest.longitude)
    return AreaAssignment(
        area=nearest.area,
        distance_km=distance_km,
        within_distance=distance_km <= distance_threshold_km,
        administrative_area_name=admin_name,
    )


# --- R6: 필드 생성 -------------------------------------------------------------

# 이름 키워드 -> season_months (§4 R6 그대로).
SEASON_MONTH_KEYWORD_RULES: list[tuple[list[str], list[int]]] = [
    (["물놀이", "계곡", "해수욕장"], [6, 7, 8, 9]),
    (["눈썰매", "스키"], [12, 1, 2]),
    (["벚꽃"], [3, 4]),
    (["단풍"], [10, 11]),
]


def compute_season_months(title: str) -> list[int]:
    months: set[int] = set()
    for keywords, month_list in SEASON_MONTH_KEYWORD_RULES:
        if any(keyword in title for keyword in keywords):
            months.update(month_list)
    return sorted(months)


# LS01~LS04 산책/둘레길류 제목 키워드 - §6 "산책·둘레길·트레킹 이름이면 walk"
# 문구를 그대로 키워드로 옮겼다(정확한 키워드 목록은 규칙서에 없어 이 목록
# 자체가 판단이다 - 보고서에 명시).
WALK_THEME_KEYWORDS = ["산책", "둘레길", "올레", "트레킹", "하늘길", "숲길", "코스"]


def compute_leports_theme_tags(lcls_systm2: str, title: str) -> list[str]:
    if lcls_systm2 not in {"LS01", "LS02", "LS03", "LS04"}:
        return []
    if any(keyword in title for keyword in WALK_THEME_KEYWORDS):
        return ["walk"]
    return ["sports"]


def most_common_value(values: list) -> object:
    """scripts/add_busan_restaurants_expansion.py의 same-name 헬퍼와 동일한
    방식(식당 반영 스크립트와 같은 방식을 쓰라는 R6 지시를 그대로 따름)."""
    return Counter(tuple(v) if isinstance(v, list) else v for v in values).most_common(1)[0][0]


# R6이 "최빈값(수치는 중앙값)"으로 채우라고 한 필드들. mood/visual_feature도
# 포함한다 - §6에 이 둘을 위한 전용 표가 없고(R6 3번째 bullet의 "매핑표
# 값"이 가리킬 표가 따로 없음), get_fitness_scorer가 실제로 이 값을
# 입력으로 쓰는 것으로 확인됐으므로(빈 배열로 비워두면 모델 입력 품질이
# 떨어진다) 다른 선택형 필드와 같은 카탈로그 최빈값 메커니즘을 그대로
# 적용했다 - 이 역시 보고서에 명시한 판단이다.
LIST_DEFAULT_FIELDS = ["budget_level", "suitable_for", "time_fit", "pace", "mobility", "mood", "visual_feature"]
NUMERIC_MEDIAN_FIELDS = ["duration_hours", "priority"]


@dataclass
class CatalogDefaults:
    list_fields: dict[str, list[str]] = field(default_factory=dict)
    numeric_fields: dict[str, int] = field(default_factory=dict)


def compute_catalog_defaults(existing_places: list[dict], activity_type: str) -> CatalogDefaults:
    """같은 도시 카탈로그에서 같은 activity_type을 가진 기존 장소들의
    최빈값(목록형)/중앙값(수치형)을 계산한다. 해당 activity_type의 기존
    장소가 하나도 없으면 전체 카탈로그 기준으로 계산한다(빈 결과를 피하기
    위한 안전장치 - 규칙서에 없는 폴백이라 보고서에 명시)."""
    same_type = [p for p in existing_places if activity_type in (p.get("activity_type") or [])]
    pool = same_type if same_type else existing_places

    defaults = CatalogDefaults()
    for field_name in LIST_DEFAULT_FIELDS:
        values = [p.get(field_name, []) for p in pool if p.get(field_name) is not None]
        if not values:
            defaults.list_fields[field_name] = []
            continue
        defaults.list_fields[field_name] = list(most_common_value(values))
    for field_name in NUMERIC_MEDIAN_FIELDS:
        values = [p[field_name] for p in pool if p.get(field_name) is not None]
        defaults.numeric_fields[field_name] = int(statistics.median(values)) if values else 1
    return defaults


def build_place_id(city: str, content_id: str) -> str:
    return f"{city}-tour-{content_id}"


def build_summary_text(administrative_area_name: str, activity_type: str) -> str:
    """고정 템플릿 "{행정구역} {분류 라벨}." - TourAPI 사실만, 새 소개문을
    쓰지 않는다(R6). administrative_area_name이 'unknown'이면 그 자리를
    비운다(문장이 "unknown 쇼핑." 같은 꼴이 되지 않게)."""
    area_part = "" if administrative_area_name == "unknown" else f"{administrative_area_name} "
    return f"{area_part}{activity_type}."


# --- R4 선별(라운드로빈) --------------------------------------------------------


def compute_existing_main_counts(existing_places: list[dict]) -> tuple[int, dict[str, int]]:
    """"기존 메인" 장소를 센다 - 앱이 추천 최대 일수를 계산할 때 쓰는
    "활동 후보" 판정(DestinationCatalogRepository.list_city_options이
    쓰는 is_active and place.is_activity_candidate and mvp_tier != alternate,
    repository.py 119-124행)과 완전히 같은 기준이다. 새로 만들지 않고
    PlaceData.is_activity_candidate를 그대로 재사용한다.

    처음에는 mvp_tier가 alternate가 아니면 전부 메인으로 셌는데, 그러면
    활동 슬롯을 전혀 다투지 않는 식당(activity_type=미식, meal_eligible
    기본값 True)까지 "기존 메인"에 포함돼 신규 메인 목표가 실제보다 훨씬
    작게 나왔다(서울 165곳 중 123곳이 식당이라 목표가 0이 됨 - 직접
    확인). is_activity_candidate는 "food가 아니거나 food면서
    meal_eligible=false"만 True이므로 식당은 자동으로 빠지고, mvp_tier
    ="core"(부산 카탈로그의 식당류 표기) 장소도 같은 이유로 자동으로
    빠진다(식당은 전부 meal_eligible이 기본값 True라서) - 별도 core
    처리가 더는 필요 없다. Returns (전체 메인 수, 구역별 메인 수)."""
    main_places = []
    for place_dict in existing_places:
        place = PlaceData.model_validate(place_dict)
        if place.is_active and place.is_activity_candidate and place.mvp_tier != ALTERNATE_TIER:
            main_places.append(place_dict)
    by_area: Counter = Counter(p["area"] for p in main_places)
    return len(main_places), dict(by_area)


@dataclass
class SelectionOutcome:
    mains: list[dict]
    alternates: list[dict]
    rejected: list[dict]  # 상한 초과로 메인·대안 어느 쪽도 못 된 후보(exclusion_reason 포함)


def select_mains_and_alternates(
    survivors: list[dict],
    *,
    existing_places: list[dict],
    centers: list[AreaCenter],
    distance_threshold_km: float,
    t: int,
    allow_representative_religion_main: bool = True,
    city_config: CityConfig | None = None,
) -> SelectionOutcome:
    """R4(상한)+R5(거리)+R3(점수) 선별. survivors는 apply_r1_exclusions·
    apply_candidate_duplicate_exclusion을 통과한 후보들이다.

    1) 각 후보에 score/area 배정을 매긴다.
    2) "메인 자격"(1유형 사진 + 메인 허용 분류 + 거리 조건 통과 + 하위
       시설·소형 갤러리·이름 패턴 아님)인 후보만 놓고, 구역별 점수
       내림차순 큐를 만들어 구역 이름 알파벳순으로 라운드로빈 - 전체/
       구역별/분류별 상한을 하나라도 넘기면 그 후보는 건너뛰고(메인에서
       빠지고) 큐의 다음 후보로 넘어간다(그 구역 자리를 그냥 비우지
       않는다).
    3) 메인이 되지 못한 모든 생존 후보(자격 미달 포함)는 대안 전용 후보
       풀로 간다. 종교·공연장(HS03·VE06)은 구역당 2곳으로 먼저 거르고,
       남은 전체를 점수순으로 대안 상한(1.4T)까지만 받는다.

    city_config가 주어지면(§7 확장, 제주 엔진 보강 J2) 추가로: 이름이
    alternate_only_name_patterns에 걸리면 메인 자격이 없고(대안 전용),
    그 그룹 전체는 alternate_only_pattern_cap을 넘으면 완전히 제외된다.
    메인 자격 후보는 theme_main_caps(테마별 메인 상한)도 넘으면 대안으로
    내려간다. enable_new_area_proposals=False면 자연 대표지 거리-묶음
    계산 자체를 하지 않아(§7) 거리 초과 후보는 전부 "distance_exceeded"로만
    분류된다. city_config가 None이면(기본값) 이 블록 전체가 전혀 동작하지
    않아 기존 호출부(서울·부산, 테스트)와 완전히 같다.

    (제주 엔진 선정 품질 보강 J3) shared_name_cluster_keywords가 있으면
    이름 앞 글자가 같고 가까운 후보 묶음에서 점수 최고 1곳만 메인 자격을
    유지한다(사유 "shared_name_cluster"). landmark_score_bonus_names가
    있으면 그 이름이 제목에 있는 후보의 점수에 고정 보너스를 더한다(메인
    자격 조건 자체는 바꾸지 않음, score에만 반영).
    """
    existing_main_total, existing_main_by_area = compute_existing_main_counts(existing_places)
    new_main_target = compute_new_main_target(t, existing_main_total)
    alternate_cap = compute_alternate_cap(t)
    area_count = len(centers)
    area_cap = compute_area_cap(t, area_count)
    alternate_only_name_patterns = city_config.alternate_only_name_patterns if city_config else ()
    theme_main_caps = city_config.theme_main_caps if city_config else ()
    theme_cap_exempt_names = city_config.theme_cap_exempt_names if city_config else ()
    enable_new_area_proposals = city_config.enable_new_area_proposals if city_config else True

    annotated: list[dict] = []
    for candidate in survivors:
        rule = resolve_classification(candidate["lcls_systm2"])
        assignment = assign_area(candidate, centers, distance_threshold_km)
        item = {
            **candidate,
            "score": compute_score(candidate) + compute_landmark_score_bonus(candidate["title"], city_config),
            "classification_rule": rule,
            "area": assignment.area,
            "area_distance_km": assignment.distance_km,
            "area_within_distance": assignment.within_distance,
            "administrative_area_name": assignment.administrative_area_name,
        }
        annotated.append(item)

    sub_facility_parents = compute_sub_facility_parents(annotated, existing_places)
    shared_name_cluster_losers = (
        compute_shared_name_cluster_losers(
            annotated,
            city_config.shared_name_cluster_classification_codes,
            city_config.shared_name_cluster_min_prefix_len,
            city_config.shared_name_cluster_distance_km,
        )
        if city_config else set()
    )
    religion_representative_ids = (
        compute_religion_representative_ids(annotated) if allow_representative_religion_main else set()
    )
    nature_distance_exceeded = [
        item for item in annotated
        if classification_cap_key(item["lcls_systm2"]) == "NATURE"
        and item["area"] is not None
        and not item["area_within_distance"]
    ]
    nature_clusters = compute_nature_distance_clusters(nature_distance_exceeded) if enable_new_area_proposals else {}

    def not_main_eligible_reason(item: dict) -> str | None:
        """메인 자격 미달 사유를 우선순위대로 하나만 돌려준다(결정 CSV
        "사유 코드" 열용). 자격을 다 채우면 None."""
        rule = item["classification_rule"]
        if item["contentid"] in sub_facility_parents:
            return "sub_facility_of_main"
        if is_small_gallery(item["lcls_systm2"], item["title"]):
            return "small_gallery_alternate_only"
        name_pattern = match_alternate_only_name_pattern(item)
        if name_pattern is not None:
            return f"name_pattern_alternate_only:{name_pattern}"
        city_pattern = match_any_pattern(item["title"], alternate_only_name_patterns)
        if city_pattern is not None:
            return f"city_alternate_only_pattern:{city_pattern}"
        # shared_name_cluster는 alternate_only 패턴 판정 뒤에 둔다 - 올레
        # 코스처럼 city_pattern(trail)에도 걸리는 후보가 이 사유로 먼저
        # 가로채이면 alternate_only_pattern_cap(8곳) 집계에서 빠져나가
        # 버리는 상호작용이 있었다(실측 확인) - 순서를 바꿔 trail 그룹은
        # 항상 그 전용 상한으로만 집계되게 한다.
        if item["contentid"] in shared_name_cluster_losers:
            return "shared_name_cluster"
        if not is_type1_photo(item):
            return "not_type1_photo"
        is_religion_representative = (
            item["lcls_systm2"] in RELIGION_PERFORMANCE_CODES
            and item["contentid"] in religion_representative_ids
        )
        if not (rule and rule.main_allowed) and not is_religion_representative:
            return "classification_main_not_allowed"
        if item["area"] is None:
            return "no_area_assigned"
        if not item["area_within_distance"]:
            # 대표 사찰·공연장 예외(요구사항4) - 분류 조건뿐 아니라 거리
            # 조건도 통과시킨다. 범어사(부산)가 분류 예외는 받고도 거리
            # 조건에서 다시 대안으로 떨어지던 문제를 고친다.
            if is_religion_representative:
                return None
            cluster = nature_clusters.get(item["contentid"])
            if cluster and cluster["cluster_size"] >= NATURE_CLUSTER_MIN_SIZE:
                return "new_area_cluster_candidate"
            return "distance_exceeded"
        return None

    for item in annotated:
        item["tier_reason"] = not_main_eligible_reason(item)
        item["sub_facility_parent"] = sub_facility_parents.get(item["contentid"])
        item["nature_cluster"] = nature_clusters.get(item["contentid"])

    main_eligible = [item for item in annotated if item["tier_reason"] is None]
    not_main_eligible = [item for item in annotated if item["tier_reason"] is not None]

    # 구역별 점수 내림차순(동점 contentid 오름차순) 큐.
    queues: dict[str, list[dict]] = {}
    for item in main_eligible:
        queues.setdefault(item["area"], []).append(item)
    for area_items in queues.values():
        area_items.sort(key=score_sort_key)

    area_order = sorted(queues.keys())
    area_new_main_count: Counter = Counter()
    classification_new_main_count: Counter = Counter()
    theme_new_main_count: Counter = Counter()
    mains: list[dict] = []
    demoted_to_alternate: list[dict] = []

    remaining = True
    while remaining and len(mains) < new_main_target:
        remaining = False
        for area in area_order:
            queue = queues[area]
            if not queue:
                continue
            remaining = True
            if len(mains) >= new_main_target:
                break
            candidate_item = queue.pop(0)
            area_total_cap = area_cap
            area_used = existing_main_by_area.get(area, 0) + area_new_main_count[area]
            cap_key = classification_cap_key(candidate_item["lcls_systm2"])
            classification_total_cap = compute_classification_cap(t, candidate_item["lcls_systm2"])
            classification_used = classification_new_main_count[cap_key]
            theme = match_theme_main_cap(candidate_item, theme_main_caps)
            if theme is not None and candidate_item["title"] in theme_cap_exempt_names:
                # 요구사항(경주 K4a) - 이 이름은 테마 상한 경쟁에서 완전히
                # 빠진다(상한을 쓰지도 채우지도 않음, 자동 메인 자격).
                theme = None
            if area_used >= area_total_cap:
                demoted_to_alternate.append({**candidate_item, "tier_reason": "area_cap_exceeded"})
                continue
            if classification_used >= classification_total_cap:
                demoted_to_alternate.append({**candidate_item, "tier_reason": "classification_cap_exceeded"})
                continue
            if theme is not None and theme_new_main_count[theme.theme] >= theme.cap:
                demoted_to_alternate.append({**candidate_item, "tier_reason": f"theme_cap_exceeded:{theme.theme}"})
                continue
            mains.append(candidate_item)
            area_new_main_count[area] += 1
            classification_new_main_count[cap_key] += 1
            if theme is not None:
                theme_new_main_count[theme.theme] += 1

    # 큐에 남은(라운드로빈이 끝까지 못 간) 메인 자격 후보도 전부 대안 풀로.
    for queue in queues.values():
        for leftover in queue:
            demoted_to_alternate.append({**leftover, "tier_reason": "main_target_reached"})

    alternate_pool = not_main_eligible + demoted_to_alternate

    # 요구사항 2 - alternate_only_name_patterns 그룹(제주: 올레 코스·한라산
    # 둘레길 등) 전체의 대안 합계 상한. 그 그룹 안에서만 점수순으로 상한
    # 안쪽을 남기고, 초과분은 대안도 못 되고 완전히 제외된다(사유
    # theme_cap_exceeded:<alternate_only_pattern_cap_theme> - 일반 alternate_
    # cap 절단과는 별도의, 이 그룹 전용 상한이다). city_config가 없거나
    # 상한이 없으면(기본값) 아무 영향이 없다.
    rejected_from_pattern_cap: list[dict] = []
    if city_config is not None and city_config.alternate_only_pattern_cap is not None:
        pattern_prefix = "city_alternate_only_pattern:"
        capped_group = [item for item in alternate_pool if (item.get("tier_reason") or "").startswith(pattern_prefix)]
        capped_ids = {id(item) for item in capped_group}
        other_pool = [item for item in alternate_pool if id(item) not in capped_ids]
        capped_group.sort(key=score_sort_key)
        pattern_cap = city_config.alternate_only_pattern_cap
        kept_from_group = capped_group[:pattern_cap]
        theme_name = city_config.alternate_only_pattern_cap_theme
        rejected_from_pattern_cap = [
            {**item, "exclusion_reason": f"theme_cap_exceeded:{theme_name}"}
            for item in capped_group[pattern_cap:]
        ]
        alternate_pool = other_pool + kept_from_group

    # 종교·공연장(HS03·VE06) 구역당 2곳 상한을 먼저 적용한다.
    religion_by_area: dict[str, list[dict]] = {}
    other_alternates: list[dict] = []
    for item in alternate_pool:
        if item["lcls_systm2"] in RELIGION_PERFORMANCE_CODES:
            religion_by_area.setdefault(item.get("area") or "unknown", []).append(item)
        else:
            other_alternates.append(item)

    religion_survivors: list[dict] = []
    rejected: list[dict] = list(rejected_from_pattern_cap)
    for area, items in religion_by_area.items():
        items.sort(key=score_sort_key)
        religion_survivors.extend(items[:RELIGION_PERFORMANCE_CAP_PER_AREA])
        for over in items[RELIGION_PERFORMANCE_CAP_PER_AREA:]:
            rejected.append({**over, "exclusion_reason": "religion_performance_area_cap_exceeded"})

    alternate_candidates = other_alternates + religion_survivors
    alternate_candidates.sort(key=score_sort_key)
    alternates = alternate_candidates[:alternate_cap]
    for over in alternate_candidates[alternate_cap:]:
        rejected.append({**over, "exclusion_reason": "alternate_cap_exceeded"})

    return SelectionOutcome(mains=mains, alternates=alternates, rejected=rejected)
