"""부산·제주·경주의 극단 거리 감점 임계값(policies/city/<city>.py의
EXTREME_DISTANCE_KM_THRESHOLD, 새 도시라면 CityProfile.extreme_distance_km)을
정할 때 참고할 값을 계산한다(Gonny 공통 규칙 V2, 2026.12.16, 설계안 §4.3).

구역 중심(city_config.area_center_overrides가 있으면 그 값, 없으면
place_expansion.rules.compute_area_centers - engine.run_engine과 같은 규칙)
사이의 AREA_NEIGHBORS_BY_CITY(rule_planner/services/constants.py) 인접 쌍
거리를 전부 계산해 표로 보여주고, 그 중 최댓값에 여유 0.5km를 더해 올림한
값을 "제안 임계값"으로 낸다 - 어떤 정상적인 이웃 구역 간 이동도 이 감점을
받지 않게 하려는 목적이다(gyeongju.py의 19.0km 임계값이 이 규칙으로
정해졌다 - bomun-north 18.42km가 최대였다).

읽기 전용이다 - 아무 파일도 쓰지 않는다. 네트워크 호출 없음.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

sys.stdout.reconfigure(encoding="utf-8")

from place_expansion import engine, rules  # noqa: E402
from place_expansion.city_config import get_city_config  # noqa: E402

from app.domains.rule_planner.services.constants import AREA_NEIGHBORS_BY_CITY  # noqa: E402
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km  # noqa: E402


def compute_area_centers_for_city(city: str) -> dict[str, rules.AreaCenter]:
    city_config = get_city_config(city)
    if city_config.area_center_overrides:
        centers = [
            rules.AreaCenter(area=override.slug, latitude=override.latitude, longitude=override.longitude)
            for override in city_config.area_center_overrides
        ]
    else:
        existing_catalog = engine.load_existing_catalog(city)
        centers = rules.compute_area_centers(existing_catalog["places"], city_config.min_places_for_area_center)
    return {center.area: center for center in centers}


def neighbor_pairs(city: str) -> list[tuple[str, str]]:
    """AREA_NEIGHBORS_BY_CITY[city]는 양방향 인접을 두 번(a->b, b->a) 담고
    있으므로, 같은 쌍을 한 번만 내도록 묶는다."""
    neighbors = AREA_NEIGHBORS_BY_CITY.get(city, {})
    seen: set[frozenset[str]] = set()
    pairs: list[tuple[str, str]] = []
    for area, others in sorted(neighbors.items()):
        for other in sorted(others):
            key = frozenset((area, other))
            if key in seen:
                continue
            seen.add(key)
            pairs.append(tuple(sorted((area, other))))
    return pairs


def run(city: str) -> int:
    centers = compute_area_centers_for_city(city)
    pairs = neighbor_pairs(city)

    print(f"=== {city} 구역 중심 ===")
    for area, center in sorted(centers.items()):
        print(f"  {area}: ({center.latitude}, {center.longitude})")

    if not pairs:
        print(f"\nAREA_NEIGHBORS_BY_CITY에 {city}의 이웃 구역 쌍이 없습니다 - 계산할 것이 없습니다.")
        return 0

    print(f"\n=== {city} 이웃 구역 쌍 거리 ===")
    distances: list[float] = []
    missing_areas: set[str] = set()
    for area_a, area_b in pairs:
        center_a = centers.get(area_a)
        center_b = centers.get(area_b)
        if center_a is None or center_b is None:
            missing_areas |= {area for area in (area_a, area_b) if area not in centers}
            print(f"  {area_a}-{area_b}: 중심 없음(건너뜀)")
            continue
        distance_km = haversine_distance_km(center_a.latitude, center_a.longitude, center_b.latitude, center_b.longitude)
        distances.append(distance_km)
        print(f"  {area_a}-{area_b}: {distance_km:.2f}km")

    if missing_areas:
        min_places = get_city_config(city).min_places_for_area_center
        print(f"\n중심을 못 구한 구역(기존 장소 {min_places}곳 미만, area_center_overrides도 없음): {sorted(missing_areas)}")

    if not distances:
        print("\n중심이 있는 쌍이 하나도 없어 임계값을 제안할 수 없습니다.")
        return 1

    max_distance_km = max(distances)
    suggested_threshold_km = math.ceil(max_distance_km + 0.5)
    print(f"\n최대 거리: {max_distance_km:.2f}km")
    print(f"제안 임계값(ceil(최대 + 0.5)): {suggested_threshold_km}.0km")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--city", required=True, help="area_center_overrides 또는 destinations/<city>.json이 있어야 한다")
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return run(args.city)


if __name__ == "__main__":
    raise SystemExit(main())
