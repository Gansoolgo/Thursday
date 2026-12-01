"""SO-101 역기구학(IK) — 집게 목표 위치 · 방향 → 관절 각도 (#4).

- 집게는 위에서 수직으로 내려가는 자세만 푼다 (소마 집기 규칙, app/skills/grasp.py).
  목표 = 손가락 끝 사이 점(TCP)의 위치(mm) + 손가락이 닫히는 방향(°, 위에서 본 각도).
- 관절 5개(shoulder_pan, shoulder_lift, elbow_flex, wrist_flex, wrist_roll, 도)를 푼다.
  그리퍼(6번)는 따로 연다 · 닫는다.
- 팔 모양(관절 위치 · 방향)은 so101.urdf 값 — 한방 3D 화면(app/ui/arm3d/index.html)과 같은 표.
  관절 0° 는 LeRobot 보정(use_degrees)의 0° 와 같다고 본다 (3D 화면이 실제 팔을 따라 움직임).
  실제 팔과 맞는지는 아직 재지 않음 → 저속으로 확인할 것.
- 외부 라이브러리 없이 numpy 만 쓴다 (Windows 에서 placo 설치 실패, 11/27).

좌표: 팔 받침 좌표(mm) — URDF base_link. +x = 팔 앞, +y = 팔 왼쪽, +z = 위. 원점 = 받침 바닥 가운데.
작업대 좌표와의 변환은 ArmMount (팔 받침이 작업대 어디에 어느 방향으로 놓였나).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# (부모 → 자식 관절 위치 m, rpy rad) — so101.urdf, 관절은 모두 자식 쪽 z 축 회전
_JOINTS = (
    ((0.0388353, 0.0, 0.0624), (3.14159, 0.0, -3.14159)),  # shoulder_pan
    ((-0.0303992, -0.0182778, -0.0542), (-1.5708, -1.5708, 0.0)),  # shoulder_lift
    ((-0.11257, -0.028, 0.0), (0.0, 0.0, 1.5708)),  # elbow_flex
    ((-0.1349, 0.0052, 0.0), (0.0, 0.0, -1.5708)),  # wrist_flex
    ((0.0, -0.0611, 0.0181), (1.5708, 0.0486795, 3.14159)),  # wrist_roll
)
# 관절 범위 (도) — app/hw/robot.py JMIN · JMAX 와 같음 (그리퍼 제외)
QMIN = np.array([-110.0, -100.0, -97.0, -95.0, -157.0])
QMAX = np.array([110.0, 100.0, 97.0, 95.0, 163.0])
# TCP = gripper_link 좌표에서 손가락 끝 사이 점 (mm). 손가락은 gripper_link 의 -z 쪽으로 뻗고
# x 축 방향으로 닫힌다 (3D 메시: 손가락 끝 z 약 -104mm).
# 값은 LeRobot so101_new_calib.urdf 의 gripper_frame 으로 기억하는 값 — (확인 필요: 실측)
TCP_MM = (-7.9, -0.2, -98.1)


def _rpy(r: float, p: float, y: float) -> np.ndarray:
    cr, sr, cp, sp, cy, sy = map(
        float, (np.cos(r), np.sin(r), np.cos(p), np.sin(p), np.cos(y), np.sin(y))
    )
    rx = np.array([[1, 0, 0], [0, cr, -sr], [0, sr, cr]])
    ry = np.array([[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]])
    rz = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]])
    return rz @ ry @ rx


def _tf(xyz, rot) -> np.ndarray:
    m = np.eye(4)
    m[:3, :3] = rot
    m[:3, 3] = xyz
    return m


_FIXED = tuple(_tf(np.array(xyz) * 1000.0, _rpy(*rpy)) for xyz, rpy in _JOINTS)  # mm


def fk(q_deg, tcp_mm=TCP_MM) -> np.ndarray:
    """관절 5개(도) → TCP 자세 (4x4, 팔 받침 좌표 mm). 3열 = 집게 z 축(손가락 반대쪽)."""
    m = np.eye(4)
    for fixed, q in zip(_FIXED, q_deg, strict=True):
        m = m @ fixed @ _tf((0.0, 0.0, 0.0), _rpy(0.0, 0.0, math.radians(q)))
    return m @ _tf(tcp_mm, np.eye(3))


def _closing_yaw(m: np.ndarray) -> float:
    """손가락이 닫히는 방향(집게 x 축)을 위에서 본 각도 (도)."""
    return math.degrees(math.atan2(m[1, 0], m[0, 0]))


def _wrap180(a: float) -> float:
    """[-90, 90) 으로 — 집게는 180° 돌려도 같다."""
    return (a + 90.0) % 180.0 - 90.0


@dataclass(frozen=True)
class IKResult:
    q_deg: tuple[float, float, float, float, float]  # pan, lift, elbow, wrist_flex, wrist_roll
    pos_err_mm: float
    tilt_deg: float  # 집게가 수직에서 기운 각도
    yaw_err_deg: float  # 닫히는 방향 오차 (180° 대칭)


def _residual(q, target, yaw, tcp, w_rot) -> np.ndarray:
    m = fk(q, tcp)
    z = m[:3, 2]
    th = math.radians(_closing_yaw(m) - yaw)
    # 위치(mm) 3 + 집게 z 축이 위(+z)를 보도록 2 + 닫히는 방향 2.
    # 방향은 180° 대칭이라 2θ 로 보되, sin 과 (1 - cos) 를 같이 써서 θ = 0 · 180° 에서만 0
    # (sin 하나면 90° 틀어진 자세도 0 이 되어 거기서 멈출 수 있음)
    rot = 0.5 * w_rot * np.array([math.sin(2 * th), 1.0 - math.cos(2 * th)])
    return np.concatenate([m[:3, 3] - target, w_rot * z[:2], rot])


def _solve_from(q0, target, yaw, tcp, iters=200, w_rot=200.0):
    q = np.clip(np.array(q0, dtype=float), QMIN, QMAX)
    lam = 1.0
    r = _residual(q, target, yaw, tcp, w_rot)
    cost = float(r @ r)
    for _ in range(iters):
        if cost < 1e-6:
            break
        jac = np.empty((len(r), 5))
        for k in range(5):
            d = np.zeros(5)
            d[k] = 1e-3
            jac[:, k] = (
                _residual(q + d, target, yaw, tcp, w_rot)
                - _residual(q - d, target, yaw, tcp, w_rot)
            ) / 2e-3
        step = np.linalg.solve(jac.T @ jac + lam * np.eye(5), -jac.T @ r)
        qn = np.clip(q + step, QMIN, QMAX)
        rn = _residual(qn, target, yaw, tcp, w_rot)
        cn = float(rn @ rn)
        if cn < cost:
            q, r, cost, lam = qn, rn, cn, max(lam / 3.0, 1e-6)
        else:
            lam *= 4.0
            if lam > 1e8:
                break
    return q


def solve_ik(
    target_mm,
    closing_yaw_deg: float,
    tcp_mm=TCP_MM,
    seed_deg=None,
    tol_mm: float = 1.0,
    tol_deg: float = 1.0,
) -> IKResult | None:
    """TCP 를 target_mm(팔 받침 좌표)에 두고 집게를 수직 아래로, 손가락이 closing_yaw_deg 방향으로
    닫히게 하는 관절 각도. 범위 안에서 못 맞추면 None (닿지 않거나 그 자세로 갈 수 없음).

    seed_deg: 지금 관절값(5개)을 주면 그 근처 해를 먼저 찾는다 (팔이 덜 움직이게).
    """
    target = np.asarray(target_mm, dtype=float)
    pan = math.degrees(math.atan2(target[1], target[0]))
    seeds = [list(seed_deg)] if seed_deg is not None else []
    for lift, elbow, flex in (
        (-30, 30, 90),
        (0, 0, 90),
        (-60, 60, 80),
        (20, -40, 90),
        (-80, 80, 60),
    ):
        for roll in (0.0, 90.0, -90.0):
            seeds.append([pan, lift, elbow, flex, roll])
    best, best_score = None, (2, math.inf)
    for s in seeds:
        q = _solve_from(s, target, closing_yaw_deg, tcp_mm)
        m = fk(q, tcp_mm)
        pos = float(np.linalg.norm(m[:3, 3] - target))
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, m[2, 2]))))
        yaw_err = abs(_wrap180(_closing_yaw(m) - closing_yaw_deg))
        ok = pos <= tol_mm and tilt <= tol_deg and yaw_err <= tol_deg
        move = 0.0 if seed_deg is None else float(np.abs(q - np.asarray(seed_deg)).sum())
        score = (0 if ok else 1, move if ok else pos + tilt + yaw_err)
        if score < best_score:
            best, best_score = (q, pos, tilt, yaw_err, ok), score
    if best is None or not best[4]:
        return None
    q, pos, tilt, yaw_err, _ = best
    return IKResult(tuple(round(float(v), 3) for v in q), pos, tilt, yaw_err)


# ---------------- 작업대 좌표 ↔ 팔 받침 좌표 ----------------
@dataclass(frozen=True)
class ArmMount:
    """팔 받침이 작업대 어디에 놓였나 (작업대 좌표, mm).

    x_mm, y_mm: 받침 원점(어깨 회전축 바로 아래 바닥)
    forward_deg: 팔 앞(+x)이 작업대에서 가리키는 방향 — 작업대 +x 에서 +y 쪽으로 잰 각도
    table_y_is_left: 작업대 x → y 가 위에서 봐서 반시계 방향이면 True.
        카메라 보정 좌표계(y = 사용자 쪽, 원점 = 로봇 쪽 왼쪽 마커)는 시계 방향이라 False.
    z_mm: 받침 바닥이 작업대 표면보다 높으면 그 높이
    """

    x_mm: float
    y_mm: float
    forward_deg: float
    table_y_is_left: bool = True
    z_mm: float = 0.0

    def to_base(self, p_table) -> np.ndarray:
        px, py = p_table[0] - self.x_mm, p_table[1] - self.y_mm
        if not self.table_y_is_left:
            py = -py
        a = math.radians(self.forward_deg if self.table_y_is_left else -self.forward_deg)
        bx = px * math.cos(a) + py * math.sin(a)
        by = -px * math.sin(a) + py * math.cos(a)
        return np.array([bx, by, (p_table[2] if len(p_table) > 2 else 0.0) - self.z_mm])

    def yaw_to_base(self, yaw_table_deg: float) -> float:
        y = yaw_table_deg if self.table_y_is_left else -yaw_table_deg
        f = self.forward_deg if self.table_y_is_left else -self.forward_deg
        return _wrap180(y - f)
