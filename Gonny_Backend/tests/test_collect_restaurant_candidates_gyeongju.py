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

import collect_restaurant_candidates_gyeongju as crcg  # noqa: E402
import collect_restaurant_candidates_busan as crcb  # noqa: E402


# --- fake TourApiClient (no network, mirrors busan/jeju tests' fake) -------


class FakeTourApiClient:
    def __init__(self, pages=None, detail_intro_by_id=None):
        self._pages = list(pages or [])
        self._detail_intro_by_id = detail_intro_by_id or {}
        self.area_based_list_calls: list[tuple] = []
        self.detail_intro_calls: list[tuple] = []

    def fetch_area_based_list2(self, content_type_id, area_code, page_no, num_rows, *, ldong_regn_cd=None, ldong_signgu_cd=None):
        self.area_based_list_calls.append((content_type_id, area_code, page_no, num_rows, ldong_regn_cd, ldong_signgu_cd))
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


# --- area_slugs / load_main_places / load_gyeongju_existing_restaurants ---


def test_area_slugs_returns_six_gyeongju_areas() -> None:
    slugs = crcg.area_slugs()
    assert set(slugs) == {"downtown", "bomun", "bulguksa", "donghae", "north", "west"}
    assert len(slugs) == 6


def test_load_main_places_excludes_alternates_and_restaurants(monkeypatch) -> None:
    monkeypatch.setattr(
        crcg,
        "load_existing_places",
        lambda city: [
            main_place(id="main-1", mvp_tier="standard"),
            main_place(id="alt-1", mvp_tier="alternate"),
            main_place(id="restaurant-1", activity_type=["미식"]),
        ],
    )
    result = crcg.load_main_places()
    assert [p["id"] for p in result] == ["main-1"]


def test_load_gyeongju_existing_restaurants_filters_by_activity_type(monkeypatch) -> None:
    monkeypatch.setattr(
        crcg,
        "load_existing_places",
        lambda city: [
            main_place(id="main-1"),
            main_place(id="restaurant-1", activity_type=["미식"]),
        ],
    )
    result = crcg.load_gyeongju_existing_restaurants()
    assert [p["id"] for p in result] == ["restaurant-1"]


# --- apply_cafe_classification_filter (경주 K5a, 2026.12.13 요구사항 1) ---


def test_apply_cafe_classification_filter_excludes_fd05_only() -> None:
    fd05 = new_candidate(contentid="1", lcls_systm2="FD05")
    fd01 = new_candidate(contentid="2", lcls_systm2="FD01")
    no_code = new_candidate(contentid="3", lcls_systm2=None)

    survivors, excluded = crcg.apply_cafe_classification_filter([fd05, fd01, no_code])

    assert [c["contentid"] for c in survivors] == ["2", "3"]
    assert [c["contentid"] for c in excluded] == ["1"]


def test_apply_cafe_classification_filter_uses_busan_constant() -> None:
    assert crcg.CAFE_LCLS_SYSTM2 == "FD05"


# --- nearest_area_slug / compute_area_targets / assign_candidates_to_areas


def test_nearest_area_slug_picks_closest_center() -> None:
    assert crcg.nearest_area_slug(35.8335, 129.2187) == "downtown"
    assert crcg.nearest_area_slug(35.7938, 129.3411) == "bulguksa"


def test_compute_area_targets_uses_formula_with_minimum_floor() -> None:
    main_places = [main_place(id=f"m{i}", area="downtown") for i in range(10)]
    targets = crcg.compute_area_targets(main_places)
    assert targets["downtown"]["activity_place_count"] == 10
    assert targets["downtown"]["target_count"] == 8  # round(0.8 * 10)
    assert targets["bomun"]["activity_place_count"] == 0
    assert targets["bomun"]["target_count"] == 4  # 하한(MIN_AREA_TARGET)


def test_assign_candidates_to_areas_preserves_order_within_area() -> None:
    candidates = [
        new_candidate(contentid="1", latitude=35.8335, longitude=129.2187),  # downtown
        new_candidate(contentid="2", latitude=35.7938, longitude=129.3411),  # bulguksa
        new_candidate(contentid="3", latitude=35.8335, longitude=129.2187),  # downtown
    ]
    by_area = crcg.assign_candidates_to_areas(candidates)
    assert [c["contentid"] for c in by_area["downtown"]] == ["1", "3"]
    assert [c["contentid"] for c in by_area["bulguksa"]] == ["2"]
    assert by_area["bomun"] == []


# --- select_candidates_for_area (coverage round-robin + popularity fill) --


def test_select_candidates_for_area_prioritizes_coverage_round_robin() -> None:
    mains = [
        main_place(id="main-a", latitude=35.8335, longitude=129.2187),
        main_place(id="main-b", latitude=35.8340, longitude=129.2190),
    ]
    # main-a 근처 후보 2곳 + main-b 근처 후보 1곳 - 라운드로빈이면
    # main-a에서 1곳, main-b에서 1곳을 먼저 집고, 그래도 목표(3)에
    # 못 미치면 남은 후보로 채운다.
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
    cache: dict = {}
    no_firstmenu_log: dict = {}
    call_counter = [0]

    selected = crcg.select_candidates_for_area(
        "downtown", candidates, mains, 3, client, call_counter, cache, no_firstmenu_log,
    )

    assert len(selected) == 3
    assert selected[0]["fills_gap_place"] == "기존 메인"  # main-a가 먼저 선정됨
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
    cache: dict = {}
    no_firstmenu_log: dict = {}
    call_counter = [0]

    selected = crcg.select_candidates_for_area(
        "downtown", candidates, mains, 5, client, call_counter, cache, no_firstmenu_log,
    )

    assert [c["contentid"] for c in selected] == ["has-menu"]
    assert "no-menu" in no_firstmenu_log


def test_select_candidates_for_area_fills_remainder_by_popularity_order() -> None:
    # 메인 장소가 전혀 없으면 (a)단계는 아무것도 못 고르고, (b)단계가
    # 입력 순서(조회순) 그대로 목표만큼 채운다.
    candidates = [
        new_candidate(contentid="far-1", latitude=36.0, longitude=129.5),
        new_candidate(contentid="far-2", latitude=36.0, longitude=129.5),
    ]
    client = FakeTourApiClient(detail_intro_by_id={
        "far-1": ({"firstmenu": "메뉴1"}, "ok"),
        "far-2": ({"firstmenu": "메뉴2"}, "ok"),
    })
    cache: dict = {}
    no_firstmenu_log: dict = {}
    call_counter = [0]

    selected = crcg.select_candidates_for_area(
        "downtown", candidates, [], 2, client, call_counter, cache, no_firstmenu_log,
    )

    assert [c["contentid"] for c in selected] == ["far-1", "far-2"]
    assert all(c["evidence_source"] == "popularity_order_fill" for c in selected)


# --- build_selection_records ------------------------------------------------


def test_build_selection_records_has_required_fields() -> None:
    selected = [
        crcb._build_selection(
            new_candidate(contentid="1", **{"_area": "downtown"}), main_place(), 0.5, "국밥", ["coverage_round_robin"],
        )
    ]
    records = crcg.build_selection_records(selected)
    assert records[0]["name"] == "새 식당"
    assert records[0]["content_id"] == "1"
    assert records[0]["area"] == "downtown"
    assert records[0]["firstmenu"] == "국밥"
    assert records[0]["nearest_main_place"] == "기존 메인"
    assert records[0]["distance_km_to_nearest_main"] == 0.5
    assert records[0]["selection_method"] == "coverage_round_robin"


# --- parse_args / help ------------------------------------------------------


def test_help_flag_does_not_raise(capsys) -> None:
    try:
        crcg.parse_args(["--help"])
        assert False, "argparse --help는 SystemExit을 던진다"
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert "--list-only" in captured.out
    assert "--out" in captured.out


def test_parse_args_list_only_flag_and_default_paths() -> None:
    args = crcg.parse_args([])
    assert args.list_only is False
    assert args.out == crcg.DEFAULT_OUT_PATH
    assert args.raw_out == crcg.DEFAULT_RAW_PATH
    assert args.report_out == crcg.DEFAULT_REPORT_PATH

    args2 = crcg.parse_args(["--list-only"])
    assert args2.list_only is True


# --- collect_restaurant_candidates (오케스트레이션 통합) --------------------


def test_collect_restaurant_candidates_list_only_skips_selection_and_detail_calls(monkeypatch) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crcg, "load_gyeongju_existing_restaurants", lambda: [])
    monkeypatch.setattr(crcg, "load_main_places", lambda: [main_place(id="main-1", area="downtown")])

    client = FakeTourApiClient(pages=[([], 0, "ok"), ([], 0, "ok")])
    result = crcg.collect_restaurant_candidates(client, list_only=True)

    assert result["mode"] == "list-only"
    assert result["area_targets"]["downtown"]["activity_place_count"] == 1
    assert client.detail_intro_calls == []


def test_collect_restaurant_candidates_full_mode_selects_candidate(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    cache_path = tmp_path / "restaurant_detail_cache_gyeongju.json"
    monkeypatch.setattr(crcg, "DETAIL_CACHE_PATH", cache_path)
    monkeypatch.setattr(crcg, "load_gyeongju_existing_restaurants", lambda: [])
    monkeypatch.setattr(
        crcg, "load_main_places", lambda: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )

    raw_items = [
        {
            "contentid": "500001",
            "title": "새 식당",
            "addr1": "경상북도 경주시",
            "addr2": "",
            "mapx": "129.2187",
            "mapy": "35.8335",
            "lDongSignguCd": "130",
            "lclsSystm1": "FD",
            "lclsSystm2": "FD01",
            "lclsSystm3": "FD010100",
        }
    ]
    client = FakeTourApiClient(
        pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")],
        detail_intro_by_id={"500001": ({"firstmenu": "한정식"}, "ok")},
    )

    result = crcg.collect_restaurant_candidates(client, list_only=False)

    assert result["mode"] == "full"
    assert result["summary"]["selected_candidate_count"] == 1
    assert result["selection_records"][0]["content_id"] == "500001"
    assert result["selection_records"][0]["firstmenu"] == "한정식"
    assert result["selection_records"][0]["area"] == "downtown"
    assert result["partial_due_to_quota"] is False
    assert cache_path.exists()


def test_collect_restaurant_candidates_full_mode_ignores_main_places_without_coordinates(monkeypatch, tmp_path) -> None:
    """경주 기존 13곳 중 2곳(교동 쌈밥 골목, Gyeongju Expo Grand Park)은
    좌표가 전혀 없었다(K2b 당시 이미 알려진 한계) - load_main_places()는
    이 둘도 "메인 장소"로 포함했으므로(mvp_tier 필드 자체가 없음), 그대로
    select_candidates_for_area에 넘기면 main_place["latitude"]에서
    KeyError가 났다(실제로 사용자가 collect_restaurant_candidates_gyeongju.py를
    실행해서 재현한 문제). 이 두 곳은 K5a(2026.12.13)에서 카탈로그에서
    삭제됐지만, 좌표 없는 메인 장소가 또 생겨도 이 회귀가 재발하지 않게
    테스트는 그대로 둔다 - 좌표 없는 메인 장소가 섞여 있어도 죽지 않고,
    좌표 있는 다른 메인 장소 기준으로 정상 선정돼야 한다."""
    no_sleep(monkeypatch)
    monkeypatch.setattr(crcg, "DETAIL_CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(crcg, "load_gyeongju_existing_restaurants", lambda: [])
    no_coords_main_place = {
        "id": "no-coords-1",
        "name": "교동 쌈밥 골목",
        "area": "downtown",
        "activity_type": ["문화·역사"],
        # 실제 카탈로그와 동일하게 latitude/longitude/mvp_tier 키 자체가 없다
        # (None 값이 아니라 키 부재 - dict.get()이 아니라 ["..."]로 접근하면
        # KeyError가 난다).
    }
    monkeypatch.setattr(
        crcg,
        "load_main_places",
        lambda: [
            main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187),
            no_coords_main_place,
        ],
    )

    raw_items = [
        {
            "contentid": "500003",
            "title": "새 식당",
            "addr1": "경상북도 경주시",
            "addr2": "",
            "mapx": "129.2187",
            "mapy": "35.8335",
            "lDongSignguCd": "130",
            "lclsSystm1": "FD",
            "lclsSystm2": "FD01",
            "lclsSystm3": "FD010100",
        }
    ]
    client = FakeTourApiClient(
        pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")],
        detail_intro_by_id={"500003": ({"firstmenu": "한정식"}, "ok")},
    )

    result = crcg.collect_restaurant_candidates(client, list_only=False)

    assert result["summary"]["selected_candidate_count"] == 1
    assert result["selection_records"][0]["content_id"] == "500003"
    # area_targets는 좌표 없는 메인 장소도 그대로 센다(area 집계는 영향 없음).
    assert result["area_targets"]["downtown"]["activity_place_count"] == 2


def test_collect_restaurant_candidates_full_mode_excludes_fd05_before_selection(monkeypatch, tmp_path) -> None:
    """경주 K5a(2026.12.13 요구사항 1) - 사용자가 실제로 실행한 결과에서
    대표 메뉴가 음료·디저트류인데 이름에 카페 키워드가 없어
    cafe_bar_type_name 필터를 통과한 카페(FD05)가 선정에 섞여 들어갔다
    (No Words, 인터폴 등 13곳 실측 확인). lclsSystm2는 목록 조회 응답에
    이미 있어 상세 조회 전에 걸러져야 한다(상세 조회 호출이 없어야 함)."""
    no_sleep(monkeypatch)
    monkeypatch.setattr(crcg, "DETAIL_CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(crcg, "load_gyeongju_existing_restaurants", lambda: [])
    monkeypatch.setattr(
        crcg, "load_main_places", lambda: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    raw_items = [
        {
            "contentid": "500010",
            "title": "이름에 카페 키워드가 없는 카페",  # 이름 필터는 못 잡는다
            "addr1": "경상북도 경주시",
            "addr2": "",
            "mapx": "129.2187",
            "mapy": "35.8335",
            "lDongSignguCd": "130",
            "lclsSystm1": "FD",
            "lclsSystm2": "FD05",
            "lclsSystm3": "FD050100",
        }
    ]
    client = FakeTourApiClient(pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")])

    result = crcg.collect_restaurant_candidates(client, list_only=False)

    assert result["quality_filter_counts"]["cafe_classification"] == 1
    assert result["quality_filter_counts"]["cafe_bar_type_name"] == 0  # 중복 집계 없음
    assert result["summary"]["selected_candidate_count"] == 0
    assert client.detail_intro_calls == []  # 목록 단계에서 걸러져 상세 조회가 없다


def test_collect_restaurant_candidates_list_only_reports_cafe_classification_count(monkeypatch) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crcg, "load_gyeongju_existing_restaurants", lambda: [])
    monkeypatch.setattr(crcg, "load_main_places", lambda: [main_place(id="main-1", area="downtown")])
    raw_items = [
        {
            "contentid": "500011",
            "title": "카페 없는 이름",
            "addr1": "경상북도 경주시",
            "addr2": "",
            "mapx": "129.2187",
            "mapy": "35.8335",
            "lDongSignguCd": "130",
            "lclsSystm1": "FD",
            "lclsSystm2": "FD05",
            "lclsSystm3": "FD050100",
        }
    ]
    client = FakeTourApiClient(pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")])

    result = crcg.collect_restaurant_candidates(client, list_only=True)

    assert result["mode"] == "list-only"
    assert result["quality_filter_counts"]["cafe_classification"] == 1


def test_collect_restaurant_candidates_full_mode_excludes_chain_name_before_selection(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crcg, "DETAIL_CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(crcg, "load_gyeongju_existing_restaurants", lambda: [])
    monkeypatch.setattr(
        crcg, "load_main_places", lambda: [main_place(id="main-1", area="downtown", latitude=35.8335, longitude=129.2187)],
    )
    raw_items = [
        {
            "contentid": "500002",
            "title": "스타벅스 경주점",
            "addr1": "경상북도 경주시",
            "addr2": "",
            "mapx": "129.2187",
            "mapy": "35.8335",
            "lDongSignguCd": "130",
            "lclsSystm1": "FD",
            "lclsSystm2": "FD01",
            "lclsSystm3": "",
        }
    ]
    client = FakeTourApiClient(pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")])

    result = crcg.collect_restaurant_candidates(client, list_only=False)

    assert result["quality_filter_counts"]["chain_franchise"] == 1
    assert result["summary"]["selected_candidate_count"] == 0
    assert client.detail_intro_calls == []  # 선정 단계까지 가지 않아 상세 조회도 없음


def test_collect_restaurant_candidates_never_touches_the_real_catalog_file(monkeypatch) -> None:
    """읽기 전용 보장: destinations/gyeongju.json 파일 쓰기가 호출되지 않는다."""
    no_sleep(monkeypatch)
    gyeongju_path = PROJECT_ROOT / "app" / "data" / "destinations" / "gyeongju.json"
    original_mtime = gyeongju_path.stat().st_mtime
    original_text = gyeongju_path.read_text(encoding="utf-8")

    client = FakeTourApiClient(pages=[([], 0, "ok"), ([], 0, "ok")])
    crcg.collect_restaurant_candidates(client, list_only=True)

    assert gyeongju_path.stat().st_mtime == original_mtime
    assert gyeongju_path.read_text(encoding="utf-8") == original_text
    json.loads(original_text)


def test_build_markdown_report_renders_without_crashing_for_both_modes() -> None:
    list_only_result = {
        "mode": "list-only",
        "generated": "2026-12-12",
        "area_targets": {"downtown": {"activity_place_count": 10, "target_count": 8}},
        "total_count": 10,
        "duplicates_removed_by_contentid": 0,
        "signgu_mismatch_count": 0,
        "coordinate_excluded_count": 0,
        "existing_restaurant_duplicate_count": 0,
        "new_candidate_count": 1,
        "quality_filter_counts": {"chain_franchise": 0, "closed_business": 0, "cafe_bar_type_name": 0},
    }
    assert "list-only" in crcg.build_markdown_report(list_only_result)

    full_result = {
        "mode": "full",
        "generated": "2026-12-12",
        "area_targets": {"downtown": {"activity_place_count": 10, "target_count": 8}},
        "selected_by_area": {"downtown": 1},
        "selection_records": [
            {
                "name": "새 식당", "area": "downtown", "firstmenu": "한정식",
                "nearest_main_place": "기존 메인", "distance_km_to_nearest_main": 0.5,
            }
        ],
        "quality_filter_counts": {"chain_franchise": 0, "closed_business": 0, "cafe_bar_type_name": 0},
        "summary": {
            "coordinate_excluded_count": 0, "signgu_mismatch_count": 0,
            "existing_restaurant_duplicate_count": 0, "new_candidate_count": 1,
            "no_firstmenu_excluded_count": 0, "selected_candidate_count": 1,
            "selected_by_area": {"downtown": 1},
        },
        "partial_due_to_quota": False,
    }
    assert "full" in crcg.build_markdown_report(full_result)
