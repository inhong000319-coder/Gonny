from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import app.domains.seasonal_feed.service as seasonal_feed_service_module
from app.core.settings import Settings
from app.domains.seasonal_feed.service import SeasonalFeedService, determine_current_season
from app.services.external_clients import TourApiClient


def build_settings(api_key: str | None = "test-key") -> Settings:
    return Settings(tour_api_key=api_key)


def _mock_response(payload: dict) -> MagicMock:
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json.return_value = payload
    return response


def _ok_payload(items: list[dict]) -> dict:
    return {"response": {"header": {"resultCode": "0000"}, "body": {"items": {"item": items}}}}


class FakeTourApiClient:
    """image_by_content_id / common_by_content_id: {content_id: (result,
    status)} - 탐색 사진의 1유형 확인(detailImage2/detailCommon2)을 가짜로
    돌리는 테스트에서 쓴다. image_calls는 캐시가 실제로 호출을 줄이는지
    확인하는 데 쓴다."""

    def __init__(
        self,
        festivals_by_city=None,
        destinations_by_city=None,
        raise_error=False,
        image_by_content_id=None,
        common_by_content_id=None,
    ):
        self._festivals_by_city = festivals_by_city or {}
        self._destinations_by_city = destinations_by_city or {}
        self._raise_error = raise_error
        self._image_by_content_id = image_by_content_id or {}
        self._common_by_content_id = common_by_content_id or {}
        self.image_calls: list[str] = []
        self.common_calls: list[str] = []
        self.festival_calls: list[str] = []
        self.destination_calls: list[str] = []

    def fetch_festivals_this_month(self, city: str, num_rows: int = 10):
        self.festival_calls.append(city)
        if self._raise_error:
            raise RuntimeError("simulated failure")
        return self._festivals_by_city.get(city)

    def fetch_popular_destinations(self, city: str, num_rows: int = 6):
        self.destination_calls.append(city)
        if self._raise_error:
            raise RuntimeError("simulated failure")
        items = self._destinations_by_city.get(city)
        return items if items is None else items[:num_rows]

    def fetch_detail_image2(self, content_id: str):
        self.image_calls.append(content_id)
        return self._image_by_content_id.get(content_id, ([], "ok"))

    def fetch_detail_common2(self, content_id: str):
        self.common_calls.append(content_id)
        return self._common_by_content_id.get(content_id, (None, "ok"))


# determine_current_season()


def test_determine_current_season_covers_all_four_seasons() -> None:
    assert determine_current_season(date(2026, 3, 1)) == "spring"
    assert determine_current_season(date(2026, 5, 31)) == "spring"
    assert determine_current_season(date(2026, 6, 1)) == "summer"
    assert determine_current_season(date(2026, 8, 31)) == "summer"
    assert determine_current_season(date(2026, 9, 1)) == "autumn"
    assert determine_current_season(date(2026, 9, 20)) == "autumn"
    assert determine_current_season(date(2026, 11, 30)) == "autumn"
    assert determine_current_season(date(2026, 12, 1)) == "winter"
    assert determine_current_season(date(2026, 1, 15)) == "winter"
    assert determine_current_season(date(2026, 2, 28)) == "winter"


def test_determine_current_season_defaults_to_todays_date() -> None:
    assert determine_current_season() == determine_current_season(date.today())


# TourApiClient.fetch_festivals_this_month() / fetch_popular_destinations()


def test_fetch_festivals_this_month_returns_none_for_unsupported_city() -> None:
    client = TourApiClient(build_settings())
    assert client.fetch_festivals_this_month("tokyo") is None


def test_fetch_festivals_this_month_returns_none_without_api_key() -> None:
    client = TourApiClient(build_settings(api_key=None))
    assert client.fetch_festivals_this_month("seoul") is None


def test_fetch_festivals_this_month_filters_by_addr1_prefix_not_area_code() -> None:
    # searchFestival2's areaCode request param was verified live to have
    # the same silent-exclusion bug as searchKeyword2 (empty cat1/
    # areacode on real records - see TOUR_API_ADDRESS_PREFIX_BY_CITY), so
    # this method must NOT send areaCode and must filter by addr1 itself.
    client = TourApiClient(build_settings())
    captured_params: dict = {}

    def fake_get(self, url, params=None, **kwargs):
        captured_params.update(params or {})
        return _mock_response(
            _ok_payload(
                [
                    {
                        "title": "부산불꽃축제",
                        "addr1": "부산광역시 해운대구",
                        "eventstartdate": "20260901",
                        "eventenddate": "20260910",
                    },
                    {
                        "title": "서울국제작가축제",
                        "addr1": "서울특별시 종로구",
                        "eventstartdate": "20260905",
                        "eventenddate": "20260906",
                    },
                ]
            )
        )

    with patch("httpx.Client.get", fake_get):
        result = client.fetch_festivals_this_month("busan")

    assert result == [
        {
            "title": "부산불꽃축제",
            "addr1": "부산광역시 해운대구",
            "eventstartdate": "20260901",
            "eventenddate": "20260910",
        }
    ]
    assert "areaCode" not in captured_params
    today = date.today()
    assert captured_params["eventStartDate"] == today.replace(day=1).strftime("%Y%m%d")


def test_fetch_festivals_this_month_returns_none_on_request_failure() -> None:
    client = TourApiClient(build_settings())
    with patch("httpx.Client.get", side_effect=RuntimeError("boom")):
        assert client.fetch_festivals_this_month("seoul") is None


def test_fetch_popular_destinations_returns_none_for_unsupported_city() -> None:
    client = TourApiClient(build_settings())
    assert client.fetch_popular_destinations("tokyo") is None


def test_fetch_popular_destinations_uses_area_code_and_content_type_12() -> None:
    client = TourApiClient(build_settings())
    captured_params: dict = {}

    def fake_get(self, url, params=None, **kwargs):
        captured_params.update(params or {})
        return _mock_response(_ok_payload([{"title": "경복궁"}]))

    with patch("httpx.Client.get", fake_get):
        result = client.fetch_popular_destinations("seoul")

    assert result == [{"title": "경복궁"}]
    assert captured_params["areaCode"] == "1"
    assert captured_params["contentTypeId"] == "12"


def test_fetch_popular_destinations_returns_none_on_request_failure() -> None:
    client = TourApiClient(build_settings())
    with patch("httpx.Client.get", side_effect=RuntimeError("boom")):
        assert client.fetch_popular_destinations("busan") is None


# SeasonalFeedService.get_seasonal_feed()


def test_seasonal_feed_only_includes_seoul_busan_jeju() -> None:
    fake_client = FakeTourApiClient(
        destinations_by_city={
            "seoul": [{"title": "경복궁"}],
            "busan": [{"title": "해운대"}],
            "jeju": [{"title": "성산일출봉"}],
        }
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert {destination.city for destination in feed.popular_destinations} == {"seoul", "busan", "jeju"}


def test_seasonal_feed_normalizes_festival_dates_and_drops_incomplete_items() -> None:
    fake_client = FakeTourApiClient(
        festivals_by_city={
            "seoul": [
                {"title": "서울 불꽃축제", "eventstartdate": "20260901", "eventenddate": "20260903"},
                {"title": "날짜 없는 축제"},  # missing dates - must be dropped, not crash
            ],
        }
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert len(feed.festivals) == 1
    festival = feed.festivals[0]
    assert festival.title == "서울 불꽃축제"
    assert festival.start_date == "2026-09-01"
    assert festival.end_date == "2026-09-03"


def test_seasonal_feed_returns_empty_lists_when_client_returns_none() -> None:
    # Represents "no API key" / a handled TourAPI failure.
    fake_client = FakeTourApiClient()
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert feed.festivals == []
    assert feed.popular_destinations == []
    assert feed.season == determine_current_season()


def test_seasonal_feed_stays_safe_when_client_raises() -> None:
    fake_client = FakeTourApiClient(raise_error=True)
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert feed.festivals == []
    assert feed.popular_destinations == []


def test_seasonal_feed_balances_popular_destinations_across_cities() -> None:
    # 2026-12-03: 도시당 6곳을 이어 붙여 프런트가 앞 8개만 쓰면 서울 6 +
    # 부산 2 + 제주 0으로 쏠렸다 - 도시당 3곳(총 9곳)으로 맞춘다.
    fake_client = FakeTourApiClient(
        destinations_by_city={
            "seoul": [{"title": f"서울{i}", "contentid": f"s{i}"} for i in range(6)],
            "busan": [{"title": f"부산{i}", "contentid": f"b{i}"} for i in range(6)],
            "jeju": [{"title": f"제주{i}", "contentid": f"j{i}"} for i in range(6)],
        }
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    by_city = {"seoul": 0, "busan": 0, "jeju": 0}
    for destination in feed.popular_destinations:
        by_city[destination.city] += 1
    assert by_city == {"seoul": 3, "busan": 3, "jeju": 3}


def test_seasonal_feed_destination_image_url_is_a_confirmed_type1_photo() -> None:
    fake_client = FakeTourApiClient(
        destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]},
        image_by_content_id={
            "126": (
                [
                    {"originimgurl": "https://tong.visitkorea.or.kr/type3.jpg", "cpyrhtDivCd": "Type3"},
                    {"originimgurl": "https://tong.visitkorea.or.kr/type1.jpg", "cpyrhtDivCd": "Type1"},
                ],
                "ok",
            )
        },
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert feed.popular_destinations[0].image_url == "https://tong.visitkorea.or.kr/type1.jpg"


def test_seasonal_feed_destination_image_url_falls_back_to_detail_common2_type1() -> None:
    fake_client = FakeTourApiClient(
        destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]},
        common_by_content_id={
            "126": ({"firstimage": "https://tong.visitkorea.or.kr/common.jpg", "cpyrhtDivCd": "Type1"}, "ok")
        },
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert feed.popular_destinations[0].image_url == "https://tong.visitkorea.or.kr/common.jpg"


def test_seasonal_feed_destination_image_url_is_null_when_only_type3_everywhere() -> None:
    fake_client = FakeTourApiClient(
        destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]},
        image_by_content_id={
            "126": ([{"originimgurl": "https://tong.visitkorea.or.kr/a.jpg", "cpyrhtDivCd": "Type3"}], "ok")
        },
        common_by_content_id={
            "126": ({"firstimage": "https://tong.visitkorea.or.kr/a.jpg", "cpyrhtDivCd": "Type3"}, "ok")
        },
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert feed.popular_destinations[0].image_url is None


def test_seasonal_feed_never_crashes_when_image_lookup_raises() -> None:
    class RaisingImageClient(FakeTourApiClient):
        def fetch_detail_image2(self, content_id: str):
            raise RuntimeError("boom")

    fake_client = RaisingImageClient(destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]})
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert feed.popular_destinations[0].image_url is None


def test_seasonal_feed_caches_image_lookup_by_content_id() -> None:
    fake_client = FakeTourApiClient(
        destinations_by_city={
            "seoul": [
                {"title": "경복궁", "contentid": "126"},
                {"title": "경복궁(중복 등장)", "contentid": "126"},
            ]
        },
        image_by_content_id={
            "126": ([{"originimgurl": "https://tong.visitkorea.or.kr/type1.jpg", "cpyrhtDivCd": "Type1"}], "ok")
        },
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    service.get_seasonal_feed()
    service.get_seasonal_feed()

    assert fake_client.image_calls == ["126"], "같은 contentid는 캐시 TTL 안에서 다시 호출하지 않아야 한다"


def test_seasonal_feed_only_resolves_images_for_items_actually_shown() -> None:
    # 화면에 쓰이는 개수(festivals.slice(0, 5))를 넘어서는 항목에는
    # TourAPI를 호출하지 않는다 - 서울 축제 7개 중 6·7번째는 호출 안 됨.
    fake_client = FakeTourApiClient(
        festivals_by_city={
            "seoul": [
                {
                    "title": f"축제{i}",
                    "contentid": f"f{i}",
                    "eventstartdate": "20260901",
                    "eventenddate": "20260910",
                }
                for i in range(7)
            ],
        }
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    service.get_seasonal_feed()

    assert len(fake_client.image_calls) == 5
    assert "f5" not in fake_client.image_calls
    assert "f6" not in fake_client.image_calls


# --- 피드 전체 캐시(stale-while-revalidate) -----------------------------------


def test_seasonal_feed_two_requests_within_ttl_do_not_call_tour_api_again(monkeypatch) -> None:
    fake_time = [1000.0]
    monkeypatch.setattr(seasonal_feed_service_module.time, "monotonic", lambda: fake_time[0])

    fake_client = FakeTourApiClient(
        destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]},
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    service.get_seasonal_feed()
    service.get_seasonal_feed()

    assert fake_client.destination_calls.count("seoul") == 1
    assert fake_client.image_calls.count("126") == 1


def test_seasonal_feed_failed_image_lookup_is_not_cached_and_retries() -> None:
    # fetch_detail_image2/fetch_detail_common2 둘 다 조회에 실패하는
    # content_id - "1유형 없음"으로 캐시되면 안 되고, 다음에 다시 시도돼야
    # 한다(버그 수정 전에는 실패도 6시간 캐시됐다).
    fake_client = FakeTourApiClient(
        image_by_content_id={"1": (None, "api_error")},
        common_by_content_id={"1": (None, "api_error")},
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    service._resolve_type1_images(["1"])
    service._resolve_type1_images(["1"])

    assert fake_client.image_calls == ["1", "1"], "조회 실패는 캐시되지 않아 매번 다시 호출돼야 한다"


def test_seasonal_feed_confirmed_no_license_is_cached() -> None:
    # 둘 다 ok로 응답했지만 1유형이 없다고 확인된 경우(Type3만 있음)는
    # 캐시해서 다시 호출하지 않아야 한다.
    fake_client = FakeTourApiClient(
        image_by_content_id={"1": ([{"originimgurl": "https://x/a.jpg", "cpyrhtDivCd": "Type3"}], "ok")},
        common_by_content_id={"1": ({"firstimage": "https://x/a.jpg", "cpyrhtDivCd": "Type3"}, "ok")},
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    service._resolve_type1_images(["1"])
    service._resolve_type1_images(["1"])

    assert fake_client.image_calls == ["1"], "1유형 없음이 ok로 확인됐으면 캐시돼야 한다"


def test_seasonal_feed_quota_exceeded_stops_remaining_image_lookups() -> None:
    class AlwaysQuotaExceededClient(FakeTourApiClient):
        def fetch_detail_image2(self, content_id: str):
            self.image_calls.append(content_id)
            return None, "quota_exceeded"

    fake_client = AlwaysQuotaExceededClient()
    service = SeasonalFeedService(tour_api_client=fake_client)

    content_ids = [str(i) for i in range(20)]
    service._resolve_type1_images(content_ids)

    # 동시에 _IMAGE_LOOKUP_MAX_WORKERS(4)개까지만 돌 수 있고, 그 중 하나라도
    # 한도 초과로 끝나면 이후 작업은 호출 자체를 건너뛴다 - 실제 스레드
    # 스케줄링 순서는 보장되지 않으므로(가짜 호출이라 즉시 끝나 1개만 돌고
    # 나머지가 전부 건너뛰어질 수도 있다), 20개를 전부 부르지 않았다는
    # 것만 확인한다.
    assert 1 <= len(fake_client.image_calls) <= seasonal_feed_service_module._IMAGE_LOOKUP_MAX_WORKERS


def test_seasonal_feed_serves_stale_cache_and_refreshes_once_in_background(monkeypatch) -> None:
    fake_time = [1000.0]
    monkeypatch.setattr(seasonal_feed_service_module.time, "monotonic", lambda: fake_time[0])

    fake_client = FakeTourApiClient(
        destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]},
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    first = service.get_seasonal_feed()
    assert first.popular_destinations[0].title == "경복궁"
    assert fake_client.destination_calls.count("seoul") == 1

    fake_time[0] += seasonal_feed_service_module._FEED_CACHE_TTL_SECONDS + 1
    fake_client._destinations_by_city["seoul"] = [{"title": "N서울타워", "contentid": "345"}]

    second = service.get_seasonal_feed()
    assert second.popular_destinations[0].title == "경복궁", "만료 직후엔 이전 캐시를 바로 돌려줘야 한다"

    service._wait_for_background_refresh()
    # 만료된 뒤 바로 다시 요청해도 갱신은 한 번만 일어나야 한다.
    service.get_seasonal_feed()
    service.get_seasonal_feed()

    third = service.get_seasonal_feed()
    assert third.popular_destinations[0].title == "N서울타워"
    assert fake_client.destination_calls.count("seoul") == 2, "갱신은 한 번만 TourAPI를 다시 불러야 한다"


def test_seasonal_feed_keeps_previous_cache_when_background_refresh_fails_entirely(monkeypatch) -> None:
    fake_time = [1000.0]
    monkeypatch.setattr(seasonal_feed_service_module.time, "monotonic", lambda: fake_time[0])

    fake_client = FakeTourApiClient(
        destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]},
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    first = service.get_seasonal_feed()
    assert first.popular_destinations[0].title == "경복궁"

    fake_time[0] += seasonal_feed_service_module._FEED_CACHE_TTL_SECONDS + 1
    fake_client._raise_error = True  # 갱신에서 전부 실패하게 만든다.

    second = service.get_seasonal_feed()  # stale 서빙 + 백그라운드 갱신 트리거
    service._wait_for_background_refresh()

    third = service.get_seasonal_feed()
    assert second.popular_destinations[0].title == "경복궁"
    assert third.popular_destinations[0].title == "경복궁", "갱신이 전부 실패하면 이전 캐시를 버리면 안 된다"


def test_seasonal_feed_returns_uncached_failure_on_first_request_when_everything_fails() -> None:
    fake_client = FakeTourApiClient(raise_error=True)
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()

    assert feed.festivals == []
    assert feed.popular_destinations == []
    # 캐시되지 않았어야 한다 - 다음 요청에서도 다시 시도한다.
    assert service._feed_cache == {}


def test_seasonal_feed_cache_is_invalidated_when_month_changes(monkeypatch) -> None:
    fake_date = [date(2026, 1, 15)]
    monkeypatch.setattr(seasonal_feed_service_module, "_today", lambda: fake_date[0])

    fake_client = FakeTourApiClient(
        destinations_by_city={"seoul": [{"title": "경복궁", "contentid": "126"}]},
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    service.get_seasonal_feed()
    service.get_seasonal_feed()
    assert fake_client.destination_calls.count("seoul") == 1

    fake_date[0] = date(2026, 2, 1)
    service.get_seasonal_feed()
    assert fake_client.destination_calls.count("seoul") == 2


def test_seasonal_feed_partial_city_failure_responds_with_available_data_and_short_ttl(monkeypatch) -> None:
    fake_time = [1000.0]
    monkeypatch.setattr(seasonal_feed_service_module.time, "monotonic", lambda: fake_time[0])

    fake_client = FakeTourApiClient(
        festivals_by_city={"seoul": [], "busan": [], "jeju": []},
        destinations_by_city={
            "seoul": [{"title": "경복궁", "contentid": "126"}],
            "busan": [{"title": "해운대", "contentid": "99"}],
            # jeju는 빠져 있다 - fetch_popular_destinations가 None(실패)을 돌려준다.
        },
    )
    service = SeasonalFeedService(tour_api_client=fake_client)

    feed = service.get_seasonal_feed()
    assert {d.city for d in feed.popular_destinations} == {"seoul", "busan"}

    # 일부 도시 실패 -> 짧은 TTL(5분). 6시간보다 훨씬 전에 다시 갱신을
    # 트리거해야 한다(만료 직후엔 stale을 돌려주고 백그라운드로 갱신한다).
    fake_time[0] += seasonal_feed_service_module._FEED_CACHE_SHORT_TTL_SECONDS + 1
    service.get_seasonal_feed()
    service._wait_for_background_refresh()
    assert fake_client.destination_calls.count("seoul") == 2
