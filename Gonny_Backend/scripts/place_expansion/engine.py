"""파이프라인(규칙서 §4~§6 실행 순서 + §5 게이트) - CLI(expand_city_places.py)는
이 모듈의 run_engine()만 부른다. 도시 이름·구역 이름·장소 수는 여기에도
하드코딩하지 않는다 - city_config와 대상 도시 카탈로그에서만 가져온다.
"""
from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from app.domains.destination_catalog.schemas import ALTERNATE_TIER, PlaceData

from . import rules
from .city_config import CityConfig, get_city_config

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


@dataclass
class Overrides:
    force_include: frozenset[str] = frozenset()
    force_exclude: frozenset[str] = frozenset()

    @staticmethod
    def from_dict(data: dict | None) -> "Overrides":
        if not data:
            return Overrides()
        return Overrides(
            force_include=frozenset(str(v) for v in data.get("force_include", [])),
            force_exclude=frozenset(str(v) for v in data.get("force_exclude", [])),
        )


@dataclass
class EngineResult:
    city: str
    rule_version: str
    total_input: int
    r1_excluded: list[dict]
    duplicate_excluded: list[dict]
    override_force_excluded: list[dict]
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
        "time_fit": list(defaults.list_fields.get("time_fit", [])),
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
    mains: list[dict],
    alternates: list[dict],
    rejected: list[dict],
) -> list[str]:
    accounted = (
        len(r1_excluded) + len(duplicate_excluded) + len(override_force_excluded)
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
        total_input, r1_excluded, duplicate_excluded, override_force_excluded, mains, alternates, rejected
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
        items_sorted = sorted(items, key=lambda i: i["contentid"])
        proposals.append({
            "cluster_id": cluster_id,
            "candidate_count": len(items_sorted),
            "classifications": sorted({i["lcls_systm2"] for i in items_sorted}),
            "administrative_area_names": sorted({i["administrative_area_name"] for i in items_sorted}),
            "centroid_latitude": sum(i["latitude"] for i in items_sorted) / len(items_sorted),
            "centroid_longitude": sum(i["longitude"] for i in items_sorted) / len(items_sorted),
            "titles": [i["title"] for i in items_sorted],
        })
    return proposals


def compute_random_sample(annotated: list[dict], size: int = RANDOM_SAMPLE_SIZE, seed: int = RANDOM_SAMPLE_SEED) -> list[dict]:
    pool = sorted(annotated, key=lambda i: i["contentid"])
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
) -> EngineResult:
    overrides = overrides or Overrides()
    city_config = get_city_config(city)
    existing_places = existing_catalog["places"]
    raw_candidates = raw_data["candidates"]
    total_input = len(raw_candidates)

    # overrides.force_exclude: 다른 어떤 검사보다 먼저, 무조건 제외.
    override_force_excluded = [
        {**c, "exclusion_reason": "override_force_exclude"}
        for c in raw_candidates if c["contentid"] in overrides.force_exclude
    ]
    remaining = [c for c in raw_candidates if c["contentid"] not in overrides.force_exclude]

    r1_result = rules.apply_r1_exclusions(remaining, force_include=overrides.force_include)
    duplicate_result = rules.apply_candidate_duplicate_exclusion(r1_result.survivors)

    t = rules.compute_main_target_t(main_target_t_override or city_config.main_target_t)
    existing_main_total, _ = rules.compute_existing_main_counts(existing_places)
    new_main_target = rules.compute_new_main_target(t, existing_main_total)
    alternate_cap = rules.compute_alternate_cap(t)

    centers = rules.compute_area_centers(existing_places, city_config.min_places_for_area_center)
    distance_threshold_km = rules.compute_area_assignment_distance_km(
        centers, city_config.area_assignment_distance_km_override
    )
    area_cap = rules.compute_area_cap(t, len(centers))

    selection = rules.select_mains_and_alternates(
        duplicate_result.survivors,
        existing_places=existing_places,
        centers=centers,
        distance_threshold_km=distance_threshold_km,
        t=t,
    )

    vocabulary = compute_catalog_vocabulary(existing_places)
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
        r1_excluded=r1_result.excluded,
        duplicate_excluded=duplicate_result.excluded,
        override_force_excluded=override_force_excluded,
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

    overrides_applied = {
        "force_include": sorted(
            c["contentid"] for c in r1_result.survivors if c["contentid"] in overrides.force_include
        ),
        "force_exclude": sorted(c["contentid"] for c in override_force_excluded),
    }

    return EngineResult(
        city=city,
        rule_version=RULE_VERSION,
        total_input=total_input,
        r1_excluded=r1_result.excluded,
        duplicate_excluded=duplicate_result.excluded,
        override_force_excluded=override_force_excluded,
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
        new_area_proposals=compute_new_area_proposals(annotated_all),
        nature_cluster_proposals=compute_nature_cluster_proposals(annotated_all),
        random_sample=compute_random_sample(annotated_all),
        vocabulary=vocabulary,
    )
