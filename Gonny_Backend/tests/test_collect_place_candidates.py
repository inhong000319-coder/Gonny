from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import collect_place_candidates as cpc  # noqa: E402


# --- fake TourApiClient (no network) ----------------------------------------


class FakeTourApiClient:
    """TourApiClient를 흉내 내는 가짜 - 실제 네트워크 호출을 하지 않는다.
    pages_by_type: {content_type_id: [(items, total_count, status), ...]}
      -> fetch_area_based_list2가 호출될 때마다(probe든 한 번에 받기든
      폴백 페이지든 구분 없이) 리스트에서 하나씩 순서대로 꺼낸다.
    detail_intro_by_id / detail_common_by_id: {content_id: (item, status)}
    """

    def __init__(self, pages_by_type=None, detail_intro_by_id=None, detail_common_by_id=None):
        self._pages_by_type = {k: list(v) for k, v in (pages_by_type or {}).items()}
        self._detail_intro_by_id = detail_intro_by_id or {}
        self._detail_common_by_id = detail_common_by_id or {}
        self.area_based_list_calls: list[tuple] = []
        self.detail_intro_calls: list[tuple] = []
        self.detail_common_calls: list[str] = []

    def fetch_area_based_list2(self, content_type_id, area_code, page_no, num_rows, *, ldong_regn_cd=None, ldong_signgu_cd=None):
        self.area_based_list_calls.append((content_type_id, area_code, page_no, num_rows, ldong_regn_cd, ldong_signgu_cd))
        queue = self._pages_by_type.get(content_type_id, [])
        if not queue:
            return [], 0, "ok"
        return queue.pop(0)

    def fetch_detail_intro2(self, content_id, content_type_id):
        self.detail_intro_calls.append((content_id, content_type_id))
        return self._detail_intro_by_id.get(content_id, (None, "ok"))

    def fetch_detail_common2(self, content_id):
        self.detail_common_calls.append(content_id)
        return self._detail_common_by_id.get(content_id, (None, "ok"))


def build_raw_item(**overrides) -> dict:
    item = {
        "contentid": "9000001",
        "contenttypeid": "12",
        "title": "샘플 관광지",
        "addr1": "부산광역시 해운대구 어딘가 1",
        "addr2": "",
        "mapx": "129.1600000",
        "mapy": "35.1590000",
        "cat1": "A01",
        "cat2": "A0101",
        "cat3": "A01010100",
        "firstimage": "https://example.com/image.jpg",
        "lDongSignguCd": "350",
        "lclsSystm1": "NA",
        "lclsSystm2": "NA01",
        "lclsSystm3": "NA010200",
    }
    item.update(overrides)
    return item


def type_page(items: list[dict], total_count: int | None = None) -> list[tuple]:
    """한 contentTypeId에 대해 (probe, 한 번에 받기) 두 호출을 스크립트
    한다 - 둘 다 같은 total_count를 보고하게 해 폴백이 트리거되지 않게
    한다(기본은 len(items), max_per_type_by_content_type으로 target을
    더 작게 깎는 테스트에서는 total_count를 더 크게 명시할 수 있다)."""
    resolved_total = len(items) if total_count is None else total_count
    return [(items, resolved_total, "ok"), (items, resolved_total, "ok")]


def four_empty_types(**overrides) -> dict:
    pages = {"12": [([], 0, "ok")], "14": [([], 0, "ok")], "28": [([], 0, "ok")], "38": [([], 0, "ok")]}
    pages.update(overrides)
    return pages


def no_sleep(monkeypatch) -> None:
    monkeypatch.setattr(cpc.time, "sleep", lambda seconds: None)


def disable_detail_cache_io(monkeypatch) -> None:
    """상세 캐시 파일 I/O를 완전히 꺼서(빈 캐시로 시작, 저장은 아무 것도
    안 함) 오케스트레이션 테스트가 진짜 local_only/reports/ 파일을 절대
    건드리지 않게 한다. 캐시 자체의 동작(재개 가능성)은 별도 테스트에서
    tmp_path로 검증한다."""
    monkeypatch.setattr(cpc, "load_detail_cache", lambda path=None: {})
    monkeypatch.setattr(cpc, "save_detail_cache", lambda cache, path=None: None)


# --- mask_service_key --------------------------------------------------------


def test_mask_service_key_removes_the_key_value() -> None:
    url = "https://apis.data.go.kr/B551011/KorService2/areaBasedList2?serviceKey=SECRET123%3D%3D&pageNo=1"
    masked = cpc.mask_service_key(url)
    assert "SECRET123" not in masked
    assert "serviceKey=***" in masked


def test_mask_service_key_leaves_other_params_untouched() -> None:
    url = "https://example.com/x?a=1&serviceKey=abc&b=2"
    masked = cpc.mask_service_key(url)
    assert "a=1" in masked
    assert "b=2" in masked
    assert "abc" not in masked


# --- normalize_raw_item / filter_by_coordinates (좌표 없음·범위 밖) ---------


def test_normalize_raw_item_keeps_required_fields_and_raw() -> None:
    raw = build_raw_item()
    item = cpc.normalize_raw_item(raw, "12")
    assert item["contentid"] == "9000001"
    assert item["contenttypeid"] == "12"
    assert item["title"] == "샘플 관광지"
    assert item["latitude"] == 35.159
    assert item["longitude"] == 129.16
    assert item["has_firstimage"] is True
    assert item["ldong_signgu_cd"] == "350"
    assert item["lcls_systm1"] == "NA"
    assert item["lcls_systm2"] == "NA01"
    assert item["lcls_systm3"] == "NA010200"
    assert item["flags"] == []
    assert item["raw"] == raw


def test_normalize_raw_item_missing_optional_fields_defaults_to_none_without_raising() -> None:
    raw = build_raw_item(cat1="", cat2="", cat3="", firstimage="", lDongSignguCd="")
    del raw["mapx"]
    del raw["mapy"]
    item = cpc.normalize_raw_item(raw, "12")
    assert item["latitude"] is None
    assert item["longitude"] is None
    assert item["cat1"] is None
    assert item["has_firstimage"] is False
    assert item["ldong_signgu_cd"] is None


def test_normalize_raw_item_sets_quality_flags_from_title() -> None:
    item = cpc.normalize_raw_item(build_raw_item(title="행복약국"), "12")
    assert "non_tourist_suspect" in item["flags"]


def test_normalize_raw_item_sets_quality_flags_from_lcls_systm2() -> None:
    item = cpc.normalize_raw_item(build_raw_item(contenttypeid="38", lclsSystm2="SH04", title="어떤 브랜드 매장"), "38")
    assert item["flags"] == ["brand_store"]


def test_filter_by_coordinates_excludes_missing_coordinates() -> None:
    item = cpc.normalize_raw_item(build_raw_item(mapx="", mapy=""), "12")
    kept, excluded = cpc.filter_by_coordinates([item])
    assert kept == []
    assert excluded[0]["exclude_reason"] == "좌표 없음"


def test_filter_by_coordinates_excludes_out_of_busan_bounds() -> None:
    # 서울 좌표 (부산 범위 밖)
    item = cpc.normalize_raw_item(build_raw_item(mapx="126.9780", mapy="37.5665"), "12")
    kept, excluded = cpc.filter_by_coordinates([item])
    assert kept == []
    assert excluded[0]["exclude_reason"] == "부산 대략 범위 밖"


def test_filter_by_coordinates_keeps_a_valid_busan_item() -> None:
    item = cpc.normalize_raw_item(build_raw_item(), "12")
    kept, excluded = cpc.filter_by_coordinates([item])
    assert len(kept) == 1
    assert excluded == []


# --- compute_quality_flags (제목 패턴) ---------------------------------------


def test_compute_quality_flags_detects_non_tourist_suspect() -> None:
    assert "non_tourist_suspect" in cpc.compute_quality_flags("동래부동산")


def test_compute_quality_flags_detects_lodging_like() -> None:
    assert "lodging_like" in cpc.compute_quality_flags("해운대 오토캠핑장")


def test_compute_quality_flags_detects_food_street_like() -> None:
    assert "food_street_like" in cpc.compute_quality_flags("국제시장 먹자골목")


def test_compute_quality_flags_detects_sports_facility_like() -> None:
    assert "sports_facility_like" in cpc.compute_quality_flags("동래 컨트리클럽")


def test_compute_quality_flags_empty_for_a_plain_tourist_spot() -> None:
    assert cpc.compute_quality_flags("용두산공원") == []


def test_compute_quality_flags_can_return_multiple_flags() -> None:
    flags = cpc.compute_quality_flags("약국 옆 포장마차")
    assert "non_tourist_suspect" in flags
    assert "food_street_like" in flags


# --- compute_lcls_systm2_flags / compute_quality_flags (새 분류 코드) -------


def test_compute_lcls_systm2_flags_detects_brand_store() -> None:
    assert cpc.compute_lcls_systm2_flags("38", "SH04") == ["brand_store"]


def test_compute_lcls_systm2_flags_detects_campground() -> None:
    assert cpc.compute_lcls_systm2_flags("28", "AC05") == ["campground"]


def test_compute_lcls_systm2_flags_detects_public_facility_for_leports_and_culture() -> None:
    assert cpc.compute_lcls_systm2_flags("28", "VE10") == ["public_facility"]
    assert cpc.compute_lcls_systm2_flags("14", "VE09") == ["public_facility"]


def test_compute_lcls_systm2_flags_does_not_cross_apply_to_wrong_content_type() -> None:
    # SH04은 쇼핑(38) 전용 규칙 - 다른 타입에 같은 코드가 와도 매치하지 않는다.
    assert cpc.compute_lcls_systm2_flags("12", "SH04") == []


def test_compute_lcls_systm2_flags_missing_args_returns_empty_without_raising() -> None:
    assert cpc.compute_lcls_systm2_flags(None, "SH04") == []
    assert cpc.compute_lcls_systm2_flags("38", None) == []


def test_compute_quality_flags_combines_title_and_lcls_systm2_without_duplicates() -> None:
    flags = cpc.compute_quality_flags("동래 컨트리클럽", "28", "AC05")
    assert "sports_facility_like" in flags
    assert "campground" in flags
    assert len(flags) == len(set(flags))


# --- suggest_area (lDongSignguCd 우선, 주소 폴백, area_mapping) -------------


def test_suggest_area_uses_sigungu_code_when_it_maps_to_a_known_area() -> None:
    area, note, sigungu_name, area_mapping = cpc.suggest_area("500", "부산광역시 수영구 광안동 1")
    assert area == "gwangalli"
    assert note is None
    assert sigungu_name == "수영구"
    assert area_mapping == "sigungu"


def test_suggest_area_does_not_disambiguate_centum_vs_haeundae_by_sigungu_code() -> None:
    # 센텀시티도 행정구역상 해운대구(350)라서, 시군구 코드만으로는 "haeundae"로
    # 묶인다 - 더 세밀한 구분은 하지 않는다(요구사항 6).
    area, note, sigungu_name, area_mapping = cpc.suggest_area("350", "부산광역시 해운대구 우동 센텀로 1")
    assert area == "haeundae"
    assert sigungu_name == "해운대구"
    assert area_mapping == "sigungu"


def test_suggest_area_flags_sigungu_code_not_in_the_six_areas_for_review() -> None:
    area, note, sigungu_name, area_mapping = cpc.suggest_area("710", "부산광역시 기장군 기장읍 123")
    assert area is None
    assert note == cpc.AREA_NEEDS_REVIEW_NOTE
    assert sigungu_name == "기장군"
    assert area_mapping is None


def test_suggest_area_falls_back_to_address_keywords_when_sigungu_code_missing() -> None:
    area, note, sigungu_name, area_mapping = cpc.suggest_area(None, "부산광역시 모름구 센텀로 1")
    assert area == "centum"
    assert note is None
    assert sigungu_name is None
    assert area_mapping == "address_keyword"


def test_suggest_area_fallback_with_no_keyword_match_has_no_area_mapping() -> None:
    area, note, sigungu_name, area_mapping = cpc.suggest_area(None, "부산광역시 어딘지 모를 동네")
    assert area is None
    assert note == cpc.AREA_NEEDS_REVIEW_NOTE
    assert area_mapping is None


# 요구사항 3이 새로 보강한 시군구 매핑 5개
def test_suggest_area_new_sigungu_mappings() -> None:
    assert cpc.suggest_area("170", "부산 동구")[0] == "nampo"
    assert cpc.suggest_area("200", "부산 영도구")[0] == "nampo"
    assert cpc.suggest_area("290", "부산 남구")[0] == "gwangalli"
    assert cpc.suggest_area("380", "부산 사하구")[0] == "songdo"
    assert cpc.suggest_area("410", "부산 금정구")[0] == "dongnae"


def test_suggest_area_by_address_matches_a_known_keyword() -> None:
    area, note = cpc.suggest_area_by_address("부산광역시 해운대구 우동 123")
    assert area == "haeundae"
    assert note is None


def test_suggest_area_by_address_flags_unmatched_address_for_review() -> None:
    area, note = cpc.suggest_area_by_address("부산광역시 기장군 기장읍 123")
    assert area is None
    assert note == cpc.AREA_NEEDS_REVIEW_NOTE


# --- find_catalog_duplicate / partition_duplicates (중복 판정) -------------


EXISTING_PLACES = [
    {
        "id": "haeundae-beach",
        "name": "해운대 해수욕장",
        "content_id": "126081",
        "latitude": 35.1590840227225,
        "longitude": 129.160278564827,
    },
]


def test_find_catalog_duplicate_matches_same_content_id() -> None:
    item = cpc.normalize_raw_item(build_raw_item(contentid="126081", title="완전히 다른 이름"), "12")
    duplicate = cpc.find_catalog_duplicate(item, EXISTING_PLACES)
    assert duplicate is not None
    assert duplicate["matched_id"] == "haeundae-beach"
    assert duplicate["reason"] == "같은 content_id"


def test_find_catalog_duplicate_matches_by_name_and_nearby_coordinates() -> None:
    item = cpc.normalize_raw_item(
        build_raw_item(contentid="9999999", title="해운대해수욕장", mapx="129.1603", mapy="35.1592"),
        "12",
    )
    duplicate = cpc.find_catalog_duplicate(item, EXISTING_PLACES)
    assert duplicate is not None
    assert duplicate["matched_id"] == "haeundae-beach"
    assert "이름 일치" in duplicate["reason"]


def test_find_catalog_duplicate_does_not_match_same_name_far_away() -> None:
    item = cpc.normalize_raw_item(
        build_raw_item(contentid="9999999", title="해운대 해수욕장", mapx="129.20", mapy="35.20"),
        "12",
    )
    duplicate = cpc.find_catalog_duplicate(item, EXISTING_PLACES)
    assert duplicate is None


def test_find_catalog_duplicate_returns_none_for_a_genuinely_new_place() -> None:
    item = cpc.normalize_raw_item(build_raw_item(contentid="8888888", title="전혀 새로운 장소"), "12")
    assert cpc.find_catalog_duplicate(item, EXISTING_PLACES) is None


def test_partition_duplicates_splits_candidates_correctly() -> None:
    dup_item = cpc.normalize_raw_item(build_raw_item(contentid="126081", title="해운대 해수욕장"), "12")
    new_item = cpc.normalize_raw_item(build_raw_item(contentid="8888888", title="전혀 새로운 장소"), "12")
    new_candidates, already_in_catalog = cpc.partition_duplicates([dup_item, new_item], EXISTING_PLACES)
    assert [c["contentid"] for c in new_candidates] == ["8888888"]
    assert [c["contentid"] for c in already_in_catalog] == ["126081"]
    assert already_in_catalog[0]["already_in_catalog"]["reason"] == "같은 content_id"


# --- extract_known_hours_fields (필드 누락 방어) -----------------------------


def test_extract_known_hours_fields_reads_the_mapped_field_for_content_type() -> None:
    detail_intro = {"usetime": "09:00~18:00", "restdate": "매주 월요일"}
    open_hours, closed_days = cpc.extract_known_hours_fields(detail_intro, "12")
    assert open_hours == "09:00~18:00"
    assert closed_days == "매주 월요일"


def test_extract_known_hours_fields_missing_field_is_none_not_a_crash() -> None:
    detail_intro = {"some_other_field": "x"}
    open_hours, closed_days = cpc.extract_known_hours_fields(detail_intro, "12")
    assert open_hours is None
    assert closed_days is None


def test_extract_known_hours_fields_unmapped_content_type_is_none() -> None:
    open_hours, closed_days = cpc.extract_known_hours_fields({"usetime": "x"}, "99")
    assert (open_hours, closed_days) == (None, None)


def test_extract_known_hours_fields_none_detail_intro_is_none() -> None:
    assert cpc.extract_known_hours_fields(None, "12") == (None, None)


# --- load_detail_cache / save_detail_cache (파일 I/O) -----------------------


def test_detail_cache_round_trips_through_a_file(tmp_path) -> None:
    cache_path = tmp_path / "cache.json"
    cache = {"123": {"detail_intro": {"usetime": "09:00~18:00"}, "detail_common": None, "open_hours": "09:00~18:00", "closed_days": None}}
    cpc.save_detail_cache(cache, cache_path)
    loaded = cpc.load_detail_cache(cache_path)
    assert loaded == cache


def test_load_detail_cache_missing_file_returns_empty_dict(tmp_path) -> None:
    assert cpc.load_detail_cache(tmp_path / "does_not_exist.json") == {}


def test_load_detail_cache_corrupt_file_returns_empty_dict(tmp_path) -> None:
    cache_path = tmp_path / "corrupt.json"
    cache_path.write_text("{not valid json", encoding="utf-8")
    assert cpc.load_detail_cache(cache_path) == {}


# --- enrich_candidate (상세 보강, 방어적 읽기, 캐시) --------------------------


def test_enrich_candidate_attaches_raw_detail_dicts_verbatim(monkeypatch) -> None:
    no_sleep(monkeypatch)
    item = cpc.normalize_raw_item(build_raw_item(contentid="9000001"), "12")
    client = FakeTourApiClient(
        detail_intro_by_id={"9000001": ({"usetime": "09:00~18:00", "parking": "가능"}, "ok")},
        detail_common_by_id={"9000001": ({"homepage": "<a>site</a>", "overview": "설명"}, "ok")},
    )
    enriched = cpc.enrich_candidate(client, item, [0], {})
    assert enriched["detail_intro"] == {"usetime": "09:00~18:00", "parking": "가능"}
    assert enriched["detail_common"] == {"homepage": "<a>site</a>", "overview": "설명"}
    assert enriched["open_hours"] == "09:00~18:00"


def test_enrich_candidate_without_content_id_skips_calls_and_stays_none() -> None:
    item = cpc.normalize_raw_item(build_raw_item(contentid=""), "12")
    client = FakeTourApiClient()
    enriched = cpc.enrich_candidate(client, item, [0], {})
    assert enriched["detail_intro"] is None
    assert enriched["detail_common"] is None


def test_enrich_candidate_raises_quota_exceeded_and_stops_calling(monkeypatch) -> None:
    no_sleep(monkeypatch)
    item = cpc.normalize_raw_item(build_raw_item(contentid="9000001"), "12")

    class QuotaClient(FakeTourApiClient):
        def fetch_detail_intro2(self, content_id, content_type_id):
            return None, "quota_exceeded"

    call_counter = [0]
    try:
        cpc.enrich_candidate(QuotaClient(), item, call_counter, {})
        assert False, "QuotaExceeded가 올라와야 한다"
    except cpc.QuotaExceeded as exc:
        assert exc.api_call_count == call_counter[0]


def test_enrich_candidate_populates_the_cache_after_a_fresh_fetch() -> None:
    item = cpc.normalize_raw_item(build_raw_item(contentid="9000001"), "12")
    client = FakeTourApiClient(detail_intro_by_id={"9000001": ({"usetime": "09:00~18:00"}, "ok")})
    cache: dict = {}
    cpc.enrich_candidate(client, item, [0], cache)
    assert "9000001" in cache
    assert cache["9000001"]["open_hours"] == "09:00~18:00"


def test_enrich_candidate_uses_cache_and_never_calls_the_client_again() -> None:
    item = cpc.normalize_raw_item(build_raw_item(contentid="9000001"), "12")
    cache = {
        "9000001": {
            "detail_intro": {"usetime": "캐시된 시간"},
            "detail_common": None,
            "open_hours": "캐시된 시간",
            "closed_days": None,
        }
    }

    class PoisonClient(FakeTourApiClient):
        def fetch_detail_intro2(self, content_id, content_type_id):
            raise AssertionError("캐시 적중이면 호출되면 안 된다")

        def fetch_detail_common2(self, content_id):
            raise AssertionError("캐시 적중이면 호출되면 안 된다")

    enriched = cpc.enrich_candidate(PoisonClient(), item, [0], cache)
    assert enriched["open_hours"] == "캐시된 시간"


# --- resolve_target_count / dedupe_by_contentid (순수 함수) ------------------


def test_resolve_target_count_uses_total_count_for_non_shopping_types() -> None:
    assert cpc.resolve_target_count("12", 348, None) == 348
    assert cpc.resolve_target_count("14", 129, None) == 129


def test_resolve_target_count_caps_shopping_at_fixed_target() -> None:
    assert cpc.resolve_target_count("38", 987, None) == cpc.SHOPPING_FIXED_TARGET
    assert cpc.resolve_target_count("38", 10, None) == 10  # totalCount가 목표보다 적으면 그만큼만


def test_resolve_target_count_uses_fallback_when_total_count_unknown() -> None:
    assert cpc.resolve_target_count("12", None, None) == cpc.FALLBACK_TARGET_IF_PROBE_FAILS["12"]
    assert cpc.resolve_target_count("38", None, None) == cpc.SHOPPING_FIXED_TARGET


def test_resolve_target_count_max_cap_overrides_when_smaller() -> None:
    assert cpc.resolve_target_count("12", 500, 50) == 50
    assert cpc.resolve_target_count("12", 10, 50) == 10  # 자연 목표가 더 작으면 그대로


def test_dedupe_by_contentid_keeps_first_occurrence_and_counts_removed() -> None:
    items = [
        build_raw_item(contentid="1", title="첫번째"),
        build_raw_item(contentid="2", title="두번째"),
        build_raw_item(contentid="1", title="첫번째(중복)"),
    ]
    deduped, removed = cpc.dedupe_by_contentid(items)
    assert [item["title"] for item in deduped] == ["첫번째", "두번째"]
    assert removed == 1


def test_dedupe_by_contentid_never_merges_items_without_a_contentid() -> None:
    items = [build_raw_item(contentid=""), build_raw_item(contentid="")]
    deduped, removed = cpc.dedupe_by_contentid(items)
    assert len(deduped) == 2
    assert removed == 0


# --- probe_total_count --------------------------------------------------------


def test_probe_total_count_raises_quota_exceeded_immediately(monkeypatch) -> None:
    no_sleep(monkeypatch)
    client = FakeTourApiClient(pages_by_type={"12": [([], None, "quota_exceeded")]})
    call_counter = [0]
    try:
        cpc.probe_total_count(client, "26", "12", call_counter)
        assert False, "QuotaExceeded가 올라와야 한다"
    except cpc.QuotaExceeded as exc:
        assert exc.api_call_count == call_counter[0] == 1


def test_probe_total_count_returns_none_after_exhausting_retries(monkeypatch) -> None:
    no_sleep(monkeypatch)
    client = FakeTourApiClient(pages_by_type={"12": [([], None, "api_error")] * cpc.MAX_RETRIES_ON_API_ERROR})
    assert cpc.probe_total_count(client, "26", "12", [0]) is None


# --- fetch_type_candidates (totalCount 확인 -> 한 번에 받기 -> 폴백 -> 중복 제거) ---


def test_fetch_type_candidates_sends_ldong_regn_cd_not_area_code(monkeypatch) -> None:
    no_sleep(monkeypatch)
    client = FakeTourApiClient(pages_by_type={"12": type_page([build_raw_item(contentid="1")])})
    cpc.fetch_type_candidates(client, "26", "12", call_counter=[0])
    content_type_id, area_code, page_no, num_rows, ldong_regn_cd, ldong_signgu_cd = client.area_based_list_calls[0]
    assert ldong_regn_cd == "26"
    assert area_code is None


def test_fetch_type_candidates_probes_then_fetches_once_when_big_call_matches_target(monkeypatch) -> None:
    no_sleep(monkeypatch)
    items = [build_raw_item(contentid=str(i)) for i in range(5)]
    client = FakeTourApiClient(pages_by_type={"12": type_page(items)})

    result_items, total_count, duplicates_removed = cpc.fetch_type_candidates(client, "26", "12", call_counter=[0])

    assert len(result_items) == 5
    assert total_count == 5
    assert duplicates_removed == 0
    assert len(client.area_based_list_calls) == 2  # probe + 한 번에 받기


def test_fetch_type_candidates_falls_back_to_pagination_when_big_call_returns_fewer_than_target(monkeypatch) -> None:
    no_sleep(monkeypatch)
    pages_by_type = {
        "12": [
            ([build_raw_item(contentid="probe")], 10, "ok"),  # probe: totalCount=10
            ([build_raw_item(contentid=str(i)) for i in range(6)], 10, "ok"),  # 한 번에 받기: 6건뿐(서버 상한)
            ([build_raw_item(contentid=str(i)) for i in range(5)], 10, "ok"),  # 폴백 page1: 5건
            ([build_raw_item(contentid=str(i)) for i in range(5, 10)], 10, "ok"),  # 폴백 page2: 나머지 5건
        ]
    }
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result_items, total_count, duplicates_removed = cpc.fetch_type_candidates(client, "26", "12", call_counter=[0])

    assert total_count == 10
    assert len(result_items) == 10
    assert duplicates_removed == 0
    assert len(client.area_based_list_calls) == 4  # probe + 한 번에 받기(부족) + 폴백 2페이지


def test_fetch_type_candidates_dedupes_overlapping_fallback_pages(monkeypatch) -> None:
    no_sleep(monkeypatch)
    # 폴백 page1이 id 1/2/3을, page2가 불안정한 arrange="P" 정렬 때문에
    # id 3/4로 다시 겹쳐서 돌아오는 상황을 재현한다.
    pages_by_type = {
        "12": [
            ([build_raw_item(contentid="probe")], 4, "ok"),
            ([build_raw_item(contentid="x")], 4, "ok"),  # 한 번에 받기: 1건뿐 -> 폴백
            ([build_raw_item(contentid="1"), build_raw_item(contentid="2"), build_raw_item(contentid="3")], 4, "ok"),
            ([build_raw_item(contentid="3"), build_raw_item(contentid="4")], 4, "ok"),
        ]
    }
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result_items, total_count, duplicates_removed = cpc.fetch_type_candidates(client, "26", "12", call_counter=[0])

    assert sorted(item["contentid"] for item in result_items) == ["1", "2", "3", "4"]
    assert duplicates_removed == 1


def test_fetch_type_candidates_shopping_target_is_capped_even_with_a_larger_total_count(monkeypatch) -> None:
    no_sleep(monkeypatch)
    items = [build_raw_item(contentid=str(i), contenttypeid="38") for i in range(cpc.SHOPPING_FIXED_TARGET)]
    pages_by_type = {
        "38": [
            ([build_raw_item(contentid="probe", contenttypeid="38")], 987, "ok"),
            (items, 987, "ok"),
        ]
    }
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result_items, total_count, duplicates_removed = cpc.fetch_type_candidates(client, "26", "38", call_counter=[0])

    assert total_count == 987
    assert len(result_items) == cpc.SHOPPING_FIXED_TARGET
    # 한 번에 받기에서 목표(60)를 정확히 채웠으니 폴백은 없다 - 호출은 probe+한 번뿐.
    assert len(client.area_based_list_calls) == 2


def test_fetch_type_candidates_respects_max_cap(monkeypatch) -> None:
    no_sleep(monkeypatch)
    probe_and_call = [([build_raw_item(contentid="1")], 348, "ok"), ([build_raw_item(contentid="1")], 348, "ok")]
    client = FakeTourApiClient(pages_by_type={"12": probe_and_call})

    result_items, total_count, _ = cpc.fetch_type_candidates(client, "26", "12", call_counter=[0], max_cap=1)

    assert total_count == 348
    assert len(result_items) == 1
    # 한 번에 받기 호출의 num_rows가 min(348,1)=1로 깎여서 전달됐는지 확인.
    assert client.area_based_list_calls[1][3] == 1


def test_fetch_type_candidates_raises_quota_exceeded_from_probe(monkeypatch) -> None:
    no_sleep(monkeypatch)
    client = FakeTourApiClient(pages_by_type={"12": [([], None, "quota_exceeded")]})
    call_counter = [0]
    try:
        cpc.fetch_type_candidates(client, "26", "12", call_counter=call_counter)
        assert False, "QuotaExceeded가 올라와야 한다"
    except cpc.QuotaExceeded as exc:
        assert exc.api_call_count == call_counter[0] == 1


def test_fetch_type_candidates_raises_quota_exceeded_from_big_call(monkeypatch) -> None:
    no_sleep(monkeypatch)
    pages_by_type = {"12": [([build_raw_item()], 5, "ok"), ([], None, "quota_exceeded")]}
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    try:
        cpc.fetch_type_candidates(client, "26", "12", call_counter=[0])
        assert False, "QuotaExceeded가 올라와야 한다"
    except cpc.QuotaExceeded:
        pass


# --- fetch_type_candidates_for_signgu_codes(전주 J1 요구사항 1) ------------


def test_fetch_type_candidates_for_signgu_codes_empty_codes_calls_once_without_signgu(monkeypatch) -> None:
    no_sleep(monkeypatch)
    items = [build_raw_item(contentid="1")]
    client = FakeTourApiClient(pages_by_type={"12": type_page(items)})

    merged, total_count, duplicates_removed, per_code = cpc.fetch_type_candidates_for_signgu_codes(
        client, "26", "12", call_counter=[0], signgu_codes=()
    )

    assert [item["contentid"] for item in merged] == ["1"]
    assert total_count == 1
    assert duplicates_removed == 0
    assert per_code == {"all": 1}
    assert all(call[5] is None for call in client.area_based_list_calls)  # ldong_signgu_cd


def test_fetch_type_candidates_for_signgu_codes_single_code_matches_plain_call(monkeypatch) -> None:
    # 경주(코드 하나) - fetch_type_candidates를 그 코드로 한 번만 호출하는
    # 것과 완전히 같아야 한다(요구사항 1 명시).
    no_sleep(monkeypatch)
    items = [build_raw_item(contentid="1")]
    client = FakeTourApiClient(pages_by_type={"12": type_page(items)})

    merged, total_count, duplicates_removed, per_code = cpc.fetch_type_candidates_for_signgu_codes(
        client, "47", "12", call_counter=[0], signgu_codes=("130",)
    )

    assert [item["contentid"] for item in merged] == ["1"]
    assert total_count == 1
    assert duplicates_removed == 0
    assert per_code == {"130": 1}
    assert all(call[5] == "130" for call in client.area_based_list_calls)


def test_fetch_type_candidates_for_signgu_codes_multiple_codes_merge_and_report_per_code(monkeypatch) -> None:
    # 전주(코드 둘, 완산구 111·덕진구 113) - 코드별로 각각 조회해 합친다.
    no_sleep(monkeypatch)
    items_111 = [build_raw_item(contentid="1")]
    items_113 = [build_raw_item(contentid="2"), build_raw_item(contentid="3")]
    pages_by_type = {"12": type_page(items_111) + type_page(items_113)}
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    merged, total_count, duplicates_removed, per_code = cpc.fetch_type_candidates_for_signgu_codes(
        client, "52", "12", call_counter=[0], signgu_codes=("111", "113")
    )

    assert sorted(item["contentid"] for item in merged) == ["1", "2", "3"]
    assert total_count == 3  # 1 + 2
    assert duplicates_removed == 0
    assert per_code == {"111": 1, "113": 2}


def test_fetch_type_candidates_for_signgu_codes_dedupes_same_contentid_across_codes(monkeypatch) -> None:
    # TourAPI가 lDongSignguCd 필터를 무시했을 가능성에 대한 안전장치 -
    # 같은 contentid가 두 코드 응답 모두에 섞여 와도 하나만 남긴다.
    no_sleep(monkeypatch)
    items_111 = [build_raw_item(contentid="1")]
    items_113 = [build_raw_item(contentid="1")]
    pages_by_type = {"12": type_page(items_111) + type_page(items_113)}
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    merged, _total, duplicates_removed, _per_code = cpc.fetch_type_candidates_for_signgu_codes(
        client, "52", "12", call_counter=[0], signgu_codes=("111", "113")
    )

    assert [item["contentid"] for item in merged] == ["1"]
    assert duplicates_removed == 1


# --- get_city_collection_config(전주 J1 요구사항 2) -------------------------


def test_get_city_collection_config_returns_hardcoded_dict_for_existing_four_cities() -> None:
    for city in ("seoul", "busan", "jeju", "gyeongju"):
        config = cpc.get_city_collection_config(city)
        assert config is cpc.CITY_COLLECTION_CONFIG[city]  # 기존 하드코딩 dict 그대로, 새로 합성하지 않는다


def test_get_city_collection_config_synthesizes_from_cityconfig_for_jeonju() -> None:
    config = cpc.get_city_collection_config("jeonju")
    city_config = cpc.CITY_CONFIGS["jeonju"]
    assert config["bounds"] == city_config.bounds
    assert "jeonju" in config["bounds_exclude_reason"]
    assert config.get("area_suggestion_keywords") is None
    assert config["out_path"] == cpc.PROJECT_ROOT / "local_only" / "reports" / "place_candidates_jeonju_raw.json"
    assert config.get("default_max_per_type") is None


def test_suggest_area_generic_always_returns_none_area_with_sigungu_name_lookup() -> None:
    suggested_area, _area_note, sigungu_name = cpc.suggest_area_generic("jeonju", "111")
    assert suggested_area is None
    assert sigungu_name == "완산구"  # CityConfig.signgu_names 조회


def test_suggest_area_generic_falls_back_to_raw_code_when_name_unknown() -> None:
    _suggested_area, _area_note, sigungu_name = cpc.suggest_area_generic("jeonju", "999")
    assert sigungu_name == "999"


def test_get_detail_cache_path_is_per_city_for_jeonju_not_shared_with_seoul() -> None:
    jeonju_path = cpc.get_detail_cache_path("jeonju")
    seoul_path = cpc.get_detail_cache_path("seoul")
    assert jeonju_path != seoul_path
    assert "jeonju" in jeonju_path.name


# --- collect_place_candidates (전체 오케스트레이션 + 요약 집계) -------------


def test_collect_place_candidates_builds_summary_and_separates_candidates(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(
        **{"12": type_page([build_raw_item(contentid="8888888", title="새로운 장소", addr1="부산광역시 해운대구")])}
    )
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: list(EXISTING_PLACES))

    result = cpc.collect_place_candidates(client, "busan")

    assert result["summary"]["new_candidates_total"] == 1
    assert result["summary"]["partial_due_to_quota"] is False
    assert result["candidates"][0]["contentid"] == "8888888"
    assert result["candidates"][0]["suggested_area"] == "haeundae"
    assert result["candidates"][0]["area_mapping"] == "sigungu"
    assert result["already_in_catalog"] == []


def test_collect_place_candidates_marks_already_in_catalog_items(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(**{"12": type_page([build_raw_item(contentid="126081", title="해운대 해수욕장")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: list(EXISTING_PLACES))

    result = cpc.collect_place_candidates(client, "busan")

    assert result["summary"]["new_candidates_total"] == 0
    assert result["summary"]["already_in_catalog_total"] == 1
    assert result["already_in_catalog"][0]["contentid"] == "126081"


def test_collect_place_candidates_reports_total_count_and_duplicates_removed_by_type(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(
        **{"12": type_page([build_raw_item(contentid="1")], total_count=348)}
    )
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])

    result = cpc.collect_place_candidates(client, "busan", max_per_type_by_content_type={"12": 1, "14": 1, "28": 1, "38": 1})

    assert result["summary"]["total_count_by_type"]["관광지"] == 348
    assert result["summary"]["duplicates_removed_by_type"]["관광지"] == 0
    assert result["summary"]["duplicates_removed_total"] == 0


def test_collect_place_candidates_reports_nonzero_duplicates_removed(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(
        **{
            "12": [
                ([build_raw_item(contentid="probe")], 1, "ok"),
                (
                    [
                        build_raw_item(contentid="1", title="같은장소"),
                        build_raw_item(contentid="1", title="같은장소(중복)"),
                    ],
                    1,
                    "ok",
                ),
            ]
        }
    )
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])

    result = cpc.collect_place_candidates(client, "busan", max_per_type_by_content_type={"12": 2, "14": 1, "28": 1, "38": 1})

    assert result["summary"]["duplicates_removed_by_type"]["관광지"] == 1
    assert result["summary"]["duplicates_removed_total"] == 1
    assert result["summary"]["new_candidates_total"] == 1


def test_collect_place_candidates_skips_stage2_detail_calls_for_flagged_candidates(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(
        **{
            "12": type_page(
                [
                    build_raw_item(contentid="1111111", title="정상 관광지"),
                    build_raw_item(contentid="2222222", title="국제시장 먹자골목"),
                ]
            )
        }
    )
    client = FakeTourApiClient(
        pages_by_type=pages_by_type,
        detail_intro_by_id={"1111111": ({"usetime": "x"}, "ok")},
    )
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])

    result = cpc.collect_place_candidates(client, "busan")

    by_id = {c["contentid"]: c for c in result["candidates"]}
    assert by_id["1111111"]["detail_intro"] == {"usetime": "x"}
    assert by_id["2222222"]["flags"] == ["food_street_like"]
    assert by_id["2222222"]["detail_intro"] is None
    assert all(call[0] != "2222222" for call in client.detail_intro_calls)
    assert "2222222" not in client.detail_common_calls


def test_collect_place_candidates_list_only_skips_all_stage2_calls(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(**{"12": type_page([build_raw_item(contentid="1111111", title="정상 관광지")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])

    result = cpc.collect_place_candidates(client, "busan", skip_detail=True)

    assert result["summary"]["stage2_api_call_count"] == 0
    assert client.detail_intro_calls == []
    assert client.detail_common_calls == []
    assert result["candidates"][0]["detail_intro"] is None


def test_collect_place_candidates_saves_partial_results_on_quota_exceeded(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = {
        "12": type_page([build_raw_item(contentid="8888888", title="첫 타입 신규 장소")]),
        "14": [([], None, "quota_exceeded")],
        # 28/38은 quota 중단으로 도달하지 않는다.
    }
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: list(EXISTING_PLACES))

    result = cpc.collect_place_candidates(client, "busan")

    assert result["summary"]["partial_due_to_quota"] is True
    assert result["summary"]["new_candidates_total"] == 1
    assert result["candidates"][0]["contentid"] == "8888888"
    assert result["candidates"][0]["detail_intro"] is None


def test_collect_place_candidates_saves_partial_results_on_quota_during_enrichment(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(
        **{
            "12": type_page(
                [
                    build_raw_item(contentid="8888888", title="첫 번째 신규 장소"),
                    build_raw_item(contentid="7777777", title="두 번째 신규 장소"),
                ]
            )
        }
    )

    class QuotaOnDetailClient(FakeTourApiClient):
        def fetch_detail_intro2(self, content_id, content_type_id):
            return None, "quota_exceeded"

    client = QuotaOnDetailClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: list(EXISTING_PLACES))

    result = cpc.collect_place_candidates(client, "busan")

    assert result["summary"]["partial_due_to_quota"] is True
    assert len(result["candidates"]) == 2
    assert all(c["detail_intro"] is None for c in result["candidates"])


def test_collect_place_candidates_resumes_from_detail_cache_on_second_run(monkeypatch, tmp_path) -> None:
    """요구사항(이전 작업) 재확인: 두 번째 실행에서 상세 호출이 0이어야 한다."""
    no_sleep(monkeypatch)
    cache_path = tmp_path / "place_detail_cache_busan.json"
    monkeypatch.setattr(cpc, "DETAIL_CACHE_PATH", cache_path)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])

    pages_by_type = four_empty_types(**{"12": type_page([build_raw_item(contentid="1111111", title="정상 관광지")])})

    first_client = FakeTourApiClient(
        pages_by_type=pages_by_type,
        detail_intro_by_id={"1111111": ({"usetime": "09:00~18:00"}, "ok")},
    )
    first_result = cpc.collect_place_candidates(first_client, "busan")
    assert first_result["candidates"][0]["open_hours"] == "09:00~18:00"
    assert len(first_client.detail_intro_calls) == 1
    assert cache_path.exists()

    class PoisonClient(FakeTourApiClient):
        def fetch_detail_intro2(self, content_id, content_type_id):
            raise AssertionError("캐시가 있으면 두 번째 실행은 상세를 다시 호출하면 안 된다")

        def fetch_detail_common2(self, content_id):
            raise AssertionError("캐시가 있으면 두 번째 실행은 상세를 다시 호출하면 안 된다")

    second_pages_by_type = four_empty_types(**{"12": type_page([build_raw_item(contentid="1111111", title="정상 관광지")])})
    second_client = PoisonClient(pages_by_type=second_pages_by_type)
    second_result = cpc.collect_place_candidates(second_client, "busan")

    assert second_result["candidates"][0]["open_hours"] == "09:00~18:00"
    assert second_result["summary"]["stage2_api_call_count"] == 0


def test_collect_place_candidates_never_touches_the_real_catalog_file(monkeypatch) -> None:
    """읽기 전용 보장: destinations/busan.json 파일 쓰기가 호출되지 않는다."""
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    import json as json_module

    busan_path = cpc.DESTINATIONS_DIR / "busan.json"
    original_mtime = busan_path.stat().st_mtime
    original_text = busan_path.read_text(encoding="utf-8")

    client = FakeTourApiClient(pages_by_type=four_empty_types())
    cpc.collect_place_candidates(client, "busan")

    assert busan_path.stat().st_mtime == original_mtime
    assert busan_path.read_text(encoding="utf-8") == original_text
    json_module.loads(original_text)  # 여전히 유효한 JSON인지도 같이 확인


# --- --help / CLI 플래그 ------------------------------------------------------


def test_help_flag_does_not_raise(capsys) -> None:
    try:
        cpc.parse_args(["--help"])
        assert False, "argparse --help는 SystemExit을 던진다"
    except SystemExit as exc:
        assert exc.code == 0
    captured = capsys.readouterr()
    assert "--list-only" in captured.out
    assert "--skip-detail" in captured.out


def test_parse_args_list_only_and_skip_detail_flags() -> None:
    args = cpc.parse_args(["--list-only"])
    assert args.list_only is True
    assert args.skip_detail is False

    args2 = cpc.parse_args(["--skip-detail"])
    assert args2.skip_detail is True


def test_parse_args_accepts_seoul_city_and_max_per_type() -> None:
    args = cpc.parse_args(["--city", "seoul", "--max-per-type", "12=600,14=400"])
    assert args.city == "seoul"
    assert args.max_per_type == "12=600,14=400"


# =============================================================================
# 서울 확장 (2026-12-04) - --city busan 동작/산출물은 위 테스트들이 전부
# 수정 없이 그대로 통과함으로써 "한 글자도 바뀌지 않음"을 보장한다.
# =============================================================================


SEOUL_EXISTING_PLACES = [
    {
        "id": "gyeongbokgung",
        "name": "경복궁",
        "content_id": None,
        "latitude": 37.579617,
        "longitude": 126.977041,
    },
]


def build_seoul_raw_item(**overrides) -> dict:
    item = {
        "contentid": "7000001",
        "contenttypeid": "12",
        "title": "성수 생활사박물관",
        "addr1": "서울특별시 성동구 성수동1가 656-660",
        "addr2": "",
        "mapx": "127.0557000",
        "mapy": "37.5447000",
        "cat1": "A02",
        "cat2": "A0206",
        "cat3": "A02060100",
        "firstimage": "https://example.com/image.jpg",
        "lDongSignguCd": "560",
        "lclsSystm1": "NA",
        "lclsSystm2": "NA01",
        "lclsSystm3": "NA010200",
    }
    item.update(overrides)
    return item


# --- parse_max_per_type_arg ---------------------------------------------------


def test_parse_max_per_type_arg_parses_pairs() -> None:
    assert cpc.parse_max_per_type_arg("12=600,14=400") == {"12": 600, "14": 400}


def test_parse_max_per_type_arg_empty_or_none_returns_empty_dict() -> None:
    assert cpc.parse_max_per_type_arg(None) == {}
    assert cpc.parse_max_per_type_arg("") == {}


# --- get_detail_cache_path (도시별 캐시 경로) ----------------------------------


def test_get_detail_cache_path_busan_reads_the_live_global(monkeypatch, tmp_path) -> None:
    custom_path = tmp_path / "custom_busan_cache.json"
    monkeypatch.setattr(cpc, "DETAIL_CACHE_PATH", custom_path)
    assert cpc.get_detail_cache_path("busan") == custom_path


def test_get_detail_cache_path_seoul_is_a_separate_path() -> None:
    assert cpc.get_detail_cache_path("seoul") == cpc.SEOUL_DETAIL_CACHE_PATH
    assert cpc.get_detail_cache_path("seoul") != cpc.DETAIL_CACHE_PATH


# --- filter_by_coordinates / is_within_city_bounds (서울 좌표 범위) -----------


def test_filter_by_coordinates_seoul_keeps_a_valid_seoul_item() -> None:
    item = cpc.normalize_raw_item(build_seoul_raw_item(), "12", "seoul")
    kept, excluded = cpc.filter_by_coordinates([item], "seoul")
    assert len(kept) == 1
    assert excluded == []


def test_filter_by_coordinates_seoul_excludes_out_of_seoul_bounds() -> None:
    # 부산 좌표 - 서울 범위 밖
    item = cpc.normalize_raw_item(build_seoul_raw_item(mapx="129.1600000", mapy="35.1590000"), "12", "seoul")
    kept, excluded = cpc.filter_by_coordinates([item], "seoul")
    assert kept == []
    assert excluded[0]["exclude_reason"] == "서울 대략 범위 밖"


def test_filter_by_coordinates_default_city_is_still_busan() -> None:
    # city 인자를 생략한 기존 호출부가 여전히 부산 범위로 판정하는지 재확인.
    seoul_coords_item = cpc.normalize_raw_item(build_seoul_raw_item(), "12")
    kept, excluded = cpc.filter_by_coordinates([seoul_coords_item])
    assert kept == []
    assert excluded[0]["exclude_reason"] == "부산 대략 범위 밖"


# --- extract_seoul_gu ----------------------------------------------------------


def test_extract_seoul_gu_extracts_the_gu_token() -> None:
    assert cpc.extract_seoul_gu("서울특별시 종로구 세종로 1-1") == "종로구"
    assert cpc.extract_seoul_gu("서울특별시 관악구 신림동 100") == "관악구"


def test_extract_seoul_gu_returns_unknown_when_no_gu_token() -> None:
    assert cpc.extract_seoul_gu("서울특별시 세종로 1-1") == "unknown"
    assert cpc.extract_seoul_gu("") == "unknown"


# --- suggest_area_seoul (주소 키워드만 사용, 시군구 코드 안 씀) --------------


def test_suggest_area_seoul_matches_a_known_keyword() -> None:
    area, note, suggested_gu = cpc.suggest_area_seoul("서울특별시 성동구 성수동1가 656-660")
    assert area == "seongsu"
    assert note is None
    assert suggested_gu == "성동구"


def test_suggest_area_seoul_unmatched_address_flags_for_review_but_still_reports_gu() -> None:
    area, note, suggested_gu = cpc.suggest_area_seoul("서울특별시 관악구 신림동 100")
    assert area is None
    assert note == cpc.AREA_NEEDS_REVIEW_NOTE
    assert suggested_gu == "관악구"


def test_suggest_area_seoul_multi_keyword_areas() -> None:
    assert cpc.suggest_area_seoul("서울특별시 용산구 이태원동 1")[0] == "itaewon"
    assert cpc.suggest_area_seoul("서울특별시 마포구 서교동 1")[0] == "hongdae"
    assert cpc.suggest_area_seoul("서울특별시 강남구 압구정동 1")[0] == "gangnam"


# --- compute_quality_flags / normalize_raw_item (서울 전용 품질 플래그) -----


def test_compute_quality_flags_seoul_extra_pattern_flags_library() -> None:
    assert "non_tourist_suspect" in cpc.compute_quality_flags("동작도서관", city="seoul")


def test_compute_quality_flags_busan_default_city_unaffected_by_seoul_only_patterns() -> None:
    # "도서관"은 서울 전용 추가 패턴이다 - city를 안 주면(기본값 busan)
    # 플래그가 붙지 않아야 한다(부산 산출물 불변 보장).
    assert cpc.compute_quality_flags("동작도서관") == []
    assert cpc.compute_quality_flags("동작도서관", city="busan") == []


def test_normalize_raw_item_seoul_city_flags_library_but_busan_city_does_not() -> None:
    raw = build_seoul_raw_item(title="동작도서관")
    seoul_item = cpc.normalize_raw_item(raw, "14", "seoul")
    busan_item = cpc.normalize_raw_item(raw, "14", "busan")
    assert "non_tourist_suspect" in seoul_item["flags"]
    assert busan_item["flags"] == []


# --- collect_place_candidates(city="seoul") 오케스트레이션 ------------------


def test_collect_place_candidates_seoul_uses_ldong_regn_cd_11(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    pages_by_type = four_empty_types(**{"12": type_page([build_seoul_raw_item(contentid="1")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    cpc.collect_place_candidates(client, "seoul", skip_detail=True)

    assert client.area_based_list_calls[0][4] == "11"


def test_collect_place_candidates_seoul_default_max_per_type_caps_collection(monkeypatch) -> None:
    """요구사항 4: 서울 관광지(12) 기본 상한 600 - totalCount가 더 커도
    한 번에 받기 호출의 num_rows가 600으로 깎여야 한다."""
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    seoul_cap = cpc.CITY_COLLECTION_CONFIG["seoul"]["default_max_per_type"]
    items_600 = [build_seoul_raw_item(contentid=str(i)) for i in range(600)]
    pages_by_type = {
        "12": [([build_seoul_raw_item(contentid="probe")], 2000, "ok"), (items_600, 2000, "ok")],
        "14": [([], 0, "ok")],
        "28": [([], 0, "ok")],
        "38": [([], 0, "ok")],
    }
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(
        client, "seoul", skip_detail=True, max_per_type_by_content_type=dict(seoul_cap)
    )

    big_call = client.area_based_list_calls[1]
    assert big_call[0] == "12"
    assert big_call[3] == 600  # num_rows
    assert result["summary"]["collected_by_type"]["관광지"] == 600


def test_collect_place_candidates_seoul_builds_gu_distribution_and_name_match_examples(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: list(SEOUL_EXISTING_PLACES))

    duplicate_item = build_seoul_raw_item(
        contentid="9999999",
        title="경복궁",
        addr1="서울특별시 종로구 세종로 1-1",
        mapx="126.977041",
        mapy="37.579617",
    )
    new_item_known_area = build_seoul_raw_item(contentid="1111111", title="성수 생활사박물관")
    new_item_unmatched_gu = build_seoul_raw_item(
        contentid="2222222",
        title="관악산 둘레길",
        addr1="서울특별시 관악구 신림동 100",
        mapx="126.9516000",
        mapy="37.4781000",
    )
    pages_by_type = four_empty_types(
        **{"12": type_page([duplicate_item, new_item_known_area, new_item_unmatched_gu])}
    )
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(client, "seoul", skip_detail=True)

    assert "seoul_extra" in result["summary"]
    extra = result["summary"]["seoul_extra"]
    assert extra["name_match_duplicate_count"] == 1
    assert extra["name_match_duplicate_examples"][0]["matched_name"] == "경복궁"
    assert extra["name_match_duplicate_examples"][0]["candidate_title"] == "경복궁"
    assert extra["new_candidates_by_suggested_gu"] == {"성동구": 1, "관악구": 1}
    assert extra["new_candidates_missing_area_by_suggested_gu"] == {"관악구": 1}
    assert extra["new_candidates_missing_area_total"] == 1
    assert extra["candidates_by_suggested_gu_before_catalog_dedup"] == {
        "종로구": 1,
        "성동구": 1,
        "관악구": 1,
    }
    # 신규 후보 자체에도 suggested_gu/sigungu_name이 들어있는지 확인.
    by_id = {c["contentid"]: c for c in result["candidates"]}
    assert by_id["1111111"]["suggested_gu"] == "성동구"
    assert by_id["1111111"]["suggested_area"] == "seongsu"
    assert by_id["2222222"]["suggested_gu"] == "관악구"
    assert by_id["2222222"]["suggested_area"] is None
    assert by_id["2222222"]["area_note"] == cpc.AREA_NEEDS_REVIEW_NOTE


def test_collect_place_candidates_busan_summary_has_no_seoul_only_keys(monkeypatch) -> None:
    """요구사항 8(a) 재확인: 부산 산출물 summary 모양이 서울 확장 이전과
    완전히 같아야 한다(새 키가 섞여 들어가면 안 됨)."""
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    pages_by_type = four_empty_types(
        **{"12": type_page([build_raw_item(contentid="8888888", title="새로운 장소", addr1="부산광역시 해운대구")])}
    )
    client = FakeTourApiClient(pages_by_type=pages_by_type)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: list(EXISTING_PLACES))

    result = cpc.collect_place_candidates(client, "busan")

    assert "seoul_extra" not in result["summary"]
    assert set(result["summary"].keys()) == {
        "collected_by_type",
        "total_count_by_type",
        "duplicates_removed_by_type",
        "duplicates_removed_total",
        "excluded_total",
        "excluded_by_reason",
        "already_in_catalog_total",
        "new_candidates_total",
        "new_candidates_by_suggested_area",
        "new_candidates_by_sigungu",
        "new_candidates_by_lcls_systm2",
        "new_candidates_by_flag",
        "stage1_api_call_count",
        "stage2_api_call_count",
        "api_call_count_total",
        "partial_due_to_quota",
    }
    assert "suggested_gu" not in result["candidates"][0]


# =============================================================================
# 제주 확장 (2026-12-09) - 수집 설정과 탐색 출력까지만. --city busan/seoul
# 동작·산출물은 위 테스트들이 전부 수정 없이 그대로 통과함으로써 "한 글자도
# 바뀌지 않음"을 보장한다.
# =============================================================================


def build_jeju_raw_item(**overrides) -> dict:
    item = {
        "contentid": "5000001",
        "contenttypeid": "12",
        "title": "한라산 둘레길",
        "addr1": "제주특별자치도 제주시 오라동 산1",
        "addr2": "",
        "mapx": "126.526385",
        "mapy": "33.511545",
        "cat1": "A01",
        "cat2": "A0101",
        "cat3": "A01010100",
        "firstimage": "https://example.com/image.jpg",
        "lDongSignguCd": "110",
        "lclsSystm1": "NA",
        "lclsSystm2": "NA01",
        "lclsSystm3": "NA010200",
    }
    item.update(overrides)
    return item


# --- CITY_COLLECTION_CONFIG["jeju"] / --city 선택지 / 상세 캐시 경로 --------


def test_city_collection_config_jeju_bounds_reference_city_config_not_duplicated() -> None:
    """요구사항 1: bounds 값을 collect_place_candidates.py 안에서 다시
    적지 않고 scripts/place_expansion/city_config.py의 jeju bounds를
    참조해야 한다."""
    from place_expansion.city_config import get_city_config

    assert cpc.CITY_COLLECTION_CONFIG["jeju"]["bounds"] == get_city_config("jeju").bounds
    assert cpc.JEJU_BOUNDS == get_city_config("jeju").bounds


def test_city_collection_config_jeju_paths_and_defaults() -> None:
    jeju_config = cpc.CITY_COLLECTION_CONFIG["jeju"]
    assert jeju_config["bounds_exclude_reason"] == "제주 대략 범위 밖"
    assert jeju_config["out_path"] == cpc.PROJECT_ROOT / "local_only" / "reports" / "place_candidates_jeju_raw.json"
    assert jeju_config["default_max_per_type"] == {"12": 600, "14": 400, "28": 150, "38": 100}
    # 요구사항 1: 서울과 같은 기본값을 쓴다(값이 복제됐더라도 같은 숫자여야 함).
    assert jeju_config["default_max_per_type"] == cpc.SEOUL_DEFAULT_MAX_PER_TYPE


def test_city_collection_config_busan_and_seoul_unchanged_after_adding_jeju() -> None:
    assert cpc.CITY_COLLECTION_CONFIG["busan"]["bounds"] == cpc.BUSAN_BOUNDS
    assert cpc.CITY_COLLECTION_CONFIG["busan"]["default_max_per_type"] is None
    assert cpc.CITY_COLLECTION_CONFIG["seoul"]["bounds"] == cpc.SEOUL_BOUNDS
    assert cpc.CITY_COLLECTION_CONFIG["seoul"]["default_max_per_type"] == cpc.SEOUL_DEFAULT_MAX_PER_TYPE


def test_parse_args_accepts_jeju_city() -> None:
    args = cpc.parse_args(["--city", "jeju", "--list-only"])
    assert args.city == "jeju"
    assert args.list_only is True


def test_parse_args_rejects_unknown_city() -> None:
    try:
        cpc.parse_args(["--city", "unknown-city"])
        assert False, "알 수 없는 --city는 argparse가 SystemExit을 던져야 한다"
    except SystemExit:
        pass


def test_get_detail_cache_path_jeju_is_a_separate_path() -> None:
    assert cpc.get_detail_cache_path("jeju") == cpc.JEJU_DETAIL_CACHE_PATH
    assert cpc.get_detail_cache_path("jeju") != cpc.DETAIL_CACHE_PATH
    assert cpc.get_detail_cache_path("jeju") != cpc.SEOUL_DETAIL_CACHE_PATH
    # 부산·서울은 여전히 기존 경로를 돌려준다(회귀 확인).
    assert cpc.get_detail_cache_path("busan") == cpc.DETAIL_CACHE_PATH
    assert cpc.get_detail_cache_path("seoul") == cpc.SEOUL_DETAIL_CACHE_PATH


# --- filter_by_coordinates / is_within_city_bounds (제주 좌표 범위) --------


def test_filter_by_coordinates_jeju_keeps_a_valid_jeju_item() -> None:
    item = cpc.normalize_raw_item(build_jeju_raw_item(), "12", "jeju")
    kept, excluded = cpc.filter_by_coordinates([item], "jeju")
    assert len(kept) == 1
    assert excluded == []


def test_filter_by_coordinates_jeju_excludes_out_of_jeju_bounds() -> None:
    # 서울 좌표 - 제주 범위 밖
    item = cpc.normalize_raw_item(build_jeju_raw_item(mapx="126.9780", mapy="37.5665"), "12", "jeju")
    kept, excluded = cpc.filter_by_coordinates([item], "jeju")
    assert kept == []
    assert excluded[0]["exclude_reason"] == "제주 대략 범위 밖"


# --- suggest_zone_jeju / suggest_area_jeju (좌표 기반 구역, area는 항상 None) ---


def test_suggest_zone_jeju_matches_nearest_zone_center() -> None:
    from app.domains.rule_planner.services.policies.city.jeju_zones import ZONE_CENTERS

    lat, lng = ZONE_CENTERS["jeju-city"]
    assert cpc.suggest_zone_jeju(lat, lng) == "jeju-city"


def test_suggest_zone_jeju_returns_none_without_coordinates() -> None:
    assert cpc.suggest_zone_jeju(None, None) is None
    assert cpc.suggest_zone_jeju(33.5, None) is None


def test_suggest_area_jeju_never_guesses_suggested_area() -> None:
    area, note, sigungu_name, zone = cpc.suggest_area_jeju("110", 33.511545, 126.526385)
    assert area is None
    assert note == cpc.JEJU_AREA_NOTE
    assert sigungu_name == "제주시"
    assert zone == "jeju-city"


def test_suggest_area_jeju_unknown_sigungu_code_has_no_name() -> None:
    area, note, sigungu_name, zone = cpc.suggest_area_jeju("999", 33.511545, 126.526385)
    assert area is None
    assert sigungu_name is None
    assert zone == "jeju-city"


def test_suggest_area_jeju_without_coordinates_has_no_zone() -> None:
    area, note, sigungu_name, zone = cpc.suggest_area_jeju("110", None, None)
    assert zone is None


# --- compute_name_keyword_counts / compute_suggested_zone_counts (탐색 집계) ---


def test_compute_name_keyword_counts_groups_by_keyword_with_examples() -> None:
    items = [{"title": "성산 오름 전망대"}, {"title": "용눈이오름"}, {"title": "함덕 해수욕장"}, {"title": "무관한 장소"}]
    counts = cpc.compute_name_keyword_counts(items, {"오름": ["오름"], "해수욕장·해변": ["해수욕장", "해변"]})
    assert counts["오름"]["count"] == 2
    assert set(counts["오름"]["examples"]) == {"성산 오름 전망대", "용눈이오름"}
    assert counts["해수욕장·해변"]["count"] == 1
    assert counts["해수욕장·해변"]["examples"] == ["함덕 해수욕장"]


def test_compute_name_keyword_counts_limits_examples() -> None:
    items = [{"title": f"오름 {i}"} for i in range(10)]
    counts = cpc.compute_name_keyword_counts(items, {"오름": ["오름"]}, example_limit=5)
    assert counts["오름"]["count"] == 10
    assert len(counts["오름"]["examples"]) == 5


def test_compute_name_keyword_counts_empty_groups_returns_empty_dict() -> None:
    assert cpc.compute_name_keyword_counts([{"title": "아무거나"}], {}) == {}


def test_compute_suggested_zone_counts_counts_each_zone() -> None:
    items = [{"suggested_zone": "jeju-city"}, {"suggested_zone": "jeju-city"}, {"suggested_zone": "seongsan"}]
    assert cpc.compute_suggested_zone_counts(items) == {"jeju-city": 2, "seongsan": 1}


def test_compute_suggested_zone_counts_ignores_items_without_the_field() -> None:
    # 부산·서울 후보처럼 suggested_zone 필드가 전혀 없는 경우 - 빈 dict.
    assert cpc.compute_suggested_zone_counts([{"title": "부산 후보"}]) == {}


# --- collect_place_candidates(city="jeju") 오케스트레이션 -------------------


def test_collect_place_candidates_jeju_uses_ldong_regn_cd_50(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    pages_by_type = four_empty_types(**{"12": type_page([build_jeju_raw_item(contentid="1")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    cpc.collect_place_candidates(client, "jeju", skip_detail=True)

    assert client.area_based_list_calls[0][4] == "50"


def test_collect_place_candidates_jeju_default_max_per_type_caps_collection(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    jeju_cap = cpc.CITY_COLLECTION_CONFIG["jeju"]["default_max_per_type"]
    items_600 = [build_jeju_raw_item(contentid=str(i)) for i in range(600)]
    pages_by_type = {
        "12": [([build_jeju_raw_item(contentid="probe")], 2000, "ok"), (items_600, 2000, "ok")],
        "14": [([], 0, "ok")],
        "28": [([], 0, "ok")],
        "38": [([], 0, "ok")],
    }
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(
        client, "jeju", skip_detail=True, max_per_type_by_content_type=dict(jeju_cap)
    )

    big_call = client.area_based_list_calls[1]
    assert big_call[0] == "12"
    assert big_call[3] == 600  # num_rows
    assert result["summary"]["collected_by_type"]["관광지"] == 600


def test_collect_place_candidates_jeju_sets_suggested_zone_and_sigungu_name_but_no_area(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])

    jeju_city_item = build_jeju_raw_item(contentid="1", title="용눈이오름", lDongSignguCd="110")
    seogwipo_item = build_jeju_raw_item(
        contentid="2",
        title="성산일출봉",
        addr1="제주특별자치도 서귀포시 성산읍",
        lDongSignguCd="130",
        mapx="126.915765",
        mapy="33.445751",
    )
    pages_by_type = four_empty_types(**{"12": type_page([jeju_city_item, seogwipo_item])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(client, "jeju", skip_detail=True)

    by_id = {c["contentid"]: c for c in result["candidates"]}
    assert by_id["1"]["suggested_area"] is None
    assert by_id["1"]["area_note"] == cpc.JEJU_AREA_NOTE
    assert by_id["1"]["sigungu_name"] == "제주시"
    assert by_id["1"]["suggested_zone"] == "jeju-city"
    assert by_id["2"]["sigungu_name"] == "서귀포시"
    assert by_id["2"]["suggested_zone"] == "seongsan"
    assert result["summary"]["new_candidates_by_sigungu"] == {"제주시": 1, "서귀포시": 1}
    assert "seoul_extra" not in result["summary"]


def test_collect_place_candidates_jeju_summary_has_no_seoul_only_keys(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    pages_by_type = four_empty_types(**{"12": type_page([build_jeju_raw_item(contentid="1")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(client, "jeju", skip_detail=True)

    assert "seoul_extra" not in result["summary"]
    assert set(result["summary"].keys()) == {
        "collected_by_type",
        "total_count_by_type",
        "duplicates_removed_by_type",
        "duplicates_removed_total",
        "excluded_total",
        "excluded_by_reason",
        "already_in_catalog_total",
        "new_candidates_total",
        "new_candidates_by_suggested_area",
        "new_candidates_by_sigungu",
        "new_candidates_by_lcls_systm2",
        "new_candidates_by_flag",
        "stage1_api_call_count",
        "stage2_api_call_count",
        "api_call_count_total",
        "partial_due_to_quota",
    }


# --- Gonny 경주 확장 K1 (2026.12.10) - 시군구 코드 수집·안전장치 -------------


def build_gyeongju_raw_item(**overrides) -> dict:
    item = {
        "contentid": "7000001",
        "contenttypeid": "12",
        "title": "불국사",
        "addr1": "경상북도 경주시 진현동 산1",
        "addr2": "",
        "mapx": "129.332",
        "mapy": "35.790",
        "cat1": "A01",
        "cat2": "A0101",
        "cat3": "A01010100",
        "firstimage": "https://example.com/image.jpg",
        "lDongSignguCd": "130",
        "lclsSystm1": "NA",
        "lclsSystm2": "NA01",
        "lclsSystm3": "NA010200",
    }
    item.update(overrides)
    return item


def test_city_configs_gyeongju_uses_signgu_filter_and_existing_cities_unchanged() -> None:
    from place_expansion.city_config import CITY_CONFIGS

    gyeongju = CITY_CONFIGS["gyeongju"]
    assert gyeongju.ldong_regn_cd == "47"
    assert gyeongju.ldong_signgu_cd == "130"
    assert gyeongju.enable_new_area_proposals is False
    assert gyeongju.main_target_t == 108

    # 기존 도시는 ldong_signgu_cd가 전부 None이고(요구사항 2) 나머지 값도
    # 바뀌지 않았다(회귀 확인).
    assert CITY_CONFIGS["seoul"].ldong_signgu_cd is None
    assert CITY_CONFIGS["busan"].ldong_signgu_cd is None
    assert CITY_CONFIGS["jeju"].ldong_signgu_cd is None
    assert CITY_CONFIGS["seoul"].ldong_regn_cd == "11"
    assert CITY_CONFIGS["busan"].ldong_regn_cd == "26"
    assert CITY_CONFIGS["jeju"].ldong_regn_cd == "50"


def test_suggest_area_gyeongju_never_guesses_suggested_area_and_has_no_dedicated_table() -> None:
    area, note, sigungu_name = cpc.suggest_area_gyeongju("130")
    assert area is None
    assert note == cpc.GYEONGJU_AREA_NOTE
    assert sigungu_name == "경주시"


def test_suggest_area_gyeongju_unknown_sigungu_code_has_no_name() -> None:
    area, note, sigungu_name = cpc.suggest_area_gyeongju("999")
    assert area is None
    assert sigungu_name is None


def test_suggest_area_gyeongju_without_signgu_code_has_no_name() -> None:
    area, note, sigungu_name = cpc.suggest_area_gyeongju(None)
    assert sigungu_name is None


def test_partition_signgu_mismatch_keeps_matching_and_excludes_others() -> None:
    items = [
        cpc.normalize_raw_item(build_gyeongju_raw_item(contentid="1", lDongSignguCd="130"), "12", "gyeongju"),
        cpc.normalize_raw_item(build_gyeongju_raw_item(contentid="2", lDongSignguCd="210"), "12", "gyeongju"),
    ]
    kept, excluded = cpc.partition_signgu_mismatch(items, ("130",))
    assert [item["contentid"] for item in kept] == ["1"]
    assert [item["contentid"] for item in excluded] == ["2"]
    assert excluded[0]["exclude_reason"] == "시군구 불일치(기대 130, 실제 210)"


def test_partition_signgu_mismatch_excludes_items_without_signgu_code() -> None:
    items = [cpc.normalize_raw_item(build_gyeongju_raw_item(contentid="1", lDongSignguCd=""), "12", "gyeongju")]
    kept, excluded = cpc.partition_signgu_mismatch(items, ("130",))
    assert kept == []
    assert len(excluded) == 1


def test_parse_args_accepts_gyeongju_city() -> None:
    args = cpc.parse_args(["--city", "gyeongju", "--list-only"])
    assert args.city == "gyeongju"
    assert args.list_only is True


def test_city_collection_config_gyeongju_mirrors_jeju_structure() -> None:
    config = cpc.CITY_COLLECTION_CONFIG["gyeongju"]
    assert config["bounds"] == cpc.GYEONGJU_BOUNDS
    assert config["area_suggestion_keywords"] is None
    assert config["out_path"] == cpc.GYEONGJU_DEFAULT_OUT_PATH
    # 기존 세 도시 설정은 그대로다(회귀 확인).
    assert cpc.CITY_COLLECTION_CONFIG["busan"]["bounds"] == cpc.BUSAN_BOUNDS
    assert cpc.CITY_COLLECTION_CONFIG["seoul"]["bounds"] == cpc.SEOUL_BOUNDS
    assert cpc.CITY_COLLECTION_CONFIG["jeju"]["bounds"] == cpc.JEJU_BOUNDS


def test_get_detail_cache_path_gyeongju_is_a_separate_path() -> None:
    assert cpc.get_detail_cache_path("gyeongju") == cpc.GYEONGJU_DETAIL_CACHE_PATH
    assert cpc.get_detail_cache_path("gyeongju") not in {cpc.DETAIL_CACHE_PATH, cpc.SEOUL_DETAIL_CACHE_PATH, cpc.JEJU_DETAIL_CACHE_PATH}


def test_collect_place_candidates_gyeongju_sends_ldong_regn_cd_47_and_signgu_cd_130(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    pages_by_type = four_empty_types(**{"12": type_page([build_gyeongju_raw_item(contentid="1")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    cpc.collect_place_candidates(client, "gyeongju", skip_detail=True)

    assert client.area_based_list_calls[0][4] == "47"
    assert client.area_based_list_calls[0][5] == "130"


def test_collect_place_candidates_gyeongju_excludes_signgu_mismatch_and_reports_count(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    matching = build_gyeongju_raw_item(contentid="1", lDongSignguCd="130")
    mismatched = build_gyeongju_raw_item(contentid="2", lDongSignguCd="210")
    pages_by_type = four_empty_types(**{"12": type_page([matching, mismatched])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(client, "gyeongju", skip_detail=True)

    assert [c["contentid"] for c in result["candidates"]] == ["1"]
    assert result["summary"]["ldong_signgu_cd_filter"] == {"expected": "130", "mismatch_excluded_total": 1}


def test_collect_place_candidates_gyeongju_never_sets_suggested_area(monkeypatch) -> None:
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    pages_by_type = four_empty_types(**{"12": type_page([build_gyeongju_raw_item(contentid="1")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(client, "gyeongju", skip_detail=True)

    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["suggested_area"] is None
    assert result["candidates"][0]["sigungu_name"] == "경주시"
    assert result["candidates"][0]["area_mapping"] is None


def test_collect_place_candidates_jeju_summary_has_no_signgu_filter_key(monkeypatch) -> None:
    # 제주는 ldong_signgu_cd가 None이라 summary dict에 이 키가 전혀
    # 생기지 않는다(회귀 확인 - K1이 기존 도시 동작을 바꾸지 않았음을 보임).
    no_sleep(monkeypatch)
    disable_detail_cache_io(monkeypatch)
    monkeypatch.setattr(cpc, "load_existing_places", lambda city: [])
    pages_by_type = four_empty_types(**{"12": type_page([build_jeju_raw_item(contentid="1")])})
    client = FakeTourApiClient(pages_by_type=pages_by_type)

    result = cpc.collect_place_candidates(client, "jeju", skip_detail=True)

    assert "ldong_signgu_cd_filter" not in result["summary"]
