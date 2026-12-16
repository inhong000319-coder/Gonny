"""탐색 화면(서울·부산·제주·경주 대표 여행지)을 위한 정적 데이터 서비스.

2026-12-03 결정: 서버 실행 중에는 TourAPI를 부르지 않는다. 장소 목록은
app/data/destinations/{city}.json 카탈로그에서, 사진은 scripts/
fetch_place_images.py가 오프라인으로 수집해 둔 app/data/place_images/
{city}.json에서 읽기만 한다(rule_planner.services.place_images 재사용) -
그래서 같은 요청은 항상 같은 결과를 결정적으로 돌려주고, TourAPI 호출
한도나 네트워크 상태와 전혀 무관하다. 실시간성이 필요한 축제 캘린더는
이 전환으로 함께 뺐다(정적 데이터로는 뒷받침할 수 없는 정보라서)."""
from __future__ import annotations

import json
from pathlib import Path

from app.domains.destination_catalog.city_profiles import CITY_PROFILES, SUPPORTED_CITIES
from app.domains.rule_planner.services.place_images import load_city_place_images, resolve_place_image
from .schemas import CityPlaces, PlaceImage, PlaceItem, SeasonalFeedResponse

DESTINATIONS_DIR = Path(__file__).resolve().parents[2] / "data" / "destinations"

# 도시당 내려주는 장소 수(사진이 있든 없든 동일하게 적용).
_PLACES_PER_CITY = 6
# 사진이 확인된 장소가 이 숫자 미만이면 그 도시는 사진 없이 이름만
# 내려준다(사진 몇 장만 덜렁 놓이는 화면을 막는다 - 프런트의 그리드/칩
# 전환 기준과 맞춰 둔다).
_MIN_PHOTO_PLACES = 3
_MAX_ACTIVITY_TAGS = 2


def _load_city_places(city: str) -> list[dict]:
    """Best-effort list of destinations/{city}.json의 "places" - 파일이
    없거나 파싱에 실패하면 빈 목록(해당 도시는 응답에서 빠진다)."""
    path = DESTINATIONS_DIR / f"{city}.json"
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    return payload.get("places", [])


def _sorted_by_priority(places: list[dict]) -> list[dict]:
    # priority 내림차순, 동점은 id 오름차순 - 요청마다 항상 같은 순서가
    # 나오도록 결정적으로 정렬한다.
    return sorted(places, key=lambda place: (-int(place.get("priority") or 0), str(place.get("id", ""))))


def _to_place_image(entry) -> PlaceImage | None:
    if entry is None:
        return None
    return PlaceImage(url=entry.url, license=entry.license, source=entry.source)


def _to_place_item(place: dict, image: PlaceImage | None) -> PlaceItem | None:
    title = str(place.get("name", "")).strip()
    if not title:
        return None
    tags = [str(tag).strip() for tag in place.get("activity_type") or [] if str(tag).strip()]
    return PlaceItem(title=title, activity_tags=tags[:_MAX_ACTIVITY_TAGS], image=image)


def _build_city_places(city: str) -> CityPlaces | None:
    places = _sorted_by_priority(_load_city_places(city))
    if not places:
        return None
    place_images = load_city_place_images(city)

    with_photo: list[PlaceItem] = []
    for place in places:
        image = _to_place_image(resolve_place_image(place_images, str(place.get("id", ""))))
        if image is None:
            continue
        item = _to_place_item(place, image)
        if item is not None:
            with_photo.append(item)
        if len(with_photo) >= _PLACES_PER_CITY:
            break

    city_label = profile.label_ko if (profile := CITY_PROFILES.get(city)) else None

    if len(with_photo) >= _MIN_PHOTO_PLACES:
        return CityPlaces(city=city, city_label=city_label, places=with_photo)

    # 사진 있는 장소가 3곳 미만이면 이 도시는 사진 없이 priority 상위
    # 6곳을 이름만 내려준다 - 사진 있는 곳 몇 개만 섞어 보여주지 않는다.
    without_photo = [item for place in places[:_PLACES_PER_CITY] if (item := _to_place_item(place, None)) is not None]
    if not without_photo:
        return None
    return CityPlaces(city=city, city_label=city_label, places=without_photo)


class SeasonalFeedService:
    def get_seasonal_feed(self) -> SeasonalFeedResponse:
        cities = [city_places for city in SUPPORTED_CITIES if (city_places := _build_city_places(city)) is not None]
        return SeasonalFeedResponse(cities=cities)


seasonal_feed_service = SeasonalFeedService()
