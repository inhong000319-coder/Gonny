from __future__ import annotations

from datetime import date, timedelta
from typing import Callable, Literal, NamedTuple

from fastapi import HTTPException, status

from app.core.settings import settings
from app.domains.accommodation_catalog.schemas import AccommodationData
from app.domains.destination_catalog.schemas import CityPlaceCatalog, PlaceData
from app.domains.destination_catalog.services.provider import (
    LocalJsonPlaceCatalogProvider,
    PlaceCatalogProvider,
)
from app.domains.rule_planner.schemas import (
    AccommodationStay,
    CatalogCityOption,
    NormalizedRuleRequest,
    RuleClosedDayExclusion,
    RuleDayDurationWarning,
    RuleDaySummary,
    RuleDayTravel,
    RuleDayWeatherStatus,
    RuleItineraryItem,
    RuleItineraryRecalculateRequest,
    RuleItineraryRequest,
    RuleItineraryResponse,
    RuleMealRecommendation,
    RuleReason,
    RuleSlotAlternative,
    RuleTransportComparisonResponse,
    RuleTravelLeg,
    RuleWeatherAlert,
)
from app.services.external_clients import OpenWeatherClient

from .accommodation_scoring import (
    count_accommodation_types,
    compute_day_endpoints,
    compute_reference_point,
    load_city_accommodations,
    rank_accommodations,
    select_accommodation_recommendation,
)
from .accommodation_split import (
    StayAccommodationPlan,
    build_stay_windows,
    day_start_end_accommodations,
    resolve_stay_accommodations,
    select_stay_plan,
)
from .arrival_departure import day_slot_rules
from .breakfast import is_breakfast_candidate
from .closed_days import WEEKDAY_LABEL_KO, is_confirmed_closed_on
from .compare_transport import build_transport_comparison
from .cost_estimate import estimate_trip_cost_range
from .community_feedback import PlaceFeedbackSignal, load_place_feedback_signals
from .korean_particles import resolve_particles
from .constants import (
    ACTIVITY_CATEGORIES,
    AREA_LABEL_KO,
    AREA_NEIGHBORS_BY_CITY,
    DAY_DURATION_WARNING_THRESHOLD_HOURS,
    PLACE_NAME_KO,
    TIME_SLOTS,
)
from .note_generator import RuleNoteContext, build_rule_note_generator
from .place_images import load_city_place_images, resolve_place_image
from .place_pool import is_in_season, is_main_pool_member
from .policies.city import pick_day_area, preferred_area_order
from .reasons import build_activity_reason_candidates, build_meal_reason_candidates, select_day_reasons
from .recalculate import build_fixed_meals_lookup, build_fixed_slots_lookup, validate_stay_plan_request
from .request_normalizer import normalize_budget, normalize_duration, normalize_rule_request
from .slot_alternatives import MAX_ALTERNATIVES, compute_item_alternatives
from .slot_scoring import (
    base_score,
    day_phase,
    duration_slot_score,
    meal_candidate_score,
    phase_score,
    slot_bias_score,
    slot_score,
    style_slot_score,
)
from .travel_estimate import (
    estimate_day_total_minutes,
    estimate_transport_options,
    estimate_travel_minutes_between,
    haversine_distance_km,
)
from .weather_alerts import WeatherSwapContext, build_weather_report

# How much higher a next-place-aware refinement candidate's score must be
# than the currently-placed item's before _refine_day_with_next_place_lookahead
# swaps it in - a real margin, not any marginal/noise-level improvement, so
# the refinement pass doesn't just churn picks. Roughly one continuity-bonus
# tier (see travel_estimate.py's NEARBY_TRANSITION_BONUS=6/CLOSE_TRANSITION_BONUS=14).
REFINEMENT_SCORE_MARGIN = 10


# One already-selected meal, captured during _recommend_meals's selection
# pass so its alternatives can be computed in a *second* pass once every
# day's every meal is final - see _recommend_meals for why (a meal's
# alternatives must exclude every restaurant this trip ends up using,
# including ones picked later than this meal, not just the ones picked so
# far at selection time).
def _hide_accommodation_price(accommodation: AccommodationData | None) -> AccommodationData | None:
    """Lodging prices vary too much by season to show a trustworthy
    number (see cost_estimate.py) - strip average_price_krw from the
    *response* copy only. Internal uses of the recommendation/alternatives
    (day_travel distance, day_duration_warnings, reasons, cost estimate)
    keep reading the original, full object; only what goes out over the
    API gets this applied, right before the response is built."""
    if accommodation is None:
        return None
    return accommodation.model_copy(update={"average_price_krw": None})


class _PendingMeal(NamedTuple):
    place: PlaceData
    meal_type: Literal["breakfast", "lunch", "dinner"]
    day_number: int
    day_area: str | None
    previous_place: PlaceData | None
    next_place: PlaceData | None
    extra_filter: Callable[[PlaceData], bool] | None


class RuleItineraryService:
    def __init__(
        self,
        catalog_provider: PlaceCatalogProvider | None = None,
        weather_client: OpenWeatherClient | None = None,
    ):
        self.catalog_provider = catalog_provider or LocalJsonPlaceCatalogProvider()
        self.note_generator = build_rule_note_generator()
        self.weather_client = weather_client or OpenWeatherClient(settings)

    def list_catalog_options(self) -> list[CatalogCityOption]:
        return [
            option.model_copy(update={"accommodation_type_counts": count_accommodation_types(option.city)})
            for option in self.catalog_provider.list_city_options(visible_only=True)
        ]

    def generate(
        self,
        request: RuleItineraryRequest,
        *,
        include_weather: bool = True,
        include_alternatives: bool = True,
    ) -> RuleItineraryResponse:
        """include_weather=False skips the forecast lookup entirely (no
        self.weather_client call at all) and returns empty weather_alerts/
        weather_status - everything else (item selection, scoring,
        day_travel, day_summaries) is unaffected, since weather is only
        ever consumed downstream for the "indoor_ok" reason tag and the
        weather_alerts/weather_status fields themselves. Used by
        compare_transport() to avoid duplicate/slow external calls when it
        re-runs generate() per what-if scenario - the public /generate
        endpoint always uses the default (True).

        include_alternatives=False skips RuleItineraryItem.alternatives
        entirely (every item keeps the empty-list default) and
        RuleItineraryResponse.accommodation_alternatives (stays empty) -
        used by _generate_for_comparison so compare_transport's several
        what-if scenario runs don't each pay the extra re-scoring/re-
        ranking passes for fields that response never surfaces."""
        normalized = self._normalize_request(request)
        city_catalog = self.catalog_provider.get_city_catalog(
            continent=normalized.continent,
            country=normalized.country,
            city=normalized.city,
            visible_only=True,
        )
        # 본 일정 항목과 식사 추천이 같은 설명 문장(틀)을 반복하지
        # 않도록 이 한 번의 생성 전체가 공유하는 집합 - _build_items와
        # _assemble_response(-> _recommend_meals)에 그대로 넘긴다.
        used_template_keys: set[str] = set()
        items, day_place_map, closed_day_exclusions, day_slot_places, feedback_signals, day_areas = self._build_items(
            normalized, city_catalog, used_template_keys=used_template_keys
        )
        return self._assemble_response(
            normalized,
            city_catalog,
            items=items,
            day_place_map=day_place_map,
            closed_day_exclusions=closed_day_exclusions,
            day_slot_places=day_slot_places,
            feedback_signals=feedback_signals,
            day_areas=day_areas,
            include_weather=include_weather,
            include_alternatives=include_alternatives,
            used_template_keys=used_template_keys,
        )

    def recalculate(self, request: RuleItineraryRecalculateRequest) -> RuleItineraryResponse:
        """POST /rule-itinerary/recalculate - the place selection (greedy
        pick + lookahead refinement) that generate() normally runs is
        skipped entirely; every slot is pinned to request.fixed_slots
        (validated by services/recalculate.build_fixed_slots_lookup, which
        raises HTTPException(422) on the first rule it finds broken) and
        every derived field downstream (travel times, meals, accommodation-
        derived values, cost, weather, day summaries, warnings,
        alternatives) is recomputed through the exact same _assemble_
        response() pipeline generate() uses - see _build_items's
        fixed_slots parameter for how the day loop replays unchanged
        around the pinned picks."""
        normalized = self._normalize_request(request)
        city_catalog = self.catalog_provider.get_city_catalog(
            continent=normalized.continent,
            country=normalized.country,
            city=normalized.city,
            visible_only=True,
        )
        fixed_slots = build_fixed_slots_lookup(
            fixed_slots=request.fixed_slots, request=normalized, city_catalog=city_catalog
        )
        # #140 - a day trip (nights=0) has no accommodation at all, so
        # none of these three fields can ever apply. Checked before the
        # accommodation_id lookup/validate_stay_plan_request below so a
        # day trip never reaches allowed_partitions(0) (which would raise
        # ValueError, not a clean 422).
        if normalized.nights == 0 and (
            request.accommodation_id is not None
            or request.stay_nights is not None
            or request.stay_accommodation_ids is not None
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="당일치기 일정에는 숙소를 지정할 수 없어요.",
            )
        if request.accommodation_id is not None:
            known_accommodation_ids = {
                accommodation.id for accommodation in load_city_accommodations(city_catalog.city)
            }
            if request.accommodation_id not in known_accommodation_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"알 수 없는 숙소 id예요: {request.accommodation_id}",
                )
        validate_stay_plan_request(request=request, normalized=normalized, city_catalog=city_catalog)
        fixed_meals = build_fixed_meals_lookup(
            fixed_meals=request.fixed_meals,
            request=normalized,
            city_catalog=city_catalog,
            fixed_slots_lookup=fixed_slots,
        )
        used_template_keys: set[str] = set()
        items, day_place_map, closed_day_exclusions, day_slot_places, feedback_signals, day_areas = self._build_items(
            normalized, city_catalog, fixed_slots=fixed_slots, used_template_keys=used_template_keys
        )
        return self._assemble_response(
            normalized,
            city_catalog,
            items=items,
            day_place_map=day_place_map,
            closed_day_exclusions=closed_day_exclusions,
            day_slot_places=day_slot_places,
            feedback_signals=feedback_signals,
            day_areas=day_areas,
            include_weather=True,
            include_alternatives=True,
            fixed_accommodation_id=request.accommodation_id,
            fixed_meals=fixed_meals,
            stay_nights=request.stay_nights,
            stay_accommodation_ids=request.stay_accommodation_ids,
            used_template_keys=used_template_keys,
        )

    def _assemble_response(
        self,
        normalized: NormalizedRuleRequest,
        city_catalog: CityPlaceCatalog,
        *,
        items: list[RuleItineraryItem],
        day_place_map: dict[int, list[PlaceData]],
        closed_day_exclusions: list[RuleClosedDayExclusion],
        day_slot_places: dict[int, dict[str, PlaceData]],
        feedback_signals: dict[str, PlaceFeedbackSignal],
        day_areas: dict[int, str | None],
        include_weather: bool,
        include_alternatives: bool,
        fixed_accommodation_id: str | None = None,
        fixed_meals: dict[tuple[int, str], PlaceData] | None = None,
        stay_nights: list[int] | None = None,
        stay_accommodation_ids: list[str | None] | None = None,
        # _build_items와 공유하는, 이미 쓴 설명 문장 틀 집합 - 그대로
        # _recommend_meals에 넘겨 식사 추천도 같은 틀을 반복하지 않게
        # 한다. None이면(직접 호출하는 기존 테스트 등) 이 응답
        # 조립에서만 쓰고 버릴 집합을 새로 만든다.
        used_template_keys: set[str] | None = None,
    ) -> RuleItineraryResponse:
        """Everything generate() and recalculate() both do once item
        selection (greedy or fixed-slot replay) is finished - moved out of
        generate() verbatim so recalculate() can reuse the exact same
        downstream pipeline rather than a second, separately-maintained
        copy of it. fixed_accommodation_id/fixed_meals are recalculate()'s
        only extra input; None (generate()'s only caller for both)
        reproduces generate()'s original behavior exactly - see
        _recommend_accommodation/_recommend_accommodation_alternatives and
        _recommend_meals's own fixed_meals parameter."""
        if include_alternatives:
            day_weekdays = {day_number: self._day_weekday(normalized, day_number) for day_number in day_slot_places}
            day_dates = {day_number: self._day_date(normalized, day_number) for day_number in day_slot_places}
            items = compute_item_alternatives(
                items=items,
                request=normalized,
                city_catalog=city_catalog,
                day_place_map=day_place_map,
                day_slot_places=day_slot_places,
                day_areas=day_areas,
                feedback_signals=feedback_signals,
                day_weekdays=day_weekdays,
                day_dates=day_dates,
                localize_place_name=self._localize_place_name,
                localize_area=self._localize_area,
                resolve_item_category=self._resolve_item_category,
                build_note=self._build_note,
            )
        stay_plan, accommodation_split_note = self._plan_accommodation_stays(
            normalized,
            city_catalog,
            day_place_map,
            fixed_accommodation_id=fixed_accommodation_id,
            stay_nights=stay_nights,
            stay_accommodation_ids=stay_accommodation_ids,
        )
        if not include_alternatives:
            stay_plan = [
                StayAccommodationPlan(
                    stay_index=plan.stay_index,
                    start_night=plan.start_night,
                    nights=plan.nights,
                    day_numbers=plan.day_numbers,
                    accommodation=plan.accommodation,
                    alternatives=[],
                )
                for plan in stay_plan
            ]
        first_stay = stay_plan[0] if stay_plan else None
        accommodation_recommendation = first_stay.accommodation if first_stay is not None else None
        accommodation_alternatives = first_stay.alternatives if first_stay is not None else []
        meal_recommendations, day_place_map_with_meals, day_sequence_with_kind, day_meal_places = (
            self._recommend_meals(
                normalized,
                city_catalog,
                day_place_map,
                day_slot_places,
                include_alternatives=include_alternatives,
                fixed_meals=fixed_meals,
                used_template_keys=used_template_keys,
            )
        )
        day_duration_warnings = self._build_day_duration_warnings(
            day_place_map_with_meals, accommodation_recommendation, request=normalized
        )
        if include_weather:
            # affected_items (indoor swap candidates) is only ever worth
            # computing when the response also carries items[].alternatives
            # - same gate include_alternatives already applies there and
            # to accommodation_alternatives. day_weekdays only exists in
            # this scope when include_alternatives is True (see above) -
            # the ternary's False branch never evaluates the True branch,
            # so referencing it here is safe even when include_alternatives
            # is False.
            swap_context = (
                WeatherSwapContext(
                    day_slot_places=day_slot_places,
                    day_areas=day_areas,
                    feedback_signals=feedback_signals,
                    day_weekdays=day_weekdays,
                    localize_place_name=self._localize_place_name,
                    localize_area=self._localize_area,
                    resolve_item_category=self._resolve_item_category,
                    build_note=self._build_note,
                )
                if include_alternatives
                else None
            )
            weather_alerts, weather_status = self._build_weather_report(
                normalized, day_place_map, city_catalog, swap_context=swap_context
            )
        else:
            weather_alerts, weather_status = [], []
        day_travel = self._build_day_travel(
            day_sequence_with_kind, stay_plan, city=normalized.city, days=normalized.days
        )
        items, meal_recommendations = self._attach_reasons(
            request=normalized,
            items=items,
            day_slot_places=day_slot_places,
            meal_recommendations=meal_recommendations,
            day_meal_places=day_meal_places,
            accommodation=accommodation_recommendation,
            weather_alerts=weather_alerts,
            feedback_signals=feedback_signals,
        )
        day_summaries = self._build_day_summaries(
            request=normalized,
            day_place_map=day_place_map,
            day_travel=day_travel,
        )
        # "숙소가 없으면(좌표/후보 없음) 빈 리스트" - a single stay that
        # resolved to no accommodation at all (empty/coordinate-less pool)
        # surfaces as accommodation_stays=[], not a length-1 list of an
        # all-None entry, even though stay_plan itself (used above for
        # day_travel/day_duration_warnings) always has at least one entry.
        displayed_stays = stay_plan if any(plan.accommodation is not None for plan in stay_plan) else []

        return RuleItineraryResponse(
            continent=city_catalog.continent,
            country=city_catalog.country,
            city=city_catalog.city,
            travelers=normalized.travelers,
            nights=normalized.nights,
            days=normalized.days,
            budget_band=normalized.budget_band,
            concepts=normalized.concepts,
            style=normalized.style,
            companion_type=normalized.companion_type,
            featured_video=city_catalog.featured_video,
            items=items,
            day_duration_warnings=day_duration_warnings,
            closed_day_exclusions=closed_day_exclusions,
            weather_alerts=weather_alerts,
            weather_status=weather_status,
            accommodation_recommendation=_hide_accommodation_price(accommodation_recommendation),
            accommodation_alternatives=[
                _hide_accommodation_price(accommodation) for accommodation in accommodation_alternatives
            ],
            accommodation_stays=[
                AccommodationStay(
                    stay_index=plan.stay_index,
                    start_night=plan.start_night,
                    nights=plan.nights,
                    day_numbers=plan.day_numbers,
                    accommodation=_hide_accommodation_price(plan.accommodation),
                    alternatives=[_hide_accommodation_price(a) for a in plan.alternatives],
                )
                for plan in displayed_stays
            ],
            accommodation_split_note=accommodation_split_note,
            meal_recommendations=meal_recommendations,
            estimated_cost=estimate_trip_cost_range(
                (place for places in day_place_map.values() for place in places),
                accommodation_recommendation,
                travelers=normalized.travelers,
                nights=normalized.nights,
            ),
            day_travel=day_travel,
            transport_by_day=normalized.transport_by_day,
            arrival_period=normalized.arrival_period,
            departure_period=normalized.departure_period,
            include_breakfast=normalized.include_breakfast,
            day_summaries=day_summaries,
        )

    def _plan_accommodation_stays(
        self,
        request: NormalizedRuleRequest,
        city_catalog: CityPlaceCatalog,
        day_place_map: dict[int, list[PlaceData]],
        *,
        fixed_accommodation_id: str | None = None,
        stay_nights: list[int] | None = None,
        stay_accommodation_ids: list[str | None] | None = None,
    ) -> tuple[list[StayAccommodationPlan], str | None]:
        """Resolves _assemble_response's accommodation plan - one stay
        (the pre-split behavior) unless recalculate() supplied an explicit
        stay_nights (already validated against allowed_partitions by
        services.recalculate.validate_stay_plan_request) or
        request.accommodation_split asked for "two"/"auto" (see
        services/accommodation_split.select_stay_plan for that search).
        fixed_accommodation_id is recalculate()'s legacy accommodation_id,
        always pinning the first stay - see RuleItineraryRecalculateRequest.

        request.nights == 0 is a day trip (#140) - there's no night to
        stay anywhere, so no accommodation is ever recommended regardless
        of accommodation_split. recalculate() already rejects
        fixed_accommodation_id/stay_nights/stay_accommodation_ids for a
        day trip before this is ever called (see validate_stay_plan_request
        and recalculate()'s own accommodation_id check), so this is the
        only branch a day trip ever takes here.
        """
        if request.nights == 0:
            return [], "당일치기 일정이라 숙소를 추천하지 않아요."

        accommodations = load_city_accommodations(city_catalog.city)

        if stay_nights is not None:
            partition = tuple(stay_nights)
            windows = build_stay_windows(partition, request.days)
            forced_ids: list[str | None] = (
                list(stay_accommodation_ids) if stay_accommodation_ids is not None else [None] * len(partition)
            )
            if fixed_accommodation_id is not None:
                forced_ids[0] = fixed_accommodation_id
            stay_plan = resolve_stay_accommodations(
                windows,
                accommodations=accommodations,
                request=request,
                city_catalog=city_catalog,
                day_place_map=day_place_map,
                forced_ids=forced_ids,
                require_distinct=False,
            )
            return stay_plan, None

        return select_stay_plan(
            split_mode=request.accommodation_split,
            nights=request.nights,
            days=request.days,
            accommodations=accommodations,
            request=request,
            city_catalog=city_catalog,
            day_place_map=day_place_map,
            transport_by_day=request.transport_by_day,
            city=request.city,
            forced_first_id=fixed_accommodation_id,
        )

    def compare_transport(self, request: RuleItineraryRequest) -> RuleTransportComparisonResponse:
        """"What if every day used transit/car instead" - re-runs generate()
        once for the actual request and once per differing uniform-mode
        scenario (see compare_transport.scenarios_to_compare), all with
        include_weather=False so the forecast API is never called more
        than the single time a plain /generate call would make (here:
        zero times, since this endpoint never shows weather at all).
        Input validation (transport_by_day length, arrival/departure
        feasibility) is whatever generate()/normalize_rule_request already
        enforces - nothing comparison-specific is added."""
        return build_transport_comparison(request, generate=self._generate_for_comparison)

    def _generate_for_comparison(self, request: RuleItineraryRequest) -> RuleItineraryResponse:
        return self.generate(request, include_weather=False, include_alternatives=False)

    def _normalize_request(self, request: RuleItineraryRequest) -> NormalizedRuleRequest:
        return normalize_rule_request(request)

    def _normalize_duration(
        self,
        *,
        nights: int | None,
        days: int | None,
        duration_label: str | None,
    ) -> tuple[int, int]:
        return normalize_duration(nights=nights, days=days, duration_label=duration_label)

    def _normalize_budget(self, budget_value: int | None, budget_band: str | None) -> str:
        return normalize_budget(budget_value, budget_band)

    def _build_items(
        self,
        request: NormalizedRuleRequest,
        city_catalog: CityPlaceCatalog,
        *,
        # POST /rule-itinerary/recalculate's pinned (day_number, time_slot)
        # -> PlaceData map (see services/recalculate.build_fixed_slots_lookup,
        # which validates and builds this before calling in - every allowed
        # slot of every day is guaranteed present). None (generate()'s only
        # caller) reproduces the exact original behavior: only the
        # selection step (_pick_full_day_place / _pick_places_for_day /
        # _refine_day_with_next_place_lookahead) is skipped when this is
        # given - the day loop otherwise replays unchanged (_pick_day_area,
        # item construction, used_ids/used_day_areas bookkeeping), so a
        # fixed_slots that reproduces generate()'s own picks reproduces its
        # exact output (see Done-when #2 in local_only/reports/
        # recalculate_endpoint.md).
        fixed_slots: dict[tuple[int, str], PlaceData] | None = None,
        # 이 일정(본 일정 항목 + 식사 추천) 전체가 공유하는, 이미 쓴
        # 설명 문장 틀 집합 - generate()/recalculate()가 만들어 이
        # 메서드와 _assemble_response(-> _recommend_meals)에 같은
        # 객체를 넘긴다. None(직접 호출하는 기존 테스트 등)이면 이
        # 메서드 안에서만 쓰고 버릴 집합을 새로 만든다.
        used_template_keys: set[str] | None = None,
    ) -> tuple[
        list[RuleItineraryItem],
        dict[int, list[PlaceData]],
        list[RuleClosedDayExclusion],
        dict[int, dict[str, PlaceData]],
        dict[str, PlaceFeedbackSignal],
        dict[int, str | None],
    ]:
        # Restaurants (food-tagged, meal_eligible) are excluded from the
        # 3-slot activity competition entirely, not merely de-preferred -
        # they're recommended independently per day instead (see
        # _recommend_meals), same separation as accommodation_recommendation
        # never appearing in items. Removing food only from
        # SLOT_CATEGORY_PREFERENCE's preference-match bonus isn't enough on
        # its own: a food place can still win a slot on base_score/
        # coordinate-continuity alone, so it has to be dropped from the
        # candidate pool here too. A food-tagged place that ISN'T
        # meal_eligible (e.g. a cafe/market unsuitable as a meal) is NOT
        # excluded here - see PlaceData.is_activity_candidate.
        #
        # is_main_pool_member additionally drops an "alternate"-tier place
        # (PR-A's place expansion) unless the request's concepts promote it
        # via theme_tags - see place_pool.py. Every place without
        # mvp_tier="alternate" passes this unchanged, same as before.
        scored_places = sorted(
            [
                place
                for place in city_catalog.places
                if place.is_active and place.is_activity_candidate and is_main_pool_member(place, request)
            ],
            key=lambda place: self._base_score(place, request),
            reverse=True,
        )

        area_scores = self._group_area_scores(scored_places, request)
        preferred_areas = self._preferred_area_order(request=request, area_scores=area_scores)
        feedback_signals = load_place_feedback_signals([place.id for place in scored_places])
        used_ids: set[str] = set()
        used_day_areas: set[str] = set()
        # 이미 쓴 설명 문장 틀 집합 - note_generator가 같은 틀을 두 번
        # 고르지 않게 한다. 대안(다른 추천)은 이 집합을 공유하지 않는다
        # (_build_note 기본값 None).
        if used_template_keys is None:
            used_template_keys = set()
        items: list[RuleItineraryItem] = []
        day_place_map: dict[int, list[PlaceData]] = {}
        day_slot_places: dict[int, dict[str, PlaceData]] = {}
        # The day_area each day's slots were actually scored against (see
        # preferred_area_match_bonus) - a day's winning picks don't
        # necessarily land IN this area, so it can't be reconstructed
        # after the fact from the picks themselves. Exists purely for
        # slot_alternatives.py to re-score candidates with the same
        # context the real picks got; nothing in this method's own logic
        # reads it back.
        day_areas: dict[int, str | None] = {}
        closed_day_exclusions: list[RuleClosedDayExclusion] = []
        seen_exclusion_keys: set[tuple[int, str]] = set()
        full_day_used = False

        for day_number in range(1, request.days + 1):
            day_weekday = self._day_weekday(request, day_number)
            day_date = self._day_date(request, day_number)
            slot_rules = day_slot_rules(
                arrival_period=request.arrival_period,
                departure_period=request.departure_period,
                days=request.days,
                day_number=day_number,
            )
            if fixed_slots is None:
                # Full-day places occupy every slot, so they only make sense
                # on a day where every slot is actually open - see
                # RuleItineraryRequest.arrival_period/departure_period.
                full_day_place = self._pick_full_day_place(
                    scored_places=scored_places,
                    request=request,
                    used_ids=used_ids,
                    day_number=day_number,
                    allow_full_day=not full_day_used and len(slot_rules.allowed_slots) == len(TIME_SLOTS),
                    day_weekday=day_weekday,
                    day_date=day_date,
                    closed_day_exclusions=closed_day_exclusions,
                    seen_exclusion_keys=seen_exclusion_keys,
                )
                day_fixed_places: dict[str, PlaceData] | None = None
            else:
                # build_fixed_slots_lookup already validated that a day's
                # pinned places are either all distinct or (only possible
                # when the day has exactly 3 allowed slots) all the same
                # place - full-day recognition here is a pure structural
                # match on that already-validated pattern, not a re-scoring
                # decision (no full_day_used/allow_full_day gating - the
                # caller already decided this, recalculate() never second-
                # guesses which/how many days get to be full-day).
                day_fixed_places = {
                    slot: fixed_slots[(day_number, slot)] for slot in slot_rules.allowed_slots
                }
                distinct_fixed_places = {place.id: place for place in day_fixed_places.values()}
                full_day_place = (
                    next(iter(distinct_fixed_places.values()))
                    if len(distinct_fixed_places) == 1 and len(day_fixed_places) == 3
                    else None
                )
            if full_day_place is not None:
                for slot in TIME_SLOTS:
                    items.append(
                        RuleItineraryItem(
                            day_number=day_number,
                            time_slot=slot,
                            place_id=full_day_place.id,
                            place_name=self._localize_place_name(full_day_place),
                            category=(
                                full_day_place.activity_type_codes[0]
                                if full_day_place.activity_type_codes
                                else "activity"
                            ),
                            area=self._localize_area(full_day_place.area),
                            notes=self._build_note(
                                place=full_day_place,
                                request=request,
                                time_slot=slot,
                                day_number=day_number,
                                day_area=full_day_place.area,
                                previous_place=full_day_place if slot != "morning" else None,
                                used_template_keys=used_template_keys,
                            ),
                            # Every slot is the same place on a full-day
                            # itinerary item, so there's no real transition
                            # to report - see RuleItineraryItem's docstring.
                            travel_minutes_from_previous=None,
                            average_cost_krw=full_day_place.average_cost_krw,
                            booking=full_day_place.booking,
                            latitude=full_day_place.latitude,
                            longitude=full_day_place.longitude,
                        )
                    )
                used_ids.add(full_day_place.id)
                day_place_map[day_number] = [full_day_place]
                day_slot_places[day_number] = {slot: full_day_place for slot in TIME_SLOTS}
                day_areas[day_number] = full_day_place.area
                full_day_used = True
                continue

            previous_day_area = day_areas.get(day_number - 1)
            day_area = self._pick_day_area(
                request, preferred_areas, scored_places, used_ids, used_day_areas, previous_day_area
            )
            if day_area:
                used_day_areas.add(day_area)
            day_areas[day_number] = day_area

            if fixed_slots is None:
                slot_places = self._pick_places_for_day(
                    scored_places=scored_places,
                    request=request,
                    day_number=day_number,
                    used_ids=used_ids,
                    day_area=day_area,
                    feedback_signals=feedback_signals,
                    day_weekday=day_weekday,
                    day_date=day_date,
                    closed_day_exclusions=closed_day_exclusions,
                    seen_exclusion_keys=seen_exclusion_keys,
                    allowed_slots=slot_rules.allowed_slots,
                )
                slot_places = self._refine_day_with_next_place_lookahead(
                    slot_places,
                    scored_places=scored_places,
                    request=request,
                    day_number=day_number,
                    used_ids=used_ids,
                    day_area=day_area,
                    feedback_signals=feedback_signals,
                    day_weekday=day_weekday,
                    day_date=day_date,
                )
            else:
                # day_fixed_places was built above from slot_rules.allowed_slots
                # (TIME_SLOTS order already), so this list is already in the
                # same order _pick_places_for_day/_refine_day_with_next_place_
                # lookahead would have produced it in.
                slot_places = [(slot, day_fixed_places[slot]) for slot in slot_rules.allowed_slots]
                for _, place in slot_places:
                    used_ids.add(place.id)

            day_places = [place for _, place in slot_places]
            for index, (slot, chosen) in enumerate(slot_places):
                previous_place = slot_places[index - 1][1] if index > 0 else None
                main_category = self._resolve_item_category(chosen, request)
                travel_minutes_from_previous = (
                    estimate_travel_minutes_between(previous_place, chosen) if previous_place is not None else None
                )
                items.append(
                    RuleItineraryItem(
                        day_number=day_number,
                        time_slot=slot,
                        place_id=chosen.id,
                        place_name=self._localize_place_name(chosen),
                        category=main_category,
                        area=self._localize_area(chosen.area),
                        notes=self._build_note(
                            place=chosen,
                            request=request,
                            time_slot=slot,
                            day_number=day_number,
                            day_area=day_area,
                            previous_place=previous_place,
                            used_template_keys=used_template_keys,
                        ),
                        travel_minutes_from_previous=travel_minutes_from_previous,
                        average_cost_krw=chosen.average_cost_krw,
                        booking=chosen.booking,
                        latitude=chosen.latitude,
                        longitude=chosen.longitude,
                    )
                )

            if day_places:
                day_place_map[day_number] = day_places
                day_slot_places[day_number] = dict(slot_places)

        return items, day_place_map, closed_day_exclusions, day_slot_places, feedback_signals, day_areas

    def _pick_places_for_day(
        self,
        *,
        scored_places: list[PlaceData],
        request: NormalizedRuleRequest,
        day_number: int,
        used_ids: set[str],
        day_area: str | None,
        feedback_signals: dict[str, PlaceFeedbackSignal] | None,
        day_weekday: int | None,
        closed_day_exclusions: list[RuleClosedDayExclusion] | None,
        seen_exclusion_keys: set[tuple[int, str]] | None,
        allowed_slots: list[str],
        day_date: date | None = None,
    ) -> list[tuple[str, PlaceData]]:
        """Greedy first pass: one slot at a time, in allowed_slots order
        (a subset of morning -> afternoon -> evening - see
        RuleItineraryRequest.arrival_period/departure_period).
        previous_place is known at this point (the prior slot in this same
        pass); next_place never is - the slot loop can't know what a
        later slot will hold before picking it. That's what
        _refine_day_with_next_place_lookahead() is for, run afterward once
        the whole day is confirmed.
        """
        slot_places: list[tuple[str, PlaceData]] = []
        for slot in allowed_slots:
            previous_place = slot_places[-1][1] if slot_places else None
            chosen = self._pick_place_for_slot(
                scored_places=scored_places,
                request=request,
                time_slot=slot,
                day_number=day_number,
                used_ids=used_ids,
                preferred_area=day_area,
                previous_place=previous_place,
                feedback_signals=feedback_signals,
                day_weekday=day_weekday,
                day_date=day_date,
                closed_day_exclusions=closed_day_exclusions,
                seen_exclusion_keys=seen_exclusion_keys,
            )
            if chosen is None:
                continue
            used_ids.add(chosen.id)
            slot_places.append((slot, chosen))
        return slot_places

    def _is_open_on_day(
        self, place: PlaceData, day_weekday: int | None, day_date: date | None = None
    ) -> bool:
        """Silent (no exclusion-recording) closed-day/season check for the
        speculative re-scoring below - unlike _select_first_open_candidate(),
        this evaluates candidates that mostly never end up placed, so it
        must not add closed_day_exclusions noise implying a real attempt.
        day_date=None (every pre-existing caller) never excludes on season -
        see place_pool.is_in_season."""
        if not is_in_season(place, day_date):
            return False
        if day_weekday is None:
            return True
        return not is_confirmed_closed_on(place.closed_days, day_weekday)

    def _refine_day_with_next_place_lookahead(
        self,
        slot_places: list[tuple[str, PlaceData]],
        *,
        scored_places: list[PlaceData],
        request: NormalizedRuleRequest,
        day_number: int,
        used_ids: set[str],
        day_area: str | None,
        feedback_signals: dict[str, PlaceFeedbackSignal] | None,
        day_weekday: int | None,
        day_date: date | None = None,
    ) -> list[tuple[str, PlaceData]]:
        """2nd pass over an already-greedily-placed day: re-score each slot
        (except the day's last, which has no next place) against its now-
        confirmed previous AND next place, and swap in a clearly-better
        unused candidate if one exists (see REFINEMENT_SCORE_MARGIN). This
        is the "refine after the fact" approach recommended for exposing
        next_place-aware scoring without restructuring the greedy slot
        loop into a lookahead search.
        """
        if len(slot_places) < 2:
            return slot_places  # no next_place context exists with 0-1 slots

        for index, (slot, current_place) in enumerate(slot_places):
            if index + 1 >= len(slot_places):
                continue  # day's last slot has no next place to look ahead to

            previous_place = slot_places[index - 1][1] if index > 0 else None
            next_place = slot_places[index + 1][1]

            current_score = self._slot_score(
                place=current_place,
                request=request,
                time_slot=slot,
                day_number=day_number,
                preferred_area=day_area,
                previous_place=previous_place,
                next_place=next_place,
                community_signal=(feedback_signals or {}).get(current_place.id),
            )

            available = [
                place
                for place in scored_places
                if place.id not in used_ids and self._is_open_on_day(place, day_weekday, day_date)
            ]
            if not available:
                continue

            best_candidate = max(
                available,
                key=lambda place: self._slot_score(
                    place=place,
                    request=request,
                    time_slot=slot,
                    day_number=day_number,
                    preferred_area=day_area,
                    previous_place=previous_place,
                    next_place=next_place,
                    community_signal=(feedback_signals or {}).get(place.id),
                ),
            )
            best_score = self._slot_score(
                place=best_candidate,
                request=request,
                time_slot=slot,
                day_number=day_number,
                preferred_area=day_area,
                previous_place=previous_place,
                next_place=next_place,
                community_signal=(feedback_signals or {}).get(best_candidate.id),
            )

            if best_score > current_score + REFINEMENT_SCORE_MARGIN:
                used_ids.discard(current_place.id)
                used_ids.add(best_candidate.id)
                slot_places[index] = (slot, best_candidate)

        return slot_places

    def _day_weekday(self, request: NormalizedRuleRequest, day_number: int) -> int | None:
        """0=Monday ... 6=Sunday for this day_number, or None if the
        request has no start_date (closed-day exclusion never triggers
        without it - see RuleItineraryRequest.start_date)."""
        if request.start_date is None:
            return None
        return (request.start_date + timedelta(days=day_number - 1)).weekday()

    def _day_date(self, request: NormalizedRuleRequest, day_number: int) -> date | None:
        """Calendar date for this day_number, or None if the request has
        no start_date (season filtering never triggers without it - same
        rule as _day_weekday/closed-day exclusion, see
        place_pool.is_in_season)."""
        if request.start_date is None:
            return None
        return request.start_date + timedelta(days=day_number - 1)

    def _select_first_open_candidate(
        self,
        *,
        ranked_candidates: list[PlaceData],
        day_number: int,
        day_weekday: int | None,
        closed_day_exclusions: list[RuleClosedDayExclusion] | None,
        seen_exclusion_keys: set[tuple[int, str]] | None,
        day_date: date | None = None,
    ) -> PlaceData | None:
        """Returns the highest-ranked candidate that is in season for
        day_date (see place_pool.is_in_season) and isn't confirmed closed
        on day_weekday, skipping (and, for closed days only, recording)
        any ineligible ones ahead of it. day_date=None (every caller
        before season filtering existed) never excludes on season, same
        spirit as day_weekday=None never excluding on closed days - with
        both None this reproduces the original no-op passthrough to
        ranked_candidates[0] exactly."""
        for candidate in ranked_candidates:
            if not is_in_season(candidate, day_date):
                continue
            if day_weekday is None:
                return candidate
            if not is_confirmed_closed_on(candidate.closed_days, day_weekday):
                return candidate

            key = (day_number, candidate.id)
            if closed_day_exclusions is not None and seen_exclusion_keys is not None and key not in seen_exclusion_keys:
                seen_exclusion_keys.add(key)
                place_name = self._localize_place_name(candidate)
                closed_day_exclusions.append(
                    RuleClosedDayExclusion(
                        day_number=day_number,
                        place_name=place_name,
                        message=resolve_particles(
                            f"{place_name}은(는) {WEEKDAY_LABEL_KO[day_weekday]}에 휴무로 확인되어 "
                            f"{day_number}일차 일정에서 제외했어요."
                        ),
                    )
                )
        return None

    def _build_day_duration_warnings(
        self,
        day_place_map: dict[int, list[PlaceData]],
        accommodation: AccommodationData | None = None,
        *,
        request: NormalizedRuleRequest | None = None,
    ) -> list[RuleDayDurationWarning]:
        """Uses the first stay's accommodation for every day (see
        _assemble_response's caller) rather than each day's own start/end
        stay - unlike _build_day_travel, this isn't one of this feature's
        required generalizations (scope: _build_day_travel only), so a day
        governed by a later stay can warn using the wrong accommodation's
        distance. Listed as a known limitation in this feature's report,
        left for a follow-up rather than risking this threshold's existing
        behavior/tests for every pre-split caller."""
        threshold_minutes = DAY_DURATION_WARNING_THRESHOLD_HOURS * 60
        warnings: list[RuleDayDurationWarning] = []
        for day_number, places in sorted(day_place_map.items()):
            mode = (
                request.transport_by_day[day_number - 1]
                if request is not None and request.transport_by_day is not None
                else None
            )
            city = request.city if request is not None else None
            total_minutes = estimate_day_total_minutes(places, accommodation, mode=mode, city=city)
            if total_minutes > threshold_minutes:
                warnings.append(
                    RuleDayDurationWarning(
                        day_number=day_number,
                        estimated_total_minutes=total_minutes,
                        message=(
                            f"{day_number}일차 예상 총 소요시간이 약 {total_minutes / 60:.1f}시간으로 "
                            f"{DAY_DURATION_WARNING_THRESHOLD_HOURS}시간이 넘어요. 장소를 줄이는 걸 추천해요."
                        ),
                    )
                )
        return warnings

    def _build_weather_report(
        self,
        request: NormalizedRuleRequest,
        day_place_map: dict[int, list[PlaceData]],
        city_catalog: CityPlaceCatalog,
        *,
        swap_context: WeatherSwapContext | None = None,
    ) -> tuple[list[RuleWeatherAlert], list[RuleDayWeatherStatus]]:
        return build_weather_report(
            request=request,
            day_place_map=day_place_map,
            city_catalog=city_catalog,
            weather_client=self.weather_client,
            swap_context=swap_context,
        )

    def _recommend_accommodation(
        self,
        request: NormalizedRuleRequest,
        city_catalog: CityPlaceCatalog,
        day_place_map: dict[int, list[PlaceData]],
        *,
        # recalculate()'s accommodation_id, already validated to exist in
        # this city's own accommodations list before this is called - when
        # set, scoring/ranking is skipped entirely and this exact stay is
        # returned (or None if somehow absent, which the upstream
        # validation already rules out in practice). None (generate()'s
        # only caller) reproduces the original behavior exactly.
        fixed_accommodation_id: str | None = None,
    ) -> AccommodationData | None:
        accommodations = load_city_accommodations(city_catalog.city)
        if fixed_accommodation_id is not None:
            return next((a for a in accommodations if a.id == fixed_accommodation_id), None)
        reference_point = compute_reference_point(day_place_map, city_catalog)
        # day_endpoints feeds Jeju-only accommodation_distance_score (see
        # policies/city/jeju.py) - a no-op for every other city, which has
        # no such scoring and keeps using reference_point alone.
        day_endpoints = compute_day_endpoints(day_place_map)
        return select_accommodation_recommendation(accommodations, request, reference_point, day_endpoints)

    def _recommend_accommodation_alternatives(
        self,
        request: NormalizedRuleRequest,
        city_catalog: CityPlaceCatalog,
        day_place_map: dict[int, list[PlaceData]],
        *,
        # recalculate()'s accommodation_id (see _recommend_accommodation) -
        # the alternatives are still the same ranking's top 3, just with
        # this one excluded instead of dropping ranked[0] (it might not
        # even be ranked[0] - the user could have picked any of the
        # alternatives generate() originally offered). None reproduces the
        # original ranked[1:4] behavior exactly (equivalent to excluding
        # ranked[0].id, since every accommodation's id is unique in the
        # ranking, but spelled out as the original slice rather than
        # relying on that equivalence, to keep generate()'s own path
        # untouched).
        exclude_id: str | None = None,
    ) -> list[AccommodationData]:
        """2nd-4th place of the exact same ranking _recommend_accommodation's
        pick (ranked[0]) comes from - see rank_accommodations. Recomputes
        load_city_accommodations/compute_reference_point/compute_day_endpoints
        independently from _recommend_accommodation (all three are pure
        functions of request/city_catalog/day_place_map, so this reproduces
        the exact same values deterministically rather than sharing object
        identity with it) - kept as a separate method rather than changing
        _recommend_accommodation's signature, so every existing caller/test
        of it is untouched. Naturally returns [] when the pool is empty or
        has only one candidate - no special-casing "no recommendation"."""
        accommodations = load_city_accommodations(city_catalog.city)
        reference_point = compute_reference_point(day_place_map, city_catalog)
        day_endpoints = compute_day_endpoints(day_place_map)
        ranked = rank_accommodations(accommodations, request, reference_point, day_endpoints)
        if exclude_id is not None:
            return [accommodation for accommodation in ranked if accommodation.id != exclude_id][:3]
        return ranked[1:4]

    # Boundary position (index into TIME_SLOTS) each meal sits at in the
    # day's point-in-day order - breakfast before everything (0), lunch
    # between morning/afternoon (1), dinner between afternoon/evening (2).
    # See _nearest_activity_before/_nearest_activity_after.
    _MEAL_BOUNDARY_INDEX: dict[str, int] = {"breakfast": 0, "lunch": 1, "dinner": 2}

    def _nearest_activity_before(self, slot_map: dict[str, PlaceData], boundary_index: int) -> PlaceData | None:
        """The closest activity place sitting before this meal's boundary,
        skipping slots this day doesn't actually have (empty due to
        arrival_period/departure_period, or rare candidate exhaustion) -
        e.g. dinner (boundary 2) falls back to morning if afternoon has no
        place. breakfast (boundary 0) always has nothing before it."""
        for slot in reversed(TIME_SLOTS[:boundary_index]):
            if slot in slot_map:
                return slot_map[slot]
        return None

    def _nearest_activity_after(self, slot_map: dict[str, PlaceData], boundary_index: int) -> PlaceData | None:
        """Same as _nearest_activity_before, searching forward - e.g.
        breakfast (boundary 0) anchors on the day's first actually-filled
        slot, whichever one that is."""
        for slot in TIME_SLOTS[boundary_index:]:
            if slot in slot_map:
                return slot_map[slot]
        return None

    def _build_day_sequence_with_kind(
        self,
        slot_map: dict[str, PlaceData],
        *,
        breakfast_place: PlaceData | None,
        lunch_place: PlaceData | None,
        dinner_place: PlaceData | None,
    ) -> list[tuple[PlaceData, Literal["place", "meal"]]]:
        """Point-in-day order: [breakfast] -> morning -> [lunch] ->
        afternoon -> [dinner] -> evening, skipping any slot this day
        doesn't have. A full-day place maps every slot to the same
        PlaceData (see _build_items) - it's only appended once (by id),
        right where its first slot falls, so it isn't triple-counted by
        _build_day_duration_warnings/_build_day_travel despite "occupying"
        all 3 nominal slots.
        """
        sequence: list[tuple[PlaceData, Literal["place", "meal"]]] = []
        if breakfast_place is not None:
            sequence.append((breakfast_place, "meal"))

        last_place_id: str | None = None
        for slot in TIME_SLOTS:
            place = slot_map.get(slot)
            if place is not None and place.id != last_place_id:
                sequence.append((place, "place"))
                last_place_id = place.id
            if slot == "morning" and lunch_place is not None:
                sequence.append((lunch_place, "meal"))
            if slot == "afternoon" and dinner_place is not None:
                sequence.append((dinner_place, "meal"))
        return sequence

    def _recommend_meals(
        self,
        request: NormalizedRuleRequest,
        city_catalog: CityPlaceCatalog,
        day_place_map: dict[int, list[PlaceData]],
        day_slot_places: dict[int, dict[str, PlaceData]],
        *,
        include_alternatives: bool = True,
        # POST /rule-itinerary/recalculate's optional, partial restaurant
        # pinning - see services/recalculate.build_fixed_meals_lookup and
        # RuleFixedMealSlot. None/empty (generate()'s own call) reproduces
        # the original behavior exactly: every meal is picked the normal
        # way via _pick_meal_place. A (day_number, meal_type) present here
        # skips that pick entirely and uses the given PlaceData directly -
        # same "accept the caller's placement as given" spirit as
        # _build_items's fixed_slots parameter.
        fixed_meals: dict[tuple[int, str], PlaceData] | None = None,
        # _build_items와 공유하는, 이미 쓴 설명 문장 틀 집합 - 식사
        # 추천(대안 제외)도 같은 틀을 반복하지 않게 한다. None이면
        # (직접 호출하는 기존 테스트 등) 중복 검사 없이 기존처럼
        # 동작한다.
        used_template_keys: set[str] | None = None,
    ) -> tuple[
        list[RuleMealRecommendation],
        dict[int, list[PlaceData]],
        dict[int, list[tuple[PlaceData, Literal["place", "meal"]]]],
        dict[int, dict[str, PlaceData]],
    ]:
        """Independent breakfast/lunch/dinner recommendation, one pass per
        day - same spirit as _recommend_accommodation() above (a pick made
        outside the morning/afternoon/evening slot competition), just
        repeated per day instead of once for the whole trip. Runs as its
        own pass over the already-built itinerary (day_place_map,
        day_slot_places) rather than inside _build_items()'s slot loop:
        food no longer competes for a slot (see SLOT_CATEGORY_PREFERENCE),
        so it doesn't belong in that loop at all any more - this replaces
        the old post-hoc food-guarantee swap that used to live there.

        Two passes: the day loop below only *selects* each meal (via
        _pick_meal_place or fixed_meals) - alternatives are computed in a
        second pass afterward (see pending_meals/_PendingMeal), once every
        day's every meal is final, so a meal's alternatives can never
        include a restaurant this trip ends up using elsewhere, regardless
        of whether that other meal was picked earlier or later than this
        one.

        Point-in-day order is [breakfast] -> morning -> [lunch] ->
        afternoon -> [dinner] -> evening - see
        _build_day_sequence_with_kind. Each meal anchors on the nearest
        slot actually filled that day (day_slot_places), not a fixed
        index - a day with a restricted/empty slot (arrival_period,
        departure_period) must not silently shift every later slot's
        place into the wrong meal's "previous"/"next".

        Returns (meal_recommendations, day_place_map_with_meals,
        day_sequence_with_kind, day_meal_places). The second is
        day_place_map with the actually-chosen meals spliced in at their
        point-in-day position, for _build_day_duration_warnings() to size
        the day's total time correctly (an unaccounted meal would
        otherwise look shorter than it really is). The original
        day_place_map (without meals) is still what every other caller
        (weather alerts, the accommodation reference point above) uses.
        The third is the same point-in-day sequence tagged with each
        entry's kind, for _build_day_travel(). The fourth maps each day's
        chosen meal PlaceData by meal_type, for _attach_reasons().
        """
        scored_places = sorted(
            [place for place in city_catalog.places if place.is_active],
            key=lambda place: self._base_score(place, request),
            reverse=True,
        )
        # Restaurants must never repeat across days/meals within the same
        # trip, and must never collide with an already-placed activity
        # place - seed this from every activity place already in the
        # itinerary, then grow it as meals get picked below. Every
        # fixed_meals restaurant is reserved here too, *before* any meal
        # (fixed or freely picked, in any day) is actually processed below
        # - a day 1 dinner picked before day 2's fixed breakfast is
        # iterated must still never collide with it.
        used_ids: set[str] = {place.id for places in day_place_map.values() for place in places}
        if fixed_meals:
            used_ids |= {place.id for place in fixed_meals.values()}

        meal_recommendations: list[RuleMealRecommendation] = []
        # Selection-pass output, consumed by the alternatives pass below
        # (after this day loop, once `used_ids` has every day's every meal
        # in it) - see _PendingMeal.
        pending_meals: list[_PendingMeal] = []
        day_place_map_with_meals: dict[int, list[PlaceData]] = {}
        # Same point-in-day order as day_place_map_with_meals above, but
        # tagged with each entry's kind ("place" vs "meal") so
        # _build_day_travel can label travel legs without re-deriving the
        # splice position - see _build_day_sequence_with_kind.
        day_sequence_with_kind: dict[int, list[tuple[PlaceData, Literal["place", "meal"]]]] = {}
        # day_number -> {"breakfast"/"lunch"/"dinner": PlaceData} - lets a
        # later pass (see RuleItineraryService._attach_reasons) look up the
        # PlaceData behind an already-built RuleMealRecommendation without
        # re-picking it.
        day_meal_places: dict[int, dict[str, PlaceData]] = {}

        # Iterates every day in the request, not just the days that ended
        # up with an entry in day_place_map: a day where the activity-slot
        # loop somehow placed nothing at all (candidate pool exhaustion, or
        # a fully-restricted arrival/departure day) should still get its
        # own meal consideration rather than silently having none at all.
        for day_number in range(1, request.days + 1):
            day_places = day_place_map.get(day_number, [])
            slot_map = day_slot_places.get(day_number, {})
            day_weekday = self._day_weekday(request, day_number)
            day_area = day_places[0].area if day_places else None
            slot_rules = day_slot_rules(
                arrival_period=request.arrival_period,
                departure_period=request.departure_period,
                days=request.days,
                day_number=day_number,
            )

            breakfast_place = None
            if request.include_breakfast and slot_rules.breakfast_allowed:
                breakfast_next = self._nearest_activity_after(slot_map, self._MEAL_BOUNDARY_INDEX["breakfast"])
                fixed_breakfast = fixed_meals.get((day_number, "breakfast")) if fixed_meals else None
                breakfast_place = (
                    fixed_breakfast
                    if fixed_breakfast is not None
                    else self._pick_meal_place(
                        previous_place=None,
                        next_place=breakfast_next,
                        day_area=day_area,
                        city=request.city,
                        scored_places=scored_places,
                        request=request,
                        used_ids=used_ids,
                        day_number=day_number,
                        day_weekday=day_weekday,
                        extra_filter=is_breakfast_candidate,
                    )
                )
                if breakfast_place is not None:
                    used_ids.add(breakfast_place.id)
                    pending_meals.append(
                        _PendingMeal(
                            place=breakfast_place,
                            meal_type="breakfast",
                            day_number=day_number,
                            day_area=day_area,
                            previous_place=None,
                            next_place=breakfast_next,
                            extra_filter=is_breakfast_candidate,
                        )
                    )

            lunch_place = None
            if slot_rules.lunch_allowed:
                lunch_previous = self._nearest_activity_before(slot_map, self._MEAL_BOUNDARY_INDEX["lunch"])
                lunch_next = self._nearest_activity_after(slot_map, self._MEAL_BOUNDARY_INDEX["lunch"])
                fixed_lunch = fixed_meals.get((day_number, "lunch")) if fixed_meals else None
                lunch_place = (
                    fixed_lunch
                    if fixed_lunch is not None
                    else self._pick_meal_place(
                        previous_place=lunch_previous,
                        next_place=lunch_next,
                        day_area=day_area,
                        city=request.city,
                        scored_places=scored_places,
                        request=request,
                        used_ids=used_ids,
                        day_number=day_number,
                        day_weekday=day_weekday,
                    )
                )
                if lunch_place is not None:
                    used_ids.add(lunch_place.id)
                    pending_meals.append(
                        _PendingMeal(
                            place=lunch_place,
                            meal_type="lunch",
                            day_number=day_number,
                            day_area=day_area,
                            previous_place=lunch_previous,
                            next_place=lunch_next,
                            extra_filter=None,
                        )
                    )

            dinner_place = None
            if slot_rules.dinner_allowed:
                dinner_previous = self._nearest_activity_before(slot_map, self._MEAL_BOUNDARY_INDEX["dinner"])
                dinner_next = self._nearest_activity_after(slot_map, self._MEAL_BOUNDARY_INDEX["dinner"])
                fixed_dinner = fixed_meals.get((day_number, "dinner")) if fixed_meals else None
                dinner_place = (
                    fixed_dinner
                    if fixed_dinner is not None
                    else self._pick_meal_place(
                        previous_place=dinner_previous,
                        next_place=dinner_next,
                        day_area=day_area,
                        city=request.city,
                        scored_places=scored_places,
                        request=request,
                        used_ids=used_ids,
                        day_number=day_number,
                        day_weekday=day_weekday,
                    )
                )
                if dinner_place is not None:
                    used_ids.add(dinner_place.id)
                    pending_meals.append(
                        _PendingMeal(
                            place=dinner_place,
                            meal_type="dinner",
                            day_number=day_number,
                            day_area=day_area,
                            previous_place=dinner_previous,
                            next_place=dinner_next,
                            extra_filter=None,
                        )
                    )

            meal_places_for_day = {
                meal_type: place
                for meal_type, place in (
                    ("breakfast", breakfast_place),
                    ("lunch", lunch_place),
                    ("dinner", dinner_place),
                )
                if place is not None
            }
            if meal_places_for_day:
                day_meal_places[day_number] = meal_places_for_day

            sequence_with_kind = self._build_day_sequence_with_kind(
                slot_map,
                breakfast_place=breakfast_place,
                lunch_place=lunch_place,
                dinner_place=dinner_place,
            )
            if sequence_with_kind:
                day_sequence_with_kind[day_number] = sequence_with_kind
                day_place_map_with_meals[day_number] = [place for place, _ in sequence_with_kind]

        # Alternatives pass - only now, after every day's every meal is
        # picked (fixed or free), is `used_ids` the trip's final confirmed
        # set (every activity place + every meal's restaurant, this one
        # included). Computing alternatives any earlier (e.g. inline in the
        # day loop above, as this used to do) would let a meal picked
        # *later* - the same day's dinner while scoring lunch, or any meal
        # on a later day - leak into an earlier meal's alternatives, since
        # that restaurant hadn't been reserved into used_ids yet.
        for pending in pending_meals:
            alternatives: list[PlaceData] = []
            if include_alternatives:
                alternatives = self._meal_alternatives_for(
                    selected=pending.place,
                    previous_place=pending.previous_place,
                    next_place=pending.next_place,
                    day_area=pending.day_area,
                    city=request.city,
                    scored_places=scored_places,
                    request=request,
                    used_ids=used_ids,
                    day_number=pending.day_number,
                    day_weekday=self._day_weekday(request, pending.day_number),
                    extra_filter=pending.extra_filter,
                )
            meal_recommendations.append(
                self._build_meal_recommendation(
                    place=pending.place,
                    meal_type=pending.meal_type,
                    request=request,
                    day_number=pending.day_number,
                    day_area=pending.day_area,
                    previous_place=pending.previous_place,
                    alternatives=alternatives,
                    used_template_keys=used_template_keys,
                )
            )

        return meal_recommendations, day_place_map_with_meals, day_sequence_with_kind, day_meal_places

    # Combined chronological order of everything a day can hold - mirrors
    # _build_day_sequence_with_kind's own ordering exactly, so "is this
    # entry the day's first one" can be answered from day_slot_places/
    # day_meal_places alone, without re-deriving the splice logic and
    # without the ambiguity a full-day place's PlaceData being the same
    # Python object for 3 slots would otherwise cause (see _attach_reasons).
    _DAY_ORDER_KEYS: tuple[str, ...] = ("breakfast", "morning", "lunch", "afternoon", "dinner", "evening")
    _MEAL_TYPES = frozenset({"breakfast", "lunch", "dinner"})

    def _first_present_day_key(
        self,
        day_number: int,
        *,
        day_slot_places: dict[int, dict[str, PlaceData]],
        day_meal_places: dict[int, dict[str, PlaceData]],
    ) -> str | None:
        slot_map = day_slot_places.get(day_number, {})
        meal_map = day_meal_places.get(day_number, {})
        for key in self._DAY_ORDER_KEYS:
            present = key in meal_map if key in self._MEAL_TYPES else key in slot_map
            if present:
                return key
        return None

    def _attach_reasons(
        self,
        *,
        request: NormalizedRuleRequest,
        items: list[RuleItineraryItem],
        day_slot_places: dict[int, dict[str, PlaceData]],
        meal_recommendations: list[RuleMealRecommendation],
        day_meal_places: dict[int, dict[str, PlaceData]],
        accommodation: AccommodationData | None,
        weather_alerts: list[RuleWeatherAlert],
        feedback_signals: dict[str, PlaceFeedbackSignal],
    ) -> tuple[list[RuleItineraryItem], list[RuleMealRecommendation]]:
        """Fact-based reason tags (see reasons.py) attached as a final pass
        over the already-built, already-selected items/meals - this never
        changes which place was chosen for a slot, only annotates it, so it
        has to run after every other pass (weather alerts, the
        accommodation pick) it draws facts from is itself finished.

        Candidates are built per place first (reasons.build_*_reason_candidates),
        then capped/deduped per day in one call to reasons.select_day_reasons
        - the day-wide "don't repeat the same label more than twice" rule
        needs every place's full candidate list up front, not a running
        per-place decision. Items and meals for a day are walked together
        in _DAY_ORDER_KEYS order (breakfast/morning/lunch/afternoon/dinner/
        evening) - each key names at most one item (by time_slot) or one
        meal (by meal_type), so this is an unambiguous merge even for a
        full-day place, whose 3 RuleItineraryItem entries share the same
        underlying PlaceData but are still 3 distinct objects to annotate.
        """
        rain_alert_days = {alert.day_number for alert in weather_alerts}

        items_by_day_slot: dict[int, dict[str, RuleItineraryItem]] = {}
        for item in items:
            items_by_day_slot.setdefault(item.day_number, {})[item.time_slot] = item

        meals_by_day_type: dict[int, dict[str, RuleMealRecommendation]] = {}
        for meal in meal_recommendations:
            meals_by_day_type.setdefault(meal.day_number, {})[meal.meal_type] = meal

        reasons_by_item_id: dict[int, list[RuleReason]] = {}
        reasons_by_meal_id: dict[int, list[RuleReason]] = {}

        all_days = set(items_by_day_slot) | set(meals_by_day_type)
        for day_number in all_days:
            first_key = self._first_present_day_key(
                day_number, day_slot_places=day_slot_places, day_meal_places=day_meal_places
            )
            day_items = items_by_day_slot.get(day_number, {})
            day_meals = meals_by_day_type.get(day_number, {})

            ordered_keys: list[tuple[str, int]] = []
            ordered_candidates: list[list[RuleReason]] = []
            for key in self._DAY_ORDER_KEYS:
                if key in self._MEAL_TYPES:
                    meal = day_meals.get(key)
                    if meal is None:
                        continue
                    place = day_meal_places.get(day_number, {}).get(key)
                    candidates = (
                        []
                        if place is None
                        else build_meal_reason_candidates(
                            place,
                            associated_time_slot=self._MEAL_NOTE_TIME_SLOT[key],
                            travel_minutes_from_previous=meal.travel_minutes_from_previous,
                            is_first_of_day=key == first_key,
                            accommodation=accommodation,
                        )
                    )
                    ordered_keys.append(("meal", id(meal)))
                    ordered_candidates.append(candidates)
                else:
                    item = day_items.get(key)
                    if item is None:
                        continue
                    place = day_slot_places.get(day_number, {}).get(key)
                    candidates = (
                        []
                        if place is None
                        else build_activity_reason_candidates(
                            place,
                            request=request,
                            time_slot=key,
                            day_number=day_number,
                            travel_minutes_from_previous=item.travel_minutes_from_previous,
                            is_first_of_day=key == first_key,
                            accommodation=accommodation,
                            is_rain_alert_day=day_number in rain_alert_days,
                            feedback_signal=feedback_signals.get(place.id),
                        )
                    )
                    ordered_keys.append(("item", id(item)))
                    ordered_candidates.append(candidates)

            selected = select_day_reasons(ordered_candidates)
            for (kind, object_id), reasons in zip(ordered_keys, selected):
                if kind == "item":
                    reasons_by_item_id[object_id] = reasons
                else:
                    reasons_by_meal_id[object_id] = reasons

        new_items = [item.model_copy(update={"reasons": reasons_by_item_id[id(item)]}) for item in items]
        new_meals = [
            meal.model_copy(update={"reasons": reasons_by_meal_id[id(meal)]}) for meal in meal_recommendations
        ]
        return new_items, new_meals

    # 가정값: transport_by_day를 지정하지 않은 요청의 day_summaries.travel_minutes를
    # 계산할 때 쓰는 기본 이동수단 - 실측 근거 없이 대중교통을 기본값으로 둔다.
    _DEFAULT_DAY_SUMMARY_TRANSPORT_MODE: Literal["transit", "car"] = "transit"

    def _build_day_summaries(
        self,
        *,
        request: NormalizedRuleRequest,
        day_place_map: dict[int, list[PlaceData]],
        day_travel: list[RuleDayTravel],
    ) -> list[RuleDaySummary]:
        day_travel_by_day = {entry.day_number: entry for entry in day_travel}
        summaries: list[RuleDaySummary] = []

        for day_number in range(1, request.days + 1):
            places = day_place_map.get(day_number, [])
            transport_mode = (
                request.transport_by_day[day_number - 1] if request.transport_by_day is not None else None
            )

            travel_entry = day_travel_by_day.get(day_number)
            if travel_entry is None or not travel_entry.legs:
                travel_minutes = None
            else:
                resolved_mode = transport_mode or self._DEFAULT_DAY_SUMMARY_TRANSPORT_MODE
                travel_minutes = (
                    travel_entry.transit_total_minutes
                    if resolved_mode == "transit"
                    else travel_entry.car_total_minutes
                )

            summaries.append(
                RuleDaySummary(
                    day_number=day_number,
                    place_count=len(places),
                    area_count=len({place.area for place in places}),
                    activity_minutes=sum(place.duration_hours * 60 for place in places),
                    travel_minutes=travel_minutes,
                    travel_is_partial=travel_entry is not None and travel_entry.missing_leg_count > 0,
                    transport_mode=transport_mode,
                )
            )

        return summaries

    def _pick_meal_place(
        self,
        *,
        previous_place: PlaceData | None,
        next_place: PlaceData | None,
        day_area: str | None,
        city: str,
        scored_places: list[PlaceData],
        request: NormalizedRuleRequest,
        used_ids: set[str],
        day_number: int,
        day_weekday: int | None,
        extra_filter: Callable[[PlaceData], bool] | None = None,
    ) -> PlaceData | None:
        food_candidates = [
            place
            for place in scored_places
            if place.id not in used_ids
            and "food" in place.concept_tags
            and place.meal_eligible
            and (extra_filter is None or extra_filter(place))
        ]
        if not food_candidates:
            # No food entity available for this city/filter - data gap
            # (or, for a breakfast extra_filter, simply no classified
            # breakfast candidate) rather than a bug. Deliberately never
            # falls back to the unfiltered food pool - see
            # RuleItineraryRequest.include_breakfast.
            return None

        candidate_pool = self._meal_candidate_pool(food_candidates, day_area=day_area, city=city)
        ranked = sorted(
            candidate_pool,
            key=lambda place: meal_candidate_score(
                place, request, previous_place=previous_place, next_place=next_place
            ),
            reverse=True,
        )
        # Meal closures aren't surfaced as itinerary-level
        # closed_day_exclusions (those cover activity-slot picks) - a
        # restaurant being closed today just quietly moves on to the next
        # candidate, so this passes None/None rather than recording one.
        return self._select_first_open_candidate(
            ranked_candidates=ranked,
            day_number=day_number,
            day_weekday=day_weekday,
            closed_day_exclusions=None,
            seen_exclusion_keys=None,
        )

    def _meal_alternatives_for(
        self,
        *,
        selected: PlaceData,
        previous_place: PlaceData | None,
        next_place: PlaceData | None,
        day_area: str | None,
        city: str,
        scored_places: list[PlaceData],
        request: NormalizedRuleRequest,
        used_ids: set[str],
        day_number: int,
        day_weekday: int | None,
        extra_filter: Callable[[PlaceData], bool] | None = None,
    ) -> list[PlaceData]:
        """Up to MAX_ALTERNATIVES other restaurants for `selected`'s meal -
        see RuleMealRecommendation.alternatives. Builds the same candidate
        pool/filters/ranking _pick_meal_place used to pick this meal in the
        first place (same filters/_meal_candidate_pool/meal_candidate_score),
        so this is never a second, differently-tuned notion of "good for
        this meal" - only the exclusion set differs.

        `used_ids` must be the trip's *final* confirmed set - every activity
        place and every meal's restaurant across every day, `selected`
        included - not the partial set that existed when `selected` was
        picked (see _recommend_meals's two-pass structure: this is only
        ever called after every day's every meal is final). `selected`
        being in `used_ids` already keeps it out of food_candidates on its
        own; the explicit `candidate.id == selected.id` skip below is
        belt-and-suspenders for that, never load-bearing on its own.

        Never widens the pool to hit 3 (same "a real but short list beats
        a padded one" spirit as slot_alternatives.rank_slot_candidates) -
        a short or empty result is valid.
        """
        food_candidates = [
            place
            for place in scored_places
            if place.id not in used_ids
            and "food" in place.concept_tags
            and place.meal_eligible
            and (extra_filter is None or extra_filter(place))
        ]
        if not food_candidates:
            return []

        candidate_pool = self._meal_candidate_pool(food_candidates, day_area=day_area, city=city)
        ranked = sorted(
            candidate_pool,
            key=lambda place: meal_candidate_score(
                place, request, previous_place=previous_place, next_place=next_place
            ),
            reverse=True,
        )

        alternatives: list[PlaceData] = []
        for candidate in ranked:
            if candidate.id == selected.id:
                continue
            if day_weekday is not None and is_confirmed_closed_on(candidate.closed_days, day_weekday):
                continue
            alternatives.append(candidate)
            if len(alternatives) >= MAX_ALTERNATIVES:
                break
        return alternatives

    def _meal_candidate_pool(
        self, food_candidates: list[PlaceData], *, day_area: str | None, city: str
    ) -> list[PlaceData]:
        """day_area preferred, falling back to a neighboring area, falling
        back to the whole city - never an empty pool as long as
        food_candidates itself is non-empty, so a real (if farther-away)
        recommendation always beats no recommendation."""
        if not day_area:
            return food_candidates

        same_area = [place for place in food_candidates if place.area == day_area]
        if same_area:
            return same_area

        neighbor_areas = AREA_NEIGHBORS_BY_CITY.get(city, {}).get(day_area, set())
        neighbor_area_candidates = [place for place in food_candidates if place.area in neighbor_areas]
        if neighbor_area_candidates:
            return neighbor_area_candidates

        return food_candidates

    def _build_day_travel(
        self,
        day_sequence_with_kind: dict[int, list[tuple[PlaceData, Literal["place", "meal"]]]],
        stay_plan: list[StayAccommodationPlan],
        *,
        city: str,
        days: int,
    ) -> list[RuleDayTravel]:
        """Builds one RuleDayTravel per day with a structurally non-empty
        itinerary (expected_leg_count > 0 - see RuleDayTravel). Each day
        starts at whichever stay's accommodation covers its first leg and
        ends at whichever covers its last leg (see
        accommodation_split.day_start_end_accommodations) - with a single
        stay (accommodation_split="single", the default) both are always
        that one stay's accommodation, reproducing the pre-split behavior
        exactly. Legs missing a coordinate on either end are silently
        dropped from `legs`, never an error - expected_leg_count still
        counts them (whether or not that side has coordinates, matching
        "an accommodation exists for this leg" rather than "has usable
        coordinates"), so missing_leg_count tells a day with partial
        coverage apart from one that's fully estimated. A day is only left
        out entirely when it has no sequence at all (expected_leg_count
        == 0 - nothing to estimate, not missing data)."""
        day_accommodations = day_start_end_accommodations(stay_plan, days)

        day_travel: list[RuleDayTravel] = []
        for day_number in sorted(day_sequence_with_kind):
            sequence = day_sequence_with_kind[day_number]
            start_accommodation, end_accommodation = day_accommodations.get(day_number, (None, None))
            start_has_coordinates = (
                start_accommodation is not None
                and start_accommodation.latitude is not None
                and start_accommodation.longitude is not None
            )
            end_has_coordinates = (
                end_accommodation is not None
                and end_accommodation.latitude is not None
                and end_accommodation.longitude is not None
            )
            expected_leg_count = (
                (len(sequence) - 1)
                + (1 if start_accommodation is not None else 0)
                + (1 if end_accommodation is not None else 0)
            )
            if expected_leg_count <= 0:
                continue

            nodes: list[tuple[str, Literal["accommodation", "place", "meal"], float | None, float | None]] = []
            if start_has_coordinates:
                nodes.append(
                    (start_accommodation.name, "accommodation", start_accommodation.latitude, start_accommodation.longitude)
                )
            for place, kind in sequence:
                nodes.append((self._localize_place_name(place), kind, place.latitude, place.longitude))
            if end_has_coordinates:
                nodes.append(
                    (end_accommodation.name, "accommodation", end_accommodation.latitude, end_accommodation.longitude)
                )

            legs: list[RuleTravelLeg] = []
            for (from_name, from_kind, from_lat, from_lng), (to_name, to_kind, to_lat, to_lng) in zip(
                nodes, nodes[1:]
            ):
                if from_lat is None or from_lng is None or to_lat is None or to_lng is None:
                    continue
                distance_km = haversine_distance_km(from_lat, from_lng, to_lat, to_lng)
                legs.append(
                    RuleTravelLeg(
                        day_number=day_number,
                        from_name=from_name,
                        to_name=to_name,
                        from_kind=from_kind,
                        to_kind=to_kind,
                        distance_km=round(distance_km, 2),
                        options=estimate_transport_options(distance_km, city),
                    )
                )

            day_travel.append(
                RuleDayTravel(
                    day_number=day_number,
                    legs=legs,
                    transit_total_minutes=sum(self._leg_mode_minutes(leg, "transit") for leg in legs),
                    car_total_minutes=sum(self._leg_mode_minutes(leg, "car") for leg in legs),
                    expected_leg_count=expected_leg_count,
                    missing_leg_count=expected_leg_count - len(legs),
                )
            )
        return day_travel

    @staticmethod
    def _leg_mode_minutes(leg: RuleTravelLeg, mode: Literal["transit", "car"]) -> int:
        mode_minutes = next(option.minutes for option in leg.options if option.mode == mode)
        walk_option = next((option for option in leg.options if option.mode == "walk"), None)
        return min(mode_minutes, walk_option.minutes) if walk_option is not None else mode_minutes

    _MEAL_NOTE_TIME_SLOT: dict[str, str] = {"breakfast": "morning", "lunch": "afternoon", "dinner": "evening"}

    def _build_meal_recommendation(
        self,
        *,
        place: PlaceData,
        meal_type: Literal["breakfast", "lunch", "dinner"],
        request: NormalizedRuleRequest,
        day_number: int,
        day_area: str | None,
        previous_place: PlaceData | None,
        alternatives: list[PlaceData] | None = None,
        # 메인 식사 추천의 설명 문장만 이 집합을 공유한다(대안은
        # 제외 - 아래 alternatives 목록의 _build_note 호출에는 넘기지
        # 않는다).
        used_template_keys: set[str] | None = None,
    ) -> RuleMealRecommendation:
        # Reuses the existing note generator rather than inventing meal-
        # specific templates - "morning"/"afternoon"/"evening" flavor the
        # copy closely enough to each meal's real-world timing
        # (note_generator's templates fall back to a neutral generic line
        # for any other time_slot value anyway, so this never produces
        # something odd).
        note_time_slot = self._MEAL_NOTE_TIME_SLOT[meal_type]
        place_images = load_city_place_images(request.city)
        return RuleMealRecommendation(
            day_number=day_number,
            meal_type=meal_type,
            place_id=place.id,
            place_name=self._localize_place_name(place),
            area=self._localize_area(place.area),
            notes=self._build_note(
                place=place,
                request=request,
                time_slot=note_time_slot,
                day_number=day_number,
                day_area=day_area,
                previous_place=previous_place,
                used_template_keys=used_template_keys,
            ),
            travel_minutes_from_previous=(
                estimate_travel_minutes_between(previous_place, place) if previous_place is not None else None
            ),
            # The catalog has almost no verified opening-hours data for
            # food places, so a breakfast pick (keyword-classified, see
            # services/breakfast.py) can't be confirmed open that early -
            # lunch/dinner aren't flagged, same as before this field existed.
            hours_unverified=meal_type == "breakfast",
            # Same (previous_place, day_area, day_number) the real pick was
            # scored/noted against - see _meal_alternatives_for. Category
            # is always "food" (unlike RuleSlotAlternative's activity-item
            # use, a meal alternative is never anything else).
            alternatives=[
                RuleSlotAlternative(
                    place_id=alternative.id,
                    place_name=self._localize_place_name(alternative),
                    category="food",
                    area=self._localize_area(alternative.area),
                    notes=self._build_note(
                        place=alternative,
                        request=request,
                        time_slot=note_time_slot,
                        day_number=day_number,
                        day_area=day_area,
                        previous_place=previous_place,
                    ),
                    average_cost_krw=alternative.average_cost_krw,
                    booking=alternative.booking,
                    latitude=alternative.latitude,
                    longitude=alternative.longitude,
                    image=resolve_place_image(place_images, alternative.id),
                )
                for alternative in (alternatives or [])
            ],
            latitude=place.latitude,
            longitude=place.longitude,
        )

    def _pick_full_day_place(
        self,
        *,
        scored_places: list[PlaceData],
        request: NormalizedRuleRequest,
        used_ids: set[str],
        day_number: int,
        allow_full_day: bool,
        day_weekday: int | None = None,
        closed_day_exclusions: list[RuleClosedDayExclusion] | None = None,
        seen_exclusion_keys: set[tuple[int, str]] | None = None,
        day_date: date | None = None,
    ) -> PlaceData | None:
        if not allow_full_day or "activity" not in request.concepts:
            return None
        if self._day_phase(request, day_number) != "middle":
            return None

        candidates = [
            place
            for place in scored_places
            if place.id not in used_ids
            and place.full_day_recommended
            and set(place.activity_type_codes) & ACTIVITY_CATEGORIES
        ]
        if not candidates:
            return None

        ranked = sorted(candidates, key=lambda place: self._base_score(place, request) + 20, reverse=True)
        return self._select_first_open_candidate(
            ranked_candidates=ranked,
            day_number=day_number,
            day_weekday=day_weekday,
            closed_day_exclusions=closed_day_exclusions,
            seen_exclusion_keys=seen_exclusion_keys,
            day_date=day_date,
        )

    def _group_area_scores(self, places: list[PlaceData], request: NormalizedRuleRequest) -> dict[str, int]:
        area_scores: dict[str, int] = {}
        for place in places:
            area_scores[place.area] = area_scores.get(place.area, 0) + self._base_score(place, request)
        return area_scores

    def _preferred_area_order(self, *, request: NormalizedRuleRequest, area_scores: dict[str, int]) -> list[str]:
        return preferred_area_order(request, area_scores)

    def _pick_day_area(
        self,
        request: NormalizedRuleRequest,
        preferred_areas: list[str],
        places: list[PlaceData],
        used_ids: set[str],
        used_day_areas: set[str],
        previous_day_area: str | None,
    ) -> str | None:
        # A city can opt into "stay near the previous day's area" over the
        # fallback "always pick a fresh area" below - see policies/city/
        # jeju.py's pick_day_area. None (every city but jeju, and jeju on
        # day 1 or when neither the previous area nor its neighbors have a
        # place left) means "no continuity rule applies, fall through".
        continuity_area = pick_day_area(request, preferred_areas, places, used_ids, used_day_areas, previous_day_area)
        if continuity_area is not None:
            return continuity_area

        if preferred_areas:
            fresh_areas = [area for area in preferred_areas if area not in used_day_areas]
            area_pool = fresh_areas or preferred_areas
            for candidate_area in area_pool:
                if any(place.area == candidate_area and place.id not in used_ids for place in places):
                    return candidate_area
        return None

    def _resolve_item_category(self, place: PlaceData, request: NormalizedRuleRequest) -> str:
        categories = set(place.activity_type_codes)
        if "activity" in request.concepts and categories & ACTIVITY_CATEGORIES:
            return "activity"
        # A "food"-tagged, non-meal_eligible place (e.g. a scenic cafe) can
        # now win an activity slot (see PlaceData.is_activity_candidate) -
        # its displayed category must never be "food" (that reads as a
        # meal on screen), so pick its next activity_type code instead, or
        # "relax" if "food" was its only one. Every other place's category
        # is unaffected (activity_type_codes[0] unchanged).
        if "food" in place.concept_tags and not place.meal_eligible:
            non_food_codes = [code for code in place.activity_type_codes if code != "food"]
            return non_food_codes[0] if non_food_codes else "relax"
        return place.activity_type_codes[0] if place.activity_type_codes else "sightseeing"

    def _pick_place_for_slot(
        self,
        *,
        scored_places: list[PlaceData],
        request: NormalizedRuleRequest,
        time_slot: str,
        day_number: int,
        used_ids: set[str],
        preferred_area: str | None,
        previous_place: PlaceData | None,
        feedback_signals: dict[str, PlaceFeedbackSignal] | None = None,
        day_weekday: int | None = None,
        closed_day_exclusions: list[RuleClosedDayExclusion] | None = None,
        seen_exclusion_keys: set[tuple[int, str]] | None = None,
        day_date: date | None = None,
    ) -> PlaceData | None:
        available_places = [place for place in scored_places if place.id not in used_ids]
        slot_fitting_places = [place for place in available_places if time_slot in place.time_fit]
        candidate_pool = slot_fitting_places or available_places
        candidate_pool = self._filter_phase_candidates(
            places=candidate_pool,
            request=request,
            day_number=day_number,
        )

        ranked_candidates = sorted(
            candidate_pool,
            key=lambda place: self._slot_score(
                place=place,
                request=request,
                time_slot=time_slot,
                day_number=day_number,
                preferred_area=preferred_area,
                previous_place=previous_place,
                community_signal=(feedback_signals or {}).get(place.id),
            ),
            reverse=True,
        )
        return self._select_first_open_candidate(
            ranked_candidates=ranked_candidates,
            day_number=day_number,
            day_weekday=day_weekday,
            closed_day_exclusions=closed_day_exclusions,
            seen_exclusion_keys=seen_exclusion_keys,
            day_date=day_date,
        )

    def _filter_phase_candidates(
        self,
        *,
        places: list[PlaceData],
        request: NormalizedRuleRequest,
        day_number: int,
    ) -> list[PlaceData]:
        if self._day_phase(request, day_number) not in {"arrival", "departure"}:
            return places
        if "activity" not in request.concepts:
            return places

        non_activity_places = [
            place for place in places if not (set(place.activity_type_codes) & ACTIVITY_CATEGORIES)
        ]
        return non_activity_places or places

    def _day_phase(self, request: NormalizedRuleRequest, day_number: int) -> str:
        return day_phase(request, day_number)

    def _localize_place_name(self, place: PlaceData) -> str:
        return PLACE_NAME_KO.get(place.id, place.name)

    def _localize_area(self, area: str) -> str:
        return AREA_LABEL_KO.get(area, area)

    def _base_score(self, place: PlaceData, request: NormalizedRuleRequest) -> int:
        return base_score(place, request)

    def _slot_score(
        self,
        *,
        place: PlaceData,
        request: NormalizedRuleRequest,
        time_slot: str,
        day_number: int,
        preferred_area: str | None,
        previous_place: PlaceData | None = None,
        next_place: PlaceData | None = None,
        community_signal: PlaceFeedbackSignal | None = None,
    ) -> int:
        return slot_score(
            place=place,
            request=request,
            time_slot=time_slot,
            day_number=day_number,
            preferred_area=preferred_area,
            previous_place=previous_place,
            next_place=next_place,
            community_signal=community_signal,
        )

    def _duration_slot_score(
        self,
        *,
        place: PlaceData,
        request: NormalizedRuleRequest,
        time_slot: str,
    ) -> int:
        return duration_slot_score(place=place, request=request, time_slot=time_slot)

    def _style_slot_score(
        self,
        *,
        place: PlaceData,
        request: NormalizedRuleRequest,
        time_slot: str,
    ) -> int:
        return style_slot_score(place=place, request=request, time_slot=time_slot)

    def _slot_bias_score(
        self,
        *,
        place: PlaceData,
        time_slot: str,
    ) -> int:
        return slot_bias_score(place=place, time_slot=time_slot)

    def _phase_score(
        self,
        *,
        place: PlaceData,
        request: NormalizedRuleRequest,
        day_number: int,
        time_slot: str,
    ) -> int:
        return phase_score(place=place, request=request, day_number=day_number, time_slot=time_slot)

    def _build_note(
        self,
        *,
        place: PlaceData,
        request: NormalizedRuleRequest,
        time_slot: str,
        day_number: int,
        day_area: str | None = None,
        previous_place: PlaceData | None = None,
        # 본 일정(전체 일차) 안에서 이미 쓴 문장 집합 - _build_items의 본
        # 일정 항목 생성 경로만 넘긴다. 식사 추천/대안(slot_alternatives.py
        # 포함, build_note=self._build_note로 이 메서드를 그대로 쓴다)은
        # 기본값 None 그대로라 중복 검사 없이 기존처럼 동작한다.
        used_template_keys: set[str] | None = None,
    ) -> str:
        return self.note_generator.generate(
            RuleNoteContext(
                place=place,
                request=request,
                time_slot=time_slot,
                day_number=day_number,
                localized_place_name=self._localize_place_name(place),
                localized_area_name=self._localize_area(place.area),
                day_area_name=self._localize_area(day_area) if day_area else None,
                previous_place_name=self._localize_place_name(previous_place) if previous_place else None,
                previous_area_name=self._localize_area(previous_place.area) if previous_place else None,
                previous_place=previous_place,
                used_template_keys=used_template_keys,
            )
        )


rule_itinerary_service = RuleItineraryService()
