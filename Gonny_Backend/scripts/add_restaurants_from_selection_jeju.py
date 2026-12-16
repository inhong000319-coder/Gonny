"""공통 도구로 대체됨(Gonny 공통 규칙 V3, 2026.12.17) - 새 도시의 식당
선정 결과 반영에는 scripts/add_restaurants_from_selection.py --city
<city>를 쓴다. 이 파일은 삭제하지 않고 과거 제주 작업 기록으로 남겨둔다.
아래는 이 파일 자체의 원래 설명이다.

scripts/data/jeju_restaurant_expansion.json(collect_restaurant_candidates_
jeju.py의 결과물)을 읽어 제주 카탈로그(app/data/destinations/jeju.json)에
"활성"(is_active=true) 식당으로 추가한다(R1 요구사항 2).

레코드 형식은 add_tour_api_restaurants_jeju.py의 build_new_place와 같은
규칙을 따른다(id "jeju-restaurant-tour-<content_id>", activity_type
["미식"], area는 nearest_area로 기존 area 중 하나, suitable_for/time_fit/
pace/mobility/duration_hours/priority는 compute_reference_fields) - 다른
점은: google_rating/google_rating_count는 None(이번엔 평점을 사람이
채우지 않는다), budget_level은 기존 제주 식당 중 최빈값 1개(후보별로
조사된 가격대가 없으므로), summary는 "{fills_gap_place} 인근, 대표
메뉴는 {firstmenu}".

기존 장소 바이트 보존을 위해 add_busan_expansion_places.py의
splice_new_places_into_text를 그대로 재사용한다(json.dump 왕복이 아니라
텍스트 삽입) - add_tour_api_restaurants_jeju.py 자신의 save_catalog(전체
재직렬화)는 바이트를 보존하지 않아 여기서는 쓰지 않는다.

기본은 dry-run(파일을 쓰지 않음), --apply를 줘야 실제로 쓴다. id·
content_id가 이미 카탈로그에 있으면 건너뛰고(멱등), 기존 식당과
find_dedup_match 기준(300m + 이름 유사도 0.45)으로 중복이면 건너뛴다.
네트워크 호출 없음.

Usage:
    python scripts/add_restaurants_from_selection_jeju.py --help
    python scripts/add_restaurants_from_selection_jeju.py
    python scripts/add_restaurants_from_selection_jeju.py --apply
"""
from __future__ import annotations

import argparse
import json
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

from app.domains.destination_catalog.schemas import PlaceData  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from add_busan_expansion_places import splice_new_places_into_text  # noqa: E402
from add_tour_api_restaurants_jeju import (  # noqa: E402
    RESTAURANT_ID_PREFIX,
    compute_reference_fields,
    find_dedup_match,
    nearest_area,
)

CITY = "jeju"
NEW_ID_PREFIX = "jeju-restaurant-tour-"
DEFAULT_INPUT_PATH = PROJECT_ROOT / "scripts" / "data" / "jeju_restaurant_expansion.json"
DEFAULT_CATALOG_PATH = PROJECT_ROOT / "app" / "data" / "destinations" / f"{CITY}.json"


class PreflightError(Exception):
    """하나라도 걸리면 아무것도 쓰지 않고 종료해야 하는 사전 검사 실패."""


def load_selection(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    restaurants = data.get("restaurants")
    if not isinstance(restaurants, list):
        raise PreflightError(f"입력 파일에 restaurants 배열이 없습니다: {path}")
    return restaurants


def most_common_budget_level(places: list[dict]) -> str:
    """기존 제주 식당(jeju-restaurant-* 전부) 중 budget_level 최빈값 1개."""
    restaurants = [p for p in places if p["id"].startswith(RESTAURANT_ID_PREFIX)]
    levels = [p["budget_level"][0] for p in restaurants if p.get("budget_level")]
    return Counter(levels).most_common(1)[0][0]


def build_new_place(candidate: dict, reference: dict, area: str, budget_level: str) -> dict:
    return {
        "id": f"{NEW_ID_PREFIX}{candidate['content_id']}",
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
        "summary": f"{candidate['fills_gap_place']} 인근, 대표 메뉴는 {candidate['firstmenu']}",
        "latitude": candidate["latitude"],
        "longitude": candidate["longitude"],
        "content_id": candidate["content_id"],
        "google_rating": None,
        "google_rating_count": None,
        "is_active": True,
        "mood": [],
        "visual_feature": [],
    }


def resolve_additions(catalog: dict, selection: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """Pure(파일 I/O 없음) 결정 로직 - (to_add, already_merged, dedup_skipped)
    를 반환한다. area가 기존 area 집합 밖이면(있을 수 없는 상황) PreflightError."""
    places = catalog["places"]
    existing_ids = {p["id"] for p in places}
    existing_content_ids = {p["content_id"] for p in places if p.get("content_id")}
    restaurants = [p for p in places if p["id"].startswith(RESTAURANT_ID_PREFIX)]
    area_set = {p["area"] for p in places}
    reference = compute_reference_fields(places)
    budget_level = most_common_budget_level(places)

    to_add: list[dict[str, Any]] = []
    already_merged: list[dict] = []
    dedup_skipped: list[dict] = []
    seen_content_ids_in_batch: set[str] = set()

    for candidate in selection:
        content_id = candidate["content_id"]
        new_id = f"{NEW_ID_PREFIX}{content_id}"
        if new_id in existing_ids or content_id in existing_content_ids:
            already_merged.append({"name": candidate["name"], "id": new_id})
            continue
        if content_id in seen_content_ids_in_batch:
            already_merged.append({"name": candidate["name"], "id": new_id, "reason": "입력 파일 내 중복"})
            continue
        dup = find_dedup_match(
            {"latitude": candidate["latitude"], "longitude": candidate["longitude"], "name": candidate["name"]},
            restaurants,
        )
        if dup is not None:
            dedup_skipped.append({"name": candidate["name"], "match": dup})
            continue
        area, dist_km = nearest_area(candidate["latitude"], candidate["longitude"], places)
        if area not in area_set:
            raise PreflightError(f"{candidate['name']}: area {area!r}가 기존 area 집합({area_set}) 밖입니다")
        place = build_new_place(candidate, reference, area, budget_level)
        to_add.append(place)
        seen_content_ids_in_batch.add(content_id)
        print(f"  {candidate['name']:24s} -> area={area:15s} (nearest existing place {dist_km:.2f}km), id={place['id']}")

    return to_add, already_merged, dedup_skipped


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
    input_path = Path(args.input)
    catalog_path = Path(args.catalog) if getattr(args, "catalog", None) else DEFAULT_CATALOG_PATH

    try:
        selection = load_selection(input_path)
    except PreflightError as error:
        print(f"=== 사전 검사 실패 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)

    print(f"=== {CITY} 식당 선정 결과 반영 ({'apply' if args.apply else 'dry-run'}) ===")
    print(f"입력: {len(selection)}건")

    try:
        to_add, already_merged, dedup_skipped = resolve_additions(catalog, selection)
    except PreflightError as error:
        print(f"\n=== 사전 검사 실패 - 아무것도 쓰지 않습니다 ===\n{error}")
        return 1

    schema_errors = validate_new_places_schema(to_add)
    if schema_errors:
        print(f"\n=== 스키마 검증 실패: {len(schema_errors)}건 - 아무것도 쓰지 않습니다 ===")
        for error in schema_errors:
            print(f"  {error}")
        return 1

    print(f"\n추가: {len(to_add)}건")
    print(f"이미 반영됨(건너뜀): {len(already_merged)}건")
    print(f"중복으로 건너뜀: {len(dedup_skipped)}건")
    print(f"area별: {dict(Counter(p['area'] for p in to_add))}")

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


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "scripts/data/jeju_restaurant_expansion.json의 선정 결과를 제주 카탈로그에 "
            "활성 식당으로 추가한다. 기본은 dry-run, --apply를 줘야 실제로 쓴다."
        )
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT_PATH,
        help=f"반영할 선정 결과 JSON 경로 (기본: {DEFAULT_INPUT_PATH})",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="실제로 destinations/jeju.json에 쓴다. 기본은 dry-run(결과만 출력, 파일을 쓰지 않음).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="테스트용 - jeju.json 대신 쓸 카탈로그 경로 (기본: app/data/destinations/jeju.json)",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return run_add(args)


if __name__ == "__main__":
    raise SystemExit(main())
