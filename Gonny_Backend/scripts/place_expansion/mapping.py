"""분류(lcls_systm2) 매핑표 (규칙서 §6) - TourAPI 분류 체계는 전국 공통이라
도시별로 바뀌지 않는다.

규칙서 §6이 명시한 값을 그대로 옮겼고, §6이 명시하지 않은 칸(괄호로 표시)은
아래 각 항목에 "왜 이렇게 정했는지"를 주석으로 남겼다 - 전부 실제 수집
원자료(부산·서울 raw)의 해당 코드 제목 표본을 보고 정했다(추측이 아니라
근거 있는 선택이지만, 규칙서에 없는 값이므로 보고서에도 그대로 밝힌다).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClassificationRule:
    activity_type: list[str]
    setting: str  # "indoor" | "outdoor" | "mixed"
    main_allowed: bool
    weight: int
    # 분류별 메인 상한(R4) 계산 시 묶어서 하나의 상한을 공유하는 코드들의
    # 그룹 키. None이면 이 코드 혼자 6%(DEFAULT_CLASSIFICATION_CAP_RATIO).
    cap_group: str | None = None


# §6 그대로: 역사·문화(HS01·HS02·VE07·VE12·VE02·VE05 -> 문화·역사, 메인 허용,
# +4(HS01)/+2(VE07·VE12), 나머지(HS02·VE02·VE05)는 가중치 명시 없어 0).
# setting: §6은 "VE07 실내, HS01 야외/혼합"만 명시한다. HS01은 수집 원자료
# 표본(부산진성=야외, 문화공감 수정=실내 가옥, 충렬사=혼합 등)이 실내외가
# 섞여 있어 "혼합"으로 정했다. HS02/VE02/VE05/VE12는 §6에 setting 명시가
# 없어 같은 그룹 기본값(mixed)을 썼다.
# *** VE02 주의: 실제 수집 원자료 표본(롯데월드 어드벤처 부산, 백운포체육공원,
# 산마루 놀이터 등 - local_only/reports/place_candidates_busan_raw.json)은
# 테마파크·체육공원류로 "문화·역사"보다 "액티비티"에 훨씬 가깝다. 규칙서
# §6이 VE02를 역사·문화 그룹에 명시했으므로 규칙서 문구를 그대로 따랐지만,
# 실제 데이터와 안 맞는 것으로 보여 report.py가 생성하는 보고서에 이 사실을
# 그대로 남긴다(엔진이 임의로 재분류하지 않음 - 규칙 변경은 사람이 결정).
LCLS_SYSTM2_MAPPING: dict[str, ClassificationRule] = {
    "HS01": ClassificationRule(["문화·역사"], "mixed", True, 4),
    "HS02": ClassificationRule(["문화·역사"], "mixed", True, 0),
    "VE07": ClassificationRule(["문화·역사"], "indoor", True, 2),
    "VE12": ClassificationRule(["문화·역사"], "mixed", True, 2),
    "VE02": ClassificationRule(["문화·역사"], "mixed", True, 0),  # 위 주의 참고
    "VE05": ClassificationRule(["문화·역사"], "mixed", True, 0),
    # 거리·마을: VE04 -> 문화·역사(야외), 메인 허용, +3.
    "VE04": ClassificationRule(["문화·역사"], "outdoor", True, 3, cap_group="VE04"),
    # 공원·자연: VE03·VE01·NA01~NA05 -> "자연·트레킹 또는 휴양·힐링"(야외),
    # 메인 허용, +2. §6이 activity_type을 둘 중 하나로만 말해 수집 원자료
    # 표본으로 나눴다 - NA*(봉래산/백양산/오륙도/수목원 등 산·숲·해안·생태)는
    # "자연·트레킹", VE01(전망대류)·VE03(민주공원·중앙공원 등 도심 공원)은
    # 등산보다 "경치 감상·휴식" 성격이 강해 "휴양·힐링"으로 뒀다.
    "NA01": ClassificationRule(["자연·트레킹"], "outdoor", True, 2, cap_group="NATURE"),
    "NA02": ClassificationRule(["자연·트레킹"], "outdoor", True, 2, cap_group="NATURE"),
    "NA03": ClassificationRule(["자연·트레킹"], "outdoor", True, 2, cap_group="NATURE"),
    "NA04": ClassificationRule(["자연·트레킹"], "outdoor", True, 2, cap_group="NATURE"),
    "NA05": ClassificationRule(["자연·트레킹"], "outdoor", True, 2, cap_group="NATURE"),
    "VE01": ClassificationRule(["휴양·힐링"], "outdoor", True, 2, cap_group="NATURE"),
    "VE03": ClassificationRule(["휴양·힐링"], "outdoor", True, 2, cap_group="NATURE"),
    # 레포츠·산책로: LS01~LS04 -> 액티비티(야외), 메인 허용, 가중치 명시 없어
    # 0. theme_tags는 rules.py가 제목 키워드로 walk/sports를 정한다(§6).
    "LS01": ClassificationRule(["액티비티"], "outdoor", True, 0, cap_group="LS"),
    "LS02": ClassificationRule(["액티비티"], "outdoor", True, 0, cap_group="LS"),
    "LS03": ClassificationRule(["액티비티"], "outdoor", True, 0, cap_group="LS"),
    "LS04": ClassificationRule(["액티비티"], "outdoor", True, 0, cap_group="LS"),
    # 체험·전시: EX01~EX07 -> 액티비티 또는 문화·역사, 메인은 EX07만(+1),
    # 나머지 대안 전용. §6이 activity_type을 둘 중 하나로만 말해 수집
    # 원자료 표본으로 나눴다: EX06(부산영화체험박물관·문화관 등 전시·박물관
    # 성격)만 "문화·역사", 나머지(한복 체험, 공방 체험, 어촌체험마을, 사찰
    # 음식 체험, EX07의 크루즈·모노레일 등)는 손으로 해보는 "체험" 성격이
    # 강해 "액티비티".
    #
    # EX05(온천·찜질방·족욕탕)는 처음엔 기존 카탈로그에 이미 있는 "온천"
    # activity_type을 그대로 썼었다(규칙서에 없는 예외). 그런데 제주
    # 카탈로그(app/data/destinations/jeju.json)에는 "온천" 값 자체가 없어
    # (부산·서울만 있음) 제주 엔진 실행이 게이트:vocab 실패로 막혔다(2026.12
    # 제주 엔진 보강 실측 확인). "온천"은 세 도시 카탈로그 전체에 딱 1개
    # activity_type으로만 쓰이고 다른 코드가 참조하지 않는 값이라, 매핑을
    # 바꿔도 "온천" 값/그 값을 쓰는 기존 코드에는 영향이 없다(기존 카탈로그의
    # "온천" 장소 자체는 건드리지 않음 - 이 매핑표는 새 후보에만 적용된다).
    # 세 도시 카탈로그 모두에 이미 있는 "휴양·힐링"(VE01·VE03과 같은 분류
    # 그룹)으로 바꿔 어느 도시에서도 게이트가 막히지 않게 한다. 부산(14곳)·
    # 서울(3곳) raw에도 EX05 후보가 있어 이 변경으로 그 후보들의 activity_type/
    # mood 등 R6 기본값이 바뀐다 - 회귀 보고서에 명시.
    "EX01": ClassificationRule(["액티비티"], "indoor", False, 0),
    "EX02": ClassificationRule(["액티비티"], "indoor", False, 0),
    "EX03": ClassificationRule(["액티비티"], "mixed", False, 0),
    "EX04": ClassificationRule(["액티비티"], "indoor", False, 0),
    "EX05": ClassificationRule(["휴양·힐링"], "indoor", False, 0),  # 위 주의 참고
    "EX06": ClassificationRule(["문화·역사"], "indoor", False, 0),
    "EX07": ClassificationRule(["액티비티"], "mixed", True, 1, cap_group=None),
    # 종교(HS03)·공연장(VE06): 문화·역사, 대안 전용만. 구역당 둘을 합쳐
    # 대안 전용 2곳 상한(R4 특별 규칙 - rules.py의 RELIGION_PERFORMANCE_CAP).
    "HS03": ClassificationRule(["문화·역사"], "mixed", False, 0),
    "VE06": ClassificationRule(["문화·역사"], "indoor", False, 0),
    # 쇼핑: SH05(지하도상가 - 실내)·SH06(거리·시장 - 야외), 메인 허용(+1).
    # 실내/야외 구분은 collect_place_candidates.py의 기존 주석
    # ("SH05(지하도상가)·SH06(거리·시장)")을 그대로 따랐다.
    "SH05": ClassificationRule(["쇼핑"], "indoor", True, 1),
    "SH06": ClassificationRule(["쇼핑"], "outdoor", True, 1),
}

# R4 "종교(HS03)·공연장(VE06): 메인 불가, 합쳐서 구역당 대안 전용 2곳".
RELIGION_PERFORMANCE_CODES = frozenset({"HS03", "VE06"})
RELIGION_PERFORMANCE_CAP_PER_AREA = 2

# R4 "분류별 메인 상한(신규)": 박물관·전시(VE07) 18%, 공원·자연(VE03·VE01·
# NA*) 25%, 역사유적(HS01) 14%, 거리·마을(VE04) 10%, 레포츠(LS*) 12%,
# 그 외 각 6%. cap_group이 있는 코드는 그룹을 공유하고, 없는 코드는
# 코드 하나당 DEFAULT_CLASSIFICATION_CAP_RATIO를 쓴다.
CLASSIFICATION_CAP_RATIO_BY_GROUP: dict[str, float] = {
    "VE07": 0.18,
    "NATURE": 0.25,
    "HS01": 0.14,
    "VE04": 0.10,
    "LS": 0.12,
}
DEFAULT_CLASSIFICATION_CAP_RATIO = 0.06


def classification_cap_key(lcls_systm2: str) -> str:
    """분류별 메인 상한 계산에서 이 코드가 속하는 "상한 공유 키"를 돌려준다.
    cap_group이 있으면 그 그룹을, 없으면 코드 자신을 키로 쓴다(코드별
    개별 6% 상한)."""
    rule = LCLS_SYSTM2_MAPPING.get(lcls_systm2)
    if rule is None:
        return lcls_systm2
    return rule.cap_group or lcls_systm2


def classification_cap_ratio(cap_key: str) -> float:
    return CLASSIFICATION_CAP_RATIO_BY_GROUP.get(cap_key, DEFAULT_CLASSIFICATION_CAP_RATIO)
