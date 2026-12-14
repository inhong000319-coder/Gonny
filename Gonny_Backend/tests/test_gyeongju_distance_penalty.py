from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.schemas import PlaceData
from app.domains.rule_planner.schemas import NormalizedRuleRequest
from app.domains.rule_planner.services.policies.city import (
    evening_food_bonus,
    extreme_distance_penalty,
    neighbor_area_bonus,
    preferred_area_match_bonus,
    preferred_area_order,
    same_area_continuity_bonus,
)
from app.domains.rule_planner.services.policies.city.gyeongju import (
    EXTREME_DISTANCE_BASE_PENALTY,
    EXTREME_DISTANCE_KM_THRESHOLD,
    EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM,
)
from app.domains.rule_planner.services.policies.city.gyeongju import extreme_distance_penalty as gyeongju_penalty
from app.domains.rule_planner.services.slot_scoring import slot_score
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km


def build_place(**overrides) -> PlaceData:
    data = {
        "id": "sample-place",
        "name": "Sample Place",
        "activity_type": ["문화·역사"],
        "budget_level": ["low", "medium", "high"],
        "suitable_for": ["solo", "couple", "friend", "family"],
        "time_fit": ["morning", "afternoon", "evening"],
        "area": "bomun",
        "duration_hours": 1,
        "priority": 7,
        "pace": ["easy", "tight"],
        "mobility": ["walkable"],
        "summary": "sample",
        "latitude": 35.8405,
        "longitude": 129.2761,
    }
    data.update(overrides)
    return PlaceData.model_validate(data)


def build_request(**overrides) -> NormalizedRuleRequest:
    data = {
        "continent": "asia",
        "country": "korea",
        "city": "gyeongju",
        "travelers": 2,
        "nights": 2,
        "days": 3,
        "budget_band": "medium",
        "concepts": ["sightseeing"],
        "style": "easy",
        "companion_type": "friend",
    }
    data.update(overrides)
    return NormalizedRuleRequest.model_validate(data)


# --- 상수 경계값 ---------------------------------------------------------------


def test_extreme_distance_penalty_is_zero_at_exact_threshold() -> None:
    assert gyeongju_penalty(EXTREME_DISTANCE_KM_THRESHOLD) == 0


def test_extreme_distance_penalty_is_zero_just_under_threshold() -> None:
    assert gyeongju_penalty(EXTREME_DISTANCE_KM_THRESHOLD - 0.01) == 0


def test_extreme_distance_penalty_applies_base_penalty_just_over_threshold() -> None:
    assert gyeongju_penalty(EXTREME_DISTANCE_KM_THRESHOLD + 0.01) == EXTREME_DISTANCE_BASE_PENALTY


def test_extreme_distance_penalty_scales_linearly_with_overage() -> None:
    distance = EXTREME_DISTANCE_KM_THRESHOLD + 10
    expected = EXTREME_DISTANCE_BASE_PENALTY + round(10 * EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM)
    assert gyeongju_penalty(distance) == expected


def test_extreme_distance_penalty_never_positive() -> None:
    for distance in [0, 5, 18.9, 19, 19.1, 50, 100, 500]:
        assert gyeongju_penalty(distance) <= 0


def test_extreme_distance_penalty_does_not_fire_on_any_real_neighbor_area_pair() -> None:
    # 실제 이웃 구역 중심 간 거리 중 가장 먼 bomun-north(18.42km, 2026.12.14
    # 재계산, gyeongju.py 주석 참고)도 임계(19km) 아래라 감점이 없어야 한다 -
    # "정상적인 구역 간 이동은 건드리지 않는다"는 임계값 선정 의도의 핵심 검증.
    assert gyeongju_penalty(18.42) == 0
    assert gyeongju_penalty(19) == 0
    assert gyeongju_penalty(19.1) < 0


# --- 디스패처(policies/city/__init__.py) ------------------------------------


def test_dispatcher_returns_zero_when_other_place_is_none() -> None:
    request = build_request(city="gyeongju")
    place = build_place()
    assert extreme_distance_penalty(request, None, place) == 0


def test_dispatcher_returns_zero_when_coordinates_missing() -> None:
    request = build_request(city="gyeongju")
    far_other = build_place(id="far", latitude=None, longitude=None)
    place = build_place()
    assert extreme_distance_penalty(request, far_other, place) == 0


def test_dispatcher_applies_gyeongju_penalty_for_a_real_extreme_distance() -> None:
    request = build_request(city="gyeongju")
    # bomun 인근 vs 서쪽(문복산가든 인근) - 임계(19km)를 넘는 실제 거리.
    bomun_ish = build_place(id="bomun-ish", area="bomun", latitude=35.8405, longitude=129.2761)
    west_ish = build_place(id="west-ish", area="west", latitude=35.9, longitude=129.05)
    distance = haversine_distance_km(35.8405, 129.2761, 35.9, 129.05)
    assert distance > EXTREME_DISTANCE_KM_THRESHOLD

    penalty = extreme_distance_penalty(request, bomun_ish, west_ish)
    assert penalty == gyeongju_penalty(distance)
    assert penalty < 0


# --- 서울·부산·제주는 영향받지 않는다 -----------------------------------------


def test_dispatcher_is_zero_for_seoul_regardless_of_distance() -> None:
    far_other = build_place(id="far", latitude=35.8405, longitude=129.2761)
    place = build_place(id="near", latitude=35.9, longitude=129.05)
    request = build_request(city="seoul")
    assert extreme_distance_penalty(request, far_other, place) == 0


def test_busan_and_jeju_penalty_values_unchanged_by_this_gyeongju_addition() -> None:
    from app.domains.rule_planner.services.policies.city.busan import (
        EXTREME_DISTANCE_BASE_PENALTY as BUSAN_BASE,
    )
    from app.domains.rule_planner.services.policies.city.busan import (
        EXTREME_DISTANCE_KM_THRESHOLD as BUSAN_THRESHOLD,
    )
    from app.domains.rule_planner.services.policies.city.jeju import (
        EXTREME_DISTANCE_KM_THRESHOLD as JEJU_THRESHOLD,
    )

    assert BUSAN_THRESHOLD == 12.0
    assert BUSAN_BASE == -30
    assert JEJU_THRESHOLD == 15.0


# --- 등록만으로 다른 5개 훅의 경주 동작이 "정책 없음"과 같은지 -----------------
# (2026.12.14 K6: extreme_distance_penalty만 정의한 모듈을 CITY_POLICIES에
# 등록하면서, hasattr 선택적 방식으로 바뀌지 않았다면 AttributeError로
# 크래시했을 5개 훅 - policies/city/__init__.py 참고)


def test_gyeongju_preferred_area_order_falls_back_to_score_ranking() -> None:
    request = build_request(city="gyeongju")
    area_scores = {"bomun": 3, "downtown": 7, "west": 1}
    no_policy_request = build_request(city="tokyo")
    assert preferred_area_order(request, area_scores) == preferred_area_order(no_policy_request, area_scores)


def test_gyeongju_preferred_area_match_bonus_falls_back_to_shared_default() -> None:
    request = build_request(city="gyeongju")
    assert preferred_area_match_bonus(request, "bomun", "bomun") == 9


def test_gyeongju_same_area_continuity_bonus_falls_back_to_shared_default() -> None:
    request = build_request(city="gyeongju")
    assert same_area_continuity_bonus(request, "bomun", "bomun") == 10


def test_gyeongju_neighbor_area_bonus_falls_back_to_zero() -> None:
    request = build_request(city="gyeongju")
    assert neighbor_area_bonus(request, "bomun", "downtown") == 0


def test_gyeongju_evening_food_bonus_falls_back_to_zero() -> None:
    request = build_request(city="gyeongju")
    assert evening_food_bonus(request, "evening", {"food"}) == 0


# --- 슬롯 점수: 먼 후보가 가까운 후보보다 낮게 나온다 ------------------------


def test_gyeongju_slot_score_prefers_nearby_candidate_over_far_one() -> None:
    request = build_request(city="gyeongju")
    previous_place = build_place(id="prev", area="bomun", latitude=35.8405, longitude=129.2761)

    nearby = build_place(id="nearby", area="bomun", latitude=35.8415, longitude=129.2771)  # ~0.1km
    far = build_place(id="far", area="west", latitude=35.9, longitude=129.05)  # 임계 초과

    nearby_score = slot_score(
        place=nearby, request=request, time_slot="afternoon", day_number=2, preferred_area="bomun",
        previous_place=previous_place, next_place=None,
    )
    far_score = slot_score(
        place=far, request=request, time_slot="afternoon", day_number=2, preferred_area="bomun",
        previous_place=previous_place, next_place=None,
    )

    assert nearby_score > far_score
