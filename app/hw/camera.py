"""카메라 실제 연결 — Issue #68 (카메라 영역: 박휘성 리뷰).

- 손목 카메라 · 일반 USB 카메라: OpenCV (컬러만)
- HP60C 깊이 카메라: spikes/hp60c 의 bridge(hp60c_bridge.exe)가 쓰는 공유 메모리를 읽어
  컬러 + 깊이(mm)
  (reader 는 spikes/hp60c/hp60c_reader.py 를 옮긴 것. SDK · bridge 빌드는 그 README 참고)
카메라가 없거나 bridge 가 꺼져 있으면 예외 대신 상태 문장으로 알린다.

쓰기 (사람이 확인할 때):
    python -m app.hw.camera            # 열리는 카메라 번호 찾기
"""

from __future__ import annotations

import mmap
import struct
import sys
import threading
import time

import numpy as np

# USB 카메라를 열고 닫는 일은 한 번에 하나만.
# Windows DirectShow 는 여러 스레드가 동시에 VideoCapture 를 열면 프로세스가 통째로 죽는다
# (0xC0000374 힙 손상, 11-30 재현: 스레드 3개가 동시에 list_usb_cameras → 한방 꺼짐).
# 이미 연 카메라에서 읽는 것(read)은 동시에 해도 괜찮아서 잠그지 않는다.
# RLock: list_usb_cameras 가 잡은 채로 open · close 를 부름.
_OPEN_LOCK = threading.RLock()

# ---------------- HP60C (공유 메모리, spikes/hp60c/hp60c_reader.py 와 같은 배치) ----------------
SHM_NAME = "Local\\hp60c_frames"
SHM_MAGIC = 0x48503630
HEADER_SIZE = 64
MAX_RGB_SIZE = 1920 * 1080 * 3
MAX_DEPTH_SIZE = 640 * 480 * 2
SHM_TOTAL = HEADER_SIZE + MAX_RGB_SIZE + MAX_DEPTH_SIZE


def shm_name(index: int = 0) -> str:
    """bridge_win.cpp 의 shmNameFor() 와 같은 규칙 (#37).

    0번은 1대일 때와 같은 이름, 1번부터 _번호."""
    return SHM_NAME if index == 0 else f"{SHM_NAME}_{index}"


DEPTH_STUCK_S = 0.3  # 새 사진이 오는데 깊이가 이보다 오래 그대로면 낡은 깊이 (약 9장)


class HP60CCamera:
    """index: bridge 의 카메라 번호. 번호는 bridge 의 포트 표(hp60c_ports.txt)로 고정한다
    (권장: 0번 = 상단, 1번 = 측면. spikes/hp60c/README.md "카메라 2대")."""

    kind = "hp60c"

    def __init__(self, index: int = 0):
        self.index = index
        self.buf = None
        self.status, self.error = "연결 안 됨", ""
        # bridge 가 마지막으로 쓴 프레임의 쓰기 순번. bridge 가 멈추면 같은 프레임이 계속 읽히는데
        # 이 값이 안 바뀐다 → 일꾼이 "새 프레임이 아님"을 알아본다 (작업 4.8 리뷰 R3-F1)
        self.frame_seq: int | None = None
        # 연결한 순간 공유 메모리에 남아 있던 프레임의 순번. 일꾼이 이 순번의 화면은 새 것으로
        # 치지 않는다 (bridge 가 멈춘 채 다시 연결해도 낡은 화면이 신선해지지 않게, R3 재검토)
        self.initial_seq: int | None = None
        self._depth: np.ndarray | None = None  # 마지막으로 바뀐 깊이
        self._depth_t = self._frame_t = 0.0  # 그 깊이 · 새 프레임을 처음 본 시각 (monotonic)

    def open(self, wait_s: float = 1.0) -> str:
        if sys.platform != "win32":
            self.status, self.error = "연결 실패", "HP60C bridge 는 Windows 용입니다"
            return self.status
        self.buf = mmap.mmap(-1, SHM_TOTAL, tagname=shm_name(self.index), access=mmap.ACCESS_READ)
        deadline = time.monotonic() + wait_s
        while struct.unpack_from("<I", self.buf, 0)[0] != SHM_MAGIC:
            if time.monotonic() > deadline:
                self.close()
                self.status = "연결 실패"
                self.error = (
                    f"{self.index}번 카메라 프레임이 없습니다. "
                    "C:\\hp60c\\bridge\\hp60c_bridge.exe 를 먼저 켜고, "
                    f"bridge 창에 cam{self.index} 이 열렸는지 확인하세요 "
                    "(spikes/hp60c/README.md)"
                )
                return self.status
            time.sleep(0.05)
        self.initial_seq = struct.unpack_from("<I", self.buf, 28)[0]
        self.status, self.error = "연결됨", ""
        return self.status

    def read(self) -> tuple[np.ndarray | None, np.ndarray | None]:
        """(컬러 RGB uint8, 깊이 mm uint16). 섞인 프레임은 쓰기 순번(seqlock)으로 거른다."""
        if self.buf is None:
            return None, None
        for _ in range(50):
            s1 = struct.unpack_from("<I", self.buf, 28)[0]
            if s1 & 1:
                time.sleep(0.001)
                continue
            rgb_w, rgb_h, _ = struct.unpack_from("<III", self.buf, 4)
            d_w, d_h, _ = struct.unpack_from("<III", self.buf, 16)
            rgb_ready, depth_ready = struct.unpack_from("<II", self.buf, 48)
            bgr = depth = None
            if rgb_ready and rgb_w and rgb_h:
                bgr = (
                    np.frombuffer(self.buf, np.uint8, rgb_w * rgb_h * 3, HEADER_SIZE)
                    .reshape(rgb_h, rgb_w, 3)
                    .copy()
                )
            if depth_ready and d_w and d_h:
                depth = (
                    np.frombuffer(self.buf, np.uint16, d_w * d_h, HEADER_SIZE + MAX_RGB_SIZE)
                    .reshape(d_h, d_w)
                    .copy()
                )
            if struct.unpack_from("<I", self.buf, 28)[0] == s1:
                new = s1 != self.frame_seq
                self.frame_seq = s1
                if self._depth_stuck(depth, new):
                    depth = None
                return (bgr[:, :, ::-1].copy() if bgr is not None else None), depth
        return None, None

    def _depth_stuck(self, depth: np.ndarray | None, new_frame: bool) -> bool:
        """컬러는 새로 오는데 깊이만 DEPTH_STUCK_S 넘게 그대로인가.

        bridge 는 깊이가 안 온 때 앞 깊이를 공유 메모리에 남겨 둔다. 그 깊이를 지금 사진과 같이 쓰면
        치운 조각 · 지나간 팔의 높이를 읽는다. 센서 잡음이 있어 새 깊이가 앞 것과 똑같을 수는 없다.
        """
        if new_frame:
            self._frame_t = time.monotonic()
        if depth is None or self._depth is None or not np.array_equal(depth, self._depth):
            self._depth, self._depth_t = depth, self._frame_t
            return False
        return self._frame_t - self._depth_t > DEPTH_STUCK_S

    def close(self) -> None:
        self._depth = None
        if self.buf is not None:
            self.buf.close()
            self.buf = None
        self.status = "연결 안 됨"


# ---------------- USB 카메라 (OpenCV) ----------------
class USBCamera:
    kind = "usb"

    def __init__(self, index: int, width: int = 640, height: int = 480):
        self.index, self.width, self.height = index, width, height
        self.cap = None
        self.status, self.error = "연결 안 됨", ""

    def open(self) -> str:
        try:
            import cv2
        except ImportError:
            self.status, self.error = (
                "연결 실패",
                "opencv 가 없습니다 (pip install opencv-python-headless)",
            )
            return self.status
        with _OPEN_LOCK:  # 동시에 열면 프로세스가 죽음 (위 _OPEN_LOCK 설명)
            return self._open(cv2)

    def _open(self, cv2) -> str:
        backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
        cap = cv2.VideoCapture(self.index, backend)
        if not cap.isOpened():
            cap.release()
            self.status, self.error = "연결 실패", f"카메라 {self.index} 번을 열 수 없습니다"
            return self.status
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        # MJPG(압축) 요청 — 기본 YUY2 는 손목 카메라 2대 + HP60C 가 한 허브일 때 대역폭이 모자라
        # 1 fps 로 떨어지거나 2대째가 멈춤 (#94, 11-30 측정: YUY2 1.0 fps → MJPG 25.6 fps).
        # 크기를 정한 뒤에 해야 적용된다. 못 하는 카메라는 기본 형식 그대로.
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        ok, _ = cap.read()
        if not ok:
            cap.release()
            self.status, self.error = "연결 실패", f"카메라 {self.index} 번 화면이 오지 않습니다"
            return self.status
        self.cap, self.status, self.error = cap, "연결됨", ""
        return self.status

    def read(self) -> tuple[np.ndarray | None, None]:
        if self.cap is None:
            return None, None
        ok, bgr = self.cap.read()
        return (bgr[:, :, ::-1].copy() if ok else None), None

    def close(self) -> None:
        if self.cap is not None:
            with _OPEN_LOCK:
                self.cap.release()
            self.cap = None
        self.status = "연결 안 됨"


def list_usb_cameras(max_index: int = 6) -> list[int]:
    """열리는 USB 카메라 번호 목록 (조금 걸림).

    찾는 동안 다른 스레드는 카메라를 열지 않고 기다린다 (_OPEN_LOCK).
    """
    found = []
    with _OPEN_LOCK:
        for i in range(max_index):
            c = USBCamera(i)
            if c.open() == "연결됨":
                found.append(i)
            c.close()
    return found


def depth_to_rgb(depth: np.ndarray, near_mm: int = 200, far_mm: int = 1200) -> np.ndarray:
    """깊이(mm) → 보기 좋은 색 그림 (가까울수록 밝음, 0 = 측정 안 됨은 검정)."""
    d = depth.astype(np.float32)
    v = np.clip((far_mm - d) / (far_mm - near_mm), 0, 1)
    v[depth == 0] = 0
    g = (v * 255).astype(np.uint8)
    return np.stack([g, (g * 0.7).astype(np.uint8), 255 - g], axis=-1) * (depth[..., None] > 0)


if __name__ == "__main__":
    print("열리는 USB 카메라:", list_usb_cameras() or "없음")
    h = HP60CCamera()
    print("HP60C:", h.open(), h.error)
    h.close()
