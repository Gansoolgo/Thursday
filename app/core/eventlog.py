"""한방 v2 사건 기록 (작업 1.5).

두뇌가 남기는 진행 줄 · 사건 · 모터 온도를 한 곳에 모으고,
중요한 것만 · 전체 · 그래프 자료를 꺼내 준다.

v1 (`app/ui/pages_auto.py` 의 `_add` · `_event`) 과 같은 모양을 써서 v1 세션 기록과 비교할 수 있다.
UI 라이브러리를 import 하지 않는다. 음성 원본 · 이미지는 받지도 쓰지도 않는다.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path

# 진행 줄 종류 k: hear 듣기 · plan 계획 · gate 안전 · ask 확인 · act 실행 · say 결과 · see 봄

# res → (한국어 분류 kind, 중요 여부 important). 표에 없는 값은 (None, False).
_RES_KIND: dict[str, tuple[str, bool]] = {
    "OK": ("완료", True),
    "HOLD": ("보류", True),
    "FAILED": ("보류", True),
    "UNAVAILABLE": ("보류", True),
    "ESTOP": ("정지", True),
    "STOPPED": ("정지", True),
    "REJECT": ("거절", True),
}

_STAGES = ("asr", "plan", "gate", "motion")


class EventLog:
    """진행 줄 · 사건 · 온도를 메모리에 쌓고, log_dir 가 있으면 jsonl 로도 덧붙인다."""

    def __init__(self, log_dir: Path | None = None, clock=time.time, temp_points: int = 1800):
        self._log_dir = Path(log_dir) if log_dir is not None else None
        self._clock = clock
        self._temp_points = temp_points
        self._t0 = clock()
        self._lock = threading.Lock()
        self._steps: list[dict] = []
        self._events: list[dict] = []
        self._temps: dict[str, deque] = {}
        self._fsm = "IDLE"
        self.write_error: str | None = None

    @property
    def log_dir(self) -> Path | None:
        """파일로 덧붙이는 폴더 (None 이면 메모리에만)."""
        return self._log_dir

    @property
    def fsm(self) -> str:
        """마지막 진행 줄의 상태 (처음엔 "IDLE")."""
        with self._lock:
            return self._fsm

    def step(self, k: str, f: str, t: str, ms: int | float | None = None, **kw) -> dict:
        """진행 줄을 만들어 넣고 돌려준다. fsm 을 f 로 바꾼다."""
        with self._lock:
            row = {"at": round(self._clock() - self._t0, 1), "k": k, "f": f, "t": t, "ms": ms, **kw}
            self._fsm = f
            self._steps.append(row)
            self._write({"type": "step", **row})
            return row

    def event(self, label: str, res: str, lat: dict, asked: int = 0) -> dict:
        """사건을 만들어 넣고 돌려준다."""
        lat = dict(lat)
        if lat.get("motion") is not None:
            total = sum(v for v in lat.values() if v is not None)
        else:
            total = None
        kind, important = _RES_KIND.get(res, (None, False))
        with self._lock:
            row = {
                "t": time.strftime("%H:%M:%S", time.localtime(self._clock())),
                "label": label,
                "res": res,
                "lat": lat,
                "total": total,
                "asked": asked,
                "important": important,
                "kind": kind,
            }
            self._events.append(row)
            self._write({"type": "event", **row})
            return row

    def steps(self, last: int | None = None) -> list[dict]:
        """진행 줄 전체, 또는 마지막 last 개."""
        with self._lock:
            rows = list(self._steps)
        if last is None:
            return rows
        return rows[-last:] if last > 0 else []

    def events(self, important_only: bool = False) -> list[dict]:
        """사건 전체, 또는 중요한 것만."""
        with self._lock:
            rows = list(self._events)
        return [e for e in rows if e["important"]] if important_only else rows

    def stage_times(self) -> list[dict]:
        """사건마다 단계별 걸린 시간 (그래프 1)."""
        with self._lock:
            rows = list(self._events)
        return [{"label": e["label"], **{s: e["lat"].get(s) for s in _STAGES}} for e in rows]

    def add_temps(self, slot: str, temps_c: list[float | None], t: float | None = None) -> None:
        """팔 자리(slot)의 모터 온도를 쌓는다. 자리마다 temp_points 개까지, 오래된 것부터 버린다.

        t 를 안 주면 clock() 값을 쓴다. 온도는 파일에 쓰지 않는다.
        """
        known = [x for x in temps_c if x is not None]
        point = {
            "t": self._clock() if t is None else t,
            "max": max(known) if known else None,
            "temps": list(temps_c),
        }
        with self._lock:
            buf = self._temps.get(slot)
            if buf is None:
                buf = self._temps[slot] = deque(maxlen=self._temp_points)
            buf.append(point)

    def temps(self) -> dict[str, list[dict]]:
        """팔 자리 → 쌓인 온도 목록 (그래프 2)."""
        with self._lock:
            return {slot: list(buf) for slot, buf in self._temps.items()}

    def _write(self, record: dict) -> None:
        """jsonl 한 줄 덧붙임. 호출하는 쪽이 잠금을 쥐고 있어야 한다. 실패해도 멈추지 않는다."""
        if self._log_dir is None:
            return
        try:
            self._log_dir.mkdir(parents=True, exist_ok=True)
            day = time.strftime("%Y-%m-%d", time.localtime(self._clock()))
            # JSON 으로 못 바꾸는 값(set · 객체)은 글자로 — 기록 때문에 두뇌가 멈추지 않게
            line = json.dumps(record, ensure_ascii=False, default=str)
            with (self._log_dir / f"{day}.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError as exc:
            self.write_error = str(exc)
