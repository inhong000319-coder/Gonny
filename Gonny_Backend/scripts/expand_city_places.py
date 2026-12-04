"""도시 공통 장소 확장 규칙 엔진 CLI (규칙서 §4~§6 실행 + §5 게이트).

destinations/*.json은 이 스크립트가 쓰지 않는다 - 출력은 --out-dir 아래
proposal.json(비활성 장소 제안)·decisions.csv(후보별 티어·사유)·report.md
(요약 보고서) 세 파일뿐이다. 게이트가 실패하면 proposal.json·decisions.csv는
쓰지 않고(report.md에는 실패 항목을 적는다) 종료 코드 1로 끝난다.

네트워크를 호출하지 않는다 - raw JSON(collect_place_candidates.py 산출물)과
destinations/<city>.json만 읽는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

sys.stdout.reconfigure(encoding="utf-8")

from place_expansion import engine, report  # noqa: E402
from place_expansion.city_config import CITY_CONFIGS  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--city", required=True, choices=sorted(CITY_CONFIGS.keys()))
    parser.add_argument("--input", required=True, help="collect_place_candidates.py가 만든 raw JSON 경로")
    parser.add_argument("--out-dir", default=None, help="기본값: local_only/reports/expansion_<city>")
    parser.add_argument("--overrides", default=None, help="{'force_include':[...], 'force_exclude':[...]} JSON 파일 경로")
    parser.add_argument("--main-target-t", type=int, default=None, help="R4 메인 목표 T를 덮어쓴다(기본: city_config)")
    return parser.parse_args(argv)


def load_overrides(path: str | None) -> engine.Overrides:
    if not path:
        return engine.Overrides()
    with open(path, encoding="utf-8") as f:
        return engine.Overrides.from_dict(json.load(f))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    out_dir = Path(args.out_dir) if args.out_dir else PROJECT_ROOT / "local_only" / "reports" / f"expansion_{args.city}"

    raw_data = engine.load_raw_candidates(Path(args.input))
    existing_catalog = engine.load_existing_catalog(args.city)
    overrides = load_overrides(args.overrides)

    result = engine.run_engine(
        args.city, raw_data, existing_catalog, overrides=overrides, main_target_t_override=args.main_target_t
    )
    report.write_outputs(result, out_dir)

    print(f"city={args.city} gate_passed={result.gate_passed} mains={len(result.mains)} alternates={len(result.alternates)} out_dir={out_dir}")
    if not result.gate_passed:
        print("게이트 실패:", file=sys.stderr)
        for failure in result.gate_failures[:50]:
            print(f"  {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
