"""도시 공통 slot_bias 채우기 - scripts/apply_slot_bias_s4_real.py(S4-real
규칙)를 일반화해, 앞으로 추가/활성화되는 모든 신규 장소에 반복 적용할 수
있게 만든 버전이다. S4 스크립트·그 테스트는 수정하지 않는다(과제
constraint) - 이 모듈은 별도 경로다.

규칙(S4 스크립트 docstring과 동일): 슬롯별로, 기준 모집단(활성·비식당 중
slot_bias가 이미 있는 장소)을 그 슬롯이 time_fit에 포함되는지로 has/not_has
두 그룹으로 나누고, 대상 장소가 속한 그룹의 평균(반올림)을 채운다. 표본 0인
그룹은 채우지 않는다(그 슬롯은 건너뜀). 이미 비어 있지 않은 slot_bias는
절대 건드리지 않는다(대상에서 자동 제외) - 멱등.

기준 모집단 선택(보고에 남기는 근거): S4 스크립트는 자신이 한 번에 채운
고정 52곳(FROZEN_TARGET_IDS)을 기준 모집단에서 뺀다 - 그 52곳 자신의
채움값이 매 재실행마다 바뀌지 않게 하려는 1회성 안전장치다. 이 모듈은
반대로 그 52곳을 포함한 "활성·비식당 중 slot_bias가 있는 전부"를 기준
모집단으로 쓴다 - 서울 데이터로 직접 검증한 결과 두 모집단은 완전히 같은
채움값(슬롯별 has/not_has 평균)을 낸다(표본 수만 다름 - 포함 쪽이 더 큼).
즉 충돌이 없고, 매 신규 배치마다 제외 목록을 손으로 늘릴 필요가 없어 영구
반복 규칙으로 더 적합하다."""
from __future__ import annotations

import statistics
from typing import Any

TIME_SLOTS = ("morning", "afternoon", "evening")
RESTAURANT_ACTIVITY_TYPE = "미식"


def is_restaurant(place: dict[str, Any]) -> bool:
    """앱의 PlaceData.is_activity_candidate(app/domains/destination_catalog/
    schemas.py)와 같은 기준으로 통일한다(J3, 2026.12.28) - "미식"
    activity_type이 있고 meal_eligible이 False가 아니어야 식당이다.
    이전에는 activity_type만 봐서, meal_eligible=false인 거리·시장형
    활동 장소(예: 전주 남부시장·객리단길, 경주 황리단길·교촌한옥마을과
    같은 성격)가 식당으로 잘못 분류돼 slot_bias 채움 대상(is_fill_target)
    과 기준 모집단(is_active_non_restaurant) 양쪽에서 빠지는 문제가
    있었다."""
    return RESTAURANT_ACTIVITY_TYPE in (place.get("activity_type") or []) and place.get("meal_eligible", True) is not False


def is_active_non_restaurant(place: dict[str, Any]) -> bool:
    """기준 모집단 자격 - 활성 상태인 것만 쓴다(실제로 손님에게 쓰인 적
    없는 비활성 대안의 slot_bias까지 기준으로 삼지 않는다, S4와 동일)."""
    return bool(place.get("is_active", True)) and not is_restaurant(place)


def is_slot_bias_empty(place: dict[str, Any]) -> bool:
    return not place.get("slot_bias")


def is_fill_target(place: dict[str, Any]) -> bool:
    """채움 대상 자격 - 활성 여부는 묻지 않는다(추가 모드는 신규 장소를
    is_active=false로 넣으면서도 slot_bias는 미리 채워 둬야 하므로)."""
    return not is_restaurant(place) and is_slot_bias_empty(place)


def compute_reference_stats(reference_places: list[dict[str, Any]]) -> dict[str, dict[str, int | None]]:
    """reference_places 중 활성·비식당·slot_bias 있는 것만 걸러 슬롯별
    has/not_has 평균(반올림)·표본 수를 계산한다. 아직 비어 있는 장소(이번에
    채울 대상 포함)는 자기 슬롯 키가 없어 자연히 집계에서 빠진다 - 호출자가
    따로 제외 목록을 만들 필요 없이 카탈로그 전체를 그대로 넘기면 된다."""
    stats: dict[str, dict[str, int | None]] = {}
    for slot in TIME_SLOTS:
        has_vals: list[int] = []
        not_has_vals: list[int] = []
        for place in reference_places:
            if not is_active_non_restaurant(place):
                continue
            bias = place.get("slot_bias") or {}
            if slot not in bias:
                continue
            value = bias[slot]
            if slot in (place.get("time_fit") or []):
                has_vals.append(value)
            else:
                not_has_vals.append(value)
        stats[slot] = {
            "has_n": len(has_vals),
            "has_fill": round(statistics.mean(has_vals)) if has_vals else None,
            "not_has_n": len(not_has_vals),
            "not_has_fill": round(statistics.mean(not_has_vals)) if not_has_vals else None,
        }
    return stats


def compute_fill_for_place(place: dict[str, Any], stats: dict[str, dict[str, int | None]]) -> dict[str, int]:
    """표본이 있는 슬롯만 담은 new slot_bias dict (표본 0인 슬롯은 빠짐 -
    전부 표본 0이면 빈 dict)."""
    time_fit = place.get("time_fit") or []
    new_bias: dict[str, int] = {}
    for slot in TIME_SLOTS:
        group = "has" if slot in time_fit else "not_has"
        fill = stats[slot][f"{group}_fill"]
        if fill is not None:
            new_bias[slot] = fill
    return new_bias


def build_fill_plan(
    *, reference_places: list[dict[str, Any]], target_places: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """target_places 중 채움 대상(is_fill_target)만, reference_places로 낸
    통계를 써서 (id, new_slot_bias) 계획을 만든다. 표본이 전혀 없어
    new_slot_bias가 빈 dict가 되는 장소는 계획에 넣지 않는다(채울 게 없음 -
    에러 아님, 호출자가 "채우지 못한 슬롯"으로 따로 보고하면 된다)."""
    stats = compute_reference_stats(reference_places)
    plan = []
    for place in target_places:
        if not is_fill_target(place):
            continue
        new_bias = compute_fill_for_place(place, stats)
        if new_bias:
            plan.append({"id": place["id"], "new_slot_bias": new_bias})
    return plan


# 기준 모집단 최소 표본(Gonny 공통 규칙 V3, 2026.12.17) - 그 도시 자신의
# 활성·비식당·slot_bias 있는 장소(대상 제외)가 "하나라도" 있으면 그 도시를
# 기준으로 쓰던 이전 규칙은 표본이 한두 곳뿐이어도 그 도시 전체의 기준으로
# 삼는 결함이 있었다. 전주 dry-run에서 표본 1~2곳짜리 값(+8/n=1, -8/n=2)이
# 다른 도시 합계 기준(+5/-3/-4)과 다르게 나온 사례, 그리고 실제로 경주에서
# 이 결함이 터진 사례(K4a - 경주엑스포대공원 1곳의 값으로 신규 207곳을
# 채움, K6에서 수정)가 이 상수의 근거다. 30은 "정책으로 고른 임의의 값"
# 이지만, 그보다 작은 값(예: 10)으로는 전주 사례의 표본 1~2곳을 걸러내지
# 못할 이유가 없어 안전하게 큰 쪽을 택했다 - 기존 4개 도시는 전부 활성
# 비식당 slot_bias 보유 장소가 수백 곳이라 이 값을 훨씬 넘겨 결과가
# 바뀌지 않는다.
MIN_OWN_CITY_SAMPLE = 30


def resolve_reference_places(
    own_places: list[dict[str, Any]],
    fallback_places: list[dict[str, Any]],
    fill_target_ids: set[str],
    *,
    min_own_sample: int = MIN_OWN_CITY_SAMPLE,
) -> tuple[list[dict[str, Any]], str]:
    """own_places(대상 도시 자신, 이번에 채울 대상 제외) 중 활성·비식당·
    slot_bias 있는 표본이 min_own_sample(기본 MIN_OWN_CITY_SAMPLE)곳
    이상이면 그걸(own_city) 쓰고, 그보다 적으면 fallback_places(노출 중인
    다른 도시 전체 합계, fallback_combined)를 쓴다. normalize_existing_
    places.py(기존 장소 정리)와 apply_place_expansion.py(추가 모드,
    --fill-slot-bias)가 이 함수 하나로 기준 모집단을 정한다 - 도구마다
    다른 규칙을 쓰면 같은 도시에서 도구별로 다른 slot_bias 값이 나올 수
    있다."""
    non_target_places = [p for p in own_places if p.get("id") not in fill_target_ids]
    own_sample_count = sum(1 for p in non_target_places if is_active_non_restaurant(p) and p.get("slot_bias"))
    if own_sample_count >= min_own_sample:
        return own_places, "own_city"
    return fallback_places, "fallback_combined"
