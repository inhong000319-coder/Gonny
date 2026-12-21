from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

# On Windows, stdout defaults to the console codepage (cp949) rather than
# UTF-8 when redirected to a file, corrupting Korean output. Force UTF-8
# explicitly so `python fetch_place_images.py > log.txt` is readable.
sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.settings import Settings
from app.services.external_clients import TOUR_API_ADDRESS_PREFIX_BY_CITY, TourApiClient

DESTINATIONS_DIR = PROJECT_ROOT / "app" / "data" / "destinations"
OUTPUT_DIR = PROJECT_ROOT / "app" / "data" / "place_images"
ENV_FILE = REPO_ROOT / ".env"
REQUEST_INTERVAL_SECONDS = 0.2  # be polite to the public API rate limit
MAX_RETRIES_ON_API_ERROR = 3
RETRY_BACKOFF_SECONDS = 2.0

# docs/place_images.md(B-1 실측)에서 확인한 매핑 - cpyrhtDivCd의 실제 TourAPI
# 값("Type1")을 과제 스펙이 쓰는 내부 저장 표기("kogl1")로 바꾼다. 1유형
# (출처표시, 변형 허용)만 쓴다 - 2026-12-03 결정으로 3유형은 제외했다
# (3유형은 변형이 허용되지 않아 object-fit: cover 크롭조차 문제가 될 수
# 있음). 1유형이 아니거나 필드 자체가 없으면 그 이미지는 쓰지 않는다.
LICENSE_BY_CPYRHT_DIV_CD = {"Type1": "kogl1"}

# 이 스크립트가 처리할 도시 목록(경주 K4a 요구사항 7, 2026.12.12) -
# TOUR_API_ADDRESS_PREFIX_BY_CITY(서울·부산·제주만 있음)를 그대로 순회
# 대상으로 쓰면 그 사전을 같이 쓰는 scripts/fetch_place_coordinates.py·
# scripts/fetch_place_operating_hours.py도 똑같이 경주까지 켜져 버린다
# (이번 요구사항은 이 파일만 대상). 그래서 이 파일만의 도시 목록을
# 따로 둔다. fetch_images_for_city는 content_id로만 TourAPI를 호출해
# TOUR_API_ADDRESS_PREFIX_BY_CITY의 값(주소 접두어)을 쓰지 않으므로,
# 경주 주소 접두어가 그 사전에 없어도 문제가 되지 않는다.
CITIES = (*TOUR_API_ADDRESS_PREFIX_BY_CITY, "gyeongju", "jeonju")


def load_tour_api_key_from_env_file() -> str | None:
    """Scripts don't run through docker-compose's env_file loading, so read
    TOUR_API_KEY out of the repo-root .env directly. This is a one-off
    bootstrap for this script only - not a general dotenv loader."""
    if not ENV_FILE.exists():
        return None
    match = re.search(r"^TOUR_API_KEY=(.*)$", ENV_FILE.read_text(encoding="utf-8"), re.MULTILINE)
    return match.group(1).strip() or None if match else None


def to_https(url: str) -> str:
    if url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url


def load_city_places(city: str) -> list[dict]:
    path = DESTINATIONS_DIR / f"{city}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload["places"]


def load_json_dict(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_json_list(path: Path) -> list:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


class QuotaExceeded(Exception):
    pass


def pick_licensed_image_from_list(images: list[dict]) -> dict | None:
    """detailImage2가 돌려준 이미지 목록을 순서대로 보며, cpyrhtDivCd가
    1·3유형인 첫 이미지를 고른다. 각 이미지는 자기 cpyrhtDivCd를 따로
    갖고 있어 detailCommon2의 대표 이미지 유형과 다를 수 있다(성산일출봉
    실측 사례, docs/place_images.md) - 그래서 이미지 단위로 개별 검사한다."""
    for image in images:
        license_code = LICENSE_BY_CPYRHT_DIV_CD.get(image.get("cpyrhtDivCd"))
        url = image.get("originimgurl") or image.get("smallimageurl")
        if license_code and url:
            return {"url": to_https(url), "license": license_code}
    return None


def fetch_licensed_image_with_retry(client: TourApiClient, content_id: str) -> tuple[dict | None, str]:
    """Returns ({"url", "license"}, "ok") | (None, "no_license") |
    (None, "quota_exceeded"). Retries only on "api_error" (transient
    network/HTTP/parse failure, same convention as
    scripts/fetch_place_coordinates.py) - a real "no_license" result is
    never retried."""
    images: list[dict] | None = None
    image_status = "api_error"
    for attempt in range(MAX_RETRIES_ON_API_ERROR):
        images, image_status = client.fetch_detail_image2(content_id)
        if image_status != "api_error":
            break
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))

    if image_status == "quota_exceeded":
        return None, "quota_exceeded"

    if image_status == "ok" and images:
        picked = pick_licensed_image_from_list(images)
        if picked:
            return picked, "ok"

    # detailImage2가 빈 목록이거나(또는 반복된 api_error), 있는 이미지
    # 전부 1·3유형이 아니면 detailCommon2의 대표 이미지로 폴백한다.
    time.sleep(REQUEST_INTERVAL_SECONDS)
    common_item: dict | None = None
    common_status = "api_error"
    for attempt in range(MAX_RETRIES_ON_API_ERROR):
        common_item, common_status = client.fetch_detail_common2(content_id)
        if common_status != "api_error":
            break
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))

    if common_status == "quota_exceeded":
        return None, "quota_exceeded"

    if common_status == "ok" and common_item:
        license_code = LICENSE_BY_CPYRHT_DIV_CD.get(common_item.get("cpyrhtDivCd"))
        url = common_item.get("firstimage") or common_item.get("firstimage2")
        if license_code and url:
            return {"url": to_https(url), "license": license_code}, "ok"

    return None, "no_license"


def fetch_images_for_city(client: TourApiClient, city: str) -> dict:
    """place_id별 커버리지 요약을 돌려준다. content_id가 없는 장소는
    대상에서 애초에 뺀다(이름 추측 연결 금지 - 과제 constraint).
    기존 app/data/place_images/{city}.json(이미 받은 이미지)과
    {city}.skipped.json(라이선스 없음으로 이미 확정된 place_id)을 먼저
    읽어 재시작 시 건너뛴다.

    2026-12-03 1유형 전환: 기존에 "kogl3"로 저장된 항목은 이미 받은
    것으로 치지 않는다 - 1유형 대체 사진을 다시 찾아야 하므로 재조회
    대상에 포함시킨다(기존 "kogl1" 항목만 재조회를 건너뛴다). 재조회
    결과 1유형을 못 찾으면 그 장소는 결과에서 빼고 skipped로 옮긴다."""
    output_path = OUTPUT_DIR / f"{city}.json"
    skipped_path = OUTPUT_DIR / f"{city}.skipped.json"
    images_by_place_id = load_json_dict(output_path)
    skipped_place_ids = set(load_json_list(skipped_path))

    places = load_city_places(city)
    eligible = [p for p in places if p.get("content_id")]
    # 우선순위 높은 장소를 먼저 처리한다 - 하루 호출 한도에 걸려
    # 중간에 멈추더라도 더 중요한 장소가 먼저 확보되게 한다.
    eligible.sort(key=lambda p: -p.get("priority", 0))

    quota_hit = False
    for place in eligible:
        place_id = place["id"]
        existing = images_by_place_id.get(place_id)
        already_kogl1 = existing is not None and existing.get("license") == "kogl1"
        if already_kogl1 or place_id in skipped_place_ids:
            continue

        result, status = fetch_licensed_image_with_retry(client, place["content_id"])
        time.sleep(REQUEST_INTERVAL_SECONDS)

        if status == "quota_exceeded":
            print(f"  [{city}] {place_id}: 호출 한도 초과 - 지금까지 결과를 저장하고 중단한다.")
            quota_hit = True
            break
        if status == "ok" and result:
            images_by_place_id[place_id] = result
            save_json(output_path, images_by_place_id)
        else:
            # 1유형을 못 찾았다 - 기존에 kogl3로 들어 있었다면 빼고 skipped로 옮긴다.
            if existing is not None:
                images_by_place_id.pop(place_id, None)
                save_json(output_path, images_by_place_id)
            skipped_place_ids.add(place_id)
            save_json(skipped_path, sorted(skipped_place_ids))

    without_content_id = len(places) - len(eligible)
    high_priority_eligible = [p for p in eligible if p.get("priority", 0) >= 8]
    high_priority_resolved = sum(1 for p in high_priority_eligible if p["id"] in images_by_place_id)
    remaining_non_kogl1 = sum(1 for entry in images_by_place_id.values() if entry.get("license") != "kogl1")

    return {
        "city": city,
        "total": len(places),
        "without_content_id": without_content_id,
        "eligible": len(eligible),
        "resolved": len(images_by_place_id),
        "skipped_no_license": len(skipped_place_ids),
        "high_priority_eligible": len(high_priority_eligible),
        "high_priority_resolved": high_priority_resolved,
        "quota_hit": quota_hit,
        # 한도에 걸려 재조회를 못 끝낸 경우에만 0보다 커야 한다 - 로더가
        # kogl1이 아닌 항목은 어차피 응답에서 거르지만(방어선), 수집
        # 결과 자체는 이어서 완전히 재조회해야 한다는 신호로 남긴다.
        "remaining_non_kogl1": remaining_non_kogl1,
    }


def main() -> None:
    api_key = load_tour_api_key_from_env_file()
    if not api_key:
        print("TOUR_API_KEY not found in .env - aborting without touching any files.")
        return

    settings = Settings(tour_api_key=api_key)
    client = TourApiClient(settings)

    summaries = []
    for city in CITIES:
        print(f"{city} 처리 중...")
        summary = fetch_images_for_city(client, city)
        summaries.append(summary)
        print(
            f"{city}: {summary['resolved']}/{summary['eligible']} resolved "
            f"(content_id 없음 {summary['without_content_id']}곳 제외, "
            f"라이선스 없어 제외 {summary['skipped_no_license']}곳)"
        )
        if summary["quota_hit"]:
            print("호출 한도에 걸려 나머지 도시는 처리하지 않았다 - 다음 실행 시 이미 받은 항목은 건너뛴다.")
            break

    print("\n도시·우선순위별 커버리지(전부 1유형 기준):")
    print(
        f"{'city':8} {'전체':>6} {'대상(content_id)':>16} {'확보(kogl1)':>12} "
        f"{'우선순위>=8 대상':>16} {'우선순위>=8 확보':>16} {'재조회 남음':>10}"
    )
    for s in summaries:
        print(
            f"{s['city']:8} {s['total']:>6} {s['eligible']:>16} {s['resolved']:>12} "
            f"{s['high_priority_eligible']:>16} {s['high_priority_resolved']:>16} {s['remaining_non_kogl1']:>10}"
        )


if __name__ == "__main__":
    main()
