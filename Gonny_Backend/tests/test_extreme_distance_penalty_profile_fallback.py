from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.city_profiles import CityProfile
from app.domains.destination_catalog.schemas import PlaceData
from app.domains.rule_planner.schemas import NormalizedRuleRequest
from app.domains.rule_planner.services.policies import city as city_policy_module
from app.domains.rule_planner.services.policies.city import extreme_distance_penalty
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km

# Gonny 공통 규칙 V2(2026.12.16) - extreme_distance_penalty 디스패처의 3가지
# 경로(정책 모듈 함수 있음 / 프로필 값만 있음 / 둘 다 없음)를 직접 검증한다.
# 정책 모듈 함수가 있는 busan/jeju/gyeongju 경로는 각 도시 전용 테스트
# 파일에서 이미 커버되므로 여기서는 새로 도입한 "프로필 값만 있음" 경로와
# "둘 다 없음" 경로에 집중한다.


def build_place(**overrides) -> PlaceData:
    data = {
        "id": "sample-place",
        "name": "Sample Place",
        "activity_type": ["문화·역사"],
        "budget_level": ["low", "medium", "high"],
        "suitable_for": ["solo", "couple", "friend", "family"],
        "time_fit": ["morning", "afternoon", "evening"],
        "area": "downtown",
        "duration_hours": 1,
        "priority": 7,
        "pace": ["easy", "tight"],
        "mobility": ["walkable"],
        "summary": "sample",
        "latitude": 35.0966,
        "longitude": 129.0306,
    }
    data.update(overrides)
    return PlaceData.model_validate(data)


def build_request(**overrides) -> NormalizedRuleRequest:
    data = {
        "continent": "asia",
        "country": "korea",
        "city": "faketown",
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


def build_fake_profile(**overrides) -> CityProfile:
    data = {
        "code": "faketown",
        "label_ko": "페이크타운",
        "visible": True,
        "transit_speed_kmh": 25.0,
        "car_speed_kmh": 20.0,
        "default_day_transport": "transit",
        "extreme_distance_km": 10.0,
    }
    data.update(overrides)
    return CityProfile(**data)


def test_profile_only_path_is_zero_at_exact_threshold(monkeypatch) -> None:
    monkeypatch.setitem(city_policy_module.CITY_PROFILES, "faketown", build_fake_profile())
    request = build_request()
    other = build_place(id="a", latitude=35.0, longitude=129.0)
    place = build_place(id="b", latitude=35.0, longitude=129.0)
    assert extreme_distance_penalty(request, other, place) == 0


def test_profile_only_path_applies_shared_formula_over_threshold(monkeypatch) -> None:
    monkeypatch.setitem(city_policy_module.CITY_PROFILES, "faketown", build_fake_profile())
    request = build_request()
    other = build_place(id="a", latitude=35.0966, longitude=129.0306)
    place = build_place(id="b", latitude=35.024, longitude=128.809)
    distance_km = haversine_distance_km(35.0966, 129.0306, 35.024, 128.809)
    assert distance_km > 10.0

    penalty = extreme_distance_penalty(request, other, place)
    overage_km = distance_km - 10.0
    expected = city_policy_module.EXTREME_DISTANCE_BASE_PENALTY + round(
        overage_km * city_policy_module.EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM
    )
    assert penalty == expected
    assert penalty < 0


def test_profile_only_path_is_zero_when_coordinates_missing(monkeypatch) -> None:
    monkeypatch.setitem(city_policy_module.CITY_PROFILES, "faketown", build_fake_profile())
    request = build_request()
    other = build_place(id="a", latitude=None, longitude=None)
    place = build_place(id="b")
    assert extreme_distance_penalty(request, other, place) == 0


def test_neither_policy_function_nor_profile_value_is_zero(monkeypatch) -> None:
    # 프로필은 있지만 extreme_distance_km이 None인 경우(서울·부산·제주
    # 전부 이 상태다 - 경주·전주는 J2 기준 값이 있다) - 정책 모듈도 없는
    # 도시이므로 항상 0.
    monkeypatch.setitem(city_policy_module.CITY_PROFILES, "faketown", build_fake_profile(extreme_distance_km=None))
    request = build_request()
    other = build_place(id="a", latitude=35.0966, longitude=129.0306)
    place = build_place(id="b", latitude=35.024, longitude=128.809)
    assert extreme_distance_penalty(request, other, place) == 0


def test_city_with_no_profile_entry_at_all_is_zero(monkeypatch) -> None:
    monkeypatch.delitem(city_policy_module.CITY_PROFILES, "faketown", raising=False)
    request = build_request(city="nowhereville")
    other = build_place(id="a", latitude=35.0966, longitude=129.0306)
    place = build_place(id="b", latitude=35.024, longitude=128.809)
    assert extreme_distance_penalty(request, other, place) == 0


def test_policy_module_function_takes_priority_over_profile_value(monkeypatch) -> None:
    # busan은 정책 모듈에 extreme_distance_penalty(threshold 12.0km)가 있다 -
    # 프로필에 더 낮은 임계값(1.0km)을 얹어도 정책 모듈 쪽이 우선돼야 한다
    # (기존 busan/jeju/gyeongju 동작이 이번 추가로 바뀌지 않는다는 증거).
    monkeypatch.setitem(
        city_policy_module.CITY_PROFILES,
        "busan",
        build_fake_profile(code="busan", extreme_distance_km=1.0),
    )
    request = build_request(city="busan")
    other = build_place(id="a", latitude=35.0966, longitude=129.0306)
    place = build_place(id="b", latitude=35.0986, longitude=129.0327)  # ~0.3km, 정책 임계(12km) 밑
    assert extreme_distance_penalty(request, other, place) == 0
