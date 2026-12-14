"""팔 움직임 기록 — 보낸 명령 · 실제 관절값 · 모터 부하를 시간 순서로 (motion-날짜.jsonl).

logs/hanbang2/motion-YYYY-MM-DD.jsonl. 팔이 튄 까닭을 나중에 보려고 둔다 (12/11: Z 조각 집다
팔꿈치 부하 89% 로 정지). 한 줄에 하나:
  {"t": "14:01:58.123", "ts": 1796965318.123, "arm": "follower_1", "ev": EV, ...}
  EV = "move"  저속 이동 시작 (from 지금 관절 · to 목표 · speed · n 걸음 수)
       "step"  이동 한 걸음 명령 (i · cmd · late_ms 예정보다 늦게 보낸 ms · gap_ms 앞 걸음과 사이)
       "end"   이동 끝 (result · ms 걸린 시간)
       "teleop" 원격조작 한 박자 명령 (cmd)
       "stop"  정지 (hold 그 자리 목표, 없으면 null · skip 위치를 못 믿어 목표를 안 쓴 모터)
       "pos"   허브 일꾼이 읽은 실제 관절값 (q) — 0.3° 넘게 바뀔 때만
       "motors" 모터 부하 · 온도 (load · temp, 허브 일꾼이 temp 주기마다)
관절 순서: 어깨 돌림 · 어깨 들기 · 팔꿈치 · 손목 굽힘 · 손목 돌림 (도) · 집게 (%).

write 는 메모리에 한 줄을 넣기만 하고, 따로 도는 기록 스레드가 FLUSH_S 마다 파일에 내보낸다 —
팔을 움직이는 스레드 · 정지(stop)가 디스크를 기다리지 않게 (Codex R-F1: 정지 경로에 파일 쓰기 없음).
기록이 실패해도 팔 동작에는 영향이 없다 (예외를 삼킨다). 디스크가 오래 막히면 MAX_BUF 줄을 넘는
옛 줄은 버린다 (메모리가 끝없이 늘지 않게).
"""

from __future__ import annotations

import atexit
import json
import threading
import time
from pathlib import Path

FLUSH_S = 0.5
MAX_BUF = 50_000  # 아직 못 쓴 줄이 이보다 많으면 옛 줄부터 버린다


def _r(v, nd: int = 1):
    """숫자 · 숫자 목록을 반올림 (기록 크기를 줄임). 못 바꾸면 그대로."""
    try:
        if isinstance(v, (list, tuple)):
            return [round(float(x), nd) for x in v]
        return round(float(v), nd)
    except (TypeError, ValueError):
        return v


class MotionLog:
    """팔 움직임 기록기 (스레드 안전). log_dir/motion-YYYY-MM-DD.jsonl 에 덧붙인다."""

    def __init__(self, log_dir: Path | str, clock=time.time):
        self.log_dir = Path(log_dir)
        self.clock = clock
        self._lock = threading.Lock()
        self._buf: list[str] = []
        self._flushed = clock()
        self._writer: threading.Thread | None = None
        # 버퍼를 꺼내 파일에 쓰는 동안 잡는다 — 종료 flush 가 쓰는 묶음을 기다리게 (Codex R-NEW)
        self._io = threading.Lock()
        # 프로그램이 끝날 때 남은 줄도 쓴다 (기록 스레드는 데몬이라 끝날 때 기다려 주지 않음)
        atexit.register(self.flush)

    def write(self, arm: str | None, ev: str, **fields) -> None:
        try:
            now = self.clock()
            rec = {
                "t": time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}",
                "ts": round(now, 3),
                "arm": arm,
                "ev": ev,
            }
            rec.update({k: _r(v) if k in _ROUND else v for k, v in fields.items()})
            line = json.dumps(rec, ensure_ascii=False, default=str)
            with self._lock:  # 메모리에 넣기만 한다 (디스크는 기록 스레드가)
                self._buf.append(line)
                if len(self._buf) > MAX_BUF:
                    del self._buf[: len(self._buf) - MAX_BUF]
                if self._writer is None:
                    self._writer = threading.Thread(
                        target=self._run, name="motion-log", daemon=True
                    )
                    self._writer.start()
        except Exception:  # 기록 때문에 팔 동작이 멈추지 않게
            pass

    def _run(self) -> None:
        """기록 스레드: FLUSH_S 마다 모인 줄을 파일에 쓴다."""
        while True:
            time.sleep(FLUSH_S)
            try:
                self.flush()
            except Exception:
                pass

    def flush(self) -> None:
        with self._io:  # 다른 flush(기록 스레드)가 쓰는 중이면 끝날 때까지 기다린다
            self._flush_locked()

    def _flush_locked(self) -> None:
        with self._lock:
            lines, self._buf = self._buf, []
            self._flushed = self.clock()
        if not lines:
            return
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            day = time.strftime("%Y-%m-%d", time.localtime(self._flushed))
            with (self.log_dir / f"motion-{day}.jsonl").open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        except OSError:
            pass


_ROUND = {"from", "to", "cmd", "q", "hold", "load", "temp", "late_ms", "gap_ms", "ms", "speed"}


def log(arm_obj, ev: str, **fields) -> None:
    """팔 객체에 기록기가 붙어 있으면 (motion_log) 한 줄 남긴다. 없으면 아무것도 안 한다."""
    m = getattr(arm_obj, "motion_log", None)
    if m is None:
        return
    try:
        m.write(getattr(arm_obj, "arm_id", None), ev, **fields)
    except Exception:  # 기록기가 깨져도 팔 동작은 그대로
        pass
