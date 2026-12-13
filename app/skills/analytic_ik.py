"""SO-101 닫힌 식(해석적) IK — ik.solve_ik 이 기본으로 쓴다 (config/grasp.yaml `ik`).

같은 답을 시작점 35개 최적화(ik.solve_numeric) 대신 공식으로 바로 구한다.
12/11 비교: 목표 1,200개 중 둘 다 푼 843개가 모두 1° 안
(docs/records/experiments/2026-12-11_grasp-blockers.md 4-4).

모델은 app/skills/ik.py 의 _JOINTS 그대로. 구조:
- 관절 1(받침 회전) 은 수직축, 관절 2 · 3 · 4 는 서로 나란한 수평축, 관절 5(손목 돌림) 축은 항상
  팔이 서는 수직면 안 → 집게 기울기는 관절 2+3+4 (φ) 하나로 정해진다.
- 손끝 옆(축 방향) 어긋남은 관절 5 에 따라 달라 관절 1 을 몇 번 되풀이해 맞춘다 (고정점 반복).
- 남은 어깨 · 팔꿈치는 2링크 평면 (해 2개).
관절의 배치나 방향이 바뀌면 이 식은 맞지 않는다 (ik._JOINTS 값만 바뀌는 것은 괜찮다).

tilt_deg: 0 = 수직. +값 = 손끝이 받침에서 먼 쪽을 향하게 기울임 (손목이 받침 쪽으로 물러남).
앱은 수직으로 못 잡을 때만 기울인다 (ik.mat_to_joints tilt_deg, 결정 14). 보정은 수직에서 잰 값이다.
"""

from __future__ import annotations

import math

import numpy as np

from app.skills import ik


def _chain():
    m = np.eye(4)
    pos = []
    for f in ik._FIXED:
        m = m @ f
        pos.append(m[:3, 3].copy())
    return pos, m[:3, :3].copy()


_POS, _R0 = _chain()  # 모든 관절 0° 일 때 관절 위치 · 집게 축
_PAN_X = float(_POS[0][0])
_J2 = (_POS[1][0] - _PAN_X, _POS[1][1], _POS[1][2])  # 어깨: 앞, 옆, 높이
_L1V = _POS[2] - _POS[1]
_L2V = _POS[3] - _POS[2]
_L1 = math.hypot(_L1V[0], _L1V[2])
_L2 = math.hypot(_L2V[0], _L2V[2])
_B1 = math.atan2(_L1V[2], _L1V[0])
_B2 = math.atan2(_L2V[2], _L2V[0])
_J45 = _POS[4] - _POS[3]
REACH_MM = _L1 + _L2
# 공식 답이 관절 범위 · 닿는 거리를 이만큼까지 넘으면 최적화로 다듬어 본다 (Codex 12/13 F2).
# 허용 오차 1mm · 1° 는 다 편 팔에서 거리 약 3mm, 관절 몇 도에 해당한다. 더 멀면 못 닿는 자리.
NEAR_OVER_DEG = 10.0
NEAR_SHORT_MM = 4.0


def _rz(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def _ry(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


def _wrap(a):
    return (a + 180.0) % 360.0 - 180.0


def candidates(target_mm, yaw_deg, tilt_deg=0.0, tcp_mm=ik.TCP_MM, offsets_deg=None, axis=0):
    """가능한 해 모두 (관절 범위는 보지 않음). → [(q 5개(도, fk 에 넣는 값), 모자란 거리 mm)].

    axis: yaw 를 맞출 집게 축. 0 = x (지금 ik.py), 1 = y (실제로 닫히는 축). 수직이면 둘은 같은 뜻
    (yaw 90° 차이) 이고, 기울이면 실제 닫는 방향을 맞추려면 1 을 쓴다.
    """
    p = np.asarray(target_mm, float)
    off = np.zeros(5) if offsets_deg is None else np.asarray(offsets_deg, float)
    X, Y = p[0] - _PAN_X, p[1]
    rho, gam = math.hypot(X, Y), math.atan2(Y, X)
    tau = math.radians(tilt_deg)
    phi = math.pi / 2 - tau
    ry_r0 = _ry(phi) @ _R0
    tcp = np.asarray(tcp_mm, float)
    yaw = math.radians(yaw_deg)
    n = np.array([-math.sin(yaw), math.cos(yaw), 0.0])
    d = np.array([math.cos(yaw), math.sin(yaw), 0.0])
    out = []
    for back in (False, True):
        for half in (0, 1):
            th1 = -gam + (math.pi if back else 0.0)
            th5 = 0.0
            ok = True
            for _ in range(12):
                m = _rz(-th1) @ ry_r0
                u, v = float(m[:, 0] @ n), float(m[:, 1] @ n)
                if axis == 0:
                    th5 = math.atan2(-u, v)
                    x = m[:, 0] * math.cos(th5) + m[:, 1] * math.sin(th5)
                else:
                    th5 = math.atan2(v, u)
                    x = m[:, 1] * math.cos(th5) - m[:, 0] * math.sin(th5)
                if float(x @ d) < 0:
                    th5 += math.pi
                if half:
                    th5 += math.pi
                c = _J45 + _R0 @ _rz(th5) @ tcp
                k = float(c[1]) + _J2[1]
                if abs(k) >= rho:
                    ok = False
                    break
                a = math.asin(k / rho)
                new = (math.pi - a - gam) if back else (a - gam)
                done = abs(new - th1) < 1e-10
                th1 = new
                if done:
                    break
            if not ok:
                continue
            rel = _rz(th1) @ np.array([X, Y, p[2]])
            tool = _ry(phi) @ c
            r4 = float(rel[0] - tool[0] - _J2[0])
            z4 = float(rel[2] - tool[2] - _J2[2])
            D = math.hypot(r4, z4)
            cd = (D * D - _L1**2 - _L2**2) / (2 * _L1 * _L2)
            short = max(0.0, D - (_L1 + _L2), abs(_L1 - _L2) - D)
            delta = math.acos(max(-1.0, min(1.0, cd)))
            for dl in (delta, -delta):
                th3 = (_B2 - _B1) - dl
                a1 = math.atan2(z4, r4) - math.atan2(_L2 * math.sin(dl), _L1 + _L2 * math.cos(dl))
                th2 = _B1 - a1
                th4 = phi - th2 - th3
                th = np.degrees([th1, th2, th3, th4, th5])
                q = np.array([_wrap(v) for v in th]) - off
                q = np.array([_wrap(v) for v in q])
                # 손목 돌림은 범위가 -157 ~ 163 으로 180° 를 넘으면 다른 쪽 표현
                out.append((q, short))
    return out


def solve_ik(
    target_mm,
    closing_yaw_deg,
    tcp_mm=ik.TCP_MM,
    seed_deg=None,
    tol_mm=1.0,
    tol_deg=1.0,
    offsets_deg=None,
    roll_range_deg=None,
    bias_deg=None,
    tilt_deg=0.0,
    axis=0,
):
    """ik.solve_numeric 과 같은 인자 · 같은 고르는 규칙 (범위 · 손목 작은 해 · seed 가까운 해)."""
    b = np.zeros(5) if bias_deg is None else np.asarray(bias_deg, float)
    lo, hi = ik.QMIN - b, ik.QMAX - b
    if roll_range_deg is not None:
        lo[4] = max(lo[4], roll_range_deg[0] - b[4])
        hi[4] = min(hi[4], roll_range_deg[1] - b[4])
    target = np.asarray(target_mm, float)

    def errors(q):
        m = ik.fk(q, tcp_mm, offsets_deg)
        pos = float(np.linalg.norm(m[:3, 3] - target))
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, m[2, 2]))))
        return pos, tilt, abs(ik._wrap180(ik._closing_yaw(m) - closing_yaw_deg))

    upright = tilt_deg == 0.0 and axis == 0  # 앱이 쓰는 자세 (다듬기 · 방향 재기는 이때만)
    found, near = [], []
    for q, short in candidates(target, closing_yaw_deg, tilt_deg, tcp_mm, offsets_deg, axis):
        over = float(np.max(np.maximum(lo - q, q - hi)))
        if over <= 1e-9 and short <= 1e-9:
            # 관절 1 · 5 되풀이가 덜 맞은 채 끝날 수 있어 답을 fk 로 잰다 (Codex 12/13 F1)
            pos, tilt, ye = errors(q)
            turned = ye <= tol_deg if upright else True
            if pos <= tol_mm and abs(tilt - abs(tilt_deg)) <= tol_deg and turned:
                found.append((q, pos, tilt, ye if upright else 0.0))
                continue
        if upright and over <= NEAR_OVER_DEG and short <= NEAR_SHORT_MM:
            near.append(q)
    for q0 in near:  # 범위 · 도달 경계: 예전 IK 처럼 허용 오차 (1mm · 1°) 안이면 받는다
        q = ik._solve_from(q0, target, closing_yaw_deg, tcp_mm, offsets_deg, lo=lo, hi=hi)
        pos, tilt, ye = errors(q)
        if pos <= tol_mm and tilt <= tol_deg and ye <= tol_deg:
            found.append((q, pos, tilt, ye))
    if not found:
        return None
    if seed_deg is None:
        best = min(found, key=lambda f: (round(abs(float(f[0][4])), 3), abs(float(f[0][1]))))
    else:
        s = np.asarray(seed_deg, float)
        best = min(found, key=lambda f: float(np.abs(f[0] - s).sum()))
    q, pos, tilt, ye = best
    return ik.IKResult(tuple(round(float(v), 3) for v in q), pos, tilt, ye)
