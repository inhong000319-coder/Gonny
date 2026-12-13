"""Gonny 경주 확장 K4b 테스트(2026.12.12) - 요구사항 2.

경주만의 도시별 예외(CityConfig.name_exclusion_patterns)로 K3/K4a에서
추가했던 "원자력홍보관"·"축구공원"·"산림환경연구원" 3개 이름 패턴을, K4b가
공통 EXCLUDE_NAME_PATTERNS(rules.py)로 옮겼다 - 비관광 시설 제외는 성격상
이미 거기 있는 다른 항목(근린공원·체육공원·배수지 등)과 같은 공통 규칙이지
경주만의 예외가 아니라는 판단(K4b 요구사항 2).

경주 설정 쪽("더는 name_exclusion_patterns에 없다")은
test_gyeongju_k3.py/test_gyeongju_k4a.py가 이미 검증한다 - 여기서는 "공통
쪽으로 옮겨진 뒤에도 R1(apply_r1_exclusions) 단계에서 도시와 무관하게
여전히 제외되는지"만 검증한다(옮기기 전에는 경주 전용
apply_city_specific_exclusions를 거쳐야만 제외됐지만, 옮긴 뒤에는 모든
도시가 거치는 공통 경로에서 제외된다는 점이 핵심 차이).

이동 전후 서울·부산·제주 엔진 결과가 완전히 같다는 것(요구사항 2의 영향
없음 확인)은 코드로 재현하기 어려운 실제 raw 파일 비교라 테스트가 아니라
세션 응답에서 보고한다.

네트워크·실제 .env·DB 접속 없음.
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

from place_expansion import rules

from test_place_expansion_rules_engine import make_candidate  # noqa: E402

MOVED_PATTERNS = ("원자력홍보관", "축구공원", "산림환경연구원")


class TestMovedPatternsAreNowCommon:
    def test_all_three_patterns_are_in_common_list(self):
        for pattern in MOVED_PATTERNS:
            assert pattern in rules.EXCLUDE_NAME_PATTERNS

    def test_each_pattern_excludes_via_common_r1_regardless_of_city(self):
        """apply_r1_exclusions는 city 인자를 받지 않는다 - 공통 경로이므로
        어떤 도시의 후보든 이름에 패턴이 있으면 똑같이 제외돼야 한다."""
        for pattern in MOVED_PATTERNS:
            candidate = make_candidate(contentid="1", title=f"테스트 {pattern} 이름")
            result = rules.apply_r1_exclusions([candidate])
            assert result.survivors == []
            assert len(result.excluded) == 1
            assert result.excluded[0]["exclusion_reason"] == f"name_pattern:{pattern}"

    def test_force_include_releases_moved_patterns_like_any_other_name_pattern(self):
        """옮기기 전/후 모두 "name_pattern:*" 제외 사유는 force_include로
        풀린다(원래부터 공통 R1의 일반 규칙) - 옮긴 뒤에도 이 성질이
        그대로 유지되는지 확인."""
        candidate = make_candidate(contentid="42", title="경주 원자력홍보관")
        result = rules.apply_r1_exclusions([candidate], force_include=frozenset({"42"}))
        assert result.excluded == []
        assert len(result.survivors) == 1

    def test_unrelated_title_is_not_excluded_by_moved_patterns(self):
        candidate = make_candidate(contentid="1", title="경주 동궁과 월지")
        result = rules.apply_r1_exclusions([candidate])
        assert result.excluded == []
        assert len(result.survivors) == 1
