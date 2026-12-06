"""도시 설정 (규칙서 §7) - 도시마다 달라지는 값은 전부 여기에만 쓴다.

구역 이름·구 이름·장소 수는 여기에 쓰지 않는다 - 대상 도시의
destinations/<city>.json과 후보 주소에서 계산한다(engine.py 참고).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CityConfig:
    city: str
    ldong_regn_cd: str
    bounds: dict[str, float]
    # 구역 중심 계산에 포함할 최소 기존 장소 수 (§7 - 전 도시 공통 3).
    min_places_for_area_center: int = 3
    # 구역 배정 거리 D(km)를 명시적으로 고정하고 싶을 때만 쓴다. None이면
    # engine.py가 "구역 중심 간 최근접 거리 중앙값 x 0.6, 최소 3km"으로
    # 계산한다(R5).
    area_assignment_distance_km_override: float | None = None
    # 메인 목표 T (R4). 도시 설정에서 덮어쓸 수 있다는 §7 문구 그대로 -
    # 기본은 전 도시 108(ceil(30*3*1.2)).
    main_target_t: int = 108
    # 자연 대표지 묶음(§R5-1)이 "신규 구역"으로 자동 채택되는 데 필요한
    # 최소 후보 수(필수 AND 조건, 2026.12.06 기준 4로 하향) - 도시 설정으로
    # 조정 가능. 이 조건을 만족해도 자연 대표지 포함/상위 점수 후보 3곳
    # 이상 중 하나를 추가로 만족해야 채택된다(engine.decide_nature_cluster_
    # adoption). 예전에는 이 값(기존 8)만 만족해도 단독으로 채택됐는데,
    # 후보 1~3곳짜리 묶음까지 신규 구역으로 채택되는 결과가 나와(서울 재실행
    # 실측) "충분한 후보 수"를 AND의 필수 조건으로 분리했다.
    new_area_cluster_min_candidates: int = 4


# 좌표 범위는 collect_place_candidates.py의 CITY_COLLECTION_CONFIG와 같은 값
# (서울/부산은 그 모듈의 상수를 그대로 참조 - 중복 정의로 값이 갈리는 걸
# 막는다). 제주는 이번 PR에서 수집 스크립트 대상이 아니라서(수집 원자료
# 없음) 기존 destinations/jeju.json의 실측 좌표 범위(위도 33.20~33.56,
# 경도 126.24~126.94)에 여유를 둔 통상적인 제주도 bounding box를 썼다 -
# 실제 수집을 시작하면 다시 확인이 필요하다(보고서에 명시).
CITY_CONFIGS: dict[str, CityConfig] = {
    "seoul": CityConfig(
        city="seoul",
        ldong_regn_cd="11",
        bounds={"lat_min": 37.41, "lat_max": 37.72, "lng_min": 126.76, "lng_max": 127.19},
    ),
    "busan": CityConfig(
        city="busan",
        ldong_regn_cd="26",
        bounds={"lat_min": 34.9, "lat_max": 35.4, "lng_min": 128.7, "lng_max": 129.4},
    ),
    "jeju": CityConfig(
        city="jeju",
        ldong_regn_cd="50",
        bounds={"lat_min": 33.10, "lat_max": 33.60, "lng_min": 126.10, "lng_max": 127.00},
    ),
}


def get_city_config(city: str) -> CityConfig:
    try:
        return CITY_CONFIGS[city]
    except KeyError as exc:
        raise ValueError(f"알 수 없는 도시: {city!r} (CITY_CONFIGS에 설정이 없다)") from exc
