"""Gonny 경주 확장 K9 테스트(2026.12.15) - 요구사항 1.

경주 기존 11곳의 activity_type을 옛 영어 코드에서 다른 도시와 같은 한글
어휘로 바꾼 결과(scripts/convert_gyeongju_legacy_activity_type.py)를
확인한다. 변환 자체는 이미 app/data/destinations/gyeongju.json에
반영돼 있으므로, 이 테스트는 카탈로그 값과 PlaceData가 파생하는 값
(concept_tags·is_activity_candidate)을 직접 확인한다.

네트워크·실제 .env·DB 접속 없음.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.destination_catalog.schemas import PlaceData

EXPECTED_ACTIVITY_TYPE_BY_ID = {
    "daereungwon": ["문화·역사"],
    "cheomseongdae": ["문화·역사"],
    "hwangridan-gil": ["미식", "쇼핑"],
    "donggung-wolji": ["문화·역사", "휴양·힐링"],
    "woljeonggyo": ["문화·역사", "휴양·힐링"],
    "bulguksa": ["문화·역사"],
    "seokguram": ["문화·역사", "자연·트레킹"],
    "bomun-lake": ["휴양·힐링", "자연·트레킹"],
    "gyeongju-world": ["액티비티"],
    "gyeongju-museum": ["문화·역사"],
    "gyeongju-gyochon": ["문화·역사", "미식"],
}


def _load_gyeongju_places() -> list[dict]:
    path = PROJECT_ROOT / "app" / "data" / "destinations" / "gyeongju.json"
    return json.loads(path.read_text(encoding="utf-8"))["places"]


def test_legacy_eleven_places_have_korean_vocabulary_activity_type() -> None:
    places_by_id = {p["id"]: p for p in _load_gyeongju_places()}
    for place_id, expected in EXPECTED_ACTIVITY_TYPE_BY_ID.items():
        assert places_by_id[place_id]["activity_type"] == expected, place_id


def test_no_legacy_sightseeing_code_remains_among_the_eleven() -> None:
    places_by_id = {p["id"]: p for p in _load_gyeongju_places()}
    for place_id in EXPECTED_ACTIVITY_TYPE_BY_ID:
        assert "sightseeing" not in places_by_id[place_id]["activity_type"], place_id


def test_is_activity_candidate_unchanged_by_the_vocabulary_switch() -> None:
    """두 식당류 장소(황리단길·교촌한옥마을)는 meal_eligible=False라 여전히
    활동 후보이고, 나머지 9곳은 애초에 food가 아니라 여전히 활동 후보다 -
    어휘 전환으로 is_activity_candidate 판정이 바뀐 곳은 없다."""
    places_by_id = {p["id"]: p for p in _load_gyeongju_places()}
    for place_id in EXPECTED_ACTIVITY_TYPE_BY_ID:
        place = PlaceData(**places_by_id[place_id])
        assert place.is_activity_candidate is True, place_id


def test_meal_eligible_unchanged_by_the_vocabulary_switch() -> None:
    places_by_id = {p["id"]: p for p in _load_gyeongju_places()}
    assert places_by_id["hwangridan-gil"]["meal_eligible"] is False
    assert places_by_id["gyeongju-gyochon"]["meal_eligible"] is False
    for place_id in EXPECTED_ACTIVITY_TYPE_BY_ID:
        if place_id in {"hwangridan-gil", "gyeongju-gyochon"}:
            continue
        place = PlaceData(**places_by_id[place_id])
        assert place.meal_eligible is True, place_id


def test_concept_tags_food_and_activity_detection_unaffected() -> None:
    """concept_tags는 activity_type_codes(ACTIVITY_TYPE_CODE_MAP으로 역매핑)를
    쓰므로, 옛 영어 코드든 새 한글 어휘든 같은 영어 코드로 귀결돼야 한다."""
    places_by_id = {p["id"]: p for p in _load_gyeongju_places()}
    food_places = {"hwangridan-gil", "gyeongju-gyochon"}
    activity_places = {"gyeongju-world"}
    for place_id in EXPECTED_ACTIVITY_TYPE_BY_ID:
        place = PlaceData(**places_by_id[place_id])
        assert ("food" in place.concept_tags) == (place_id in food_places), place_id
        assert ("activity" in place.concept_tags) == (place_id in activity_places), place_id
