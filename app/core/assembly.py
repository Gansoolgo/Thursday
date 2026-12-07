"""한방 v2 조립 흐름 — 다음 조각을 미리 집어 들고 기다리다 건넴 띠의 멈춘 손 위에 놓는다.

D-14 1단계 · D-20 1-3 (12/07 회의 C · D):
- "조립 시작" 한 마디로 시작한다. 이 말이 확인이다 (D-01, 조각마다 묻지 않음).
- 시키지 않아도 다음에 놓을 수 있는 조각(soma.next_pieces)을 골라, 그 조각 수납칸 쪽 팔이
  집어 쥔 채 건넴 띠 근처 대기 자리에서 기다린다.
- 건넴 띠 위 멈춘 손(still)이 그 팔 쪽(x 300 기준)에 보이면 손 위로 가서 바로 놓고 물러난다.
- 한 팔이 건네는 동안 다른 팔은 다음 조각을 집는다 (팔별 작업, hub.start_job(arms=...)).
- 다음 조각은 쓸 수 있는 팔이 닿는 수납칸에 보이는 것만 고른다. 없으면 이유를 말하고 기다린다.
- 집기에 실패한 조각은 한 번 더 집어 보고, 또 실패하면 빼고 사람에게 알린다.
- ■ 정지(모두 정지)가 있으면 조립을 멈춘다. "조립 시작" 으로 다시 이어 간다 (건넨 조각은 기억).

두뇌가 잠금 안에서 tick() 으로 부른다. 팔은 hub 작업 스레드에서만 움직인다 (이 파일은 계획만).
각 집기 전에 공통 Gate 로 그 조각 건네기를 검사한다 (gate).
두뇌가 import 하므로 app.skills 는 Assembly 를 만들 때 읽는다 (두뇌는 app.skills 를 import 안 함).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from app.core import hand_zone as hz
from app.core.types import SkillResult

_ENDS = ("해", "해줘", "해주세요", "하자")
# 말 전체가 이 중 하나일 때만 (띄어쓰기 · 문장부호 빼고). "조립 시작하지 마" 같은 말은 아니다
START_WORDS = frozenset(
    {"조립시작", "조립을시작"}
    | {f"{s}{e}" for s in ("조립시작", "조립을시작") for e in _ENDS}
    | {f"조립{e}" for e in _ENDS}
)
TRIES = 2  # 한 조각을 집어 보는 횟수 (실패 1번은 다시 해 본다)
# 계획에서 거절된 조각을 다시 집어 볼 만큼 옮겼나 (비전 흔들림보다 크게)
MOVED_MM, MOVED_DEG = 5.0, 5.0


def is_start(text: str) -> bool:
    """ "조립 시작" 류의 말인가 (말 전체가 정한 문구 — 띄어쓰기 · 문장부호 무시)."""
    t = "".join(ch for ch in text if ch.isalnum())
    return t in START_WORDS


def piece_name(piece: str) -> str:
    return f"{piece.removeprefix('soma_').upper()} 조각"


def arm_name(arm_id: str) -> str:
    return "팔 " + arm_id.rsplit("_", 1)[-1] if arm_id.startswith("follower_") else arm_id


@dataclass
class Job:
    kind: str  # "pick" (집어 들고 기다리기) | "give" (손 위에 놓기)
    piece: str
    m: dict  # hub 작업
    t0: float  # 두뇌 시계로 시작한 시각
    oid: str = ""  # 집는 물건 id (World State)


class Assembly:
    """조립 흐름 상태와 다음 할 일.

    hub: start_job(arms=...) · arm_stops · estop · skill_arms 를 쓴다.
    make_skill(arms): app.skills.band_handover.BandHandover 와 같은 모양
        (pick_hold · hand_over · usable).
    settings: band_handover.Settings (띠 나누는 x · 왼쪽 · 오른쪽 팔).
    world_state(): 지금 World State (interfaces 1장 dict). storage_arm: 수납칸 → 그 칸 팔.
    gate(object_id, ws): 그 조각을 건네는 계획을 공통 Gate 로 검사 → 문제면 이유, 괜찮으면 None.
    guard(arm): 작업을 시작하기 직전(hub 잠금 안) 그 팔을 움직이면 안 되는 이유. 없으면 None.
    hands(): 마지막 손 감지의 손마다 판단 (두뇌 hand_seen 의 views, 모르면 None).
    """

    def __init__(
        self,
        hub,
        make_skill: Callable[[Mapping[str, object]], object],
        settings,
        *,
        world_state: Callable[[], dict | None],
        storage_arm: Mapping[str, str],
        gate: Callable[[str, dict], str | None],
        guard: Callable[[str], str | None] = lambda arm: None,
        hands: Callable[[], list[dict] | None] = lambda: [],
        clock: Callable[[], float] = time.time,
        heartbeat_s: float | None = None,
        next_pieces: Callable[[tuple[str, ...]], dict[str, int]] | None = None,
    ):
        from app.core import soma
        from app.skills.grasp import SHAPES

        self.hub = hub
        self.make_skill = make_skill
        self.settings = settings
        self.world_state = world_state
        self.storage_arm = dict(storage_arm)
        self.gate = gate
        self.guard = guard
        self.hands = hands
        self.clock = clock
        self.heartbeat_s = heartbeat_s
        self.next_pieces = next_pieces or soma.next_pieces
        self.pieces = tuple(sorted(SHAPES))  # 소마 조각 7개
        self.active = False
        self.placed: list[str] = []  # 사람 손에 건넨 조각 (순서대로)
        self.holding: dict[str, tuple[str, str]] = {}  # 팔 → (조각, 물건 id) 쥐고 기다리는 중
        self.order: list[str] = []  # 쥐었거나 집는 중인 조각 (집기 시작한 순서)
        self.jobs: dict[str, Job] = {}
        self.fails: dict[str, int] = {}
        self.excluded: set[str] = set()  # 두 번 못 집어 뺀 조각 (사람이 직접 놓음)
        # 계획에서 거절된 조각 → (그때 자리 x, y, 방향, 이유). 팔이 움직이지 않았으므로 실패로
        # 세지 않고, 사람이 조각을 옮기거나 돌릴 때까지 다시 집지 않는다.
        self.unpickable: dict[str, tuple[float, float, float | None, str]] = {}
        self.pick_pose: dict[str, tuple[float, float, float | None]] = {}  # 집기 시작한 조각 자리
        self.wait_clear: set[str] = (
            set()
        )  # 건네기가 안 된 팔: 띠 그쪽 손이 한 번 빠질 때까지 기다림
        self.waiting: str | None = None  # 마지막으로 말한 기다리는 이유 (같은 말 되풀이 안 함)
        self.stop_seq = self._seq()  # 시작할 때의 ■ 정지 횟수 — 그 뒤 정지가 있었으면 멈춘다

    # ---------- 두뇌가 보는 것 ----------
    def arms_in_jobs(self) -> set[str]:
        """조립 작업이 도는 팔."""
        return {a for a, j in self.jobs.items() if not j.m["done"]}

    def job_starts(self) -> dict[int, float]:
        """도는 조립 작업 {id(hub 작업): 두뇌 시계로 시작한 시각}."""
        return {id(j.m): j.t0 for j in self.jobs.values() if not j.m["done"]}

    def holding_arms(self) -> set[str]:
        """조각을 쥐었거나 조립 작업이 잡은 팔 — 음성 작업에 주지 않는다.

        끝났지만 tick 이 아직 안 본 작업의 팔도 넣는다 (집기가 막 끝나 쥔 팔을 가져가지 않게).
        """
        return set(self.holding) | set(self.jobs)

    def held_ids(self) -> dict[str, str]:
        """팔 → 쥐고 있는 물건 id (World State robots.holding)."""
        return {a: oid for a, (_, oid) in self.holding.items()}

    def status(self) -> dict:
        return {
            "active": self.active,
            "placed": list(self.placed),
            "holding": {a: p for a, (p, _) in self.holding.items()},
            "jobs": {a: f"{j.kind}:{j.piece}" for a, j in self.jobs.items() if not j.m["done"]},
            "excluded": sorted(self.excluded),
        }

    # ---------- 시작 · 멈춤 ----------
    def start(self) -> str:
        """조립을 시작(또는 이어서)한다. 할 말을 돌려준다. 팔은 tick() 에서 움직인다."""
        if len(self.placed) >= len(self.pieces):
            self.placed, self.order = [], []
        self.fails, self.excluded = {}, set()  # 사람이 조각을 다시 놓았을 수 있다
        self.unpickable = {}
        self.active = True
        self.waiting = None
        self.wait_clear.clear()
        self.stop_seq = self._seq()
        ws = self.world_state()
        seen = set() if ws is None else {o.get("cls") for o in ws.get("objects") or []}
        held = {p for p, _ in self.holding.values()}
        missing = [
            p for p in self.pieces if p not in self.placed and p not in held and p not in seen
        ]
        first = (
            f"조립을 이어서 할게요 ({len(self.placed)}개 건넴)."
            if self.placed
            else "조립을 시작할게요."
        )
        words = (
            f"{first} 다음 조각을 집어 들고 띠 근처에서 기다릴게요. "
            "받을 때는 건넴 띠 위에 손을 펴고 잠깐 멈춰 주세요."
        )
        if missing:
            words += (
                f" {' · '.join(piece_name(p) for p in missing)}이 안 보여요. 수납칸에 놓아 주세요."
            )
        return words

    def stop(self) -> None:
        self.active = False

    def _seq(self) -> int:
        return int(getattr(self.hub, "stop_seq", 0) or 0)

    def _stopped_since(self) -> str | None:
        """시작한 뒤 모두 정지가 있었으면 이유 (작업 등록 직전 hub 잠금 안에서도 본다 —
        tick 이 본 뒤 정지 · 풀기가 끝나도 새 작업을 시작하지 않게)."""
        if self.hub.estop or self._seq() != self.stop_seq:
            return "정지가 있었음 — 조립 시작을 다시 말해야 함"
        return None

    # ---------- 주기 ----------
    def tick(self, fresh: bool, danger: set[str | None]) -> list[str]:
        """끝난 작업 정리 · 다음 할 일 시작. 할 말 목록을 돌려준다.

        fresh: 손 감지가 최근에 돌았나. danger: 손 때문에 움직이면 안 되는 팔 (None = 모름).
        """
        say: list[str] = []
        for arm, j in list(self.jobs.items()):
            if j.m["done"]:
                del self.jobs[arm]
                say += self._finished(arm, j)
        if not self.active:
            return say
        if self.hub.estop or self._seq() != self.stop_seq:
            # 모두 정지가 있었다 — 그새 화면에서 풀었어도 "조립 시작" 전에는 다시 움직이지 않는다
            self.active = False
            say.append("정지가 있어서 조립을 멈췄어요. 다시 하려면 조립 시작이라고 말해 주세요.")
            return say
        if len(self.placed) >= len(self.pieces):
            self.active = False
            say.append("조각을 다 건넸어요. 조립 끝!")
            return say
        views = self.hands()
        self._forget_clear(views)
        if not fresh or None in danger or views is None:
            return say  # 손을 모르면 새로 움직이지 않는다
        stopped = set(self.hub.arm_stops)
        due = self._due()
        giving = any(j.kind == "give" for j in self.jobs.values())
        for arm, (piece, _) in list(self.holding.items()):
            if arm in self.jobs or arm in danger or arm in stopped or arm in self.wait_clear:
                continue
            hand = self._band_hand(views, arm, still=True)
            if hand is None:
                continue
            if giving:
                continue  # 한 번에 하나씩 — 건넨 뒤 순서를 다시 본다
            if piece != due:  # 먼저 집은 조각을 먼저 놓아야 집을 때 본 해답이 이어진다
                say += self._wait(self._due_words(due))
                continue
            say += self._start_give(arm, piece, hand)
            giving = True
        say += self._pick_next(danger | stopped)
        return say

    def _next(self, seq: tuple[str, ...]) -> dict[str, int]:
        try:
            return self.next_pieces(seq)
        except ValueError:
            return {}

    def _due(self) -> str | None:
        """지금 건넬 차례인 조각: 쥐었거나 집는 중인 조각 중 집기 시작한 순서로 첫 조각.

        다음 조각을 고를 때 앞 조각들을 그 순서로 놓는다고 보고 골랐으므로 (_pick_next) 그 순서로
        건넨다. 놓은 조각들 다음으로 이어지지 않으면 None.
        """
        held = [p for p, _ in self.holding.values()]
        busy = set(held) | {j.piece for j in self.jobs.values() if j.kind == "pick"}
        line = [p for p in self.order if p in busy] + [p for p in held if p not in self.order]
        if not line or line[0] not in self._next(tuple(self.placed)):
            return None
        return line[0]

    def _due_words(self, due: str | None) -> str:
        """건넬 차례인 조각을 받는 법."""
        for arm, (piece, _) in self.holding.items():
            if piece == due:
                side = "왼쪽" if arm == self.settings.left_arm else "오른쪽"
                return f"{piece_name(piece)}부터 받아 주세요. 건넴 띠 {side}에 손을 멈춰 주세요."
        if due is not None:
            return f"{piece_name(due)}을 먼저 집는 중이에요. 잠시 기다려 주세요."
        return "쥔 조각이 이어지는 순서가 아니에요. 조립을 멈추고 다시 시작해 주세요."

    # ---------- 손 ----------
    def _side(self, x) -> str | None:
        s = self.settings
        return hz.side_arm(x, s.split_x_mm, s.left_arm, s.right_arm)

    def _band_hand(self, views, arm: str, still: bool, near=None) -> tuple[float, float] | None:
        """건넴 띠 위 그 팔 쪽 손 (still=True 면 멈춘 손만, near 를 주면 그 점에서
        release_near_mm 안의 손만). 없으면 None."""
        for v in views or []:
            if v.get("zone") != hz.BAND or (still and not v.get("still")):
                continue
            if self._side(v.get("x_mm")) != arm:
                continue
            x, y = float(v["x_mm"]), float(v["y_mm"])
            if near is not None and math.dist((x, y), near) > self.settings.release_near_mm:
                continue
            return x, y
        return None

    def _forget_clear(self, views) -> None:
        """건네기가 안 된 뒤 띠 그쪽 손이 빠졌으면 다시 건넬 수 있다."""
        if views is None:
            return
        for arm in list(self.wait_clear):
            if self._band_hand(views, arm, still=False) is None:
                self.wait_clear.discard(arm)

    def hand_ok(self, arm: str, target: tuple[float, float] | None = None) -> str:
        """건네는 중: 받을 손이 아직 띠 그 팔 쪽, 놓을 곳(target) 가까이 있으면 "".

        작업 스레드에서 부른다. 가까이 = release_near_mm 안 (손이 비킨 자리에 놓지 않게).
        """
        views = self.hands()
        if views is None:
            return "손 위치를 모름"
        if self._band_hand(views, arm, still=False) is None:
            return "받을 손이 건넴 띠에서 빠짐"
        if target is not None and self._band_hand(views, arm, still=False, near=target) is None:
            return "받을 손이 놓을 곳에서 벗어남"
        return ""

    # ---------- 작업 시작 ----------
    def _start(self, arm: str, kind: str, piece: str, label: str, work, oid: str = "") -> bool:
        st, m = self.hub.start_job(
            label,
            work,
            pick=self.hub.skill_arms,
            heartbeat_s=self.heartbeat_s,
            guard=lambda: self._stopped_since() or self.guard(arm),
            arms={arm},
        )
        if st != "STARTED":
            return False
        self.jobs[arm] = Job(kind, piece, m, self.clock(), oid)
        return True

    def _start_give(self, arm: str, piece: str, hand: tuple[float, float]) -> list[str]:
        def work(cancelled, arms):
            if cancelled():
                t = time.time()
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            return self.make_skill(arms).hand_over(
                arm, hand, hand_ok=lambda: self.hand_ok(arm, hand)
            )

        label = f"조립: {piece_name(piece)} 건네기 ({arm_name(arm)})"
        if self._start(arm, "give", piece, label, work):
            self.waiting = None
        return []

    def _usable(self, arm: str) -> str | None:
        try:
            return self.make_skill(self.hub.skill_arms()).usable(arm)
        except Exception as e:
            return f"{type(e).__name__}: {e}"

    def _pick_next(self, blocked: set) -> list[str]:
        """쉬는 팔마다 다음 조각을 골라 집기 시작한다. 할 일이 없으면 기다리는 이유를 말한다."""
        ws = self.world_state()
        if ws is None:
            return self._wait("작업대 칸 상태를 몰라 다음 조각을 집지 못해요.")
        here: dict[str, dict] = {}
        for o in ws.get("objects") or []:
            if o.get("slot_id") in self.storage_arm and o.get("cls") in self.pieces:
                here.setdefault(o["cls"], o)
        busy = {p for p, _ in self.holding.values()} | {j.piece for j in self.jobs.values()}
        seq = tuple(self.placed) + tuple(p for p in self.order if p in busy)
        try:
            cand = self.next_pieces(seq)
        except ValueError:
            cand = {}
        if not cand and not busy:
            self.active = False
            return ["이 순서로 이어지는 조립 방법이 없어요. 조립을 멈출게요."]
        started, notes = False, []
        for arm in (self.settings.left_arm, self.settings.right_arm):
            if arm in self.jobs or arm in self.holding or arm in blocked:
                continue
            why = self._usable(arm)
            if why:
                notes += [
                    f"{arm_name(arm)} 확인 전이라 {piece_name(p)}을 못 집어요."
                    for p in cand
                    if p in here and self.storage_arm[here[p]["slot_id"]] == arm and p not in busy
                ]
                continue
            pick = [
                p
                for p in sorted(cand, key=lambda p: (-cand[p], p))
                if p in here
                and p not in busy
                and p not in self.excluded
                and self.storage_arm[here[p]["slot_id"]] == arm
            ]
            for p in [p for p in pick if self._still_unpickable(p, here[p])]:
                pick.remove(p)
                notes.append(
                    f"{arm_name(arm)}이 {piece_name(p)}을 지금 자리 · 방향으로는 못 집어요 "
                    f"({self.unpickable[p][3]}). 조각을 옮기거나 돌려 주세요."
                )
            for p in pick:
                bad = self.gate(here[p]["id"], ws)
                if bad:
                    notes.append(f"{piece_name(p)}: {bad}")
                    continue
                if self._start_pick(arm, p, here[p], ws):
                    started = True
                    busy.add(p)
                    self.order = [x for x in self.order if x != p] + [p]
                    seq = (*seq, p)
                    try:
                        cand = self.next_pieces(seq)
                    except ValueError:
                        cand = {}
                break
        if started:
            self.waiting = None
            return []
        if self.jobs or self.holding:
            return []  # 하던 일 · 쥔 조각이 있다 — 기다리는 말은 되풀이하지 않는다
        left = [p for p in cand if p not in busy and p not in self.excluded]
        missing = [p for p in left if p not in here]
        if missing:
            notes.append(f"{' · '.join(piece_name(p) for p in missing)}이 수납칸에 안 보여요.")
        if not left and cand:
            self.active = False
            return ["남은 조각은 집지 못해 뺐어요. 사람이 직접 놓아 주세요. 조립을 멈출게요."]
        return self._wait(" ".join(dict.fromkeys(notes)) or "다음 조각을 집을 수 없어요.")

    def _still_unpickable(self, piece: str, obj: dict) -> bool:
        """계획에서 거절된 그 자리 · 방향 그대로인가 (옮기거나 돌렸으면 잊고 다시 집어 본다)."""
        got = self.unpickable.get(piece)
        now = _pose(obj)
        if got is None or now is None:
            return False
        x, y, yaw, _ = got
        if yaw is None or now[2] is None:  # 방향을 모름 — 둘 다 모를 때만 그대로로 본다
            same_turn = yaw is None and now[2] is None
        else:
            same_turn = abs((now[2] - yaw + 180.0) % 360.0 - 180.0) <= MOVED_DEG
        if abs(now[0] - x) <= MOVED_MM and abs(now[1] - y) <= MOVED_MM and same_turn:
            return True
        del self.unpickable[piece]
        return False

    def _start_pick(self, arm: str, piece: str, obj: dict, ws: dict) -> bool:
        from app.skills import registry

        try:
            objs = registry.to_world(ws).objects
        except Exception:  # World State 형식이 틀림 → 집지 않는다
            return False
        info = next((o for o in objs if o.id == obj["id"]), None)
        if info is None:
            return False

        def work(cancelled, arms):
            if cancelled():
                t = time.time()
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            return self.make_skill(arms).pick_hold(arm, info)

        label = f"조립: {piece_name(piece)} 집기 ({arm_name(arm)})"
        pose = _pose(obj)
        if pose is not None:
            self.pick_pose[piece] = pose
        return self._start(arm, "pick", piece, label, work, info.id)

    def _wait(self, why: str) -> list[str]:
        if why == self.waiting:
            return []
        self.waiting = why
        return [f"기다릴게요. {why}"]

    # ---------- 끝난 작업 ----------
    def _finished(self, arm: str, j: Job) -> list[str]:
        out = j.m.get("out")
        r = out if isinstance(out, SkillResult) else None
        err = j.m.get("error")
        name = piece_name(j.piece)
        ok = r is not None and r.status == "SUCCESS" and not j.m.get("lost")
        obs = (r.observations or {}) if r is not None else {}
        # hub 가 세운 작업 (■ · 손 · 팔 하나 정지 · 소식 끊김). 말 · 풀기는 두뇌 · hub 가 맡는다
        stopped = bool(
            j.m.get("cancel") or j.m.get("lost") or self.hub.estop or arm in self.hub.arm_stops
        )
        # Skill 이 움직이다 끝까지 못 가 팔을 그 자리에 세웠다 (motion.execute → arm.stop() 걸림)
        latched = not ok and ("error" in obs or obs.get("run_status") not in (None, "DONE"))
        why = err or _why(r)
        if j.kind == "pick":
            if ok:
                self.holding[arm] = (j.piece, j.oid)
                side = "왼쪽" if arm == self.settings.left_arm else "오른쪽"
                return [
                    f"{name}을 들고 기다릴게요. 건넴 띠 {side}에 손을 펴고 잠깐 멈추면 놓아 드려요."
                ]
            self.order = [x for x in self.order if x != j.piece]
            if stopped:
                return []  # 정지는 두뇌가 말한다. 조각 실패로 세지 않는다
            pose = self.pick_pose.get(j.piece)
            if (
                r is not None
                and obs.get("stage") == "plan"  # 계획에서 거절 — 팔은 움직이지 않았다
                # 조각 자리 · 방향 때문인 거절만 (관절 읽기 실패 · 팔 자리 · 연결은 조각을 옮겨도
                # 안 풀리므로 예전처럼 다시 해 본다)
                and obs.get("piece_pose_refused")
                and pose is not None
            ):
                reason = "; ".join(map(str, obs.get("reasons") or [])) or why
                self.unpickable[j.piece] = (*pose, reason)
                return [
                    f"{arm_name(arm)}이 {name}을 지금 자리 · 방향으로는 못 집어요 ({reason}). "
                    "조각을 옮기거나 돌려 주세요."
                ]
            if latched and obs.get("run_status") != "MISSED":
                return self._halt(f"{name}을 집다가 {arm_name(arm)}이 멈췄어요 ({why}).")
            # 못 쥠: 빈 집게로 그 자리에 섰다 → 팔 하나 정지로 hub 에 알린다. 가까이 로봇 구역
            # 손이 없으면 두뇌가 풀고 (자동 풀림), 그다음 tick 에서 다시 집는다
            if latched and not self.hub.stop_arm(arm, "집기 실패 — 다시 집기 전"):
                return self._halt(f"{name}을 못 집었는데 {arm_name(arm)}을 세워 두지 못했어요.")
            self.fails[j.piece] = self.fails.get(j.piece, 0) + 1
            if self.fails[j.piece] >= TRIES:
                self.excluded.add(j.piece)
                return [f"{name}을 두 번 못 집어서 뺄게요. 사람이 직접 가져가 주세요. ({why})"]
            return [f"{name}을 못 집었어요. 한 번 더 해 볼게요. ({why})"]
        # give — 집게를 열었으면(released) 물러나기가 멈춰도 조각은 건넨 것이다
        if ok or obs.get("released"):
            self.holding.pop(arm, None)
            self.order = [x for x in self.order if x != j.piece]
            self.placed.append(j.piece)
            said = [f"{name}을 놓았어요."]
            if ok or stopped:
                return said
            if obs.get("hand_gone"):  # 집게를 여는 중에 손이 빠졌다 — 떨어졌을 수 있다
                said = [f"{name}을 놓았어요. 여는 중에 손이 빠졌으니 조각을 확인해 주세요."]
                if self.hub.stop_arm(arm, str(obs["hand_gone"])):
                    return said
                return said + self._halt(f"{arm_name(arm)} 하나만 세우지 못했어요.")
            return said + self._halt(f"물러나다가 {arm_name(arm)}이 멈췄어요 ({why}).")
        if stopped:
            return []  # 정지는 두뇌가 말한다. 풀린 뒤 띠에 멈춘 손이 있으면 다시 건넨다
        if obs.get("hand_gone"):
            # Skill 이 그 자리에 세운 팔을 hub 에 알린다 → 가까이 로봇 구역 손이 없으면 두뇌가 푼다
            if self.hub.stop_arm(arm, str(obs["hand_gone"])):
                return [
                    f"손이 놓을 곳에서 벗어나서 {arm_name(arm)}을 세웠어요. "
                    "다시 손을 멈추면 놓아 드려요."
                ]
            return self._halt(f"손이 벗어났는데 {arm_name(arm)} 하나만 세우지 못했어요.")
        if latched:
            if r is not None and r.failure_code == "PLACE_MISMATCH":
                return self._halt(f"{arm_name(arm)} 집게가 열리지 않았어요.")
            return self._halt(f"{name}을 건네다가 {arm_name(arm)}이 멈췄어요 ({why}).")
        self.wait_clear.add(arm)  # 같은 손에 바로 다시 가지 않는다 (손이 한 번 빠진 뒤 다시)
        if "쥔 조각 없음" in str(obs.get("reason", "")):
            self.holding.pop(arm, None)
            self.order = [x for x in self.order if x != j.piece]
            return [f"{name}을 놓친 것 같아요. 수납칸에 다시 놓아 주세요."]
        return [f"손 위로 가지 못했어요 ({why}). 손을 띠 가운데 쪽으로 옮겨 주세요."]

    def _halt(self, what: str) -> list[str]:
        """Skill 이 손 · 정지 때문이 아닌 까닭(모터 · 범위 · 통신 · 집게)으로 팔을 세웠다.

        팔 · 조각 상태를 모르므로 모두 세우고 조립을 멈춘다. 사람이 확인한 뒤 화면에서 정지를
        풀고 다시 "조립 시작" 이라고 말한다.
        """
        failed = self.hub.stop_all()
        self.active = False
        words = f"{what} 모든 팔을 세우고 조립을 멈출게요. 확인한 뒤 화면에서 정지를 풀어 주세요."
        if failed:
            words += f" {', '.join(failed)} 정지 명령이 실패했어요. 멀티탭을 꺼 주세요."
        return [words]


def _pose(obj: dict) -> tuple[float, float, float | None] | None:
    """World State 물건 → (x, y, 방향). 자리를 모르면 None, 방향만 모르면 방향 None."""
    try:
        x, y = (float(v) for v in obj["pose_mm"][:2])
    except (KeyError, TypeError, ValueError):
        return None
    try:
        yaw = None if obj.get("yaw_deg") is None else float(obj["yaw_deg"])
    except (TypeError, ValueError):
        yaw = None
    return x, y, yaw


def _why(r: SkillResult | None) -> str:
    if r is None:
        return "결과 없음"
    obs = r.observations or {}
    return (
        " · ".join(str(x) for x in (r.failure_code, obs.get("reason"), obs.get("run_message")) if x)
        or r.status
    )
