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
    assert VISIBLE_CITY_CODES == {"seoul", "busan", "jeju", "gyeongju"}
    assert city_profiles.VISIBLE_CITY_CODES == {"seoul", "busan", "jeju", "gyeongju"}


def test_supported_cities_unchanged() -> None:
    assert seasonal_feed_service.SUPPORTED_CITIES == ["seoul", "busan", "jeju", "gyeongju"]
    assert city_profiles.SUPPORTED_CITIES == ["seoul", "busan", "jeju", "gyeongju"]


def test_transit_speed_kmh_by_city_unchanged() -> None:
    # 전주(J1, 2026.12.17)는 비노출이지만 transit_speed_kmh는 None이 아니라
    # 이 dict에는 나타난다(VISIBLE_CITY_CODES와는 별개 - visible과 무관하게
    # _by_code 헬퍼는 값이 있는 모든 도시를 포함한다).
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


def test_seasonal_feed_city_places_have_city_label() -> None:
    feed = seasonal_feed_service.SeasonalFeedService().get_seasonal_feed()
    label_by_city = {city_places.city: city_places.city_label for city_places in feed.cities}

    assert label_by_city["seoul"] == "서울"
    assert label_by_city["busan"] == "부산"
    assert label_by_city["jeju"] == "제주"
    assert label_by_city["gyeongju"] == "경주"
    assert "jeonju" not in label_by_city


def test_jeonju_profile_is_not_visible() -> None:
    """전주(J1, 2026.12.17)는 CityProfile이 있지만 visible=False라 노출
    목록·탐색 피드·화면 도시 목록 어디에도 나오면 안 된다."""
    assert "jeonju" not in city_profiles.VISIBLE_CITY_CODES
    assert "jeonju" not in city_profiles.SUPPORTED_CITIES
    assert "jeonju" not in VISIBLE_CITY_CODES

    repository = DestinationCatalogRepository()
    visible_cities = {option.city for option in repository.list_city_options(visible_only=True)}
    assert "jeonju" not in visible_cities
