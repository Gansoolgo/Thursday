"""해석적 IK 시험판 — 본체는 app/skills/analytic_ik.py 로 옮겼다 (12/13). 계산 도구가 쓰던 이름만 남긴다."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import ik  # noqa: E402
from app.skills.analytic_ik import REACH_MM, candidates, solve_ik  # noqa: E402, F401

# ---------------- 빠른 fk (결과는 ik.fk 와 같음, 계산용) ----------------
_FIXED_L = [f.copy() for f in ik._FIXED]
_ORIG_FK = ik.fk


def fast_fk(q_deg, tcp_mm=ik.TCP_MM, offsets_deg=None):
    off = (0.0,) * 5 if offsets_deg is None else offsets_deg
    m = _FIXED_L[0].copy()
    for i in range(5):
        if i:
            m = m @ _FIXED_L[i]
        a = math.radians(float(q_deg[i]) + float(off[i]))
        c, s = math.cos(a), math.sin(a)
        c0 = m[:, 0].copy()
        m[:, 0] = c0 * c + m[:, 1] * s
        m[:, 1] = m[:, 1] * c - c0 * s
    m[:, 3] = m @ np.array([tcp_mm[0], tcp_mm[1], tcp_mm[2], 1.0])
    return m


def install():
    """이 프로세스에서만 app.skills.ik 의 fk · solve_ik 을 바꿔 끼운다 (파일은 그대로)."""
    ik.fk = fast_fk
    ik.solve_ik = solve_ik
