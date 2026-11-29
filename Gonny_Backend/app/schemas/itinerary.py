from pydantic import BaseModel, ConfigDict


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

    model_config = ConfigDict(from_attributes=True)
