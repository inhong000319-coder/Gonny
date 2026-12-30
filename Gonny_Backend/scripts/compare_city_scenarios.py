"""도시 하나의 일정 생성 품질을 84개 시나리오(일수 4 x 컨셉 조합 7 x
출발일 3)로 비교하고, 신규 도시 활성화 여부를 절대 기준으로 판정하는
도구(Gonny 공통 규칙 V4, 2026.12.17, 요구사항 5).

이 하네스는 저장소 밖 임시 스크립트(compare_gyeongju.py)로 K8·K9 등
여러 라운드에서 이미 반복해 썼던 것을, 앞으로의 신규 도시 온보딩에서
누구나 똑같이 돌릴 수 있도록 저장소 안에 옮겨 적은 것이다(§28/§29의
변경 이력에 등장하는 "저장소 밖 임시 하네스"가 바로 이것).

[상태(state)]
- current: 카탈로그 파일 그대로(아무것도 바꾸지 않는다).
- main: "<city>-tour-" 접두 중 mvp_tier != "alternate"(메인)와
  "<city>-restaurant-tour-" 접두(식당) 전부를 활성(is_active=True)으로
  본다. 그 외 장소는 파일 그대로.
- all: "<city>-tour-" 접두 전부(메인+대안)와 "<city>-restaurant-tour-"
  접두 전부를 활성으로 본다.

네 기존 도시(서울·부산·제주·경주)는 이미 모든 장소가 활성이라 세 상태
결과가 같다 - main/all의 쓰임새는 아직 활성화를 결정하지 않은 신규
도시(신규 메인·대안·식당이 전부 is_active=false인 상태)에서 "메인만
먼저 켜면?"/"전부 켜면?"을 미리 비교해 보는 데 있다.

이 도구는 카탈로그 파일을 전혀 바꾸지 않는다(메모리에서만 is_active를
뒤집은 사본으로 RuleItineraryService를 돌린다). 네트워크 호출도 없다
(일정 생성은 app/data의 로컬 JSON만 읽는다).

[이동수단 기준(--transport), Q1 2026.12.30]
- profile(기본값): 도시 프로필(city_profiles.py)의 default_day_transport를
  요청의 transport_by_day 모든 날에 넣고(화면이 보내는 요청과 같다), 60·90분
  초과도 그 수단 시간으로 센다.
- transit / car: 모든 날을 그 수단으로 요청하고 그 수단 시간으로 센다.
- legacy: transport_by_day를 넣지 않고(이동수단 무관 점수), 구간마다 가장
  빠른 수단 시간으로 센다 - Q1 이전 기록(경주·전주 활성화 판정, M1 전후
  비교)을 같은 방식으로 다시 내기 위해 남겨 둔다.
수단별 구간 시간은 서버의 하루 합계(RuleDayTravel.transit_total_minutes/
car_total_minutes)와 같은 규칙이다 - 그 구간에 도보 옵션이 있으면
min(수단 시간, 도보 시간), 없으면 수단 시간.

Usage:
    python scripts/compare_city_scenarios.py --city gyeongju
    python scripts/compare_city_scenarios.py --city jeonju --states current,main,all
    python scripts/compare_city_scenarios.py --city jeju --states current --transport legacy
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.city_profiles import CITY_PROFILES  # noqa: E402
from app.domains.destination_catalog.schemas import ALTERNATE_TIER, CityPlaceCatalog  # noqa: E402
from app.domains.destination_catalog.services.provider import PlaceCatalogProvider  # noqa: E402
from app.domains.destination_catalog.services.repository import DestinationCatalogRepository  # noqa: E402
from app.domains.rule_planner.schemas import RuleItineraryRequest, RuleItineraryResponse, RuleTravelLeg  # noqa: E402
from app.domains.rule_planner.services.service import RuleItineraryService  # noqa: E402

LOCAL_ONLY_REPORTS_DIR = PROJECT_ROOT / "local_only" / "reports"

GRID_DAYS = [3, 5, 7, 10]
GRID_CONCEPTS: list[list[str]] = [
    ["culture", "sightseeing"],
    ["nature", "walk"],
    ["food", "sightseeing"],
    ["relax", "nature"],
    ["activity", "food"],
    ["culture", "walk"],
    ["shopping", "food"],
]
GRID_START_DATES = [date(2027, 4, 14), date(2027, 7, 17), date(2027, 11, 1)]
TRAVELERS = 2
ALL_STATES = ("current", "main", "all")
MAX_EXAMPLES_LISTED = 20
MAX_ACCOMMODATION_EXAMPLES_LISTED = 10
TRANSPORT_CHOICES = ("profile", "transit", "car", "legacy")
DEFAULT_TRANSPORT = "profile"

# 활성화 기준(절대 기준 - 기존 도시 기준선 대비 비교가 아니라, 모든 신규
# 도시가 똑같이 넘어야 하는 고정값. 설계안 5절 + 2026.12.16 결정 1 근거).
# 참고 실측(이 기준 자체를 바꾸지 않고 "기존 도시 예외"로만 기록): 제주
# 90분 초과 3·60분 초과 9·식사 20km 초과 19·최다 점유 4.0%, 서울 60분
# 초과 12·최다 점유 3.05% - 제주 식사 20km 초과(19)는 기준(10)을 넘지만
# 기존 도시 예외로 둔다(§29).
#
# busiest_place_share_pct(한 장소 최다 점유)는 J3(2026.12.28)에서 판정
# 기준에서 뺐다 - 장소는 일정 하나에 한 번만 나오므로, 5.0% 기준은
# "84개 중 79개 이상의 일정에 등장하면 실패"와 사실상 같고, 도시가
# 작을수록(장소 수가 적을수록) 더 쉽게 걸린다. 전주는 5.22%(남부시장
# 82/84)로 이 기준만 못 넘었는데, 일정 길이별로 보면 이미 활성화된
# 경주와 사실상 같은 값이었다(3일 10.05% 대 11.11%, 5일 6.69% 대
# 6.67%, 7일 4.77% 대 4.76%, 10일 3.34% 대 3.33%) - 지표 계산·출력은
# 그대로 두고 판정에서만 뺀다(아래 judge()·print_report() 참고).
ACTIVATION_CRITERIA = {
    "errors": 0,
    "empty_days": 0,
    "accommodation_missing": 0,
    "travel_over_90min": 5,
    "travel_over_60min": 15,
    "meal_over_20km": 10,
}


class _StateCatalogProvider(PlaceCatalogProvider):
    """is_active만 메모리에서 바꾼 CityPlaceCatalog 사본 하나를 어떤
    continent/country/city 조회에도 그대로 돌려준다 - 이 도구는 한
    도시만 비교하므로 실제 city 인자를 보고 분기할 필요가 없다."""

    def __init__(self, catalog: CityPlaceCatalog):
        self._catalog = catalog

    def get_city_catalog(self, *, continent, country, city, visible_only: bool = False) -> CityPlaceCatalog:
        return self._catalog

    def list_city_options(self, *, visible_only: bool = False) -> list:
        return []


def load_base_catalog(city: str) -> CityPlaceCatalog:
    """app/data/destinations/<city>.json을 읽기 전용으로 불러온다(노출
    여부와 무관하게 - 아직 VISIBLE_CITY_CODES에 없는 신규 도시도 활성화
    여부를 결정하기 전에 이 비교를 돌려야 하므로 visible_only=False)."""
    return DestinationCatalogRepository().get_city_catalog(
        continent=None, country=None, city=city, visible_only=False
    )


def apply_state(catalog: CityPlaceCatalog, state: str) -> CityPlaceCatalog:
    if state == "current":
        return catalog
    if state not in ("main", "all"):
        raise ValueError(f"알 수 없는 state: {state!r} (current/main/all 중 하나여야 합니다)")

    tour_prefix = f"{catalog.city}-tour-"
    restaurant_prefix = f"{catalog.city}-restaurant-tour-"
    new_places = []
    for place in catalog.places:
        activate = False
        if place.id.startswith(restaurant_prefix):
            activate = True
        elif place.id.startswith(tour_prefix):
            if state == "all" or place.mvp_tier != ALTERNATE_TIER:
                activate = True
        if activate and not place.is_active:
            place = place.model_copy(update={"is_active": True})
        new_places.append(place)
    return catalog.model_copy(update={"places": new_places})


def resolve_day_mode(city: str, transport: str) -> str | None:
    """--transport 값을 요청·집계에 쓸 하루 이동수단으로 바꾼다. legacy는
    None(요청에 transport_by_day를 넣지 않고, 최단 수단으로 센다). profile은
    도시 프로필의 default_day_transport - 도시 이름으로 분기하지 않는다."""
    if transport not in TRANSPORT_CHOICES:
        raise ValueError(f"알 수 없는 transport: {transport!r} ({'/'.join(TRANSPORT_CHOICES)} 중 하나여야 합니다)")
    if transport == "legacy":
        return None
    if transport == "profile":
        profile = CITY_PROFILES.get(city)
        if profile is None:
            raise ValueError(f"도시 프로필이 없어 profile 기준을 쓸 수 없습니다: {city!r}")
        return profile.default_day_transport
    return transport


def build_request(
    city: str, days: int, concepts: list[str], start_date: date, day_mode: str | None = None
) -> RuleItineraryRequest:
    return RuleItineraryRequest(
        continent="asia",
        country="korea",
        city=city,
        travelers=TRAVELERS,
        days=days,
        nights=days - 1,
        concepts=concepts,
        start_date=start_date,
        # 화면과 같은 요청 - 날짜별 이동수단을 모든 날 같은 값으로 채운다.
        # day_mode가 None(legacy)이면 넣지 않는다(이동수단 무관 점수).
        transport_by_day=[day_mode] * days if day_mode else None,
    )


def run_one_scenario(
    service: RuleItineraryService,
    city: str,
    days: int,
    concepts: list[str],
    start_date: date,
    day_mode: str | None = None,
) -> tuple[RuleItineraryResponse | None, str | None]:
    request = build_request(city, days, concepts, start_date, day_mode)
    try:
        response = service.generate(request, include_weather=False, include_alternatives=False)
        return response, None
    except Exception as exc:  # 격자 전체를 끝까지 돌리기 위해 폭넓게 잡는다 - 예외 자체가 지표(요구사항 5)
        return None, str(exc)


def leg_minutes_for_mode(leg: RuleTravelLeg, day_mode: str | None) -> int | None:
    """구간 하나의 시간. day_mode가 None(legacy)이면 가장 빠른 수단 시간.
    그 밖에는 서버 하루 합계(RuleDayTravel.transit_total_minutes/
    car_total_minutes)와 같은 규칙 - 도보 옵션이 있으면 min(수단, 도보),
    없으면 수단 시간. 그 수단 옵션이 없는 구간은 None(집계 제외)."""
    if not leg.options:
        return None
    if day_mode is None:
        return min(option.minutes for option in leg.options)
    mode_minutes = next((option.minutes for option in leg.options if option.mode == day_mode), None)
    if mode_minutes is None:
        return None
    walk_minutes = next((option.minutes for option in leg.options if option.mode == "walk"), None)
    return min(mode_minutes, walk_minutes) if walk_minutes is not None else mode_minutes


def _leg_example(leg: RuleTravelLeg, minutes: int, response: RuleItineraryResponse) -> dict:
    return {
        "trip_days": response.days,
        "concepts": list(response.concepts or []),
        "day_number": leg.day_number,
        "from_name": leg.from_name,
        "to_name": leg.to_name,
        "minutes": minutes,
    }


def _summarize_accommodation_legs(entries: list[tuple[int, dict]]) -> dict:
    minutes = [value for value, _ in entries]
    top = sorted(entries, key=lambda entry: entry[0], reverse=True)[:MAX_ACCOMMODATION_EXAMPLES_LISTED]
    return {
        "leg_count": len(minutes),
        "avg_minutes": round(sum(minutes) / len(minutes), 1) if minutes else 0.0,
        "max_minutes": max(minutes) if minutes else 0,
        "over_60min_count": sum(1 for value in minutes if value > 60),
        "top_examples": [example for _, example in top],
    }


def compute_metrics(
    city: str,
    responses: list[tuple[RuleItineraryResponse | None, str | None]],
    day_mode: str | None = None,
) -> dict:
    """day_mode: 60·90분 초과와 숙소 구간 시간을 셀 수단("transit"/"car").
    None이면 Q1 이전과 같이 구간마다 가장 빠른 수단 시간으로 센다(legacy)."""
    tour_prefix = f"{city}-tour-"

    errors = 0
    empty_days = 0
    activity_item_count = 0
    new_item_count = 0
    place_item_counts: Counter[str] = Counter()
    place_names: dict[str, str] = {}
    existing_place_counts: Counter[str] = Counter()
    accommodation_missing = 0
    nights_ge1_scenario_count = 0
    accommodation_counts: Counter[str] = Counter()
    accommodation_names: dict[str, str] = {}
    meal_count = 0
    meal_distances: list[float] = []
    meal_over_20km: list[dict] = []
    leg_minutes: list[float] = []
    travel_over_60min = 0
    travel_over_90min = 0
    travel_over_90min_examples: list[dict] = []
    travel_over_60min_examples: list[tuple[int, dict]] = []
    total_day_count = 0
    day_duration_warning_count = 0
    day_duration_warning_by_trip_days: Counter[int] = Counter()
    last_legs_to_accommodation: list[tuple[int, dict]] = []
    first_legs_from_accommodation: list[tuple[int, dict]] = []

    for response, error in responses:
        if error is not None:
            errors += 1
            continue
        if response is None:
            continue

        if response.nights >= 1:
            nights_ge1_scenario_count += 1
            if response.accommodation_recommendation is None:
                accommodation_missing += 1
            else:
                accommodation = response.accommodation_recommendation
                accommodation_counts[accommodation.id] += 1
                accommodation_names[accommodation.id] = accommodation.name

        items_by_day: Counter[int] = Counter()
        for item in response.items:
            items_by_day[item.day_number] += 1
            activity_item_count += 1
            if item.place_id:
                place_item_counts[item.place_id] += 1
                place_names[item.place_id] = item.place_name
                if item.place_id.startswith(tour_prefix):
                    new_item_count += 1
                else:
                    existing_place_counts[item.place_id] += 1

        for day_number in range(1, response.days + 1):
            if items_by_day.get(day_number, 0) == 0:
                empty_days += 1

        meal_count += len(response.meal_recommendations)

        total_day_count += response.days
        warning_count = len(response.day_duration_warnings)
        day_duration_warning_count += warning_count
        day_duration_warning_by_trip_days[response.days] += warning_count

        for day_travel in response.day_travel:
            for leg in day_travel.legs:
                minutes = leg_minutes_for_mode(leg, day_mode)
                if minutes is None:
                    continue
                leg_minutes.append(minutes)
                if minutes > 90:
                    travel_over_90min += 1
                    travel_over_90min_examples.append(
                        {
                            "day_number": leg.day_number,
                            "from_name": leg.from_name,
                            "to_name": leg.to_name,
                            "minutes": minutes,
                        }
                    )
                if minutes > 60:
                    travel_over_60min += 1
                    travel_over_60min_examples.append((minutes, _leg_example(leg, minutes, response)))
                if response.nights >= 1:
                    if leg.to_kind == "accommodation":
                        last_legs_to_accommodation.append((minutes, _leg_example(leg, minutes, response)))
                    if leg.from_kind == "accommodation":
                        first_legs_from_accommodation.append((minutes, _leg_example(leg, minutes, response)))
                if leg.to_kind == "meal":
                    meal_distances.append(leg.distance_km)
                    if leg.distance_km > 20:
                        meal_over_20km.append(
                            {
                                "day_number": leg.day_number,
                                "from_name": leg.from_name,
                                "to_name": leg.to_name,
                                "distance_km": round(leg.distance_km, 2),
                            }
                        )

    busiest_places = [
        {"place_id": place_id, "place_name": place_names.get(place_id, place_id), "count": count,
         "share_pct": round(count / activity_item_count * 100, 2) if activity_item_count else 0.0}
        for place_id, count in place_item_counts.most_common(3)
    ]
    busiest_accommodations = [
        {"accommodation_id": acc_id, "accommodation_name": accommodation_names.get(acc_id, acc_id), "count": count,
         "share_pct": round(count / nights_ge1_scenario_count * 100, 2) if nights_ge1_scenario_count else 0.0}
        for acc_id, count in accommodation_counts.most_common(3)
    ]
    top_60_examples = sorted(travel_over_60min_examples, key=lambda entry: entry[0], reverse=True)

    return {
        # Q1(2026.12.30)에 추가 - 어떤 수단 시간으로 셌는지("shortest"는 legacy).
        "travel_minutes_basis": day_mode or "shortest",
        "errors": errors,
        "empty_days": empty_days,
        "activity_item_count": activity_item_count,
        "unique_place_count": len(place_item_counts),
        "new_place_share_pct": round(new_item_count / activity_item_count * 100, 2) if activity_item_count else 0.0,
        "busiest_places": busiest_places,
        "meal_recommendation_count": meal_count,
        "meal_distance_avg_km": round(sum(meal_distances) / len(meal_distances), 2) if meal_distances else 0.0,
        "meal_distance_max_km": round(max(meal_distances), 2) if meal_distances else 0.0,
        "meal_over_20km_count": len(meal_over_20km),
        "meal_over_20km_examples": meal_over_20km[:MAX_EXAMPLES_LISTED],
        "travel_leg_count": len(leg_minutes),
        "travel_over_60min_count": travel_over_60min,
        "travel_over_90min_count": travel_over_90min,
        "travel_over_90min_examples": travel_over_90min_examples[:MAX_EXAMPLES_LISTED],
        "accommodation_missing_count": accommodation_missing,
        "nights_ge1_scenario_count": nights_ge1_scenario_count,
        "busiest_accommodations": busiest_accommodations,
        "existing_place_exposure": {
            place_names.get(place_id, place_id): count for place_id, count in existing_place_counts.items()
        },
        # --- Q1(2026.12.30)에 추가한 지표(판정에는 쓰지 않는다, 보고만) ---
        "travel_over_60min_examples": [example for _, example in top_60_examples[:MAX_EXAMPLES_LISTED]],
        "total_day_count": total_day_count,
        "day_duration_warning_count": day_duration_warning_count,
        "day_duration_warning_pct": (
            round(day_duration_warning_count / total_day_count * 100, 2) if total_day_count else 0.0
        ),
        "day_duration_warning_by_trip_days": {
            str(days): day_duration_warning_by_trip_days.get(days, 0) for days in sorted(day_duration_warning_by_trip_days)
        },
        "accommodation_last_leg": _summarize_accommodation_legs(last_legs_to_accommodation),
        "accommodation_first_leg": _summarize_accommodation_legs(first_legs_from_accommodation),
        "top3_accommodation_share_pct": round(sum(entry["share_pct"] for entry in busiest_accommodations), 2),
    }


def judge(metrics: dict) -> dict:
    checks = {
        "errors": (metrics["errors"], ACTIVATION_CRITERIA["errors"]),
        "empty_days": (metrics["empty_days"], ACTIVATION_CRITERIA["empty_days"]),
        "accommodation_missing": (metrics["accommodation_missing_count"], ACTIVATION_CRITERIA["accommodation_missing"]),
        "travel_over_90min": (metrics["travel_over_90min_count"], ACTIVATION_CRITERIA["travel_over_90min"]),
        "travel_over_60min": (metrics["travel_over_60min_count"], ACTIVATION_CRITERIA["travel_over_60min"]),
        "meal_over_20km": (metrics["meal_over_20km_count"], ACTIVATION_CRITERIA["meal_over_20km"]),
    }
    checks_result = {name: {"value": value, "limit": limit, "passed": value <= limit} for name, (value, limit) in checks.items()}
    return {"checks": checks_result, "passed": all(check["passed"] for check in checks_result.values())}


def scenario_key(days: int, concepts: list[str], start_date: date) -> str:
    return f"{days}d/{'+'.join(concepts)}/{start_date.isoformat()}"


def run_city_scenarios(city: str, states: list[str], transport: str = DEFAULT_TRANSPORT) -> dict:
    day_mode = resolve_day_mode(city, transport)
    base_catalog = load_base_catalog(city)
    result: dict[str, dict] = {}
    for state in states:
        state_catalog = apply_state(base_catalog, state)
        service = RuleItineraryService(catalog_provider=_StateCatalogProvider(state_catalog))
        keys = []
        responses = []
        for days in GRID_DAYS:
            for concepts in GRID_CONCEPTS:
                for start_date in GRID_START_DATES:
                    keys.append(scenario_key(days, concepts, start_date))
                    responses.append(run_one_scenario(service, city, days, concepts, start_date, day_mode))
        metrics = compute_metrics(city, responses, day_mode)
        result[state] = {
            "transport": transport,
            "metrics": metrics,
            "judgement": judge(metrics),
            # 시나리오별 활동 장소 id(일정 순서) - 기준 사이 장소 구성 비교용(Q1).
            "scenario_place_ids": {
                key: ([item.place_id for item in response.items] if response is not None else None)
                for key, (response, _error) in zip(keys, responses)
            },
        }
    return result


def default_json_path(city: str, transport: str = DEFAULT_TRANSPORT) -> Path:
    return LOCAL_ONLY_REPORTS_DIR / city / f"scenario_compare_{transport}.json"


def describe_transport(city: str, transport: str) -> str:
    day_mode = resolve_day_mode(city, transport)
    if day_mode is None:
        return "legacy(요청에 이동수단 없음, 구간별 최단 수단 시간)"
    label = {"transit": "대중교통", "car": "자동차"}.get(day_mode, day_mode)
    source = "도시 프로필 기본값 " if transport == "profile" else ""
    return f"{transport}({source}{label} - 요청·구간 시간 모두 {label}, 도보가 더 짧은 구간은 도보)"


def _format_accommodation_leg(summary: dict) -> str:
    return (f"평균 {summary['avg_minutes']}분, 최대 {summary['max_minutes']}분, "
            f"60분 초과 {summary['over_60min_count']}(구간 {summary['leg_count']}개)")


def print_report(city: str, result: dict, transport: str = DEFAULT_TRANSPORT) -> None:
    scenario_count = len(GRID_DAYS) * len(GRID_CONCEPTS) * len(GRID_START_DATES)
    print(f"이동수단 기준: {describe_transport(city, transport)}")
    print(f"=== {city} - {scenario_count}개 시나리오 비교 ===")
    for state, state_result in result.items():
        metrics = state_result["metrics"]
        judgement = state_result["judgement"]
        print(f"\n--- state={state} ---")
        print(f"오류: {metrics['errors']}, 빈 날: {metrics['empty_days']}")
        print(f"활동 항목: {metrics['activity_item_count']}, 고유 장소: {metrics['unique_place_count']}, "
              f"신규 노출 비중: {metrics['new_place_share_pct']}%")
        if metrics["busiest_places"]:
            top = metrics["busiest_places"][0]
            print(f"최다 점유(보고만): {top['share_pct']}%({top['place_name']} {top['count']})")
        print(f"식사 추천 수: {metrics['meal_recommendation_count']}, "
              f"식사 평균 거리: {metrics['meal_distance_avg_km']}km, 최대 거리: {metrics['meal_distance_max_km']}km, "
              f"20km 초과: {metrics['meal_over_20km_count']}")
        print(f"이동 구간 수: {metrics['travel_leg_count']}, "
              f"60분 초과: {metrics['travel_over_60min_count']}, 90분 초과: {metrics['travel_over_90min_count']}")
        print(f"숙소 추천 없음(1박 이상 {metrics['nights_ge1_scenario_count']}개 중): "
              f"{metrics['accommodation_missing_count']}")
        if metrics["busiest_accommodations"]:
            top_acc = metrics["busiest_accommodations"][0]
            print(f"숙소 최다 추천 비중(보고만): {top_acc['share_pct']}%({top_acc['accommodation_name']} {top_acc['count']}), "
                  f"상위 3곳 비중: {metrics['top3_accommodation_share_pct']}%")
        print(f"과밀 경고(보고만): {metrics['day_duration_warning_count']}/{metrics['total_day_count']}일 "
              f"({metrics['day_duration_warning_pct']}%), 일정 길이별: {metrics['day_duration_warning_by_trip_days']}")
        print(f"하루 마지막 구간 -> 숙소(보고만): {_format_accommodation_leg(metrics['accommodation_last_leg'])}")
        print(f"숙소 -> 하루 첫 구간(보고만): {_format_accommodation_leg(metrics['accommodation_first_leg'])}")

        print("활성화 기준 판정:")
        for name, check in judgement["checks"].items():
            status = "통과" if check["passed"] else "실패"
            print(f"  {name}: {check['value']} (기준 {check['limit']} 이하) -> {status}")
        print(f"전체 판정: {'통과' if judgement['passed'] else '실패'}")

        if metrics["travel_over_60min_examples"]:
            print(f"60분 초과 상위 구간(최대 {MAX_EXAMPLES_LISTED}건): {metrics['travel_over_60min_examples']}")
        if metrics["travel_over_90min_examples"]:
            print(f"90분 초과 구간(최대 {MAX_EXAMPLES_LISTED}건): {metrics['travel_over_90min_examples']}")
        if metrics["meal_over_20km_examples"]:
            print(f"식사 20km 초과(최대 {MAX_EXAMPLES_LISTED}건): {metrics['meal_over_20km_examples']}")
        if metrics["accommodation_last_leg"]["top_examples"]:
            print(f"마지막 구간 -> 숙소 상위(최대 {MAX_ACCOMMODATION_EXAMPLES_LISTED}건): "
                  f"{metrics['accommodation_last_leg']['top_examples']}")
        if metrics["accommodation_first_leg"]["top_examples"]:
            print(f"숙소 -> 첫 구간 상위(최대 {MAX_ACCOMMODATION_EXAMPLES_LISTED}건): "
                  f"{metrics['accommodation_first_leg']['top_examples']}")
        if metrics["existing_place_exposure"]:
            print(f"기존 장소 노출 횟수(보고만): {metrics['existing_place_exposure']}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="84개 시나리오(일수 x 컨셉 x 출발일)로 한 도시의 일정 생성 품질을 비교하고 활성화 기준을 판정한다."
    )
    parser.add_argument("--city", required=True, help="비교할 도시")
    parser.add_argument(
        "--states",
        default=",".join(ALL_STATES),
        help="쉼표로 구분된 상태 목록(current/main/all 중). 기본값은 셋 다.",
    )
    parser.add_argument(
        "--transport",
        default=DEFAULT_TRANSPORT,
        choices=TRANSPORT_CHOICES,
        help="이동수단 기준 - profile(기본, 도시 프로필 기본 수단)/transit/car/legacy(이전 방식: 요청에 수단 없음, 최단 수단).",
    )
    parser.add_argument(
        "--json",
        default=None,
        help="결과를 이 경로에도 JSON으로 쓴다(기본: local_only/reports/<city>/scenario_compare_<transport>.json).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    states = [state.strip() for state in args.states.split(",") if state.strip()]

    result = run_city_scenarios(args.city, states, args.transport)
    print_report(args.city, result, args.transport)

    json_path = Path(args.json) if args.json else default_json_path(args.city, args.transport)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n결과 저장: {json_path}")


if __name__ == "__main__":
    main()
