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


def fk(q_deg, tcp_mm=TCP_MM, offsets_deg=None) -> np.ndarray:
    """관절 5개(도) → TCP 자세 (4x4, 팔 받침 좌표 mm). 3열 = 집게 z 축(손가락 반대쪽).

    q_deg 는 한방 화면 · LeRobot 이 읽는 관절값. offsets_deg 는 팔마다 보정값:
    URDF 각도 = 읽은 값 + 보정 (보정 안 한 팔은 None).
    """
    off = np.zeros(5) if offsets_deg is None else np.asarray(offsets_deg, dtype=float)
    m = np.eye(4)
    for fixed, q, o in zip(_FIXED, q_deg, off, strict=True):
        m = m @ fixed @ _tf((0.0, 0.0, 0.0), _rpy(0.0, 0.0, math.radians(q + o)))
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


def _residual(q, target, yaw, tcp, w_rot, off=None) -> np.ndarray:
    m = fk(q, tcp, off)
    z = m[:3, 2]
    th = math.radians(_closing_yaw(m) - yaw)
    # 위치(mm) 3 + 집게 z 축이 위(+z)를 보도록 2 + 닫히는 방향 2.
    # 방향은 180° 대칭이라 2θ 로 보되, sin 과 (1 - cos) 를 같이 써서 θ = 0 · 180° 에서만 0
    # (sin 하나면 90° 틀어진 자세도 0 이 되어 거기서 멈출 수 있음)
    rot = 0.5 * w_rot * np.array([math.sin(2 * th), 1.0 - math.cos(2 * th)])
    return np.concatenate([m[:3, 3] - target, w_rot * z[:2], rot])


def _solve_from(q0, target, yaw, tcp, off=None, iters=200, w_rot=200.0):
    q = np.clip(np.array(q0, dtype=float), QMIN, QMAX)
    lam = 1.0
    r = _residual(q, target, yaw, tcp, w_rot, off)
    cost = float(r @ r)
    for _ in range(iters):
        if cost < 1e-6:
            break
        jac = np.empty((len(r), 5))
        for k in range(5):
            d = np.zeros(5)
            d[k] = 1e-3
            jac[:, k] = (
                _residual(q + d, target, yaw, tcp, w_rot, off)
                - _residual(q - d, target, yaw, tcp, w_rot, off)
            ) / 2e-3
        step = np.linalg.solve(jac.T @ jac + lam * np.eye(5), -jac.T @ r)
        qn = np.clip(q + step, QMIN, QMAX)
        rn = _residual(qn, target, yaw, tcp, w_rot, off)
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
    offsets_deg=None,
) -> IKResult | None:
    """TCP 를 target_mm(팔 받침 좌표)에 두고 집게를 수직 아래로, 손가락이 closing_yaw_deg 방향으로
    닫히게 하는 관절 각도. 범위 안에서 못 맞추면 None (닿지 않거나 그 자세로 갈 수 없음).

    seed_deg: 지금 관절값(5개)을 주면 그 근처 해를 먼저 찾는다 (팔이 덜 움직이게).
    offsets_deg: 팔마다 보정값 (fk 참고). 돌려주는 q_deg 는 한방에 그대로 넣는 관절값.
    """
    target = np.asarray(target_mm, dtype=float)
    off = offsets_deg
    pan = math.degrees(math.atan2(target[1], target[0])) - (0.0 if off is None else off[0])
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
        q = _solve_from(s, target, closing_yaw_deg, tcp_mm, off)
        m = fk(q, tcp_mm, off)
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

    x_mm, y_mm: 받침 원점 (URDF base_link — 어깨 회전축보다 PAN_AXIS_MM 뒤). 회전축 위치를 재면
        from_pan_axis() 로 만든다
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

    @classmethod
    def from_pan_axis(
        cls, axis_x_mm, axis_y_mm, forward_deg, table_y_is_left=True, z_mm=0.0
    ) -> ArmMount:
        """어깨 회전축 위치로 만든다 (받침 원점은 축에서 팔 뒤쪽으로 PAN_AXIS_MM)."""
        f = math.radians(forward_deg)  # 작업대 +x 에서 +y 쪽으로 잰 각도라 방향 벡터는 (cos, sin)
        return cls(
            axis_x_mm - PAN_AXIS_MM * math.cos(f),
            axis_y_mm - PAN_AXIS_MM * math.sin(f),
            forward_deg,
            table_y_is_left,
            z_mm,
        )


PAN_AXIS_MM = 38.8353  # URDF: 어깨 회전축은 받침 원점에서 앞으로 이만큼


# ---------------- 팔별 보정 (2026-12-01 짚기 점 4개로 맞춘 임시 값) ----------------
# 좌표 = 매트 눈금 (x 왼→오, y 사람 쪽→로봇 쪽, 위에서 봐서 반시계). docs 실험 기록 참고.
# 손으로 팔로워를 옮겨 손가락 끝을 매트 위 점 4곳(1곳은 높이 50mm)에 대고 읽은 관절값으로 맞춤.
# 남은 오차 약 6~13mm. 실제 팔로 다시 확인하기 전까지 저속 · 목표 위 여유 높이로만 쓴다.
@dataclass(frozen=True)
class ArmCalib:
    mount: ArmMount
    offsets_deg: tuple[float, float, float, float, float]  # pan, lift, elbow, wrist_flex, roll


CALIB_MAT = {
    "follower_1": ArmCalib(
        ArmMount.from_pan_axis(63.4, 455.3, -93.72, True, -37.1), (0.0, -7.31, -13.46, 18.59, 0.0)
    ),
    "follower_2": ArmCalib(
        ArmMount.from_pan_axis(518.3, 449.8, -90.68, True, -12.7), (0.0, -8.03, -5.71, 9.06, 0.0)
    ),
}


def mat_to_joints(arm_id: str, x_mm, y_mm, z_mm, yaw_deg, seed_deg=None) -> IKResult | None:
    """매트 눈금 좌표(mm) · 닫히는 방향(°, 매트 x 축 기준) → 그 팔의 관절값 (한방에 넣는 값)."""
    c = CALIB_MAT[arm_id]
    p = c.mount.to_base((x_mm, y_mm, z_mm))
    return solve_ik(p, c.mount.yaw_to_base(yaw_deg), seed_deg=seed_deg, offsets_deg=c.offsets_deg)


def main(argv=None) -> None:
    """확인용: python -m app.skills.ik follower_1 200 300 60 0  → 한방 자세 상세에 넣을 관절값.

    계산만 한다 (팔을 움직이지 않음).
    """
    import argparse

    ap = argparse.ArgumentParser(description="매트 좌표 → 관절값 (계산만)")
    ap.add_argument("arm", choices=sorted(CALIB_MAT))
    ap.add_argument("x", type=float, help="매트 눈금 x (mm)")
    ap.add_argument("y", type=float, help="매트 눈금 y (mm)")
    ap.add_argument("z", type=float, help="손가락 끝 높이 (매트 위 mm)")
    ap.add_argument("yaw", type=float, nargs="?", default=0.0, help="닫히는 방향 (°)")
    a = ap.parse_args(argv)
    r = mat_to_joints(a.arm, a.x, a.y, a.z, a.yaw)
    if r is None:
        print("못 갑니다 (닿지 않거나 집게를 수직으로 세울 수 없음)")
        return
    names = ["1 받침", "2 어깨", "3 팔꿈치", "4 손목 꺾기", "5 손목 돌리기"]
    for n, v in zip(names, r.q_deg, strict=True):
        print(f"{n}: {v:.1f}")
    print("6 그리퍼 %: (지금 값 그대로)")


if __name__ == "__main__":
    main()
