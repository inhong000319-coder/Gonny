"""결정 CSV·요약 보고서(md) 작성 (규칙서 §5) - engine.EngineResult만 입력으로
받는다. 게이트 실패 시에는 CLI가 이 모듈의 write_outputs를 부르지 않는다
(제안 JSON·CSV를 쓰지 않는다는 §5 요구사항은 CLI 쪽 책임)."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from . import rules
from .city_config import get_city_config
from .engine import EngineResult


def photo_type(record: dict) -> str:
    detail_common = record.get("detail_common") or {}
    code = detail_common.get("cpyrhtDivCd") or (record.get("raw") or {}).get("cpyrhtDivCd")
    return code or ""


def reason_code(record: dict) -> str:
    return record.get("exclusion_reason") or record.get("tier_reason") or ""


def decision_rows(result: EngineResult) -> list[dict]:
    all_records = (
        [{**r, "final_tier": "main"} for r in result.mains]
        + [{**r, "final_tier": "alternate"} for r in result.alternates]
        + [{**r, "final_tier": "excluded"} for r in result.rejected]
        + [{**r, "final_tier": "excluded"} for r in result.r1_excluded]
        + [{**r, "final_tier": "excluded"} for r in result.duplicate_excluded]
        + [{**r, "final_tier": "excluded"} for r in result.override_force_excluded]
        + [{**r, "final_tier": "excluded"} for r in result.already_in_catalog_excluded]
    )
    rows = []
    for record in sorted(all_records, key=rules.contentid_sort_key):
        rows.append({
            "contentid": record["contentid"],
            "title": record["title"],
            "행정구역": record.get("administrative_area_name", ""),
            "lcls_systm2": record.get("lcls_systm2", ""),
            "티어": record["final_tier"],
            "사유_코드": reason_code(record),
            "구역": record.get("area") or "",
            "점수": record.get("score", ""),
            "사진유형": photo_type(record),
        })
    return rows


def write_decision_csv(result: EngineResult, path: Path) -> None:
    rows = decision_rows(result)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["contentid", "title", "행정구역", "lcls_systm2", "티어", "사유_코드", "구역", "점수", "사진유형"])
        writer.writeheader()
        writer.writerows(rows)


def write_proposal_json(result: EngineResult, path: Path) -> None:
    proposal = {
        "city": result.city,
        "rule_version": result.rule_version,
        "mains": [r["place_data"] for r in result.mains],
        "alternates": [r["place_data"] for r in result.alternates],
        "신규_구역_제안": {
            "행정구역_기준": result.new_area_proposals,
            "자연_대표지_묶음_기준(미채택)": result.nature_cluster_proposals,
        },
        "new_areas": result.new_areas,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(proposal, f, ensure_ascii=False, indent=2)


def _count_table(records: list[dict], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        value = record.get(key) or "(없음)"
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def build_landmark_checklist_rows(result: EngineResult, landmark_checklist: tuple[str, ...]) -> list[dict]:
    """요구사항 3 - 체크리스트 이름이 title에 부분 포함되는 첫 후보를
    메인->대안->제외 순으로 찾는다. 없으면 "후보 없음"."""
    buckets = (
        [{**r, "final_tier": "main"} for r in result.mains]
        + [{**r, "final_tier": "alternate"} for r in result.alternates]
        + [{**r, "final_tier": "excluded"} for r in result.rejected]
        + [{**r, "final_tier": "excluded"} for r in result.r1_excluded]
        + [{**r, "final_tier": "excluded"} for r in result.duplicate_excluded]
        + [{**r, "final_tier": "excluded"} for r in result.override_force_excluded]
        + [{**r, "final_tier": "excluded"} for r in result.already_in_catalog_excluded]
    )
    rows = []
    for name in landmark_checklist:
        matched = next((r for r in buckets if name in r.get("title", "")), None)
        if matched is None:
            rows.append({"landmark": name, "matched_title": None, "final_tier": None, "사유_코드": None, "점수": None})
        else:
            rows.append({
                "landmark": name,
                "matched_title": matched["title"],
                "final_tier": matched["final_tier"],
                "사유_코드": reason_code(matched),
                "점수": matched.get("score"),
            })
    return rows


def build_markdown_report(result: EngineResult) -> str:
    lines: list[str] = []
    lines.append(f"# 장소 확장 보고서 - {result.city}")
    lines.append("")
    lines.append(f"- 규칙 버전: {result.rule_version}")
    lines.append(f"- 게이트 결과: {'통과' if result.gate_passed else '실패'}")
    lines.append(f"- 입력 후보 수: {result.total_input}")
    lines.append("")

    lines.append("## 제외 사유별 개수")
    excluded_all = (
        result.r1_excluded + result.duplicate_excluded + result.override_force_excluded
        + result.already_in_catalog_excluded + result.rejected
    )
    reason_counts = _count_table(excluded_all, "exclusion_reason")
    for reason, count in reason_counts.items():
        lines.append(f"- {reason}: {count}")
    lines.append("")

    lines.append("## 메인/대안 개수")
    lines.append(f"- 메인(신규): {len(result.mains)} / 목표 {result.new_main_target}")
    lines.append(f"- 대안(신규): {len(result.alternates)} / 상한 {result.alternate_cap}")
    lines.append(
        f"- 제외(최종): {len(result.rejected) + len(result.r1_excluded) + len(result.duplicate_excluded) + len(result.override_force_excluded) + len(result.already_in_catalog_excluded)}"
    )
    lines.append(f"- 구역 수(중심 계산됨): {result.area_count}, 구역 상한: {result.area_cap}, 구역 배정 거리 D: {result.distance_threshold_km:.3f}km")
    lines.append("")

    lines.append("## 구역별 분포(메인+대안)")
    selected = result.mains + result.alternates
    for area, count in _count_table(selected, "area").items():
        lines.append(f"- {area}: {count}")
    lines.append("")

    lines.append("## 분류별 분포(메인+대안, lcls_systm2)")
    for code, count in _count_table(selected, "lcls_systm2").items():
        lines.append(f"- {code}: {count}")
    lines.append("")

    lines.append("## unmapped 분류 목록")
    unmapped = [r for r in result.r1_excluded if r.get("exclusion_reason") == "unmapped"]
    unmapped_codes = sorted({r["lcls_systm2"] for r in unmapped if r.get("lcls_systm2")})
    lines.append(", ".join(unmapped_codes) if unmapped_codes else "(없음)")
    lines.append("")

    lines.append("## 새 구역 제안(거리 조건만 못 채운 메인 자격 후보 8곳 이상인 행정구역)")
    if result.new_area_proposals:
        for proposal in result.new_area_proposals:
            lines.append(f"- {proposal['administrative_area_name']}: {proposal['candidate_count']}곳 (예: {', '.join(proposal['sample_titles'][:5])})")
    else:
        lines.append("(없음)")
    lines.append("")

    lines.append("## 신규 구역 자동 승인(new_area_adopted, 메인 자동 편입 안 함)")
    if result.new_areas:
        for area in result.new_areas:
            sample_titles = ", ".join(c["title"] for c in area["candidates"][:5])
            lines.append(
                f"- {area['area_slug']}({area['administrative_area_name']}): "
                f"{area['candidate_count']}곳, 채택 사유 {', '.join(area['adoption_reasons'])}, "
                f"반영 티어 추천 {area['recommended_tier']} (예: {sample_titles})"
            )
    else:
        lines.append("(없음)")
    lines.append("")

    lines.append("## 새 구역 제안(자연 대표지 묶음 - 아직 채택 기준 미달, 보류)")
    if result.nature_cluster_proposals:
        for proposal in result.nature_cluster_proposals:
            pending_reasons = proposal.get("미채택_사유") or []
            lines.append(
                f"- 묶음 {proposal['cluster_id']}: {proposal['candidate_count']}곳, "
                f"분류 {', '.join(proposal['classifications'])}, "
                f"행정구역 {', '.join(proposal['administrative_area_names'])}, "
                f"미채택 사유 {', '.join(pending_reasons) if pending_reasons else '(없음)'} "
                f"(예: {', '.join(proposal['titles'][:5])})"
            )
    else:
        lines.append("(없음)")
    lines.append("")

    lines.append(f"## 무작위 표본 {len(result.random_sample)}곳(고정 시드 {42})")
    for item in result.random_sample:
        lines.append(f"- {item['contentid']} {item['title']} - {item['final_tier']} ({item['reason_code']})")
    lines.append("")

    if (
        result.overrides_applied["force_include"]
        or result.overrides_applied["force_exclude"]
        or result.overrides_applied.get("coordinate_overrides")
    ):
        lines.append("## 적용된 overrides")
        lines.append(f"- force_include 적용: {result.overrides_applied['force_include']}")
        lines.append(f"- force_exclude 적용: {result.overrides_applied['force_exclude']}")
        lines.append(f"- coordinate_overrides 적용: {result.overrides_applied.get('coordinate_overrides', [])}")
        lines.append("")

    city_config = get_city_config(result.city)
    if city_config.landmark_checklist:
        lines.append("## 명소 체크리스트(보고용, 티어에 영향 없음)")
        lines.append("| 이름 | 매칭된 후보 | 티어 | 사유 코드 | 점수 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in build_landmark_checklist_rows(result, city_config.landmark_checklist):
            if row["matched_title"] is None:
                lines.append(f"| {row['landmark']} | 후보 없음 | - | - | - |")
            else:
                lines.append(
                    f"| {row['landmark']} | {row['matched_title']} | {row['final_tier']} | "
                    f"{row['사유_코드']} | {row['점수']} |"
                )
        lines.append("")

    if not result.gate_passed:
        lines.append("## 게이트 실패 항목")
        for failure in result.gate_failures:
            lines.append(f"- {failure}")
        lines.append("")

    return "\n".join(lines)


def write_outputs(result: EngineResult, out_dir: Path) -> None:
    """게이트를 통과했을 때만 CLI가 호출한다. 보고서(md)는 게이트 실패
    여부와 무관하게 항상 쓰지만(§5 "실패 항목을 보고서에 적고"), 제안
    JSON·결정 CSV는 게이트를 통과했을 때만 쓴다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "report.md"
    report_path.write_text(build_markdown_report(result), encoding="utf-8")

    if result.gate_passed:
        write_proposal_json(result, out_dir / "proposal.json")
        write_decision_csv(result, out_dir / "decisions.csv")
