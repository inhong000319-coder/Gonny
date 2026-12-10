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

import collect_restaurant_candidates_jeju as crcj  # noqa: E402
import collect_restaurant_candidates_busan as crcb  # noqa: E402


# --- fake TourApiClient (no network, mirrors the busan test's fake) --------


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
    # fetch_restaurant_detail/fetch_type_candidates의 sleep은 busan 모듈
    # (collect_restaurant_candidates_busan)과 collect_place_candidates 쪽
    # time을 그대로 쓴다(이 모듈이 직접 import하는 time이 아니다).
    monkeypatch.setattr(crcb.time, "sleep", lambda seconds: None)
    import collect_place_candidates as cpc

    monkeypatch.setattr(cpc.time, "sleep", lambda seconds: None)


def fake_distance_by_latitude_diff(monkeypatch) -> None:
    """위경도 수학 대신 "위도 차이의 절대값(km)"으로 바꿔치기 - 부산 테스트와
    같은 방식(haversine_distance_km 자체의 정확성은 다른 테스트가 검증).
    _candidates_within_radius/nearest_existing_restaurant_distance_km 등
    실제 거리 계산은 전부 collect_restaurant_candidates_busan 모듈(crcb)의
    haversine_distance_km을 참조하므로, 그쪽을 바꿔치기한다."""
    monkeypatch.setattr(crcb, "haversine_distance_km", lambda lat1, lon1, lat2, lon2: abs(lat1 - lat2))


def existing_restaurant(**overrides) -> dict:
    data = {
        "id": "existing-1",
        "name": "기존식당",
        "content_id": "100001",
        "latitude": 0.0,
        "longitude": 0.0,
        "activity_type": ["미식"],
    }
    data.update(overrides)
    return data


def new_candidate(**overrides) -> dict:
    data = {
        "contentid": "200001",
        "contenttypeid": "39",
        "title": "새 식당",
        "addr1": "제주특별자치도 어딘가",
        "latitude": 0.0,
        "longitude": 0.0,
        "lcls_systm1": "FD",
        "lcls_systm2": "FD01",
        "lcls_systm3": "FD010100",
    }
    data.update(overrides)
    return data


def gap_place(**overrides) -> dict:
    data = {
        "id": "gap-place-1",
        "name": "공백 장소",
        "area": "east-jeju",
        "latitude": 0.0,
        "longitude": 0.0,
        "gap_distance_km": 6.0,
        "mvp_tier": "core",
    }
    data.update(overrides)
    return data


def cafe_candidate(**overrides) -> dict:
    return new_candidate(lcls_systm2=crcj.CAFE_LCLS_SYSTM2, **overrides)


# --- 자동 품질 필터(이름 기반) 3개 -------------------------------------------


def test_is_chain_franchise_name_matches_known_brand() -> None:
    assert crcj.is_chain_franchise_name("스타벅스 제주연동점") is True
    assert crcj.is_chain_franchise_name("교촌치킨 서귀포점") is True


def test_is_chain_franchise_name_false_for_local_restaurant() -> None:
    assert crcj.is_chain_franchise_name("흑돼지명가") is False


def test_is_closed_business_name_matches_keywords() -> None:
    assert crcj.is_closed_business_name("맛집(폐업)") is True
    assert crcj.is_closed_business_name("고향식당 임시휴무") is True


def test_is_closed_business_name_false_for_normal_name() -> None:
    assert crcj.is_closed_business_name("고향식당") is False


def test_is_cafe_bar_type_name_matches_korean_keywords() -> None:
    assert crcj.is_cafe_bar_type_name("제주카페") is True
    assert crcj.is_cafe_bar_type_name("애월 베이커리") is True


def test_is_cafe_bar_type_name_matches_english_bar_case_insensitive() -> None:
    assert crcj.is_cafe_bar_type_name("Ocean Bar") is True
    assert crcj.is_cafe_bar_type_name("OCEAN BAR") is True


def test_is_cafe_bar_type_name_false_for_restaurant() -> None:
    assert crcj.is_cafe_bar_type_name("흑돼지명가") is False


def test_apply_quality_name_filters_splits_by_reason_in_priority_order() -> None:
    chain = new_candidate(contentid="1", title="스타벅스 제주점")
    closed = new_candidate(contentid="2", title="폐업한식당")
    cafe = new_candidate(contentid="3", title="제주카페")
    survivor = new_candidate(contentid="4", title="흑돼지명가")

    survivors, excluded = crcj.apply_quality_name_filters([chain, closed, cafe, survivor])

    assert [c["contentid"] for c in survivors] == ["4"]
    assert [c["contentid"] for c in excluded["chain_franchise"]] == ["1"]
    assert [c["contentid"] for c in excluded["closed_business"]] == ["2"]
    assert [c["contentid"] for c in excluded["cafe_bar_type_name"]] == ["3"]


def test_apply_quality_name_filters_each_candidate_gets_only_one_reason() -> None:
    # "폐업카페" would match both closed_business and cafe_bar_type_name -
    # chain -> closed -> cafe 순서이므로 closed_business가 먼저 걸린다.
    both = new_candidate(contentid="5", title="폐업카페")
    _survivors, excluded = crcj.apply_quality_name_filters([both])
    assert [c["contentid"] for c in excluded["closed_business"]] == ["5"]
    assert excluded["cafe_bar_type_name"] == []


# --- analyze_gap_places / build_new_main_gap_summary (공백 분석) ------------


def test_analyze_gap_places_flags_places_farther_than_threshold(monkeypatch) -> None:
    fake_distance_by_latitude_diff(monkeypatch)
    targets = [
        {"id": "p1", "name": "가까운 장소", "area": "east-jeju", "latitude": 1.0, "longitude": 0.0, "mvp_tier": "core", "is_new_main": False},
        {"id": "p2", "name": "먼 장소", "area": "east-jeju", "latitude": 6.0, "longitude": 0.0, "mvp_tier": "core", "is_new_main": False},
    ]
    existing = [existing_restaurant(latitude=0.0)]
    gap_analysis = crcj.analyze_gap_places(targets, existing)
    gap_ids = [gp["id"] for gp in gap_analysis["east-jeju"]["gap_places"]]
    assert gap_ids == ["p2"]


def test_analyze_gap_places_ignores_places_outside_target_areas(monkeypatch) -> None:
    fake_distance_by_latitude_diff(monkeypatch)
    targets = [{"id": "p1", "name": "구역 밖", "area": "unknown-area", "latitude": 10.0, "longitude": 0.0, "mvp_tier": "core", "is_new_main": False}]
    gap_analysis = crcj.analyze_gap_places(targets, [existing_restaurant(latitude=0.0)])
    for area_data in gap_analysis.values():
        assert area_data["places"] == []


def test_build_new_main_gap_summary_counts_only_new_main_flagged_gaps(monkeypatch) -> None:
    fake_distance_by_latitude_diff(monkeypatch)
    targets = [
        {"id": "p1", "name": "신규 메인 공백", "area": "seongsan", "latitude": 7.0, "longitude": 0.0, "mvp_tier": "standard", "is_new_main": True},
        {"id": "p2", "name": "기존 장소 공백", "area": "seongsan", "latitude": 8.0, "longitude": 0.0, "mvp_tier": "core", "is_new_main": False},
    ]
    gap_analysis = crcj.analyze_gap_places(targets, [existing_restaurant(latitude=0.0)])
    counts = crcj.build_new_main_gap_summary(gap_analysis)
    assert counts["seongsan"] == 1
    assert counts["west-jeju"] == 0


# --- 후보 선정: firstmenu 하드 필터, 카페 대체 없음 --------------------------


def test_pick_one_candidate_requires_firstmenu_in_pool() -> None:
    gp = gap_place(latitude=0.0, longitude=0.0)
    candidates = [new_candidate(contentid="A", latitude=0.001, longitude=0.0)]
    client = FakeTourApiClient(detail_intro_by_id={"A": (None, "ok")})  # firstmenu 없음
    claimed: set[str] = set()
    no_firstmenu_log: dict[str, dict] = {}
    pick = crcj._pick_one_candidate(
        gp, candidates, claimed, client, [0], {}, no_firstmenu_log, allow_radius_expansion=False
    )
    assert pick is None
    assert "A" in no_firstmenu_log
    assert claimed == set()  # 선점 해제됨


def test_pick_one_candidate_picks_closest_with_firstmenu() -> None:
    gp = gap_place(latitude=0.0, longitude=0.0)
    far = new_candidate(contentid="far", latitude=0.002, longitude=0.0)
    near = new_candidate(contentid="near", latitude=0.001, longitude=0.0)
    client = FakeTourApiClient(detail_intro_by_id={
        "far": ({"firstmenu": "먼 메뉴"}, "ok"),
        "near": ({"firstmenu": "가까운 메뉴"}, "ok"),
    })
    pick = crcj._pick_one_candidate(
        gp, [far, near], set(), client, [0], {}, {}, allow_radius_expansion=False
    )
    assert pick["contentid"] == "near"
    assert pick["firstmenu"] == "가까운 메뉴"


def test_pick_one_candidate_has_no_cafe_fallback_even_when_only_cafe_in_range() -> None:
    gp = gap_place(latitude=0.0, longitude=0.0)
    cafe = cafe_candidate(contentid="cafe-1", latitude=0.001, longitude=0.0)
    client = FakeTourApiClient(detail_intro_by_id={"cafe-1": ({"firstmenu": "커피"}, "ok")})
    pick = crcj._pick_one_candidate(
        gp, [cafe], set(), client, [0], {}, {}, allow_radius_expansion=False
    )
    assert pick is None  # 부산과 달리 카페 대체가 전혀 없다


def test_pick_one_candidate_expands_radius_when_allowed(monkeypatch) -> None:
    fake_distance_by_latitude_diff(monkeypatch)
    gp = gap_place(latitude=0.0, longitude=0.0)
    far_candidate = new_candidate(contentid="far", latitude=4.0, longitude=0.0)  # 3km 밖, 6km 안
    client = FakeTourApiClient(detail_intro_by_id={"far": ({"firstmenu": "메뉴"}, "ok")})
    pick = crcj._pick_one_candidate(
        gp, [far_candidate], set(), client, [0], {}, {}, allow_radius_expansion=True
    )
    assert pick is not None
    assert pick["contentid"] == "far"
    assert crcj.RADIUS_EXPANDED_EVIDENCE_NOTE in pick["evidence_source"]


def test_pick_one_candidate_does_not_expand_radius_when_not_allowed() -> None:
    gp = gap_place(latitude=0.0, longitude=0.0)
    far_candidate = new_candidate(contentid="far", latitude=4.0, longitude=0.0)
    client = FakeTourApiClient(detail_intro_by_id={"far": ({"firstmenu": "메뉴"}, "ok")})
    pick = crcj._pick_one_candidate(
        gp, [far_candidate], set(), client, [0], {}, {}, allow_radius_expansion=False
    )
    assert pick is None


def test_pick_one_candidate_returns_none_when_latitude_missing() -> None:
    gp = gap_place(latitude=None, longitude=None)
    pick = crcj._pick_one_candidate(
        gp, [new_candidate()], set(), FakeTourApiClient(), [0], {}, {}, allow_radius_expansion=False
    )
    assert pick is None


# --- select_candidates_for_gap_places (3단계 + 구역 한도) -------------------


def test_select_candidates_for_gap_places_applies_three_stages_and_area_limit(monkeypatch) -> None:
    main1 = gap_place(id="main-1", name="메인1", area="seongsan", latitude=1.0, mvp_tier="core")
    main2 = gap_place(id="main-2", name="메인2", area="seongsan", latitude=2.0, mvp_tier="core")
    alt1 = gap_place(id="alt-1", name="대안1", area="seongsan", latitude=3.0, mvp_tier=crcj.ALTERNATE_TIER)

    gap_analysis = {
        "seongsan": {"places": [], "gap_places": [main1, main2, alt1]},
        "west-jeju": {"places": [], "gap_places": []},
        "east-jeju": {"places": [], "gap_places": []},
        "seogwipo-west": {"places": [], "gap_places": []},
    }

    candidates = [
        new_candidate(contentid=f"c{i}", latitude=float(area_lat), longitude=0.0)
        for i, area_lat in enumerate([1.0, 1.0, 2.0, 2.0, 3.0])
    ]
    client = FakeTourApiClient(detail_intro_by_id={f"c{i}": ({"firstmenu": f"메뉴{i}"}, "ok") for i in range(5)})

    monkeypatch.setattr(crcj, "AREA_CANDIDATE_LIMITS", {**crcj.AREA_CANDIDATE_LIMITS, "seongsan": 2})

    selected, excluded, coverage, no_firstmenu_log = crcj.select_candidates_for_gap_places(
        client, gap_analysis, candidates, [0], {}
    )

    assert len(selected) == 2  # 한도 2로 잘림
    assert all(item["exclude_reason"] == "area_limit_exceeded" for item in excluded)
    assert coverage["seongsan"]["main_gap_place_count"] == 2


def test_select_candidates_for_gap_places_main_place_coverage_reports_missing(monkeypatch) -> None:
    main1 = gap_place(id="main-1", name="메인1", area="seongsan", latitude=1.0, mvp_tier="core")
    gap_analysis = {
        "seongsan": {"places": [], "gap_places": [main1]},
        "west-jeju": {"places": [], "gap_places": []},
        "east-jeju": {"places": [], "gap_places": []},
        "seogwipo-west": {"places": [], "gap_places": []},
    }
    client = FakeTourApiClient()
    selected, excluded, coverage, no_firstmenu_log = crcj.select_candidates_for_gap_places(
        client, gap_analysis, [], [0], {}
    )
    assert selected == []
    assert coverage["seongsan"]["received_candidate_count"] == 0
    assert coverage["seongsan"]["missing_main_place_names"] == ["메인1"]


# --- build_selection_records / build_expected_effect_report -----------------


def test_build_selection_records_has_required_fields() -> None:
    selected_item = {
        "title": "흑돼지명가",
        "contentid": "300001",
        "latitude": 33.4996,
        "longitude": 126.5312,
        "firstmenu": "흑돼지",
        "fills_gap_place": "성산일출봉",
        "fills_gap_place_id": "gap-1",
        "dist_to_nearest_existing_restaurant_gap_km": 1.234,
        "evidence_source": "",
    }
    records = crcj.build_selection_records([selected_item])
    assert records == [
        {
            "name": "흑돼지명가",
            "content_id": "300001",
            "latitude": 33.4996,
            "longitude": 126.5312,
            "firstmenu": "흑돼지",
            "fills_gap_place": "성산일출봉",
            "area_suggestion": crcj.nearest_zone(33.4996, 126.5312),
            "distance_km": 1.234,
            "filter_notes": "",
        }
    ]


def test_build_expected_effect_report_all_selected_fills_those_gaps() -> None:
    gap_analysis = {
        "seongsan": {
            "places": [],
            "gap_places": [
                {"id": "g1", "name": "공백1", "gap_distance_km": 6.0},
                {"id": "g2", "name": "공백2", "gap_distance_km": 7.0},
            ],
        }
    }
    selected = [
        {"fills_gap_place_id": "g1", "dist_to_nearest_existing_restaurant_gap_km": 0.5},
    ]
    effect = crcj.build_expected_effect_report(gap_analysis, selected)
    assert effect["if_all_selected_added"]["remaining_gap_place_count"] == 1
    assert effect["if_closest_70pct_added"]["remaining_gap_place_count"] == 2  # int(1*0.7)=0


def test_build_expected_effect_report_closest_70_percent_keeps_only_closest_matches() -> None:
    gap_analysis = {
        "seongsan": {
            "places": [],
            "gap_places": [
                {"id": "g1", "name": "공백1", "gap_distance_km": 6.0},
                {"id": "g2", "name": "공백2", "gap_distance_km": 7.0},
                {"id": "g3", "name": "공백3", "gap_distance_km": 8.0},
            ],
        }
    }
    selected = [
        {"fills_gap_place_id": "g1", "dist_to_nearest_existing_restaurant_gap_km": 0.1},
        {"fills_gap_place_id": "g2", "dist_to_nearest_existing_restaurant_gap_km": 0.2},
        {"fills_gap_place_id": "g3", "dist_to_nearest_existing_restaurant_gap_km": 5.0},
    ]
    effect = crcj.build_expected_effect_report(gap_analysis, selected)
    assert effect["if_all_selected_added"]["remaining_gap_place_count"] == 0
    # int(3 * 0.7) = 2 -> g1,g2만 채워짐, g3는 남는다
    assert effect["if_closest_70pct_added"]["remaining_gap_place_count"] == 1


# --- --help / parse_args -----------------------------------------------------


def test_help_flag_does_not_raise(capsys) -> None:
    try:
        crcj.parse_args(["--help"])
        assert False, "argparse --help는 SystemExit을 던진다"
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert "--list-only" in captured.out
    assert "--out" in captured.out


def test_parse_args_list_only_flag_and_default_paths() -> None:
    args = crcj.parse_args([])
    assert args.list_only is False
    assert args.out == crcj.DEFAULT_OUT_PATH
    assert args.raw_out == crcj.DEFAULT_RAW_PATH
    assert args.report_out == crcj.DEFAULT_REPORT_PATH

    args2 = crcj.parse_args(["--list-only"])
    assert args2.list_only is True


# --- collect_restaurant_candidates (오케스트레이션 통합) --------------------


def test_collect_restaurant_candidates_list_only_skips_selection_and_detail_calls(monkeypatch) -> None:
    no_sleep(monkeypatch)
    fake_distance_by_latitude_diff(monkeypatch)
    monkeypatch.setattr(crcj, "load_jeju_existing_restaurants", lambda: [existing_restaurant(latitude=0.0)])
    monkeypatch.setattr(
        crcj,
        "load_gap_target_places",
        lambda: [
            {"id": "gap-1", "name": "공백 장소 1", "area": "seongsan", "latitude": 7.0, "longitude": 0.0, "mvp_tier": "core", "is_new_main": False},
            {"id": "near-1", "name": "가까운 장소", "area": "seongsan", "latitude": 1.0, "longitude": 0.0, "mvp_tier": "core", "is_new_main": False},
        ],
    )

    client = FakeTourApiClient(pages=[([], 0, "ok"), ([], 0, "ok")])
    result = crcj.collect_restaurant_candidates(client, list_only=True)

    assert result["mode"] == "list-only"
    assert result["gap_place_summary"]["seongsan"]["gap_place_count"] == 1
    assert client.detail_intro_calls == []


def test_collect_restaurant_candidates_full_mode_selects_candidate(monkeypatch, tmp_path) -> None:
    # 실제 haversine_distance_km을 그대로 쓴다 - is_within_city_bounds(jeju)도
    # 같이 작동해야 하므로 실제 제주 범위 안의 좌표를 쓴다. 공백 장소
    # (33.500)는 기존 식당(33.400)에서 약 11km 떨어져 공백(>5km)이고, 신규
    # 후보(33.501)는 그 공백 장소에서 약 0.1km로 반경(3km) 안에 든다.
    no_sleep(monkeypatch)
    cache_path = tmp_path / "restaurant_detail_cache_jeju.json"
    monkeypatch.setattr(crcj, "DETAIL_CACHE_PATH", cache_path)
    monkeypatch.setattr(
        crcj, "load_jeju_existing_restaurants", lambda: [existing_restaurant(latitude=33.400, longitude=126.500)]
    )
    monkeypatch.setattr(
        crcj,
        "load_gap_target_places",
        lambda: [
            {
                "id": "gap-1",
                "name": "공백 장소",
                "area": "seongsan",
                "latitude": 33.500,
                "longitude": 126.500,
                "mvp_tier": "core",
                "is_new_main": False,
            }
        ],
    )

    raw_items = [
        {
            "contentid": "300001",
            "title": "새 식당",
            "addr1": "제주특별자치도 서귀포시",
            "addr2": "",
            "mapx": "126.500",
            "mapy": "33.501",
            "lclsSystm1": "FD",
            "lclsSystm2": "FD01",
            "lclsSystm3": "FD010100",
        }
    ]
    client = FakeTourApiClient(
        pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")],
        detail_intro_by_id={"300001": ({"firstmenu": "흑돼지"}, "ok")},
    )

    result = crcj.collect_restaurant_candidates(client, list_only=False)

    assert result["mode"] == "full"
    assert result["gap_place_summary"]["seongsan"]["gap_place_count"] == 1
    assert result["summary"]["selected_candidate_count"] == 1
    assert result["selected_candidates"][0]["contentid"] == "300001"
    assert result["selected_candidates"][0]["firstmenu"] == "흑돼지"
    assert result["partial_due_to_quota"] is False
    assert result["summary"]["main_place_coverage"]["seongsan"]["received_candidate_count"] == 1
    assert cache_path.exists()


def test_collect_restaurant_candidates_full_mode_excludes_chain_name_before_selection(monkeypatch, tmp_path) -> None:
    no_sleep(monkeypatch)
    monkeypatch.setattr(crcj, "DETAIL_CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(
        crcj, "load_jeju_existing_restaurants", lambda: [existing_restaurant(latitude=33.400, longitude=126.500)]
    )
    monkeypatch.setattr(
        crcj,
        "load_gap_target_places",
        lambda: [
            {
                "id": "gap-1", "name": "공백 장소", "area": "seongsan",
                "latitude": 33.500, "longitude": 126.500, "mvp_tier": "core", "is_new_main": False,
            }
        ],
    )
    raw_items = [
        {
            "contentid": "300002",
            "title": "스타벅스 제주점",
            "addr1": "제주특별자치도",
            "addr2": "",
            "mapx": "126.500",
            "mapy": "33.501",
            "lclsSystm1": "FD",
            "lclsSystm2": "FD01",
            "lclsSystm3": "",
        }
    ]
    client = FakeTourApiClient(pages=[(raw_items, 1, "ok"), (raw_items, 1, "ok")])

    result = crcj.collect_restaurant_candidates(client, list_only=False)

    assert result["quality_filter_counts"]["chain_franchise"] == 1
    assert result["summary"]["selected_candidate_count"] == 0
    assert client.detail_intro_calls == []  # 선정 단계까지 가지 않아 상세 조회도 없음


def test_collect_restaurant_candidates_never_touches_the_real_catalog_file(monkeypatch) -> None:
    """읽기 전용 보장: destinations/jeju.json 파일 쓰기가 호출되지 않는다."""
    no_sleep(monkeypatch)
    jeju_path = PROJECT_ROOT / "app" / "data" / "destinations" / "jeju.json"
    original_mtime = jeju_path.stat().st_mtime
    original_text = jeju_path.read_text(encoding="utf-8")

    client = FakeTourApiClient(pages=[([], 0, "ok"), ([], 0, "ok")])
    crcj.collect_restaurant_candidates(client, list_only=True)

    assert jeju_path.stat().st_mtime == original_mtime
    assert jeju_path.read_text(encoding="utf-8") == original_text
    json.loads(original_text)


def test_build_markdown_report_renders_without_crashing_for_both_modes() -> None:
    list_only_result = {
        "mode": "list-only",
        "generated": "2026-12-10",
        "gap_place_summary": {"seongsan": {"place_count": 1, "gap_place_count": 1, "nearest_restaurant_distance_km_median": 6.0, "nearest_restaurant_distance_km_max": 6.0}},
        "new_main_gap_count_by_area": {"seongsan": 1},
        "total_count": 10,
        "duplicates_removed_by_contentid": 0,
        "coordinate_excluded_count": 0,
        "existing_restaurant_duplicate_count": 0,
        "new_candidate_count": 1,
    }
    assert "list-only" in crcj.build_markdown_report(list_only_result)

    full_result = {
        "mode": "full",
        "generated": "2026-12-10",
        "gap_place_summary": {"seongsan": {"place_count": 1, "gap_place_count": 1, "nearest_restaurant_distance_km_median": 6.0, "nearest_restaurant_distance_km_max": 6.0}},
        "new_main_gap_count_by_area": {"seongsan": 1},
        "quality_filter_counts": {"chain_franchise": 0, "closed_business": 0, "cafe_bar_type_name": 0},
        "expected_effect": {
            "if_all_selected_added": {"remaining_gap_place_count": 0, "remaining_gap_distance_km_median": None, "remaining_gap_distance_km_max": None},
            "if_closest_70pct_added": {"remaining_gap_place_count": 0, "remaining_gap_distance_km_median": None, "remaining_gap_distance_km_max": None},
        },
        "summary": {
            "coordinate_excluded_count": 0,
            "existing_restaurant_duplicate_count": 0,
            "new_candidate_count": 1,
            "no_firstmenu_excluded_count": 0,
            "selected_candidate_count": 1,
            "selected_by_area": {"seongsan": 1},
            "main_place_coverage": {"seongsan": {"main_gap_place_count": 1, "received_candidate_count": 1, "missing_main_place_names": []}},
        },
        "partial_due_to_quota": False,
    }
    assert "예상 효과" in crcj.build_markdown_report(full_result)
