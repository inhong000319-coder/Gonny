"""collect_restaurant_candidates.py의 선정 결과를 어떤 도시든 카탈로그에
"비활성"(is_active=false) 식당으로 반영하는 공통 도구(Gonny 공통 규칙 V3,
2026.12.17).

add_restaurants_from_selection_gyeongju.py와 같은 규칙을 그대로 따른다 -
id "<city>-restaurant-tour-<content_id>", google_rating/google_rating_count는
None, summary는 "{nearest_main_place} 인근, 대표 메뉴는 {firstmenu}",
dry-run 기본/--apply, 멱등(id·content_id 중복 건너뜀), find_dedup_match
기준(300m + 이름 유사도 0.45) 중복 건너뜀(기존 카탈로그 식당 + 같은 배치에서
이미 추가하기로 한 항목 모두 비교 대상), 기존 장소 바이트 보존
(add_busan_expansion_places.splice_new_places_into_text 재사용), 신규
식당은 활성화하지 않음(is_active=False), area는 선정 결과 레코드 자체의
area 필드를 쓴다(nearest_area 계산값은 참고용 불일치 보고에만 사용).

차이점은 딱 하나 - 대상 도시를 고정하지 않고 --city로 받는다. 그 도시
자체 식당(<city>-restaurant-* 접두)이 0곳이면(새 도시의 첫 배치)
기준값(compute_reference_fields/most_common_budget_level)을 노출 중인
다른 모든 도시의 식당(activity_type에 "미식") 전체에서 빌려온다 -
apply_place_expansion.load_fallback_reference_places와 같은 "노출 중인
다른 도시 전체 합" 규칙(하드코딩한 고정 도시 목록이 아니다).

기본은 dry-run(파일을 쓰지 않음), --apply를 줘야 실제로 쓴다. 네트워크
호출 없음.

경주/제주 전용 반영 도구(add_restaurants_from_selection_gyeongju.py/
_jeju.py)는 지우지 않고 파일 머리에 "공통 도구로 대체됨" 안내만 남긴다.

Usage:
    python scripts/add_restaurants_from_selection.py --city gyeongju --help
    python scripts/add_restaurants_from_selection.py --city gyeongju
    python scripts/add_restaurants_from_selection.py --city gyeongju --apply
    python scripts/add_restaurants_from_selection.py --city gyeongju --activate --apply
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.domains.destination_catalog.city_profiles import VISIBLE_CITY_CODES  # noqa: E402
from app.domains.destination_catalog.schemas import PlaceData  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from add_busan_expansion_places import locate_places_array, splice_new_places_into_text  # noqa: E402
from add_tour_api_restaurants_jeju import (  # noqa: E402
    find_dedup_match,
    most_common_value,
    nearest_area,
)
from apply_place_expansion import _iter_top_level_item_spans  # noqa: E402
from collect_place_candidates import load_existing_places  # noqa: E402

DEDUP_DISTANCE_KM = 0.3
DEDUP_NAME_SIMILARITY_THRESHOLD = 0.45


class PreflightError(Exception):
    """하나라도 걸리면 아무것도 쓰지 않고 종료해야 하는 사전 검사 실패."""


def restaurant_id_prefix(city: str) -> str:
    return f"{city}-restaurant-"


def new_id_prefix(city: str) -> str:
    return f"{city}-restaurant-tour-"


def default_input_path(city: str) -> Path:
    return PROJECT_ROOT / "local_only" / "reports" / city / "restaurant_selection.json"


def default_catalog_path(city: str) -> Path:
    return PROJECT_ROOT / "app" / "data" / "destinations" / f"{city}.json"


def load_selection(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    restaurants = data.get("restaurants")
    if not isinstance(restaurants, list):
        raise PreflightError(f"입력 파일에 restaurants 배열이 없습니다: {path}")
    return restaurants


def load_fallback_reference_restaurants(city: str) -> list[dict]:
    """그 도시 자체 식당이 0곳일 때만 쓴다 - 노출 중인 다른 모든 도시의
    식당(activity_type에 "미식") 전체(Gonny 공통 규칙 V3 - 하드코딩한
    고정 도시 목록이 아니라 apply_place_expansion.load_fallback_reference_
    places와 같은 "노출 중인 다른 도시 전체 합" 규칙)."""
    restaurants: list[dict] = []
    for other_city in sorted(VISIBLE_CITY_CODES - {city}):
        places = load_existing_places(other_city)
        restaurants.extend(p for p in places if "미식" in (p.get("activity_type") or []))
    return restaurants


def compute_reference_fields(city: str, places: list[dict]) -> dict:
    """기존 <city>-restaurant-* 중 최빈값/중앙값. 그런 식당이 하나도
    없으면(그 도시의 첫 배치) load_fallback_reference_restaurants(city)로
    대체한다."""
    prefix = restaurant_id_prefix(city)
    restaurants = [p for p in places if p["id"].startswith(prefix)]
    if not restaurants:
        restaurants = load_fallback_reference_restaurants(city)
    return {
        "suitable_for": list(most_common_value([p["suitable_for"] for p in restaurants])),
        "time_fit": list(most_common_value([p["time_fit"] for p in restaurants])),
        "pace": list(most_common_value([p["pace"] for p in restaurants])),
        "mobility": list(most_common_value([p["mobility"] for p in restaurants])),
        "duration_hours": int(statistics.median(p["duration_hours"] for p in restaurants)),
        "priority": int(statistics.median(p["priority"] for p in restaurants)),
    }


def most_common_budget_level(city: str, places: list[dict]) -> str:
    """기존 <city>-restaurant-* 중 budget_level 최빈값 1개. 하나도 없으면
    load_fallback_reference_restaurants(city)로 대체한다."""
    prefix = restaurant_id_prefix(city)
    restaurants = [p for p in places if p["id"].startswith(prefix)]
    if not restaurants:
        restaurants = load_fallback_reference_restaurants(city)
    levels = [p["budget_level"][0] for p in restaurants if p.get("budget_level")]
    return Counter(levels).most_common(1)[0][0]


def build_new_place(city: str, candidate: dict, reference: dict, area: str, budget_level: str) -> dict:
    return {
        "id": f"{new_id_prefix(city)}{candidate['content_id']}",
        "name": candidate["name"],
        "activity_type": ["미식"],
        "budget_level": [budget_level],
        "suitable_for": list(reference["suitable_for"]),
        "time_fit": list(reference["time_fit"]),
        "area": area,
        "duration_hours": reference["duration_hours"],
        "priority": reference["priority"],
        "pace": list(reference["pace"]),
        "mobility": list(reference["mobility"]),
        "summary": f"{candidate['nearest_main_place']} 인근, 대표 메뉴는 {candidate['firstmenu']}",
        "latitude": candidate["latitude"],
        "longitude": candidate["longitude"],
        "content_id": candidate["content_id"],
        "google_rating": None,
        "google_rating_count": None,
        # 요구사항 - 신규 장소·식당을 활성화하지 않는다.
        "is_active": False,
        "mood": [],
        "visual_feature": [],
    }


def resolve_additions(
    city: str, catalog: dict, selection: list[dict]
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Pure(파일 I/O 없음) 결정 로직 - (to_add, already_merged, dedup_skipped,
    area_discrepancies)를 반환한다. area는 선정 결과 레코드 자체의 area
    필드를 쓴다(nearest_area는 보고용 비교에만 쓴다). area가 기존 area
    집합 밖이면(있을 수 없는 상황) PreflightError. find_dedup_match는 기존
    카탈로그 식당뿐 아니라 같은 배치에서 이미 추가하기로 한 항목도 비교
    대상으로 삼는다(입력 순서상 먼저 온 쪽을 남기고 뒤의 것을
    dedup_skipped로 보낸다)."""
    places = catalog["places"]
    existing_ids = {p["id"] for p in places}
    existing_content_ids = {p["content_id"] for p in places if p.get("content_id")}
    prefix = restaurant_id_prefix(city)
    restaurants = [p for p in places if p["id"].startswith(prefix)]
    area_set = {p["area"] for p in places}
    reference = compute_reference_fields(city, places)
    budget_level = most_common_budget_level(city, places)

    to_add: list[dict[str, Any]] = []
    already_merged: list[dict] = []
    dedup_skipped: list[dict] = []
    area_discrepancies: list[dict] = []
    seen_content_ids_in_batch: set[str] = set()

    for candidate in selection:
        content_id = candidate["content_id"]
        new_id = f"{new_id_prefix(city)}{content_id}"
        if new_id in existing_ids or content_id in existing_content_ids:
            already_merged.append({"name": candidate["name"], "id": new_id})
            continue
        if content_id in seen_content_ids_in_batch:
            already_merged.append({"name": candidate["name"], "id": new_id, "reason": "입력 파일 내 중복"})
            continue
        dup = find_dedup_match(
            {"latitude": candidate["latitude"], "longitude": candidate["longitude"], "name": candidate["name"]},
            restaurants + to_add,
        )
        if dup is not None:
            dedup_skipped.append({"name": candidate["name"], "match": dup})
            continue
        area = candidate["area"]
        if area not in area_set:
            raise PreflightError(f"{candidate['name']}: area {area!r}가 기존 area 집합({area_set}) 밖입니다")
        nearest, dist_km = nearest_area(candidate["latitude"], candidate["longitude"], places)
        if nearest != area:
            area_discrepancies.append(
                {
                    "name": candidate["name"],
                    "selection_area": area,
                    "nearest_area": nearest,
                    "distance_km": round(dist_km, 3),
                }
            )
        place = build_new_place(city, candidate, reference, area, budget_level)
        to_add.append(place)
        seen_content_ids_in_batch.add(content_id)
        print(f"  {candidate['name']:24s} -> area={area:15s} (선정 결과 area), id={place['id']}")

    return to_add, already_merged, dedup_skipped, area_discrepancies


def validate_new_places_schema(places: list[dict]) -> list[str]:
    """PlaceData.model_validate로 각 장소를 검증한다 - 전부-아니면-전무."""
    errors: list[str] = []
    for index, raw_place in enumerate(places):
        place_id = raw_place.get("id", f"(id 없음, index={index})")
        try:
            PlaceData.model_validate(raw_place)
        except ValidationError as exc:
            for error in exc.errors():
                field = ".".join(str(part) for part in error["loc"])
                errors.append(f"[{index}] id={place_id!r} field={field}: {error['msg']}")
    return errors


def run_add(args: argparse.Namespace) -> int:
    city = args.city
    input_path = Path(args.input) if args.input else default_input_path(city)
    catalog_path = Path(args.catalog) if getattr(args, "catalog", None) else default_catalog_path(city)

    try:
        selection = load_selection(input_path)
    except PreflightError as error:
        print(f"=== 사전 검사 실패 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)

    print(f"=== {city} 식당 선정 결과 반영 ({'apply' if args.apply else 'dry-run'}) ===")
    print(f"입력: {len(selection)}건")

    try:
        to_add, already_merged, dedup_skipped, area_discrepancies = resolve_additions(city, catalog, selection)
    except PreflightError as error:
        print(f"\n=== 사전 검사 실패 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    schema_errors = validate_new_places_schema(to_add)
    if schema_errors:
        print(f"\n=== 스키마 검증 실패: {len(schema_errors)}건 - 아무것도 쓰지 않습니다 ===")
        for error in schema_errors:
            print(f"  {error}")
        return 1

    print(f"\n추가: {len(to_add)}건 (전부 is_active=false)")
    print(f"이미 반영됨(건너뜀): {len(already_merged)}건")
    print(f"중복으로 건너뜀: {len(dedup_skipped)}건")
    print(f"area별: {dict(Counter(p['area'] for p in to_add))}")
    if area_discrepancies:
        print(f"\n선정 결과 area와 nearest_area 계산값이 다른 경우(참고용, 막지 않음): {len(area_discrepancies)}건")
        for item in area_discrepancies:
            print(
                f"  {item['name']}: 선정 결과={item['selection_area']}, "
                f"nearest_area={item['nearest_area']} (거리 {item['distance_km']}km)"
            )

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    if to_add:
        new_text = splice_new_places_into_text(catalog_text, to_add)
        with catalog_path.open("w", encoding="utf-8", newline="") as f:
            f.write(new_text)
        print(f"\n{catalog_path}에 {len(to_add)}곳을 비활성으로 추가했습니다.")
    else:
        print("\n추가할 장소가 없어 파일을 쓰지 않았습니다.")
    return 0


def activate_restaurants_in_text(text: str, target_ids: set[str]) -> tuple[str, list[str], list[str]]:
    """바이트 보존 방식으로 target_ids에 해당하는 항목의 "is_active": false
    리터럴만 "is_active": true로 바꾼다. target_ids에 없거나 이미 활성인
    항목은 바이트 하나도 건드리지 않는다(멱등).

    Returns (new_text, activated_ids, already_active_ids) - 두 id 리스트는
    입력 순서를 보존한다."""
    open_index, close_index = locate_places_array(text)
    spans = _iter_top_level_item_spans(text, open_index, close_index)

    activated: list[str] = []
    already_active: list[str] = []
    pieces: list[str] = [text[: open_index + 1]]
    cursor = open_index + 1
    for start, end in spans:
        pieces.append(text[cursor:start])
        item_text = text[start : end + 1]
        item_id = json.loads(item_text).get("id")
        if item_id in target_ids:
            if '"is_active": false' in item_text:
                item_text = item_text.replace('"is_active": false', '"is_active": true', 1)
                activated.append(item_id)
            else:
                already_active.append(item_id)
        pieces.append(item_text)
        cursor = end + 1
    pieces.append(text[cursor:close_index])
    new_text = "".join(pieces) + text[close_index:]
    return new_text, activated, already_active


def run_activate_restaurants(args: argparse.Namespace) -> int:
    city = args.city
    catalog_path = Path(args.catalog) if getattr(args, "catalog", None) else default_catalog_path(city)

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)
    prefix = new_id_prefix(city)
    target_ids = {place["id"] for place in catalog["places"] if place["id"].startswith(prefix)}

    print(f"=== {city} 식당 활성화 ({'apply' if args.apply else 'dry-run'}) ===")
    print(f"대상({prefix}* 접두): {len(target_ids)}곳")

    new_text, activated, already_active = activate_restaurants_in_text(catalog_text, target_ids)
    print(f"새로 활성화할 식당: {len(activated)}곳")
    if already_active:
        print(f"이미 활성 상태(건너뜀): {len(already_active)}곳")

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    if not activated:
        print("\n활성화할 식당이 없어 파일을 쓰지 않았습니다.")
        return 0

    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        f.write(new_text)
    print(f"\n{catalog_path}에서 {len(activated)}곳을 활성화했습니다.")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "collect_restaurant_candidates.py의 선정 결과를 카탈로그에 비활성(is_active=false) 식당으로 "
            "추가하는 공통 도구. 기본은 dry-run, --apply를 줘야 실제로 쓴다."
        )
    )
    parser.add_argument("--city", required=True, help="대상 도시")
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="반영할 선정 결과 JSON 경로 (기본: local_only/reports/<city>/restaurant_selection.json)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="실제로 destinations/<city>.json에 쓴다. 기본은 dry-run(결과만 출력, 파일을 쓰지 않음).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="테스트용 - <city>.json 대신 쓸 카탈로그 경로 (기본: app/data/destinations/<city>.json)",
    )
    parser.add_argument(
        "--activate",
        action="store_true",
        help=(
            "추가 대신, 카탈로그에 이미 있는 <city>-restaurant-tour-* 식당 전부를 활성화한다. "
            "--input은 무시된다. 기본은 dry-run, --apply를 줘야 실제로 쓴다."
        ),
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    if args.activate:
        return run_activate_restaurants(args)
    return run_add(args)


if __name__ == "__main__":
    raise SystemExit(main())
