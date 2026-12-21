from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fetch_place_images as fpi  # noqa: E402


# --- CITIES(경주 K4a 요구사항 7) ---------------------------------------------


def test_cities_includes_gyeongju_without_changing_existing_order() -> None:
    assert fpi.CITIES == ("seoul", "busan", "jeju", "gyeongju", "jeonju")
    # TOUR_API_ADDRESS_PREFIX_BY_CITY(서울·부산·제주만 있음)는 건드리지
    # 않았다 - fetch_place_coordinates.py·fetch_place_operating_hours.py가
    # 같은 사전을 써서, 거기까지 경주가 켜지면 이번 요구사항(이 파일만
    # 대상) 범위를 벗어난다.
    assert "gyeongju" not in fpi.TOUR_API_ADDRESS_PREFIX_BY_CITY


# --- fake TourApiClient (no network) ----------------------------------------


class FakeTourApiClient:
    """detail_image_by_content_id / detail_common_by_content_id:
    {content_id: (items_or_item, status)} - fetch_images_for_city 쪽
    테스트에서 쓴다. 둘 다 없는 content_id는 ("api_error" 아님) 그냥
    빈/None으로 취급해 무한 재시도를 피한다."""

    def __init__(self, detail_image_by_content_id=None, detail_common_by_content_id=None):
        self.detail_image_by_content_id = detail_image_by_content_id or {}
        self.detail_common_by_content_id = detail_common_by_content_id or {}
        self.image_calls: list[str] = []
        self.common_calls: list[str] = []

    def fetch_detail_image2(self, content_id: str):
        self.image_calls.append(content_id)
        return self.detail_image_by_content_id.get(content_id, ([], "ok"))

    def fetch_detail_common2(self, content_id: str):
        self.common_calls.append(content_id)
        return self.detail_common_by_content_id.get(content_id, (None, "ok"))


# --- pick_licensed_image_from_list() ----------------------------------------


def test_pick_licensed_image_from_list_skips_a_leading_type3_and_picks_the_later_type1() -> None:
    images = [
        {"originimgurl": "https://tong.visitkorea.or.kr/type3.jpg", "cpyrhtDivCd": "Type3"},
        {"originimgurl": "https://tong.visitkorea.or.kr/type1.jpg", "cpyrhtDivCd": "Type1"},
    ]

    picked = fpi.pick_licensed_image_from_list(images)

    assert picked == {"url": "https://tong.visitkorea.or.kr/type1.jpg", "license": "kogl1"}


def test_pick_licensed_image_from_list_returns_none_when_only_type3_present() -> None:
    images = [{"originimgurl": "https://tong.visitkorea.or.kr/type3.jpg", "cpyrhtDivCd": "Type3"}]

    assert fpi.pick_licensed_image_from_list(images) is None


# --- fetch_licensed_image_with_retry() --------------------------------------


def test_fetch_licensed_image_with_retry_falls_back_to_detail_common2_type1() -> None:
    client = FakeTourApiClient(
        detail_image_by_content_id={"1": ([], "ok")},
        detail_common_by_content_id={"1": ({"firstimage": "https://tong.visitkorea.or.kr/common.jpg", "cpyrhtDivCd": "Type1"}, "ok")},
    )

    result, status = fpi.fetch_licensed_image_with_retry(client, "1")

    assert status == "ok"
    assert result == {"url": "https://tong.visitkorea.or.kr/common.jpg", "license": "kogl1"}


def test_fetch_licensed_image_with_retry_no_license_when_only_type3_everywhere() -> None:
    client = FakeTourApiClient(
        detail_image_by_content_id={"1": ([{"originimgurl": "https://tong.visitkorea.or.kr/a.jpg", "cpyrhtDivCd": "Type3"}], "ok")},
        detail_common_by_content_id={"1": ({"firstimage": "https://tong.visitkorea.or.kr/common.jpg", "cpyrhtDivCd": "Type3"}, "ok")},
    )

    result, status = fpi.fetch_licensed_image_with_retry(client, "1")

    assert result is None
    assert status == "no_license"


# --- fetch_images_for_city(): kogl3 재조회 ------------------------------------


def _write_destinations(tmp_path: Path, city: str, places: list[dict]) -> None:
    destinations_dir = tmp_path / "destinations"
    destinations_dir.mkdir(parents=True, exist_ok=True)
    (destinations_dir / f"{city}.json").write_text(json.dumps({"places": places}), encoding="utf-8")


def test_fetch_images_for_city_rechecks_existing_kogl3_and_replaces_with_kogl1(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(fpi, "DESTINATIONS_DIR", tmp_path / "destinations")
    output_dir = tmp_path / "place_images"
    monkeypatch.setattr(fpi, "OUTPUT_DIR", output_dir)
    _write_destinations(tmp_path, "testcity", [{"id": "alpha", "content_id": "1", "priority": 10}])
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "testcity.json").write_text(
        json.dumps({"alpha": {"url": "https://tong.visitkorea.or.kr/old-type3.jpg", "license": "kogl3"}}),
        encoding="utf-8",
    )

    client = FakeTourApiClient(
        detail_image_by_content_id={
            "1": ([{"originimgurl": "https://tong.visitkorea.or.kr/new-type1.jpg", "cpyrhtDivCd": "Type1"}], "ok")
        }
    )

    summary = fpi.fetch_images_for_city(client, "testcity")

    assert client.image_calls == ["1"], "기존 kogl3 항목은 재조회 대상이라 실제로 다시 호출돼야 한다"
    saved = json.loads((output_dir / "testcity.json").read_text(encoding="utf-8"))
    assert saved == {"alpha": {"url": "https://tong.visitkorea.or.kr/new-type1.jpg", "license": "kogl1"}}
    assert summary["remaining_non_kogl1"] == 0


def test_fetch_images_for_city_moves_unreplaceable_kogl3_to_skipped(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(fpi, "DESTINATIONS_DIR", tmp_path / "destinations")
    output_dir = tmp_path / "place_images"
    monkeypatch.setattr(fpi, "OUTPUT_DIR", output_dir)
    _write_destinations(tmp_path, "testcity", [{"id": "alpha", "content_id": "1", "priority": 10}])
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "testcity.json").write_text(
        json.dumps({"alpha": {"url": "https://tong.visitkorea.or.kr/old-type3.jpg", "license": "kogl3"}}),
        encoding="utf-8",
    )

    # 1유형을 어디서도 찾지 못하는 상황(detailImage2도 detailCommon2도 Type3뿐).
    client = FakeTourApiClient(
        detail_image_by_content_id={
            "1": ([{"originimgurl": "https://tong.visitkorea.or.kr/a.jpg", "cpyrhtDivCd": "Type3"}], "ok")
        },
        detail_common_by_content_id={"1": ({"firstimage": "https://tong.visitkorea.or.kr/a.jpg", "cpyrhtDivCd": "Type3"}, "ok")},
    )

    summary = fpi.fetch_images_for_city(client, "testcity")

    saved = json.loads((output_dir / "testcity.json").read_text(encoding="utf-8"))
    assert "alpha" not in saved, "1유형을 못 찾았으니 결과에서 빠져야 한다"
    skipped = json.loads((output_dir / "testcity.skipped.json").read_text(encoding="utf-8"))
    assert skipped == ["alpha"]
    assert summary["resolved"] == 0
    assert summary["skipped_no_license"] == 1


def test_fetch_images_for_city_never_refetches_an_already_kogl1_entry(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(fpi, "DESTINATIONS_DIR", tmp_path / "destinations")
    output_dir = tmp_path / "place_images"
    monkeypatch.setattr(fpi, "OUTPUT_DIR", output_dir)
    _write_destinations(tmp_path, "testcity", [{"id": "alpha", "content_id": "1", "priority": 10}])
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "testcity.json").write_text(
        json.dumps({"alpha": {"url": "https://tong.visitkorea.or.kr/already-kogl1.jpg", "license": "kogl1"}}),
        encoding="utf-8",
    )

    client = FakeTourApiClient()

    fpi.fetch_images_for_city(client, "testcity")

    assert client.image_calls == [], "이미 kogl1인 항목은 다시 호출하지 않아야 한다"
