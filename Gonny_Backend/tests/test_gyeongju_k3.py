"""Gonny 경주 확장 K3 테스트 (2026.12.11~12) - 요구사항 6 중 경주 전용 부분.

도시 공통 메커니즘(apply_already_in_catalog_exclusion, already_in_catalog_
exclusion_enabled 토글, coordinate_overrides)의 테스트는
tests/test_place_expansion_rules_engine.py에 있다(공통 코드 커밋에 포함).

K4b(2026.12.12)가 이 파일이 검증하던 값 대부분을 제거/이동했다 -
theme_main_caps 3개·landmark_score_bonus_*는 제거(기본값 복귀,
test_gyeongju_k4a.py에서 검증), name_exclusion_patterns 3개는 공통
EXCLUDE_NAME_PATTERNS로 이동(이 파일에서 "이제 비어 있음"으로 갱신).
landmark_checklist(보고용)만 K3 그대로 남아 있다.

이 파일의 커버리지(K4b 이후):
  1. CITY_CONFIGS["gyeongju"]가 K4b로 name_exclusion_patterns/
     theme_main_caps/landmark_score_bonus_*를 더는 갖지 않음.
  2. landmark_checklist(보고용)는 K3 그대로 20곳.
  3. 서울·부산·제주 CityConfig가 K3로 바뀌지 않았음을 확인(K4b로도 영향
     없음 - name_exclusion_patterns는 세 도시 모두 K3 이전부터 이미
     빈 값이었다).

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
    """K3 시점 값 - K4b(2026.12.12)가 name_exclusion_patterns를 공통으로
    옮기고 theme_main_caps·landmark_score_bonus_*를 제거했다(새 상태는
    test_gyeongju_k4a.py가 검증). 이 클래스는 "K4b 이후 더는 이 값들을
    경주 설정에서 갖지 않는다"로 갱신했다."""

    def test_name_exclusion_patterns_moved_to_common_by_k4b(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.name_exclusion_patterns == ()

    def test_name_exclusion_pattern_still_excludes_via_common_r1(self):
        """경주 설정 자체에는 이제 이름 제외 패턴이 없지만, 공통
        EXCLUDE_NAME_PATTERNS(rules.py)로 옮겨졌으므로 R1
        (apply_r1_exclusions) 단계에서는 여전히 제외된다 - 경주 전용
        apply_city_specific_exclusions가 아니라 모든 도시가 거치는
        공통 경로다."""
        candidates = [make_candidate(contentid="1", title="경주 원자력홍보관")]
        result = rules.apply_r1_exclusions(candidates)
        assert result.survivors == []
        assert len(result.excluded) == 1
        assert result.excluded[0]["exclusion_reason"] == "name_pattern:원자력홍보관"

    def test_theme_main_caps_removed_by_k4b(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.theme_main_caps == ()

    def test_landmark_score_bonus_removed_by_k4b(self):
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert cfg.landmark_score_bonus_points == 4  # 기본값
        assert cfg.landmark_score_bonus_names == ()

    def test_landmark_checklist_unchanged_by_k4a_and_k4b(self):
        """landmark_checklist(보고용)는 K4a·K4b 어느 쪽 요구사항에도 없어
        K3 그대로 20곳이다."""
        cfg = city_config.CITY_CONFIGS["gyeongju"]
        assert len(cfg.landmark_checklist) == 20
        for extra in (
            "경주 오릉", "양남 주상절리군", "경주 남산", "기림사",
            "경주 월성", "천마총(대릉원)", "경주 서악동 고분군",
        ):
            assert extra in cfg.landmark_checklist
        assert "황성공원" not in cfg.landmark_checklist  # K4a가 landmark_score_bonus_names에만 추가했었음(checklist는 아님)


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
