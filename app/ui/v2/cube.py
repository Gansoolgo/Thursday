"""한방 v2 화면에 소마 큐브 판독 결과 (#235, 한방 v2 연결 2단계).

CubeLoop   1초마다 위 카메라(색 + 깊이) · 옆 카메라(색) 마지막 화면을 판독기(CubeLive)에 넣는다.
           팔이 움직이는 중이거나 화면이 낡았으면 읽지 않고 이유만 남긴다.
           마지막 판독은 조립 흐름도 받는다 (latest → app/core/assembly, 결정 6).
SampleCube 가짜 장비(--mock): 해답 하나를 정해진 간격으로 한 조각씩 놓는 가짜 보고.
next_moves 지금 상태에서 다음에 놓을 수 있는 조각 · 자리 (이어지는 해답 수 많은 순).
next_shapes 다음 후보 1등의 칸 윗면을 위 카메라 화면 도형으로 (server.overlay_shapes 뒤에 붙음).

화면이 받는 것 (server.state_message → snapshot["cube"]):
    {"on", "reason", "age_s", "report": CubeReport.to_dict() | None, "next": [...], "log": [...]}

판독기 보정 폴더 · 색표 경로는 config/cube_live.yaml 에서 읽는다 (D-17). 기본은 저장소의 팀 공통
파일(config/cube_live/), 상대 경로는 저장소 기준. 비어 있으면 꺼진 채로 이유만 화면에 보인다.
판독기 숫자는 #228 에서 녹화로 맞춘 값 그대로 쓴다 (여기서 안 바꿈).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import yaml

from app.core import soma
from app.vision import cube_live as cl
from app.vision import cube_reader as cr

ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = ROOT / "config" / "cube_live.yaml"
# period_s: 12/16 판독을 빠르게 해서 (한 번 읽기가 0.5 초보다 훨씬 짧음) 1.0 → 0.5 초
# reader_led: 판독기 주도 조립 (docs/intent/reader-led-assembly.md, 시험용 — 기본은 꺼짐)
# 판독기 계획: 7개를 다 놓은 뒤 큐브가 이만큼 빈 판으로 읽히면 새 판으로 (초). 잠깐 잘못 읽은
# 빈 판에 다 놓은 그림이 지워지지 않게. 다 놓기 전에는 빈 판으로 읽혀도 계획을 지우지 않는다
# (12/17 실물: 판독기가 큐브를 못 봐 계획이 지워짐 — 화면은 계획대로 쌓인다).
DONE_RESET_S = 5.0
DEFAULTS = {"session": "", "colors": "", "period_s": 0.5, "max_age_s": 3.0, "reader_led": False}
LOG_KEEP = 8  # 화면에 보낼 최근 판단 수
NEXT_KEEP = 3  # 화면에 보낼 다음 후보 수


def load_config(path: Path = CONFIG_PATH) -> dict:
    """config/cube_live.yaml → 설정 (파일이 없거나 빈 칸이면 기본값)."""
    conf = dict(DEFAULTS)
    p = Path(path)
    if p.exists():
        got = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        conf.update({k: v for k, v in got.items() if k in DEFAULTS and v is not None})
    for key in ("session", "colors"):  # 상대 경로는 저장소 기준 (어느 폴더에서 켜도 같은 파일)
        raw = str(conf[key]).strip()
        conf[key] = str(ROOT / raw) if raw and not Path(raw).is_absolute() else raw
    conf["period_s"], conf["max_age_s"] = float(conf["period_s"]), float(conf["max_age_s"])
    conf["reader_led"] = conf["reader_led"] is True
    return conf


# ---------- 다음 조각 ----------
_SOLS = soma.solutions()
_INDEX: dict[tuple[str, frozenset], set[int]] = {}
_NEXT: dict[tuple[frozenset, tuple[str, ...]], list[dict]] = {}


def _ids(placed: dict) -> set[int]:
    if not _INDEX:
        for i, sol in enumerate(_SOLS):
            for p, c in sol.items():
                _INDEX.setdefault((p, c), set()).add(i)
    ids = set(range(len(_SOLS)))
    for p, c in placed.items():
        ids &= _INDEX.get((p, frozenset(c)), set())
        if not ids:
            break
    return ids


def next_moves(
    state: dict[str, frozenset], keep: int = NEXT_KEEP, *, queue: tuple[str, ...] = ()
) -> list[dict]:
    """다음에 놓을 수 있는 조각 · 자리 [{"piece", "cells", "ways"}] (해답 수 많은 순, keep 개).

    조각마다 해답이 가장 많은 자리 하나만 낸다 (같은 조각이 자리만 바꿔 줄줄이 나오지 않게).

    판독기처럼 3×3 안에서 칸 단위로 옮겨 보며 지금 상태와 맞는 해답을 찾고, 그 해답에서 아직
    안 놓은 조각 중 받침이 있는(떠 있지 않은) 자리를 센다. 칸 번호는 보고(pieces)와 같은 기준.
    """
    # 양팔이 이미 준비한 조각은 첫 조각 자리에 이어서 놓을 수 있어야 한다.
    key = (frozenset(state.items()), queue)
    if key not in _NEXT:
        filled = frozenset().union(*state.values()) if state else frozenset()
        count: dict[tuple[str, frozenset], int] = {}
        shifts = [(0, 0)] if not state else [(x, y) for x in range(-2, 3) for y in range(-2, 3)]
        for dx, dy in shifts:
            mv = {k: frozenset((x + dx, y + dy, z) for x, y, z in c) for k, c in state.items()}
            if not all(0 <= x <= 2 and 0 <= y <= 2 for c in mv.values() for x, y, _ in c):
                continue
            for i in _ids(mv):
                sol = _SOLS[i]
                if queue:
                    occupied = frozenset().union(*mv.values())
                    for piece in queue:
                        if piece not in sol or not soma.supported(sol[piece], occupied):
                            break
                        occupied |= sol[piece]
                    else:
                        cells = frozenset((x - dx, y - dy, z) for x, y, z in sol[queue[0]])
                        k = (queue[0], cells)
                        count[k] = count.get(k, 0) + 1
                    continue
                for p, c in sol.items():
                    if p in state:
                        continue
                    back = frozenset((x - dx, y - dy, z) for x, y, z in c)
                    if soma.supported(back, filled):
                        count[(p, back)] = count.get((p, back), 0) + 1
        top: dict[str, tuple[int, frozenset]] = {}
        for (p, c), n in sorted(count.items(), key=lambda kv: sorted(kv[0][1])):
            if p not in top or n > top[p][0]:
                top[p] = (n, c)
        best = sorted(top.items(), key=lambda kv: (-kv[1][0], kv[0]))
        _NEXT[key] = [
            {"piece": p[5:].upper(), "cells": sorted(map(list, c)), "ways": n} for p, (n, c) in best
        ]
    return [dict(m) for m in _NEXT[key][:keep]]


# ---------- 위 카메라 화면에 겹쳐 그리기 (PR-C) ----------
def next_shapes(
    nxt: list[dict],
    pose,
    project: Callable,
    size: tuple[int, int],
) -> list[dict]:
    """다음 후보 1등의 칸마다 윗면 네모 → 겹쳐 그리기 도형 (app/vision/overlay.py 와 같은 모양).

    {"kind": "cube", "shape": "polygon", "points": [[x, y] × 4], "state": "next",
     "piece": "P", "cell": [i, j, k], "label": "P"(가장 높은 칸 하나에만)}
    pose    큐브 (0,0,0) 칸 모서리 자리 (cr.CubePose). None 이면 그리지 않는다.
    project 작업대 점 (N, 3) mm → 위 카메라 픽셀 (N, 2) (판독기 보정 top_cam.project)
    size    위 카메라 화면 (너비, 높이) — 좌표를 0~1 비율로 바꾼다
    """
    if not nxt or pose is None:
        return []
    best = nxt[0]
    w, h = size
    s = cr.CUBE_MM
    out = []
    for i, j, k in best["cells"]:
        corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
        uv = np.array([[a * s, b * s] for a, b in corners], float)
        x, y = pose.to_table(uv[:, 0], uv[:, 1])
        px = np.asarray(project(np.c_[x, y, np.full(4, (k + 1) * s)]), float)
        if px.shape != (4, 2) or not np.all(np.isfinite(px)):
            continue  # 옮길 수 없는 칸은 그리지 않는다
        pts = [[round(float(u) / w, 4), round(float(v) / h, 4)] for u, v in px]
        out.append(
            {
                "kind": "cube",
                "shape": "polygon",
                "points": pts,
                "state": "next",
                "piece": best["piece"],
                "cell": [int(i), int(j), int(k)],
            }
        )
    if out:  # 이름은 가장 높은 칸 하나에만 (다른 칸 뒤에 가려지지 않게)
        max(out, key=lambda d: (d["cell"][2], -out.index(d)))["label"] = best["piece"]
    return out


# ---------- 실장비: 판독 스레드 ----------
STALL_S = 5.0  # 새로 읽은 화면이 이만큼 없으면 판독이 멈춘 것으로 본다


class CubeLoop:
    """판독 스레드. `start()` · `stop()` · `step_once()` · `status()`.

    frames     () → (위 색, 위 깊이, 옆 색, 받은 시각(time.time()) | None)
    make_live  () → CubeLive (처음 읽을 때 한 번). 보정 · 색표가 없으면 예외 → 꺼진 채 이유만
    period_s   읽는 주기, max_age_s 이보다 낡은 화면은 읽지 않음

    팔이 움직이는 동안에도 계속 읽는다 (12/16 사용자). 큐브 위에 팔 · 손이 보이면 판독기
    (CubeLive) 가 손으로 보고 앞 판독을 그대로 두므로, 팔이 지나간 뒤 다시 읽어 고친다.
    빈 큐브의 첫 조각은 화면 가중치로 뽑아 두고 (opening) 조립 흐름도 그 조각부터 건넨다.
    """

    def __init__(
        self,
        *,
        frames: Callable[[], tuple],
        make_live: Callable[[], object],
        period_s: float = 0.5,
        max_age_s: float = 3.0,
        wall: Callable[[], float] = time.time,
    ):
        self.frames, self.make_live = frames, make_live
        self.period_s, self.max_age_s, self.wall = period_s, max_age_s, wall
        self.live = None
        self.off: str | None = None  # 판독기를 못 만든 이유 (있으면 꺼짐)
        self.reason: str | None = "아직 읽지 않았어요"
        self.report: cl.CubeReport | None = None
        self.read_at: float | None = None  # 마지막으로 읽은 화면 시각
        self.size: tuple[int, int] | None = None  # 마지막으로 읽은 위 카메라 화면 (너비, 높이)
        self._given_base = 0  # 빈 판으로 읽힌 때까지 가져다준 조각 수 (그 뒤부터 순서를 셈)
        self._empty_since: float | None = None  # 판독기 계획: 빈 큐브로 읽히기 시작한 때
        self.running = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._opening: str | None = None  # 빈 큐브에 보여 줄 첫 조각 ("soma_x")
        self._last_opening: str | None = None  # 지난 큐브의 첫 조각 (같은 조각이 덜 뽑히게)
        # 판독 상태가 바뀔 때마다 한 줄 (사건 기록 {"type": "cube", ...}). 화면 동작은 그대로
        self.on_note: Callable[[dict], None] | None = None
        self._noted: dict | None = None
        # 판독기 주도 조립 (app/core/reader_plan.ReaderPlan, config/cube_live.yaml reader_led).
        # 있으면 점선은 이 계획의 지금 조각 하나만, 손 · 애매함과 상관없이 그대로 보인다
        self.plan = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = ev = threading.Event()
        self.running = True
        self._thread = threading.Thread(target=self._run, args=(ev,), name="cube", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        th, self._thread = self._thread, None
        if th is not None:
            th.join(timeout=5.0)
        self.running = False

    def _run(self, ev: threading.Event) -> None:
        while not ev.is_set():
            self.step_once()
            if ev.wait(self.period_s):
                break

    def step_once(self) -> None:
        """한 번 보기. 예외는 이유로 남기고 계속 돈다. 상태가 바뀌었으면 기록에 한 줄."""
        self._step()
        if self.on_note is not None:
            try:
                self._note()
            except Exception:  # 기록이 안 돼도 판독은 계속
                pass

    def snapshot(self) -> dict:
        """기록할 판독 상태: 무엇을 읽었고 화면에 무엇을 (왜 안) 보이나."""
        with self._lock:
            rep, read_at = self.report, self.read_at
        adv = self._advice(rep, read_at)
        d = rep.to_dict() if rep is not None else {}
        nxt = [m["piece"] for m in adv["next"][:3]]
        if self.off or rep is None:
            shown = "꺼짐 · 아직 못 읽음"
        elif adv.get("fixed"):
            shown = "계획 점선" if nxt else "계획 점선 없음"
        elif adv["uncertain"]:
            shown = "불확실 (자리 안 보임)"
        elif d.get("status") != "reading":
            shown = f"판독 상태 {d.get('status')} (자리 안 보임)"
        elif not nxt:
            shown = "놓을 해답 없음 (빈칸)"
        else:
            shown = "자리 보임"
        return {
            "shown": shown,
            "status": d.get("status"),
            "order": d.get("order"),
            "ambiguous": [a.get("kind") for a in d.get("ambiguous") or []],
            "new": d.get("new"),
            "ways_left": d.get("ways_left"),
            "target": adv["target"],
            "next": nxt,
            "reason": self.off or self.reason,
            **({"plan": self.plan.status()} if self.plan is not None else {}),
        }

    def _note(self) -> None:
        snap = self.snapshot()
        if snap != self._noted:
            self._noted = snap
            self.on_note(snap)

    def _step(self) -> None:
        if self.live is None and self.off is None:
            try:
                self.live = self.make_live()
            except Exception as e:  # 보정 · 색표 · 설정 없음 → 꺼진 채 이유만
                self.off = f"{e}"
        if self.live is None:
            return
        try:
            top, depth, side, t = self.frames()
            if top is None or depth is None or not t:
                self.reason = "위 카메라 화면(색 · 깊이)이 아직 안 와요"
                return
            if self.wall() - t > self.max_age_s:
                self.reason = f"위 카메라 화면이 {self.wall() - t:.0f}초째 그대로예요"
                return
            if t == self.read_at:
                return  # 같은 화면은 다시 읽지 않는다
            rep = self.live.step(top, depth, side, t)
            size = (int(top.shape[1]), int(top.shape[0]))
            with self._lock:
                self.report, self.read_at, self.reason, self.size = rep, t, None, size
                if rep.pieces and rep.status != "hand" and self._opening is not None:
                    # 첫 조각이 놓였다 — 다음 빈 큐브에서 새로 뽑는다
                    first = next(iter(rep.pieces))
                    self._last_opening, self._opening = first, None
            if not rep.pieces:  # 큐브가 비었다 → 놓은 순서를 처음부터 (12/16 사용자)
                self._given_base = len(self._given())
            if self.plan is not None:
                self._plan_step(rep)
        except Exception as e:  # 한 번 실패해도 다음 화면에서 다시
            self.reason = f"읽다 멈춤: {type(e).__name__}: {e}"

    delivery_queue: Callable[[], tuple[str, ...]] | None = None
    # 팔이 사람에게 가져다준 조각 (건넨 순서, "soma_x"). 카드의 '놓은 순서' 는 이것을 쓴다.
    given_order: Callable[[], tuple[str, ...]] | None = None

    def _given(self) -> tuple[str, ...]:
        try:
            return tuple(self.given_order()) if self.given_order else ()
        except Exception:  # 조립 흐름이 깨져도 판독은 계속
            return ()

    def given_letters(self) -> list[str] | None:
        """빈 판 이후 가져다준 조각 글자 (순서대로). 조립 흐름이 없으면 None."""
        if self.given_order is None:
            return None
        got = self._given()
        if len(got) < self._given_base:  # 조립을 새로 시작해 목록이 줄었다
            self._given_base = 0
        return [p[5:].upper() for p in got[self._given_base :]]

    def _plan_step(self, rep) -> None:
        """새 판독을 계획에 넣는다. 점선 조각이 건넨 뒤 큐브에 보이면 다음 조각으로 넘어간다.

        다 놓은 큐브를 치워 DONE_RESET_S 넘게 빈 판으로 읽히면 계획을 새로 시작한다. 다 놓기
        전에는 빈 판으로 읽혀도 지우지 않는다. 빈 큐브이고 아직 아무것도 정하지 않았으면 첫 조각을
        미리 띄운다 (집을 수 있는지는 조립 흐름이 본다).
        """
        given = set(self._given()) if self.given_order is not None else None
        self.plan.observe(rep.pieces, given)
        if rep.pieces or rep.status == "hand" or not self.plan.done():
            self._empty_since = None  # 다 놓은 뒤의 빈 판만 센다
        if rep.pieces or rep.status == "hand":
            return
        now = self.wall()
        if self._empty_since is None:
            self._empty_since = now
        if self.plan.done() and now - self._empty_since >= DONE_RESET_S:
            self.plan.reset()
        if not self.plan.placed:
            self.plan.ensure(None, queue=False)

    def _advice(self, rep, read_at) -> dict:
        if self.plan is not None:
            # 점선은 판독기 계획의 지금 조각 하나 — 손 · 애매함 · 낡은 판독과 상관없이 그대로 둔다
            # (사람은 점선대로 놓는다고 믿는다, docs/intent/reader-led-assembly.md)
            # 색칠 조각도 계획대로 (놓인 조각 = 점선 칸 그대로) — 판독 오류로 흔들리지 않게 (12/17)
            moves = self.plan.display()
            target = self.plan.on_screen()
            placed, ways = self.plan.placed_view(), self.plan.ways()
            return {
                "target": target,
                "uncertain": False,
                "next": moves,
                "fixed": True,
                "placed": placed,
                "ways": ways,
            }
        pieces = rep.pieces if rep else {}
        queue = self.delivery_queue() if self.delivery_queue else ()
        pending = tuple(dict.fromkeys(p for p in queue if p not in pieces))
        target = pending[0] if pending else None
        uncertain = (
            rep is None
            or read_at is None
            or self.wall() - read_at > self.max_age_s
            or rep.status == "hand"
            or bool(rep.ambiguous)
        )
        if rep and not uncertain:
            marks = {n.lstrip("-").rstrip("?~"): n for n in rep.order}
            uncertain = any(marks.get(p[5:].upper()) != p[5:].upper() for p in pieces)
        moves = []
        if not uncertain and rep.status == "reading":
            if target:
                # 3순위 밖이어도 실제 전달할 조각만 표시한다. 놓을 곳이 없으면 빈칸이다.
                moves = next_moves(pieces, queue=pending)
            elif not pieces and self.opening():
                # 빈 큐브: 뽑아 둔 첫 조각 하나만 보인다. 조립 흐름도 이 조각부터 건넨다
                moves = next_moves({}, queue=(self.opening(),))
            else:
                moves = next_moves(pieces)
        return {"target": target, "uncertain": uncertain, "next": moves}

    def opening(self, options: set[str] | None = None) -> str | None:
        """빈 큐브의 첫 조각 ("soma_x"). 화면 가중치로 한 번 뽑아 두고 그대로 쓴다.

        가중치 = 조각마다 가장 좋은 한 자리의 해답 수 (빈 큐브 화면 순위 next_moves 와 같음).
        상위 세 조각에서 그 수에 비례해 뽑는다 (assembly._opening_piece, 지난 첫 조각은 1/4).
        options: 팔이 지금 집을 수 있는 조각. 뽑아 둔 것이 그 안에 없으면 그 안에서 다시 뽑는다
        (화면도 그 조각으로 바뀐다). 집을 수 있는 것이 없으면 None.
        """
        from app.core.assembly import _opening_piece

        with self._lock:
            if self._opening is None or (options is not None and self._opening not in options):
                ways = {"soma_" + m["piece"].lower(): m["ways"] for m in next_moves({}, keep=7)}
                if options is not None:
                    ways = {p: n for p, n in ways.items() if p in options}
                self._opening = _opening_piece(ways, self._last_opening)
            return self._opening

    def status(self) -> dict:
        with self._lock:
            rep, read_at = self.report, self.read_at
        log = list(getattr(self.live, "log", []) or [])[-LOG_KEEP:]
        return {
            "on": self.off is None,
            "reason": self.off or self.reason,
            "age_s": None if read_at is None else round(max(0.0, self.wall() - read_at), 1),
            "report": None if rep is None else rep.to_dict(),
            **self._advice(rep, read_at),
            "given": self.given_letters(),
            "log": [text for _, text in log],
        }

    def latest(self) -> tuple[dict | None, float | None]:
        """조립 흐름이 받는 마지막 판독 (CubeReport.to_dict(), 읽은 화면 시각). 없으면 (None, None).

        조립 흐름(app/core/assembly._cube_sync)이 두뇌 tick 에서 부른다 — 화면 시각이 바뀐 것만
        새 판독으로 센다.
        """
        with self._lock:
            rep, read_at = self.report, self.read_at
        return (None, None) if rep is None else (rep.to_dict(), read_at)

    def stalled(self) -> str | None:
        """새 판독이 안 나오는 이유 (말로 할 짧은 글, 마침표 없이). 잘 읽고 있으면 None."""
        if self.off is not None:
            return "큐브 판독이 꺼져 있어요"
        if self.read_at is not None and self.wall() - self.read_at <= STALL_S:
            return None
        if (self.reason or "").startswith("위 카메라"):
            return "위 카메라 화면이 안 들어와서 큐브를 못 읽고 있어요"
        return "큐브 판독이 멈춰 있어요"  # 자세한 이유는 화면 카드(status)에

    def overlay(self) -> list[dict]:
        """위 카메라 화면에 다음 조각 자리 (도형 목록). 읽은 보고 · 큐브 자리 · 보정이 없으면 []."""
        with self._lock:
            rep, size, read_at = self.report, self.size, self.read_at
        cam = getattr(getattr(self.live, "cams", None), "top_cam", None)
        if rep is None or rep.pose is None or size is None or cam is None:
            return []
        return next_shapes(self._advice(rep, read_at)["next"][:1], rep.pose, cam.project, size)


# ---------- 가짜 장비 ----------
def build_order(sol: dict) -> list[str]:
    """받침 규칙(떠 있지 않게)을 지키는 놓는 순서 (이름순으로 골라 늘 같음)."""
    order: list[str] = []
    filled: frozenset = frozenset()
    while len(order) < len(sol):
        p = next(q for q in sorted(sol) if q not in order and soma.supported(sol[q], filled))
        order.append(p)
        filled = filled | sol[p]
    return order


class SampleCube:
    """가짜 보고: 해답 하나를 period_s 마다 한 조각씩 놓고, 다 놓으면 처음부터 (빈 큐브 포함)."""

    SAMPLE_ASK = {
        "kind": "seat",
        "say": "방금 놓은 조각이 덜 끼워진 것 같아요. 꾹 눌러 주실래요?",
        "options": [],
    }

    def __init__(self, period_s: float = 4.0, wall: Callable[[], float] = time.time):
        self.period_s, self.wall = period_s, wall
        self.t0 = wall()
        self.sol = _SOLS[0]
        self.order = build_order(self.sol)
        self.running = False

    def start(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def step_once(self) -> None:
        pass

    def overlay(self) -> list[dict]:
        return []  # 가짜 장비는 위 카메라 보정이 없어 겹쳐 그리지 않는다

    def status(self) -> dict:
        k = int((self.wall() - self.t0) // self.period_s) % (len(self.order) + 1)
        placed = self.order[:k]
        state = {p: self.sol[p] for p in placed}
        ways = cl.ways_left(state)
        rep = cl.CubeReport(
            state,
            [p[5:].upper() for p in placed],
            cr.CubePose(0.0, 0.0, 0.0),
            placed[-1] if placed else None,
            ways,
            "done" if k == len(self.order) else "reading",
            [dict(self.SAMPLE_ASK, t=self.wall())] if k == 3 else [],
        )
        return {
            "on": True,
            "reason": "가짜 장비: 정해진 순서로 한 조각씩 놓는 보기예요",
            "age_s": 0.0,
            "report": rep.to_dict(),
            "next": next_moves(state),
            "log": [f"읽음 {p[5:].upper()}" for p in placed][-LOG_KEEP:],
        }
