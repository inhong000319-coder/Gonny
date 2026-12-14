from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_accommodation_catalog import (  # noqa: E402
    ACCOMMODATIONS_DIR,
    EXISTING_CATALOG_CITIES,
    LOCAL_ONLY_REPORTS_DIR,
    city_catalog_output_path,
    fetch_candidates_with_retry,
    match_area_by_coordinate,
    parse_args,
    resolve_area,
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

    def fetch_lodging_candidates(self, city: str, num_rows: int = 50):
        self.lodging_candidates_calls.append((city, num_rows))
        return self._lodging_candidates_result

    def fetch_area_based_list2(self, content_type_id, area_code, page_no, num_rows=100, *, ldong_regn_cd=None, ldong_signgu_cd=None):
        self.area_based_list2_calls.append(
            (content_type_id, area_code, page_no, num_rows, ldong_regn_cd, ldong_signgu_cd)
        )
        return self._area_based_list2_items, None, self._area_based_list2_status


# --- 수집: 도시 설정에 ldong_signgu_cd가 있으면 그 코드로, 없으면 기존 방식 --


def test_existing_cities_still_use_area_code_lodging_candidates() -> None:
    for city in ("seoul", "busan", "jeju"):
        city_config = CITY_CONFIGS.get(city)
        client = FakeClientNoNetwork(lodging_candidates_result=[{"title": "x"}])
        items = fetch_candidates_with_retry(client, city, city_config)
        assert items == [{"title": "x"}]
        assert client.lodging_candidates_calls == [(city, 50)]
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


# --- 출력 경로 -----------------------------------------------------------------


def test_existing_cities_write_to_accommodations_dir() -> None:
    for city in EXISTING_CATALOG_CITIES:
        assert city_catalog_output_path(city) == ACCOMMODATIONS_DIR / f"{city}.json"


def test_gyeongju_writes_to_local_only_reports_not_accommodations_dir() -> None:
    path = city_catalog_output_path("gyeongju")
    assert path == LOCAL_ONLY_REPORTS_DIR / "accommodation_candidates_gyeongju.json"
    assert "accommodations" not in path.parts


# --- --city 인자 ---------------------------------------------------------------


def test_parse_args_accepts_gyeongju() -> None:
    args = parse_args(["--city", "gyeongju"])
    assert args.city == "gyeongju"


def test_parse_args_defaults_to_none() -> None:
    args = parse_args([])
    assert args.city is None


def test_match_area_by_coordinate_picks_the_closest_center_not_just_any() -> None:
    city_config = CITY_CONFIGS["gyeongju"]
    downtown_center = next(o for o in city_config.area_center_overrides if o.slug == "downtown")
    area = match_area_by_coordinate(city_config, downtown_center.latitude, downtown_center.longitude)
    assert area == "downtown"
