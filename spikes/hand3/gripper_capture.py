"""손바닥 위 그리퍼 사진 모으기 (놓아도 되는 순간 학습용, #38). 사람이 실행한다.

화면: 위 카메라 · 측면 카메라를 나란히 + 아래 버튼 줄
  [팔1 ON] [팔1 OFF] [팔2 ON] [팔2 OFF]  토크 켜기 · 끄기 (끄기는 묻지 않고 바로)
  [READY] [NOT]                           이번에 찍을 사진의 라벨 (놓아도 됨 / 아님)
  [CAPTURE]                               지금 화면 저장 (키 space 도 같음)
  [REC]                                   녹화 켜기 · 끄기 (키 v)
  [팔1 따라] [팔2 따라]                   리더암 따라 하기 켜기 · 끄기 (리더 1 → 팔로워 1, 리더 2 → 팔로워 2)

리더암 따라 하기 (한방 원격조작과 같은 일꾼 TeleopWorker: 초당 60번, 한 박자 최대 6°)
  - 켜기 전에 리더를 팔로워 자세에 맞춘다. 관절 차이가 10° (집게 20) 넘으면 켜지 않는다
    (차이가 크면 팔로워가 빠르게 튄다). 화면에 "리더 차이" 가 보인다.
  - 토크 OFF 를 누르면 그 팔 따라 하기도 먼저 끈다 (명령이 가면 토크가 다시 켜짐).
  - x: 따라 하기 모두 끄고 팔로워를 그 자리에 세움. 다시 [따라] 를 누르면 이어서 한다.
  - 고른 팔(기본 양팔)과 짝 리더가 모두 연결돼야 시작한다. 하나라도 안 되면 이유를 찍고 끝낸다.
    --no-leader 면 리더를 안 연다 · --arms follower_1 이면 그 팔만.
  - 리더는 config/devices.yaml 의 시리얼로 찾는다. 다른 리더를 쓰면 --leader1 COM12:leader_3 처럼 직접 준다
    (그 id 로 lerobot-calibrate 를 먼저 해 둔다).

녹화 모드 (영상 대신 초당 5장 사진 + 관절값, --fps 로 바꿈)
  - 기본 라벨은 NOT. 누르고 있는 동안: 1 = READY1 (팔1 이 손바닥 위) · 2 = READY2 (팔2) ·
    1+2 = READY12 (두 팔 다) · a = SKIP (애매함, 학습에서 뺌. 1 · 2 보다 먼저).
    숫자는 키보드 위쪽 숫자 · 오른쪽 숫자판 둘 다 된다.
    (키를 누르고 있는지는 Windows 키 상태로 읽는다. 이 창이 앞에 있을 때만 본다)
  - d: 방금 3초를 지운다 (얼굴이 들어갔을 때 등).
  - 녹화 한 번 = 폴더 하나 (rec_시각/). frames.jsonl 에 한 줄씩: 번호 · 시각 · 라벨 · 파일 · 팔 관절.
    학습 · 검증은 이 폴더(또는 사람 · 날짜) 단위로 나눈다 (같은 녹화 안 사진은 거의 같음).

사진 저장 (data/raw/gripper_palm/날짜/, .gitignore 로 커밋 안 됨)
  번호_라벨_camN.jpg   컬러 원본 (그리기 전)
  번호_라벨_camN_depth.png   깊이 mm (16비트, 있을 때만)
  번호_라벨.json        시각 · 라벨 · 팔마다 관절 6개 · 손끝 mm (기구학) · 토크 상태
  → 손끝 mm 와 위 카메라 보정으로 나중에 그리퍼 위치 라벨을 자동으로 만들 수 있다.

토크
  - OFF: 팔이 바로 풀려 떨어진다. 누르기 전에 팔을 손으로 받친다.
  - ON: 지금 위치를 목표로 먼저 쓰고 켠다 (풀어 둔 사이 옮긴 자리 그대로 굳음, 옛 자리로 튀지 않음).
  - 시작할 때 팔 연결(LeRobot connect)이 팔로워 토크를 켠다 - 한방 [연결] 과 같다.
  - 끝낼 때 토크는 그대로 둔다.

준비 (사람): 카메라 bridge 켜기 · 한방 앱 끄기 (같은 팔 포트를 동시에 못 연다) · 비상 정지 손 닿는 곳.
얼굴이 화면에 들어오지 않게 한다 (학습 데이터에 얼굴 금지). 들어간 사진은 지운다.

실행 (Thursday 폴더에서)
  .venv\\Scripts\\python.exe spikes\\hand3\\gripper_capture.py
  옵션: --arms follower_1 (한 팔만) · --cam 0 1 · --out <폴더>
키: space 캡처 · x 따라 하기 모두 끄고 정지 · v 녹화 켜기/끄기 · (녹화 중) 1 · 2 누르는 동안 팔1 · 팔2 READY · a 누르는 동안 SKIP · d 방금 3초 지우기
    (녹화 아닐 때) r READY · n NOT 라벨 고르기 · q 끝
"""

from __future__ import annotations

import argparse
import ctypes
import json
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

ARM_SLOT = {"follower_1": "follower_a", "follower_2": "follower_b"}  # config/devices.yaml robots 키
ARM_NAME = {"follower_1": "팔1", "follower_2": "팔2"}
LEADER_OF = {"follower_1": ("leader_a", "leader_1"), "follower_2": ("leader_b", "leader_2")}
GAP_MAX_DEG = 10.0  # 따라 하기를 켤 수 있는 리더 · 팔로워 관절 차이 (집게 % 는 GAP_MAX_GRIP)
GAP_MAX_GRIP = 20.0
LABELS = ["READY", "NOT"]  # 사진 캡처(space) 라벨
REC_LABELS = ["NOT", "READY1", "READY2", "READY12", "SKIP"]  # 녹화 라벨
READY_ARMS = {
    "READY1": ["follower_1"],
    "READY2": ["follower_2"],
    "READY12": ["follower_1", "follower_2"],
}
REC_COLOR = {  # BGR
    "NOT": (0, 0, 230),
    "READY1": (0, 200, 0),
    "READY2": (200, 160, 0),
    "READY12": (200, 0, 200),
    "SKIP": (0, 200, 230),
}
BAR_H = 46
FONT = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 15)
JOINT_EVERY_S = 0.3  # 관절 · 토크 읽기 주기 (화면 표시용)
UNDO_S = 3.0  # d 키로 지우는 길이


def key_held(vk: str, win_title: str) -> bool:
    """그 키를 지금 누르고 있나 (Windows). 이 창이 앞에 있을 때만 — 다른 창에서 친 글자는 안 본다."""
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(hwnd, buf, 256)
        if buf.value != win_title:
            return False
        codes = [ord(vk.upper())]
        if vk.isdigit():
            codes.append(0x60 + int(vk))  # 오른쪽 숫자판 (VK_NUMPAD0~9)
        return any(u.GetAsyncKeyState(c) & 0x8000 for c in codes)
    except (AttributeError, OSError):  # Windows 가 아님
        return False


class Recorder:
    """녹화 한 번: 사진은 일꾼 스레드가 쓰고, 기록 줄은 끝날 때 frames.jsonl 로 쓴다."""

    def __init__(self, out_dir: Path):
        self.dir = out_dir / f"rec_{datetime.now():%H%M%S}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.rows: list[dict] = []
        self.n = 0
        self.q: queue.Queue = queue.Queue()
        self.worker = threading.Thread(target=self._write, daemon=True)
        self.worker.start()

    def _write(self) -> None:
        while True:
            job = self.q.get()
            try:
                if job is None:
                    return
                path, img = job
                cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
            finally:
                self.q.task_done()

    def add(self, frames, label: str, arms: dict) -> None:
        self.n += 1
        files = []
        for rgb, _depth, tag in frames:  # 녹화는 컬러만 (깊이는 사진 캡처에서)
            name = f"{self.n:05d}_{label}_{tag}.jpg"
            self.q.put((self.dir / name, rgb[:, :, ::-1].copy()))
            files.append(name)
        self.rows.append(
            {
                "i": self.n,
                "t": round(time.time(), 3),
                "label": label,
                "ready_arms": READY_ARMS.get(label, []),  # 손바닥 위에 있다고 표시한 팔
                "files": files,
                "arms": arms,
            }
        )

    def undo(self, seconds: float) -> int:
        """방금 seconds 초 사진을 지운다 → 지운 장 수."""
        self.q.join()  # 쓰는 중인 사진까지 다 쓴 뒤 지운다
        cut = time.time() - seconds
        gone = [r for r in self.rows if r["t"] >= cut]
        self.rows = [r for r in self.rows if r["t"] < cut]
        for r in gone:
            for f in r["files"]:
                (self.dir / f).unlink(missing_ok=True)
        return len(gone)

    def counts(self) -> dict:
        c = dict.fromkeys(REC_LABELS, 0)
        for r in self.rows:
            c[r["label"]] += 1
        return c

    def close(self) -> None:
        self.q.join()
        self.q.put(None)
        with (self.dir / "frames.jsonl").open("w", encoding="utf-8") as f:
            for r in self.rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")


def joints_only(arms: dict) -> dict:
    """녹화용 가벼운 읽기: 팔마다 관절 · 손끝 mm (토크는 읽지 않음)."""
    from app.skills import pick_place as pk

    out = {}
    for arm_id, arm in arms.items():
        q = arm.read_joints()
        tip = None
        if q is not None:
            try:
                tip = [round(float(v), 1) for v in pk.real_kinematics(arm_id).tip(q)[:3]]
            except Exception:  # noqa: BLE001
                tip = None
        out[arm_id] = {
            "joints": None if q is None else [round(float(v), 2) for v in q],
            "tip_mm": tip,
        }
    return out


def safe_connect(arm) -> str:
    """arm.connect() 이 캘리브레이션 확인(모터 읽기)에서 예외를 내도 끝나지 않게 → 상태 문장.

    모터 전원이 꺼져 있으면 포트는 열리지만 모터가 대답하지 않아 예외가 난다. 포트는 놓아 준다.
    """
    from app.hw import robot

    try:
        return arm.connect()
    except Exception as e:  # noqa: BLE001
        robot._release_port(arm.dev)
        arm.dev = None
        arm.error = f"{type(e).__name__}: {e} (모터 전원 · 모터 선 확인)"
        return "연결 실패"


def open_arms(ids: list[str]) -> dict:
    """팔로워 연결. 못 연 팔은 이유만 찍고 빼고 간다. port 는 config/devices.yaml serial 로 찾는다."""
    import yaml

    from app.hw import robot

    cfg = yaml.safe_load((ROOT / "config" / "devices.yaml").read_text(encoding="utf-8")) or {}
    ports = robot.find_ports()
    arms = {}
    for arm_id in ids:
        rc = (cfg.get("robots") or {}).get(ARM_SLOT[arm_id], {})
        port = robot.pick_port(ports, rc.get("port"), rc.get("serial"))
        if not port:
            print(f"{arm_id}: 포트를 못 찾음 (USB · 전원 확인) - 빼고 진행", flush=True)
            continue
        arm = robot.SO101Arm(port, "follower", arm_id)
        st = safe_connect(arm)
        if st != "연결됨":
            print(f"{arm_id} ({port}) 연결 실패: {st} {arm.error} - 빼고 진행", flush=True)
            continue
        print(f"{arm_id} 연결됨 ({port}) · 토크 켜짐", flush=True)
        arms[arm_id] = arm
    return arms


def open_leaders(arm_ids, given: dict | None = None) -> dict:
    """팔로워마다 짝 리더 연결 (LeRobot: 리더는 토크 꺼짐 - 손으로 움직임). 못 연 리더는 빼고 간다.

    given = {팔로워 id: (포트, 리더 캘리브레이션 id)} 이면 그 팔은 devices.yaml 대신 그 값을 쓴다.
    """
    import yaml

    from app.hw import robot

    cfg = yaml.safe_load((ROOT / "config" / "devices.yaml").read_text(encoding="utf-8")) or {}
    ports = robot.find_ports()
    out = {}
    for arm_id in arm_ids:
        slot, lid = LEADER_OF[arm_id]
        rc = dict((cfg.get("robots") or {}).get(slot, {}))
        if given and arm_id in given:
            port, lid = given[arm_id]
            rc["id"] = lid
        else:
            port = robot.pick_port(ports, rc.get("port"), rc.get("serial"))
        if not port:
            print(f"{lid}: 포트를 못 찾음 - {arm_id} 따라 하기 없이 진행", flush=True)
            continue
        lead = robot.SO101Arm(port, "leader", rc.get("id") or lid)
        st = safe_connect(lead)
        if st != "연결됨":
            print(f"{lid} ({port}) 연결 실패: {st} {lead.error}", flush=True)
            continue
        print(f"{lid} 연결됨 ({port}) → {arm_id}", flush=True)
        out[arm_id] = lead
    return out


def leader_gap(lead, fol) -> tuple[float, str] | None:
    """리더 · 팔로워 관절 차이 → (기준 넘은 정도 비율, 설명). 못 읽으면 None."""
    from app.hw import robot

    lj, fj = lead.read_joints(), fol.read_joints()
    if lj is None or fj is None:
        return None
    worst, text = 0.0, ""
    for name, a, b in zip(robot.JOINTS, lj, fj, strict=True):
        lim = GAP_MAX_GRIP if name == "gripper" else GAP_MAX_DEG
        r = abs(a - b) / lim
        if r > worst:
            worst, text = r, f"{name} {abs(a - b):.0f}{'%' if name == 'gripper' else '°'}"
    return worst, text


def torque_on_here(arm) -> bool:
    """지금 위치를 목표로 쓴 뒤 토크를 켠다 (풀어 둔 사이 옮긴 자리에서 그대로 굳게)."""
    try:
        with arm.lock:
            pos = arm.bus.sync_read("Present_Position")
            arm.bus.sync_write("Goal_Position", pos)
    except Exception as e:  # noqa: BLE001 - 목표를 못 쓰면 켜지 않는다 (옛 자리로 튈 수 있음)
        arm.error = f"지금 위치 쓰기 실패: {e}"
        return False
    return arm.torque(True)


class Cams:
    """bridge 카메라 여러 대. latest() → [(rgb, depth, 이름)] 모두 한 번씩 들어온 뒤부터."""

    def __init__(self, indices: list[int]):
        from app.hw.camera import HP60CCamera

        self.indices, self.cams = indices, []
        for i in indices:
            cam = HP60CCamera(i)
            if cam.open(wait_s=2.0) != "연결됨":
                self.close()
                sys.exit(f"카메라 {i} 연결 실패: {cam.error} (bridge 를 켰나요?)")
            self.cams.append(cam)
        self.last: list = [None] * len(self.cams)

    def latest(self):
        for k, (i, cam) in enumerate(zip(self.indices, self.cams, strict=True)):
            rgb, depth = cam.read()
            if rgb is not None:
                self.last[k] = (rgb, depth, f"cam{i}")
        return None if any(x is None for x in self.last) else list(self.last)

    def close(self) -> None:
        for c in self.cams:
            c.close()


def text_rows(img: np.ndarray, rows: list[tuple[str, tuple]]) -> np.ndarray:
    """화면 아래에 한글 줄 띠를 붙인다. rows = [(글, RGB 색)]."""
    panel = Image.new("RGB", (img.shape[1], 20 * len(rows) + 8), (0, 0, 0))
    dr = ImageDraw.Draw(panel)
    for i, (t, col) in enumerate(rows):
        dr.text((6, 4 + 20 * i), t, font=FONT, fill=col)
    return np.vstack([img, np.asarray(panel)[:, :, ::-1]])


def side_by_side(views: list[np.ndarray]) -> np.ndarray:
    h = min(v.shape[0] for v in views)
    views = [
        v if v.shape[0] == h else cv2.resize(v, (round(v.shape[1] * h / v.shape[0]), h))
        for v in views
    ]
    out = [views[0]]
    for v in views[1:]:
        out += [np.full((h, 6, 3), 40, np.uint8), v]
    return np.hstack(out)


class Buttons:
    def __init__(self, names: list[str]):
        self.names = names
        self.boxes: list = []
        self.clicked: list[str] = []

    def draw(self, view: np.ndarray, colors: dict) -> np.ndarray:
        h, w = view.shape[:2]
        bar = Image.new("RGB", (w, BAR_H), (30, 30, 30))
        dr = ImageDraw.Draw(bar)
        bw = w // len(self.names)
        self.boxes = []
        for i, name in enumerate(self.names):
            x0, x1 = i * bw + 3, (i + 1) * bw - 3
            dr.rectangle((x0, 4, x1, BAR_H - 4), fill=colors.get(name, (90, 90, 90)))
            tw = dr.textlength(name, font=FONT)
            dr.text(((x0 + x1 - tw) / 2, 13), name, font=FONT, fill=(255, 255, 255))
            self.boxes.append((name, x0, x1, h + 4, h + BAR_H - 4))
        return np.vstack([view, np.asarray(bar)[:, :, ::-1]])

    def on_mouse(self, event, x, y, _flags, _param) -> None:
        if event != cv2.EVENT_LBUTTONDOWN:
            return
        for name, x0, x1, y0, y1 in self.boxes:
            if x0 <= x <= x1 and y0 <= y <= y1:
                self.clicked.append(name)
                return


def arm_state(arms: dict) -> dict:
    """팔마다 {joints, tip_mm, torque} (읽기만)."""
    from app.skills import pick_place as pk

    out = {}
    for arm_id, arm in arms.items():
        q = arm.read_joints()
        tip = None
        if q is not None:
            try:
                tip = [round(float(v), 1) for v in pk.real_kinematics(arm_id).tip(q)[:3]]
            except Exception:  # noqa: BLE001 - 기구학이 없으면 관절만 남긴다
                tip = None
        out[arm_id] = {
            "joints": None if q is None else [round(float(v), 2) for v in q],
            "tip_mm": tip,
            "torque": arm.read_torque(),
        }
    return out


def save(out_dir: Path, n: int, label: str, frames, state: dict) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{n:04d}_{label}"
    files = []
    for rgb, depth, tag in frames:
        p = out_dir / f"{stem}_{tag}.jpg"
        cv2.imwrite(str(p), rgb[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 95])
        files.append(p.name)
        if depth is not None:
            d = out_dir / f"{stem}_{tag}_depth.png"
            cv2.imwrite(str(d), depth.astype(np.uint16))
            files.append(d.name)
    meta = {
        "time": datetime.now().isoformat(timespec="milliseconds"),
        "label": label,
        "files": files,
        "arms": state,
    }
    (out_dir / f"{stem}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return stem


def next_number(out_dir: Path) -> int:
    nums = [int(p.name[:4]) for p in out_dir.glob("*.json") if p.name[:4].isdigit()]
    return max(nums, default=0) + 1


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--arms", nargs="+", default=list(ARM_SLOT), choices=list(ARM_SLOT))
    ap.add_argument("--cam", type=int, nargs="+", default=[0, 1], help="0 = 위, 1 = 측면")
    ap.add_argument("--out", type=Path, help="저장 폴더 (기본 data/raw/gripper_palm/날짜)")
    ap.add_argument("--fps", type=float, default=5.0, help="녹화 때 초당 저장 장수")
    ap.add_argument("--no-leader", action="store_true", help="리더암을 열지 않는다")
    ap.add_argument(
        "--leader1", help="팔1 짝 리더 직접 지정 '포트:캘리브레이션id' (예 COM12:leader_3)"
    )
    ap.add_argument(
        "--leader2", help="팔2 짝 리더 직접 지정 '포트:캘리브레이션id' (예 COM5:leader_4)"
    )
    a = ap.parse_args()

    out_dir = a.out or ROOT / "data" / "raw" / "gripper_palm" / f"{datetime.now():%Y%m%d}"
    cams = Cams(a.cam)
    arms = open_arms(a.arms)
    missing = [i for i in a.arms if i not in arms]
    if missing:  # 고른 팔(기본 양팔)이 다 연결돼야 시작한다
        for arm in arms.values():
            arm.close()
        cams.close()
        sys.exit(
            f"연결 안 된 팔: {', '.join(missing)} - 모터 전원(12V) · USB 를 확인하고 다시 켜세요"
            " (한 팔만 쓰려면 --arms follower_1)"
        )

    from app.hw.hub import TeleopWorker

    given = {}
    for arm_id, v in (("follower_1", a.leader1), ("follower_2", a.leader2)):
        if v:
            port, _, lid = v.partition(":")
            if not lid:
                sys.exit(f"--leader 형식은 포트:id 입니다 (받은 값 {v})")
            given[arm_id] = (port, lid)
    leaders = {} if a.no_leader else open_leaders(list(arms), given)
    lost = [] if a.no_leader else [i for i in arms if i not in leaders]
    if lost:  # 리더를 쓰면 짝 리더도 다 연결돼야 시작한다
        for dev in [*arms.values(), *leaders.values()]:
            dev.close()
        cams.close()
        sys.exit(
            f"연결 안 된 리더: {', '.join(LEADER_OF[i][1] + ' (' + i + ' 짝)' for i in lost)}"
            " - USB · 전원 · --leader1/--leader2 포트를 확인하세요 (리더 없이: --no-leader)"
        )
    follow = {arm_id: False for arm_id in leaders}  # 따라 하기 켜짐
    gates = {arm_id: threading.Lock() for arm_id in leaders}  # 끈 뒤 명령이 하나 더 안 가게
    workers = {}
    for arm_id, lead in leaders.items():
        w = TeleopWorker(
            lead.read_joints,
            arms[arm_id],
            lambda i=arm_id: follow[i],
            gate=gates[arm_id],
        )
        w.start()  # 꺼져 있는 동안은 아무것도 안 보낸다
        workers[arm_id] = w
    gaps: dict = {}

    def follow_off(arm_id: str) -> None:
        if arm_id in gates:
            with gates[arm_id]:
                follow[arm_id] = False

    names = []
    for arm_id in arms:
        names += [f"{ARM_NAME[arm_id]} ON", f"{ARM_NAME[arm_id]} OFF"]
        if arm_id in leaders:
            names.append(f"{ARM_NAME[arm_id]} 따라")
    names += [*LABELS, "CAPTURE", "REC"]
    buttons = Buttons(names)
    win = "gripper capture (space capture / v rec / q quit)"
    cv2.namedWindow(win, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(win, buttons.on_mouse)

    label, n = "READY", next_number(out_dir)
    state, t_state = {}, 0.0
    msg = (f"저장 폴더 {out_dir} · 다음 번호 {n}", (200, 200, 200))
    counts = {lb: len(list(out_dir.glob(f"*_{lb}.json"))) for lb in LABELS}
    rec: Recorder | None = None
    t_rec = 0.0
    live = "NOT"  # 녹화 중 지금 라벨
    try:
        while True:
            frames = cams.latest()
            if frames is None:
                time.sleep(0.01)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
                continue
            if rec is not None:  # 녹화: 누르고 있는 키로 라벨, 정해진 간격마다 저장
                k1, k2 = key_held("1", win), key_held("2", win)
                if key_held("a", win):
                    live = "SKIP"
                elif k1 and k2:
                    live = "READY12"
                else:
                    live = "READY1" if k1 else "READY2" if k2 else "NOT"
                if time.time() - t_rec >= 1.0 / a.fps:
                    t_rec = time.time()
                    rec.add(frames, live, joints_only(arms))
            elif time.time() - t_state > JOINT_EVERY_S:  # 녹화 중엔 토크 읽기를 쉰다 (버스 덜 씀)
                state, t_state = arm_state(arms), time.time()
                gaps = {i: leader_gap(leaders[i], arms[i]) for i in leaders if not follow[i]}

            views = [
                cv2.putText(f[0][:, :, ::-1].copy(), f[2], (8, 24), 0, 0.7, (0, 255, 255), 2)
                for f in frames
            ]
            view = side_by_side(views)
            if rec is not None:  # 녹화 중 표시: 빨간 테두리 + 지금 라벨
                col = REC_COLOR[live]
                cv2.rectangle(view, (0, 0), (view.shape[1] - 1, view.shape[0] - 1), (0, 0, 255), 6)
                cv2.putText(view, f"REC {live}", (view.shape[1] // 2 - 90, 40), 0, 1.2, col, 3)
            rows = [msg]
            for arm_id, s in state.items():
                tq = {True: "토크 켜짐", False: "토크 꺼짐 (풀림)", None: "토크 일부 · 모름"}[
                    s["torque"]
                ]
                tip = s["tip_mm"]
                where = (
                    f"손끝 ({tip[0]:.0f}, {tip[1]:.0f}, {tip[2]:.0f}) mm" if tip else "손끝 모름"
                )
                col = (255, 120, 120) if s["torque"] is not True else (200, 255, 200)
                if arm_id in follow and follow[arm_id]:
                    lead = f" · 따라 하기: {workers[arm_id].msg}"
                elif arm_id in leaders:
                    g = gaps.get(arm_id)
                    lead = (
                        " · 리더 차이 모름"
                        if g is None
                        else f" · 리더 차이 {g[1]}"
                        + (" (맞춰 주세요)" if g[0] > 1 else " (켤 수 있음)")
                    )
                else:
                    lead = ""
                rows.append((f"{ARM_NAME[arm_id]} ({arm_id}) · {tq} · {where}{lead}", col))
            if rec is not None:
                c = rec.counts()
                rows.append(
                    (
                        f"녹화 중 {rec.dir.name} · "
                        + " / ".join(f"{k} {c[k]}" for k in REC_LABELS)
                        + " · 누르는 동안 1 팔1 · 2 팔2 · a 애매함 · d 3초 지우기 · v 끝",
                        (255, 200, 120),
                    )
                )
            else:
                rows.append(
                    (
                        f"라벨 {label} · 모은 수 READY {counts['READY']} / NOT {counts['NOT']}"
                        " · v 녹화 · 얼굴이 화면에 들어가지 않게",
                        (255, 255, 255),
                    )
                )
            view = text_rows(view, rows)
            colors = {label: (0, 150, 255), "CAPTURE": (0, 140, 0)}
            colors["REC"] = (220, 0, 0) if rec is not None else (90, 90, 90)
            for arm_id in arms:
                on = state.get(arm_id, {}).get("torque")
                colors[f"{ARM_NAME[arm_id]} ON"] = (0, 110, 0) if on is True else (70, 70, 70)
                colors[f"{ARM_NAME[arm_id]} OFF"] = (180, 0, 0) if on is False else (70, 70, 70)
                if arm_id in follow:
                    colors[f"{ARM_NAME[arm_id]} 따라"] = (
                        (200, 90, 0) if follow[arm_id] else (70, 70, 70)
                    )
            view = buttons.draw(view, colors)
            cv2.imshow(win, view)

            k = cv2.waitKey(1) & 0xFF
            if k == ord("q") or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break
            clicked, buttons.clicked = buttons.clicked, []
            if k == ord(" "):
                clicked.append("CAPTURE")
            if k == ord("v"):
                clicked.append("REC")
            if k == ord("x"):
                for arm_id in follow:
                    follow_off(arm_id)
                for arm in arms.values():
                    arm.stop()  # 그 자리 유지 (토크 켜진 모터만)
                msg = ("따라 하기 모두 끔 · 팔로워 그 자리 정지", (255, 200, 120))
                print(msg[0], flush=True)
            if rec is None and k == ord("r"):
                clicked.append("READY")
            if rec is None and k == ord("n"):
                clicked.append("NOT")
            if rec is not None and k == ord("d"):
                gone = rec.undo(UNDO_S)
                msg = (f"방금 {UNDO_S:.0f}초 {gone}장 지움", (255, 200, 120))
                print(msg[0], flush=True)
            for name in clicked:
                if name == "REC":
                    if rec is None:
                        rec, t_rec = Recorder(out_dir), 0.0
                        msg = (f"녹화 시작: {rec.dir}", (255, 120, 120))
                    else:
                        rec.close()
                        c = rec.counts()
                        msg = (f"녹화 끝: {rec.dir.name} · {c}", (120, 255, 120))
                        rec, t_state = None, 0.0
                    print(msg[0], flush=True)
                elif name in LABELS:
                    label = name
                elif name == "CAPTURE":
                    st = arm_state(arms)  # 찍는 순간의 관절
                    stem = save(out_dir, n, label, frames, st)
                    counts[label] += 1
                    n += 1
                    msg = (f"저장: {stem} ({out_dir})", (120, 255, 120))
                    print("저장:", out_dir / stem, flush=True)
                elif name.endswith("따라"):
                    arm_id = next(i for i in arms if name.startswith(ARM_NAME[i]))
                    if follow[arm_id]:
                        follow_off(arm_id)
                        msg = (f"{arm_id} 따라 하기 끔 (그 자리 유지)", (255, 200, 120))
                    else:
                        g = leader_gap(leaders[arm_id], arms[arm_id])
                        if g is None:
                            msg = (f"{arm_id}: 리더 · 팔로워 관절을 못 읽음", (255, 80, 80))
                        elif g[0] > 1:
                            msg = (
                                f"{arm_id}: 리더를 팔로워 자세에 맞춰 주세요 (가장 큰 차이 {g[1]})",
                                (255, 80, 80),
                            )
                        else:
                            arms[arm_id].release_stop()  # x 로 세운 뒤에도 다시 켤 수 있게
                            with gates[arm_id]:
                                follow[arm_id] = True
                            msg = (f"{arm_id} 따라 하기 켬 (리더를 움직이세요)", (120, 255, 120))
                    print(msg[0], flush=True)
                else:
                    arm_id = next(i for i in arms if name.startswith(ARM_NAME[i]))
                    arm = arms[arm_id]
                    if name.endswith("OFF"):
                        follow_off(arm_id)  # 따라 하기 명령이 가면 토크가 다시 켜진다
                        ok = arm.torque(False)
                        word = "토크 끔 (풀림)"
                    else:
                        ok = torque_on_here(arm)
                        arm.teleop_reset()  # 따라 하기는 새 자리에서 다시 출발
                        word = "토크 켬 (지금 자리 유지)"
                    msg = (
                        (f"{arm_id} {word}", (120, 255, 120))
                        if ok
                        else (f"{arm_id} 실패: {arm.error}", (255, 80, 80))
                    )
                    print(msg[0], flush=True)
                    t_state = 0.0
    finally:
        for arm_id in follow:
            follow_off(arm_id)
        for w in workers.values():
            w.stop()
        for lead in leaders.values():
            lead.close()
        if rec is not None:
            rec.close()  # 창을 닫아도 녹화 기록은 남긴다
        cams.close()
        for arm in arms.values():
            arm.close()  # 토크는 그대로 둔다
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
