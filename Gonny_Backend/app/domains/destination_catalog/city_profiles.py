"""도시 프로필 - 노출 여부·표시명·속도·날씨 조회·TourAPI 코드처럼 도시마다
달라지는 값을 한 표로 모은다(Gonny 공통 규칙 V1, 2026.12.16).

이전에는 이 값들이 여러 모듈에 따로 상수로 흩어져 있었다(경주 노출
작업(K9)에서 고쳐야 할 곳을 하나씩 찾아다닌 것이 계기). 지금은 각 모듈의
기존 상수(`VISIBLE_CITY_CODES`, `SUPPORTED_CITIES`,
`TRANSIT_SPEED_KMH_BY_CITY`, `CAR_SPEED_KMH_BY_CITY`,
`WEATHER_QUERY_CITY_BY_CODE`, `TOUR_API_AREA_CODE_BY_CITY`,
`TOUR_API_LDONG_REGN_CD_BY_CITY`)이 이 표에서 계산된다 - 이름·타입·값은
그대로다(여러 스크립트·테스트가 이 이름으로 직접 import한다).

새 도시를 노출하려면 이 모듈에 CityProfile 하나만 추가하면 된다. 단,
구역 이웃·표시명 테이블(`rule_planner/services/constants.py`)과 프론트의
`cityKo`/`community/region-label.ts`/`admin-data-shared.ts` 표시명 표는
이 프로필의 범위 밖이다(해외 도시까지 포함하는 별도 표라서 - 도시 추가
체크리스트에 별도 항목으로 남긴다).

순환 import 방지: 이 모듈은 외부 의존성이 없는 순수 데이터 모듈이다
(stdlib만 사용) - `app.services.external_clients`·`app.domains.
rule_planner.*`가 이 모듈을 가져다 쓰지만, 이 모듈은 그 반대로 그 무엇도
가져오지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CityProfile:
    code: str
    label_ko: str
    visible: bool
    # km/h - None이면 그 모드의 속도 dict에서 이 도시가 통째로 빠진다
    # (travel_estimate._mode_speed_kmh가 DEFAULT_CITY_TRANSPORT_PROFILE로
    # 대체한다 - 기존 동작 그대로).
    transit_speed_kmh: float | None
    car_speed_kmh: float | None
    default_day_transport: str  # "transit" | "car" - 프론트 기본 선택값
    # OpenWeatherMap `q` 파라미터용 "City,KR" 문자열. None이면
    # weather_lat_lng로 대체하고, 그것도 None이면 날씨를 조회하지 않는다.
    weather_query: str | None = None
    weather_lat_lng: tuple[float, float] | None = None
    # TourAPI areaBasedList2용 numeric areaCode(문자열). None이면 그 city는
    # TOUR_API_AREA_CODE_BY_CITY에서 빠진다.
    tour_api_area_code: str | None = None
    # TourAPI searchKeyword2 등에서 쓰는 법정동 코드. None이면
    # TOUR_API_LDONG_REGN_CD_BY_CITY에서 빠진다.
    tour_api_ldong_regn_cd: str | None = None
    # 극단 거리 감점 임계값(km) - Gonny 공통 규칙 V2(2026.12.16). 정책
    # 모듈(policies/city/<city>.py)이 extreme_distance_penalty(distance_km)
    # 를 직접 정의하면 이 값은 쓰이지 않는다(policies/city/__init__.py가
    # 정책 모듈을 우선한다) - busan/jeju/gyeongju는 이미 정책 모듈에
    # 값이 있으므로 여기는 전부 None으로 둔다. 정책 모듈이 없는(또는
    # 이 훅을 정의하지 않는) 새 도시가 이 값을 쓰면
    # policies.city.EXTREME_DISTANCE_BASE_PENALTY/
    # EXTREME_DISTANCE_PENALTY_PER_EXTRA_KM 공식으로 감점을 계산한다.
    # None이면(기본값) 감점이 전혀 없다(Seoul처럼).
    extreme_distance_km: float | None = None


CITY_PROFILES: dict[str, CityProfile] = {
    "seoul": CityProfile(
        code="seoul",
        label_ko="서울",
        visible=True,
        transit_speed_kmh=25.0,
        car_speed_kmh=20.0,
        default_day_transport="transit",
        weather_query="Seoul,KR",
        tour_api_area_code="1",
        tour_api_ldong_regn_cd="11",
    ),
    "busan": CityProfile(
        code="busan",
        label_ko="부산",
        visible=True,
        transit_speed_kmh=22.0,
        car_speed_kmh=25.0,
        default_day_transport="transit",
        weather_query="Busan,KR",
        tour_api_area_code="6",
        tour_api_ldong_regn_cd="26",
    ),
    "jeju": CityProfile(
        code="jeju",
        label_ko="제주",
        visible=True,
        transit_speed_kmh=15.0,
        # 네이버지도 자동차 실측 4구간(2026-11-17, 평일 낮, 출발지
        # 타미우스골프&빌리지 기준) - 월정리 해변 61분/오설록 티뮤지엄
        # 16분/여미지식물원 20분/사우스바운더 20분 - 으로 역산한 유효
        # 속도. estimate_mode_minutes가 이미 적용하는 굴곡률
        # (ROUTE_DETOUR_FACTOR 1.3)과 CAR_FIXED_MINUTES(8분, 주차·정차
        # 보정)를 그대로 둔 채 이 속도 하나로 맞췄다 - 35.0(추정)일 때
        # 109/29/33/31분으로 실측의 1.5~1.8배였으나, 65.0으로는
        # 62/20/21/20분(오차 +1/+4/+1/0분)이 된다. 표본이 4구간뿐이라
        # 다른 권역 조합에서는 오차가 더 클 수 있다. 서울·부산은 바꾸지
        # 않았다.
        car_speed_kmh=65.0,
        default_day_transport="car",
        weather_query="Jeju,KR",
        tour_api_area_code="39",
        tour_api_ldong_regn_cd="50",
    ),
    "gyeongju": CityProfile(
        code="gyeongju",
        label_ko="경주",
        visible=True,
        # gyeongju 대중교통은 실측하지 않았다 - 카카오맵 4구간(2026-12-15
        # 화요일 밤 22시경, 자동차와 같은 구간) 실측값은 53/25/43/70분이고,
        # TRANSIT_FIXED_MINUTES(10분)·ROUTE_DETOUR_FACTOR(1.3)를 그대로 둔
        # 최소제곱 속도는 26.0km/h(오차 -7.4/+0.6/+12.7/-6.0분으로 car
        # 쪽 5분 이내 기준을 못 맞춘다 - 밤 시간 측정이라 배차 간격 영향이
        # 컸을 수 있다)라 기존 기본값 25.0(서울 기본 프로필로 떨어짐)과
        # 거의 같다. 표본 신뢰도가 낮아 transit_speed_kmh는 None으로 두고
        # 서울 기본값으로 떨어지게 한다.
        transit_speed_kmh=None,
        # 네이버지도 자동차 실측 4구간(2026-12-15, 사용자 측정) - 대릉원
        # ->불국사 20분/대릉원->보문호 17분/불국사->문무대왕릉 25분/
        # 대릉원->양동마을 28분. 카탈로그 좌표 기준 직선거리는 각각
        # 11.88/5.21/15.23/18.00km다. CAR_FIXED_MINUTES(8분)과
        # ROUTE_DETOUR_FACTOR(1.3)를 그대로 두고 최소제곱으로 맞추면
        # 69.9km/h이고, 70.0으로는 21/14/25/28분(오차 +1/-3/0/0분, 전부
        # 5분 이내)이 된다. 표본이 4구간뿐이라 다른 권역 조합에서는 오차가
        # 더 클 수 있다. 서울·부산·제주는 바꾸지 않았다.
        # M1(2026.12.29) 낮 재측정 - 카카오맵 "나중에 출발" 2026-12-29 화
        # 오전 11시 기준(직선거리, 밤(12-15)/낮): 대릉원->불국사 11.87km
        # 21/23분, 대릉원->보문호 5.21km 11/11분, 대릉원->양동마을
        # 18.01km 27/27분, 불국사->문무대왕릉 15.24km 28/25분. 낮 값에
        # 최소제곱으로 맞추면 71.1km/h이고, 70.0으로는 21.2/13.8/28.1/
        # 25.0분(오차 -1.8/+2.8/+1.1/0.0분, 전부 5분 이내)이라 70.0을
        # 그대로 유지한다.
        car_speed_kmh=70.0,
        default_day_transport="transit",
        weather_query=None,
        # OpenWeatherMap 위치 검색 기준 "Gyeongju-si"의 좌표(위도 35.86,
        # 경도 129.22) - weather_query가 없는 도시는 이 좌표로 조회한다.
        weather_lat_lng=(35.86, 129.22),
        tour_api_area_code=None,
        tour_api_ldong_regn_cd="47",
    ),
    "jeonju": CityProfile(
        code="jeonju",
        label_ko="전주",
        # J3(2026.12.28) - 84개 시나리오가 main/all 둘 다 새 활성화 기준을
        # 통과해(busiest_place_share_pct 제외) 경주처럼 all로 활성화하고
        # 노출한다.
        visible=True,
        # 자동차 - J3(2026.12.28)에서 낮 시간으로 재측정했다(카카오맵
        # "나중에 출발" 2026-12-29 화 오전 11:50 기준, 전주한옥마을 출발).
        # 덕진공원 4.60km 밤 11분/낮 12분, 국립전주박물관 5.89km 밤 16분/
        # 낮 19분, 전주역 3.96km 밤 12분/낮 13분, 한국도로공사 전주수목원
        # 10.51km 밤 23분/낮 25분. CAR_FIXED_MINUTES(8분)·
        # ROUTE_DETOUR_FACTOR(1.3)를 그대로 두고 낮 값에 최소제곱으로
        # 맞추면 50.4km/h(오차 +3.1/-1.9/+1.1/-0.7분) - 50.0으로 쓴다
        # (2026.12.17 밤 측정값 60.0은 낮보다 빨라 그대로 못 쓴다).
        # 대중교통 - 카카오맵 웹은 출발 시간을 지정할 수 없어 낮 재측정을
        # 못 했다. 2026.12.17 밤 측정값 16.0km/h를 그대로 둔다. 밤은
        # 배차 간격이 포함돼 낮보다 느린 쪽으로 쏠리므로(실제보다 빠르게
        # 나와 이동 시간을 짧게 잡는 일은 없다), 과소추정 위험이 없다.
        transit_speed_kmh=16.0,
        car_speed_kmh=50.0,
        default_day_transport="transit",
        weather_query=None,
        # 전주 좌표 (35.82, 127.15) - 경주와 같은 방식(좌표 조회).
        weather_lat_lng=(35.82, 127.15),
        tour_api_area_code=None,
        tour_api_ldong_regn_cd="52",
        # 전주 J2(2026.12.21) - 구역 4개 확정 후 compute_extreme_distance_
        # threshold.py --city jeonju 실행 결과. 이웃 구역 쌍 거리(km):
        # 덕진-한옥마을 4.69, 덕진-팔복 4.72, 한옥마을-효자 5.50,
        # 효자-팔복 5.95. 최대 5.95km에 ceil(+0.5)한 7.0km를 쓴다.
        extreme_distance_km=7.0,
    ),
}


def _by_code(attr: str) -> dict:
    return {
        code: value
        for code, profile in CITY_PROFILES.items()
        if (value := getattr(profile, attr)) is not None
    }


VISIBLE_CITY_CODES: set[str] = {code for code, profile in CITY_PROFILES.items() if profile.visible}
SUPPORTED_CITIES: list[str] = [code for code, profile in CITY_PROFILES.items() if profile.visible]
TRANSIT_SPEED_KMH_BY_CITY: dict[str, float] = _by_code("transit_speed_kmh")
CAR_SPEED_KMH_BY_CITY: dict[str, float] = _by_code("car_speed_kmh")
WEATHER_QUERY_CITY_BY_CODE: dict[str, str] = _by_code("weather_query")
TOUR_API_AREA_CODE_BY_CITY: dict[str, str] = _by_code("tour_api_area_code")
TOUR_API_LDONG_REGN_CD_BY_CITY: dict[str, str] = _by_code("tour_api_ldong_regn_cd")
