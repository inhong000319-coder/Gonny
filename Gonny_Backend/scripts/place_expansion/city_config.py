"""도시 설정 (규칙서 §7) - 도시마다 달라지는 값은 전부 여기에만 쓴다.

구역 이름·구 이름·장소 수는 여기에 쓰지 않는다 - 대상 도시의
destinations/<city>.json과 후보 주소에서 계산한다(engine.py 참고).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class IslandExclusion:
    """좌표 원형 제외 - 중심에서 radius_km 이내인 후보를 사유
    "island_ferry:<name>"으로 제외한다(engine.run_engine 참고)."""

    name: str
    center_latitude: float
    center_longitude: float
    radius_km: float


@dataclass(frozen=True)
class AreaCenterOverride:
    """구역 중심을 기존 장소 좌표 평균(rules.compute_area_centers) 대신
    직접 지정한다(Gonny 경주 확장 K2b, 2026.12.11) - 경주는 기존 장소가
    13곳뿐이고 구역당 최소 장소 수(3곳) 조건을 못 채우는 구역이 있어
    중심을 못 구한다. CityConfig.area_center_overrides가 비어 있지 않으면
    engine.run_engine이 이 값을 그대로 쓴다(기존 장소 수 조건 자체를
    적용하지 않는다)."""

    slug: str
    latitude: float
    longitude: float


@dataclass(frozen=True)
class ThemeMainCap:
    """메인 상한(테마별) - keywords 중 하나라도 이름에 포함되거나
    paren_suffix_pattern(정규식)에 걸리거나 lcls_systm2가 classification_
    codes 중 하나면 이 테마에 속한다고 본다(J4 - 분류 코드 기준 매칭 추가,
    이름 키워드와 무관하게 해당 분류 코드 전체에 상한을 건다). 메인
    자격은 되지만 테마별 상한을 넘기면 사유 "theme_cap_exceeded:<theme>"로
    대안으로 내린다(rules.select_mains_and_alternates 참고)."""

    theme: str
    cap: int
    keywords: tuple[str, ...] = ()
    paren_suffix_pattern: str | None = None
    classification_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class CityConfig:
    city: str
    ldong_regn_cd: str
    bounds: dict[str, float]
    # 시군구 코드(법정동 lDongSignguCd) - 경주처럼 도시 자체가 시도가 아니라
    # 더 큰 시도(경상북도) 안의 시군구인 경우에만 쓴다(Gonny 경주 확장 K1,
    # 2026.12.10). None(기본값)이면 시도 코드만으로 수집하며, 기존 서울·
    # 부산·제주는 전부 None이라 동작이 그대로다.
    ldong_signgu_cd: str | None = None
    # 시군구 코드 여러 개(전주 J1, 2026.12.17) - 전주처럼 한 도시 안에 구가
    # 둘 이상이라 시군구 코드도 둘 이상인 경우에 쓴다. 비어 있으면(기본값)
    # signgu_codes 프로퍼티가 ldong_signgu_cd 하나짜리 튜플로(그것도 없으면
    # 빈 튜플로) 대신한다 - 기존 서울·부산·제주·경주는 전부 이 필드가
    # 비어 있어 동작이 그대로다.
    ldong_signgu_cds: tuple[str, ...] = ()
    # 시군구 코드 -> 한글 구/군 이름(전주 J1) - 수집 스크립트가 도시 이름으로
    # 분기하지 않고 보고용 이름을 채우는 데 쓴다(없으면 코드를 그대로 쓴다).
    signgu_names: dict[str, str] = field(default_factory=dict)
    # 구역 중심 직접 지정(K2b) - 비어 있으면(기본값) engine.run_engine이
    # rules.compute_area_centers(기존 장소 좌표 평균, 구역당 최소 장소 수
    # 조건 적용)를 그대로 쓴다 - 기존 서울·부산·제주는 전부 빈 튜플이라
    # 동작이 그대로다.
    area_center_overrides: tuple[AreaCenterOverride, ...] = ()
    # 구역 중심 계산에 포함할 최소 기존 장소 수 (§7 - 전 도시 공통 3).
    min_places_for_area_center: int = 3
    # 구역 배정 거리 D(km)를 명시적으로 고정하고 싶을 때만 쓴다. None이면
    # engine.py가 "구역 중심 간 최근접 거리 중앙값 x 0.6, 최소 3km"으로
    # 계산한다(R5).
    area_assignment_distance_km_override: float | None = None
    # 메인 목표 T (R4). 도시 설정에서 덮어쓸 수 있다는 §7 문구 그대로 -
    # 기본은 전 도시 108(ceil(30*3*1.2)).
    main_target_t: int = 108
    # 자연 대표지 묶음(§R5-1)이 "신규 구역"으로 자동 채택되는 데 필요한
    # 최소 후보 수(필수 AND 조건, 2026.12.06 기준 4로 하향) - 도시 설정으로
    # 조정 가능. 이 조건을 만족해도 자연 대표지 포함/상위 점수 후보 3곳
    # 이상 중 하나를 추가로 만족해야 채택된다(engine.decide_nature_cluster_
    # adoption). 예전에는 이 값(기존 8)만 만족해도 단독으로 채택됐는데,
    # 후보 1~3곳짜리 묶음까지 신규 구역으로 채택되는 결과가 나와(서울 재실행
    # 실측) "충분한 후보 수"를 AND의 필수 조건으로 분리했다.
    new_area_cluster_min_candidates: int = 4

    # --- 제주 엔진 보강(J2, 2026.12) 전용 옵션 - 기본값은 전부 "끔/영향
    # 없음"이라 서울·부산은 이 블록이 전혀 추가되기 전과 동작이 같다. ---

    # False면 신규 구역 제안(행정구역 기준)·자연 대표지 묶음 채택을 전부
    # 끈다 - proposal.json의 신규_구역_제안이 빈 값이 되고 tier_reason
    # "new_area_adopted"가 생기지 않는다. 제주는 주소에 구·군이 없어
    # administrative_area_name이 전부 "unknown"으로 뭉개져 신규 구역이
    # unknown/unknown2/unknown3처럼 의미 없이 채택되는 문제가 있어 False로
    # 둔다(engine.run_engine 참고).
    enable_new_area_proposals: bool = True
    # 좌표 원형으로 제외할 섬 목록(요구사항 2) - 섬 자체는 이번 확장
    # 범위에서 뺀다는 설계 결정(제주_장소_확장_설계안)에 따른 것으로,
    # "비관광"이 아니라 "이번 범위 밖"이라 사유 코드를 "island_ferry"로
    # 따로 둔다.
    island_exclusions: tuple[IslandExclusion, ...] = ()
    # 이름에 포함되면 무조건 제외(사유 "sea_tour_transport:<패턴>") - 여객선·
    # 유람선 등 해상 교통/투어 업체 이름. island_exclusions와 달리 섬 좌표
    # 범위 밖(주로 본섬 선착장)에 있어도 이름으로 걸러낸다.
    sea_tour_transport_name_patterns: tuple[str, ...] = ()
    # 이름에 포함되면 완전 제외(사유 "name_exclusion:<패턴>", Gonny 경주
    # 확장 K3 요구사항 3) - sea_tour_transport_name_patterns와 같은 완전
    # 제외 방식이지만 "해상 교통/투어"로 한정되지 않는 범용 비관광 시설
    # 이름 패턴(예: 원자력 홍보관류)에 쓴다.
    name_exclusion_patterns: tuple[str, ...] = ()
    # 새 도시에 쓰지 않음(판단 옵션, 설계안 4.8, Gonny 공통 규칙 V2
    # 2026.12.16) - 측정 근거 없이 "메인 목록이 어색해 보인다"는 사람의
    # 판단으로 조정하는 값이다. 경주는 K4b(2026.12.12)에서 이런 판단
    # 옵션을 전부 제거하고 공통 규칙(R1~R6)만으로 다시 돌렸다.
    #
    # 메인 불가(대안은 가능) 이름 패턴(요구사항 2) - rules.py의 전국 공통
    # NAME_PATTERN_ALTERNATE_ONLY와 별개로, 도시 설정으로만 추가한다.
    alternate_only_name_patterns: tuple[str, ...] = ()
    # 새 도시에 쓰지 않음(판단 옵션, 설계안 4.8) - alternate_only_name_
    # patterns에 걸린 후보 전체(이 그룹만)의 대안 합계 상한. None이면 상한
    # 없음(전체 alternate_cap만 적용). 초과분은 사유 "theme_cap_exceeded:
    # <alternate_only_pattern_cap_theme>"로 완전히 제외한다(대안도 못 됨).
    alternate_only_pattern_cap: int | None = None
    alternate_only_pattern_cap_theme: str = "trail"
    # 새 도시에 쓰지 않음(판단 옵션, 설계안 4.8) - 메인 상한(테마별,
    # 요구사항 2) - 메인 자격은 되지만 이 상한을 넘기면 대안으로 내린다
    # (사유 theme_cap_exceeded:<theme>).
    theme_main_caps: tuple[ThemeMainCap, ...] = ()
    # 새 도시에 쓰지 않음(판단 옵션, 설계안 4.8) - theme_main_caps 경쟁에서
    # 완전히 제외할 이름(경주 K4a, 2026.12.12) - 대표 명소인데 구역별로
    # 완전히 분리된 R4 라운드로빈 큐 순서 때문에(J3에서 이미 확인한 동작,
    # 버그 아님) 다른 구역의 점수가 더 낮은 테마 동류 후보에게 상한을 먼저
    # 뺏기는 사례를 사람이 지정해 바로잡는 용도다. 이름이 이 목록에 있으면
    # theme_main_caps 판정 자체를 건너뛰고(상한을 쓰지도, 채우지도 않음)
    # 다른 메인 자격 조건만 통과하면 자동 메인이 된다. 기본값이 비어 있어
    # 서울·부산·제주는 영향이 없다.
    theme_cap_exempt_names: tuple[str, ...] = ()
    # 새 도시에 쓰지 않음(판단 옵션, 설계안 4.8) - 기존 카탈로그의 "시장"
    # 장소와 이름이 겹치는 후보를 가까운 거리 안이면 중복으로 제외한다
    # (요구사항 2) - 특정 장소 이름을 하드코딩하지 않고 키워드로 기존
    # 카탈로그에서 비교 대상을 찾는다.
    market_duplicate_keywords: tuple[str, ...] = ()
    market_duplicate_distance_km: float = 0.5
    # 보고용 체크리스트(요구사항 3) - 티어에는 영향 없고, report.md에 각
    # 이름의 최종 티어·사유 코드·점수를 표로만 낸다(이름이 원자료에 없으면
    # "후보 없음"). 이름은 원자료 title에 부분 포함되는지로 찾는다.
    landmark_checklist: tuple[str, ...] = ()

    # --- 제주 엔진 선정 품질 보강(J3, 2026.12.10) 전용 옵션 - 기본값은
    # 전부 "끔/영향 없음"이라 서울·부산은 이 블록 추가 전과 동작이 같다. ---

    # 새 도시에 쓰지 않음(판단 옵션, 설계안 4.8, Gonny 공통 규칙 V2
    # 2026.12.16) - 이름 앞 min_prefix_len자 이상이 같고
    # shared_name_cluster_distance_km 이내이며 lcls_systm2가 이 분류 코드
    # 중 하나인 후보들의 군집에서, 점수가 가장 높은 하나만 메인 자격을
    # 유지하고 나머지는 사유 "shared_name_cluster"로 대안행(완전 제외는
    # 아님) - rules.compute_shared_name_cluster_losers 참고. "해안·마을·
    # 길·오름 계열"을 제목 문자열이 아니라 분류 코드로 판정한다(요구사항
    # 3b, 2026.12.10 사용자 확인 - 제목에 "해안/마을/길/오름" 4글자가
    # 그대로 없는 예시가 있어(금능해수욕장·금능포구·사라봉·사라봉공원)
    # 분류 코드 기준을 선택했다). 비어 있으면(기본값) 아무 영향이 없다.
    shared_name_cluster_classification_codes: tuple[str, ...] = ()
    shared_name_cluster_min_prefix_len: int = 2
    shared_name_cluster_distance_km: float = 0.6
    # 새 도시에 쓰지 않음(판단 옵션, 설계안 4.8) - 대표 명소 이름 목록
    # (요구사항 3) - 제목에 부분 포함되면 점수에 고정 보너스를 더한다
    # (메인 자격 여부는 그대로, 점수만 변경 - R3 키워드 가산과 중복
    # 적용될 수 있다). landmark_checklist(보고용, 22개)와는 목록이 다를
    # 수 있다 - 이 목록은 실제로 점수에 영향을 준다.
    landmark_score_bonus_names: tuple[str, ...] = ()
    landmark_score_bonus_points: int = 4

    @property
    def signgu_codes(self) -> tuple[str, ...]:
        """실제로 써야 할 시군구 코드 목록(전주 J1 요구사항 1) -
        ldong_signgu_cds가 있으면 그것, 없으면 ldong_signgu_cd 하나짜리
        튜플(그것도 없으면 빈 튜플 - 시도 전체, 시군구 필터 없음). 수집
        스크립트는 이 프로퍼티 하나만 보고, 필드 두 개를 직접 비교하지
        않는다."""
        if self.ldong_signgu_cds:
            return self.ldong_signgu_cds
        if self.ldong_signgu_cd:
            return (self.ldong_signgu_cd,)
        return ()


# 좌표 범위는 collect_place_candidates.py의 CITY_COLLECTION_CONFIG와 같은 값
# (서울/부산은 그 모듈의 상수를 그대로 참조 - 중복 정의로 값이 갈리는 걸
# 막는다). 제주는 이번 PR에서 수집 스크립트 대상이 아니라서(수집 원자료
# 없음) 기존 destinations/jeju.json의 실측 좌표 범위(위도 33.20~33.56,
# 경도 126.24~126.94)에 여유를 둔 통상적인 제주도 bounding box를 썼다 -
# 실제 수집을 시작하면 다시 확인이 필요하다(보고서에 명시).
CITY_CONFIGS: dict[str, CityConfig] = {
    "seoul": CityConfig(
        city="seoul",
        ldong_regn_cd="11",
        bounds={"lat_min": 37.41, "lat_max": 37.72, "lng_min": 126.76, "lng_max": 127.19},
    ),
    "busan": CityConfig(
        city="busan",
        ldong_regn_cd="26",
        bounds={"lat_min": 34.9, "lat_max": 35.4, "lng_min": 128.7, "lng_max": 129.4},
    ),
    "jeju": CityConfig(
        city="jeju",
        ldong_regn_cd="50",
        bounds={"lat_min": 33.10, "lat_max": 33.60, "lng_min": 126.10, "lng_max": 127.00},
        enable_new_area_proposals=False,
        # 구역 배정 거리 D(요구사항 1, J3) - 섬 제외 후 본섬 후보 중 기존
        # 4개 area(east-jeju·seogwipo-west·seongsan·west-jeju, 각 중심은
        # 기존 카탈로그 평균 좌표) 중 가장 가까운 중심까지의 거리를 실측한
        # 최댓값은 21.438km(제주동백수목원, 서귀포시 남원읍)이었다 - 이를
        # 올림한 22.0km를 쓴다. 이 값으로는 섬 제외 후 distance_exceeded가
        # 0건이 된다(보고서에 실측 확인).
        area_assignment_distance_km_override=22.0,
        island_exclusions=(
            IslandExclusion("우도", 33.505, 126.955, 3.5),
            IslandExclusion("가파도", 33.170, 126.272, 1.5),
            IslandExclusion("마라도", 33.116, 126.267, 1.5),
            # 비양도는 작업 지시가 준 중심(33.404, 126.228)을 그대로 쓴다 -
            # 원자료 실측(local_only/reports/place_candidates_jeju_raw.json)
            # 결과 이 중심이 맞다: 섬 자체의 봉우리인 "비양봉"(1895633,
            # 33.408546, 126.227103)이 이 중심에서 0.512km로 가장 가깝다.
            # 다만 반경은 작업 지시의 1.5km 대신 1.0km로 좁혔다 - 1.5km면
            # "협재포구"(2792603, 1.469km, 비양봉과 같은 주소 "한림읍
            # 협재리")까지 반경 안에 들어오는데, 이 포구는 비양도로 가는
            # 배가 뜨는 본섬(협재) 쪽 선착장으로 보이고 비양봉과의 거리
            # 격차(0.512km -> 1.469km, 그 다음 가까운 본섬 후보인
            # 금능돌담해변길도 1.525km)가 커서 1.0km로 좁혀도 비양봉만
            # 안전하게 잡고 본섬 후보는 전부 제외 범위 밖에 둘 수 있다.
            # 원자료의 "비양도"(127529, 33.4154197, 126.2621096)·"비양도
            # 선착장"(2799740, 33.4190599, 126.2625616)은 중심에서 각각
            # 3.411km·3.619km 떨어져 있어 TourAPI 좌표 자체가 한림항 인근
            # (한림항 3.621km·한림매일시장 3.682km과 거의 같은 위치)을
            # 가리키는 품질 문제로 보인다 - 이름대로라면 섬에 속하지만 반경을
            # 넓혀 잡으려 하면 한림항·한림매일시장 같은 본섬 후보까지 함께
            # 들어와(네 지점이 0.27km 이내로 모여 있어 가를 반경이 없음)
            # 반경을 넓히지 않았다 - 알려진 미해결 사례로 보고서에 남긴다
            # (차귀도 바다낚시와 같은 종류).
            IslandExclusion("비양도", 33.404, 126.228, 1.0),
            IslandExclusion("차귀도", 33.315, 126.165, 2.0),
        ),
        sea_tour_transport_name_patterns=(
            "여객선", "대합실", "유람선", "요트", "잠수함", "천진항", "하우목동항", "운진항",
        ),
        alternate_only_name_patterns=("올레", "한라산 둘레길", "탐방로", "백록담", "영실", "성판악", "관음사", "어리목", "돈내코"),
        alternate_only_pattern_cap=8,
        alternate_only_pattern_cap_theme="trail",
        theme_main_caps=(
            ThemeMainCap("market", 2, keywords=("시장",)),
            # museum: J2에서 12였으나 J3에서 6으로 낮췄다(요구사항 3) -
            # 메인 60곳 중 박물관·미술관류 11곳이 몰려 있던 쏠림을 줄인다.
            ThemeMainCap("museum", 6, keywords=("박물관", "미술관", "뮤지엄")),
            ThemeMainCap("beach", 8, keywords=("해수욕장", "해변")),
            ThemeMainCap("oreum", 10, keywords=("오름",), paren_suffix_pattern=r"\([^)]*봉[^)]*\)"),
            # heritage(J3 신규, 요구사항 3 - 키워드/패턴) + HS01 분류 코드
            # 전체(J4 신규, 요구사항 1 - classification_codes) - 두 기준
            # 중 하나라도 맞으면 이 테마다. J4에서 상한을 5->6으로 올리고
            # classification_codes=("HS01",)를 추가해, 키워드에 안 걸리는
            # 소규모 유적("모충사"·"오현단"·"서귀포 김정희 유배지" 등)까지
            # 포함해 HS01 전체를 하나의 상한으로 묶는다(이전에는 키워드
            # 매칭 안 되는 HS01은 이 상한을 피해 갔다).
            ThemeMainCap(
                "heritage", 6,
                keywords=("향교", "성지", "환해장성", "진지", "유적", "기념탑"),
                paren_suffix_pattern=r"(성|정)(\([^)]*\))?$",
                classification_codes=("HS01",),
            ),
            # village_ve04(J4 신규, 요구사항 1) - VE04(거리·마을) 분류 코드
            # 전체에 메인 상한 3 - 마을·골목류(오조마을·신양마을·호떡골목·
            # 성읍녹차마을·보목마을·시인이생진시비거리·송악산둘레길 등)가
            # 메인에 지나치게 많이 들어오는 것을 줄인다.
            ThemeMainCap("village_ve04", 3, classification_codes=("VE04",)),
        ),
        market_duplicate_keywords=("시장",),
        market_duplicate_distance_km=0.5,
        landmark_checklist=(
            "사려니숲길", "대포주상절리", "곽지해수욕장", "이호테우해변", "도두봉", "용눈이오름",
            "다랑쉬오름", "거문오름", "아부오름", "한담해안산책로", "에코랜드테마파크", "아르떼뮤지엄 제주",
            "방주교회", "약천사", "절물자연휴양림", "서귀포자연휴양림", "산방산", "수월봉", "용연구름다리",
            "천지연 걸매생태공원", "협재동굴", "한라산 영실",
        ),
        # 이름 군집(J3 신규, 요구사항 3) - "해안·마을·길·오름 계열"을
        # 분류 코드로 판정한다: NA01~NA05(자연·트레킹, 오름 포함)·
        # VE01·VE03(휴양·힐링, 공원류 - 사라봉공원)·VE04(거리·마을,
        # 금능포구)·LS01~LS04(레포츠·산책로, "길"). 이름 앞 2자 이상이
        # 같고 600m 이내면 점수 최고 1곳만 메인 자격을 유지한다
        # (금능돌담해변길(NA05)/금능해수욕장(NA02)/금능포구(VE04),
        # 정물오름/정물알오름(둘 다 NA01), 사라봉(NA01)/사라봉공원(VE03) 등).
        shared_name_cluster_classification_codes=(
            "NA01", "NA02", "NA03", "NA04", "NA05", "VE01", "VE03", "VE04",
            "LS01", "LS02", "LS03", "LS04",
        ),
        shared_name_cluster_min_prefix_len=2,
        shared_name_cluster_distance_km=0.6,
        # 대표 명소 점수 보너스(J3 신규, 요구사항 3) - landmark_checklist와
        # 다른 20개 목록(작업 지시 그대로, 아르떼뮤지엄 제주·천지연
        # 걸매생태공원은 이 목록엔 없다).
        landmark_score_bonus_names=(
            "사려니숲길", "대포주상절리", "곽지해수욕장", "이호테우해변", "도두봉", "용눈이오름",
            "다랑쉬오름", "거문오름", "아부오름", "한담해안산책로", "절물자연휴양림", "서귀포자연휴양림",
            "산방산", "수월봉", "협재동굴", "한라산 영실", "용연구름다리", "방주교회", "약천사",
            "에코랜드테마파크",
        ),
        landmark_score_bonus_points=4,
    ),
    "gyeongju": CityConfig(
        city="gyeongju",
        ldong_regn_cd="47",
        ldong_signgu_cd="130",
        # 경주시 전역에 여유를 둔 범위(경주_확장_K1, 2026.12.10) - 수집 후
        # 실측 확인 필요(destinations/gyeongju.json의 13곳은 좌표가 없어
        # 지금은 비교할 실측 데이터가 없다).
        bounds={"lat_min": 35.60, "lat_max": 36.15, "lng_min": 128.85, "lng_max": 129.60},
        # 경주 주소도 제주와 같은 문제(구·군 단위가 없음, "경상북도 경주시
        # …")라 행정구역 기반 신규 구역 제안을 끈다 - 구역은 K2에서 정한다.
        enable_new_area_proposals=False,
        # 구역 중심 직접 지정(K2b, 2026.12.11) - 기존 3곳(downtown·bomun·
        # bulguksa)은 scripts/design_city_areas.py(K2a)가 매핑 파일 기반
        # 실측으로 계산한 중심 그대로, 신규 3곳(donghae·north·west)은
        # K2a의 신규 구역 제안·고아를 사람이 묶어 후보 수 가중 평균으로
        # 계산한 값이다(local_only/reports/area_design_gyeongju/). 경주는
        # 기존 장소가 13곳뿐이고 bomun·bulguksa는 min_places_for_area_center
        # (3곳) 미달이라 rules.compute_area_centers로는 중심을 못 구한다.
        area_center_overrides=(
            AreaCenterOverride("downtown", 35.8335, 129.2187),
            AreaCenterOverride("bomun", 35.8405, 129.2761),
            AreaCenterOverride("bulguksa", 35.7938, 129.3411),
            AreaCenterOverride("donghae", 35.7431, 129.4757),
            AreaCenterOverride("north", 35.9975, 129.2110),
            AreaCenterOverride("west", 35.8290, 129.0949),
        ),
        # 확정 구역 후보의 중심-후보 간 최대 거리가 11.6km(동해안 구역)라
        # 이를 넘는 여유를 둔다(K2a 보고서 실측 기반, 2026.12.11).
        area_assignment_distance_km_override=12.0,
        # 경주 엔진 보강(K3, 2026.12.11) - K2b 시험 실행(gyeongju_engine_
        # dry1) 결과를 보고 추가한 값. 비관광 시설 이름 제외(요구사항 3).
        # K4a(2026.12.12)에서 축구장·연구기관류를 추가했지만, K4b
        # (2026.12.12)에서 세 패턴 전부를 공통 EXCLUDE_NAME_PATTERNS
        # (rules.py)로 옮겼다(요구사항 2 - 비관광 시설 제외는 도시별
        # 예외가 아니라 공통 규칙 성격이라는 판단) - 그래서 지금은
        # 비어 있다.
        name_exclusion_patterns=(),
        # K4b(2026.12.12, 요구사항 1) - theme_main_caps·theme_cap_
        # exempt_names·landmark_score_bonus_names·_points를 전부
        # 제거했다(기본값으로 복귀). K4a에서 넣은 이 값들은 측정 근거
        # 없이 "메인 목록이 어색해 보인다"는 판단으로 추가한 메인 구성
        # 손질이었다 - 경주는 공통 규칙(R1~R6)만으로 다시 돌린다. 품질
        # 판단은 메인 목록을 보고 손으로 고치는 대신, 활성화 전 84개
        # 시나리오 비교로 한다. 아래 landmark_checklist는 보고서에만
        # 나오고 결과에 영향이 없어 그대로 둔다.
        # 보고용 체크리스트(요구사항 3, K3) - 대표 명소 14곳(K4a까지는
        # landmark_score_bonus_names와 겹쳤으나, K4b가 그 목록을 지운
        # 뒤로는 점수에 영향을 주지 않는 순수 보고용 목록이다) + 사진
        # 정책(not_type1_photo)에 걸려 "사용자 판단 필요"로 따로 표시할
        # 대표 명소(양남 주상절리군·경주 남산·기림사) + 참고용(경주 월성
        # - 좌표 없음, 천마총(대릉원)·경주 서악동 고분군 -
        # classification_cap_exceeded로 대안행).
        landmark_checklist=(
            "경주 오릉", "경주 계림", "분황사", "황룡사역사문화관", "경주쪽샘유적발굴관",
            "경주역사유적지구 [유네스코 세계유산]", "경주 양동마을 [유네스코 세계유산]",
            "옥산서원(경주)", "경주 감은사지", "경주 문무대왕릉", "봉길대왕암해변",
            "경주 이견대", "경주국립공원", "골굴암 타포니 (경북 동해안 국가지질공원)",
            "양남 주상절리군", "경주 남산", "기림사", "경주 월성", "천마총(대릉원)",
            "경주 서악동 고분군",
        ),
    ),
    "jeonju": CityConfig(
        city="jeonju",
        ldong_regn_cd="52",
        # 전주시는 구가 둘(완산구·덕진구)이라 시군구 코드도 둘이다(전주
        # J1, 2026.12.17) - ktriptips 사이트의 TourAPI 기반 조회
        # (s_ac=52&s_sc=111/113)로 확인했다. 경주(구 없음, 코드 하나)와
        # 달리 이번에 처음 생긴 사례라 signgu_codes 프로퍼티를 추가했다.
        ldong_signgu_cds=("111", "113"),
        signgu_names={"111": "완산구", "113": "덕진구"},
        # 전주시 전역에 여유를 둔 범위(수집 결과로 재확인 필요 - 기존
        # 세 도시도 수집 전엔 추정치였다).
        bounds={"lat_min": 35.70, "lat_max": 35.95, "lng_min": 126.98, "lng_max": 127.25},
        # 구역 4개(전주 J2, 2026.12.21) - design_city_areas.py --city jeonju
        # --raw local_only/reports/jeonju/place_candidates.json으로 설계
        # 대상 113곳(R1·중복 규칙 적용 후)을 본 결과. 기존 카탈로그 구역은
        # 한글·영문이 섞인 8개(한옥마을·hanok-village·jeonjucheon·객사·
        # 시장권·완산·덕진·서신권)였고 앞의 6개는 구도심 안 0.5~1.8km
        # 거리에 몰려 있었다 - 실제 장소 분포로 4개(중심은 배정 후보 좌표
        # 평균, 한옥마을만 한옥마을 쪽에 고정)로 다시 잡았다:
        #   slug            표시명         중심                  배정  최원 거리
        #   hanok-village  한옥마을·구도심  35.8150, 127.1500      81  색장정미소 3.9km
        #   deokjin        덕진·전북대      35.8549, 127.1330      17  2.5km
        #   palbok         팔복·수목원      35.8599, 127.0810       8  3.3km
        #   hyoja          효자·서부        35.8069, 127.0898       7  청하서원 5.5km
        # 중심 간 거리(km): 한옥마을-덕진 4.7, 한옥마을-효자 5.5, 덕진-팔복
        # 4.7, 효자-팔복 5.9, 덕진-효자 6.6, 한옥마을-팔복 8.0.
        area_center_overrides=(
            AreaCenterOverride("hanok-village", 35.8150, 127.1500),
            AreaCenterOverride("deokjin", 35.8549, 127.1330),
            AreaCenterOverride("palbok", 35.8599, 127.0810),
            AreaCenterOverride("hyoja", 35.8069, 127.0898),
        ),
        # 배정 거리 D(km) - 엔진 기본 계산(최근접 중앙값 4.7km x 0.6 ->
        # 하한 3km 적용)이면 3km인데, 그러면 설계 대상 113곳 중 일부(색장
        # 정미소 3.9, 팔복 쪽 3.3, 효자 쪽 5.5km 등)가 구역 밖으로 빠진다.
        # 113곳이 전부 들어가는 값(최대 5.5km)에 여유를 둔 6.0km로 고정한다.
        area_assignment_distance_km_override=6.0,
        # 품질 옵션(테마 상한·명소 가산 등)은 측정 근거 없는 판단 옵션이라
        # Gonny 공통 규칙 V2의 "새 도시 금지" 방침대로 넣지 않는다.
        enable_new_area_proposals=False,
    ),
}


def get_city_config(city: str) -> CityConfig:
    try:
        return CITY_CONFIGS[city]
    except KeyError as exc:
        raise ValueError(f"알 수 없는 도시: {city!r} (CITY_CONFIGS에 설정이 없다)") from exc
