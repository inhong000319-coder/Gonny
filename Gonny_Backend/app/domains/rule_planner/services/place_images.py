"""Loads place photos collected OFFLINE by scripts/fetch_place_images.py
(TourAPI detailImage2/detailCommon2, read-only - see docs/place_images.md).
Never calls TourAPI itself - this module only reads the JSON files that
script already wrote to app/data/place_images/{city}.json."""
from __future__ import annotations

import json
from pathlib import Path

from app.domains.rule_planner.schemas import RulePlaceImage

PLACE_IMAGES_DIR = Path(__file__).resolve().parents[4] / "app" / "data" / "place_images"

# 2026-12-03 결정: 공공누리 1유형(출처표시, 변형 허용)만 쓴다 - 3유형은
# 제외했다. 수집 스크립트(scripts/fetch_place_images.py)는 이제 kogl1만
# 저장하지만, 전환 전에 모아둔 kogl3가 데이터 파일에 아직 남아 있을 수
# 있어(재조회가 한도에 걸려 끝까지 못 갔을 때) 이 방어선이 걸러낸다.
_VALID_LICENSES = {"kogl1"}


def load_city_place_images(city: str) -> dict[str, dict]:
    """Best-effort {place_id: {"url": str, "license": "kogl1"}} load of
    app/data/place_images/{city}.json. Returns {} if the file doesn't
    exist (a city outside the 3 covered so far) or fails to parse -
    callers should treat that as "no photo available", never an error
    (same contract as accommodation_scoring.load_city_accommodations)."""
    path = PLACE_IMAGES_DIR / f"{city}.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def resolve_place_image(place_images: dict[str, dict], place_id: str) -> RulePlaceImage | None:
    """None whenever place_id has no entry, or the entry is missing a url
    or carries a license code outside kogl1 (defensive - the collection
    script itself never writes anything else, but a response field should
    never trust a data file's shape blindly; this is also what keeps a
    leftover kogl3 entry - e.g. from before the 2026-12-03 1유형 전환,
    not yet re-checked - out of every response)."""
    entry = place_images.get(place_id)
    if not entry:
        return None
    url = entry.get("url")
    license_code = entry.get("license")
    if not url or license_code not in _VALID_LICENSES:
        return None
    return RulePlaceImage(url=url, license=license_code)
