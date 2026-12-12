"""Gonny 경주 확장 K4a 테스트(2026.12.12) - 요구사항 1.

커버리지:
  1. CityConfig.theme_cap_exempt_names(도시 공통 메커니즘, 기본 비어
     있음) - 이름이 목록에 있으면 theme_main_caps 경쟁에서 완전히
     빠진다(상한을 쓰지도 채우지도 않음).
  2. CITY_CONFIGS["gyeongju"]의 K4a 추가/변경값(name_exclusion_patterns
     2개 추가, theme_main_caps에 small_park 신규 + gallery_museum 2로
     조정, theme_cap_exempt_names, landmark_score_bonus_names에
     황성공원 추가).
  3. 서울·부산·제주 theme_cap_exempt_names가 비어 있음(K4a로 영향 없음).

네트워크·실제 .env·DB 접속 없음(요구사항 10과 동일한 제약).
"""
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

from test_place_expansion_rules_engine import make_candidate  # noqa: E402


# --- 1. theme_cap_exempt_names(도시 공통 메커니즘) --------------------------


class TestThemeCapExemptNames:
    def test_default_is_empty(self):
        cfg = CityConfig(
            city="testdefault", ldong_regn_cd="99",
            bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
        )
        assert cfg.theme_cap_exempt_names == ()

    def test_exempt_name_bypasses_cap_without_consuming_it(self):
        """상한 1인 테마에 이름이 같은 후보 3개가 있을 때, 그중 하나를
        exempt로 지정하면 그 후보는 상한과 무관하게 메인이 되고, 상한
        자체는 다른 두 후보의 경쟁에만 쓰인다(1곳 메인 + exempt 1곳 =
        총 메인 2곳, 나머지 1곳만 대안)."""
        cfg = CityConfig(
            city="testexempt", ldong_regn_cd="99",
            bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            theme_main_caps=(ThemeMainCap("museum_test", 1, classification_codes=("VE07",)),),
            theme_cap_exempt_names=("대표박물관",),
        )
        survivors = [
            make_candidate(contentid="e1", title="대표박물관", latitude=0.5, longitude=0.5, lcls_systm2="VE07"),
            make_candidate(contentid="e2", title="사설박물관1", latitude=0.5, longitude=0.5, lcls_systm2="VE07"),
            make_candidate(contentid="e3", title="사설박물관2", latitude=0.5, longitude=0.5, lcls_systm2="VE07"),
        ]
        centers = [rules.AreaCenter(area="area", latitude=0.5, longitude=0.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        main_ids = {m["contentid"] for m in outcome.mains}
        alt_ids = {a["contentid"] for a in outcome.alternates}
        assert "e1" in main_ids  # exempt 후보는 상한과 무관하게 메인
        assert len(main_ids & {"e2", "e3"}) == 1  # 상한 1 때문에 둘 중 하나만
        assert len(alt_ids & {"e2", "e3"}) == 1

    def test_non_exempt_name_still_limited_by_cap(self):
        cfg = CityConfig(
            city="testnoexempt", ldong_regn_cd="99",
            bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            theme_main_caps=(ThemeMainCap("museum_test", 1, classification_codes=("VE07",)),),
            theme_cap_exempt_names=("다른이름",),
        )
        survivors = [
            make_candidate(contentid="n1", title="사설박물관1", latitude=0.5, longitude=0.5, lcls_systm2="VE07"),
            make_candidate(contentid="n2", title="사설박물관2", latitude=0.5, longitude=0.5, lcls_systm2="VE07"),
        ]
        centers = [rules.AreaCenter(area="area", latitude=0.5, longitude=0.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        assert len(outcome.mains) == 1
        assert len(outcome.alternates) == 1
        assert outcome.alternates[0]["tier_reason"] == "theme_cap_exceeded:museum_test"


# --- 2. CITY_CONFIGS["gyeongju"]의 K4a 값 ------------------------------------


class TestGyeongjuK4aConfig:
    def test_name_exclusion_patterns_includes_k4a_additions(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert "축구공원" in cfg.name_exclusion_patterns
        assert "산림환경연구원" in cfg.name_exclusion_patterns

    def test_name_exclusion_excludes_soccer_park_and_research_institute(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        candidates = [
            make_candidate(contentid="1", title="경주축구공원"),
            make_candidate(contentid="2", title="경상북도 산림환경연구원"),
        ]
        result = rules.apply_city_specific_exclusions(candidates, cfg)
        reasons = {c["contentid"]: c["exclusion_reason"] for c in result.excluded}
        assert reasons["1"] == "name_exclusion:축구공원"
        assert reasons["2"] == "name_exclusion:산림환경연구원"
        assert result.survivors == []

    def test_small_park_theme_cap(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        small_park = next(t for t in cfg.theme_main_caps if t.theme == "small_park")
        assert small_park.cap == 3
        assert small_park.classification_codes == ("VE03",)

    def test_gallery_museum_cap_lowered_to_two(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        gallery_museum = next(t for t in cfg.theme_main_caps if t.theme == "gallery_museum")
        assert gallery_museum.cap == 2

    def test_theme_cap_exempt_names(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.theme_cap_exempt_names == ("황룡사역사문화관", "경주쪽샘유적발굴관")

    def test_landmark_score_bonus_includes_hwangseong_park(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert "황성공원" in cfg.landmark_score_bonus_names


# --- 3. 서울·부산·제주 영향 없음 ---------------------------------------------


class TestOtherCitiesThemeCapExemptUnchanged:
    def test_seoul_busan_jeju_have_empty_theme_cap_exempt_names(self):
        for city in ("seoul", "busan", "jeju"):
            cfg = city_config.CITY_CONFIGS[city]
            assert cfg.theme_cap_exempt_names == ()
