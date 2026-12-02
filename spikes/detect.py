"""소마큐브 인식 (Issue #7) — 1단계: 카메라 4대 동시 녹화.

쓰기 (저장소 맨 위 폴더에서, 시스템 Python: opencv-python · Pillow · PyYAML):
    python spikes/detect.py record                 # 창이 뜸: ● 시작 · Ⅱ 일시정지 · ■ 완료·저장
    python spikes/detect.py record --fps 10 --cams top=hp60c:0,side=hp60c:1,left=usb@4.4,right=usb@1
    python spikes/detect.py record --cams left=usb:3,right=usb:4 --rot right=180   # 거꾸로 단 카메라

- 카메라 4대 = 위(정면, HP60C 0) · 측면(HP60C 1) · 왼쪽 손목 · 오른쪽 손목 (USB).
  손목 카메라는 config/devices.yaml 의 usb@<허브 구멍 위치> (이 PC 에서 0-7 짝 맞추기로 바꿨으면 그 값).
  HP60C 는 bridge(C:\\hp60c\\bridge\\hp60c_bridge.exe)를 먼저 켠다.
- 녹화는 정해진 박자(--fps)마다 4대의 마지막 화면을 한 장씩 같이 쓴다 → 네 영상의 같은 번호 프레임 =
  같은 순간 (여러 각도 묶음으로 쓰기 좋음). 일시정지 동안은 아무것도 안 씀.
- 저장: logs/detect/videos/<날짜_시각>/cam_<자리>.mp4 + frames.csv(프레임마다 시각) + meta.json.
  logs/ 는 레포에 안 올라감. 얼굴이 나온 장면은 다음 단계(프레임 고르기)에서 뺀다 (#7 ④).
- 한방(Hanbang)에서 USB 카메라를 연결해 두면 여기서 못 연다 → 한방 0-7 에서 연결을 끊고 실행.
- 맨 아래 줄: 팔로워 1 · 2 토크 버튼 (손으로 팔을 옮겨 가며 찍을 때). 키 1 · 2 도 같음.
  처음 누르면 연결(config/devices.yaml 시리얼 번호로 포트를 찾음) → 그다음부터 토크 끄기 · 켜기.
  토크를 끄면 팔이 떨어지므로 3초 안에 한 번 더 눌러야 꺼진다 (팔을 손으로 받치고).
  토크를 켤 때는 목표 = 지금 위치로 먼저 맞춰서 팔이 튀지 않게 한다. 창을 닫아도 토크는 그대로.
  lerobot[feetech] 가 있는 Python 에서만 됨. 한방이 같은 팔을 잡고 있으면 연결 실패.

계산 부분(자리 해석 · 버튼 · 녹화 상태)은 OpenCV 없이 테스트에서 돈다.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
VIDEO_DIR = ROOT / "logs" / "detect" / "videos"
DEVICES_YAML = ROOT / "config" / "devices.yaml"
CAM_PAIRS = ROOT / "logs" / "hanbang" / "cam_pairs.yaml"  # 한방 0-7 짝 맞추기 (이 PC)

SLOTS = ("top", "side", "left", "right")  # 화면 2×2 순서: 위 · 측면 / 왼손목 · 오른손목
SLOT_LABELS = {"top": "위 (정면)", "side": "측면", "left": "왼쪽 손목", "right": "오른쪽 손목"}
# config 가 none 인 거치 카메라의 기본값 (bridge 번호: 0 = 정면, 1 = 측면)
HP60C_FALLBACK = {"top": "hp60c:0", "side": "hp60c:1"}

TILE_W, TILE_H, BAR_H, ARM_H, MSG_H = 480, 360, 80, 64, 34
ARM_SLOTS = ("follower_a", "follower_b")  # config/devices.yaml robots 이름
ARM_LABELS = {"follower_a": "팔로워 1", "follower_b": "팔로워 2"}
CONFIRM_S = 3.0  # 토크 끄기는 이 시간 안에 한 번 더 눌러야 함
# HP60C 의 UVC 이름 (12/01 이 노트북 확인). 손목 자리(usb@…)에 이게 걸리면 열지 않는다 — bridge 가 쓰는 중
HP60C_UVC_NAMES = ("ASJ ZNX_NVT",)


def is_hp60c_name(name: str) -> bool:
    return any(n.lower() in (name or "").lower() for n in HP60C_UVC_NAMES)


# ---------------- 카메라 자리 해석 (OpenCV 없음) ----------------
def parse_cams(text: str) -> dict[str, str]:
    """ "top=hp60c:0,left=usb@4.4" → {"top": "hp60c:0", "left": "usb@4.4"}."""
    out = {}
    for part in filter(None, (p.strip() for p in (text or "").split(","))):
        slot, sep, src = part.partition("=")
        if not sep or slot.strip() not in SLOTS or not src.strip():
            raise ValueError(f"형식: 자리=연결 (자리는 {', '.join(SLOTS)}): {part!r}")
        out[slot.strip()] = src.strip()
    return out


def parse_rot(text: str) -> dict[str, int]:
    """ "right=180,top=90" → {"right": 180, "top": 90}. 시계 방향 각도 (0 · 90 · 180 · 270)."""
    out = {}
    for part in filter(None, (p.strip() for p in (text or "").split(","))):
        slot, sep, deg = part.partition("=")
        slot, deg = slot.strip(), deg.strip()
        if not sep or slot not in SLOTS or deg not in ("0", "90", "180", "270"):
            raise ValueError(f"형식: 자리=각도 (0 · 90 · 180 · 270): {part!r}")
        out[slot] = int(deg)
    return out


def rotate(img: np.ndarray, deg: int) -> np.ndarray:
    """시계 방향으로 deg 도 돌린 화면 (카메라를 거꾸로 달았을 때)."""
    k = (deg // 90) % 4
    return np.ascontiguousarray(np.rot90(img, -k)) if k else img


def default_sources(config: dict, pairs: dict | None = None) -> dict[str, str]:
    """자리마다 기본 연결: 이 PC 짝 맞추기 → config/devices.yaml → (거치 카메라는) HP60C 번호."""
    cams = (config or {}).get("cameras") or {}
    out = {}
    for slot in SLOTS:
        loc = (pairs or {}).get(slot)
        src = f"usb@{loc}" if loc else str(cams.get(slot) or "none")
        if src == "none":
            src = HP60C_FALLBACK.get(slot, "none")
        out[slot] = src
    return out


def _read_yaml(path: Path) -> dict:
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


# ---------------- 녹화 상태 (OpenCV 없음) ----------------
@dataclass
class Recorder:
    """대기 → 녹화 ⇄ 일시정지 → 저장. writer_factory(path, fps, size) 는 write(bgr)·release() 를 가진 것."""

    out_root: Path
    fps: float
    writer_factory: object
    state: str = "idle"  # idle | rec | paused
    session: Path | None = None
    frames: int = 0
    started: float = 0.0
    rec_s: float = 0.0  # 일시정지를 뺀 녹화 시간
    _seg_t0: float = 0.0
    _writers: dict = field(default_factory=dict)
    _rows: list = field(default_factory=list)
    _pauses: list = field(default_factory=list)
    _sources: dict = field(default_factory=dict)

    def start(self, sources: dict[str, str], now: float | None = None) -> Path:
        if self.state != "idle":
            return self.session
        now = time.time() if now is None else now
        self.session = self.out_root / time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
        self.session.mkdir(parents=True, exist_ok=True)
        self.state, self.frames, self.started, self.rec_s, self._seg_t0 = "rec", 0, now, 0.0, now
        self._writers, self._rows, self._pauses, self._sources = {}, [], [], dict(sources)
        return self.session

    def toggle_pause(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        if self.state == "rec":
            self.rec_s += now - self._seg_t0
            self._pauses.append([round(now - self.started, 3), None])
            self.state = "paused"
        elif self.state == "paused":
            self._pauses[-1][1] = round(now - self.started, 3)
            self._seg_t0, self.state = now, "rec"
        return self.state

    def elapsed(self, now: float | None = None) -> float:
        now = time.time() if now is None else now
        return self.rec_s + (now - self._seg_t0 if self.state == "rec" else 0.0)

    def write(
        self, tiles: dict[str, np.ndarray | None], ages: dict[str, float], now: float | None = None
    ) -> bool:
        """녹화 중이면 자리마다 한 장씩 씀 (화면이 없는 자리는 건너뜀). 썼으면 True."""
        if self.state != "rec":
            return False
        now = time.time() if now is None else now
        for slot, bgr in tiles.items():
            if bgr is None:
                continue
            w = self._writers.get(slot)
            if w is None:
                h, wd = bgr.shape[:2]
                w = self.writer_factory(self.session / f"cam_{slot}.mp4", self.fps, (wd, h))
                self._writers[slot] = w
            w.write(bgr)
        self._rows.append(
            {
                "frame": self.frames,
                "t_s": round(now - self.started, 3),
                **{f"age_{s}": (round(ages[s], 3) if s in ages else "") for s in SLOTS},
            }
        )
        self.frames += 1
        return True

    def finish(self, now: float | None = None) -> dict | None:
        """영상을 닫고 frames.csv · meta.json 저장. 녹화한 게 없으면 None."""
        if self.state == "idle":
            return None
        now = time.time() if now is None else now
        if self.state == "paused":
            self._pauses[-1][1] = round(now - self.started, 3)
        else:
            self.rec_s += now - self._seg_t0
        for w in self._writers.values():
            w.release()
        with (self.session / "frames.csv").open("w", newline="", encoding="utf-8") as f:
            wr = csv.DictWriter(f, fieldnames=["frame", "t_s", *[f"age_{s}" for s in SLOTS]])
            wr.writeheader()
            wr.writerows(self._rows)
        meta = {
            "issue": 7,
            "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.started)),
            "fps": self.fps,
            "frames": self.frames,
            "record_s": round(self.rec_s, 2),
            "pauses_s": self._pauses,
            "sources": self._sources,
            "videos": sorted(f"cam_{s}.mp4" for s in self._writers),
        }
        (self.session / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.state = "idle"
        return {"session": self.session, **meta}


# ---------------- 버튼 (OpenCV 없음) ----------------
def buttons(
    state: str, width: int = TILE_W * 2
) -> list[tuple[str, str, tuple[int, int, int, int]]]:
    """(동작, 글자, (x0, y0, x1, y1)) — 아래 띠 안 좌표. 상태에 따라 켜진 버튼만."""
    bw, gap, y0, y1 = 200, 16, 14, BAR_H - 14
    pause_label = "▶ 계속" if state == "paused" else "Ⅱ 일시정지"
    items = [("start", "● 시작"), ("pause", pause_label), ("finish", "■ 완료·저장")]
    out = []
    for k, (act, label) in enumerate(items):
        x0 = width - (len(items) - k) * (bw + gap)
        out.append((act, label, (x0, y0, x0 + bw, y1)))
    return out


def enabled(action: str, state: str) -> bool:
    return {"start": state == "idle", "pause": state != "idle", "finish": state != "idle"}[action]


def hit(x: int, y_in_bar: int, state: str) -> str | None:
    for act, _, (x0, y0, x1, y1) in buttons(state):
        if x0 <= x <= x1 and y0 <= y_in_bar <= y1 and enabled(act, state):
            return act
    return None


# ---------------- 팔 토크 (장치 없이 테스트) ----------------
@dataclass
class ArmCtl:
    """팔 하나의 버튼: 연결 → 토크 끄기(두 번 눌러 확인) ⇄ 토크 켜기.

    connect_fn(slot) 은 app.hw.robot.SO101Arm 처럼 ok · torque_on · error · stop() ·
    torque(on) · release_stop() · close() 를 가진 것을 돌려준다.
    """

    slot: str
    connect_fn: Callable[[str], object]
    arm: object | None = None
    msg: str = ""
    confirm_until: float = 0.0

    @property
    def connected(self) -> bool:
        return self.arm is not None and bool(getattr(self.arm, "ok", False))

    def label(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        name = ARM_LABELS.get(self.slot, self.slot)
        if not self.connected:
            return f"{name} 연결"
        if self.arm.torque_on is False:
            return f"{name} 토크 켜기"
        if now < self.confirm_until:
            return f"{name} 한 번 더 = 끄기"
        return f"{name} 토크 끄기"

    def state_text(self) -> str:
        if not self.connected:
            return "연결 안 됨"
        return {True: "토크 켜짐", False: "토크 꺼짐"}.get(self.arm.torque_on, "토크 모름")

    def press(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        name = ARM_LABELS.get(self.slot, self.slot)
        if not self.connected:
            self.arm = self.connect_fn(self.slot)
            err = getattr(self.arm, "error", "") if self.arm is not None else ""
            self.msg = f"{name}: " + (self.state_text() if self.connected else f"연결 실패 {err}")
        elif self.arm.torque_on is False:
            self.arm.stop()  # 목표 = 지금 위치 → 토크를 켜도 팔이 튀지 않음
            ok = self.arm.torque(True)
            self.arm.release_stop()
            self.msg = f"{name}: " + ("토크 켜짐 (그 자리 유지)" if ok else self.arm.error)
        elif now < self.confirm_until:
            self.confirm_until = 0.0
            ok = self.arm.torque(False)
            self.msg = f"{name}: " + ("토크 꺼짐 — 손으로 움직일 수 있음" if ok else self.arm.error)
        else:
            self.confirm_until = now + CONFIRM_S
            self.msg = (
                f"{name}: 팔이 떨어집니다! 손으로 받치고 {CONFIRM_S:.0f}초 안에 한 번 더 누르세요"
            )
        return self.msg

    def close(self) -> None:
        if self.arm is not None:
            self.arm.close()  # 토크는 그대로 둔다 (SO101Arm.close)


def arm_buttons(
    n: int = len(ARM_SLOTS), width: int = TILE_W * 2
) -> list[tuple[int, int, int, int]]:
    """맨 아래 팔 줄 안 버튼 자리 (x0, y0, x1, y1). 오른쪽 정렬."""
    bw, gap, y0, y1 = 230, 16, 10, ARM_H - 10
    out = []
    for k in range(n):
        x0 = width - (n - k) * (bw + gap)
        out.append((x0, y0, x0 + bw, y1))
    return out


def arm_hit(x: int, y_in_row: int, n: int = len(ARM_SLOTS)) -> int | None:
    for k, (x0, y0, x1, y1) in enumerate(arm_buttons(n)):
        if x0 <= x <= x1 and y0 <= y_in_row <= y1:
            return k
    return None


def connect_follower(slot: str):
    """config/devices.yaml robots[slot] 의 시리얼 번호로 포트를 찾아 팔로워 연결 (사람이 버튼을 누를 때만)."""
    sys.path.insert(0, str(ROOT))
    from app.hw import robot as rb

    cfg = ((_read_yaml(DEVICES_YAML).get("robots") or {}).get(slot)) or {}
    arm = rb.SO101Arm(port="", role="follower", arm_id=cfg.get("id") or slot)
    port = rb.pick_port(rb.find_ports(), cfg.get("port"), cfg.get("serial"))
    if not port:
        arm.error = f"포트 못 찾음 (시리얼 {cfg.get('serial')}, pyserial 필요)"
        return arm
    arm.port = port
    arm.connect()
    return arm


# ---------------- 카메라 (OpenCV · 장치) ----------------
class Feed(threading.Thread):
    """카메라 한 대를 계속 읽어 마지막 화면(BGR)과 받은 시각을 들고 있음."""

    def __init__(self, slot: str, source: str, rot: int = 0):
        super().__init__(daemon=True, name=f"feed-{slot}")
        self.slot, self.source, self.rot = slot, source, rot
        self.cam, self.status, self.error = None, "연결 안 됨", ""
        self._lock, self._frame, self._t = threading.Lock(), None, 0.0
        self._halt = threading.Event()

    def open(self) -> str:
        sys.path.insert(0, str(ROOT))
        from app.hw import camera as cm
        from app.hw import usb_location as ul

        src = self.source
        if src == "none":
            return self.status
        if src.startswith("usb@"):
            cams = ul.list_cameras()
            loc = src[4:]
            # 전체 구멍 사슬(예: 4.4.4)이 딱 맞는 손목 카메라가 있으면 그것 (HP60C 3.4.4 와 줄인 위치 "4.4" 가 겹칠 때)
            full = [
                c.index
                for c in cams
                if c.ports and ul.port_text(c.ports) == loc and not is_hp60c_name(c.name)
            ]
            i = full[0] if len(full) == 1 else ul.find_index(cams, loc)
            if i is None:
                self.status, self.error = "연결 실패", f"{src} 위치에 카메라가 없습니다"
                return self.status
            name = next((c.name for c in cams if c.index == i), "")
            if is_hp60c_name(name):  # 그 구멍에 손목 카메라가 아니라 HP60C 가 꽂혀 있음
                self.status = "연결 실패"
                self.error = f"{src} 자리는 HP60C({name}) — 손목 카메라를 꽂거나 --cams 로 지정"
                return self.status
            src = f"usb:{i}"
        kind, _, num = src.partition(":")
        self.cam = cm.HP60CCamera(int(num or 0)) if kind == "hp60c" else cm.USBCamera(int(num))
        self.status = self.cam.open()
        self.error = getattr(self.cam, "error", "")
        if self.status == "연결됨":
            self.start()
        return self.status

    def run(self) -> None:
        while not self._halt.is_set():
            rgb, _ = self.cam.read()
            if rgb is None:
                time.sleep(0.01)
                continue
            with self._lock:
                self._frame, self._t = rotate(rgb[:, :, ::-1], self.rot).copy(), time.time()

    def latest(self) -> tuple[np.ndarray | None, float]:
        with self._lock:
            return self._frame, self._t

    def close(self) -> None:
        self._halt.set()
        if self.is_alive():
            self.join(timeout=1.0)
        if self.cam is not None:
            self.cam.close()


def _font(size: int):
    from PIL import ImageFont

    p = Path("C:/Windows/Fonts/malgun.ttf")
    return ImageFont.truetype(str(p), size) if p.exists() else ImageFont.load_default()


def _compose(
    feeds: dict[str, Feed], rec: Recorder, msg: str, fonts, arms: list[ArmCtl]
) -> np.ndarray:
    """2×2 미리보기 + 녹화 버튼 띠 + 팔 토크 줄 (BGR)."""
    import cv2
    from PIL import Image, ImageDraw

    canvas = np.full((TILE_H * 2 + BAR_H + ARM_H + MSG_H, TILE_W * 2, 3), 30, np.uint8)
    now = time.time()
    for k, slot in enumerate(SLOTS):
        x, y = (k % 2) * TILE_W, (k // 2) * TILE_H
        bgr, t = feeds[slot].latest() if feeds[slot].status == "연결됨" else (None, 0.0)
        if bgr is not None:
            canvas[y : y + TILE_H, x : x + TILE_W] = cv2.resize(bgr, (TILE_W, TILE_H))
        if bgr is not None and now - t > 1.0:  # 1초 넘게 새 화면이 안 옴
            cv2.rectangle(canvas, (x, y), (x + TILE_W - 1, y + TILE_H - 1), (0, 0, 255), 3)
    img = Image.fromarray(canvas[:, :, ::-1])
    d = ImageDraw.Draw(img)
    big, small = fonts
    for k, slot in enumerate(SLOTS):
        x, y = (k % 2) * TILE_W, (k // 2) * TILE_H
        f = feeds[slot]
        d.rectangle([x, y, x + 210, y + 28], fill=(0, 0, 0))
        d.text(
            (x + 6, y + 3), f"{SLOT_LABELS[slot]} · {f.source}", font=small, fill=(255, 255, 255)
        )
        if f.status != "연결됨":
            d.text(
                (x + 20, y + TILE_H // 2 - 20),
                f"{f.status}\n{f.error[:40]}",
                font=small,
                fill=(255, 120, 120),
            )
    by = TILE_H * 2
    if rec.state == "rec":
        head, color = f"● 녹화 중  {rec.elapsed():5.1f}초 · {rec.frames}장", (255, 70, 70)
    elif rec.state == "paused":
        head, color = f"Ⅱ 일시정지  {rec.elapsed():5.1f}초 · {rec.frames}장", (255, 200, 60)
    else:
        head, color = "대기", (200, 200, 200)
    d.text((16, by + 10), head, font=big, fill=color)
    d.text((16, by + BAR_H + ARM_H + 6), msg[:80], font=small, fill=(180, 220, 255))
    for act, label, (x0, y0, x1, y1) in buttons(rec.state):
        on = enabled(act, rec.state)
        d.rounded_rectangle(
            [x0, by + y0, x1, by + y1],
            radius=10,
            fill=(70, 70, 70) if on else (45, 45, 45),
            outline=(230, 230, 230) if on else (90, 90, 90),
            width=2,
        )
        d.text((x0 + 20, by + y0 + 12), label, font=big, fill=(255, 255, 255) if on else (110,) * 3)
    ay = by + BAR_H
    d.line([0, ay, TILE_W * 2, ay], fill=(70, 70, 70), width=1)
    d.text((16, ay + 4), "팔 토크 (키 1 · 2)", font=small, fill=(200, 200, 200))
    d.text(
        (180, ay + 4),
        "\n".join(f"{ARM_LABELS[a.slot]}: {a.state_text()}" for a in arms),
        font=small,
        fill=(200, 200, 200),
    )
    now = time.time()
    for a, (x0, y0, x1, y1) in zip(arms, arm_buttons(len(arms)), strict=True):
        warn = a.connected and now < a.confirm_until
        off = a.connected and a.arm.torque_on is False
        fill = (150, 40, 40) if warn else (40, 90, 50) if off else (70, 70, 70)
        d.rounded_rectangle(
            [x0, ay + y0, x1, ay + y1], radius=10, fill=fill, outline=(230,) * 3, width=2
        )
        d.text((x0 + 16, ay + y0 + 10), a.label(now), font=small, fill=(255, 255, 255))
    return np.asarray(img)[:, :, ::-1].copy()


def cmd_record(args) -> None:
    import cv2

    sources = default_sources(_read_yaml(DEVICES_YAML), _read_yaml(CAM_PAIRS))
    sources.update(parse_cams(args.cams))
    rots = parse_rot(args.rot)
    feeds = {s: Feed(s, sources[s], rots.get(s, 0)) for s in SLOTS}
    for s in ("top", "side", "left", "right"):  # USB 카메라는 한 번에 하나씩 연다 (app/hw 잠금)
        print(f"{SLOT_LABELS[s]} ({sources[s]}): {feeds[s].open()} {feeds[s].error}")

    def make_writer(path: Path, fps: float, size: tuple[int, int]):
        return cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)

    rec = Recorder(VIDEO_DIR, args.fps, make_writer)
    fonts = (_font(26), _font(18))
    win = "Thursday 4-camera recorder (#7)  -  s: start  p: pause  f: finish  q: quit"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(win, TILE_W * 2, TILE_H * 2 + BAR_H + ARM_H + MSG_H)
    arms = [ArmCtl(s, connect_follower) for s in ARM_SLOTS]  # 누르기 전에는 연결하지 않음
    state = {
        "click": None,
        "arm": None,
        "msg": "● 시작을 누르면 연결된 카메라를 모두 같이 녹화합니다",
    }

    def on_mouse(event, x, y, flags, param):
        if event != cv2.EVENT_LBUTTONDOWN:
            return
        if TILE_H * 2 <= y < TILE_H * 2 + BAR_H:
            state["click"] = hit(x, y - TILE_H * 2, rec.state)
        elif TILE_H * 2 + BAR_H <= y < TILE_H * 2 + BAR_H + ARM_H:
            state["arm"] = arm_hit(x, y - TILE_H * 2 - BAR_H, len(arms))

    cv2.setMouseCallback(win, on_mouse)
    period, next_t = 1.0 / args.fps, time.time()

    def do(action: str | None) -> None:
        if action == "start" and rec.state == "idle":
            live = [s for s in SLOTS if feeds[s].status == "연결됨"]
            path = rec.start(
                {s: sources[s] + (f" rot{rots[s]}" if rots.get(s) else "") for s in live}
            )
            miss = [SLOT_LABELS[s] for s in SLOTS if s not in live]
            state["msg"] = f"저장 폴더: {path.relative_to(ROOT)}" + (
                f" · 빠진 카메라: {', '.join(miss)}" if miss else ""
            )
        elif action == "pause" and rec.state != "idle":
            rec.toggle_pause()
        elif action == "finish" and rec.state != "idle":
            r = rec.finish()
            state["msg"] = (
                f"저장 완료: {r['session'].relative_to(ROOT)} · {r['frames']}장 · {r['record_s']}초"
            )
            print(state["msg"])

    try:
        while True:
            now = time.time()
            if now >= next_t:
                next_t = max(next_t + period, now)
                tiles, ages = {}, {}
                for s in SLOTS:
                    bgr, t = feeds[s].latest() if feeds[s].status == "연결됨" else (None, 0.0)
                    tiles[s] = bgr
                    if bgr is not None:
                        ages[s] = now - t
                rec.write(tiles, ages, now)
            cv2.imshow(win, _compose(feeds, rec, state["msg"], fonts, arms))
            key = cv2.waitKey(10) & 0xFF
            action, state["click"] = state["click"], None
            action = action or {ord("s"): "start", ord("p"): "pause", ord("f"): "finish"}.get(key)
            do(action)
            k_arm, state["arm"] = state["arm"], None
            k_arm = k_arm if k_arm is not None else {ord("1"): 0, ord("2"): 1}.get(key)
            if k_arm is not None and k_arm < len(arms):
                state["msg"] = arms[k_arm].press()
                print(state["msg"])
            if key in (ord("q"), 27) or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break
    finally:
        if rec.state != "idle":  # 창을 닫아도 녹화한 것은 저장
            r = rec.finish()
            print(f"창을 닫아 자동 저장: {r['session']} · {r['frames']}장")
        for f in feeds.values():
            f.close()
        for a in arms:
            a.close()
        cv2.destroyAllWindows()


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="소마큐브 인식 (#7)")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="카메라 4대 동시 녹화 (시작 · 일시정지 · 완료·저장)")
    r.add_argument("--fps", type=float, default=10.0, help="녹화 박자 (HP60C 는 약 12 fps)")
    r.add_argument("--cams", default="", help="자리=연결 덮어쓰기, 예: left=usb:2,top=hp60c:0")
    r.add_argument(
        "--rot", default="", help="자리=시계 방향 회전, 예: right=180 (거꾸로 단 카메라)"
    )
    args = p.parse_args(argv)
    {"record": cmd_record}[args.cmd](args)


if __name__ == "__main__":
    main()
