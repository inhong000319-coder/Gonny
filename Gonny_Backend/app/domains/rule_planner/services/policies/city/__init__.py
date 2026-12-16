from __future__ import annotations

from types import ModuleType

from app.domains.accommodation_catalog.schemas import AccommodationData
from app.domains.destination_catalog.city_profiles import CITY_PROFILES
from app.domains.destination_catalog.schemas import PlaceData
from app.domains.rule_planner.schemas import NormalizedRuleRequest

from ...travel_estimate import haversine_distance_km
from . import busan, gyeongju, jeju, seoul


CITY_POLICIES: dict[str, ModuleType] = {
    "busan": busan,
    "gyeongju": gyeongju,
    "jeju": jeju,
    "seoul": seoul,
}

# 공유 극단 거리 감점 공식(Gonny 공통 규칙 V2, 2026.12.16) - busan.py/
# jeju.py/gyeongju.py의 extreme_distance_penalty(distance_km)이 전부 이
# base/per-km 값을 쓰고 있음을 확인하고(각 모듈 자체 상수는 그대로 둠),
# 정책 모듈에 이 훅이 없지만 CityProfile.extreme_distance_km은 있는 새
# 도시를 위해 여기 한 곳에만 둔다.
EXTREME_DISTANCE_BASE_PENALTY = -30
EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM = -2


def _profile_extreme_distance_penalty(distance_km: float, threshold_km: float) -> int:
    if distance_km <= threshold_km:
        return 0
    overage_km = distance_km - threshold_km
    return EXTREME_DISTANCE_BASE_PENALTY + round(overage_km * EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM)


def _policy_for(request: NormalizedRuleRequest) -> ModuleType | None:
    return CITY_POLICIES.get(request.city)


def preferred_area_order(request: NormalizedRuleRequest, area_scores: dict[str, int]) -> list[str]:
    """정책 모듈이 등록돼 있어도 preferred_area_order를 정의하지 않으면
    (hasattr) "정책 없음"과 같은 기본 정렬을 쓴다 - 경주 K6(2026.12.14)에서
    extreme_distance_penalty만 정의한 gyeongju.py를 등록하면서, 이 함수를
    포함한 아래 5개 훅 전부가 "등록된 모듈이면 반드시 정의한다"는 전제로
    짜여 있어 AttributeError로 크래시하는 걸 발견해 extreme_distance_penalty
    와 같은 hasattr 선택적 방식으로 통일했다. seoul/busan/jeju는 5개를
    전부 정의하므로 동작이 바뀌지 않는다(기존 테스트로 확인)."""
    ranked_areas = [area for area, _ in sorted(area_scores.items(), key=lambda item: item[1], reverse=True)]
    policy = _policy_for(request)
    if policy is None or not hasattr(policy, "preferred_area_order"):
        return ranked_areas
    return policy.preferred_area_order(request, area_scores)


def preferred_area_match_bonus(
    request: NormalizedRuleRequest,
    preferred_area: str | None,
    place_area: str,
) -> int:
    if not preferred_area or preferred_area != place_area:
        return 0
    policy = _policy_for(request)
    if policy is None or not hasattr(policy, "preferred_area_match_bonus"):
        return 9
    return policy.preferred_area_match_bonus()


def same_area_continuity_bonus(
    request: NormalizedRuleRequest,
    previous_area: str | None,
    place_area: str,
) -> int:
    if not previous_area or previous_area != place_area:
        return 0
    policy = _policy_for(request)
    if policy is None or not hasattr(policy, "same_area_continuity_bonus"):
        return 10
    return policy.same_area_continuity_bonus()


def neighbor_area_bonus(
    request: NormalizedRuleRequest,
    previous_area: str | None,
    place_area: str,
) -> int:
    policy = _policy_for(request)
    if policy is None or not hasattr(policy, "neighbor_area_bonus"):
        return 0
    return policy.neighbor_area_bonus(previous_area, place_area)


def evening_food_bonus(
    request: NormalizedRuleRequest,
    time_slot: str,
    categories: set[str],
) -> int:
    policy = _policy_for(request)
    if policy is None or not hasattr(policy, "evening_food_bonus"):
        return 0
    return policy.evening_food_bonus(time_slot, categories)


def extreme_distance_penalty(
    request: NormalizedRuleRequest,
    other_place: PlaceData | None,
    place: PlaceData,
) -> int:
    """Extra penalty for a transition whose real straight-line distance is
    large enough that no city's existing coordinate_area_transition_bonus
    FAR tier (capped at -6, see travel_estimate.py) meaningfully deters it
    - see policies/city/jeju.py's and policies/city/busan.py's own
    threshold/penalty constants for why each needs this on top of the
    shared bonus.

    0 for any city whose policy module doesn't define
    extreme_distance_penalty(distance_km) AND whose CityProfile has no
    extreme_distance_km (today that's every city except Jeju/Busan/
    Gyeongju, so Seoul, and any city with no policy module and no profile
    value, is completely unaffected by construction, not just by
    convention). A city with no policy-module function but a profile
    extreme_distance_km (Gonny 공통 규칙 V2, 2026.12.16) gets the shared
    formula instead - see _profile_extreme_distance_penalty above.
    """
    if other_place is None:
        return 0
    policy = _policy_for(request)
    has_policy_fn = policy is not None and hasattr(policy, "extreme_distance_penalty")
    profile = CITY_PROFILES.get(request.city)
    threshold_km = profile.extreme_distance_km if profile is not None else None
    if not has_policy_fn and threshold_km is None:
        return 0
    if (
        other_place.latitude is None
        or other_place.longitude is None
        or place.latitude is None
        or place.longitude is None
    ):
        return 0
    distance_km = haversine_distance_km(other_place.latitude, other_place.longitude, place.latitude, place.longitude)
    if has_policy_fn:
        return policy.extreme_distance_penalty(distance_km)
    return _profile_extreme_distance_penalty(distance_km, threshold_km)


def pick_day_area(
    request: NormalizedRuleRequest,
    preferred_areas: list[str],
    places: list[PlaceData],
    used_ids: set[str],
    used_day_areas: set[str],
    previous_day_area: str | None,
) -> str | None:
    """A city opts into continuity-aware day-area selection (prefer the
    previous day's area or a neighbor of it over always picking a fresh
    one) simply by defining pick_day_area(...) on its policy module - only
    jeju.py does (see its own docstring for why). None - meaning "no
    continuity rule, use RuleItineraryService._pick_day_area's existing
    fresh-area-first logic unchanged" - for any city whose policy module
    doesn't define this, and whenever the policy's own rule can't find a
    qualifying area (so Seoul/Busan, and any city with no policy module at
    all, are completely unaffected by construction, not just convention)."""
    policy = _policy_for(request)
    if policy is None or not hasattr(policy, "pick_day_area"):
        return None
    return policy.pick_day_area(preferred_areas, places, used_ids, used_day_areas, previous_day_area)


def price_exact_match_bonus(city: str | None) -> int:
    """Budget-exact-match bonus for a priced accommodation (see
    accommodation_scoring._budget_fit_score) - a city opts in to a
    different value than the shared default simply by defining
    price_exact_match_bonus() on its policy module (seoul.py/jeju.py do,
    at 6; busan.py doesn't, see its module for why).

    Takes the accommodation's own city string directly (not a
    NormalizedRuleRequest) - this bonus is a per-accommodation lookup
    (AccommodationData.city), not a per-request one, and _budget_fit_score
    already has the accommodation in hand.

    10 - accommodation_scoring.PRICE_EXACT_MATCH_BONUS's own value, kept as
    an independent literal here (not imported) for the same reason jeju.py
    doesn't import accommodation_scoring: that module imports FROM
    policies.city already, so importing back would be circular - for any
    city whose policy module doesn't define price_exact_match_bonus(), or
    when city is None/unrecognized (e.g. a city outside CITY_POLICIES).
    """
    policy = CITY_POLICIES.get(city) if city is not None else None
    if policy is None or not hasattr(policy, "price_exact_match_bonus"):
        return 10
    return policy.price_exact_match_bonus()


def accommodation_distance_score(
    request: NormalizedRuleRequest,
    accommodation: AccommodationData,
    day_endpoints: list[tuple[float, float]],
) -> float | None:
    """Accommodation score based on the accommodation's distance to every
    day's first/last place, used INSTEAD OF (not in addition to) the
    single reference_point tiered bonus in accommodation_scoring.py - see
    the if/elif there. A city opts in simply by defining
    accommodation_distance_score(distances_km) on its policy module
    (seoul.py, busan.py, jeju.py all do; jeju rounds to an int, seoul/busan
    don't - see each module for why).

    None - meaning "this city has no such scoring, use the existing
    reference_point path unchanged" - for any city whose policy module
    doesn't define accommodation_distance_score(distances_km).
    """
    policy = _policy_for(request)
    if policy is None or not hasattr(policy, "accommodation_distance_score"):
        return None
    if accommodation.latitude is None or accommodation.longitude is None or not day_endpoints:
        return None
    distances_km = [
        haversine_distance_km(accommodation.latitude, accommodation.longitude, lat, lng)
        for lat, lng in day_endpoints
    ]
    return policy.accommodation_distance_score(distances_km)
