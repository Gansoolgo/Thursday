"""카메라-로봇팔 좌표 보정 도구 (#9). 사람이 실행한다 — AI 는 실행하지 않는다.

팔을 움직이는 명령은 없다. 관절 각도를 읽기만 하고, 토크는 사람이 키로 끄고 켠다.

순서 (팔로워 1 먼저)
1. 카메라 보정이 최신인지 확인: python spikes/calibration.py health  (틀어졌으면 calibrate)
2. 검증 종이(마커 10~15, 20~25)를 팔이 닿는 곳에 평평하게 놓는다.
3. 점 모으기 (위 0번 + 측면 1번, 마커 위치는 두 카메라 평균 · 차이 크면 위 카메라만):
       python spikes/robot_calib.py collect --arm follower_1 --cams 0,1 --box-mm 50
   - m          : 팔을 치운 채 마커 위치 찍기 (카메라 → 작업대 좌표)
   - t          : 토크 끄기(3초 안에 두 번, 팔을 손으로 받칠 것) · 켜기(한 번, 그 자리 유지)
   - 스페이스 (또는 버튼): 그리퍼를 닫고 끝을 "지금 마커" 중심에 댄 채 누름 → 관절 각도 저장
   - n          : 지금 마커 건너뛰기 (팔이 안 닿음)
   - b          : 그리퍼 끝을 높이 잰 상자 윗면에 대고 누름 (높이만 아는 점)
   - z          : 그리퍼 끝을 매트 아무 곳에 대고 누름 (높이 0)
   - u          : 마지막 점 지우기
   - q / Esc    : 저장하고 끝 (토크는 그대로 둠 → 끄기 전에 팔을 받칠 것)
4. 맞추기:  python spikes/robot_calib.py fit logs/robot_calib/<파일>.json --holdout 2 --save
5. 확인:    python spikes/robot_calib.py check --arm follower_1 --cams 0,1
   그리퍼 끝 위치(보정값으로 계산)를 화면에 점으로 그림. 마커 중심에 대고 스페이스 → 오차 기록.

점 파일: logs/robot_calib/ (git 제외). 보정값: config/robot_calibration.yaml (git).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import robot_calib as rc  # noqa: E402

LOG_DIR = ROOT / "logs" / "robot_calib"
DEVICES_YAML = ROOT / "config" / "devices.yaml"
DEFAULT_IDS = "10-15,20-25"  # 검증 종이 마커 (spikes/calibration.py VERIFY_SHEETS)
CONFIRM_S = 3.0  # 토크 끄기 두 번 누르기 시간
READS = 5  # 한 점에서 관절을 몇 번 읽어 평균낼지
TORQUE_TEXT = {True: "켜짐", False: "꺼짐"}
# 두 카메라가 잰 마커 위치 차이가 이보다 크면 평균하지 않고 위 카메라 값만 쓴다.
# 측면 카메라 확인 점 오차가 11/30 평균 9.7mm 였음 → 10mm.
MAX_CAM_DIFF_MM = 10.0


# ---------------- 장치 없이 도는 부분 (테스트) ----------------
def parse_ids(text: str) -> list[int]:
    """ "10-15,20-25" → [10, ..., 15, 20, ..., 25]."""
    out: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = (int(v) for v in part.split("-"))
            out.extend(range(a, b + 1))
        else:
            out.append(int(part))
    return out


def mean_joints(reads: list[list[float] | None]) -> tuple[float, ...] | None:
    """여러 번 읽은 관절값(6개, 그리퍼 포함)의 평균 → 관절 5개. 못 읽은 것은 뺌."""
    ok = [r[:5] for r in reads if r is not None]
    if not ok:
        return None
    return tuple(round(float(v), 2) for v in np.mean(np.array(ok, float), axis=0))


def pick_holdout(points: list[rc.TouchPoint], n: int) -> list[rc.TouchPoint]:
    """xyz 점 가운데 n 개를 고르게 골라 확인용(holdout)으로 표시한 새 목록."""
    xyz = [i for i, p in enumerate(points) if p.kind == "xyz"]
    chosen = set()
    if n > 0 and xyz:
        step = len(xyz) / n
        chosen = {xyz[int(step * k + step / 2)] for k in range(min(n, len(xyz)))}
    return [
        rc.TouchPoint(p.q_deg, p.target_mm, p.kind, p.label, i in chosen)
        for i, p in enumerate(points)
    ]


@dataclass
class Session:
    """점 모으기 상태: 마커 위치 · 지금 마커 · 모은 점."""

    arm_id: str
    box_mm: float | None = None
    targets: dict[int, tuple[float, float]] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    done: set[int] = field(default_factory=set)
    skipped: set[int] = field(default_factory=set)
    points: list[rc.TouchPoint] = field(default_factory=list)

    def set_targets(self, table_xy: dict[int, tuple[float, float]], ids: list[int]) -> None:
        self.targets = {i: tuple(map(float, table_xy[i])) for i in ids if i in table_xy}
        self.order = [i for i in ids if i in self.targets]

    def current(self) -> int | None:
        for i in self.order:
            if i not in self.done and i not in self.skipped:
                return i
        return None

    def skip(self) -> int | None:
        c = self.current()
        if c is not None:
            self.skipped.add(c)
        return self.current()

    def record_marker(self, q: tuple[float, ...]) -> rc.TouchPoint | None:
        c = self.current()
        if c is None:
            return None
        x, y = self.targets[c]
        p = rc.TouchPoint(q, (x, y, 0.0), "xyz", f"m{c}")
        self.points.append(p)
        self.done.add(c)
        return p

    def record_height(self, q: tuple[float, ...], box: bool) -> rc.TouchPoint | None:
        if box and self.box_mm is None:
            return None
        z = float(self.box_mm) if box else 0.0
        n = sum(1 for p in self.points if p.kind == "z")
        p = rc.TouchPoint(q, (0.0, 0.0, z), "z", f"{'box' if box else 'mat'}{n}")
        self.points.append(p)
        return p

    def undo(self) -> rc.TouchPoint | None:
        if not self.points:
            return None
        p = self.points.pop()
        if p.label.startswith("m") and p.label[1:].isdigit():
            self.done.discard(int(p.label[1:]))
        return p

    def to_json(self, meta: dict | None = None) -> dict:
        return {
            "arm_id": self.arm_id,
            "box_mm": self.box_mm,
            "targets": {str(k): list(v) for k, v in self.targets.items()},
            "points": [p.to_dict() for p in self.points],
            **(meta or {}),
        }


def combine_cams(
    per_cam: dict[int, dict[int, tuple[float, float]]],
    main_cam: int,
    max_diff_mm: float = MAX_CAM_DIFF_MM,
) -> tuple[dict[int, tuple[float, float]], list[dict]]:
    """카메라마다 잰 마커 작업대 좌표 → 마커마다 하나.

    두 대 모두 봤고 차이가 max_diff_mm 이하 → 평균 ("mean")
    차이가 크면 → main_cam(위 카메라) 값 ("main_only"), 한 대만 봤으면 그 값 ("single").
    rows: 마커마다 어떻게 정했는지와 카메라 차이 (기록용).
    """
    ids = sorted({i for m in per_cam.values() for i in m})
    targets: dict[int, tuple[float, float]] = {}
    rows = []
    for i in ids:
        seen = {c: np.array(m[i], float) for c, m in per_cam.items() if i in m}
        diff = None
        if len(seen) >= 2:
            vals = list(seen.values())
            diff = float(max(np.linalg.norm(a - b) for a in vals for b in vals))
            if diff <= max_diff_mm:
                xy, use = np.mean(vals, axis=0), "mean"
            elif main_cam in seen:
                xy, use = seen[main_cam], "main_only"
            else:
                continue
        else:
            xy, use = next(iter(seen.values())), "single"
        targets[i] = (float(xy[0]), float(xy[1]))
        rows.append(
            {
                "id": i,
                "use": use,
                "diff_mm": None if diff is None else round(diff, 2),
                "cams": {str(c): [round(float(v), 2) for v in p] for c, p in seen.items()},
            }
        )
    return targets, rows


SHORT_JOINTS = ("pan", "lift", "elbow", "wrist", "roll")
SAME_JOINT_DEG = 0.5  # 직전 점과 모든 관절이 이만큼 안쪽이면 팔이 안 움직인 것으로 봄
SAME_MSG = (
    "저장 안 함: 관절값이 직전 점과 같음 → 팔이 움직였는지, 토크가 꺼졌는지, 다른 팔이 아닌지 확인"
)


def same_as_last(ses: Session, q) -> bool:
    """직전 점과 관절값이 (거의) 같은가 — 팔이 안 움직였는데 저장하는 것을 막는다."""
    if not ses.points:
        return False
    last = np.asarray(ses.points[-1].q_deg, float)
    return bool(np.all(np.abs(np.asarray(q, float) - last) < SAME_JOINT_DEG))


def why_not_saved(connected: bool, read_ok: bool, has_target: bool, no_box: bool = False) -> str:
    """점을 못 저장한 이유 (사람이 다음에 할 일)."""
    if not connected:
        return "저장 못 함: 팔이 연결 안 됨 → 먼저 [팔 연결] (t)"
    if not read_ok:
        return "저장 못 함: 관절을 못 읽음 → 팔 전원 · 케이블 확인 후 다시"
    if not has_target:
        return "저장 못 함: 지금 마커가 없음 → [마커 찍기] 를 먼저 (팔을 치운 채)"
    if no_box:
        return "저장 못 함: 상자 높이가 없음 → --box-mm 으로 다시 실행"
    return "저장 못 함"


def load_points(path: Path) -> tuple[str, list[rc.TouchPoint], dict]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return d["arm_id"], [rc.TouchPoint.from_dict(p) for p in d["points"]], d


def fit_report(calib: rc.ArmCalibration, points: list[rc.TouchPoint], fk=None) -> str:
    """사람이 읽는 결과 표."""
    lines = [
        f"팔 {calib.arm_id}: 받침 x {calib.x_mm:.1f} · y {calib.y_mm:.1f} · z {calib.z_mm:.1f} mm, "
        f"방향 {calib.forward_deg:.2f}°",
        "관절 영점 보정(°): "
        + ", ".join(
            f"{n} {v:+.2f}" for n, v in zip(rc.JOINT_NAMES, calib.offsets_deg, strict=True)
        ),
    ]
    for name, title in (("fit", "맞춘 점"), ("holdout", "확인 점")):
        s = calib.stats.get(name)
        if not s:
            continue
        t = f"{title} {s['points']}개: "
        if "xy_mean_mm" in s:
            t += f"평면 평균 {s['xy_mean_mm']:.1f} · 최대 {s['xy_max_mm']:.1f} mm, "
        t += f"높이 평균 {s['z_mean_mm']:.1f} · 최대 {s['z_max_mm']:.1f} mm"
        lines.append(t)
    lines.append("점마다 (mm):")
    for e in rc.point_errors(calib, points, fk):
        tag = " [확인]" if e["holdout"] else ""
        xy = f"평면 {e['xy']:5.1f} " if "xy" in e else " " * 11
        lines.append(f"  {e['label']:>6}{tag:6} {xy}높이 {e['z']:+6.1f}")
    return "\n".join(lines)


# ---------------- 장치 (사람이 실행) ----------------
def _read_yaml(path: Path) -> dict:
    import yaml

    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def connect_arm(arm_id: str):
    """config/devices.yaml 에서 id 가 arm_id 인 팔로워를 시리얼로 찾아 연결. (팔, 오류 글).

    LeRobot 은 연결할 때 팔로워 토크를 켠다 → 사람이 [팔 연결] 을 누를 때만 부른다."""
    from app.hw import robot as rb

    robots = _read_yaml(DEVICES_YAML).get("robots") or {}
    cfg = next((v for v in robots.values() if (v or {}).get("id") == arm_id), None)
    if cfg is None:
        return None, f"config/devices.yaml robots 에 id {arm_id} 가 없습니다"
    arm = rb.SO101Arm(port="", role="follower", arm_id=arm_id)
    port = rb.pick_port(rb.find_ports(), cfg.get("port"), cfg.get("serial"))
    if not port:
        return (
            None,
            f"팔 포트를 못 찾았습니다 (시리얼 {cfg.get('serial')}) — 한방이 잡고 있지 않은지",
        )
    arm.port = port
    status = arm.connect()
    if not arm.ok:
        return None, f"팔 연결: {status} {arm.error}"
    return arm, ""


class Torque:
    """[t] 버튼 하나: 처음 = 팔 연결(토크 켜짐), 켜져 있으면 3초 안에 두 번 → 끄기,
    꺼져 있으면 한 번 → 그 자리에서 켜기. 팔은 사람이 누를 때만 연결한다."""

    def __init__(self, arm_id: str, connect=connect_arm):
        self.arm_id, self.connect, self.arm, self.until = arm_id, connect, None, 0.0

    @property
    def torque_on(self):
        return None if self.arm is None else self.arm.torque_on

    def label(self) -> str:
        if self.arm is None:
            return "팔 연결 [t]"
        return "토크 켜기 [t]" if self.arm.torque_on is False else "토크 끄기 [t]×2"

    def joints(self):
        return None if self.arm is None else self.arm.read_joints()

    def press(self) -> str:
        now = time.time()
        if self.arm is None:
            arm, err = self.connect(self.arm_id)
            if arm is None:
                return err
            self.arm = arm
            return "팔 연결됨 (토크 켜짐). 손으로 옮기려면 팔을 받치고 [토크 끄기] 두 번"
        if self.arm.torque_on is False:
            self.arm.stop()  # 목표 = 지금 자리 → 켜도 튀지 않음
            ok = self.arm.torque(True)
            self.arm.release_stop()
            return "토크 켜짐 (그 자리 유지)" if ok else self.arm.error
        if now < self.until:
            self.until = 0.0
            return "토크 꺼짐 — 손으로 움직이세요" if self.arm.torque(False) else self.arm.error
        self.until = now + CONFIRM_S
        return f"팔이 떨어집니다! 손으로 받치고 {CONFIRM_S:.0f}초 안에 한 번 더"

    def close(self) -> None:
        if self.arm is not None:
            self.arm.close()  # 토크는 그대로


def read_q(arm) -> tuple[float, ...] | None:
    reads = []
    for _ in range(READS):
        reads.append(arm.read_joints())
        time.sleep(0.02)
    return mean_joints(reads)


def _calib_tools():
    from spikes import calibration as cal

    return cal


CAM_FILE_KEY = {0: "front", 1: "side"}  # HP60C 번호 → 보정 파일 이름


def camera_h(cam: int, team: Path | None = None, local: Path | None = None):
    """카메라 보정 (H 3x3, 출처 글). 한방과 같게 이 PC 값(logs/hanbang/)이 있으면 그것, 없으면 팀 값(config/)."""
    from app.vision import table_calib as tc

    kw = {k: v for k, v in (("team", team), ("local", local)) if v is not None}
    c = tc.load(**kw)["cameras"].get(CAM_FILE_KEY[cam])
    if not c or "H" not in c:
        raise SystemExit(
            f"카메라 {cam} 보정값이 없습니다 (spikes/calibration.py calibrate --cam {cam})"
        )
    return np.array(c["H"], float), f"{c.get('source', '?')} {c.get('date', '')}".strip()


def _snapshot_markers(cal, src, cam: int, ids: list[int]) -> dict[int, tuple[float, float]]:
    det, _ = cal.average_detections(src, cal.DEFAULT_MARKERS["dictionary"], 10)
    h, _src = camera_h(cam)
    out = {}
    for i, c in det.items():
        if i in ids:
            x, y = cal.apply_h(h, [cal.marker_center(c)])[0]
            out[i] = (float(x), float(y))
    return out


def _snapshot_all(cal, srcs: dict, ids: list[int], max_diff_mm: float):
    per_cam = {cam: _snapshot_markers(cal, s, cam, ids) for cam, s in srcs.items()}
    targets, rows = combine_cams(per_cam, next(iter(srcs)), max_diff_mm)
    return targets, rows, per_cam


def cams_text(rows: list[dict]) -> str:
    diffs = [r["diff_mm"] for r in rows if r["diff_mm"] is not None]
    t = f"마커 {len(rows)}개"
    if diffs:
        t += f", 카메라 차이 평균 {np.mean(diffs):.1f} · 최대 {np.max(diffs):.1f} mm"
    bad = [r["id"] for r in rows if r["use"] == "main_only"]
    return t + (f", 차이 커서 위 카메라만: {bad}" if bad else "")


# ---------------- 화면 (위 · 측면 나란히 + 상태 글 + 버튼) ----------------
TILE_W, TILE_H = 560, 420  # 카메라 한 칸
TEXT_H, BTN_H = 96, 56  # 상태 글 줄 · 버튼 줄 높이
CAM_NAMES = {0: "위 (0번)", 1: "측면 (1번)"}
FONT_PATH = Path(r"C:\Windows\Fonts\malgun.ttf")


def button_rects(n: int, width: int, y0: int, h: int = BTN_H, gap: int = 8):
    """버튼 n 개를 한 줄에 같은 폭으로: [(x0, y0, x1, y1), ...]."""
    w = (width - gap * (n + 1)) / n
    return [
        (int(gap + k * (w + gap)), y0 + gap, int(gap + k * (w + gap) + w), y0 + h - gap)
        for k in range(n)
    ]


def hit_button(rects, x: int, y: int) -> int | None:
    for k, (x0, y0, x1, y1) in enumerate(rects):
        if x0 <= x <= x1 and y0 <= y <= y1:
            return k
    return None


class CalibWindow:
    """위 · 측면 카메라를 나란히 보여 주고, 마커 · 그리퍼 끝을 그리고, 버튼 · 키를 받는다."""

    def __init__(self, title: str, srcs: dict, hs: dict):
        import cv2

        self.cv2, self.title, self.srcs, self.hs = cv2, title, srcs, hs
        self.cams = list(srcs)
        self.width = TILE_W * len(self.cams)
        self.btn_y0 = TILE_H + TEXT_H
        self.last = {c: None for c in self.cams}
        # 카메라 위치 (x, y, z) mm. 있으면 (x, y, z) 표시 · 그리퍼 끝을 실제 높이에 그린다 (#154)
        self.cam_cs: dict = {}
        self.click: str | None = None
        self.rects: list = []
        self.keys: list[str] = []
        from PIL import ImageFont

        self.font = ImageFont.truetype(str(FONT_PATH), 17) if FONT_PATH.exists() else None
        self.font_b = ImageFont.truetype(str(FONT_PATH), 18) if FONT_PATH.exists() else None
        # 칸이 좁을 때(카메라 하나 · 버튼 많음) 글이 겹치지 않게 줄여 쓰는 크기들
        self.fonts = (
            [ImageFont.truetype(str(FONT_PATH), s) for s in (17, 15, 13, 12, 11)]
            if FONT_PATH.exists()
            else []
        )
        cv2.namedWindow(title)
        cv2.setMouseCallback(title, self._on_mouse)

    def _on_mouse(self, event, x, y, flags, param):
        if event == self.cv2.EVENT_LBUTTONUP:
            k = hit_button(self.rects, x, y)
            if k is not None:
                self.click = self.keys[k]

    def _tile(self, cam: int, marks: dict, done: set, highlight, tip):
        cv2 = self.cv2
        rgb = self.srcs[cam].read()
        if rgb is not None:
            self.last[cam] = rgb
        rgb = self.last[cam]
        if rgb is None:
            return np.zeros((TILE_H, TILE_W, 3), np.uint8)
        img = rgb[:, :, ::-1].copy()
        inv = np.linalg.inv(self.hs[cam])
        cc = self.cam_cs.get(cam)
        for i, m in marks.items():
            x, y = m[0], m[1]
            if cc is not None and len(m) > 2 and m[2] > 0:  # 높이 있는 점: 바닥 점과 선으로 잇기
                u0, v0 = _cal_apply(inv, x, y)
                x, y = floor_point(cc, m[0], m[1], m[2])
                u, v = _cal_apply(inv, x, y)
                # 바닥 점 = 누른 매트 위치 (하늘색 X) — 팔은 이 점 바로 위 높이 m[2] 로 간다
                cv2.line(img, (u0, v0), (u, v), (0, 0, 0), 3)
                cv2.line(img, (u0, v0), (u, v), (255, 255, 0), 1)
                cv2.drawMarker(img, (u0, v0), (0, 0, 0), cv2.MARKER_TILTED_CROSS, 14, 4)
                cv2.drawMarker(img, (u0, v0), (255, 255, 0), cv2.MARKER_TILTED_CROSS, 14, 2)
            u, v = _cal_apply(inv, x, y)
            if i == highlight:
                cv2.circle(img, (u, v), 14, (0, 0, 255), 3)
                cv2.circle(img, (u, v), 3, (0, 0, 255), -1)
            else:
                col = (150, 150, 150) if i in done else (0, 200, 0)
                cv2.circle(img, (u, v), 6, col, 2)
            cv2.putText(img, str(i), (u + 9, v - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3)
            cv2.putText(
                img, str(i), (u + 9, v - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1
            )
        if tip is not None:
            tx, ty = tip[0], tip[1]
            if cc is not None and len(tip) > 2 and tip[2] > 0:
                tx, ty = floor_point(cc, tip[0], tip[1], tip[2])
            u, v = _cal_apply(inv, tx, ty)
            cv2.drawMarker(img, (u, v), (255, 0, 255), cv2.MARKER_CROSS, 22, 2)
        return cv2.resize(img, (TILE_W, TILE_H))

    def _fit(self, d, text: str, room: float):
        """room(px) 안에 들어가는 가장 큰 글꼴 (안 되면 가장 작은 것)."""
        for f in self.fonts:
            if d.textlength(text, font=f) <= room:
                return f
        return self.fonts[-1] if self.fonts else self.font

    def show(self, lines, buttons, marks=None, done=None, highlight=None, tip=None) -> str | None:
        """한 장 그리고 눌린 키를 돌려준다 (버튼 클릭도 같은 키로). buttons = [(키, 글, 강조)]."""
        from PIL import Image, ImageDraw

        cv2 = self.cv2
        marks, done = marks or {}, done or set()
        tiles = [self._tile(c, marks, done, highlight, tip) for c in self.cams]
        canvas = np.full((TILE_H + TEXT_H + BTN_H, self.width, 3), 32, np.uint8)
        canvas[:TILE_H] = np.hstack(tiles)
        self.keys = [b[0] for b in buttons]
        self.rects = button_rects(len(buttons), self.width, self.btn_y0)
        for (x0, y0, x1, y1), (_, _, on) in zip(self.rects, buttons, strict=True):
            cv2.rectangle(canvas, (x0, y0), (x1, y1), (60, 120, 200) if on else (80, 80, 80), -1)
        pil = Image.fromarray(canvas[:, :, ::-1])
        d = ImageDraw.Draw(pil)
        for k, c in enumerate(self.cams):
            d.text(
                (k * TILE_W + 8, 6),
                CAM_NAMES.get(c, f"{c}번"),
                font=self.font_b,
                fill=(255, 255, 0),
            )
        for k, t in enumerate(lines[:4]):
            f = self._fit(d, t, self.width - 20)
            d.text((10, TILE_H + 6 + 22 * k), t, font=f, fill=(235, 235, 235))
        for (x0, y0, x1, y1), (_, label, _) in zip(self.rects, buttons, strict=True):
            room = x1 - x0 - 6
            f = self._fit(d, label, room)
            rows = [label]
            if self.fonts and d.textlength(label, font=f) > room and " " in label:
                cut = label.find(" [")  # 이름 / [키] 두 줄로, 키가 없으면 가운데쯤 띄어쓰기
                if cut <= 0:
                    cut = label.rfind(" ", 0, len(label) // 2 + 3)
                    cut = cut if cut > 0 else label.find(" ")
                rows = [label[:cut], label[cut + 1 :]]
                f = self._fit(d, max(rows, key=lambda r: d.textlength(r, font=self.fonts[0])), room)
            lh = (f.size + 2) if f is not None else 12
            top = (y0 + y1) / 2 - lh * len(rows) / 2
            for i, r in enumerate(rows):
                tw = d.textlength(r, font=f) if f else 6 * len(r)
                d.text(((x0 + x1 - tw) / 2, top + i * lh), r, font=f, fill=(255, 255, 255))
        cv2.imshow(self.title, np.asarray(pil)[:, :, ::-1])
        k = cv2.waitKey(30) & 0xFF
        if self.click is not None:
            key, self.click = self.click, None
            return key
        if k == 27:
            return "q"
        if k == 255:
            return None
        return chr(k)

    def closed(self) -> bool:
        try:
            return self.cv2.getWindowProperty(self.title, self.cv2.WND_PROP_VISIBLE) < 1
        except Exception:
            return True

    def close(self) -> None:
        self.cv2.destroyAllWindows()
        for s in self.srcs.values():
            s.close()


def floor_point(cam_c, x: float, y: float, z: float) -> tuple[float, float]:
    """높이 z 인 점 (x, y, z) 이 그 카메라 화면에서 겹쳐 보이는 바닥 점. 바닥 H 로 그리면 제자리에 찍힌다.
    (arm_follow.at_height 의 반대. 카메라보다 높은 점은 그대로)"""
    c = np.asarray(cam_c, float)
    if z >= c[2] - 1:
        return float(x), float(y)
    s = c[2] / (c[2] - z)
    fx, fy = c[:2] + (np.array([x, y], float) - c[:2]) * s
    return float(fx), float(fy)


def slot_marks(arm: str, path: Path | None = None) -> dict[str, tuple[float, float]]:
    """config/slots_soma.yaml 에서 그 팔이 닿는 칸 (수납 · 전달) 중심. {칸 ID: (x, y)}"""
    import yaml

    p = path or ROOT / "config" / "slots_soma.yaml"
    cfg = yaml.safe_load(p.read_text(encoding="utf-8"))
    out = {}
    for group in ("storage", "handover"):
        for sid, s in (cfg.get(group) or {}).items():
            if s.get("arm") == arm:
                out[str(sid)] = (float(s["center_mm"][0]), float(s["center_mm"][1]))
    return out


def _cal_apply(inv, x, y) -> tuple[int, int]:
    p = inv @ np.array([x, y, 1.0])
    return int(p[0] / p[2]), int(p[1] / p[2])


def _tip(calib, q, fk=None):
    if calib is None or q is None:
        return None
    try:
        return calib.tcp_table(q, fk)
    except RuntimeError:  # 순운동학 없음 (#126 병합 전)
        return None


def cmd_collect(args) -> None:
    cal = _calib_tools()
    ids = parse_ids(args.ids)
    cams = parse_ids(args.cams)
    hs, h_src = {}, {}
    for c in cams:
        hs[c], h_src[c] = camera_h(c)
    print("카메라 보정:", ", ".join(f"{c}번 = {t}" for c, t in h_src.items()))
    win = CalibWindow(f"robot_calib collect {args.arm}", {c: cal.Source(c, None) for c in cams}, hs)
    cam_rows: list[dict] = []
    tq = Torque(args.arm)  # 팔은 [팔 연결] 을 누를 때 연결
    ses = Session(args.arm, args.box_mm)
    prev = rc.load(args.arm)  # 있으면 그리퍼 끝 위치를 화면에 그림 (보라 +)
    msg = "① 팔을 치운 채 [마커 찍기] → [팔 연결]"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out_path = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}.json"
    try:
        while not win.closed():
            q = mean_joints([tq.joints()])
            cur = ses.current()
            n_xyz = sum(p.kind == "xyz" for p in ses.points)
            n_box = sum(p.label.startswith("box") for p in ses.points)
            n_mat = len(ses.points) - n_xyz - n_box
            torque_off = tq.torque_on is False
            lines = [
                f"{args.arm} · 토크 {TORQUE_TEXT.get(tq.torque_on, '?')} · 모은 점: 마커 {n_xyz} · "
                f"상자 {n_box} · 매트 {n_mat}   (카메라 보정: {h_src[cams[0]]})",
                "지금 마커: "
                + (
                    f"{cur}번 ({ses.targets[cur][0]:.0f}, {ses.targets[cur][1]:.0f}) mm"
                    " — 빨간 원 중심에 그리퍼 끝을 대고 [점 저장]"
                    if cur is not None
                    else (
                        "없음 (다 찍었거나 마커를 아직 안 찍음)"
                        if ses.order
                        else "마커를 먼저 찍으세요"
                    )
                ),
                msg,
                "관절 (도): "
                + (
                    "  ".join(f"{n} {v:+.1f}" for n, v in zip(SHORT_JOINTS, q, strict=True))
                    if q
                    else "팔 연결 전"
                )
                + "   ← 팔을 움직이면 숫자가 바뀌어야 함",
            ]
            buttons = [
                ("m", "마커 찍기 [m]", not ses.order),
                ("t", tq.label(), tq.arm is None),
                (" ", "점 저장 [Space]", cur is not None and torque_off),
                ("n", "건너뛰기 [n]", False),
                ("b", f"상자 윗면 [b]{'' if args.box_mm else ' (높이 없음)'}", False),
                ("z", "매트 [z]", False),
                ("u", "지우기 [u]", False),
                ("q", "저장하고 끝 [q]", False),
            ]
            done = {
                int(p.label[1:]) for p in ses.points if p.label[1:].isdigit() and p.label[0] == "m"
            }
            k = win.show(lines, buttons, ses.targets, done, cur, _tip(prev, q))
            if k == "q":
                break
            if k == "m":
                found, cam_rows, _ = _snapshot_all(cal, win.srcs, ids, args.max_diff_mm)
                ses.set_targets(found, ids)
                msg = cams_text(cam_rows)
            elif k == "t":
                msg = tq.press()
            elif k == " ":
                qq = read_q(tq.arm) if tq.arm else None
                same = qq is not None and same_as_last(ses, qq)
                p = ses.record_marker(qq) if qq and not same else None
                msg = (
                    f"저장 {p.label} {qq}"
                    if p
                    else (
                        SAME_MSG
                        if same
                        else why_not_saved(
                            tq.arm is not None, qq is not None, ses.current() is not None
                        )
                    )
                )
            elif k in ("b", "z"):
                qq = read_q(tq.arm) if tq.arm else None
                same = qq is not None and same_as_last(ses, qq)
                p = ses.record_height(qq, box=k == "b") if qq and not same else None
                msg = (
                    f"저장 {p.label} 높이 {p.target_mm[2]:.0f}"
                    if p
                    else (
                        SAME_MSG
                        if same
                        else why_not_saved(
                            tq.arm is not None, qq is not None, True, k == "b" and not args.box_mm
                        )
                    )
                )
            elif k == "n":
                msg = f"건너뜀 → 다음 {ses.skip()}"
            elif k == "u":
                p = ses.undo()
                msg = f"지움 {p.label}" if p else "지울 점 없음"
            if ses.points:
                meta = {
                    "cams": cams,
                    "camera_calib": {str(c): t for c, t in h_src.items()},
                    "cam_markers": cam_rows,
                    "date": f"{datetime.now():%Y-%m-%d %H:%M}",
                }
                out_path.write_text(
                    json.dumps(ses.to_json(meta), ensure_ascii=False, indent=1), encoding="utf-8"
                )
    finally:
        win.close()
        tq.close()  # 토크는 그대로
    print(f"점 {len(ses.points)}개 저장: {out_path}" if ses.points else "저장한 점 없음")


def load_fk(path: str):
    """파일에서 fk 를 불러온다 (#126 병합 전 임시). fk(q, off) 모양으로 돌려준다."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("ik_ext", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ik_ext"] = mod  # dataclass 가 모듈을 찾을 수 있게
    spec.loader.exec_module(mod)
    return lambda q, off: mod.fk(q, offsets_deg=off)


def cmd_fit(args) -> None:
    arm_id, points, meta = load_points(Path(args.points))
    points = pick_holdout(points, args.holdout)
    joints = () if args.no_offsets else rc.DEFAULT_FIT_JOINTS
    fk = load_fk(args.ik_py) if args.ik_py else None
    calib = rc.fit(arm_id, points, fk=fk, fit_joints=joints)
    calib.stats["points_file"] = Path(args.points).name
    calib.stats["date"] = meta.get("date", "")
    print(fit_report(calib, points, fk))
    if args.save:
        rc.save(calib)
        print(f"저장: {rc.CONFIG_PATH.relative_to(ROOT)} ({arm_id})")


def cmd_check(args) -> None:
    """보정값으로 계산한 그리퍼 끝을 화면에 그림. 마커 중심에 대고 스페이스 → 오차 기록."""
    cal = _calib_tools()
    calib = rc.load(args.arm)
    if calib is None:
        sys.exit(f"{args.arm} 보정값이 없습니다 (fit --save 먼저)")
    fk = load_fk(args.ik_py) if args.ik_py else None
    _tip(calib, (0, 0, 0, 0, 0), fk) if fk else rc.default_fk()  # 순운동학이 없으면 여기서 알림
    ids = parse_ids(args.ids)
    cams = parse_ids(args.cams)
    hs = {c: camera_h(c)[0] for c in cams}
    win = CalibWindow(f"robot_calib check {args.arm}", {c: cal.Source(c, None) for c in cams}, hs)
    tq = Torque(args.arm)  # 팔은 [팔 연결] 을 누를 때 연결
    marks: dict = slot_marks(args.arm) if args.slots else {}
    if args.slots and not marks:
        sys.exit(f"config/slots_soma.yaml 에 {args.arm} 칸이 없습니다")
    what = "칸" if args.slots else "마커"
    rows: list[dict] = []
    msg = (
        f"칸 {len(marks)}개 ({', '.join(marks)}) → 그리퍼 끝을 칸 중심에 대고 [오차 기록]"
        if args.slots
        else "① 팔을 치운 채 [마커 찍기] → 그리퍼 끝을 마커 중심에 대고 [오차 기록]"
    )
    try:
        while not win.closed():
            q = mean_joints([tq.joints()])
            tip = _tip(calib, q, fk)
            near = None
            if tip is not None and marks:
                near = min(marks, key=lambda i: np.hypot(*(np.array(marks[i]) - tip[:2])))
            lines = [
                f"{args.arm} 그리퍼 끝: "
                + (f"({tip[0]:.0f}, {tip[1]:.0f}, {tip[2]:.0f}) mm" if tip is not None else "?")
                + f" · 토크 {TORQUE_TEXT.get(tq.torque_on, '?')}",
                f"가까운 {what} {near} · 기록 {len(rows)}개",
                msg,
                f"빨간 원 = 가장 가까운 {what} · 보라 + = 보정값으로 계산한 그리퍼 끝",
            ]
            buttons = [
                ("m", "마커 찍기 [m]", not marks and not args.slots),
                ("t", tq.label(), tq.arm is None),
                (" ", "오차 기록 [Space]", near is not None),
                ("q", "끝 [q]", False),
            ]
            k = win.show(lines, buttons, marks, set(r["id"] for r in rows), near, tip)
            if k == "q":
                break
            if k == "m" and not args.slots:
                marks, cam_rows, _ = _snapshot_all(cal, win.srcs, ids, args.max_diff_mm)
                msg = cams_text(cam_rows)
            elif k == "t":
                msg = tq.press()
            elif k == " " and near is not None:
                qq = read_q(tq.arm) if tq.arm else None
                t = calib.tcp_table(qq, fk)
                d = t - np.array([*marks[near], 0.0])
                rows = [r for r in rows if r["id"] != near]  # 같은 곳 다시 대면 새 값
                rows.append(
                    {
                        "id": near,
                        "kind": what,
                        "target": list(marks[near]),
                        "tip": [float(v) for v in t],
                        "xy": float(np.hypot(d[0], d[1])),
                        "z": float(d[2]),
                    }
                )
                msg = f"{what} {near}: 평면 {rows[-1]['xy']:.1f} mm, 높이 {d[2]:+.1f} mm"
    finally:
        win.close()
        tq.close()
    if rows:
        xy = [r["xy"] for r in rows]
        print(f"확인 {len(rows)}점: 평면 평균 {np.mean(xy):.1f} · 최대 {np.max(xy):.1f} mm")
        for r in rows:
            print(f"  {what} {r['id']}: 평면 {r['xy']:.1f}, 높이 {r['z']:+.1f}")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        tag = "_slots" if args.slots else ""
        p = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}_check{tag}.json"
        p.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(f"저장: {p}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="카메라-로봇팔 좌표 보정 (#9)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="그리퍼 끝을 마커 · 상자에 대고 관절 각도 모으기")
    c.add_argument("--arm", default="follower_1")
    c.add_argument("--box-mm", type=float, default=None, help="상자 높이 (자로 잰 값)")
    f = sub.add_parser("fit", help="모은 점으로 보정값 맞추기")
    f.add_argument("points")
    f.add_argument("--holdout", type=int, default=2, help="확인용으로 남길 마커 점 수")
    f.add_argument("--no-offsets", action="store_true", help="관절 영점은 맞추지 않음")
    f.add_argument(
        "--ik-py",
        help="순운동학 파일 (PR #126 병합 전: git show pr126:app/skills/ik.py 로 꺼낸 것)",
    )
    f.add_argument("--save", action="store_true", help="config/robot_calibration.yaml 에 저장")
    k = sub.add_parser("check", help="보정 확인: 끝을 마커에 대고 오차 재기")
    k.add_argument("--ik-py", help="순운동학 파일 (PR #126 병합 전)")
    k.add_argument("--arm", default="follower_1")
    k.add_argument(
        "--slots", action="store_true", help="마커 대신 칸 중심 (config/slots_soma.yaml, 그 팔 칸)"
    )
    for s in (c, k):
        s.add_argument(
            "--cams", default="0,1", help="HP60C 번호, 첫 번째가 화면 (0 = 위, 1 = 측면)"
        )
        s.add_argument("--max-diff-mm", type=float, default=MAX_CAM_DIFF_MM)
        s.add_argument("--ids", default=DEFAULT_IDS)
    args = ap.parse_args(argv)
    {"collect": cmd_collect, "fit": cmd_fit, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    main()
