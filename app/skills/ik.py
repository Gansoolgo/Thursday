"""SO-101 역기구학(IK) — 집게 목표 위치 · 방향 → 관절 각도 (#4).

- 집게는 위에서 수직으로 내려가는 자세만 푼다 (소마 집기 규칙, app/skills/grasp.py).
  목표 = 손가락 끝 사이 점(TCP)의 위치(mm) + 손가락이 닫히는 방향(°, 위에서 본 각도).
- 관절 5개(shoulder_pan, shoulder_lift, elbow_flex, wrist_flex, wrist_roll, 도)를 푼다.
  그리퍼(6번)는 따로 연다 · 닫는다.
- 팔 모양(관절 위치 · 방향)은 so101.urdf 값 — 한방 3D 화면(app/ui/arm3d/index.html)과 같은 표.
  관절 0° 는 LeRobot 보정(use_degrees)의 0° 와 같다고 본다 (3D 화면이 실제 팔을 따라 움직임).
  팔 1 은 12/02 실제 팔로 확인 (평면 약 10mm 안, 팔꿈치 명령 보정 뒤 2mm). 처음 가는 곳은 저속으로.
- 외부 라이브러리 없이 numpy 만 쓴다 (Windows 에서 placo 설치 실패, 11/27).

좌표: 팔 받침 좌표(mm) — URDF base_link. +x = 팔 앞, +y = 팔 왼쪽, +z = 위. 원점 = 받침 바닥 가운데.
작업대 좌표와의 변환은 ArmMount (팔 받침이 작업대 어디에 어느 방향으로 놓였나).
작업대 좌표(table, D-16 12/03) = 매트 눈금: 원점 = 사용자 쪽 왼쪽 아래 (0, 0), x 오른쪽, y 로봇 쪽.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from app.core import grasp_config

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


def _solve_from(q0, target, yaw, tcp, off=None, iters=200, w_rot=200.0, lo=QMIN, hi=QMAX):
    q = np.clip(np.array(q0, dtype=float), lo, hi)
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
        qn = np.clip(q + step, lo, hi)
        rn = _residual(qn, target, yaw, tcp, w_rot, off)
        cn = float(rn @ rn)
        if cn < cost:
            q, r, cost, lam = qn, rn, cn, max(lam / 3.0, 1e-6)
        else:
            lam *= 4.0
            if lam > 1e8:
                break
    return q


def solve_ik(target_mm, closing_yaw_deg: float, *args, **kw) -> IKResult | None:
    """집게를 수직 아래로 두는 관절 각도. 인자 · 답 고르는 규칙은 solve_numeric 과 같다.

    config/grasp.yaml `ik`: analytic (기본, 공식) | numeric (예전 최적화). 못 풀면 None.
    """
    if grasp_config.load().ik == "numeric":
        return solve_numeric(target_mm, closing_yaw_deg, *args, **kw)
    from app.skills import analytic_ik  # 서로 import 하므로 여기서

    return analytic_ik.solve_ik(target_mm, closing_yaw_deg, *args, **kw)


def solve_numeric(
    target_mm,
    closing_yaw_deg: float,
    tcp_mm=TCP_MM,
    seed_deg=None,
    tol_mm: float = 1.0,
    tol_deg: float = 1.0,
    offsets_deg=None,
    roll_range_deg=None,
    bias_deg=None,
) -> IKResult | None:
    """TCP 를 target_mm(팔 받침 좌표)에 두고 집게를 수직 아래로, 손가락이 closing_yaw_deg 방향으로
    닫히게 하는 관절 각도. 범위 안에서 못 맞추면 None (닿지 않거나 그 자세로 갈 수 없음).

    seed_deg: 지금 관절값(5개)을 주면 그 근처 해를 먼저 찾는다 (팔이 덜 움직이게).
        없으면 손목 돌리기가 작은 해를 고른다.
    offsets_deg: 팔마다 보정값 (fk 참고). 돌려주는 q_deg 는 fk 에 넣는 관절값이다.
        한방에 넣을 명령값은 mat_to_joints 가 hold_bias_deg · cmd_bias_deg 를 더해 준다.
    roll_range_deg: (최소, 최대) — 손목 돌리기 명령값이 이 밖인 해는 쓰지 않는다 (막히는 쪽).
    bias_deg: 이 해에 더해 명령할 값. 더한 명령값도 관절 범위 안인 해만 고른다.
    """
    target = np.asarray(target_mm, dtype=float)
    off = offsets_deg
    # 찾는 동안 지킬 관절 범위. 명령에 더할 값(bias)이 있으면 명령값이 QMIN~QMAX 안에 들게
    # 줄인다 (나중에 잘려서 위치가 틀어지지 않게). 손목 범위도 찾는 동안 지킨다 (경계 근처 해도).
    b = np.zeros(5) if bias_deg is None else np.asarray(bias_deg, dtype=float)
    lo, hi = QMIN - b, QMAX - b
    if roll_range_deg is not None:
        lo[4], hi[4] = max(lo[4], roll_range_deg[0] - b[4]), min(hi[4], roll_range_deg[1] - b[4])
    pan = math.degrees(math.atan2(target[1], target[0])) - (0.0 if off is None else off[0])
    seeds = [list(seed_deg)] if seed_deg is not None else []
    for lift, elbow, flex in (
        (-30, 30, 90),
        (0, 0, 90),
        (-60, 60, 80),
        (20, -40, 90),
        (-80, 80, 60),
    ):
        for roll in (0.0, 45.0, -45.0, 90.0, -90.0, 135.0, -135.0):  # 집게 대칭 해 둘을 다 찾게
            seeds.append([pan, lift, elbow, flex, roll])
    best, best_score = None, (2, math.inf)
    for s in seeds:
        q = _solve_from(s, target, closing_yaw_deg, tcp_mm, off, lo=lo, hi=hi)
        m = fk(q, tcp_mm, off)
        pos = float(np.linalg.norm(m[:3, 3] - target))
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, m[2, 2]))))
        yaw_err = abs(_wrap180(_closing_yaw(m) - closing_yaw_deg))
        ok = pos <= tol_mm and tilt <= tol_deg and yaw_err <= tol_deg
        # 시작값이 없으면 손목 돌리기가 작은 해를 고른다. 집게는 180° 대칭이라 해가 둘인데,
        # 큰 쪽(예: -126.9°)은 손목 카메라 케이블 · 받침에 걸려 모터가 과열됐다 (12/02 시험).
        if seed_deg is None:
            move = abs(float(q[4]))
        else:
            move = float(np.abs(q - np.asarray(seed_deg)).sum())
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
        팀 작업대 좌표(D-16, 매트 눈금)는 반시계라 True.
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


# ---------------- 팔별 보정 ----------------
# 좌표 = 매트 눈금 = 팀 작업대 좌표 table (D-16, 12/03).
# x 왼→오, y 사람 쪽→로봇 쪽, 위에서 봐서 반시계.
# docs 실험 기록 참고.
# follower_1 (2026-12-02): IK 값으로 실제 팔을 보낸 6점의 도착 관절값과
#   두 손가락 가운데 위치로 맞춤. 그 6점에서 평면 4mm · 높이 2mm 안.
#   처음 가는 3점은 평면 약 10mm 안, 팔꿈치 명령 보정(cmd_bias_deg)까지 넣자 평면 2mm · 높이 0mm.
#   기록: 2026-12-01_4_ik-touch-calibration.md 의 "2026-12-02" 절.
#   맞춘 범위: 매트 x 95~255, y 260~375. 그 밖은 아직 확인 안 함.
# follower_2 (2026-12-03): IK 값으로 실제 팔을 보낸 9점(높이 50mm 명령)의 도착 관절값과
#   닫은 손가락 끝 위치 · 높이로 맞춤. 그 9점에서 평면 3mm · 높이 5mm 안,
#   한 점씩 빼고 예측해도 평면 3.6mm · 높이 9.3mm 안.
#   도착한 어깨(lift)가 명령보다 0.1~3.7° (13점 평균 1.76°) 처진다 (팔 무게) → 늘 -1.8° 더해 명령
#   (hold_bias_deg). 처짐은 같은 자세에서도 0.9~3.2° 로 달라 남는 차이는 약 ±2°.
#   맞춘 범위: 매트 x 350~507, y 260~370.
#   기록: 2026-12-01_4_ik-touch-calibration.md 의 "2026-12-03" 절.
#   12/04 오후: 받침이 매트 x 쪽으로 약 10mm 밀림 (FOLLOWER_2_MOUNT_SHIFT_MM). 세 점 (465, 295) ·
#   (390, 300) · (390, 370) 모두 도착 관절로 계산한 손끝보다 실제가 x +8~11mm, 팔 1 은 그대로.
#   관절 보정값은 그대로 두고 받침 위치만 옮겼다. 기록: 같은 파일 "2026-12-04 오후" 절.
@dataclass(frozen=True)
class ArmCalib:
    mount: ArmMount
    offsets_deg: tuple[float, float, float, float, float]  # pan, lift, elbow, wrist_flex, roll
    # 명령할 때만 더하는 값 (도). 접힌 자세에서 내려오며 도착하면 팔꿈치가
    # 명령보다 약 2.3° 더 굽어서 (팔 무게 · 기어 유격) 미리 덜 굽게 명령한다. fk 에는 쓰지 않는다.
    cmd_bias_deg: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)
    # 손목 돌리기(5번)가 실제로 갈 수 있는 범위 (도). 이 밖의 해는 못 감.
    roll_range_deg: tuple[float, float] = (float(QMIN[4]), float(QMAX[4]))
    # 어디서 출발하든 늘 더하는 명령값 (도). 팔 무게로 도착 관절이 명령보다 늘 한쪽으로
    # 처지는 만큼 미리 반대로 명령한다. cmd_bias_deg 와 함께 쓰면 둘 다 더한다. fk 에는 쓰지 않는다.
    hold_bias_deg: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)


# 팔 2 받침: 12/03 9점으로 맞춘 자리와, 그 뒤 받침이 밀린 만큼 (매트 mm, 12/04 오후 3점, x 만)
FOLLOWER_2_MOUNT_1203 = ArmMount.from_pan_axis(519.99, 483.38, -88.03, True, -7.68)
FOLLOWER_2_MOUNT_SHIFT_MM = (10.0, 0.0)

CALIB_MAT = {
    "follower_1": ArmCalib(
        ArmMount.from_pan_axis(51.91, 493.94, -95.97, True, -35.53),
        (0.0, -0.49, -17.33, 9.09, 0.0),
        (0.0, 0.0, -2.3, 0.0, 0.0),
        # 12/02: -126.9° 로 보내자 -76.5° 에서 손목 카메라 케이블 · 받침에 막혀
        # 모터가 71°C 까지 올랐다. 막힌 곳에서 약 6° 여유. 양수 쪽은 +73.5° 까지 문제없었다.
        (-70.0, float(QMAX[4])),
    ),
    "follower_2": ArmCalib(
        replace(
            FOLLOWER_2_MOUNT_1203,
            x_mm=FOLLOWER_2_MOUNT_1203.x_mm + FOLLOWER_2_MOUNT_SHIFT_MM[0],
            y_mm=FOLLOWER_2_MOUNT_1203.y_mm + FOLLOWER_2_MOUNT_SHIFT_MM[1],
        ),
        (0.0, 2.32, -9.62, -0.42, 0.0),
        hold_bias_deg=(0.0, -1.8, 0.0, 0.0, 0.0),
        # 12/16: -84 아래 명령 (-86.9 ~ -153.6°) 에서 -84.5° 를 넘어가지 못했다 (부하 85%).
        # 팔 1 처럼 막힌 곳에서 여유를 둔다. -80° 안쪽은 12/14 -79.5° 명령까지 문제없었다.
        roll_range_deg=(-80.0, float(QMAX[4])),
    ),
}


def mat_to_joints(
    arm_id: str,
    x_mm,
    y_mm,
    z_mm,
    yaw_deg,
    seed_deg=None,
    from_folded: bool = False,
    tilt_deg: float = 0.0,
) -> IKResult | None:
    """매트 눈금 좌표(mm) · 닫히는 방향(°, 매트 x 축 기준) → 그 팔에 명령할 관절값 (한방에 넣는 값).

    from_folded: 접힌 자세에서 출발해 내려오며 도착할 때 True → cmd_bias_deg 를 더한다.
        cmd_bias_deg 는 이 출발에서만 쟀다 (서 있는 자세에서 올라오면 팔꿈치 차이 0.1°).
    hold_bias_deg 는 from_folded 와 상관없이 늘 더한다.
    seed_deg 는 명령 관절값으로 받는다. 손목이 막히는 쪽 해만 있거나 닿지 않으면 None.
    tilt_deg: 0 = 집게 수직. + = 손끝이 받침에서 먼 쪽을 향하게 기울임 (공식 IK 로만 푼다, 결정 14).
    """
    c = CALIB_MAT[arm_id]
    p = c.mount.to_base((x_mm, y_mm, z_mm))
    bias = np.asarray(c.hold_bias_deg, dtype=float)
    if from_folded:
        bias = bias + np.asarray(c.cmd_bias_deg, dtype=float)
    seed = None if seed_deg is None else np.asarray(seed_deg, dtype=float) - bias
    yaw = c.mount.yaw_to_base(yaw_deg)
    kw = {
        "seed_deg": seed,
        "offsets_deg": c.offsets_deg,
        "roll_range_deg": c.roll_range_deg,
        "bias_deg": bias,
    }
    if tilt_deg:
        from app.skills import analytic_ik  # 서로 import 하므로 여기서

        # 기울이면 집게 x 축을 맞춰서는 실제 닫히는 축 (y) 이 틀어진다 → y 축을 맞춘다 (90° 차이)
        r = analytic_ik.solve_ik(p, yaw + 90.0, tilt_deg=tilt_deg, axis=1, **kw)
    else:
        r = solve_ik(p, yaw, **kw)
    if r is None:
        return None
    q = tuple(round(float(v + d), 3) for v, d in zip(r.q_deg, bias, strict=True))
    return IKResult(q, r.pos_err_mm, r.tilt_deg, r.yaw_err_deg)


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
    ap.add_argument(
        "--folded",
        action="store_true",
        help="접힌 자세에서 출발할 때 (팔꿈치 처짐 보정 cmd_bias_deg 를 더함)",
    )
    a = ap.parse_args(argv)
    r = mat_to_joints(a.arm, a.x, a.y, a.z, a.yaw, from_folded=a.folded)
    if r is None:
        print("못 갑니다 (닿지 않거나, 집게를 수직으로 못 세우거나, 손목이 막히는 쪽 해뿐)")
        return
    names = ["1 받침", "2 어깨", "3 팔꿈치", "4 손목 꺾기", "5 손목 돌리기"]
    for n, v in zip(names, r.q_deg, strict=True):
        print(f"{n}: {v:.1f}")
    print("6 그리퍼 %: (지금 값 그대로)")


if __name__ == "__main__":
    main()
