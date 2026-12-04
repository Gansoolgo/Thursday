"""카메라 작업대 좌표 ↔ 팔 받침 좌표 보정 (#9). numpy 만 쓴다.

사람이 그리퍼 끝(TCP)을 작업대 위 알려진 점에 손으로 대면 그때의 관절 각도를 저장한다.
관절 각도 → 팔 받침 좌표는 순운동학(fk), 받침 좌표 → 작업대 좌표는 받침 위치 · 방향.
여러 점을 모아 아래 값을 최소제곱으로 맞춘다.

- 받침 위치 x_mm, y_mm, 높이 z_mm, 방향 forward_deg (작업대 좌표)
- 관절 영점 보정 offsets_deg (팔마다 LeRobot 보정의 0° 가 URDF 와 달라 3~7cm 짧게 계산됨, #126)

점 종류
- "xyz": x · y · z 를 모두 아는 점 (매트 위 마커 중심, z=0)
- "z":   높이만 아는 점 (높이를 잰 상자 윗면, 매트 아무 곳) — 높이 · 기울기 보정

값 모양은 PR #126 의 ArmMount(app/skills/ik.py)와 같다: x_mm · y_mm 은 받침 원점(URDF base_link),
forward_deg 는 팔 앞(+x)이 작업대 +x 에서 +y 쪽으로 잰 각도. 작업대 좌표(D-16 12/03, y = 로봇 쪽)는
위에서 봐서 x→y 가 반시계(오른손 좌표계)라 table_y_is_left=True 가 기본 (12/02 실제 팔 점으로 확인:
False 로 맞추면 평면 오차 평균 34mm, True 면 8mm).
fk 는 인자로 받는다 (기본: app.skills.ik.fk). fk(q_deg(5), offsets_deg(5)) → 4x4 또는 xyz.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "robot_calibration.yaml"
JOINT_NAMES = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll")
# 기본으로 맞추는 관절 영점: lift · elbow · wrist_flex. pan 은 받침 방향과 거의 같은 값이라,
# roll 은 그리퍼 끝 위치에 거의 영향이 없어 맞추지 않는다.
DEFAULT_FIT_JOINTS = (1, 2, 3)

FkFn = Callable[[Sequence[float], Sequence[float]], np.ndarray]


@dataclass
class TouchPoint:
    """그리퍼 끝을 댄 점 하나."""

    q_deg: tuple[float, ...]  # 관절 5개 (도), 한방 · LeRobot 이 읽는 값
    target_mm: tuple[float, float, float]  # 작업대 좌표 (z 만 아는 점은 x · y 무시)
    kind: str = "xyz"  # "xyz" | "z"
    label: str = ""
    holdout: bool = False  # True 면 맞출 때 안 쓰고 확인에만 씀

    def to_dict(self) -> dict:
        return {
            "q_deg": [float(v) for v in self.q_deg],
            "target_mm": [float(v) for v in self.target_mm],
            "kind": self.kind,
            "label": self.label,
            "holdout": self.holdout,
        }

    @classmethod
    def from_dict(cls, d: dict) -> TouchPoint:
        return cls(
            tuple(float(v) for v in d["q_deg"][:5]),
            tuple(float(v) for v in d["target_mm"]),
            d.get("kind", "xyz"),
            d.get("label", ""),
            bool(d.get("holdout", False)),
        )


@dataclass
class ArmCalibration:
    """팔 하나의 보정값 (작업대 좌표 기준)."""

    arm_id: str
    x_mm: float
    y_mm: float
    forward_deg: float
    z_mm: float = 0.0
    table_y_is_left: bool = True
    offsets_deg: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0, 0.0)
    stats: dict = field(default_factory=dict)

    # ---------- 좌표 변환 ----------
    def base_to_table(self, p_base) -> np.ndarray:
        """팔 받침 좌표(mm) → 작업대 좌표(mm). #126 ArmMount.to_base 의 반대."""
        p = np.asarray(p_base, float)
        a = math.radians(self.forward_deg if self.table_y_is_left else -self.forward_deg)
        c, s = math.cos(a), math.sin(a)
        px = c * p[0] - s * p[1]
        py = s * p[0] + c * p[1]
        if not self.table_y_is_left:
            py = -py
        return np.array([px + self.x_mm, py + self.y_mm, p[2] + self.z_mm])

    def yaw_to_base(self, yaw_table_deg: float) -> float:
        """작업대 방향(°, +x 에서 +y 쪽) → 팔 받침 좌표 방향 (#126 ArmMount.yaw_to_base 와 같음)."""
        y = yaw_table_deg if self.table_y_is_left else -yaw_table_deg
        f = self.forward_deg if self.table_y_is_left else -self.forward_deg
        return (y - f + 180.0) % 360.0 - 180.0

    def table_to_base(self, p_table) -> np.ndarray:
        """작업대 좌표(mm) → 팔 받침 좌표(mm). #126 ArmMount.to_base 와 같은 계산."""
        p = np.asarray(p_table, float)
        px, py = p[0] - self.x_mm, p[1] - self.y_mm
        if not self.table_y_is_left:
            py = -py
        a = math.radians(self.forward_deg if self.table_y_is_left else -self.forward_deg)
        c, s = math.cos(a), math.sin(a)
        z = p[2] if p.shape[0] > 2 else 0.0
        return np.array([c * px + s * py, -s * px + c * py, z - self.z_mm])

    def tcp_table(self, q_deg, fk: FkFn | None = None) -> np.ndarray:
        """관절 각도 → 그리퍼 끝의 작업대 좌표(mm)."""
        return self.base_to_table(_tcp(fk or default_fk(), q_deg, self.offsets_deg))

    # ---------- 저장 ----------
    def to_dict(self) -> dict:
        d = {
            "x_mm": round(self.x_mm, 2),
            "y_mm": round(self.y_mm, 2),
            "z_mm": round(self.z_mm, 2),
            "forward_deg": round(self.forward_deg, 3),
            "table_y_is_left": self.table_y_is_left,
            "offsets_deg": {
                n: round(float(v), 3) for n, v in zip(JOINT_NAMES, self.offsets_deg, strict=True)
            },
        }
        if self.stats:
            d["stats"] = self.stats
        return d

    @classmethod
    def from_dict(cls, arm_id: str, d: dict) -> ArmCalibration:
        off = d.get("offsets_deg", {})
        offsets = (
            tuple(float(off.get(n, 0.0)) for n in JOINT_NAMES)
            if isinstance(off, dict)
            else tuple(off)
        )
        return cls(
            arm_id,
            float(d["x_mm"]),
            float(d["y_mm"]),
            float(d["forward_deg"]),
            float(d.get("z_mm", 0.0)),
            bool(d.get("table_y_is_left", True)),
            offsets,
            dict(d.get("stats", {})),
        )


def default_fk() -> FkFn:
    """PR #126 의 순운동학 (app.skills.ik.fk). 없으면 알기 쉬운 오류."""
    try:
        from app.skills.ik import fk  # noqa: PLC0415
    except ImportError as e:  # #126 병합 전
        raise RuntimeError("순운동학 app.skills.ik.fk 가 없습니다 (PR #126 병합 필요)") from e
    return lambda q, off: fk(q, offsets_deg=off)


def _tcp(fk: FkFn, q_deg, offsets_deg) -> np.ndarray:
    m = np.asarray(fk(list(q_deg[:5]), list(offsets_deg)), float)
    return m[:3, 3] if m.ndim == 2 else m[:3]


# ---------------- 맞추기 ----------------
def _residuals(calib: ArmCalibration, points: Sequence[TouchPoint], fk: FkFn) -> np.ndarray:
    out = []
    for p in points:
        t = calib.tcp_table(p.q_deg, fk)
        if p.kind == "z":
            out.append(t[2] - p.target_mm[2])
        else:
            out.extend(t - np.asarray(p.target_mm, float))
    return np.array(out)


def _with(calib: ArmCalibration, v: np.ndarray, joints: Sequence[int]) -> ArmCalibration:
    off = list(calib.offsets_deg)
    for j, val in zip(joints, v[4:], strict=True):
        off[j] = float(val)
    return ArmCalibration(
        calib.arm_id,
        float(v[0]),
        float(v[1]),
        float(v[2]),
        float(v[3]),
        calib.table_y_is_left,
        tuple(off),
    )


def initial_guess(
    arm_id: str, points: Sequence[TouchPoint], fk: FkFn, table_y_is_left: bool = True
) -> ArmCalibration:
    """관절 영점 보정 없이, xyz 점으로 받침 위치 · 방향을 한 번에 구한다 (2D 회전 맞추기)."""
    xyz = [p for p in points if p.kind == "xyz"]
    if len(xyz) < 2:
        raise ValueError("x · y 를 아는 점이 2개 이상 필요합니다")
    base = np.array([_tcp(fk, p.q_deg, (0.0,) * 5) for p in xyz])
    tab = np.array([p.target_mm for p in xyz], float)
    tab2 = tab[:, :2].copy()
    if not table_y_is_left:
        tab2[:, 1] = -tab2[:, 1]  # 반시계 좌표로 바꿔 회전만 맞춘다
    mb, mt = base[:, :2].mean(0), tab2.mean(0)
    h = (base[:, :2] - mb).T @ (tab2 - mt)
    ang = math.atan2(h[0, 1] - h[1, 0], h[0, 0] + h[1, 1])
    c, s = math.cos(ang), math.sin(ang)
    t = mt - np.array([[c, -s], [s, c]]) @ mb
    if not table_y_is_left:
        t[1] = -t[1]
    fwd = math.degrees(ang) if table_y_is_left else -math.degrees(ang)
    z = float(np.mean(tab[:, 2] - base[:, 2]))
    return ArmCalibration(arm_id, float(t[0]), float(t[1]), fwd, z, table_y_is_left)


def fit(
    arm_id: str,
    points: Sequence[TouchPoint],
    fk: FkFn | None = None,
    fit_joints: Sequence[int] = DEFAULT_FIT_JOINTS,
    table_y_is_left: bool = True,
    iters: int = 100,
) -> ArmCalibration:
    """점으로 받침 위치 · 높이 · 방향과 관절 영점을 맞춘다 (Levenberg-Marquardt).

    holdout=True 인 점은 맞출 때 쓰지 않는다. 결과 stats 에 맞춘 점 · 확인 점 오차를 적는다.
    """
    fk = fk or default_fk()
    used = [p for p in points if not p.holdout]
    n_res = sum(3 if p.kind == "xyz" else 1 for p in used)
    n_par = 4 + len(fit_joints)
    if n_res < n_par + 2:
        raise ValueError(f"점이 모자랍니다: 식 {n_res}개 < 맞출 값 {n_par}개 + 2")
    c = initial_guess(arm_id, used, fk, table_y_is_left)
    v = np.array([c.x_mm, c.y_mm, c.forward_deg, c.z_mm] + [0.0] * len(fit_joints))
    lam = 1e-3
    r = _residuals(_with(c, v, fit_joints), used, fk)
    cost = float(r @ r)
    for _ in range(iters):
        jac = np.empty((r.size, v.size))
        for k in range(v.size):
            dv = np.zeros_like(v)
            dv[k] = 1e-4
            jac[:, k] = (_residuals(_with(c, v + dv, fit_joints), used, fk) - r) / 1e-4
        a = jac.T @ jac
        g = jac.T @ r
        step = np.linalg.solve(a + lam * np.diag(np.diag(a) + 1e-9), -g)
        v_new = v + step
        r_new = _residuals(_with(c, v_new, fit_joints), used, fk)
        cost_new = float(r_new @ r_new)
        if cost_new < cost:
            v, r, lam = v_new, r_new, lam * 0.3
            if cost - cost_new < 1e-10 * max(cost, 1.0):
                cost = cost_new
                break
            cost = cost_new
        else:
            lam *= 10.0
            if lam > 1e8:
                break
    out = _with(c, v, fit_joints)
    out.stats = summarize(out, points, fk)
    return out


# ---------------- 오차 ----------------
def point_errors(
    calib: ArmCalibration, points: Sequence[TouchPoint], fk: FkFn | None = None
) -> list[dict]:
    """점마다 오차 (mm). xyz 점은 평면(xy) · 높이(z) · 3D, z 점은 높이만."""
    fk = fk or default_fk()
    out = []
    for p in points:
        t = calib.tcp_table(p.q_deg, fk)
        d = t - np.asarray(p.target_mm, float)
        e = {"label": p.label, "kind": p.kind, "holdout": p.holdout, "z": float(d[2])}
        if p.kind == "xyz":
            e["xy"] = float(np.hypot(d[0], d[1]))
            e["xyz"] = float(np.linalg.norm(d))
        out.append(e)
    return out


def summarize(calib: ArmCalibration, points: Sequence[TouchPoint], fk: FkFn | None = None) -> dict:
    """맞춘 점 · 확인 점(holdout) 각각 평면 오차 평균 · 최대, 높이 오차 평균(절댓값) · 최대."""
    errs = point_errors(calib, points, fk)
    out: dict = {}
    for name, sel in (("fit", False), ("holdout", True)):
        es = [e for e in errs if e["holdout"] == sel]
        if not es:
            continue
        xy = [e["xy"] for e in es if "xy" in e]
        z = [abs(e["z"]) for e in es]
        s = {"points": len(es)}
        if xy:
            s["xy_mean_mm"] = round(float(np.mean(xy)), 2)
            s["xy_max_mm"] = round(float(np.max(xy)), 2)
        s["z_mean_mm"] = round(float(np.mean(z)), 2)
        s["z_max_mm"] = round(float(np.max(z)), 2)
        out[name] = s
    return out


# ---------------- 파일 ----------------
HEADER = """\
# 카메라 작업대 좌표(table, mm) ↔ 팔 받침 좌표 보정값 — Issue #9. spikes/robot_calib.py fit 이 쓴다.
# 작업대 좌표는 config/camera_calibration.yaml 과 같음
#   (D-16 12/03: 원점 = 사용자가 볼 때 매트 왼쪽 아래 (0, 0) = 2번 마커 모서리, x = 오른쪽,
#    y = 로봇 쪽, 위에서 봐서 반시계).
# x_mm · y_mm: 팔 받침 원점(URDF base_link) 위치, z_mm: 받침 원점 높이, forward_deg: 팔 앞 방향
#   (작업대 +x 에서 +y 쪽으로 잰 각도), offsets_deg: URDF 각도 = 읽은 관절값 + 보정.
# 모양은 app/skills/ik.py ArmMount · ArmCalib 와 같음. 팔이나 카메라를 옮기면 다시 보정.
"""


def load_all(path: Path = CONFIG_PATH) -> dict[str, ArmCalibration]:
    import yaml  # noqa: PLC0415

    if not Path(path).exists():
        return {}
    d = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {k: ArmCalibration.from_dict(k, v) for k, v in (d.get("arms") or {}).items()}


def load(arm_id: str, path: Path = CONFIG_PATH) -> ArmCalibration | None:
    return load_all(path).get(arm_id)


def save(calib: ArmCalibration, path: Path = CONFIG_PATH) -> None:
    """이 팔 값만 바꾸고 다른 팔 값은 그대로 둔다."""
    import yaml  # noqa: PLC0415

    arms = {k: v.to_dict() for k, v in load_all(path).items()}
    arms[calib.arm_id] = calib.to_dict()
    body = yaml.safe_dump({"arms": dict(sorted(arms.items()))}, allow_unicode=True, sort_keys=False)
    Path(path).write_text(HEADER + body, encoding="utf-8")
