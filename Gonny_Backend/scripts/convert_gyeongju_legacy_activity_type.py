"""경주 기존 장소 11곳의 activity_type을 다른 도시와 같은 한글 어휘로 바꾸는
스크립트(Gonny 경주 확장 K9 요구사항 1, 2026.12.15).

이 스크립트는 지우지 않았지만, 새 도시에는 scripts/normalize_existing_
places.py --city <city>를 쓴다(Gonny 공통 규칙 V2, 2026.12.16) - 이
옛 어휘 변환 규칙을 그 도구의 (a)로 일반화했다.

[배경] 경주 기존 11곳(대릉원·첨성대·불국사·국립경주박물관·황리단길·동궁과
월지·월정교·석굴암·보문호 산책길·경주월드·교촌한옥마을)의 activity_type은
옛 영어 코드(`culture`, `relax`, `sightseeing` 등)인 반면, 서울·부산·제주
기존 장소와 경주 신규 장소(K8)는 모두 한글 어휘(`문화·역사`, `휴양·힐링`
등)다. 적합도 모델(fitness_features.build_tags_for_place_and_request)은
`place.activity_type` 원문 문자열을 그대로 피처 태그로 쓰므로, 학습 데이터에
없던 옛 영어 코드는 점수가 낮게 나온다(저장소 밖 임시 하네스로 확인: 동궁과
월지 base_score 42 vs 경주 쌈밥거리 63).

[변환 방법] destination_catalog/schemas.py의 ACTIVITY_TYPE_CODE_MAP(한글→
영어)을 거꾸로 써서 옛 영어 코드를 한글로 바꾼다. 대응이 없는 `sightseeing`
은 뺀다(11곳 전부 sightseeing 외의 값이 하나 이상 있어 빈 리스트가 되는
경우는 없다).

[바이트 보존] apply_place_expansion.py의 활성화(run_activate)나
normalize_gyeongju_existing.py와 달리 json.dump로 파일 전체를 다시
직렬화하지 않는다. add_busan_expansion_places.py의 locate_places_array와
apply_place_expansion.py의 _iter_top_level_item_spans를 재사용해 대상
장소 11곳의 항목 경계만 찾고, 그 안의 "activity_type": [...] 블록만 같은
들여쓰기 스타일로 다시 쓴다. 대상이 아닌 장소·대상 장소의 다른 필드는
바이트 하나도 건드리지 않는다.

기본은 dry-run이고 --apply를 줘야 실제로 쓴다. 두 번 --apply해도(멱등)
두 번째 실행에서는 변경이 없다(이미 바뀐 값과 기대값이 같으면 건너뜀).

Usage:
    python scripts/convert_gyeongju_legacy_activity_type.py            # dry-run
    python scripts/convert_gyeongju_legacy_activity_type.py --apply    # 실제로 쓴다
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from add_busan_expansion_places import locate_places_array  # noqa: E402
from apply_place_expansion import _iter_top_level_item_spans  # noqa: E402

from app.domains.destination_catalog.schemas import ACTIVITY_TYPE_CODE_MAP  # noqa: E402

DEFAULT_CATALOG_PATH = PROJECT_ROOT / "app" / "data" / "destinations" / "gyeongju.json"

REVERSE_ACTIVITY_TYPE_CODE_MAP = {english: korean for korean, english in ACTIVITY_TYPE_CODE_MAP.items()}

# 대상 11곳(이름 기준 - 경주 기존 카탈로그에만 있는, 옛 영어 코드를 쓰는 장소).
TARGET_NAMES = {
    "대릉원",
    "첨성대",
    "불국사",
    "국립경주박물관",
    "황리단길",
    "동궁과 월지",
    "월정교",
    "석굴암",
    "보문호 산책길",
    "경주월드",
    "교촌한옥마을",
}

ACTIVITY_TYPE_FIELD_PATTERN = re.compile(r'([ \t]*)"activity_type":\s*\[(.*?)\]', re.DOTALL)


class ConvertError(SystemExit):
    """입력이 예상과 달라 멈출 때 쓰는 예외(명확한 한국어 메시지와 함께 종료)."""

    def __init__(self, message: str) -> None:
        super().__init__(f"[convert_gyeongju_legacy_activity_type] 중단: {message}")


def convert_activity_type(old_values: list[str]) -> list[str]:
    """옛 영어 코드를 한글 어휘로 바꾼다. sightseeing은 대응이 없어 뺀다."""
    new_values: list[str] = []
    for value in old_values:
        if value == "sightseeing":
            continue
        new_values.append(REVERSE_ACTIVITY_TYPE_CODE_MAP.get(value, value))
    return new_values


class PlaceUpdate:
    def __init__(self, place_id: str, name: str, old_values: list[str], new_values: list[str]) -> None:
        self.place_id = place_id
        self.name = name
        self.old_values = old_values
        self.new_values = new_values

    @property
    def changed(self) -> bool:
        return self.old_values != self.new_values


def build_updates(places: list[dict]) -> list[PlaceUpdate]:
    by_name = {place["name"]: place for place in places if place["name"] in TARGET_NAMES}
    missing = TARGET_NAMES - set(by_name)
    if missing:
        raise ConvertError(f"대상 장소를 카탈로그에서 찾지 못했습니다: {sorted(missing)}")

    updates: list[PlaceUpdate] = []
    for name, place in by_name.items():
        old_values = place["activity_type"]
        new_values = convert_activity_type(old_values)
        if not new_values:
            raise ConvertError(f"'{place['id']}'({name})의 변환 결과가 빈 리스트입니다 - 멈춥니다.")
        updates.append(PlaceUpdate(place["id"], name, old_values, new_values))
    return updates


def render_activity_type_block(indent: str, values: list[str]) -> str:
    item_indent = indent + "  "
    lines = [f'{item_indent}"{value}"' for value in values]
    body = ",\n".join(lines)
    return f'{indent}"activity_type": [\n{body}\n{indent}]'


def apply_updates_to_text(text: str, updates: list[PlaceUpdate]) -> tuple[str, list[str]]:
    """바이트 보존 방식으로 updates의 id에 해당하는 항목의 "activity_type"
    블록만 바꾼다. 대상이 아니거나 이미 기대값과 같은 항목은 바이트 하나도
    건드리지 않는다(멱등)."""
    by_id = {update.place_id: update for update in updates}
    open_index, close_index = locate_places_array(text)
    spans = _iter_top_level_item_spans(text, open_index, close_index)

    changed_ids: list[str] = []
    pieces: list[str] = [text[: open_index + 1]]
    cursor = open_index + 1
    for start, end in spans:
        pieces.append(text[cursor:start])
        item_text = text[start : end + 1]
        item_id = json.loads(item_text).get("id")
        update = by_id.get(item_id)
        if update is not None:
            match = ACTIVITY_TYPE_FIELD_PATTERN.search(item_text)
            if match is None:
                raise ConvertError(f"'{item_id}'에서 activity_type 블록을 찾지 못했습니다.")
            current_values = json.loads("[" + match.group(2) + "]")
            if current_values != update.new_values:
                indent = match.group(1)
                replacement = render_activity_type_block(indent, update.new_values)
                item_text = item_text[: match.start()] + replacement + item_text[match.end() :]
                changed_ids.append(item_id)
        pieces.append(item_text)
        cursor = end + 1
    pieces.append(text[cursor:close_index])
    new_text = "".join(pieces) + text[close_index:]
    return new_text, changed_ids


def build_report(updates: list[PlaceUpdate], applying: bool) -> str:
    lines = [f"=== 경주 기존 장소 activity_type 어휘 전환 ({'apply' if applying else 'dry-run'}) ==="]
    lines.append(f"대상: {len(updates)}곳\n")
    for update in sorted(updates, key=lambda u: u.place_id):
        marker = "변경" if update.changed else "변경 없음(이미 반영됨)"
        lines.append(f"  - {update.place_id} ({update.name}): {update.old_values} -> {update.new_values} [{marker}]")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG_PATH))
    parser.add_argument("--apply", action="store_true", help="실제로 파일에 쓴다(기본은 dry-run)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    catalog_path = Path(args.catalog)

    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)
    places = catalog.get("places", [])

    updates = build_updates(places)
    print(build_report(updates, applying=args.apply))

    if not args.apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    new_text, changed_ids = apply_updates_to_text(catalog_text, updates)
    if not changed_ids:
        print("\n변경할 내용이 없어 파일을 쓰지 않았습니다.")
        return 0

    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        f.write(new_text)
    print(f"\n{catalog_path}에서 {len(changed_ids)}곳의 activity_type을 바꿨습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
