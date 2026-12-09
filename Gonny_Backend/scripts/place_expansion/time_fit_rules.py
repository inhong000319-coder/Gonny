"""도시 공통 time_fit 보정 규칙.

문제: rules.compute_catalog_defaults()는 같은 activity_type(예: "문화·역사")을
가진 기존 장소 전체의 최빈값으로 time_fit 기본값을 정한다. "문화·역사"에는
박물관·궁궐(시설형, 실내 위주 - 운영시간이 있어 보통 낮에만 연다)과
거리·시장·관광특구(야외, 야간에도 열려 있음)가 함께 섞여 있어, 후자가 더
많으면 전자도 저녁 슬롯을 기본값으로 받는다(서울 r12 실측: 문화·역사
147곳 전부 [afternoon, evening] - 그중 시설형 116곳이 포함됐다). 신규 장소는
open_hours가 비어 있어 운영시간으로도 걸러지지 않는다(R6).

해결: activity_type이 아니라 TourAPI 분류(lcls_systm2)로 "시설형 문화"
여부를 먼저 판단해 [morning, afternoon]으로 강제한다. 분류 코드가 없는
자리(예: proposal.json에 반영된 뒤에는 lcls_systm2가 남지 않음 - PlaceData
스키마에 그 필드가 없다)에서는 이름 키워드를 보조로 쓴다.

**코드 선택 근거(서울 r12 원자료 lcls_systm2별 제목 표본으로 확인)**:
- 포함: HS01(역사유적 - 종묘·궁궐·한옥마을 등), HS03(종교시설 - 조계사·
  성당·선원 등 "사찰"), VE07(박물관·미술관).
- **제외(판단)**: VE12("문화시설" 성격이지만 노들섬(야간 명소)·교보문고·
  북촌문화센터처럼 실내 시설과 야외 명소가 뒤섞여 있어 코드 하나로
  "시설형"이라 단정할 수 없다 - 노들섬을 morning/afternoon으로 묶으면
  오히려 실제 이용 패턴(야경)과 반대가 된다). EX06(박물관류와 거리·
  정수센터·체험센터가 뒤섞여 있다 - "충무로 인쇄골목"처럼 명백한 거리형이
  섞여 있어 코드만으로는 오탐이 난다 - 대신 "기념관"/"뮤지엄" 이름
  키워드로 그 안의 실제 박물관류만 보조 규칙으로 잡는다). VE04(거리·
  마을), VE05(관광특구·시장), VE02(유원시설), VE06(공연장 - 야간 공연이
  흔함), HS02(독립운동 기념비·탑 - 대부분 R1에서 이미 제외되는 야외
  기념 구조물) - 모두 과제 요구사항의 "거리·골목·시장·공원·산책로·야간
  활동·쇼핑은 기존 기본값 유지"에 해당하거나 시설형으로 보기 어렵다.
- **이름 키워드(보조)**: "박물관"·"미술관"·"전시관"·"기념관"·"뮤지엄" -
  분류 코드가 없을 때(예: 이미 반영된 proposal.json 기준 정정)나, 코드는
  있지만 "포함/제외"로 미리 판단해 두지 않은 코드(예: EX07 - "체험"류라
  반드시 시설형은 아니지만 "K-컬처 스크린(대한민국역사박물관)"처럼 실제로는
  박물관 부속 전시인 경우가 있다)에서 보조로 쓴다. **코드로 이미 "제외"를
  판단해 둔 코드(VE04·VE05·VE02·VE06·HS02)는 키워드로도 뒤집지 않는다** -
  실측 확인: VE04 "평창동 미술관 거리"는 이름에 "미술관"이 들어있지만 거리
  자체는 §6 R2-1이 독립 명소로 보는 "거리" 접미이고 과제 요구사항이 "거리는
  기본값 유지"라고 명시했으므로, 코드(거리·마을)가 키워드보다 우선한다 -
  이 사례가 "분류 코드 우선, 이름 키워드는 보조"의 실제 근거다. "궁"·"사"
  같은 1~2자 접미는 식당·상점 이름과 흔히 겹쳐 오탐 위험이 커 키워드로
  쓰지 않는다.
"""
from __future__ import annotations

FACILITY_CULTURE_CODES: frozenset[str] = frozenset({"HS01", "HS03", "VE07"})
# 시설형이 아니라고 코드로 이미 판단한 분류 - 이름 키워드가 우연히 일치해도
# (예: "평창동 미술관 거리") 뒤집지 않는다(코드 우선).
NON_FACILITY_CODES: frozenset[str] = frozenset({"VE04", "VE05", "VE02", "VE06", "HS02"})
FACILITY_NAME_KEYWORDS: tuple[str, ...] = ("박물관", "미술관", "전시관", "기념관", "뮤지엄")
FACILITY_TIME_FIT: tuple[str, ...] = ("morning", "afternoon")

# 보고서용 - 실제 분류와 상관없이 "5대 궁+종묘"류는 야간개장 행사가 널리
# 알려져 있어, 시설형으로 정정되더라도 사람이 한 번 더 확인하도록 별도
# 표시한다(요구사항 2) - time_fit 자체를 바꾸지는 않는다.
KNOWN_NIGHT_OPENING_NAME_FRAGMENTS: tuple[str, ...] = (
    "경복궁", "창덕궁", "덕수궁", "창경궁", "경희궁", "종묘",
)


def is_facility_culture(*, lcls_systm2: str | None = None, name: str = "") -> bool:
    if lcls_systm2 in FACILITY_CULTURE_CODES:
        return True
    if lcls_systm2 in NON_FACILITY_CODES:
        return False
    return any(keyword in name for keyword in FACILITY_NAME_KEYWORDS)


def is_known_night_opening_name(name: str) -> bool:
    return any(fragment in name for fragment in KNOWN_NIGHT_OPENING_NAME_FRAGMENTS)


def resolve_time_fit(default_time_fit: list[str], *, lcls_systm2: str | None = None, name: str = "") -> list[str]:
    if is_facility_culture(lcls_systm2=lcls_systm2, name=name):
        return list(FACILITY_TIME_FIT)
    return list(default_time_fit)


def build_refit_plan(
    *, places: list[dict], lcls_by_content_id: dict[str, str] | None = None
) -> list[dict]:
    """대상 장소 목록에서 time_fit이 바뀌는 곳만 계획으로 돌려준다. 분류
    코드가 있으면(lcls_by_content_id로 전달) 코드를 우선 쓰고, 없으면 이름
    키워드만으로 판단한다."""
    lcls_by_content_id = lcls_by_content_id or {}
    plan = []
    for place in places:
        lcls = lcls_by_content_id.get(place.get("content_id"))
        old_time_fit = list(place.get("time_fit") or [])
        new_time_fit = resolve_time_fit(old_time_fit, lcls_systm2=lcls, name=place.get("name", ""))
        if new_time_fit != old_time_fit:
            plan.append(
                {
                    "id": place["id"],
                    "name": place.get("name", ""),
                    "lcls_systm2": lcls,
                    "old_time_fit": old_time_fit,
                    "new_time_fit": new_time_fit,
                    "night_opening_flag": is_known_night_opening_name(place.get("name", "")),
                }
            )
    return plan
