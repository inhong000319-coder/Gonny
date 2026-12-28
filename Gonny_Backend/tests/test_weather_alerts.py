from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.schemas import CityPlaceCatalog, PlaceData
from app.domains.rule_planner.schemas import NormalizedRuleRequest
from app.domains.rule_planner.services.weather_alerts import build_weather_alerts

A_START_DATE = date(2026, 6, 1)  # day_number 1 -> 2026-06-01, day 2 -> 06-02, ...


class FakeWeatherClient:
    """Stand-in for OpenWeatherClient - returns canned forecasts, or
    raises, without any real network access. Records every call's
    (destination, lat, lon) so tests can assert which lookup form
    build_weather_report actually used (Gonny 공통 규칙 V1, 2026.12.16 -
    좌표 조회 분기 확인용)."""

    def __init__(self, forecasts: list[dict] | None = None, raise_error: bool = False):
        self._forecasts = forecasts if forecasts is not None else []
        self._raise_error = raise_error
        self.calls: list[dict] = []

    def fetch_5day_forecast(
        self,
        destination: str | None = None,
        *,
        lat: float | None = None,
        lon: float | None = None,
        allow_mock_fallback: bool = True,
    ) -> list[dict]:
        self.calls.append({"destination": destination, "lat": lat, "lon": lon})
        if self._raise_error:
            raise RuntimeError("simulated failure")
        return self._forecasts


def build_place(**overrides) -> PlaceData:
    data = {
        "id": "sample-place",
        "name": "Sample Place",
        "activity_type": ["sightseeing"],
        "budget_level": ["low", "medium", "high"],
        "suitable_for": ["solo", "couple", "friend", "family"],
        "time_fit": ["morning", "afternoon", "evening"],
        "area": "city-center",
        "duration_hours": 2,
        "priority": 7,
        "pace": ["easy", "tight"],
        "mobility": ["walkable"],
        "summary": "sample summary",
    }
    data.update(overrides)
    return PlaceData.model_validate(data)


def build_catalog(places: list[PlaceData]) -> CityPlaceCatalog:
    return CityPlaceCatalog(continent="asia", country="korea", city="seoul", places=places)


def build_request(**overrides) -> NormalizedRuleRequest:
    data = {
        "continent": "asia",
        "country": "korea",
        "city": "seoul",
        "travelers": 2,
        "nights": 1,
        "days": 1,
        "budget_band": "medium",
        "concepts": ["sightseeing"],
        "style": "easy",
        "companion_type": "friend",
        "start_date": A_START_DATE,
    }
    data.update(overrides)
    return NormalizedRuleRequest.model_validate(data)


def forecast_for(day_offset: int, *, condition: str, precipitation_mm: float) -> dict:
    return {
        "forecast_date": A_START_DATE + timedelta(days=day_offset),
        "condition": condition,
        "min_temp_c": 10.0,
        "max_temp_c": 18.0,
        "precipitation_mm": precipitation_mm,
    }


def test_moderate_rain_flags_all_outdoor_and_mixed_places() -> None:
    # 12mm/3h = 4mm/h, at/above the 3mm/h "보통 비" threshold.
    outdoor_place = build_place(id="outdoor-place", area="area-a", setting="outdoor", rain_sensitive_light=False)
    mixed_place = build_place(id="mixed-place", area="area-a", setting="mixed", rain_sensitive_light=False)
    indoor_place = build_place(id="indoor-place", area="area-a", setting="indoor")
    catalog = build_catalog([outdoor_place, mixed_place, indoor_place])
    request = build_request()
    weather_client = FakeWeatherClient([forecast_for(0, condition="rain", precipitation_mm=12.0)])

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [outdoor_place, mixed_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.day_number == 1
    assert alert.condition == "rain"
    assert set(alert.affected_place_names) == {outdoor_place.name, mixed_place.name}


def test_light_rain_only_flags_rain_sensitive_light_places() -> None:
    # 3mm/3h = 1mm/h, below the 3mm/h "보통 비" threshold -> "약한 비".
    sensitive_place = build_place(
        id="sensitive-place", area="area-a", setting="outdoor", rain_sensitive_light=True
    )
    ordinary_outdoor_place = build_place(
        id="ordinary-outdoor-place", area="area-a", setting="outdoor", rain_sensitive_light=False
    )
    catalog = build_catalog([sensitive_place, ordinary_outdoor_place])
    request = build_request()
    weather_client = FakeWeatherClient([forecast_for(0, condition="rain", precipitation_mm=3.0)])

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [sensitive_place, ordinary_outdoor_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert len(alerts) == 1
    assert alerts[0].affected_place_names == [sensitive_place.name]


def test_weather_alerts_empty_when_forecast_client_returns_nothing() -> None:
    # Represents "no API key" / a handled failure - fetch_5day_forecast()
    # itself already returns [] in that case (allow_mock_fallback=False).
    outdoor_place = build_place(id="outdoor-place", setting="outdoor")
    catalog = build_catalog([outdoor_place])
    request = build_request()
    weather_client = FakeWeatherClient([])

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [outdoor_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert alerts == []


def test_weather_alerts_empty_when_forecast_client_raises() -> None:
    # Extra safety net: even if the client misbehaves and raises outright
    # (not just returns []), build_weather_alerts must not propagate it.
    outdoor_place = build_place(id="outdoor-place", setting="outdoor")
    catalog = build_catalog([outdoor_place])
    request = build_request()
    weather_client = FakeWeatherClient(raise_error=True)

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [outdoor_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert alerts == []


def test_weather_alerts_empty_when_no_start_date() -> None:
    outdoor_place = build_place(id="outdoor-place", setting="outdoor")
    catalog = build_catalog([outdoor_place])
    request = build_request(start_date=None)
    weather_client = FakeWeatherClient([forecast_for(0, condition="rain", precipitation_mm=12.0)])

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [outdoor_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert alerts == []


def test_weather_alerts_skips_days_outside_the_5day_forecast_range() -> None:
    outdoor_place = build_place(id="outdoor-place", setting="outdoor")
    catalog = build_catalog([outdoor_place])
    request = build_request(days=3)
    # Only day 1 has a forecast entry; day 3's date (start_date + 2) isn't
    # covered - simulating a trip date past OpenWeatherMap's 5-day limit.
    weather_client = FakeWeatherClient([forecast_for(0, condition="rain", precipitation_mm=12.0)])

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [outdoor_place], 3: [outdoor_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert [alert.day_number for alert in alerts] == [1]


def test_clear_or_cloudy_days_produce_no_alert() -> None:
    outdoor_place = build_place(id="outdoor-place", setting="outdoor")
    catalog = build_catalog([outdoor_place])
    request = build_request()
    weather_client = FakeWeatherClient([forecast_for(0, condition="clear", precipitation_mm=0.0)])

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [outdoor_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert alerts == []


def test_suggested_alternatives_prefer_same_area_and_respect_budget_and_companion_filters() -> None:
    outdoor_place = build_place(id="outdoor-place", area="area-a", setting="outdoor")
    # Matches budget/companion and is in the same area - should be preferred.
    best_match = build_place(
        id="indoor-same-area",
        name="Indoor Same Area",
        area="area-a",
        setting="indoor",
        budget_level=["medium"],
        suitable_for=["friend"],
        priority=5,
    )
    # Matches budget/companion but a different area.
    other_area_match = build_place(
        id="indoor-other-area",
        name="Indoor Other Area",
        area="area-b",
        setting="indoor",
        budget_level=["medium"],
        suitable_for=["friend"],
        priority=9,
    )
    # Same area but doesn't match budget/companion at all.
    unmatched_same_area = build_place(
        id="indoor-unmatched",
        name="Indoor Unmatched",
        area="area-a",
        setting="indoor",
        budget_level=["high"],
        suitable_for=["solo"],
        priority=10,
    )
    catalog = build_catalog([outdoor_place, best_match, other_area_match, unmatched_same_area])
    request = build_request(budget_band="medium", companion_type="friend")
    weather_client = FakeWeatherClient([forecast_for(0, condition="rain", precipitation_mm=12.0)])

    alerts = build_weather_alerts(
        request=request,
        day_place_map={1: [outdoor_place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert len(alerts) == 1
    suggestions = alerts[0].suggested_alternatives
    assert suggestions[0] == best_match.name
    assert unmatched_same_area.name not in suggestions


# --- 도시 프로필 기반 날씨 조회 (Gonny 공통 규칙 V1, 2026.12.16) -----------


def test_seoul_still_queries_openweather_by_name_not_coordinates() -> None:
    """서울(weather_query="Seoul,KR" 있음)은 기존과 글자 그대로 같은
    요청 파라미터(q=Seoul,KR)로 조회해야 한다 - 프로필 분리로 이 경로가
    바뀌면 안 된다."""
    place = build_place(id="p", area="a", setting="outdoor")
    catalog = build_catalog([place])
    request = build_request(city="seoul")
    weather_client = FakeWeatherClient([forecast_for(0, condition="clear", precipitation_mm=0.0)])

    build_weather_alerts(
        request=request,
        day_place_map={1: [place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert weather_client.calls == [{"destination": "Seoul,KR", "lat": None, "lon": None}]


def test_gyeongju_queries_openweather_by_coordinates() -> None:
    """경주는 weather_query가 없고 weather_lat_lng만 있어, 이름이 아니라
    좌표(lat=35.86, lon=129.22)로 조회해야 한다(네트워크 없이 목킹)."""
    place = build_place(id="p", area="a", setting="outdoor")
    catalog = CityPlaceCatalog(continent="asia", country="korea", city="gyeongju", places=[place])
    request = build_request(city="gyeongju")
    weather_client = FakeWeatherClient([forecast_for(0, condition="clear", precipitation_mm=0.0)])

    build_weather_alerts(
        request=request,
        day_place_map={1: [place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert weather_client.calls == [{"destination": None, "lat": 35.86, "lon": 129.22}]


def test_jeonju_queries_openweather_by_coordinates() -> None:
    """전주는 경주와 같은 방식(weather_query 없음, weather_lat_lng만 있음)
    이라 좌표(lat=35.82, lon=127.15)로 조회해야 한다(J3, 2026.12.28 - 전주
    노출 이후에도 네트워크 없이 목킹으로 확인)."""
    place = build_place(id="p", area="a", setting="outdoor")
    catalog = CityPlaceCatalog(continent="asia", country="korea", city="jeonju", places=[place])
    request = build_request(city="jeonju")
    weather_client = FakeWeatherClient([forecast_for(0, condition="clear", precipitation_mm=0.0)])

    build_weather_alerts(
        request=request,
        day_place_map={1: [place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert weather_client.calls == [{"destination": None, "lat": 35.82, "lon": 127.15}]


def test_city_with_no_weather_source_never_calls_the_client() -> None:
    place = build_place(id="p", area="a", setting="outdoor")
    catalog = CityPlaceCatalog(continent="asia", country="korea", city="nowhere", places=[place])
    request = build_request(city="nowhere")
    weather_client = FakeWeatherClient([forecast_for(0, condition="clear", precipitation_mm=0.0)])

    build_weather_alerts(
        request=request,
        day_place_map={1: [place]},
        city_catalog=catalog,
        weather_client=weather_client,
    )

    assert weather_client.calls == []
