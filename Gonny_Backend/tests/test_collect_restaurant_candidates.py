from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import collect_restaurant_candidates as crc  # noqa: E402
import collect_restaurant_candidates_busan as crcb  # noqa: E402

CITY = "gyeongju"


class FakeTourApiClient:
    def __init__(self, pages=None, detail_intro_by_id=None):
        self._pages = list(pages or [])
        self._detail_intro_by_id = detail_intro_by_id or {}
        self.detail_intro_calls: list[tuple] = []

    def fetch_area_based_list2(self, content_type_id, area_code, page_no, num_rows, *, ldong_regn_cd=None, ldong_signgu_cd=None):
        if not self._pages:
            return [], 0, "ok"
        return self._pages.pop(0)

    def fetch_detail_intro2(self, content_id, content_type_id):
        self.detail_intro_calls.append((content_id, content_type_id))
        return self._detail_intro_by_id.get(content_id, (None, "ok"))


def no_sleep(monkeypatch) -> None:
    monkeypatch.setattr(crcb.time, "sleep", lambda seconds: None)
    import collect_place_candidates as cpc

    monkeypatch.setattr(cpc.time, "sleep", lambda seconds: None)


def main_place(**overrides) -> dict:
    data = {
        "id": "existing-1",
        "name": "기존 메인",
        "area": "downtown",
        "latitude": 35.8335,
        "longitude": 129.2187,
        "activity_type": ["역사"],
        "mvp_tier": "standard",
    }
    data.update(overrides)
    return data


def existing_restaurant(**overrides) -> dict:
    data = {
        "id": "gyeongju-restaurant-1",
        "name": "기존 식당",
        "area": "downtown",
        "latitude": 35.8335,
        "longitude": 129.2187,
        "activity_type": ["미식"],
        "content_id": "999",
    }
    data.update(overrides)
    return data


def new_candidate(**overrides) -> dict:
    data = {
        "contentid": "400001",
        "contenttypeid": "39",
        "title": "새 식당",
        "addr1": "경상북도 경주시 어딘가",
        "latitude": 35.8335,
        "longitude": 129.2187,
        "lcls_systm1": "FD",
        "lcls_systm2": "FD01",
        "lcls_systm3": "FD010100",
    }
    data.update(overrides)
    return data


# --- area_slugs / compute_area_targets(부족분) -------------------------------


def test_area_slugs_uses_city_config_overrides_for_gyeongju() -> None:
    slugs = crc.area_slugs(CITY)
    assert set(slugs) == {"downtown", "bomun", "bulguksa", "donghae", "north", "west"}


def test_compute_area_targets_shortfall_subtracts_existing_restaurant_count() -> None:
    main_places = [main_place(id=f"m{i}", area="downtown") for i in range(10)]
    # target = round(0.8*10) = 8, 기존 식당 3곳 -> 부족분 5.
    existing_restaurants = [existing_restaurant(id=f"r{i}", area="downtown") for i in range(3)]
    targets = crc.compute_area_targets(CITY, main_places, existing_restaurants)
    assert targets["downtown"]["activity_place_count"] == 10
    assert targets["downtown"]["existing_restaurant_count"] == 3
    assert targets["downtown"]["target_count"] == 8
    assert targets["downtown"]["shortfall"] == 5


def test_compute_area_targets_shortfall_floors_at_zero_when_already_enough() -> None:
    main_places = [main_place(id=f"m{i}", area="downtown") for i in range(10)]
    existing_restaurants = [existing_restaurant(id=f"r{i}", area="downtown") for i in range(20)]
    targets = crc.compute_area_targets(CITY, main_places, existing_restaurants)
    assert targets["downtown"]["target_count"] == 8
    assert targets["downtown"]["shortfall"] == 0


def test_compute_area_targets_matches_gyeongju_original_formula_when_no_existing_restaurants() -> None:
    """경주가 식당 0곳이던 원래 실행과 동일하게, 기존 식당이 없으면
    부족분=목표(공통화 이전과 결과가 같다)."""
    main_places = [main_place(id=f"m{i}", area="downtown") for i in range(10)]
    targets = crc.compute_area_targets(CITY, main_places, [])
    assert targets["downtown"]["target_count"] == 8
    assert targets["downtown"]["shortfall"] == 8
    assert targets["bomun"]["target_count"] == 4  # 하한(MIN_AREA_TARGET)
    assert targets["bomun"]["shortfall"] == 4


# --- nearest_area_slug / assign_candidates_to_areas --------------------------


def test_nearest_area_slug_picks_closest_center() -> None:
    assert crc.nearest_area_slug(CITY, 35.8335, 129.2187) == "downtown"
    assert crc.nearest_area_slug(CITY, 35.7938, 129.3411) == "bulguksa"


def test_assign_candidates_to_areas_preserves_order_within_area() -> None:
    candidates = [
        new_candidate(contentid="1", latitude=35.8335, longitude=129.2187),  # downtown
        new_candidate(contentid="2", latitude=35.7938, longitude=129.3411),  # bulguksa
        new_candidate(contentid="3", latitude=35.8335, longitude=129.2187),  # downtown
    ]
    by_area = crc.assign_candidates_to_areas(CITY, candidates)
    assert [c["contentid"] for c in by_area["downtown"]] == ["1", "3"]
    assert [c["contentid"] for c in by_area["bulguksa"]] == ["2"]
    assert by_area["bomun"] == []


# --- apply_cafe_classification_filter ----------------------------------------


def test_apply_cafe_classification_filter_excludes_fd05_only() -> None:
    fd05 = new_candidate(contentid="1", lcls_systm2="FD05")
    fd01 = new_candidate(contentid="2", lcls_systm2="FD01")
    survivors, excluded = crc.apply_cafe_classification_filter([fd05, fd01])
    assert [c["contentid"] for c in survivors] == ["2"]
    assert [c["contentid"] for c in excluded] == ["1"]


# --- partition_within_batch_duplicates(신규) ----------------------------------


def test_partition_within_batch_duplicates_keeps_first_occurrence() -> None:
    first = new_candidate(contentid="1", title="경주 맛집", latitude=35.8335, longitude=129.2187)
    duplicate = new_candidate(contentid="2", title="경주 맛집 ", latitude=35.8336, longitude=129.2188)  # 30m 이내, 이름 거의 동일
    distinct = new_candidate(contentid="3", title="완전히 다른 가게", latitude=36.0, longitude=129.5)

    kept, excluded = crc.partition_within_batch_duplicates([first, duplicate, distinct])

    assert [c["contentid"] for c in kept] == ["1", "3"]
    assert [c["contentid"] for c in excluded] == ["2"]
    assert excluded[0]["exclude_reason"] == "within_batch_duplicate"


def test_partition_within_batch_duplicates_keeps_distant_or_dissimilar_candidates() -> None:
    a = new_candidate(contentid="1", title="가게 A", latitude=35.8335, longitude=129.2187)
    far = new_candidate(contentid="2", title="가게 A", latitude=36.0, longitude=129.5)  # 이름은 같지만 멀리 떨어짐
    different_name = new_candidate(contentid="3", title="완전 다른 이름", latitude=35.8335, longitude=129.2187)  # 가깝지만 이름 다름

    kept, excluded = crc.partition_within_batch_duplicates([a, far, different_name])

    assert [c["contentid"] for c in kept] == ["1", "2", "3"]
    assert excluded == []


# --- select_candidates_for_area (coverage round-robin + popularity fill) -----


def test_select_candidates_for_area_prioritizes_coverage_round_robin() -> None:
    mains = [
        main_place(id="main-a", latitude=35.8335, longitude=129.2187),
        main_place(id="main-b", latitude=35.8340, longitude=129.2190),
    ]
    candidates = [
        new_candidate(contentid="near-a-1", latitude=35.8335, longitude=129.2187),
        new_candidate(contentid="near-a-2", latitude=35.8336, longitude=129.2188),
        new_candidate(contentid="near-b-1", latitude=35.8340, longitude=129.2190),
    ]
    client = FakeTourApiClient(detail_intro_by_id={
        "near-a-1": ({"firstmenu": "국밥"}, "ok"),
        "near-a-2": ({"firstmenu": "국수"}, "ok"),
        "near-b-1": ({"firstmenu": "비빔밥"}, "ok"),
    })
    selected = crc.select_candidates_for_area("downtown", candidates, mains, 3, client, [0], {}, {})
    assert len(selected) == 3
    assert {c["contentid"] for c in selected} == {"near-a-1", "near-a-2", "near-b-1"}


def test_select_candidates_for_area_skips_no_firstmenu_candidates() -> None:
    mains = [main_place(id="main-a", latitude=35.8335, longitude=129.2187)]
    candidates = [
        new_candidate(contentid="no-menu", latitude=35.8335, longitude=129.2187),
        new_candidate(contentid="has-menu", latitude=35.8336, longitude=129.2188),
    ]
    client = FakeTourApiClient(detail_intro_by_id={
        "no-menu": (None, "ok"),
        "has-menu": ({"firstmenu": "국밥"}, "ok"),
    })
    no_firstmenu_log: dict = {}
    selected = crc.select_candidates_for_area("downtown", candidates, mains, 5, client, [0], {}, no_firstmenu_log)
    assert [c["contentid"] for c in selected] == ["has-menu"]
    assert "no-menu" in no_firstmenu_log


def test_select_candidates_for_area_fills_remainder_by_popularity_order() -> None:
    candidates = [
        new_candidate(contentid="far-1", latitude=36.0, longitude=129.5),
        new_candidate(contentid="far-2", latitude=36.0, longitude=129.5),
    ]
    client = FakeTourApiClient(detail_intro_by_id={
        "far-1": ({"firstmenu": "메뉴1"}, "ok"),
        "far-2": ({"firstmenu": "메뉴2"}, "ok"),
    })
    selected = crc.select_candidates_for_area("downtown", candidates, [], 2, client, [0], {}, {})
    assert [c["contentid"] for c in selected] == ["far-1", "far-2"]
    assert all(c["evidence_source"] == "popularity_order_fill" for c in selected)


# --- collect_restaurant_candidates (오케스트레이션) ----------------------------


def _raw_item(content_id: str, title: str = "새 식당") -> dict:
    return {
        "contentid": content_id,
        "title": title,
        "addr1": "경상북도 경주시",
        "addr2": "",
        "mapx": "129.2187",
        "mapy": "35.8335",
        "lDongSignguCd": "130",
        "lclsSystm1": "FD",
        "lclsSystm2": "FD01",
        "lclsSystm3": "FD010100",
    }


def test_collect_restaurant_candidates_list_only_skips_selection_and_detail_calls(monkeypatch) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(crc, "load_main_places", lambda city: [main_place(id="main-1", area="downtown")])

    client = FakeTourApiClient(pages=[([], 0, "ok")])
    result = crc.collect_restaurant_candidates(client, CITY, list_only=True)

    assert result["mode"] == "list-only"
    assert result["area_targets"]["downtown"]["activity_place_count"] == 1
    assert client.detail_intro_calls == []


def test_collect_restaurant_candidates_list_only_still_returns_raw_candidates_for_saving(monkeypatch) -> None:
    # 전주 J1 요구사항 4 - list-only로 낮아져도(엔진 미실행 도시의 1회차
    # 수집) 원자료는 "_candidates" 키로 돌려줘야 collect_city.py/main()이
    # 기본 경로에 저장할 수 있다.
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(crc, "load_main_places", lambda city: [main_place(id="main-1", area="downtown")])

    raw_items = [_raw_item("500001")]
    client = FakeTourApiClient(pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")])
    result = crc.collect_restaurant_candidates(client, CITY, list_only=True)

    assert [item["contentid"] for item in result["_candidates"]] == ["500001"]


def test_collect_restaurant_candidates_forces_list_only_when_no_area_center_can_be_computed(monkeypatch) -> None:
    # 실제로 발생한 버그 - 전주가 area_center_overrides도 없고 기존
    # 메인 장소(destinations/jeonju.json의 14곳, 전주 J1 당시)에 좌표도
    # 없었을 때 compute_area_centers_for_city가 구역 중심을 하나도 못
    # 냈다. 이 상태로 list_only=False가 들어오면(collect_city.py가 기존
    # 레거시 장소를 "엔진이 돌았다"로 잘못 판단해 list_only를 강제하지
    # 않을 때) assign_candidates_to_areas -> nearest_area_slug가 min()을
    # 빈 시퀀스에 호출해 ValueError로 죽었다 - 호출자의 list_only 값과
    # 무관하게 구역 중심을 계산할 수 없으면 list-only로 강제 전환해야
    # 한다. 전주는 J2(2026.12.21)에서 area_center_overrides가 생겨 더
    # 이상 이 상황의 예시가 아니다 - compute_area_centers_for_city 자체를
    # 직접 빈 결과로 바꿔(override가 없는 서울로) 같은 상황을 재현한다.
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [main_place(id="legacy-1", area="downtown", latitude=None, longitude=None)],
    )
    assert not crc.get_city_config("seoul").area_center_overrides
    monkeypatch.setattr(crc, "compute_area_centers_for_city", lambda city: {})

    seoul_item = _raw_item("500001")
    seoul_item.update({"addr1": "서울특별시 강남구", "mapx": "127.03", "mapy": "37.50", "lDongSignguCd": "11680"})
    raw_items = [seoul_item]
    client = FakeTourApiClient(pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")])

    result = crc.collect_restaurant_candidates(client, "seoul", list_only=False)

    assert result["mode"] == "list-only"
    assert result["no_area_resolution"] is True
    assert [item["contentid"] for item in result["_candidates"]] == ["500001"]


def test_build_markdown_report_omits_underscore_prefixed_keys_from_list_only_summary(monkeypatch) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(crc, "load_main_places", lambda city: [main_place(id="main-1", area="downtown")])

    raw_items = [_raw_item("500001", title="사람이 읽는 보고서엔 안 보여야 할 이름")]
    client = FakeTourApiClient(pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")])
    result = crc.collect_restaurant_candidates(client, CITY, list_only=True)

    markdown = crc.build_markdown_report(result)
    assert "사람이 읽는 보고서엔 안 보여야 할 이름" not in markdown


def test_collect_restaurant_candidates_full_mode_respects_shortfall(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    cache_path = tmp_path / "cache.json"
    # 기존 식당은 새 후보와 멀리 떨어뜨려(300m 밖) 좌표 중복 판정에 걸리지
    # 않게 한다 - 이 테스트가 보려는 건 부족분 계산이지 중복 제외가 아니다.
    monkeypatch.setattr(
        crc, "load_existing_restaurants",
        lambda city: [
            existing_restaurant(id=f"r{i}", area="downtown", latitude=35.90, longitude=129.30)
            for i in range(3)
        ],
    )
    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    raw_items = [_raw_item("500001")]
    client = FakeTourApiClient(
        pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")],
        detail_intro_by_id={"500001": ({"firstmenu": "한정식"}, "ok")},
    )

    result = crc.collect_restaurant_candidates(client, CITY, list_only=False, detail_cache_path=cache_path)

    assert result["mode"] == "full"
    assert result["summary"]["selected_candidate_count"] == 1
    assert result["selection_records"][0]["content_id"] == "500001"
    assert result["partial_due_to_quota"] is False
    assert cache_path.exists()


def test_collect_restaurant_candidates_excludes_fd05_before_selection(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    raw_item = _raw_item("500010", title="이름에 카페 키워드가 없는 카페")
    raw_item["lclsSystm2"] = "FD05"
    client = FakeTourApiClient(pages=[([raw_item], 1, "ok"), ([raw_item], 1, "ok")])

    result = crc.collect_restaurant_candidates(client, CITY, list_only=False, detail_cache_path=tmp_path / "cache.json")

    assert result["summary"]["quality_filter_counts"]["cafe_classification"] == 1
    assert result["summary"]["selected_candidate_count"] == 0
    assert client.detail_intro_calls == []


def test_collect_restaurant_candidates_excludes_chain_name_before_selection(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    raw_item = _raw_item("500002", title="스타벅스 경주점")
    client = FakeTourApiClient(pages=[([raw_item], 1, "ok"), ([raw_item], 1, "ok")])

    result = crc.collect_restaurant_candidates(client, CITY, list_only=False, detail_cache_path=tmp_path / "cache.json")

    assert result["summary"]["quality_filter_counts"]["chain_franchise"] == 1
    assert result["summary"]["selected_candidate_count"] == 0


def test_collect_restaurant_candidates_excludes_within_batch_duplicates(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    raw_items = [
        _raw_item("1", title="경주 맛집"),
        {**_raw_item("2", title="경주 맛집 "), "mapx": "129.21871", "mapy": "35.83351"},
    ]
    client = FakeTourApiClient(
        pages=[(raw_items, 2, "ok"), (raw_items, 2, "ok")],
        detail_intro_by_id={"1": ({"firstmenu": "국밥"}, "ok"), "2": ({"firstmenu": "국밥"}, "ok")},
    )

    result = crc.collect_restaurant_candidates(client, CITY, list_only=False, detail_cache_path=tmp_path / "cache.json")

    assert result["summary"]["quality_filter_counts"]["within_batch_duplicate"] == 1
    assert result["summary"]["selected_candidate_count"] == 1
    assert result["selection_records"][0]["content_id"] == "1"


def test_collect_restaurant_candidates_never_touches_the_real_catalog_file(monkeypatch) -> None:
    no_sleep(monkeypatch)
    gyeongju_path = PROJECT_ROOT / "app" / "data" / "destinations" / "gyeongju.json"
    original_mtime = gyeongju_path.stat().st_mtime
    original_text = gyeongju_path.read_text(encoding="utf-8")

    client = FakeTourApiClient(pages=[([], 0, "ok")])
    crc.collect_restaurant_candidates(client, CITY, list_only=True)

    assert gyeongju_path.stat().st_mtime == original_mtime
    assert gyeongju_path.read_text(encoding="utf-8") == original_text
    json.loads(original_text)


# --- --from-raw: 네트워크 없이 다시 선정 ---------------------------------------


def test_collect_restaurant_candidates_from_raw_reselects_without_network_candidate_fetch(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crc, "load_existing_restaurants", lambda city: [])
    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    cache_path = tmp_path / "cache.json"
    cache_path.write_text(json.dumps({"500001": {"detail_intro": {"firstmenu": "한정식"}}}), encoding="utf-8")

    from_raw_candidates = [new_candidate(contentid="500001")]
    # client가 None이어도(네트워크 불가) 캐시 적중만으로 선정이 끝나야 한다.
    result = crc.collect_restaurant_candidates(
        None, CITY, list_only=False, from_raw_candidates=from_raw_candidates, detail_cache_path=cache_path,
    )

    assert result["summary"]["selected_candidate_count"] == 1
    assert result["selection_records"][0]["content_id"] == "500001"
    assert result["selection_records"][0]["firstmenu"] == "한정식"


def test_load_raw_candidates_reads_candidates_key(tmp_path) -> None:
    path = tmp_path / "raw.json"
    path.write_text(json.dumps({"city": CITY, "candidates": [new_candidate(contentid="1")]}), encoding="utf-8")
    candidates = crc.load_raw_candidates(path)
    assert candidates[0]["contentid"] == "1"


def test_load_raw_candidates_requires_candidates_key(tmp_path) -> None:
    path = tmp_path / "raw.json"
    path.write_text(json.dumps({"city": CITY}), encoding="utf-8")
    try:
        crc.load_raw_candidates(path)
        assert False, "candidates 키가 없으면 SystemExit이어야 한다"
    except SystemExit:
        pass


# --- --ignore-existing-restaurants (재현/테스트 전용) -------------------------


def test_ignore_existing_restaurants_treats_area_as_having_zero_existing(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(
        crc, "load_existing_restaurants",
        lambda city: [existing_restaurant(id=f"r{i}", area="downtown") for i in range(3)],
    )
    monkeypatch.setattr(
        crc, "load_main_places",
        lambda city: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    client = FakeTourApiClient(pages=[([], 0, "ok"), ([], 0, "ok")])

    result = crc.collect_restaurant_candidates(
        client, CITY, list_only=True, ignore_existing_restaurants=True,
    )

    # 기존 식당 3곳을 무시했으므로 부족분 = 목표(4)와 같아야 한다.
    assert result["area_targets"]["downtown"]["existing_restaurant_count"] == 0
    assert result["area_targets"]["downtown"]["shortfall"] == 4


def test_ignore_existing_restaurants_defaults_to_false(monkeypatch) -> None:
    no_sleep(monkeypatch)
    calls = []
    monkeypatch.setattr(
        crc, "load_existing_restaurants",
        lambda city: calls.append(city) or [existing_restaurant(id="r0", area="downtown")],
    )
    monkeypatch.setattr(crc, "load_main_places", lambda city: [main_place(id="main-1", area="downtown")])
    client = FakeTourApiClient(pages=[([], 0, "ok"), ([], 0, "ok")])

    result = crc.collect_restaurant_candidates(client, CITY, list_only=True)

    assert calls == [CITY]
    assert result["area_targets"]["downtown"]["existing_restaurant_count"] == 1


# --- parse_args / build_markdown_report --------------------------------------


def test_help_flag_does_not_raise(capsys) -> None:
    try:
        crc.parse_args(["--help"])
        assert False, "argparse --help는 SystemExit을 던진다"
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert "--from-raw" in captured.out
    assert "--city" in captured.out
    assert "--ignore-existing-restaurants" in captured.out


def test_parse_args_requires_city() -> None:
    try:
        crc.parse_args([])
        assert False, "--city 없이는 에러여야 한다"
    except SystemExit as exc:
        assert exc.code != 0


def test_build_markdown_report_renders_without_crashing_for_both_modes() -> None:
    list_only_result = {
        "city": CITY,
        "mode": "list-only",
        "generated": "2026-12-17",
        "area_targets": {"downtown": {"activity_place_count": 10, "existing_restaurant_count": 2, "target_count": 8, "shortfall": 6}},
        "quality_candidate_count": 1,
    }
    assert "list-only" in crc.build_markdown_report(list_only_result)

    full_result = {
        "city": CITY,
        "mode": "full",
        "generated": "2026-12-17",
        "area_targets": {"downtown": {"activity_place_count": 10, "existing_restaurant_count": 2, "target_count": 8, "shortfall": 6}},
        "candidates": [{"contentid": "1"}],
        "selected_by_area": {"downtown": 1},
        "selection_records": [
            {"name": "새 식당", "area": "downtown", "firstmenu": "한정식", "nearest_main_place": "기존 메인", "distance_km_to_nearest_main": 0.5},
        ],
        "summary": {"no_firstmenu_excluded_count": 0, "selected_candidate_count": 1, "selected_by_area": {"downtown": 1}},
        "partial_due_to_quota": False,
    }
    assert "full" in crc.build_markdown_report(full_result)
