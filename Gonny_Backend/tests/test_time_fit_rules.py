from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from place_expansion.time_fit_rules import (  # noqa: E402
    build_refit_plan,
    is_facility_culture,
    is_known_night_opening_name,
    resolve_time_fit,
)


# --- is_facility_culture: 분류 코드 -------------------------------------------


def test_facility_codes_are_facility_culture_regardless_of_name():
    assert is_facility_culture(lcls_systm2="HS01", name="아무이름") is True
    assert is_facility_culture(lcls_systm2="HS03", name="아무이름") is True
    assert is_facility_culture(lcls_systm2="VE07", name="아무이름") is True


def test_non_facility_codes_stay_non_facility_even_with_keyword_in_name():
    # 실측 사례: "평창동 미술관 거리"는 VE04(거리·마을)다 - 이름에 "미술관"이
    # 있어도 코드가 "제외"로 판단한 분류면 키워드로 뒤집지 않는다.
    assert is_facility_culture(lcls_systm2="VE04", name="평창동 미술관 거리") is False
    assert is_facility_culture(lcls_systm2="VE06", name="국립미술관 공연장") is False


def test_unreviewed_code_falls_back_to_keyword():
    # EX07처럼 "포함/제외"로 정해두지 않은 코드는 이름 키워드가 보조로 쓰인다.
    assert is_facility_culture(lcls_systm2="EX07", name="K-컬처 스크린(역사박물관)") is True
    assert is_facility_culture(lcls_systm2="EX07", name="곤충식물원") is False


def test_no_code_uses_keyword_only():
    assert is_facility_culture(lcls_systm2=None, name="국립중앙박물관") is True
    assert is_facility_culture(lcls_systm2=None, name="동대문 거리") is False
    assert is_facility_culture(name="") is False


# --- resolve_time_fit ---------------------------------------------------------


def test_resolve_time_fit_forces_morning_afternoon_for_facility():
    assert resolve_time_fit(["afternoon", "evening"], lcls_systm2="HS01", name="종묘") == ["morning", "afternoon"]


def test_resolve_time_fit_keeps_default_for_non_facility():
    assert resolve_time_fit(["afternoon", "evening"], lcls_systm2="VE04", name="거리") == ["afternoon", "evening"]


# --- is_known_night_opening_name ----------------------------------------------


def test_known_night_opening_names_are_flagged():
    assert is_known_night_opening_name("덕수궁 중명전") is True
    assert is_known_night_opening_name("경복궁 건청궁") is True
    assert is_known_night_opening_name("국립중앙박물관") is False


# --- build_refit_plan ----------------------------------------------------------


def _place(**overrides) -> dict:
    base = {"id": "p", "name": "샘플", "content_id": "1", "time_fit": ["afternoon", "evening"]}
    base.update(overrides)
    return base


def test_build_refit_plan_only_includes_changed_places():
    places = [
        _place(id="a", content_id="1", name="국립박물관"),
        _place(id="b", content_id="2", name="동대문 거리"),
    ]
    plan = build_refit_plan(places=places, lcls_by_content_id={"1": "VE07", "2": "VE04"})
    assert [item["id"] for item in plan] == ["a"]
    assert plan[0]["old_time_fit"] == ["afternoon", "evening"]
    assert plan[0]["new_time_fit"] == ["morning", "afternoon"]
    assert plan[0]["lcls_systm2"] == "VE07"


def test_build_refit_plan_without_lcls_map_uses_keyword_only():
    places = [_place(id="a", content_id="1", name="국립박물관")]
    plan = build_refit_plan(places=places)
    assert [item["id"] for item in plan] == ["a"]
    assert plan[0]["lcls_systm2"] is None


def test_build_refit_plan_flags_known_night_opening_names():
    places = [_place(id="a", content_id="1", name="덕수궁")]
    plan = build_refit_plan(places=places, lcls_by_content_id={"1": "HS01"})
    assert plan[0]["night_opening_flag"] is True


def test_build_refit_plan_is_idempotent_when_rerun_after_change():
    place = _place(id="a", content_id="1", name="국립박물관")
    first_plan = build_refit_plan(places=[place], lcls_by_content_id={"1": "VE07"})
    assert first_plan
    place["time_fit"] = first_plan[0]["new_time_fit"]
    second_plan = build_refit_plan(places=[place], lcls_by_content_id={"1": "VE07"})
    assert second_plan == []
