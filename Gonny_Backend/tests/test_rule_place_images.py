from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.domains.rule_planner.services.place_images import load_city_place_images, resolve_place_image


# --- load_city_place_images() -----------------------------------------


def test_load_city_place_images_returns_empty_dict_for_unknown_city() -> None:
    assert load_city_place_images("nonexistent-city") == {}


def test_load_city_place_images_reads_real_seoul_data() -> None:
    # scripts/fetch_place_images.py로 실제 수집한 데이터 - gyeongbokgung은
    # B-1 실측(docs/place_images.md)에서도 Type1(kogl1)로 확인된 장소다.
    images = load_city_place_images("seoul")

    assert "gyeongbokgung" in images
    entry = images["gyeongbokgung"]
    assert entry["url"].startswith("https://")
    assert entry["license"] in ("kogl1", "kogl3")


# --- resolve_place_image() ---------------------------------------------


def test_resolve_place_image_returns_none_when_place_id_missing() -> None:
    assert resolve_place_image({}, "no-such-place") is None


def test_resolve_place_image_builds_model_from_a_valid_entry() -> None:
    place_images = {"alpha": {"url": "https://tong.visitkorea.or.kr/alpha.jpg", "license": "kogl3"}}

    image = resolve_place_image(place_images, "alpha")

    assert image is not None
    assert image.url == "https://tong.visitkorea.or.kr/alpha.jpg"
    assert image.license == "kogl3"
    assert image.source == "한국관광공사"


def test_resolve_place_image_returns_none_when_license_is_not_kogl1_or_kogl3() -> None:
    # 수집 스크립트는 1/3유형이 아니면 저장하지 않지만, 응답 필드는
    # 데이터 파일의 모양을 무조건 신뢰하지 않는다(방어적 검사).
    place_images = {"alpha": {"url": "https://tong.visitkorea.or.kr/alpha.jpg", "license": "Type2"}}

    assert resolve_place_image(place_images, "alpha") is None


def test_resolve_place_image_returns_none_when_url_missing() -> None:
    place_images = {"alpha": {"license": "kogl1"}}

    assert resolve_place_image(place_images, "alpha") is None
