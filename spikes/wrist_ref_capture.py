"""손목 맞추기 기준 사진 · J 촬영 (#183).

⚠ 실제 팔이 움직인다. 사람이 실행한다. AI 는 실행하지 않는다 (AGENTS.md 4번).
- 먼저 --plan-only 로 본다 (팔 · 카메라를 열지 않고 놓을 자리와 자세만 계산).
- 팔은 집기를 확인한 범위 안에서만, 조각 꼭대기 + 10mm 위로만 다닌다. 길이 벗어나면 안 움직인다.
- 속도 기본 10% (최대 20%). Enter 를 눌러야 움직인다. Ctrl+C 는 그 자리에 멈춘다 (토크 유지).
- 움직이기 전에 손목 사진에 손이 보이면 멈춘다. 모터 부하 · 온도가 위험해도 멈춘다.
- 사람은 E-stop 을 손 닿는 곳에 두고 지켜본다.

명령
  j    기준 사진 + J · 돌림 비율을 잰다 (팔 · 층 높이마다 한 번). 조각 하나를 놓고 팔이 14곳을 본다.
  ref  기준 사진만 찍는다 (조각마다). J 는 같은 팔 · 층 높이의 것을 쓰고, 몇 곳에서 맞는지 본다.
  yaw  확인 숫자를 사람이 보고, 그 팔 · 층 높이에서 돌림까지 고칠지 정해 적는다 (팔 안 움직임).

조각은 grasp.SHAPES 기본 자세 (뒤집지 않음), 방향 0° 로 화면에 나온 칸 가운데 자리에 놓는다.
다른 눕는 자세는 --posture <번호> (번호 표: docs/guide/camgrasp-1209.md 4장). 방향은 화면의 칸
가운데 자리를 따른다. 파일은 자세마다 따로 남는다. 3층 자세는 손목 보는 높이를 못 푼다.
결과는 config/calibration/wrist_ref/ (정답 세트), 사진 · 관절 · 숫자는 logs/wrist_ref/ 에 남는다.
합격 선은 없다. 숫자를 보고 쓸지는 팀이 정한다.

실행 (PowerShell, 레포 폴더에서, 한방은 먼저 끈다):
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_capture.py j --arm follower_1 --piece soma_l --plan-only
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_capture.py j --arm follower_1 --piece soma_l
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_capture.py ref --arm follower_1 --piece soma_v
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_capture.py ref --arm follower_1 --piece soma_l --posture 1
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_capture.py yaw --arm follower_1 --layer 1 --on
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from app.vision import soma_pose as sp  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402

LOG_DIR = ROOT / "logs" / "wrist_ref"
SLOT = {"follower_1": "left", "follower_2": "right"}  # config/devices.yaml cameras 자리
VIEW_YAW = (
    90.0  # 12/07 에 맞은 방향. 같은 팔 · 층 높이의 세트는 모두 같은 방향이어야 J 를 같이 쓴다
)
# 조각 칸 무게중심 기본 자리 (팔 → {층 수: 자리}).
# 팔 1 한 층은 12/07 L 을 놓은 자리. 팔 1 두 층 (보는 높이 70mm) 은 y 330~360 에서만 IK 가 풀려
# 로봇 쪽에 둔다 (12/08 계산). 팔 2 는 확인 범위 가운데. 한 층 L 말고는 실물 확인이 필요하다.
CENTER = {
    "follower_1": {1: (131.25, 283.75), 2: (133.75, 336.25)},
    "follower_2": {1: (425.0, 320.0), 2: (425.0, 320.0)},
}
OFFSETS = ((6, 6), (-6, 6), (-6, -6), (6, -6), (8, 0), (-8, 0), (0, 8), (0, -8))  # J 맞추기 (mm)
CHECKS = ((5, 0), (0, 5), (-5, 0), (0, -5))  # 맞는지 보기 (맞추기에 안 씀)
YAW_FIT = (8.0, -8.0)  # 돌림 비율 맞추기 (°)
YAW_CHECK = (5.0,)
# --hand-max 상한: 손이 들어오면 화면의 10% 를 넘게 차지한다 (12/15 V: 가장자리 · 패드만 0.034)
HAND_MAX_LIMIT = 0.05
HIGH_MM = 30.0  # 보는 자리로 갈 때 먼저 서는 높이 = 보는 높이 + 이만큼
CLEAR_MM = 10.0  # 팔이 지나는 가장 낮은 높이 = 조각 꼭대기 + 이만큼
SETTLE_S = 0.8
AFTER_S = 0.3  # 멈춘 시각 뒤에 찍힌 사진만 쓰려고 더 기다림


class Stop(Exception):
    """여기서 끝낸다. 더 움직이지 않는다."""


@dataclass(frozen=True)
class Job:
    arm_id: str
    piece: str
    corner: tuple[float, float]
    view_yaw: float
    cells: tuple
    foot: np.ndarray
    center: np.ndarray
    view_xy: np.ndarray
    view_z: float
    posture: int

    @property
    def layers(self) -> int:
        return int(round((self.view_z - wr.VIEW_ABOVE_MM) / wr.CUBE))

    @property
    def floor(self) -> float:
        return self.layers * wr.CUBE + CLEAR_MM


def posture_cells(piece: str, posture: int | None) -> tuple[int, tuple]:
    """자세 번호 → (번호, 칸들). 안 주거나 기본 자세 번호면 grasp.SHAPES 그대로."""
    base = wr.canonical_index(piece)
    if posture is None or posture == base:
        return base, tuple(grasp.SHAPES[piece])
    all_ = sp.resting_postures(grasp.SHAPES[piece])
    if not 0 <= posture < len(all_):
        raise ValueError(f"{piece} 의 자세 번호는 0~{len(all_) - 1} 입니다")
    return int(posture), tuple(all_[posture].cells)


def job_for(
    arm_id: str, piece: str, corner=None, view_yaw: float = VIEW_YAW, posture: int | None = None
) -> Job:
    posture, cells = posture_cells(piece, posture)
    if corner is None:  # 기본 자리에 가장 가까운 5mm 눈금 모서리
        zero = wr.piece_center_from_corner(piece, (0.0, 0.0), cells=cells)
        layers = int(round((wr.view_height(cells) - wr.VIEW_ABOVE_MM) / wr.CUBE))
        if layers not in CENTER[arm_id]:
            raise ValueError(f"{piece} 자세 {posture} 는 {layers}층이라 손목 보는 자리가 없습니다")
        want = CENTER[arm_id][layers]
        corner = tuple(float(5 * round((c - z) / 5)) for c, z in zip(want, zero, strict=True))
    _, foot, center = wr.ref_footprint(piece, corner, cells=cells)
    return Job(
        arm_id,
        piece,
        (float(corner[0]), float(corner[1])),
        float(view_yaw),
        cells,
        foot,
        center,
        wr.view_tip(center, view_yaw),
        wr.view_height(cells),
        posture,
    )


def solve_poses(job: Job, kin, area, shifts=(), turns=()) -> dict:
    """보는 자리와 옮긴 자리들의 관절 5개. 범위 밖 · 못 풂 · 손목 뒤집힘이면 ValueError."""

    def solve(name, dx, dy, z, dyaw, seed):
        x, y = float(job.view_xy[0] + dx), float(job.view_xy[1] + dy)
        if area is None or not motion.inside(area, x, y):
            raise ValueError(f"{name}: ({x:.1f}, {y:.1f}) 가 확인한 범위 {area} 밖")
        q = kin.solve(x, y, z, wr.wrap180(job.view_yaw + dyaw), seed, False)
        if q is None:
            raise ValueError(f"{name}: ({x:.1f}, {y:.1f}, 높이 {z:.0f}) IK 못 풂")
        q = tuple(float(v) for v in q[:5])
        if seed is not None and abs(q[4] - seed[4] - dyaw) > 45 and abs(q[4] - seed[4] + dyaw) > 45:
            raise ValueError(f"{name}: 손목이 반대쪽으로 돕니다")
        return q

    base = solve("보는 자리", 0, 0, job.view_z, 0.0, None)
    out = {"base": base}
    try:
        out["high"] = solve("위 자리", 0, 0, job.view_z + HIGH_MM, 0.0, list(base))
    except ValueError:
        out["high"] = None  # 더 높이는 못 닿는 자리 → 바로 보는 자리로 (길 검사는 그대로)
    for dx, dy in shifts:
        out[("shift", dx, dy)] = solve(f"옮김 ({dx}, {dy})", dx, dy, job.view_z, 0.0, list(base))
    for a in turns:
        out[("turn", a)] = solve(f"돌림 {a:+.0f}°", 0, 0, job.view_z, a, list(base))
    return out


def grip_angle(kin, q) -> float:
    gx = kin.axes(q[:5])[0]
    return math.degrees(math.atan2(float(gx[1]), float(gx[0])))


def touches_border(mask: np.ndarray, margin: int = 3) -> bool:
    return bool(
        mask[:margin].any()
        or mask[-margin:].any()
        or mask[:, :margin].any()
        or mask[:, -margin:].any()
    )


class Capture:
    """팔을 보는 자리들로 옮기며 손목 사진을 모은다. 하드웨어는 받은 것만 쓴다 (시험은 가짜).

    cams.snapshot(cam_name) → (rgb, 찍힌 시각). segment(rgb) → 조각 마스크 또는 None.
    hand_frac(rgb, mask) → 살색 비율. confirm(글) → Enter 면 True.
    """

    def __init__(
        self,
        arm,
        job: Job,
        kin,
        setup,
        cams,
        cam_name: str,
        segment: Callable,
        hand_frac: Callable,
        confirm: Callable[[str], bool],
        say: Callable[[str], None] = print,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        danger: Callable[[], str] | None = None,
        speed: float = motion.SPEED_PCT,
        folder: Path | None = None,
        hand_max: float = wr.HAND_MAX,
    ):
        if not 1 <= speed <= motion.SPEED_MAX:
            raise Stop(f"속도는 1~{motion.SPEED_MAX:.0f}%")
        if not wr.HAND_MAX <= hand_max <= HAND_MAX_LIMIT:
            raise Stop(f"--hand-max 는 {wr.HAND_MAX} ~ {HAND_MAX_LIMIT}")
        self.arm, self.job, self.kin, self.setup = arm, job, kin, setup
        self.cams, self.cam_name = cams, cam_name
        self.segment, self.hand_frac = segment, hand_frac
        self.confirm, self.say, self.clock, self.sleep = confirm, say, clock, sleep
        self.danger = danger if danger is not None else motion.danger_check(arm)
        self.speed, self.folder = float(speed), folder
        self.hand_max = float(hand_max)
        self.records: list[dict] = []

    # ---------- 팔 ----------
    def read(self) -> list[float]:
        q = self.arm.read_joints()
        if q is None:
            raise Stop("관절을 못 읽었습니다")
        return [float(v) for v in q]

    def path_problem(self, q_from, q_to) -> str:
        for p in motion.path_tips(self.kin.tip, q_from, q_to):
            if not motion.inside(self.setup.area, p[0], p[1], motion.AREA_MARGIN_MM):
                return f"길이 확인한 범위 밖 ({p[0]:.0f}, {p[1]:.0f})"
            if p[2] < self.job.floor:
                return f"길이 너무 낮음 (높이 {p[2]:.0f} < {self.job.floor:.0f}mm)"
        return ""

    def move(self, name: str, q5) -> None:
        if bad := self.path_problem(self.read(), q5):
            raise Stop(f"{name}: {bad} — 움직이지 않았습니다")
        rgb, _ = self.cams.snapshot(self.cam_name)
        if rgb is None:
            raise Stop(f"{name}: 손목 사진이 없습니다")
        if self.hand_frac(rgb, self.segment(rgb)) > self.hand_max:
            raise Stop(f"{name}: 손목 사진에 손이 보입니다 — 움직이지 않았습니다")
        step = motion.Step(name, (*(float(v) for v in q5[:5]), float(self.setup.open_pct)))
        r = motion.execute(
            self.arm,
            motion.Plan([step]),
            self.speed,
            self.setup.close_pct,
            self.setup.open_pct,
            self.danger,
        )
        if r.status != "DONE":
            raise Stop(f"{name}: {r.status} {r.message}")

    # ---------- 사진 ----------
    def shot(self, name: str) -> tuple[np.ndarray, np.ndarray, list[float]]:
        """멈춘 뒤 찍힌 사진 → (마스크, 사진, 실제 관절)."""
        self.sleep(SETTLE_S)
        stopped = self.clock()
        self.sleep(AFTER_S)
        for _ in range(5):
            rgb, t = self.cams.snapshot(self.cam_name)
            if rgb is not None and t is not None and t >= stopped:
                break
            self.sleep(AFTER_S)
        else:
            raise Stop(f"{name}: 멈춘 뒤 찍힌 손목 사진이 없습니다")
        q = self.read()
        mask = self.segment(rgb)
        if mask is None or not mask.any():
            self._keep(name, rgb, None, q)
            raise Stop(f"{name}: 손목 사진에서 {self.job.piece} 를 못 찾았습니다")
        self._keep(name, rgb, mask, q)
        if self.hand_frac(rgb, mask) > self.hand_max:
            raise Stop(f"{name}: 손목 사진에 손이 보입니다")
        return mask.astype(bool), rgb, q

    def _keep(self, name, rgb, mask, q) -> None:
        n = len(self.records) + 1
        self.records.append(
            {"n": n, "name": name, "joints": q, "tip": [float(v) for v in self.kin.tip(q[:5])]}
        )
        if self.folder is None:
            return
        import cv2

        self.folder.mkdir(parents=True, exist_ok=True)
        if rgb.ndim == 3:
            cv2.imencode(".jpg", rgb[:, :, ::-1])[1].tofile(str(self.folder / f"{n:02d}.jpg"))
        if mask is not None:
            np.savez_compressed(self.folder / f"{n:02d}_mask.npz", mask=mask)

    # ---------- 순서 ----------
    def run(self, j: dict | None) -> dict:
        """j=None 이면 J 까지 잰다. j (load_j 모양) 를 주면 기준 사진을 찍고 맞는지만 본다."""
        job = self.job
        shifts = (*OFFSETS, *CHECKS) if j is None else CHECKS
        turns = (*YAW_FIT, *YAW_CHECK) if j is None else YAW_CHECK
        q = solve_poses(job, self.kin, self.setup.area, shifts, turns)  # 움직이기 전에 모두 푼다
        start = self.read()
        way = [q["high"], q["base"]] if q["high"] is not None else [q["base"]]
        if bad := self.path_problem(start, way[0]):
            raise Stop(
                f"지금 자세에서 출발할 수 없습니다: {bad}\n"
                "한방에서 대기 자세로 옮긴 뒤 한방을 끄고 다시 하세요."
            )
        if not self.confirm("조각을 놓고 손을 뺐으면 Enter (q = 끝): "):
            raise Stop("그만둠")
        for p in way:
            self.move("보는 자리로", p)
        ref_mask, _, q_ref = self.shot("기준")
        if touches_border(ref_mask):
            raise Stop("기준 사진에서 조각이 사진 끝에 닿습니다 — 놓은 자리를 확인하세요")
        g_ref = np.asarray(self.kin.tip(q_ref[:5]), float)
        a_ref = grip_angle(self.kin, q_ref)

        def at(key, label):
            self.move(label, q[key])
            mask, _, qa = self.shot(label)
            d = np.asarray(self.kin.tip(qa[:5]), float)[:2] - g_ref[:2]
            a = wr.wrap180(grip_angle(self.kin, qa) - a_ref)
            return mask, d, a

        if j is None:
            samples = [at(("shift", *o), f"맞추기 {o}")[:2] for o in OFFSETS]
            self.move("보는 자리로", q["base"])
            yaw_samples = []
            for deg in YAW_FIT:
                mask, _, a = at(("turn", deg), f"돌림 맞추기 {deg:+.0f}")
                yaw_samples.append((mask, a))
            ref = wa.fit_ref(ref_mask, samples, yaw_samples)
        else:
            ref = wa.WristRef(ref_mask, j["J"], j["k_yaw"])
        checks = []
        for o in CHECKS:
            self.move("보는 자리로", q["base"])
            mask, d, _ = at(("shift", *o), f"확인 {o}")
            off = wa.compare_ref(ref, mask)
            checks.append(
                {
                    "moved_mm": [round(float(v), 2) for v in d],
                    "status": off.status,
                    "err_mm": round(float(np.hypot(off.dx_mm + d[0], off.dy_mm + d[1])), 2),
                    "iou": round(off.iou, 3),
                }
            )
        for deg in YAW_CHECK:
            self.move("보는 자리로", q["base"])
            mask, _, a = at(("turn", deg), f"돌림 확인 {deg:+.0f}")
            off = wa.compare_ref(ref, mask)
            checks.append(
                {
                    "turned_deg": round(float(a), 2),
                    "status": off.status,
                    "err_deg": round(float(off.dyaw_deg + a), 2),
                    "iou": round(off.iou, 3),
                }
            )
        for p in reversed(way):
            self.move("돌아가기", p)
        if not self.path_problem(self.read(), start[:5]):
            self.move("처음 자세로", start[:5])
        else:
            self.say("처음 자세로 가는 길은 검사에 걸려 위 자리에 둡니다.")

        g, g_yaw = wr.ref_grasp(job.piece, job.corner, cells=job.cells)
        rs = wr.RefSet(
            ref,
            g_ref,
            job.foot,
            g,
            g_yaw,
            job.view_yaw,
            job.view_z,
            job.arm_id,
            job.piece,
            view_seed=q["base"],
            corner=job.corner,
            posture=job.posture,
        )
        return {"ref_set": rs, "checks": checks, "J": ref.J, "k_yaw": ref.k_yaw}


def load_job_j(job: Job, folder: Path) -> dict:
    path = wr.j_path(job.arm_id, job.layers, folder)
    if not path.exists():
        raise Stop(f"J 가 없습니다: {path.name} — 먼저 j 명령으로 재세요 ({job.layers}층 조각)")
    j = wr.load_j(path)
    if j["view_yaw"] is None or abs(wr.wrap180(j["view_yaw"] - job.view_yaw)) > 0.5:
        raise Stop(f"J 를 잰 방향 {j['view_yaw']} 과 지금 {job.view_yaw} 이 다릅니다")
    return j


def save(result: dict, job: Job, folder: Path, new_j: bool) -> list[Path]:
    j_file = wr.j_path(job.arm_id, job.layers, folder)
    ref_file = wr.ref_path(job.arm_id, job.piece, folder, job.posture)
    out = []
    if new_j:  # 새로 잰 J 는 돌림 고침을 끈 채로 저장 (yaw 명령으로 켠다)
        wr.save_j(j_file, result["J"], result["k_yaw"], job.view_yaw, False)
        out.append(j_file)
    wr.save_ref(result["ref_set"], ref_file, j_name=j_file.stem)
    return [*out, ref_file]


def describe(job: Job) -> str:
    lines = [
        f"{job.arm_id} · {job.piece} (자세 {job.posture}"
        + (" = 기본" if job.posture == wr.canonical_index(job.piece) else "")
        + f", 방향 0°, {job.layers}층)",
        f"바닥 모서리(x · y 가 가장 작은 쪽): ({job.corner[0]:.1f}, {job.corner[1]:.1f}) mm",
        "칸 가운데 (매트 mm): "
        + " · ".join(
            f"({x:.1f}, {y:.1f}){' 위층' if c[2] > min(k[2] for k in job.cells) else ''}"
            for c, (x, y) in zip(job.cells, job.foot, strict=True)
        ),
        f"보는 자세 손끝: ({job.view_xy[0]:.1f}, {job.view_xy[1]:.1f}, {job.view_z:.0f}) 방향 {job.view_yaw:.0f}°",
    ]
    return "\n".join(lines)


def set_yaw(arm_id: str, layer: int, on: bool, folder: Path = wr.REF_DIR) -> Path:
    path = wr.j_path(arm_id, layer, folder)
    if not path.exists():
        raise Stop(f"J 파일이 없습니다: {path}")
    j = wr.load_j(path)
    wr.save_j(path, j["J"], j["k_yaw"], j["view_yaw"], on)
    return path


def _enter(text: str) -> bool:
    while True:
        s = input(text)
        if s == "":
            return True
        if s.strip().lower() == "q":
            return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("j", "ref"):
        p = sub.add_parser(name)
        p.add_argument("--arm", choices=sorted(SLOT), required=True)
        p.add_argument("--piece", choices=sorted(grasp.SHAPES), required=True)
        p.add_argument("--posture", type=int, help="눕는 자세 번호 (기본: SHAPES 기본 자세)")
        p.add_argument("--corner", type=float, nargs=2, metavar=("X", "Y"))
        p.add_argument("--view-yaw", type=float, default=VIEW_YAW)
        p.add_argument("--speed", type=float, default=motion.SPEED_PCT)
        p.add_argument(
            "--hand-max",
            type=float,
            default=wr.HAND_MAX,
            help="손목 사진 살색 비율이 이보다 크면 손으로 보고 멈춤 (기본 0.02, 최대 0.05). "
            "조각을 못 찾아 조각 가장자리 · 집게 노란 패드가 살색으로 잡힐 때만 올린다",
        )
        p.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
        p.add_argument("--plan-only", action="store_true", help="계산만 (팔 · 카메라 안 엶)")
        p.add_argument("--overwrite", action="store_true", help="저장해 둔 세트를 덮어쓴다")
    p = sub.add_parser("yaw")
    p.add_argument("--arm", choices=sorted(SLOT), required=True)
    p.add_argument("--layer", type=int, choices=(1, 2), required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--on", action="store_true")
    g.add_argument("--off", action="store_true")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "yaw":
            print("저장:", set_yaw(a.arm, a.layer, a.on), "돌림 고침", "켬" if a.on else "끔")
            return 0
        job = job_for(a.arm, a.piece, a.corner, a.view_yaw, a.posture)
        kin = pk.real_kinematics(a.arm)
        setup = pk.DEFAULT_SETUPS[a.arm]
        new_j = a.cmd == "j"
        print(describe(job))
        j = None if new_j or a.plan_only else load_job_j(job, wr.REF_DIR)
        shifts = (*OFFSETS, *CHECKS) if new_j else CHECKS
        turns = (*YAW_FIT, *YAW_CHECK) if new_j else YAW_CHECK
        poses = solve_poses(job, kin, setup.area, shifts, turns)
        print(f"자세 {len(poses)}개 계산됨 (범위 · IK 통과)")
        if a.plan_only:
            return 0
        taken = [wr.ref_path(a.arm, a.piece, posture=job.posture)]
        taken += [wr.j_path(a.arm, job.layers)] if new_j else []
        if not a.overwrite and (old := [p.name for p in taken if p.exists()]):
            raise Stop(f"이미 있습니다: {old} — 새로 찍으려면 --overwrite")

        from app.hw.wrist_camera import WristCameras, rotations
        from app.ui import settings
        from spikes.ik_pick_place import connect
        from spikes.wrist_align_check import open_wrist

        name = f"{a.arm}_{a.piece}_p{job.posture}_{a.cmd}"
        folder = LOG_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{name}"
        slot = SLOT[a.arm]
        cam = open_wrist(a.arm, a.src)
        arm = None
        try:
            arm = connect(a.arm)
            cap = Capture(
                arm,
                job,
                kin,
                setup,
                WristCameras({slot: cam}, rotate=rotations(settings.devices_config())),
                slot,
                lambda rgb: wr.wrist_mask(rgb, a.piece),
                wr.hand_fraction,
                _enter,
                speed=a.speed,
                hand_max=a.hand_max,
                folder=folder,
            )
            try:
                result = cap.run(j)
            except KeyboardInterrupt:
                arm.stop()
                raise Stop("Ctrl+C — 그 자리에 멈췄습니다 (토크 유지)") from None
            finally:
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "joints.json").write_text(
                    json.dumps(cap.records, ensure_ascii=False, indent=1), encoding="utf-8"
                )
        finally:
            if arm is not None:
                arm.close()
            cam.close()
        report = {
            "J_px_per_mm": np.round(result["J"], 3).tolist(),
            "k_yaw": round(float(result["k_yaw"]), 3),
            "checks": result["checks"],
        }
        (folder / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(json.dumps(report, ensure_ascii=False, indent=1))
        for p in save(result, job, wr.REF_DIR, new_j):
            print("저장:", p)
        print("사진 · 기록:", folder)
        return 0
    except (Stop, ValueError) as e:
        print(f"멈춤: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
