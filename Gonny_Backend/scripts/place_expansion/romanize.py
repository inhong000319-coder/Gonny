"""한글 행정구역 이름 -> 로마자 슬러그 (요구사항 5: "구역 슬러그는 행정구역
영문 소문자 규칙으로 자동 생성"). 국립국어원 로마자 표기법(음절 단위 초성·
중성·종성 표)을 그대로 쓴 결정적 알고리즘이다 - 특정 도시·구역 이름을
하드코딩하지 않는다(어떤 한글 문자열에도 똑같이 동작한다).

범위를 좁힌 부분: 종성 뒤 ㄹ이 ㄴ으로 바뀌는 자음 동화(예: "중랑" ->
"jungnang", naive 변환이면 "jungrang")만 반영했다 - 실제 구역 이름에서
나오는 경우라 추가했다. 그 외 희귀한 연음·동화 규칙(ㄴ+ㄹ -> ㄹㄹ 등)은
반영하지 않는다 - 슬러그는 "고유하고 읽을 수 있으면" 충분하고, 발음 전사의
완전한 정확성은 이 용도에 필요하지 않다.
"""
from __future__ import annotations

_INITIALS = [
    "g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s",
    "ss", "", "j", "jj", "ch", "k", "t", "p", "h",
]
_MEDIALS = [
    "a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa",
    "wae", "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i",
]
_FINALS = [
    "", "k", "k", "k", "n", "n", "n", "t", "l", "k",
    "m", "l", "l", "l", "p", "l", "m", "p", "p", "t",
    "t", "ng", "t", "t", "k", "t", "p", "t",
]

# 종성이 ㄴ(4)·ㅁ(16)·ㅇ(21)이면 다음 글자 초성 ㄹ(5)은 "r" 대신 "n"으로
# 적는다(예: "중랑" 중+랑, 종성 ㅇ 다음 ㄹ -> "jungnang").
_NASAL_FINAL_INDEXES = {4, 16, 21}
_LIQUID_INITIAL_INDEX = 5

_HANGUL_BASE = 0xAC00
_HANGUL_END = 0xD7A3


def romanize_hangul(text: str) -> str:
    """음절 단위로 로마자 변환한다. 한글이 아닌 문자는 그대로 지나간다."""
    result: list[str] = []
    prev_final_index: int | None = None
    for ch in text:
        code = ord(ch)
        if not (_HANGUL_BASE <= code <= _HANGUL_END):
            result.append(ch)
            prev_final_index = None
            continue
        offset = code - _HANGUL_BASE
        initial_index = offset // (21 * 28)
        medial_index = (offset % (21 * 28)) // 28
        final_index = offset % 28

        initial = _INITIALS[initial_index]
        if initial_index == _LIQUID_INITIAL_INDEX and prev_final_index in _NASAL_FINAL_INDEXES:
            initial = "n"
        result.append(initial)
        result.append(_MEDIALS[medial_index])
        result.append(_FINALS[final_index])
        prev_final_index = final_index
    return "".join(result)


def romanize_area_slug(admin_area_name: str, gu_suffixes: tuple[str, ...]) -> str:
    """"강서구" -> "gangseo"처럼, 끝의 구/군 접미사를 떼고 로마자로 바꾼다
    - 기존 카탈로그 구역 슬러그(jongno, gangnam 등)가 "-gu" 접미사 없이
    로마자만 쓰는 관례를 그대로 따른다."""
    stripped = admin_area_name
    for suffix in gu_suffixes:
        if stripped.endswith(suffix) and len(stripped) > len(suffix):
            stripped = stripped[: -len(suffix)]
            break
    return romanize_hangul(stripped).lower()


def unique_area_slug(base_slug: str, existing_slugs: set[str]) -> str:
    """기존 구역(또는 이번 실행에서 이미 배정한 슬러그)과 충돌하면 접미
    번호를 붙인다(요구사항 5: "기존 구역과 충돌하면 접미 번호")."""
    if base_slug not in existing_slugs:
        return base_slug
    suffix = 2
    while f"{base_slug}{suffix}" in existing_slugs:
        suffix += 1
    return f"{base_slug}{suffix}"
