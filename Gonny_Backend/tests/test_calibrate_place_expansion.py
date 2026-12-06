"""scripts/calibrate_place_expansion.py의 정밀도 지표 계산 단위 테스트 -
git·busan.json 접근 없이 compute_precision_metrics(요구사항 1)만 검증한다."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pytest

import calibrate_place_expansion as cal


class TestPrecisionMetrics:
    def test_no_human_data_excluded_from_denominator(self):
        # 엔진 메인 3개 중 1개("3")는 사람 판정 자체가 없다
        # (human_approved_ids에 없음) - 기본 지표(v2)의 분모에서 빠져야
        # 한다(요구사항 1). 레거시(v1)는 그대로 분모에 섞인다.
        metrics = cal.compute_precision_metrics(
            engine_main_ids={"1", "2", "3"},
            human_main_ids={"1"},
            human_approved_ids={"1", "2"},
            new_main_target=10,
        )
        assert metrics["precision_strict_v2"] == 0.5  # 1 / {"1","2"} 중 사람 메인 1개
        assert metrics["precision_strict_legacy_v1"] == pytest.approx(1 / 3)
        assert metrics["engine_main_no_human_data"] == {"3"}

    def test_precision_is_none_when_no_engine_main(self):
        metrics = cal.compute_precision_metrics(
            engine_main_ids=set(), human_main_ids={"1"}, human_approved_ids={"1"}, new_main_target=10,
        )
        assert metrics["precision_strict_v2"] is None
        assert metrics["precision_strict_legacy_v1"] is None

    def test_precision_v2_is_none_when_all_engine_main_have_no_human_data(self):
        # 엔진 메인은 있지만 전부 "사람 판정 없음"이면 v2는 계산 불가(None)
        # 지만 v1(레거시)은 분모에 섞어 0으로 계산한다 - 왜곡의 실제 예시.
        metrics = cal.compute_precision_metrics(
            engine_main_ids={"1"}, human_main_ids=set(), human_approved_ids=set(), new_main_target=10,
        )
        assert metrics["precision_strict_v2"] is None
        assert metrics["precision_strict_legacy_v1"] == 0.0
        assert metrics["engine_main_no_human_data"] == {"1"}

    def test_main_recall_capped_denominator_uses_min(self):
        metrics = cal.compute_precision_metrics(
            engine_main_ids={"1", "2"}, human_main_ids={"1", "2", "3", "4"},
            human_approved_ids={"1", "2", "3", "4"}, new_main_target=3,
        )
        assert metrics["main_recall_capped_denominator"] == 3
        assert metrics["main_recall_capped"] == pytest.approx(2 / 3)
