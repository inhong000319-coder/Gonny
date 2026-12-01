from __future__ import annotations

import re
from dataclasses import dataclass

from app.domains.destination_catalog.schemas import PlaceData
from app.domains.rule_planner.schemas import NormalizedRuleRequest

from .korean_particles import resolve_particles
from .policies.city import jeju_zones


# 장소 성향(스타일/동행/예산) 이유는 더 이상 설명 문장에 쓰지 않는다 -
# 화면의 추천 이유 배지가 이미 보여주고 있어 중복이었다(A-1-1).
CATEGORY_REASON = {
    "sightseeing": "도시의 대표적인 분위기를 가장 먼저 느끼기 좋은 장소예요.",
    "culture": "그 지역만의 결이나 분위기를 조금 더 또렷하게 느낄 수 있어요.",
    "food": "식사나 간식 자체가 일정의 재미가 되기 좋은 코스예요.",
    "shopping": "구경하는 재미가 있어서 일정 분위기를 바꿔주기 좋아요.",
    "relax": "번잡하지 않게 쉴 수 있는 장소예요.",
    "nature": "도시적인 장면 사이에서 풍경으로 숨을 돌리기 좋아요.",
    "photo": "사진이 잘 나오는 장소예요.",
    "activity": "직접 체험할 거리가 있는 장소예요.",
    "nightlife": "저녁 이후 분위기를 살리기에 잘 맞는 편이에요.",
    "family": "연령대가 달라도 함께 둘러보기 편한 코스예요.",
}


@dataclass(frozen=True)
class RuleNoteContext:
    place: PlaceData
    request: NormalizedRuleRequest
    time_slot: str
    day_number: int
    localized_place_name: str
    localized_area_name: str
    day_area_name: str | None = None
    previous_place_name: str | None = None
    previous_area_name: str | None = None
    # Raw previous-slot PlaceData (coordinates included) - used only to
    # resolve a finer-grained Jeju zone for the "같은 권역" check below
    # (see _is_same_route_area). None for the day's first slot, same as
    # previous_place_name/previous_area_name.
    previous_place: PlaceData | None = None
    # 본 일정(전체 일차) 안에서 이미 고른 문장을 모아두는 집합 - 같은
    # 문장이 두 번 나오지 않게 한다(A-1-3). 호출부가 하나의 set()을
    # 만들어 그 일정의 모든 장소에 같은 객체를 넘겨야 누적된다(frozen
    # dataclass라도 set 내용물 자체는 바꿀 수 있다). None이면(식사
    # 추천·대안 경로) 중복 검사 없이 기존처럼 동작한다 - 이 두 경로는
    # 같은 화면에 접혀 있거나 별도 카드라 중복 검사 대상이 아니다.
    used_template_keys: set[str] | None = None


class BaseRuleNoteGenerator:
    def generate(self, context: RuleNoteContext) -> str:
        raise NotImplementedError


class TemplateRuleNoteGenerator(BaseRuleNoteGenerator):
    def generate(self, context: RuleNoteContext) -> str:
        full_day_note = self._build_full_day_note(context)
        if full_day_note:
            return full_day_note

        lead = self._build_lead_sentence(context)
        route = self._build_route_sentence(context)
        lines = [self._polish_sentence(sentence) for sentence in (lead, route) if sentence]
        return "\n".join(lines)

    def _build_full_day_note(self, context: RuleNoteContext) -> str:
        if not context.place.full_day_recommended:
            return ""

        custom_lines = context.place.full_day_notes.get(context.time_slot, [])
        if not custom_lines:
            return ""

        # 최대 2문장(A-1-7) - 과거엔 4줄 미만이면 포기하고 일반 문장으로
        # 넘어갔지만, 2줄로 줄인 지금은 1줄만 있어도 그대로 쓴다.
        polished = [self._polish_sentence(line) for line in custom_lines[:2] if line]
        if not polished:
            return ""

        return "\n".join(polished)

    def _build_lead_sentence(self, context: RuleNoteContext) -> str:
        """1문장(필수) - 이 장소가 무엇이고 왜 좋은지. 장소 고유 정보
        (note_templates, summary, highlight_tags, mood_keywords) 우선,
        전부 없으면 분류 기반 문장, 그것도 없으면 지역 기반 기본 문장."""
        templates = context.place.note_templates or []
        if templates:
            formatted = [
                template.format(
                    place_name=context.localized_place_name,
                    area=context.localized_area_name,
                    day_number=context.day_number,
                    time_slot=context.time_slot,
                )
                for template in templates
            ]
            picked = self._pick_unused(formatted, context, offset=0)
            if picked:
                return picked

        summary = self._normalize_summary(context.place.summary)
        if summary:
            claimed = self._claim(summary, context)
            if claimed:
                return claimed

        tags = [self._polish_fragment(tag) for tag in context.place.highlight_tags or [] if tag]
        if tags:
            tag_sentences = [f"{tag} 같은 특징이 있는 장소예요." for tag in tags]
            picked = self._pick_unused(tag_sentences, context, offset=1)
            if picked:
                return picked

        moods = [self._polish_fragment(tag) for tag in context.place.mood_keywords or [] if tag]
        if moods:
            mood_sentences = [f"{mood} 분위기가 있는 장소예요." for mood in moods]
            picked = self._pick_unused(mood_sentences, context, offset=2)
            if picked:
                return picked

        category_reason = self._build_category_sentence(context)
        if category_reason:
            claimed = self._claim(category_reason, context)
            if claimed:
                return claimed

        # 위 후보가 전부 소진됐을 때만 쓰는 마지막 기본 문장 - 1문장은
        # 반드시 있어야 하므로 중복 검사에 걸려도 그냥 돌려준다(이 마지막
        # 보루까지 막히는 경우는 아주 드물다).
        fallback = f"{context.localized_area_name}에서 들러볼 만한 장소예요."
        return self._claim(fallback, context) or fallback

    def _build_route_sentence(self, context: RuleNoteContext) -> str:
        """2문장(선택) - 이 일정에서의 동선 맥락. 실제로 연결되는 정보가
        있을 때만 넣고, 없으면 생략한다(A-1-1)."""
        candidate = ""
        if context.previous_place_name and self._is_same_route_area(context):
            subject = self._route_sentence_subject(context.previous_place_name)
            candidate = f"{subject}와(과) 같은 권역이라 이동이 짧아요."
        elif "walkable" in context.place.mobility and context.previous_place_name:
            candidate = f"{context.previous_place_name}에서 걸어서 이동할 수 있어요."
        elif "nearby" in context.place.mobility and context.day_area_name:
            candidate = f"{context.day_area_name} 안에서 묶어 다니기 좋아요."

        if not candidate:
            return ""
        return self._claim(candidate, context)

    def _build_category_sentence(self, context: RuleNoteContext) -> str:
        for category in context.place.concept_tags:
            if category in CATEGORY_REASON:
                return CATEGORY_REASON[category]
        return ""

    def _normalize_summary(self, summary: str) -> str:
        cleaned = summary.strip().rstrip(".!")
        if not cleaned:
            return ""
        if self._looks_korean(cleaned):
            return self._polish_sentence(cleaned)
        return ""

    def _polish_sentence(self, text: str) -> str:
        sentence = text.strip()
        if not sentence:
            return ""

        sentence = resolve_particles(sentence)
        sentence = sentence.replace("  ", " ")
        # 느낌표는 어떤 경우에도 쓰지 않는다(A-1-5) - 자체 템플릿뿐 아니라
        # 카탈로그 summary 등 외부에서 들어온 텍스트에도 적용한다.
        sentence = sentence.replace("!", "")
        sentence = re.sub(r"[.]{2,}", ".", sentence)
        sentence = sentence.rstrip()

        if sentence.endswith(("요", "요.", "니다.")):
            if sentence.endswith("요"):
                return sentence + "."
            return sentence

        if sentence.endswith(("다", "다.")):
            base = sentence[:-1] if sentence.endswith("다.") else sentence[:-1]
            return base + "요."

        if sentence.endswith("."):
            sentence = sentence[:-1]

        return sentence + "요."

    def _polish_fragment(self, text: str) -> str:
        fragment = resolve_particles(text.strip().rstrip(".!"))
        fragment = fragment.replace("  ", " ")
        return fragment

    def _is_same_route_area(self, context: RuleNoteContext) -> bool:
        """"같은 권역" 문장을 쓸지 판정한다. 제주(request.city=="jeju")이고
        이전/현재 장소 모두 좌표가 있으면 세부 구역(policies/city/
        jeju_zones.py)이 같은지로 판단한다 - 제주의 area는 4개뿐이라 하나의
        area 안에도 서로 25km 이상 떨어진 장소가 섞여 있어, area 라벨만
        비교하면 실제로는 먼 장소를 "같은 권역"이라고 잘못 말하게 된다.
        비제주, 또는 제주라도 좌표가 없는 장소는 기존 area 라벨 비교로
        돌아간다(응답의 area 필드/라벨 자체는 바꾸지 않는다)."""
        if context.request.city == "jeju" and context.previous_place is not None:
            previous_place = context.previous_place
            current_place = context.place
            if (
                previous_place.latitude is not None
                and previous_place.longitude is not None
                and current_place.latitude is not None
                and current_place.longitude is not None
            ):
                return jeju_zones.nearest_zone(
                    previous_place.latitude, previous_place.longitude
                ) == jeju_zones.nearest_zone(current_place.latitude, current_place.longitude)

        return context.previous_area_name == context.localized_area_name

    def _route_sentence_subject(self, name: str) -> str:
        """"{subject}와(과)"에 쓸 주어 문구. 이름이 한글로 끝나면 이름
        그대로 돌려줘 resolve_particles가 받침 유무로 와/과를 고르게
        한다. 영문·숫자·기호로 끝나면(예: "ARTE Museum Jeju") 철자만으로
        한국어 발음의 받침 유무를 안정적으로 판단할 수 없으므로, 받침이
        있는 고정 한글 완충어 "쪽"을 붙인다 - "쪽"은 항상 같은 글자라
        조사가 "쪽과"로 항상 올바르게 고정된다(모호성이 생기지 않는다)."""
        if name and "가" <= name[-1] <= "힣":
            return name
        return f"{name} 쪽"

    def _pick_unused(self, options: list[str], context: RuleNoteContext, *, offset: int) -> str:
        """옵션 중 이 일정에서 아직 안 쓴 걸 하나 고른다. 고른 즉시
        used_template_keys에 등록해 다음 장소가 같은 문장을 또 고르지
        못하게 한다. used_template_keys가 없으면(식사 추천·대안 경로)
        기존처럼 시드 기반으로 하나만 고른다."""
        if not options:
            return ""
        start = self._seed(context, offset) % len(options)
        if context.used_template_keys is None:
            return options[start]

        for step in range(len(options)):
            candidate = options[(start + step) % len(options)]
            if candidate not in context.used_template_keys:
                context.used_template_keys.add(candidate)
                return candidate
        return ""

    def _claim(self, text: str, context: RuleNoteContext) -> str:
        """후보 문장 하나를 등록 시도한다 - 이미 나온 문장이면 빈
        문자열을 돌려줘 호출부가 다음 우선순위로 넘어가게 한다."""
        if context.used_template_keys is None:
            return text
        if text in context.used_template_keys:
            return ""
        context.used_template_keys.add(text)
        return text

    def _seed(self, context: RuleNoteContext, offset: int) -> int:
        return sum(ord(char) for char in context.place.id) + context.day_number + offset

    def _looks_korean(self, text: str) -> bool:
        korean_count = sum(1 for char in text if "가" <= char <= "힣")
        ascii_letter_count = sum(1 for char in text if char.isascii() and char.isalpha())
        return korean_count >= ascii_letter_count and korean_count > 0


def build_rule_note_generator() -> BaseRuleNoteGenerator:
    return TemplateRuleNoteGenerator()
