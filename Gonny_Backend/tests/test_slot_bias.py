from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from place_expansion.slot_bias import (  # noqa: E402
    MIN_OWN_CITY_SAMPLE,
    build_fill_plan,
    compute_reference_stats,
    is_fill_target,
    is_restaurant,
    is_slot_bias_empty,
    resolve_reference_places,
)


def place(**overrides) -> dict:
    base = {
        "id": "p",
        "name": "샘플",
        "activity_type": ["문화·역사"],
        "time_fit": ["afternoon"],
        "is_active": True,
        "slot_bias": {},
    }
    base.update(overrides)
    return base


# --- is_restaurant: 앱의 is_activity_candidate와 같은 기준(J3, 2026.12.28) ---


def test_is_restaurant_true_for_food_place_with_meal_eligible_default_true():
    assert is_restaurant(place(activity_type=["미식"])) is True


def test_is_restaurant_false_when_meal_eligible_is_explicitly_false():
    # 거리·시장형 활동 장소(미식 activity_type이지만 실제 식사 장소는
    # 아님) - 식당이 아니라 활동 후보로 취급해야 slot_bias 채움 대상에
    # 들어간다.
    assert is_restaurant(place(activity_type=["미식"], meal_eligible=False)) is False


def test_is_restaurant_false_for_non_food_place():
    assert is_restaurant(place(activity_type=["문화·역사"])) is False


# --- compute_reference_stats: has/not_has 그룹 분리 -------------------------


def test_reference_stats_splits_by_time_fit_membership():
    reference = [
        place(id="r1", time_fit=["morning"], slot_bias={"morning": 4}),
        place(id="r2", time_fit=["morning"], slot_bias={"morning": 6}),
        place(id="r3", time_fit=["afternoon"], slot_bias={"morning": -2}),
        place(id="r4", time_fit=["afternoon"], slot_bias={"morning": -4}),
    ]
    stats = compute_reference_stats(reference)
    assert stats["morning"]["has_n"] == 2
    assert stats["morning"]["has_fill"] == 5  # (4+6)/2
    assert stats["morning"]["not_has_n"] == 2
    assert stats["morning"]["not_has_fill"] == -3  # (-2-4)/2


def test_reference_stats_zero_sample_group_is_none():
    reference = [place(id="r1", time_fit=["morning"], slot_bias={"morning": 4})]
    stats = compute_reference_stats(reference)
    assert stats["morning"]["not_has_n"] == 0
    assert stats["morning"]["not_has_fill"] is None


def test_reference_stats_excludes_restaurants_and_inactive():
    reference = [
        place(id="restaurant", activity_type=["미식"], time_fit=["morning"], slot_bias={"morning": 99}),
        place(id="inactive", is_active=False, time_fit=["morning"], slot_bias={"morning": 99}),
        place(id="empty-bias", time_fit=["morning"], slot_bias={}),
        place(id="real", time_fit=["morning"], slot_bias={"morning": 5}),
    ]
    stats = compute_reference_stats(reference)
    assert stats["morning"]["has_n"] == 1
    assert stats["morning"]["has_fill"] == 5


# --- build_fill_plan: 표본 0 슬롯 건너뜀, 덮어쓰기 금지, 식당/대상 제외 ------


def test_build_fill_plan_skips_slots_with_zero_sample():
    reference = [
        place(id="r1", time_fit=["morning"], slot_bias={"morning": 4, "afternoon": -4}),
        place(id="r2", time_fit=["morning"], slot_bias={"morning": 6}),
        # evening은 어느 그룹에도 표본이 없음
    ]
    target = place(id="t1", time_fit=["morning"])
    plan = build_fill_plan(reference_places=reference, target_places=[target])
    assert len(plan) == 1
    new_bias = plan[0]["new_slot_bias"]
    assert new_bias["morning"] == 5  # has 그룹 평균 (4+6)/2
    assert new_bias["afternoon"] == -4  # not_has 그룹 표본 1건
    assert "evening" not in new_bias  # has/not_has 둘 다 표본 0이라 빠짐


def test_build_fill_plan_never_overwrites_existing_nonempty_slot_bias():
    reference = [place(id="r1", time_fit=["morning"], slot_bias={"morning": 5})]
    target = place(id="t1", time_fit=["morning"], slot_bias={"morning": 1})
    plan = build_fill_plan(reference_places=reference, target_places=[target])
    assert plan == []


def test_build_fill_plan_skips_restaurants_and_inactive_targets_are_still_filled():
    # 비활성 대상도 채운다(추가 모드 자동 연결 요구사항 - is_active 여부를
    # 묻지 않는다). 식당은 채우지 않는다.
    reference = [place(id="r1", time_fit=["morning"], slot_bias={"morning": 5})]
    inactive_target = place(id="t1", is_active=False, time_fit=["morning"], slot_bias={})
    restaurant_target = place(id="t2", activity_type=["미식"], time_fit=["morning"], slot_bias={})
    plan = build_fill_plan(reference_places=reference, target_places=[inactive_target, restaurant_target])
    assert [item["id"] for item in plan] == ["t1"]


def test_build_fill_plan_is_idempotent_when_rerun_after_filling():
    reference = [place(id="r1", time_fit=["morning"], slot_bias={"morning": 5})]
    target = place(id="t1", time_fit=["morning"], slot_bias={})
    first_plan = build_fill_plan(reference_places=reference, target_places=[target])
    assert first_plan
    target["slot_bias"] = first_plan[0]["new_slot_bias"]
    assert not is_slot_bias_empty(target)
    second_plan = build_fill_plan(reference_places=reference, target_places=[target])
    assert second_plan == []


def test_is_fill_target_ignores_active_status():
    assert is_fill_target(place(id="a", is_active=False, slot_bias={})) is True
    assert is_fill_target(place(id="b", slot_bias={"morning": 1})) is False
    assert is_fill_target(place(id="c", activity_type=["미식"], slot_bias={})) is False


# --- resolve_reference_places: 최소 표본(MIN_OWN_CITY_SAMPLE) 경계 ------------


def _own_places_with_sample(n: int) -> list[dict]:
    return [place(id=f"own-{i}", time_fit=["morning"], slot_bias={"morning": 5}) for i in range(n)]


def test_resolve_reference_places_uses_fallback_below_threshold():
    own_places = _own_places_with_sample(MIN_OWN_CITY_SAMPLE - 1)
    fallback_places = [place(id="other-city")]
    reference_places, basis = resolve_reference_places(own_places, fallback_places, set())
    assert basis == "fallback_combined"
    assert reference_places == fallback_places


def test_resolve_reference_places_uses_own_city_at_threshold():
    own_places = _own_places_with_sample(MIN_OWN_CITY_SAMPLE)
    fallback_places = [place(id="other-city")]
    reference_places, basis = resolve_reference_places(own_places, fallback_places, set())
    assert basis == "own_city"
    assert reference_places == own_places


def test_resolve_reference_places_excludes_fill_targets_from_sample_count():
    # 표본 30곳이지만 그중 5곳이 이번 채움 대상이면 실제 표본은 25곳 -
    # 기준에 못 미쳐 fallback을 쓴다.
    own_places = _own_places_with_sample(MIN_OWN_CITY_SAMPLE)
    target_ids = {p["id"] for p in own_places[:5]}
    fallback_places = [place(id="other-city")]
    reference_places, basis = resolve_reference_places(own_places, fallback_places, target_ids)
    assert basis == "fallback_combined"
    assert reference_places == fallback_places
