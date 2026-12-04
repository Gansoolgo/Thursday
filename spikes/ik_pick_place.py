"""IK 로 소마 조각을 A 에서 집어 B 에 놓기 — 반복 시험 도구 (#4). 사람이 실행한다.

⚠ 실제 팔이 움직인다. AI 는 이 프로그램을 실행하지 않는다 (AGENTS.md 4번).
- 출발 전에 모든 자세를 IK 로 미리 풀고, 하나라도 못 풀거나 경로가 너무 낮으면 움직이지 않는다.
- 매 회 Enter 를 눌러야 출발한다. Ctrl+C 는 그 자리에 멈춘다 (토크 유지, 쥔 조각도 그대로).
- 속도 기본 10% (최대 20%). 움직이는 동안 모터 온도 · 부하를 0.5초마다 보고 위험하면 멈춘다
  (집게 모터 부하는 조각을 쥐면 높아서 보지 않는다, 12/01 기록).
- 좌표는 매트 눈금 (mm, app/skills/ik.py CALIB_MAT 와 같음). 팔 1 보정은
  x 95~255 · y 260~375 에서만 확인했다 → 그 밖은 --allow-outside 를 줘야 한다.

순서 (한 번): A 위 → A 로 내려감 → 집게 닫기 → 쥐었는지 확인 → A 위로 들기 → B 위
→ B 로 내려감 → 집게 열기 → B 위로 빠지기. --reps 로 반복하면 A ↔ B 를 번갈아 옮긴다.

쓰기 (저장소 맨 위에서, 한방은 먼저 끈다):
    .venv\\Scripts\\python.exe -X utf8 spikes\\ik_pick_place.py --arm follower_1 --from 150 330 0 --to 220 360 0 --open 40 --close 5 --reps 20
    --from / --to: 조각(잡을 칸) 가운데 매트 x y (mm) 와 손가락이 실제로 닫히는 방향
        (°, 매트 x 축 기준: 0 = 좌우로 닫힘, 90 = 앞뒤로 닫힘). 시작할 때 움직이는 손가락이
        어느 쪽으로 열리는지 보여 준다 → 그쪽에 조각의 옆 칸이 없게 놓는다.
    --grasp-shift DX DY · --mat-bias DX DY: 쥐는 점 보정 (집게 축 · 매트, 기본 12/03 잰 값, 0 0 = 없음)
    --open / --close: 집게 명령값 (%). 한방 3D · 관절값에서 집게를 연 값 · 조각 없이 닫은 값을 읽어 넣는다.
        닫기 < 열기 라고 본다 (LeRobot SO-101 기본: 0 쪽이 닫힘). 반대면 출발 전에 막힌다.
    --plan-only: 팔을 연결하지 않고 계산 결과만 보여 준다.
    --probe-grasp: 조각 쥐어 보기. --from 에 조각을 놓으면 벌린 채 내려가 쥐고 멈춘다 → 조각 가운데 입력.
    --probe: 잡는 점 재기. 조각 없이 --from 으로 내려가 멈추면 손끝 눈금을 입력 (보정 있음 · 없음, --no-down-bias 면 없음만).
    --no-down-bias: 내려갈 때 팔꿈치 명령 보정(-2.3°)을 빼고 계산.
기록: logs/ik_pick_place/<날짜>_<팔>.jsonl — 회마다 kind=result (움직인 결과, 바로 기록) 와
    kind=note (성공 여부 · 놓은 위치 오차 · 메모, 사람이 입력) 두 줄
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import ik  # noqa: E402

LOG_DIR = ROOT / "logs" / "ik_pick_place"
DEVICES_YAML = ROOT / "config" / "devices.yaml"
# 집어 옮기기를 실제 팔로 확인한 매트 범위 (IK 좌표). 이 밖은 --allow-outside 가 있어야 한다.
CHECKED_AREA = {"follower_1": ((95.0, 255.0), (260.0, 375.0))}
# 재기(--probe · --probe-grasp)만 해도 되는 범위. follower_2 는 12/03 경윤 님이 IK 명령으로 보낸
# 10점의 범위 (PR 158). 팔 2 는 매트 가까이 (잡는 · 놓는 높이) 를 아직 확인하지 않았다
# (12/03 높이 50mm 재기에서 한 곳이 10mm 낮게 감) → 집어 옮기기는 --allow-outside 로만.
PROBE_AREA = {**CHECKED_AREA, "follower_2": ((345.0, 525.0), (235.0, 375.0))}
# 매트 가까이를 아직 확인하지 않은 팔: 이보다 낮게 내려가려면 (--grasp-z) --allow-outside 가 있어야
# 한다. follower_2 는 12/03 새 값으로 50mm 에 보낸 3곳 중 한 곳이 10mm 낮게 감 → 30mm 면 그만큼
# 낮아져도 손끝이 매트에서 20mm 떨어진다.
LOW_Z_UNCHECKED_MM = {"follower_2": 30.0}
SPEED_PCT, SPEED_MAX = 10.0, 20.0
GRASP_Z_MM = 12.5  # 손가락 끝 사이 점 높이 = 바닥에 놓인 25mm 칸의 가운데
ABOVE_MM = 50.0  # 내려가기 전 · 든 뒤 높이
# 놓는 높이 = 잡는 높이 + 이만큼. 위에서 내려올 때 팔이 계획보다 0~5mm 낮게 도착해 (12/03 쥐어 보기
# 손끝 높이 7.9~15.4mm) 쥔 조각이 매트를 누르며 밀렸다 → 조금 위에서 놓아 떨어뜨린다.
PLACE_LIFT_MM = 5.0
MIN_PATH_Z_MM = 15.0  # 옮기는 길에서 손가락 끝이 이보다 낮게 계산되면 출발하지 않음
MAX_DESCENT_DRIFT_MM = 6.0  # 내려가는 동안 손가락 끝이 수직선에서 벗어나도 되는 거리
SQUEEZE_PCT = (
    5.0  # 쥔 뒤 집게 명령 = 쥔 위치 − 이만큼 (끝까지 밀면 모터가 막힌 채 힘을 써 과열, 12/03)
)
SQUEEZE_MAX_PCT = 20.0  # --squeeze 는 0 ~ 이 값
HOLD_LIMIT_S = (
    60.0  # 쥐어 보기에서 쥔 채 사람 입력을 기다리는 최대 시간 (지나면 집게를 지금 자리에 멈춤)
)
HOLD_MARGIN_PCT = 3.0  # 닫은 뒤 집게가 닫기값보다 이만큼 덜, 열기값보다 이만큼 더 닫혔으면 "쥐었다"
AREA_MARGIN_MM = 20.0  # 지나는 길은 확인한 범위에서 이만큼까지 벗어나도 된다
CORRIDOR_MM = (
    MAX_DESCENT_DRIFT_MM + 10
)  # 낮은 자리로 들어가고 나오는 길이 그 자리 위에서 벗어나도 되는 거리
MIN_AB_MM = 25.0  # A 와 B 는 수평으로 이만큼 (조각 한 칸) 이상 떨어져야 한다
MOVED_DEG = 2.0  # 계산한 뒤 출발 전까지 관절이 이보다 많이 바뀌면 다시 계산
LOAD_STOP, TEMP_STOP = 85.0, 65.0
TEMP_VALID = (0.0, 100.0)  # 이 밖의 온도는 잘못 읽힌 값 (12/03 집게 150°C · 76°C, 한방은 39°C)
RECHECK_N, RECHECK_GAP_S = 2, 0.05  # 온도 이상이 나오면 이 간격으로 이만큼 더 읽어 확인
# ik.py 는 집게 x 축을 닫히는 방향으로 보지만 실제로는 집게 y 축으로 닫힌다 (12/03 확인).
# 이 파일의 yaw 는 실제로 닫히는 방향이고, IK 에는 이만큼 뺀 값을 넘긴다.
IK_YAW_OFFSET_DEG = 90.0
# 쥐는 점 보정: 실제로 쥐는 점 = IK 손끝 목표 + 집게 축 어긋남 (GRASP_SHIFT) + 매트 어긋남 (MAT_BIAS).
# 이 집게는 한쪽 손가락이 고정이라 닫으면 조각이 고정 손가락에 붙는다 → 닫히는 축(집게 y)에서
# 움직이는 손가락 쪽(-y)으로 어긋난다. 옆(집게 x)으로도 어긋난다.
# 12/03 쥐어 보기 4개 값으로 맞춤 (집게 축 2 + 매트 2, 남는 자유도 없음 · 팔 반복 오차 3~5mm):
#   A (150, 330) 앞뒤로 닫힘: 옆(매트 x) +12.75, 닫힘(매트 y) -8.75
#   B (220, 360) 좌우로 닫힘: 닫힘(매트 x) +10.25, 옆(매트 y) +5.75
# 그 뒤 20회 (12/03 오후) 에서 고정 손가락과 블록 사이에 약 7mm 틈이 남아 쥘 때 블록이 고정 손가락
# 쪽으로 밀리고, 놓을 때도 그쪽으로 7mm 치우침 (A y +7.1 · B x -7.0) → 닫힘 성분 -6.0 → +1.0.
# 그 뒤 4회 (매 회 블록 다시 놓음): 닫힘 방향 0, 옆 방향 B y +10 · A x -10 (반대 부호 = 두 자리
# 손가락 옆 어긋남의 차이 10mm) → A 손끝 목표 x +5, B 손끝 목표 y -5 로 반씩 나눔 (닫힘 방향은 그대로).
# 네 값 모두 A (150, 330) · B (220, 360) 두 자리에 맞춘 것이라 다른 자리에서는 확인하지 않았다.
GRASP_SHIFT_MM = (8.5, -4.0)  # 집게 x · y 축 (mm)
MAT_BIAS_MM = (-0.75, 2.25)  # 매트 x · y (mm)
GRIPPER = 5  # 관절 순서에서 집게 자리


# ---------------- 계산 (장치 없이, 테스트) ----------------
@dataclass(frozen=True)
class Spot:
    """매트 위 자리 x · y (mm) 와 방향 (°).

    사람이 주는 값 (--from · --to) 은 조각 가운데와 실제로 닫히는 방향.
    plan_pick_place 에 넘기는 값은 aim_grasp 가 바꾼 IK 손끝 목표와 IK 방향.
    """

    x: float
    y: float
    yaw: float


@dataclass(frozen=True)
class Step:
    name: str
    joints: tuple[float, ...]  # 관절 6개 (도, 집게 %) — 팔에 그대로 보내는 값
    kind: str = "move"  # "move" | "close" | "open"
    # 집기 · 놓기 자리 위에서 수직으로만 움직이는 걸음 (내려가기 · 들기 · 집게) 이면 그 자리 매트 x · y
    spot_xy: tuple[float, float] | None = None


@dataclass
class Plan:
    steps: list[Step]
    notes: list[str] = field(default_factory=list)


Solver = Callable[
    [float, float, float, float, Sequence[float] | None, bool], Sequence[float] | None
]


def mat_solver(arm_id: str, down_bias: bool = True) -> Solver:
    """매트 좌표 → 명령 관절 5개. 내려가는 자세(down=True)는 팔꿈치 명령 보정을 더한다 (12/02).

    down_bias=False 면 보정을 넣지 않는다. 12/02 보정은 접힌 자세에서 내려올 때 잰 값이라
    바로 위에서 내려올 때도 맞는지는 아직 모른다 (12/03 잡는 점이 바깥쪽으로 약 16mm 어긋남).
    """

    def solve(x, y, z, yaw, seed, down):
        r = ik.mat_to_joints(arm_id, x, y, z, yaw, seed_deg=seed, from_folded=down and down_bias)
        return None if r is None else r.q_deg

    return solve


Axes = Callable[[Sequence[float]], tuple[np.ndarray, np.ndarray]]


@dataclass(frozen=True)
class GraspAim:
    tip: Spot  # IK 에 넘길 손끝 목표 (yaw 는 IK 기준)
    fixed_side: tuple[float, float]  # 고정 손가락 쪽 = 집게 +y 축 (매트, 단위 벡터)
    seed: tuple[float, ...]  # 그 위 자세 관절 (다음 계산의 시작값)


def aim_grasp(
    solve: Solver,
    axes: Axes,
    s: Spot,
    above: float,
    seed: Sequence[float] | None,
    shift: Sequence[float] = GRASP_SHIFT_MM,
    bias: Sequence[float] = (0.0, 0.0),
) -> GraspAim:
    """조각 가운데 · 실제 닫히는 방향 → IK 손끝 목표.

    위 자세를 한 번 풀어 집게 축이 매트에서 어디를 보는지 (고정 손가락이 어느 쪽인지) 알아낸 뒤
    그 축으로 shift 만큼 뺀 점을 손끝 목표로 한다.
    """
    yaw_ik = s.yaw - IK_YAW_OFFSET_DEG
    q = solve(s.x, s.y, above, yaw_ik, None if seed is None else list(seed[:5]), False)
    if q is None:
        raise ValueError(f"({s.x:.0f}, {s.y:.0f}) 위를 집게 수직으로 풀 수 없습니다")
    gx, gy = axes(q)
    off = shift[0] * np.asarray(gx) + shift[1] * np.asarray(gy) + np.asarray(bias, dtype=float)
    tip = Spot(float(s.x - off[0]), float(s.y - off[1]), yaw_ik)
    return GraspAim(tip, (float(gy[0]), float(gy[1])), tuple(float(v) for v in q))


def side_word(v: Sequence[float]) -> str:
    """매트 위 방향 → 사람이 읽는 말."""
    x, y = float(v[0]), float(v[1])
    if abs(x) >= abs(y):
        return "오른쪽(+x)" if x > 0 else "왼쪽(-x)"
    return "로봇 쪽(+y)" if y > 0 else "사용자 쪽(-y)"


def jaw_problem(axes: Axes, q: Sequence[float], aim: GraspAim) -> str:
    """이 자세의 고정 손가락이 aim 을 계산할 때와 반대쪽이면 그 설명, 아니면 ""."""
    gy = axes(q)[1]
    if float(gy[0] * aim.fixed_side[0] + gy[1] * aim.fixed_side[1]) < 0:
        return "손목이 반대쪽 해를 골라 고정 손가락이 바뀌었습니다 — 쥐는 점이 어긋나므로 출발하지 않습니다"
    return ""


def grip_axes(arm_id: str, q5: Sequence[float]) -> tuple[np.ndarray, np.ndarray]:
    """명령 관절 5개 → 집게 x · y 축이 매트 위에서 가리키는 방향 (단위 2D)."""
    c = ik.CALIB_MAT[arm_id]
    m = c.mount
    if not m.table_y_is_left:
        raise ValueError("table_y_is_left=False 는 지원하지 않습니다")
    r = ik.fk(list(q5[:5]), offsets_deg=c.offsets_deg)[:3, :3]
    a = math.radians(m.forward_deg)
    ca, sa = math.cos(a), math.sin(a)
    out = []
    for v in (r[:, 0], r[:, 1]):
        w = np.array([v[0] * ca - v[1] * sa, v[0] * sa + v[1] * ca])
        out.append(w / max(float(np.linalg.norm(w)), 1e-9))
    return out[0], out[1]


def describe_aim(name: str, s: Spot, g: GraspAim) -> str:
    moving = (-g.fixed_side[0], -g.fixed_side[1])
    return (
        f"  {name} 조각 ({s.x:.0f}, {s.y:.0f}) 닫히는 방향 {s.yaw:.0f}° → 손끝 목표 "
        f"({g.tip.x:.1f}, {g.tip.y:.1f}) · 고정 손가락 {side_word(g.fixed_side)} · "
        f"움직이는 손가락 {side_word(moving)} (이 두 쪽에 옆 칸이 없게)"
    )


def probe_steps(
    solve: Solver, a: Spot, seed: Sequence[float], grip: float, grasp_z: float, above: float
) -> tuple[list[Step], Step]:
    """잡는 점 재기용: A 위 → A 로 내려감 (집게 닫은 채), 그리고 다시 A 위로 올라가는 걸음."""
    bad = height_problem(grasp_z, above)
    if bad:
        raise ValueError(bad)
    qa = solve(a.x, a.y, above, a.yaw, list(seed[:5]), False)
    qd = None if qa is None else solve(a.x, a.y, grasp_z, a.yaw, list(qa), True)
    if qa is None or qd is None:
        raise ValueError(f"({a.x:.0f}, {a.y:.0f}) 를 집게 수직으로 풀 수 없습니다")
    up = (*(float(v) for v in qa), float(grip))
    down = (*(float(v) for v in qd), float(grip))
    xy = (a.x, a.y)
    return [Step("A 위", up), Step("A 로 내려감", down, spot_xy=xy)], Step(
        "A 위로 올라감", up, spot_xy=xy
    )


def grasp_probe_steps(
    solve: Solver,
    a: Spot,
    seed: Sequence[float],
    open_pct: float,
    close_pct: float,
    grasp_z: float,
    above: float,
) -> tuple[list[Step], list[Step]]:
    """조각 쥐어 보기: 벌린 채 A 로 내려가 닫고 쥔 채 멈춤 / 그다음 열고 A 위로 올라감.

    닫힐 때 조각이 집게 가운데로 밀리므로, 멈춘 뒤 매트 위 조각 가운데를 읽으면
    닫히는 방향으로 집게 가운데가 어디인지 시차 없이 잴 수 있다.
    """
    bad = gripper_problem(open_pct, close_pct) or height_problem(grasp_z, above)
    if bad:
        raise ValueError(bad)
    qa = solve(a.x, a.y, above, a.yaw, list(seed[:5]), False)
    qd = None if qa is None else solve(a.x, a.y, grasp_z, a.yaw, list(qa), True)
    if qa is None or qd is None:
        raise ValueError(f"({a.x:.0f}, {a.y:.0f}) 를 집게 수직으로 풀 수 없습니다")
    qa_, qd_ = [float(v) for v in qa], [float(v) for v in qd]
    xy = (a.x, a.y)
    down = [
        Step("A 위", (*qa_, float(open_pct))),
        Step("A 로 내려감", (*qd_, float(open_pct)), spot_xy=xy),
        Step("집게 닫기", (*qd_, float(close_pct)), kind="close", spot_xy=xy),
        Step("쥔 채 멈춤", (*qd_, float(close_pct)), spot_xy=xy),  # 쥔 위치 − 조금으로 늦춤
    ]
    up = [
        Step("집게 열기", (*qd_, float(open_pct)), kind="open", spot_xy=xy),
        Step("A 위로 올라감", (*qa_, float(open_pct)), spot_xy=xy),
    ]
    return down, up


def tip_mat(arm_id: str, q5: Sequence[float]) -> np.ndarray:
    """명령 관절 5개 → 손가락 끝 사이 점의 매트 좌표 (mm). 명령 보정은 빼지 않은 근삿값."""
    c = ik.CALIB_MAT[arm_id]
    m = c.mount
    if not m.table_y_is_left:
        raise ValueError("table_y_is_left=False 는 지원하지 않습니다")
    b = ik.fk(list(q5[:5]), offsets_deg=c.offsets_deg)[:3, 3]
    a = math.radians(m.forward_deg)
    ca, sa = math.cos(a), math.sin(a)
    return np.array([b[0] * ca - b[1] * sa + m.x_mm, b[0] * sa + b[1] * ca + m.y_mm, b[2] + m.z_mm])


def path_tips(tip: Callable, q_from, q_to, n: int = 12) -> list[np.ndarray]:
    """관절 공간에서 똑바로 갈 때 (move_joints 와 같은 방식) 지나는 손가락 끝 위치."""
    a, b = np.asarray(q_from[:5], float), np.asarray(q_to[:5], float)
    return [tip(a + (b - a) * i / n) for i in range(n + 1)]


def in_area(arm_id: str, s: Spot, areas: dict | None = None) -> bool:
    area = (CHECKED_AREA if areas is None else areas).get(arm_id)
    return area is not None and inside(area, s.x, s.y)


def inside(area, x: float, y: float, margin: float = 0.0) -> bool:
    (x0, x1), (y0, y1) = area
    return x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin


def moved(a: Sequence[float], b: Sequence[float], tol: float = MOVED_DEG) -> bool:
    """관절 5개(집게 빼고) 중 하나라도 tol 도 넘게 다르면 True."""
    return any(abs(float(x) - float(y)) > tol for x, y in zip(a[:5], b[:5], strict=True))


def gripper_problem(open_pct: float, close_pct: float) -> str:
    """집게 값이 쓸 수 없으면 이유, 아니면 "". 열기 · 닫기가 뒤집히면 닫은 채 조각으로 내려간다."""
    if not (math.isfinite(open_pct) and math.isfinite(close_pct)):
        return "집게 값: 숫자가 아닙니다"
    if not (0 <= close_pct and close_pct + 2 * HOLD_MARGIN_PCT < open_pct <= 100):
        return f"집게 값은 0 ≤ 닫기, 닫기 + {2 * HOLD_MARGIN_PCT:.0f} < 열기 ≤ 100 이어야 합니다"
    return ""


def height_problem(grasp_z: float, above: float, place_z: float | None = None) -> str:
    """높이 값이 안전 범위 밖이면 이유, 아니면 "". 집어 옮기기 · 잡는 점 재기 모두 같은 기준."""
    place_z = grasp_z if place_z is None else place_z
    vals = (grasp_z, above, place_z)
    if not all(math.isfinite(v) for v in vals):
        return "높이: 숫자가 아닙니다"
    if grasp_z < 5 or above < max(grasp_z, place_z) + 20:
        return "높이: 잡는 높이 5mm 이상, 위 높이는 잡는 · 놓는 높이보다 20mm 이상"
    if place_z < grasp_z:
        return "높이: 놓는 높이는 잡는 높이 이상"
    return ""


def plan_pick_place(
    solve: Solver,
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float] | None,
    a: Spot,
    b: Spot,
    open_pct: float,
    close_pct: float,
    grasp_z: float = GRASP_Z_MM,
    above: float = ABOVE_MM,
    area=None,
    place_z: float | None = None,
    seeds: tuple[Sequence[float] | None, Sequence[float] | None] | None = None,
) -> Plan:
    """A 에서 집어 B 에 놓는 자세 목록. 못 풀면 ValueError (그 이유를 담아). 팔은 움직이지 않는다.

    start: 지금 관절 6개 (집게 포함). 앞 자세를 다음 IK 의 시작값으로 써서 팔이 덜 돈다.
        None 이면 출발 길 검사를 건너뛴다 (--plan-only).
    area: ((x0, x1), (y0, y1)) 를 주면 지나는 길 전체가 그 안 (여유 AREA_MARGIN_MM) 이어야 한다.
    place_z: B 에 놓는 손끝 높이. None 이면 grasp_z.
    seeds: (A 위, B 위) IK 시작값. 주면 start · 앞 자세 대신 이것으로 풀어, 출발 자세와 상관없이
        쥐는 점을 계산할 때와 같은 손목 해를 고른다 (12/04 팔 2: 0° 자세에서 출발하니 90° 집기가
        손목 180° 뒤집힌 해를 골라 고정 손가락이 반대쪽 → 블록을 넓게 잡음).
    """
    place_z = grasp_z if place_z is None else place_z
    bad = gripper_problem(open_pct, close_pct)
    if bad:
        raise ValueError(bad)
    if math.hypot(b.x - a.x, b.y - a.y) < MIN_AB_MM:
        raise ValueError(f"A 와 B 가 {MIN_AB_MM:.0f}mm 보다 가깝습니다")
    bad = height_problem(grasp_z, above, place_z)
    if bad:
        raise ValueError(bad)
    notes: list[str] = []
    seed = None if start is None else list(start[:5])
    poses: dict[str, tuple[float, ...]] = {}
    for key, s, z, down in (
        ("a_above", a, above, False),
        ("a_down", a, grasp_z, True),
        ("b_above", b, above, False),
        ("b_down", b, place_z, True),
    ):
        # 내려가는 자세는 바로 위 자세를 시작값으로 → 손목 돌리기가 같은 쪽 해
        if down:
            sd = poses.get(key.replace("down", "above"), seed)
        elif seeds is not None and seeds[0 if key == "a_above" else 1] is not None:
            sd = list(seeds[0 if key == "a_above" else 1])
        else:
            sd = seed
        q = solve(s.x, s.y, z, s.yaw, None if sd is None else list(sd[:5]), down)
        if q is None:
            raise ValueError(
                f"{key}: ({s.x:.0f}, {s.y:.0f}, 높이 {z:.0f}mm, 방향 {s.yaw:.0f}°) 를 "
                "집게 수직으로 풀 수 없습니다 — 다른 자리나 낮은 --above 를 쓰세요"
            )
        poses[key] = tuple(float(v) for v in q)
        seed = list(q)

    def j(key: str, grip: float) -> tuple[float, ...]:
        return (*poses[key], float(grip))

    steps = [
        Step("A 위 (집게 열기)", j("a_above", open_pct)),
        Step("A 로 내려감", j("a_down", open_pct), spot_xy=(a.x, a.y)),
        Step("집게 닫기", j("a_down", close_pct), "close", spot_xy=(a.x, a.y)),
        Step("A 위로 들기", j("a_above", close_pct), spot_xy=(a.x, a.y)),
        Step("B 위", j("b_above", close_pct)),
        Step("B 로 내려감", j("b_down", close_pct), spot_xy=(b.x, b.y)),
        Step("집게 열기", j("b_down", open_pct), "open", spot_xy=(b.x, b.y)),
        Step("B 위로 빠지기", j("b_above", open_pct), spot_xy=(b.x, b.y)),
    ]

    # 경로 검사: 내려가기는 수직선 가까이, 옮기기 · 출발은 너무 낮게 지나지 않게,
    # area 를 주면 모든 길이 확인한 범위 안. 실제로 움직일 때도 걸음마다 다시 본다 (step_guard).
    for up, down, s in (("a_above", "a_down", a), ("b_above", "b_down", b)):
        pts = path_tips(tip, poses[up], poses[down])
        bad = area_problem(pts, area)
        if bad:
            raise ValueError(f"{up}→{down}: {bad}")
        drift = max(math.hypot(p[0] - s.x, p[1] - s.y) for p in pts)
        # 끝점은 명령 보정(팔꿈치 -2.3°)이 섞인 관절로 계산해서 IK 점과 몇 mm 다르다 → 여유 10mm
        if drift > CORRIDOR_MM:
            raise ValueError(f"{up}→{down}: 내려가는 길이 수직선에서 {drift:.0f}mm 벗어납니다")
        notes.append(f"{up}→{down}: 수직선에서 최대 {drift:.1f}mm")
    paths = [("A 위→B 위", poses["a_above"], poses["b_above"])]
    if start is not None:
        paths.insert(0, ("출발→A 위", start, poses["a_above"]))
    for name, q0, q1 in paths:
        pts = path_tips(tip, q0, q1)
        bad = area_problem(pts, area) or floor_problem(pts, MIN_PATH_Z_MM)
        if bad:
            raise ValueError(f"{name}: {bad}")
        notes.append(f"{name}: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")
    return Plan(steps, notes)


def area_problem(pts, area) -> str:
    """지나는 점 중 확인 범위(여유 AREA_MARGIN_MM) 밖이 있으면 그 설명, 없으면 ""."""
    if area is None:
        return ""
    out = [p for p in pts if not inside(area, p[0], p[1], AREA_MARGIN_MM)]
    if not out:
        return ""
    return (
        f"지나는 길이 확인한 범위 밖 ({out[0][0]:.0f}, {out[0][1]:.0f}) 을 지납니다 "
        "— 한방으로 팔을 매트 확인 범위 위로 옮긴 뒤 다시 하세요 (또는 --allow-outside)"
    )


def floor_problem(pts, floor_z: float) -> str:
    low = min(p[2] for p in pts)
    if low >= floor_z:
        return ""
    return (
        f"지나는 길에서 손가락 끝이 {low:.1f}mm 까지 내려갑니다 (기준 {floor_z:.0f}mm 이상) "
        "— 팔을 높은 자세로 옮긴 뒤 다시 하세요"
    )


def step_guard(tip: Callable[[Sequence[float]], np.ndarray], area) -> Callable:
    """실제로 움직이기 직전 검사: 지금 읽은 자세 → 이번 목표 길이 범위 안 · 충분히 높은가.

    move_joints 는 목표에 다 갔는지 보지 않고 다음 명령은 읽은 자세에서 새로 출발하므로,
    계획 때 본 길이 아니라 실제 출발점에서 다시 본다.
    - 옮기는 걸음 (spot_xy=None): 모든 점이 MIN_PATH_Z_MM 이상.
    - 수직 걸음 (내려가기 · 들기 · 집게, spot_xy=집기 · 놓기 자리): 높이와 실제 출발점에 상관없이
      모든 점이 그 자리 위 (수평 CORRIDOR_MM 안, 계획 때 내려가기 검사와 같은 기준) 에 있어야 하고,
      두 끝 중 낮은 쪽 − 5mm 까지만 내려간다.
      → 위 자세에 못 간 채 내려가면 옆에서 조각을 쓸고 들어가므로 막는다.
    """

    def guard(
        cur: Sequence[float],
        target: Sequence[float],
        spot_xy: tuple[float, float] | None = None,
    ) -> str:
        pts = path_tips(tip, cur, target)
        bad = area_problem(pts, area)
        if bad:
            return bad
        if spot_xy is None:
            return floor_problem(pts, MIN_PATH_Z_MM)
        sx, sy = spot_xy
        far = max(math.hypot(q[0] - sx, q[1] - sy) for q in pts)
        if far > CORRIDOR_MM:
            return (
                f"집기 · 놓기 자리 ({sx:.0f}, {sy:.0f}) 위 수직 길에서 "
                f"{far:.0f}mm 벗어납니다 (기준 {CORRIDOR_MM:.0f}mm)"
            )
        return floor_problem(pts, min(pts[0][2], pts[-1][2]) - 5.0)

    return guard


def held(
    before: float | None, after: float | None, close_pct: float, margin: float = HOLD_MARGIN_PCT
) -> bool:
    """조각이 손가락 사이에 있으면 집게가 닫기값까지 닫히지 못한다 (after ≥ 닫기 + margin).
    닫기 전에 읽은 값보다 margin 이상 닫히지 않았으면 집게가 안 움직인 것이라 쥔 것으로 보지 않는다."""
    if before is None or after is None:
        return False
    return close_pct + margin <= after <= before - margin


@dataclass
class RunResult:
    status: str  # "DONE" | "ESTOP" | "MISSED" | "NOT_RELEASED" | "FAILED"
    at: str
    seconds: float
    message: str = ""


def execute(
    arm,
    plan: Plan,
    speed: float,
    close_pct: float,
    open_pct: float,
    danger: Callable[[], str] | None = None,
    settle_s: float = 0.6,
    guard: Callable[..., str] | None = None,
    squeeze_pct: float = SQUEEZE_PCT,
) -> RunResult:
    """자세를 차례로 보낸다. arm = app.hw.robot.SO101Arm 과 같은 모양 (테스트는 가짜 팔).

    danger(): 위험하면 이유 글, 아니면 "". 걸음마다 출발 직전, 움직이는 동안 0.5초마다
        (move_joints 걸음 10번마다), 집게를 기다리는 동안 0.2초마다 부른다.
    guard(cur, target): 걸음마다 지금 읽은 자세에서 목표까지 길을 본다 (step_guard). 문제면 이유 글.
    squeeze_pct: 쥔 것을 확인한 뒤로는 집게를 닫기값 대신 "쥔 위치 − squeeze_pct" 로 명령한다.
        닫기값(빈 집게 끝)까지 계속 밀면 조각에 막힌 모터가 최대 힘을 써서 과열된다 (12/03 65°C).
    """
    t0 = time.time()

    def check() -> str:
        return danger() if danger is not None else ""

    def settle() -> str:
        """집게가 다 닫히고 / 열리기를 기다리며 모터 검사."""
        end = time.time() + settle_s
        while True:
            msg = check()
            left = end - time.time()
            if msg or left <= 0:
                return msg
            time.sleep(min(0.2, left))

    notes: list[str] = []

    def halt(status: str, at: str, msg: str) -> RunResult:
        arm.stop()  # 남은 목표가 있어도 그 자리에 멈추게
        return RunResult(status, at, time.time() - t0, " · ".join([msg, *notes]))

    n = {"i": 0}
    why = {"msg": ""}

    def should_stop() -> bool:
        n["i"] += 1
        if danger is None or n["i"] % 10:
            return False
        why["msg"] = danger()
        return bool(why["msg"])

    hold: float | None = None  # 쥔 뒤 집게 명령
    for st in plan.steps:
        target = list(st.joints)
        if hold is not None and st.kind == "move" and target[GRIPPER] == close_pct:
            target[GRIPPER] = hold
        msg = check()
        if msg:
            return halt("ESTOP", st.name, msg)
        cur = arm.read_joints()
        if cur is None:
            return halt("FAILED", st.name, "관절 읽기 실패")
        if guard is not None:
            bad = guard(cur, target, st.spot_xy)
            if bad:
                return halt("ESTOP", st.name, bad)
        res = arm.move_joints(target, speed, should_stop)
        if res != "SUCCESS":
            msg = why["msg"] or getattr(arm, "error", "")
            return halt("ESTOP" if res == "ESTOP" else "FAILED", st.name, msg)
        if st.kind in ("close", "open"):
            msg = settle()
            if msg:
                return halt("ESTOP", st.name, msg)
            now = arm.read_joints()
            g = None if now is None else now[GRIPPER]
            if st.kind == "close" and not held(cur[GRIPPER], g, close_pct):
                return halt(
                    "MISSED",
                    st.name,
                    f"집게 닫기 전 {cur[GRIPPER]} → 뒤 {g} (닫기 {close_pct}, 열기 {open_pct})",
                )
            if st.kind == "close":
                hold = max(close_pct, g - max(0.0, squeeze_pct))  # 음수면 집게가 열린다
                notes.append(f"쥔 집게 {g:.1f} → 옮기는 동안 {hold:.1f}")
            if st.kind == "open" and (
                g is None
                or g < open_pct - 2 * HOLD_MARGIN_PCT
                or g < cur[GRIPPER] + HOLD_MARGIN_PCT
            ):
                # 안 열린 채 빠지면 조각을 들고 나간다 (열기 전보다 실제로 열렸고, 열기값 가까이)
                return halt("NOT_RELEASED", st.name, f"집게 {g} (열기 {open_pct})")
    return RunResult("DONE", plan.steps[-1].name, time.time() - t0, " · ".join(notes))


# ---------------- 장치 (사람이 실행) ----------------
def connect(arm_id: str):
    import yaml

    from app.hw import robot as rb

    robots = (yaml.safe_load(DEVICES_YAML.read_text(encoding="utf-8")) or {}).get("robots") or {}
    cfg = next((v for v in robots.values() if (v or {}).get("id") == arm_id), None)
    if cfg is None:
        sys.exit(f"config/devices.yaml robots 에 id {arm_id} 가 없습니다")
    ports = rb.find_ports()
    serial = cfg.get("serial")
    # 시리얼이 있으면 시리얼로만 고른다 — COM 번호가 바뀌어 다른 팔에 팔 1 보정값을 보내지 않게
    port = rb.match_port(ports, serial) if serial else rb.pick_port(ports, cfg.get("port"))
    if not port:
        sys.exit(
            f"{arm_id} 포트를 못 찾았습니다 (시리얼 {cfg.get('serial')}). 한방을 끄고 USB · 전원 확인"
        )
    arm = rb.SO101Arm(port, "follower", arm_id)
    print(f"연결: {port} ({arm_id}) → {arm.connect()} {arm.error}")
    if not arm.ok:
        sys.exit("연결 실패")
    return arm


def _load_danger(ms) -> str:
    for m in ms:
        if m.name != "gripper" and m.load_pct >= LOAD_STOP:
            return f"{m.id} {m.name} 부하 {m.load_pct:.0f}%"
    return ""


def _temp_danger(ms) -> str:
    for m in ms:
        # app/hw/robot.py 는 범위 밖 온도를 None 으로 준다 (#159) → 이상값 한 번으로 세고 다시 읽는다
        if m.temp_c is None:
            return f"{m.id} {m.name} 온도 값 이상 (읽기 범위 밖)"
        if not TEMP_VALID[0] <= m.temp_c <= TEMP_VALID[1]:
            return f"{m.id} {m.name} 온도 값 이상 {m.temp_c:.0f}"
        if m.temp_c >= TEMP_STOP:
            return f"{m.id} {m.name} 온도 {m.temp_c:.0f}°C"
    return ""


def danger_check(
    arm,
    on_ignore: Callable[[str], None] | None = None,
    recheck_n: int = RECHECK_N,
    gap_s: float = RECHECK_GAP_S,
) -> Callable[[], str]:
    """위험하면 그 설명, 아니면 "".

    부하는 한 번만 넘어도 바로 멈춘다. 온도 (65°C 이상 · 0~100 밖) 는 한 번 읽힌 이상값으로
    멈추지 않게 gap_s 간격으로 recheck_n 번 더 읽어, 모두 합쳐 2번 이상 나와야 멈춘다.
    한 번뿐이면 on_ignore 로 남기고 넘어간다. 다시 읽기가 실패하면 멈춘다 (안전 쪽).
    """

    def check() -> str:
        ms = arm.read_motors()
        if ms is None:
            return "모터 상태를 못 읽음"
        bad = _load_danger(ms)
        if bad:
            return bad
        first = _temp_danger(ms)
        if not first:
            return ""
        hits, last = 1, first
        for _ in range(recheck_n):
            time.sleep(gap_s)
            again = arm.read_motors()
            if again is None:
                return f"{first} — 다시 읽기 실패"
            bad = _load_danger(again)
            if bad:
                return bad
            d = _temp_danger(again)
            if d:
                hits, last = hits + 1, d
        if hits >= 2:
            return f"{last} ({recheck_n + 1}번 중 {hits}번)"
        print(f"  (한 번만 읽힌 값이라 무시: {first})")
        if on_ignore is not None:
            on_ignore(first)
        return ""

    return check


class HoldWatch:
    """쥔 채 사람 입력을 기다리는 동안 모터를 본다 (with 블록 안에서만).

    every_s 마다 danger() 를 부르고, 위험하거나 limit_s 가 지나면 arm.stop() 을 한 번 보낸다.
    stop() 은 목표 = 지금 위치라 막힌 집게가 조각을 더 누르지 않는다. 이유는 reason 에 남는다.
    with 를 빠져나오면 일꾼을 멈추고 기다린다 → 그 뒤로는 본 흐름만 팔에 접근한다.
    """

    def __init__(self, arm, danger, limit_s: float = HOLD_LIMIT_S, every_s: float = 0.5):
        self.arm, self.danger, self.limit_s, self.every_s = arm, danger, limit_s, every_s
        self.reason = ""
        self.hit_danger = (
            False  # 시간 초과가 아니라 모터 이상으로 멈췄으면 True (그 뒤로 움직이지 않음)
        )
        self._done = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> HoldWatch:
        self._t.start()
        return self

    def __exit__(self, *exc) -> bool:
        self._done.set()
        self._t.join()
        return False

    def _run(self) -> None:
        end = time.monotonic() + self.limit_s
        while not self._done.wait(self.every_s):
            try:
                msg = self.danger() if self.danger is not None else ""
            except Exception as e:  # 읽기 오류도 안전 쪽으로
                msg = f"모터 검사 실패: {e}"
            self.hit_danger = bool(msg)
            if not msg and time.monotonic() >= end:
                msg = f"쥔 채 {self.limit_s:.0f}초 지남"
            if msg:
                self.arm.stop()
                self.reason = msg
                try:  # 멈춤은 이미 보냈다. 출력이 실패해도 (콘솔 인코딩 등) 일꾼이 죽지 않게
                    print(
                        f"\n  ⚠ {msg} — 멈춤 명령(집게를 지금 자리에 둠)을 보냈습니다."
                        " 입력은 이어서 하세요."
                    )
                except (UnicodeEncodeError, OSError):
                    pass
                return


STOPPED_NOTE = (
    "⚠ 멈춤 명령은 보냈지만 팔이 실제로 멈췄는지 이 프로그램은 확인하지 못합니다 (통신이 끊겼으면\n"
    "  명령이 안 갔을 수 있음). 손을 넣기 전에 팔이 움직이지 않는지 보고, 이상하면 팔 전원부터 끄세요.\n"
    "  쥔 조각은 그대로입니다 — 한방에서 집게를 열거나, 전원을 끈 뒤 손으로 빼세요."
)


def run_probe(arm, args, a: Spot, area, danger, tip, log_path: Path) -> None:
    """잡는 점 재기: 팔꿈치 보정 있음 · 없음으로 한 번씩 A 로 내려가 멈추고 사람이 눈금을 읽는다.

    --probe-grasp 면 조각을 놓고 벌린 채 내려가 쥔 뒤 멈춘다 (보정은 --no-down-bias 를 따라 한 번).
    """
    grasp = args.probe_grasp
    if grasp:
        biases: tuple[bool, ...] = (not args.no_down_bias,)
    else:
        biases = (False,) if args.no_down_bias else (True, False)
    for bias in biases:
        word = "있음" if bias else "없음"
        cur = arm.read_joints()
        if cur is None:
            sys.exit(f"관절 읽기 실패: {arm.error}")
        print(f"\n--- 팔꿈치 보정 {word}: 계산 중…")
        solve = mat_solver(args.arm, down_bias=bias)
        axes = lambda q: grip_axes(args.arm, q)  # noqa: E731
        aim = None
        try:
            if grasp:
                aim = aim_grasp(solve, axes, a, args.above, None, args.grasp_shift, args.mat_bias)
                print(describe_aim("A", a, aim))
                steps, ups = grasp_probe_steps(
                    solve, aim.tip, aim.seed, args.open, args.close, args.grasp_z, args.above
                )
                bad = jaw_problem(axes, steps[1].joints, aim)
                if bad:
                    raise ValueError(bad)
            else:
                t = Spot(a.x, a.y, a.yaw - IK_YAW_OFFSET_DEG)
                steps, up = probe_steps(solve, t, cur, args.close, args.grasp_z, args.above)
                ups = [up]
        except ValueError as e:
            sys.exit(f"출발 안 함: {e}")
        p = tip(steps[1].joints)
        print(f"  명령대로 가면 손끝 ({p[0]:.1f}, {p[1]:.1f}, 높이 {p[2]:.1f})")
        if grasp:
            ask = (
                f"조각 가운데를 ({a.x:.0f}, {a.y:.0f}) 에 정확히 맞춰 놓고 Enter"
                " — 벌린 채 내려가 쥐고 멈춥니다 (q = 끝): "
            )
        else:
            ask = f"집게를 닫은 채 ({a.x:.0f}, {a.y:.0f}) 로 내려갑니다. 조각은 치우고 Enter (q = 끝): "
        if not confirm(ask):
            return
        arm.release_stop()
        r = execute(
            arm,
            Plan(steps),
            args.speed,
            args.close,
            args.open,
            danger,
            guard=step_guard(tip, area),
            squeeze_pct=args.squeeze,
        )
        print(f"결과: {r.status} · {r.at} · {r.message}")
        if r.status != "DONE":
            print(STOPPED_NOTE)
            return
        time.sleep(1.0)  # 흔들림이 멎고 나서 읽기
        now = arm.read_joints()
        q = None if now is None else tip(now)
        if q is not None:
            print(f"  도착한 관절로 계산한 손끝 ({q[0]:.1f}, {q[1]:.1f}, 높이 {q[2]:.1f})")
        # 입력 · 올라가기 확인을 기다리는 동안에도 모터를 보고, 오래 걸리면 집게를 지금 자리에 멈춘다
        with HoldWatch(arm, danger) as watch:
            if grasp:
                print(
                    f"  쥔 채 멈췄습니다. {HOLD_LIMIT_S:.0f}초가 지나면 집게를 지금 자리에 멈춥니다"
                    " (조각은 그대로)."
                )
                mx = ask_float("지금 조각 가운데 매트 x (조각 밑면 모서리로, 모르면 Enter): ")
                my = ask_float("지금 조각 가운데 매트 y (모르면 Enter): ")
                fx = ask_float("손가락 폭의 가운데 매트 x (조각 면에 닿은 곳, 모르면 Enter): ")
                fy = ask_float("손가락 폭의 가운데 매트 y (모르면 Enter): ")
            else:
                mx = ask_float("손끝(닫힌 두 손가락 끝) 바로 아래 매트 x (mm, 모르면 Enter): ")
                my = ask_float("매트 y (mm, 모르면 Enter): ")
                mz = ask_float("매트에서 손끝까지 높이 (mm, 모르면 Enter): ")
                fx = fy = None
            go = confirm(
                "Enter 를 누르면 "
                + ("집게를 열고 " if grasp else "")
                + "A 위로 올라갑니다 (q = 그 자리에 두고 끝): "
            )
        if not go or watch.hit_danger:
            arm.stop()  # 기록이 실패해도 멈춤은 먼저 보낸다
        # 감시 일꾼이 끝난 뒤에 기록한다 (일꾼도 무시한 온도 값을 기록하므로 동시에 쓰지 않게)
        log_row(
            log_path,
            {
                "kind": "grasp_probe" if grasp else "probe",
                "arm": args.arm,
                "target": asdict(a),
                "grasp_z": args.grasp_z,
                "down_bias": bias,
                "tip_target": None if aim is None else asdict(aim.tip),
                "grasp_shift": list(args.grasp_shift),
                "mat_bias": list(args.mat_bias),
                "cmd": list(steps[1].joints),
                "arrived": now,
                "fk_arrived": None if q is None else [round(float(v), 1) for v in q],
                "mat_read": [mx, my],
                "z_read": None if grasp else mz,
                "finger_read": [fx, fy] if grasp else None,
                "hold_stop": watch.reason or None,
            },
        )
        if watch.hit_danger:
            # 경고 전에 띄운 확인에 Enter 를 눌렀을 수 있으니 모터 이상으로 멈췄으면 올라가지 않는다
            print(f"모터 이상({watch.reason})으로 멈췄습니다. 올라가지 않고 끝냅니다.")
            print(STOPPED_NOTE)
            return
        if not go:
            print("올라가지 않고 끝냅니다.")
            print(STOPPED_NOTE)
            return
        arm.release_stop()  # 시간 초과로 멈췄어도 사람이 Enter 로 확인했으니 다시 움직인다
        r = execute(
            arm,
            Plan(ups),
            args.speed,
            args.close,
            args.open,
            danger,
            guard=step_guard(tip, area),
        )
        if r.status != "DONE":
            print(f"결과: {r.status} · {r.message}")
            print(STOPPED_NOTE)
            return


def place_error(dx: float | None, dy: float | None) -> float | None:
    """x · y 어긋남 → 거리 (mm). 하나라도 모르면 None (모르는 축을 0 으로 치면 오차가 작게 남는다)."""
    if dx is None or dy is None:
        return None
    return round(math.hypot(dx, dy), 1)


def log_row(path: Path, row: dict) -> None:
    row = {"time": f"{datetime.now():%Y-%m-%d %H:%M:%S}", **row}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def confirm(text: str) -> bool:
    """빈 Enter 만 출발, q 는 끝. 그 밖의 입력은 다시 묻는다."""
    while True:
        s = input(text)
        if s == "":  # 공백만 친 것도 출발로 보지 않는다
            return True
        if s.strip().lower() == "q":
            return False
        print("  Enter (출발) 또는 q (끝) 만 받습니다.")


def ask_float(text: str) -> float | None:
    s = input(text).strip()
    try:
        return float(s)
    except ValueError:
        return None


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="IK 로 A → B 집어 옮기기 반복 시험 (#4)")
    ap.add_argument("--arm", default="follower_1")
    ap.add_argument(
        "--from", dest="a", type=float, nargs=3, required=True, metavar=("X", "Y", "YAW")
    )
    ap.add_argument("--to", dest="b", type=float, nargs=3, metavar=("X", "Y", "YAW"))
    ap.add_argument("--open", type=float, required=True, help="집게 연 값 (%%)")
    ap.add_argument("--close", type=float, required=True, help="조각 없이 닫은 값 (%%)")
    ap.add_argument(
        "--squeeze",
        type=float,
        default=SQUEEZE_PCT,
        help="쥔 뒤 쥔 위치에서 더 닫으라고 명령할 양 (%%). 크면 세게 쥐고 모터가 뜨거워짐",
    )
    ap.add_argument("--grasp-z", type=float, default=GRASP_Z_MM)
    ap.add_argument(
        "--place-z",
        type=float,
        default=None,
        help=f"놓는 손끝 높이 (mm, 기본 잡는 높이 + {PLACE_LIFT_MM:.0f})",
    )
    ap.add_argument("--above", type=float, default=ABOVE_MM)
    ap.add_argument("--speed", type=float, default=SPEED_PCT)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--allow-outside", action="store_true", help="확인 안 한 범위도 허용")
    ap.add_argument("--plan-only", action="store_true", help="팔 없이 계산만")
    ap.add_argument(
        "--no-down-bias",
        action="store_true",
        help="내려갈 때 팔꿈치 명령 보정(-2.3°)을 넣지 않음",
    )
    ap.add_argument(
        "--grasp-shift",
        type=float,
        nargs=2,
        default=list(GRASP_SHIFT_MM),
        metavar=("DX", "DY"),
        help="쥐는 점 − 손끝 목표 중 집게 축 부분 (집게 x · y 축 mm). 0 0 이면 보정 없음",
    )
    ap.add_argument(
        "--mat-bias",
        type=float,
        nargs=2,
        default=list(MAT_BIAS_MM),
        metavar=("DX", "DY"),
        help="쥐는 점 − 손끝 목표 중 매트 부분 (매트 x · y mm). 0 0 이면 보정 없음",
    )
    ap.add_argument(
        "--probe-grasp",
        action="store_true",
        help="조각 쥐어 보기: 조각을 --from 에 놓고 벌린 채 내려가 쥐고 멈춤 → 밀린 조각 가운데 입력",
    )
    ap.add_argument(
        "--probe",
        action="store_true",
        help="잡는 점 재기: 조각 없이 A 로 내려가 멈춤 → 손끝 눈금 입력 (보정 있음 · 없음 둘 다)",
    )
    args = ap.parse_args(argv)
    if args.place_z is None:
        args.place_z = args.grasp_z + PLACE_LIFT_MM
    if not 1 <= args.speed <= SPEED_MAX:
        sys.exit(f"속도는 1~{SPEED_MAX:.0f}%")
    if args.arm not in ik.CALIB_MAT:
        sys.exit(f"{args.arm} 보정값이 ik.py CALIB_MAT 에 없습니다")
    if not (math.isfinite(args.squeeze) and 0 <= args.squeeze <= SQUEEZE_MAX_PCT):
        sys.exit(f"--squeeze 는 0~{SQUEEZE_MAX_PCT:.0f} 이어야 합니다 (음수면 쥔 뒤 집게가 열림)")
    args.probe = args.probe or args.probe_grasp
    # 재기는 놓지 않으니 놓는 높이는 보지 않는다
    bad = gripper_problem(args.open, args.close) or height_problem(
        args.grasp_z, args.above, None if args.probe else args.place_z
    )
    if bad:
        sys.exit(bad)
    if args.plan_only and args.probe:
        sys.exit(
            "--plan-only 는 --probe · --probe-grasp 와 같이 쓸 수 없습니다 (재기는 팔이 움직임)"
        )
    if args.b is None and not args.probe:
        sys.exit("--to 가 필요합니다 (--probe 일 때만 생략 가능)")
    a = Spot(*args.a)
    b = Spot(*args.b) if args.b is not None else a
    # 조각 가운데끼리 거리 (계획은 보정한 손끝 목표로 하므로 거기서 따로 본다)
    if args.b is not None and not args.probe and math.hypot(b.x - a.x, b.y - a.y) < MIN_AB_MM:
        sys.exit(f"A 와 B 조각 가운데가 {MIN_AB_MM:.0f}mm 보다 가깝습니다")
    areas = PROBE_AREA if args.probe else CHECKED_AREA  # 재기만 하면 더 넓은 범위
    for name, s in (("--from", a), ("--to", b)):
        if not in_area(args.arm, s, areas) and not args.allow_outside:
            sys.exit(
                f"{name} ({s.x:.0f}, {s.y:.0f}) 는 확인한 범위 밖입니다: {areas.get(args.arm)}"
            )
    min_z = LOW_Z_UNCHECKED_MM.get(args.arm)
    if min_z is not None and args.grasp_z < min_z and not args.allow_outside:
        sys.exit(
            f"{args.arm} 는 매트 가까이를 아직 확인하지 않았습니다: --grasp-z {min_z:.0f} 이상"
            " (더 낮게는 --allow-outside)"
        )

    solve = mat_solver(args.arm, down_bias=not args.no_down_bias)
    tip = lambda q: tip_mat(args.arm, q)  # noqa: E731
    area = None if args.allow_outside else areas.get(args.arm)
    axes = lambda q: grip_axes(args.arm, q)  # noqa: E731

    def make_aims() -> dict[str, GraspAim]:
        # A 는 시작값 없이 푼다: 지금 팔 자세에 따라 손목 해(고정 손가락 쪽)가 바뀌지 않게 (12/04).
        # B 는 A 의 해에서 푼다: 옮기는 동안 조각이 180° 돌지 않게.
        print("  쥐는 점 계산 중…")
        try:
            ga = aim_grasp(solve, axes, a, args.above, None, args.grasp_shift, args.mat_bias)
            gb = aim_grasp(solve, axes, b, args.above, ga.seed, args.grasp_shift, args.mat_bias)
        except ValueError as e:
            sys.exit(f"출발 안 함: {e}")
        print(describe_aim("A", a, ga))
        print(describe_aim("B", b, gb))
        return {"a": ga, "b": gb}

    def plan_for(cur, src_key: str, dst_key: str, aims: dict[str, GraspAim]) -> Plan:
        """조각 자리 대신 손끝 목표로 계획하고, 고정 손가락 쪽이 바뀌지 않았는지 본다."""
        ga, gb = aims[src_key], aims[dst_key]
        plan = plan_pick_place(
            solve,
            tip,
            cur,
            ga.tip,
            gb.tip,
            args.open,
            args.close,
            args.grasp_z,
            args.above,
            area,
            place_z=args.place_z,
            seeds=(ga.seed, gb.seed),
        )
        bad = jaw_problem(axes, plan.steps[1].joints, ga) or jaw_problem(
            axes, plan.steps[5].joints, gb
        )
        if bad:
            raise ValueError(bad)
        return plan

    if args.plan_only:
        start = None  # 지금 팔 자세를 모르니 출발 길은 검사하지 않음 (실제 실행 때 검사)
        aims = make_aims()
        for k, (p, q) in enumerate(((a, b), (b, a))):
            t = time.time()
            try:
                plan = plan_for(start, *(("a", "b") if k == 0 else ("b", "a")), aims)
            except ValueError as e:
                sys.exit(f"계산 실패: {e}")
            print(f"\n[{k + 1}] {p} → {q}  ({time.time() - t:.1f}초)")
            for st in plan.steps:
                print(f"  {st.name:14s} {[round(v, 1) for v in st.joints]}")
            print("  " + " · ".join(plan.notes))
            start = list(plan.steps[-1].joints)
        return

    arm = connect(args.arm)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}.jsonl"
    danger = danger_check(
        arm,
        on_ignore=lambda msg: log_row(
            log_path, {"kind": "ignored", "arm": args.arm, "reading": msg}
        ),
    )
    if args.probe:
        try:
            run_probe(arm, args, a, area, danger, tip, log_path)
        except (KeyboardInterrupt, EOFError):
            arm.stop()
            print("\n중단 — 멈춤 명령을 보냈습니다.")
            print(STOPPED_NOTE)
        finally:
            arm.close()
            print(f"기록: {log_path}")
        return
    try:
        cur0 = arm.read_joints()
        if cur0 is None:
            sys.exit(f"관절 읽기 실패: {arm.error}")
        aims = make_aims()
        for rep in range(1, args.reps + 1):
            src, dst = (a, b) if rep % 2 else (b, a)
            keys = ("a", "b") if rep % 2 else ("b", "a")
            print(
                f"\n=== {rep}/{args.reps}: ({src.x:.0f}, {src.y:.0f}) → ({dst.x:.0f}, {dst.y:.0f})"
            )
            plan = None
            while plan is None:  # 기다리는 동안 팔이 움직였으면 다시 계산하고 다시 묻는다
                cur = arm.read_joints()
                if cur is None:
                    sys.exit(f"관절 읽기 실패: {arm.error}")
                print("  계산 중…")
                try:
                    plan = plan_for(cur, *keys, aims)
                except ValueError as e:
                    sys.exit(f"출발 안 함: {e}")
                print("  " + " · ".join(plan.notes))
                if not confirm(f"조각을 ({src.x:.0f}, {src.y:.0f}) 에 놓고 Enter (q = 끝): "):
                    return
                now = arm.read_joints()
                if now is None or moved(cur, now):
                    print("  계산한 뒤 팔 자세가 바뀌었습니다 — 다시 계산합니다.")
                    plan = None
            arm.release_stop()
            t_start = time.time()
            interrupted = False
            try:
                r = execute(
                    arm,
                    plan,
                    args.speed,
                    args.close,
                    args.open,
                    danger,
                    guard=step_guard(tip, area),
                    squeeze_pct=args.squeeze,
                )
            except KeyboardInterrupt:
                arm.stop()
                interrupted = True
                r = RunResult("ESTOP", "(Ctrl+C)", time.time() - t_start, "Ctrl+C")
            # 결과는 사람 입력을 받기 전에 먼저 남긴다 (중간에 끊겨도 시도 수가 빠지지 않게)
            base = {
                "rep": rep,
                "arm": args.arm,
                "from": asdict(src),
                "to": asdict(dst),
                "tip_from": asdict(aims[keys[0]].tip),
                "tip_to": asdict(aims[keys[1]].tip),
                "grasp_shift": list(args.grasp_shift),
                "mat_bias": list(args.mat_bias),
                "place_z": args.place_z,
            }
            log_row(
                log_path,
                {
                    **base,
                    "kind": "result",
                    "speed": args.speed,
                    "squeeze": args.squeeze,
                    "result": asdict(r),
                },
            )
            print(f"결과: {r.status} · {r.at} · {r.seconds:.1f}초 {r.message}")
            if interrupted or r.status != "DONE":
                print(STOPPED_NOTE)
                if interrupted:
                    break
            ok = input("성공? (y/n): ").strip().lower() == "y"
            dx = ask_float("놓은 칸 가운데 − 목표, x 몇 mm (+ 오른쪽 · − 왼쪽, 모르면 Enter): ")
            dy = ask_float(
                "놓은 칸 가운데 − 목표, y 몇 mm (+ 로봇 쪽 · − 사용자 쪽, 모르면 Enter): "
            )
            err = place_error(dx, dy)
            if err is not None:
                print(f"  놓은 위치 오차 {err:.1f}mm" + (" (10mm 넘음)" if err > 10 else ""))
            note = input("메모 (Enter 건너뛰기): ").strip()
            log_row(
                log_path,
                {
                    **base,
                    "kind": "note",
                    "success": ok,
                    "place_dx_mm": dx,
                    "place_dy_mm": dy,
                    "place_err_mm": err,
                    "note": note,
                },
            )
            if r.status != "DONE":
                break
    except (KeyboardInterrupt, EOFError):
        arm.stop()
        print("\n중단 — 멈춤 명령을 보냈습니다.")
        print(STOPPED_NOTE)
    finally:
        arm.close()
        if log_path.exists():
            print(f"기록: {log_path}")


if __name__ == "__main__":
    main()
