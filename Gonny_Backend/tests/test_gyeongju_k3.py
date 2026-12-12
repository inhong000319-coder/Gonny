"""Gonny 경주 확장 K3 테스트 (2026.12.11~12) - 요구사항 6 중 경주 전용 부분.

도시 공통 메커니즘(apply_already_in_catalog_exclusion, already_in_catalog_
exclusion_enabled 토글, coordinate_overrides)의 테스트는
tests/test_place_expansion_rules_engine.py에 있다(공통 코드 커밋에 포함).

이 파일의 커버리지:
  1. CITY_CONFIGS["gyeongju"]의 K3 추가값(name_exclusion_patterns,
     theme_main_caps 3개, landmark_score_bonus_names/points,
     landmark_checklist).
  2. rules.apply_city_specific_exclusions의 name_exclusion_patterns 동작
     (경주 설정으로 실제 매칭).
  3. 서울·부산·제주 CityConfig가 K3로 바뀌지 않았음을 확인.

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

from test_place_expansion_rules_engine import make_candidate  # noqa: E402


# --- 1·2. CITY_CONFIGS["gyeongju"]의 K3 값 + name_exclusion_patterns 동작 ---


class TestGyeongjuK3Config:
    """K3 시점 값 - K4a(2026.12.12)가 일부 숫자를 바꿔 아래 값은 그
    결과로 갱신했다(새 메커니즘 자체의 테스트는 test_gyeongju_k4a.py)."""

    def test_name_exclusion_patterns(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.name_exclusion_patterns == ("원자력홍보관", "축구공원", "산림환경연구원")

    def test_name_exclusion_pattern_excludes_candidate(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        candidates = [make_candidate(contentid="1", title="경주 원자력홍보관")]
        result = rules.apply_city_specific_exclusions(candidates, cfg)
        assert len(result.excluded) == 1
        assert result.excluded[0]["exclusion_reason"] == "name_exclusion:원자력홍보관"
        assert result.survivors == []

    def test_theme_main_caps_four_entries(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        themes = {cap.theme: cap for cap in cfg.theme_main_caps}
        assert set(themes) == {"gallery_museum", "coastal", "tomb_kiln", "small_park"}
        assert themes["gallery_museum"].cap == 2  # K4a: 5→4→2(대표 2곳은 theme_cap_exempt_names로 분리)
        assert themes["gallery_museum"].keywords == ("미술관", "박물관", "뮤지엄", "전시관")
        assert themes["gallery_museum"].classification_codes == ("VE07",)
        assert themes["coastal"].cap == 6
        assert themes["coastal"].classification_codes == ("NA02",)
        assert themes["tomb_kiln"].cap == 3
        assert themes["tomb_kiln"].keywords == ("왕릉", "고분", "와요지", "능")
        assert themes["small_park"].cap == 3  # K4a 신규
        assert themes["small_park"].classification_codes == ("VE03",)

    def test_landmark_score_bonus(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.landmark_score_bonus_points == 6
        assert len(cfg.landmark_score_bonus_names) == 15  # K4a: 황성공원 추가(14→15)
        assert "경주 오릉" in cfg.landmark_score_bonus_names
        assert "황성공원" in cfg.landmark_score_bonus_names
        assert "경주 월성" not in cfg.landmark_score_bonus_names  # 좌표 보정 전까지 대상 아님

    def test_landmark_checklist_unchanged_by_k4a(self):
        """K4a는 landmark_score_bonus_names에만 황성공원을 추가했고
        landmark_checklist(보고용)는 요구사항에 없어 그대로 뒀다 - 그래서
        K3와 달리 더는 완전한 부분집합 관계가 아니다(황성공원은
        checklist에 없음)."""
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert len(cfg.landmark_checklist) == 20
        assert "황성공원" not in cfg.landmark_checklist
        for extra in ("양남 주상절리군", "경주 남산", "기림사", "경주 월성", "천마총(대릉원)", "경주 서악동 고분군"):
            assert extra in cfg.landmark_checklist


# --- 3. 서울·부산·제주 CityConfig 불변 확인 ----------------------------------


class TestOtherCitiesUnchanged:
    def test_seoul_has_no_k3_additions(self):
        cfg = city_config.CITY_CONFIGS["seoul"]
        assert cfg.name_exclusion_patterns == ()

    def test_busan_has_no_k3_additions(self):
        cfg = city_config.CITY_CONFIGS["busan"]
        assert cfg.name_exclusion_patterns == ()

    def test_jeju_name_exclusion_patterns_unchanged(self):
        """제주는 K3 이전에도 theme_main_caps/landmark_* 값을 썼다(J3/J4) -
        K3가 건드린 필드는 name_exclusion_patterns뿐이므로 그 값만
        비어 있는지 확인한다(다른 필드의 구체적 값은 이 테스트의 책임이
        아니다 - test_place_expansion_jeju_j3/j4.py가 이미 검증한다)."""
        cfg = city_config.CITY_CONFIGS["jeju"]
        assert cfg.name_exclusion_patterns == ()
