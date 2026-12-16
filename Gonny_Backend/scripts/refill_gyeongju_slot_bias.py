"""경주 K6(2026.12.14) 요구사항 1: 경주 비식당 장소 218곳(기존 11+신규
207)의 slot_bias를 공통 규칙(scripts/place_expansion/slot_bias.py)으로
다시 채운다.

이 스크립트는 지우지 않았지만, 새 도시에는 scripts/normalize_existing_
places.py --city <city>를 쓴다(Gonny 공통 규칙 V2, 2026.12.16) - 기준
모집단 규칙(자기 표본 우선, 없으면 노출 중인 다른 도시 전체)을 그
도구의 (b)로 일반화하면서 도시 목록을 하드코딩하지 않게 했다.

배경: K4a 적용 당시 기준 모집단(경주 자신의 활성·비식당·slot_bias 있는
장소)이 딱 1곳(gyeongju-expo-grand-park, slot_bias={"afternoon":8,
"evening":9,"morning":-4})이었는데, 그 장소가 K5a에서 좌표 없음을 이유로
카탈로그에서 완전히 삭제됐다 - 지금 같은 방식(경주 자신의 카탈로그만
기준 모집단으로)으로 기존 11곳을 채우려 하면 표본이 0이라
build_fill_plan이 빈 계획을 돌려준다(직접 실행으로 확인).

사용자 결정(2026.12.14): 경주 자체 기준 모집단이 비어 있을 때는 서울·
부산·제주 카탈로그의 활성·비식당·slot_bias 있는 장소 전체를 기준
모집단으로 쓴다(resolve_reference_places). 기존 신규 207곳도 지금은
무효가 된(삭제된 1곳짜리 표본) 기준으로 채워진 값이므로, 기존 11곳과
같은 기준을 쓰도록 경주 비식당 218곳 전부의 slot_bias를 비우고 같은
(새) 기준으로 다시 채운다.

slot_bias 외 필드는 절대 바꾸지 않는다(diff로 확인). 서울·부산·제주
카탈로그는 읽기만 하고 쓰지 않는다. 기본은 dry-run, --apply로만 쓴다.
네트워크 호출 없음.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from collect_place_candidates import load_existing_places  # noqa: E402
from place_expansion.slot_bias import (  # noqa: E402
    TIME_SLOTS,
    build_fill_plan,
    compute_reference_stats,
    is_active_non_restaurant,
    is_restaurant,
)

CITY = "gyeongju"
DEFAULT_CATALOG_PATH = PROJECT_ROOT / "app" / "data" / "destinations" / f"{CITY}.json"
# 경주 자체 기준 모집단이 비어 있을 때 대신 쓰는 도시들(사용자 결정,
# 2026.12.14 - K6 요구사항 1).
FALLBACK_REFERENCE_CITIES = ("seoul", "busan", "jeju")


def load_fallback_reference_places() -> list[dict]:
    places: list[dict] = []
    for city in FALLBACK_REFERENCE_CITIES:
        places.extend(load_existing_places(city))
    return places


def resolve_reference_places(
    own_places: list[dict], fallback_places: list[dict], target_ids: set[str]
) -> tuple[list[dict], str]:
    """own_places(경주 자신) 중 이번에 채울 대상(target_ids)을 "제외한"
    나머지에 활성·비식당·slot_bias 있는 표본이 하나라도 있으면 그걸 쓰고
    (own_city), 없으면 fallback_places(서울+부산+제주 합)를 쓴다
    (fallback_combined).

    target_ids를 제외하는 이유: 대상을 포함해서 판정하면, 이 스크립트를
    한 번 돌려 대상에 값을 채운 뒤 다시 돌렸을 때 "방금 채운 값"이 own
    sample로 잡혀 기준 모집단이 own_city로 바뀌어 버린다(멱등성 깨짐).
    경주는 비식당 장소 전부가 target이므로, 이 제외를 적용하면 결과가
    항상 fallback_combined로 안정적으로 수렴한다.
    """
    non_target_places = [p for p in own_places if p.get("id") not in target_ids]
    has_own_sample = any(is_active_non_restaurant(p) and p.get("slot_bias") for p in non_target_places)
    if has_own_sample:
        return own_places, "own_city"
    return fallback_places, "fallback_combined"


def select_non_restaurant_places(places: list[dict]) -> list[dict]:
    return [p for p in places if not is_restaurant(p)]


def summarize_by_time_fit(places: list[dict]) -> dict[str, dict | None]:
    """time_fit 조합(정렬된 튜플)별로 slot_bias 값 분포(가장 흔한 값과
    개수)를 집계한다 - before/after 비교 보고용."""
    groups: dict[tuple[str, ...], list[tuple]] = {}
    for place in places:
        key = tuple(sorted(place.get("time_fit") or []))
        bias_key = tuple(sorted((place.get("slot_bias") or {}).items()))
        groups.setdefault(key, []).append(bias_key)
    summary: dict[str, dict] = {}
    for key, bias_keys in sorted(groups.items()):
        counts = Counter(bias_keys)
        most_common_bias, most_common_count = counts.most_common(1)[0]
        summary[",".join(key) or "(없음)"] = {
            "count": len(bias_keys),
            "most_common_slot_bias": dict(most_common_bias),
            "most_common_count": most_common_count,
            "distinct_slot_bias_values": len(counts),
        }
    return summary


def run(*, apply: bool, catalog_path: Path = DEFAULT_CATALOG_PATH) -> int:
    with catalog_path.open("r", encoding="utf-8", newline="") as f:
        catalog_text = f.read()
    catalog = json.loads(catalog_text)
    places = catalog["places"]

    targets = select_non_restaurant_places(places)
    target_ids = {p["id"] for p in targets}
    before_summary = summarize_by_time_fit(targets)

    fallback_places = load_fallback_reference_places()
    reference_places, basis = resolve_reference_places(places, fallback_places, target_ids)

    for place in targets:
        place["slot_bias"] = {}

    plan = build_fill_plan(reference_places=reference_places, target_places=targets)
    plan_by_id = {item["id"]: item["new_slot_bias"] for item in plan}
    stats = compute_reference_stats(reference_places)

    print(f"=== {CITY} slot_bias 다시 채우기 ({'apply' if apply else 'dry-run'}) ===")
    print(f"기준 모집단: {basis}")
    print("슬롯별 채움값(기준 모집단 평균, 표본 수):")
    for slot in TIME_SLOTS:
        s = stats[slot]
        print(f"  {slot}: has={s['has_fill']}(n={s['has_n']})  not_has={s['not_has_fill']}(n={s['not_has_n']})")

    print(f"\n대상(비식당): {len(targets)}곳")
    no_sample = [p["id"] for p in targets if p["id"] not in plan_by_id]
    print(f"채워짐: {len(plan)}곳")
    if no_sample:
        print(f"표본 0이라 비어 있는 채로 남음: {len(no_sample)}곳 - {no_sample[:10]}")

    for place in targets:
        place["slot_bias"] = plan_by_id.get(place["id"], {})

    after_summary = summarize_by_time_fit(targets)
    print("\ntime_fit 조합별 slot_bias 분포 (전 -> 후):")
    for key in sorted(set(before_summary) | set(after_summary)):
        before = before_summary.get(key)
        after = after_summary.get(key)
        print(f"  [{key}] n={after['count'] if after else before['count']}")
        print(f"    전: {before}")
        print(f"    후: {after}")

    if not apply:
        print("\n(dry-run) 실제로 쓰려면 --apply를 추가하세요.")
        return 0

    # json.dumps는 줄바꿈을 항상 "\n"으로만 쓴다 - 원본이 CRLF면(실제 경주
    # 카탈로그가 그렇다) 전체 줄바꿈을 "\r\n"으로 바꿔 써서 내용과 무관한
    # 줄바꿈 전체 변경 diff가 섞이지 않게 한다(apply_place_expansion.py의
    # run_fill_slot_bias/run_refit_time_fit에는 이 변환이 없어 CRLF
    # 카탈로그에 --apply하면 같은 문제가 생길 수 있다 - 이번 범위 밖의
    # 기존 한계라 그쪽은 고치지 않는다).
    new_text = json.dumps(catalog, ensure_ascii=False, indent=2) + "\n"
    if "\r\n" in catalog_text:
        new_text = new_text.replace("\n", "\r\n")
    with catalog_path.open("w", encoding="utf-8", newline="") as f:
        f.write(new_text)
    print(f"\n{catalog_path}에 썼습니다.")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "경주 비식당 장소 218곳의 slot_bias를 비우고, 경주 자체 기준 모집단이 "
            "비어 있으면 서울·부산·제주 합계를 기준으로 다시 채운다. 기본은 dry-run, "
            "--apply를 줘야 실제로 쓴다."
        )
    )
    parser.add_argument("--apply", action="store_true", help="실제로 destinations/gyeongju.json에 쓴다.")
    parser.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG_PATH,
        help=f"테스트용 - gyeongju.json 대신 쓸 카탈로그 경로 (기본: {DEFAULT_CATALOG_PATH})",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return run(apply=args.apply, catalog_path=args.catalog)


if __name__ == "__main__":
    raise SystemExit(main())
