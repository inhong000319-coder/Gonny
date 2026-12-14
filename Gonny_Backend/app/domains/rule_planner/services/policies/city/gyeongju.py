from __future__ import annotations

# 경주 K6(2026.12.14) 요구사항 3: 극단 거리 감점만 정의한다(구역 순서·
# 이웃 보너스 로직은 넣지 않는다 - 다른 4개 훅(preferred_area_order 등)은
# policies/city/__init__.py가 hasattr로 선택적으로 처리하므로 정의하지
# 않아도 "정책 없음"과 같은 기본값으로 동작한다).
#
# 임계값 근거: GYEONGJU_AREA_NEIGHBORS(services/constants.py)의 인접 구역
# 쌍 5개를 area_center_overrides(scripts/place_expansion/city_config.py)
# 좌표로 실제 haversine 계산하면 다음과 같다(2026.12.14 재계산):
#   bomun-north     18.42km  (최대)
#   bulguksa-donghae 13.39km
#   downtown-west    11.17km
#   bomun-bulguksa    7.83km
#   bomun-downtown    5.23km
# K6 프롬프트는 "이웃 구역 중심 간 최대 거리 13.4km"라고 적었으나 이는
# bomun-north 인접 관계를 빠뜨린 값으로, 실제 최대값은 18.42km다(사용자
# 확인, 2026.12.14). 임계값은 이 실제 최대값을 넘는 19.0km로 둔다 -
# 어떤 이웃 구역 쌍도 이 감점을 받지 않도록(부산/제주처럼 "같은 날 일정
# 안에서 비정상적으로 먼 이동"만 잡아내고, 정상적인 구역 간 이동은 건드리지
# 않기 위해).
#
# base/km당 감점은 부산·제주와 동일한 값을 그대로 쓴다(busan.py/jeju.py
# 측정 근거 참고) - 경주 자체로 재측정하지 않은 이유: 신규 장소·식당을
# 활성화하지 않은 이번 범위에서는 극단 거리 조합(north<->donghae,
# west<->bomun/north 등) 자체가 아직 실제 일정에 거의 나타나지 않아(K6
# 사전 비교 84개 시나리오 기준 90분 초과 45건 대부분이 west의 문복산가든
# 1곳에서 비롯됨) 경주 전용 계수를 새로 측정할 표본이 부족하다.
EXTREME_DISTANCE_KM_THRESHOLD = 19.0
EXTREME_DISTANCE_BASE_PENALTY = -30
EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM = -2


def extreme_distance_penalty(distance_km: float) -> int:
    if distance_km <= EXTREME_DISTANCE_KM_THRESHOLD:
        return 0
    overage_km = distance_km - EXTREME_DISTANCE_KM_THRESHOLD
    return EXTREME_DISTANCE_BASE_PENALTY + round(overage_km * EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM)
