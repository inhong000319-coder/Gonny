"""F15 seasonal feed: current season + this month's festivals + popular
destinations, all scoped to the cities our service actually plans trips
for (seoul/busan/jeju - see TOUR_API_AREA_CODE_BY_CITY). Independent of
rule_planner; this is a read-only TourAPI passthrough with no persistence.
"""
from __future__ import annotations

import time
from datetime import date

from app.core.settings import settings
from app.services.external_clients import TOUR_API_AREA_CODE_BY_CITY, TourApiClient
from .schemas import FestivalItem, PopularDestinationItem, Season, SeasonalFeedResponse

SUPPORTED_CITIES = list(TOUR_API_AREA_CODE_BY_CITY)

# 2026-12-03: 도시당 6곳(fetch_popular_destinations 기본값)을 이어 붙인 뒤
# 프런트가 앞 8개만 잘라 써서 서울 6 + 부산 2 + 제주 0으로 쏠렸다. 도시당
# 이 숫자만큼만 가져와 균등하게 섞는다.
_POPULAR_DESTINATIONS_PER_CITY = 3

# 화면에 실제로 쓰이는 개수만큼만 TourAPI detailImage2를 호출한다("호출은
# 화면에 쓰는 항목에만 한다") - 프런트(inspiration-page.tsx)가 자르는 개수
# (destinations.slice(0, 8), festivals.slice(0, 5))와 맞춰 둔다. 둘 중
# 하나가 바뀌면 같이 맞춰야 한다.
_MAX_POPULAR_DESTINATIONS_WITH_IMAGE = 8
_MAX_FESTIVALS_WITH_IMAGE = 5

# contentid별 1유형 이미지 조회 결과를 메모리에 캐시하는 시간(초) - 호출
# 한도를 아끼기 위함(요구사항: TTL 6시간 이상).
_IMAGE_CACHE_TTL_SECONDS = 6 * 60 * 60


def determine_current_season(reference_date: date | None = None) -> Season:
    month = (reference_date or date.today()).month
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    if month in (9, 10, 11):
        return "autumn"
    return "winter"


def _normalize_tour_api_date(value: str) -> str | None:
    value = (value or "").strip()
    if len(value) != 8 or not value.isdigit():
        return None
    return f"{value[0:4]}-{value[4:6]}-{value[6:8]}"


def _pick_type1_image_url(images: list[dict]) -> str | None:
    """detailImage2 목록에서 공공누리 1유형(cpyrhtDivCd == "Type1") 첫
    이미지를 고른다. 각 이미지는 자기 cpyrhtDivCd를 따로 갖고 있어
    detailCommon2의 대표 이미지 유형과 다를 수 있다(성산일출봉 실측 사례 -
    scripts/fetch_place_images.py 참고) - 그래서 이미지 단위로 검사한다."""
    for image in images:
        if image.get("cpyrhtDivCd") != "Type1":
            continue
        url = image.get("originimgurl") or image.get("smallimageurl")
        if url:
            return url
    return None


def _to_festival_item(item: dict, city: str, image_url: str | None) -> FestivalItem | None:
    title = str(item.get("title", "")).strip()
    start_date = _normalize_tour_api_date(str(item.get("eventstartdate", "")))
    end_date = _normalize_tour_api_date(str(item.get("eventenddate", "")))
    if not title or not start_date or not end_date:
        return None
    return FestivalItem(
        title=title,
        city=city,
        start_date=start_date,
        end_date=end_date,
        address=str(item.get("addr1", "")).strip() or None,
        image_url=image_url,
    )


def _to_popular_destination_item(item: dict, city: str, image_url: str | None) -> PopularDestinationItem | None:
    title = str(item.get("title", "")).strip()
    if not title:
        return None
    return PopularDestinationItem(
        title=title,
        city=city,
        address=str(item.get("addr1", "")).strip() or None,
        image_url=image_url,
    )


class SeasonalFeedService:
    def __init__(self, tour_api_client: TourApiClient | None = None):
        self.tour_api_client = tour_api_client or TourApiClient(settings)
        # contentid -> (1유형 이미지 URL 또는 None, 저장 시각/monotonic) -
        # 캐시 적중이면 TourAPI를 다시 부르지 않는다.
        self._image_cache: dict[str, tuple[str | None, float]] = {}

    def get_seasonal_feed(self) -> SeasonalFeedResponse:
        festivals: list[FestivalItem] = []
        popular_destinations: list[PopularDestinationItem] = []
        for city in SUPPORTED_CITIES:
            festivals.extend(
                self._fetch_city_festivals(city, max(0, _MAX_FESTIVALS_WITH_IMAGE - len(festivals)))
            )
            popular_destinations.extend(
                self._fetch_city_popular_destinations(
                    city, max(0, _MAX_POPULAR_DESTINATIONS_WITH_IMAGE - len(popular_destinations))
                )
            )
        return SeasonalFeedResponse(
            season=determine_current_season(),
            festivals=festivals,
            popular_destinations=popular_destinations,
        )

    def _resolve_type1_image_url(self, content_id: object) -> str | None:
        content_id_str = str(content_id).strip() if content_id else ""
        if not content_id_str:
            return None
        cached = self._image_cache.get(content_id_str)
        now = time.monotonic()
        if cached is not None and now - cached[1] < _IMAGE_CACHE_TTL_SECONDS:
            return cached[0]
        image_url = self._fetch_type1_image_url(content_id_str)
        self._image_cache[content_id_str] = (image_url, now)
        return image_url

    def _fetch_type1_image_url(self, content_id: str) -> str | None:
        # 실패해도 피드 전체가 깨지면 안 된다 - 어떤 예외든 삼키고 image_url
        # null로 안전 처리한다(기존 "API 실패 시 안전 처리" 계약 유지).
        try:
            images, status = self.tour_api_client.fetch_detail_image2(content_id)
        except Exception:
            return None
        if status == "ok" and images:
            picked = _pick_type1_image_url(images)
            if picked:
                return picked

        try:
            common, status = self.tour_api_client.fetch_detail_common2(content_id)
        except Exception:
            return None
        if status == "ok" and common and common.get("cpyrhtDivCd") == "Type1":
            return str(common.get("firstimage") or "").strip() or None
        return None

    def _fetch_city_festivals(self, city: str, images_remaining: int) -> list[FestivalItem]:
        try:
            raw_festivals = self.tour_api_client.fetch_festivals_this_month(city)
        except Exception:
            return []
        items: list[FestivalItem] = []
        for raw_festival in raw_festivals or []:
            festival = _to_festival_item(raw_festival, city, image_url=None)
            if festival is None:
                continue
            if images_remaining > 0:
                image_url = self._resolve_type1_image_url(raw_festival.get("contentid"))
                festival = festival.model_copy(update={"image_url": image_url})
                images_remaining -= 1
            items.append(festival)
        return items

    def _fetch_city_popular_destinations(self, city: str, images_remaining: int) -> list[PopularDestinationItem]:
        try:
            raw_destinations = self.tour_api_client.fetch_popular_destinations(
                city, num_rows=_POPULAR_DESTINATIONS_PER_CITY
            )
        except Exception:
            return []
        items: list[PopularDestinationItem] = []
        for raw_destination in raw_destinations or []:
            destination = _to_popular_destination_item(raw_destination, city, image_url=None)
            if destination is None:
                continue
            if images_remaining > 0:
                image_url = self._resolve_type1_image_url(raw_destination.get("contentid"))
                destination = destination.model_copy(update={"image_url": image_url})
                images_remaining -= 1
            items.append(destination)
        return items


seasonal_feed_service = SeasonalFeedService()
