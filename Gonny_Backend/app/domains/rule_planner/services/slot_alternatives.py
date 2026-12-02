"""Post-processing pass that computes up to 3 "instead of this" alternative
places per activity slot, after _build_items has already finalized the
real selection - see RuleItineraryService.generate() and RuleSlotAlternative.

This module never influences which place _build_items picks. It only
re-scores the already-confirmed candidate pool with the real slot_score()
function, using the same previous/next place and day_area that the
winning pick was scored against, and reports the top few runners-up.

Candidate rule (deliberately narrower than _pick_place_for_slot's own
pool): active, an activity candidate (PlaceData.is_activity_candidate -
excludes actual restaurants, but allows a non-meal-eligible "food"-tagged
place like a scenic cafe), time_fit includes this slot - no fallback to
time_fit-less candidates if that leaves too few (see _pick_place_for_slot's
"slot_fitting_places or available_places" for the contrast - that fallback
exists for the real pick because a slot must always be filled; an
alternative list is allowed to simply be short).
"""
from __future__ import annotations

from datetime import date
from typing import Callable

from app.domains.destination_catalog.schemas import ALTERNATE_TIER, CityPlaceCatalog, PlaceData
from app.domains.rule_planner.schemas import NormalizedRuleRequest, RuleItineraryItem, RuleSlotAlternative

from .closed_days import is_confirmed_closed_on
from .community_feedback import PlaceFeedbackSignal
from .constants import ACTIVITY_CATEGORIES, TIME_SLOTS
from .place_images import load_city_place_images, resolve_place_image
from .place_pool import is_in_season
from .slot_scoring import day_phase, slot_score

MAX_ALTERNATIVES = 3

# PR-A2: alternate 등급 장소가 "다른 추천" 순위에서 받는 소폭 감점 - 메인
# 후보가 있으면 메인이 먼저 나오고, alternate는 메인이 부족하거나 점수
# 차이가 작을 때만 섞이게 한다. 정렬 키에만 적용되고 slot_score 자체나
# 응답에 노출되는 값은 바꾸지 않는다(rank_slot_candidates의
# alternate_rank_penalty 파라미터 참고). 초기값이며 실측(확장 데이터
# 반영 후 대안 전용 비율·반복 장소 측정) 전의 값이다.
ALTERNATE_RANK_PENALTY = 15


def _filter_phase_candidates(
    *, places: list[PlaceData], request: NormalizedRuleRequest, day_number: int
) -> list[PlaceData]:
    """Mirrors RuleItineraryService._filter_phase_candidates exactly (same
    inputs, same fallback-to-places-if-empty) - duplicated rather than
    imported because that one is a private method on the service class,
    and this module intentionally never imports service.py (to avoid a
    circular import, since service.py imports this module)."""
    if day_phase(request, day_number) not in {"arrival", "departure"}:
        return places
    if "activity" not in request.concepts:
        return places
    non_activity_places = [place for place in places if not (set(place.activity_type_codes) & ACTIVITY_CATEGORIES)]
    return non_activity_places or places


def _is_open_on_day(place: PlaceData, day_weekday: int | None) -> bool:
    if day_weekday is None:
        return True
    return not is_confirmed_closed_on(place.closed_days, day_weekday)


def _slot_sequence(day_slot_places: dict[str, PlaceData]) -> list[tuple[str, PlaceData]]:
    return [(slot, day_slot_places[slot]) for slot in TIME_SLOTS if slot in day_slot_places]


def neighbors_in_slot_sequence(
    day_slot_places: dict[str, PlaceData], time_slot: str
) -> tuple[PlaceData | None, PlaceData | None]:
    """(previous_place, next_place) for time_slot within that day's actual
    slot sequence (TIME_SLOTS order, only slots that exist) - shared by
    compute_item_alternatives and weather_alerts.py's swap-candidate
    ranking so both score a slot against the same real neighbors."""
    sequence = _slot_sequence(day_slot_places)
    index = next(i for i, (slot, _) in enumerate(sequence) if slot == time_slot)
    previous_place = sequence[index - 1][1] if index > 0 else None
    next_place = sequence[index + 1][1] if index + 1 < len(sequence) else None
    return previous_place, next_place


def rank_slot_candidates(
    *,
    scored_places_by_id: dict[str, PlaceData],
    exclude_ids: set[str],
    request: NormalizedRuleRequest,
    time_slot: str,
    day_number: int,
    day_weekday: int | None,
    preferred_area: str | None,
    previous_place: PlaceData | None,
    next_place: PlaceData | None,
    feedback_signals: dict[str, PlaceFeedbackSignal] | None,
    localize_place_name: Callable[[PlaceData], str],
    localize_area: Callable[[str], str],
    resolve_item_category: Callable[[PlaceData, NormalizedRuleRequest], str],
    build_note: Callable[..., str],
    extra_predicate: Callable[[PlaceData], bool] | None = None,
    limit: int = MAX_ALTERNATIVES,
    day_date: date | None = None,
    alternate_rank_penalty: int = 0,
) -> list[RuleSlotAlternative]:
    """Candidate selection + slot_score ranking, factored out of
    compute_item_alternatives so weather_alerts.py's indoor swap
    candidates can reuse the exact same rule (plus an extra_predicate,
    e.g. setting == "indoor") instead of a second, separately-maintained
    copy. extra_predicate=None (compute_item_alternatives' own call)
    reproduces the original candidate rule exactly - see
    local_only/reports/weather_alert_swap_backend.md for the invariance
    check this depends on.

    day_date=None (every pre-existing caller) never excludes on season -
    see place_pool.is_in_season. Passing it filters out a place that's out
    of season on that calendar day, same spirit as day_weekday excluding a
    confirmed-closed place.

    alternate_rank_penalty=0 (every pre-existing caller, incl.
    weather_alerts.py's indoor swap - alternate places help there since
    indoor candidates are scarce) never changes ranking order - see
    ALTERNATE_RANK_PENALTY/compute_item_alternatives' own call. A nonzero
    value only shifts the *ranking* key (subtracted for an alternate-tier
    place before sorting); slot_score() itself and every exposed field
    (notes, category, average_cost_krw, ...) are untouched, so this can
    reorder which places make the top `limit` but never changes what's
    reported about a place that does."""
    candidates = [
        place
        for place_id, place in scored_places_by_id.items()
        if place_id not in exclude_ids
        and time_slot in place.time_fit
        and _is_open_on_day(place, day_weekday)
        and is_in_season(place, day_date)
        and (extra_predicate is None or extra_predicate(place))
    ]
    candidates = _filter_phase_candidates(places=candidates, request=request, day_number=day_number)

    def _ranking_score(place: PlaceData) -> int:
        score = slot_score(
            place=place,
            request=request,
            time_slot=time_slot,
            day_number=day_number,
            preferred_area=preferred_area,
            previous_place=previous_place,
            next_place=next_place,
            community_signal=(feedback_signals or {}).get(place.id),
        )
        if alternate_rank_penalty and place.mvp_tier == ALTERNATE_TIER:
            score -= alternate_rank_penalty
        return score

    ranked = sorted(
        candidates,
        key=lambda place: (-_ranking_score(place), place.id),
    )

    place_images = load_city_place_images(request.city)
    return [
        RuleSlotAlternative(
            place_id=place.id,
            place_name=localize_place_name(place),
            category=resolve_item_category(place, request),
            area=localize_area(place.area),
            notes=build_note(
                place=place,
                request=request,
                time_slot=time_slot,
                day_number=day_number,
                day_area=preferred_area,
                previous_place=previous_place,
            ),
            average_cost_krw=place.average_cost_krw,
            booking=place.booking,
            latitude=place.latitude,
            longitude=place.longitude,
            image=resolve_place_image(place_images, place.id),
        )
        for place in ranked[:limit]
    ]


def compute_item_alternatives(
    *,
    items: list[RuleItineraryItem],
    request: NormalizedRuleRequest,
    city_catalog: CityPlaceCatalog,
    day_place_map: dict[int, list[PlaceData]],
    day_slot_places: dict[int, dict[str, PlaceData]],
    day_areas: dict[int, str | None],
    feedback_signals: dict[str, PlaceFeedbackSignal] | None,
    day_weekdays: dict[int, int | None],
    localize_place_name: Callable[[PlaceData], str],
    localize_area: Callable[[str], str],
    resolve_item_category: Callable[[PlaceData, NormalizedRuleRequest], str],
    build_note: Callable[..., str],
    day_dates: dict[int, date | None] | None = None,
) -> list[RuleItineraryItem]:
    """Returns a NEW list of items (same order, same other fields) with
    `alternatives` filled in on each non-full-day item. Pure function -
    doesn't mutate the input items or any of the _build_items state."""
    full_day_days = {
        day_number
        for day_number, slots in day_slot_places.items()
        if len(slots) == len(TIME_SLOTS) and len({place.id for place in slots.values()}) == 1
    }

    all_used_ids = {place.id for places in day_place_map.values() for place in places}

    scored_places_by_id = {
        place.id: place
        for place in city_catalog.places
        if place.is_active and place.is_activity_candidate
    }

    new_items: list[RuleItineraryItem] = []
    for item in items:
        if item.day_number in full_day_days:
            new_items.append(item)
            continue

        slot_places = day_slot_places.get(item.day_number)
        if not slot_places or item.time_slot not in slot_places:
            # Shouldn't happen for a non-full-day item, but never block the
            # response over it - just no alternatives for this one.
            new_items.append(item)
            continue

        # all_used_ids already includes this slot's own chosen place, so
        # excluding it also satisfies "현재 선택 장소 제외" for free.
        previous_place, next_place = neighbors_in_slot_sequence(slot_places, item.time_slot)
        alternatives = rank_slot_candidates(
            scored_places_by_id=scored_places_by_id,
            exclude_ids=all_used_ids,
            request=request,
            time_slot=item.time_slot,
            day_number=item.day_number,
            day_weekday=day_weekdays.get(item.day_number),
            preferred_area=day_areas.get(item.day_number),
            previous_place=previous_place,
            next_place=next_place,
            feedback_signals=feedback_signals,
            localize_place_name=localize_place_name,
            localize_area=localize_area,
            resolve_item_category=resolve_item_category,
            build_note=build_note,
            day_date=(day_dates or {}).get(item.day_number),
            alternate_rank_penalty=ALTERNATE_RANK_PENALTY,
        )
        new_items.append(item.model_copy(update={"alternatives": alternatives}))

    return new_items
