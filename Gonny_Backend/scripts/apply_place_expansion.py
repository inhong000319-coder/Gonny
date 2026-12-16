"""장소 확장 엔진(scripts/expand_city_places.py)이 만든 proposal.json을
도시 카탈로그(app/data/destinations/{city}.json)에 반영하는 도시 공통 스크립트
(문서: docs/장소_확장_자동화_규칙_v1_20261204.md "적용 단계" 참고).

add_busan_expansion_places.py(PR-C)의 구조를 재사용·일반화한다 - 그 스크립트
자체는 고치지 않고 공통 함수(스키마 검증, 이름 중복 정규화, 바이트 보존 splice
삽입 등)만 import해서 쓴다. 다른 점:
  - 입력이 proposal.json(키: city, mains, alternates, new_areas 등)이고
    --city로 대상 도시를 받는다(부산 전용이 아님).
  - "알려진 구역" 목록을 하드코딩된 ROUTE_ORDER가 아니라 기존 카탈로그에 실제로
    쓰인 area 값 + proposal.new_areas가 채택한 구역 slug에서 동적으로 계산한다
    (ROUTE_ORDER에는 namsan/gwangjin/gwanak처럼 이미 활성 상태인 기존 구역이
    빠져 있는 등의 공백이 있어, 그걸 그대로 가져다 쓰면 정상적인 기존 구역을
    오탐으로 거부할 수 있다).
  - 좌표 범위는 하드코딩 대신 scripts/place_expansion/city_config에서 읽는다.

다섯 가지 모드:
  (기본) 추가 모드 - proposal의 mains+alternates를 is_active=false 그대로
    {city}.json places 배열 뒤에 추가한다. 기존 항목은 바이트 단위로 손대지
    않는다. time_fit은 place_expansion.time_fit_rules로 먼저 보정하고(이름
    키워드 기준 - 분류 코드는 proposal.json에 남아있지 않음), 그 다음
    slot_bias가 비어 있는 신규 장소는 place_expansion.slot_bias로 자동으로
    채운다(표본이 있는 슬롯만 - S4-real 규칙의 일반화, 활성화 후 다시 비어
    있는 채로 남는 일이 없게 한다).
  --activate {main,all} - 카탈로그에 이미 들어 있는(=proposal에 있는) 장소 중
    main(alternate 제외)/all(전부)의 is_active를 true로 바꾼다. proposal에
    없는 기존 장소는 절대 건드리지 않는다.
  --fill-slot-bias - proposal에 있는 id 중 slot_bias가 비어 있는 장소만 채운다
    (추가 모드가 자동으로 채우기 전에 이미 is_active=false로 들어간 과거
    배치를 사후에 채울 때 쓴다). proposal 밖 장소는 절대 건드리지 않는다.
  --refit-time-fit [--raw-candidates PATH] - proposal에 있는 id 중
    place_expansion.time_fit_rules가 "시설형 문화"로 판단하는 장소의
    time_fit을 [morning, afternoon]으로 정정한다. --raw-candidates로
    collect_place_candidates.py류가 만든 원자료(JSON, contentid별
    lcls_systm2 포함)를 주면 분류 코드를 우선으로 쓰고, 안 주면 이름
    키워드만으로 판단한다. time_fit이 바뀐 장소는 slot_bias를 비우고
    place_expansion.slot_bias로 다시 채운다(바뀌지 않은 장소는 그대로).
  --remove-inactive - proposal의 mains+alternates에 있는 id만 카탈로그
    places 배열에서 뺀다(경주 K4b, 2026.12.12 - 추가 모드로 들어간 비활성
    배치를 다른 배치로 교체할 때 씀). 대상 중 하나라도 is_active=true면
    사람이 이미 활성화한 장소일 수 있으므로 아무것도 쓰지 않고 중단한다.
    대상이 아닌 나머지 장소는 바이트 단위로 그대로 둔다(추가 모드의 바이트
    보존 삽입과 대칭 - remove_places_from_text). 이미 없는 id는 건너뛴다
    (멱등). 다른 모드와 동시에 쓸 수 없다.

둘 다 기본은 --dry-run(파일에 쓰지 않고 결과만 출력)이고, --apply를 줘야 실제로
쓴다. 검증 실패·사전 검사 위반은 전부-아니면-전무: 하나라도 걸리면 아무것도
쓰지 않고 종료한다. 외부 API·키·DB 접속이 필요 없고, 네트워크를 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

# _find_matching_bracket/_detect_item_style는 이름 앞 밑줄상 "내부용"이지만,
# remove_places_from_text(제거 모드, 경주 K4b)가 splice_new_places_into_text와
# 정확히 같은 방식으로 배열 항목 경계를 찾아야 바이트 보존이 대칭이 되므로
# 그대로 가져와 재사용한다(복붙하면 나중에 괄호 짝 찾기 로직이 둘로 갈라짐).
from add_busan_expansion_places import (  # noqa: E402
    PreflightError,
    _detect_item_style,
    _find_matching_bracket,
    count_activity_candidates,
    load_json_dict,
    locate_places_array,
    normalize_name_for_dup_check,
    splice_new_places_into_text,
    summarize_by,
    validate_schema,
)

from app.domains.destination_catalog.city_profiles import VISIBLE_CITY_CODES  # noqa: E402
from app.domains.destination_catalog.schemas import ALTERNATE_TIER  # noqa: E402
from app.domains.destination_catalog.services.repository import compute_recommended_max_days  # noqa: E402
from collect_place_candidates import load_existing_places  # noqa: E402
from place_expansion.city_config import get_city_config  # noqa: E402
from place_expansion.slot_bias import (  # noqa: E402
    TIME_SLOTS,
    build_fill_plan,
    compute_reference_stats,
    is_fill_target,
    resolve_reference_places,
)
from place_expansion.time_fit_rules import build_refit_plan, resolve_time_fit  # noqa: E402

VALID_MVP_TIERS = {"standard", ALTERNATE_TIER}
VALID_BOOKING_VALUES = {None, "required", "recommended"}


def load_fallback_reference_places(target_city: str) -> list[dict[str, Any]]:
    """그 도시 자신의 slot_bias 표본이 place_expansion.slot_bias.
    MIN_OWN_CITY_SAMPLE 미만일 때만 쓴다 - 노출 중인 다른 도시 전체 합계
    (normalize_existing_places.py의 같은 이름 함수와 같은 규칙, Gonny
    공통 규칙 V3)."""
    places: list[dict[str, Any]] = []
    for other_city in sorted(VISIBLE_CITY_CODES - {target_city}):
        places.extend(load_existing_places(other_city))
    return places


def load_proposal(path: Path) -> dict[str, Any]:
    data = load_json_dict(path)
    for key in ("city", "mains", "alternates"):
        if key not in data:
            raise PreflightError(f"proposal 파일에 '{key}' 키가 없습니다: {path}")
    if not isinstance(data["mains"], list) or not isinstance(data["alternates"], list):
        raise PreflightError(f"proposal의 mains/alternates는 배열이어야 합니다: {path}")
    return data


def known_areas_for(
    existing_places: list[dict[str, Any]], proposal: dict[str, Any], city_config: Any = None,
) -> set[str]:
    """이 카탈로그의 "알려진 구역" 집합 - 기존 장소가 실제로 쓰는 area 값 +
    proposal.new_areas가 채택한 구역 slug + city_config.area_center_overrides의
    slug(경주 K4a, 2026.12.12). 뒤쪽 둘은 방어적으로만 포함한다 - 현재
    엔진(engine.py의 build_place_record)은 new_areas에 속한 장소도
    place_data["area"]에 항상 "가장 가까운 기존 구역" 값을 그대로 쓰고,
    new_areas의 slug는 proposal.json의 별도 보고 섹션에만 기록하기 때문에(엔진
    주석 "이 결과는 proposal.json의 new_areas 섹션에만 기록한다"), 지금
    시점에는 이 집합의 뒤쪽 부분이 실제로 쓰일 일이 없다. 다만 요구사항 1이
    명시적으로 "기존 구역 + proposal.new_areas 채택 구역"이라고 적었고, 엔진이
    나중에 바뀌어 새 구역 slug를 area에 직접 넣는 날이 와도 이 스크립트가
    깨지지 않게 남겨둔다.

    area_center_overrides 추가(경주 K4a) - 경주는 기존 카탈로그 13곳이 구역
    6개 중 3개(bomun·bulguksa·downtown)만 실제로 쓰고 있어서(K2b 정규화 당시
    매핑된 장소가 그 3곳에 몰려 있었다), "기존 장소가 실제로 쓰는 area 값"만
    보면 나머지 3개(donghae·north·west)가 "알려지지 않은 구역"으로 오탐된다 -
    하지만 그 3개도 CityConfig.area_center_overrides(§7, K2b)로 이미 사람이
    확정한 정식 구역이다. city_config가 없거나 area_center_overrides가
    비어 있으면(서울·부산·제주) 이 집합은 전혀 늘어나지 않는다."""
    areas = {place["area"] for place in existing_places if place.get("area")}
    for new_area in proposal.get("new_areas", []):
        slug = new_area.get("area_slug")
        if slug:
            areas.add(slug)
    if city_config is not None:
        for override in city_config.area_center_overrides:
            areas.add(override.slug)
    return areas


def check_tier_consistency(mains: list[dict[str, Any]], alternates: list[dict[str, Any]]) -> None:
    """요구사항 1의 "메인/대안 개수가 proposal 헤더와 일치" 검사 - proposal.json에는
    별도 개수 헤더가 없으므로, mains/alternates 분류 자체가 mvp_tier와 내부적으로
    일치하는지를 확인한다(불일치는 proposal 생성 쪽 버그 신호)."""
    bad_mains = [p["id"] for p in mains if p.get("mvp_tier") == ALTERNATE_TIER]
    if bad_mains:
        raise PreflightError(f"proposal.mains에 mvp_tier=alternate인 항목이 있습니다(헤더 불일치): {bad_mains}")
    bad_alternates = [p["id"] for p in alternates if p.get("mvp_tier") != ALTERNATE_TIER]
    if bad_alternates:
        raise PreflightError(f"proposal.alternates에 mvp_tier!=alternate인 항목이 있습니다(헤더 불일치): {bad_alternates}")


def check_new_area_alternate_only(
    proposal: dict[str, Any], mains: list[dict[str, Any]], alternates: list[dict[str, Any]]
) -> tuple[list[str], int, int]:
    """요구사항 2의 "신규 구역에 속한 장소는 대안으로만 추가되는지" 검증 - 사전
    검사(전부-아니면-전무)가 아니라 결과 보고용 경고다.

    new_areas의 후보가 mains/alternates 어디에도 없는 것은 위반이 아니다(다른
    R1~R6 규칙으로 탈락했을 뿐 - 요구사항 2는 "추가된다면 대안으로만"이라는
    뜻이다). 유일한 진짜 위반은 후보가 mains(메인)에 들어간 경우다.

    (위반 메시지 목록, alternates로 실제 추가된 후보 수, proposal에 전혀 없는
    후보 수)를 반환한다."""
    main_content_ids = {p.get("content_id") for p in mains if p.get("content_id")}
    alternate_content_ids = {p.get("content_id") for p in alternates if p.get("content_id")}
    violations = []
    added_as_alternate = 0
    absent = 0
    for new_area in proposal.get("new_areas", []):
        slug = new_area.get("area_slug")
        for candidate in new_area.get("candidates", []):
            content_id = candidate.get("contentid")
            if content_id in main_content_ids:
                violations.append(f"{slug}: content_id={content_id}가 mains에 들어 있습니다(대안 전용 기대 위반)")
            elif content_id in alternate_content_ids:
                added_as_alternate += 1
            else:
                absent += 1
    return violations, added_as_alternate, absent


def run_preflight_checks(
    proposal_places: list[dict[str, Any]],
    existing_places: list[dict[str, Any]],
    *,
    bounds: dict[str, float],
    known_areas: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(to_add, already_applied)를 반환한다. 통과 못 하면 PreflightError를
    던진다(아무것도 쓰지 않고 종료) - 멱등 스킵(이미 반영됨)은 에러가 아니다."""
    ids = [place["id"] for place in proposal_places]
    duplicate_ids = {pid for pid in ids if ids.count(pid) > 1}
    if duplicate_ids:
        raise PreflightError(f"proposal 안에 id가 중복됩니다: {sorted(duplicate_ids)}")

    not_inactive = [place["id"] for place in proposal_places if place.get("is_active") is not False]
    if not_inactive:
        raise PreflightError(f"모든 장소는 is_active=false여야 합니다. 위반: {not_inactive}")

    bad_tier = [
        (place["id"], place.get("mvp_tier")) for place in proposal_places if place.get("mvp_tier") not in VALID_MVP_TIERS
    ]
    if bad_tier:
        raise PreflightError(f"mvp_tier는 {sorted(VALID_MVP_TIERS)} 중 하나여야 합니다. 위반: {bad_tier}")

    bad_area = [(place["id"], place.get("area")) for place in proposal_places if place.get("area") not in known_areas]
    if bad_area:
        raise PreflightError(f"area는 알려진 구역({sorted(known_areas)}) 중 하나여야 합니다. 위반: {bad_area}")

    bad_coords = []
    for place in proposal_places:
        lat, lng = place.get("latitude"), place.get("longitude")
        if lat is None or lng is None:
            bad_coords.append((place["id"], lat, lng))
            continue
        if not (bounds["lat_min"] <= lat <= bounds["lat_max"] and bounds["lng_min"] <= lng <= bounds["lng_max"]):
            bad_coords.append((place["id"], lat, lng))
    if bad_coords:
        raise PreflightError(
            f"좌표가 없거나 도시 범위(위도 {bounds['lat_min']}~{bounds['lat_max']}, "
            f"경도 {bounds['lng_min']}~{bounds['lng_max']}) 밖입니다: {bad_coords}"
        )

    bad_url = [
        (place["id"], place.get("official_url"))
        for place in proposal_places
        if place.get("official_url") and not str(place["official_url"]).startswith(("http://", "https://"))
    ]
    if bad_url:
        raise PreflightError(f"official_url은 없거나 http(s)로 시작해야 합니다. 위반: {bad_url}")

    bad_season = [
        (place["id"], place.get("season_months"))
        for place in proposal_places
        if any(not isinstance(month, int) or not 1 <= month <= 12 for month in (place.get("season_months") or []))
    ]
    if bad_season:
        raise PreflightError(f"season_months는 1~12만 허용합니다. 위반: {bad_season}")

    bad_booking = [
        (place["id"], place.get("booking")) for place in proposal_places if place.get("booking") not in VALID_BOOKING_VALUES
    ]
    if bad_booking:
        raise PreflightError(f"booking은 {sorted(v for v in VALID_BOOKING_VALUES if v)} 또는 없음이어야 합니다. 위반: {bad_booking}")

    existing_by_id = {place["id"]: place for place in existing_places}
    existing_content_ids = {place["content_id"] for place in existing_places if place.get("content_id")}
    existing_names_normalized = {normalize_name_for_dup_check(place["name"]) for place in existing_places}

    to_add: list[dict[str, Any]] = []
    already_applied: list[dict[str, Any]] = []

    for place in proposal_places:
        existing_match = existing_by_id.get(place["id"])
        if existing_match is not None:
            if existing_match.get("content_id") == place.get("content_id"):
                already_applied.append(place)
                continue
            raise PreflightError(
                f"기존 카탈로그와 id가 충돌합니다(content_id는 다름 - 같은 장소가 아닐 수 있음): "
                f"id={place['id']!r}, 입력 content_id={place.get('content_id')!r}, "
                f"기존 content_id={existing_match.get('content_id')!r}"
            )

        if place.get("content_id") and place["content_id"] in existing_content_ids:
            raise PreflightError(
                f"기존 카탈로그와 content_id가 충돌합니다(id는 다름): id={place['id']!r}, content_id={place['content_id']!r}"
            )

        normalized_name = normalize_name_for_dup_check(place["name"])
        if normalized_name in existing_names_normalized:
            raise PreflightError(f"이름이 기존 카탈로그와 정규화 후 완전히 같습니다(중단): id={place['id']!r}, name={place['name']!r}")

        to_add.append(place)

    return to_add, already_applied


def default_catalog_path(city: str) -> Path:
    return PROJECT_ROOT / "app" / "data" / "destinations" / f"{city}.json"


# --- 추가 모드 ----------------------------------------------------------------


def run_add(args: argparse.Namespace) -> int:
    city = args.city
    try:
        city_config = get_city_config(city)
    except ValueError as error:
        print(f"=== 알 수 없는 도시 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    input_path = Path(args.input)
    catalog_path = Path(args.catalog) if args.catalog else default_catalog_path(city)

    try:
        proposal = load_proposal(input_path)
    except PreflightError as error:
        print(f"=== proposal 로드 실패 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    if proposal.get("city") and proposal["city"] != city:
        print(f"=== proposal의 city({proposal['city']!r})가 --city({city!r})와 다릅니다 - 아무것도 쓰지 않습니다 ===")
        return 1

    mains = proposal["mains"]
    alternates = proposal["alternates"]
    proposal_places = mains + alternates

    schema_errors = validate_schema(proposal_places)
    if schema_errors:
        print(f"=== 스키마 검증 실패: {len(schema_errors)}건 - 아무것도 쓰지 않습니다 ===")
        for error in schema_errors:
            print(f"  {error}")
        return 1

    try:
        check_tier_consistency(mains, alternates)
    except PreflightError as error:
        print(f"=== 사전 검사 실패 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)
    existing_places = catalog.get("places", [])

    known_areas = known_areas_for(existing_places, proposal, city_config)

    try:
        to_add, already_applied = run_preflight_checks(
            proposal_places, existing_places, bounds=city_config.bounds, known_areas=known_areas
        )
    except PreflightError as error:
        print(f"=== 사전 검사 실패 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    # time_fit 보정 (도시 공통 규칙, place_expansion.time_fit_rules) -
    # slot_bias를 채우기 전에 먼저 적용한다(보정된 time_fit 기준으로
    # has/not_has를 나눠야 하기 때문). proposal.json에는 분류 코드
    # (lcls_systm2)가 남아있지 않으므로 이름 키워드만으로 판단한다 - 엔진이
    # 이미 분류 코드 기준으로 올바르게 채웠다면(engine.py build_place_record)
    # 여기서는 변화가 없다.
    time_fit_changed = 0
    for place in to_add:
        old_time_fit = list(place.get("time_fit") or [])
        new_time_fit = resolve_time_fit(old_time_fit, lcls_systm2=None, name=place.get("name", ""))
        if new_time_fit != old_time_fit:
            place["time_fit"] = new_time_fit
            time_fit_changed += 1

    # slot_bias 자동 채움 (도시 공통 규칙, place_expansion.slot_bias) - 기준
    # 모집단은 resolve_reference_places(Gonny 공통 규칙 V3)로 정한다: 기존
    # 카탈로그(existing_places) 자신의 표본이 MIN_OWN_CITY_SAMPLE(30)곳
    # 이상이면 그걸, 아니면 노출 중인 다른 도시 전체 합계를 쓴다 - 서울·
    # 부산·제주·경주는 전부 그 도시 표본이 30곳을 훨씬 넘어 own_city 그대로,
    # 표본이 적은 신규 도시만 fallback_combined로 바뀐다. is_active=false인
    # to_add에도 미리 채워 둬서, 나중에 활성화할 때 다시 비어 있는 채로
    # 남지 않게 한다. 반올림 평균 산출이므로 실제로 쓰는 값만 채워진다.
    fallback_reference_places = load_fallback_reference_places(city)
    reference_places, reference_basis = resolve_reference_places(
        existing_places, fallback_reference_places, {p["id"] for p in to_add}
    )
    slot_bias_plan = build_fill_plan(reference_places=reference_places, target_places=to_add)
    slot_bias_by_id = {item["id"]: item["new_slot_bias"] for item in slot_bias_plan}
    for place in to_add:
        if place["id"] in slot_bias_by_id:
            place["slot_bias"] = slot_bias_by_id[place["id"]]

    before_count = count_activity_candidates(existing_places)
    before_recommended_days = compute_recommended_max_days(before_count)
    after_count = count_activity_candidates(existing_places + to_add)
    after_recommended_days = compute_recommended_max_days(after_count)

    print(f"=== {city} 장소 확장 반영 ({'apply' if args.apply else 'dry-run'}) ===")
    print(f"proposal 메인/대안: {len(mains)}/{len(alternates)}")
    print(f"이미 반영됨(건너뜀): {len(already_applied)}곳")
    print(f"추가: {len(to_add)}곳")
    print(f"tier별: {summarize_by(to_add, 'mvp_tier')}")
    print(f"area별: {summarize_by(to_add, 'area')}")
    print(f"time_fit 자동 보정(시설형 문화, 이름 키워드 기준): {time_fit_changed}곳")
    print(f"slot_bias 자동 채움: {len(slot_bias_plan)}곳 (나머지는 표본 0이라 비어 있는 채로 추가됨, 기준 모집단: {reference_basis})")
    print(f"활동 후보 수: {before_count} -> {after_count}")
    print(f"recommended_max_days: {before_recommended_days} -> {after_recommended_days}")

    new_area_violations, new_area_added, new_area_absent = check_new_area_alternate_only(proposal, mains, alternates)
    new_area_count = len(proposal.get("new_areas", []))
    if new_area_violations:
        print(f"\n신규 구역(new_areas) 대안-전용 검증: 위반 {len(new_area_violations)}건")
        for violation in new_area_violations:
            print(f"  - {violation}")
    else:
        print(
            f"\n신규 구역(new_areas) 대안-전용 검증: 통과 ({new_area_count}개 구역, "
            f"대안으로 추가됨 {new_area_added}곳, 다른 규칙으로 탈락 {new_area_absent}곳)"
        )

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    if to_add:
        new_text = splice_new_places_into_text(catalog_text, to_add)
        with catalog_path.open("w", encoding="utf-8", newline="") as f:
            f.write(new_text)
        print(f"\n{catalog_path}에 {len(to_add)}곳을 추가했습니다.")
    else:
        print("\n추가할 장소가 없어 파일을 쓰지 않았습니다.")
    return 0


# --- 비활성 장소 제거 모드 (경주 K4b, 2026.12.12 - 추가 모드로 들어간
# 비활성 배치를 다른 배치로 교체할 때, 먼저 이 모드로 옛 배치를 뺀다) -------


def _iter_top_level_item_spans(text: str, open_index: int, close_index: int) -> list[tuple[int, int]]:
    """places 배열 안(open_index와 close_index 사이)의 최상위 객체 {...}들의
    (여는 '{' 인덱스, 닫는 '}' 인덱스) 목록을 순서대로 돈다."""
    spans = []
    index = open_index + 1
    while index < close_index:
        if text[index] == "{":
            end = _find_matching_bracket(text, index)
            spans.append((index, end))
            index = end + 1
        else:
            index += 1
    return spans


def remove_places_from_text(text: str, ids_to_remove: set[str]) -> str:
    """기존 바이트를 재직렬화하지 않고, ids_to_remove에 해당하는 항목만
    "places" 배열에서 빼낸다 - splice_new_places_into_text(추가)의 바이트
    보존 삽입과 대칭이다. 남는 항목의 본문은 전혀 손대지 않고, 항목 사이
    구분자(쉼표+공백)만 필요한 만큼 그대로 이어 붙인다.

    유일한 특수 처리: 제거 대상이 배열의 "맨 끝" 항목까지 포함하면, 새로
    마지막이 되는 항목의 뒤쪽 구분자(원래는 다음 항목으로 이어지는
    "쉼표+공백")를 배열 전체의 원래 "닫는 괄호 앞 공백"으로 바꿔 끼운다 -
    안 그러면 쉼표가 ']' 바로 앞에 남아 잘못된 JSON이 된다. 그 외의 경우
    (중간 항목 제거, 맨 앞 항목 제거)는 특수 처리가 필요 없다 - 모든 항목이
    같은 구분자 스타일을 공유하므로, 어떤 항목의 "뒤쪽 구분자"든 그대로
    다음에 남는 항목 앞에 이어 붙이면 그 자체로 올바른 구분자가 된다."""
    if not ids_to_remove:
        return text

    open_index, close_index = locate_places_array(text)
    spans = _iter_top_level_item_spans(text, open_index, close_index)
    if not spans:
        return text

    items = [(start, end, json.loads(text[start : end + 1]).get("id")) for start, end in spans]
    n = len(items)
    kept_indices = [i for i in range(n) if items[i][2] not in ids_to_remove]
    if len(kept_indices) == n:
        return text  # 대상 id가 하나도 배열에 없었음(이미 제거됨 - 멱등)

    if not kept_indices:
        newline_style, item_indent = _detect_item_style(text, open_index, close_index)
        new_inside = newline_style + item_indent[:-2]
        return text[: open_index + 1] + new_inside + text[close_index:]

    leading_glue = text[open_index + 1 : items[0][0]]
    trailing_glue_overall = text[items[-1][1] + 1 : close_index]

    def glue_after(i: int) -> str:
        if i == n - 1:
            return trailing_glue_overall
        return text[items[i][1] + 1 : items[i + 1][0]]

    segments = [text[items[i][0] : items[i][1] + 1] + glue_after(i) for i in kept_indices]
    if kept_indices[-1] != n - 1:
        last = kept_indices[-1]
        segments[-1] = text[items[last][0] : items[last][1] + 1] + trailing_glue_overall

    new_inside = leading_glue + "".join(segments)
    return text[: open_index + 1] + new_inside + text[close_index:]


def run_remove_inactive(args: argparse.Namespace) -> int:
    city = args.city
    input_path = Path(args.input)
    catalog_path = Path(args.catalog) if args.catalog else default_catalog_path(city)

    proposal = load_proposal(input_path)
    if proposal.get("city") and proposal["city"] != city:
        print(f"=== proposal의 city({proposal['city']!r})가 --city({city!r})와 다릅니다 - 아무것도 쓰지 않습니다 ===")
        return 1

    target_ids = {place["id"] for place in proposal["mains"] + proposal["alternates"]}

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)
    places = catalog.get("places", [])
    existing_by_id = {place["id"]: place for place in places}

    present_ids = sorted(pid for pid in target_ids if pid in existing_by_id)
    already_absent = sorted(target_ids - set(present_ids))
    active_targets = sorted(pid for pid in present_ids if existing_by_id[pid].get("is_active"))

    print(f"=== {city} 비활성 장소 제거 ({'apply' if args.apply else 'dry-run'}) ===")
    print(f"proposal 대상: {len(target_ids)}곳")
    print(f"카탈로그에 있음: {len(present_ids)}곳")
    print(f"이미 없음(건너뜀 - 멱등): {len(already_absent)}곳")

    if active_targets:
        print(f"\n=== is_active=true인 대상이 있습니다 - 아무것도 쓰지 않습니다 ===\n{active_targets}")
        return 1

    print(f"제거할 장소: {len(present_ids)}곳")
    for pid in present_ids:
        print(f"  - {pid} ({existing_by_id[pid].get('name')})")

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    if not present_ids:
        print("\n제거할 장소가 없어 파일을 쓰지 않았습니다.")
        return 0

    new_text = remove_places_from_text(catalog_text, set(present_ids))
    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        f.write(new_text)
    print(f"\n{catalog_path}에서 {len(present_ids)}곳을 제거했습니다.")
    return 0


# --- 활성화 모드 (이번 작업에서는 실행하지 않음 - 코드·테스트만) -------------


def resolve_activation_targets(proposal_places: list[dict[str, Any]], mode: str) -> set[str]:
    if mode == "all":
        return {place["id"] for place in proposal_places}
    if mode == "main":
        return {place["id"] for place in proposal_places if place.get("mvp_tier") != ALTERNATE_TIER}
    raise ValueError(f"알 수 없는 activate 모드: {mode}")


def run_activate(args: argparse.Namespace) -> int:
    city = args.city
    input_path = Path(args.input)
    catalog_path = Path(args.catalog) if args.catalog else default_catalog_path(city)

    proposal = load_proposal(input_path)
    proposal_places = proposal["mains"] + proposal["alternates"]
    target_ids = resolve_activation_targets(proposal_places, args.activate)

    catalog = load_json_dict(catalog_path)
    places = catalog.get("places", [])

    to_activate = [place for place in places if place["id"] in target_ids and not place.get("is_active", True)]
    already_active = [place for place in places if place["id"] in target_ids and place.get("is_active", True)]
    not_found = sorted(target_ids - {place["id"] for place in places})

    print(f"=== {city} 장소 확장 활성화 ({args.activate}, {'apply' if args.apply else 'dry-run'}) ===")
    print(f"대상(proposal 기준): {len(target_ids)}곳")
    print(f"이미 활성 상태: {len(already_active)}곳")
    print(f"새로 활성화할 장소: {len(to_activate)}곳")
    if not_found:
        print(f"카탈로그에 아직 없는 대상(먼저 추가 모드로 반영 필요): {len(not_found)}곳 - {not_found[:10]}")

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    if not to_activate:
        print("\n활성화할 장소가 없어 파일을 쓰지 않았습니다.")
        return 0

    for place in to_activate:
        place["is_active"] = True

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        text = f.read()
    newline_style = "\r\n" if "\r\n" in text else "\n"
    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write(newline_style)
    print(f"\n{catalog_path}에서 {len(to_activate)}곳을 활성화했습니다.")
    return 0


# --- slot_bias 채우기 모드 (과거에 추가 모드로 들어간 뒤 slot_bias 없이
# 활성화된 배치를 사후에 채울 때 쓴다 - 추가 모드는 이제 자동으로 채우므로
# 앞으로의 신규 배치에는 필요 없다) --------------------------------------


def run_fill_slot_bias(args: argparse.Namespace) -> int:
    city = args.city
    input_path = Path(args.input)
    catalog_path = Path(args.catalog) if args.catalog else default_catalog_path(city)

    proposal = load_proposal(input_path)
    if proposal.get("city") and proposal["city"] != city:
        print(f"=== proposal의 city({proposal['city']!r})가 --city({city!r})와 다릅니다 - 아무것도 쓰지 않습니다 ===")
        return 1

    proposal_ids = {place["id"] for place in proposal["mains"] + proposal["alternates"]}

    catalog = load_json_dict(catalog_path)
    places = catalog.get("places", [])
    by_id = {place["id"]: place for place in places}

    missing = sorted(pid for pid in proposal_ids if pid not in by_id)
    if missing:
        print(
            f"=== proposal에 있는 id가 카탈로그에 없습니다(먼저 추가 모드로 반영 필요) - "
            f"아무것도 쓰지 않습니다 ===\n{missing[:10]}"
        )
        return 1

    target_places = [by_id[pid] for pid in proposal_ids]
    already_filled = [place for place in target_places if place.get("slot_bias")]

    # 기준 모집단은 resolve_reference_places(Gonny 공통 규칙 V3)로 정한다 -
    # 추가 모드(run_add)와 같은 규칙(MIN_OWN_CITY_SAMPLE=30).
    fallback_reference_places = load_fallback_reference_places(city)
    reference_places, reference_basis = resolve_reference_places(
        places, fallback_reference_places, proposal_ids
    )
    plan = build_fill_plan(reference_places=reference_places, target_places=target_places)
    plan_by_id = {item["id"]: item["new_slot_bias"] for item in plan}
    no_sample = [place["id"] for place in target_places if is_fill_target(place) and place["id"] not in plan_by_id]

    stats = compute_reference_stats(reference_places)

    print(f"=== {city} slot_bias 채우기 ({'apply' if args.apply else 'dry-run'}) ===")
    print(f"기준 모집단: {reference_basis}")
    print(f"proposal 대상: {len(target_places)}곳")
    print(f"이미 채워져 있음(건너뜀): {len(already_filled)}곳")
    print(f"채울 장소: {len(plan)}곳")
    if no_sample:
        print(f"표본 0이라 채우지 못함: {len(no_sample)}곳 - {no_sample[:10]}")
    print("슬롯별 채움값(기준 모집단 평균, 표본 수):")
    for slot in TIME_SLOTS:
        s = stats[slot]
        print(f"  {slot}: has={s['has_fill']}(n={s['has_n']})  not_has={s['not_has_fill']}(n={s['not_has_n']})")

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    if not plan:
        print("\n채울 장소가 없어 파일을 쓰지 않았습니다.")
        return 0

    for item in plan:
        by_id[item["id"]]["slot_bias"] = item["new_slot_bias"]

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        text = f.read()
    newline_style = "\r\n" if "\r\n" in text else "\n"
    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write(newline_style)
    print(f"\n{catalog_path}에서 {len(plan)}곳의 slot_bias를 채웠습니다.")
    return 0


# --- time_fit 정정 모드 -------------------------------------------------------


def load_lcls_by_content_id(path: Path | None) -> dict[str, str]:
    """--raw-candidates로 받은 원자료(collect_place_candidates.py류 출력)에서
    contentid -> lcls_systm2 맵을 만든다. path가 None이면 빈 dict(이름
    키워드만으로 판단하게 된다)."""
    if path is None:
        return {}
    data = load_json_dict(path)
    candidates = data.get("candidates", [])
    return {c["contentid"]: c["lcls_systm2"] for c in candidates if c.get("contentid") and c.get("lcls_systm2")}


def run_refit_time_fit(args: argparse.Namespace) -> int:
    city = args.city
    input_path = Path(args.input)
    catalog_path = Path(args.catalog) if args.catalog else default_catalog_path(city)

    proposal = load_proposal(input_path)
    if proposal.get("city") and proposal["city"] != city:
        print(f"=== proposal의 city({proposal['city']!r})가 --city({city!r})와 다릅니다 - 아무것도 쓰지 않습니다 ===")
        return 1

    proposal_ids = {place["id"] for place in proposal["mains"] + proposal["alternates"]}

    catalog = load_json_dict(catalog_path)
    places = catalog.get("places", [])
    by_id = {place["id"]: place for place in places}

    missing = sorted(pid for pid in proposal_ids if pid not in by_id)
    if missing:
        print(
            f"=== proposal에 있는 id가 카탈로그에 없습니다(먼저 추가 모드로 반영 필요) - "
            f"아무것도 쓰지 않습니다 ===\n{missing[:10]}"
        )
        return 1

    lcls_by_content_id = load_lcls_by_content_id(args.raw_candidates)
    target_places = [by_id[pid] for pid in proposal_ids]
    plan = build_refit_plan(places=target_places, lcls_by_content_id=lcls_by_content_id)
    plan_by_id = {item["id"]: item for item in plan}

    # 바뀌지 않는 "문화·역사" 장소도 보고한다(요구사항 2 - 거리·골목 등이
    # 규칙 의도대로 그대로 남는지 확인용).
    unchanged_culture = [
        place
        for place in target_places
        if "문화·역사" in (place.get("activity_type") or []) and place["id"] not in plan_by_id
    ]

    print(f"=== {city} time_fit 정정 ({'apply' if args.apply else 'dry-run'}) ===")
    print(f"분류 코드 소스: {'--raw-candidates 지정됨(코드 우선)' if lcls_by_content_id else '없음(이름 키워드만 사용)'}")
    print(f"proposal 대상: {len(target_places)}곳")
    print(f"바뀌는 장소: {len(plan)}곳")
    for item in plan:
        flag = " [야간개장 가능성 - 확인 필요]" if item["night_opening_flag"] else ""
        print(f"  - {item['name']} ({item['lcls_systm2']}): {item['old_time_fit']} -> {item['new_time_fit']}{flag}")
    print(f"바뀌지 않는 문화·역사 장소: {len(unchanged_culture)}곳")
    for place in unchanged_culture:
        print(f"  - {place['name']} (time_fit={place.get('time_fit')})")

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    if not plan:
        print("\n바뀌는 장소가 없어 파일을 쓰지 않았습니다.")
        return 0

    for item in plan:
        place = by_id[item["id"]]
        place["time_fit"] = item["new_time_fit"]
        place["slot_bias"] = {}  # 재계산 전 비움(바뀐 장소만 - 요구사항 3)

    changed_places = [by_id[item["id"]] for item in plan]
    refill_plan = build_fill_plan(reference_places=places, target_places=changed_places)
    refill_by_id = {item["id"]: item["new_slot_bias"] for item in refill_plan}
    for place in changed_places:
        if place["id"] in refill_by_id:
            place["slot_bias"] = refill_by_id[place["id"]]

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        text = f.read()
    newline_style = "\r\n" if "\r\n" in text else "\n"
    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write(newline_style)
    print(f"\n{catalog_path}에서 {len(plan)}곳의 time_fit/slot_bias를 정정했습니다.")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--city", required=True, help="대상 도시 코드 (scripts/place_expansion/city_config.CITY_CONFIGS 참고)")
    parser.add_argument("--input", required=True, type=Path, help="scripts/expand_city_places.py가 만든 proposal.json 경로")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="실제로 destinations/{city}.json에 쓴다. 기본은 dry-run(결과만 출력, 파일을 쓰지 않음).",
    )
    parser.add_argument(
        "--activate",
        choices=["main", "all"],
        default=None,
        help="추가 모드 대신 활성화 모드로 실행한다: main(alternate 제외) 또는 all(전부).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="테스트용 - destinations/{city}.json 대신 쓸 카탈로그 경로",
    )
    parser.add_argument(
        "--fill-slot-bias",
        action="store_true",
        help="추가/활성화 대신 slot_bias 채우기 모드로 실행한다 - proposal에 있는 id 중 "
        "slot_bias가 비어 있는 장소만 채운다(다른 모드와 함께 쓸 수 없음).",
    )
    parser.add_argument(
        "--refit-time-fit",
        action="store_true",
        help="추가/활성화 대신 time_fit 정정 모드로 실행한다 - 시설형 문화 장소의 time_fit을 "
        "[morning, afternoon]으로 정정하고 slot_bias를 다시 채운다(다른 모드와 함께 쓸 수 없음).",
    )
    parser.add_argument(
        "--raw-candidates",
        type=Path,
        default=None,
        help="--refit-time-fit 전용 - collect_place_candidates.py류 원자료 경로(contentid별 lcls_systm2 포함). "
        "주면 분류 코드를 우선으로 쓰고, 안 주면 이름 키워드만으로 판단한다.",
    )
    parser.add_argument(
        "--remove-inactive",
        action="store_true",
        help="추가/활성화 대신 비활성 장소 제거 모드로 실행한다 - proposal의 mains+alternates에 있는 "
        "id만 카탈로그 places 배열에서 뺀다(대상 중 하나라도 is_active=true면 중단, 다른 모드와 "
        "함께 쓸 수 없음).",
    )
    args = parser.parse_args(argv)
    modes_selected = sum(
        [bool(args.fill_slot_bias), bool(args.activate), bool(args.refit_time_fit), bool(args.remove_inactive)]
    )
    if modes_selected > 1:
        parser.error("--fill-slot-bias, --activate, --refit-time-fit, --remove-inactive는 동시에 하나만 쓸 수 있습니다.")
    return args


def main() -> int:
    args = parse_args()
    if args.fill_slot_bias:
        return run_fill_slot_bias(args)
    if args.activate:
        return run_activate(args)
    if args.refit_time_fit:
        return run_refit_time_fit(args)
    if args.remove_inactive:
        return run_remove_inactive(args)
    return run_add(args)


if __name__ == "__main__":
    raise SystemExit(main())
