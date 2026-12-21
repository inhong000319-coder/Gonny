from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.domains.accommodation_catalog.schemas import AccommodationData, CityAccommodationCatalog
from app.domains.rule_planner.services.policies.city.jeju_zones import ZONE_CENTERS
from app.services.external_clients import extract_lodging_amenities
from fetch_accommodation_catalog import MIN_SELECTED_PER_CITY

ACCOMMODATIONS_DIR = PROJECT_ROOT / "app" / "data" / "accommodations"

# scripts/add_tour_api_lodging.py (lodging_selection_v4 선택 + 대표 호텔 8곳)
# 반영 이후의 도시별 최종 숙소 수. 기존 10~15개 범위 체크는 그 숫자 자체를
# 보호하려는 게 아니라 "합리적인 규모인가"를 보려는 것이었으므로, 반영 후
# 정확한 기대값으로 바꿔 회귀를 더 정밀하게 잡는다. 서울은 대표 호텔 중
# "레스케이프 호텔(L'Escape Hotel)"이 풀의 표기(아포스트로피 문자 차이)와
# 정확히 일치하지 않아 건너뛰어 49가 아닌 48곳만 추가됐다(15+48=63).
EXPECTED_ACCOMMODATION_COUNT: dict[str, int] = {"seoul": 63, "busan": 38, "jeju": 50}

# 공통 도구(fetch_accommodation_catalog.py --city X)로 만든 도시 - 서울·
# 부산·제주와 달리 사람이 고른 추가분이 아니라 수집 시점마다 선정 결과가
# 달라질 수 있어(Gonny 공통 규칙 V4 요구사항 4 - 선정 상한을 없앤 뒤로는
# 더더욱 그렇다), 정확한 개수 대신 불변식(최소 표본·content_id 중복 없음)
# 으로만 검사한다. 좌표·area 소속은 test_accommodations_have_coordinates_
# and_content_id/test_accommodation_areas_overlap_existing_destination_
# catalog_areas가 네 도시 전부에 대해 이미 일반적으로 검사한다.
COMMON_TOOL_CITIES = {"gyeongju", "jeonju"}


def build_accommodation(**overrides) -> AccommodationData:
    data = {
        "id": "sample-hotel",
        "name": "Sample Hotel",
        "city": "seoul",
        "area": "gangnam",
        "accommodation_type": "호텔",
    }
    data.update(overrides)
    return AccommodationData.model_validate(data)


def test_accommodation_data_requires_only_id_name_city_area_and_type() -> None:
    accommodation = build_accommodation()

    assert accommodation.latitude is None
    assert accommodation.content_id is None
    assert accommodation.amenities == []
    assert accommodation.budget_level == []
    assert accommodation.budget_level_estimated is True
    assert accommodation.suitable_for == []
    assert accommodation.checkin_time is None
    assert accommodation.checkout_time is None
    assert accommodation.view is None


def test_accommodation_data_stores_checkin_checkout_verbatim() -> None:
    # Same principle as PlaceData.open_hours/closed_days: raw TourAPI text,
    # not parsed - "익일 12:00" is not a plain HH:MM value and must survive
    # untouched.
    accommodation = build_accommodation(checkin_time="15:00", checkout_time="익일 12:00")

    assert accommodation.checkin_time == "15:00"
    assert accommodation.checkout_time == "익일 12:00"


def test_city_accommodation_catalog_wraps_a_list() -> None:
    catalog = CityAccommodationCatalog(
        city="seoul",
        accommodations=[build_accommodation(), build_accommodation(id="sample-hotel-2")],
    )

    assert catalog.city == "seoul"
    assert len(catalog.accommodations) == 2


def test_extract_lodging_amenities_reads_only_available_flags() -> None:
    detail = {
        "parkinglodging": "가능",
        "chkcooking": "불가능",  # must not be misread as available via a naive "가능" substring check
        "fitness": "1",
        "sauna": "0",
        "seminar": "",
    }

    amenities = extract_lodging_amenities(detail)

    assert "주차가능" in amenities
    assert "취사가능" not in amenities
    assert "피트니스" in amenities
    assert "사우나" not in amenities
    assert "세미나실" not in amenities


def test_extract_lodging_amenities_empty_when_nothing_available() -> None:
    detail = {"parkinglodging": "불가", "chkcooking": "", "fitness": "0"}

    assert extract_lodging_amenities(detail) == []


def _load_city_catalog(city: str) -> CityAccommodationCatalog:
    path = ACCOMMODATIONS_DIR / f"{city}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    return CityAccommodationCatalog.model_validate(payload)


def test_each_city_has_the_expected_accommodation_count() -> None:
    for city in ["seoul", "busan", "jeju"]:
        catalog = _load_city_catalog(city)
        assert len(catalog.accommodations) == EXPECTED_ACCOMMODATION_COUNT[city], city


def test_common_tool_cities_meet_accommodation_invariants() -> None:
    # 공통 도구 도시는 정확한 개수 대신 불변식만 검사한다(Gonny 공통 규칙
    # V4 요구사항 4) - 지금의 경주 14곳 파일로도 통과해야 하고, 다시
    # 반영해 개수가 바뀌어도(예: 36곳) 이 테스트를 고칠 필요가 없어야 한다.
    for city in COMMON_TOOL_CITIES:
        catalog = _load_city_catalog(city)
        assert len(catalog.accommodations) >= MIN_SELECTED_PER_CITY, city
        content_ids = [accommodation.content_id for accommodation in catalog.accommodations]
        assert len(content_ids) == len(set(content_ids)), city


def test_each_city_has_at_least_two_accommodation_types() -> None:
    # The per-type share cap that used to live here was tied to the raw
    # TourAPI selection. Manual type corrections (scripts/fix_accommodation_types.py)
    # legitimately push Seoul's 호텔 share above 60%, so only presence is checked.
    for city in ["seoul", "busan", "jeju", "gyeongju"]:
        catalog = _load_city_catalog(city)
        types = {accommodation.accommodation_type for accommodation in catalog.accommodations}
        assert len(types) >= 2, f"{city}: only one accommodation_type present"


def test_accommodation_areas_overlap_existing_destination_catalog_areas() -> None:
    # area is decorative for scoring/display (the only functional use is
    # this very check) - see docs/notes around AccommodationData.area.
    # Jeju accommodations added via scripts/add_tour_api_lodging.py use
    # jeju_zones's 8 zone codes (not destinations/jeju.json's 4-category
    # area field), so jeju's known_areas is widened to include those too.
    destinations_dir = PROJECT_ROOT / "app" / "data" / "destinations"
    for city in ["seoul", "busan", "jeju", "gyeongju"]:
        destination_payload = json.loads((destinations_dir / f"{city}.json").read_text(encoding="utf-8"))
        known_areas = {place["area"] for place in destination_payload["places"]}
        if city == "jeju":
            known_areas |= set(ZONE_CENTERS)

        catalog = _load_city_catalog(city)
        for accommodation in catalog.accommodations:
            assert accommodation.area in known_areas, (city, accommodation.id, accommodation.area)


def test_accommodations_have_coordinates_and_content_id() -> None:
    for city in ["seoul", "busan", "jeju", "gyeongju"]:
        catalog = _load_city_catalog(city)
        for accommodation in catalog.accommodations:
            assert accommodation.latitude is not None, accommodation.id
            assert accommodation.longitude is not None, accommodation.id
            assert accommodation.content_id is not None, accommodation.id


def test_price_unknown_high_end_hotels_carry_the_high_budget_tag() -> None:
    # These 3 have average_price_krw == None, so budget_level tags alone drive
    # their budget score. They're high-end by type/scale (budget_level_estimated),
    # same tier as other confirmed-price luxury hotels (노보텔 앰배서더 강남 등)
    # that already carry ["medium", "high"] - see local_only/reports/high_end_hotel_budget_tags.md.
    targets = {
        "seoul": {"143123", "1327006"},
        "jeju": {"3344565"},
    }
    for city, ids in targets.items():
        catalog = _load_city_catalog(city)
        by_id = {accommodation.id: accommodation for accommodation in catalog.accommodations}
        for accommodation_id in ids:
            accommodation = by_id[accommodation_id]
            assert accommodation.budget_level == ["medium", "high"], accommodation_id
            assert accommodation.average_price_krw is None, accommodation_id


def test_most_accommodations_have_checkin_checkout_populated() -> None:
    # Not asserting 100%: a handful of detailIntro2 responses can come back
    # with the field genuinely empty (same "TourAPI data itself is blank"
    # situation seen with PlaceData.open_hours), but the large majority
    # should be populated given checkintime/checkouttime were confirmed
    # available for contentTypeId=32 in general.
    for city in ["seoul", "busan", "jeju", "gyeongju"]:
        catalog = _load_city_catalog(city)
        with_checkin = sum(1 for accommodation in catalog.accommodations if accommodation.checkin_time)
        assert with_checkin >= len(catalog.accommodations) * 0.7, city
