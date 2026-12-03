from typing import Literal

from pydantic import BaseModel, ConfigDict


class ItineraryItemImage(BaseModel):
    """One licensed photo for a place, collected OFFLINE by
    scripts/fetch_place_images.py (TourAPI detailImage2/detailCommon2,
    read-only - see docs/place_images.md). Never fetched from TourAPI at
    request time. license is always "kogl1" (공공누리 제1유형, 출처표시 -
    변형 허용) - 2026-12-03 결정으로 3유형은 제외했다. 유형을 확인할 수
    없는 사진은 수집 자체를 하지 않으므로 그 외 값은 없다."""

    url: str
    license: Literal["kogl1"]
    source: Literal["한국관광공사"] = "한국관광공사"


class ItineraryItemCreate(BaseModel):
    day_number: int
    time_slot: str
    place_name: str
    category: str
    notes: str | None = None


class ItineraryItemUpdate(BaseModel):
    day_number: int | None = None
    time_slot: str | None = None
    place_name: str | None = None
    category: str | None = None
    notes: str | None = None


class ItineraryItemResponse(BaseModel):
    id: int
    trip_id: int
    day_number: int
    time_slot: str
    place_name: str
    category: str
    notes: str | None
    # Not stored on the ItineraryItem row itself - backfilled at read time
    # from the destination city's catalog JSON by place name (see
    # trips/services/service.py's _attach_itinerary_coordinates). None when
    # the catalog has no coordinates for this place name.
    latitude: float | None = None
    longitude: float | None = None
    # Not stored on the ItineraryItem row itself - backfilled at read time
    # from the offline-collected place photo catalog by place name (see
    # trips/services/service.py's _attach_itinerary_images). None when no
    # licensed photo is available for this place name.
    image: ItineraryItemImage | None = None

    model_config = ConfigDict(from_attributes=True)
