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
    activity_area_count,
    apply_catalog,
    catalog_path,
    city_catalog_output_path,
    fetch_candidates_with_retry,
    find_duplicate_candidate,
    match_area_by_coordinate,
    parse_args,
    partition_duplicate_candidates,
    resolve_area,
    select_diverse_candidates,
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


# --- 구역 간 라운드로빈 선정 + 상한 -------------------------------------------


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


def test_select_diverse_candidates_cap_is_min_of_absolute_and_area_count_times_six() -> None:
    items = [candidate(contentid=str(i), title=f"호텔{i}", _area="downtown") for i in range(100)]
    # area_count=1이면 상한은 min(40, 1*6)=6.
    selected = select_diverse_candidates(items, area_count=1)
    assert len(selected) == 6


def test_select_diverse_candidates_cap_never_exceeds_absolute_cap_of_40() -> None:
    items = [
        candidate(contentid=f"a{i}", title=f"호텔a{i}", _area=f"area{i % 20}")
        for i in range(200)
    ]
    # area_count=20이면 20*6=120이지만 절대 상한 40을 넘지 않는다.
    selected = select_diverse_candidates(items, area_count=20)
    assert len(selected) == 40


def test_select_diverse_candidates_defaults_area_count_to_areas_present_in_candidates() -> None:
    items = [candidate(contentid=str(i), title=f"호텔{i}", _area="downtown") for i in range(20)]
    selected = select_diverse_candidates(items)  # area_count 생략 -> 후보 안의 구역 수(1) 사용
    assert len(selected) == 6


def test_select_diverse_candidates_returns_empty_for_no_candidates() -> None:
    assert select_diverse_candidates([], area_count=5) == []


def test_activity_area_count_counts_distinct_areas_among_main_places(monkeypatch) -> None:
    import collect_restaurant_candidates as crc

    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [
            {"id": "1", "area": "downtown"},
            {"id": "2", "area": "downtown"},
            {"id": "3", "area": "bomun"},
        ],
    )
    assert activity_area_count("gyeongju") == 2


# --- --city 없이 실행해도 기존 숙소 파일을 건드리지 않는다 ------------------


def test_main_without_city_never_touches_real_accommodation_files(monkeypatch, tmp_path) -> None:
    import fetch_accommodation_catalog as fac

    report_dir = tmp_path / "reports"
    monkeypatch.setattr(fac, "LOCAL_ONLY_REPORTS_DIR", report_dir)
    monkeypatch.setattr(fac, "load_tour_api_key_from_env_file", lambda: "fake-key")
    monkeypatch.setattr(fac, "process_city", lambda client, city: (_sample_catalog(city), {
        "fetched": 1, "area_matched": 1, "duplicates_removed": 0, "selected": 1,
    }))
    monkeypatch.setattr(fac, "parse_args", lambda argv=None: fac.argparse.Namespace(city=None, apply_catalog=False, replace_existing=False))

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
