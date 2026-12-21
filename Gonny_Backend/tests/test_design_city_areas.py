from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import design_city_areas as dca  # noqa: E402
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km  # noqa: E402
from place_expansion.rules import AreaCenter  # noqa: E402


def build_candidate(**overrides) -> dict:
    candidate = {
        "contentid": "1",
        "title": "샘플 후보",
        "addr1": "경상북도 경주시 교동",
        "latitude": 35.83,
        "longitude": 129.22,
        "flags": [],
        "lcls_systm2": "NA01",
        "has_firstimage": True,
    }
    candidate.update(overrides)
    return candidate


# --- extract_dong_token ------------------------------------------------------


def test_extract_dong_token_finds_eup() -> None:
    assert dca.extract_dong_token("경상북도 경주시 감포읍 척사리") == "감포읍"


def test_extract_dong_token_strips_brackets() -> None:
    assert dca.extract_dong_token("경상북도 경주시 천북남로 14 (신평동)") == "신평동"


def test_extract_dong_token_returns_none_for_road_only_address() -> None:
    assert dca.extract_dong_token("경상북도 경주시 보문로 182") is None


# --- 요구사항 9-④: 좌표 의심 판정(멀리 떨어진 1개 후보) ----------------------


def test_detect_coordinate_suspects_flags_far_outlier_in_same_dong_group() -> None:
    candidates = [
        build_candidate(contentid="1", title="정상 A", addr1="경상북도 경주시 교동 1", latitude=35.83, longitude=129.22),
        build_candidate(contentid="2", title="정상 B", addr1="경상북도 경주시 교동 2", latitude=35.831, longitude=129.219),
        build_candidate(contentid="3", title="이상치", addr1="경상북도 경주시 교동 3", latitude=35.99, longitude=129.22),
    ]
    suspects, non_suspects = dca.detect_coordinate_suspects(candidates)

    assert [s.contentid for s in suspects] == ["3"]
    assert {c["contentid"] for c in non_suspects} == {"1", "2"}


def test_detect_coordinate_suspects_ignores_single_member_groups() -> None:
    # 그룹에 1곳뿐이면 비교 대상이 없어 의심 여부를 판정하지 않는다.
    candidates = [build_candidate(contentid="1", addr1="경상북도 경주시 산내면 어딘가")]
    suspects, non_suspects = dca.detect_coordinate_suspects(candidates)
    assert suspects == []
    assert len(non_suspects) == 1


def test_detect_coordinate_suspects_handles_candidates_without_contentid() -> None:
    # content_id가 전부 None이어도 서로 다른 후보를 잘못 묶어 제외하지 않는다
    # (index 기준 추적 - contentid 기준이었다면 깨졌을 시나리오).
    candidates = [
        build_candidate(contentid=None, title="정상 A", addr1="경상북도 경주시 교동 1", latitude=35.83, longitude=129.22),
        build_candidate(contentid=None, title="정상 B", addr1="경상북도 경주시 교동 2", latitude=35.831, longitude=129.219),
        build_candidate(contentid=None, title="이상치", addr1="경상북도 경주시 교동 3", latitude=35.99, longitude=129.22),
    ]
    suspects, non_suspects = dca.detect_coordinate_suspects(candidates)
    assert len(suspects) == 1
    assert suspects[0].title == "이상치"
    assert len(non_suspects) == 2


def test_detect_coordinate_suspects_ignores_candidates_without_dong_token() -> None:
    candidates = [build_candidate(addr1="경상북도 경주시 보문로 182")]
    suspects, non_suspects = dca.detect_coordinate_suspects(candidates)
    assert suspects == []
    assert len(non_suspects) == 1


# --- 요구사항 9-①·②·③: 군집화(두 덩어리 분리/D_assign 경계/4곳 미만 고아) ----


def test_complete_linkage_clusters_separates_two_distant_blobs() -> None:
    # 블롭 A(서로 1km 이내) 3곳, 블롭 B(서로 1km 이내) 3곳, 두 블롭 중심 간
    # 거리는 수십 km - 지름 12km로는 절대 하나로 안 묶인다.
    blob_a = [
        {"latitude": 35.80, "longitude": 129.20},
        {"latitude": 35.805, "longitude": 129.205},
        {"latitude": 35.802, "longitude": 129.202},
    ]
    blob_b = [
        {"latitude": 36.10, "longitude": 129.50},
        {"latitude": 36.105, "longitude": 129.505},
        {"latitude": 36.102, "longitude": 129.502},
    ]
    clusters = dca.complete_linkage_clusters(blob_a + blob_b, max_diameter_km=12.0)
    assert len(clusters) == 2
    assert {len(c) for c in clusters} == {3}


def test_complete_linkage_clusters_respects_diameter_threshold() -> None:
    # 세 점이 일직선으로 각각 6km씩 떨어져 있으면(총 지름 12km) diameter=10km
    # 제한에서는 양 끝 두 점이 같은 군집에 들어갈 수 없다.
    points = [
        {"latitude": 35.80, "longitude": 129.20},
        {"latitude": 35.854, "longitude": 129.20},  # 약 6km 북쪽
        {"latitude": 35.908, "longitude": 129.20},  # 처음 점에서 약 12km
    ]
    clusters = dca.complete_linkage_clusters(points, max_diameter_km=10.0)
    # 양 끝(0, 2)이 같은 군집에 있으면 지름이 10km를 넘으므로 떨어져 있어야 한다.
    for cluster in clusters:
        lats = [p["latitude"] for p in cluster]
        if len(cluster) > 1:
            assert max(lats) - min(lats) < 0.09  # 대략 10km 미만


def test_design_new_areas_splits_proposals_and_orphans_by_min_candidates() -> None:
    big_cluster = [build_candidate(contentid=str(i), latitude=35.80 + i * 0.001, longitude=129.20) for i in range(5)]
    small_cluster = [
        build_candidate(contentid="s1", latitude=36.50, longitude=129.90),
        build_candidate(contentid="s2", latitude=36.501, longitude=129.901),
    ]
    centers = [AreaCenter(area="downtown", latitude=35.83, longitude=129.22)]

    proposals, orphans = dca.design_new_areas(big_cluster + small_cluster, centers, cluster_diameter_km=12.0)

    assert len(proposals) == 1
    assert proposals[0].candidate_count == 5
    assert len(orphans) == 2
    assert {o.contentid for o in orphans} == {"s1", "s2"}
    # 같은 소군집에서 나온 고아는 같은 orphan_cluster_id를 공유한다.
    assert orphans[0].orphan_cluster_id == orphans[1].orphan_cluster_id


# --- 요구사항 9-⑤·⑥: 매핑 null 처리 / 매핑된 장소 2곳 미만 경고 ------------


def test_build_existing_area_centers_handles_null_content_id_without_guessing() -> None:
    existing_places = [
        {"id": "a", "area": "시내권"},
        {"id": "b", "area": "시내권"},
        {"id": "c", "area": "시내권"},
    ]
    matches = {
        "a": {"content_id": "100"},
        "b": {"content_id": "101"},
        "c": {"content_id": None, "note": "원자료에 없음"},
    }
    raw_by_contentid = {
        "100": {"latitude": 35.0, "longitude": 129.0},
        "101": {"latitude": 35.01, "longitude": 129.01},
    }
    centers = dca.build_existing_area_centers("gyeongju", existing_places, matches, raw_by_contentid)

    downtown = centers["downtown"]
    assert set(downtown.matched_place_ids) == {"a", "b"}
    assert downtown.unmatched == [{"place_id": "c", "reason": "원자료에 없음"}]
    assert downtown.latitude is not None


def test_build_existing_area_centers_warns_when_fewer_than_two_matched() -> None:
    existing_places = [{"id": "a", "area": "불국사권"}, {"id": "b", "area": "불국사권"}]
    matches = {"a": {"content_id": "100"}, "b": {"content_id": None, "note": "원자료에 없음"}}
    raw_by_contentid = {"100": {"latitude": 35.79, "longitude": 129.34}}

    centers = dca.build_existing_area_centers("gyeongju", existing_places, matches, raw_by_contentid)

    bulguksa = centers["bulguksa"]
    assert len(bulguksa.matched_place_ids) == 1
    assert bulguksa.is_unstable is True
    assert bulguksa.latitude == 35.79  # 1곳이라도 있으면 그 좌표로 중심을 구한다(불안정 경고만 별도).


def test_build_existing_area_centers_cannot_compute_center_with_zero_matches() -> None:
    existing_places = [{"id": "a", "area": "bomun"}]
    matches = {"a": {"content_id": None, "note": "원자료에 없음"}}

    centers = dca.build_existing_area_centers("gyeongju", existing_places, matches, {})

    bomun = centers["bomun"]
    assert bomun.latitude is None
    assert bomun.longitude is None
    assert bomun.is_unstable is True


def test_build_existing_area_centers_warns_when_place_missing_from_matches_file() -> None:
    existing_places = [{"id": "a", "area": "시내권"}]
    centers = dca.build_existing_area_centers("gyeongju", existing_places, {}, {})
    assert centers["downtown"].unmatched == [{"place_id": "a", "reason": "매핑 파일에 없음"}]


# --- normalize_area_name ------------------------------------------------------


def test_normalize_area_name_merges_bomun_variants() -> None:
    assert dca.normalize_area_name("시내권", "gyeongju") == "downtown"
    assert dca.normalize_area_name("불국사권", "gyeongju") == "bulguksa"
    assert dca.normalize_area_name("보문관광단지", "gyeongju") == "bomun"
    assert dca.normalize_area_name("bomun", "gyeongju") == "bomun"


def test_normalize_area_name_passthrough_for_unregistered_city() -> None:
    assert dca.normalize_area_name("아무 구역", "seoul") == "아무 구역"


# --- 요구사항 3: R1/후보 중복 제외 재사용 -------------------------------------


def test_build_design_candidates_reuses_r1_and_duplicate_exclusion() -> None:
    candidates = [
        build_candidate(contentid="1", title="정상 관광지", flags=[], has_firstimage=True),
        build_candidate(contentid="2", title="정상 관광지 어린이공원", flags=[], has_firstimage=True),  # name_pattern
        build_candidate(contentid="3", title="사진없음", flags=[], has_firstimage=False),  # no_image
    ]
    survivors, exclusion_counts = dca.build_design_candidates(candidates)
    assert [c["contentid"] for c in survivors] == ["1"]
    assert exclusion_counts["name_pattern"] == 1
    assert exclusion_counts["no_image"] == 1


# --- assign_design_candidates / centers_for_assignment ------------------------


def test_assign_design_candidates_respects_distance_threshold() -> None:
    centers = [AreaCenter(area="downtown", latitude=35.83, longitude=129.22)]
    near = build_candidate(contentid="near", latitude=35.831, longitude=129.221)
    far = build_candidate(contentid="far", latitude=36.50, longitude=129.90)

    assigned, unassigned = dca.assign_design_candidates([near, far], centers, distance_threshold_km=7.0)

    assert [c["contentid"] for c in assigned["downtown"]] == ["near"]
    assert [c["contentid"] for c in unassigned] == ["far"]


def test_assign_design_candidates_boundary_at_exactly_d_assign_is_assigned() -> None:
    # rules.assign_area는 "<="이라 거리가 D_assign과 정확히 같으면 배정된다
    # (요구사항 9-② D_assign 경계).
    center_lat, center_lng = 35.83, 129.22
    far_lat, far_lng = 35.90, 129.30
    boundary_distance_km = haversine_distance_km(center_lat, center_lng, far_lat, far_lng)
    centers = [AreaCenter(area="downtown", latitude=center_lat, longitude=center_lng)]
    candidate = build_candidate(contentid="boundary", latitude=far_lat, longitude=far_lng)

    assigned_at_boundary, unassigned_at_boundary = dca.assign_design_candidates(
        [candidate], centers, distance_threshold_km=boundary_distance_km
    )
    assert assigned_at_boundary["downtown"] == [candidate]
    assert unassigned_at_boundary == []

    assigned_just_under, unassigned_just_under = dca.assign_design_candidates(
        [candidate], centers, distance_threshold_km=boundary_distance_km - 0.001
    )
    assert assigned_just_under["downtown"] == []
    assert unassigned_just_under == [candidate]


def test_centers_for_assignment_excludes_centers_without_coordinates() -> None:
    centers = {
        "downtown": dca.ExistingAreaCenter(area="downtown", latitude=35.83, longitude=129.22, matched_place_ids=["a", "b"]),
        "bomun": dca.ExistingAreaCenter(area="bomun", latitude=None, longitude=None),
    }
    result = dca.centers_for_assignment(centers)
    assert [c.area for c in result] == ["downtown"]


# --- argparse ------------------------------------------------------------------


def test_parse_args_defaults_to_gyeongju() -> None:
    args = dca.parse_args([])
    assert args.city == "gyeongju"
    assert args.d_assign == 7.0
    assert args.cluster_diameter == 12.0


def test_parse_args_accepts_overrides() -> None:
    args = dca.parse_args(["--city", "gyeongju", "--d-assign", "10", "--cluster-diameter", "15"])
    assert args.d_assign == 10.0
    assert args.cluster_diameter == 15.0


# --- 입력 누락 시 멈추고 보고 --------------------------------------------------


def test_load_raw_candidates_stops_with_clear_message_when_missing(tmp_path) -> None:
    missing = tmp_path / "does_not_exist.json"
    try:
        dca.load_raw_candidates(missing)
        assert False, "원자료가 없으면 SystemExit을 던져야 한다"
    except SystemExit as exc:
        assert "원자료 파일이 없습니다" in str(exc)


def test_load_matches_stops_with_clear_message_when_missing(tmp_path) -> None:
    missing = tmp_path / "does_not_exist.json"
    try:
        dca.load_matches(missing)
        assert False, "매핑 파일이 없으면 SystemExit을 던져야 한다"
    except SystemExit as exc:
        assert "매핑 파일이 없습니다" in str(exc)


# --- 거리 행렬 ------------------------------------------------------------------


def test_build_area_distance_matrix_only_includes_computable_centers() -> None:
    centers = {
        "downtown": dca.ExistingAreaCenter(area="downtown", latitude=35.83, longitude=129.22, matched_place_ids=["a", "b"]),
        "bulguksa": dca.ExistingAreaCenter(area="bulguksa", latitude=35.79, longitude=129.34, matched_place_ids=["c", "d"]),
        "bomun": dca.ExistingAreaCenter(area="bomun", latitude=None, longitude=None),
    }
    names, matrix, nearest_pairs = dca.build_area_distance_matrix(centers)
    assert names == ["bulguksa", "downtown"]
    assert matrix["downtown"]["downtown"] == 0.0
    assert len(nearest_pairs) == 1


# --- resolve_raw_path(전주 J2 요구사항 1) --------------------------------------


def test_resolve_raw_path_returns_explicit_path_without_touching_disk(tmp_path) -> None:
    explicit = tmp_path / "custom_raw.json"
    assert dca.resolve_raw_path("jeonju", explicit) == explicit


def test_resolve_raw_path_prefers_default_path_when_it_exists(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(dca, "PROJECT_ROOT", tmp_path)
    default_path = tmp_path / "local_only" / "reports" / "place_candidates_jeonju_raw.json"
    default_path.parent.mkdir(parents=True, exist_ok=True)
    default_path.write_text("{}", encoding="utf-8")
    legacy_path = tmp_path / "local_only" / "reports" / "jeonju" / "place_candidates.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text("{}", encoding="utf-8")

    assert dca.resolve_raw_path("jeonju", None) == default_path


def test_resolve_raw_path_falls_back_to_legacy_collect_city_path(monkeypatch, tmp_path, capsys) -> None:
    # collect_city.py가 한동안 썼던 경로(local_only/reports/<city>/
    # place_candidates.json) - 기본 경로에 없으면 이 경로를 찾아 쓴다.
    monkeypatch.setattr(dca, "PROJECT_ROOT", tmp_path)
    legacy_path = tmp_path / "local_only" / "reports" / "jeonju" / "place_candidates.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_path.write_text("{}", encoding="utf-8")

    resolved = dca.resolve_raw_path("jeonju", None)

    assert resolved == legacy_path
    assert "예전 경로" in capsys.readouterr().out


def test_resolve_raw_path_returns_default_when_neither_path_exists(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(dca, "PROJECT_ROOT", tmp_path)
    default_path = tmp_path / "local_only" / "reports" / "place_candidates_jeonju_raw.json"
    assert dca.resolve_raw_path("jeonju", None) == default_path
