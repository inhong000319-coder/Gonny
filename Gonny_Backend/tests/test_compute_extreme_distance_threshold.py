from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from compute_extreme_distance_threshold import (  # noqa: E402
    compute_area_centers_for_city,
    neighbor_pairs,
    run,
)

# Gonny 공통 규칙 V2(2026.12.16) 요구사항 2 - 경주의 제안 임계값이 실제로
# 19가 나오는지(gyeongju.py의 EXTREME_DISTANCE_KM_THRESHOLD와 일치) 고정해
# 둔다. 부산·제주는 참고용일 뿐 바꾸지 않으므로 여기서 특정 숫자로 못박지
# 않는다(area_center_overrides가 없어 기존 장소 좌표 평균으로 계산되고,
# 새 장소가 추가되면 값이 자연스럽게 바뀔 수 있다).


def test_gyeongju_area_centers_match_city_config_overrides() -> None:
    centers = compute_area_centers_for_city("gyeongju")
    assert set(centers) == {"downtown", "bomun", "bulguksa", "donghae", "north", "west"}
    assert centers["downtown"].latitude == 35.8335
    assert centers["downtown"].longitude == 129.2187
    assert centers["north"].latitude == 35.9975
    assert centers["north"].longitude == 129.2110


def test_gyeongju_neighbor_pairs_are_deduplicated() -> None:
    pairs = neighbor_pairs("gyeongju")
    # GYEONGJU_AREA_NEIGHBORS(constants.py)는 5개 쌍을 양방향으로(총 10개
    # 항목) 담고 있다 - 중복 제거 후 5개만 나와야 한다.
    assert len(pairs) == 5
    assert len(set(pairs)) == 5
    assert ("bomun", "north") in pairs


def test_gyeongju_suggested_threshold_is_19(capsys) -> None:
    exit_code = run("gyeongju")
    assert exit_code == 0
    output = capsys.readouterr().out
    assert "최대 거리: 18.42km" in output
    assert "제안 임계값(ceil(최대 + 0.5)): 19.0km" in output


def test_seoul_and_busan_and_jeju_run_without_missing_centers(capsys) -> None:
    # 기존 3개 도시는 area_center_overrides가 없어(gyeongju만 있음)
    # compute_area_centers로 중심을 계산한다 - 이웃 쌍 전부 중심을 구할 수
    # 있어야 한다("중심 없음" 메시지가 나오면 안 된다).
    for city in ("seoul", "busan", "jeju"):
        exit_code = run(city)
        assert exit_code == 0
        output = capsys.readouterr().out
        assert "중심 없음" not in output
        assert "최대 거리:" in output
