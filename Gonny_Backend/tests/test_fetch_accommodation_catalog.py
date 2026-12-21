from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import json  # noqa: E402

from app.domains.accommodation_catalog.schemas import AccommodationData, CityAccommodationCatalog  # noqa: E402
from fetch_accommodation_catalog import (  # noqa: E402
    ACCOMMODATIONS_DIR,
    EXISTING_CATALOG_CITIES,
    LOCAL_ONLY_REPORTS_DIR,
    apply_catalog,
    catalog_path,
    city_catalog_output_path,
    fetch_candidates_with_retry,
    find_duplicate_candidate,
    has_area_resolution,
    load_catalog_from_report,
    match_area_by_coordinate,
    parse_args,
    partition_duplicate_candidates,
    partition_lodging_signgu_mismatch,
    process_city,
    process_city_no_area,
    raw_candidates_path,
    resolve_area,
    select_diverse_candidates,
    select_from_raw,
)
from place_expansion.city_config import CITY_CONFIGS  # noqa: E402


class FakeClientNoNetwork:
    """네트워크 호출 없이 fetch_lodging_candidates/fetch_area_based_list2
    호출 여부·인자만 기록한다 - 이 테스트 파일은 TourAPI를 절대 호출하지
    않는다(요구사항 5: 목킹 테스트만)."""

    def __init__(self, *, lodging_candidates_result=None, area_based_list2_result=None):
        self.lodging_candidates_calls: list[tuple] = []
        self.area_based_list2_calls: list[tuple] = []
        self._lodging_candidates_result = lodging_candidates_result if lodging_candidates_result is not None else []
        self._area_based_list2_items, self._area_based_list2_status = area_based_list2_result or ([], "ok")

    def fetch_lodging_candidates(self, city: str, num_rows: int = 50, *, fetch_all_pages: bool = False):
        self.lodging_candidates_calls.append((city, num_rows, fetch_all_pages))
        return self._lodging_candidates_result

    def fetch_area_based_list2(self, content_type_id, area_code, page_no, num_rows=100, *, ldong_regn_cd=None, ldong_signgu_cd=None):
        self.area_based_list2_calls.append(
            (content_type_id, area_code, page_no, num_rows, ldong_regn_cd, ldong_signgu_cd)
        )
        return self._area_based_list2_items, None, self._area_based_list2_status


class FakeClientWithDetails(FakeClientNoNetwork):
    """FakeClientNoNetwork에 fetch_lodging_details를 더한다 - content_id별로
    미리 준비한 상세 응답(또는 실패를 뜻하는 None)을 돌려주고 호출 순서를
    기록한다(Gonny 공통 규칙 V4 요구사항 2 - 상세 조회 캐시 테스트용)."""

    def __init__(self, *, details_by_content_id=None, **kwargs):
        super().__init__(**kwargs)
        self._details_by_content_id = details_by_content_id or {}
        self.detail_calls: list[str] = []

    def fetch_lodging_details(self, content_id: str):
        self.detail_calls.append(content_id)
        return self._details_by_content_id.get(content_id)


# --- 수집: 도시 설정에 ldong_signgu_cd가 있으면 그 코드로, 없으면 기존 방식 --


def test_existing_cities_still_use_area_code_lodging_candidates() -> None:
    for city in ("seoul", "busan", "jeju"):
        city_config = CITY_CONFIGS.get(city)
        client = FakeClientNoNetwork(lodging_candidates_result=[{"title": "x"}])
        items = fetch_candidates_with_retry(client, city, city_config)
        assert items == [{"title": "x"}]
        assert client.lodging_candidates_calls == [(city, 50, True)]
        assert client.area_based_list2_calls == []


def test_gyeongju_uses_signgu_code_via_area_based_list2() -> None:
    city_config = CITY_CONFIGS["gyeongju"]
    assert city_config.ldong_signgu_cd == "130"
    client = FakeClientNoNetwork(area_based_list2_result=([{"title": "y"}], "ok"))
    items = fetch_candidates_with_retry(client, "gyeongju", city_config)
    assert items == [{"title": "y"}]
    assert client.lodging_candidates_calls == []
    assert len(client.area_based_list2_calls) == 1
    content_type_id, area_code, page_no, num_rows, ldong_regn_cd, ldong_signgu_cd = client.area_based_list2_calls[0]
    assert content_type_id == "32"
    assert area_code is None
    assert ldong_regn_cd == city_config.ldong_regn_cd
    assert ldong_signgu_cd == "130"


def test_city_with_no_city_config_falls_back_to_area_code() -> None:
    client = FakeClientNoNetwork(lodging_candidates_result=[{"title": "z"}])
    items = fetch_candidates_with_retry(client, "seoul", None)
    assert items == [{"title": "z"}]
    assert client.area_based_list2_calls == []


# --- 시군구 코드 여러 개(전주 J1 요구사항 1) -- 코드별로 조회해 합친다 -------


class FakeClientMultiSignguCode(FakeClientNoNetwork):
    """signgu_code별로 다른 결과(또는 실패)를 미리 정해둔다 - 전주처럼
    코드가 둘(완산구 111, 덕진구 113)인 도시의 조회-합치기를 테스트하기
    위함. page_no == 1에서 전체를 돌려주고 total_count를 그 길이로 맞춰
    1페이지 만에 끝나게 한다(페이지네이션 자체는 경주 단일 코드 테스트가
    이미 커버)."""

    def __init__(self, *, items_by_signgu_code: dict[str, list[dict] | None]) -> None:
        super().__init__()
        self._items_by_signgu_code = items_by_signgu_code

    def fetch_area_based_list2(self, content_type_id, area_code, page_no, num_rows=100, *, ldong_regn_cd=None, ldong_signgu_cd=None):
        self.area_based_list2_calls.append(
            (content_type_id, area_code, page_no, num_rows, ldong_regn_cd, ldong_signgu_cd)
        )
        items = self._items_by_signgu_code.get(ldong_signgu_cd)
        if items is None:
            return [], None, "error"
        if page_no == 1:
            return items, len(items), "ok"
        return [], len(items), "ok"


def test_jeonju_signgu_codes_property_has_two_codes() -> None:
    city_config = CITY_CONFIGS["jeonju"]
    assert city_config.signgu_codes == ("111", "113")


def test_jeonju_fetches_both_signgu_codes_and_merges() -> None:
    city_config = CITY_CONFIGS["jeonju"]
    client = FakeClientMultiSignguCode(
        items_by_signgu_code={
            "111": [{"contentid": "1", "title": "완산구 숙소"}],
            "113": [{"contentid": "2", "title": "덕진구 숙소"}],
        }
    )
    items = fetch_candidates_with_retry(client, "jeonju", city_config)
    assert {item["contentid"] for item in items} == {"1", "2"}
    called_codes = {call[5] for call in client.area_based_list2_calls}
    assert called_codes == {"111", "113"}
    assert all(call[4] == "52" for call in client.area_based_list2_calls)  # ldong_regn_cd


def test_fetch_candidates_with_retry_dedupes_same_contentid_across_signgu_codes() -> None:
    # 실제로는 생길 수 없어야 하지만(구가 다르면 같은 숙소가 두 번 안 나와야
    # 한다), TourAPI가 lDongSignguCd 필터를 무시할 가능성에 대한 안전장치로
    # 코드 간에도 contentid 기준 중복 제거가 되는지 확인한다.
    city_config = CITY_CONFIGS["jeonju"]
    client = FakeClientMultiSignguCode(
        items_by_signgu_code={
            "111": [{"contentid": "1", "title": "같은 숙소"}],
            "113": [{"contentid": "1", "title": "같은 숙소"}],
        }
    )
    items = fetch_candidates_with_retry(client, "jeonju", city_config)
    assert [item["contentid"] for item in items] == ["1"]


def test_fetch_candidates_with_retry_succeeds_if_at_least_one_code_succeeds(monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "MAX_RETRIES_ON_API_ERROR", 1)
    monkeypatch.setattr(fac, "RETRY_BACKOFF_SECONDS", 0)
    city_config = CITY_CONFIGS["jeonju"]
    client = FakeClientMultiSignguCode(
        items_by_signgu_code={
            "111": [{"contentid": "1", "title": "완산구 숙소"}],
            "113": None,  # 이 코드는 전부 실패
        }
    )
    items = fac.fetch_candidates_with_retry(client, "jeonju", city_config)
    assert [item["contentid"] for item in items] == ["1"]


def test_fetch_candidates_with_retry_returns_none_if_every_code_fails(monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "MAX_RETRIES_ON_API_ERROR", 1)
    monkeypatch.setattr(fac, "RETRY_BACKOFF_SECONDS", 0)
    city_config = CITY_CONFIGS["jeonju"]
    client = FakeClientMultiSignguCode(items_by_signgu_code={"111": None, "113": None})
    assert fac.fetch_candidates_with_retry(client, "jeonju", city_config) is None


# --- 구역 배정: area_center_overrides가 있으면 좌표, 없으면 기존 키워드 ----


def test_gyeongju_area_assignment_uses_nearest_coordinate_center() -> None:
    city_config = CITY_CONFIGS["gyeongju"]
    bomun_center = next(o for o in city_config.area_center_overrides if o.slug == "bomun")
    item = {"mapx": str(bomun_center.longitude + 0.001), "mapy": str(bomun_center.latitude + 0.001), "addr1": "경주시 아무개로"}
    area = resolve_area("gyeongju", city_config, item)
    assert area == "bomun"


def test_gyeongju_area_assignment_ignores_address_keywords() -> None:
    # 경주는 주소 키워드 사전이 아예 없다(AREA_MATCH_KEYWORDS에 경주 항목
    # 없음) - 좌표가 있으면 주소 텍스트와 무관하게 좌표 기준으로만 배정된다.
    city_config = CITY_CONFIGS["gyeongju"]
    west_center = next(o for o in city_config.area_center_overrides if o.slug == "west")
    item = {"mapx": str(west_center.longitude), "mapy": str(west_center.latitude), "addr1": "아무 상관 없는 주소"}
    area = resolve_area("gyeongju", city_config, item)
    assert area == "west"


def test_seoul_area_assignment_still_uses_address_keywords() -> None:
    city_config = CITY_CONFIGS.get("seoul")
    item = {"mapx": "127.0", "mapy": "37.5", "addr1": "서울 강남구 역삼동"}
    area = resolve_area("seoul", city_config, item)
    assert area == "gangnam"


def test_gyeongju_area_assignment_without_coordinates_returns_none_not_keyword_fallback() -> None:
    city_config = CITY_CONFIGS["gyeongju"]
    item = {"mapx": "", "mapy": "", "addr1": "경주시 아무개로"}
    assert resolve_area("gyeongju", city_config, item) is None


# --- 구역 배정 방법이 없는 도시(전주 J1 요구사항 3) --------------------------


def test_has_area_resolution_true_for_existing_four_cities() -> None:
    for city in ("seoul", "busan", "jeju", "gyeongju"):
        assert has_area_resolution(city, CITY_CONFIGS.get(city)) is True


def test_has_area_resolution_false_for_city_without_overrides_or_keywords() -> None:
    # 전주 J2(2026.12.21)에서 area_center_overrides가 생겨 더 이상 "구역
    # 배정 방법이 없는 도시" 예시로 못 쓴다 - CITY_CONFIGS/AREA_MATCH_
    # KEYWORDS 어디에도 없는 도시("atlantis")로 일반 동작을 확인한다.
    assert has_area_resolution("atlantis", CITY_CONFIGS.get("atlantis")) is False


def test_has_area_resolution_true_for_jeonju_via_area_center_overrides() -> None:
    # 전주 J2 - 구역 4개(area_center_overrides)가 생겨 경주와 같은 방식
    # (좌표 기반)으로 구역 배정이 된다.
    assert has_area_resolution("jeonju", CITY_CONFIGS["jeonju"]) is True


def _jeonju_raw_item(
    contentid: str, *, signgu_cd: str = "111", lcls_systm2: str = "AC01", offset: float = 0.0
) -> dict:
    return {
        "contentid": contentid,
        "title": f"전주 숙소{contentid}",
        "mapx": str(127.148 + offset),
        "mapy": str(35.816 + offset),
        "lclsSystm2": lcls_systm2,
        "lDongSignguCd": signgu_cd,
    }


def _jeonju_saved_raw_item(contentid: str, *, addr1: str) -> dict:
    """process_city_no_area가 실제로 저장하는 모양(이미 _accommodation_type이
    채워진 상태) - select_from_raw는 이 모양을 전제로 구역만 추가로 배정한다."""
    return {**_jeonju_raw_item(contentid), "addr1": addr1, "_accommodation_type": "호텔"}


def test_partition_lodging_signgu_mismatch_keeps_matching_codes() -> None:
    items = [
        _jeonju_raw_item("1", signgu_cd="111"),
        _jeonju_raw_item("2", signgu_cd="113"),
        _jeonju_raw_item("3", signgu_cd="999"),  # 전주 범위 밖 코드
    ]
    kept, excluded_count = partition_lodging_signgu_mismatch(items, ("111", "113"))
    assert [item["contentid"] for item in kept] == ["1", "2"]
    assert excluded_count == 1


def test_partition_lodging_signgu_mismatch_no_filter_when_codes_empty() -> None:
    items = [_jeonju_raw_item("1", signgu_cd="anything")]
    kept, excluded_count = partition_lodging_signgu_mismatch(items, ())
    assert kept == items
    assert excluded_count == 0


def test_process_city_no_area_saves_raw_and_fetches_all_details_without_selecting(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    raw_candidates = [_jeonju_raw_item("1"), _jeonju_raw_item("2", signgu_cd="113", offset=0.05)]
    client = FakeClientWithDetails(
        details_by_content_id={
            "1": {"checkintime": "15:00"},
            "2": {"checkintime": "16:00"},
        }
    )
    city_config = CITY_CONFIGS["jeonju"]

    catalog, stats = process_city_no_area(client, "jeonju", city_config, raw_candidates)

    assert catalog.accommodations == []  # 선정은 안 한다
    assert stats["no_area_resolution"] is True
    assert stats["raw_candidate_count"] == 2
    assert stats["detail_fetched_new"] == 2
    assert sorted(client.detail_calls) == ["1", "2"]

    saved = fac.load_raw_candidates("jeonju")
    assert sorted(item["contentid"] for item in saved) == ["1", "2"]
    assert fac.load_detail_cache("jeonju")["1"]["checkintime"] == "15:00"


def test_process_city_no_area_excludes_signgu_mismatch_and_wrong_type(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    raw_candidates = [
        _jeonju_raw_item("1", signgu_cd="111"),
        _jeonju_raw_item("2", signgu_cd="999"),  # 시군구 불일치
        {**_jeonju_raw_item("3"), "lclsSystm2": "NOT_A_REAL_TYPE"},  # 유형 매핑 없음
    ]
    client = FakeClientWithDetails(details_by_content_id={"1": {}})
    city_config = CITY_CONFIGS["jeonju"]

    _catalog, stats = process_city_no_area(client, "jeonju", city_config, raw_candidates)

    assert stats["signgu_mismatch_removed"] == 1
    assert stats["type_classified"] == 2  # 1, 2만 유형 매핑됨(3은 제외)
    assert stats["raw_candidate_count"] == 1  # 시군구 불일치까지 뺀 뒤 저장되는 건 1뿐
    assert client.detail_calls == ["1"]


def test_process_city_no_area_stops_after_consecutive_detail_failures(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(fac, "MAX_RETRIES_ON_API_ERROR", 1)
    monkeypatch.setattr(fac, "RETRY_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(fac, "MAX_CONSECUTIVE_DETAIL_FAILURES", 2)
    raw_candidates = [_jeonju_raw_item(str(i), offset=i * 0.01) for i in range(5)]
    client = FakeClientWithDetails(details_by_content_id={})
    city_config = CITY_CONFIGS["jeonju"]

    _catalog, stats = process_city_no_area(client, "jeonju", city_config, raw_candidates)

    assert stats["detail_failed"] == 2
    assert stats["detail_rate_limited"] is True
    assert client.detail_calls == ["0", "1"]


def test_process_city_calls_process_city_no_area_for_city_without_area_config(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    # 전주 J2(2026.12.21)에서 area_center_overrides가 생겨 더 이상 "구역을
    # 배정할 방법이 없는 도시" 예시로 못 쓴다(아래 test_process_city_
    # resolves_area_via_coordinates_for_jeonju가 전주의 새 동작을 확인한다) -
    # CITY_CONFIGS에도 AREA_MATCH_KEYWORDS에도 없는 도시("atlantis")로
    # process_city의 분기 자체를 확인한다.
    city = "atlantis"
    # 상세를 미리 캐시에 채워, process_city_no_area의 상세 조회 루프가
    # fetch_lodging_details(FakeClientNoNetwork엔 없음)를 부르지 않게 한다.
    fac.save_detail_cache(city, {"1": {"checkintime": "15:00"}})
    item = _jeonju_raw_item("1")  # 필드 모양만 재사용(숙소 유형·좌표만 본다, 도시 고유값 아님)
    client = FakeClientNoNetwork(lodging_candidates_result=[item])

    catalog, stats = process_city(client, city)

    assert stats["no_area_resolution"] is True
    assert catalog.accommodations == []


def test_process_city_resolves_area_via_coordinates_for_jeonju(tmp_path, monkeypatch) -> None:
    # 전주 J2 - area_center_overrides가 생긴 뒤에는 경주처럼 process_city가
    # 좌표 기준으로 바로 선정까지 한다(process_city_no_area로 빠지지 않음).
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    city_config = CITY_CONFIGS["jeonju"]
    hanok_center = next(o for o in city_config.area_center_overrides if o.slug == "hanok-village")
    item = {
        "contentid": "1",
        "title": "전주 숙소1",
        "mapx": str(hanok_center.longitude),
        "mapy": str(hanok_center.latitude),
        "lclsSystm2": "AC01",
        "lDongSignguCd": "111",
    }
    # 전주는 signgu_codes가 있어 fetch_lodging_candidates가 아니라
    # fetch_area_based_list2 경로로 수집한다(두 코드 모두 같은 응답을
    # 돌려줘도 contentid 기준 중복 제거로 1건만 남는다).
    client = FakeClientWithDetails(
        area_based_list2_result=([item], "ok"), details_by_content_id={"1": {"checkintime": "15:00"}}
    )

    catalog, stats = process_city(client, "jeonju")

    assert "no_area_resolution" not in stats
    assert stats["area_matched"] == 1
    assert len(catalog.accommodations) == 1
    assert catalog.accommodations[0].area == "hanok-village"


def test_select_from_raw_errors_when_raw_file_missing(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    _catalog, stats = select_from_raw("jeonju")
    assert "error" in stats
    assert "accommodation_raw.json" in stats["error"] or str(raw_candidates_path("jeonju")) in stats["error"]


def test_select_from_raw_resolves_area_and_selects_using_detail_cache(tmp_path, monkeypatch) -> None:
    # 전주 J2(2026.12.21) - area_center_overrides가 생긴 뒤에는 실제로
    # 좌표 기준(match_area_by_coordinate)으로 구역을 배정한다(J1 때는
    # 주소 키워드 사전을 임시로 끼워 흉내 냈지만, 지금은 진짜 동작을
    # 그대로 확인할 수 있다).
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")

    raw_item_with_coords = _jeonju_saved_raw_item("1", addr1="전주시 완산구 한옥마을길")  # hanok-village 중심 근처 좌표
    raw_item_without_coords = {**_jeonju_saved_raw_item("2", addr1="전주시 완산구 아무개로"), "mapx": "", "mapy": ""}
    fac.save_raw_candidates("jeonju", [raw_item_with_coords, raw_item_without_coords])
    fac.save_detail_cache("jeonju", {"1": {"checkintime": "15:00"}})  # "2"는 상세 미조회

    catalog, stats = select_from_raw("jeonju")

    assert stats["from_raw"] is True
    assert stats["raw_candidate_count"] == 2
    assert stats["area_matched"] == 1
    assert stats["area_unresolved"] == 1
    assert stats["detail_missing"] == 0  # "2"는 애초에 구역 미배정이라 선정 후보에도 안 들어간다
    assert stats["selected"] == 1
    assert catalog.accommodations[0].id == "1"
    assert catalog.accommodations[0].area == "hanok-village"


def test_select_from_raw_counts_detail_missing_separately_from_area_unresolved(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setitem(fac.AREA_MATCH_KEYWORDS, "jeonju", {"hanok-village": ["한옥마을"]})

    raw_item = _jeonju_saved_raw_item("1", addr1="전주시 완산구 한옥마을길")
    fac.save_raw_candidates("jeonju", [raw_item])
    # 상세 캐시를 아예 비워둔다 - 구역은 배정됐지만 상세가 없는 경우.

    catalog, stats = select_from_raw("jeonju")

    assert stats["area_matched"] == 1
    assert stats["selected_before_detail_check"] == 1
    assert stats["detail_missing"] == 1
    assert stats["selected"] == 0
    assert catalog.accommodations == []


# --- 출력 경로(Gonny 공통 규칙 V3 - 기본은 항상 로컬 리포트로만) -------------


def test_default_output_always_goes_to_local_reports_even_for_existing_cities() -> None:
    # 서울·부산·제주도 기본 실행은 더는 app/data/accommodations/*.json을
    # 직접 건드리지 않는다 - 실제 카탈로그는 --apply-catalog로만 쓴다.
    for city in list(EXISTING_CATALOG_CITIES) + ["gyeongju"]:
        path = city_catalog_output_path(city)
        assert path == LOCAL_ONLY_REPORTS_DIR / city / "accommodation_candidates.json"
        assert "accommodations" not in path.parts


def test_catalog_path_points_at_real_app_data_accommodations_file() -> None:
    assert catalog_path("gyeongju") == ACCOMMODATIONS_DIR / "gyeongju.json"


# --- --apply-catalog: 기존 파일 보호 -----------------------------------------


def _sample_catalog(city: str) -> CityAccommodationCatalog:
    return CityAccommodationCatalog(
        city=city,
        accommodations=[
            AccommodationData(
                id="1", name="샘플 숙소", city=city, area="downtown", latitude=35.8, longitude=129.2,
                content_id="1", accommodation_type="호텔", amenities=[], budget_level=["medium"],
                budget_level_estimated=True, suitable_for=["couple"],
            )
        ],
    )


def test_apply_catalog_refuses_when_file_already_exists_without_replace_existing(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    existing_path = tmp_path / "gyeongju.json"
    existing_path.write_text('{"city": "gyeongju", "accommodations": []}', encoding="utf-8")
    monkeypatch.setattr(fac, "catalog_path", lambda city: existing_path)

    written, message = apply_catalog("gyeongju", _sample_catalog("gyeongju"), replace_existing=False)

    assert written is False
    assert "replace" in message.lower() or "이미" in message
    # 거부했으니 파일은 원래 내용 그대로여야 한다.
    assert json.loads(existing_path.read_text(encoding="utf-8"))["accommodations"] == []


def test_apply_catalog_writes_when_file_does_not_exist(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    new_path = tmp_path / "jeonju.json"
    monkeypatch.setattr(fac, "catalog_path", lambda city: new_path)

    written, _message = apply_catalog("jeonju", _sample_catalog("jeonju"), replace_existing=False)

    assert written is True
    assert json.loads(new_path.read_text(encoding="utf-8"))["accommodations"][0]["id"] == "1"


def test_apply_catalog_overwrites_when_replace_existing_given(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    existing_path = tmp_path / "gyeongju.json"
    existing_path.write_text('{"city": "gyeongju", "accommodations": []}', encoding="utf-8")
    monkeypatch.setattr(fac, "catalog_path", lambda city: existing_path)

    written, _message = apply_catalog("gyeongju", _sample_catalog("gyeongju"), replace_existing=True)

    assert written is True
    assert json.loads(existing_path.read_text(encoding="utf-8"))["accommodations"][0]["id"] == "1"


# --- --city 인자 ---------------------------------------------------------------


def test_parse_args_accepts_gyeongju() -> None:
    args = parse_args(["--city", "gyeongju"])
    assert args.city == "gyeongju"


def test_parse_args_defaults_to_none() -> None:
    args = parse_args([])
    assert args.city is None


def test_parse_args_accepts_jeonju() -> None:
    args = parse_args(["--city", "jeonju"])
    assert args.city == "jeonju"


def test_parse_args_accepts_from_raw_flag() -> None:
    args = parse_args(["--city", "jeonju", "--from-raw"])
    assert args.from_raw is True


def test_parse_args_from_raw_defaults_to_false() -> None:
    args = parse_args([])
    assert args.from_raw is False


def test_match_area_by_coordinate_picks_the_closest_center_not_just_any() -> None:
    city_config = CITY_CONFIGS["gyeongju"]
    downtown_center = next(o for o in city_config.area_center_overrides if o.slug == "downtown")
    area = match_area_by_coordinate(city_config, downtown_center.latitude, downtown_center.longitude)
    assert area == "downtown"


# --- 중복 제거(300m + 이름 유사도 0.45, 공백/괄호 정규화) -------------------


def candidate(**overrides) -> dict:
    data = {
        "contentid": "1",
        "title": "경주 호텔",
        "mapx": "129.2187",
        "mapy": "35.8335",
        "_area": "downtown",
        "_accommodation_type": "호텔",
    }
    data.update(overrides)
    return data


def test_find_duplicate_candidate_matches_within_300m_and_similar_name() -> None:
    kept = [candidate(contentid="1", title="경주 호텔")]
    near_duplicate = candidate(contentid="2", title="경주호텔 본점", mapx="129.21875", mapy="35.83355")
    match = find_duplicate_candidate(near_duplicate, kept)
    assert match is not None
    assert match["matched_contentid"] == "1"


def test_find_duplicate_candidate_ignores_whitespace_and_parens_when_comparing_names() -> None:
    kept = [candidate(contentid="1", title="경주호텔(본점)")]
    same_place_different_spacing = candidate(contentid="2", title="경주 호텔 ( 본점 )")
    match = find_duplicate_candidate(same_place_different_spacing, kept)
    assert match is not None


def test_find_duplicate_candidate_keeps_distinct_when_far_apart() -> None:
    kept = [candidate(contentid="1", title="경주 호텔", mapx="129.2187", mapy="35.8335")]
    far_away = candidate(contentid="2", title="경주 호텔", mapx="129.40", mapy="35.90")
    assert find_duplicate_candidate(far_away, kept) is None


def test_partition_duplicate_candidates_keeps_first_occurrence() -> None:
    items = [
        candidate(contentid="1", title="경주 호텔"),
        candidate(contentid="2", title="경주호텔", mapx="129.21875", mapy="35.83355"),
    ]
    kept, duplicates = partition_duplicate_candidates(items)
    assert [c["contentid"] for c in kept] == ["1"]
    assert len(duplicates) == 1
    assert duplicates[0]["exclude_reason"] == "duplicate"


# --- 구역 간 라운드로빈 선정, 상한 없음(Gonny 공통 규칙 V4) -----------------


def test_select_diverse_candidates_round_robins_across_areas_one_at_a_time() -> None:
    items = [
        candidate(contentid="1", title="a", _area="downtown"),
        candidate(contentid="2", title="b", _area="downtown"),
        candidate(contentid="3", title="c", _area="bomun"),
    ]
    selected = select_diverse_candidates(items, area_count=2)
    # 구역 간 라운드로빈이므로 두 번째로 뽑히는 건 다른 구역(bomun)이어야
    # 한다 - downtown만 2연속으로 뽑히면 안 된다.
    assert [c["_area"] for c in selected[:2]] == ["bomun", "downtown"] or [c["_area"] for c in selected[:2]] == [
        "downtown", "bomun",
    ]
    areas_in_first_two = {c["_area"] for c in selected[:2]}
    assert areas_in_first_two == {"downtown", "bomun"}


def test_select_diverse_candidates_selects_all_candidates_regardless_of_count() -> None:
    # 구역당/총량 상한을 없앴다(V4 - min(40, 구역 수*6)은 측정 근거 없는
    # 제안값이었고, 경주 36곳에서 잘렸는데 84개 시나리오 지표는 숙소
    # 14곳과 36곳에서 같았다). area_count는 받아도 무시된다.
    items = [candidate(contentid=str(i), title=f"호텔{i}", _area="downtown") for i in range(100)]
    selected = select_diverse_candidates(items, area_count=1)
    assert len(selected) == 100


def test_select_diverse_candidates_selects_all_across_many_areas() -> None:
    items = [
        candidate(contentid=f"a{i}", title=f"호텔a{i}", _area=f"area{i % 20}")
        for i in range(200)
    ]
    selected = select_diverse_candidates(items, area_count=20)
    assert len(selected) == 200


def test_select_diverse_candidates_ignores_area_count_argument() -> None:
    items = [candidate(contentid=str(i), title=f"호텔{i}", _area="downtown") for i in range(20)]
    selected = select_diverse_candidates(items)  # area_count 생략해도 전부 선정된다
    assert len(selected) == 20


def test_select_diverse_candidates_returns_empty_for_no_candidates() -> None:
    assert select_diverse_candidates([], area_count=5) == []


# --- --city 없이 실행해도 기존 숙소 파일을 건드리지 않는다 ------------------


def test_main_without_city_never_touches_real_accommodation_files(monkeypatch, tmp_path) -> None:
    import fetch_accommodation_catalog as fac

    report_dir = tmp_path / "reports"
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", report_dir)
    monkeypatch.setattr(fac, "load_tour_api_key_from_env_file", lambda: "fake-key")
    monkeypatch.setattr(fac, "process_city", lambda client, city: (_sample_catalog(city), {
        "fetched": 1, "area_matched": 1, "duplicates_removed": 0, "selected": 1,
        "detail_cached": 0, "detail_fetched_new": 1, "detail_failed": 0, "detail_rate_limited": False,
    }))
    monkeypatch.setattr(
        fac, "parse_args",
        lambda argv=None: fac.argparse.Namespace(
            city=None, apply_catalog=False, replace_existing=False, from_report=False, from_raw=False,
        ),
    )

    real_accommodations_dir = fac.ACCOMMODATIONS_DIR
    before = {
        path: path.read_bytes()
        for path in (real_accommodations_dir.glob("*.json") if real_accommodations_dir.exists() else [])
    }

    fac.main()

    after = {
        path: path.read_bytes()
        for path in (real_accommodations_dir.glob("*.json") if real_accommodations_dir.exists() else [])
    }
    assert before == after
    # 대신 로컬 리포트 디렉터리에는 써야 한다.
    assert any(report_dir.rglob("accommodation_candidates.json"))


# --- 상세 조회 캐시(Gonny 공통 규칙 V4 요구사항 2) ---------------------------


def _gyeongju_raw_item(contentid: str, title: str, *, offset: float = 0.0) -> dict:
    city_config = CITY_CONFIGS["gyeongju"]
    bomun_center = next(o for o in city_config.area_center_overrides if o.slug == "bomun")
    return {
        "contentid": contentid,
        "title": title,
        "mapx": str(bomun_center.longitude + offset),
        "mapy": str(bomun_center.latitude + offset),
        "lclsSystm2": "AC01",
        "addr1": "경주시 보문로",
    }


def test_process_city_uses_cache_and_skips_network_for_cached_content_id(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    item = _gyeongju_raw_item("1", "경주호텔")
    cache_path = fac.detail_cache_path("gyeongju")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"1": {"checkintime": "15:00", "checkouttime": "11:00"}}), encoding="utf-8"
    )

    client = FakeClientWithDetails(area_based_list2_result=([item], "ok"))
    catalog, stats = process_city(client, "gyeongju")

    assert stats["detail_cached"] == 1
    assert stats["detail_fetched_new"] == 0
    assert client.detail_calls == []  # 캐시에 있으니 네트워크를 전혀 안 부른다
    assert catalog.accommodations[0].checkin_time == "15:00"


def test_process_city_fetches_new_detail_and_persists_to_cache(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    item = _gyeongju_raw_item("2", "경주펜션")
    client = FakeClientWithDetails(
        area_based_list2_result=([item], "ok"),
        details_by_content_id={"2": {"checkintime": "16:00", "checkouttime": "12:00"}},
    )
    catalog, stats = process_city(client, "gyeongju")

    assert stats["detail_fetched_new"] == 1
    assert stats["detail_cached"] == 0
    assert client.detail_calls == ["2"]
    assert catalog.accommodations[0].checkin_time == "16:00"
    assert fac.load_detail_cache("gyeongju")["2"]["checkintime"] == "16:00"


def test_process_city_excludes_accommodation_when_detail_fetch_fails(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "MAX_RETRIES_ON_API_ERROR", 1)
    monkeypatch.setattr(fac, "RETRY_BACKOFF_SECONDS", 0)
    item = _gyeongju_raw_item("3", "경주모텔")
    client = FakeClientWithDetails(area_based_list2_result=([item], "ok"), details_by_content_id={})
    catalog, stats = process_city(client, "gyeongju")

    assert stats["detail_failed"] == 1
    assert stats["detail_fetched_new"] == 0
    assert len(catalog.accommodations) == 0  # 상세 조회 실패분은 결과에 넣지 않는다


def test_process_city_stops_after_consecutive_detail_failures(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(fac, "MAX_RETRIES_ON_API_ERROR", 1)
    monkeypatch.setattr(fac, "RETRY_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(fac, "MAX_CONSECUTIVE_DETAIL_FAILURES", 3)
    items = [_gyeongju_raw_item(str(i), f"경주숙소{i}", offset=i * 0.01) for i in range(5)]
    client = FakeClientWithDetails(area_based_list2_result=(items, "ok"), details_by_content_id={})
    catalog, stats = process_city(client, "gyeongju")

    assert stats["detail_failed"] == 3
    assert stats["detail_rate_limited"] is True
    assert len(catalog.accommodations) == 0
    # 3건 연속 실패 후 멈췄으니 나머지 2곳은 아예 조회하지 않는다.
    assert client.detail_calls == ["0", "1", "2"]


# --- --apply-catalog --from-report(Gonny 공통 규칙 V4 요구사항 3) ----------


def test_load_catalog_from_report_missing_file_returns_guidance(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    catalog, errors = load_catalog_from_report("gyeongju")
    assert catalog is None
    assert any("먼저 --city gyeongju로 수집" in error for error in errors)


def test_load_catalog_from_report_rejects_schema_violation(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    report_path = fac.city_catalog_output_path("gyeongju")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text('{"city": "gyeongju"}', encoding="utf-8")  # accommodations 필드가 없다

    catalog, errors = load_catalog_from_report("gyeongju")
    assert catalog is None
    assert any("스키마 검증 실패" in error for error in errors)


def test_load_catalog_from_report_rejects_city_mismatch(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    report_path = fac.city_catalog_output_path("gyeongju")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(_sample_catalog("busan").model_dump()), encoding="utf-8")

    catalog, errors = load_catalog_from_report("gyeongju")
    assert catalog is None
    assert any("city 값이 일치하지 않습니다" in error for error in errors)


def test_load_catalog_from_report_rejects_duplicate_content_id(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    duplicated = CityAccommodationCatalog(
        city="gyeongju",
        accommodations=[
            AccommodationData(
                id="1", name="a", city="gyeongju", area="downtown", latitude=1, longitude=1,
                content_id="100", accommodation_type="호텔",
            ),
            AccommodationData(
                id="2", name="b", city="gyeongju", area="downtown", latitude=1, longitude=1,
                content_id="100", accommodation_type="호텔",
            ),
        ],
    )
    report_path = fac.city_catalog_output_path("gyeongju")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(duplicated.model_dump()), encoding="utf-8")

    catalog, errors = load_catalog_from_report("gyeongju")
    assert catalog is None
    assert any("content_id 중복" in error for error in errors)


def test_load_catalog_from_report_rejects_missing_coordinates(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    no_coords = CityAccommodationCatalog(
        city="gyeongju",
        accommodations=[
            AccommodationData(
                id="1", name="a", city="gyeongju", area="downtown",
                content_id="100", accommodation_type="호텔",
            ),
        ],
    )
    report_path = fac.city_catalog_output_path("gyeongju")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(no_coords.model_dump()), encoding="utf-8")

    catalog, errors = load_catalog_from_report("gyeongju")
    assert catalog is None
    assert any("좌표 없는 숙소" in error for error in errors)


def test_load_catalog_from_report_succeeds_for_valid_report(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    report_path = fac.city_catalog_output_path("gyeongju")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(_sample_catalog("gyeongju").model_dump()), encoding="utf-8")

    catalog, errors = load_catalog_from_report("gyeongju")
    assert errors == []
    assert catalog.city == "gyeongju"


def test_parse_args_accepts_from_report() -> None:
    args = parse_args(["--city", "gyeongju", "--apply-catalog", "--from-report"])
    assert args.from_report is True


def test_main_from_report_without_apply_catalog_prints_guidance_and_does_nothing(monkeypatch, capsys) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(
        fac, "parse_args",
        lambda argv=None: fac.argparse.Namespace(
            city="gyeongju", apply_catalog=False, replace_existing=False, from_report=True,
        ),
    )
    fac.main()
    captured = capsys.readouterr()
    assert "--from-report" in captured.out


def test_main_from_report_applies_without_any_network_or_api_key_lookup(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    new_catalog_path = tmp_path / "gyeongju.json"
    monkeypatch.setattr(fac, "catalog_path", lambda city: new_catalog_path)
    report_path = fac.city_catalog_output_path("gyeongju")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(_sample_catalog("gyeongju").model_dump()), encoding="utf-8")

    def _fail_if_called():
        raise AssertionError("--from-report는 TourAPI 키를 조회하면 안 된다")

    monkeypatch.setattr(fac, "load_tour_api_key_from_env_file", _fail_if_called)
    monkeypatch.setattr(
        fac, "parse_args",
        lambda argv=None: fac.argparse.Namespace(
            city="gyeongju", apply_catalog=True, replace_existing=False, from_report=True, from_raw=False,
        ),
    )

    fac.main()

    assert json.loads(new_catalog_path.read_text(encoding="utf-8"))["accommodations"][0]["id"] == "1"


# --- --from-raw(전주 J1 요구사항 3) ------------------------------------------


def test_main_from_raw_requires_city(monkeypatch, capsys) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(
        fac, "parse_args",
        lambda argv=None: fac.argparse.Namespace(
            city=None, apply_catalog=False, replace_existing=False, from_report=False, from_raw=True,
        ),
    )
    fac.main()
    captured = capsys.readouterr()
    assert "--from-raw" in captured.out


def test_main_from_raw_writes_report_without_network(tmp_path, monkeypatch) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")

    def _fail_if_called():
        raise AssertionError("--from-raw는 TourAPI 키를 조회하면 안 된다")

    monkeypatch.setattr(fac, "load_tour_api_key_from_env_file", _fail_if_called)
    monkeypatch.setattr(
        fac, "select_from_raw",
        lambda city: (_sample_catalog(city), {
            "raw_candidate_count": 2, "area_matched": 1, "area_unresolved": 1,
            "selected_before_detail_check": 1, "detail_missing": 0, "selected": 1, "from_raw": True,
        }),
    )
    monkeypatch.setattr(
        fac, "parse_args",
        lambda argv=None: fac.argparse.Namespace(
            city="jeonju", apply_catalog=False, replace_existing=False, from_report=False, from_raw=True,
        ),
    )

    fac.main()

    report_path = fac.city_catalog_output_path("jeonju")
    assert json.loads(report_path.read_text(encoding="utf-8"))["accommodations"][0]["id"] == "1"


def test_main_from_raw_reports_error_and_writes_nothing_when_raw_file_missing(tmp_path, monkeypatch, capsys) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(fac, "select_from_raw", lambda city: (None, {"error": "먼저 수집하세요"}))
    monkeypatch.setattr(
        fac, "parse_args",
        lambda argv=None: fac.argparse.Namespace(
            city="jeonju", apply_catalog=False, replace_existing=False, from_report=False, from_raw=True,
        ),
    )

    fac.main()

    captured = capsys.readouterr()
    assert "먼저 수집하세요" in captured.out
    assert not fac.city_catalog_output_path("jeonju").exists()


def test_main_skips_save_city_catalog_for_no_area_resolution_city(tmp_path, monkeypatch, capsys) -> None:
    import fetch_accommodation_catalog as fac

    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(fac, "load_tour_api_key_from_env_file", lambda: "fake-key")
    monkeypatch.setattr(fac, "process_city", lambda client, city: (_sample_catalog(city), {
        "fetched": 5, "type_classified": 3, "signgu_mismatch_removed": 1, "duplicates_removed": 0,
        "raw_candidate_count": 2, "raw_path": str(fac.raw_candidates_path(city)),
        "detail_cached": 0, "detail_fetched_new": 2, "detail_failed": 0, "detail_rate_limited": False,
        "no_area_resolution": True,
    }))
    monkeypatch.setattr(
        fac, "parse_args",
        lambda argv=None: fac.argparse.Namespace(
            city="jeonju", apply_catalog=False, replace_existing=False, from_report=False, from_raw=False,
        ),
    )

    fac.main()

    captured = capsys.readouterr()
    assert "--from-raw" in captured.out
    # 선정을 안 했으니 accommodation_candidates.json을 쓰면 안 된다.
    assert not fac.city_catalog_output_path("jeonju").exists()
