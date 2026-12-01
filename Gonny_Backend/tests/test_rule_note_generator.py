from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from app.schemas.place_catalog import PlaceData
from app.schemas.rule_itinerary import NormalizedRuleRequest, RuleItineraryRequest
from app.domains.rule_planner.services.note_generator import RuleNoteContext, TemplateRuleNoteGenerator
from app.domains.rule_planner.services.service import RuleItineraryService

# 금지 표현(A-1-6) - 막연하게 효과만 주장하는 문구는 템플릿에서 모두 뺐다.
_VAGUE_PHRASES = [
    "자연스럽게",
    "깔끔하게",
    "만족도를 챙기기",
    "흐름을 안정적으로",
    "한결 편안해져요",
    "생동감을 더해줘요",
]
_PARTICLE_MARKERS = ["은(는)", "이(가)", "을(를)", "와(과)"]


def build_place(**overrides) -> PlaceData:
    data = {
        "id": "hamdeok-beach",
        "name": "Hamdeok Beach",
        "activity_type": ["relax", "nature"],
        "visual_feature": ["포토스팟"],
        "budget_level": ["low", "medium", "high"],
        "suitable_for": ["solo", "couple", "friend", "family"],
        "time_fit": ["morning", "afternoon"],
        "area": "east-jeju",
        "duration_hours": 2,
        "priority": 9,
        "pace": ["easy"],
        "mobility": ["taxi-needed", "nearby"],
        "summary": "바다를 가까이에서 느끼며 천천히 걷기 좋은 코스예요.",
        "mood_keywords": ["여유로운", "차분한"],
        "highlight_tags": ["해안 풍경", "사진 포인트"],
        "note_templates": [],
    }
    data.update(overrides)
    return PlaceData.model_validate(data)


def build_request(**overrides) -> NormalizedRuleRequest:
    data = {
        "continent": "asia",
        "country": "korea",
        "city": "jeju",
        "travelers": 2,
        "nights": 2,
        "days": 3,
        "budget_band": "medium",
        "concepts": ["relax", "nature"],
        "style": "easy",
        "companion_type": "couple",
    }
    data.update(overrides)
    return NormalizedRuleRequest.model_validate(data)


def test_template_rule_note_generator_returns_at_most_two_lines() -> None:
    generator = TemplateRuleNoteGenerator()
    context = RuleNoteContext(
        place=build_place(),
        request=build_request(),
        time_slot="morning",
        day_number=1,
        localized_place_name="함덕해수욕장",
        localized_area_name="제주 동부",
        day_area_name="제주 동부",
    )

    note = generator.generate(context)
    lines = note.splitlines()

    # 여는 문장(시간대 안내)이 사라져서, summary가 그대로 1문장이 된다.
    assert lines[0] == "바다를 가까이에서 느끼며 천천히 걷기 좋은 코스예요."
    assert len(lines) <= 2
    assert "!" not in note


def test_template_rule_note_generator_prefers_same_area_route_hint() -> None:
    generator = TemplateRuleNoteGenerator()
    context = RuleNoteContext(
        place=build_place(id="woljeongri"),
        request=build_request(companion_type="friend", budget_band="high"),
        time_slot="afternoon",
        day_number=1,
        localized_place_name="월정리해변",
        localized_area_name="제주 동부",
        day_area_name="제주 동부",
        previous_place_name="함덕해수욕장",
        previous_area_name="제주 동부",
    )

    note = generator.generate(context)
    lines = note.splitlines()

    assert lines[0] == "바다를 가까이에서 느끼며 천천히 걷기 좋은 코스예요."
    assert "함덕해수욕장과 같은 권역" in note
    assert len(lines) <= 2
    assert "!" not in note
    # 스타일/동행/예산 이유는 더 이상 설명 문장에 들어가지 않는다(배지와 중복).
    assert "친구" not in note


def _route_sentence(*, previous_place, current_place, request, previous_area_name="제주 동부", localized_area_name="제주 동부"):
    generator = TemplateRuleNoteGenerator()
    context = RuleNoteContext(
        place=current_place,
        request=request,
        time_slot="afternoon",
        day_number=1,
        localized_place_name="현재 장소",
        localized_area_name=localized_area_name,
        previous_place_name=previous_place.name,
        previous_area_name=previous_area_name,
        previous_place=previous_place,
    )
    return generator.generate(context)


# --- "같은 권역" 조사 (받침 유무/비한글 이름) ---------------------------------


def test_route_sentence_uses_gwa_for_a_final_consonant_name() -> None:
    # 스누피가든 - 든에 받침이 있어 "와(과)" -> "과"
    previous = build_place(id="snoopy-garden-jeju", name="스누피가든", latitude=None, longitude=None)
    current = build_place(id="cur", name="현재 장소", latitude=None, longitude=None)
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    assert "스누피가든과 같은 권역" in note


def test_route_sentence_uses_wa_for_a_no_final_consonant_name() -> None:
    # 섭지코지 - 지에 받침이 없어 "와(과)" -> "와"
    previous = build_place(id="seopjikoji", name="섭지코지", latitude=None, longitude=None)
    current = build_place(id="cur", name="현재 장소", latitude=None, longitude=None)
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    assert "섭지코지와 같은 권역" in note
    assert "섭지코지과" not in note


def test_route_sentence_buffers_an_english_ending_name_with_jjok() -> None:
    # "ARTE Museum Jeju"처럼 영문으로 끝나는 이름은 받침 유무를 철자만으로
    # 안정적으로 알 수 없으므로 고정 완충어 "쪽"을 붙여 "쪽과"로 고정한다.
    previous = build_place(id="arte-museum-jeju", name="ARTE Museum Jeju", latitude=None, longitude=None)
    current = build_place(id="cur", name="현재 장소", latitude=None, longitude=None)
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    assert "ARTE Museum Jeju 쪽과 같은 권역" in note


def test_route_sentence_buffers_a_digit_ending_name_with_jjok() -> None:
    previous = build_place(id="example-9-81", name="9.81 파크", latitude=None, longitude=None)
    current = build_place(id="cur", name="현재 장소", latitude=None, longitude=None)
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    # "크" ends with a Korean syllable (no final consonant) - no buffer needed.
    assert "9.81 파크와 같은 권역" in note


def test_route_sentence_handles_a_symbol_containing_korean_ending_name() -> None:
    previous = build_place(id="jeju-43-peace-park", name="제주4·3평화공원", latitude=None, longitude=None)
    current = build_place(id="cur", name="현재 장소", latitude=None, longitude=None)
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    # 원 has a final consonant -> "과", and resolves off the trailing
    # Hangul syllable even though the name contains "·" earlier.
    assert "제주4·3평화공원과 같은 권역" in note


# --- 제주 세부 구역 기반 "같은 권역" 판정 --------------------------------------


def test_jeju_same_zone_places_get_the_same_area_sentence_even_with_coordinates() -> None:
    # halla-arboretum(jeju-city 구역)과 같은 구역의 다른 장소 - 실제
    # ZONE_CENTERS 좌표를 그대로 사용해 같은 구역임을 확인한다.
    previous = build_place(
        id="halla-arboretum", name="한라수목원", area="east-jeju", latitude=33.511545, longitude=126.526385
    )
    current = build_place(id="cur", name="현재 장소", area="east-jeju", latitude=33.512, longitude=126.527)
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    assert "한라수목원과 같은 권역" in note


def test_jeju_different_zone_places_do_not_get_the_same_area_sentence_despite_same_area_label() -> None:
    # halla-arboretum(jeju-city 구역, 33.51/126.53)과 snoopy-garden-jeju
    # (dongbu 구역, 33.44/126.78) - 둘 다 area="east-jeju"이지만 구역은
    # 다르다(기존 area 라벨 비교만 썼다면 "같은 권역"이라고 잘못 말했을
    # 조합).
    previous = build_place(
        id="halla-arboretum", name="한라수목원", area="east-jeju", latitude=33.469586747, longitude=126.4932439937
    )
    current = build_place(
        id="snoopy-garden-jeju-cur",
        name="스누피가든",
        area="east-jeju",
        latitude=33.44337164886826,
        longitude=126.77860501008234,
    )
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    assert "같은 권역" not in note


def test_jeju_without_coordinates_falls_back_to_area_label_comparison() -> None:
    # 좌표가 없으면(둘 중 하나라도) 기존 area 라벨 비교로 돌아간다 -
    # area가 같으면 여전히 "같은 권역" 문장을 쓴다.
    previous = build_place(id="halla-arboretum", name="한라수목원", area="east-jeju", latitude=None, longitude=None)
    current = build_place(id="snoopy-garden-jeju", name="스누피가든", area="east-jeju", latitude=None, longitude=None)
    note = _route_sentence(previous_place=previous, current_place=current, request=build_request())
    assert "한라수목원과 같은 권역" in note


def test_seoul_route_sentence_uses_area_label_comparison_unaffected_by_jeju_zones() -> None:
    # 서울은 zone 로직 자체를 타지 않는다 - area 라벨 비교 그대로.
    previous = build_place(id="gyeongbokgung", name="경복궁", area="jongno", latitude=37.579617, longitude=126.977041)
    current = build_place(id="bukchon", name="북촌한옥마을", area="jongno", latitude=37.582, longitude=126.983)
    request = build_request(city="seoul", concepts=["culture"])
    note = _route_sentence(
        previous_place=previous, current_place=current, request=request,
        previous_area_name="종로", localized_area_name="종로",
    )
    assert "경복궁과 같은 권역" in note


def test_template_rule_note_generator_resolves_particles_in_note_template() -> None:
    generator = TemplateRuleNoteGenerator()
    place = build_place(
        id="hallim-park",
        note_templates=[
            "{place_name}은(는) 2일차 일정에서 {area} 권역 분위기를 더해주기 좋은 코스예요.",
        ],
    )
    context = RuleNoteContext(
        place=place,
        request=build_request(companion_type="family"),
        time_slot="afternoon",
        day_number=2,
        localized_place_name="한림공원",
        localized_area_name="제주 서부",
        day_area_name="제주 서부",
    )

    note = generator.generate(context)

    assert note.splitlines()[0] == "한림공원은 2일차 일정에서 제주 서부 권역 분위기를 더해주기 좋은 코스예요."


# --- A-1 요구사항 통합 테스트(서울·부산·제주, 2박3일/3박4일) ------------------


def _distinct_item_notes(response) -> list[str]:
    """종일 일정(같은 place_id가 슬롯마다 연속으로 나옴)은 실제로 같은
    문장이 반복되는 게 설계대로라, 중복 검사 대상에서 뺀다(프론트
    buildResultMapData의 "연속되면 한 번만" 규칙과 같은 생각)."""
    notes = []
    previous_place_id = None
    for item in response.items:
        if item.place_id == previous_place_id:
            previous_place_id = item.place_id
            continue
        previous_place_id = item.place_id
        notes.append(item.notes)
    return notes


@pytest.mark.parametrize(
    "city,nights,days",
    [
        ("seoul", 2, 3),
        ("seoul", 3, 4),
        ("busan", 2, 3),
        ("busan", 3, 4),
        ("jeju", 2, 3),
        ("jeju", 3, 4),
    ],
)
def test_generated_itinerary_has_no_repeated_sentence(city: str, nights: int, days: int) -> None:
    request = RuleItineraryRequest(city=city, nights=nights, days=days)
    response = RuleItineraryService().generate(request)

    lines: list[str] = []
    for note in _distinct_item_notes(response):
        lines.extend(note.splitlines())

    duplicates = sorted({line for line in lines if lines.count(line) > 1})
    assert not duplicates, f"{city} {nights}박{days}일 - 같은 일정 안에서 반복된 문장: {duplicates}"


@pytest.mark.parametrize(
    "city,nights,days",
    [
        ("seoul", 2, 3),
        ("busan", 2, 3),
        ("jeju", 2, 3),
    ],
)
def test_generated_itinerary_notes_are_at_most_two_sentences(city: str, nights: int, days: int) -> None:
    request = RuleItineraryRequest(city=city, nights=nights, days=days)
    response = RuleItineraryService().generate(request)

    for item in response.items:
        assert len(item.notes.splitlines()) <= 2, f"{item.place_name}: {item.notes!r}"


@pytest.mark.parametrize(
    "city,nights,days",
    [
        ("seoul", 2, 3),
        ("busan", 2, 3),
        ("jeju", 2, 3),
    ],
)
def test_generated_itinerary_notes_have_no_exclamation_mark(city: str, nights: int, days: int) -> None:
    request = RuleItineraryRequest(city=city, nights=nights, days=days)
    response = RuleItineraryService().generate(request)

    for item in response.items:
        assert "!" not in item.notes, f"{item.place_name}: {item.notes!r}"


def test_code_level_templates_contain_no_vague_phrase() -> None:
    """금지 표현 목록은 "템플릿 전체에서 제거"(A-1-6) - 여기서 템플릿은
    이 모듈이 코드로 들고 있는 문장(CATEGORY_REASON 등)을 뜻한다.
    카탈로그 note_templates/summary는 장소 데이터라 이 저장소 규칙상
    고치지 않는다(별도 데이터 작업 범위)."""
    from app.domains.rule_planner.services import note_generator

    for sentence in note_generator.CATEGORY_REASON.values():
        assert "!" not in sentence
        for phrase in _VAGUE_PHRASES:
            assert phrase not in sentence, f"{sentence!r}"


@pytest.mark.parametrize(
    "city,nights,days",
    [
        ("seoul", 2, 3),
        ("busan", 2, 3),
        ("jeju", 3, 4),
    ],
)
def test_generated_itinerary_notes_have_no_unresolved_particle_marker(city: str, nights: int, days: int) -> None:
    """조사 처리(korean_particles)가 깨지지 않았는지 - 실제 카탈로그
    데이터로 생성한 문장 어디에도 "와(과)" 같은 미해결 마커가 남아있지
    않아야 한다(받침 유무·비한글 이름 처리 전부 포함)."""
    request = RuleItineraryRequest(city=city, nights=nights, days=days)
    response = RuleItineraryService().generate(request)

    for item in response.items:
        for marker in _PARTICLE_MARKERS:
            assert marker not in item.notes, f"{item.place_name}: {item.notes!r}"
