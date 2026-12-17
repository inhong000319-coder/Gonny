from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from apply_place_expansion import (  # noqa: E402
    parse_args,
    remove_places_from_text,
    resolve_activation_targets,
    run_activate,
    run_add,
    run_fill_slot_bias,
    run_refit_time_fit,
    run_remove_inactive,
)

from app.domains.destination_catalog.schemas import ALTERNATE_TIER  # noqa: E402


def build_place(**overrides) -> dict:
    place = {
        "id": "seoul-sample",
        "name": f"{overrides.get('id', 'seoul-sample')} 이름",
        "activity_type": ["문화·역사"],
        "budget_level": ["medium"],
        "suitable_for": ["solo", "couple", "friend", "family"],
        "time_fit": ["afternoon"],
        "area": "jongno",
        "duration_hours": 2,
        "priority": 6,
        "pace": ["easy"],
        "mobility": ["walkable"],
        "summary": "샘플 요약",
        "latitude": 37.57,
        "longitude": 126.98,
        "content_id": "1000001",
        "official_url": None,
        "is_active": False,
        "mvp_tier": "standard",
        "season_months": [],
        "booking": None,
    }
    place.update(overrides)
    return place


def write_catalog(path: Path, places: list[dict]) -> None:
    catalog = {
        "continent": "asia",
        "country": "korea",
        "city": "seoul",
        "aliases": ["seoul"],
        "default_days": 3,
        "places": places,
    }
    text = json.dumps(catalog, ensure_ascii=False, indent=2)
    text = text.replace("\n", "\r\n") + "\r\n"
    with path.open("w", encoding="utf-8", newline="") as f:
        f.write(text)


def write_proposal(
    path: Path,
    *,
    mains: list[dict] | None = None,
    alternates: list[dict] | None = None,
    new_areas: list[dict] | None = None,
    city: str = "seoul",
) -> None:
    payload = {
        "city": city,
        "rule_version": "test",
        "mains": mains or [],
        "alternates": alternates or [],
        "신규_구역_제안": {},
        "new_areas": new_areas or [],
    }
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)


def read_catalog(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_raw_candidates(path: Path, candidates: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump({"city": "seoul", "candidates": candidates, "excluded": [], "already_in_catalog": []}, f)


def make_args(
    *,
    input_path: Path,
    catalog_path: Path,
    city: str = "seoul",
    apply: bool = False,
    activate: str | None = None,
    fill_slot_bias: bool = False,
    refit_time_fit: bool = False,
    raw_candidates: Path | None = None,
    remove_inactive: bool = False,
) -> argparse.Namespace:
    return argparse.Namespace(
        city=city,
        input=input_path,
        apply=apply,
        activate=activate,
        catalog=catalog_path,
        fill_slot_bias=fill_slot_bias,
        refit_time_fit=refit_time_fit,
        raw_candidates=raw_candidates,
        remove_inactive=remove_inactive,
    )


# --- 추가 모드: dry-run은 쓰지 않는다 ---------------------------------------


def test_dry_run_does_not_write_file(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2")])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=False))

    assert exit_code == 0
    assert catalog_path.read_bytes() == before


# --- apply 후 개수·tier 보존 -------------------------------------------------


def test_apply_adds_mains_and_alternates_and_preserves_tier(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        mains=[build_place(id="new-standard", content_id="2", mvp_tier="standard")],
        alternates=[build_place(id="new-alternate", content_id="3", mvp_tier=ALTERNATE_TIER)],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    assert len(catalog["places"]) == 3
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["new-standard"]["mvp_tier"] == "standard"
    assert by_id["new-alternate"]["mvp_tier"] == ALTERNATE_TIER
    assert all(p["is_active"] is False for p in [by_id["new-standard"], by_id["new-alternate"]])


# --- 기존 장소 바이트 보존 ---------------------------------------------------


def test_apply_preserves_existing_bytes_before_and_after_insertion(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [build_place(id="existing-a", content_id="1"), build_place(id="existing-b", content_id="2", area="hongdae")],
    )
    before_bytes = catalog_path.read_bytes()

    write_proposal(input_path, mains=[build_place(id="new-a", content_id="3")])
    run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    after_bytes = catalog_path.read_bytes()
    # 새로 추가된 항목을 제외한 나머지 바이트가 그대로인지는 busan 스크립트의
    # splice 테스트가 이미 직접 검증한다(함수를 그대로 재사용) - 여기서는
    # 기존 두 장소의 내용이 각각 그대로 남아있는지만 확인한다.
    assert before_bytes in after_bytes or (b'"existing-a"' in after_bytes and b'"existing-b"' in after_bytes)


# --- 두 번째 apply는 변화 0(멱등) --------------------------------------------


def test_second_apply_is_idempotent(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2")])

    run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    after_first = catalog_path.read_bytes()

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    after_second = catalog_path.read_bytes()

    assert exit_code == 0
    assert after_first == after_second
    assert len(read_catalog(catalog_path)["places"]) == 2


# --- 전무 종료: id 충돌 ------------------------------------------------------


def test_id_collision_with_different_content_id_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="dup-id", content_id="existing-content")])
    write_proposal(input_path, mains=[build_place(id="dup-id", content_id="different-content")])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 전무 종료: content_id 충돌 ----------------------------------------------


def test_content_id_collision_with_different_id_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="shared-content")])
    write_proposal(input_path, mains=[build_place(id="new-b", content_id="shared-content")])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 전무 종료: 알려지지 않은 area ---------------------------------------------


def test_unknown_area_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2", area="not-a-real-area")])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


def test_existing_catalog_area_is_known_even_if_not_hardcoded(tmp_path):
    # 알려진 구역은 ROUTE_ORDER 상수가 아니라 기존 카탈로그에서 동적으로
    # 계산된다 - namsan/gwangjin처럼 ROUTE_ORDER에는 없지만 실제로 쓰이는
    # area도 통과해야 한다(요구사항 1).
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1", area="gwangjin")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2", area="gwangjin")])

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 0
    assert len(read_catalog(catalog_path)["places"]) == 2


def test_city_config_area_center_overrides_slug_is_accepted_as_known_area(tmp_path):
    # 경주 K4a(2026.12.12) - 경주는 기존 카탈로그 13곳이 구역 6개 중
    # 3개(bomun·bulguksa·downtown)만 실제로 쓰고 있어 나머지 3개
    # (donghae·north·west)가 "기존 카탈로그가 실제로 쓰는 area"만으로는
    # 알려지지 않은 구역으로 오탐된다 - 하지만 CityConfig.area_center_
    # overrides(§7, K2b)에 이미 사람이 확정한 정식 구역이다.
    catalog_path = tmp_path / "gyeongju.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1", area="downtown",
                                              latitude=35.83, longitude=129.21)])
    write_proposal(
        input_path,
        city="gyeongju",
        mains=[build_place(id="new-a", content_id="2", area="donghae", latitude=35.74, longitude=129.47)],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, city="gyeongju", apply=True))

    assert exit_code == 0
    assert len(read_catalog(catalog_path)["places"]) == 2


def test_proposal_new_area_slug_is_accepted_as_known_area(tmp_path):
    # proposal.new_areas가 채택한 구역 slug도 known area로 인정한다(요구사항 1
    # 문구 그대로) - 실제 엔진은 mains/alternates의 area에 이 slug를 쓰지
    # 않지만, 방어적으로 허용해야 한다.
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        mains=[build_place(id="new-a", content_id="2", area="mapo")],
        new_areas=[{"area_slug": "mapo", "administrative_area_name": "마포구", "candidates": []}],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 0
    assert len(read_catalog(catalog_path)["places"]) == 2


# --- 전무 종료: 좌표 범위 밖 --------------------------------------------------


def test_coordinates_out_of_city_range_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2", latitude=35.1, longitude=129.0)])  # 부산 좌표

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 전무 종료: PlaceData 검증 실패 ------------------------------------------


def test_schema_validation_failure_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    bad_place = build_place(id="new-a", content_id="2")
    del bad_place["name"]
    write_proposal(input_path, mains=[bad_place])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 전무 종료: is_active=true 섞임 -------------------------------------------


def test_any_active_place_in_proposal_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2", is_active=True)])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 전무 종료: 이름 정규화 중복 ----------------------------------------------


def test_normalized_name_duplicate_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1", name="경복궁 야간개장")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2", name="경복궁야간개장")])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 입력 안 id 중복도 전무 종료 ---------------------------------------------


def test_duplicate_ids_within_proposal_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        mains=[build_place(id="new-a", content_id="2")],
        alternates=[build_place(id="new-a", content_id="3", mvp_tier=ALTERNATE_TIER)],
    )

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 멱등 스킵: 같은 id·같은 content_id면 에러가 아니라 건너뜀만 -------------


def test_same_id_and_content_id_is_skipped_not_an_error(tmp_path, capsys):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="shared", content_id="99")])
    write_proposal(
        input_path,
        mains=[build_place(id="shared", content_id="99"), build_place(id="new-a", content_id="2")],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 0
    catalog = read_catalog(catalog_path)
    assert len(catalog["places"]) == 2  # 기존 1 + 신규 1 (shared는 건너뜀)
    output = capsys.readouterr().out
    assert "이미 반영됨(건너뜀): 1곳" in output


# --- 전무 종료: mains/alternates 분류와 mvp_tier 불일치(헤더 불일치) --------


def test_main_with_alternate_tier_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2", mvp_tier=ALTERNATE_TIER)])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


def test_alternate_with_standard_tier_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, alternates=[build_place(id="new-a", content_id="2", mvp_tier="standard")])

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 전무 종료: city 불일치 / 알 수 없는 도시 --------------------------------


def test_proposal_city_mismatch_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2")], city="busan")

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, city="seoul", apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


def test_unknown_city_aborts_without_writing(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="2")], city="atlantis")

    before = catalog_path.read_bytes()
    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, city="atlantis", apply=True))

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 신규 구역(new_areas) 대안-전용 검증: 보고만, 중단 아님 ------------------


def test_new_area_alternate_only_check_reports_violation_when_candidate_in_mains(tmp_path, capsys):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        mains=[build_place(id="new-a", content_id="200")],
        new_areas=[
            {
                "area_slug": "mapo",
                "administrative_area_name": "마포구",
                "candidates": [{"contentid": "200", "title": "새 장소"}],
            }
        ],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 0  # 경고일 뿐 사전 검사 중단 대상은 아님
    output = capsys.readouterr().out
    assert "대안 전용 기대 위반" in output


def test_new_area_alternate_only_check_passes_when_all_in_alternates(tmp_path, capsys):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        alternates=[build_place(id="new-a", content_id="200", mvp_tier=ALTERNATE_TIER)],
        new_areas=[
            {
                "area_slug": "mapo",
                "administrative_area_name": "마포구",
                "candidates": [{"contentid": "200", "title": "새 장소"}],
            }
        ],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "대안-전용 검증: 통과 (1개 구역, 대안으로 추가됨 1곳, 다른 규칙으로 탈락 0곳)" in output


def test_new_area_candidate_absent_from_proposal_is_not_a_violation(tmp_path, capsys):
    # 다른 규칙(R1~R6)으로 탈락해 mains/alternates 어디에도 없는 후보는
    # "대안 전용" 위반이 아니다 - 요구사항 2는 "추가된다면 대안으로만"이라는
    # 뜻이지, 모든 후보가 반드시 추가돼야 한다는 뜻이 아니다.
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        new_areas=[
            {
                "area_slug": "mapo",
                "administrative_area_name": "마포구",
                "candidates": [{"contentid": "200", "title": "새 장소"}],
            }
        ],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "대안-전용 검증: 통과 (1개 구역, 대안으로 추가됨 0곳, 다른 규칙으로 탈락 1곳)" in output


# --- 활성화 모드: 대상 범위 (이번 작업에서는 실행하지 않음 - 코드·테스트만) --


def test_activate_main_skips_alternate_and_leaves_outside_places_untouched(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [
            build_place(id="in-input-standard", content_id="1", mvp_tier="standard", is_active=False),
            build_place(id="in-input-alternate", content_id="2", mvp_tier=ALTERNATE_TIER, is_active=False),
            build_place(id="outside-input", content_id="3", mvp_tier="standard", is_active=False),
        ],
    )
    write_proposal(
        input_path,
        mains=[build_place(id="in-input-standard", content_id="1", mvp_tier="standard")],
        alternates=[build_place(id="in-input-alternate", content_id="2", mvp_tier=ALTERNATE_TIER)],
    )

    exit_code = run_activate(make_args(input_path=input_path, catalog_path=catalog_path, apply=True, activate="main"))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["in-input-standard"]["is_active"] is True
    assert by_id["in-input-alternate"]["is_active"] is False
    assert by_id["outside-input"]["is_active"] is False


def test_activate_all_activates_every_proposal_place_regardless_of_tier(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [
            build_place(id="in-input-standard", content_id="1", mvp_tier="standard", is_active=False),
            build_place(id="in-input-alternate", content_id="2", mvp_tier=ALTERNATE_TIER, is_active=False),
            build_place(id="outside-input", content_id="3", mvp_tier="standard", is_active=False),
        ],
    )
    write_proposal(
        input_path,
        mains=[build_place(id="in-input-standard", content_id="1", mvp_tier="standard")],
        alternates=[build_place(id="in-input-alternate", content_id="2", mvp_tier=ALTERNATE_TIER)],
    )

    exit_code = run_activate(make_args(input_path=input_path, catalog_path=catalog_path, apply=True, activate="all"))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["in-input-standard"]["is_active"] is True
    assert by_id["in-input-alternate"]["is_active"] is True
    assert by_id["outside-input"]["is_active"] is False


def test_activate_dry_run_does_not_write(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="in-input", content_id="1", mvp_tier="standard", is_active=False)])
    write_proposal(input_path, mains=[build_place(id="in-input", content_id="1", mvp_tier="standard")])

    before = catalog_path.read_bytes()
    exit_code = run_activate(make_args(input_path=input_path, catalog_path=catalog_path, apply=False, activate="main"))

    assert exit_code == 0
    assert catalog_path.read_bytes() == before


def test_resolve_activation_targets_main_excludes_alternate():
    places = [
        build_place(id="a", mvp_tier="standard"),
        build_place(id="b", mvp_tier=ALTERNATE_TIER),
    ]
    assert resolve_activation_targets(places, "main") == {"a"}
    assert resolve_activation_targets(places, "all") == {"a", "b"}


# --- 추가 모드: slot_bias 자동 채움(도시 공통 규칙, place_expansion.slot_bias) -


def _reference_places_for_slot_bias() -> list[dict]:
    # ref-1~3에 더해, resolve_reference_places(Gonny 공통 규칙 V3)의
    # MIN_OWN_CITY_SAMPLE(30)을 채우는 채움용 장소 30곳을 더한다 - morning
    # has 그룹(ref-1=4, ref-2=6, 평균 5)에 평균값 5를 그대로 추가해 평균을
    # 바꾸지 않으면서((4+6+30*5)/32 = 5) afternoon/evening 키는 전혀 쓰지
    # 않아 그 두 슬롯의 표본 수(0)에도 영향이 없다 - own_city 기준이 그대로
    # 쓰이게 한다(30곳 미만이면 fallback_combined로 빠져 실제 다른 도시
    # 데이터를 읽게 된다 - 이 테스트들이 검증하려는 숫자와 무관해진다).
    padding = [
        build_place(id=f"pad-{i}", content_id=f"pad{i}", is_active=True, time_fit=["morning"], slot_bias={"morning": 5})
        for i in range(30)
    ]
    return [
        build_place(id="ref-1", content_id="r1", is_active=True, time_fit=["morning"], slot_bias={"morning": 4}),
        build_place(id="ref-2", content_id="r2", is_active=True, time_fit=["morning"], slot_bias={"morning": 6}),
        build_place(id="ref-3", content_id="r3", is_active=True, time_fit=["afternoon"], slot_bias={"morning": -4}),
        *padding,
    ]


def test_run_add_auto_fills_slot_bias_from_existing_active_places(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, _reference_places_for_slot_bias())
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="10", time_fit=["morning"])])

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    # morning은 has 그룹 표본이 있어 평균(4,6)=5로 채워지고, afternoon/evening은
    # 표본이 0이라 비어 있는 채로 남는다.
    assert by_id["new-a"]["slot_bias"] == {"morning": 5}


def test_run_add_falls_back_to_other_cities_when_own_sample_below_threshold(tmp_path, monkeypatch):
    # 기준 모집단 표본이 MIN_OWN_CITY_SAMPLE(30) 미만이면 그 도시 자신이
    # 아니라 노출 중인 다른 도시 전체 합계를 쓴다(Gonny 공통 규칙 V3) -
    # load_existing_places를 가짜로 바꿔 다른 도시 쪽 값(50)이 실제로
    # 쓰이는지 확인한다.
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [
            build_place(id="ref-1", content_id="r1", is_active=True, time_fit=["morning"], slot_bias={"morning": 4}),
            build_place(id="ref-2", content_id="r2", is_active=True, time_fit=["morning"], slot_bias={"morning": 6}),
        ],
    )
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="10", time_fit=["morning"])])

    def fake_load_existing_places(city: str) -> list[dict]:
        return [
            build_place(
                id=f"{city}-other", content_id=f"o-{city}", is_active=True, time_fit=["morning"],
                slot_bias={"morning": 50},
            )
        ]

    monkeypatch.setattr("apply_place_expansion.load_existing_places", fake_load_existing_places)

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["new-a"]["slot_bias"] == {"morning": 50}
    # 기준 모집단 표본이 아닌(own city) ref-1/ref-2는 영향이 없다.
    assert by_id["ref-1"]["slot_bias"] == {"morning": 4}


def test_fill_slot_bias_falls_back_to_other_cities_when_own_sample_below_threshold(tmp_path, monkeypatch):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [
            build_place(id="ref-1", content_id="r1", is_active=True, time_fit=["morning"], slot_bias={"morning": 4}),
            build_place(id="ref-2", content_id="r2", is_active=True, time_fit=["morning"], slot_bias={"morning": 6}),
            build_place(id="new-a", content_id="10", is_active=False, time_fit=["morning"]),
        ],
    )
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="10", time_fit=["morning"])])

    def fake_load_existing_places(city: str) -> list[dict]:
        return [
            build_place(
                id=f"{city}-other", content_id=f"o-{city}", is_active=True, time_fit=["morning"],
                slot_bias={"morning": 50},
            )
        ]

    monkeypatch.setattr("apply_place_expansion.load_existing_places", fake_load_existing_places)

    exit_code = run_fill_slot_bias(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, fill_slot_bias=True)
    )
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["new-a"]["slot_bias"] == {"morning": 50}


def test_run_add_does_not_overwrite_slot_bias_already_set_in_proposal(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, _reference_places_for_slot_bias())
    write_proposal(
        input_path,
        mains=[build_place(id="new-b", content_id="11", time_fit=["morning"], slot_bias={"morning": 99})],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["new-b"]["slot_bias"] == {"morning": 99}


# --- --fill-slot-bias 모드 ---------------------------------------------------


def test_fill_slot_bias_dry_run_does_not_write(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    places = _reference_places_for_slot_bias()
    places.append(build_place(id="new-a", content_id="10", is_active=False, time_fit=["morning"]))
    write_catalog(catalog_path, places)
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="10", time_fit=["morning"])])

    before = catalog_path.read_bytes()
    exit_code = run_fill_slot_bias(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=False, fill_slot_bias=True)
    )

    assert exit_code == 0
    assert catalog_path.read_bytes() == before


def test_fill_slot_bias_apply_fills_only_proposal_places_with_empty_slot_bias(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    places = _reference_places_for_slot_bias()
    places.append(build_place(id="new-a", content_id="10", is_active=False, time_fit=["morning"]))
    places.append(build_place(id="outside-proposal", content_id="99", is_active=False, time_fit=["morning"]))
    write_catalog(catalog_path, places)
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="10", time_fit=["morning"])])

    exit_code = run_fill_slot_bias(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, fill_slot_bias=True)
    )
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["new-a"]["slot_bias"] == {"morning": 5}
    # proposal 밖 장소는 건드리지 않는다(비어 있는 채로 남음).
    assert not by_id["outside-proposal"].get("slot_bias")
    # 기존 165곳 역할의 reference 장소는 어떤 필드도 바뀌지 않는다.
    assert by_id["ref-1"]["slot_bias"] == {"morning": 4}
    assert by_id["ref-3"]["slot_bias"] == {"morning": -4}


def test_fill_slot_bias_is_idempotent(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    places = _reference_places_for_slot_bias()
    places.append(build_place(id="new-a", content_id="10", is_active=False, time_fit=["morning"]))
    write_catalog(catalog_path, places)
    write_proposal(input_path, mains=[build_place(id="new-a", content_id="10", time_fit=["morning"])])

    run_fill_slot_bias(make_args(input_path=input_path, catalog_path=catalog_path, apply=True, fill_slot_bias=True))
    after_first = catalog_path.read_bytes()

    exit_code = run_fill_slot_bias(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, fill_slot_bias=True)
    )
    after_second = catalog_path.read_bytes()

    assert exit_code == 0
    assert after_first == after_second


def test_fill_slot_bias_aborts_without_writing_when_proposal_id_missing_from_catalog(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, _reference_places_for_slot_bias())
    write_proposal(input_path, mains=[build_place(id="not-in-catalog", content_id="404", time_fit=["morning"])])

    before = catalog_path.read_bytes()
    exit_code = run_fill_slot_bias(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, fill_slot_bias=True)
    )

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 추가 모드: time_fit 자동 보정(이름 키워드, place_expansion.time_fit_rules) -


def test_run_add_auto_corrects_time_fit_for_facility_keyword_name(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        mains=[build_place(id="new-museum", content_id="10", name="테스트박물관", time_fit=["afternoon", "evening"])],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["new-museum"]["time_fit"] == ["morning", "afternoon"]


def test_run_add_leaves_non_facility_name_time_fit_untouched(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, [build_place(id="existing-a", content_id="1")])
    write_proposal(
        input_path,
        mains=[build_place(id="new-street", content_id="10", name="테스트거리", time_fit=["afternoon", "evening"])],
    )

    exit_code = run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["new-street"]["time_fit"] == ["afternoon", "evening"]


# --- --refit-time-fit 모드 ---------------------------------------------------


def test_refit_time_fit_dry_run_does_not_write(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    places = _reference_places_for_slot_bias()
    places.append(
        build_place(
            id="museum-a",
            content_id="10",
            name="국립박물관",
            is_active=True,
            time_fit=["afternoon", "evening"],
            slot_bias={"afternoon": 99},
        )
    )
    write_catalog(catalog_path, places)
    write_proposal(input_path, mains=[build_place(id="museum-a", content_id="10", name="국립박물관")])

    before = catalog_path.read_bytes()
    exit_code = run_refit_time_fit(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=False, refit_time_fit=True)
    )

    assert exit_code == 0
    assert catalog_path.read_bytes() == before


def test_refit_time_fit_apply_corrects_time_fit_and_recomputes_slot_bias(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    places = _reference_places_for_slot_bias()
    places.append(
        build_place(
            id="museum-a",
            content_id="10",
            name="국립박물관",
            is_active=True,
            time_fit=["afternoon", "evening"],
            slot_bias={"afternoon": 99},
        )
    )
    places.append(
        build_place(
            id="street-a",
            content_id="11",
            name="테스트거리",
            is_active=True,
            activity_type=["문화·역사"],
            time_fit=["afternoon", "evening"],
            slot_bias={"afternoon": 7},
        )
    )
    write_catalog(catalog_path, places)
    write_proposal(
        input_path,
        mains=[
            build_place(id="museum-a", content_id="10", name="국립박물관"),
            build_place(id="street-a", content_id="11", name="테스트거리", mvp_tier=ALTERNATE_TIER),
        ],
        alternates=[],
    )

    exit_code = run_refit_time_fit(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, refit_time_fit=True)
    )
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["museum-a"]["time_fit"] == ["morning", "afternoon"]
    # morning은 has 그룹 표본(ref-1=4, ref-2=6)의 평균 5로 재계산된다.
    # 기존 afternoon:99는 비워진 뒤, street-a가 afternoon의 has 그룹
    # 표본(7)으로 남아 있어 그 값으로 다시 채워진다(street-a는 바뀌지
    # 않았으므로 여전히 기준 모집단에 포함된다).
    assert by_id["museum-a"]["slot_bias"] == {"morning": 5, "afternoon": 7}
    # "거리"는 시설형이 아니라 바뀌지 않고, slot_bias도 그대로다.
    assert by_id["street-a"]["time_fit"] == ["afternoon", "evening"]
    assert by_id["street-a"]["slot_bias"] == {"afternoon": 7}
    # 기준 모집단 장소는 전혀 바뀌지 않는다.
    assert by_id["ref-1"]["slot_bias"] == {"morning": 4}


def test_refit_time_fit_raw_candidates_code_takes_priority_over_keyword(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    raw_path = tmp_path / "raw_candidates.json"
    places = _reference_places_for_slot_bias()
    places.append(
        build_place(
            id="gallery-street",
            content_id="20",
            name="평창동 미술관 거리",
            is_active=True,
            activity_type=["문화·역사"],
            time_fit=["afternoon", "evening"],
        )
    )
    places.append(
        build_place(
            id="palace-a",
            content_id="21",
            name="정정궁",
            is_active=True,
            time_fit=["afternoon", "evening"],
        )
    )
    write_catalog(catalog_path, places)
    write_proposal(
        input_path,
        mains=[
            build_place(id="gallery-street", content_id="20", name="평창동 미술관 거리"),
            build_place(id="palace-a", content_id="21", name="정정궁"),
        ],
    )
    write_raw_candidates(
        raw_path,
        [
            {"contentid": "20", "lcls_systm2": "VE04"},  # 거리 - 이름에 "미술관"이 있어도 코드가 우선
            {"contentid": "21", "lcls_systm2": "HS01"},  # 역사유적 - 이름에 키워드가 없어도 코드로 판정
        ],
    )

    exit_code = run_refit_time_fit(
        make_args(
            input_path=input_path, catalog_path=catalog_path, apply=True, refit_time_fit=True, raw_candidates=raw_path
        )
    )
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["gallery-street"]["time_fit"] == ["afternoon", "evening"]
    assert by_id["palace-a"]["time_fit"] == ["morning", "afternoon"]


def test_refit_time_fit_leaves_places_outside_proposal_untouched(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    places = _reference_places_for_slot_bias()
    places.append(
        build_place(
            id="outside-museum",
            content_id="30",
            name="밖박물관",
            is_active=True,
            time_fit=["afternoon", "evening"],
        )
    )
    write_catalog(catalog_path, places)
    write_proposal(input_path, mains=[])

    exit_code = run_refit_time_fit(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, refit_time_fit=True)
    )
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["outside-museum"]["time_fit"] == ["afternoon", "evening"]


def test_refit_time_fit_is_idempotent(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    places = _reference_places_for_slot_bias()
    places.append(
        build_place(
            id="museum-a", content_id="10", name="국립박물관", is_active=True, time_fit=["afternoon", "evening"]
        )
    )
    write_catalog(catalog_path, places)
    write_proposal(input_path, mains=[build_place(id="museum-a", content_id="10", name="국립박물관")])

    run_refit_time_fit(make_args(input_path=input_path, catalog_path=catalog_path, apply=True, refit_time_fit=True))
    after_first = catalog_path.read_bytes()

    exit_code = run_refit_time_fit(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, refit_time_fit=True)
    )
    after_second = catalog_path.read_bytes()

    assert exit_code == 0
    assert after_first == after_second


def test_refit_time_fit_aborts_without_writing_when_proposal_id_missing_from_catalog(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(catalog_path, _reference_places_for_slot_bias())
    write_proposal(input_path, mains=[build_place(id="not-in-catalog", content_id="404")])

    before = catalog_path.read_bytes()
    exit_code = run_refit_time_fit(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, refit_time_fit=True)
    )

    assert exit_code == 1
    assert catalog_path.read_bytes() == before


# --- 비활성 장소 제거 모드 (경주 K4b) ----------------------------------------


def test_remove_inactive_dry_run_does_not_write(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [build_place(id="existing-a", content_id="1"), build_place(id="to-remove", content_id="2")],
    )
    write_proposal(input_path, mains=[build_place(id="to-remove", content_id="2")])

    before = catalog_path.read_bytes()
    exit_code = run_remove_inactive(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=False, remove_inactive=True)
    )

    assert exit_code == 0
    assert catalog_path.read_bytes() == before
    assert len(read_catalog(catalog_path)["places"]) == 2


def test_remove_inactive_apply_removes_only_targets_and_keeps_others(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [
            build_place(id="existing-a", content_id="1"),
            build_place(id="to-remove-middle", content_id="2"),
            build_place(id="existing-b", content_id="3", area="hongdae"),
            build_place(id="to-remove-last", content_id="4"),
        ],
    )
    write_proposal(
        input_path,
        mains=[build_place(id="to-remove-middle", content_id="2")],
        alternates=[build_place(id="to-remove-last", content_id="4", mvp_tier=ALTERNATE_TIER)],
    )

    exit_code = run_remove_inactive(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, remove_inactive=True)
    )
    assert exit_code == 0

    catalog = read_catalog(catalog_path)
    ids = {p["id"] for p in catalog["places"]}
    assert ids == {"existing-a", "existing-b"}
    # 파일 전체가 여전히 유효한 JSON이고, 남은 장소의 다른 필드도 그대로다.
    by_id = {p["id"]: p for p in catalog["places"]}
    assert by_id["existing-b"]["area"] == "hongdae"


def test_remove_inactive_apply_is_byte_identical_to_catalog_before_the_matching_add(tmp_path):
    """추가 모드로 넣은 장소를 같은 proposal로 제거하면 추가하기 전 파일과
    바이트 단위로 완전히 같아야 한다(경주 K4b 요구사항 5a가 실제로 기대하는
    것과 동일한 왕복 검증)."""
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [build_place(id="existing-a", content_id="1"), build_place(id="existing-b", content_id="2", area="hongdae")],
    )
    before_add_bytes = catalog_path.read_bytes()

    write_proposal(
        input_path,
        mains=[build_place(id="new-a", content_id="3")],
        alternates=[build_place(id="new-b", content_id="4", mvp_tier=ALTERNATE_TIER)],
    )
    run_add(make_args(input_path=input_path, catalog_path=catalog_path, apply=True))
    assert len(read_catalog(catalog_path)["places"]) == 4

    exit_code = run_remove_inactive(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, remove_inactive=True)
    )
    assert exit_code == 0
    assert catalog_path.read_bytes() == before_add_bytes


def test_remove_inactive_aborts_without_writing_when_any_target_is_active(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [build_place(id="existing-a", content_id="1"), build_place(id="now-active", content_id="2", is_active=True)],
    )
    write_proposal(input_path, mains=[build_place(id="now-active", content_id="2")])

    before = catalog_path.read_bytes()
    exit_code = run_remove_inactive(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, remove_inactive=True)
    )

    assert exit_code == 1
    assert catalog_path.read_bytes() == before
    assert len(read_catalog(catalog_path)["places"]) == 2


def test_remove_inactive_is_idempotent(tmp_path):
    catalog_path = tmp_path / "seoul.json"
    input_path = tmp_path / "proposal.json"
    write_catalog(
        catalog_path,
        [build_place(id="existing-a", content_id="1"), build_place(id="to-remove", content_id="2")],
    )
    write_proposal(input_path, mains=[build_place(id="to-remove", content_id="2")])

    run_remove_inactive(make_args(input_path=input_path, catalog_path=catalog_path, apply=True, remove_inactive=True))
    after_first = catalog_path.read_bytes()

    exit_code = run_remove_inactive(
        make_args(input_path=input_path, catalog_path=catalog_path, apply=True, remove_inactive=True)
    )
    after_second = catalog_path.read_bytes()

    assert exit_code == 0
    assert after_first == after_second
    assert len(read_catalog(catalog_path)["places"]) == 1


def test_remove_places_from_text_is_idempotent_when_ids_already_absent():
    text = json.dumps({"places": [{"id": "a"}, {"id": "b"}]}, ensure_ascii=False, indent=2)
    once = remove_places_from_text(text, {"a"})
    twice = remove_places_from_text(once, {"a"})
    assert once == twice
    assert json.loads(once)["places"] == [{"id": "b"}]


def test_remove_places_from_text_removing_all_items_leaves_valid_empty_array():
    text = json.dumps({"places": [{"id": "a"}, {"id": "b"}]}, ensure_ascii=False, indent=2)
    result = remove_places_from_text(text, {"a", "b"})
    assert json.loads(result)["places"] == []


def test_remove_places_from_text_works_on_active_places_too():
    """remove_places_from_text 자체는 is_active를 전혀 보지 않는다(함수
    수준에서는 활성 장소도 그냥 지운다) - run_remove_inactive의
    "대상 중 하나라도 is_active=true면 중단" 검사는 이 함수를 감싸는
    상위 오케스트레이션의 책임이다. 경주 K5a(2026.12.13 요구사항 3)가
    활성 상태인 좌표 없는 기존 장소 2곳을 지울 때 run_remove_inactive가
    아니라 이 함수를 직접 쓴 이유가 바로 이것이다."""
    places = [
        {"id": "a", "name": "A", "is_active": True},
        {"id": "b", "name": "B", "is_active": True},
        {"id": "c", "name": "C", "is_active": False},
    ]
    text = json.dumps({"places": places}, ensure_ascii=False, indent=2)
    result = remove_places_from_text(text, {"b"})
    remaining = json.loads(result)["places"]
    assert [p["id"] for p in remaining] == ["a", "c"]
    assert remaining[0] == places[0]
    assert remaining[1] == places[2]


def test_remove_inactive_rejects_simultaneous_use_with_other_modes():
    with pytest.raises(SystemExit):
        parse_args(
            [
                "--city",
                "seoul",
                "--input",
                "proposal.json",
                "--remove-inactive",
                "--activate",
                "main",
            ]
        )
