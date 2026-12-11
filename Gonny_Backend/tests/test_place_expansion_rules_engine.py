"""scripts/place_expansion/ 규칙 엔진 테스트 - 모킹 입력만 쓰고 네트워크를
호출하지 않는다(요구사항 10). 결정성·게이트·overrides·어휘·도시 설정
분리를 각각 검증한다."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pytest

from place_expansion import city_config, engine, mapping, report, rules


# --- 테스트용 후보/기존 장소 팩토리 -------------------------------------------


def make_candidate(**overrides) -> dict:
    base = {
        "contentid": "1000",
        "contenttypeid": "12",
        "title": "테스트장소",
        "addr1": "서울특별시 종로구 테스트로 1",
        "latitude": 37.573,
        "longitude": 126.979,
        "has_firstimage": True,
        "lcls_systm1": "HS",
        "lcls_systm2": "HS01",
        "lcls_systm3": "HS010100",
        "flags": [],
        "raw": {"cpyrhtDivCd": "Type1"},
        "detail_common": {},
        "open_hours": None,
        "closed_days": None,
    }
    base.update(overrides)
    return base


def make_place(**overrides) -> dict:
    base = {
        "id": "seoul-jongno-1",
        "name": "테스트기존장소",
        "summary": "테스트용 기존 장소.",
        "area": "jongno",
        "latitude": 37.573,
        "longitude": 126.979,
        "content_id": None,
        "activity_type": ["문화·역사"],
        "mood": ["조용함"],
        "visual_feature": ["포토스팟"],
        "budget_level": ["medium"],
        "suitable_for": ["couple"],
        "time_fit": ["afternoon"],
        "pace": ["easy"],
        "mobility": ["walkable"],
        "duration_hours": 2,
        "priority": 5,
    }
    # mvp_tier는 실제 카탈로그 JSON처럼 기본적으로 키 자체를 안 넣는다
    # (PlaceData 기본값 "standard"가 적용되게) - overrides로 명시할 때만 넣는다.
    base.update(overrides)
    return base


def jongno_cluster(n: int = 3, area: str = "jongno", lat: float = 37.573, lng: float = 126.979) -> list[dict]:
    return [make_place(id=f"seoul-{area}-{i}", area=area, latitude=lat, longitude=lng) for i in range(n)]


# --- R1 제외 규칙 각각 ----------------------------------------------------------


class TestR1Exclusions:
    def test_quality_flag_excludes(self):
        result = rules.apply_r1_exclusions([make_candidate(flags=["brand_store"])])
        assert len(result.excluded) == 1
        assert result.excluded[0]["exclusion_reason"] == "quality_flag:brand_store"
        assert result.survivors == []

    def test_name_pattern_excludes(self):
        result = rules.apply_r1_exclusions([make_candidate(title="종로 어린이공원")])
        assert result.excluded[0]["exclusion_reason"] == "name_pattern:어린이공원"

    def test_unmapped_classification_excludes(self):
        result = rules.apply_r1_exclusions([make_candidate(lcls_systm2="ZZ99")])
        assert result.excluded[0]["exclusion_reason"] == "unmapped"

    def test_no_image_excludes(self):
        result = rules.apply_r1_exclusions([make_candidate(has_firstimage=False)])
        assert result.excluded[0]["exclusion_reason"] == "no_image"

    def test_missing_coordinates_excludes(self):
        result = rules.apply_r1_exclusions([make_candidate(latitude=None)])
        assert result.excluded[0]["exclusion_reason"] == "coord_missing"

    def test_clean_candidate_survives(self):
        result = rules.apply_r1_exclusions([make_candidate()])
        assert result.excluded == []
        assert len(result.survivors) == 1

    def test_force_include_releases_name_pattern_only(self):
        candidate = make_candidate(contentid="42", title="종로 어린이공원")
        result = rules.apply_r1_exclusions([candidate], force_include=frozenset({"42"}))
        assert result.excluded == []
        assert len(result.survivors) == 1

    def test_force_include_does_not_release_no_image(self):
        candidate = make_candidate(contentid="42", has_firstimage=False)
        result = rules.apply_r1_exclusions([candidate], force_include=frozenset({"42"}))
        assert result.excluded[0]["exclusion_reason"] == "no_image"

    def test_force_include_does_not_release_coord_missing(self):
        candidate = make_candidate(contentid="42", latitude=None)
        result = rules.apply_r1_exclusions([candidate], force_include=frozenset({"42"}))
        assert result.excluded[0]["exclusion_reason"] == "coord_missing"

    def test_candidate_duplicate_exclusion_exact_normalized_name_match(self):
        a = make_candidate(contentid="1", title="경복궁 서문", latitude=37.579, longitude=126.977)
        b = make_candidate(contentid="2", title="경복궁서문", latitude=37.5791, longitude=126.9771)
        result = rules.apply_candidate_duplicate_exclusion([a, b])
        assert len(result.survivors) == 1
        assert result.survivors[0]["contentid"] == "1"
        assert result.excluded[0]["exclusion_reason"] == "candidate_duplicate_of:1"

    def test_candidate_duplicate_exclusion_high_similarity_match(self):
        a = make_candidate(contentid="1", title="경복궁동문", latitude=37.579, longitude=126.977)
        b = make_candidate(contentid="2", title="경복궁동문지", latitude=37.5791, longitude=126.9771)
        result = rules.apply_candidate_duplicate_exclusion([a, b])
        assert len(result.survivors) == 1
        assert result.excluded[0]["exclusion_reason"] == "candidate_duplicate_of:1"

    def test_candidate_duplicate_exclusion_keeps_far_apart_similar_names(self):
        a = make_candidate(contentid="1", title="경복궁 서문", latitude=37.579, longitude=126.977)
        b = make_candidate(contentid="2", title="경복궁 서문", latitude=35.1, longitude=129.0)
        result = rules.apply_candidate_duplicate_exclusion([a, b])
        assert len(result.survivors) == 2

    def test_candidate_duplicate_exclusion_keeps_containment_relation(self):
        """"종묘"/"종묘광장공원"처럼 한쪽이 다른 쪽에 포함되는 관계는
        중복이 아니다(요구사항 그대로) - 유사도가 0.9 미만이다."""
        a = make_candidate(contentid="1", title="종묘 [유네스코 세계유산]", latitude=37.574, longitude=126.994)
        b = make_candidate(contentid="2", title="종묘광장공원", latitude=37.5741, longitude=126.9941)
        result = rules.apply_candidate_duplicate_exclusion([a, b])
        assert len(result.survivors) == 2

    def test_candidate_duplicate_exclusion_keeps_shared_generic_suffix(self):
        """"선화랑"/"가람화랑"처럼 흔한 접미사만 같은 서로 다른 장소는
        0.45 기준에서는 중복으로 잘못 묶였지만 0.9 기준에서는 아니다."""
        a = make_candidate(contentid="1", title="선화랑", latitude=37.573, longitude=126.985)
        b = make_candidate(contentid="2", title="가람화랑", latitude=37.5731, longitude=126.9851)
        result = rules.apply_candidate_duplicate_exclusion([a, b])
        assert len(result.survivors) == 2


# --- 분류 매핑/unmapped ---------------------------------------------------------


class TestClassificationMapping:
    def test_known_code_resolves(self):
        rule = rules.resolve_classification("HS01")
        assert rule is not None
        assert rule.activity_type == ["문화·역사"]
        assert rule.main_allowed is True

    def test_unknown_code_returns_none(self):
        assert rules.resolve_classification("ZZ99") is None

    def test_none_code_returns_none(self):
        assert rules.resolve_classification(None) is None

    def test_religion_codes_are_not_main_allowed(self):
        for code in mapping.RELIGION_PERFORMANCE_CODES:
            rule = mapping.LCLS_SYSTM2_MAPPING[code]
            assert rule.main_allowed is False

    def test_classification_cap_key_groups_nature_codes(self):
        keys = {mapping.classification_cap_key(c) for c in ["NA01", "NA02", "VE01", "VE03"]}
        assert keys == {"NATURE"}

    def test_classification_cap_key_defaults_to_code_itself(self):
        assert mapping.classification_cap_key("SH05") == "SH05"

    def test_classification_cap_ratio_known_group(self):
        assert mapping.classification_cap_ratio("VE07") == 0.18

    def test_classification_cap_ratio_default(self):
        assert mapping.classification_cap_ratio("SH05") == mapping.DEFAULT_CLASSIFICATION_CAP_RATIO


# --- 상한 계산식(R4) ------------------------------------------------------------


class TestCapFormulas:
    def test_main_target_t_default_formula(self):
        assert rules.compute_main_target_t() == 108  # ceil(30*3*1.2)

    def test_main_target_t_override(self):
        assert rules.compute_main_target_t(50) == 50

    def test_new_main_target_clamped_to_zero(self):
        assert rules.compute_new_main_target(108, 200) == 0

    def test_new_main_target_positive(self):
        assert rules.compute_new_main_target(108, 80) == 28

    def test_alternate_cap_is_1_4x_t(self):
        assert rules.compute_alternate_cap(100) == 140

    @pytest.mark.parametrize(
        "area_count,expected",
        [
            (1, 108),  # max(0.15, 1.5/1)=1.5 -> ceil(108*1.5)=162... see below
        ],
    )
    def test_area_cap_single_area(self, area_count, expected):
        # area_count=1 -> ratio=max(0.15, 1.5)=1.5 -> ceil(108*1.5)=162
        assert rules.compute_area_cap(108, 1) == 162

    def test_area_cap_many_areas_floors_at_min_ratio(self):
        # area_count=20 -> 1.5/20=0.075 < 0.15 -> ratio=0.15 -> ceil(108*0.15)=17
        assert rules.compute_area_cap(108, 20) == 17

    def test_area_cap_mid_area_count(self):
        # area_count=11(서울 실제 구역 수) -> 1.5/11=0.1364<0.15 -> ratio=0.15 -> ceil(108*0.15)=17
        assert rules.compute_area_cap(108, 11) == 17

    def test_area_cap_zero_areas_is_zero(self):
        assert rules.compute_area_cap(108, 0) == 0

    def test_classification_cap_uses_group_ratio(self):
        assert rules.compute_classification_cap(108, "VE07") == 20  # ceil(108*0.18)

    def test_classification_cap_uses_default_ratio(self):
        assert rules.compute_classification_cap(108, "SH05") == 7  # ceil(108*0.06)


# --- R5 구역 배정 --------------------------------------------------------------


class TestAreaAssignment:
    def test_extract_administrative_area_name_finds_gu(self):
        assert rules.extract_administrative_area_name("서울특별시 종로구 세종로 1") == "종로구"

    def test_extract_administrative_area_name_finds_gun(self):
        assert rules.extract_administrative_area_name("부산광역시 기장군 기장읍 1") == "기장군"

    def test_extract_administrative_area_name_unknown_without_gu(self):
        assert rules.extract_administrative_area_name("세종특별자치시 한누리대로 1") == "unknown"

    def test_area_centers_require_min_places(self):
        places = jongno_cluster(2)  # 3 미만
        centers = rules.compute_area_centers(places, min_places=3)
        assert centers == []

    def test_area_centers_computed_for_enough_places(self):
        places = jongno_cluster(3)
        centers = rules.compute_area_centers(places, min_places=3)
        assert len(centers) == 1
        assert centers[0].area == "jongno"

    def test_assign_area_within_distance(self):
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        candidate = make_candidate(latitude=37.574, longitude=126.980)
        assignment = rules.assign_area(candidate, centers, distance_threshold_km=3.0)
        assert assignment.area == "jongno"
        assert assignment.within_distance is True

    def test_assign_area_beyond_distance(self):
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        candidate = make_candidate(latitude=35.1, longitude=129.0)
        assignment = rules.assign_area(candidate, centers, distance_threshold_km=3.0)
        assert assignment.area == "jongno"
        assert assignment.within_distance is False

    def test_assign_area_no_centers_returns_none_area(self):
        candidate = make_candidate()
        assignment = rules.assign_area(candidate, [], distance_threshold_km=3.0)
        assert assignment.area is None
        assert assignment.within_distance is False

    def test_distance_threshold_minimum_is_3km(self):
        centers = [
            rules.AreaCenter(area="a", latitude=37.5, longitude=127.0),
            rules.AreaCenter(area="b", latitude=37.501, longitude=127.001),
        ]
        assert rules.compute_area_assignment_distance_km(centers, None) == 3.0

    def test_distance_threshold_override_wins(self):
        assert rules.compute_area_assignment_distance_km([], 5.5) == 5.5

    def test_distance_threshold_single_center_defaults_to_3km(self):
        centers = [rules.AreaCenter(area="a", latitude=37.5, longitude=127.0)]
        assert rules.compute_area_assignment_distance_km(centers, None) == 3.0


# --- 라운드로빈 구역 균형 + 결정성 ------------------------------------------------


class TestSelectionRoundRobin:
    def _build_two_area_survivors(self):
        """구역별 3곳씩, 분류 상한(§4)이 라운드로빈 테스트를 간섭하지 않게
        전부 다른 lcls_systm2(=다른 상한 그룹)를 쓴다. 가중치 내림차순으로
        배정해 각 구역 큐 안의 점수 순서가 인덱스 순서(0,1,2)와 일치하게
        한다(HS01=4, VE04=3, LS01=0 / VE07=2, SH05=1, HS02=0)."""
        centers = [
            rules.AreaCenter(area="area_a", latitude=37.50, longitude=127.00),
            rules.AreaCenter(area="area_b", latitude=37.60, longitude=127.10),
        ]
        area_codes = {
            "area_a": ["HS01", "VE04", "LS01"],
            "area_b": ["VE07", "SH05", "HS02"],
        }
        survivors = []
        for area, (lat, lng) in [("area_a", (37.50, 127.00)), ("area_b", (37.60, 127.10))]:
            for i, code in enumerate(area_codes[area]):
                survivors.append(make_candidate(
                    contentid=f"{area}-{i}", title=f"{area} 궁 {i}", latitude=lat, longitude=lng,
                    lcls_systm2=code,
                ))
        return survivors, centers

    def test_round_robin_alternates_between_areas(self):
        survivors, centers = self._build_two_area_survivors()
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=1000,
        )
        # new_main_target = 1000 (existing_main=0) 이지만 실제로는 6개뿐이라
        # 전부 메인이 된다 - 라운드로빈 순서(지역 알파벳순 area_a, area_b
        # 번갈아)만 확인한다.
        order = [m["contentid"] for m in outcome.mains]
        assert order == ["area_a-0", "area_b-0", "area_a-1", "area_b-1", "area_a-2", "area_b-2"]

    def test_round_robin_stops_at_target_without_emptying_one_area_first(self):
        survivors, centers = self._build_two_area_survivors()
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=3,
        )
        assert [m["contentid"] for m in outcome.mains] == ["area_a-0", "area_b-0", "area_a-1"]
        leftover_ids = {a["contentid"] for a in outcome.alternates}
        assert leftover_ids == {"area_a-2", "area_b-1", "area_b-2"}
        leftover_reasons = {a["contentid"]: a["tier_reason"] for a in outcome.alternates}
        assert leftover_reasons["area_b-1"] == "main_target_reached"

    def test_determinism_two_runs_identical(self):
        survivors, centers = self._build_two_area_survivors()
        outcome1 = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=3,
        )
        outcome2 = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=3,
        )
        assert [m["contentid"] for m in outcome1.mains] == [m["contentid"] for m in outcome2.mains]
        assert [a["contentid"] for a in outcome1.alternates] == [a["contentid"] for a in outcome2.alternates]

    def test_tie_breaks_by_contentid_ascending(self):
        # 점수가 같은 두 후보(같은 분류/제목 패턴)는 contentid 오름차순으로 뽑힌다.
        survivors = [
            make_candidate(contentid="200", title="같은점수", latitude=37.50, longitude=127.00, lcls_systm2="HS02"),
            make_candidate(contentid="100", title="같은점수", latitude=37.50, longitude=127.00, lcls_systm2="HS02"),
        ]
        centers = [rules.AreaCenter(area="area_a", latitude=37.50, longitude=127.00)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=1,
        )
        assert [m["contentid"] for m in outcome.mains] == ["100"]

    def test_religion_performance_capped_at_two_per_area(self):
        survivors = [
            make_candidate(contentid=f"r{i}", title=f"절{i}", latitude=37.50, longitude=127.00, lcls_systm2="HS03")
            for i in range(4)
        ]
        centers = [rules.AreaCenter(area="area_a", latitude=37.50, longitude=127.00)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=108,
            allow_representative_religion_main=False,
        )
        assert len(outcome.mains) == 0  # HS03은 메인 불가(대표 1곳 허용 옵션 꺼짐)
        assert len(outcome.alternates) == 2
        assert len(outcome.rejected) == 2
        assert all(r["exclusion_reason"] == "religion_performance_area_cap_exceeded" for r in outcome.rejected)

    def test_religion_representative_main_allowed_by_default(self):
        """구역당 대표 1곳(Type1 사진 + 점수 최고)은 메인 허용 옵션이
        기본값(True)일 때 메인이 되고, 나머지는 기존처럼 구역당 2곳
        대안 상한이 적용된다."""
        survivors = [
            make_candidate(contentid=f"r{i}", title=f"절{i}", latitude=37.50, longitude=127.00, lcls_systm2="HS03")
            for i in range(4)
        ]
        centers = [rules.AreaCenter(area="area_a", latitude=37.50, longitude=127.00)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=108,
        )
        assert [m["contentid"] for m in outcome.mains] == ["r0"]  # 동점이면 contentid 오름차순
        assert len(outcome.alternates) == 2
        assert len(outcome.rejected) == 1

    def test_alternate_cap_rejects_overflow(self):
        survivors = [
            make_candidate(contentid=f"s{i}", title=f"쇼핑{i}", latitude=37.50, longitude=127.00, lcls_systm2="SH05")
            for i in range(5)
        ]
        centers = [rules.AreaCenter(area="area_a", latitude=37.50, longitude=127.00)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=1,
        )
        # t=1 -> alternate_cap = ceil(1.4*1) = 2; mains 상한도 1이라 첫 1개만 메인.
        assert len(outcome.mains) == 1
        assert len(outcome.alternates) == 2
        assert len(outcome.rejected) == 2
        assert all(r["exclusion_reason"] == "alternate_cap_exceeded" for r in outcome.rejected)

    def test_not_main_eligible_candidate_goes_to_alternate_with_reason(self):
        # EX01은 대표 1곳 예외가 없는 메인 불가 분류(체험·전시류)라서 쓴다
        # - HS03/VE06은 대표 1곳 메인 허용 옵션(기본 True) 때문에 이 테스트
        # 의도(메인 불가 -> 대안)와 안 맞게 된다.
        survivors = [make_candidate(contentid="1", lcls_systm2="EX01")]
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=108,
        )
        assert outcome.mains == []
        assert len(outcome.alternates) == 1
        assert outcome.alternates[0]["tier_reason"] == "classification_main_not_allowed"


# --- 선정 품질 개선 규칙(PR #186/#187 보정 검증 후속) ---------------------------


class TestSubFacilityDemotion:
    def test_candidate_is_sub_facility_of_existing_catalog_place(self):
        parent = make_place(id="seoul-jongno-gbg", name="경복궁", area="jongno", latitude=37.5760, longitude=126.9767)
        child = make_candidate(contentid="1", title="경복궁 별궁", latitude=37.5761, longitude=126.9768)
        outcome = rules.select_mains_and_alternates(
            [child], existing_places=[parent], centers=[rules.AreaCenter(area="jongno", latitude=37.5760, longitude=126.9767)],
            distance_threshold_km=50.0, t=108,
        )
        assert outcome.mains == []
        assert outcome.alternates[0]["tier_reason"] == "sub_facility_of_main"

    def test_candidate_is_sub_facility_of_another_candidate(self):
        parent = make_candidate(contentid="1", title="경희궁", latitude=37.5704, longitude=126.9685)
        child = make_candidate(contentid="2", title="경희궁 숭정전", latitude=37.5705, longitude=126.9686)
        outcome = rules.select_mains_and_alternates(
            [parent, child], existing_places=[], centers=[rules.AreaCenter(area="jongno", latitude=37.5704, longitude=126.9685)],
            distance_threshold_km=50.0, t=108,
        )
        assert [m["contentid"] for m in outcome.mains] == ["1"]
        assert [a["contentid"] for a in outcome.alternates] == ["2"]
        assert outcome.alternates[0]["tier_reason"] == "sub_facility_of_main"

    def test_beyond_300m_is_not_sub_facility(self):
        parent = make_candidate(contentid="1", title="경희궁", latitude=37.5704, longitude=126.9685)
        far_child = make_candidate(contentid="2", title="경희궁 숭정전", latitude=37.58, longitude=126.98)
        outcome = rules.select_mains_and_alternates(
            [parent, far_child], existing_places=[],
            centers=[rules.AreaCenter(area="jongno", latitude=37.5704, longitude=126.9685)],
            distance_threshold_km=50.0, t=108,
        )
        assert {m["contentid"] for m in outcome.mains} == {"1", "2"}

    def test_short_parent_name_not_used(self):
        # 1글자 이름은 우연한 접두어 일치를 막기 위해 상위 시설로 안 본다.
        parent = make_candidate(contentid="1", title="역", latitude=37.5704, longitude=126.9685)
        child = make_candidate(contentid="2", title="역사박물관", latitude=37.5705, longitude=126.9686)
        outcome = rules.select_mains_and_alternates(
            [parent, child], existing_places=[],
            centers=[rules.AreaCenter(area="jongno", latitude=37.5704, longitude=126.9685)],
            distance_threshold_km=50.0, t=108,
        )
        assert {m["contentid"] for m in outcome.mains} == {"1", "2"}

    def test_independent_landmark_suffix_is_not_sub_facility(self):
        # 접두어+거리는 맞아도 접미가 독자적인 명소 이름(거리·시장·마을 등)
        # 이면 하위 시설로 보지 않는다("국제시장 젊음의거리" 실측 확인).
        parent = make_candidate(contentid="1", title="테스트시장", latitude=37.5704, longitude=126.9685)
        child = make_candidate(contentid="2", title="테스트시장 젊음의거리", latitude=37.5705, longitude=126.9686)
        outcome = rules.select_mains_and_alternates(
            [parent, child], existing_places=[],
            centers=[rules.AreaCenter(area="jongno", latitude=37.5704, longitude=126.9685)],
            distance_threshold_km=50.0, t=108,
        )
        assert {m["contentid"] for m in outcome.mains} == {"1", "2"}

    def test_building_suffix_still_sub_facility(self):
        # "궁/전/당/각/문/관" 같은 건물 단위 접미는 계속 하위 시설로 본다
        # (요구사항2가 명시한 "그대로 유지" 케이스).
        assert rules.is_independent_landmark_name(
            rules.normalize_candidate_name_for_duplicate("테스트궁숭정전")
        ) is False


class TestSmallGallery:
    def test_gallery_keyword_without_museum_is_alternate_only(self):
        assert rules.is_small_gallery("VE07", "유엠갤러리") is True
        assert rules.is_small_gallery("VE07", "대안공간 루프") is True

    def test_museum_exception_keyword_keeps_main_allowed(self):
        assert rules.is_small_gallery("VE07", "서울시립미술관") is False
        assert rules.is_small_gallery("VE07", "국립중앙박물관") is False

    def test_only_applies_to_ve07(self):
        assert rules.is_small_gallery("HS01", "무슨갤러리") is False

    def test_small_gallery_demoted_in_selection(self):
        survivors = [make_candidate(contentid="1", title="유엠갤러리", lcls_systm2="VE07")]
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=108,
        )
        assert outcome.mains == []
        assert outcome.alternates[0]["tier_reason"] == "small_gallery_alternate_only"


class TestAlternateOnlyNamePattern:
    def test_matches_literal_patterns(self):
        c = make_candidate(title="충렬탑(부산)", lcls_systm2="HS02")
        assert rules.match_alternate_only_name_pattern(c) == "충렬탑"

    def test_generic_sadang_word_is_not_a_pattern(self):
        """"국회의사당"처럼 "사당"을 포함하는 멀쩡한 랜드마크가 있어
        일반 명사 "사당"은 패턴으로 쓰지 않는다(실측 확인)."""
        c = make_candidate(title="국회의사당", lcls_systm2="VE01")
        assert rules.match_alternate_only_name_pattern(c) is None

    def test_memorial_hall_allowed_when_ve07_and_type1_photo(self):
        c = make_candidate(title="안중근의사기념관", lcls_systm2="VE07", raw={"cpyrhtDivCd": "Type1"})
        assert rules.match_alternate_only_name_pattern(c) is None

    def test_memorial_hall_blocked_without_type1_photo(self):
        c = make_candidate(title="안중근의사기념관", lcls_systm2="VE07", raw={"cpyrhtDivCd": "Type3"})
        assert rules.match_alternate_only_name_pattern(c) == "기념관"

    def test_memorial_hall_blocked_when_not_ve07(self):
        c = make_candidate(title="고촌이종근기념관", lcls_systm2="EX06", raw={"cpyrhtDivCd": "Type1"})
        assert rules.match_alternate_only_name_pattern(c) == "기념관"

    def test_statue_suffixes_match(self):
        assert rules.match_alternate_only_name_pattern(make_candidate(title="백마고지 3용사의 상")) == "의 상"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="유관순열사상")) == "열사상"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="테스트동상")) == "동상"

    def test_rink_and_market_suffixes_match(self):
        assert rules.match_alternate_only_name_pattern(make_candidate(title="롯데월드 아이스링크")) == "아이스링크"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="세운전자상가")) == "전자상가"

    def test_trailing_bracket_tag_does_not_block_suffix_match(self):
        # "목동아이스링크(실내)"처럼 끝에 꼬리표가 붙어도 접미 패턴을 본다.
        c = make_candidate(title="목동아이스링크(실내)")
        assert rules.match_alternate_only_name_pattern(c) == "아이스링크"

    def test_trail_segment_pattern_matches(self):
        c = make_candidate(title="[부산 갈맷길] 2코스 2구간")
        assert rules.match_alternate_only_name_pattern(c) == "N코스 N구간"

    def test_trail_segment_pattern_requires_both_course_and_segment(self):
        # "구간" 없이 "코스"만 있는 표기(둘레길 전체 코스 이름)는 매칭하지 않는다.
        c = make_candidate(title="[종로둘레길 3코스] 낙산 코스")
        assert rules.match_alternate_only_name_pattern(c) is None

    def test_small_temple_suffixes_match(self):
        assert rules.match_alternate_only_name_pattern(make_candidate(title="옥련선원", lcls_systm2="HS03")) == "선원"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="테스트암자", lcls_systm2="HS03")) == "암자"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="내원정사", lcls_systm2="HS03")) == "정사"

    def test_memorial_structure_suffix_matches(self):
        assert rules.match_alternate_only_name_pattern(make_candidate(title="한국유림독립운동파리장서비")) == "비"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="불굴의 기념비")) == "기념비"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="호국추모비")) == "추모비"
        assert rules.match_alternate_only_name_pattern(make_candidate(title="평화의 탑")) == "탑"

    def test_memorial_structure_suffix_does_not_match_prefix_or_middle(self):
        # "비"가 접두·중간에 오는 실제 지명은 끝 기준(endswith)이라 애초에
        # 걸리지 않는다 - 단어 경계를 별도로 구현할 필요가 없다.
        assert rules.match_alternate_only_name_pattern(make_candidate(title="비원")) is None
        assert rules.match_alternate_only_name_pattern(make_candidate(title="비봉산")) is None
        assert rules.match_alternate_only_name_pattern(make_candidate(title="비석골마을")) is None


class TestReligionRepresentativeDistanceException:
    def test_representative_bypasses_distance_too(self):
        # 대표 사찰 예외(요구사항4)는 분류뿐 아니라 거리 조건도 통과시킨다
        # (범어사 케이스).
        far = make_candidate(contentid="1", title="대표사찰", latitude=36.0, longitude=127.5, lcls_systm2="HS03")
        centers = [rules.AreaCenter(area="area_a", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            [far], existing_places=[], centers=centers, distance_threshold_km=3.0, t=108,
        )
        assert [m["contentid"] for m in outcome.mains] == ["1"]

    def test_small_temple_excluded_from_representative_pool(self):
        # 소형 사찰류(선원 등)는 동점이라도 대표 후보 풀에서 제외되어, 같은
        # 구역의 다른 종교 시설이 대표가 될 기회를 잃지 않는다("옥련선원"이
        # 구역 대표를 차지해 더 대표성 있는 시설이 예외를 못 받던 문제).
        small_temple = make_candidate(
            contentid="1", title="테스트선원", latitude=37.573, longitude=126.979, lcls_systm2="HS03",
        )
        church = make_candidate(
            contentid="2", title="테스트교회", latitude=37.573, longitude=126.979, lcls_systm2="HS03",
        )
        centers = [rules.AreaCenter(area="area_a", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            [small_temple, church], existing_places=[], centers=centers, distance_threshold_km=50.0, t=108,
        )
        assert [m["contentid"] for m in outcome.mains] == ["2"]
        alt_reasons = {a["contentid"]: a["tier_reason"] for a in outcome.alternates}
        assert alt_reasons["1"] == "name_pattern_alternate_only:선원"


class TestNatureDistanceClusterException:
    def test_solo_nature_candidate_stays_distance_exceeded(self):
        far = make_candidate(contentid="1", title="먼산", latitude=36.0, longitude=127.5, lcls_systm2="NA01")
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            [far], existing_places=[], centers=centers, distance_threshold_km=3.0, t=108,
        )
        assert outcome.mains == []
        assert outcome.alternates[0]["tier_reason"] == "distance_exceeded"

    def test_clustered_nature_candidates_become_new_area_cluster_candidate(self):
        a = make_candidate(contentid="1", title="먼산A", latitude=36.000, longitude=127.500, lcls_systm2="NA01")
        b = make_candidate(contentid="2", title="먼산B", latitude=36.010, longitude=127.505, lcls_systm2="NA02")
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            [a, b], existing_places=[], centers=centers, distance_threshold_km=3.0, t=108,
        )
        assert outcome.mains == []
        reasons = {alt["contentid"]: alt["tier_reason"] for alt in outcome.alternates}
        assert reasons == {"1": "new_area_cluster_candidate", "2": "new_area_cluster_candidate"}

    def test_non_nature_classification_not_clustered(self):
        # NATURE 그룹이 아니면(예: HS01) 거리 초과시 그대로 distance_exceeded.
        far = make_candidate(contentid="1", title="먼절", latitude=36.0, longitude=127.5, lcls_systm2="HS01")
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            [far], existing_places=[], centers=centers, distance_threshold_km=3.0, t=108,
        )
        assert outcome.alternates[0]["tier_reason"] == "distance_exceeded"

    def test_cross_admin_area_candidates_are_not_clustered_together(self):
        # 2026.12.06: 거리상 가깝지만 행정구역이 다르면(실측: 노원구 근처의
        # 중랑구 "봉화산") 같은 묶음으로 union되지 않는다 - 각자 자기
        # 행정구역 안에서(동반이 없으면 "단독") 평가된다.
        a = make_candidate(
            contentid="1", title="먼산A", latitude=36.000, longitude=127.500,
            lcls_systm2="NA01", addr1="서울특별시 노원구 테스트로 1",
        )
        b = make_candidate(
            contentid="2", title="먼산B", latitude=36.001, longitude=127.501,
            lcls_systm2="NA01", addr1="서울특별시 중랑구 테스트로 1",
        )
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            [a, b], existing_places=[], centers=centers, distance_threshold_km=3.0, t=108,
        )
        reasons = {alt["contentid"]: alt["tier_reason"] for alt in outcome.alternates}
        assert reasons == {"1": "distance_exceeded", "2": "distance_exceeded"}

    def test_admin_area_split_does_not_duplicate_or_lose_candidates(self):
        # 행정구역이 다른 후보를 묶음에서 뺀 뒤에도 후보 전체 수는 그대로
        # 보존되고(중복·누락 없음), 같은 행정구역 후보끼리는 그대로 묶인다.
        a = make_candidate(
            contentid="1", title="먼산A", latitude=36.000, longitude=127.500,
            lcls_systm2="NA01", addr1="서울특별시 노원구 테스트로 1",
        )
        b = make_candidate(
            contentid="2", title="먼산B", latitude=36.001, longitude=127.501,
            lcls_systm2="NA01", addr1="서울특별시 노원구 테스트로 2",
        )
        c = make_candidate(
            contentid="3", title="먼산C", latitude=36.002, longitude=127.502,
            lcls_systm2="NA01", addr1="서울특별시 중랑구 테스트로 1",
        )
        centers = [rules.AreaCenter(area="jongno", latitude=37.573, longitude=126.979)]
        outcome = rules.select_mains_and_alternates(
            [a, b, c], existing_places=[], centers=centers, distance_threshold_km=3.0, t=108,
        )
        all_ids = {alt["contentid"] for alt in outcome.alternates} | {m["contentid"] for m in outcome.mains}
        assert all_ids == {"1", "2", "3"}
        reasons = {alt["contentid"]: alt["tier_reason"] for alt in outcome.alternates}
        assert reasons["1"] == "new_area_cluster_candidate"
        assert reasons["2"] == "new_area_cluster_candidate"
        assert reasons["3"] == "distance_exceeded"


# --- R6 필드 생성 ---------------------------------------------------------------


class TestFieldGeneration:
    def test_season_months_keyword_match(self):
        assert rules.compute_season_months("동백섬 벚꽃길") == [3, 4]

    def test_season_months_no_keyword_is_empty(self):
        assert rules.compute_season_months("아무 장소") == []

    def test_leports_theme_walk_keyword(self):
        assert rules.compute_leports_theme_tags("LS01", "해변 산책로") == ["walk"]

    def test_leports_theme_defaults_to_sports(self):
        assert rules.compute_leports_theme_tags("LS01", "서핑 스쿨") == ["sports"]

    def test_leports_theme_only_applies_to_ls_codes(self):
        assert rules.compute_leports_theme_tags("HS01", "둘레길") == []

    def test_most_common_value_list_field(self):
        assert rules.most_common_value([["a", "b"], ["a", "b"], ["c"]]) == ("a", "b")

    def test_catalog_defaults_filters_by_activity_type(self):
        places = [
            make_place(activity_type=["문화·역사"], budget_level=["high"], duration_hours=3, priority=7),
            make_place(activity_type=["문화·역사"], budget_level=["high"], duration_hours=3, priority=7),
            make_place(activity_type=["쇼핑"], budget_level=["low"], duration_hours=1, priority=1),
        ]
        defaults = rules.compute_catalog_defaults(places, "문화·역사")
        assert defaults.list_fields["budget_level"] == ["high"]
        assert defaults.numeric_fields["duration_hours"] == 3

    def test_catalog_defaults_falls_back_to_whole_catalog_when_type_absent(self):
        places = [make_place(activity_type=["쇼핑"])]
        defaults = rules.compute_catalog_defaults(places, "문화·역사")
        assert defaults.list_fields["budget_level"] == ["medium"]

    def test_build_place_id(self):
        assert rules.build_place_id("seoul", "12345") == "seoul-tour-12345"

    def test_build_summary_text(self):
        assert rules.build_summary_text("종로구", "문화·역사") == "종로구 문화·역사."

    def test_build_summary_text_unknown_area_omits_prefix(self):
        assert rules.build_summary_text("unknown", "쇼핑") == "쇼핑."

    def test_existing_main_counts_excludes_alternate(self):
        places = [
            make_place(mvp_tier="alternate", area="a"),
            make_place(mvp_tier="standard", area="a"),
            make_place(area="b"),  # mvp_tier 키 자체가 없음 -> 기본값 "standard"
        ]
        total, by_area = rules.compute_existing_main_counts(places)
        assert total == 2
        assert by_area == {"a": 1, "b": 1}

    def test_existing_main_counts_excludes_restaurants(self):
        """식당(activity_type=미식, meal_eligible 기본값 True)은 활동 슬롯을
        다투지 않아 메인으로 세지 않는다 - 부산 카탈로그의 mvp_tier="core"
        식당 표기도 바로 이 조건(식당 + meal_eligible=True)으로 자동 제외된다."""
        places = [
            make_place(area="a", activity_type=["문화·역사"]),
            make_place(area="a", activity_type=["미식"]),
            make_place(area="a", activity_type=["미식"], mvp_tier="core"),
        ]
        total, by_area = rules.compute_existing_main_counts(places)
        assert total == 1
        assert by_area == {"a": 1}

    def test_existing_main_counts_includes_non_restaurant_food_place(self):
        """meal_eligible=False인 "미식" 장소(카페·디저트 등 식사로는 못
        쓰지만 활동 슬롯 경쟁에는 참여하는 장소)는 메인으로 센다."""
        places = [make_place(area="a", activity_type=["미식"], meal_eligible=False)]
        total, _ = rules.compute_existing_main_counts(places)
        assert total == 1

    def test_existing_main_counts_excludes_inactive(self):
        places = [make_place(area="a", is_active=False)]
        total, _ = rules.compute_existing_main_counts(places)
        assert total == 0


# --- engine.py: 게이트/overrides/어휘/엔드투엔드 --------------------------------


def minimal_existing_catalog(areas: list[str]) -> dict:
    places = []
    for area in areas:
        places.extend(jongno_cluster(3, area=area, lat=37.5 + hash(area) % 5 * 0.05, lng=127.0 + hash(area) % 5 * 0.05))
    # time_fit 어휘에 "morning"도 있어야 한다 - make_candidate의 기본
    # lcls_systm2="HS01"이 time_fit_rules.resolve_time_fit으로
    # ["morning", "afternoon"]을 강제하므로(§6 R6, 시설형 문화 보정),
    # 게이트 어휘 검사가 "morning"을 모르는 값으로 거부하지 않게 한다.
    places.append(make_place(id="seoul-jongno-morning-vocab", time_fit=["morning", "afternoon"]))
    return {"places": places}


class TestEngineEndToEnd:
    def _raw(self, candidates: list[dict]) -> dict:
        return {"city": "seoul", "candidates": candidates, "excluded": [], "already_in_catalog": [], "summary": {}}

    def test_run_engine_gate_passes_for_clean_input(self):
        candidates = [
            make_candidate(contentid=str(i), title=f"궁{i}", latitude=37.573 + i * 0.001, longitude=126.979)
            for i in range(5)
        ]
        catalog = minimal_existing_catalog(["jongno"])
        result = engine.run_engine("seoul", self._raw(candidates), catalog, main_target_t_override=50)
        assert result.gate_passed is True
        assert result.gate_failures == []

    def test_gate_failure_prevents_output_files(self, tmp_path):
        candidates = [make_candidate(contentid="1")]
        catalog = minimal_existing_catalog(["jongno"])
        result = engine.run_engine("seoul", self._raw(candidates), catalog, main_target_t_override=50)
        # 인위적으로 게이트를 실패시킨다(스키마에 없는 값 주입).
        result.gate_failures.append("forced_failure_for_test")
        out_dir = tmp_path / "expansion_seoul"
        report.write_outputs(result, out_dir)
        assert (out_dir / "report.md").exists()
        assert not (out_dir / "proposal.json").exists()
        assert not (out_dir / "decisions.csv").exists()

    def test_gate_pass_writes_all_three_files(self, tmp_path):
        candidates = [
            make_candidate(contentid=str(i), title=f"궁{i}", latitude=37.573 + i * 0.001, longitude=126.979)
            for i in range(5)
        ]
        catalog = minimal_existing_catalog(["jongno"])
        result = engine.run_engine("seoul", self._raw(candidates), catalog, main_target_t_override=50)
        out_dir = tmp_path / "expansion_seoul"
        report.write_outputs(result, out_dir)
        assert (out_dir / "report.md").exists()
        assert (out_dir / "proposal.json").exists()
        assert (out_dir / "decisions.csv").exists()

    def test_override_force_exclude_removes_candidate_unconditionally(self):
        candidates = [make_candidate(contentid="1", title="궁1", latitude=37.573, longitude=126.979)]
        catalog = minimal_existing_catalog(["jongno"])
        overrides = engine.Overrides(force_exclude=frozenset({"1"}))
        result = engine.run_engine("seoul", self._raw(candidates), catalog, overrides=overrides, main_target_t_override=50)
        assert len(result.override_force_excluded) == 1
        assert result.mains == []
        assert result.alternates == []

    def test_override_force_include_reported_in_overrides_applied(self):
        candidates = [make_candidate(contentid="1", title="종로 어린이공원", latitude=37.573, longitude=126.979)]
        catalog = minimal_existing_catalog(["jongno"])
        overrides = engine.Overrides(force_include=frozenset({"1"}))
        result = engine.run_engine("seoul", self._raw(candidates), catalog, overrides=overrides, main_target_t_override=50)
        assert result.overrides_applied["force_include"] == ["1"]
        assert len(result.mains) + len(result.alternates) == 1

    def test_vocabulary_violation_detected_by_gate(self):
        bad_record = {
            "contentid": "1",
            "place_data": {
                "id": "x", "name": "n", "activity_type": ["문화·역사"],
                "budget_level": ["초고가"], "suitable_for": [], "time_fit": [],
                "area": "jongno", "duration_hours": 1, "priority": 1,
                "pace": [], "mobility": [], "summary": "s",
            },
        }
        vocabulary = {"budget_level": {"low", "medium", "high"}, "activity_type": {"문화·역사"}}
        failures = engine.gate_vocabulary([bad_record], vocabulary)
        assert any("budget_level:초고가" in f for f in failures)

    def test_determinism_full_pipeline(self):
        candidates = [
            make_candidate(contentid=str(i), title=f"궁{i}", latitude=37.573 + i * 0.001, longitude=126.979)
            for i in range(8)
        ]
        catalog = minimal_existing_catalog(["jongno"])
        result1 = engine.run_engine("seoul", self._raw(candidates), catalog, main_target_t_override=50)
        result2 = engine.run_engine("seoul", self._raw(candidates), catalog, main_target_t_override=50)
        assert [m["contentid"] for m in result1.mains] == [m["contentid"] for m in result2.mains]
        assert [a["contentid"] for a in result1.alternates] == [a["contentid"] for a in result2.alternates]


class TestNatureClusterAdoption:
    def _proposal(self, **overrides) -> dict:
        base = {
            "cluster_id": "c1",
            "candidate_count": 2,
            "classifications": ["VE03"],
            "administrative_area_names": ["강서구"],
            "centroid_latitude": 37.5,
            "centroid_longitude": 126.8,
            "titles": ["A", "B"],
            "top_score_count": 0,
            "item_summaries": [
                {"contentid": "1", "title": "A", "lcls_systm2": "VE03", "score": 8, "administrative_area_name": "강서구"},
                {"contentid": "2", "title": "B", "lcls_systm2": "VE03", "score": 8, "administrative_area_name": "강서구"},
            ],
        }
        base.update(overrides)
        return base

    def test_count_alone_is_not_enough_even_when_strong(self):
        # 2026.12.06: 후보 수만 많아도(예전 "단독 채택" 기준이었던 8 이상)
        # 자연 대표지·상위 점수 조건이 전혀 없으면 더 이상 채택되지 않는다
        # - 세 조건의 OR가 아니라 "후보 수"는 항상 있어야 하는 필수(AND)
        # 조건으로 바꾸고, 나머지 둘 중 하나를 추가로 요구한다.
        proposal = self._proposal(candidate_count=8, classifications=["VE03"], top_score_count=0)
        adopted, reasons = engine.decide_nature_cluster_adoption(proposal, min_candidates=4)
        assert adopted is False
        assert "candidate_count>=4" in reasons
        assert "candidate_count>=strong(8)" in reasons

    def test_nature_landmark_alone_without_enough_candidates_is_not_adopted(self):
        # 후보 1곳 + 자연 대표지 포함만으로는 채택되지 않는다(서울 재실행에서
        # 은평구 1곳짜리 묶음까지 채택됐던 문제).
        proposal = self._proposal(
            candidate_count=1, classifications=["NA01"], top_score_count=1,
            item_summaries=[{"contentid": "1", "title": "A", "lcls_systm2": "NA01", "score": 8, "administrative_area_name": "강서구"}],
        )
        adopted, reasons = engine.decide_nature_cluster_adoption(proposal, min_candidates=4)
        assert adopted is False
        assert "nature_landmark_present" in reasons
        assert "candidate_count>=4" not in reasons

    def test_boundary_count_4_with_nature_landmark_is_adopted(self):
        proposal = self._proposal(candidate_count=4, classifications=["NA01", "VE03"])
        adopted, reasons = engine.decide_nature_cluster_adoption(proposal, min_candidates=4)
        assert adopted is True
        assert "candidate_count>=4" in reasons
        assert "nature_landmark_present" in reasons

    def test_boundary_count_3_is_not_adopted_even_with_nature_landmark(self):
        proposal = self._proposal(candidate_count=3, classifications=["NA01"])
        adopted, reasons = engine.decide_nature_cluster_adoption(proposal, min_candidates=4)
        assert adopted is False

    def test_adopted_by_top_score_count_when_candidate_count_sufficient(self):
        proposal = self._proposal(candidate_count=4, top_score_count=3)
        adopted, reasons = engine.decide_nature_cluster_adoption(proposal, min_candidates=4)
        assert adopted is True
        assert "top_score_count>=3" in reasons

    def test_ve01_ve03_alone_is_not_a_landmark(self):
        # VE01(전망대)·VE03(도심공원)만 있으면 "자연 대표지 포함" 조건은
        # 만족하지 않는다(§6 매핑표 주석 - 소규모 도심 시설로 본다).
        proposal = self._proposal(candidate_count=4, classifications=["VE01", "VE03"])
        adopted, reasons = engine.decide_nature_cluster_adoption(proposal, min_candidates=4)
        assert adopted is False
        assert "nature_landmark_present" not in reasons

    def test_not_adopted_when_no_condition_met(self):
        adopted, reasons = engine.decide_nature_cluster_adoption(self._proposal(), min_candidates=4)
        assert adopted is False
        assert reasons == []

    def test_pending_reasons_when_count_insufficient(self):
        proposal = self._proposal(candidate_count=2, classifications=["NA01"])
        pending = engine.describe_pending_adoption_reasons(proposal, min_candidates=4)
        assert "candidate_count<4" in pending

    def test_pending_reasons_when_quality_signal_missing(self):
        proposal = self._proposal(candidate_count=10, classifications=["VE03"], top_score_count=0)
        pending = engine.describe_pending_adoption_reasons(proposal, min_candidates=4)
        assert pending == ["nature_landmark_absent_and_top_score_count<3"]

    def test_pending_reasons_empty_when_adopted(self):
        proposal = self._proposal(candidate_count=4, classifications=["NA01"])
        pending = engine.describe_pending_adoption_reasons(proposal, min_candidates=4)
        assert pending == []

    def test_area_slug_generated_and_unique_on_collision(self):
        proposal = self._proposal(candidate_count=4, classifications=["NA01"])
        centers = [rules.AreaCenter(area="gangseo", latitude=37.5, longitude=126.8)]
        new_areas = engine.compute_new_area_adoptions([proposal], centers, min_candidates=4, main_has_slack=False)
        assert len(new_areas) == 1
        # "강서구" -> "gangseo"인데 이미 기존 구역 이름이라 접미 번호가 붙는다.
        assert new_areas[0]["area_slug"] == "gangseo2"
        assert new_areas[0]["recommended_tier"] == "alternate"
        assert new_areas[0]["candidate_count"] == 4

    def test_recommended_tier_reflects_main_slack(self):
        proposal = self._proposal(candidate_count=4, classifications=["NA01"])
        new_areas = engine.compute_new_area_adoptions([proposal], centers=[], min_candidates=4, main_has_slack=True)
        assert new_areas[0]["recommended_tier"] == "main_if_slack"

    def test_non_adopted_cluster_produces_no_new_area(self):
        new_areas = engine.compute_new_area_adoptions([self._proposal()], centers=[], min_candidates=4, main_has_slack=False)
        assert new_areas == []


# --- 도시 설정 분리 -------------------------------------------------------------


class TestCityConfigSeparation:
    def test_seoul_and_busan_have_different_bounds(self):
        seoul = city_config.get_city_config("seoul")
        busan = city_config.get_city_config("busan")
        assert seoul.bounds != busan.bounds
        assert seoul.ldong_regn_cd != busan.ldong_regn_cd

    def test_unknown_city_raises(self):
        with pytest.raises(ValueError):
            city_config.get_city_config("tokyo")

    def test_same_code_path_works_for_both_city_configs(self):
        def run(city_name: str, lat: float, lng: float) -> bool:
            cfg = city_config.get_city_config(city_name)
            b = cfg.bounds
            return b["lat_min"] <= lat <= b["lat_max"] and b["lng_min"] <= lng <= b["lng_max"]

        assert run("seoul", 37.57, 126.98) is True
        assert run("busan", 37.57, 126.98) is False
        assert run("busan", 35.10, 129.03) is True


# --- Gonny 경주 확장 K3 요구사항 1·2 (도시 공통 메커니즘) ----------------------


class TestApplyAlreadyInCatalogExclusion:
    def test_matching_content_id_is_excluded(self):
        candidates = [make_candidate(contentid="100"), make_candidate(contentid="200")]
        existing = [make_place(content_id="100")]
        result = rules.apply_already_in_catalog_exclusion(candidates, existing)
        assert [c["contentid"] for c in result.excluded] == ["100"]
        assert result.excluded[0]["exclusion_reason"] == "already_in_catalog"
        assert [c["contentid"] for c in result.survivors] == ["200"]

    def test_no_match_survives_unchanged(self):
        candidates = [make_candidate(contentid="300")]
        existing = [make_place(content_id="999")]
        result = rules.apply_already_in_catalog_exclusion(candidates, existing)
        assert result.excluded == []
        assert result.survivors == candidates

    def test_existing_places_without_content_id_is_a_noop(self):
        """기존 장소에 content_id가 하나도 없으면(비교 대상 자체가 없음)
        아무것도 제외하지 않는다 - K3 이전 동작과 동일."""
        candidates = [make_candidate(contentid="100")]
        existing = [make_place(content_id=None)]
        result = rules.apply_already_in_catalog_exclusion(candidates, existing)
        assert result.excluded == []
        assert result.survivors == candidates

    def test_empty_candidates_returns_empty(self):
        result = rules.apply_already_in_catalog_exclusion([], [make_place(content_id="1")])
        assert result.excluded == []
        assert result.survivors == []


class TestAlreadyInCatalogToggleInEngine:
    def _raw(self, candidates: list[dict], city: str = "seoul") -> dict:
        return {"city": city, "candidates": candidates, "excluded": [], "already_in_catalog": [], "summary": {}}

    def test_enabled_by_default_excludes_duplicate_content_id(self):
        candidates = [make_candidate(contentid="100"), make_candidate(contentid="200")]
        existing_catalog = {"places": [make_place(content_id="100")]}
        result = engine.run_engine("seoul", self._raw(candidates), existing_catalog, main_target_t_override=50)
        assert [c["contentid"] for c in result.already_in_catalog_excluded] == ["100"]
        all_contentids = {m["contentid"] for m in result.mains} | {a["contentid"] for a in result.alternates}
        assert "100" not in all_contentids

    def test_disabled_flag_restores_pre_k3_behavior(self):
        """already_in_catalog_exclusion_enabled=False면 선제외가 전혀
        돌지 않는다(부산 보정 스크립트가 쓰는 경로) - K3 이전처럼
        중복 content_id 후보가 선택 단계까지 그대로 넘어간다."""
        candidates = [make_candidate(contentid="100"), make_candidate(contentid="200")]
        existing_catalog = {"places": [make_place(content_id="100")]}
        result = engine.run_engine(
            "seoul", self._raw(candidates), existing_catalog,
            main_target_t_override=50, already_in_catalog_exclusion_enabled=False,
        )
        assert result.already_in_catalog_excluded == []

    def test_gate_exclusion_sum_accounts_for_already_in_catalog_excluded(self):
        candidates = [make_candidate(contentid="100"), make_candidate(contentid="200")]
        existing_catalog = {"places": [make_place(content_id="100")]}
        result = engine.run_engine("seoul", self._raw(candidates), existing_catalog, main_target_t_override=50)
        # 입력 2건 = 메인/대안/제외(R1·중복·overrides·already_in_catalog) 합과 같아야 한다.
        total_excluded = (
            len(result.r1_excluded)
            + len(result.duplicate_excluded)
            + len(result.override_force_excluded)
            + len(result.already_in_catalog_excluded)
        )
        assert len(result.mains) + len(result.alternates) + total_excluded == 2


class TestCoordinateOverrides:
    def _raw(self, candidates: list[dict], city: str = "seoul") -> dict:
        return {"city": city, "candidates": candidates, "excluded": [], "already_in_catalog": [], "summary": {}}

    def test_fills_missing_coordinates_and_avoids_coord_missing_exclusion(self):
        candidates = [make_candidate(contentid="500", latitude=None, longitude=None)]
        overrides = engine.Overrides(coordinate_overrides={"500": (37.1, 127.1)})
        result = engine.run_engine(
            "seoul", self._raw(candidates), {"places": []}, overrides=overrides, main_target_t_override=50,
        )
        assert result.overrides_applied["coordinate_overrides"] == ["500"]
        reasons = {c["contentid"]: c["exclusion_reason"] for c in result.r1_excluded}
        assert "500" not in reasons or reasons["500"] != "coord_missing"

    def test_does_not_overwrite_existing_coordinates(self):
        candidates = [make_candidate(contentid="600", latitude=37.573, longitude=126.979)]
        overrides = engine.Overrides(coordinate_overrides={"600": (0.0, 0.0)})
        result = engine.run_engine(
            "seoul", self._raw(candidates), {"places": []}, overrides=overrides, main_target_t_override=50,
        )
        assert result.overrides_applied["coordinate_overrides"] == []
        all_records = result.mains + result.alternates + result.r1_excluded + result.duplicate_excluded
        matching = [c for c in all_records if c["contentid"] == "600"]
        assert matching and matching[0]["latitude"] == 37.573 and matching[0]["longitude"] == 126.979

    def test_absent_override_has_no_effect(self):
        candidates = [make_candidate(contentid="700")]
        result = engine.run_engine("seoul", self._raw(candidates), {"places": []}, main_target_t_override=50)
        assert result.overrides_applied["coordinate_overrides"] == []

    def test_from_dict_parses_coordinate_overrides(self):
        overrides = engine.Overrides.from_dict({"coordinate_overrides": {"123": [35.5, 129.1]}})
        assert overrides.coordinate_overrides == {"123": (35.5, 129.1)}
