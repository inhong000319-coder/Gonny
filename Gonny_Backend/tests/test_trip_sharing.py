from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.base import Base

# Trip's relationships reference these by class name - all must be
# imported so SQLAlchemy can resolve them when configuring Trip's mapper
# (same imports app/main.py does before Base.metadata.create_all).
import app.models.itinerary  # noqa: F401
import app.models.place_review  # noqa: F401
import app.models.travel_journal  # noqa: F401
import app.models.trip_stay  # noqa: F401
from app.domains.rule_planner.services.accommodation_scoring import load_city_accommodations
from app.domains.trips.schemas import ShareLinkCreateRequest, TripCreate
from app.domains.trips.services.service import (
    _compute_share_expires_at,
    _is_share_link_expired,
    trip_service,
)
from app.models.itinerary import ItineraryItem
from app.models.trip_stay import TripStay


@pytest.fixture()
def db_session():
    # Fresh in-memory SQLite per test - no DATABASE_URL/external DB needed,
    # matches Base's real table definitions exactly.
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine)
    session: Session = session_factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def create_trip(db: Session, **overrides):
    data = {
        "title": "테스트 여행",
        "destination": "seoul",
        "start_date": date(2026, 6, 1),
        "end_date": date(2026, 6, 3),
        "budget": 500000,
        "travel_style": "easy",
        "companion_type": "friend",
    }
    data.update(overrides)
    return trip_service.create_trip(db=db, request=TripCreate.model_validate(data))


# _compute_share_expires_at() / _is_share_link_expired() - pure functions


def test_compute_share_expires_at_1d_and_7d() -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert _compute_share_expires_at("1d", now=now) == now + timedelta(days=1)
    assert _compute_share_expires_at("7d", now=now) == now + timedelta(days=7)


def test_compute_share_expires_at_unlimited_returns_none() -> None:
    assert _compute_share_expires_at("unlimited") is None


def test_is_share_link_expired_none_never_expires() -> None:
    assert _is_share_link_expired(None) is False


def test_is_share_link_expired_compares_against_now() -> None:
    now = datetime(2026, 1, 10, tzinfo=timezone.utc)
    assert _is_share_link_expired(datetime(2026, 1, 5, tzinfo=timezone.utc), now=now) is True
    assert _is_share_link_expired(datetime(2026, 1, 20, tzinfo=timezone.utc), now=now) is False


def test_is_share_link_expired_handles_naive_datetime_from_sqlite() -> None:
    # SQLite doesn't preserve tzinfo on DateTime(timezone=True) columns -
    # a value read back can be naive even though written as aware. Must
    # not raise when comparing.
    naive_past = datetime(2020, 1, 1)
    assert _is_share_link_expired(naive_past) is True


# TripService.create_share_link() / get_trip_by_share_token() - DB-backed


def test_create_share_link_issues_a_token_and_url(db_session: Session) -> None:
    trip = create_trip(db_session)

    result = trip_service.create_share_link(
        db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="7d")
    )

    assert result.token
    assert result.share_url.endswith(f"/share/{result.token}")
    assert result.expires_at is not None


def test_create_share_link_unlimited_has_no_expiry(db_session: Session) -> None:
    trip = create_trip(db_session)

    result = trip_service.create_share_link(
        db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="unlimited")
    )

    assert result.expires_at is None


def test_get_trip_by_share_token_returns_the_trip(db_session: Session) -> None:
    trip = create_trip(db_session)
    result = trip_service.create_share_link(
        db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="7d")
    )

    fetched = trip_service.get_trip_by_share_token(db=db_session, token=result.token)

    assert fetched.id == trip.id


def test_get_trip_detail_backfills_coordinates_from_the_destination_catalog(db_session: Session) -> None:
    # 저장된 ItineraryItem에는 좌표 컬럼이 없다 - GET /trips/{id}(get_trip_detail)가
    # destination(seoul) 카탈로그에서 장소명으로 좌표를 찾아 응답 시점에
    # 채워 넣는지 확인한다. 공백/대소문자 차이도 매칭돼야 한다
    # (_normalize_place_name과 같은 기준).
    trip = create_trip(db_session)
    db_session.add_all(
        [
            ItineraryItem(trip_id=trip.id, day_number=1, time_slot="morning", place_name="Gyeongbokgung Palace", category="culture"),
            ItineraryItem(trip_id=trip.id, day_number=1, time_slot="afternoon", place_name="  gyeongbokgung palace  ", category="culture"),
            ItineraryItem(trip_id=trip.id, day_number=1, time_slot="evening", place_name="존재하지않는장소", category="culture"),
        ]
    )
    db_session.commit()

    response = trip_service.get_trip_detail(db=db_session, trip_id=trip.id)

    by_slot = {item.time_slot: item for item in response.itinerary_items}
    assert by_slot["morning"].latitude == pytest.approx(37.576030700049394)
    assert by_slot["morning"].longitude == pytest.approx(126.97672186606306)
    # 공백/대소문자만 다른 이름도 같은 좌표로 매칭된다.
    assert by_slot["afternoon"].latitude == by_slot["morning"].latitude
    assert by_slot["afternoon"].longitude == by_slot["morning"].longitude
    # 카탈로그에 없는 이름은 추측하지 않고 null.
    assert by_slot["evening"].latitude is None
    assert by_slot["evening"].longitude is None


def test_get_shared_trip_detail_backfills_coordinates_too(db_session: Session) -> None:
    trip = create_trip(db_session)
    db_session.add(
        ItineraryItem(trip_id=trip.id, day_number=1, time_slot="morning", place_name="Gyeongbokgung Palace", category="culture")
    )
    db_session.commit()
    share = trip_service.create_share_link(db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="7d"))

    response = trip_service.get_shared_trip_detail(db=db_session, token=share.token)

    assert response.itinerary_items[0].latitude == pytest.approx(37.576030700049394)
    assert response.itinerary_items[0].longitude == pytest.approx(126.97672186606306)


# --- B-3: 장소 사진(offline 수집된 app/data/place_images/{city}.json) backfill ---


def test_get_trip_detail_backfills_image_from_the_offline_place_photo_catalog(db_session: Session) -> None:
    # 저장된 ItineraryItem에는 사진 컬럼이 없다 - GET /trips/{id}가
    # destination(seoul) 카탈로그 + app/data/place_images/seoul.json을
    # 장소명으로 매칭해 응답 시점에 채워 넣는지 확인한다. 공백/대소문자
    # 차이도 매칭돼야 한다(좌표 backfill과 같은 기준).
    trip = create_trip(db_session)
    db_session.add_all(
        [
            ItineraryItem(trip_id=trip.id, day_number=1, time_slot="morning", place_name="Gyeongbokgung Palace", category="culture"),
            ItineraryItem(trip_id=trip.id, day_number=1, time_slot="afternoon", place_name="  gyeongbokgung palace  ", category="culture"),
            ItineraryItem(trip_id=trip.id, day_number=1, time_slot="evening", place_name="존재하지않는장소", category="culture"),
        ]
    )
    db_session.commit()

    response = trip_service.get_trip_detail(db=db_session, trip_id=trip.id)

    by_slot = {item.time_slot: item for item in response.itinerary_items}
    assert by_slot["morning"].image is not None
    assert by_slot["morning"].image.url.startswith("https://")
    assert by_slot["morning"].image.license == "kogl1"
    assert by_slot["morning"].image.source == "한국관광공사"
    # 공백/대소문자만 다른 이름도 같은 사진으로 매칭된다.
    assert by_slot["afternoon"].image == by_slot["morning"].image
    # 카탈로그에 없는 이름은 추측하지 않고 null.
    assert by_slot["evening"].image is None


def test_get_trip_detail_never_leaks_a_leftover_kogl3_entry(db_session: Session) -> None:
    # 2026-12-03 1유형 전환 전에 모아둔 kogl3 항목이 아직 데이터 파일에
    # 남아 있어도(lotte-world-adventure, 재조회가 한도에 걸려 끝까지
    # 못 갔을 때) 응답에는 절대 나가면 안 된다 - image는 null이어야 한다.
    trip = create_trip(db_session)
    db_session.add(
        ItineraryItem(trip_id=trip.id, day_number=1, time_slot="morning", place_name="Lotte World Adventure", category="culture")
    )
    db_session.commit()

    response = trip_service.get_trip_detail(db=db_session, trip_id=trip.id)

    assert response.itinerary_items[0].image is None


def test_get_shared_trip_detail_backfills_image_too(db_session: Session) -> None:
    trip = create_trip(db_session)
    db_session.add(
        ItineraryItem(trip_id=trip.id, day_number=1, time_slot="morning", place_name="Gyeongbokgung Palace", category="culture")
    )
    db_session.commit()
    share = trip_service.create_share_link(db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="7d"))

    response = trip_service.get_shared_trip_detail(db=db_session, token=share.token)

    assert response.itinerary_items[0].image is not None
    assert response.itinerary_items[0].image.license == "kogl1"


def test_itinerary_image_is_none_when_place_images_catalog_is_missing_for_the_city(db_session: Session) -> None:
    # busan/jeju처럼 destinations 카탈로그는 있지만 place_images 파일이
    # 아예 없는(또는 이 장소가 커버되지 않은) 경우 - 추측하지 않고 null.
    trip = create_trip(db_session, destination="does-not-exist-city")
    db_session.add(
        ItineraryItem(trip_id=trip.id, day_number=1, time_slot="morning", place_name="아무 장소", category="culture")
    )
    db_session.commit()

    response = trip_service.get_trip_detail(db=db_session, trip_id=trip.id)

    assert response.itinerary_items[0].image is None


# --- A-3: 숙소 좌표 backfill (accommodation_id 기준, 장소와 달리 이름이 아니다) ---


def test_get_trip_detail_backfills_single_stay_coordinates_by_accommodation_id(db_session: Session) -> None:
    accommodation = load_city_accommodations("seoul")[0]
    trip = create_trip(db_session, accommodation_id=accommodation.id)

    response = trip_service.get_trip_detail(db=db_session, trip_id=trip.id)

    assert len(response.stays) == 1
    assert response.stays[0].latitude == pytest.approx(accommodation.latitude)
    assert response.stays[0].longitude == pytest.approx(accommodation.longitude)


def test_get_trip_detail_backfills_each_split_stay_by_its_own_accommodation_id(db_session: Session) -> None:
    accommodations = load_city_accommodations("seoul")
    assert len(accommodations) >= 2, "서울 숙소 데이터가 테스트 전제보다 적음"
    first, second = accommodations[0], accommodations[1]
    trip = create_trip(
        db_session,
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 4),
        stays=[
            {"nights": 1, "accommodation_id": first.id},
            {"nights": 2, "accommodation_id": second.id},
        ],
    )

    response = trip_service.get_trip_detail(db=db_session, trip_id=trip.id)

    by_index = {stay.stay_index: stay for stay in response.stays}
    assert by_index[0].latitude == pytest.approx(first.latitude)
    assert by_index[0].longitude == pytest.approx(first.longitude)
    assert by_index[1].latitude == pytest.approx(second.latitude)
    assert by_index[1].longitude == pytest.approx(second.longitude)


def test_get_trip_detail_stay_coordinates_null_when_accommodation_id_unknown_to_catalog(db_session: Session) -> None:
    # 저장 API(accommodation_id)는 모르는 id를 422로 막지만, 레거시 저장
    # (프리텍스트) 등으로 이미 DB에 들어간 행은 그대로 둔다 - 그런 경우
    # 추측하지 않고 null을 유지해야 한다.
    trip = create_trip(db_session)
    db_session.add(
        TripStay(
            trip_id=trip.id,
            stay_index=0,
            start_night=1,
            nights=2,
            accommodation_id="does-not-exist-hotel",
            accommodation_name="지운 숙소",
            accommodation_type="hotel",
        )
    )
    db_session.commit()

    response = trip_service.get_trip_detail(db=db_session, trip_id=trip.id)

    assert response.stays[0].latitude is None
    assert response.stays[0].longitude is None


def test_get_shared_trip_detail_backfills_stay_coordinates_too(db_session: Session) -> None:
    accommodation = load_city_accommodations("seoul")[0]
    trip = create_trip(db_session, accommodation_id=accommodation.id)
    share = trip_service.create_share_link(db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="7d"))

    response = trip_service.get_shared_trip_detail(db=db_session, token=share.token)

    assert response.stays[0].latitude == pytest.approx(accommodation.latitude)
    assert response.stays[0].longitude == pytest.approx(accommodation.longitude)


def test_get_trip_by_share_token_404s_for_unknown_token(db_session: Session) -> None:
    with pytest.raises(HTTPException) as exc_info:
        trip_service.get_trip_by_share_token(db=db_session, token="not-a-real-token")

    assert exc_info.value.status_code == 404


def test_get_trip_by_share_token_404s_when_expired(db_session: Session) -> None:
    trip = create_trip(db_session)
    result = trip_service.create_share_link(
        db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="1d")
    )
    # Force it into the past directly, rather than waiting a day.
    trip.share_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        trip_service.get_trip_by_share_token(db=db_session, token=result.token)

    assert exc_info.value.status_code == 404


def test_reissuing_a_share_link_invalidates_the_previous_token(db_session: Session) -> None:
    trip = create_trip(db_session)
    first = trip_service.create_share_link(
        db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="7d")
    )

    second = trip_service.create_share_link(
        db=db_session, trip_id=trip.id, payload=ShareLinkCreateRequest(expires_in="7d")
    )

    assert second.token != first.token
    # The old token is simply gone from the row - not tracked/blocklisted
    # anywhere else - so looking it up now finds nothing.
    with pytest.raises(HTTPException) as exc_info:
        trip_service.get_trip_by_share_token(db=db_session, token=first.token)
    assert exc_info.value.status_code == 404

    # The new token works.
    fetched = trip_service.get_trip_by_share_token(db=db_session, token=second.token)
    assert fetched.id == trip.id
