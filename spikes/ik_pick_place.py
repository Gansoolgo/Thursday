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
    --from / --to: 매트 x y (mm) 와 손가락이 닫히는 방향(°, 매트 x 축 기준)
    --open / --close: 집게 명령값 (%). 한방 3D · 관절값에서 집게를 연 값 · 조각 없이 닫은 값을 읽어 넣는다.
        닫기 < 열기 라고 본다 (LeRobot SO-101 기본: 0 쪽이 닫힘). 반대면 출발 전에 막힌다.
    --plan-only: 팔을 연결하지 않고 계산 결과만 보여 준다.
기록: logs/ik_pick_place/<날짜>_<팔>.jsonl — 회마다 kind=result (움직인 결과, 바로 기록) 와
    kind=note (성공 여부 · 놓은 위치 오차 · 메모, 사람이 입력) 두 줄
"""

from __future__ import annotations

import argparse
import json
import math
import sys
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
CHECKED_AREA = {"follower_1": ((95.0, 255.0), (260.0, 375.0))}  # 실제 팔로 확인한 매트 범위
SPEED_PCT, SPEED_MAX = 10.0, 20.0
GRASP_Z_MM = 12.5  # 손가락 끝 사이 점 높이 = 바닥에 놓인 25mm 칸의 가운데
ABOVE_MM = 50.0  # 내려가기 전 · 든 뒤 높이
MIN_PATH_Z_MM = 15.0  # 옮기는 길에서 손가락 끝이 이보다 낮게 계산되면 출발하지 않음
MAX_DESCENT_DRIFT_MM = 6.0  # 내려가는 동안 손가락 끝이 수직선에서 벗어나도 되는 거리
HOLD_MARGIN_PCT = 3.0  # 닫은 뒤 집게가 닫기값보다 이만큼 덜, 열기값보다 이만큼 더 닫혔으면 "쥐었다"
AREA_MARGIN_MM = 20.0  # 지나는 길은 확인한 범위에서 이만큼까지 벗어나도 된다
CORRIDOR_MM = (
    MAX_DESCENT_DRIFT_MM + 10
)  # 낮은 자리로 들어가고 나오는 길이 그 자리 위에서 벗어나도 되는 거리
MIN_AB_MM = 25.0  # A 와 B 는 수평으로 이만큼 (조각 한 칸) 이상 떨어져야 한다
MOVED_DEG = 2.0  # 계산한 뒤 출발 전까지 관절이 이보다 많이 바뀌면 다시 계산
LOAD_STOP, TEMP_STOP = 85.0, 65.0
GRIPPER = 5  # 관절 순서에서 집게 자리


# ---------------- 계산 (장치 없이, 테스트) ----------------
@dataclass(frozen=True)
class Spot:
    """매트 위 조각 자리: 잡는 점 x · y (mm) 와 손가락이 닫히는 방향 (°)."""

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


def mat_solver(arm_id: str) -> Solver:
    """매트 좌표 → 명령 관절 5개. 내려가는 자세(down=True)는 팔꿈치 명령 보정을 더한다 (12/02)."""

    def solve(x, y, z, yaw, seed, down):
        r = ik.mat_to_joints(arm_id, x, y, z, yaw, seed_deg=seed, from_folded=down)
        return None if r is None else r.q_deg

    return solve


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


def in_area(arm_id: str, s: Spot) -> bool:
    area = CHECKED_AREA.get(arm_id)
    return area is not None and inside(area, s.x, s.y)


def inside(area, x: float, y: float, margin: float = 0.0) -> bool:
    (x0, x1), (y0, y1) = area
    return x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin


def moved(a: Sequence[float], b: Sequence[float], tol: float = MOVED_DEG) -> bool:
    """관절 5개(집게 빼고) 중 하나라도 tol 도 넘게 다르면 True."""
    return any(abs(float(x) - float(y)) > tol for x, y in zip(a[:5], b[:5], strict=True))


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
) -> Plan:
    """A 에서 집어 B 에 놓는 자세 목록. 못 풀면 ValueError (그 이유를 담아). 팔은 움직이지 않는다.

    start: 지금 관절 6개 (집게 포함). 앞 자세를 다음 IK 의 시작값으로 써서 팔이 덜 돈다.
        None 이면 출발 길 검사를 건너뛴다 (--plan-only).
    area: ((x0, x1), (y0, y1)) 를 주면 지나는 길 전체가 그 안 (여유 AREA_MARGIN_MM) 이어야 한다.
    """
    if not (0 <= close_pct and close_pct + 2 * HOLD_MARGIN_PCT < open_pct <= 100):
        raise ValueError(
            f"집게 값은 0 ≤ 닫기, 닫기 + {2 * HOLD_MARGIN_PCT:.0f} < 열기 ≤ 100 이어야 합니다"
        )
    if math.hypot(b.x - a.x, b.y - a.y) < MIN_AB_MM:
        raise ValueError(f"A 와 B 가 {MIN_AB_MM:.0f}mm 보다 가깝습니다")
    if grasp_z < 5 or above < grasp_z + 20:
        raise ValueError("높이: 잡는 높이 5mm 이상, 위 높이는 잡는 높이보다 20mm 이상")
    notes: list[str] = []
    seed = None if start is None else list(start[:5])
    poses: dict[str, tuple[float, ...]] = {}
    for key, s, z, down in (
        ("a_above", a, above, False),
        ("a_down", a, grasp_z, True),
        ("b_above", b, above, False),
        ("b_down", b, grasp_z, True),
    ):
        # 내려가는 자세는 바로 위 자세를 시작값으로 → 손목 돌리기가 같은 쪽 해
        sd = poses.get(key.replace("down", "above"), seed) if down else seed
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
        f"지나는 길에서 손가락 끝이 {low:.0f}mm 까지 내려갑니다 (기준 {floor_z:.0f}mm) "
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
) -> RunResult:
    """자세를 차례로 보낸다. arm = app.hw.robot.SO101Arm 과 같은 모양 (테스트는 가짜 팔).

    danger(): 위험하면 이유 글, 아니면 "". 걸음마다 출발 직전, 움직이는 동안 0.5초마다
        (move_joints 걸음 10번마다), 집게를 기다리는 동안 0.2초마다 부른다.
    guard(cur, target): 걸음마다 지금 읽은 자세에서 목표까지 길을 본다 (step_guard). 문제면 이유 글.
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

    def halt(status: str, at: str, msg: str) -> RunResult:
        arm.stop()  # 남은 목표가 있어도 그 자리에 멈추게
        return RunResult(status, at, time.time() - t0, msg)

    n = {"i": 0}
    why = {"msg": ""}

    def should_stop() -> bool:
        n["i"] += 1
        if danger is None or n["i"] % 10:
            return False
        why["msg"] = danger()
        return bool(why["msg"])

    for st in plan.steps:
        msg = check()
        if msg:
            return halt("ESTOP", st.name, msg)
        cur = arm.read_joints()
        if cur is None:
            return halt("FAILED", st.name, "관절 읽기 실패")
        if guard is not None:
            bad = guard(cur, st.joints, st.spot_xy)
            if bad:
                return halt("ESTOP", st.name, bad)
        res = arm.move_joints(list(st.joints), speed, should_stop)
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
            if st.kind == "open" and (
                g is None
                or g < open_pct - 2 * HOLD_MARGIN_PCT
                or g < cur[GRIPPER] + HOLD_MARGIN_PCT
            ):
                # 안 열린 채 빠지면 조각을 들고 나간다 (열기 전보다 실제로 열렸고, 열기값 가까이)
                return halt("NOT_RELEASED", st.name, f"집게 {g} (열기 {open_pct})")
    return RunResult("DONE", plan.steps[-1].name, time.time() - t0)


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


def danger_check(arm) -> Callable[[], str]:
    def check() -> str:
        ms = arm.read_motors()
        if ms is None:
            return "모터 상태를 못 읽음"
        for m in ms:
            if m.temp_c >= TEMP_STOP:
                return f"{m.id} {m.name} 온도 {m.temp_c:.0f}°C"
            if m.name != "gripper" and m.load_pct >= LOAD_STOP:
                return f"{m.id} {m.name} 부하 {m.load_pct:.0f}%"
        return ""

    return check


STOPPED_NOTE = (
    "⚠ 멈춤 명령은 보냈지만 팔이 실제로 멈췄는지 이 프로그램은 확인하지 못합니다 (통신이 끊겼으면\n"
    "  명령이 안 갔을 수 있음). 손을 넣기 전에 팔이 움직이지 않는지 보고, 이상하면 팔 전원부터 끄세요.\n"
    "  쥔 조각은 그대로입니다 — 한방에서 집게를 열거나, 전원을 끈 뒤 손으로 빼세요."
)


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
    ap.add_argument("--to", dest="b", type=float, nargs=3, required=True, metavar=("X", "Y", "YAW"))
    ap.add_argument("--open", type=float, required=True, help="집게 연 값 (%%)")
    ap.add_argument("--close", type=float, required=True, help="조각 없이 닫은 값 (%%)")
    ap.add_argument("--grasp-z", type=float, default=GRASP_Z_MM)
    ap.add_argument("--above", type=float, default=ABOVE_MM)
    ap.add_argument("--speed", type=float, default=SPEED_PCT)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--allow-outside", action="store_true", help="확인 안 한 범위도 허용")
    ap.add_argument("--plan-only", action="store_true", help="팔 없이 계산만")
    args = ap.parse_args(argv)
    if not 1 <= args.speed <= SPEED_MAX:
        sys.exit(f"속도는 1~{SPEED_MAX:.0f}%")
    if args.arm not in ik.CALIB_MAT:
        sys.exit(f"{args.arm} 보정값이 ik.py CALIB_MAT 에 없습니다")
    a, b = Spot(*args.a), Spot(*args.b)
    for name, s in (("--from", a), ("--to", b)):
        if not in_area(args.arm, s) and not args.allow_outside:
            sys.exit(
                f"{name} ({s.x:.0f}, {s.y:.0f}) 는 확인한 범위 밖입니다: {CHECKED_AREA.get(args.arm)}"
            )

    solve, tip = mat_solver(args.arm), (lambda q: tip_mat(args.arm, q))
    area = None if args.allow_outside else CHECKED_AREA.get(args.arm)
    if args.plan_only:
        start = None  # 지금 팔 자세를 모르니 출발 길은 검사하지 않음 (실제 실행 때 검사)
        for k, (p, q) in enumerate(((a, b), (b, a))):
            t = time.time()
            plan = plan_pick_place(
                solve, tip, start, p, q, args.open, args.close, args.grasp_z, args.above, area
            )
            print(f"\n[{k + 1}] {p} → {q}  ({time.time() - t:.1f}초)")
            for st in plan.steps:
                print(f"  {st.name:14s} {[round(v, 1) for v in st.joints]}")
            print("  " + " · ".join(plan.notes))
            start = list(plan.steps[-1].joints)
        return

    arm = connect(args.arm)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}.jsonl"
    danger = danger_check(arm)
    try:
        for rep in range(1, args.reps + 1):
            src, dst = (a, b) if rep % 2 else (b, a)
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
                    plan = plan_pick_place(
                        solve,
                        tip,
                        cur,
                        src,
                        dst,
                        args.open,
                        args.close,
                        args.grasp_z,
                        args.above,
                        area,
                    )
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
                )
            except KeyboardInterrupt:
                arm.stop()
                interrupted = True
                r = RunResult("ESTOP", "(Ctrl+C)", time.time() - t_start, "Ctrl+C")
            # 결과는 사람 입력을 받기 전에 먼저 남긴다 (중간에 끊겨도 시도 수가 빠지지 않게)
            base = {"rep": rep, "arm": args.arm, "from": asdict(src), "to": asdict(dst)}
            log_row(log_path, {**base, "kind": "result", "speed": args.speed, "result": asdict(r)})
            print(f"결과: {r.status} · {r.at} · {r.seconds:.1f}초 {r.message}")
            if interrupted or r.status != "DONE":
                print(STOPPED_NOTE)
                if interrupted:
                    break
            ok = input("성공? (y/n): ").strip().lower() == "y"
            err = ask_float("놓은 위치 오차 (mm, 모르면 Enter): ")
            note = input("메모 (Enter 건너뛰기): ").strip()
            log_row(
                log_path,
                {**base, "kind": "note", "success": ok, "place_err_mm": err, "note": note},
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
