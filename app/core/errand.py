"""맡긴 정리 (시나리오 F1 — 계획 docs/plan/proposals/2026-12-09_scenario-1-2.md 1-3 · 2-3).

"다녀올게, 정리해 둬" 처럼 정리 말과 떠난다는 말이 같이 오면, 묻지 않고 맡은 일로 적어 둔다.
두뇌가 tick 마다 조건(손 없음 · 작업대가 멈춤 등)을 보고 한 번에 한 단계씩 정리하고,
결과를 여기 모아 사람이 돌아오면 한 번 말한다. 팔을 움직이는 일은 하지 않는다 (두뇌 몫).

자동 정리 (auto_tidy_s, 12/11 결정): 칸 밖 조각이 놓이고 손이 없으면 사람이 맡기지 않아도 같은 길로
정리한다 (Errand.auto). 언제 시작할지 · 어느 조각을 그대로 둘지는 TidyWatch 가 센다.

12/10 사용자 결정: 정리 말 + 떠난다는 말이 같이 있어야 맡김 · 유효 10분 ·
정리 중 손 때문에 멈췄다 빠지면 남은 정리를 이어 간다.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

ERRAND_TTL_S = 600.0  # 맡김 유효 시간 (12/10 사용자 결정: 10분)

ERRAND_TRIES = 3  # 한 조각 시작이 이만큼 막히면 (손 · 작업대 움직임 등) 그 조각은 이번에 뺀다
# 떠난다는 말 (띄어쓰기는 없앤 모양으로 비교한다)
AWAY_WORDS = (
    "다녀올게",
    "다녀오겠",
    "갔다올게",
    "갔다오겠",
    "나갔다올게",
    "금방올게",
    "곧올게",
    "자리비울게",
    "자리좀비울게",
    "나갈게",
    "나가볼게",
    "밥먹고올게",
    "쉬고올게",
)

# 결과를 말할 때 "그대로 뒀어요" 에서 빼는 까닭 (사람이 일부러 둔 것 · 로봇이 쥔 것)
QUIET_SKIPS = ("전달 칸", "팔이 쥐고 있음")
# 정리 계산이 아무것도 옮기지 못한 까닭 중 돌아온 사람에게 알릴 것 (optimize_layout._no_move)
BLOCK_NOTES = ("빈 수납칸이 모자라요", "지금은 정리할 수 없어요")
# 작업대가 멈췄다고 보는 조각 자리 · 방향 차이 (조립 흐름이 "옮김" 으로 보는 5mm · 5° 와 같음)
STILL_MM = 5.0
STILL_DEG = 5.0
AIM_MM = 60.0  # 넣으려던 칸에서 이 안이면 로봇이 놓은 그대로 (더 멀면 사람이 옮긴 것)


def _compact(text: str) -> str:
    return re.sub(r"[\s,.!?~·]+", "", text or "")


# 정리해 달라는 말. 말 전체가 정한 모양일 때만 맡는다 — "정리" 낱말만 보면 "정리해 둘 필요는
# 없어" · "내가 정리하고 다녀올게" 도 맡게 된다 (Codex R-errand F1, "조립 시작" 과 같은 원칙)
_TIDY_ENDS = (
    "해줘", "해주세요", "해줄래", "해주라", "해둬", "해두세요", "해놔", "해놔줘", "해놓아줘",
    "해두고있어", "부탁해", "부탁해요",
)  # fmt: skip
_TIDY = "정리(좀)?(" + "|".join(_TIDY_ENDS) + ")"
_AWAY = "(" + "|".join(AWAY_WORDS) + ")(요)?"
_PRE = r"(써스데이|목요일)?(잠깐|잠시|좀)?"
ERRAND_RE = re.compile(rf"^{_PRE}(?:{_AWAY}{_TIDY}|{_TIDY}(잠깐|잠시)?{_AWAY})$")


def is_errand(text: str) -> bool:
    """말 전체가 떠난다는 말 + 정리해 달라는 말 (순서는 어느 쪽이든) 인가 ("다녀올게, 정리해 둬").

    띄어쓰기 · 문장부호는 무시한다. 다른 말이 섞이면 맡지 않고 지금처럼 묻는 길로 간다.
    """
    return ERRAND_RE.match(_compact(text)) is not None


def block_note(message) -> str | None:
    """정리 계산이 못 옮긴 까닭 중 알릴 것 (빈 수납칸 모자람 등). 뺀 조각 덧말은 뗀다."""
    if not isinstance(message, str) or not message.startswith(BLOCK_NOTES):
        return None
    return message.split(" (이번에 뺀 조각")[0]


def snapshot(ws: dict) -> dict:
    """작업대 모양: 물건 → (칸, 손끝 x · y, 방향), 칸 → 든 것. 멈췄는지 비교할 때 쓴다."""
    objs = {}
    for o in ws.get("objects") or []:
        if isinstance(o, dict) and o.get("id") is not None:
            xy = o.get("pose_mm") or o.get("center_mm")
            at = tuple(float(v) for v in xy[:2]) if xy else None
            objs[o["id"]] = (o.get("slot_id"), at, o.get("yaw_deg"))
    slots = {k: (v or {}).get("occupied_by") for k, v in (ws.get("slots") or {}).items()}
    return {"objs": objs, "slots": slots}


def without(ws: dict, pieces) -> dict:
    """작업대에서 이 조각들을 뺀 것 — 정리 계산이 빈칸을 이 조각 몫으로 세지 않게."""
    objs = [o for o in ws.get("objects") or [] if piece_of(str(o.get("id") or "")) not in pieces]
    return dict(ws, objects=objs)


def _same_spot(a, b) -> bool:
    """조각 하나의 (칸, 자리, 방향) 이 같은가: 칸이 같고 자리 STILL_MM · 방향 STILL_DEG 안."""
    (slot, at, yaw), (slot2, at2, yaw2) = a, b
    if slot != slot2 or (at is None) != (at2 is None) or (yaw is None) != (yaw2 is None):
        return False
    if at is not None and math.dist(at, at2) > STILL_MM:
        return False
    return yaw is None or abs((float(yaw) - float(yaw2) + 180.0) % 360.0 - 180.0) <= STILL_DEG


def same_table(a, b) -> bool:
    """두 작업대 모양이 같은가: 칸이 같고 조각마다 자리 STILL_MM · 방향 STILL_DEG 안."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return a == b
    if a["slots"] != b["slots"] or a["objs"].keys() != b["objs"].keys():
        return False
    return all(_same_spot(v, b["objs"][k]) for k, v in a["objs"].items())


def next_seen(s: dict | None, fp, ts) -> tuple[dict, int]:
    """같은 작업대가 연속 몇 번째인지 — (새 기록, 횟수). 같은 판단을 다시 읽으면 횟수 0.

    비교는 그 연속의 첫 모양과 한다 (조금씩 밀려 가는 조각을 멈춘 것으로 보지 않게).
    """
    if s is not None and s["ts"] == ts:
        return s, 0
    if s is not None and same_table(s["fp"], fp):
        s = {"fp": s["fp"], "ts": ts, "n": s["n"] + 1}
    else:
        s = {"fp": fp, "ts": ts, "n": 1}
    return s, s["n"]


def piece_of(object_id: str) -> str:
    """물건 ID → 조각 종류 ('soma_t_0' → 'soma_t'). 화면마다 번호가 바뀌어도 같은 조각."""
    return re.sub(r"_\d+$", "", object_id or "")


@dataclass
class Errand:
    """맡은 정리 하나.

    t0 · until: 맡은 때 · 끝낼 때 (두뇌 시계). gen: 맡김 말의 말 번호 (두뇌 gen).
    done: [(조각, 칸)] 넣은 것. failed: {조각: 까닭} 못 넣은 것 (이번 맡김에서 다시 안 함).
    skipped: {조각: 까닭} 정리 계산이 뺀 조각 (마지막 계산 기준).
    ended: 끝난 까닭 (None = 아직 함). "done" · "expired" · "stopped" · "new_words" · "held" ·
        "torque" (사람이 팔 토크를 끔 · 원격조작 · 다시 연결). 자동 정리만: "hand" (로봇 쪽에 손이
        보임 · 손 감지가 끊김) · "screen" (화면 끊김) · "calib" (보정 틀어짐) · "cut" (정리한다는
        말이 끊김) — 처음부터 다시 센다. "unsaid" (그 말을 소리로 내지 못함).
    current: 지금 옮기는 조각. seen: 작업대가 같은 모양으로 몇 번 보였나 (멈춤 확인).
    seq: 맡을 때 ■ 정지 번호 — 그 뒤 정지가 있었으면 다시 움직이지 않는다.
    note: 정리 계산이 못 옮긴 까닭 (빈 수납칸 모자람 등) — 돌아오면 알린다.
    auto: 사람이 맡긴 것이 아니라 로봇이 스스로 시작한 정리 — 결과를 바로 짧게 말한다.
    leave: 이번에 건드리지 않을 조각 (TidyWatch.leave). left: 마지막 계산에서 아직 남은 조각.
    say: 정리한다고 말한 때 {"t", "fails", "cuts"} — 다 말할 때까지 움직이지 않는다 (None = 말함).
    touched: 시작할 때 hub.touched — 그 뒤 사람이 팔을 만졌으면 그만둔다.
    aim: {조각: 넣으려던 칸의 가운데 x · y} (모르면 None).
    """

    t0: float
    until: float
    gen: int
    seq: int = 0
    auto: bool = False
    leave: frozenset = frozenset()
    left: set[str] = field(default_factory=set)
    say: dict | None = None
    touched: int = 0
    aim: dict[str, tuple | None] = field(default_factory=dict)
    note: str | None = None
    tries: dict[str, int] = field(default_factory=dict)  # 조각 → 시작이 막힌 횟수
    done: list[tuple[str, str]] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    ended: str | None = None
    current: str | None = None
    seen: dict | None = None
    reported: bool = False

    def end(self, why: str) -> None:
        """끝낸다. 먼저 끝난 까닭을 두되, 쥔 채 멈춤 · 정지는 더 무거워 덮어 쓴다."""
        rank = {"held": 2, "stopped": 1}
        if self.ended is None or rank.get(why, 0) > rank.get(self.ended, 0):
            self.ended = why
        self.current = None

    def note_seen(self, fp, ts) -> int:
        """새 작업대 판단을 봤다. 같은 모양이 연속 몇 번째인지 (next_seen)."""
        self.seen, n = next_seen(self.seen, fp, ts)
        return n

    def reset_seen(self) -> None:
        self.seen = None

    def out(self) -> set[str]:
        """이번에 옮기지 않을 조각 (옮겨 봤음 · 그대로 둘 조각)."""
        return {p for p, _ in self.done} | set(self.failed) | self.leave

    def pick(self, proposal: dict) -> dict | None:
        """정리 제안에서 이번에 할 한 단계 (못 넣은 조각 · 이미 넣은 조각은 뺌). 없으면 None."""
        self.skipped = {
            piece_of(oid): why for oid, why in (proposal.get("skip_reasons") or {}).items()
        }
        out = self.out()
        steps = [(piece_of(s.get("object_id", "")), s) for s in proposal.get("steps") or []]
        steps = [(p, s) for p, s in steps if p not in out]
        self.left = {p for p, _ in steps}
        return steps[0][1] if steps else None

    @property
    def title(self) -> str:
        return "자동 정리" if self.auto else "맡긴 정리"

    def report(self, name, slot_name) -> str:
        """돌아온 사람에게 할 말 한 번. name(조각) · slot_name(칸) 은 말로 바꾸는 함수.

        자동 정리면 짧게 — 말할 것이 없으면 "".
        """
        if self.auto:
            return self._auto_report(name)
        lead = {
            "expired": "맡기신 지 10분이 지나서 정리를 그만뒀어요.",
            "stopped": "정리 맡기신 것은 멈춤으로 그만뒀어요.",
            "held": "팔이 조각을 쥔 채 멈춰서 정리를 그만뒀어요. 팔을 확인해 주세요.",
            "torque": "팔 토크가 꺼져 있어서 정리를 그만뒀어요.",
        }.get(self.ended or "")
        parts = []
        if self.done:
            names = " · ".join(name(p) for p, _ in self.done)
            slots = " · ".join(slot_name(s) for _, s in self.done)
            parts.append(f"비우신 동안 {names}을 {slots}에 넣었어요.")
        for p, why in self.failed.items():
            parts.append(f"{name(p)}은 넣지 못했어요 ({why}).")
        put = {p for p, _ in self.done}
        for p, why in self.skipped.items():
            if p in put or p in self.failed or any(q in why for q in QUIET_SKIPS):
                continue
            parts.append(f"{name(p)}은 그대로 뒀어요 ({why}).")
        if not parts and self.ended != "held":
            parts.append("옮긴 조각은 없어요.")
        head = [x if x.endswith(".") else x + "." for x in (lead, self.note) if x]
        return " ".join(head + parts)

    def _auto_report(self, name) -> str:
        """스스로 시작한 정리의 결과. 새 말 · ■ 정지 · 손 때문에 그만둔 것은 말하지 않는다."""
        if self.ended == "held":
            return "팔이 조각을 쥔 채 멈춰서 정리를 그만뒀어요. 팔을 확인해 주세요."
        if self.ended not in ("done", "expired"):
            return ""
        parts = []
        if self.done:
            parts.append(f"{' · '.join(name(p) for p, _ in self.done)}을 칸에 정리했어요.")
        parts += [f"{name(p)}은 칸에 넣지 못했어요 ({why})." for p, why in self.failed.items()]
        return " ".join(parts)


@dataclass
class TidyWatch:
    """자동 정리를 언제 시작할지 센다 (두뇌가 tick 마다 부른다).

    blocked: 저절로 시작하면 안 됨 — ■ 정지 · 실패로 끝난 일 · 토크 끔 · 원격조작 · 쥔 채 멈춤 뒤.
        시킨 일이 잘 끝나거나, 빈 집게인 것을 아는데 로봇 쪽에 손이 다녀가면 풀린다.
    seq · touched: 마지막으로 본 정지 번호 · hub.touched (사람이 팔을 만진 횟수).
    t0 · seen: 같은 작업대 · 손 없음이 이어지기 시작한 때와 그 모양.
    next: 이 시각 전에는 정리 계산을 다시 하지 않는다 (옮길 것이 없을 때).
    off: 그대로 둘 조각 → (그때 자리, 까닭, 넣은 칸). 그 자리에서 움직이면 다시 정리 대상이 된다.
        자리 None = 아직 못 봄 (정리 직후) — 다음에 멈춘 작업대의 자리를 적는다. 넣은 칸에서
        멀면 그사이 사람이 옮긴 것이라 바로 대상이 된다.
    """

    blocked: bool = False
    seq: int = 0
    touched: int = 0
    t0: float | None = None
    seen: dict | None = None
    next: float = float("-inf")
    off: dict[str, tuple[tuple | None, str, tuple | None]] = field(default_factory=dict)

    def reset(self) -> None:
        self.t0, self.seen, self.next = None, None, float("-inf")

    def look(self, fp: dict, ts, now: float) -> tuple[int, float]:
        """손이 없고 작업대가 보인다. 같은 모양이 (연속 몇 번, 몇 초) 이어졌나."""
        self.seen, _ = next_seen(self.seen, fp, ts)
        if self.seen["n"] == 1 and self.seen["fp"] is fp:
            self.t0 = now  # 처음 보거나 모양이 바뀜 — 처음부터
        return self.seen["n"], now - self.t0

    def put_off(self, pieces, why: str, aim: dict | None = None) -> None:
        """이 조각들은 지금 자리에 있는 동안 저절로 정리하지 않는다. aim: {조각: 넣은 칸 가운데}."""
        for p in pieces:
            self.off[p] = (None, why, (aim or {}).get(p))

    def leave(self, fp: dict) -> frozenset:
        """그대로 둘 조각. 자리를 적은 뒤 옮겨진 조각은 뺀다 (다시 정리 대상)."""
        here = {piece_of(k): v for k, v in fp["objs"].items()}
        for p, (spot, why, aim) in list(self.off.items()):
            if p not in here:
                continue  # 안 보임 — 다시 보일 때 비교한다
            at = here[p][1]
            if spot is None and (aim is None or at is None or math.dist(at, aim) <= AIM_MM):
                self.off[p] = (here[p], why, aim)
            elif spot is None or not _same_spot(spot, here[p]):
                del self.off[p]
        return frozenset(self.off)

    def hand(self, empty: bool) -> None:
        """로봇 쪽에 손이 보인다. empty: 모든 팔이 빈 집게인 것을 안다."""
        self.reset()
        self.blocked = self.blocked and not empty

    def job_ok(self) -> None:
        """시킨 일 (조각을 옮기는 일) 이 잘 끝났다 — 막힘과, 말 때문에 미룬 조각을 푼다."""
        self.blocked = False
        self.off = {p: v for p, v in self.off.items() if v[1] != "words"}
