"""제주 신규 후보 분류별 메인 상한(J4) 테스트 - ThemeMainCap에 추가한
classification_codes 매칭(이름 키워드와 무관하게 분류 코드 전체에 상한을
건다)과 제주 전용 heritage(HS01, 6)·village_ve04(VE04, 3) 설정, 서울·
부산 기본값 불변을 검증한다."""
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


class TestMatchThemeMainCapByClassificationCode:
    def test_classification_code_match_regardless_of_title(self):
        theme = ThemeMainCap("heritage_test", 3, classification_codes=("HS01",))
        item = make_candidate(contentid="1", title="아무이름", lcls_systm2="HS01")
        assert rules.match_theme_main_cap(item, (theme,)) is theme

    def test_classification_code_not_in_list_falls_through_to_keyword(self):
        classification_theme = ThemeMainCap("heritage_test", 3, classification_codes=("HS01",))
        keyword_theme = ThemeMainCap("market", 2, keywords=("시장",))
        item = make_candidate(contentid="1", title="동문시장", lcls_systm2="SH06")
        matched = rules.match_theme_main_cap(item, (classification_theme, keyword_theme))
        assert matched is keyword_theme

    def test_no_match_returns_none(self):
        theme = ThemeMainCap("heritage_test", 3, classification_codes=("HS01",))
        item = make_candidate(contentid="1", title="아무이름", lcls_systm2="NA01")
        assert rules.match_theme_main_cap(item, (theme,)) is None

    def test_earlier_tuple_theme_wins_on_double_match(self):
        first = ThemeMainCap("first", 3, classification_codes=("HS01",))
        second = ThemeMainCap("second", 3, keywords=("유적",))
        item = make_candidate(contentid="1", title="무슨유적", lcls_systm2="HS01")
        assert rules.match_theme_main_cap(item, (first, second)) is first


class TestClassificationCodeMainCapIntegration:
    def test_hs01_cap_demotes_overflow_regardless_of_keyword(self):
        """제목에 heritage 키워드가 전혀 없는 HS01 후보("모충사"류)도
        classification_codes 매칭으로 같은 상한에 걸려야 한다."""
        cfg = CityConfig(
            city="tesths01", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            theme_main_caps=(ThemeMainCap("heritage", 2, classification_codes=("HS01",)),),
        )
        survivors = [
            make_candidate(contentid=f"h{i}", title=f"무명사{i}", latitude=33.5, longitude=126.5, lcls_systm2="HS01")
            for i in range(4)
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        heritage_mains = [m for m in outcome.mains if m["contentid"].startswith("h")]
        heritage_alts = [a for a in outcome.alternates if a["contentid"].startswith("h")]
        assert len(heritage_mains) == 2
        assert len(heritage_alts) == 2
        assert all(a["tier_reason"] == "theme_cap_exceeded:heritage" for a in heritage_alts)

    def test_village_ve04_cap_demotes_overflow(self):
        cfg = CityConfig(
            city="testve04", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            theme_main_caps=(ThemeMainCap("village_ve04", 3, classification_codes=("VE04",)),),
        )
        survivors = [
            make_candidate(contentid=f"v{i}", title=f"어느마을{i}", latitude=33.5, longitude=126.5, lcls_systm2="VE04")
            for i in range(7)
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        village_mains = [m for m in outcome.mains if m["contentid"].startswith("v")]
        village_alts = [a for a in outcome.alternates if a["contentid"].startswith("v")]
        assert len(village_mains) == 3
        assert len(village_alts) == 4
        assert all(a["tier_reason"] == "theme_cap_exceeded:village_ve04" for a in village_alts)


class TestJejuConfigJ4Caps:
    def test_jeju_heritage_cap_is_6_with_hs01_classification_code(self):
        cfg = city_config.get_city_config("jeju")
        heritage = next(t for t in cfg.theme_main_caps if t.theme == "heritage")
        assert heritage.cap == 6
        assert "HS01" in heritage.classification_codes

    def test_jeju_has_village_ve04_cap_3(self):
        cfg = city_config.get_city_config("jeju")
        village = next(t for t in cfg.theme_main_caps if t.theme == "village_ve04")
        assert village.cap == 3
        assert village.classification_codes == ("VE04",)


class TestSeoulBusanUnaffectedByJ4Caps:
    def test_seoul_and_busan_have_empty_theme_main_caps(self):
        for name in ("seoul", "busan"):
            cfg = city_config.get_city_config(name)
            assert cfg.theme_main_caps == ()

    def test_default_theme_main_cap_has_empty_classification_codes(self):
        theme = ThemeMainCap("market", 2, keywords=("시장",))
        assert theme.classification_codes == ()
