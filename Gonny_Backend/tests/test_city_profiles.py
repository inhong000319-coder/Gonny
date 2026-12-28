"""city_profiles로부터 계산되는 상수들이 리팩터 전 값과 정확히 같은지
고정한다(Gonny 공통 규칙 V1, 2026.12.16 요구사항 2 - "테스트로 고정한다").
"""
from app.domains.destination_catalog import city_profiles
from app.domains.destination_catalog.services.repository import (
    DestinationCatalogRepository,
    VISIBLE_CITY_CODES,
)
from app.domains.rule_planner.services import travel_estimate
from app.domains.rule_planner.services import weather_alerts
from app.domains.seasonal_feed import service as seasonal_feed_service
from app.services import external_clients


def test_visible_city_codes_unchanged() -> None:
    # 전주는 J3(2026.12.28)에서 활성화·노출됐다.
    assert VISIBLE_CITY_CODES == {"seoul", "busan", "jeju", "gyeongju", "jeonju"}
    assert city_profiles.VISIBLE_CITY_CODES == {"seoul", "busan", "jeju", "gyeongju", "jeonju"}


def test_supported_cities_unchanged() -> None:
    assert seasonal_feed_service.SUPPORTED_CITIES == ["seoul", "busan", "jeju", "gyeongju", "jeonju"]
    assert city_profiles.SUPPORTED_CITIES == ["seoul", "busan", "jeju", "gyeongju", "jeonju"]


def test_transit_speed_kmh_by_city_unchanged() -> None:
    expected = {"seoul": 25.0, "busan": 22.0, "jeju": 15.0, "jeonju": 16.0}
    assert travel_estimate.TRANSIT_SPEED_KMH_BY_CITY == expected
    assert city_profiles.TRANSIT_SPEED_KMH_BY_CITY == expected
    assert "gyeongju" not in travel_estimate.TRANSIT_SPEED_KMH_BY_CITY


def test_car_speed_kmh_by_city_unchanged() -> None:
    # 전주 car_speed_kmh는 J3(2026.12.28)에서 낮 재측정값 50.0으로 바뀌었다
    # (J1의 60.0은 밤 측정값이었다).
    expected = {"seoul": 20.0, "busan": 25.0, "jeju": 65.0, "gyeongju": 70.0, "jeonju": 50.0}
    assert travel_estimate.CAR_SPEED_KMH_BY_CITY == expected
    assert city_profiles.CAR_SPEED_KMH_BY_CITY == expected


def test_weather_query_city_by_code_unchanged() -> None:
    expected = {"seoul": "Seoul,KR", "busan": "Busan,KR", "jeju": "Jeju,KR"}
    assert weather_alerts.WEATHER_QUERY_CITY_BY_CODE == expected
    assert city_profiles.WEATHER_QUERY_CITY_BY_CODE == expected
    assert "gyeongju" not in weather_alerts.WEATHER_QUERY_CITY_BY_CODE


def test_tour_api_area_code_by_city_unchanged() -> None:
    expected = {"seoul": "1", "busan": "6", "jeju": "39"}
    assert external_clients.TOUR_API_AREA_CODE_BY_CITY == expected
    assert city_profiles.TOUR_API_AREA_CODE_BY_CITY == expected
    assert "gyeongju" not in external_clients.TOUR_API_AREA_CODE_BY_CITY


def test_tour_api_ldong_regn_cd_by_city_unchanged() -> None:
    expected = {"seoul": "11", "busan": "26", "jeju": "50", "gyeongju": "47", "jeonju": "52"}
    assert external_clients.TOUR_API_LDONG_REGN_CD_BY_CITY == expected
    assert city_profiles.TOUR_API_LDONG_REGN_CD_BY_CITY == expected


def test_list_city_options_fills_label_and_default_transport() -> None:
    repository = DestinationCatalogRepository()
    options_by_city = {
        option.city: option for option in repository.list_city_options(visible_only=True)
    }

    assert options_by_city["seoul"].city_label == "서울"
    assert options_by_city["seoul"].default_day_transport == "transit"
    assert options_by_city["busan"].city_label == "부산"
    assert options_by_city["busan"].default_day_transport == "transit"
    assert options_by_city["jeju"].city_label == "제주"
    assert options_by_city["jeju"].default_day_transport == "car"
    assert options_by_city["gyeongju"].city_label == "경주"
    assert options_by_city["gyeongju"].default_day_transport == "transit"
    assert options_by_city["jeonju"].city_label == "전주"
    assert options_by_city["jeonju"].default_day_transport == "transit"


def test_seasonal_feed_city_places_have_city_label() -> None:
    feed = seasonal_feed_service.SeasonalFeedService().get_seasonal_feed()
    label_by_city = {city_places.city: city_places.city_label for city_places in feed.cities}

    assert label_by_city["seoul"] == "서울"
    assert label_by_city["busan"] == "부산"
    assert label_by_city["jeju"] == "제주"
    assert label_by_city["gyeongju"] == "경주"
    assert label_by_city["jeonju"] == "전주"


def test_jeonju_profile_is_visible() -> None:
    """전주는 J3(2026.12.28)에서 84개 시나리오가 새 활성화 기준을 통과해
    노출 목록·탐색 피드·화면 도시 목록에 나온다(K9가 경주에 대해 확인한
    것과 같은 방식)."""
    assert "jeonju" in city_profiles.VISIBLE_CITY_CODES
    assert "jeonju" in city_profiles.SUPPORTED_CITIES
    assert "jeonju" in VISIBLE_CITY_CODES
    assert {"seoul", "busan", "jeju", "gyeongju"} <= city_profiles.VISIBLE_CITY_CODES

    repository = DestinationCatalogRepository()
    visible_cities = {option.city for option in repository.list_city_options(visible_only=True)}
    assert "jeonju" in visible_cities
