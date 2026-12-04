"""소마 조각 자세 → 잡는 법 → 팔 관절값 (spike, #7 · #4). 팔은 움직이지 않는다.

경고: 지금 나오는 집기 좌표 · 관절값은 로봇에 쓰지 말 것.
- CameraToMat 원점 (0번 마커 중심의 매트 눈금 값) 을 아직 재지 않았다.
- #141 에서 원점이 매트 격자 모서리로 바뀌었다. 로봇에 쓰려면 #141 좌표로 바꾸는 별도 PR 이 필요하다.

app/vision/soma_pose.py (비전) 가 app/skills 의 ik 를 부르지 않도록 여기로 옮겼다 (PR #144 리뷰).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills.grasp import plan_grasps  # noqa: E402
from app.skills.ik import mat_to_joints  # noqa: E402
from app.vision.soma_pose import PieceFit  # noqa: E402


def grasp_joints(fit: PieceFit, arm_id: str, cube_mm: float, max_open_mm: float, limit: int = 3):
    """잡는 법(좋은 순) 마다 그 팔의 관절값. [(Grasp, IKResult | None), ...].

    경고: 좌표 원점이 확정되지 않아 이 값은 로봇에 쓰지 말 것 (계산 경로 확인용).
    """
    out = []
    for g in plan_grasps(fit.cells, fit.pose_mm[:2], fit.yaw_deg, cube_mm, max_open_mm)[:limit]:
        x, y, z = g.center_mm
        out.append((g, mat_to_joints(arm_id, x, y, z, g.yaw_deg)))
    return out
