"""제주 장소 확장 엔진 보강(J2) 테스트 - EX05 매핑 변경, 어휘 합집합
안전장치, 제주 전용 CityConfig 옵션(섬 제외·해상교통 이름 패턴·
alternate_only 패턴+상한·테마별 메인 상한·시장 중복·신규 구역 끔)과
report.py의 명소 체크리스트, contentid=None 레코드에서도 안 죽는
정렬 안전장치를 검증한다. 서울·부산은 city_config가 비어 있으면 이
전 블록의 영향을 받지 않는다(기존 테스트가 이미 증명)."""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from place_expansion import city_config, engine, mapping, report, rules
from place_expansion.city_config import CityConfig, IslandExclusion, ThemeMainCap

from test_place_expansion_rules_engine import make_candidate, make_place


def jeju_catalog(activity_types: list[str] | None = None) -> dict:
    """제주 카탈로그를 흉내낸다 - activity_type 어휘를 명시적으로 좁혀
    (기본 "휴양·힐링"만) 어휘 게이트 시나리오를 다룰 수 있게 한다."""
    activity_types = activity_types if activity_types is not None else ["휴양·힐링"]
    places = [
        make_place(id=f"jeju-area-{i}", area="area", latitude=33.5 + i * 0.001, longitude=126.5, activity_type=[at])
        for i, at in enumerate(activity_types)
    ]
    # time_fit 어휘("morning")도 있어야 게이트가 그 값을 거부하지 않는다
    # (minimal_existing_catalog와 같은 이유).
    places.append(make_place(id="jeju-morning-vocab", area="area", time_fit=["morning", "afternoon"]))
    return {"places": places}


def jeju_raw(candidates: list[dict]) -> dict:
    return {"city": "jeju", "candidates": candidates, "excluded": [], "already_in_catalog": [], "summary": {}}


# --- 1(a): EX05 매핑 변경 ------------------------------------------------------


class TestEX05Mapping:
    def test_ex05_maps_to_relax_healing_not_hot_spring(self):
        rule = mapping.LCLS_SYSTM2_MAPPING["EX05"]
        assert rule.activity_type == ["휴양·힐링"]
        assert "온천" not in rule.activity_type


# --- 1(a) 안전장치: destinations/*.json 전체 어휘 합집합 ------------------------


class TestVocabularyUnionSafetyNet:
    def test_union_excludes_target_city_and_merges_others(self):
        union = engine.load_all_destination_vocabularies(exclude_city="jeju")
        # 실제 destinations/busan.json·seoul.json에는 "온천"이 있다(jeju만 없음).
        assert "온천" in union["activity_type"]

    def test_run_engine_passes_vocab_gate_for_value_missing_only_in_target_city(self):
        """가짜 제주 카탈로그엔 "휴양·힐링"이 전혀 없어도(여기선
        "문화·역사"만 둠) 실제 destinations/busan.json·seoul.json에는
        있으므로, EX05 후보(이제 "휴양·힐링"으로 매핑)가 어휘 게이트를
        합집합 안전장치로 통과해야 한다."""
        candidates = [
            make_candidate(contentid="9001", title="제주 온천랜드", latitude=33.50, longitude=126.53, lcls_systm2="EX05"),
        ]
        catalog = jeju_catalog(activity_types=["문화·역사"])
        result = engine.run_engine("jeju", jeju_raw(candidates), catalog, main_target_t_override=50)
        assert not any("휴양·힐링" in f for f in result.gate_failures)


# --- 2: 섬 좌표 원형 제외 -------------------------------------------------------


class TestIslandExclusion:
    def _cfg(self, **kwargs) -> CityConfig:
        base = {
            "city": "testisland",
            "ldong_regn_cd": "99",
            "bounds": {"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            "island_exclusions": (IslandExclusion("섬", 10.0, 10.0, 1.0),),
        }
        base.update(kwargs)
        return CityConfig(**base)

    def test_candidate_inside_circle_excluded(self):
        cfg = self._cfg()
        c = make_candidate(contentid="1", title="섬 해변", latitude=10.005, longitude=10.005)
        result = rules.apply_city_specific_exclusions([c], cfg)
        assert result.excluded[0]["exclusion_reason"] == "island_ferry:섬"
        assert result.survivors == []

    def test_candidate_outside_circle_survives(self):
        cfg = self._cfg()
        c = make_candidate(contentid="1", title="본섬 해변", latitude=20.0, longitude=20.0)
        result = rules.apply_city_specific_exclusions([c], cfg)
        assert result.excluded == []
        assert result.survivors[0]["contentid"] == "1"

    def test_exact_name_match_excluded_even_outside_circle(self):
        """TourAPI가 섬 자체 항목의 좌표를 잘못 등록해 원 밖에 있어도,
        제목이 섬 이름과 완전히 같으면 좌표와 무관하게 제외한다(비양도
        실측 사례)."""
        cfg = self._cfg()
        c = make_candidate(contentid="1", title="섬", latitude=50.0, longitude=50.0)
        result = rules.apply_city_specific_exclusions([c], cfg)
        assert result.excluded[0]["exclusion_reason"] == "island_ferry:섬"

    def test_biyangdo_real_config_radius_keeps_peak_and_excludes_mainland_harbor(self):
        """실제 제주 CityConfig의 비양도 반경(1.0km)이 섬 봉우리(비양봉,
        중심에서 0.512km)는 잡고 본섬 포구(협재포구, 1.469km)는 비껴가는지
        실측 좌표로 재확인한다."""
        jeju_cfg = city_config.get_city_config("jeju")
        biyangbong = make_candidate(contentid="1895633", title="비양봉", latitude=33.408546, longitude=126.227103)
        hyeopjae_port = make_candidate(contentid="2792603", title="협재포구", latitude=33.3989, longitude=126.2426)
        result = rules.apply_city_specific_exclusions([biyangbong, hyeopjae_port], jeju_cfg)
        excluded_ids = {r["contentid"] for r in result.excluded}
        survivor_ids = {r["contentid"] for r in result.survivors}
        assert "1895633" in excluded_ids
        assert "2792603" in survivor_ids


# --- 2: 이름 패턴 제외(sea_tour_transport) --------------------------------------


class TestSeaTourTransportNamePattern:
    def test_matching_name_excluded_regardless_of_coordinates(self):
        cfg = CityConfig(
            city="testsea", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            sea_tour_transport_name_patterns=("잠수함", "여객선"),
        )
        c = make_candidate(contentid="1", title="우도잠수함", latitude=50.0, longitude=50.0)
        result = rules.apply_city_specific_exclusions([c], cfg)
        assert result.excluded[0]["exclusion_reason"] == "sea_tour_transport:잠수함"

    def test_non_matching_name_survives(self):
        cfg = CityConfig(
            city="testsea", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            sea_tour_transport_name_patterns=("잠수함",),
        )
        c = make_candidate(contentid="1", title="평범한 해변")
        result = rules.apply_city_specific_exclusions([c], cfg)
        assert result.survivors[0]["contentid"] == "1"


# --- 2: alternate_only_name_patterns + 그룹 상한 --------------------------------


class TestAlternateOnlyPatternCap:
    def _survivors(self, n: int, pattern: str) -> list[dict]:
        return [
            make_candidate(
                contentid=f"trail-{i}", title=f"[제주올레 {i}코스] 올레", latitude=33.5, longitude=126.5,
                lcls_systm2="NA01",
            )
            for i in range(n)
        ]

    def test_pattern_match_tagged_alternate_only(self):
        cfg = CityConfig(
            city="testtrail", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            alternate_only_name_patterns=("올레",),
        )
        survivors = self._survivors(1, "올레")
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        assert outcome.mains == []
        assert outcome.alternates[0]["tier_reason"] == "city_alternate_only_pattern:올레"

    def test_group_total_capped_overflow_fully_rejected(self):
        """올레 패턴에 걸린 후보가 상한(2)을 넘으면 초과분은 대안도 못
        되고 완전히 제외된다(사유 theme_cap_exceeded:<테마>)."""
        cfg = CityConfig(
            city="testtrail", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            alternate_only_name_patterns=("올레",),
            alternate_only_pattern_cap=2,
            alternate_only_pattern_cap_theme="trail",
        )
        survivors = self._survivors(5, "올레")
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        olle_alternates = [a for a in outcome.alternates if a["contentid"].startswith("trail-")]
        olle_rejected = [r for r in outcome.rejected if r["contentid"].startswith("trail-")]
        assert len(olle_alternates) == 2
        assert len(olle_rejected) == 3
        assert all(r["exclusion_reason"] == "theme_cap_exceeded:trail" for r in olle_rejected)


# --- 2: theme_main_caps(메인 상한) ---------------------------------------------


class TestThemeMainCap:
    def test_main_cap_demotes_overflow_to_alternate(self):
        cfg = CityConfig(
            city="testmarket", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            theme_main_caps=(ThemeMainCap("market", 2, keywords=("시장",)),),
        )
        codes = ["HS01", "VE04", "LS01"]
        survivors = [
            make_candidate(
                contentid=f"m{i}", title=f"{i}번시장", latitude=33.5, longitude=126.5, lcls_systm2=codes[i],
            )
            for i in range(3)
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100, city_config=cfg,
        )
        assert len(outcome.mains) == 2
        demoted = [a for a in outcome.alternates if a["contentid"] == "m2"]
        assert demoted and demoted[0]["tier_reason"] == "theme_cap_exceeded:market"

    def test_city_config_none_means_no_cap_applied(self):
        """city_config를 안 주면(기존 서울·부산 호출부) theme_main_caps가
        전혀 없어 몇 개든 전부 메인이 될 수 있다."""
        codes = ["HS01", "VE04", "LS01"]
        survivors = [
            make_candidate(contentid=f"m{i}", title=f"{i}번시장", latitude=33.5, longitude=126.5, lcls_systm2=codes[i])
            for i in range(3)
        ]
        centers = [rules.AreaCenter(area="area", latitude=33.5, longitude=126.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=50.0, t=100,
        )
        assert len(outcome.mains) == 3


# --- 2: market_duplicate --------------------------------------------------------


class TestMarketDuplicateExclusion:
    def _cfg(self) -> CityConfig:
        return CityConfig(
            city="testmarketdup", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            market_duplicate_keywords=("시장",), market_duplicate_distance_km=0.5,
        )

    def test_close_duplicate_excluded(self):
        cfg = self._cfg()
        existing = [make_place(id="existing-market", name="동문시장", latitude=33.50, longitude=126.52)]
        candidate = make_candidate(contentid="1", title="동문재래시장", latitude=33.501, longitude=126.521)
        result = rules.apply_market_duplicate_exclusion([candidate], existing, cfg)
        assert result.excluded[0]["exclusion_reason"] == "candidate_duplicate_market:동문시장"

    def test_far_candidate_survives(self):
        cfg = self._cfg()
        existing = [make_place(id="existing-market", name="동문시장", latitude=33.50, longitude=126.52)]
        candidate = make_candidate(contentid="1", title="서문시장", latitude=34.0, longitude=127.0)
        result = rules.apply_market_duplicate_exclusion([candidate], existing, cfg)
        assert result.survivors[0]["contentid"] == "1"

    def test_no_keywords_configured_excludes_nothing(self):
        cfg = CityConfig(city="testnodup", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1})
        candidate = make_candidate(contentid="1", title="동문재래시장")
        result = rules.apply_market_duplicate_exclusion([candidate], [], cfg)
        assert result.survivors[0]["contentid"] == "1"


# --- 2: enable_new_area_proposals=False -----------------------------------------


class TestDisableNewAreaProposals:
    def test_rules_skip_nature_cluster_computation(self):
        """enable_new_area_proposals=False면 거리 초과 자연 후보가 여러
        곳 모여도 "new_area_cluster_candidate"가 아니라 항상
        "distance_exceeded"로만 분류된다."""
        cfg = CityConfig(
            city="testnoarea", ldong_regn_cd="99", bounds={"lat_min": 0, "lat_max": 1, "lng_min": 0, "lng_max": 1},
            enable_new_area_proposals=False,
        )
        survivors = [
            make_candidate(contentid=f"n{i}", title=f"자연{i}", latitude=40.0 + i * 0.001, longitude=127.0, lcls_systm2="NA01")
            for i in range(6)
        ]
        centers = [rules.AreaCenter(area="area", latitude=0.5, longitude=0.5)]
        outcome = rules.select_mains_and_alternates(
            survivors, existing_places=[], centers=centers, distance_threshold_km=1.0, t=100, city_config=cfg,
        )
        reasons = {a["tier_reason"] for a in outcome.alternates if a["contentid"].startswith("n")}
        assert reasons == {"distance_exceeded"}

    def test_engine_suppresses_new_area_proposals_end_to_end(self):
        candidates = [
            make_candidate(contentid=f"n{i}", title=f"자연명소{i}", latitude=33.50 + i * 0.0005, longitude=126.60, lcls_systm2="NA01")
            for i in range(6)
        ]
        catalog = jeju_catalog()
        result = engine.run_engine("jeju", jeju_raw(candidates), catalog, main_target_t_override=50)
        assert result.new_area_proposals == []
        assert result.new_areas == []
        assert result.nature_cluster_proposals == []


# --- 1(e): contentid=None 레코드에서도 정렬이 안 죽는다 --------------------------


class TestNoneContentIdSortSafety:
    def test_contentid_sort_key_handles_none(self):
        items = [{"contentid": None}, {"contentid": "2"}, {"contentid": "1"}]
        ordered = sorted(items, key=rules.contentid_sort_key)
        assert [i["contentid"] for i in ordered] == ["1", "2", None]

    def test_score_sort_key_handles_none_contentid(self):
        items = [{"score": 5, "contentid": None}, {"score": 5, "contentid": "1"}, {"score": 9, "contentid": "9"}]
        ordered = sorted(items, key=rules.score_sort_key)
        assert [i["contentid"] for i in ordered] == ["9", "1", None]

    def test_decision_rows_does_not_crash_with_none_contentid_force_excluded(self):
        """force_exclude 레코드에 contentid가 없어도(§ 버그 e) decision_
        rows()/write_decision_csv가 TypeError 없이 끝난다."""
        candidates = [
            make_candidate(contentid=str(i), title=f"궁{i}", latitude=37.573 + i * 0.001, longitude=126.979)
            for i in range(3)
        ]
        catalog = {"places": [make_place(id="seoul-x", area="jongno", time_fit=["morning", "afternoon"])]}
        raw = {
            "city": "seoul",
            "candidates": candidates,
            "excluded": [],
            "already_in_catalog": [],
            "summary": {},
        }
        overrides = engine.Overrides(force_exclude=frozenset({"0"}))
        result = engine.run_engine("seoul", raw, catalog, overrides=overrides, main_target_t_override=50)
        # force_exclude 레코드 자체의 contentid를 None으로 비틀어 버그를 재현한다.
        result.override_force_excluded[0]["contentid"] = None
        rows = report.decision_rows(result)  # 예전엔 여기서 TypeError.
        assert any(r["contentid"] is None for r in rows)


# --- 3: report.py 명소 체크리스트 -----------------------------------------------


class TestLandmarkChecklistReport:
    def _result_with_titles(self, titles: list[str]):
        candidates = [
            make_candidate(contentid=str(i), title=title, latitude=33.5 + i * 0.001, longitude=126.5)
            for i, title in enumerate(titles)
        ]
        catalog = jeju_catalog()
        return engine.run_engine("jeju", jeju_raw(candidates), catalog, main_target_t_override=50)

    def test_found_landmark_reports_tier_and_score(self):
        result = self._result_with_titles(["대포주상절리"])
        rows = report.build_landmark_checklist_rows(result, ("대포주상절리",))
        assert rows[0]["matched_title"] == "대포주상절리"
        assert rows[0]["final_tier"] in {"main", "alternate", "excluded"}

    def test_missing_landmark_reports_none(self):
        result = self._result_with_titles(["관련없는장소"])
        rows = report.build_landmark_checklist_rows(result, ("존재하지않는명소",))
        assert rows[0]["matched_title"] is None

    def test_markdown_report_includes_checklist_table_for_jeju(self):
        result = self._result_with_titles(["대포주상절리"])
        md = report.build_markdown_report(result)
        assert "명소 체크리스트" in md
        assert "대포주상절리" in md

    def test_markdown_report_has_no_checklist_section_for_busan(self):
        candidates = [make_candidate(contentid="1", title="궁1", latitude=37.573, longitude=126.979)]
        catalog = {"places": [make_place(id="busan-x", area="nampo", time_fit=["morning", "afternoon"])]}
        raw = {"city": "busan", "candidates": candidates, "excluded": [], "already_in_catalog": [], "summary": {}}
        result = engine.run_engine("busan", raw, catalog, main_target_t_override=50)
        md = report.build_markdown_report(result)
        assert "명소 체크리스트" not in md


# --- 서울·부산 city_config 기본값 불변 확인 --------------------------------------


class TestSeoulBusanUnaffectedByJejuOptions:
    def test_seoul_and_busan_have_default_j2_options(self):
        for name in ("seoul", "busan"):
            cfg = city_config.get_city_config(name)
            assert cfg.enable_new_area_proposals is True
            assert cfg.island_exclusions == ()
            assert cfg.sea_tour_transport_name_patterns == ()
            assert cfg.alternate_only_name_patterns == ()
            assert cfg.alternate_only_pattern_cap is None
            assert cfg.theme_main_caps == ()
            assert cfg.market_duplicate_keywords == ()
            assert cfg.landmark_checklist == ()
