"""경주 구역(area) 설계를 위한 읽기 전용 도구(Gonny 경주 확장 K2a, 2026.12.11).

수집 원자료(collect_place_candidates.py --city gyeongju의 출력)와 기존
카탈로그 장소를 입력으로:
  1. 기존 구역의 중심 좌표를 구하고(사람이 확인한 매핑 파일 기반)
  2. 후보를 가까운 기존 구역에 배정하고
  3. 기존 구역에서 먼 후보를 군집화해 신규 구역을 제안하고
  4. 좌표 이상치를 찾아 보고서로 낸다.
사람이 이 보고서(report.md)와 proposal.json을 보고 구역을 확정한다(K2b).
카탈로그(destinations/*.json)·엔진 출력·도시 설정은 이 스크립트가 전혀
쓰지 않는다 - 전부 읽기만 한다.

Usage:
    python scripts/design_city_areas.py --city gyeongju
    python scripts/design_city_areas.py --city gyeongju --d-assign 10 --cluster-diameter 15
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from app.domains.rule_planner.services.travel_estimate import haversine_distance_km  # noqa: E402
from place_expansion import rules  # noqa: E402

DESTINATIONS_DIR = PROJECT_ROOT / "app" / "data" / "destinations"

# 요구사항 5 - 구역 이름 정규화(도시별). 경주 외 도시는 아직 등록하지 않고
# (그대로 통과), 필요해지면 추가한다.
AREA_NAME_NORMALIZATION_BY_CITY: dict[str, dict[str, str]] = {
    "gyeongju": {
        "시내권": "downtown",
        "불국사권": "bulguksa",
        "보문관광단지": "bomun",
        "bomun": "bomun",
    },
}

# 요구사항 4(범용) - 읍·면·동 토큰 판정. 괄호 등은 벗기고 접미사만 본다.
DONG_SUFFIXES = ("읍", "면", "동")
COORDINATE_SUSPECT_DISTANCE_KM = 8.0

# 요구사항 6 - 신규 구역 채택 최소 후보 수.
NEW_AREA_MIN_CANDIDATES = 4

# 요구사항 7 - 민감도 분석에 쓰는 고정 값(--d-assign과 별개).
SENSITIVITY_D_ASSIGN_KM = (5.0, 7.0, 10.0)

# 요구사항 6(주소 토큰 상위 3개) - 모든 주소에 공통으로 나와 이름 짓기에
# 도움이 안 되는 토큰은 뺀다.
ADDRESS_NAMING_STOPWORDS = {"경상북도", "경북", "경주시", "경주"}
_DIGITS_AND_DASH_PATTERN = re.compile(r"^[\d\-]+$")


# --- 입력 로딩 -----------------------------------------------------------------


def load_raw_candidates(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(
            f"원자료 파일이 없습니다: {path}\n"
            "먼저 `python scripts/collect_place_candidates.py --city <city>`로 수집해주세요."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def load_existing_catalog(city: str) -> list[dict]:
    path = DESTINATIONS_DIR / f"{city}.json"
    if not path.exists():
        raise SystemExit(f"카탈로그 파일이 없습니다: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload["places"]


def load_matches(path: Path) -> dict[str, dict]:
    if not path.exists():
        raise SystemExit(
            f"기존 장소 매핑 파일이 없습니다: {path}\n"
            "scripts/data/<city>_existing_matches.json을 먼저 만들어주세요(요구사항 2)."
        )
    return json.loads(path.read_text(encoding="utf-8"))


# --- 요구사항 4 - 좌표 이상치 점검(범용) ---------------------------------------


def strip_brackets(token: str) -> str:
    return token.strip("()[]{}（）［］｛｝")


def extract_dong_token(addr1: str) -> str | None:
    """addr1 토큰 중 읍·면·동으로 끝나는 첫 토큰(괄호 벗긴 뒤 판정). 도로명만
    있는 주소는 None - 그룹화 대상이 아니다."""
    for raw_token in addr1.split():
        token = strip_brackets(raw_token)
        if token.endswith(DONG_SUFFIXES):
            return token
    return None


@dataclass
class CoordinateSuspect:
    contentid: str | None
    title: str
    addr1: str
    latitude: float
    longitude: float
    dong_token: str
    group_center_latitude: float
    group_center_longitude: float
    distance_from_group_center_km: float


def detect_coordinate_suspects(
    candidates: list[dict], threshold_km: float = COORDINATE_SUSPECT_DISTANCE_KM
) -> tuple[list[CoordinateSuspect], list[dict]]:
    """읍·면·동 토큰이 같은 후보끼리 묶어 그룹 중앙 좌표를 구하고, 그룹
    중앙에서 threshold_km보다 먼 후보를 "좌표 의심"으로 뽑는다. 좌표/토큰이
    없어 그룹을 만들 수 없는 후보는 의심 여부를 판정하지 않고(그룹이 없으면
    비교 대상이 없다) 그대로 통과시킨다.

    content_id가 비어 있는(None) 후보가 여럿 있어도, index 기준으로
    추적하기 때문에 서로 다른 후보를 같은 값으로 잘못 묶어 제외하는 일이
    없다."""
    groups: dict[str, list[int]] = {}
    for index, candidate in enumerate(candidates):
        if candidate.get("latitude") is None or candidate.get("longitude") is None:
            continue
        token = extract_dong_token(candidate["addr1"])
        if token is None:
            continue
        groups.setdefault(token, []).append(index)

    suspect_indices: set[int] = set()
    suspects: list[CoordinateSuspect] = []
    for token, indices in sorted(groups.items()):
        if len(indices) < 2:
            continue
        center_lat = statistics.fmean(candidates[i]["latitude"] for i in indices)
        center_lng = statistics.fmean(candidates[i]["longitude"] for i in indices)
        for i in indices:
            candidate = candidates[i]
            distance_km = haversine_distance_km(
                candidate["latitude"], candidate["longitude"], center_lat, center_lng
            )
            if distance_km > threshold_km:
                suspect_indices.add(i)
                suspects.append(
                    CoordinateSuspect(
                        contentid=candidate.get("contentid"),
                        title=candidate["title"],
                        addr1=candidate["addr1"],
                        latitude=candidate["latitude"],
                        longitude=candidate["longitude"],
                        dong_token=token,
                        group_center_latitude=center_lat,
                        group_center_longitude=center_lng,
                        distance_from_group_center_km=distance_km,
                    )
                )

    non_suspects = [c for i, c in enumerate(candidates) if i not in suspect_indices]
    suspects.sort(key=lambda s: -s.distance_from_group_center_km)
    return suspects, non_suspects


# --- 요구사항 3 - 후보 집합(엔진과 같은 R1 + 후보끼리 중복 재사용) -------------


def build_design_candidates(non_suspect_candidates: list[dict]) -> tuple[list[dict], dict[str, int]]:
    """엔진의 rules.apply_r1_exclusions·apply_candidate_duplicate_exclusion을
    그대로 재사용한다(수정하지 않음). 도시 설정이 아직 없어
    apply_city_specific_exclusions는 쓰지 않는다 - 지금 CITY_CONFIGS["gyeongju"]
    (K1에서 추가)도 island_exclusions·sea_tour_transport_name_patterns가 둘 다
    비어 있어 이 함수를 불렀어도 결과는 같다."""
    r1_result = rules.apply_r1_exclusions(non_suspect_candidates)
    duplicate_result = rules.apply_candidate_duplicate_exclusion(r1_result.survivors)

    exclusion_counts: Counter[str] = Counter(
        e["exclusion_reason"].split(":", 1)[0] for e in r1_result.excluded
    )
    exclusion_counts["candidate_duplicate"] = len(duplicate_result.excluded)
    return duplicate_result.survivors, dict(sorted(exclusion_counts.items()))


# --- 요구사항 5 - 기존 구역 중심 ------------------------------------------------


def normalize_area_name(raw_area: str, city: str) -> str:
    mapping = AREA_NAME_NORMALIZATION_BY_CITY.get(city, {})
    return mapping.get(raw_area, raw_area)


@dataclass
class ExistingAreaCenter:
    area: str
    latitude: float | None
    longitude: float | None
    matched_place_ids: list[str] = field(default_factory=list)
    unmatched: list[dict] = field(default_factory=list)  # [{"place_id":.., "reason":..}]
    is_unstable: bool = True


def build_existing_area_centers(
    city: str,
    existing_places: list[dict],
    matches: dict[str, dict],
    raw_candidates_by_contentid: dict[str, dict],
) -> dict[str, ExistingAreaCenter]:
    """매핑된(사람이 확인한) 기존 장소의 좌표 평균으로 구역 중심을 구한다.
    카탈로그 중복 판정이나 엔진 로직과 무관 - 원자료 전체(suspect·R1 제외
    여부와 무관)에서 찾는다(사람이 이미 확인한 landmark이므로)."""
    by_normalized_area: dict[str, list[dict]] = {}
    for place in existing_places:
        normalized = normalize_area_name(place.get("area", "unknown"), city)
        by_normalized_area.setdefault(normalized, []).append(place)

    results: dict[str, ExistingAreaCenter] = {}
    for area, places in sorted(by_normalized_area.items()):
        matched_ids: list[str] = []
        matched_coords: list[tuple[float, float]] = []
        unmatched: list[dict] = []
        for place in places:
            place_id = place["id"]
            match_entry = matches.get(place_id)
            if match_entry is None:
                unmatched.append({"place_id": place_id, "reason": "매핑 파일에 없음"})
                continue
            content_id = match_entry.get("content_id")
            if content_id is None:
                unmatched.append({"place_id": place_id, "reason": match_entry.get("note") or "content_id 없음"})
                continue
            raw = raw_candidates_by_contentid.get(content_id)
            if raw is None:
                unmatched.append(
                    {"place_id": place_id, "reason": f"원자료에 contentid={content_id} 없음"}
                )
                continue
            matched_ids.append(place_id)
            matched_coords.append((raw["latitude"], raw["longitude"]))

        if matched_coords:
            lat = statistics.fmean(c[0] for c in matched_coords)
            lng = statistics.fmean(c[1] for c in matched_coords)
        else:
            lat = lng = None

        results[area] = ExistingAreaCenter(
            area=area,
            latitude=lat,
            longitude=lng,
            matched_place_ids=matched_ids,
            unmatched=unmatched,
            is_unstable=len(matched_ids) < 2,
        )
    return results


# --- 요구사항 6 - 배정 + 신규 구역 제안 ----------------------------------------


def centers_for_assignment(centers: dict[str, ExistingAreaCenter]) -> list[rules.AreaCenter]:
    """중심 좌표를 계산할 수 없는(매핑 0건) 구역은 배정 대상에서 뺀다 -
    rules.assign_area가 좌표 None을 다루지 못하므로 여기서 미리 걸러낸다."""
    return [
        rules.AreaCenter(area=center.area, latitude=center.latitude, longitude=center.longitude)
        for center in centers.values()
        if center.latitude is not None and center.longitude is not None
    ]


def assign_design_candidates(
    design_candidates: list[dict], centers: list[rules.AreaCenter], distance_threshold_km: float
) -> tuple[dict[str, list[dict]], list[dict]]:
    """rules.assign_area를 그대로 재사용한다(수정하지 않음) - 각 후보를
    가장 가까운 기존 구역 중심에 배정하되, distance_threshold_km 이내만
    배정한다. 그 밖은 미배정으로 돌려준다(신규 구역 후보 풀)."""
    assigned: dict[str, list[dict]] = {center.area: [] for center in centers}
    unassigned: list[dict] = []
    for candidate in design_candidates:
        assignment = rules.assign_area(candidate, centers, distance_threshold_km)
        if assignment.within_distance and assignment.area is not None:
            assigned[assignment.area].append(candidate)
        else:
            unassigned.append(candidate)
    return assigned, unassigned


def extract_naming_tokens(addr1: str) -> set[str]:
    """이름 짓기 참고용 주소 토큰 - 시도/시 이름, 순수 숫자(도로번호)는
    뺀다."""
    tokens: set[str] = set()
    for raw_token in addr1.split():
        token = strip_brackets(raw_token)
        if not token or token in ADDRESS_NAMING_STOPWORDS:
            continue
        if _DIGITS_AND_DASH_PATTERN.match(token):
            continue
        tokens.add(token)
    return tokens


def complete_linkage_clusters(points: list[dict], max_diameter_km: float) -> list[list[dict]]:
    """완전연결(complete linkage) 군집화 - 군집 내 모든 쌍의 거리가
    max_diameter_km 이내가 되도록, 두 군집 간 "완전연결 거리"(두 군집에서
    각각 하나씩 뽑은 모든 쌍 중 최대 거리)가 가장 작은 쌍부터 합친다. 그
    완전연결 거리가 max_diameter_km를 넘으면 더 합치지 않는다 - 매 병합이
    "합친 군집의 지름 <= max_diameter_km"를 그대로 보존한다.

    결정적(deterministic): 동률이면 먼저 찾은(인덱스가 작은) 군집 쌍을
    합친다."""
    n = len(points)
    if n == 0:
        return []

    distance_matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            d = haversine_distance_km(
                points[i]["latitude"], points[i]["longitude"], points[j]["latitude"], points[j]["longitude"]
            )
            distance_matrix[i][j] = distance_matrix[j][i] = d

    clusters: list[list[int]] = [[i] for i in range(n)]
    while True:
        best: tuple[float, int, int] | None = None
        for a in range(len(clusters)):
            for b in range(a + 1, len(clusters)):
                complete_linkage_distance = max(
                    distance_matrix[i][j] for i in clusters[a] for j in clusters[b]
                )
                if complete_linkage_distance <= max_diameter_km:
                    if best is None or complete_linkage_distance < best[0]:
                        best = (complete_linkage_distance, a, b)
        if best is None:
            break
        _, a, b = best
        merged = clusters[a] + clusters[b]
        clusters = [c for k, c in enumerate(clusters) if k not in (a, b)] + [merged]

    clusters = [sorted(c) for c in clusters]
    clusters.sort(key=lambda c: (-len(c), c[0]))
    return [[points[i] for i in c] for c in clusters]


@dataclass
class NewAreaProposal:
    slug_suggestion: str
    candidate_count: int
    center_latitude: float
    center_longitude: float
    address_token_top3: list[tuple[str, int]]
    representative_candidates: list[dict]
    nearest_existing_area: str | None
    nearest_existing_area_distance_km: float | None
    candidate_content_ids: list[str | None]


@dataclass
class Orphan:
    orphan_cluster_id: int
    contentid: str | None
    title: str
    addr1: str
    latitude: float
    longitude: float
    nearest_existing_area: str | None
    nearest_existing_area_distance_km: float | None


def _nearest_existing_area(
    lat: float, lng: float, centers: list[rules.AreaCenter]
) -> tuple[str | None, float | None]:
    if not centers:
        return None, None
    nearest = min(centers, key=lambda c: haversine_distance_km(lat, lng, c.latitude, c.longitude))
    return nearest.area, haversine_distance_km(lat, lng, nearest.latitude, nearest.longitude)


def design_new_areas(
    unassigned: list[dict],
    centers: list[rules.AreaCenter],
    cluster_diameter_km: float,
    min_candidates: int = NEW_AREA_MIN_CANDIDATES,
) -> tuple[list[NewAreaProposal], list[Orphan]]:
    clusters = complete_linkage_clusters(unassigned, cluster_diameter_km)

    proposals: list[NewAreaProposal] = []
    orphans: list[Orphan] = []
    orphan_cluster_id = 0
    for cluster in clusters:
        center_lat = statistics.fmean(c["latitude"] for c in cluster)
        center_lng = statistics.fmean(c["longitude"] for c in cluster)
        nearest_area, nearest_distance = _nearest_existing_area(center_lat, center_lng, centers)

        if len(cluster) >= min_candidates:
            token_counter: Counter[str] = Counter()
            for candidate in cluster:
                token_counter.update(extract_naming_tokens(candidate["addr1"]))
            representatives = sorted(
                cluster,
                key=lambda c: haversine_distance_km(c["latitude"], c["longitude"], center_lat, center_lng),
            )[:5]
            proposals.append(
                NewAreaProposal(
                    slug_suggestion="",  # 개수 확정 뒤 순위대로 채운다(아래).
                    candidate_count=len(cluster),
                    center_latitude=center_lat,
                    center_longitude=center_lng,
                    address_token_top3=token_counter.most_common(3),
                    representative_candidates=[
                        {"contentid": c.get("contentid"), "title": c["title"], "addr1": c["addr1"]}
                        for c in representatives
                    ],
                    nearest_existing_area=nearest_area,
                    nearest_existing_area_distance_km=nearest_distance,
                    candidate_content_ids=[c.get("contentid") for c in cluster],
                )
            )
        else:
            for candidate in cluster:
                orphan_nearest_area, orphan_nearest_distance = _nearest_existing_area(
                    candidate["latitude"], candidate["longitude"], centers
                )
                orphans.append(
                    Orphan(
                        orphan_cluster_id=orphan_cluster_id,
                        contentid=candidate.get("contentid"),
                        title=candidate["title"],
                        addr1=candidate["addr1"],
                        latitude=candidate["latitude"],
                        longitude=candidate["longitude"],
                        nearest_existing_area=orphan_nearest_area,
                        nearest_existing_area_distance_km=orphan_nearest_distance,
                    )
                )
            orphan_cluster_id += 1

    # 후보 수 내림차순으로 slug를 매긴다(가장 큰 묶음이 new-area-1) - 실제
    # 이름은 사람이 address_token_top3·representative_candidates를 참고해
    # 보고서를 보고 정한다(이 slug는 자리표시자다).
    proposals.sort(key=lambda p: -p.candidate_count)
    for index, proposal in enumerate(proposals, start=1):
        proposal.slug_suggestion = f"new-area-{index}"

    return proposals, orphans


# --- 요구사항 6(구역 간 거리 표) + 요구사항 7(민감도) --------------------------


def build_area_distance_matrix(
    centers: dict[str, ExistingAreaCenter]
) -> tuple[list[str], dict[str, dict[str, float]], list[tuple[float, str, str]]]:
    names = sorted(area for area, c in centers.items() if c.latitude is not None)
    matrix: dict[str, dict[str, float]] = {a: {} for a in names}
    pairs: list[tuple[float, str, str]] = []
    for a in names:
        for b in names:
            if a == b:
                matrix[a][b] = 0.0
                continue
            d = haversine_distance_km(
                centers[a].latitude, centers[a].longitude, centers[b].latitude, centers[b].longitude
            )
            matrix[a][b] = d
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            pairs.append((matrix[a][b], a, b))
    pairs.sort()
    return names, matrix, pairs[:3]


def compute_sensitivity_table(
    design_candidates: list[dict], centers: list[rules.AreaCenter], d_values: tuple[float, ...]
) -> dict[float, dict[str, int]]:
    table: dict[float, dict[str, int]] = {}
    for d in d_values:
        counts: dict[str, int] = {center.area: 0 for center in centers}
        counts["(미배정)"] = 0
        for candidate in design_candidates:
            assignment = rules.assign_area(candidate, centers, d)
            if assignment.within_distance and assignment.area is not None:
                counts[assignment.area] += 1
            else:
                counts["(미배정)"] += 1
        table[d] = counts
    return table


# --- 보고서 ---------------------------------------------------------------------


def _md_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return lines


def build_report_markdown(
    *,
    city: str,
    raw_path: Path,
    total_candidates: int,
    suspects: list[CoordinateSuspect],
    exclusion_counts: dict[str, int],
    design_candidate_count: int,
    centers: dict[str, ExistingAreaCenter],
    d_assign: float,
    assigned_counts: dict[str, int],
    proposals: list[NewAreaProposal],
    orphans: list[Orphan],
    area_names: list[str],
    distance_matrix: dict[str, dict[str, float]],
    nearest_pairs: list[tuple[float, str, str]],
    sensitivity: dict[float, dict[str, int]],
    cluster_diameter_km: float,
) -> str:
    lines: list[str] = []
    lines.append(f"# {city} 구역(area) 설계 보고서")
    lines.append("")
    lines.append(f"- 생성 시각: {datetime.now(timezone.utc).isoformat()}")
    lines.append(f"- 원자료: `{raw_path}`")
    lines.append(f"- D_assign(배정 거리): {d_assign}km, 군집 지름 상한: {cluster_diameter_km}km")
    lines.append("- 이 보고서는 구역 설계를 사람이 확정하기 위한 참고 자료다. 메인/대안 선정과는 무관하다.")
    lines.append("")

    lines.append("## 1. 후보 집합 산정")
    lines.append(f"- 원자료 전체 후보: {total_candidates}건")
    lines.append(f"- 좌표 의심으로 제외: {len(suspects)}건(2절)")
    lines.append("- 엔진과 같은 규칙(R1 + 후보끼리 중복)으로 제외:")
    for reason, count in exclusion_counts.items():
        lines.append(f"  - {reason}: {count}건")
    lines.append(f"- **최종 구역 설계 대상: {design_candidate_count}건**")
    lines.append("")

    lines.append("## 2. 좌표 의심 목록")
    if suspects:
        lines.extend(
            _md_table(
                ["읍면동 토큰", "이름", "content_id", "그룹 중심", "거리(km)"],
                [
                    [
                        s.dong_token,
                        s.title,
                        s.contentid or "(없음)",
                        f"{s.group_center_latitude:.4f}, {s.group_center_longitude:.4f}",
                        f"{s.distance_from_group_center_km:.1f}",
                    ]
                    for s in suspects
                ],
            )
        )
    else:
        lines.append("(없음)")
    gyerim_suspect = next((s for s in suspects if "계림숲" in s.title), None)
    if gyerim_suspect is not None:
        lines.append("")
        lines.append(
            f"- 확인: `계림숲`(content_id={gyerim_suspect.contentid})이 좌표 의심에 걸렸다 - "
            f"그룹 `{gyerim_suspect.dong_token}` 중심에서 {gyerim_suspect.distance_from_group_center_km:.1f}km."
        )
    else:
        lines.append("")
        lines.append("- 확인: `계림숲`은 이번 실행의 좌표 의심 목록에 없었다(원자료에 없거나, 좌표가 그룹 중심에서 기준 거리 이내).")
    lines.append("")

    lines.append("## 3. 기존 구역 중심")
    lines.extend(
        _md_table(
            ["구역", "매핑된 장소 수", "중심 좌표", "중심 불안정"],
            [
                [
                    area,
                    str(len(center.matched_place_ids)),
                    f"{center.latitude:.4f}, {center.longitude:.4f}" if center.latitude is not None else "(계산 불가)",
                    "예" if center.is_unstable else "아니오",
                ]
                for area, center in sorted(centers.items())
            ],
        )
    )
    lines.append("")
    lines.append("- 중심 계산에 쓴 장소:")
    for area, center in sorted(centers.items()):
        lines.append(f"  - {area}: {', '.join(center.matched_place_ids) if center.matched_place_ids else '(없음)'}")
    unmatched_any = [(area, u) for area, center in sorted(centers.items()) for u in center.unmatched]
    lines.append("- 매핑 실패/확인 필요 항목:")
    if unmatched_any:
        for area, u in unmatched_any:
            lines.append(f"  - {area} / {u['place_id']}: {u['reason']}")
    else:
        lines.append("  (없음)")
    lines.append("")

    lines.append(f"## 4. 배정 결과(D_assign={d_assign}km)")
    lines.extend(
        _md_table(
            ["구역", "배정된 후보 수"],
            [[area, str(count)] for area, count in sorted(assigned_counts.items())],
        )
    )
    lines.append("")

    lines.append("## 5. 신규 구역 제안")
    if proposals:
        for p in proposals:
            lines.append(
                f"### {p.slug_suggestion} - {p.candidate_count}곳"
            )
            lines.append(f"- 중심 좌표: {p.center_latitude:.4f}, {p.center_longitude:.4f}")
            lines.append(
                "- 주소 토큰 상위 3(이름 짓기 참고): "
                + (", ".join(f"{token}({count})" for token, count in p.address_token_top3) or "(없음)")
            )
            lines.append(
                "- 대표 후보 5곳: " + ", ".join(c["title"] for c in p.representative_candidates)
            )
            lines.append(
                f"- 가장 가까운 기존 구역: {p.nearest_existing_area or '(없음)'}"
                + (f" ({p.nearest_existing_area_distance_km:.1f}km)" if p.nearest_existing_area_distance_km is not None else "")
            )
            lines.append("")
    else:
        lines.append("(없음)")
        lines.append("")

    lines.append("## 6. 고아(orphan) 목록")
    if orphans:
        lines.extend(
            _md_table(
                ["묶음 id", "이름", "content_id", "가장 가까운 구역", "거리(km)"],
                [
                    [
                        str(o.orphan_cluster_id),
                        o.title,
                        o.contentid or "(없음)",
                        o.nearest_existing_area or "(없음)",
                        f"{o.nearest_existing_area_distance_km:.1f}" if o.nearest_existing_area_distance_km is not None else "-",
                    ]
                    for o in orphans
                ],
            )
        )
    else:
        lines.append("(없음)")
    lines.append("")

    lines.append("## 7. 구역 간 중심 거리")
    if area_names:
        lines.extend(
            _md_table(
                ["구역"] + area_names,
                [[a] + [f"{distance_matrix[a][b]:.1f}" for b in area_names] for a in area_names],
            )
        )
        lines.append("")
        lines.append("- 가장 가까운 구역 쌍 3개: " + ", ".join(f"{a}-{b}({d:.1f}km)" for d, a, b in nearest_pairs))
    else:
        lines.append("(중심을 계산할 수 있는 구역이 없음)")
    lines.append("")

    lines.append("## 8. 민감도 분석(D_assign)")
    sensitivity_areas = sorted({area for counts in sensitivity.values() for area in counts})
    lines.extend(
        _md_table(
            ["D_assign(km)"] + sensitivity_areas,
            [
                [str(d)] + [str(sensitivity[d].get(area, 0)) for area in sensitivity_areas]
                for d in sorted(sensitivity)
            ],
        )
    )
    lines.append("")

    lines.append("## proposal.json 스키마")
    lines.append("- `city`: 도시 이름")
    lines.append("- `generated_at`: 생성 시각(ISO 8601)")
    lines.append("- `d_assign_km` / `cluster_diameter_km`: 이번 실행에 쓴 값")
    lines.append("- `existing_area_centers`: {구역명: {latitude, longitude, matched_place_ids, is_unstable}}")
    lines.append(
        "- `new_area_proposals`: [{slug_suggestion, candidate_count, center, address_token_top3, "
        "representative_candidates, nearest_existing_area, nearest_existing_area_distance_km, candidate_content_ids}]"
    )
    lines.append(
        "- `orphans`: [{orphan_cluster_id, contentid, title, addr1, latitude, longitude, "
        "nearest_existing_area, nearest_existing_area_distance_km}]"
    )
    lines.append(
        "- `suspect_coordinates`: [{contentid, title, addr1, dong_token, group_center, "
        "distance_from_group_center_km}]"
    )
    lines.append("")

    return "\n".join(lines)


def build_proposal_json(
    *,
    city: str,
    d_assign: float,
    cluster_diameter_km: float,
    centers: dict[str, ExistingAreaCenter],
    proposals: list[NewAreaProposal],
    orphans: list[Orphan],
    suspects: list[CoordinateSuspect],
) -> dict:
    return {
        "city": city,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "d_assign_km": d_assign,
        "cluster_diameter_km": cluster_diameter_km,
        "existing_area_centers": {
            area: {
                "latitude": center.latitude,
                "longitude": center.longitude,
                "matched_place_ids": center.matched_place_ids,
                "is_unstable": center.is_unstable,
            }
            for area, center in centers.items()
        },
        "new_area_proposals": [
            {
                "slug_suggestion": p.slug_suggestion,
                "candidate_count": p.candidate_count,
                "center": {"latitude": p.center_latitude, "longitude": p.center_longitude},
                "address_token_top3": [[token, count] for token, count in p.address_token_top3],
                "representative_candidates": p.representative_candidates,
                "nearest_existing_area": p.nearest_existing_area,
                "nearest_existing_area_distance_km": p.nearest_existing_area_distance_km,
                "candidate_content_ids": p.candidate_content_ids,
            }
            for p in proposals
        ],
        "orphans": [
            {
                "orphan_cluster_id": o.orphan_cluster_id,
                "contentid": o.contentid,
                "title": o.title,
                "addr1": o.addr1,
                "latitude": o.latitude,
                "longitude": o.longitude,
                "nearest_existing_area": o.nearest_existing_area,
                "nearest_existing_area_distance_km": o.nearest_existing_area_distance_km,
            }
            for o in orphans
        ],
        "suspect_coordinates": [
            {
                "contentid": s.contentid,
                "title": s.title,
                "addr1": s.addr1,
                "dong_token": s.dong_token,
                "group_center": {"latitude": s.group_center_latitude, "longitude": s.group_center_longitude},
                "distance_from_group_center_km": s.distance_from_group_center_km,
            }
            for s in suspects
        ],
    }


# --- 오케스트레이션 --------------------------------------------------------------


def design_city_areas(
    city: str, raw_path: Path, matches_path: Path, d_assign: float, cluster_diameter_km: float
) -> tuple[str, dict]:
    raw_data = load_raw_candidates(raw_path)
    raw_candidates = raw_data["candidates"]
    raw_by_contentid = {c["contentid"]: c for c in raw_candidates if c.get("contentid") is not None}

    existing_places = load_existing_catalog(city)
    matches = load_matches(matches_path)

    suspects, non_suspects = detect_coordinate_suspects(raw_candidates)
    design_candidates, exclusion_counts = build_design_candidates(non_suspects)

    centers = build_existing_area_centers(city, existing_places, matches, raw_by_contentid)
    assignment_centers = centers_for_assignment(centers)

    assigned, unassigned = assign_design_candidates(design_candidates, assignment_centers, d_assign)
    assigned_counts = {area: len(items) for area, items in assigned.items()}

    proposals, orphans = design_new_areas(unassigned, assignment_centers, cluster_diameter_km)

    area_names, distance_matrix, nearest_pairs = build_area_distance_matrix(centers)
    sensitivity = compute_sensitivity_table(design_candidates, assignment_centers, SENSITIVITY_D_ASSIGN_KM)

    report = build_report_markdown(
        city=city,
        raw_path=raw_path,
        total_candidates=len(raw_candidates),
        suspects=suspects,
        exclusion_counts=exclusion_counts,
        design_candidate_count=len(design_candidates),
        centers=centers,
        d_assign=d_assign,
        assigned_counts=assigned_counts,
        proposals=proposals,
        orphans=orphans,
        area_names=area_names,
        distance_matrix=distance_matrix,
        nearest_pairs=nearest_pairs,
        sensitivity=sensitivity,
        cluster_diameter_km=cluster_diameter_km,
    )
    proposal = build_proposal_json(
        city=city,
        d_assign=d_assign,
        cluster_diameter_km=cluster_diameter_km,
        centers=centers,
        proposals=proposals,
        orphans=orphans,
        suspects=suspects,
    )
    return report, proposal


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="구역 설계를 위한 읽기 전용 도구 - report.md와 proposal.json을 만든다. 카탈로그는 바꾸지 않는다."
    )
    parser.add_argument("--city", default="gyeongju", help="대상 도시 (기본: gyeongju)")
    parser.add_argument("--raw", type=Path, default=None, help="수집 원자료 경로 (기본: local_only/reports/place_candidates_<city>_raw.json)")
    parser.add_argument("--matches", type=Path, default=None, help="기존 장소 매핑 파일 경로 (기본: scripts/data/<city>_existing_matches.json)")
    parser.add_argument("--out-dir", type=Path, default=None, help="출력 디렉터리 (기본: local_only/reports/area_design_<city>/)")
    parser.add_argument("--d-assign", type=float, default=7.0, help="배정 거리 D(km) (기본: 7.0)")
    parser.add_argument("--cluster-diameter", type=float, default=12.0, help="신규 구역 군집 지름 상한(km) (기본: 12.0)")
    return parser.parse_args(argv)


def resolve_raw_path(city: str, explicit: Path | None) -> Path:
    """(전주 J2 요구사항 1) collect_place_candidates.py 단독 실행과 같은
    기본 경로(place_candidates_<city>_raw.json)를 먼저 본다. 없으면
    collect_city.py가 예전에 쓰던 경로(local_only/reports/<city>/
    place_candidates.json - 전주 1회차 수집 결과가 이 경로에 있다)를 한
    번 더 찾아보고, 찾으면 그 경로를 쓴다는 안내를 출력한다. --raw로
    명시하면 이 자동 탐색은 건너뛴다."""
    if explicit is not None:
        return explicit
    default_path = PROJECT_ROOT / "local_only" / "reports" / f"place_candidates_{city}_raw.json"
    if default_path.exists():
        return default_path
    legacy_path = PROJECT_ROOT / "local_only" / "reports" / city / "place_candidates.json"
    if legacy_path.exists():
        print(f"기본 경로({default_path})에 파일이 없어 예전 경로를 대신 씁니다: {legacy_path}")
        return legacy_path
    return default_path


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    raw_path = resolve_raw_path(args.city, args.raw)
    matches_path = args.matches if args.matches is not None else PROJECT_ROOT / "scripts" / "data" / f"{args.city}_existing_matches.json"
    out_dir = args.out_dir if args.out_dir is not None else PROJECT_ROOT / "local_only" / "reports" / f"area_design_{args.city}"

    report, proposal = design_city_areas(args.city, raw_path, matches_path, args.d_assign, args.cluster_diameter)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.md").write_text(report + "\n", encoding="utf-8")
    (out_dir / "proposal.json").write_text(json.dumps(proposal, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"구역 설계 보고서: {out_dir / 'report.md'}")
    print(f"구역 설계 제안: {out_dir / 'proposal.json'}")
    print(f"신규 구역 제안 {len(proposal['new_area_proposals'])}개, 고아 {len(proposal['orphans'])}건, 좌표 의심 {len(proposal['suspect_coordinates'])}건")


if __name__ == "__main__":
    main()
