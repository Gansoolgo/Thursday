"""카메라 창(cam_view) → 한방: 최신 카메라 화면을 파일로 넘긴다 (#150).

카메라 하나는 프로그램 하나만 열 수 있다. 그래서 카메라는 카메라 창이 잡고,
한방은 카메라 창이 써 둔 최신 화면 파일을 읽어 판단(눈)에 쓴다.

- 쓰기: 카메라 창이 카메라마다 약 0.2초마다 `<자리>.npz` 를 덮어쓴다.
  쓰다 만 파일을 읽지 않도록 임시 파일에 다 쓴 뒤 이름을 바꾼다.
- 읽기: 파일 안의 찍은 시각으로 나이를 잰다. 기준(기본 2초, 12/04 결정)보다 오래되면 쓰지 않는다.
- 카메라 창이 꺼져 있으면 파일이 없거나 오래돼서 "카메라 화면 없음"이 된다.
- 시각은 쓴 시각이 아니라 카메라에서 화면을 받은 시각이다. 카메라가 끊겨 일꾼이
  마지막 화면만 들고 있으면, 그 화면은 다시 써도 나이가 늘어 "오래됨"이 된다.
"""

from __future__ import annotations

import math
import os
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SHARE_DIR = ROOT / "logs" / "hanbang" / "cam_share"  # Git 제외 폴더 (interfaces.md 0장)
WRITE_EVERY = 0.2  # 초. 눈은 1.5초마다 보니 이 정도면 충분
MAX_AGE = 2.0  # 초. 이보다 오래된 화면은 판단에 쓰지 않음 (한방 설정에서 바꿈)
REPLACE_TRIES, REPLACE_WAIT = 5, 0.005  # 이름 바꾸기가 막힐 때 다시 해 보는 횟수 · 간격(초)


@dataclass
class Shared:
    """읽은 결과. ok 가 아니면 rgb · depth 는 None."""

    state: str  # "ok" · "없음" · "오래됨" · "읽기 실패" · "깨짐"
    rgb: np.ndarray | None = None
    depth: np.ndarray | None = None
    age: float | None = None  # 초
    pid: int | None = None  # 쓴 프로그램 번호 (다른 카메라 창이 같은 자리를 쓰는지 볼 때)

    @property
    def ok(self) -> bool:
        return self.state == "ok"


def path_of(slot: str, folder: Path = SHARE_DIR) -> Path:
    return Path(folder) / f"{slot}.npz"


def write(
    slot: str,
    rgb: np.ndarray,
    depth: np.ndarray | None = None,
    t: float | None = None,
    folder: Path = SHARE_DIR,
) -> Path:
    """최신 화면 한 장을 덮어쓴다 (임시 파일 → 이름 바꾸기라 읽는 쪽은 늘 온전한 파일을 봄)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    dst = path_of(slot, folder)
    tmp = dst.with_name(f"{slot}.{os.getpid()}.tmp.npz")
    data = {
        "rgb": rgb,
        "t": np.float64(time.time() if t is None else t),
        "pid": np.int64(os.getpid()),
    }
    if depth is not None:
        data["depth"] = depth
    with tmp.open("wb") as f:
        np.savez(f, **data)
    # Windows 는 읽는 쪽이 파일을 연 순간 이름 바꾸기를 막는다 → 아주 잠깐 기다렸다 다시
    for i in range(REPLACE_TRIES):
        try:
            tmp.replace(dst)
            return dst
        except PermissionError:
            if i == REPLACE_TRIES - 1:
                raise
            time.sleep(REPLACE_WAIT)
    return dst


def _bad(rgb, depth, t: float) -> str | None:
    """판단에 넣을 수 없는 화면이면 이유. 괜찮으면 None."""
    if not math.isfinite(t):
        return "시각이 숫자가 아님"
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.size == 0:
        return f"색 화면 모양 {rgb.shape} {rgb.dtype}"
    if depth is not None and depth.shape != rgb.shape[:2]:
        return f"깊이 모양 {depth.shape} ≠ 색 {rgb.shape[:2]}"
    return None


def read(
    slot: str, max_age: float = MAX_AGE, now: float | None = None, folder: Path = SHARE_DIR
) -> Shared:
    """최신 화면을 읽는다. 없거나, 기준보다 오래됐거나, 읽지 못하거나, 깨졌으면 ok 가 아님.

    - "읽기 실패": 파일을 열지 못함 (이름 바꾸는 순간과 겹친 한 번 등) → 다음 차례에 다시 봄.
    - "깨짐": 열었지만 내용이 틀림 (zip 손상, 빠진 항목, 모양·자료형·시각 이상) → 계속 틀릴 수 있음.
    """
    p = path_of(slot, folder)
    if not p.exists():
        return Shared("없음")
    try:
        with np.load(p) as z:
            t = float(z["t"])
            rgb = z["rgb"]
            depth = z["depth"] if "depth" in z.files else None
            pid = int(z["pid"]) if "pid" in z.files else None
    except OSError:
        return Shared("읽기 실패")
    except (zipfile.BadZipFile, ValueError, KeyError, EOFError, TypeError):
        return Shared("깨짐")
    if _bad(rgb, depth, t):
        return Shared("깨짐", pid=pid)
    age = (time.time() if now is None else now) - t
    if age > max_age:
        return Shared("오래됨", age=age, pid=pid)
    return Shared("ok", rgb, depth, age, pid)


def note(r: Shared, max_age: float = MAX_AGE) -> str:
    """판단하지 않을 때 화면에 보일 한 줄."""
    if r.state == "오래됨":
        return f"카메라 화면 없음 — 카메라 창 화면이 {r.age:.1f}초 지남 (기준 {max_age:g}초)"
    if r.state == "읽기 실패":
        return "카메라 화면 없음 — 화면 파일을 읽지 못함 (다음 차례에 다시 봄)"
    if r.state == "깨짐":
        return "카메라 화면 없음 — 화면 파일 내용이 틀림 (카메라 창을 다시 켜 주세요)"
    return "카메라 화면 없음 — 카메라 창(📺 카메라 크게 보기)을 켜 주세요"


def must_stop(r: Shared, arm_busy: bool) -> bool:
    """화면이 없어 손을 볼 수 없는데 팔이 움직이는 중이면 True (팔을 세워야 함).

    "읽기 실패"는 이름 바꾸는 순간과 겹친 한 번이라 세우지 않고 다음 차례에 다시 본다.
    """
    return arm_busy and not r.ok and r.state != "읽기 실패"


def others(
    slots, max_age: float = MAX_AGE, now: float | None = None, folder: Path = SHARE_DIR
) -> list[str]:
    """다른 카메라 창(다른 프로그램)이 지금 쓰고 있는 자리들 (둘이 같은 자리를 쓰면 섞임)."""
    me = os.getpid()
    out = []
    for slot in slots:
        r = read(slot, max_age, now, folder)
        if r.ok and r.pid is not None and r.pid != me:
            out.append(slot)
    return out


def clear(slots, folder: Path = SHARE_DIR) -> list[Path]:
    """공유 파일과 남은 임시 파일을 지운다. 지우지 못한 파일 목록을 돌려준다.

    카메라 창을 닫을 때 (한방이 2초 기다리지 않고 바로 '없음'을 알게),
    그리고 켤 때 (지난번 강제 종료로 남은 파일 정리) 부른다.
    """
    folder = Path(folder)
    left = []
    for slot in slots:
        targets = [path_of(slot, folder), *folder.glob(f"{slot}.*.tmp.npz")]
        for f in targets:
            for i in range(REPLACE_TRIES):  # Windows: 한방이 읽는 순간이면 지우기가 막힘
                try:
                    f.unlink(missing_ok=True)
                    break
                except PermissionError:
                    if i == REPLACE_TRIES - 1:
                        left.append(f)
                    else:
                        time.sleep(REPLACE_WAIT)
    return left


class Sharer(threading.Thread):
    """카메라 창 안에서 돌며, 일꾼들이 들고 있는 최신 화면을 주기적으로 파일에 쓴다."""

    def __init__(self, workers: dict, every: float = WRITE_EVERY, folder: Path = SHARE_DIR):
        super().__init__(daemon=True, name="frame-share")
        self.workers, self.every, self.folder = workers, every, Path(folder)
        self._halt = threading.Event()  # Thread 안의 같은 이름과 겹치지 않게
        self.errors = 0
        self._seen: dict = {}  # 자리 → (화면 id, 처음 본 시각). 받은 시각을 모르는 일꾼용

    def _got_at(self, slot: str, w, rgb) -> float:
        """화면을 카메라에서 받은 시각. 쓰는 시각을 찍으면 멈춘 화면이 늘 최신으로 보인다."""
        t = getattr(w, "t", None)  # dv.CamWorker 는 받을 때마다 t 를 적는다
        if t:
            return float(t)
        old = self._seen.get(slot)
        if old and old[0] == id(rgb):  # 같은 화면 → 처음 본 시각 그대로
            return old[1]
        now = time.time()
        self._seen[slot] = (id(rgb), now)
        return now

    def once(self) -> int:
        """한 바퀴: 화면이 있는 카메라만 쓴다. 쓴 개수."""
        n = 0
        for slot, w in list(self.workers.items()):
            if self._halt.is_set():  # 멈춘 뒤에는 쓰지 않음 (닫을 때 지운 파일이 다시 생기지 않게)
                break
            rgb, depth = w.latest()
            if rgb is None:
                continue
            try:
                write(slot, rgb, depth, t=self._got_at(slot, w, rgb), folder=self.folder)
                n += 1
            except OSError:  # 디스크 문제로 한 장 못 써도 창은 계속
                self.errors += 1
        return n

    def run(self) -> None:
        while not self._halt.is_set():
            self.once()
            self._halt.wait(self.every)

    def stop(self) -> None:
        self._halt.set()
