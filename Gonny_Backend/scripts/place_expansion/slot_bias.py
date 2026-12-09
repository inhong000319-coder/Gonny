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
    return RESTAURANT_ACTIVITY_TYPE in (place.get("activity_type") or [])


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
