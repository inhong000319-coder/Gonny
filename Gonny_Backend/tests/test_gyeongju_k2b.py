"""Gonny 경주 확장 K2b 테스트 (2026.12.11) - 요구사항 7.

커버리지:
  1. CityConfig.area_center_overrides + engine.run_engine의 구역 중심 분기
     (옵션 있으면 그 값을 그대로 쓰고, 없으면 기존 compute_area_centers 그대로).
  2. CITY_CONFIGS["gyeongju"]의 K2b 추가값(area_center_overrides 6개,
     area_assignment_distance_km_override=12.0) + 다른 도시 설정 불변.
  3. scripts/normalize_gyeongju_existing.py - dry-run 불변, apply 결과,
     멱등, null 매핑 처리, 좌표 없는 원자료 항목이면 멈추고 보고.
  4. app/domains/rule_planner/services/constants.py의 경주 구역 상수
     (AREA_LABEL_KO 추가분, AREA_NEIGHBORS_BY_CITY["gyeongju"]) + 기존
     도시 값 불변.

네트워크·실제 .env·DB 접속 없음(요구사항 10과 동일한 제약).
"""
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

import pytest

from place_expansion import city_config, engine, rules
from place_expansion.city_config import AreaCenterOverride, CityConfig

from test_place_expansion_rules_engine import make_candidate, make_place  # noqa: E402

import normalize_gyeongju_existing as normalize_script  # noqa: E402


# --- 1. area_center_overrides 메커니즘 ---------------------------------------


class TestAreaCenterOverrideMechanism:
    def _raw(self, candidates: list[dict], city: str = "seoul") -> dict:
        return {"city": city, "candidates": candidates, "excluded": [], "already_in_catalog": [], "summary": {}}

    def test_override_present_is_used_verbatim_ignoring_existing_places(self, monkeypatch):
        """옵션이 있으면 기존 장소 좌표 평균이 아니라 지정한 값을 그대로
        쓴다 - 기존 장소가 구역당 최소 수(3곳) 조건을 못 채워도(여기서는
        아예 0곳) 중심이 계산된다."""
        overrides = (
            AreaCenterOverride("alpha", 37.0, 127.0),
            AreaCenterOverride("beta", 38.0, 128.0),
        )
        base = city_config.CITY_CONFIGS["seoul"]
        patched = CityConfig(
            city=base.city,
            ldong_regn_cd=base.ldong_regn_cd,
            bounds={"lat_min": 36.0, "lat_max": 39.0, "lng_min": 126.0, "lng_max": 129.0},
            area_center_overrides=overrides,
        )
        monkeypatch.setitem(city_config.CITY_CONFIGS, "seoul", patched)

        candidates = [make_candidate(contentid="1", title="테스트", latitude=37.0, longitude=127.0)]
        result = engine.run_engine("seoul", self._raw(candidates), {"places": []}, main_target_t_override=50)

        assert [(c.area, c.latitude, c.longitude) for c in result.centers] == [
            ("alpha", 37.0, 127.0),
            ("beta", 38.0, 128.0),
        ]

    def test_override_absent_behaves_like_before(self, monkeypatch):
        """옵션이 비어 있으면(기본값) rules.compute_area_centers를 그대로
        쓴 것과 결과가 같아야 한다(이 분기 추가 전과 동일한 동작)."""
        base = city_config.CITY_CONFIGS["seoul"]
        patched = CityConfig(
            city=base.city,
            ldong_regn_cd=base.ldong_regn_cd,
            bounds=base.bounds,
            area_center_overrides=(),  # 명시적으로 빈 값(기본값과 동일)
        )
        monkeypatch.setitem(city_config.CITY_CONFIGS, "seoul", patched)

        existing_places = [
            make_place(id=f"seoul-jongno-{i}", area="jongno", latitude=37.573, longitude=126.979) for i in range(3)
        ]
        candidates = [make_candidate(contentid="1", title="테스트", latitude=37.573, longitude=126.979)]
        result = engine.run_engine(
            "seoul", self._raw(candidates), {"places": existing_places}, main_target_t_override=50
        )

        expected_centers = rules.compute_area_centers(existing_places, patched.min_places_for_area_center)
        assert [(c.area, c.latitude, c.longitude) for c in result.centers] == [
            (c.area, c.latitude, c.longitude) for c in expected_centers
        ]


# --- 2. CITY_CONFIGS["gyeongju"] 값 -----------------------------------------


class TestGyeongjuCityConfigK2b:
    def test_area_center_overrides_has_six_confirmed_centers(self):
        gyeongju = city_config.CITY_CONFIGS["gyeongju"]
        slugs = [override.slug for override in gyeongju.area_center_overrides]
        assert slugs == ["downtown", "bomun", "bulguksa", "donghae", "north", "west"]

    def test_area_assignment_distance_km_override_is_12(self):
        gyeongju = city_config.CITY_CONFIGS["gyeongju"]
        assert gyeongju.area_assignment_distance_km_override == 12.0

    def test_enable_new_area_proposals_still_false(self):
        assert city_config.CITY_CONFIGS["gyeongju"].enable_new_area_proposals is False

    @pytest.mark.parametrize("city", ["seoul", "busan", "jeju"])
    def test_other_cities_have_no_area_center_overrides(self, city):
        # area_center_overrides는 경주만 쓴다. area_assignment_distance_km_
        # override는 제주가 K2b 이전부터 이미 자체 값(22.0)을 쓰고 있어
        # (경주와 무관) 서울·부산만 None인지 확인한다.
        assert city_config.CITY_CONFIGS[city].area_center_overrides == ()
        if city != "jeju":
            assert city_config.CITY_CONFIGS[city].area_assignment_distance_km_override is None


# --- 3. normalize_gyeongju_existing.py --------------------------------------


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _sample_catalog() -> dict:
    return {
        "city": "gyeongju",
        "places": [
            {"id": "a", "name": "장소A", "area": "시내권", "note_templates": ["t"]},
            {"id": "b", "name": "장소B", "area": "불국사권", "note_templates": ["t"]},
            {"id": "c", "name": "장소C", "area": "bomun", "note_templates": ["t"]},
            {"id": "d", "name": "장소D(매핑 null)", "area": "시내권", "note_templates": ["t"]},
        ],
    }


def _sample_matches() -> dict:
    return {
        "a": {"content_id": "111"},
        "b": {"content_id": "222"},
        "c": {"content_id": "333"},
        "d": {"content_id": None, "note": "원자료에 없음"},
    }


def _sample_raw() -> dict:
    return {
        "candidates": [
            {"contentid": "111", "title": "원자료A", "latitude": 35.1, "longitude": 129.1},
            {"contentid": "222", "title": "원자료B", "latitude": 35.2, "longitude": 129.2},
            {"contentid": "333", "title": "원자료C", "latitude": 35.3, "longitude": 129.3},
        ],
    }


@pytest.fixture
def k2b_fixture_paths(tmp_path):
    catalog_path = tmp_path / "gyeongju.json"
    matches_path = tmp_path / "matches.json"
    raw_path = tmp_path / "raw.json"
    _write_json(catalog_path, _sample_catalog())
    _write_json(matches_path, _sample_matches())
    _write_json(raw_path, _sample_raw())
    return catalog_path, matches_path, raw_path


class TestNormalizeGyeongjuExisting:
    def test_dry_run_leaves_file_unchanged(self, k2b_fixture_paths):
        catalog_path, matches_path, raw_path = k2b_fixture_paths
        before = catalog_path.read_text(encoding="utf-8")
        exit_code = normalize_script.main(
            ["--catalog", str(catalog_path), "--matches", str(matches_path), "--raw", str(raw_path)]
        )
        assert exit_code == 0
        assert catalog_path.read_text(encoding="utf-8") == before

    def test_apply_fills_area_and_coords_for_mapped_places(self, k2b_fixture_paths):
        catalog_path, matches_path, raw_path = k2b_fixture_paths
        exit_code = normalize_script.main(
            ["--catalog", str(catalog_path), "--matches", str(matches_path), "--raw", str(raw_path), "--apply"]
        )
        assert exit_code == 0
        updated = json.loads(catalog_path.read_text(encoding="utf-8"))
        by_id = {p["id"]: p for p in updated["places"]}

        assert by_id["a"]["area"] == "downtown"
        assert by_id["a"]["latitude"] == 35.1
        assert by_id["a"]["longitude"] == 129.1
        assert by_id["a"]["content_id"] == "111"

        assert by_id["b"]["area"] == "bulguksa"
        assert by_id["b"]["content_id"] == "222"

        assert by_id["c"]["area"] == "bomun"
        assert by_id["c"]["content_id"] == "333"

    def test_null_mapping_changes_only_area(self, k2b_fixture_paths):
        catalog_path, matches_path, raw_path = k2b_fixture_paths
        normalize_script.main(
            ["--catalog", str(catalog_path), "--matches", str(matches_path), "--raw", str(raw_path), "--apply"]
        )
        updated = json.loads(catalog_path.read_text(encoding="utf-8"))
        place_d = next(p for p in updated["places"] if p["id"] == "d")
        assert place_d["area"] == "downtown"
        assert "latitude" not in place_d
        assert "longitude" not in place_d
        assert "content_id" not in place_d

    def test_apply_is_idempotent(self, k2b_fixture_paths):
        catalog_path, matches_path, raw_path = k2b_fixture_paths
        args = ["--catalog", str(catalog_path), "--matches", str(matches_path), "--raw", str(raw_path), "--apply"]
        normalize_script.main(args)
        after_first = catalog_path.read_text(encoding="utf-8")
        normalize_script.main(args)
        after_second = catalog_path.read_text(encoding="utf-8")
        assert after_first == after_second

    def test_other_fields_untouched(self, k2b_fixture_paths):
        catalog_path, matches_path, raw_path = k2b_fixture_paths
        normalize_script.main(
            ["--catalog", str(catalog_path), "--matches", str(matches_path), "--raw", str(raw_path), "--apply"]
        )
        updated = json.loads(catalog_path.read_text(encoding="utf-8"))
        by_id = {p["id"]: p for p in updated["places"]}
        assert by_id["a"]["name"] == "장소A"
        assert by_id["a"]["note_templates"] == ["t"]

    def test_raw_entry_missing_coordinates_stops_with_clear_message(self, tmp_path):
        catalog_path = tmp_path / "gyeongju.json"
        matches_path = tmp_path / "matches.json"
        raw_path = tmp_path / "raw.json"
        _write_json(catalog_path, {"places": [{"id": "a", "area": "시내권", "note_templates": ["t"]}]})
        _write_json(matches_path, {"a": {"content_id": "111"}})
        _write_json(raw_path, {"candidates": [{"contentid": "111", "title": "원자료A"}]})  # 좌표 없음

        with pytest.raises(SystemExit) as exc_info:
            normalize_script.main(["--catalog", str(catalog_path), "--matches", str(matches_path), "--raw", str(raw_path)])
        assert "좌표가 없습니다" in str(exc_info.value)

    def test_place_missing_from_matches_file_stops_with_clear_message(self, tmp_path):
        catalog_path = tmp_path / "gyeongju.json"
        matches_path = tmp_path / "matches.json"
        raw_path = tmp_path / "raw.json"
        _write_json(catalog_path, {"places": [{"id": "a", "area": "시내권", "note_templates": ["t"]}]})
        _write_json(matches_path, {})  # "a"가 없음
        _write_json(raw_path, {"candidates": []})

        with pytest.raises(SystemExit) as exc_info:
            normalize_script.main(["--catalog", str(catalog_path), "--matches", str(matches_path), "--raw", str(raw_path)])
        assert "매핑 파일" in str(exc_info.value)


# --- 4. app/domains/rule_planner/services/constants.py 경주 구역 상수 ------


class TestGyeongjuAreaConstants:
    def test_area_label_ko_has_five_new_gyeongju_entries(self):
        from app.domains.rule_planner.services.constants import AREA_LABEL_KO

        assert AREA_LABEL_KO["downtown"] == "시내권"
        assert AREA_LABEL_KO["bulguksa"] == "불국사"
        assert AREA_LABEL_KO["donghae"] == "동해안"
        assert AREA_LABEL_KO["north"] == "북부(안강·양동)"
        assert AREA_LABEL_KO["west"] == "서부(건천·산내)"
        # bomun은 K2a 이전부터 이미 있던 값 - 이번에 추가하지 않았다.
        assert AREA_LABEL_KO["bomun"] == "보문"

    def test_area_neighbors_by_city_has_gyeongju_entry(self):
        from app.domains.rule_planner.services.constants import AREA_NEIGHBORS_BY_CITY

        gyeongju_neighbors = AREA_NEIGHBORS_BY_CITY["gyeongju"]
        assert gyeongju_neighbors["downtown"] == {"bomun", "west"}
        assert gyeongju_neighbors["bomun"] == {"downtown", "bulguksa", "north"}
        assert gyeongju_neighbors["bulguksa"] == {"bomun", "donghae"}
        assert gyeongju_neighbors["donghae"] == {"bulguksa"}
        assert gyeongju_neighbors["north"] == {"bomun"}
        assert gyeongju_neighbors["west"] == {"downtown"}

    def test_existing_cities_area_neighbors_unchanged(self):
        from app.domains.rule_planner.services.constants import (
            AREA_NEIGHBORS_BY_CITY,
            BUSAN_AREA_NEIGHBORS,
            JEJU_AREA_NEIGHBORS,
            SEOUL_AREA_NEIGHBORS,
        )

        assert AREA_NEIGHBORS_BY_CITY["seoul"] is SEOUL_AREA_NEIGHBORS
        assert AREA_NEIGHBORS_BY_CITY["busan"] is BUSAN_AREA_NEIGHBORS
        assert AREA_NEIGHBORS_BY_CITY["jeju"] is JEJU_AREA_NEIGHBORS

    def test_gyeongju_policy_module_is_registered_but_minimal(self):
        """K2b 시점(요구사항 5)엔 경주 전용 정책 모듈이 없었다 - 소비하는
        곳이 없었기 때문이다. K6(2026.12.14)에서 극단 거리 감점만을 위해
        등록됐으므로, 여기서는 "등록은 됐지만 구역 순서·이웃 보너스 같은
        로직은 추가하지 않았다"는 그 당시 제약의 취지만 확인한다(§22
        참고) - preferred_area_order 등 5개 훅은 extreme_distance_penalty
        와 달리 hasattr 선택적 방식으로 바뀌어(policies/city/__init__.py),
        정의하지 않아도 "정책 없음"과 같은 기본값으로 동작한다."""
        from app.domains.rule_planner.services.policies.city import CITY_POLICIES

        assert "gyeongju" in CITY_POLICIES
        gyeongju_policy = CITY_POLICIES["gyeongju"]
        assert hasattr(gyeongju_policy, "extreme_distance_penalty")
        for unexpected_hook in (
            "preferred_area_order",
            "preferred_area_match_bonus",
            "same_area_continuity_bonus",
            "neighbor_area_bonus",
            "evening_food_bonus",
            "pick_day_area",
        ):
            assert not hasattr(gyeongju_policy, unexpected_hook)
