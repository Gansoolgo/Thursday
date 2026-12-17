"""IK 로 집어 옮기기 — 계산 · 실행 핵심 (#4 · #10).

spikes/ik_pick_place.py (사람이 돌리는 반복 시험 도구) 에서 옮겨 온 부분이다. 이 모듈은 팔을
직접 연결하지 않는다. `execute()` 는 넘겨받은 팔(app.hw.robot.SO101Arm 과 같은 모양)에만 명령한다.

- 좌표는 매트 눈금 = 작업대 좌표 `table` (D-16), mm. 방향(°)은 손가락이 실제로 닫히는 방향.
- 계산(plan_pick_place 등)은 팔 없이 돌고, 하나라도 못 풀면 ValueError 로 이유를 알린다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from app.core import grasp_config
from app.skills import ik
from app.skills.sag import SagStuck

# 집어 옮기기를 실제 팔로 확인한 매트 범위. 조각이 놓인 매트 자리 (잡는 점 · 놓는 점, 매트 어긋남
# 보정 전 좌표) 로 본다. 보정 (ArmSetup.mat_bias) 을 더한 IK 목표는 범위를 보정만큼 넘을 수 있다 —
# follower_2 는 12/09 보정 (-21, 8) · (-21, 14) 로 IK 목표 x 482~488 까지 실물로 옮겼다
# (2026-12-03_4_ik-pick-place.md 12/09 절 · 2026-12-09_183_vision-pick-to-handover.md).
# 보정 뒤 경로는 이 범위 + motion.AREA_MARGIN_MM 안에서만 (path 검사). 이 밖은 --allow-outside.
# follower_2 는 12/04 에 조각 가운데 (390, 370) · (470, 370) · (390, 290) 사이를 옮긴 범위 ± 10mm
# (docs/records/experiments/2026-12-03_4_ik-pick-place.md 12/04 절). 12/09 부터 Skill 은 팔 1 처럼
# 이 네모 안이면 방향과 상관없이 잡는다 (pick_place.DEFAULT_SETUPS, 12/09 실물 시험).
# 12/14 넓힘 (사용자 결정, 자리 넓히기 실측): 위치별 손끝 보정 (TIP_FIX) 을 켠 채 보정에 안 쓴
# 8자리를 찍어 모두 3mm 안 (docs/records/experiments/2026-12-14_real-test.md). 이 범위는 조각
# 자리라 손끝 목표 (조각 − 집게 축 보정 − mat_bias − 위치별 몫) 가 그날 찍은 손끝 네모
# (TIP_FIX box) 안에 들게 줄였다 (Codex 12/14 F3): 팔 2 는 mat_bias 로 손끝이 조각보다 x 약 +21 ·
# y 약 −14 라 x 끝 530 (손끝 약 558). 끝 약 10mm 의 조각은 손끝이 경로 검사 (530 + 20) 를 넘어
# 계획에서 거절된다 (멈추는 쪽, 예전 끝 480 도 손끝 501 로 같았음). 팔 1 은 집게 축 보정
# (8.5, −4) 이 방향 따라 약 10mm 라 x 30 · y 405. 예전 확인 범위 (실제로 집어 본 곳) 는 그대로
# 품는다. 팔 1 의 x 30~95 · y 260~290
# 모서리는 손끝으로 찍지 않았다 — 그 근처는 IK 가 못 푼다 ((40, 250) 못 풂, (30, 300) 은 됨).
# 조각을 쥐고 옮긴 것은 팔 2 (370↔490, 385) 4/4 · 팔 1 (110↔230, 390) 1/2 뿐 — 팔 1 (230, 390)
# 은 집을 때 로봇 쪽으로 1cm 밀려 빈 집게. 팔 1 은 앞으로 뻗을수록 손끝이 낮다 (처짐, 보정 안 됨).
# config/safety.yaml checked_area_mm 과 같아야 한다 (tests/test_safety_gate.py).
CHECKED_AREA = {
    "follower_1": ((30.0, 255.0), (260.0, 405.0)),
    "follower_2": ((320.0, 530.0), (280.0, 415.0)),
}
# 12/14 이전 확인 범위의 가운데 = 고정 보정 (ArmSetup.mat_bias) 을 실물로 맞춘 자리 (TipFix.ref).
# 범위를 넓혀도 이 자리는 그대로 둔다 — 옮기면 mat_bias 와 위치별 보정이 어긋난다.
MAT_BIAS_REF = {"follower_1": (175.0, 317.5), "follower_2": (430.0, 327.5)}
# 위치별 보정 손끝 목표가 그날 찍은 손끝 네모 (TipFix.box) 에서 이만큼까지는 확인한 것으로 본다
# (점 찍기 눈금 · 1차식 오차, 한 점씩 빼고 예측한 어긋남 최대 6.7mm)
TIP_BOX_MARGIN_MM = 10.0
# 재기(--probe · --probe-grasp)만 해도 되는 범위. follower_2 는 12/03 경윤 님이 IK 명령으로 보낸
# 10점의 범위 (PR 158) 에 12/14 넓힌 확인 범위를 합친 것 (y 235 쪽은 12/03 값 그대로).
PROBE_AREA = {**CHECKED_AREA, "follower_2": ((320.0, 560.0), (235.0, 415.0))}  # 손끝 기준


@dataclass(frozen=True)
class TipFix:
    """위치별 손끝 보정. 보정 없이 손끝을 매트 p 로 보내면 실제로는 p + err(p) 에 닿는다.

    err 는 매트 위치의 1차식 err(p) = m · p + c (spikes/tip_fit.py 로 점 찍기 기록에서 맞춘다).
    ref 는 고정 보정 (ArmSetup.mat_bias) 을 실물로 맞춘 자리 (확인 범위 가운데). aim 에서는
    ref 에서의 어긋남은 mat_bias 가 이미 맡고 있으므로 남기고, 자리마다 달라지는 몫만 뺀다
    (keep_ref) — ref 에서는 보정 전과 똑같은 자리로 보낸다.
    """

    m: tuple[tuple[float, float], tuple[float, float]]
    c: tuple[float, float]
    ref: tuple[float, float]
    # 맞출 때 쓴 손끝 자리를 품는 네모. held_shift 는 이 밖을 네모 끝 값으로 본다
    # (1차식을 밖으로 늘이지 않음)
    box: tuple[tuple[float, float], tuple[float, float]] | None = None
    # 12/14 이전에 실제로 집어 본 조각 범위 (예전 확인 범위). 조각이 이 안이면 손끝이 box 밖이어도
    # 된다 (그 자리는 집어 봤다). 그 밖이면 손끝 목표가 box ± TIP_BOX_MARGIN_MM 안이어야 한다
    old: tuple[tuple[float, float], tuple[float, float]] | None = None

    def unchecked(self, piece_x: float, piece_y: float, tip_x: float, tip_y: float) -> str:
        """조각 (piece) 을 손끝 (tip) 으로 집는 것이 확인 안 한 자리면 그 설명, 아니면 ""."""
        if self.box is None:
            return ""
        if self.old is not None and inside(self.old, piece_x, piece_y):
            return ""
        if inside(self.box, tip_x, tip_y, TIP_BOX_MARGIN_MM):
            return ""
        return (
            f"({piece_x:.0f}, {piece_y:.0f}) 를 집는 손끝 ({tip_x:.0f}, {tip_y:.0f}) 이 확인한 손끝"
            " 자리 밖입니다"
        )

    def err(self, x: float, y: float) -> np.ndarray:
        """손끝을 (x, y) 로 보내면 실제로 닿는 자리 − (x, y)."""
        return np.asarray(self.m, float) @ np.array([x, y], float) + np.asarray(self.c, float)

    def command(self, x: float, y: float) -> tuple[float, float]:
        """실제로 (x, y) 에 닿게 하려면 보낼 자리: p + err(p) = (x, y) 를 푼 p."""
        a = np.eye(2) + np.asarray(self.m, float)
        p = np.linalg.solve(a, np.array([x, y], float) - np.asarray(self.c, float))
        return float(p[0]), float(p[1])

    def keep_ref(self, x: float, y: float) -> tuple[float, float]:
        """보정 전 목표 (x, y) → ref 에서와 같은 어긋남으로 닿게 보낼 자리."""
        e = self.err(*self.ref)
        return self.command(x + float(e[0]), y + float(e[1]))

    def bias_at(self, x: float, y: float) -> np.ndarray:
        """keep_ref 로 (x, y) 에 보냈을 때 고정 보정에 더해지는 몫 (= 보정 전 목표 − 보낸 자리)."""
        return self.err(x, y) - self.err(*self.ref)

    def held_shift(self, x: float, y: float) -> np.ndarray:
        """계산 손끝 (x, y) 에서 실제 손끝이 ref 때보다 더 어긋나는 몫 (쥔 조각 위치 계산용).

        box 밖 (건넴 띠 · 손 위 등) 은 맞춘 자리가 아니라 1차식을 늘이지 않고 box 끝 값으로 본다.
        """
        if self.box is not None:
            (x0, x1), (y0, y1) = self.box
            x, y = min(max(x, x0), x1), min(max(y, y0), y1)
        return self.bias_at(x, y)


def real_tip(tip: Callable[[Sequence[float]], np.ndarray], fix: TipFix | None) -> Callable:
    """쥔 조각 위치 계산용 손끝: 계산 손끝 + 그 자세의 위치별 어긋남 (Codex 12/14 F2).

    쥔 조각은 실제 손끝을 따라간다. 고정 보정 (mat_bias) 은 자세마다 같아 쥔 조각의 옮겨진 양에서
    빠지지만, 위치별 몫은 집는 자리와 다른 자세에서 달라 그 차이를 더한다. fix 가 없으면 tip 그대로.
    """
    if fix is None:
        return tip

    def f(q: Sequence[float]) -> np.ndarray:
        p = np.asarray(tip(q), float).copy()
        d = fix.held_shift(float(p[0]), float(p[1]))
        p[0] += float(d[0])
        p[1] += float(d[1])
        return p

    return f


# 12/14 실물 점 찍기 (조각 없이 손끝만, --probe --no-down-bias --grasp-z 30) 로 맞춘 값.
# 팔 1 10점 · 팔 2 11점 (x 600 은 뺌: 두 번 재도 x +5 로 옆 x 540~560 의 −10 과 달라 1차식으로 못
# 맞춤). 한 점씩 빼고 예측한 어긋남 최대 팔 1 5.3mm · 팔 2 6.7mm (보정 없이 11.4 · 15.0).
# spikes/tip_fit.py --day 20261214 --exclude follower_2:600,350,
# docs/records/experiments/2026-12-14_real-test.md 자리 넓히기 절. 높이 (팔 1 처짐) 는 보지 않는다.
# 같은 날 보정에 안 쓴 8자리를 --tip-fix 로 찍어 모두 3mm 안 → Skill 기본값에 켬 (사용자 결정).
TIP_FIX = {
    "follower_1": TipFix(
        m=((-0.0392, -0.0782), (0.0155, -0.0413)),
        c=(30.79, 7.83),
        ref=MAT_BIAS_REF["follower_1"],
        box=((20.0, 230.0), (290.0, 415.0)),  # 그날 찍은 손끝 자리 (맞춤 · 확인)
        old=((95.0, 255.0), (260.0, 375.0)),  # 12/14 이전 확인 범위 (Codex 12/14 F1)
    ),
    "follower_2": TipFix(
        m=((-0.0183, 0.0420), (-0.0354, -0.0091)),
        c=(-15.00, 21.26),
        ref=MAT_BIAS_REF["follower_2"],
        box=((320.0, 560.0), (270.0, 415.0)),
        old=((380.0, 480.0), (280.0, 375.0)),
    ),
}
# 시험 도구의 재기 · 칸 사이 옮기기에서 매트 가까이 내려가려면 (--grasp-z) --allow-outside 가 있어야
# 하는 팔과 그 높이. 이 두 모드는 아무 자리 (재기는 확인 범위보다 넓은 PROBE_AREA) · 높이 · 보정이나
# 받으므로 그대로 막는다. 전달 칸 모드 (--to-slot) 는 Skill 기본값 (pick_place.DEFAULT_SETUPS) 을
# 따르고, 팔 2 도 12/09 부터 확인 범위 안이면 낮게 잡는다.
LOW_Z_UNCHECKED_MM = {"follower_2": 30.0}
SPEED_PCT, SPEED_MAX = 10.0, 20.0
# 조각을 안 쥔 이동 걸음의 속도 (12/17 사용자 결정 "안 쥔 이동은 빠르게, 쥔 이동은 지금 속도로",
# 20%). 안 쥔 이동 = 다 닫혀 빈 것이 확인된 집게 또는 열린 집게로 가는 move 걸음 (접기 · 준비
# 자세 · 집으러 가는 길 · 건넨 뒤 돌아가는 길). 그래도 SPEED_PCT 그대로인 걸음:
# - 쥔 걸음 · 집게를 움직이는 걸음 · 처짐을 재는 걸음 · 쥔 것을 모르고 집게가 반쯤 닫힌 걸음
# - 집기 · 놓기 자리 위 수직 걸음 (spot_xy) — 조각을 치지 않게
# - 집게를 연 직후 첫 걸음 — 손바닥 · 칸에서 물러나는 길 (사람 손 곁)
# 빈 집게 (다 닫혀 확인됨) 걸음은 이어 보낸다 (12/15 "툭툭 끊기지 않게").
FREE_SPEED_PCT = 20.0
EMPTY_SPEED_PCT = FREE_SPEED_PCT  # 예전 이름 (12/15)
HELD_SETTLE_S = 0.3  # 이어 가다 길 검사에 걸려 멈춘 뒤, 한 걸음씩 다시 보기 전에 기다리는 시간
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
# 쥐는 점 보정: 실제로 쥐는 점 = IK 손끝 목표 + 집게 축 어긋남 (GRASP_SHIFT)
#   + 매트 어긋남 (MAT_BIAS).
# 이 집게는 한쪽 손가락이 고정이라 닫으면 조각이 고정 손가락에 붙는다 → 닫히는 축(집게 y)에서
# 움직이는 손가락 쪽(-y)으로 어긋난다. 옆(집게 x)으로도 어긋난다.
# 12/03 쥐어 보기 4개 값으로 맞춤 (집게 축 2 + 매트 2, 남는 자유도 없음 · 팔 반복 오차 3~5mm):
#   A (150, 330) 앞뒤로 닫힘: 옆(매트 x) +12.75, 닫힘(매트 y) -8.75
#   B (220, 360) 좌우로 닫힘: 닫힘(매트 x) +10.25, 옆(매트 y) +5.75
# 그 뒤 20회 (12/03 오후) 에서 고정 손가락과 블록 사이에 약 7mm 틈이 남아 쥘 때 블록이 고정 손가락
# 쪽으로 밀리고, 놓을 때도 그쪽으로 7mm 치우침 (A y +7.1 · B x -7.0) → 닫힘 성분 -6.0 → +1.0.
# 그 뒤 4회 (매 회 블록 다시 놓음): 닫힘 방향 0, 옆 방향 B y +10 · A x -10 (반대 부호 = 두 자리
# 손가락 옆 어긋남의 차이 10mm) → A 손끝 목표 x +5, B 손끝 목표 y -5 로 반씩 나눔
# (닫힘 방향은 그대로).
# 네 값 모두 A (150, 330) · B (220, 360) 두 자리에 맞춘 것이라 다른 자리에서는 확인하지 않았다.
GRASP_SHIFT_MM = (8.5, -4.0)  # 집게 x · y 축 (mm)
# 12/08 팔 1 다시 보정(#213) 뒤 T 집기에서 집게가 조각보다 사용자 쪽으로 약 5mm 모자람 (재석 눈대중)
# → 손끝 목표를 +y 로 5mm (손끝 목표 = 조각 - 보정이라 y 값을 5 뺌). 한 칸에서만 본 값.
MAT_BIAS_MM = (-0.75, -2.75)  # 매트 x · y (mm)
GRIPPER = 5  # 관절 순서에서 집게 자리

# ---------------- 다른 조각과 부딪히지 않기 (#16 · 정리 경로) ----------------
# 집게 손가락 크기 (위에서 본). 실물을 재지 않은 가정 값 (확인 필요) — 크게 잡아 두면 덜 위험하다.
FINGER_THICK_MM = 8.0  # 손가락 한 개 두께 (닫히는 방향)
FINGER_WIDTH_MM = 20.0  # 손가락 폭 (닫히는 방향과 직각)
OPEN_GAP_MM = 45.0  # 집게를 연 손가락 사이 (ArmSetup.open_pct 기준, 가정)
# 옆 조각과 이만큼은 떨어져 지나간다 (위에서 본 거리 · 높이 둘 다)
CLEAR_XY_MM = 3.0
# 위 높이를 정할 때 해 보는 간격과, 처음 높이(ABOVE_MM)보다 더 올려 볼 수 있는 만큼
ABOVE_STEP_MM = 5.0
ABOVE_RAISE_MAX_MM = 40.0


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
    # "move" | "close" | "open" | "shut" (빈 집게 닫기 — 쉬는 자리에서, 안 닫히면 GRIP_BLOCKED)
    kind: str = "move"
    # 집기 · 놓기 자리 위에서 수직으로만 움직이는 걸음 (내려가기 · 들기 · 집게) 이면
    # 그 자리 매트 x · y
    spot_xy: tuple[float, float] | None = None
    # 손으로 가르친 자세로 가는 걸음만: step_guard 의 범위 · 가장 낮은 높이를 이 값으로 바꾼다
    guard_area: object = None
    guard_floor_mm: float | None = None
    # 쥔 조각이 있는 걸음: 관절 → (손끝 x, 손끝 y, 손끝과 쥔 조각 중 가장 낮은 높이) (held_low)
    guard_tip: object = None
    # True: 지금(출발점)이 이미 guard_floor_mm 아래면 (팔 처짐) 바닥 = 출발점 — 거기서 더
    # 내려가지만 않으면 된다. 출발점이 기준 이상이면 기준 그대로 (Codex R9).
    # 칸 위 ↔ 놓기 · 집게 열기처럼 비어 있는 칸에서만 쓴다.
    guard_floor_rel: bool = False
    # 처짐 보정 (execute 에 sag 를 줄 때만): "measure" = 도착 뒤 읽고 다시 명령,
    # "apply" = 앞에서 구한 값을 더해 보냄, "" = 안 씀 (app/skills/sag.py)
    sag: str = ""
    # 옆 조각 위를 지나는 걸음: (장애물들, 손끝에서 쥔 것 · 손가락이 닿는 수평 반지름 mm,
    # 쥔 조각 가장 낮은 점 함수 또는 None, 지금 자세에서 떠나는 빈 집게 걸음인가,
    # 쥔 조각 칸 함수 (held_shapes) 또는 None — 있으면 원 대신 이것으로 본다).
    # step_guard 가 지금 자세에서 다시 본다 (clear_problem).
    guard_clear: tuple | None = None
    # 빈 집게 닫기 (shut) 만: 닫기 전 손끝이 그 걸음 자세의 손끝에서 arrive_tol_mm 안에 와야 한다.
    # arrive_tip = 관절 5개 → 손끝 (x, y, z) mm. 없으면 관절만 본다 (SHUT_ARRIVE_DEG)
    arrive_tip: object = None
    arrive_tol_mm: float | None = None
    # 빈 집게 닫기 (shut) 만: 손끝 (x, y, z) → 아직 닫으면 안 되는 이유 (예: "건넴 띠 안") 또는 "".
    # 도착 기준 안이어도 이유가 있으면 기다리고, 시간 안에 안 풀리면 닫지 않고 세운다
    arrive_away: object = None


@dataclass
class Plan:
    steps: list[Step]
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Obstacle:
    """매트 위 다른 물체 한 칸 (위에서 본 볼록 다각형 + 꼭대기 높이 mm)."""

    poly: tuple[tuple[float, float], ...]
    top_mm: float
    name: str = ""


def cell_polys(corners: Sequence[Sequence[float]]) -> list[tuple[tuple[float, float], ...]]:
    """grasp.piece_corners 결과 (칸마다 8점) → 칸마다 위에서 본 네모 (4점, 둘레 순서)."""
    out = []
    pts = [tuple(float(v) for v in p) for p in corners]
    for i in range(0, len(pts), 8):
        c = pts[i : i + 8]
        # piece_corners 순서: (du, dv) = (-,-) (-,+) (+,-) (+,+), 각각 z 두 개
        a, b, d, e = c[0], c[2], c[6], c[4]  # (-,-) → (-,+) → (+,+) → (+,-)
        out.append(tuple((p[0], p[1]) for p in (a, b, d, e)))
    return out


def piece_obstacles(corners: Sequence[Sequence[float]], name: str = "") -> list[Obstacle]:
    """조각 칸 모서리 (grasp.piece_corners) → 칸마다 장애물 (꼭대기 = 그 칸 윗면)."""
    pts = [tuple(float(v) for v in p) for p in corners]
    polys = cell_polys(pts)
    return [
        Obstacle(poly, max(p[2] for p in pts[8 * i : 8 * i + 8]), name)
        for i, poly in enumerate(polys)
    ]


def finger_polys(
    x: float, y: float, yaw_deg: float, gap_mm: float
) -> list[tuple[tuple[float, float], ...]]:
    """손가락 두 개가 위에서 차지하는 네모. yaw_deg = 닫히는 방향, gap_mm = 손가락 사이."""
    r = math.radians(yaw_deg)
    ux, uy = math.cos(r), math.sin(r)  # 닫히는 방향
    vx, vy = -uy, ux  # 직각
    out = []
    for side in (-1.0, 1.0):
        lo, hi = gap_mm / 2, gap_mm / 2 + FINGER_THICK_MM
        w = FINGER_WIDTH_MM / 2
        quad = []
        for s, t in ((lo, -w), (hi, -w), (hi, w), (lo, w)):
            quad.append((x + side * s * ux + t * vx, y + side * s * uy + t * vy))
        out.append(tuple(quad))
    return out


def lean_of(r: np.ndarray) -> tuple[float, float]:
    """집게 축 (frame) → 손끝에서 1mm 올라갈 때 집게가 옆으로 나가는 거리 (매트 x, y). 수직 = 0."""
    return float(r[0, 2] / r[2, 2]), float(r[1, 2] / r[2, 2])


def leaning(poly, lean: Sequence[float], height_mm: float):
    """기운 손가락이 손끝부터 height_mm 위까지 위에서 덮는 둘레. 수직이면 poly 그대로."""
    if height_mm <= 0 or (lean[0] == 0 and lean[1] == 0):
        return poly
    dx, dy = lean[0] * height_mm, lean[1] * height_mm
    return tuple(hull([*poly, *((x + dx, y + dy) for x, y in poly)]))


def _proj(poly, ax: float, ay: float) -> tuple[float, float]:
    v = [p[0] * ax + p[1] * ay for p in poly]
    return min(v), max(v)


def hull(pts: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """볼록 껍질 (monotone chain). 점이 셋보다 적으면 []."""
    p = sorted(set(pts))
    if len(p) < 3:
        return []

    def cross(o, a, b) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list = []
    upper: list = []
    for seq, out in ((p, lower), (reversed(p), upper)):
        for q in seq:
            while len(out) >= 2 and cross(out[-2], out[-1], q) <= 0:
                out.pop()
            out.append(q)
    got = lower[:-1] + upper[:-1]
    return got if len(got) >= 3 else []


def polys_overlap(p, q, gap: float = 0.0) -> bool:
    """볼록 다각형 둘이 겹치거나 gap 보다 가까우면 True (분리축 검사, gap 만큼 넓혀 봄)."""
    for poly in (p, q):
        n = len(poly)
        for i in range(n):
            (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
            ax, ay = y0 - y1, x1 - x0
            ln = math.hypot(ax, ay)
            if ln == 0:
                continue
            ax, ay = ax / ln, ay / ln
            a0, a1 = _proj(p, ax, ay)
            b0, b1 = _proj(q, ax, ay)
            if a1 + gap <= b0 or b1 + gap <= a0:
                return False
    return True


def point_poly_dist(x: float, y: float, poly) -> float:
    """점과 볼록 다각형 사이 거리 (안이면 0)."""
    n = len(poly)
    inside_all = True
    best = math.inf
    sign = None
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        cross = (x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)
        s = cross >= 0
        if sign is None:
            sign = s
        elif s != sign and abs(cross) > 1e-9:
            inside_all = False
        dx, dy = x1 - x0, y1 - y0
        ln2 = dx * dx + dy * dy
        t = 0.0 if ln2 == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / ln2))
        best = min(best, math.hypot(x - (x0 + t * dx), y - (y0 + t * dy)))
    return 0.0 if inside_all else best


def clear_problem(
    pts, obstacles: Sequence[Obstacle], reach_mm: float, from_start: bool = False
) -> str:
    """지나는 점들 (x, y, 가장 낮은 z) 이 옆 물체에 닿을 수 있으면 이유, 아니면 "".

    점에서 reach_mm (쥔 조각 · 손가락이 수평으로 뻗는 만큼) + CLEAR_XY_MM 안에 물체가 있으면
    그 점의 가장 낮은 높이가 물체 꼭대기 + CARRY_MARGIN_MM 이상이어야 한다.
    from_start=True (지금 자세에서 떠나는 빈 집게 걸음): 출발점이 이미 그 물체 곁(reach_mm +
    CLEAR_XY_MM 안)에 기준보다 낮게 있으면, 그 물체에 대해서만 출발 높이보다 더 내려가지 않으면
    된다 (이미 있는 자리 때문에 막지 않음, guard_floor_rel 과 같음). 출발점에서 떨어진 물체는
    기준 그대로 — 낮게 멈춘 팔이 그 높이로 다른 조각 위를 지나지 않게.
    """
    z0 = float(pts[0][2]) if pts else 0.0
    near0 = (
        {
            id(ob)
            for ob in obstacles
            if point_poly_dist(float(pts[0][0]), float(pts[0][1]), ob.poly)
            <= reach_mm + CLEAR_XY_MM
        }
        if from_start and pts
        else set()
    )
    for p in pts:
        x, y, z = float(p[0]), float(p[1]), float(p[2])
        for ob in obstacles:
            need = ob.top_mm + CARRY_MARGIN_MM
            if id(ob) in near0:
                need = min(need, z0)
            if z >= need:
                continue
            if point_poly_dist(x, y, ob.poly) <= reach_mm + CLEAR_XY_MM:
                who = f" {ob.name}" if ob.name else ""
                return (
                    f"지나는 길에서 옆 물체{who}(꼭대기 {ob.top_mm:.0f}mm) 위를 "
                    f"{z:.1f}mm 로 지납니다 (기준 {need:.1f}mm 이상)"
                )
    return ""


def path_qs(q_from, q_to, n: int = 12) -> list[np.ndarray]:
    """관절 공간에서 똑바로 갈 때 지나는 관절값 (path_tips 와 같은 점들)."""
    a, b = np.asarray(q_from[:5], float), np.asarray(q_to[:5], float)
    return [a + (b - a) * i / n for i in range(n + 1)]


def held_shapes(
    tip: Callable[[Sequence[float]], np.ndarray],
    frame: Callable[[Sequence[float]], np.ndarray],
    q_grasp: Sequence[float],
    corners: Sequence[Sequence[float]],
    finger_gap_mm: float | None = None,
) -> Callable[[Sequence[float]], list[tuple[tuple, float]]]:
    """쥔 조각의 칸들이 자세 q 에서 어디 있나 → [(위에서 본 둘레, 그 칸의 가장 낮은 z)].

    corners 는 grasp.piece_corners (칸마다 8점). held_low 와 같은 기준으로 옮긴다.
    둘레는 8점 모두의 볼록 껍질 — 집게가 기울면 칸 윗면이 밑면보다 옆으로 나온다 (Codex R14-F5).
    finger_gap_mm: 주면 그만큼 벌린 손가락 두 개의 끝도 한 칸처럼 넣는다 (조각 옆으로 나온 손가락).
    """
    corners = [tuple(float(v) for v in p) for p in corners]
    if finger_gap_mm is not None:
        c0, r0 = np.asarray(tip(q_grasp), float), np.asarray(frame(q_grasp), float)
        w, r = FINGER_WIDTH_MM / 2, finger_gap_mm / 2 + FINGER_THICK_MM
        # 한 칸처럼 8점 (네모 꼭짓점마다 두 번). 닫히는 축 = 집게 y, 높이는 손끝
        for u in (-w, w):
            for v in (-r, r):
                corners += [tuple(c0 + r0 @ np.array([u, v, 0.0]))] * 2
    pts_at = held_points(tip, frame, q_grasp, corners)

    def f(q: Sequence[float]) -> list[tuple[tuple, float]]:
        pts = pts_at(q)
        cells = [pts[i : i + 8] for i in range(0, len(pts), 8)]
        return [
            (tuple(hull([(float(p[0]), float(p[1])) for p in c])), min(float(p[2]) for p in c))
            for c in cells
        ]

    return f


def shapes_problem(
    qs, shape_at: Callable, obstacles: Sequence[Obstacle], extra_mm: float = 0.0
) -> str:
    """지나는 자세마다 쥔 조각 칸 (shape_at) 이 옆 물체와 위에서 겹치면서 꼭대기 + 여유보다
    낮으면 이유, 아니면 "". 조각의 실제 칸 모양을 쓴다 (원으로 넓히지 않음).
    extra_mm: 여유에 더할 높이 (계획할 때 팔 처짐 몫)."""
    for q in qs:
        for poly, low in shape_at(q):
            for ob in obstacles:
                need = ob.top_mm + CARRY_MARGIN_MM + extra_mm
                if low >= need:
                    continue
                if polys_overlap(poly, ob.poly, CLEAR_XY_MM):
                    who = f" {ob.name}" if ob.name else ""
                    return (
                        f"쥔 조각이 옆 물체{who}(꼭대기 {ob.top_mm:.0f}mm) 위를 "
                        f"{low:.1f}mm 로 지납니다 (기준 {need:.1f}mm 이상)"
                    )
    return ""


def reach_of(center_xy: Sequence[float], corners: Sequence[Sequence[float]]) -> float:
    """잡는 점에서 쥔 조각 모서리까지 가장 먼 수평 거리 (옮길 때 조각이 뻗는 반지름)."""
    cx, cy = float(center_xy[0]), float(center_xy[1])
    far = max(math.hypot(float(p[0]) - cx, float(p[1]) - cy) for p in corners)
    return max(far, OPEN_GAP_MM / 2 + FINGER_THICK_MM)


Solver = Callable[
    [float, float, float, float, Sequence[float] | None, bool], Sequence[float] | None
]


def mat_solver(arm_id: str, down_bias: bool = True, tilt_deg: float = 0.0) -> Solver:
    """매트 좌표 → 명령 관절 5개. 내려가는 자세(down=True)는 팔꿈치 명령 보정을 더한다 (12/02).

    down_bias=False 면 보정을 넣지 않는다. 12/02 보정은 접힌 자세에서 내려올 때 잰 값이라
    바로 위에서 내려올 때도 맞는지는 아직 모른다 (12/03 잡는 점이 바깥쪽으로 약 16mm 어긋남).
    tilt_deg: 위 · 아래 자세 모두 집게를 이만큼 기울인다 (ik.mat_to_joints).
    """

    def solve(x, y, z, yaw, seed, down):
        r = ik.mat_to_joints(
            arm_id, x, y, z, yaw, seed_deg=seed, from_folded=down and down_bias, tilt_deg=tilt_deg
        )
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
    fix: TipFix | None = None,
) -> GraspAim:
    """조각 가운데 · 실제 닫히는 방향 → IK 손끝 목표.

    위 자세를 한 번 풀어 집게 축이 매트에서 어디를 보는지 (고정 손가락이 어느 쪽인지) 알아낸 뒤
    그 축으로 shift 만큼 뺀 점을 손끝 목표로 한다. fix 가 있으면 자리마다 다른 어긋남도 뺀다.
    """
    yaw_ik = s.yaw - IK_YAW_OFFSET_DEG
    q = solve(s.x, s.y, above, yaw_ik, None if seed is None else list(seed[:5]), False)
    if q is None:
        raise ValueError(f"({s.x:.0f}, {s.y:.0f}) 위를 집게 수직으로 풀 수 없습니다")
    return _aim_from(axes, q, s, shift, bias, fix)


def _aim_from(
    axes: Axes, q: Sequence[float], s: Spot, shift, bias, fix: TipFix | None = None
) -> GraspAim:
    """손목이 관절 q 쪽일 때 조각 가운데 s 를 쥐는 손끝 목표."""
    gx, gy = axes(q)
    off = shift[0] * np.asarray(gx) + shift[1] * np.asarray(gy) + np.asarray(bias, dtype=float)
    x, y = float(s.x - off[0]), float(s.y - off[1])
    if fix is not None:
        x, y = fix.keep_ref(x, y)
        # 넓힌 범위 중 손끝으로도 · 집기로도 확인 안 한 자리는 계획하지 않는다 (Codex 12/14 F1)
        bad = fix.unchecked(s.x, s.y, x, y)
        if bad:
            raise ValueError(bad)
    tip = Spot(x, y, s.yaw - IK_YAW_OFFSET_DEG)
    return GraspAim(tip, (float(gy[0]), float(gy[1])), tuple(float(v) for v in q))


def fixed_bias(bias: Sequence[float], fix: TipFix | None, at: Spot) -> tuple[float, float]:
    """손끝 목표 at 으로 보낼 때 실제 손끝 − 보낸 목표 (held_turning 용).

    fix 가 없으면 bias 그대로."""
    if fix is None:
        return float(bias[0]), float(bias[1])
    d = fix.bias_at(at.x, at.y)
    return float(bias[0]) + float(d[0]), float(bias[1]) + float(d[1])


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
        return (
            "손목이 반대쪽 해를 골라 고정 손가락이 바뀌었습니다"
            " — 쥐는 점이 어긋나므로 출발하지 않습니다"
        )
    return ""


def plan_grasp(
    axes: Axes,
    make: Callable[[GraspAim], Plan],
    aim: GraspAim,
    s: Spot,
    shift: Sequence[float],
    bias: Sequence[float] = (0.0, 0.0),
    fix: TipFix | None = None,
) -> Plan:
    """make(aim) 로 계획한다. 내려간 자세의 손목이 aim 과 반대쪽이면 그쪽 기준으로 밀림을 다시
    계산해 한 번 더 계획한다 (결정 15, grasp.yaml wrist_again). 그래도 어긋나면 ValueError.

    계획의 "A 로 내려감" 걸음과 바로 앞 걸음 (A 위) 을 본다. 다시 계획한 것은 둘이 같은 쪽이어야
    한다 — 내려가면서 손목이 180° 돌면 옆 조각을 친다.
    """
    plan = make(aim)
    i = next(n for n, st in enumerate(plan.steps) if st.name == "A 로 내려감")
    bad = jaw_problem(axes, plan.steps[i].joints, aim)
    if not bad:
        return plan
    if not grasp_config.load().wrist_again:
        raise ValueError(bad)
    aim = _aim_from(axes, plan.steps[i].joints[:5], s, shift, bias, fix)
    plan = make(aim)
    i = next(n for n, st in enumerate(plan.steps) if st.name == "A 로 내려감")
    for st in plan.steps[max(0, i - 1) : i + 1]:
        bad = jaw_problem(axes, st.joints, aim)
        if bad:
            raise ValueError(bad)
    return plan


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


def grip_frame(arm_id: str, q5: Sequence[float]) -> np.ndarray:
    """명령 관절 5개 → 집게 x · y · z 축 (매트 좌표, 3×3 열). 쥔 조각이 기울어진 모양 계산용."""
    c = ik.CALIB_MAT[arm_id]
    m = c.mount
    if not m.table_y_is_left:
        raise ValueError("table_y_is_left=False 는 지원하지 않습니다")
    r = ik.fk(list(q5[:5]), offsets_deg=c.offsets_deg)[:3, :3]
    a = math.radians(m.forward_deg)
    ca, sa = math.cos(a), math.sin(a)
    return np.array([[ca, -sa, 0.0], [sa, ca, 0.0], [0.0, 0.0, 1.0]]) @ r


def turned_seed(axes: Axes, q: Sequence[float], turn_deg: float) -> tuple[float, ...]:
    """관절 q 에서 집게를 turn_deg (위에서 봐서 반시계) 돌린 손목 — 놓는 자세 IK 시작값."""

    def yaw(r: Sequence[float]) -> float:
        gx = axes(r)[0]
        return math.degrees(math.atan2(float(gx[1]), float(gx[0])))

    out = [float(v) for v in q[:5]]
    step = out[:4] + [out[4] + 1.0]
    sign = 1.0 if (yaw(step) - yaw(out) + 180.0) % 360.0 > 180.0 else -1.0
    out[4] += sign * turn_deg
    return tuple(out)


def turned_by(frame: Callable, q_from: Sequence[float], q_to: Sequence[float]) -> float:
    """쥔 조각이 자세 q_from → q_to 에서 매트 위로 돈 각도 (°, 반시계, -180 ~ 180)."""
    r = np.asarray(frame(q_to[:5]), float) @ np.asarray(frame(q_from[:5]), float).T
    return math.degrees(math.atan2(float(r[1, 0]), float(r[0, 0])))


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


def finger_low_tip(
    tip: Callable[[Sequence[float]], np.ndarray],
    frame: Callable[[Sequence[float]], np.ndarray],
    gap_mm: float = OPEN_GAP_MM,
) -> Callable[[Sequence[float]], np.ndarray]:
    """손끝 함수: 손가락 끝 사이 점 대신 가장 낮은 손가락 끝 (x · y 는 가운데 그대로).

    집게가 기울면 닫히는 축 (집게 y 축, IK_YAW_OFFSET_DEG 참고) 을 따라 한쪽 손가락이 가운데보다
    낮아진다. 집게 값을 mm 로 바꾸지 못하므로 다 벌렸다고 (gap_mm) 보고 손가락 바깥 끝까지
    (+ FINGER_THICK_MM) 본다 (Codex 12/13 F2: 높이 지나는 길).
    """
    reach = gap_mm / 2 + FINGER_THICK_MM

    def f(q):
        p = np.array(tip(q), dtype=float)
        ax = np.asarray(frame(q), float)[:, 1]  # 닫히는 축 = 집게 y
        p[2] -= abs(float(ax[2])) * reach
        return p

    return f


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


def carry_heights(grasp_z: float, above: float, obstacle_top_mm: float) -> tuple[float, float]:
    """쥐고 옮기는 길의 바닥과 A 위 높이 → (carry_z, above). 안전 범위 밖이면 ValueError.

    A 위: 쥔 조각 바닥 (손끝 − grasp_z) 이 carry_z 이상이게 먼저 올린 **뒤에** 높이를 본다
    (결정 12) — 2층 칸 (37.5mm) 을 잡으면 기본 50mm 가 모자라지만 올리면 되는데, 올리기 전 값으로
    보면 늘 거절됐다.
    """
    if not math.isfinite(float(obstacle_top_mm)):
        raise ValueError("높이: 숫자가 아닙니다")
    carry_z = max(float(obstacle_top_mm), 25.0) + CARRY_MARGIN_MM
    above = max(float(above), carry_z + grasp_z)
    bad = height_problem(grasp_z, above)
    if bad:
        raise ValueError(bad)
    return carry_z, above


class AboveTooHigh(ValueError):
    """A 위 · B 위 자세가 안 풀림 — 더 높은 위 높이는 해 볼 것 없다."""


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
    obstacles: Sequence[Obstacle] | None = None,
    held_at: Callable[[Sequence[float]], Callable] | None = None,
    held_reach_mm: float | None = None,
    fit_above: bool = False,
    held_shape_at: Callable[[Sequence[float]], Callable] | None = None,
) -> Plan:
    """A 에서 집어 B 에 놓는 자세 목록. 못 풀면 ValueError (그 이유를 담아). 팔은 움직이지 않는다.

    start: 지금 관절 6개 (집게 포함). 앞 자세를 다음 IK 의 시작값으로 써서 팔이 덜 돈다.
        None 이면 출발 길 검사를 건너뛴다 (--plan-only).
    area: ((x0, x1), (y0, y1)) 를 주면 지나는 길 전체가 그 안 (여유 AREA_MARGIN_MM) 이어야 한다.
    place_z: B 에 놓는 손끝 높이. None 이면 grasp_z.
    seeds: (A 위, B 위) IK 시작값. 주면 start · 앞 자세 대신 이것으로 풀어, 출발 자세와
        상관없이 쥐는 점을 계산할 때와 같은 손목 해를 고른다 (12/04 팔 2: 0° 자세에서
        출발하니 90° 집기가 손목 180° 뒤집힌 해를 골라 고정 손가락이 반대쪽 → 넓게 잡음).

    옆 물체와 부딪히지 않기 (#16, obstacles 를 줄 때만 — 안 주면 예전과 똑같다):
    - obstacles: 옮기는 조각을 뺀 매트 위 물체 (칸마다 Obstacle).
    - 빈 집게로 가는 길 (출발 → A 위): 손가락이 닿는 반지름 안의 물체 꼭대기 + 여유 위로.
    - 쥐고 가는 길 (A 위 → B 위): 쥔 조각의 가장 낮은 점 (held_at(A 집는 자세), 없으면
      손끝 − grasp_z) 이 held_reach_mm (쥔 조각이 수평으로 뻗는 만큼) 안 물체 꼭대기 + 여유 위로.
      held_shape_at(A 집는 자세) 을 주면 원 대신 쥔 조각의 실제 칸 (held_shapes) 으로 본다.
    - 위 높이: above 에서 시작해 ABOVE_STEP_MM 씩 ABOVE_RAISE_MAX_MM 까지 올려 처음 되는 높이.
      fit_above=True 면 더 낮은 높이 (잡는 · 놓는 높이 + 20mm 부터) 도 해 본다 — 옆이 비면
      덜 올라가 길이 짧아진다. 실제 팔로 확인 전이라 기본은 False.
    - 실제로 움직일 때도 같은 기준으로 걸음마다 다시 본다 (Step.guard_clear).
    """
    if obstacles is None:
        return _plan_ab(
            solve, tip, start, a, b, open_pct, close_pct, grasp_z, above, area, place_z, seeds
        )
    pz = grasp_z if place_z is None else place_z
    lo = max(grasp_z, pz) + 20.0 if fit_above else above
    hi = above + ABOVE_RAISE_MAX_MM
    heights = []
    h = math.ceil(lo / ABOVE_STEP_MM) * ABOVE_STEP_MM if fit_above else above
    while h <= hi + 1e-9:
        heights.append(h)
        h += ABOVE_STEP_MM
    obs = tuple(obstacles)
    empty_reach = OPEN_GAP_MM / 2 + FINGER_THICK_MM
    reach = empty_reach if held_reach_mm is None else max(held_reach_mm, empty_reach)
    why: list[str] = []
    for h in heights:
        try:
            plan = _plan_ab(
                solve, tip, start, a, b, open_pct, close_pct, grasp_z, h, area, place_z, seeds
            )
        except AboveTooHigh as e:  # 팔을 편 쪽이 막힌 것이라 더 높으면 더 멀다 (12/13 계산)
            why.append(f"위 {h:.0f}mm: {e}")
            break
        except ValueError as e:
            why.append(f"위 {h:.0f}mm: {e}")
            continue
        q_down = plan.steps[1].joints
        if held_at is not None:
            held = held_at(q_down[:5])
        else:

            def held(q: Sequence[float]) -> np.ndarray:
                t = np.asarray(tip(q), float)
                return np.array([t[0], t[1], t[2] - grasp_z])

        a_up, b_up = plan.steps[0].joints, plan.steps[4].joints
        shape = None if held_shape_at is None else held_shape_at(q_down[:5])
        bad = ""
        if start is not None:
            bad = clear_problem(path_tips(tip, start, a_up), obs, empty_reach, True)
            bad = bad and f"출발→A 위 (빈 집게): {bad}"
        if not bad and shape is not None:
            bad = shapes_problem(path_qs(a_up, b_up), shape, obs)
            bad = bad and f"A 위→B 위 (쥐고): {bad}"
        elif not bad:
            bad = clear_problem(path_tips(held, a_up, b_up), obs, reach)
            bad = bad and f"A 위→B 위 (쥐고): {bad}"
        if bad:
            why.append(f"위 {h:.0f}mm: {bad}")
            continue
        steps = list(plan.steps)
        steps[0] = replace(steps[0], guard_clear=(obs, empty_reach, None, True, None))
        steps[4] = replace(steps[4], guard_clear=(obs, reach, held, False, shape))
        notes = [*plan.notes, f"위 높이 {h:.0f}mm (옆 물체 {len(obs)}칸 검사)"]
        return Plan(steps, notes)
    # 길 검사에서 막힌 이유를 먼저 보여 준다 (그보다 높은 곳은 IK 로 못 풀린 경우가 많다)
    shown = [w for w in why if "옆 물체" in w][:2] or why[-2:]
    raise ValueError("옆 물체와 부딪히지 않는 길이 없습니다 — " + " · ".join(shown))


def _plan_ab(
    solve: Solver,
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float] | None,
    a: Spot,
    b: Spot,
    open_pct: float,
    close_pct: float,
    grasp_z: float,
    above: float,
    area,
    place_z: float | None,
    seeds: tuple[Sequence[float] | None, Sequence[float] | None] | None,
) -> Plan:
    """plan_pick_place 의 한 높이 계산 (옆 물체는 보지 않음)."""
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
            raise (ValueError if down else AboveTooHigh)(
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
        # 놓고 빠진 뒤 B 위에서 빈 집게를 닫는다 — 다음 집기는 A 위에서 다시 연다 (12/09)
        shut_step("B 위 — 빈 집게 닫기", poses["b_above"], close_pct, tip=tip),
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
        if name.startswith("출발"):
            _start_area_problem(name, pts, area)
        bad = area_problem(pts, area) or floor_problem(pts, MIN_PATH_Z_MM)
        if bad:
            raise ValueError(f"{name}: {bad}")
        notes.append(f"{name}: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")
    return Plan(steps, notes)


# ---------------- 손으로 가르친 자세에 놓기 (전달 칸) ----------------
# 가르친 자세의 높이 기준 — 손끝과 쥔 조각 모서리 중 가장 낮은 점 (held_low, 집게가 기울면
# 조각 모서리가 손끝보다 많이 낮아진다).
# - 쥐고 옮기는 길 · 칸 위: 가장 낮은 점 ≥ (다른 물체 중 가장 높은 꼭대기, 적어도 한 칸 25mm)
#   + CARRY_MARGIN_MM. 기본 CARRY_CLEAR_MM = 25 + 2.5.
# - 칸 위 ↔ 놓는 자세 (칸 ± AREA_MARGIN_MM 안에서만): 가장 낮은 점 ≥ 0 → 매트를 누르지 않는다.
CARRY_MARGIN_MM = 2.5
CARRY_CLEAR_MM = 25.0 + CARRY_MARGIN_MM
# 가르치기 도구 표시용 손끝 기준 (집게가 수직, 바닥 칸 가운데 12.5mm 를 쥘 때와 같은 값)
RELEASE_MIN_Z_MM = GRASP_Z_MM
TAUGHT_ABOVE_MIN_Z_MM = GRASP_Z_MM + CARRY_CLEAR_MM  # 40mm
JOINT_LIMITS = (tuple(float(v) for v in ik.QMIN), tuple(float(v) for v in ik.QMAX))


def joint_limits(arm_id: str) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """그 팔이 실제로 갈 수 있는 관절 1~5 범위.

    손목 돌리기는 팔마다 다르다 (ik.ArmCalib.roll_range_deg, 팔 1 은 케이블 때문에 -70° 까지).
    """
    lo, hi = list(JOINT_LIMITS[0]), list(JOINT_LIMITS[1])
    c = ik.CALIB_MAT.get(arm_id)
    if c is not None:
        lo[4], hi[4] = max(lo[4], c.roll_range_deg[0]), min(hi[4], c.roll_range_deg[1])
    return tuple(lo), tuple(hi)


def held_low(
    tip: Callable[[Sequence[float]], np.ndarray],
    frame: Callable[[Sequence[float]], np.ndarray],
    q_grasp: Sequence[float],
    corners: Sequence[Sequence[float]],
) -> Callable[[Sequence[float]], np.ndarray]:
    """쥔 조각을 따라가는 '가장 낮은 점' 함수.

    관절 → (손끝 x, 손끝 y, 손끝 · 조각 모서리 중 가장 낮은 z).

    집는 자세 q_grasp 의 계산 손끝 tip(q_grasp) 과 조각 모서리 corners (매트 좌표) 의 관계를
    집게 축 (frame) 기준으로 고정해 두고, 다른 자세에서 같은 관계로 모서리를 옮긴다.
    잡는 점이 아니라 계산 손끝을 기준으로 삼는다 — 쥘 때 손끝을 보정만큼 옮겨 보내므로
    (aim_grasp) 집게와 함께 도는 점은 계산 손끝이다.
    """
    pts = held_points(tip, frame, q_grasp, corners)

    def f(q: Sequence[float]) -> np.ndarray:
        t = np.asarray(tip(q), float)
        low = min([float(t[2])] + [float(p[2]) for p in pts(q)])
        return np.array([t[0], t[1], low])

    return f


def held_turning(
    tip: Callable[[Sequence[float]], np.ndarray],
    frame: Callable[[Sequence[float]], np.ndarray],
    aim: Spot,
    bias: Sequence[float],
    corners: Sequence[Sequence[float]],
    fix: TipFix | None = None,
) -> tuple[Callable, Callable]:
    """조각을 돌려 놓을 때의 (held_low, held_shapes) — 집는 자세를 받아 쥔 조각 함수를 준다.

    쥔 조각과 함께 도는 것은 실제 손끝 = 보낸 목표 aim + 매트 쪽 보정 bias 다. 계산 손끝에는 bias 와
    내려갈 때의 관절 명령 보정이 빠져 있어, 그대로 쓰면 그 차이까지 조각과 함께 돈다. 돌리지 않으면
    집는 쪽 · 놓는 쪽이 같아 드러나지 않는다.
    """
    off = np.array([float(bias[0]), float(bias[1]), 0.0])
    shifted = real_tip(tip, fix)  # 위치별 몫은 자세마다 다시 계산 (Codex 12/14 F2)

    def real(q: Sequence[float]) -> np.ndarray:
        return np.asarray(shifted(q), float) + off

    def moved(q_grasp: Sequence[float]) -> list[np.ndarray]:
        t = np.asarray(tip(q_grasp), float)
        d = np.array([t[0] - aim.x, t[1] - aim.y, 0.0])
        return [np.asarray(p, float) + d for p in corners]

    return (
        lambda q: held_low(real, frame, q, moved(q)),
        lambda q: held_shapes(real, frame, q, moved(q)),
    )


def held_points(
    tip: Callable[[Sequence[float]], np.ndarray],
    frame: Callable[[Sequence[float]], np.ndarray],
    q_grasp: Sequence[float],
    points: Sequence[Sequence[float]],
) -> Callable[[Sequence[float]], list[np.ndarray]]:
    """쥔 조각의 점들 (집을 때 매트 좌표) 이 다른 자세 q 에서 어디 있나 (held_low 와 같은 기준)."""
    r0 = np.asarray(frame(q_grasp), float)
    c0 = np.asarray(tip(q_grasp), float)
    local = [r0.T @ (np.asarray(p, float) - c0) for p in points]

    def f(q: Sequence[float]) -> list[np.ndarray]:
        t = np.asarray(tip(q), float)
        r = np.asarray(frame(q), float)
        return [t + r @ v for v in local]

    return f


@dataclass(frozen=True)
class TaughtPlace:
    """손으로 가르친 놓는 자세 — 관절 5개 (도, 집게 빼고). 집게 값은 실행할 때 정한다.

    above: 칸 위 (쥔 조각이 매트 · 이웃 칸에 닿지 않는 높이).
    release: 놓는 자세 (쥔 조각 바닥이 매트 위 약 1cm).
    읽은 관절값을 그대로 보낸다 (IK 보정 · 처짐 보정을 더하지 않음) → 실제로는 처짐만큼 조금
    낮게 갈 수 있으니 조각이 매트에 닿기 전 높이로 가르친다.
    """

    above: tuple[float, ...]
    release: tuple[float, ...]


def taught_problem(t: TaughtPlace, limits=JOINT_LIMITS) -> str:
    """관절 수 · 숫자 · 범위를 본다. 문제가 없으면 "".

    limits: (최소 5개, 최대 5개). 범위 밖 값은 서보가 잘라서 계획과 다른 길로 가므로 거절한다.
    None (범위 안 봄) 은 관절 자리에 매트 좌표를 쓰는 가짜 IK 테스트만 쓴다 (Kinematics.limits).
    """
    for name, q in (("above", t.above), ("release", t.release)):
        if len(q) != 5:
            return f"{name}: 관절 5개가 아닙니다 ({len(q)}개)"
        for i, v in enumerate(q):
            if not math.isfinite(v):
                return f"{name}: 관절 {i + 1} 값 {v} 이 숫자가 아닙니다"
            if limits is not None and not limits[0][i] <= v <= limits[1][i]:
                lim = f"{limits[0][i]:.0f} ~ {limits[1][i]:.0f}"
                return f"{name}: 관절 {i + 1} 값 {v} 이 범위 ({lim}) 밖"
    return ""


LIFT_MM = 50.0  # 가르친 자세로 옮기기 전, A 위에서 쥔 채 더 들어 올리는 높이 (12/04)
# 먼 칸에서는 50mm 를 다 못 든다 (관절 범위) → 되는 만큼만 (결정 13). 옆 물체 높이를 알 때만 쓴다
LOWER_LIFTS_MM = (40.0, 30.0)
# 실제 팔은 계산보다 처진다 (RELEASE_CLEAR_MM 과 같은 12/04 값). 덜 들면 이만큼 더 남아야 한다
CARRY_SAG_MM = 15.0
HELD_GAP_MM = 25.0  # 조각 한 칸을 쥔 손가락 사이


def lift_pose(
    tip: Callable[[Sequence[float]], np.ndarray],
    q: Sequence[float],
    dz: float,
    limits=JOINT_LIMITS,
    tol_mm: float = 1.0,
) -> tuple[float, ...]:
    """q 의 손끝을 그 자리에서 dz 만큼 위로 — 관절 2 · 3 · 4 만 바꾼다 (집게 수직은 안 지킴).

    수직 IK 는 A 위 60mm 근처까지만 풀려서, 여기서는 손끝 위치만 맞추고 관절 변화는 작게
    (감쇠 최소제곱). 못 맞추거나 범위 밖이면 ValueError.
    """
    x = np.array([float(v) for v in q[:5]])
    goal = np.asarray(tip(x), float) + np.array([0.0, 0.0, float(dz)])
    for _ in range(100):
        f = np.asarray(tip(x), float) - goal
        if math.hypot(*f) < tol_mm / 10:  # np.linalg.norm 은 되풀이하면 다른 스레드를 굶긴다
            break
        jac = np.zeros((3, 3))
        for k, i in enumerate((1, 2, 3)):
            d = np.zeros(5)
            d[i] = 1e-3
            jac[:, k] = (np.asarray(tip(x + d), float) - np.asarray(tip(x), float)) / 1e-3
        x[[1, 2, 3]] += np.linalg.solve(jac.T @ jac + np.eye(3), -jac.T @ f)
    if math.hypot(*(np.asarray(tip(x), float) - goal)) > tol_mm:
        raise ValueError(f"A 위에서 {dz:.0f}mm 더 들어 올릴 수 없습니다")
    if limits is not None and not all(limits[0][i] <= x[i] <= limits[1][i] for i in range(5)):
        raise ValueError(f"A 위에서 {dz:.0f}mm 더 들어 올리면 관절 범위 밖입니다")
    return tuple(float(v) for v in x)


# 가르친 놓는 자세를 계산으로 올려 맞추기 (12/08, 아무 방향으로 놓인 조각 건네기).
# 가르친 자세는 집게가 기울어 있어, 조각을 어느 칸 · 방향으로 쥐었느냐에 따라 쥔 조각 끝이
# 매트 아래로 내려가는 계산이 나온다 (12/08 실물: 대각선 T → -11 ~ -25mm 로 거절).
# 그럴 때 손끝 x, y 는 그대로 두고 (관절 2 · 3 · 4 만) 쥔 조각 가장 낮은 점이 아래 높이가 될
# 때까지 올린다. 가르친 자세에서 이만큼 넘게 올려야 하면 쓰지 않는다 (실물 확인 전 값).
# 올려 맞춘 놓는 자세에서 쥔 조각 가장 낮은 점 (계산). 실제 팔은 놓는 자세에서 계산보다 처진다
# (12/04 팔 2: 계산 31 → 읽은 16mm, 15mm) → 처져도 매트를 누르지 않게 그만큼 남긴다.
# 가르친 놓는 자세도 조각 바닥 약 1cm 위로 가르쳤다 (TaughtPlace). 놓을 때 이 높이에서 떨어진다.
RELEASE_CLEAR_MM = 15.0
MAX_TAUGHT_RAISE_MM = 40.0  # 가르친 자세에서 올려도 되는 손끝 높이 상한
TAUGHT_GAP_MM = 10.0  # 칸 위 자세 손끝은 놓는 자세 손끝보다 이만큼은 높게
# 올려 맞출 때 기준보다 이만큼 더 (검사는 기준 그대로 — 경계에서 떨어지지 않게, Codex 12/08 P2)
LIFT_BUFFER_MM = 0.5


def lift_held(
    tip: Callable[[Sequence[float]], np.ndarray],
    held: Callable[[Sequence[float]], np.ndarray],
    q: Sequence[float],
    need: float,
    what: str,
    z0: float | None = None,
    limits=JOINT_LIMITS,
) -> tuple[float, ...]:
    """q 를 손끝 x, y 그대로 (관절 2 · 3 · 4) 올려 쥔 조각 가장 낮은 점이 need + LIFT_BUFFER_MM.

    이미 need 이상이면 그대로. z0 (가르친 손끝 높이, None 이면 q 의 높이) 에서 MAX_TAUGHT_RAISE_MM
    넘게 올려야 하면 ValueError. 손목이 기울어 있어 올리면 쥔 조각 기울기도 조금 바뀐다 →
    몇 번 다시 맞춘다.
    """
    q = tuple(float(v) for v in q[:5])
    if float(held(q)[2]) >= need:
        return q
    z0 = float(tip(q)[2]) if z0 is None else float(z0)
    goal = need + LIFT_BUFFER_MM
    for _ in range(4):
        gap = goal - float(held(q)[2])
        if gap <= 0.05:
            break
        rise = float(tip(q)[2]) + gap - z0
        if rise > MAX_TAUGHT_RAISE_MM:
            raise ValueError(
                f"{what}를 쥔 조각에 맞추려면 가르친 자세보다 {rise:.0f}mm 올려야 합니다 "
                f"(상한 {MAX_TAUGHT_RAISE_MM:.0f}mm)"
            )
        try:
            q = lift_pose(tip, q, gap, limits)
        except ValueError as e:
            raise ValueError(f"{what}를 {gap:.0f}mm 올릴 수 없습니다 ({e})") from None
    if float(held(q)[2]) < need:
        raise ValueError(f"{what}를 쥔 조각에 맞게 올리지 못했습니다")
    return q


def raise_taught(
    tip: Callable[[Sequence[float]], np.ndarray],
    held: Callable[[Sequence[float]], np.ndarray],
    t_up: Sequence[float],
    t_rel: Sequence[float],
    carry_z: float,
    limits=JOINT_LIMITS,
) -> tuple[tuple[float, ...], tuple[float, ...], float, float]:
    """가르친 두 자세 (칸 위 t_up · 놓는 t_rel) 를 쥔 조각에 맞게 올린다.

    - 놓는 자세: 쥔 조각 가장 낮은 점 < 0 이면 RELEASE_CLEAR_MM (처짐 여유) 이 되게 올린다.
    - 칸 위 자세: 가장 낮은 점 < carry_z 이거나 놓는 자세보다 TAUGHT_GAP_MM 높지 않으면 올린다.
    손끝 x, y 는 그대로 (lift_pose: 관절 2 · 3 · 4). 이미 맞으면 그대로 돌려준다.
    돌려주는 값: (칸 위, 놓는 자세, 칸 위 올린 mm, 놓는 자세 올린 mm). 못 맞추면 ValueError.
    """
    up = tuple(float(v) for v in t_up[:5])
    rel = tuple(float(v) for v in t_rel[:5])
    z_rel0, z_up0 = float(tip(rel)[2]), float(tip(up)[2])

    if float(held(rel)[2]) < 0.0:
        rel = lift_held(tip, held, rel, RELEASE_CLEAR_MM, "놓는 자세", z_rel0, limits)
    need_up = carry_z
    # 칸 위 → 놓는 자세가 위에서 내려오는 걸음이 되게 (놓는 자세를 올렸으면 칸 위도 따라 올림)
    gap_up = float(tip(rel)[2]) + TAUGHT_GAP_MM - float(tip(up)[2])
    if gap_up > 0:
        need_up = max(need_up, float(held(up)[2]) + gap_up)
    if float(held(up)[2]) < need_up:
        up = lift_held(tip, held, up, need_up, "칸 위 자세", z_up0, limits)
    return up, rel, float(tip(up)[2]) - z_up0, float(tip(rel)[2]) - z_rel0


def reach_pose(
    tip: Callable[[Sequence[float]], np.ndarray],
    q: Sequence[float],
    goal_mm: Sequence[float],
    limits=JOINT_LIMITS,
    tol_mm: float = 1.0,
    iters: int = 300,
) -> tuple[float, ...]:
    """손끝을 매트 위 goal_mm (x, y, z) 로 — 관절 1~4 만 바꾸고 집게 기울기는 따지지 않는다.

    건넴 띠 위처럼 집게를 수직으로 세우면 닿지 않는 곳에 쓴다 (D-20: 건넬 때는 기울여도 된다).
    q 에서 출발해 관절 변화가 작은 해를 찾는다 (감쇠 최소제곱, 관절 범위 안으로 자름).
    손목 돌리기(관절 5)는 q 그대로. 못 맞추면 ValueError.
    """
    x = np.array([float(v) for v in q[:5]])
    goal = np.asarray([float(v) for v in goal_mm[:3]])
    lo = None if limits is None else np.asarray(limits[0], float)
    hi = None if limits is None else np.asarray(limits[1], float)
    for _ in range(iters):
        f = np.asarray(tip(x), float) - goal
        if math.hypot(*f) < tol_mm / 10:  # np.linalg.norm 은 되풀이하면 다른 스레드를 굶긴다
            break
        jac = np.zeros((3, 4))
        for k in range(4):
            d = np.zeros(5)
            d[k] = 1e-3
            jac[:, k] = (np.asarray(tip(x + d), float) - np.asarray(tip(x), float)) / 1e-3
        x[:4] += np.linalg.solve(jac.T @ jac + 0.5 * np.eye(4), -jac.T @ f)
        if lo is not None:
            x = np.clip(x, lo, hi)
    err = math.hypot(*(np.asarray(tip(x), float) - goal))
    if not math.isfinite(err) or err > tol_mm:
        raise ValueError(
            f"손끝을 ({goal[0]:.0f}, {goal[1]:.0f}, 높이 {goal[2]:.0f}) 로 보낼 수 없습니다 "
            f"(남는 거리 {err:.0f}mm)"
        )
    return tuple(float(v) for v in x)


# ---------------- 팔마다 집게 상태 (빈손 기록, 12/09) ----------------
# execute 가 집게 걸음을 확인할 때마다 팔 객체에 적는다 (JobArm 은 진짜 팔에 적는다):
# "empty" = 다 닫힘을 확인함 (빈 집게 닫기 shut · 놓친 집기), "held" = 쥔 것을 확인함,
# None = 모름 (집게 열기만 확인한 것 포함 — 열린 집게에 조각이 끼여 남을 수 있다).
# 대기 · 접기에서 빈 집게를 닫는 것은 "empty" 인 팔만 (Codex 재검토 F3 — 집게 값만으로는
# 쥔 조각과 빈 집게를 가를 수 없다). 원격조작 · 토크 끄기는 robot 쪽에서 None 으로 지운다.
GRIP_EMPTY = "empty"
GRIP_HELD = "held"


def note_grip(arm, state: str | None) -> None:
    """팔에 집게 상태를 적는다. 적을 수 없는 팔 (가짜 등) 이면 그냥 지나간다."""
    try:
        arm.grip_state = state
    except Exception:
        pass


def grip_state(arm) -> str | None:
    """팔에 적힌 집게 상태. 적힌 적이 없거나 읽을 수 없으면 None (모름)."""
    try:
        v = getattr(arm, "grip_state", None)
    except Exception:
        return None
    return v if v in (GRIP_EMPTY, GRIP_HELD) else None


SHUT_ARRIVE_DEG = 8.0  # 빈 집게 닫기 전 그 자리에 왔다: 관절 5개 모두 이만큼 안 (처짐 포함)
SHUT_ARRIVE_S = 3.0  # 그만큼 기다려도 안 오면 닫지 않고 세운다
# 손끝 기준 (tip 을 줄 때): 그 걸음 자세의 손끝에서 이만큼 안. 12/14 실물: 조각을 놓고 기다리는
# 자리로 돌아온 팔이 21 · 26mm 로 4번 서서 [종료] 가 중단됨 → 15 → 30 (사용자 결정)
SHUT_ARRIVE_MM = 30.0


def shut_step(
    name: str,
    q: Sequence[float],
    close_pct: float,
    guard: dict | None = None,
    tip: Callable | None = None,
    tol_mm: float = SHUT_ARRIVE_MM,
    away: Callable | None = None,
) -> Step:
    """쉬는 자리 q (관절 5개) 에서 빈 집게를 닫는 걸음 (kind "shut", 12/09).

    팔은 움직이지 않는다 (앞 걸음 목표와 같은 관절). guard 는 앞 걸음의 범위 · 바닥을 그대로 쓰되
    "지금보다 더 내려가지 않음" (guard_floor_rel) 으로 — 도착해 처진 팔에서 닫기가 막히지 않게.
    tip 을 주면 닫기 전 실제 손끝이 q 의 손끝에서 tol_mm 안이어야 한다 (execute arrived —
    관절 몇 도 차이로도 손끝이 띠 위에 남을 수 있다, Codex 재검토 NEW-1).
    away(손끝) 를 주면 (tip 필요) 그 이유가 "" 일 때만 닫는다 — 대기 자리가 띠 끝에 붙어 있어
    도착 기준 안인데 손끝이 아직 띠 안인 경우 (Codex 4차 NEW-1).
    close_pct · tol_mm 이 숫자가 아니거나 범위 밖이면 ValueError.
    """
    c = float(close_pct)
    if not math.isfinite(c) or not 0.0 <= c <= 100.0:
        raise ValueError(f"집게 닫기값 {close_pct} 이 0~100 밖입니다")
    t = float(tol_mm)
    if not math.isfinite(t) or t <= 0:
        raise ValueError(f"도착 기준 {tol_mm} mm 가 0 보다 커야 합니다")
    g = dict(guard or {})
    if g.get("guard_area") is not None or g.get("guard_floor_mm") is not None:
        g["guard_floor_rel"] = True
    if away is not None and tip is None:
        raise ValueError("away 는 tip (손끝 계산) 과 같이 줘야 합니다")
    if tip is not None:
        g["arrive_tip"], g["arrive_tol_mm"] = tip, t
    if away is not None:
        g["arrive_away"] = away
    return Step(name, (*(float(v) for v in q[:5]), c), "shut", **g)


def park_pose(
    tip: Callable[[Sequence[float]], np.ndarray],
    seed: Sequence[float],
    q_from: Sequence[float],
    park: Sequence[float],
    area,
    guard: dict,
    limits=JOINT_LIMITS,
    roll: float | None = None,
) -> tuple[float, ...]:
    """놓은 뒤 쉬는 자세: 손끝을 park (x, y, z) 로 (reach_pose, seed 에서 출발). 못 쓰면 ValueError.

    - park 손끝은 확인 범위 area ± AREA_MARGIN_MM 안 → 다음 명령의 출발 검사(같은 여유)를 통과한다.
    - q_from (전달 칸 위) → 쉬는 자세 길이 guard (guard_area · guard_floor_mm) 를 지킨다.
    - roll: 쉬는 자세의 손목 돌림 (관절 5, 도, config wrist_roll). 주면 관절 5 를 그 값으로 두고
      손끝을 맞춘다 — 놓을 때 돌린 손목(RELEASE_ROLLS)이 쉬는 자리에 남지 않게 (12/08).
      돌리는 걸음도 같은 guard 로 본다. None 이면 seed 의 손목 그대로 (예전 동작).
    """
    x, y, z = (float(v) for v in park[:3])
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError("쉬는 자리: 숫자가 아닙니다")
    # 대기 자세 설정(config_v2._standby)과 같은 기준: 확인 범위 ± AREA_MARGIN_MM (칸 바로 옆에
    # 쉬어 위 카메라에서 칸을 가리지 않게, 12/08). 그 길은 아래 guard 로 따로 본다.
    if area is not None and not inside(area, x, y, AREA_MARGIN_MM):
        raise ValueError(f"쉬는 자리 ({x:.0f}, {y:.0f}) 가 확인 범위 밖")
    seed = [float(v) for v in seed[:5]]
    if roll is not None:
        r = float(roll)
        if not math.isfinite(r):
            raise ValueError(f"쉬는 자리 손목 돌림 {roll} 이 숫자가 아닙니다")
        # 범위로 잘려 다른 값으로 조용히 가지 않게 (reach_pose 는 관절 범위로 자른다).
        # limits None (가짜 IK) 이면 범위 검사 없음
        if limits is not None and not limits[0][4] <= r <= limits[1][4]:
            lo, hi = limits[0][4], limits[1][4]
            raise ValueError(f"쉬는 자리 손목 돌림 {roll} 도가 관절 5 범위 ({lo:g}~{hi:g}) 밖")
        seed[4] = r
    q = reach_pose(tip, seed, (x, y, z), limits)
    pts = path_tips(tip, q_from, q)
    bad = area_problem(pts, guard.get("guard_area")) or floor_problem(
        pts, float(guard.get("guard_floor_mm") or 0.0)
    )
    if bad:
        raise ValueError(f"전달 칸 위→쉬는 자리: {bad}")
    return q


def cover_area(*boxes):
    """네모들 ((x0, x1), (y0, y1)) 을 함께 덮는 네모. 하나라도 None 이면 None (범위 검사 없음)."""
    if any(b is None for b in boxes):
        return None
    return (
        (min(b[0][0] for b in boxes), max(b[0][1] for b in boxes)),
        (min(b[1][0] for b in boxes), max(b[1][1] for b in boxes)),
    )


def plan_pick_taught(
    solve: Solver,
    tip: Callable[[Sequence[float]], np.ndarray],
    start: Sequence[float] | None,
    a: Spot,
    place: TaughtPlace,
    slot_area,
    open_pct: float,
    close_pct: float,
    grasp_z: float = GRASP_Z_MM,
    above: float = ABOVE_MM,
    area=None,
    limits=JOINT_LIMITS,
    held_at: Callable[[Sequence[float]], Callable] | None = None,
    obstacle_top_mm: float = 25.0,
    center_at: Callable[[Sequence[float]], Callable] | None = None,
    rolls: Sequence[float] = (0.0,),
    lift_mm: float = LIFT_MM,
    a_seed: Sequence[float] | None = None,
    park: Sequence[float] | None = None,
    park_roll: float | None = None,
    lower_lifts: Sequence[float] = (),
    obstacles: Sequence[Obstacle] | None = None,
    shape_at: Callable[[Sequence[float]], Callable] | None = None,
) -> Plan:
    """A 에서 수직으로 집어, 손으로 가르친 자세(place)로 전달 칸(slot_area)에 놓는 자세 목록.

    수직 IK 가 닿지 않는 전달 칸에 쓴다. 못 풀면 ValueError. 집기는 plan_pick_place 와 같은 검사.
    slot_area: 고른 칸 ((x0, x1), (y0, y1)). 길의 범위는 가르친 자세가 아니라 이 칸으로 정한다.
    - 놓는 자세 손끝은 칸 안, 칸 위 자세 손끝은 칸 ± AREA_MARGIN_MM 안
      (다른 칸에 적은 자세 · 옮긴 칸 거절).
    - center_at(집는 자세) 가 준 함수 (관절 → 쥔 조각 가운데 매트 좌표) 가 있으면, 놓는 자세에서
      조각 가운데도 칸 안이어야 한다 (가운데에서 먼 칸을 쥐면 손끝은 칸 안이어도 조각이 밖).
    - 높이는 held_at(집는 자세) 가 준 함수 (held_low: 손끝과 쥔 조각 모서리 중 가장 낮은 점) 로
      본다. None 이면 집게가 수직인 채 바닥 칸을 쥔 것으로 보고 손끝 − grasp_z 를 쓴다.
    - 쥐고 옮기는 길 (A 위 → 칸 위): 확인 범위 area 와 칸을 함께 덮는 네모 안,
      가장 낮은 점 ≥ max(obstacle_top_mm, 25) + CARRY_MARGIN_MM
      (obstacle_top_mm: 매트 위 다른 물체 중 가장 높은 꼭대기 — 세운 조각은 50mm).
    - 칸 위 ↔ 놓는 자세 · 집게 열기: 칸 ± AREA_MARGIN_MM 안, 가장 낮은 점 ≥ 0 (매트를 누르지 않게).
    - 놓은 뒤 빈 집게로 칸 위 → A 위 (확인 범위 안) 로 돌아온다 → 다음 명령도 확인 범위에서 출발.
    park: 매트 (x, y, z) mm. 주면 A 위 대신 이 자리로 돌아온다 — A 위에서 쉬면 팔이
      위 카메라에서 A 칸을 가려 다음 명령이 조각을 못 본다 (12/07 통합 시험).
      손끝이 확인 범위 area 안이고, 칸 위 → 그 자리 길이 돌아오는 길 기준을 지킬 때만 쓴다.
      못 가면 예전처럼 A 위로 돌아오고 notes 에 이유.
    park_roll: 쉬는 자리의 손목 돌림 (관절 5, 도). None 이면 A 위 자세의 손목 그대로 (park_pose).
    실제로 움직일 때도 같은 기준으로 걸음마다 다시 본다
    (Step.guard_area · guard_floor_mm · guard_tip).
    lift_mm: A 위에서 쥔 채 이만큼 더 들어 올린 뒤 (lift_pose) 칸 위로 옮긴다. A 위 (수직 IK,
    50mm 안팎) 에서 바로 옮기면 집게가 기우는 동안 쥔 조각이 낮게 지나고, 팔이 처지면
    옮기는 길 기준(carry)을 못 넘는다 (12/04 실제 팔: 계획 30mm → 처진 출발 11mm). 0 이면 안 함.
    lower_lifts: lift_mm 로 안 되면 차례로 해 볼 낮은 들기 (LOWER_LIFTS_MM, 결정 13). 든 자세에서
    쥔 조각이 옮기는 길 기준보다 CARRY_SAG_MM 넘게 높을 때만 쓴다.
    obstacles · shape_at: 매트 위 다른 물체 (칸마다) · 집는 자세 → 쥔 조각 칸 함수 (held_shapes).
    덜 들었을 때 전달 칸 위까지 가는 길 전체가 옆 물체 높이 + 여유 + CARRY_SAG_MM 위인지 보고,
    움직일 때도 걸음마다 다시 본다 (Codex R14-F6). 둘 중 하나라도 None 이면 lower_lifts 를 안 쓴다.
    a_seed: A 위 IK 시작값 (쥐는 점 계산의 해). 주면 start 대신 써서 출발 자세와 상관없이 같은
    손목 해를 고른다 (plan_pick_place 의 seeds 와 같은 이유).
    rolls: 가르친 두 자세의 손목 돌리기(관절 5)에 더해 볼 각도, 앞에서부터 처음 되는 것을 쓴다.
    가르친 자세는 집게가 기울어 있어, 잡은 칸 옆으로 뻗은 조각은 기운 쪽 끝이 매트에 닿는다.
    손목을 돌리면 뻗은 쪽이 기울지 않는 축으로 가서 들린다 (손끝 위치는 거의 그대로).
    """
    bad = gripper_problem(open_pct, close_pct) or taught_problem(place, limits)
    if bad:
        raise ValueError(bad)
    # A 위: 쥔 조각 바닥(손끝 − grasp_z)이 carry_z 이상 — 세운 조각이 있으면 더 높게
    carry_z, above = carry_heights(grasp_z, above, obstacle_top_mm)
    seed = None if start is None else list(start[:5])
    if a_seed is not None:  # 쥐는 점을 계산할 때와 같은 손목 해 (plan_pick_place seeds)
        seed = list(a_seed[:5])
    q_up = solve(a.x, a.y, above, a.yaw, seed, False)
    q_dn = None if q_up is None else solve(a.x, a.y, grasp_z, a.yaw, list(q_up[:5]), True)
    if q_up is None or q_dn is None:
        raise ValueError(
            f"A ({a.x:.0f}, {a.y:.0f}, 방향 {a.yaw:.0f}°) 를 집게 수직으로 풀 수 없습니다"
        )
    up = tuple(float(v) for v in q_up[:5])
    dn = tuple(float(v) for v in q_dn[:5])
    if held_at is not None:
        held = held_at(dn)
    else:

        def held(q: Sequence[float]) -> np.ndarray:
            t = np.asarray(tip(q), float)
            return np.array([t[0], t[1], t[2] - grasp_z])

    lift_guard = {"guard_area": area, "guard_floor_mm": float(tip(up)[2]) - 5.0}

    # 낮은 곳 (놓친 자리 등) 에서 출발하면 먼저 그 자리에서 A 위 높이까지 수직으로 든다
    # (band_handover.plan_pick_hold 와 같음). 12/14 팔 1 깊게 잡기 뒤 놓친 자리가 손끝 10mm 라
    # "출발→A 위" 바닥 기준 (MIN_PATH_Z_MM) 에 걸려 다시 집기가 거절됐다 (12/15, a8)
    s0 = None if start is None else tuple(float(v) for v in start[:5])
    rise, first, rise_note = None, [], ""
    if s0 is not None:
        t0 = np.asarray(tip(s0), float)
        if float(t0[2]) < MIN_PATH_Z_MM:
            rise = lift_pose(tip, s0, above - float(t0[2]), limits)
            pts = path_tips(tip, s0, rise)
            _start_area_problem("출발→그 자리에서 들기", pts, area)
            bad = step_guard(tip, area)(s0, rise, (float(t0[0]), float(t0[1])))
            if bad:
                raise ValueError(f"출발→그 자리에서 들기: {bad}")
            grip0 = float(start[GRIPPER]) if len(start) > GRIPPER else open_pct
            first = [Step("그 자리에서 들기", (*rise, grip0), spot_xy=(t0[0], t0[1]))]
            rise_note = f"출발 손끝 {float(t0[2]):.0f}mm → 그 자리에서 먼저 듦"

    near_by = tuple(obstacles or ())
    shape = shape_at(dn) if near_by and shape_at is not None else None

    def build(
        hi_q: tuple[float, ...],
        less: bool,
        t_up: tuple[float, ...],
        t_rel: tuple[float, ...],
        droll: float,
        raised: tuple[float, float] = (0.0, 0.0),
    ) -> Plan:
        tip_up, tip_rel = tip(t_up), tip(t_rel)
        low_up, low_rel = float(held(t_up)[2]), float(held(t_rel)[2])
        if not inside(slot_area, tip_rel[0], tip_rel[1]):
            raise ValueError(
                f"가르친 놓는 자세의 손끝 ({tip_rel[0]:.0f}, {tip_rel[1]:.0f}) 이 고른 칸 밖입니다 "
                "— 칸 id · 팔이 맞는지, 칸을 옮겼는지 확인하고 다시 가르치세요"
            )
        if center_at is not None:
            c = np.asarray(center_at(dn)(t_rel), float)
            if not inside(slot_area, c[0], c[1]):
                raise ValueError(
                    f"놓을 때 조각 가운데 ({c[0]:.0f}, {c[1]:.0f}) 가 고른 칸 밖 (이 잡는 자리로는)"
                )
        if not inside(slot_area, tip_up[0], tip_up[1], AREA_MARGIN_MM):
            raise ValueError(
                f"가르친 칸 위 자세의 손끝 ({tip_up[0]:.0f}, {tip_up[1]:.0f}) 이 고른 칸에서 "
                f"{AREA_MARGIN_MM:.0f}mm 넘게 벗어납니다 — 칸 바로 위로 다시 가르치세요"
            )
        if low_rel < 0.0:
            raise ValueError(
                f"가르친 놓는 자세에서 쥔 조각의 가장 낮은 곳이 {low_rel:.1f}mm — 0 보다 낮으면 "
                "쥔 조각이 매트를 누릅니다. 조금 높게 (또는 덜 기울여) 다시 가르치세요"
            )
        if low_up < carry_z:
            raise ValueError(
                f"가르친 칸 위 자세에서 쥔 조각의 가장 낮은 곳이 {low_up:.1f}mm — "
                f"{carry_z:.1f}mm 보다 낮으면 옮기는 동안 쥔 조각이 다른 칸의 조각에 닿을 수 "
                "있습니다. 더 높게 다시 가르치세요"
            )
        wide = cover_area(area, slot_area)
        notes = [
            f"가르친 칸 위 손끝 {tip_up[2]:.0f}mm (조각 최저 {low_up:.0f}mm) · "
            f"놓는 자세 손끝 {tip_rel[2]:.0f}mm (조각 최저 {low_rel:.0f}mm)"
            + (f" · 손목 {droll:+.0f}° 돌려 놓음" if droll else "")
            + _raised_note(raised),
            *([rise_note] if rise_note else []),
        ]
        pts = path_tips(tip, up, dn)
        bad = area_problem(pts, area)
        if bad:
            raise ValueError(f"a_above→a_down: {bad}")
        drift = max(math.hypot(p[0] - a.x, p[1] - a.y) for p in pts)
        if drift > CORRIDOR_MM:
            raise ValueError(f"a_above→a_down: 내려가는 길이 수직선에서 {drift:.0f}mm 벗어납니다")
        out = {"guard_area": area, "guard_floor_mm": MIN_PATH_Z_MM}  # 출발 (빈 집게)
        # 쥐고 옮기는 걸음 · 칸 위에서 쥔 채 내리는 걸음 (높이 = 쥔 조각 포함 가장 낮은 점)
        carry = {"guard_area": wide, "guard_floor_mm": carry_z, "guard_tip": held}
        if less and shape is not None:
            bad = shapes_problem(path_qs(hi_q, t_up), shape, near_by, CARRY_SAG_MM)
            if bad:
                raise ValueError(f"들어 올린 자세→전달 칸 위: {bad}")
            carry["guard_clear"] = (near_by, 0.0, held, False, shape)
        # 실제 팔은 놓는 자세에서 처진다 (12/04 팔 2: 계산 31 → 읽은 16mm) → 칸 쪽 걸음은
        # 계획 때는 절대 기준, 움직일 때는 "지금보다 더 내려가지 않음" 도 받는다 (guard_floor_rel)
        near = {
            "guard_area": slot_area,
            "guard_floor_mm": 0.0,
            "guard_tip": held,
            "guard_floor_rel": True,
        }
        # 놓은 뒤 빈 집게: 칸 위로 빠지기 (놓는 손끝 − 5mm 까지) · 확인 범위로 돌아오기
        leave = {
            "guard_area": slot_area,
            "guard_floor_mm": float(tip_rel[2]) - 5.0,
            "guard_floor_rel": True,
        }
        back = {"guard_area": wide, "guard_floor_mm": MIN_PATH_Z_MM}
        rest, rest_name, rest_guard = up, "확인 범위로 돌아오기 (A 위)", back
        if park is not None:
            # A 위는 이미 carry_z 위라 옆 조각을 넘는다. 쉬는 자리는 아무 데나 될 수 있으니
            # 빈 집게도 매트 위 가장 높은 물체(obstacle_top_mm) 위로만 지나고 멈춘다
            # (Codex R-park F2).
            park_guard = {"guard_area": wide, "guard_floor_mm": max(MIN_PATH_Z_MM, carry_z)}
            try:
                rest = park_pose(tip, up, t_up, park, area, park_guard, limits, park_roll)
                rest_name, rest_guard = "쉬는 자리로 비키기 (칸을 가리지 않게)", park_guard
            except ValueError as e:
                rest = up
                notes.append(f"쉬는 자리 못 감 → A 위로 돌아옴: {e}")
        paths = [
            ("A 위→들어 올리기", up, hi_q, lift_guard),
            ("들어 올린 자세→전달 칸 위", hi_q, t_up, carry),
            ("전달 칸 위→놓는 자세", t_up, t_rel, near),
            ("놓는 자세→전달 칸 위 (빈 집게)", t_rel, t_up, leave),
            ("전달 칸 위→돌아오기", t_up, rest, rest_guard),
        ]
        if s0 is not None:
            paths.insert(0, ("출발→A 위", s0 if rise is None else rise, up, out))
        for name, q0, q1, g in paths:
            pts = path_tips(g.get("guard_tip") or tip, q0, q1)
            if name.startswith("출발"):
                _start_area_problem(name, pts, g["guard_area"])
            bad = area_problem(pts, g["guard_area"]) or floor_problem(pts, g["guard_floor_mm"])
            if bad:
                raise ValueError(f"{name}: {bad}")
            notes.append(f"{name}: 가장 낮은 곳 {min(p[2] for p in pts):.0f}mm")

        def j(q: tuple[float, ...], grip: float) -> tuple[float, ...]:
            return (*q, float(grip))

        steps = [
            *first,
            Step("A 위 (집게 열기)", j(up, open_pct)),
            Step("A 로 내려감", j(dn, open_pct), spot_xy=(a.x, a.y)),
            Step("집게 닫기", j(dn, close_pct), "close", spot_xy=(a.x, a.y)),
            Step("A 위로 들기", j(up, close_pct), spot_xy=(a.x, a.y)),
            *(
                [Step("쥔 채 더 들어 올리기", j(hi_q, close_pct), spot_xy=(a.x, a.y))]
                if hi_q != up
                else []
            ),
            Step("전달 칸 위 (가르친 자세)", j(t_up, close_pct), **carry),
            Step("놓는 자세 (가르친 자세)", j(t_rel, close_pct), **near),
            Step("집게 열기", j(t_rel, open_pct), "open", **near),
            Step("전달 칸 위로 빠지기", j(t_up, open_pct), **leave),
            Step(rest_name, j(rest, open_pct), **rest_guard),
            # 쉬는 자리에 온 뒤 빈 집게를 닫는다 (다 안 닫히면 GRIP_BLOCKED 로 세움, 12/09).
            # 다음 집기는 첫 걸음(A 위)에서 다시 연다
            shut_step(f"{rest_name} — 빈 집게 닫기", rest, close_pct, rest_guard, tip=tip),
        ]
        return Plan(steps, notes)

    def one(hi_q: tuple[float, ...], less: bool) -> Plan:
        def attempt(t_up, t_rel, droll, raised):
            return build(hi_q, less, t_up, t_rel, droll, raised)

        return try_taught(place, rolls, limits, attempt, held, tip, carry_z)

    lower = () if obstacles is None or shape_at is None else lower_lifts
    return try_lifts(tip, up, lift_mm, lower, limits, held, carry_z, one)


def try_lifts(
    tip: Callable[[Sequence[float]], np.ndarray],
    up: tuple[float, ...],
    lift_mm: float,
    lower_lifts: Sequence[float],
    limits,
    held: Callable[[Sequence[float]], np.ndarray],
    carry_z: float,
    make: Callable[[tuple[float, ...], bool], Plan],
) -> Plan:
    """A 위 (up) 에서 lift_mm, 안 되면 lower_lifts 차례로 들어 make(든 자세, 덜 들었나) 가 되는
    첫 계획.

    낮은 들기는 든 자세에서 쥔 조각 가장 낮은 점이 carry_z + CARRY_SAG_MM 이상일 때만.
    모두 안 되면 처음 들기 (lift_mm) 와 마지막 들기의 이유.
    출발 자세 문제 (StartOutsideArea) 는 들기와 상관없어 바로 올려 보낸다.
    """
    if lift_mm <= 0:
        return make(up, False)
    why: list[str] = []
    for lift in (lift_mm, *(v for v in lower_lifts if 0 < v < lift_mm)):
        try:
            hi_q = lift_pose(tip, up, lift, limits)
            low = float(held(hi_q)[2])
            if lift < lift_mm and low < carry_z + CARRY_SAG_MM:
                raise ValueError(f"{lift:.0f}mm 만 들면 쥔 조각이 {low:.0f}mm 라 낮음")
            plan = make(hi_q, lift < lift_mm)
        except StartOutsideArea:
            raise
        except ValueError as e:
            why.append(str(e))
            continue
        if lift < lift_mm:
            plan.notes.append(f"{lift_mm:.0f}mm 를 못 들어 {lift:.0f}mm 만 듦 ({why[0]})")
        return plan
    raise ValueError(" / ".join(dict.fromkeys((why[0], why[-1]))))


def _raised_note(raised: tuple[float, float]) -> str:
    up, rel = raised
    if up <= 0.05 and rel <= 0.05:
        return ""
    return f" · 가르친 자세를 계산으로 올림 (칸 위 +{up:.0f}mm, 놓는 자세 +{rel:.0f}mm)"


def try_taught(
    place: TaughtPlace,
    rolls: Sequence[float],
    limits,
    attempt: Callable[..., Plan],
    held: Callable[[Sequence[float]], np.ndarray],
    tip: Callable[[Sequence[float]], np.ndarray],
    carry_z: float,
) -> Plan:
    """가르친 자세 후보를 차례로 시도한다 (plan_pick_taught · plan_place_held 공통).

    1차: 가르친 자세 그대로, 손목 rolls 순서대로 (예전과 같음 — 실물 확인한 자세 먼저).
    2차: 1차가 모두 안 되면 같은 손목 순서로, 쥔 조각에 맞게 계산으로 올린 자세 (raise_taught).
    attempt(t_up, t_rel, droll, raised) 가 ValueError 를 내면 다음 후보. 다 안 되면 이유를 모아
    ValueError.
    """
    errors: list[str] = []
    lo, hi = (None, None) if limits is None else limits
    for fit in (False, True):
        for droll in rolls:
            t_up = tuple(float(v) for v in place.above)
            t_rel = tuple(float(v) for v in place.release)
            label = f"손목 {droll:+.0f}°" if droll else ""
            if fit:
                label = f"{label} 올려 맞춤".strip()
            if droll:
                t_up = (*t_up[:4], t_up[4] + float(droll))
                t_rel = (*t_rel[:4], t_rel[4] + float(droll))
                if lo is not None and not (
                    lo[4] <= t_up[4] <= hi[4] and lo[4] <= t_rel[4] <= hi[4]
                ):
                    if not fit:  # 같은 이유를 두 번 적지 않는다
                        errors.append(f"{label}: 관절 5 범위 ({lo[4]:.0f} ~ {hi[4]:.0f}) 밖")
                    continue
            raised = (0.0, 0.0)
            try:
                if fit:
                    t_up2, t_rel2, du, dr = raise_taught(tip, held, t_up, t_rel, carry_z, limits)
                    if du <= 0.05 and dr <= 0.05:
                        continue  # 올릴 게 없음 → 1차에서 본 그대로
                    t_up, t_rel, raised = t_up2, t_rel2, (du, dr)
                return attempt(t_up, t_rel, float(droll), raised)
            except StartOutsideArea:
                raise
            except ValueError as e:
                errors.append(f"{label}: {e}" if label else str(e))
    raise ValueError(" / ".join(errors))


@dataclass(frozen=True)
class Approach:
    """확인 범위 밖 (접힌 자세) 에서 바로 A 위로 출발하는 앞부분 (결정 4, 12/12).

    준비 자세를 거치지 않고, 움직이기 전에 집기 계획 전체 (앞부분 + A 위부터) 를 한 번에 세운다.
    길 모양 (사람처럼): 그 자리에서 펴며 높이 들기 → 높은 곳으로 A 바로 위까지 → A 위 통로
    안에서만 A 위 높이로 내려오기. 높이 지나는 동안은 집게가 수직이 아니어도 된다.
    만드는 곳: standby.fold_approach (접힌 자세일 때만). 붙이는 곳: join_approach.
    steps: 지금 자세 → from_q (그 자리에서 높이 들기). 이미 높으면 빈 튜플.
    from_q: 앞부분이 끝난 자세 (관절 5개) — 여기서 높은 곳으로 A 위까지 간다.
    area: 지나도 되는 범위 (확인 범위 + 받침 둘레, 사람 쪽은 넓히지 않음).
    floor_mm: 높이 지나는 길의 가장 낮은 높이 (standby.PASS_OVER_MM 이상).
    start_tip: 지금 손끝 (x, y, z) — 못 가면 StartOutsideArea 에 담는다.
    grip: 높이 지나는 동안의 집게 값 (지금 값 그대로). limits: 관절 범위.
    low_tip: 높이 지나는 길을 볼 손끝 함수 — 집게를 다 벌렸다고 보고 가장 낮은 손가락 끝
        (finger_low_tip). 집게 축을 모르면 None (손가락 끝 사이 점만 봄).
    """

    steps: tuple
    from_q: tuple[float, ...]
    area: object
    floor_mm: float
    start_tip: tuple[float, float, float]
    grip: float | None = None
    limits: object = JOINT_LIMITS
    low_tip: Callable | None = None


APPROACH_STEP_NAME = "그 자리에서 높이 들기"
APPROACH_HIGH_NAME = "높은 곳으로 A 위까지"
# A 바로 위 높은 점: 지나는 길 바닥 + 이 값 (처짐 여유). 큰 값부터 해 보고 관절이 안 닿으면 줄인다.
APPROACH_HIGH_MARGINS_MM = (20.0, 10.0, 5.0)


def join_approach(tip: Callable[[Sequence[float]], np.ndarray], plan: Plan, ap: Approach) -> Plan:
    """ap 의 앞부분 뒤에 plan 을 잇는다. plan 은 start=None 으로 세운 계획 (출발 길 검사 없음).

    plan 첫 걸음 (A 위, 집게 수직) 바로 위 높은 점 (손끝 x · y 그대로, 관절 2 · 3 · 4 만
    바꿈 = lift_pose) 을 넣는다.
    - from_q → 높은 점: ap.area 안 · 모든 점이 ap.floor_mm 이상 (매트 위 무엇보다 높이).
    - 높은 점 → A 위: A 위 수직 통로 (CORRIDOR_MM) 안에서만 내려온다. 첫 걸음에 옆 물체 검사
      (guard_clear) 가 있으면 그것도 본다.
    계획 검사와 실제로 움직이기 직전 검사 (step_guard) 가 같은 기준이다. 못 가면
    StartOutsideArea — 부르는 쪽 (두뇌) 은 예전처럼 대기 자세로 편 뒤 다시 한다.
    """
    first = plan.steps[0]
    q1 = tuple(float(v) for v in first.joints[:5])
    p1 = np.asarray(tip(q1), float)
    spot = (float(p1[0]), float(p1[1]))
    guard = step_guard(tip, ap.area)
    why: list[str] = []
    low_tip = ap.low_tip or tip  # 높이는 가장 낮은 손가락 끝으로 잰다 (F2)
    for margin in APPROACH_HIGH_MARGINS_MM:
        dz = ap.floor_mm + margin - float(np.asarray(low_tip(q1), float)[2])
        try:
            hi = lift_pose(low_tip, q1, dz, ap.limits) if dz > 0 else q1
        except ValueError as e:
            why.append(f"A 위 {ap.floor_mm + margin:.0f}mm: {e}")
            continue
        bad = guard(ap.from_q, hi, None, ap.area, ap.floor_mm, ap.low_tip)
        if bad:
            why.append(f"높이 지나기: {bad}")
            continue
        bad = guard(hi, q1, spot, ap.area, None, None, False, first.guard_clear)
        if bad:
            why.append(f"A 위로 내려오기: {bad}")
            continue
        break
    else:
        raise StartOutsideArea(
            "접힌 자세에서 바로 A 위로: " + " / ".join(why[-2:]), ap.start_tip, ap.start_tip
        )
    grip = float(first.joints[GRIPPER]) if ap.grip is None else float(ap.grip)
    high = Step(
        APPROACH_HIGH_NAME,
        (*hi, grip),
        guard_area=ap.area,
        guard_floor_mm=ap.floor_mm,
        guard_tip=ap.low_tip,
    )
    # 내려오는 걸음: 바닥 대신 A 위 수직 통로로 본다 (guard_floor_mm 이 있으면 통로를 안 봄)
    lead = replace(
        first,
        guard_area=ap.area,
        guard_floor_mm=None,
        guard_floor_rel=False,
        guard_tip=None,
        spot_xy=spot,
    )
    low = min(float(p[2]) for p in path_tips(low_tip, ap.from_q, hi))
    hz = float(np.asarray(tip(hi), float)[2])
    notes = [
        f"준비 자세 안 거치고 바로 출발 · 높이 지나기 가장 낮은 손가락 끝 {low:.0f}mm "
        f"(기준 {ap.floor_mm:.1f}mm) · A 바로 위 {hz:.0f}mm → A 위 {float(p1[2]):.0f}mm",
        *plan.notes,
    ]
    return Plan([*ap.steps, high, lead, *plan.steps[1:]], notes)


class StartOutsideArea(ValueError):
    """출발 자세(지금 팔 위치)가 확인한 범위 밖 — 계획 자체는 맞고, 팔을 먼저 옮겨야 하는 경우.

    tip_mm: 출발 손끝 (x, y, z) — 시작점 자체가 범위 밖일 때만 던진다. out_mm 은 같은 점 (x, y).
    """

    def __init__(self, message: str, tip_mm, out_mm):
        super().__init__(message)
        self.tip_mm = tuple(float(v) for v in tip_mm)
        self.out_mm = (float(out_mm[0]), float(out_mm[1]))


def _start_area_problem(name: str, pts, area) -> None:
    """출발 손끝이 확인 범위 밖이면 StartOutsideArea, 아니면 아무 일 없음."""
    bad = area_problem(pts, area)
    # 시작점 자체가 밖일 때만 "팔을 옮기라"는 안내가 맞다. 시작점이 안이고 지나는 길 중간만
    # 밖이면 길 거절 (일반 ValueError, 뒤의 검사) 로 둔다.
    if bad and not inside(area, pts[0][0], pts[0][1], AREA_MARGIN_MM):
        raise StartOutsideArea(f"{name}: {bad}", pts[0], pts[0])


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
        area_override=None,
        floor_mm: float | None = None,
        tip_override: Callable | None = None,
        floor_rel: bool = False,
        clear: tuple | None = None,
    ) -> str:
        bad = base(cur, target, spot_xy, area_override, floor_mm, tip_override, floor_rel)
        if bad or clear is None:
            return bad
        # 옆 물체 위를 지나는 걸음
        # (Step.guard_clear = (장애물, 반지름, 쥔 조각 가장 낮은 점 함수, 지금 자세에서 떠나는가))
        obstacles, reach, low, *rest = clear
        rel = bool(rest and rest[0])
        shape = rest[1] if len(rest) > 1 else None
        if shape is not None:  # 쥔 조각의 실제 칸으로
            return shapes_problem(path_qs(cur, target), shape, obstacles)
        return clear_problem(path_tips(low or tip, cur, target), obstacles, reach, rel)

    def base(cur, target, spot_xy, area_override, floor_mm, tip_override, floor_rel) -> str:
        pts = path_tips(tip if tip_override is None else tip_override, cur, target)
        bad = area_problem(pts, area if area_override is None else area_override)
        if bad:
            return bad
        if floor_mm is not None:  # 가르친 자세로 가는 걸음 (Step.guard_floor_mm)
            if floor_rel and float(pts[0][2]) < floor_mm:  # 이미 처져 기준 아래면
                floor_mm = float(pts[0][2])  # 거기서 더 내려가지만 않게
            return floor_problem(pts, floor_mm)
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
    닫기 전에 읽은 값보다 margin 이상 닫히지 않았으면 집게가 안 움직인 것이라
    쥔 것으로 보지 않는다."""
    if before is None or after is None:
        return False
    return close_pct + margin <= after <= before - margin


@dataclass
class RunResult:
    status: str  # "DONE" | "ESTOP" | "MISSED" | "NOT_RELEASED" | "GRIP_BLOCKED" | "FAILED"
    at: str
    seconds: float
    message: str = ""
    # 세우며 보낸 정지 명령이 실패했으면 그 이유 (False · 예외). 부르는 쪽이 모두 정지로 올린다
    stop_failed: str = ""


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
    stop_on_missed: bool = True,
    sag=None,
) -> RunResult:
    """자세를 차례로 보낸다. arm = app.hw.robot.SO101Arm 과 같은 모양 (테스트는 가짜 팔).

    danger(): 위험하면 이유 글, 아니면 "". 걸음마다 출발 직전, 움직이는 동안 0.5초마다
        (move_joints 걸음 10번마다), 집게를 기다리는 동안 0.2초마다 부른다.
    guard(cur, target): 걸음마다 지금 읽은 자세에서 목표까지 길을 본다 (step_guard). 문제면 이유 글.
    squeeze_pct: 쥔 것을 확인한 뒤로는 집게를 닫기값 대신 "쥔 위치 − squeeze_pct" 로 명령한다.
        닫기값(빈 집게 끝)까지 계속 밀면 조각에 막힌 모터가 최대 힘을 써서 과열된다 (12/03 65°C).
    stop_on_missed: False 면 집게가 다 닫혀도 (MISSED) 팔을 세우지 않는다 (손목 다시 잡기용,
        docs/plan/proposals/2026-12-07_wrist-grasp-auto.md Q3). 그래도 그 걸음에서 바로 MISSED 를
        돌려주고 남은 걸음은 보내지 않는다. 손 · 부하 · 온도 · step_guard 로 세우는 것은 그대로다.
    sag: app.skills.sag.SagComp. 주면 Step.sag 표시대로 읽은 관절로 다시 명령한다.
        None (기본) 이면 표시를 보지 않고 지금과 똑같이 돈다.
    """
    t0 = time.time()

    def check() -> str:
        return danger() if danger is not None else ""

    def settle() -> str:
        """집게가 다 닫히고 / 열리기를 기다리며 모터 검사."""
        return wait(settle_s)

    def wait(seconds: float) -> str:
        end = time.time() + seconds
        while True:
            msg = check()
            left = end - time.time()
            if msg or left <= 0:
                return msg
            time.sleep(min(0.2, left))

    notes: list[str] = []

    def halt(status: str, at: str, msg: str) -> RunResult:
        try:  # 남은 목표가 있어도 그 자리에 멈추게
            failed = "" if arm.stop() is not False else "정지 명령 실패"
        except Exception as e:
            failed = f"정지 명령 실패: {type(e).__name__}: {e}"
        text = " · ".join([msg, *notes, *([failed] if failed else [])])
        return RunResult(status, at, time.time() - t0, text, failed)

    def off_spot(st: Step, now: Sequence[float], target: list[float]) -> str:
        """빈 집게 닫기 (shut) 자리에서 벗어난 이유 (관절 · 손끝 · 띠 안), 제자리면 ""."""
        off = max(abs(float(now[i]) - float(target[i])) for i in range(GRIPPER))
        if not off <= SHUT_ARRIVE_DEG:
            return f"관절 {off:.0f}° 차이 (기준 {SHUT_ARRIVE_DEG:.0f}°)"
        if st.arrive_tip is None:
            return ""
        try:
            got = np.asarray(st.arrive_tip(list(now[:GRIPPER])), float)[:3]
            goal = np.asarray(st.arrive_tip(list(target[:GRIPPER])), float)[:3]
            mm = float(np.linalg.norm(got - goal))
        except Exception as e:  # 계산이 깨지면 도착을 모르는 것 — 닫지 않는다
            return f"{type(e).__name__}: {e}"
        tol = float(st.arrive_tol_mm or SHUT_ARRIVE_MM)
        if not mm <= tol:  # nan 도 여기서 걸린다
            return f"손끝 {mm:.0f}mm 차이 (기준 {tol:.0f}mm)"
        if st.arrive_away is not None:
            try:
                return str(st.arrive_away(got) or "")
            except Exception as e:  # 판단이 깨지면 닫지 않는다
                return f"{type(e).__name__}: {e}"
        return ""

    def arrived(st: Step, target: list[float]) -> RunResult | None:
        """빈 집게 닫기 (shut) 전에 팔이 그 자리에 왔나 (move_joints 는 보내기만 하고 끝남).

        SHUT_ARRIVE_S 동안 0.2초마다 위험을 보며 off_spot 이 "" 이 되기를 기다린다 (관절 5개
        SHUT_ARRIVE_DEG 안 · 손끝 arrive_tol_mm 안 · away 이유 없음). 못 읽음 · 시간 넘김이면
        세우고 FAILED — 물러나는 길 (손 가까이) 에서 닫지 않게. 닫기 명령 직전에 send 가 같은
        검사를 한 번 더 한다 (그사이 다시 띠 안으로 처지는 경우, Codex 5차).
        """
        end = time.time() + SHUT_ARRIVE_S
        while True:
            msg = check()
            if msg:
                return halt("ESTOP", st.name, msg)
            now = arm.read_joints()
            if now is None:
                return halt("FAILED", st.name, "관절 읽기 실패 — 도착 확인 못 해 집게 안 닫음")
            why = off_spot(st, now, target)
            if not why:
                return None
            if time.time() >= end:
                return halt("FAILED", st.name, f"자리에 안 옴 — {why} — 집게 안 닫음")
            time.sleep(0.2)

    n = {"i": 0}
    why = {"msg": ""}

    def should_stop() -> bool:
        n["i"] += 1
        if danger is None or n["i"] % 10:
            return False
        why["msg"] = danger()
        return bool(why["msg"])

    def step_bad(st: Step, cur: Sequence[float], target: Sequence[float]) -> str:
        """그 걸음 길 검사 (step_guard) — cur 에서 target 까지. 문제면 이유, 없으면 ""."""
        if guard is None:
            return ""
        if st.guard_area is None and st.guard_floor_mm is None:
            # 옆 물체 검사가 있는 걸음만 clear 를 넘긴다 (예전 모양의 guard 도 그대로 받게)
            extra = {} if st.guard_clear is None else {"clear": st.guard_clear}
            return guard(cur, target, st.spot_xy, **extra)
        extra = {"floor_rel": True} if st.guard_floor_rel else {}
        if st.guard_clear is not None:
            extra["clear"] = st.guard_clear
        return guard(
            cur, target, st.spot_xy, st.guard_area, st.guard_floor_mm, st.guard_tip, **extra
        )

    def send(
        st: Step, target: list[float], spd: float | None = None
    ) -> tuple[list[float] | None, RunResult | None]:
        """검사 → 한 걸음 보내기. → (출발 때 읽은 관절, 문제면 끝낸 결과)."""
        msg = check()
        if msg:
            return None, halt("ESTOP", st.name, msg)
        cur = arm.read_joints()
        if cur is None:
            return None, halt("FAILED", st.name, "관절 읽기 실패")
        bad = step_bad(st, cur, target)
        if bad:
            return cur, halt("ESTOP", st.name, bad)
        if st.kind == "shut":
            # 닫기 명령 직전에 읽은 자세로 다시 본다 — arrived 뒤에 다시 띠 안 · 자리 밖이면 안 닫음
            off = off_spot(st, cur, target)
            if off:
                return cur, halt("FAILED", st.name, f"자리에서 벗어남 — {off} — 집게 안 닫음")
        if callable(spd):
            spd = spd(cur)  # 출발 때 읽은 집게로 속도를 정한다 (free_move)
        res = arm.move_joints(target, speed if spd is None else spd, should_stop)
        if res != "SUCCESS":
            msg = why["msg"] or getattr(arm, "error", "")
            return cur, halt("ESTOP" if res == "ESTOP" else "FAILED", st.name, msg)
        return cur, None

    # 빈 집게 이어 움직이기 (12/15): 빈 집게 (shut 으로 다 닫혀 확인됨 · 쥔 것 없음) 로 가는 이동
    # 걸음은 EMPTY_SPEED_PCT 로, 이어지는 것은 서지 않고 한 번에 (arm.move_path) 보낸다.
    # 연 것만으로는 빈 집게로 보지 않는다 (끼인 조각, Codex 4차 F3)
    # → 놓은 직후 물러나는 길은 예전대로.
    fast = max(speed, FREE_SPEED_PCT) if speed >= SPEED_PCT else speed
    path = getattr(arm, "move_path", None)
    after_open = False  # 바로 앞 걸음이 집게 열기 (놓은 직후 물러나는 첫 걸음은 저속)

    def empty_move(st: Step) -> bool:
        if st.kind != "move" or hold is not None or (sag is not None and st.sag):
            return False
        return grip_state(arm) == GRIP_EMPTY

    def free_move(st: Step, cur: Sequence[float]) -> bool:
        """조각을 안 쥔 이동 걸음인가 (FREE_SPEED_PCT 로 보낼 걸음, 맨 위 설명)."""
        if st.kind != "move" or after_open or st.spot_xy is not None or hold is not None:
            return False
        if sag is not None and st.sag:
            return False
        g = grip_state(arm)
        if g == GRIP_HELD:
            return False
        if g == GRIP_EMPTY:
            return True
        # 쥔 것을 모름 (연 뒤 · 앱을 다시 켠 뒤): 집게가 열려 있을 때만 — 반쯤 닫혀 있으면 쥐었을 수
        # 있다
        return float(cur[GRIPPER]) >= open_pct - 2 * HOLD_MARGIN_PCT

    def pace(st: Step) -> Callable[[Sequence[float]], float]:
        return lambda cur: fast if free_move(st, cur) else speed

    def joinable(st: Step) -> bool:
        # 집기 · 놓기 자리 수직 걸음은 잇지 않는다 — 모서리를 둥글게 돌면 옆에서 쓸고 들어간다
        return empty_move(st) and st.spot_xy is None

    def run_path(i: int, j: int) -> tuple[RunResult | None, int]:
        """걸음 i..j 를 서지 않고 이어 보낸다. → (문제면 끝낸 결과, 다음에 볼 걸음 번호).

        출발 전: 첫 걸음은 지금 읽은 자세로, 나머지는 계획 자세로 길 검사 — 하나라도 안 되면
        이어 보내지 않는다 (-1 → 한 걸음씩). 움직이는 동안: 다음 걸음으로 넘어가기 바로 전에 그때
        읽은 자세로 그 걸음 길 검사 (move_path leg_ok) — 걸리면 지난 목표에서 멈추고 (HELD) 잠깐
        기다린 뒤 그 걸음부터 예전처럼 한 걸음씩 다시 본다.
        """
        group = plan.steps[i : j + 1]
        targets = [list(s.joints) for s in group]
        msg = check()
        if msg:
            return halt("ESTOP", group[0].name, msg), i
        cur = arm.read_joints()
        if cur is None:
            return halt("FAILED", group[0].name, "관절 읽기 실패"), i
        bad = step_bad(group[0], cur, targets[0])
        if bad:
            return halt("ESTOP", group[0].name, bad), i
        legs = zip(group[1:], targets[:-1], targets[1:], strict=True)
        if any(step_bad(s, a, b) for s, a, b in legs):
            return None, -1

        def leg_ok(k: int, now: Sequence[float]) -> str:
            return step_bad(group[k], now, targets[k])

        res, n_done = path(targets, fast, should_stop, leg_ok)
        if res == "SUCCESS":
            return None, j + 1
        if res == "HELD" and 0 < n_done <= len(group):
            msg = wait(HELD_SETTLE_S)  # 처진 팔이 지난 목표에 닿을 때까지 — 위험은 계속 본다
            if msg:
                return halt("ESTOP", group[n_done - 1].name, msg), i
            notes.append(f"이어 가다 '{group[n_done].name}' 앞에서 멈춰 다시 봄")
            return None, i + n_done
        msg = why["msg"] or getattr(arm, "error", "")
        at = group[min(n_done, len(group) - 1)].name
        return halt("ESTOP" if res == "ESTOP" else "FAILED", at, msg), i

    def correct(st: Step, target: list[float]) -> RunResult | None:
        """도착한 관절을 읽어 처진 만큼 다시 명령한다 (상한 · 걸림 검사는 sag)."""
        tries = 0
        while True:
            msg = wait(sag.config.settle_s)
            if msg:
                return halt("ESTOP", st.name, msg)
            now = arm.read_joints()
            if now is None:
                return halt("FAILED", st.name, "관절 읽기 실패")
            try:
                if tries >= sag.config.max_tries:
                    sag.check_stuck(st.joints, now)  # 마지막으로 읽은 값도 걸림 검사
                    break
                again = sag.update(st.joints, now)
            except SagStuck as e:
                return halt("FAILED", st.name, str(e))
            if not again:
                break
            moved_to = sag.command(st.joints)
            moved_to[GRIPPER] = target[GRIPPER]
            _, done = send(st, moved_to)
            if done is not None:
                return done
            tries += 1
        notes.append(sag.record(st.name, st.joints, now, tries))
        return None

    hold: float | None = None  # 쥔 뒤 집게 명령
    i, alone = 0, -1  # alone: 이 번호까지는 잇지 않고 한 걸음씩 (이어 가기 검사에 걸린 뒤)
    while i < len(plan.steps):
        st = plan.steps[i]
        if path is not None and i > alone and joinable(st):
            j = i
            while j + 1 < len(plan.steps) and joinable(plan.steps[j + 1]):
                j += 1
            if j > i:
                done, nxt = run_path(i, j)
                if done is not None:
                    return done
                if nxt < 0:  # 계획 자세로 본 길이 안 됨 — 이 묶음은 예전처럼 한 걸음씩
                    alone = j
                    continue
                alone = nxt if nxt <= j else alone  # 멈춘 걸음은 한 걸음씩 다시 본다
                i = nxt
                continue
        i += 1
        target = list(st.joints)
        if sag is not None and st.sag:
            target = sag.command(target)
        if hold is not None and st.kind == "move" and target[GRIPPER] == close_pct:
            target[GRIPPER] = hold
        if st.kind == "shut":  # 앞 걸음 자리에 실제로 온 뒤에만 닫는다 (Codex 재검토)
            done = arrived(st, target)
            if done is not None:
                return done
        if st.kind != "move":
            note_grip(arm, None)  # 집게를 움직인다 — 확인할 때까지 쥔 것을 모름
        cur, done = send(st, target, pace(st))
        if done is not None:
            return done
        if st.kind == "open":
            after_open = True
        elif st.kind == "move":
            after_open = False
        if sag is not None and st.sag == "measure" and st.kind == "move":
            done = correct(st, target)
            if done is not None:
                return done
        if st.kind in ("close", "open"):
            msg = settle()
            if msg:
                return halt("ESTOP", st.name, msg)
            now = arm.read_joints()
            g = None if now is None else now[GRIPPER]
            if st.kind == "close" and not held(cur[GRIPPER], g, close_pct):
                msg = f"집게 닫기 전 {cur[GRIPPER]} → 뒤 {g} (닫기 {close_pct}, 열기 {open_pct})"
                # 남은 걸음은 보내지 않고, 팔은 세우지 않음. 집게를 못 읽었거나
                # (g None, 12/07 Codex) 닫기값 가까이까지 닫히지 않았으면 (걸림 · 막힘,
                # 12/09 Codex F2) 빈 집게가 다 닫힌 MISSED 가 확인된 게 아니므로 예전대로 세운다.
                # 닫기 전부터 닫기값 가까이에 걸려 안 움직인 것도 다 닫힘이 아니다 (재검토 F2)
                empty = (
                    g is not None
                    and g < close_pct + HOLD_MARGIN_PCT
                    and cur[GRIPPER] - g >= HOLD_MARGIN_PCT
                )
                note_grip(arm, GRIP_EMPTY if empty else None)  # 다 닫힘 = 빈 집게
                if not stop_on_missed and empty:
                    return RunResult("MISSED", st.name, time.time() - t0, msg)
                return halt("MISSED", st.name, msg)
            if st.kind == "close":
                note_grip(arm, GRIP_HELD)
                hold = max(close_pct, g - max(0.0, squeeze_pct))  # 음수면 집게가 열린다
                notes.append(f"쥔 집게 {g:.1f} → 옮기는 동안 {hold:.1f}")
            if st.kind == "open" and (
                g is None
                or g < open_pct - 2 * HOLD_MARGIN_PCT
                or g < cur[GRIPPER] + HOLD_MARGIN_PCT
            ):
                # 안 열린 채 빠지면 조각을 들고 나간다 (열기 전보다 실제로 열렸고, 열기값 가까이)
                return halt("NOT_RELEASED", st.name, f"집게 {g} (열기 {open_pct})")
            if st.kind == "open":
                # 놓았다 — 쥔 집게 값(hold)은 끝. 연 것만으로는 빈 집게라고 적지 않는다: 열린 집게에
                # 조각이 끼여 남을 수 있다 (Codex 4차 F3). 빈 집게는 뒤의 shut 이 다 닫혀야 적는다
                hold = None
                note_grip(arm, None)
        if st.kind == "shut":
            # 빈 집게 닫기 (12/09): 쉬는 자리에 온 뒤 닫고, 다 닫혔는지 본다. 끼였거나 (조각 ·
            # 손가락) 못 읽었거나 그사이 정지됐으면 세운다 — robot.stop 은 목표를 지금 위치로
            # 써서 집게가 더 조이지 않는다 (12/03 과열과 같은 이유)
            msg = settle()
            if msg:
                return halt("ESTOP", st.name, msg)
            if getattr(arm, "stopped", False):
                return halt("ESTOP", st.name, "정지")
            now = arm.read_joints()
            g = None if now is None else now[GRIPPER]
            # held() 는 닫기 + margin 이상을 쥠으로 본다 — 같은 경계값은 빈 집게 아님 (Codex 5차)
            if g is None or not g < target[GRIPPER] + HOLD_MARGIN_PCT:
                return halt(
                    "GRIP_BLOCKED",
                    st.name,
                    f"빈 집게가 다 닫히지 않음 {g} (닫기 {target[GRIPPER]}) — 끼인 것 확인",
                )
            note_grip(arm, GRIP_EMPTY)  # 다 닫혔다 — 여전히 빈 집게
    return RunResult("DONE", plan.steps[-1].name, time.time() - t0, " · ".join(notes))


# ---------------- 모터 위험 검사 ----------------
def _load_danger(ms) -> str:
    for m in ms:
        if m.name != "gripper" and m.load_pct >= LOAD_STOP:
            return f"{m.id} {m.name} 부하 {m.load_pct:.0f}%"
    return ""


def _temp_danger(ms) -> str:
    for m in ms:
        # robot.py 는 범위 밖 온도를 None 으로 준다 (#159) → 이상값 한 번으로 세고 다시 읽는다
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
