"""F15 seasonal feed: current season + this month's festivals + popular
destinations, all scoped to the cities our service actually plans trips
for (seoul/busan/jeju - see TOUR_API_AREA_CODE_BY_CITY). Independent of
rule_planner; this is a read-only TourAPI passthrough with no persistence.

2026-12-03 캐시 추가: 매 요청마다 TourAPI를 새로 부르면 호출 한도를
금방 태운다. 완성된 피드(목록 + 1유형 사진 URL)를 프로세스 메모리에
캐시한다(Redis 등 새 의존성 없음 - 서버가 여러 개로 늘어나면 각 서버가
자기 캐시를 따로 갖는다). 서버 인스턴스가 여러 개면 인스턴스마다 이
캐시가 독립적으로 쌓인다.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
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
# (destinations.slice(0, 9), festivals.slice(0, 5))와 맞춰 둔다. 둘 중
# 하나가 바뀌면 같이 맞춰야 한다.
_MAX_POPULAR_DESTINATIONS_WITH_IMAGE = 9
_MAX_FESTIVALS_WITH_IMAGE = 5

# contentid별 1유형 이미지 조회 결과를 메모리에 캐시하는 시간(초) - 호출
# 한도를 아끼기 위함(요구사항: TTL 6시간 이상). "1유형 없음"이 ok로
# 확인된 경우만 캐시한다 - 조회 실패(오류·한도 초과)는 캐시하지 않는다
# (_ImageLookupResult.cacheable 참고).
_IMAGE_CACHE_TTL_SECONDS = 6 * 60 * 60

# 완성된 피드(목록 + 사진) 캐시 TTL. 모든 도시가 정상이면 6시간, 일부
# 도시라도 실패했으면 5분짜리 짧은 TTL로 저장해 곧 다시 시도하게 한다.
_FEED_CACHE_TTL_SECONDS = 6 * 60 * 60
_FEED_CACHE_SHORT_TTL_SECONDS = 5 * 60

# 사진 확인(detailImage2/detailCommon2) 호출을 최초 요청(캐시 미스)에서
# 순차가 아니라 이 숫자만큼 동시에 돌려 지연을 줄인다.
_IMAGE_LOOKUP_MAX_WORKERS = 4


def determine_current_season(reference_date: date | None = None) -> Season:
    month = (reference_date or date.today()).month
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    if month in (9, 10, 11):
        return "autumn"
    return "winter"


def _today() -> date:
    # 캐시 키(연-월) 계산에만 쓴다 - 테스트에서 monkeypatch로 날짜를
    # 바꿔 "달이 바뀌면 캐시가 무효화된다"를 확인할 수 있게 별도 함수로 뺐다.
    return date.today()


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


@dataclass(frozen=True)
class _ImageLookupResult:
    url: str | None
    # True면 "1유형이 있다/없다"가 ok 응답으로 확정된 것이라 캐시해도
    # 안전하다. False면 조회 실패(네트워크/파싱 오류, 한도 초과)라 캐시하면
    # 안 된다 - 다음 요청에서 다시 시도해야 한다(버그 수정: 예전엔 실패도
    # "사진 없음"으로 6시간 동안 캐시됐다).
    cacheable: bool
    quota_exceeded: bool = False


@dataclass
class _CachedFeed:
    festivals: list[FestivalItem]
    popular_destinations: list[PopularDestinationItem]
    created_at: float  # time.monotonic()
    had_failure: bool  # 만들 때 일부 도시라도 실패했으면 True (짧은 TTL용)


class SeasonalFeedService:
    def __init__(self, tour_api_client: TourApiClient | None = None):
        self.tour_api_client = tour_api_client or TourApiClient(settings)
        # contentid -> (1유형 이미지 URL 또는 None, 저장 시각/monotonic).
        self._image_cache: dict[str, tuple[str | None, float]] = {}
        self._image_cache_lock = threading.Lock()

        # (year, month) -> 완성된 피드. 축제가 "이번 달" 기준이라 달이
        # 바뀌면 자동으로 새 키가 돼 무효화된다.
        self._feed_cache: dict[tuple[int, int], _CachedFeed] = {}
        self._feed_cache_lock = threading.Lock()
        # 만료된 캐시를 바로 돌려주면서(stale-while-revalidate) 백그라운드로
        # 갱신할 때, 같은 키에 대해 갱신이 여러 번 겹치지 않게 한다.
        self._refresh_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="seasonal-feed-refresh")
        self._refresh_futures: dict[tuple[int, int], Future] = {}

    # --- 공개 API ---------------------------------------------------------

    def get_seasonal_feed(self) -> SeasonalFeedResponse:
        key = self._current_cache_key()
        now = time.monotonic()
        with self._feed_cache_lock:
            cached = self._feed_cache.get(key)

        if cached is not None:
            ttl = _FEED_CACHE_SHORT_TTL_SECONDS if cached.had_failure else _FEED_CACHE_TTL_SECONDS
            if now - cached.created_at < ttl:
                return self._to_response(cached)
            # 만료됐다 - 이전 캐시를 바로 돌려주고 백그라운드에서 갱신한다.
            self._trigger_background_refresh(key)
            return self._to_response(cached)

        # 캐시가 전혀 없다(서버 시작 후 최초 요청, 또는 달이 바뀌어 새 키) -
        # 이번 요청에서 동기로 만든다.
        built = self._build_and_cache(key)
        return self._to_response(built)

    def _wait_for_background_refresh(self) -> None:
        """테스트 전용 - 지금 키에 대한 백그라운드 갱신이 끝날 때까지
        기다린다(실제 sleep 없이 스레드 완료를 기다려 결과를 결정적으로
        만든다)."""
        key = self._current_cache_key()
        future = self._refresh_futures.get(key)
        if future is not None:
            future.result(timeout=10)

    # --- 피드 캐시 ---------------------------------------------------------

    def _current_cache_key(self) -> tuple[int, int]:
        today = _today()
        return (today.year, today.month)

    def _to_response(self, cached: _CachedFeed) -> SeasonalFeedResponse:
        # season은 캐시와 상관없이 매번 새로 계산한다.
        return SeasonalFeedResponse(
            season=determine_current_season(),
            festivals=cached.festivals,
            popular_destinations=cached.popular_destinations,
        )

    def _trigger_background_refresh(self, key: tuple[int, int]) -> None:
        with self._feed_cache_lock:
            existing = self._refresh_futures.get(key)
            if existing is not None and not existing.done():
                return  # 이미 이 키를 갱신하는 중이다.
            self._refresh_futures[key] = self._refresh_executor.submit(self._build_and_cache, key)

    def _build_and_cache(self, key: tuple[int, int]) -> _CachedFeed:
        festivals, popular_destinations, had_any_failure, total_failure = self._build_feed_lists()
        now = time.monotonic()

        if total_failure:
            with self._feed_cache_lock:
                existing = self._feed_cache.get(key)
            if existing is not None:
                # 갱신이 전부 실패했다 - 이전 캐시를 버리지 않는다.
                return existing
            # 이전 캐시가 없는 최초 요청에서만 실패 결과를 그대로 돌려주고,
            # 캐시하지는 않는다(다음 요청에서 다시 시도한다).
            return _CachedFeed(
                festivals=festivals, popular_destinations=popular_destinations, created_at=now, had_failure=True
            )

        built = _CachedFeed(
            festivals=festivals,
            popular_destinations=popular_destinations,
            created_at=now,
            had_failure=had_any_failure,
        )
        with self._feed_cache_lock:
            self._feed_cache[key] = built
        return built

    def _build_feed_lists(self) -> tuple[list[FestivalItem], list[PopularDestinationItem], bool, bool]:
        raw_festivals_by_city: dict[str, list[dict] | None] = {}
        raw_destinations_by_city: dict[str, list[dict] | None] = {}
        for city in SUPPORTED_CITIES:
            try:
                raw_festivals_by_city[city] = self.tour_api_client.fetch_festivals_this_month(city)
            except Exception:
                raw_festivals_by_city[city] = None
            try:
                raw_destinations_by_city[city] = self.tour_api_client.fetch_popular_destinations(
                    city, num_rows=_POPULAR_DESTINATIONS_PER_CITY
                )
            except Exception:
                raw_destinations_by_city[city] = None

        festival_failed = sum(1 for city in SUPPORTED_CITIES if raw_festivals_by_city[city] is None)
        destination_failed = sum(1 for city in SUPPORTED_CITIES if raw_destinations_by_city[city] is None)
        had_any_failure = festival_failed > 0 or destination_failed > 0
        total_failure = festival_failed == len(SUPPORTED_CITIES) and destination_failed == len(SUPPORTED_CITIES)

        festivals = self._build_items(
            raw_festivals_by_city, _to_festival_item, _MAX_FESTIVALS_WITH_IMAGE
        )
        popular_destinations = self._build_items(
            raw_destinations_by_city, _to_popular_destination_item, _MAX_POPULAR_DESTINATIONS_WITH_IMAGE
        )
        return festivals, popular_destinations, had_any_failure, total_failure

    def _build_items(self, raw_by_city, to_item, max_with_image):
        """raw_by_city(도시별 원본 목록) -> 변환된 아이템 목록. 화면에
        실제로 쓰는 개수(max_with_image)만큼만 contentid로 사진을
        확인한다 - 그 이후 항목은 image_url=None으로 둔다(호출 자체를
        안 한다)."""
        candidates: list[tuple[object, str | None]] = []
        for city in SUPPORTED_CITIES:
            for raw in raw_by_city.get(city) or []:
                item = to_item(raw, city, None)
                if item is not None:
                    candidates.append((item, raw.get("contentid")))

        with_image = candidates[:max_with_image]
        without_image = candidates[max_with_image:]

        content_ids = [str(content_id) for _, content_id in with_image if content_id]
        image_by_content_id = self._resolve_type1_images(content_ids)

        items = []
        for item, content_id in with_image:
            image_url = image_by_content_id.get(str(content_id)) if content_id else None
            items.append(item.model_copy(update={"image_url": image_url}))
        for item, _ in without_image:
            items.append(item)
        return items

    # --- 사진(1유형) 조회 + 캐시 --------------------------------------------

    def _resolve_type1_images(self, content_ids: list[str]) -> dict[str, str | None]:
        """content_id별 1유형 이미지 URL(or None)을 돌려준다. 캐시 적중은
        TourAPI를 부르지 않는다. 캐시 미스는 제한된 병렬(최대
        _IMAGE_LOOKUP_MAX_WORKERS개 동시)로 돌려 최초 요청의 지연을
        줄인다. 한도 초과가 나오면 아직 시작하지 않은 나머지 조회는
        건너뛴다(이미 시작한 건 끝까지 간다)."""
        now = time.monotonic()
        resolved: dict[str, str | None] = {}
        to_fetch: list[str] = []
        with self._image_cache_lock:
            for content_id in dict.fromkeys(content_ids):  # 중복 제거, 순서 유지
                cached = self._image_cache.get(content_id)
                if cached is not None and now - cached[1] < _IMAGE_CACHE_TTL_SECONDS:
                    resolved[content_id] = cached[0]
                else:
                    to_fetch.append(content_id)

        if not to_fetch:
            return resolved

        quota_hit = threading.Event()

        def worker(content_id: str) -> _ImageLookupResult:
            if quota_hit.is_set():
                return _ImageLookupResult(None, cacheable=False)
            result = self._fetch_type1_image_url(content_id)
            if result.quota_exceeded:
                quota_hit.set()
            return result

        with ThreadPoolExecutor(max_workers=min(_IMAGE_LOOKUP_MAX_WORKERS, len(to_fetch))) as executor:
            future_by_content_id = {executor.submit(worker, cid): cid for cid in to_fetch}
            lookup_results = {future_by_content_id[future]: future.result() for future in future_by_content_id}

        with self._image_cache_lock:
            for content_id, result in lookup_results.items():
                resolved[content_id] = result.url
                if result.cacheable:
                    self._image_cache[content_id] = (result.url, now)
        return resolved

    def _fetch_type1_image_url(self, content_id: str) -> _ImageLookupResult:
        # "1유형이 없다"는 ok 응답으로 확정된 경우만 캐시한다. 조회
        # 실패(예외, api_error)는 둘 중 하나라도 있으면 had_api_error로
        # 표시해 캐시하지 않는다(다음 요청에서 다시 시도한다) - 예전 버그는
        # 실패도 "사진 없음"으로 캐시해 버렸다.
        try:
            images, status = self.tour_api_client.fetch_detail_image2(content_id)
        except Exception:
            images, status = None, "api_error"

        if status == "quota_exceeded":
            return _ImageLookupResult(None, cacheable=False, quota_exceeded=True)
        if status == "ok" and images:
            picked = _pick_type1_image_url(images)
            if picked:
                return _ImageLookupResult(picked, cacheable=True)
        had_api_error = status != "ok"

        # detailImage2가 빈 목록이거나 1유형이 없으면(또는 조회에
        # 실패했으면) detailCommon2의 대표 이미지로 폴백한다.
        try:
            common, common_status = self.tour_api_client.fetch_detail_common2(content_id)
        except Exception:
            common, common_status = None, "api_error"

        if common_status == "quota_exceeded":
            return _ImageLookupResult(None, cacheable=False, quota_exceeded=True)
        if common_status == "ok" and common and common.get("cpyrhtDivCd") == "Type1":
            url = str(common.get("firstimage") or "").strip() or None
            return _ImageLookupResult(url, cacheable=True)
        had_api_error = had_api_error or common_status != "ok"

        # 둘 다 ok로 응답했는데 1유형을 못 찾았으면 "1유형 없음"이 확실히
        # 확인된 것 - 캐시해도 안전하다. 하나라도 실패했으면 캐시하지 않는다.
        return _ImageLookupResult(None, cacheable=not had_api_error)


seasonal_feed_service = SeasonalFeedService()
