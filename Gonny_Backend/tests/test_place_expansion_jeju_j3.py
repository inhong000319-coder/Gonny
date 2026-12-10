"""제주 엔진 선정 품질 보강(J3) 테스트 - 구역 배정 거리 override 적용,
heritage·museum 메인 상한, 이름 공유 군집(shared_name_cluster), 명소
점수 보너스(landmark_score_bonus), 서울·부산 기본값 불변을 검증한다."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from place_expansion import city_config, rules
from place_expansion.city_config import CityConfig, ThemeMainCap

from test_place_expansion_rules_engine import make_candidate


# --- 요구사항 1: area_assignment_distance_km_override ---------------------------


class TestAreaAssignmentDistanceOverride:
    def test_override_value_used_regardless_of_centers(self):
        centers = [
            rules.AreaCenter(area="a", latitude=0.0, longitude=0.0),
            rules.AreaCenter(area="b", latitude=1.0, longitude=1.0),
        ]
        assert rules.compute_area_assignment_distance_km(centers, 22.0) == 22.0

    def test_no_override_falls_back_to_median_based_formula(self):
        centers = [
            rules.AreaCenter(area="a", latitude=0.0, longitude=0.0),
            rules.AreaCenter(area="b", latitude=1.0, longitude=1.0),
        ]
        result = rules.compute_area_assignment_distance_km(centers, None)
        assert result != 22.0

    def test_jeju_config_has_22km_override(self):
        cfg = city_config.get_city_config("jeju")
        assert cfg.area_assignment_distance_km_override == 22.0


# --- 요구사항 3: heritage·museum 메인 상한 ---------------------------------------


class TestHeritageAndMuseumMainCap:
    def _survivors(self, n: int, title_prefix: str, lcls: str = "HS01") -> list[dict]:
        return [
            make_candidate(
                contentid=f"h{i}", title=f"{title_prefix}{i}향교", latitude=33.5, longitude=126.5, lcls_systm2=lcls,
            )
            for i in range(n)
        ]

    def test_heritage_cap_demotes_overflow_to_alternate(self):
        cfg = CityConfig(
            city="testheritage", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            theme_main_caps=(ThemeMainCap("heritage", 2, keywords=("향교", "성지", "환해장성", "진지", "유적", "기념탑")),),
        )
        survivors = self._survivors(4, "서원")
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        heritage_mains = [m for m in outcome.mains if m["contentid"].startswith("h")]
        heritage_alts = [a for a in outcome.alternates if a["contentid"].startswith("h")]
        assert len(heritage_mains) == 2
        assert len(heritage_alts) == 2
        assert all(a["tier_reason"] == "theme_cap_exceeded:heritage" for a in heritage_alts)

    def test_museum_cap_reduced_to_6_demotes_overflow(self):
        cfg = CityConfig(
            city="testmuseum", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            theme_main_caps=(ThemeMainCap("museum", 6, keywords=("박물관", "미술관", "뮤지엄")),),
        )
        survivors = [
            make_candidate(contentid=f"mu{i}", title=f"{i}박물관", latitude=33.5, longitude=126.5, lcls_systm2="VE07")
            for i in range(8)
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        museum_mains = [m for m in outcome.mains if m["contentid"].startswith("mu")]
        assert len(museum_mains) == 6

    def test_jeju_config_has_heritage_cap_6_and_museum_cap_6(self):
        # heritage는 J3에서 5였으나 J4(요구사항 1)에서 classification_codes=
        # ("HS01",)가 추가되며 6으로 올라갔다(§13/§14 변경 이력 참고).
        cfg = city_config.get_city_config("jeju")
        themes = {t.theme: t.cap for t in cfg.theme_main_caps}
        assert themes["heritage"] == 6
        assert themes["museum"] == 6


# --- 요구사항 3: 이름 공유 군집(shared_name_cluster) ------------------------------


class TestCommonPrefixLength:
    def test_identical_prefix_counted(self):
        assert rules.common_prefix_length("금능해수욕장", "금능포구") == 2

    def test_no_shared_prefix_is_zero(self):
        assert rules.common_prefix_length("정물오름", "제주향교") == 0

    def test_fully_identical_strings(self):
        assert rules.common_prefix_length("사라봉", "사라봉") == 3


class TestComputeSharedNameClusterLosers:
    def _annotated(self, items: list[dict]) -> list[dict]:
        for item in items:
            item.setdefault("score", 0)
        return items

    def test_close_same_prefix_cluster_keeps_highest_scorer(self):
        annotated = self._annotated([
            {"contentid": "1", "title": "금능해수욕장", "latitude": 33.40, "longitude": 126.24, "lcls_systm2": "NA02", "score": 8},
            {"contentid": "2", "title": "금능포구", "latitude": 33.401, "longitude": 126.241, "lcls_systm2": "VE04", "score": 9},
            {"contentid": "3", "title": "금능돌담해변길", "latitude": 33.402, "longitude": 126.242, "lcls_systm2": "NA05", "score": 12},
        ])
        losers = rules.compute_shared_name_cluster_losers(
            annotated, ("NA02", "VE04", "NA05"), min_prefix_len=2, distance_km=0.6,
        )
        assert losers == {"1", "2"}

    def test_short_prefix_below_min_len_does_not_cluster(self):
        annotated = self._annotated([
            {"contentid": "1", "title": "정물오름", "latitude": 33.40, "longitude": 126.24, "lcls_systm2": "NA01", "score": 8},
            {"contentid": "2", "title": "정물알오름", "latitude": 33.401, "longitude": 126.241, "lcls_systm2": "NA01", "score": 6},
        ])
        # 공통 접두 "정물"은 2글자뿐이라 min_prefix_len=3을 못 채운다.
        losers = rules.compute_shared_name_cluster_losers(
            annotated, ("NA01",), min_prefix_len=3, distance_km=0.6,
        )
        assert losers == set()

    def test_far_apart_same_prefix_does_not_cluster(self):
        annotated = self._annotated([
            {"contentid": "1", "title": "금능해수욕장", "latitude": 33.40, "longitude": 126.24, "lcls_systm2": "NA02", "score": 8},
            {"contentid": "2", "title": "금능포구", "latitude": 34.40, "longitude": 127.24, "lcls_systm2": "VE04", "score": 9},
        ])
        losers = rules.compute_shared_name_cluster_losers(
            annotated, ("NA02", "VE04"), min_prefix_len=2, distance_km=0.6,
        )
        assert losers == set()

    def test_classification_code_not_in_list_excluded_from_clustering(self):
        annotated = self._annotated([
            {"contentid": "1", "title": "정물오름", "latitude": 33.40, "longitude": 126.24, "lcls_systm2": "NA01", "score": 8},
            {"contentid": "2", "title": "정물알오름랜드", "latitude": 33.401, "longitude": 126.241, "lcls_systm2": "VE02", "score": 6},
        ])
        # "VE02"가 classification_codes에 없으므로 후보 풀에서 애초에 빠진다.
        losers = rules.compute_shared_name_cluster_losers(
            annotated, ("NA01",), min_prefix_len=2, distance_km=0.6,
        )
        assert losers == set()

    def test_empty_classification_codes_is_noop(self):
        annotated = self._annotated([
            {"contentid": "1", "title": "금능해수욕장", "latitude": 33.40, "longitude": 126.24, "lcls_systm2": "NA02", "score": 8},
            {"contentid": "2", "title": "금능포구", "latitude": 33.401, "longitude": 126.241, "lcls_systm2": "VE04", "score": 9},
        ])
        losers = rules.compute_shared_name_cluster_losers(annotated, (), min_prefix_len=2, distance_km=0.6)
        assert losers == set()


class TestSharedNameClusterIntegration:
    def test_cluster_loser_demoted_with_shared_name_cluster_reason(self):
        cfg = CityConfig(
            city="testcluster", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            shared_name_cluster_classification_codes=("NA02", "VE04", "NA05"),
            # compute_score는 title/classification/photo로 실제 점수를 다시
            # 계산하므로(이 테스트에서 넣는 "score" 값은 쓰이지 않는다), 승자를
            # 확정하려면 보너스로 점수 차를 확실히 벌려야 한다.
            landmark_score_bonus_names=("금능돌담해변길",), landmark_score_bonus_points=100,
        )
        survivors = [
            make_candidate(contentid="1", title="금능해수욕장", latitude=33.40, longitude=126.24, lcls_systm2="NA02"),
            make_candidate(contentid="2", title="금능포구", latitude=33.401, longitude=126.241, lcls_systm2="VE04"),
            make_candidate(contentid="3", title="금능돌담해변길", latitude=33.402, longitude=126.242, lcls_systm2="NA05"),
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.40, longitude=126.24)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        main_ids = {m["contentid"] for m in outcome.mains}
        assert main_ids == {"3"}
        losers = {a["contentid"]: a["tier_reason"] for a in outcome.alternates if a["contentid"] in {"1", "2"}}
        assert losers == {"1": "shared_name_cluster", "2": "shared_name_cluster"}

    def test_alternate_only_pattern_checked_before_shared_name_cluster(self):
        """올레 패턴(alternate_only) 후보가 공유 군집에도 걸려도
        tier_reason은 "city_alternate_only_pattern:올레"로 남아야
        alternate_only_pattern_cap(상한) 후처리가 정상 적용된다."""
        cfg = CityConfig(
            city="testorder", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            alternate_only_name_patterns=("올레",),
            shared_name_cluster_classification_codes=("NA01",),
        )
        survivors = [
            make_candidate(contentid="o1", title="제주올레 1코스", latitude=33.50, longitude=126.50, lcls_systm2="NA01"),
            make_candidate(contentid="o2", title="제주올레 2코스", latitude=33.501, longitude=126.501, lcls_systm2="NA01"),
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.50, longitude=126.50)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        reasons = {a["contentid"]: a["tier_reason"] for a in outcome.alternates}
        assert reasons["o1"].startswith("city_alternate_only_pattern:")
        assert reasons["o2"].startswith("city_alternate_only_pattern:")

    def test_jeju_config_shared_name_cluster_fields(self):
        cfg = city_config.get_city_config("jeju")
        assert "NA02" in cfg.shared_name_cluster_classification_codes
        assert cfg.shared_name_cluster_min_prefix_len == 2
        assert cfg.shared_name_cluster_distance_km == 0.6


# --- 요구사항 3: landmark_score_bonus -------------------------------------------


class TestLandmarkScoreBonus:
    def test_matching_name_adds_bonus(self):
        cfg = CityConfig(
            city="testlandmark", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            landmark_score_bonus_names=("사려니숲길",), landmark_score_bonus_points=4,
        )
        assert rules.compute_landmark_score_bonus("사려니숲길", cfg) == 4

    def test_non_matching_name_no_bonus(self):
        cfg = CityConfig(
            city="testlandmark", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            landmark_score_bonus_names=("사려니숲길",),
        )
        assert rules.compute_landmark_score_bonus("관련없는장소", cfg) == 0

    def test_none_city_config_no_bonus(self):
        assert rules.compute_landmark_score_bonus("사려니숲길", None) == 0

    def test_empty_names_tuple_no_bonus(self):
        cfg = CityConfig(city="testempty", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1})
        assert rules.compute_landmark_score_bonus("사려니숲길", cfg) == 0

    def test_bonus_stacks_additively_with_keyword_bonus_in_select_mains(self):
        cfg = CityConfig(
            city="testbonus", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            landmark_score_bonus_names=("대표숲길",), landmark_score_bonus_points=4,
        )
        candidate = make_candidate(contentid="1", title="대표숲길", latitude=33.5, longitude=126.5, lcls_systm2="NA01")
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            [candidate], existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        base_score = rules.compute_score(candidate)
        assert outcome.mains[0]["score"] == base_score + 4

    def test_jeju_config_landmark_score_bonus_names(self):
        cfg = city_config.get_city_config("jeju")
        assert "사려니숲길" in cfg.landmark_score_bonus_names
        assert cfg.landmark_score_bonus_points == 4


# --- 서울·부산 기본값 불변 확인 ---------------------------------------------------


class TestSeoulBusanUnaffectedByJ3Options:
    def test_seoul_and_busan_have_default_j3_options(self):
        for name in ("seoul", "busan"):
            cfg = city_config.get_city_config(name)
            assert cfg.shared_name_cluster_classification_codes == ()
            assert cfg.shared_name_cluster_min_prefix_len == 2
            assert cfg.shared_name_cluster_distance_km == 0.6
            assert cfg.landmark_score_bonus_names == ()
            assert cfg.landmark_score_bonus_points == 4
            assert cfg.area_assignment_distance_km_override is None

    def test_select_mains_with_no_city_config_skips_shared_name_cluster(self):
        survivors = [
            make_candidate(contentid="1", title="금능해수욕장", latitude=33.40, longitude=126.24, lcls_systm2="NA02"),
            make_candidate(contentid="2", title="금능포구", latitude=33.401, longitude=126.241, lcls_systm2="VE04"),
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.40, longitude=126.24)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100,
        )
        assert len(outcome.mains) == 2
