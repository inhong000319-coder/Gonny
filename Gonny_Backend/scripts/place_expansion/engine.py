"""파이프라인(규칙서 §4~§6 실행 순서 + §5 게이트) - CLI(expand_city_places.py)는
이 모듈의 run_engine()만 부른다. 도시 이름·구역 이름·장소 수는 여기에도
하드코딩하지 않는다 - city_config와 대상 도시 카탈로그에서만 가져온다.
"""
from __future__ import annotations

import json
import random
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from app.domains.destination_catalog.schemas import ALTERNATE_TIER, PlaceData

from . import rules
from .city_config import CityConfig, get_city_config
from .romanize import romanize_area_slug, unique_area_slug
from .time_fit_rules import resolve_time_fit

RULE_VERSION = "place_expansion_rules_v1_20261204"

# §4 R6/게이트가 "어휘(카탈로그 값)"로 검사하는 목록형 필드. activity_type도
# 포함한다 - 분류 매핑표 값이 실제로 대상 도시 카탈로그에 이미 쓰이는
# 값인지까지 확인해야(§7 "도시별로 없는 activity_type이 있을 수 있다") 하기
# 때문이다.
VOCAB_FIELDS = [
    "activity_type", "mood", "visual_feature", "budget_level",
    "suitable_for", "time_fit", "pace", "mobility",
]

NEW_AREA_MIN_CANDIDATES = 8
RANDOM_SAMPLE_SIZE = 20
RANDOM_SAMPLE_SEED = 42
WEIRD_NAME_MAX_LENGTH = 60

# 자연 대표지 묶음 신규 구역 자동 채택(요구사항 5) 기준.
# "자연 대표지"는 NA01~05(산·숲·해안·생태)만 - VE01(전망대)·VE03(도심공원)
# 은 같은 NATURE 상한 그룹이지만 §6 매핑표 주석이 밝힌 대로 "경치 감상·
# 휴식" 성격의 소규모 도심 시설이라 "대표지"로 보지 않는다(판단 근거,
# 보고서에 명시).
NATURE_LANDMARK_CODES = frozenset({"NA01", "NA02", "NA03", "NA04", "NA05"})
# "상위 점수 후보" 기준선 - Type1 사진(+6) + NATURE 분류 가중치(+2)만 더한
# 기본값(8점). 이 기준을 넘으려면 최소 Type1 사진이 있어야 한다(요구사항에
# 정확한 수치가 없어 이 엔진이 고른 값 - 보고서에 명시).
NATURE_CLUSTER_TOP_SCORE_THRESHOLD = 8
NATURE_CLUSTER_TOP_SCORE_MIN_COUNT = 3
# 예전에는 "후보 수 >= 8"만 만족해도 단독으로 채택됐다(2026.12.06 이전).
# 후보 1~3곳짜리 묶음까지 신규 구역으로 채택되는 결과가 나와, 후보 수
# 조건을 city_config.new_area_cluster_min_candidates(필수, AND) 쪽으로
# 옮기고 이 값은 "정보용 사유 코드"(candidate_count>=strong)로만 남긴다 -
# 필수 조건(>=min_candidates)과 혼동되지 않게 이름을 분리했다.
NEW_AREA_STRONG_CANDIDATE_COUNT = 8


@dataclass
class Overrides:
    force_include: frozenset[str] = frozenset()
    force_exclude: frozenset[str] = frozenset()
    # 좌표 보정 입력(Gonny 경주 확장 K3 요구사항 2, 기본 비어 있음 -
    # 영향 없음) - contentid -> (latitude, longitude). 좌표가 없는 후보에
    # 값이 있으면 그 좌표를 쓰고 "좌표 없음(coord_missing)" 제외를 하지
    # 않는다. 이미 좌표가 있는 후보는 덮어쓰지 않는다(사람이 명시적으로
    # 준 보정값은 "빠진 값을 채우는" 용도로만 쓴다).
    coordinate_overrides: dict[str, tuple[float, float]] = field(default_factory=dict)

    @staticmethod
    def from_dict(data: dict | None) -> "Overrides":
        if not data:
            return Overrides()
        coordinate_overrides = {
            str(contentid): (float(pair[0]), float(pair[1]))
            for contentid, pair in (data.get("coordinate_overrides") or {}).items()
        }
        return Overrides(
            force_include=frozenset(str(v) for v in data.get("force_include", [])),
            force_exclude=frozenset(str(v) for v in data.get("force_exclude", [])),
            coordinate_overrides=coordinate_overrides,
        )


@dataclass
class EngineResult:
    city: str
    rule_version: str
    total_input: int
    r1_excluded: list[dict]
    duplicate_excluded: list[dict]
    override_force_excluded: list[dict]
    already_in_catalog_excluded: list[dict]
    mains: list[dict]
    alternates: list[dict]
    rejected: list[dict]
    gate_failures: list[str]
    overrides_requested: Overrides
    overrides_applied: dict[str, list[str]]
    new_main_target: int
    alternate_cap: int
    area_cap: int
    area_count: int
    distance_threshold_km: float
    centers: list[rules.AreaCenter]
    new_area_proposals: list[dict]
    nature_cluster_proposals: list[dict]
    new_areas: list[dict]
    random_sample: list[dict]
    vocabulary: dict[str, set[str]]

    @property
    def gate_passed(self) -> bool:
        return not self.gate_failures


def load_raw_candidates(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_existing_catalog(city: str) -> dict:
    catalog_path = Path(__file__).resolve().parents[2] / "app" / "data" / "destinations" / f"{city}.json"
    with open(catalog_path, encoding="utf-8") as f:
        return json.load(f)


def compute_catalog_vocabulary(existing_places: list[dict]) -> dict[str, set[str]]:
    vocabulary: dict[str, set[str]] = {field_name: set() for field_name in VOCAB_FIELDS}
    for place in existing_places:
        for field_name in VOCAB_FIELDS:
            for value in place.get(field_name) or []:
                vocabulary[field_name].add(value)
    return vocabulary


def load_all_destination_vocabularies(exclude_city: str | None = None) -> dict[str, set[str]]:
    """(요구사항 1 안전장치) destinations/*.json 전체의 어휘 합집합.
    대상 도시(exclude_city)가 없는 어휘는 어차피 그 도시 vocabulary에
    이미 들어있으니 건너뛰어도 결과는 같지만, 중복 디스크 읽기를 줄이려고
    명시적으로 건너뛴다. "이 도시 카탈로그엔 아직 없지만 다른 도시엔 이미
    쓰는 값"까지 허용 어휘로 넓히는 용도일 뿐이다 - R6 기본값 계산
    (compute_catalog_defaults)은 여전히 대상 도시 카탈로그만 본다(값 품질에는
    영향 없음). 폴더가 없거나 특정 파일이 깨져 있어도 조용히 건너뛴다(이
    함수가 실패해도 run_engine 전체가 죽지 않게 하기 위한 안전장치)."""
    destinations_dir = Path(__file__).resolve().parents[2] / "app" / "data" / "destinations"
    vocabulary: dict[str, set[str]] = {field_name: set() for field_name in VOCAB_FIELDS}
    if not destinations_dir.is_dir():
        return vocabulary
    for path in sorted(destinations_dir.glob("*.json")):
        if exclude_city is not None and path.stem == exclude_city:
            continue
        try:
            with open(path, encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        city_vocabulary = compute_catalog_vocabulary(payload.get("places", []))
        for field_name in VOCAB_FIELDS:
            vocabulary[field_name] |= city_vocabulary[field_name]
    return vocabulary


def build_place_record(candidate: dict, *, city: str, tier: str, defaults: rules.CatalogDefaults) -> dict:
    """R6대로 PlaceData 모양 dict를 만든다. is_active=False(비활성 제안) -
    destinations/*.json에는 쓰지 않는다(이번 PR 범위 밖)."""
    rule = candidate["classification_rule"]
    activity_type = list(rule.activity_type)
    administrative_area_name = candidate["administrative_area_name"]
    return {
        "id": rules.build_place_id(city, candidate["contentid"]),
        "name": candidate["title"],
        "activity_type": activity_type,
        "mood": list(defaults.list_fields.get("mood", [])),
        "mood_evening_override": [],
        "visual_feature": list(defaults.list_fields.get("visual_feature", [])),
        "budget_level": list(defaults.list_fields.get("budget_level", [])),
        "suitable_for": list(defaults.list_fields.get("suitable_for", [])),
        "time_fit": resolve_time_fit(
            defaults.list_fields.get("time_fit", []),
            lcls_systm2=candidate["lcls_systm2"],
            name=candidate["title"],
        ),
        "area": candidate["area"],
        "duration_hours": defaults.numeric_fields.get("duration_hours", 1),
        "priority": defaults.numeric_fields.get("priority", 1),
        "pace": list(defaults.list_fields.get("pace", [])),
        "mobility": list(defaults.list_fields.get("mobility", [])),
        "summary": rules.build_summary_text(administrative_area_name, activity_type[0]),
        "latitude": candidate["latitude"],
        "longitude": candidate["longitude"],
        "content_id": candidate["contentid"],
        "open_hours": candidate.get("open_hours"),
        "closed_days": candidate.get("closed_days"),
        "setting": rule.setting,
        "is_active": False,
        "mvp_tier": "standard" if tier == "main" else ALTERNATE_TIER,
        "season_months": rules.compute_season_months(candidate["title"]),
        "theme_tags": rules.compute_leports_theme_tags(candidate["lcls_systm2"], candidate["title"]),
    }


# --- §5 자동 게이트 ------------------------------------------------------------


def gate_schema(records: list[dict]) -> list[str]:
    failures = []
    for record in records:
        try:
            PlaceData(**record["place_data"])
        except ValidationError as exc:
            failures.append(f"schema:{record['contentid']}:{exc}")
    return failures


def gate_vocabulary(records: list[dict], vocabulary: dict[str, set[str]]) -> list[str]:
    failures = []
    for record in records:
        place_data = record["place_data"]
        for field_name in VOCAB_FIELDS:
            allowed = vocabulary.get(field_name, set())
            for value in place_data.get(field_name) or []:
                if value not in allowed:
                    failures.append(f"vocab:{record['contentid']}:{field_name}:{value}")
    return failures


def gate_duplicates(records: list[dict], existing_places: list[dict]) -> list[str]:
    failures = []
    existing_content_ids = {p.get("content_id") for p in existing_places if p.get("content_id")}
    seen: set[str] = set()
    for record in records:
        cid = record["contentid"]
        if cid in existing_content_ids:
            failures.append(f"duplicate_existing:{cid}")
        if cid in seen:
            failures.append(f"duplicate_selected:{cid}")
        seen.add(cid)
    return failures


def gate_coordinates(records: list[dict], city_config: CityConfig) -> list[str]:
    failures = []
    bounds = city_config.bounds
    for record in records:
        lat, lng = record["latitude"], record["longitude"]
        if lat is None or lng is None:
            failures.append(f"coord_missing:{record['contentid']}")
            continue
        if not (bounds["lat_min"] <= lat <= bounds["lat_max"] and bounds["lng_min"] <= lng <= bounds["lng_max"]):
            failures.append(f"coord_out_of_bounds:{record['contentid']}")
    return failures


def gate_area(mains: list[dict]) -> list[str]:
    return [f"main_without_area:{record['contentid']}" for record in mains if not record.get("area")]


def gate_count_caps(mains: list[dict], alternates: list[dict], new_main_target: int, alternate_cap: int) -> list[str]:
    failures = []
    if len(mains) > new_main_target:
        failures.append(f"main_count_exceeds_target:{len(mains)}>{new_main_target}")
    if len(alternates) > alternate_cap:
        failures.append(f"alternate_count_exceeds_cap:{len(alternates)}>{alternate_cap}")
    return failures


# "이상 이름" 판정 기준은 규칙서에 구체적인 정의가 없다 - 비어 있음/공백뿐/
# 과도하게 길음/문자가 하나도 없음(숫자·기호만)을 판정 기준으로 삼은 건
# 이 엔진의 판단이다(보고서에 명시).
WEIRD_NAME_NO_LETTER_PATTERN = re.compile(r"^[\d\s\W]+$")


def gate_weird_names(records: list[dict]) -> list[str]:
    failures = []
    for record in records:
        name = record["place_data"]["name"]
        if not name or not name.strip():
            failures.append(f"weird_name_blank:{record['contentid']}")
        elif len(name) > WEIRD_NAME_MAX_LENGTH:
            failures.append(f"weird_name_too_long:{record['contentid']}:{name}")
        elif WEIRD_NAME_NO_LETTER_PATTERN.match(name):
            failures.append(f"weird_name_no_letters:{record['contentid']}:{name}")
    return failures


def gate_exclusion_sum(
    total_input: int,
    r1_excluded: list[dict],
    duplicate_excluded: list[dict],
    override_force_excluded: list[dict],
    already_in_catalog_excluded: list[dict],
    mains: list[dict],
    alternates: list[dict],
    rejected: list[dict],
) -> list[str]:
    accounted = (
        len(r1_excluded) + len(duplicate_excluded) + len(override_force_excluded) + len(already_in_catalog_excluded)
        + len(mains) + len(alternates) + len(rejected)
    )
    if accounted != total_input:
        return [f"exclusion_sum_mismatch:accounted={accounted}:input={total_input}"]
    return []


def run_all_gates(
    *,
    mains: list[dict],
    alternates: list[dict],
    rejected: list[dict],
    r1_excluded: list[dict],
    duplicate_excluded: list[dict],
    override_force_excluded: list[dict],
    already_in_catalog_excluded: list[dict],
    total_input: int,
    existing_places: list[dict],
    vocabulary: dict[str, set[str]],
    city_config: CityConfig,
    new_main_target: int,
    alternate_cap: int,
) -> list[str]:
    selected = mains + alternates
    failures: list[str] = []
    failures += gate_schema(selected)
    failures += gate_vocabulary(selected, vocabulary)
    failures += gate_duplicates(selected, existing_places)
    failures += gate_coordinates(selected, city_config)
    failures += gate_area(mains)
    failures += gate_count_caps(mains, alternates, new_main_target, alternate_cap)
    failures += gate_weird_names(selected)
    failures += gate_exclusion_sum(
        total_input, r1_excluded, duplicate_excluded, override_force_excluded, already_in_catalog_excluded,
        mains, alternates, rejected,
    )
    return failures


# --- 새 구역 제안 / 무작위 표본 -------------------------------------------------


def compute_new_area_proposals(annotated: list[dict]) -> list[dict]:
    """거리 조건(D)만 못 채운(다른 메인 조건은 다 채운) 후보를 행정구역별로
    묶어, 메인 자격 후보가 8곳 이상인 행정구역을 새 구역 제안으로 낸다."""
    by_admin_area: dict[str, list[dict]] = {}
    for item in annotated:
        if item.get("tier_reason") == "distance_exceeded":
            by_admin_area.setdefault(item["administrative_area_name"], []).append(item)

    proposals = []
    for admin_area, items in sorted(by_admin_area.items()):
        if len(items) >= NEW_AREA_MIN_CANDIDATES:
            proposals.append({
                "administrative_area_name": admin_area,
                "candidate_count": len(items),
                "sample_titles": sorted(i["title"] for i in items)[:10],
            })
    return proposals


def compute_nature_cluster_proposals(annotated: list[dict]) -> list[dict]:
    """자연 대표지(해변·산·대형 공원 등 NATURE 분류군)가 거리 조건(D)을
    넘겼지만 같은 분류군 후보가 2km 이내에 2곳 이상 모여
    rules.compute_nature_distance_clusters가 new_area_cluster_candidate로
    표시한 묶음을 cluster_id별로 모아 신규 구역 제안으로 낸다. 메인 자동
    편입은 하지 않는다(규칙문서 R5 보완 참고)."""
    by_cluster: dict[str, list[dict]] = {}
    for item in annotated:
        if item.get("tier_reason") != "new_area_cluster_candidate":
            continue
        cluster = item.get("nature_cluster")
        if not cluster:
            continue
        by_cluster.setdefault(cluster["cluster_id"], []).append(item)

    proposals = []
    for cluster_id, items in sorted(by_cluster.items()):
        items_sorted = sorted(items, key=rules.contentid_sort_key)
        top_score_count = sum(1 for i in items_sorted if i["score"] >= NATURE_CLUSTER_TOP_SCORE_THRESHOLD)
        # JSON으로 그대로 내보낼 수 있게(proposal.json) 원본 후보 dict가 아닌
        # 필요한 필드만 뽑은 요약을 담는다 - 원본에는 classification_rule
        # (dataclass) 등 JSON으로 직렬화할 수 없는 값이 섞여 있다.
        item_summaries = [
            {
                "contentid": i["contentid"],
                "title": i["title"],
                "lcls_systm2": i["lcls_systm2"],
                "score": i["score"],
                "administrative_area_name": i["administrative_area_name"],
            }
            for i in items_sorted
        ]
        proposals.append({
            "cluster_id": cluster_id,
            "candidate_count": len(items_sorted),
            "classifications": sorted({i["lcls_systm2"] for i in items_sorted}),
            "administrative_area_names": sorted({i["administrative_area_name"] for i in items_sorted}),
            "centroid_latitude": sum(i["latitude"] for i in items_sorted) / len(items_sorted),
            "centroid_longitude": sum(i["longitude"] for i in items_sorted) / len(items_sorted),
            "titles": [i["title"] for i in items_sorted],
            "top_score_count": top_score_count,
            "item_summaries": item_summaries,
        })
    return proposals


def decide_nature_cluster_adoption(proposal: dict, min_candidates: int) -> tuple[bool, list[str]]:
    """(2026.12.06 수정) 채택 = (a) 후보 수 >= min_candidates **AND**
    (b) 자연 대표지(NA01~05) 포함 또는 상위 점수 후보 3곳 이상 중 하나.

    예전에는 (a)/(b)/(c)를 OR로 묶어 하나만 만족해도 채택했는데, 그 결과
    후보 1~3곳짜리 묶음까지 신규 구역으로 채택됐다(서울 재실행 실측:
    은평구 1곳, 종로구 1곳 등). "충분한 후보 수"는 세 조건 중 하나가 아니라
    항상 있어야 하는 필수 조건으로 바꿨다. reasons에는 개별적으로 만족한
    조건을 모두 적되(진단용), 실제 채택 여부는 adopted(AND 결과)로만
    판단한다. candidate_count>=strong(8)은 예전 단독 채택 기준이었던 값을
    정보용으로만 남긴 것 - 필수 조건(candidate_count>=min_candidates)과는
    별개다."""
    count_ok = proposal["candidate_count"] >= min_candidates
    nature_present = any(code in NATURE_LANDMARK_CODES for code in proposal["classifications"])
    top_score_ok = proposal["top_score_count"] >= NATURE_CLUSTER_TOP_SCORE_MIN_COUNT

    reasons = []
    if count_ok:
        reasons.append(f"candidate_count>={min_candidates}")
    if proposal["candidate_count"] >= NEW_AREA_STRONG_CANDIDATE_COUNT:
        reasons.append(f"candidate_count>=strong({NEW_AREA_STRONG_CANDIDATE_COUNT})")
    if nature_present:
        reasons.append("nature_landmark_present")
    if top_score_ok:
        reasons.append(f"top_score_count>={NATURE_CLUSTER_TOP_SCORE_MIN_COUNT}")

    adopted = count_ok and (nature_present or top_score_ok)
    return (adopted, reasons)


def describe_pending_adoption_reasons(proposal: dict, min_candidates: int) -> list[str]:
    """미채택 묶음이 왜 채택되지 않았는지(요구사항 1 - "사유와 함께" 보류
    목록에 남긴다) decide_nature_cluster_adoption의 AND 조건 중 어느 쪽이
    비었는지 사람이 읽을 수 있게 돌려준다. 채택된 묶음에는 쓰지 않는다."""
    count_ok = proposal["candidate_count"] >= min_candidates
    nature_present = any(code in NATURE_LANDMARK_CODES for code in proposal["classifications"])
    top_score_ok = proposal["top_score_count"] >= NATURE_CLUSTER_TOP_SCORE_MIN_COUNT

    reasons = []
    if not count_ok:
        reasons.append(f"candidate_count<{min_candidates}")
    if count_ok and not (nature_present or top_score_ok):
        reasons.append("nature_landmark_absent_and_top_score_count<3")
    return reasons


def compute_new_area_adoptions(
    cluster_proposals: list[dict],
    centers: list[rules.AreaCenter],
    min_candidates: int,
    main_has_slack: bool,
) -> list[dict]:
    """채택된(요구사항 5) 자연 대표지 묶음마다 구역 슬러그·중심 좌표·후보
    목록·반영 티어 추천을 만든다. destinations/*.json은 건드리지 않는다 -
    이 결과는 proposal.json의 new_areas 섹션에만 기록한다."""
    existing_slugs = {center.area for center in centers}
    recommended_tier = "main_if_slack" if main_has_slack else "alternate"
    new_areas = []
    for proposal in cluster_proposals:
        adopted, reasons = decide_nature_cluster_adoption(proposal, min_candidates)
        if not adopted:
            continue
        area_name_counts = Counter(i["administrative_area_name"] for i in proposal["item_summaries"])
        dominant_area_name = sorted(area_name_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        base_slug = romanize_area_slug(dominant_area_name, rules.GU_SUFFIXES)
        slug = unique_area_slug(base_slug, existing_slugs)
        existing_slugs.add(slug)
        new_areas.append({
            "area_slug": slug,
            "administrative_area_name": dominant_area_name,
            "adoption_reasons": reasons,
            "centroid_latitude": proposal["centroid_latitude"],
            "centroid_longitude": proposal["centroid_longitude"],
            "candidate_count": proposal["candidate_count"],
            "candidates": proposal["item_summaries"],
            "recommended_tier": recommended_tier,
        })
    return new_areas


def compute_random_sample(annotated: list[dict], size: int = RANDOM_SAMPLE_SIZE, seed: int = RANDOM_SAMPLE_SEED) -> list[dict]:
    pool = sorted(annotated, key=rules.contentid_sort_key)
    rng = random.Random(seed)
    sample = rng.sample(pool, min(size, len(pool)))
    return [
        {
            "contentid": item["contentid"],
            "title": item["title"],
            "final_tier": item.get("final_tier"),
            "reason_code": item.get("exclusion_reason") or item.get("tier_reason"),
        }
        for item in sample
    ]


# --- 메인 파이프라인 ------------------------------------------------------------


def run_engine(
    city: str,
    raw_data: dict,
    existing_catalog: dict,
    overrides: Overrides | None = None,
    main_target_t_override: int | None = None,
    already_in_catalog_exclusion_enabled: bool = True,
) -> EngineResult:
    overrides = overrides or Overrides()
    city_config = get_city_config(city)
    existing_places = existing_catalog["places"]
    raw_candidates = raw_data["candidates"]
    total_input = len(raw_candidates)

    # K3 요구사항 2 - 좌표 보정 입력(기본 비어 있음 - 영향 없음). 좌표가
    # 없는 후보에 overrides.coordinate_overrides 값이 있으면 그 좌표로
    # 채운다(이미 좌표가 있으면 덮어쓰지 않는다 - 빠진 값만 채운다).
    # R1의 coord_missing 제외보다 먼저 적용해야 그 제외를 피할 수 있다.
    coordinate_overrides_applied: list[str] = []
    if overrides.coordinate_overrides:
        patched_candidates = []
        for c in raw_candidates:
            override_coord = overrides.coordinate_overrides.get(c["contentid"])
            if override_coord is not None and (c.get("latitude") is None or c.get("longitude") is None):
                patched_candidates.append({**c, "latitude": override_coord[0], "longitude": override_coord[1]})
                coordinate_overrides_applied.append(c["contentid"])
            else:
                patched_candidates.append(c)
        raw_candidates = patched_candidates

    # overrides.force_exclude: 다른 어떤 검사보다 먼저, 무조건 제외.
    override_force_excluded = [
        {**c, "exclusion_reason": "override_force_exclude"}
        for c in raw_candidates if c["contentid"] in overrides.force_exclude
    ]
    remaining = [c for c in raw_candidates if c["contentid"] not in overrides.force_exclude]

    # K3 요구사항 1 - 기존 카탈로그 중복 선제외(사유 already_in_catalog).
    # 보통은 collect_place_candidates.py가 수집 시점에 이미 걸러서 여기서
    # 걸리는 게 없다 - raw 파일이 기존 카탈로그에 content_id가 채워지기
    # 전에 수집된 경우(경주 K1/K2b 실측 사례)의 안전망이다. R1보다 먼저
    # 돈다. already_in_catalog_exclusion_enabled=False(기본 True)로 끌 수
    # 있다 - 부산 보정 스크립트(calibrate_place_expansion.py)처럼 "확장
    # 전" 카탈로그를 existing_catalog로 주는 호출부가 이 선제외 추가 전과
    # 완전히 같은 동작을 내는지 직접 비교·확인할 때 쓴다.
    if already_in_catalog_exclusion_enabled:
        already_in_catalog_result = rules.apply_already_in_catalog_exclusion(remaining, existing_places)
        already_in_catalog_excluded = already_in_catalog_result.excluded
        remaining = already_in_catalog_result.survivors
    else:
        already_in_catalog_excluded = []

    # 요구사항 2 - 섬 좌표 원형/해상 교통 이름 패턴 제외(city_config에 값이
    # 없으면, 즉 서울·부산이면 아무것도 빠지지 않는다). R1보다 먼저 돈다 -
    # "이번 확장 범위 밖"이라는 판단이 품질 판단(R1)보다 우선이라고 봤다.
    city_specific_result = rules.apply_city_specific_exclusions(remaining, city_config)

    r1_result = rules.apply_r1_exclusions(city_specific_result.survivors, force_include=overrides.force_include)
    r1_excluded = city_specific_result.excluded + r1_result.excluded

    duplicate_result = rules.apply_candidate_duplicate_exclusion(r1_result.survivors)
    # 요구사항 2 - 기존 카탈로그의 "시장"류 장소와 가까운 동명/유사 후보 제외
    # (city_config.market_duplicate_keywords가 없으면 아무것도 빠지지 않는다).
    market_duplicate_result = rules.apply_market_duplicate_exclusion(
        duplicate_result.survivors, existing_places, city_config
    )
    duplicate_excluded = duplicate_result.excluded + market_duplicate_result.excluded

    t = rules.compute_main_target_t(main_target_t_override or city_config.main_target_t)
    existing_main_total, _ = rules.compute_existing_main_counts(existing_places)
    new_main_target = rules.compute_new_main_target(t, existing_main_total)
    alternate_cap = rules.compute_alternate_cap(t)

    # K2b 요구사항 1 - area_center_overrides가 있으면(경주처럼 기존 장소가
    # 너무 적어 좌표 평균으로 구역 중심을 못 구하는 도시) 그 값을 그대로
    # 쓴다(기존 장소 수 최소 조건은 이 경우 적용하지 않는다). 비어 있으면
    # (기존 서울·부산·제주) rules.compute_area_centers를 그대로 쓴다 -
    # 이 분기 추가 전과 완전히 같다.
    if city_config.area_center_overrides:
        centers = [
            rules.AreaCenter(area=override.slug, latitude=override.latitude, longitude=override.longitude)
            for override in city_config.area_center_overrides
        ]
    else:
        centers = rules.compute_area_centers(existing_places, city_config.min_places_for_area_center)
    distance_threshold_km = rules.compute_area_assignment_distance_km(
        centers, city_config.area_assignment_distance_km_override
    )
    area_cap = rules.compute_area_cap(t, len(centers))

    selection = rules.select_mains_and_alternates(
        market_duplicate_result.survivors,
        existing_places=existing_places,
        centers=centers,
        distance_threshold_km=distance_threshold_km,
        t=t,
        city_config=city_config,
    )

    # 요구사항 1 안전장치 - 대상 도시 카탈로그 어휘 + destinations/*.json
    # 전체 어휘 합집합(이 도시 카탈로그엔 아직 없지만 다른 도시엔 이미 쓰는
    # 값까지 게이트에서 허용). R6 기본값 계산은 여전히 대상 도시만 본다.
    vocabulary = compute_catalog_vocabulary(existing_places)
    for field_name, values in load_all_destination_vocabularies(exclude_city=city).items():
        vocabulary[field_name] |= values
    defaults_cache: dict[str, rules.CatalogDefaults] = {}

    def get_defaults(activity_type: str) -> rules.CatalogDefaults:
        if activity_type not in defaults_cache:
            defaults_cache[activity_type] = rules.compute_catalog_defaults(existing_places, activity_type)
        return defaults_cache[activity_type]

    def to_record(item: dict, tier: str) -> dict:
        activity_type = item["classification_rule"].activity_type[0]
        place_data = build_place_record(item, city=city, tier=tier, defaults=get_defaults(activity_type))
        return {**item, "place_data": place_data, "final_tier": tier}

    main_records = [to_record(item, "main") for item in selection.mains]
    alternate_records = [to_record(item, "alternate") for item in selection.alternates]
    rejected_records = [{**item, "final_tier": "excluded"} for item in selection.rejected]

    gate_failures = run_all_gates(
        mains=main_records,
        alternates=alternate_records,
        rejected=rejected_records,
        r1_excluded=r1_excluded,
        duplicate_excluded=duplicate_excluded,
        override_force_excluded=override_force_excluded,
        already_in_catalog_excluded=already_in_catalog_excluded,
        total_input=total_input,
        existing_places=existing_places,
        vocabulary=vocabulary,
        city_config=city_config,
        new_main_target=new_main_target,
        alternate_cap=alternate_cap,
    )

    # annotated 전체(메인/대안/탈락 - R1에서 이미 떨어진 건 제외) - 새 구역
    # 제안·무작위 표본용. select_mains_and_alternates가 돌린 "메인 자격
    # 여부" 판단은 mains/alternates/rejected 전부에 이미 tier_reason으로
    # 남아 있다.
    annotated_all = [{**r, "final_tier": "main"} for r in main_records]
    annotated_all += [{**r, "final_tier": "alternate"} for r in alternate_records]
    annotated_all += [{**r, "final_tier": "excluded"} for r in rejected_records]

    # 요구사항 5 - 자연 대표지 묶음 신규 구역 자동 채택. destinations/*.json은
    # 바꾸지 않는다(제안 기록까지만) - 채택된 묶음의 구성원만 decisions.csv/
    # 보고서에 보이는 tier_reason을 "new_area_cluster_candidate"에서
    # "new_area_adopted"로 바꿔 채택 여부를 드러낸다(여전히 대안 풀 - 실제
    # 메인 승격은 하지 않는다). 채택 여부 판정이 끝나면 annotated_all을 다시
    # 만들어 nature_cluster_proposals·무작위 표본에도 relabel 결과가 보이게
    # 한다 - 그 결과 nature_cluster_proposals에는 "아직 채택 안 된" 묶음만
    # 남고, 채택된 묶음은 new_areas에서만 보인다(중복 표기 방지).
    #
    # city_config.enable_new_area_proposals=False면(제주, §7) 이 블록 전체를
    # 건너뛴다 - 제주는 주소에 구·군이 없어 administrative_area_name이 전부
    # "unknown"으로 뭉개져, 이 묶음 로직을 그대로 돌리면 서로 무관한 전국
    # 각지의 거리-초과 후보가 "unknown" 행정구역 하나로 묶여 의미 없는
    # 신규 구역(unknown/unknown2/unknown3)이 자동 채택되는 문제가 있었다
    # (제주 엔진 보강 J2 실측 확인). rules.select_mains_and_alternates도
    # 같은 플래그로 nature_distance_clusters 계산 자체를 건너뛰므로, 여기
    # annotated_all에는 애초에 tier_reason="new_area_cluster_candidate"인
    # 항목이 없다(전부 "distance_exceeded").
    if city_config.enable_new_area_proposals:
        cluster_proposals = compute_nature_cluster_proposals(annotated_all)
        main_has_slack = len(main_records) < new_main_target
        new_areas = compute_new_area_adoptions(
            cluster_proposals, centers, city_config.new_area_cluster_min_candidates, main_has_slack
        )
        adopted_contentids = {c["contentid"] for area in new_areas for c in area["candidates"]}
        for record in alternate_records + rejected_records:
            if record.get("tier_reason") == "new_area_cluster_candidate" and record["contentid"] in adopted_contentids:
                record["tier_reason"] = "new_area_adopted"

        annotated_all = [{**r, "final_tier": "main"} for r in main_records]
        annotated_all += [{**r, "final_tier": "alternate"} for r in alternate_records]
        annotated_all += [{**r, "final_tier": "excluded"} for r in rejected_records]

        # 요구사항 1(2026.12.06) - 미채택 묶음도 "보류" 목록에서 사라지지
        # 않고 왜 미채택인지 사유가 남아야 한다. relabel이 끝난 뒤(= 채택된
        # 묶음은 이미 new_area_cluster_candidate에서 빠져나간 뒤) 남은
        # 묶음에만 미채택_사유를 붙인다(채택된 묶음은 new_areas에서만
        # 보이므로 여기엔 아예 나타나지 않는다).
        final_nature_cluster_proposals = compute_nature_cluster_proposals(annotated_all)
        for pending_proposal in final_nature_cluster_proposals:
            pending_proposal["미채택_사유"] = describe_pending_adoption_reasons(
                pending_proposal, city_config.new_area_cluster_min_candidates
            )
        new_area_proposals = compute_new_area_proposals(annotated_all)
    else:
        new_areas = []
        final_nature_cluster_proposals = []
        new_area_proposals = []

    overrides_applied = {
        "force_include": sorted(
            c["contentid"] for c in r1_result.survivors if c["contentid"] in overrides.force_include
        ),
        "force_exclude": sorted(c["contentid"] for c in override_force_excluded),
        "coordinate_overrides": sorted(coordinate_overrides_applied),
    }

    return EngineResult(
        city=city,
        rule_version=RULE_VERSION,
        total_input=total_input,
        r1_excluded=r1_excluded,
        duplicate_excluded=duplicate_excluded,
        override_force_excluded=override_force_excluded,
        already_in_catalog_excluded=already_in_catalog_excluded,
        mains=main_records,
        alternates=alternate_records,
        rejected=rejected_records,
        gate_failures=gate_failures,
        overrides_requested=overrides,
        overrides_applied=overrides_applied,
        new_main_target=new_main_target,
        alternate_cap=alternate_cap,
        area_cap=area_cap,
        area_count=len(centers),
        distance_threshold_km=distance_threshold_km,
        centers=centers,
        new_area_proposals=new_area_proposals,
        nature_cluster_proposals=final_nature_cluster_proposals,
        new_areas=new_areas,
        random_sample=compute_random_sample(annotated_all),
        vocabulary=vocabulary,
    )
