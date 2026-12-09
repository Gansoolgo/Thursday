"""화면(Chrome)이 보낸 마이크 소리를 귀에게 건넨다 (작업 3.4, voice.mic_source: browser).

v1 은 브라우저 녹음(st.audio_input)이라 Chrome 의 잡음 제거 · 자동 음량이 켜진 소리를 받았다.
v2 귀도 같은 소리를 받도록, 화면이 WebSocket `/ws/mic` 로 16 kHz · 16비트 · 모노 PCM 을 보내면
`push()` 로 쌓고, 귀 스레드는 `open_microphone` 과 같은 모양으로 읽는다
(`with mic(...) as s: s.read(n)`).

- 소리가 안 오면 read 는 잠깐 기다린 뒤 무음을 돌려준다 (귀가 멈추지 않고 정지 · 끄기를 볼 수 있게).
- 너무 많이 쌓이면(MAX_BUFFER_S) 옛 소리를 버리고 overflowed=True 를 알린다 (귀가 말 조각을 버린다).
- 음성 원본은 저장하지 않는다.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager

SAMPLE_RATE = 16_000
MAX_BUFFER_S = 2.0  # 이보다 많이 밀리면 옛 소리를 버린다
WAIT_S = 0.25  # read 가 소리를 기다리는 가장 긴 시간
FRESH_S = 1.0  # 이 시간 안에 소리가 왔으면 "화면 마이크 연결됨"


class BrowserMic:
    """화면이 보낸 PCM 을 쌓아 두는 곳. 스레드 안전."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, clock=time.monotonic):
        self.sample_rate = sample_rate
        self._clock = clock
        self._buf = bytearray()
        self._cond = threading.Condition()
        self._overflow = False
        self.last_push: float | None = None
        self.senders = 0  # 지금 소리를 보내는 화면 수

    # ---------- 서버 쪽 ----------
    def push(self, data: bytes) -> None:
        if len(data) % 2:
            raise ValueError("16비트 소리라 바이트 수가 짝수여야 합니다")
        limit = int(MAX_BUFFER_S * self.sample_rate) * 2
        with self._cond:
            self._buf += data
            if len(self._buf) > limit:
                del self._buf[: len(self._buf) - limit]
                self._overflow = True
            self.last_push = self._clock()
            self._cond.notify_all()

    def connected(self) -> bool:
        return self.last_push is not None and self._clock() - self.last_push <= FRESH_S

    # ---------- 귀 쪽 (open_microphone 과 같은 모양) ----------
    def read(self, n: int) -> tuple[bytes, bool]:
        need = n * 2
        with self._cond:
            self._cond.wait_for(lambda: len(self._buf) >= need, timeout=WAIT_S)
            if len(self._buf) < need:
                return bytes(need), False  # 소리가 안 온다 — 무음
            data = bytes(self._buf[:need])
            del self._buf[:need]
            overflow, self._overflow = self._overflow, False
            return data, overflow

    @property
    def read_available(self) -> int:
        with self._cond:
            return len(self._buf) // 2

    def clear(self) -> None:
        with self._cond:
            self._buf.clear()
            self._overflow = False

    @contextmanager
    def __call__(self, device, sample_rate, block_size):
        """VoiceLoop 의 open_mic 자리. device 는 쓰지 않는다 (화면이 고른 마이크)."""
        if sample_rate != self.sample_rate:
            raise ValueError(f"화면 마이크는 {self.sample_rate} Hz 만 됩니다: {sample_rate}")
        self.clear()
        yield self
