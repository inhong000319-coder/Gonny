"""Gonny 경주 확장 K4a 테스트(2026.12.12) - 요구사항 1.

K4b(2026.12.12)가 CITY_CONFIGS["gyeongju"]의 메인 구성 손질(theme_main_
caps·theme_cap_exempt_names·landmark_score_bonus_names/_points)을 전부
제거했다 - 측정 근거 없이 "메인 목록이 어색해 보인다"는 판단으로 넣은
값들이었기 때문(K4b 요구사항 1). 아래 TestGyeongjuK4aConfig는 K4a 시점
값을 더는 단언할 수 없어, "K4b가 제거해 기본값으로 돌아갔다"로 갱신했다
(파일·테스트 함수 자체는 지우지 않는다).

커버리지:
  1. CityConfig.theme_cap_exempt_names(도시 공통 메커니즘, 기본 비어
     있음) - 이름이 목록에 있으면 theme_main_caps 경쟁에서 완전히
     빠진다(상한을 쓰지도 채우지도 않음). 이 메커니즘 자체는 K4b에서도
     지우지 않았다(CityConfig 필드 정의만 남기고 경주에서만 안 씀).
  2. CITY_CONFIGS["gyeongju"]가 K4b 이후 이 값들을 기본값으로 갖는지.
  3. 서울·부산·제주 theme_cap_exempt_names가 비어 있음(K4a·K4b로 영향 없음).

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
    """K4a가 추가했던 값들은 K4b가 전부 제거했다(요구사항 1) - 이름 제외
    패턴 3개는 공통 EXCLUDE_NAME_PATTERNS로 옮겨져 이제 경주 설정
    자체에는 없다(test_gyeongju_k4b.py가 공통 쪽에서 검증)."""

    def test_name_exclusion_patterns_now_empty_after_k4b(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.name_exclusion_patterns == ()

    def test_theme_main_caps_now_empty_after_k4b(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.theme_main_caps == ()

    def test_theme_cap_exempt_names_now_empty_after_k4b(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.theme_cap_exempt_names == ()

    def test_landmark_score_bonus_names_now_empty_after_k4b(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.landmark_score_bonus_names == ()
        assert cfg.landmark_score_bonus_points == 4  # 기본값으로 복귀

    def test_landmark_checklist_kept_as_report_only(self):
        """landmark_checklist(보고용)는 K4b 요구사항에 없어 그대로 뒀다."""
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert len(cfg.landmark_checklist) == 20


# --- 3. 서울·부산·제주 영향 없음 ---------------------------------------------


class TestOtherCitiesThemeCapExemptUnchanged:
    def test_seoul_busan_jeju_have_empty_theme_cap_exempt_names(self):
        for city in ("seoul", "busan", "jeju"):
            cfg = city_config.CITY_CONFIGS[city]
            assert cfg.theme_cap_exempt_names == ()
