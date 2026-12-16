from typing import Literal

from pydantic import BaseModel, ConfigDict


class PlaceImage(BaseModel):
    """One licensed photo for a place, collected OFFLINE by
    scripts/fetch_place_images.py (TourAPI detailImage2/detailCommon2,
    read-only - see docs/place_images.md). Never fetched from TourAPI at
    request time. license is always "kogl1" (공공누리 제1유형, 출처표시 -
    변형 허용) - 2026-12-03 결정으로 3유형은 제외했다."""

    url: str
    license: Literal["kogl1"]
    source: Literal["한국관광공사"] = "한국관광공사"

    model_config = ConfigDict(str_strip_whitespace=True)


class PlaceItem(BaseModel):
    title: str
    # destinations/{city}.json의 activity_type 앞에서 최대 2개 - 카드/칩의
    # 보조 설명으로만 쓰인다.
    activity_tags: list[str]
    image: PlaceImage | None = None

    model_config = ConfigDict(str_strip_whitespace=True)


class CityPlaces(BaseModel):
    # Internal city code (seoul/busan/jeju), not a display label - the
    # frontend localizes this the same way it already does for other
    # city codes elsewhere (e.g. rule_planner's RuleItineraryResponse.city).
    city: str
    # 사람이 읽는 한글 표시명(city_profiles.CityProfile.label_ko) - 프로필이
    # 없으면 None, 프론트가 기존 cityLabelKo 표로 대체한다.
    city_label: str | None = None
    places: list[PlaceItem]


class SeasonalFeedResponse(BaseModel):
    cities: list[CityPlaces]
