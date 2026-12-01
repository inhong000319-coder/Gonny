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

# 카탈로그 summary는 라벨링 때 남긴 내부 메모라 화면에 그대로 보이면 안
# 되지만(1-1로 후보에서 아예 뺐다), 혹시라도 다른 후보(특히 장소 데이터의
# note_templates)에 비슷한 성격의 메모가 섞여 들어오는 경우를 막는
# 안전장치(1-3). "소재"는 "도산대로89길 소재"처럼 주소 메모에 쓰이고
# 정상 문장에는 거의 나오지 않아 포함한다.
INTERNAL_MEMO_BLOCKLIST = [
    "근거",
    "추정",
    "확인되어",
    "확인됨",
    "메타데이터",
    "다이닝코드",
    "평점 정보",
    "리뷰 수",
    "소재",
    "라벨",
    "TODO",
]

# 막연하게 효과만 주장하는 표현(A-1-6) - 코드 템플릿에서는 이미 뺐지만,
# 장소 데이터의 note_templates에도 같은 검사를 적용한다(2-3).
VAGUE_PHRASES = [
    "자연스럽게",
    "깔끔하게",
    "만족도를 챙기기",
    "흐름을 안정적으로",
    "한결 편안해져요",
    "생동감을 더해줘요",
    "안정적으로",
]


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
    # 본 일정(전체 일차) 안에서 이미 쓴 "틀"을 모아두는 집합 - 같은 틀에서
    # 나온 문장이 두 번 나오지 않게 한다(2-1). 코드 템플릿(동선·태그·
    # 분위기·분류)은 고정 키("route:same_area", "tag", "mood",
    # "category:food" 등)를, 장소 데이터의 note_templates는 변수를 넣기
    # 전 원문 문자열 자체를 키로 쓴다(여러 장소가 같은 원문을 공유해도
    # 반복이 걸러지도록). 호출부가 하나의 set()을 만들어 그 일정의 모든
    # 장소에 같은 객체를 넘겨야 누적된다(frozen dataclass라도 set
    # 내용물 자체는 바꿀 수 있다). None이면(식사 추천·대안 경로) 중복
    # 검사 없이 기존처럼 동작한다 - 이 경로들은 같은 화면에 접혀 있거나
    # 별도 카드라 중복 검사 대상이 아니다(2-4).
    used_template_keys: set[str] | None = None


class BaseRuleNoteGenerator:
    def generate(self, context: RuleNoteContext) -> str:
        raise NotImplementedError


class TemplateRuleNoteGenerator(BaseRuleNoteGenerator):
    def generate(self, context: RuleNoteContext) -> str:
        full_day_note = self._build_full_day_note(context)
        if full_day_note:
            return full_day_note

        lines = [
            line
            for line in (self._build_lead_sentence(context), self._build_route_sentence(context))
            if line
        ]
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
        polished = [line for line in polished if line]
        if not polished:
            return ""

        return "\n".join(polished)

    def _build_lead_sentence(self, context: RuleNoteContext) -> str:
        """1문장(선택) - 이 장소가 무엇이고 왜 좋은지. 장소 고유 정보
        (note_templates, highlight_tags, mood_keywords) 우선, 전부
        없으면 분류 문장, 그것도 없으면 지역 기반 기본 문장 - 단,
        식당은 고유 정보가 전혀 없으면 억지로 일반 문장을 만들지 않고
        생략한다(1-5, 같은 분류 문장이 식당마다 반복되는 걸 막는다).
        summary는 후보에서 아예 뺐다(1-1, 카탈로그 라벨링 내부 메모라
        화면 문구로 쓰기엔 부적절하고 비문도 만든다)."""
        templates = context.place.note_templates or []
        if templates:
            start = self._seed(context, 0) % len(templates)
            for step in range(len(templates)):
                raw_template = templates[(start + step) % len(templates)]
                if self._is_rejected(raw_template):
                    continue
                if context.used_template_keys is not None and raw_template in context.used_template_keys:
                    continue
                formatted = raw_template.format(
                    place_name=context.localized_place_name,
                    area=context.localized_area_name,
                    day_number=context.day_number,
                    time_slot=context.time_slot,
                )
                sentence = self._polish_sentence(formatted)
                if not sentence or self._is_rejected(sentence):
                    continue
                if context.used_template_keys is not None:
                    context.used_template_keys.add(raw_template)
                return sentence

        tags = [self._polish_fragment(tag) for tag in context.place.highlight_tags or [] if tag]
        if tags:
            tag = self._pick(tags, context, offset=1)
            sentence = self._polish_sentence(f"{tag} 같은 특징이 있는 장소예요.")
            if sentence and not self._is_rejected(sentence) and self._claim_once("tag", context):
                return sentence

        moods = [self._polish_fragment(tag) for tag in context.place.mood_keywords or [] if tag]
        if moods:
            mood = self._pick(moods, context, offset=2)
            sentence = self._polish_sentence(f"{mood} 분위기가 있는 장소예요.")
            if sentence and not self._is_rejected(sentence) and self._claim_once("mood", context):
                return sentence

        if "food" in context.place.concept_tags:
            # 식당은 고유 정보(위에서 전부 시도함)가 없으면 카테고리
            # 문장·기본 문장으로 내려가지 않고 생략한다(1-5) - 그러지
            # 않으면 식당마다 "식사나 간식 자체가..." 같은 같은 분류
            # 문장이나 "OO에서 들러볼 만한 장소예요."가 반복된다.
            # 동선 문장만 있거나 둘 다 비어도 된다(프론트는 빈 설명
            # 줄을 그리지 않는다).
            return ""

        category_key = next((category for category in context.place.concept_tags if category in CATEGORY_REASON), None)
        if category_key:
            sentence = self._polish_sentence(CATEGORY_REASON[category_key])
            if sentence and not self._is_rejected(sentence) and self._claim_once(f"category:{category_key}", context):
                return sentence

        # 위 후보가 전부 소진됐을 때만 쓰는 마지막 기본 문장 - 같은
        # 지역의 다른 장소가 이미 썼으면 똑같은 문장이 반복되므로
        # (예: 종로의 두 장소가 둘 다 "종로에서 들러볼 만한
        # 장소예요.") 지역별로도 1번만 쓰고, 그 이후엔 생략한다.
        sentence = self._polish_sentence(f"{context.localized_area_name}에서 들러볼 만한 장소예요.")
        if sentence and self._claim_once(f"fallback:{context.localized_area_name}", context):
            return sentence
        return ""

    def _build_route_sentence(self, context: RuleNoteContext) -> str:
        """2문장(선택) - 이 일정에서의 동선 맥락. 실제로 연결되는 정보가
        있을 때만 넣고, 없으면 생략한다. 같은 종류의 동선 문장은 일정
        전체에서 1번만 쓴다(2-2) - 화면의 이유 표시("· 직전 장소에서
        6분")가 이미 같은 정보를 준다."""
        if context.previous_place_name and self._is_same_route_area(context):
            subject = self._route_sentence_subject(context.previous_place_name)
            candidate = f"{subject}와(과) 같은 권역이라 이동이 짧아요."
            key = "route:same_area"
        elif "walkable" in context.place.mobility and context.previous_place_name:
            candidate = f"{context.previous_place_name}에서 걸어서 이동할 수 있어요."
            key = "route:walkable"
        elif "nearby" in context.place.mobility and context.day_area_name:
            candidate = f"{context.day_area_name} 안에서 묶어 다니기 좋아요."
            key = "route:nearby"
        else:
            return ""

        sentence = self._polish_sentence(candidate)
        if not sentence or self._is_rejected(sentence):
            return ""
        if not self._claim_once(key, context):
            return ""
        return sentence

    def _polish_sentence(self, text: str) -> str:
        """이미 "요."/"요"/"니다."로 끝나는, 화면에 그대로 보여줘도 되는
        문장만 통과시킨다(1-2) - 그 외(명사형, 개조식, 영문, "다."로
        끝나는 평서문 등)는 빈 문자열을 돌려줘 후보에서 빠지게 한다.
        예전에는 끝이 "다."면 "요."로 바꿔치기했는데, "합니다" ->
        "합니요" 같은 비문을 만들 위험이 있어 이 규칙 자체를 없앴다."""
        sentence = text.strip()
        if not sentence:
            return ""

        sentence = resolve_particles(sentence)
        sentence = sentence.replace("  ", " ")
        sentence = sentence.replace("!", "")
        sentence = re.sub(r"[.]{2,}", ".", sentence)
        sentence = sentence.rstrip()

        if sentence.endswith("니다."):
            return sentence
        if sentence.endswith("요."):
            return sentence
        if sentence.endswith("요"):
            return sentence + "."

        return ""

    def _polish_fragment(self, text: str) -> str:
        fragment = resolve_particles(text.strip().rstrip(".!"))
        fragment = fragment.replace("  ", " ")
        return fragment

    def _is_rejected(self, text: str) -> bool:
        """내부 메모(1-3)나 막연한 효과 주장 표현(2-3)이 섞인 문장을
        후보에서 뺀다."""
        return any(word in text for word in INTERNAL_MEMO_BLOCKLIST) or any(
            phrase in text for phrase in VAGUE_PHRASES
        )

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

    def _pick(self, options: list[str], context: RuleNoteContext, *, offset: int) -> str:
        if not options:
            return ""
        index = self._seed(context, offset) % len(options)
        return options[index]

    def _claim_once(self, key: str, context: RuleNoteContext) -> bool:
        """이 일정에서 이 틀(key)을 아직 안 썼으면 등록하고 True, 이미
        썼으면 False(호출부가 이 후보를 포기하고 다음 우선순위로
        넘어간다). used_template_keys가 없으면(식사 추천·대안 경로)
        항상 True - 기존처럼 중복 검사를 하지 않는다."""
        if context.used_template_keys is None:
            return True
        if key in context.used_template_keys:
            return False
        context.used_template_keys.add(key)
        return True

    def _seed(self, context: RuleNoteContext, offset: int) -> int:
        return sum(ord(char) for char in context.place.id) + context.day_number + offset


def build_rule_note_generator() -> BaseRuleNoteGenerator:
    return TemplateRuleNoteGenerator()
