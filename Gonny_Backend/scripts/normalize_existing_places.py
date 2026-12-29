"""도시 공통 기존 장소 정리 도구(Gonny 공통 규칙 V2, 2026.12.16, 설계안
§4.2).

경주 전용 3개 스크립트(normalize_gyeongju_existing.py - area·좌표·
content_id, convert_gyeongju_legacy_activity_type.py - 옛 어휘,
refill_gyeongju_slot_bias.py - slot_bias)를 --city로 어떤 도시든 받는
공통 도구 하나로 합친다. 세 스크립트는 지우지 않는다 - 각 파일 머리말에
"이 공통 도구로 대체됐다"는 설명만 남겨 둔다.

[대상] 그 도시 카탈로그에서 "신규 확장으로 들어온 게 아닌" 장소 - id가
"<city>-tour-"나 "<city>-restaurant-tour-"로 시작하지 않는 것. TourAPI
기반 공통 확장 파이프라인(place_expansion.engine.run_engine)을 거쳐
들어온 장소는 들어올 때 이미 공통 규칙(R1~R6, slot_bias 자동 채움 등)을
통과했으므로 다시 검사할 필요가 없다는 전제다.

다섯 가지를 한 번에 점검한다(기본 dry-run - 보고만 하고 쓰지 않는다):
  (a) 옛 어휘: destination_catalog.schemas.ACTIVITY_TYPE_CODE_MAP(한글->
      영어)을 거꾸로 써서 옛 영어 코드를 한글로 바꾼다. 대응이 없는 값은
      빼고 보고한다. 뺀 뒤 결과가 빈 리스트가 되면 그 장소는 바꾸지 않고
      "결정 필요"로 보고한다.
  (b) slot_bias: (a) 반영 후 기준으로 활성·비식당이면서 비어 있는 장소만
      채운다 - 그 도시 자신의 표본(대상 제외)이 있으면 그걸, 없으면
      "노출 중인 도시 전체 - 대상 도시" 표본을 쓴다(refill_gyeongju_
      slot_bias.py와 같은 규칙, 도시 목록은 하드코딩하지 않고
      city_profiles.VISIBLE_CITY_CODES에서 뺀다).
  (c) 구역 이름: scripts.place_expansion.city_config.CITY_CONFIGS[city]의
      area_center_overrides slug 집합이 있으면 그걸, 없으면
      AREA_NEIGHBORS_BY_CITY[city]의 키 집합을 "알려진 구역"으로 보고
      거기 없는 area 값을 보고한다(둘 다 없는 도시는 알려진 구역이 없어
      전부 보고된다). --area-map(json: {"옛 area 값": "새 slug"})을 주면
      그 매핑만 실제로 적용한다.
  (d) 좌표·content_id: 둘 중 하나라도 없으면 보고한다. --matches(json:
      {"place_id": {"content_id": "str 또는 null"}})와 --raw(수집
      원자료)를 같이 주면 normalize_gyeongju_existing.py와 같은 규칙으로
      매핑된 곳만 채운다. null이거나 매핑에 없는 곳은 "삭제 또는 유지
      결정 필요"로만 보고한다.
  (e) 미식 성격: (a)~(d) 반영 후 activity_type에 "미식"과 다른 유형이
      함께 있고 meal_eligible 필드 자체가 없는 곳을 "meal_eligible=false
      검토 대상"으로 보고만 한다(자동으로 고치지 않는다).
  (m) meal_eligible 지정(M1, 2026.12.29): --meal-ineligible id,id,...로
      준 장소의 meal_eligible을 false로 쓴다 - (e) 검토 결과 거리·시장형
      명소로 판단한 곳을 활동 장소로 돌릴 때 쓴다. 카탈로그에 없는 id가
      하나라도 있으면 아무것도 쓰지 않고 멈춘다. (b)·(e)는 이 지정이
      반영된 뷰로 판정하므로, 같은 실행에서 새로 활동 장소가 된 곳의
      slot_bias까지 채워진다.

[바이트 보존] apply_place_expansion.py의 run_fill_slot_bias/
normalize_gyeongju_existing.py와 같은 방식 - 대상 장소의 필드만 메모리에서
바꾸고, 그 외 장소·필드는 손대지 않은 채로 파일 전체를 다시 json.dump
(ensure_ascii=False, indent=2)로 쓴 뒤 원본과 같은 줄바꿈 스타일(\\r\\n/\\n)
로 맞춘다. 새로 생기는 필드(slot_bias·latitude·longitude·content_id가
원래 없던 장소)는 파이썬 dict 삽입 순서 그대로 그 장소의 마지막 필드로
붙는다 - 기존 경주 전용 스크립트들의 필드 위치와 다를 수 있지만, 그 쪽은
바이트를 보존하지 않고 손대지 않은 장소까지 포함해 전체 파일을 다시
쓰므로 유효한 JSON이라는 점과 "바꾸지 않은 장소는 바이트 하나도 바뀌지
않는다"는 점은 그대로 지켜진다.

기본은 dry-run이고 --apply를 줘야 실제로 쓴다. 두 번 --apply해도(멱등)
두 번째 실행에서는 변경이 없다. 네트워크 호출 없음.

Usage:
    python scripts/normalize_existing_places.py --city gyeongju            # dry-run
    python scripts/normalize_existing_places.py --city gyeongju --apply    # 실제로 쓴다
    python scripts/normalize_existing_places.py --city seoul --meal-ineligible myeongdong,hongdae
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

from collect_place_candidates import load_existing_places  # noqa: E402
from place_expansion.city_config import CITY_CONFIGS  # noqa: E402
from place_expansion.slot_bias import (  # noqa: E402
    TIME_SLOTS,
    build_fill_plan,
    compute_reference_stats,
    is_restaurant,
    is_slot_bias_empty,
    resolve_reference_places,
)

from app.domains.destination_catalog.city_profiles import VISIBLE_CITY_CODES  # noqa: E402
from app.domains.destination_catalog.schemas import ACTIVITY_TYPE_CODE_MAP  # noqa: E402
from app.domains.rule_planner.services.constants import AREA_NEIGHBORS_BY_CITY  # noqa: E402

CURRENT_ACTIVITY_TYPES = set(ACTIVITY_TYPE_CODE_MAP.keys())
REVERSE_ACTIVITY_TYPE_CODE_MAP = {english: korean for korean, english in ACTIVITY_TYPE_CODE_MAP.items()}
RESTAURANT_ACTIVITY_TYPE = "미식"


def default_catalog_path(city: str) -> Path:
    return PROJECT_ROOT / "app" / "data" / "destinations" / f"{city}.json"


def is_newly_expanded(place: dict[str, Any], city: str) -> bool:
    place_id = place["id"]
    return place_id.startswith(f"{city}-tour-") or place_id.startswith(f"{city}-restaurant-tour-")


def select_target_places(places: list[dict[str, Any]], city: str) -> list[dict[str, Any]]:
    return [p for p in places if not is_newly_expanded(p, city)]


def load_json_map(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_raw_candidates_by_content_id(path: Path) -> dict[str, dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    candidates = data.get("candidates")
    if not isinstance(candidates, list):
        raise SystemExit(f"[normalize_existing_places] 원자료 파일에 'candidates' 배열이 없습니다: {path}")
    by_content_id: dict[str, dict[str, Any]] = {}
    for item in candidates:
        content_id = item.get("contentid")
        if content_id is not None:
            by_content_id[str(content_id)] = item
    return by_content_id


# --- (a) 옛 어휘 변환 ---------------------------------------------------------


def convert_activity_type(values: list[str]) -> tuple[list[str], list[str]]:
    """(새 activity_type, 뺀 값들) - 대응 없는 값은 빼고 보고한다."""
    new_values: list[str] = []
    dropped: list[str] = []
    for value in values:
        if value in CURRENT_ACTIVITY_TYPES:
            new_values.append(value)
        elif value in REVERSE_ACTIVITY_TYPE_CODE_MAP:
            new_values.append(REVERSE_ACTIVITY_TYPE_CODE_MAP[value])
        else:
            dropped.append(value)
    return new_values, dropped


class VocabularyUpdate:
    def __init__(self, place_id: str, old_values: list[str], new_values: list[str], dropped: list[str]) -> None:
        self.place_id = place_id
        self.old_values = old_values
        self.new_values = new_values
        self.dropped = dropped

    @property
    def needs_decision(self) -> bool:
        return not self.new_values

    @property
    def changed(self) -> bool:
        return not self.needs_decision and self.new_values != self.old_values


def build_vocabulary_updates(target_places: list[dict[str, Any]]) -> list[VocabularyUpdate]:
    updates: list[VocabularyUpdate] = []
    for place in target_places:
        old_values = place.get("activity_type") or []
        new_values, dropped = convert_activity_type(old_values)
        if not dropped and new_values == old_values:
            continue
        updates.append(VocabularyUpdate(place["id"], old_values, new_values, dropped))
    return updates


def build_effective_view(
    places: list[dict[str, Any]], vocabulary_by_id: dict[str, VocabularyUpdate]
) -> list[dict[str, Any]]:
    """(b)(e) 판정에 쓸, (a) 변환이 (가상으로) 반영된 뷰 - 원본 places는
    건드리지 않는다(dry-run에서도 안전하게 미리보기 판정을 할 수 있도록)."""
    view: list[dict[str, Any]] = []
    for place in places:
        update = vocabulary_by_id.get(place.get("id"))
        if update is not None and update.changed:
            view.append({**place, "activity_type": update.new_values})
        else:
            view.append(place)
    return view


# --- (m) meal_eligible 지정 ----------------------------------------------------


def parse_id_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def apply_meal_ineligible_view(places: list[dict[str, Any]], place_ids: set[str]) -> list[dict[str, Any]]:
    """(b)(e) 판정용 뷰에 meal_eligible=false를 (가상으로) 반영한다 -
    build_effective_view와 같이 원본 dict는 건드리지 않는다."""
    if not place_ids:
        return places
    return [{**p, "meal_eligible": False} if p.get("id") in place_ids else p for p in places]


# --- (b) slot_bias 채우기 -----------------------------------------------------


def load_fallback_reference_places(target_city: str) -> list[dict[str, Any]]:
    places: list[dict[str, Any]] = []
    for other_city in sorted(VISIBLE_CITY_CODES - {target_city}):
        places.extend(load_existing_places(other_city))
    return places


# --- (c) 구역 이름 -------------------------------------------------------------


def known_areas_for_city(city: str) -> set[str]:
    city_config = CITY_CONFIGS.get(city)
    if city_config is not None and city_config.area_center_overrides:
        return {override.slug for override in city_config.area_center_overrides}
    return set(AREA_NEIGHBORS_BY_CITY.get(city, {}).keys())


class AreaUpdate:
    def __init__(self, place_id: str, old_value: str | None, mapped_value: str | None) -> None:
        self.place_id = place_id
        self.old_value = old_value
        self.mapped_value = mapped_value  # None이면 매핑 없음(보고만)


def build_area_updates(
    target_places: list[dict[str, Any]], known_areas: set[str], area_map: dict[str, str]
) -> list[AreaUpdate]:
    updates: list[AreaUpdate] = []
    for place in target_places:
        area_value = place.get("area")
        if area_value in known_areas:
            continue
        mapped_value = area_map.get(area_value) if area_value is not None else None
        updates.append(AreaUpdate(place["id"], area_value, mapped_value))
    return updates


# --- (d) 좌표·content_id -------------------------------------------------------


class CoordinateUpdate:
    def __init__(self, place_id: str, latitude: float, longitude: float, content_id: str) -> None:
        self.place_id = place_id
        self.latitude = latitude
        self.longitude = longitude
        self.content_id = content_id


def build_coordinate_updates(
    target_places: list[dict[str, Any]],
    matches: dict[str, Any] | None,
    raw_by_content_id: dict[str, dict[str, Any]] | None,
) -> tuple[list[CoordinateUpdate], list[str]]:
    """반환: (채울 수 있는 것들, 좌표나 content_id가 없는 전체 id 목록 -
    채울 수 있든 없든 보고 대상 전부)."""
    missing_ids = [
        p["id"]
        for p in target_places
        if p.get("latitude") is None or p.get("longitude") is None or p.get("content_id") is None
    ]
    updates: list[CoordinateUpdate] = []
    if matches is None or raw_by_content_id is None:
        return updates, missing_ids

    for place_id in missing_ids:
        match = matches.get(place_id)
        if not match:
            continue
        content_id = match.get("content_id") if isinstance(match, dict) else match
        if content_id is None:
            continue
        content_id = str(content_id)
        raw = raw_by_content_id.get(content_id)
        if raw is None:
            continue
        latitude = raw.get("latitude")
        longitude = raw.get("longitude")
        if latitude is None or longitude is None:
            continue
        updates.append(CoordinateUpdate(place_id, latitude, longitude, content_id))
    return updates, missing_ids


# --- (e) 미식 성격(보고만) -----------------------------------------------------


def build_meal_review_candidates(effective_target_places: list[dict[str, Any]]) -> list[str]:
    candidates: list[str] = []
    for place in effective_target_places:
        types = place.get("activity_type") or []
        if RESTAURANT_ACTIVITY_TYPE in types and len(types) > 1 and place.get("meal_eligible") is None:
            candidates.append(place["id"])
    return candidates


# --- 메인 파이프라인 -----------------------------------------------------------


def run(
    city: str,
    *,
    apply: bool,
    catalog_path: Path,
    area_map_path: Path | None = None,
    matches_path: Path | None = None,
    raw_path: Path | None = None,
    meal_ineligible_ids: list[str] | None = None,
) -> int:
    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)
    places = catalog.get("places", [])
    by_id = {p["id"]: p for p in places}
    target_places = select_target_places(places, city)

    meal_ineligible_ids = meal_ineligible_ids or []
    unknown_meal_ids = [pid for pid in meal_ineligible_ids if pid not in by_id]
    if unknown_meal_ids:
        print(f"[normalize_existing_places] --meal-ineligible에 카탈로그에 없는 id가 있어 아무것도 쓰지 않습니다: {unknown_meal_ids}")
        return 1
    meal_ineligible_set = set(meal_ineligible_ids)
    to_mark_meal_ineligible = [pid for pid in meal_ineligible_ids if by_id[pid].get("meal_eligible") is not False]

    lines = [f"=== {city} 기존 장소 정리 ({'apply' if apply else 'dry-run'}) ==="]
    lines.append(f"대상(신규 확장 제외): {len(target_places)}곳 / 전체 {len(places)}곳")

    # (a)
    vocabulary_updates = build_vocabulary_updates(target_places)
    vocabulary_by_id = {u.place_id: u for u in vocabulary_updates}
    to_convert = [u for u in vocabulary_updates if u.changed]
    needs_decision_vocab = [u for u in vocabulary_updates if u.needs_decision]

    lines.append(f"\n(a) 옛 어휘 변환: {len(to_convert)}곳")
    for u in to_convert:
        suffix = f" (뺌: {u.dropped})" if u.dropped else ""
        lines.append(f"  - {u.place_id}: {u.old_values} -> {u.new_values}{suffix}")
    if needs_decision_vocab:
        lines.append(
            f"  결정 필요(변환 결과가 비어 바꾸지 않음): {len(needs_decision_vocab)}곳 - "
            f"{[u.place_id for u in needs_decision_vocab]}"
        )

    if meal_ineligible_ids:
        lines.append(
            f"\n(m) meal_eligible=false 지정: {len(to_mark_meal_ineligible)}곳 바꿈"
            f"(이미 false {len(meal_ineligible_ids) - len(to_mark_meal_ineligible)}곳)"
        )
        for pid in to_mark_meal_ineligible:
            lines.append(f"  - {pid}: meal_eligible {by_id[pid].get('meal_eligible')} -> False")

    effective_own_places = apply_meal_ineligible_view(
        build_effective_view(places, vocabulary_by_id), meal_ineligible_set
    )
    effective_target_places = apply_meal_ineligible_view(
        build_effective_view(target_places, vocabulary_by_id), meal_ineligible_set
    )

    # (b)
    fill_candidates = [p for p in effective_target_places if not is_restaurant(p) and is_slot_bias_empty(p)]
    fill_target_ids = {p["id"] for p in fill_candidates}
    fallback_places = load_fallback_reference_places(city)
    reference_places, basis = resolve_reference_places(effective_own_places, fallback_places, fill_target_ids)
    slot_bias_plan = build_fill_plan(reference_places=reference_places, target_places=fill_candidates)
    slot_bias_plan_by_id = {item["id"]: item["new_slot_bias"] for item in slot_bias_plan}
    no_sample_ids = [p["id"] for p in fill_candidates if p["id"] not in slot_bias_plan_by_id]
    stats = compute_reference_stats(reference_places)

    lines.append(f"\n(b) slot_bias 채우기 - 기준 모집단: {basis}")
    for slot in TIME_SLOTS:
        s = stats[slot]
        lines.append(f"  {slot}: has={s['has_fill']}(n={s['has_n']})  not_has={s['not_has_fill']}(n={s['not_has_n']})")
    lines.append(f"  채울 대상(활성·비식당·비어 있음): {len(fill_candidates)}곳, 채워짐: {len(slot_bias_plan)}곳")
    for place_id, new_bias in slot_bias_plan_by_id.items():
        lines.append(f"  - {place_id}: {new_bias}")
    if no_sample_ids:
        lines.append(f"  표본 0이라 비워둠: {len(no_sample_ids)}곳 - {no_sample_ids[:10]}")

    # (c)
    known_areas = known_areas_for_city(city)
    area_map = load_json_map(area_map_path)
    area_updates = build_area_updates(target_places, known_areas, area_map)
    applied_area_updates = [u for u in area_updates if u.mapped_value is not None]

    lines.append(f"\n(c) 구역 이름 - 알려진 구역: {sorted(known_areas) if known_areas else '없음'}")
    lines.append(f"  알려진 구역에 없는 area 값: {len(area_updates)}곳")
    for u in area_updates:
        marker = f" -> {u.mapped_value}(적용됨)" if u.mapped_value else "(매핑 없음, 보고만)"
        lines.append(f"  - {u.place_id}: area={u.old_value}{marker}")

    # (d)
    matches = load_json_map(matches_path) if matches_path else None
    raw_by_content_id = load_raw_candidates_by_content_id(raw_path) if raw_path else None
    coordinate_updates, missing_coord_or_content_ids = build_coordinate_updates(
        target_places, matches, raw_by_content_id
    )
    filled_ids = {u.place_id for u in coordinate_updates}
    unresolved_ids = [pid for pid in missing_coord_or_content_ids if pid not in filled_ids]

    lines.append(f"\n(d) 좌표·content_id 없음: {len(missing_coord_or_content_ids)}곳")
    if coordinate_updates:
        lines.append(f"  채워짐: {len(coordinate_updates)}곳")
        for u in coordinate_updates:
            lines.append(f"  - {u.place_id}: content_id={u.content_id}, latitude={u.latitude}, longitude={u.longitude}")
    if unresolved_ids:
        lines.append(f"  삭제 또는 유지 결정 필요: {len(unresolved_ids)}곳 - {unresolved_ids[:10]}")

    # (e)
    meal_review_candidates = build_meal_review_candidates(effective_target_places)
    lines.append(f"\n(e) meal_eligible=false 검토 대상: {len(meal_review_candidates)}곳 - {meal_review_candidates}")

    print("\n".join(lines))

    if not apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    changed_ids: set[str] = set()
    for u in to_convert:
        by_id[u.place_id]["activity_type"] = u.new_values
        changed_ids.add(u.place_id)
    for pid in to_mark_meal_ineligible:
        by_id[pid]["meal_eligible"] = False
        changed_ids.add(pid)
    for place_id, new_bias in slot_bias_plan_by_id.items():
        by_id[place_id]["slot_bias"] = new_bias
        changed_ids.add(place_id)
    for u in applied_area_updates:
        by_id[u.place_id]["area"] = u.mapped_value
        changed_ids.add(u.place_id)
    for u in coordinate_updates:
        place = by_id[u.place_id]
        place["latitude"] = u.latitude
        place["longitude"] = u.longitude
        place["content_id"] = u.content_id
        changed_ids.add(u.place_id)

    if not changed_ids:
        print("\n변경할 내용이 없어 파일을 쓰지 않았습니다.")
        return 0

    newline_style = "\r\n" if "\r\n" in catalog_text else "\n"
    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write(newline_style)
    print(f"\n{catalog_path}에서 {len(changed_ids)}곳을 바꿨습니다.")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--city", required=True)
    parser.add_argument("--catalog", type=Path, default=None, help="기본: app/data/destinations/<city>.json")
    parser.add_argument("--apply", action="store_true", help="실제로 파일에 쓴다(기본은 dry-run)")
    parser.add_argument("--area-map", type=Path, default=None, help='{"옛 area 값": "새 slug"} JSON 파일')
    parser.add_argument("--matches", type=Path, default=None, help='{"place_id": {"content_id": "str 또는 null"}} JSON 파일')
    parser.add_argument("--raw", type=Path, default=None, help="collect_place_candidates.py 원자료 JSON(--matches와 함께)")
    parser.add_argument(
        "--meal-ineligible",
        default=None,
        help="meal_eligible=false로 쓸 장소 id(쉼표로 구분) - 없는 id가 있으면 쓰지 않고 멈춘다",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    catalog_path = args.catalog or default_catalog_path(args.city)
    return run(
        args.city,
        apply=args.apply,
        catalog_path=catalog_path,
        area_map_path=args.area_map,
        matches_path=args.matches,
        raw_path=args.raw,
        meal_ineligible_ids=parse_id_list(args.meal_ineligible),
    )


if __name__ == "__main__":
    raise SystemExit(main())
