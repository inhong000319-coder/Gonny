from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.domains.accommodation_catalog.schemas import AccommodationData  # noqa: E402
from app.domains.destination_catalog.schemas import ALTERNATE_TIER, CityPlaceCatalog, PlaceData  # noqa: E402
from app.domains.rule_planner.schemas import (  # noqa: E402
    RuleDayDurationWarning,
    RuleDayTravel,
    RuleItineraryItem,
    RuleItineraryResponse,
    RuleMealRecommendation,
    RuleTravelLeg,
    RuleTravelOption,
)
from compare_city_scenarios import (  # noqa: E402
    ACTIVATION_CRITERIA,
    apply_state,
    build_request,
    compute_metrics,
    default_json_path,
    judge,
    leg_minutes_for_mode,
    parse_args,
    resolve_day_mode,
    run_one_scenario,
)

CITY = "jeonju"


def build_place(**overrides) -> PlaceData:
    data = {
        "id": "existing-1",
        "name": "기존 장소",
        "activity_type": ["문화·역사"],
        "budget_level": ["medium"],
        "suitable_for": ["couple"],
        "time_fit": ["morning"],
        "area": "downtown",
        "duration_hours": 2,
        "priority": 5,
        "pace": ["easy"],
        "mobility": ["walk"],
        "summary": "요약",
    }
    data.update(overrides)
    return PlaceData.model_validate(data)


def build_catalog(places: list[PlaceData]) -> CityPlaceCatalog:
    return CityPlaceCatalog(continent="asia", country="korea", city=CITY, places=places)


# --- apply_state: current/main/all 상태 전환 ---------------------------------


def test_apply_state_current_leaves_catalog_untouched() -> None:
    places = [
        build_place(id=f"{CITY}-tour-1", mvp_tier="standard", is_active=False),
        build_place(id=f"{CITY}-tour-2", mvp_tier=ALTERNATE_TIER, is_active=False),
        build_place(id=f"{CITY}-restaurant-tour-3", is_active=False),
        build_place(id="existing-4", is_active=True),
    ]
    catalog = build_catalog(places)
    result = apply_state(catalog, "current")
    assert result is catalog
    assert all(not place.is_active for place in result.places if place.id != "existing-4")


def test_apply_state_main_activates_non_alternate_main_and_all_restaurants() -> None:
    places = [
        build_place(id=f"{CITY}-tour-1", mvp_tier="standard", is_active=False),
        build_place(id=f"{CITY}-tour-2", mvp_tier=ALTERNATE_TIER, is_active=False),
        build_place(id=f"{CITY}-restaurant-tour-3", is_active=False),
        build_place(id="existing-4", is_active=False),
    ]
    catalog = build_catalog(places)
    result = apply_state(catalog, "main")
    by_id = {place.id: place for place in result.places}

    assert by_id[f"{CITY}-tour-1"].is_active is True  # 메인(standard) 활성화
    assert by_id[f"{CITY}-tour-2"].is_active is False  # 대안은 main에서는 그대로
    assert by_id[f"{CITY}-restaurant-tour-3"].is_active is True  # 식당은 전부 활성화
    assert by_id["existing-4"].is_active is False  # 신규 접두 아닌 장소는 건드리지 않는다


def test_apply_state_all_activates_everything_tour_prefixed() -> None:
    places = [
        build_place(id=f"{CITY}-tour-1", mvp_tier="standard", is_active=False),
        build_place(id=f"{CITY}-tour-2", mvp_tier=ALTERNATE_TIER, is_active=False),
        build_place(id=f"{CITY}-restaurant-tour-3", is_active=False),
        build_place(id="existing-4", is_active=False),
    ]
    catalog = build_catalog(places)
    result = apply_state(catalog, "all")
    by_id = {place.id: place for place in result.places}

    assert by_id[f"{CITY}-tour-1"].is_active is True
    assert by_id[f"{CITY}-tour-2"].is_active is True  # all은 대안도 활성화
    assert by_id[f"{CITY}-restaurant-tour-3"].is_active is True
    assert by_id["existing-4"].is_active is False


def test_apply_state_does_not_touch_places_already_active() -> None:
    # 이미 활성인 장소는 model_copy를 거치지 않고 그대로 재사용된다(기존
    # 네 도시 - 서울·부산·제주·경주 - 가 전부 활성 상태인 상황을 모사).
    place = build_place(id=f"{CITY}-tour-1", mvp_tier="standard", is_active=True)
    catalog = build_catalog([place])
    result = apply_state(catalog, "all")
    assert result.places[0] is place


def test_apply_state_rejects_unknown_state() -> None:
    catalog = build_catalog([build_place()])
    try:
        apply_state(catalog, "future")
        assert False, "알 수 없는 state는 거부해야 한다"
    except ValueError:
        pass


# --- compute_metrics: 작은 가짜 응답으로 지표 계산 확인 -----------------------


def build_response(
    *,
    days: int = 1,
    nights: int = 0,
    items: list[RuleItineraryItem] | None = None,
    day_travel: list[RuleDayTravel] | None = None,
    meal_recommendations: list[RuleMealRecommendation] | None = None,
    accommodation_recommendation: AccommodationData | None = None,
) -> RuleItineraryResponse:
    return RuleItineraryResponse(
        continent="asia",
        country="korea",
        city=CITY,
        travelers=2,
        nights=nights,
        days=days,
        budget_band="medium",
        concepts=["culture"],
        style="easy",
        companion_type="couple",
        items=items or [],
        day_travel=day_travel or [],
        meal_recommendations=meal_recommendations or [],
        accommodation_recommendation=accommodation_recommendation,
    )


def build_item(day_number: int, place_id: str, place_name: str) -> RuleItineraryItem:
    return RuleItineraryItem(
        day_number=day_number, time_slot="morning", place_id=place_id, place_name=place_name,
        category="activity", area="downtown", notes="",
    )


def build_leg(
    *, day_number: int = 1, to_kind: str = "place", distance_km: float = 1.0, minutes: int = 10,
    from_name: str = "a", to_name: str = "b",
) -> RuleTravelLeg:
    return RuleTravelLeg(
        day_number=day_number, from_name=from_name, to_name=to_name, from_kind="place", to_kind=to_kind,
        distance_km=distance_km, options=[RuleTravelOption(mode="car", minutes=minutes)],
    )


def build_accommodation(acc_id: str = "acc-1", name: str = "숙소") -> AccommodationData:
    return AccommodationData(
        id=acc_id, name=name, city=CITY, area="downtown", accommodation_type="호텔",
    )


def test_compute_metrics_counts_errors_separately_from_successful_responses() -> None:
    responses = [(None, "boom"), (build_response(), None)]
    metrics = compute_metrics(CITY, responses)
    assert metrics["errors"] == 1


def test_compute_metrics_counts_empty_days() -> None:
    # 2일 일정인데 1일차에만 항목이 있으면 2일차가 "빈 날"이다.
    response = build_response(days=2, items=[build_item(1, f"{CITY}-tour-1", "새 장소")])
    metrics = compute_metrics(CITY, [(response, None)])
    assert metrics["empty_days"] == 1


def test_compute_metrics_new_place_share_and_existing_place_exposure() -> None:
    response = build_response(
        days=1,
        items=[
            build_item(1, f"{CITY}-tour-1", "신규 장소"),
            build_item(1, "existing-1", "기존 장소"),
            build_item(1, "existing-1", "기존 장소"),
        ],
    )
    metrics = compute_metrics(CITY, [(response, None)])
    assert metrics["activity_item_count"] == 3
    assert metrics["unique_place_count"] == 2
    assert round(metrics["new_place_share_pct"], 2) == round(1 / 3 * 100, 2)
    assert metrics["existing_place_exposure"] == {"기존 장소": 2}
    assert metrics["busiest_places"][0]["place_id"] == "existing-1"
    assert metrics["busiest_places"][0]["count"] == 2


def test_compute_metrics_meal_distance_and_over_20km() -> None:
    response = build_response(
        nights=1,
        day_travel=[
            RuleDayTravel(
                day_number=1,
                legs=[
                    build_leg(to_kind="meal", distance_km=5.0, minutes=10),
                    build_leg(to_kind="meal", distance_km=25.0, minutes=10),
                    build_leg(to_kind="place", distance_km=100.0, minutes=10),  # 식사 아니므로 거리 집계 제외
                ],
                transit_total_minutes=0, car_total_minutes=0, expected_leg_count=3, missing_leg_count=0,
            )
        ],
    )
    metrics = compute_metrics(CITY, [(response, None)])
    assert metrics["meal_distance_avg_km"] == 15.0
    assert metrics["meal_distance_max_km"] == 25.0
    assert metrics["meal_over_20km_count"] == 1


def test_compute_metrics_travel_minutes_thresholds_use_shortest_option() -> None:
    response = build_response(
        nights=1,
        day_travel=[
            RuleDayTravel(
                day_number=1,
                legs=[build_leg(minutes=95), build_leg(minutes=65), build_leg(minutes=30)],
                transit_total_minutes=0, car_total_minutes=0, expected_leg_count=3, missing_leg_count=0,
            )
        ],
    )
    metrics = compute_metrics(CITY, [(response, None)])
    assert metrics["travel_leg_count"] == 3
    assert metrics["travel_over_90min_count"] == 1
    assert metrics["travel_over_60min_count"] == 2  # 95분짜리도 60분 초과에 포함된다(부분집합)


def test_compute_metrics_accommodation_missing_only_counted_for_nights_ge1() -> None:
    day_trip = build_response(nights=0, accommodation_recommendation=None)
    overnight_missing = build_response(nights=1, accommodation_recommendation=None)
    overnight_present = build_response(nights=1, accommodation_recommendation=build_accommodation())

    metrics = compute_metrics(CITY, [(day_trip, None), (overnight_missing, None), (overnight_present, None)])
    assert metrics["nights_ge1_scenario_count"] == 2
    assert metrics["accommodation_missing_count"] == 1
    assert metrics["busiest_accommodations"][0]["accommodation_id"] == "acc-1"
    assert metrics["busiest_accommodations"][0]["count"] == 1


# --- judge: 활성화 기준 판정, 경계값 ------------------------------------------


def _passing_metrics() -> dict:
    # busiest_places(한 장소 최다 점유)는 J3(2026.12.28)에서 judge()의
    # 판정 대상에서 빠졌다(보고만) - metrics에는 여전히 있지만 judge()가
    # 더는 읽지 않는다.
    return {
        "errors": 0, "empty_days": 0, "accommodation_missing_count": 0,
        "travel_over_90min_count": 0, "travel_over_60min_count": 0, "meal_over_20km_count": 0,
        "busiest_places": [{"share_pct": 99.9}],
    }


def test_judge_passes_when_every_metric_is_within_criteria() -> None:
    result = judge(_passing_metrics())
    assert result["passed"] is True
    assert all(check["passed"] for check in result["checks"].values())


def test_judge_boundary_exactly_at_limit_still_passes() -> None:
    metrics = _passing_metrics()
    metrics["travel_over_90min_count"] = ACTIVATION_CRITERIA["travel_over_90min"]
    metrics["travel_over_60min_count"] = ACTIVATION_CRITERIA["travel_over_60min"]
    metrics["meal_over_20km_count"] = ACTIVATION_CRITERIA["meal_over_20km"]
    result = judge(metrics)
    assert result["passed"] is True


def test_judge_fails_when_one_metric_exceeds_its_limit() -> None:
    metrics = _passing_metrics()
    metrics["travel_over_60min_count"] = ACTIVATION_CRITERIA["travel_over_60min"] + 1
    result = judge(metrics)
    assert result["passed"] is False
    assert result["checks"]["travel_over_60min"]["passed"] is False
    assert result["checks"]["errors"]["passed"] is True


def test_judge_does_not_check_busiest_place_share() -> None:
    # J3(2026.12.28) - busiest_place_share_pct는 판정 기준에서 빠졌다
    # (보고만). 아무리 쏠려도 judge()의 "checks"에 이 이름이 없고,
    # 다른 지표가 전부 기준 안이면 전체 판정은 통과한다.
    metrics = _passing_metrics()
    metrics["busiest_places"] = [{"share_pct": 100.0}]
    result = judge(metrics)
    assert "busiest_place_share_pct" not in result["checks"]
    assert result["passed"] is True


# --- run_one_scenario: 예외를 오류 지표로 돌린다 ------------------------------


class _RaisingService:
    def generate(self, request, *, include_weather, include_alternatives):
        raise RuntimeError("engine blew up")


def test_run_one_scenario_catches_exception_and_returns_error_string() -> None:
    from datetime import date

    response, error = run_one_scenario(_RaisingService(), CITY, 3, ["culture"], date(2027, 4, 14))
    assert response is None
    assert "engine blew up" in error


# --- parse_args ----------------------------------------------------------------


def test_parse_args_requires_city() -> None:
    try:
        parse_args([])
        assert False, "--city 없이는 실패해야 한다"
    except SystemExit as exc:
        assert exc.code != 0


def test_parse_args_defaults_states_to_all_three() -> None:
    args = parse_args(["--city", CITY])
    assert args.states == "current,main,all"


def test_parse_args_accepts_custom_states_and_json_path() -> None:
    args = parse_args(["--city", CITY, "--states", "current", "--json", "out.json"])
    assert args.states == "current"
    assert args.json == "out.json"


# --- Q1(2026.12.30): 이동수단 기준(--transport) -------------------------------


def test_resolve_day_mode_profile_reads_city_profile_default() -> None:
    # 도시 이름 분기가 아니라 city_profiles.py의 default_day_transport를 읽는다.
    from app.domains.destination_catalog.city_profiles import CITY_PROFILES

    assert resolve_day_mode("jeju", "profile") == "car"
    for city in ("seoul", "busan", "gyeongju", "jeonju"):
        assert resolve_day_mode(city, "profile") == "transit"
        assert resolve_day_mode(city, "profile") == CITY_PROFILES[city].default_day_transport


def test_resolve_day_mode_fixed_modes_and_legacy() -> None:
    assert resolve_day_mode("jeju", "transit") == "transit"
    assert resolve_day_mode("seoul", "car") == "car"
    assert resolve_day_mode("seoul", "legacy") is None


def test_resolve_day_mode_rejects_unknown_transport() -> None:
    try:
        resolve_day_mode("seoul", "bike")
        assert False, "알 수 없는 transport는 거부해야 한다"
    except ValueError:
        pass


def test_build_request_fills_transport_by_day_for_every_day() -> None:
    from datetime import date

    jeju = build_request("jeju", 3, ["culture"], date(2027, 4, 14), resolve_day_mode("jeju", "profile"))
    assert jeju.transport_by_day == ["car", "car", "car"]
    seoul = build_request("seoul", 5, ["culture"], date(2027, 4, 14), resolve_day_mode("seoul", "profile"))
    assert seoul.transport_by_day == ["transit"] * 5


def test_build_request_legacy_leaves_transport_by_day_empty() -> None:
    from datetime import date

    request = build_request("seoul", 3, ["culture"], date(2027, 4, 14), resolve_day_mode("seoul", "legacy"))
    assert request.transport_by_day is None


def build_mode_leg(
    *, transit: int, car: int, walk: int | None = None, day_number: int = 1,
    from_kind: str = "place", to_kind: str = "place", from_name: str = "a", to_name: str = "b",
) -> RuleTravelLeg:
    options = [RuleTravelOption(mode="transit", minutes=transit), RuleTravelOption(mode="car", minutes=car)]
    if walk is not None:
        options.append(RuleTravelOption(mode="walk", minutes=walk))
    return RuleTravelLeg(
        day_number=day_number, from_name=from_name, to_name=to_name, from_kind=from_kind, to_kind=to_kind,
        distance_km=1.0, options=options,
    )


def test_leg_minutes_for_mode_uses_that_mode_or_shorter_walk() -> None:
    # 서버 RuleDayTravel 합계와 같은 규칙: 도보 옵션이 있으면 min(수단, 도보).
    leg = build_mode_leg(transit=40, car=15, walk=25)
    assert leg_minutes_for_mode(leg, "transit") == 25  # 도보가 더 짧다
    assert leg_minutes_for_mode(leg, "car") == 15  # 자동차가 더 짧다
    assert leg_minutes_for_mode(leg, None) == 15  # legacy는 최단 수단

    no_walk = build_mode_leg(transit=70, car=20)
    assert leg_minutes_for_mode(no_walk, "transit") == 70
    assert leg_minutes_for_mode(no_walk, "car") == 20


def test_compute_metrics_thresholds_follow_the_chosen_mode() -> None:
    response = build_response(
        nights=1,
        day_travel=[
            RuleDayTravel(
                day_number=1,
                legs=[build_mode_leg(transit=95, car=30), build_mode_leg(transit=65, car=20)],
                transit_total_minutes=0, car_total_minutes=0, expected_leg_count=2, missing_leg_count=0,
            )
        ],
    )
    transit = compute_metrics(CITY, [(response, None)], "transit")
    assert transit["travel_minutes_basis"] == "transit"
    assert transit["travel_over_90min_count"] == 1
    assert transit["travel_over_60min_count"] == 2
    # 60분 초과 예시는 긴 순서로.
    assert [example["minutes"] for example in transit["travel_over_60min_examples"]] == [95, 65]

    car = compute_metrics(CITY, [(response, None)], "car")
    assert car["travel_over_90min_count"] == 0
    assert car["travel_over_60min_count"] == 0

    legacy = compute_metrics(CITY, [(response, None)])
    assert legacy["travel_minutes_basis"] == "shortest"
    assert legacy["travel_over_60min_count"] == 0


def test_compute_metrics_counts_day_duration_warnings_by_trip_length() -> None:
    def warning(day_number: int) -> RuleDayDurationWarning:
        return RuleDayDurationWarning(day_number=day_number, estimated_total_minutes=660, message="과밀")

    three_days = build_response(days=3, nights=2)
    three_days.day_duration_warnings = [warning(1), warning(2)]
    five_days = build_response(days=5, nights=4)
    five_days.day_duration_warnings = [warning(3)]

    metrics = compute_metrics(CITY, [(three_days, None), (five_days, None), (None, "boom")])
    assert metrics["total_day_count"] == 8  # 오류 시나리오는 일수에 넣지 않는다
    assert metrics["day_duration_warning_count"] == 3
    assert metrics["day_duration_warning_pct"] == round(3 / 8 * 100, 2)
    assert metrics["day_duration_warning_by_trip_days"] == {"3": 2, "5": 1}


def test_compute_metrics_accommodation_first_and_last_legs() -> None:
    overnight = build_response(
        days=2,
        nights=1,
        accommodation_recommendation=build_accommodation(),
        day_travel=[
            RuleDayTravel(
                day_number=1,
                legs=[
                    build_mode_leg(transit=20, car=10, from_kind="accommodation", from_name="숙소", to_name="첫 장소"),
                    build_mode_leg(transit=30, car=12),
                    build_mode_leg(transit=75, car=25, to_kind="accommodation", from_name="끝 장소", to_name="숙소"),
                ],
                transit_total_minutes=0, car_total_minutes=0, expected_leg_count=3, missing_leg_count=0,
            ),
            RuleDayTravel(
                day_number=2,
                legs=[
                    build_mode_leg(transit=40, car=15, day_number=2, from_kind="accommodation", from_name="숙소"),
                    build_mode_leg(transit=45, car=18, day_number=2, to_kind="accommodation", to_name="숙소"),
                ],
                transit_total_minutes=0, car_total_minutes=0, expected_leg_count=2, missing_leg_count=0,
            ),
        ],
    )
    # 당일치기는 숙소 구간 집계에서 뺀다(1박 이상만).
    day_trip = build_response(
        days=1,
        nights=0,
        day_travel=[
            RuleDayTravel(
                day_number=1,
                legs=[build_mode_leg(transit=99, car=40, to_kind="accommodation")],
                transit_total_minutes=0, car_total_minutes=0, expected_leg_count=1, missing_leg_count=0,
            )
        ],
    )
    metrics = compute_metrics(CITY, [(overnight, None), (day_trip, None)], "transit")

    last = metrics["accommodation_last_leg"]
    assert last["leg_count"] == 2
    assert last["avg_minutes"] == 60.0
    assert last["max_minutes"] == 75
    assert last["over_60min_count"] == 1
    assert last["top_examples"][0] == {
        "trip_days": 2, "concepts": ["culture"], "day_number": 1,
        "from_name": "끝 장소", "to_name": "숙소", "minutes": 75,
    }

    first = metrics["accommodation_first_leg"]
    assert first["leg_count"] == 2
    assert first["avg_minutes"] == 30.0
    assert first["max_minutes"] == 40
    assert first["over_60min_count"] == 0
    assert [example["minutes"] for example in first["top_examples"]] == [40, 20]

    # 같은 응답을 자동차 기준으로 세면 숙소 구간 시간도 자동차 시간이다.
    car = compute_metrics(CITY, [(overnight, None)], "car")
    assert car["accommodation_last_leg"]["max_minutes"] == 25


def test_compute_metrics_top3_accommodation_share() -> None:
    responses = [
        (build_response(nights=1, accommodation_recommendation=build_accommodation("a", "A")), None),
        (build_response(nights=1, accommodation_recommendation=build_accommodation("a", "A")), None),
        (build_response(nights=1, accommodation_recommendation=build_accommodation("b", "B")), None),
        (build_response(nights=1, accommodation_recommendation=build_accommodation("c", "C")), None),
        (build_response(nights=1, accommodation_recommendation=build_accommodation("d", "D")), None),
    ]
    metrics = compute_metrics(CITY, responses)
    assert metrics["busiest_accommodations"][0]["share_pct"] == 40.0
    assert metrics["top3_accommodation_share_pct"] == 80.0


def test_parse_args_transport_defaults_to_profile_and_rejects_unknown() -> None:
    assert parse_args(["--city", CITY]).transport == "profile"
    assert parse_args(["--city", CITY, "--transport", "legacy"]).transport == "legacy"
    try:
        parse_args(["--city", CITY, "--transport", "bike"])
        assert False, "알 수 없는 --transport는 실패해야 한다"
    except SystemExit as exc:
        assert exc.code != 0


def test_default_json_path_includes_transport() -> None:
    assert default_json_path("jeju", "transit").name == "scenario_compare_transit.json"
    assert default_json_path("jeju").name == "scenario_compare_profile.json"
