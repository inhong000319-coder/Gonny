"""Loads place photos collected OFFLINE by scripts/fetch_place_images.py
(TourAPI detailImage2/detailCommon2, read-only - see docs/place_images.md).
Never calls TourAPI itself - this module only reads the JSON files that
script already wrote to app/data/place_images/{city}.json."""
from __future__ import annotations

import json
from pathlib import Path

from app.domains.rule_planner.schemas import RulePlaceImage

PLACE_IMAGES_DIR = Path(__file__).resolve().parents[4] / "app" / "data" / "place_images"

_VALID_LICENSES = {"kogl1", "kogl3"}


def load_city_place_images(city: str) -> dict[str, dict]:
    """Best-effort {place_id: {"url": str, "license": "kogl1"|"kogl3"}}
    load of app/data/place_images/{city}.json. Returns {} if the file
    doesn't exist (a city outside the 3 covered so far) or fails to
    parse - callers should treat that as "no photo available", never an
    error (same contract as accommodation_scoring.load_city_accommodations)."""
    path = PLACE_IMAGES_DIR / f"{city}.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def resolve_place_image(place_images: dict[str, dict], place_id: str) -> RulePlaceImage | None:
    """None whenever place_id has no entry, or the entry is missing a url
    or carries a license code outside kogl1/kogl3 (defensive - the
    collection script itself never writes anything else, but a response
    field should never trust a data file's shape blindly)."""
    entry = place_images.get(place_id)
    if not entry:
        return None
    url = entry.get("url")
    license_code = entry.get("license")
    if not url or license_code not in _VALID_LICENSES:
        return None
    return RulePlaceImage(url=url, license=license_code)
