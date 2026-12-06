"""부산 보정 검증 (규칙서 §9) - 전용 스크립트.

엔진이 부산 raw 후보를 돌린 결과를 busan.json에 이미 반영된 "사람 승인
결과"와 contentid로 비교한다. 비교 기준(existing_places)은 현재
busan.json이 아니라 "부산 확장이 반영되기 전" 카탈로그여야 한다 - 지금
busan.json에는 이미 이번 raw 파일의 대부분(572건 중 414건)이 그 확장
결과로 들어가 있어서, 현재 카탈로그를 그대로 쓰면 거의 모든 좋은 후보가
"이미 카탈로그에 있음"(duplicate_existing) 게이트 실패로 막히고, 기존
메인 수(250)가 이미 T(108)를 넘어 새 메인 목표가 0이 되어버린다(실제로
직접 실행해서 확인한 사실 - rules.py의 T 공식 자체를 바꾸지 않고, 대신
"엔진에 뭘 입력하는가"를 이 보정 스크립트에서 바로잡는다).

"확장 전 카탈로그"는 git 커밋 758fbaf(부산 확장 장소 284곳을
destinations/busan.json에 반영한다)의 바로 이전 버전을 `git show`로
복원한다 - 네트워크 호출이 아니라 이 저장소 자체의 git 기록만 읽는다.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from place_expansion import engine  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
PRE_EXPANSION_COMMIT = "758fbaf"
PRE_EXPANSION_CATALOG_GIT_PATH = "Gonny_Backend/app/data/destinations/busan.json"

MAIN_RECALL_THRESHOLD = 0.7
FALSE_INCLUSION_THRESHOLD = 0.15
PRECISION_STRICT_THRESHOLD = 0.8


def load_pre_expansion_catalog() -> dict:
    result = subprocess.run(
        ["git", "show", f"{PRE_EXPANSION_COMMIT}~1:{PRE_EXPANSION_CATALOG_GIT_PATH}"],
        cwd=REPO_ROOT, capture_output=True, check=True,
    )
    return json.loads(result.stdout.decode("utf-8"))


def build_human_ground_truth(current_catalog: dict, pre_expansion_ids: set[str]) -> dict[str, str]:
    """contentid -> "main"|"alternate". original-80(확장 전부터 있던 장소,
    content_id 유무와 무관하게 id로 구분)과 mvp_tier="core"(식당 등 이
    엔진 범위 밖)는 둘 다 제외한다."""
    ground_truth: dict[str, str] = {}
    for place in current_catalog["places"]:
        if place["id"] in pre_expansion_ids:
            continue
        content_id = place.get("content_id")
        if not content_id:
            continue
        tier = place.get("mvp_tier")
        if tier == "core":
            continue
        ground_truth[content_id] = "alternate" if tier == "alternate" else "main"
    return ground_truth


def build_engine_tier_map(result: engine.EngineResult) -> dict[str, str]:
    tier_map: dict[str, str] = {}
    for record in result.mains:
        tier_map[record["contentid"]] = "main"
    for record in result.alternates:
        tier_map[record["contentid"]] = "alternate"
    for record in result.rejected:
        tier_map[record["contentid"]] = "excluded"
    for record in result.r1_excluded:
        tier_map[record["contentid"]] = "excluded"
    for record in result.duplicate_excluded:
        tier_map[record["contentid"]] = "excluded"
    for record in result.override_force_excluded:
        tier_map[record["contentid"]] = "excluded"
    return tier_map


def build_reason_map(result: engine.EngineResult) -> dict[str, str]:
    reason_map: dict[str, str] = {}
    for record in result.mains + result.alternates:
        reason_map[record["contentid"]] = record.get("tier_reason") or "ok"
    for record in result.rejected + result.r1_excluded + result.duplicate_excluded + result.override_force_excluded:
        reason_map[record["contentid"]] = record.get("exclusion_reason") or record.get("tier_reason") or "unknown"
    return reason_map


def compute_precision_metrics(
    *,
    engine_main_ids: set[str],
    human_main_ids: set[str],
    human_approved_ids: set[str],
    new_main_target: int,
) -> dict:
    """정밀도·상한 대비 재현율 지표(요구사항 1) - run_calibration과 분리해
    둬서 git/파일 접근 없이 단위 테스트할 수 있다.

    - precision_strict_legacy_v1: 엔진 메인 중 사람 메인 비율(분모에 "사람
      판정 없음" 항목도 섞인 옛 정의 - 과거 보고 비교용으로만 남긴다).
    - precision_strict_v2(기본): "사람 판정이 있는"(human_approved_ids,
      즉 사람이 명시적으로 main 또는 alternate로 판정한) 엔진 메인만 분모로
      쓴다. "사람 판정 없음"으로 엔진 메인이 된 항목은 분모·분자 어디에도
      넣지 않고 engine_main_no_human_data로만 돌려준다.
    - main_recall_capped: (엔진 메인 ∩ 사람 메인) / min(신규 메인 목표,
      사람 메인 수).
    """
    main_intersection = engine_main_ids & human_main_ids

    precision_strict_legacy_v1 = (
        len(main_intersection) / len(engine_main_ids) if engine_main_ids else None
    )
    recall_denominator = min(new_main_target, len(human_main_ids))
    main_recall_capped = (
        len(main_intersection) / recall_denominator if recall_denominator > 0 else None
    )

    engine_main_with_verdict = engine_main_ids & human_approved_ids
    engine_main_no_human_data = engine_main_ids - human_approved_ids
    precision_strict_v2 = (
        len(engine_main_with_verdict & human_main_ids) / len(engine_main_with_verdict)
        if engine_main_with_verdict else None
    )

    return {
        "precision_strict_legacy_v1": precision_strict_legacy_v1,
        "precision_strict_v2": precision_strict_v2,
        "main_recall_capped": main_recall_capped,
        "main_recall_capped_denominator": recall_denominator,
        "engine_main_no_human_data": engine_main_no_human_data,
    }


def run_calibration(raw_path: Path) -> dict:
    raw_data = engine.load_raw_candidates(raw_path)
    pre_expansion_catalog = load_pre_expansion_catalog()
    pre_expansion_ids = {p["id"] for p in pre_expansion_catalog["places"]}

    result = engine.run_engine("busan", raw_data, pre_expansion_catalog)

    current_catalog = engine.load_existing_catalog("busan")
    ground_truth = build_human_ground_truth(current_catalog, pre_expansion_ids)
    engine_tiers = build_engine_tier_map(result)
    reasons = build_reason_map(result)
    titles = {c["contentid"]: c["title"] for c in raw_data["candidates"]}

    human_main_ids = {cid for cid, tier in ground_truth.items() if tier == "main"}
    human_alternate_ids = {cid for cid, tier in ground_truth.items() if tier == "alternate"}
    human_approved_ids = human_main_ids | human_alternate_ids
    human_excluded_ids = {cid for cid in titles if cid not in human_approved_ids}

    def engine_included(cid: str) -> bool:
        return engine_tiers.get(cid) in ("main", "alternate")

    main_recall = (
        sum(1 for cid in human_main_ids if engine_included(cid)) / len(human_main_ids)
        if human_main_ids else None
    )
    alternate_only_inclusion_rate = (
        sum(1 for cid in human_alternate_ids if engine_included(cid)) / len(human_alternate_ids)
        if human_alternate_ids else None
    )
    false_inclusion_rate = (
        sum(1 for cid in human_excluded_ids if engine_tiers.get(cid) == "main") / len(human_excluded_ids)
        if human_excluded_ids else None
    )

    mismatches = [
        {
            "contentid": cid,
            "title": titles.get(cid, "?"),
            "human_tier": human_tier,
            "engine_tier": engine_tiers.get(cid, "unknown"),
            "reason_code": reasons.get(cid, "unknown"),
        }
        for cid, human_tier in ground_truth.items()
        if engine_tiers.get(cid, "unknown") != human_tier
    ]
    mismatches.sort(key=lambda m: m["contentid"])
    top_mismatches = mismatches[:20]

    engine_main_ids = {cid for cid, tier in engine_tiers.items() if tier == "main"}
    precision_metrics = compute_precision_metrics(
        engine_main_ids=engine_main_ids,
        human_main_ids=human_main_ids,
        human_approved_ids=human_approved_ids,
        new_main_target=result.new_main_target,
    )
    precision_strict = precision_metrics["precision_strict_legacy_v1"]
    precision_strict_v2 = precision_metrics["precision_strict_v2"]
    main_recall_capped = precision_metrics["main_recall_capped"]
    engine_main_no_human_data = precision_metrics["engine_main_no_human_data"]

    false_inclusions = [
        {
            "contentid": cid,
            "title": titles.get(cid, "?"),
            "human_tier": ground_truth.get(cid, "excluded_or_no_human_data"),
        }
        for cid in sorted(engine_main_ids - human_main_ids)
    ]
    misses = [
        {
            "contentid": cid,
            "title": titles.get(cid, "?"),
            "engine_tier": engine_tiers.get(cid, "unknown"),
            "reason_code": reasons.get(cid, "unknown"),
        }
        for cid in sorted(human_main_ids - engine_main_ids)
    ]
    no_human_data_mains = [
        {"contentid": cid, "title": titles.get(cid, "?")}
        for cid in sorted(engine_main_no_human_data)
    ]

    return {
        "total_candidates": len(titles),
        "human_main_count": len(human_main_ids),
        "human_alternate_count": len(human_alternate_ids),
        "human_excluded_count": len(human_excluded_ids),
        "engine_main_count": len(result.mains),
        "engine_alternate_count": len(result.alternates),
        "engine_rejected_count": len(result.rejected),
        "new_main_target": result.new_main_target,
        "alternate_cap": result.alternate_cap,
        "gate_passed": result.gate_passed,
        "gate_failure_count": len(result.gate_failures),
        "main_recall": main_recall,
        "alternate_only_inclusion_rate": alternate_only_inclusion_rate,
        "false_inclusion_rate": false_inclusion_rate,
        "main_recall_meets_threshold": (main_recall is not None and main_recall >= MAIN_RECALL_THRESHOLD),
        "false_inclusion_meets_threshold": (false_inclusion_rate is not None and false_inclusion_rate <= FALSE_INCLUSION_THRESHOLD),
        "mismatch_count": len(mismatches),
        "top_mismatches": top_mismatches,
        # 기본 지표(요구사항 1) - "사람 판정이 있는 항목"만 분모로 쓴 정밀도.
        "precision_strict": precision_strict_v2,
        "precision_strict_meets_threshold": (
            precision_strict_v2 is not None and precision_strict_v2 >= PRECISION_STRICT_THRESHOLD
        ),
        "no_human_data_main_count": len(no_human_data_mains),
        "no_human_data_mains": no_human_data_mains,
        # 레거시(v1) - "사람 판정 없음"까지 분모에 섞인 옛 정의. 과거 보고와
        # 비교할 때만 참고한다.
        "precision_strict_legacy_v1": precision_strict,
        "main_recall_capped": main_recall_capped,
        "main_recall_capped_denominator": precision_metrics["main_recall_capped_denominator"],
        "false_inclusion_count": len(false_inclusions),
        "false_inclusions_top10": false_inclusions[:10],
        "miss_count": len(misses),
        "misses_top10": misses[:10],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="부산 보정 검증 (규칙서 §9)")
    parser.add_argument("--input", default="local_only/reports/place_candidates_busan_raw.json")
    args = parser.parse_args()

    raw_path = Path(args.input)
    if not raw_path.is_absolute():
        raw_path = Path(__file__).resolve().parents[1] / raw_path
    report = run_calibration(raw_path)
    json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
