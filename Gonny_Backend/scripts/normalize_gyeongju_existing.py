"""경주 기존 카탈로그(app/data/destinations/gyeongju.json) 정리 스크립트
(Gonny 경주 확장 K2b 요구사항 4, 2026.12.11).

이 스크립트는 지우지 않았지만, 새 도시에는 scripts/normalize_existing_
places.py --city <city> --matches ... --raw ...를 쓴다(Gonny 공통 규칙
V2, 2026.12.16) - area·좌표·content_id 채움 규칙을 그 도구의 (c)(d)로
일반화했다.

경주 13곳(K5a, 2026.12.13 - 좌표 없는 2곳(gyodong-ssambap,
gyeongju-expo-grand-park)을 삭제해 지금은 11곳)의 area 필드를 K2a에서
정한 slug로 바꾸고(시내권→downtown, 불국사권→bulguksa,
보문관광단지·bomun→bomun), scripts/data/gyeongju_existing_matches.json에
content_id가 있는 곳(지금은 11곳 전부)에는 수집 원자료
(local_only/reports/place_candidates_gyeongju_raw.json)의 latitude·
longitude·content_id를 그대로 채운다(이름이 아니라 매핑 파일의 content_id로
원자료를 찾는다 - 이름 매칭으로 좌표를 추정하지 않는다). 매핑이 null인
경우는 area만 바꾸고 좌표·content_id는 넣지 않는다(K5a 삭제 전에는
gyodong-ssambap·gyeongju-expo-grand-park 2곳이 이 경우였다 - 지금은
매핑 파일에서도 함께 지워져 해당 없음).

기본은 --dry-run(파일에 쓰지 않고 보고서만 출력)이고 --apply를 줘야 실제로
쓴다. 두 번 --apply해도(멱등) 두 번째 실행에서는 변경이 없다. area·좌표·
content_id 외의 필드는 건드리지 않고, apply_place_expansion.py --activate와
같은 방식(파일 전체를 읽어 JSON으로 수정한 뒤 같은 줄바꿈 스타일로 다시
json.dump)으로 쓴다 - 이 방식이 원본과 바이트 단위로 같은 결과를 내는지는
실제 파일로 미리 확인했다(수정하지 않는 필드는 전혀 바뀌지 않는다).

Usage:
    python scripts/normalize_gyeongju_existing.py            # dry-run
    python scripts/normalize_gyeongju_existing.py --apply    # 실제로 쓴다
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from design_city_areas import normalize_area_name  # noqa: E402

DEFAULT_CATALOG_PATH = PROJECT_ROOT / "app" / "data" / "destinations" / "gyeongju.json"
DEFAULT_MATCHES_PATH = PROJECT_ROOT / "scripts" / "data" / "gyeongju_existing_matches.json"
DEFAULT_RAW_PATH = PROJECT_ROOT / "local_only" / "reports" / "place_candidates_gyeongju_raw.json"

CITY = "gyeongju"


class NormalizeError(SystemExit):
    """입력이 예상과 달라 멈출 때 쓰는 예외(명확한 한국어 메시지와 함께 종료)."""

    def __init__(self, message: str) -> None:
        super().__init__(f"[normalize_gyeongju_existing] 중단: {message}")


def load_json_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise NormalizeError(f"파일이 없습니다: {path}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_raw_candidates_by_content_id(path: Path) -> dict[str, dict[str, Any]]:
    data = load_json_dict(path)
    candidates = data.get("candidates")
    if not isinstance(candidates, list):
        raise NormalizeError(f"원자료 파일에 'candidates' 배열이 없습니다: {path}")
    by_content_id: dict[str, dict[str, Any]] = {}
    for item in candidates:
        content_id = item.get("contentid")
        if content_id is not None:
            by_content_id[str(content_id)] = item
    return by_content_id


class PlaceUpdate:
    def __init__(self, place_id: str, old_area: str, new_area: str) -> None:
        self.place_id = place_id
        self.old_area = old_area
        self.new_area = new_area
        self.latitude: float | None = None
        self.longitude: float | None = None
        self.content_id: str | None = None
        self.coords_added = False
        self.needs_user_check = False


def build_updates(
    places: list[dict[str, Any]],
    matches: dict[str, Any],
    raw_by_content_id: dict[str, dict[str, Any]],
) -> list[PlaceUpdate]:
    updates: list[PlaceUpdate] = []
    for place in places:
        place_id = place["id"]
        old_area = place["area"]
        new_area = normalize_area_name(old_area, CITY)
        update = PlaceUpdate(place_id, old_area, new_area)

        if place_id not in matches:
            raise NormalizeError(
                f"매핑 파일에 '{place_id}'가 없습니다(scripts/data/gyeongju_existing_matches.json이 "
                "입력으로 준 카탈로그 장소를 전부 다루도록 갱신해야 합니다)."
            )
        match = matches[place_id]
        content_id = match.get("content_id")

        if content_id is None:
            update.needs_user_check = True
            updates.append(update)
            continue

        content_id = str(content_id)
        raw = raw_by_content_id.get(content_id)
        if raw is None:
            raise NormalizeError(
                f"'{place_id}'의 매핑 content_id({content_id})가 원자료 "
                f"({DEFAULT_RAW_PATH.name})의 candidates에 없습니다."
            )
        latitude = raw.get("latitude")
        longitude = raw.get("longitude")
        if latitude is None or longitude is None:
            raise NormalizeError(
                f"'{place_id}'의 원자료 항목(content_id={content_id})에 좌표가 없습니다."
            )
        update.latitude = latitude
        update.longitude = longitude
        update.content_id = content_id
        update.coords_added = True
        updates.append(update)
    return updates


def apply_updates(places: list[dict[str, Any]], updates: list[PlaceUpdate]) -> None:
    by_id = {place["id"]: place for place in places}
    for update in updates:
        place = by_id[update.place_id]
        place["area"] = update.new_area
        if update.coords_added:
            place["latitude"] = update.latitude
            place["longitude"] = update.longitude
            place["content_id"] = update.content_id


def build_report(updates: list[PlaceUpdate], applying: bool) -> str:
    lines = [f"=== 경주 기존 카탈로그 정리 ({'apply' if applying else 'dry-run'}) ==="]
    lines.append(f"대상 장소: {len(updates)}곳\n")

    changed_area = [u for u in updates if u.old_area != u.new_area]
    lines.append(f"area 변경: {len(changed_area)}곳")
    for u in changed_area:
        lines.append(f"  - {u.place_id}: {u.old_area} -> {u.new_area}")

    coords_updates = [u for u in updates if u.coords_added]
    lines.append(f"\n좌표·content_id 채움: {len(coords_updates)}곳")
    for u in coords_updates:
        lines.append(
            f"  - {u.place_id}: content_id={u.content_id}, "
            f"latitude={u.latitude}, longitude={u.longitude}"
        )

    needs_check = [u for u in updates if u.needs_user_check]
    lines.append(f"\n좌표 없음, 사용자 확인 필요: {len(needs_check)}곳")
    for u in needs_check:
        lines.append(f"  - {u.place_id}: area만 {u.old_area} -> {u.new_area}, 좌표·content_id는 비움")

    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG_PATH))
    parser.add_argument("--matches", default=str(DEFAULT_MATCHES_PATH))
    parser.add_argument("--raw", default=str(DEFAULT_RAW_PATH))
    parser.add_argument("--apply", action="store_true", help="실제로 파일에 쓴다(기본은 dry-run)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    catalog_path = Path(args.catalog)
    matches_path = Path(args.matches)
    raw_path = Path(args.raw)

    catalog = load_json_dict(catalog_path)
    matches = load_json_dict(matches_path)
    raw_by_content_id = load_raw_candidates_by_content_id(raw_path)

    places = catalog.get("places", [])
    updates = build_updates(places, matches, raw_by_content_id)

    print(build_report(updates, applying=args.apply))

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    apply_updates(places, updates)

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        original_text = f.read()
    newline_style = "\r\n" if "\r\n" in original_text else "\n"
    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write(newline_style)

    print(f"\n{catalog_path}를 갱신했습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
