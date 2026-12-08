"""카메라로 정한 점 · 인식한 소마 블록 위로 그리퍼 따라가기 (#9 보정 확인). 사람이 실행한다.

⚠ 실제 팔이 움직인다. AI 는 이 프로그램을 실행하지 않는다 (AGENTS.md 4번).
- 시작할 때 [움직이기] 는 꺼져 있다. 사람이 켜야 움직인다.
- 속도 10% (최대 20%), 작업 영역(매트 격자 안쪽) 밖 · IK 실패면 안 움직임.
- 목표 높이: 시작 --height-mm (기본 50), 실행 중 [h] 로 25 → 50 → 75mm 순환 (같은 자리에서 다시 감).
  물체 모드는 블록 윗면 + 15mm 보다 낮은 높이를 건너뛴다 (25mm 블록이면 50 · 75).
- 실측 높이: [m] → 자로 잰 그리퍼 끝 높이를 cm 로 치고 Enter → logs/arm_follow/..._height.csv 에
  목표 높이 · 계산 그리퍼 끝(x, y, z) · 실측 · 차이 · 관절값을 한 줄 저장.
- 먼 곳은 높이 120mm 로 올라갔다가 내려간다 (낮게 쓸고 가지 않게).
- 소마 조각은 세우면 높이가 50mm 를 넘을 수 있다 → 물체 모드에서는 --height-mm 을 조각보다 높게
  (예 80). 높이는 그리퍼 끝(손가락 끝 사이) 기준.
- [■ 정지] · 스페이스 · Esc: 그 자리에서 멈춤 (힘 유지). 다시 가려면 [움직이기] 를 다시 켠다.

쓰기 (저장소 맨 위, 시스템 Python: opencv · ultralytics · lerobot):
    python spikes/arm_follow.py --arm follower_1 --ik-py logs/robot_calib/ik126_d454958.py
    - 클릭 모드: 위 · 측면 화면을 누르면 그 자리 위 50mm 가 목표
    - 물체 모드: 고른 소마 블록 위 50mm 를 따라감. 위 카메라로 찾고, 팔에 가려 안 보이면 측면
      카메라로 찾는다. 블록 높이(--block-mm, 기본 25)만큼 시차 보정
    - 화면 표시는 실제 높이에 그린다: 목표 = 그리퍼가 갈 높이, 블록 = 윗면, 보라 + = 그리퍼 끝.
      회색 선 · 점은 그 아래 매트 바닥 점. 인식 결과(위 · 측면 좌표 · 차이)는 logs/arm_follow/*.csv
필요한 것: config/robot_calibration.yaml (robot_calib.py fit --save), 카메라 보정, 소마 모델
(config/devices.yaml models.soma_seg → models/soma_seg/…).
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import robot_calib as rc  # noqa: E402
from spikes import robot_calib as tool  # noqa: E402

OLD_MODEL = ROOT / "logs/detect/models/soma_seg_v1/yolo26n-seg/best_openvino_model"


def model_path(devices_yaml: Path = ROOT / "config" / "devices.yaml") -> Path:
    """소마 분할 모델 폴더: config/devices.yaml 의 models.soma_seg (D-17). 없으면 옛 로컬 경로."""
    try:
        import yaml  # noqa: PLC0415

        rel = (yaml.safe_load(devices_yaml.read_text(encoding="utf-8")) or {})["models"]["soma_seg"]
        return Path(rel) if Path(rel).is_absolute() else ROOT / rel
    except (OSError, KeyError, TypeError):
        return OLD_MODEL


MODEL = model_path()
CLASSES = ("soma_v", "soma_l", "soma_t", "soma_z", "soma_a", "soma_b", "soma_p")
CLASS_LABELS = ("V 빨강", "L 주황", "T 노랑", "Z 진파랑", "A 갈색", "B 초록", "P 보라")
GRID_W, GRID_H = 580.0, 420.0  # 매트 격자 (작업대 좌표, mm)
EDGE_MARGIN_MM = 20.0  # 격자 가장자리에서 이만큼 안쪽만 목표로
HEIGHT_MM = 50.0
HEIGHT_CHOICES = (25.0, 50.0, 75.0)  # 실행 중 [h] 로 고르는 목표 높이 (그리퍼 끝)
MIN_HEIGHT_MM = 25.0
BLOCK_CLEAR_MM = 15.0  # 물체 모드: 그리퍼 끝을 블록 윗면보다 이만큼은 위에
SAFE_Z_MM = 120.0  # 먼 곳으로 갈 때 지나가는 높이
FAR_MM = 60.0  # 평면 거리가 이보다 멀면 SAFE_Z 로 올라갔다 내려감
RETARGET_MM = 15.0  # 물체가 이만큼 넘게 움직였을 때만 새 목표
SPEED_PCT, SPEED_MAX = 10, 20
MAX_POS_ERR_MM, MAX_TILT_DEG = 3.0, 5.0
# 따라가기는 집지 않으므로 그리퍼가 기울어도 된다 (수직만 쓰면 받침에서 약 29cm 까지만 닿음).
# 수직에 가까울수록 좋게 풀고, 안 닿으면 이 각도까지 기울인다.
MAX_TILT_FOLLOW_DEG = 60.0
# 팔꿈치(3번 관절)를 이보다 더 굽히는 답은 쓰지 않는다. 범위 끝이라 보내도 덜 굽어 그리퍼가 목표보다
# 낮게 내려감 (12/08 높이 실측: 팔로워 2 는 읽은 각도 -49.1~-49.8° · 팔로워 1 은 -66.5~-68° 에서 멈춤,
# 실측이 목표보다 최대 20mm 낮음). 읽은 각도 + 영점 보정(URDF 각도) 으로 보면 두 팔 모두 약 -71.4° →
# 팔 공통 URDF 각도로 두고, 팔마다 영점 보정을 빼서 읽은 각도 한계로 바꾼다 (팔로워 1 ≈ -66.2°, 2 ≈ -48.8°).
# 서보 설정은 바꾸지 않고 IK 에서만 막는다. --elbow-min 으로 바꿈 (URDF 각도).
ELBOW_MIN_URDF_DEG = -71.0


def elbow_min_raw(calib: rc.ArmCalibration, urdf_min: float | None = ELBOW_MIN_URDF_DEG):
    """팔 공통 팔꿈치 한계(URDF 각도) → 이 팔의 읽은 각도 한계. URDF = 읽은 값 + 영점 보정."""
    return None if urdf_min is None else urdf_min - float(calib.offsets_deg[2])


DETECT_EVERY_S = 0.3
CONF = 0.5


# ---------------- 계산 (장치 없이, 테스트) ----------------
def pixel_to_table(h: np.ndarray, u: float, v: float) -> tuple[float, float]:
    p = h @ np.array([u, v, 1.0])
    return float(p[0] / p[2]), float(p[1] / p[2])


def camera_center(h: np.ndarray, size=(640, 480)) -> np.ndarray:
    """카메라 보정 H(픽셀 → 작업대 mm)에서 카메라 위치 (x, y, z) mm.
    주점 = 화면 가운데 · 정사각 픽셀이라고 가정해 초점거리를 구한다 (시차 보정용, 대략값)."""
    g = np.linalg.inv(np.asarray(h, float))
    cx, cy = size[0] / 2, size[1] / 2
    a = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1]]) @ g
    h1, h2 = a[:, 0], a[:, 1]
    cands = [-(h1[0] * h2[0] + h1[1] * h2[1]) / (h1[2] * h2[2])]
    den = h1[2] ** 2 - h2[2] ** 2
    if abs(den) > 1e-12:
        cands.append(-(h1[0] ** 2 + h1[1] ** 2 - h2[0] ** 2 - h2[1] ** 2) / den)
    f = float(np.sqrt(np.mean([v for v in cands if v > 0])))
    m = np.linalg.inv(np.array([[f, 0, cx], [0, f, cy], [0, 0, 1]])) @ g
    lam = 2 / (np.linalg.norm(m[:, 0]) + np.linalg.norm(m[:, 1]))
    r1, r2, t = m[:, 0] * lam, m[:, 1] * lam, m[:, 2] * lam
    if t[2] < 0:
        r1, r2, t = -r1, -r2, -t
    c = -np.c_[r1, r2, np.cross(r1, r2)].T @ t
    c[2] = abs(c[2])  # 매트 위
    return c


def at_height(cam_c, floor_xy, h: float) -> tuple[float, float]:
    """바닥이라고 본 점(floor_xy) → 같은 시선에서 높이 h 인 곳의 (x, y). 시차 보정."""
    c = np.asarray(cam_c, float)
    s = (c[2] - h) / c[2]
    x, y = c[:2] + (np.asarray(floor_xy, float) - c[:2]) * s
    return float(x), float(y)


def next_height(cur: float, mode: str, block_mm: float) -> float:
    """[h] 한 번: HEIGHT_CHOICES 에서 다음 높이. 물체 모드는 블록 윗면 + 여유보다 낮은 것을 건너뜀."""
    low = block_mm + BLOCK_CLEAR_MM if mode == "object" else MIN_HEIGHT_MM
    ok = [h for h in HEIGHT_CHOICES if h >= low] or [max(HEIGHT_CHOICES)]
    return next((h for h in ok if h > cur + 0.5), ok[0])


def parse_measured_cm(text: str) -> float | None:
    """실측 높이 입력(cm, 예 '4.6') → mm. 0 초과 40cm 이하만, 아니면 None."""
    try:
        v = float(text)
    except ValueError:
        return None
    return v * 10.0 if 0 < v <= 40 else None


HEIGHT_LOG_HEADER = "t,arm,target_x,target_y,target_h,tip_x,tip_y,tip_z,measured_mm,diff_mm,q\n"


def height_row(t, arm, tgt, target_h, tip, measured_mm, q) -> str:
    """실측 높이 기록 한 줄. diff = 실측 - 계산(그리퍼 끝 z)."""

    def f(v):
        return "" if v is None else f"{v:.1f}"

    tx, ty = tgt if tgt else (None, None)
    px, py, pz = tip[:3] if tip is not None else (None, None, None)
    diff = measured_mm - pz if pz is not None else None
    qs = " ".join(f"{v:.2f}" for v in q[:5]) if q is not None else ""
    vals = [
        f"{t:.1f}",
        arm,
        f(tx),
        f(ty),
        f(target_h),
        f(px),
        f(py),
        f(pz),
        f(measured_mm),
        f(diff),
    ]
    return ",".join(vals) + f",{qs}\n"


def in_workspace(x: float, y: float, margin: float = EDGE_MARGIN_MM) -> bool:
    return margin <= x <= GRID_W - margin and margin <= y <= GRID_H - margin


def polygon_centroid(xy: np.ndarray) -> tuple[float, float]:
    """다각형 넓이 중심 (마스크 윤곽). 넓이가 0 이면 점 평균."""
    xy = np.asarray(xy, float)
    x, y = xy[:, 0], xy[:, 1]
    a = x * np.roll(y, -1) - np.roll(x, -1) * y
    area = a.sum() / 2
    if abs(area) < 1e-9:
        return float(x.mean()), float(y.mean())
    cx = ((x + np.roll(x, -1)) * a).sum() / (6 * area)
    cy = ((y + np.roll(y, -1)) * a).sum() / (6 * area)
    return float(cx), float(cy)


def pick_detection(dets: list[dict], cls: int, conf: float = CONF) -> dict | None:
    """고른 클래스 중 가장 확신하는 것. dets = [{cls, conf, center}]."""
    c = [d for d in dets if d["cls"] == cls and d["conf"] >= conf]
    return max(c, key=lambda d: d["conf"]) if c else None


def plan_waypoints(cur_tip, target_xy, height: float = HEIGHT_MM) -> list[tuple]:
    """지금 그리퍼 끝 → 목표 (x, y, height). 멀면 SAFE_Z 로 올라가 옮긴 뒤 내려간다."""
    tx, ty = target_xy
    goal = (tx, ty, height)
    if cur_tip is None:
        return [(tx, ty, SAFE_Z_MM), goal]
    dist = float(np.hypot(cur_tip[0] - tx, cur_tip[1] - ty))
    if dist <= FAR_MM and cur_tip[2] >= height - 20:
        return [goal]
    up = max(SAFE_Z_MM, float(cur_tip[2]))
    return [(float(cur_tip[0]), float(cur_tip[1]), up), (tx, ty, up), goal]


def moved_enough(old_xy, new_xy, th: float = RETARGET_MM) -> bool:
    return old_xy is None or float(np.hypot(new_xy[0] - old_xy[0], new_xy[1] - old_xy[1])) > th


def make_plan(solver, cur_tip, target_xy, height, seed5):
    """경유점마다 관절값. 목표(마지막)는 작업 영역 · IK 를 꼭 통과해야 하고,
    중간 경유점(올라가기 · 옮기기)은 못 풀면 건너뛴다. 실패하면 이유(str)."""
    wps = plan_waypoints(cur_tip, target_xy, height)
    plan, seed = [], seed5
    for i, wp in enumerate(wps):
        last = i == len(wps) - 1
        j, why = solver.joints(wp, seed, check_ws=last or in_workspace(wp[0], wp[1], 0.0))
        if j is None:
            if last:
                return why
            continue
        plan.append(j)
        seed = j
    return plan


def tilt_deg(m: np.ndarray) -> float:
    """집게가 수직 아래에서 기운 각도. fk 의 3열 = 집게 z 축(손가락 반대쪽) → 위(+z) 면 0°."""
    return float(np.degrees(np.arccos(np.clip(m[2, 2], -1.0, 1.0))))


class Solver:
    """작업대 점 → 명령 관절값. fk 는 #126 ik.py (병합 전엔 파일로).

    vertical=True: #126 solve_ik (집게 수직 + 방향, 집기용, 2~4초).
    vertical=False (기본): 위치만 맞추는 IK — 수직에 가깝게, 안 닿으면 MAX_TILT_FOLLOW_DEG 까지 기울임.
    """

    def __init__(
        self, calib: rc.ArmCalibration, ik_mod, roll_range=None, vertical=False, elbow_min=None
    ):
        self.calib, self.ik, self.roll_range, self.vertical = calib, ik_mod, roll_range, vertical
        self.elbow_min = elbow_min  # 팔꿈치 최소각 (°), None = ik.QMIN 그대로
        self.last_tilt = 0.0

    def _fk(self, q5) -> np.ndarray:
        return self.ik.fk(list(q5), offsets_deg=self.calib.offsets_deg)

    def solve_position(self, target_base, seed5=None, max_tilt=MAX_TILT_FOLLOW_DEG):
        """(관절 5개, 위치 오차 mm, 기울기 °) 또는 None. 손목 돌리기는 지금 값 그대로."""
        lo = np.asarray(self.ik.QMIN, float)[:4].copy()
        if self.elbow_min is not None:
            lo[2] = max(lo[2], self.elbow_min)
        hi = np.asarray(self.ik.QMAX, float)[:4]
        roll = float(seed5[4]) if seed5 is not None else 0.0
        tgt = np.asarray(target_base, float)
        starts = [np.asarray(seed5[:4], float)] if seed5 is not None else []
        for pan in (-90.0, -45.0, 0.0, 45.0, 90.0):
            for arm in ((20.0, 0.0, 60.0), (40.0, -30.0, 80.0), (0.0, 30.0, 30.0)):
                starts.append(np.array([pan, *arm]))
        best = None
        for w in (30.0, 10.0, 3.0, 0.0):  # 수직 선호 무게: 크게 시작해 안 닿으면 줄임
            for q0 in starts:
                q = np.clip(q0, lo, hi)
                lam = 1e-2
                for _ in range(60):
                    m = self._fk([*q, roll])
                    r = np.concatenate([m[:3, 3] - tgt, w * m[:2, 2]])
                    jac = np.empty((r.size, 4))
                    for k in range(4):
                        dq = q.copy()
                        dq[k] += 0.1
                        m2 = self._fk([*dq, roll])
                        jac[:, k] = (np.concatenate([m2[:3, 3] - tgt, w * m2[:2, 2]]) - r) / 0.1
                    a = jac.T @ jac
                    # 범위 끝에 걸린 관절은 jac 열이 0 → 단위 행렬로 최소 감쇠를 넣어 늘 풀리게
                    damp = max(lam, 1e-6) * (np.diag(np.diag(a)) + np.eye(4))
                    try:
                        step = np.linalg.solve(a + damp, -jac.T @ r)
                    except np.linalg.LinAlgError:
                        break
                    q_new = np.clip(q + step, lo, hi)
                    m_new = self._fk([*q_new, roll])
                    r_new = np.concatenate([m_new[:3, 3] - tgt, w * m_new[:2, 2]])
                    if r_new @ r_new < r @ r:
                        q, lam = q_new, lam * 0.3
                        if np.linalg.norm(step) < 1e-3:
                            break
                    else:
                        lam *= 10.0
                m = self._fk([*q, roll])
                err, tilt = float(np.linalg.norm(m[:3, 3] - tgt)), tilt_deg(m)
                if err <= MAX_POS_ERR_MM and tilt <= max_tilt and (best is None or tilt < best[2]):
                    best = ((*[float(v) for v in q], roll), err, tilt)
            if best is not None:
                return best
        return None

    def tip(self, q5) -> np.ndarray:
        return self.calib.tcp_table(q5, lambda q, off: self.ik.fk(q, offsets_deg=off))

    def joints(self, p_table, seed5=None, yaw_table_deg: float = 0.0, check_ws: bool = True):
        """(관절 5개, 글) — 못 풀면 (None, 이유). check_ws=False: 올리기 경유점 (매트 밖일 수 있음)."""
        if check_ws and not in_workspace(p_table[0], p_table[1]):
            return None, f"작업 영역 밖 ({p_table[0]:.0f}, {p_table[1]:.0f})"
        if not self.vertical:
            got = self.solve_position(self.calib.table_to_base(p_table), seed5)
            if got is None:
                lim = "" if self.elbow_min is None else f", 팔꿈치 {self.elbow_min:.0f}° 까지"
                return None, f"팔이 닿지 않음 (기울여도 {MAX_TILT_FOLLOW_DEG:.0f}°{lim})"
            q5, _err, self.last_tilt = got
            return q5, "ok"
        r = self._vertical_ik(p_table, seed5, yaw_table_deg)
        if isinstance(r, str):
            return None, r
        if self.elbow_min is not None and r[2] < self.elbow_min - 0.05:
            return None, f"팔꿈치 범위 밖 ({r[2]:.1f}° < {self.elbow_min:.0f}°)"
        return r, "ok"

    def _vertical_ik(self, p_table, seed5, yaw_table_deg):
        r = self.ik.solve_ik(
            self.calib.table_to_base(p_table),
            self.calib.yaw_to_base(yaw_table_deg),
            seed_deg=None if seed5 is None else np.asarray(seed5, float),
            offsets_deg=self.calib.offsets_deg,
            roll_range_deg=self.roll_range,
        )
        if r is None:
            return "팔이 닿지 않음 (IK 실패)"
        if r.pos_err_mm > MAX_POS_ERR_MM or r.tilt_deg > MAX_TILT_DEG:
            return f"IK 오차 큼 (위치 {r.pos_err_mm:.1f}mm · 기울기 {r.tilt_deg:.1f}°)"
        return tuple(float(v) for v in r.q_deg)


# ---------------- 움직이는 일꾼 (팔 하나) ----------------
class Mover(threading.Thread):
    """목표가 바뀌면 경유점을 따라 저속 이동. 화면은 기다리지 않는다."""

    def __init__(self, tq: tool.Torque, solver: Solver):
        super().__init__(daemon=True)
        self.tq, self.solver = tq, solver
        self.lock = threading.Lock()
        self.target: tuple[float, float] | None = None
        self.version = 0
        self.enabled = False
        self.speed = SPEED_PCT
        self.height = HEIGHT_MM
        self.status = "대기"
        self.moving = False
        self._done_version = 0
        self._quit = False

    def set_target(self, xy) -> None:
        with self.lock:
            self.target = (float(xy[0]), float(xy[1]))
            self.version += 1

    def enable(self, on: bool) -> None:
        arm = self.tq.arm
        if on and arm is not None:
            arm.release_stop()
        self.enabled = on
        self._done_version = 0 if on else self._done_version

    def stop(self) -> None:
        self.enabled = False
        if self.tq.arm is not None:
            self.tq.arm.stop()  # 그 자리 유지 (움직이던 중이면 move_joints 가 멈춘다)
        self.status = "■ 정지 — 다시 가려면 [움직이기 켜기]"

    def quit(self) -> None:
        self._quit = True

    def run(self) -> None:
        while not self._quit:
            time.sleep(0.05)
            arm = self.tq.arm
            if not self.enabled or arm is None or self.target is None:
                continue
            if arm.torque_on is False:
                self.status = "토크가 꺼져 있음 → [토크 켜기]"
                continue
            with self.lock:
                ver, tgt = self.version, self.target
            if ver == self._done_version:
                continue
            q = arm.read_joints()
            if q is None:
                self.status = "관절을 못 읽음"
                continue
            try:
                cur_tip = self.solver.tip(q[:5])
                plan = make_plan(self.solver, cur_tip, tgt, self.height, q[:5])
            except Exception as e:  # 계산 오류로 일꾼이 죽으면 화면은 '대기' 로 멈춰 보임 (12/03)
                plan = f"계산 오류 {type(e).__name__}: {e}"
            if isinstance(plan, str):
                self.status = f"안 움직임: {plan}"
                plan = None
            self._done_version = ver
            if not plan:
                continue
            self.moving = True
            for k, j in enumerate(plan):
                if not self.enabled:
                    break
                self.status = (
                    f"이동 {k + 1}/{len(plan)} → ({tgt[0]:.0f}, {tgt[1]:.0f}, {self.height:.0f})"
                )
                res = arm.move_joints(
                    [*j, q[5]], speed_pct=self.speed, should_stop=lambda: not self.enabled
                )
                if res != "SUCCESS":
                    self.status = f"이동 멈춤: {res} {arm.error}"
                    break
            else:
                self.status = (
                    f"도착 ({tgt[0]:.0f}, {tgt[1]:.0f}, {self.height:.0f}) · 그리퍼 기울기 "
                    f"{self.solver.last_tilt:.0f}°"
                )
            self.moving = False


# ---------------- 물체 인식 ----------------
class Detector:
    def __init__(self, model_dir: Path = MODEL):
        from ultralytics import YOLO

        self.model = YOLO(str(model_dir), task="segment")

    def __call__(self, bgr) -> list[dict]:
        r = self.model.predict(bgr, imgsz=640, conf=0.25, verbose=False)[0]
        out = []
        if r.boxes is None:
            return out
        polys = r.masks.xy if r.masks is not None else [None] * len(r.boxes)
        for b, poly in zip(r.boxes, polys, strict=False):
            x0, y0, x1, y1 = (float(v) for v in b.xyxy[0])
            center = (
                polygon_centroid(poly)
                if poly is not None and len(poly) >= 3
                else ((x0 + x1) / 2, (y0 + y1) / 2)
            )
            out.append(
                {
                    "cls": int(b.cls),
                    "conf": float(b.conf),
                    "center": center,
                    "box": (x0, y0, x1, y1),
                }
            )
        return out


# ---------------- 화면 ----------------
def main(argv=None) -> None:
    ap = argparse.ArgumentParser(
        description="카메라로 정한 점 · 소마 블록 위로 그리퍼 따라가기 (#9)"
    )
    ap.add_argument("--arm", default="follower_1")
    ap.add_argument("--ik-py", required=True, help="순운동학 · IK 파일 (PR #126 ik.py)")
    ap.add_argument("--height-mm", type=float, default=HEIGHT_MM)
    ap.add_argument("--cams", default="0,1")
    ap.add_argument(
        "--block-mm",
        type=float,
        default=25.0,
        help="물체 모드 시차 보정 높이 (블록 윗면, 0 이면 보정 안 함)",
    )
    ap.add_argument(
        "--vertical", action="store_true", help="그리퍼를 수직으로만 (집기용 IK, 닿는 범위 좁음)"
    )
    ap.add_argument(
        "--elbow-min",
        type=float,
        default=None,
        help=f"팔꿈치 최소각 (URDF °, 두 팔 공통). 기본 {ELBOW_MIN_URDF_DEG:g}",
    )
    args = ap.parse_args(argv)
    if args.height_mm < MIN_HEIGHT_MM:
        sys.exit(f"높이는 {MIN_HEIGHT_MM:.0f}mm 이상으로 (그리퍼가 매트에 닿지 않게)")

    import cv2

    calib = rc.load(args.arm)
    if calib is None:
        sys.exit(f"{args.arm} 보정값이 없습니다 (robot_calib.py fit --save)")
    import importlib.util

    spec = importlib.util.spec_from_file_location("ik_ext", args.ik_py)
    ik = importlib.util.module_from_spec(spec)
    sys.modules["ik_ext"] = ik
    spec.loader.exec_module(ik)
    ik_cal = getattr(ik, "CALIB_MAT", {}).get(args.arm)
    elbow_min = elbow_min_raw(
        calib, args.elbow_min if args.elbow_min is not None else ELBOW_MIN_URDF_DEG
    )
    solver = Solver(
        calib,
        ik,
        getattr(ik_cal, "roll_range_deg", None),
        vertical=args.vertical,
        elbow_min=elbow_min,
    )

    from spikes import calibration as cal

    cams = tool.parse_ids(args.cams)
    hs = {c: tool.camera_h(c)[0] for c in cams}

    def obj_xy_of(cam, d):
        """인식 결과 → 작업대 (x, y). 블록 높이만큼 시차 보정."""
        xy = pixel_to_table(hs[cam], *d["center"])
        if args.block_mm <= 0:
            return xy
        if cam not in cam_cs:
            f = win.last[cam]
            cam_cs[cam] = camera_center(hs[cam], (f.shape[1], f.shape[0]))
        return at_height(cam_cs[cam], xy, args.block_mm)

    win = tool.CalibWindow(f"arm_follow {args.arm}", {c: cal.Source(c, None) for c in cams}, hs)
    cam_cs = win.cam_cs  # 카메라 위치 (시차 보정 · 높이 표시), 처음 화면 크기로 계산
    log_path = ROOT / "logs" / "arm_follow" / f"{time.strftime('%Y%m%d_%H%M%S')}_{args.arm}.csv"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_f = log_path.open("w", encoding="utf-8", newline="")
    log_f.write("t,cls,cam,x,y,conf,top_x,top_y,side_x,side_y,diff_mm,used\n")
    hlog_path = log_path.with_name(log_path.stem + "_height.csv")  # 실측 높이 [m]
    hlog_f = None
    typing: str | None = None  # 실측 높이 입력 중인 글자 (None = 입력 안 함)
    last_meas = ""

    tq = tool.Torque(args.arm)
    mover = Mover(tq, solver)
    mover.height = args.height_mm
    mover.start()
    detector = None
    mode, cls = "click", 2  # 처음엔 클릭 모드, 물체는 T(노랑)
    obj_xy, last_det_t, dets, msg = (
        None,
        0.0,
        [],
        "① [팔 연결] → ② 화면을 눌러 목표 → ③ [움직이기 켜기]",
    )

    clicked: list[tuple[int, int]] = []
    orig_mouse = win._on_mouse

    def on_mouse(event, x, y, flags, param):
        orig_mouse(event, x, y, flags, param)
        if event == cv2.EVENT_LBUTTONUP and y < tool.TILE_H:
            clicked.append((x, y))

    cv2.setMouseCallback(win.title, on_mouse)
    try:
        while not win.closed():
            q = tq.joints()
            tip = solver.tip(q[:5]) if q else None
            # 클릭 → 목표
            while clicked:
                x, y = clicked.pop(0)
                k = x // tool.TILE_W
                cam = cams[k]
                frame = win.last[cam]
                if frame is None:
                    continue
                sx, sy = frame.shape[1] / tool.TILE_W, frame.shape[0] / tool.TILE_H
                tx, ty = pixel_to_table(hs[cam], (x - k * tool.TILE_W) * sx, y * sy)
                if mode == "click":
                    if in_workspace(tx, ty):
                        mover.set_target((tx, ty))
                        msg = f"목표 ({tx:.0f}, {ty:.0f}) — {tool.CAM_NAMES.get(cam)} 화면에서 누름"
                    else:
                        msg = f"작업 영역 밖이라 무시 ({tx:.0f}, {ty:.0f})"
            # 물체 인식: 위 카메라 먼저, 가려서 안 보이면 측면 카메라 (블록 높이 시차 보정)
            for cam in cams:  # 높이 표시용 카메라 위치 (화면이 들어오면 한 번)
                if cam not in cam_cs and win.last[cam] is not None:
                    f = win.last[cam]
                    cam_cs[cam] = camera_center(hs[cam], (f.shape[1], f.shape[0]))
            if mode == "object" and time.time() - last_det_t > DETECT_EVERY_S:
                last_det_t = time.time()
                if detector is None:
                    msg = "소마 모델 불러오는 중…"
                    detector = Detector()
                found = {}  # cam → (xy, det)
                dets = {}
                for cam in cams:
                    frame = win.last[cam]
                    if frame is None:
                        continue
                    dets[cam] = detector(frame[:, :, ::-1].copy())
                    d = pick_detection(dets[cam], cls)
                    if d is not None:
                        found[cam] = (obj_xy_of(cam, d), d)
                if not found:
                    msg = f"{CLASS_LABELS[cls]} 블록이 두 카메라 모두 안 보임"
                else:
                    cam = next(c for c in cams if c in found)  # 앞 순서(위) 우선
                    xy, d = found[cam]
                    diff, dmm = "", None
                    if len(found) > 1:
                        a, b = (found[c][0] for c in cams if c in found)
                        dmm = float(np.hypot(a[0] - b[0], a[1] - b[1]))
                        diff = f" · 위·측면 차이 {dmm:.0f}mm"
                    tp = found.get(cams[0], ((None, None), None))[0]
                    sp = (
                        found.get(cams[1], ((None, None), None))[0]
                        if len(cams) > 1
                        else (None, None)
                    )
                    vals = [time.time(), CLASSES[cls], cam, xy[0], xy[1], d["conf"], *tp, *sp, dmm]
                    log_f.write(
                        ",".join(
                            "" if v is None else (f"{v:.1f}" if isinstance(v, float) else str(v))
                            for v in vals
                        )
                        + f",{'top' if cam == cams[0] else 'side'}\n"
                    )
                    log_f.flush()
                    src = tool.CAM_NAMES.get(cam, str(cam))
                    if moved_enough(obj_xy, xy):
                        obj_xy = xy
                        if in_workspace(*xy):
                            mover.set_target(xy)
                            msg = (
                                f"{CLASS_LABELS[cls]} ({xy[0]:.0f}, {xy[1]:.0f}) {src} "
                                f"신뢰 {d['conf']:.2f}{diff}"
                            )
                        else:
                            msg = f"{CLASS_LABELS[cls]} 가 작업 영역 밖 ({xy[0]:.0f}, {xy[1]:.0f})"
                    else:
                        msg = f"{CLASS_LABELS[cls]} ({xy[0]:.0f}, {xy[1]:.0f}) {src}{diff}"
            tgt = mover.target
            marks = {}
            if tgt is not None:
                marks["T"] = (*tgt, mover.height)  # 목표 = 그리퍼가 갈 높이에 그림 (빨간 원)
            if mode == "object" and isinstance(dets, dict):
                for cam, cd in dets.items():
                    for i, d in enumerate(cd):
                        if d["cls"] == cls and d["conf"] >= CONF:
                            bx, by = obj_xy_of(cam, d)
                            marks[f"{'t' if cam == cams[0] else 's'}{i}"] = (bx, by, args.block_mm)
            lines = [
                f"{args.arm} · 토크 {tool.TORQUE_TEXT.get(tq.torque_on, '?')} · "
                f"움직이기 {'켜짐' if mover.enabled else '꺼짐'} · 속도 {mover.speed}% · 높이 {mover.height:.0f}mm · "
                f"모드: {'클릭' if mode == 'click' else '물체 ' + CLASS_LABELS[cls]}",
                "그리퍼 끝: "
                + (
                    f"({tip[0]:.0f}, {tip[1]:.0f}, {tip[2]:.0f}) mm"
                    if tip is not None
                    else "팔 연결 전"
                )
                + (f" · 목표 ({tgt[0]:.0f}, {tgt[1]:.0f})" if tgt else " · 목표 없음")
                + last_meas,
                f"상태: {mover.status}",
                f"실측 높이 입력: {typing}▌ cm  (숫자 · Enter 저장 · Backspace 지우기 · m 취소)"
                if typing is not None
                else msg,
            ]
            buttons = [
                ("t", tq.label(), tq.arm is None),
                ("c", "클릭 모드 [c]", mode == "click"),
                ("o", "물체 모드 [o]", mode == "object"),
                ("k", f"물체: {CLASS_LABELS[cls]} [k]", False),
                (
                    "g",
                    "움직이기 끄기 [g]" if mover.enabled else "움직이기 켜기 [g]",
                    not mover.enabled,
                ),
                (" ", "■ 정지 [Space]", mover.enabled or mover.moving),
                ("+", f"속도 {mover.speed}% [+/-]", False),
                ("h", f"높이 {mover.height:.0f}mm [h]", False),
                ("m", "실측 입력 [m]", typing is not None),
                ("q", "끝 [q]", False),
            ]
            k = win.show(lines, buttons, marks, set(), "T" if tgt else None, tip)
            if typing is not None and k is not None and k not in (" ", "q"):  # 정지 · 끝은 그대로
                if k in "0123456789.":
                    typing = (typing + k)[:6]
                elif k == "\b":
                    typing = typing[:-1]
                elif k == "m":
                    typing, msg = None, "실측 입력 취소"
                elif k in ("\r", "\n"):
                    mm = parse_measured_cm(typing)
                    if mm is None:
                        msg = f"'{typing}' 은 높이로 못 씀 (cm, 0~40)"
                    else:
                        if hlog_f is None:
                            hlog_f = hlog_path.open("w", encoding="utf-8", newline="")
                            hlog_f.write(HEIGHT_LOG_HEADER)
                        hlog_f.write(
                            height_row(time.time(), args.arm, tgt, mover.height, tip, mm, q)
                        )
                        hlog_f.flush()
                        calc = (
                            f" · 계산 {tip[2]:.0f} · 차이 {mm - tip[2]:+.0f}"
                            if tip is not None
                            else ""
                        )
                        last_meas = f" · 실측 {mm:.0f}mm{calc}"
                        msg = f"실측 {mm:.0f}mm 저장 → {hlog_path.name}"
                    typing = None
                k = None
            if k in ("q",):
                break
            if k == " ":
                mover.stop()
            elif k == "t":
                msg = tq.press()
            elif k == "c":
                mode, msg = "click", "클릭 모드: 위 · 측면 화면을 누르면 목표"
            elif k == "o":
                mode, obj_xy, msg = "object", None, f"물체 모드: {CLASS_LABELS[cls]} 를 따라감"
                if mover.height < args.block_mm + BLOCK_CLEAR_MM:  # 블록에 닿지 않게 올림
                    mover.height = next_height(mover.height, mode, args.block_mm)
                    msg += f" · 높이 {mover.height:.0f}mm 로 올림"
            elif k == "m":
                typing = ""
            elif k == "h":
                mover.height = next_height(mover.height, mode, args.block_mm)
                if mover.target is not None:
                    mover.set_target(mover.target)  # 같은 자리에서 새 높이로 다시 감
                msg = f"목표 높이 {mover.height:.0f}mm (그리퍼 끝 · 매트 기준)"
            elif k == "k" or (k and k in "1234567"):
                cls = (cls + 1) % len(CLASSES) if k == "k" else int(k) - 1
                obj_xy, msg = None, f"따라갈 블록: {CLASS_LABELS[cls]}"
            elif k == "g":
                if not mover.enabled and tq.arm is None:
                    msg = "먼저 [팔 연결]"
                else:
                    mover.enable(not mover.enabled)
                    msg = "움직이기 켜짐 — 목표로 갑니다" if mover.enabled else "움직이기 꺼짐"
            elif k in ("+", "="):
                mover.speed = min(SPEED_MAX, mover.speed + 5)
            elif k == "-":
                mover.speed = max(5, mover.speed - 5)
    finally:
        mover.stop()
        mover.quit()
        win.close()
        tq.close()  # 토크는 그대로 (팔이 떨어지지 않게)
        log_f.close()
        print(f"인식 기록: {log_path}")
        if hlog_f is not None:
            hlog_f.close()
            print(f"실측 높이 기록: {hlog_path}")


if __name__ == "__main__":
    main()
