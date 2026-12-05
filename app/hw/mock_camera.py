"""한방 v2 용 가짜 카메라 — 실제 `camera.USBCamera` 와 같은 이름 · 같은 반환 모양.

`read()` 는 부를 때마다 조금씩 움직이는 무늬를 돌려줘서 화면이 멈춘 것이 아님을 알 수 있다.
numpy 만 쓰고, 카메라 장치에는 접근하지 않는다.
"""

from __future__ import annotations

import numpy as np


class MockCamera:
    def __init__(
        self,
        index: int = 0,
        kind: str = "usb",
        width: int = 640,
        height: int = 480,
        *,
        fail_open: bool = False,
    ):
        self.index, self.kind, self.width, self.height = index, kind, width, height
        self.fail_open = fail_open
        self.status, self.error = "연결 안 됨", ""
        self._tick = 0  # read() 부른 횟수 — 무늬가 움직이는 양
        self._frame: np.ndarray | None = None  # set_frame 으로 정한 그림

    def open(self) -> str:
        if self.fail_open:
            self.status, self.error = "연결 실패", f"가짜 카메라 {self.index} 번을 열 수 없습니다"
            return self.status
        self.status, self.error = "연결됨", ""
        return self.status

    def read(self) -> tuple[np.ndarray | None, None]:
        """(컬러 RGB uint8 (height, width, 3), None). 연결 안 됐으면 (None, None)."""
        if self.status != "연결됨":
            return None, None
        if self._frame is not None:
            return self._frame.copy(), None
        self._tick += 1
        shape = (self.height, self.width)
        x = (np.arange(self.width, dtype=np.int32)[None, :] + 4 * self._tick) % 256
        y = (np.arange(self.height, dtype=np.int32)[:, None] + 2 * self._tick) % 256
        rgb = np.stack(
            [np.broadcast_to(x, shape), np.broadcast_to(y, shape), (x + y) // 2], axis=-1
        ).astype(np.uint8)
        return rgb, None

    def set_frame(self, rgb: np.ndarray) -> None:
        """다음 read() 부터 이 그림을 돌려준다 (테스트용)."""
        self._frame = np.asarray(rgb, dtype=np.uint8).copy()

    def close(self) -> None:
        self.status = "연결 안 됨"
