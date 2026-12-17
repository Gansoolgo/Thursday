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
- 손 없이 DROP_WAIT_S 가 지나고 그 팔 전달 칸(H1 · H2)이 비어 있으면 전달 칸에 놓는다 (D-08).
  전달 칸에 앞 조각이 남아 있으면 쥔 채 기다린다 (next-piece-flow.md 2장).
- 사람이 쓴 조각(used)을 보고 다음 조각을 다시 고른다. 전달 칸 조각을 건너뛰고 다른 것을 먼저
  쓰면 정한 순서 작업대는 알리고, 자유 순서(소마)는 더 이을 수 없을 때 "정리할까요?" 를 묻는다
  (next-piece-flow.md 3장). 다음 것 고르기는 작업대 모듈(app/core/workbench.py)이 한다.
- 손 때문에 선 팔은 손이 비키면 묻지 않고 하던 일을 잇는다 (결정 3-2). 모터 부하 · 온도로 선
  팔은 그 팔만 세우고 사람이 화면에서 푼다 (결정 19). 켜고 끄기: config/grasp.yaml.
- 막히면 (쥔 조각이 모두 지금 순서에 안 맞고 쉬는 팔이 집을 것도 없음) 새 후보가 있는 수납칸
  쪽 팔의 쥔 조각을 집은 자리에 되돌리고 새 후보를 집는다 (F4, place_back). 그 칸이 찼으면
  가까운 빈 칸에 놓는다 (A3). 칸은 믿을 수 있는 World State 로 비어 있어야 하고, 아니면 쥔 채
  이유를 말한다.
- 큐브 판독(app/ui/v2/cube.CubeLoop, #228 · #236)이 확실히 읽은 조각을 받는다
  (grasp-rules-relax 결정 6, 12/12 "조건 붙인 2안"). 판독기는 손이 빠진 뒤 한 번만 읽고 그 결과를
  되풀이해 내보내므로 "두 번 연달아" 확인은 두지 않는다 (12/12 사용자 결정, Codex R1-F2).
  받은 칸과 맞는 해답으로 다음 조각을 고르고 (B7 · B14), 위 카메라가 그 조각을 수납칸 · 전달
  칸에서 지금 보지 않으면 쓴 조각으로 센다 (조립 끝은 판독으로 정하지 않는다).
  애매한 판독은 쓰지 않고 예전처럼 조각 종류만으로 고른다.

두뇌가 잠금 안에서 tick() 으로 부른다. 팔은 hub 작업 스레드에서만 움직인다 (이 파일은 계획만).
각 집기 전에 공통 Gate 로 그 조각 건네기를 검사한다 (gate).
두뇌가 import 하므로 app.skills 는 Assembly 를 만들 때 읽는다 (두뇌는 app.skills 를 import 안 함).
"""

from __future__ import annotations

import math
import random
import re
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass

from app.core import grasp_config
from app.core import hand_zone as hz
from app.core import workbench as wb
from app.core.arm_view import arm_view
from app.core.assembly_end import EndFlow
from app.core.safety_gate import MESSAGES as GATE_MESSAGES
from app.core.types import SkillResult

# 가드레일이 World State 를 못 믿거나 쓸 팔이 없어 거절한 말 (STATE_INVALID). 팔이 막 움직인 뒤 ·
# 작업대 계산이 늦을 때 몇 초씩 나와 되풀이 말이 되므로, 조립 흐름은 말하지 않고 기다린다
# (12/17 사용자). 검사는 그대로 — 통과할 때까지 집지 않는다. 기록(step)에는 계속 남는다
GATE_STATE_WAIT = GATE_MESSAGES["STATE_INVALID"]


def _opening_piece(counts: dict[str, int], previous: str | None) -> str | None:
    """상위 세 후보(경계 동점 포함)에서 해답 수에 비례해 뽑는다."""
    ranked = sorted((p for p, n in counts.items() if n > 0), key=lambda p: (-counts[p], p))
    if not ranked:
        return None
    cutoff = counts[ranked[min(2, len(ranked) - 1)]]
    pool = [p for p in ranked if counts[p] >= cutoff]
    weights = [counts[p] * (0.25 if p == previous else 1) for p in pool]
    return random.choices(pool, weights=weights, k=1)[0]


# 말 전체가 아래 꼴일 때만 받는다 (띄어쓰기 · 문장부호 빼고). "조립 시작하지 마" 같은 말은 아니다
_LEAD = r"(?:응|네|예|그래|좋아|자|이제|그럼|그러면)*"
_DO = r"(?:해요?|해줘요?|해주세요|해줄래요?|해주실래요|하자|합시다)"
_GIVE = r"(?:줘요?|주세요|줄래요?|주실래요)"
_ASM = r"(?:(?:(?:아까)?(?:하던|멈춘))?조립을?)"
_START = re.compile(
    rf"{_LEAD}(?:{_ASM}(?:다시)?시작{_DO}?|다시{_ASM}시작{_DO}?|{_ASM}(?:다시)?{_DO}|다시{_ASM}{_DO})"
)
# 이어 달라는 말은 새 조립의 동의로 쓰지 않는다. 두뇌가 이전 조립 상태를 확인한다.
_KEEP_ON = r"(?:이[어여]서?|계속|마저)"
_RESUME = re.compile(
    rf"{_LEAD}(?:"
    rf"(?:{_ASM}|(?:아까)?하던(?:거|것|일)을?)?(?:다시)?"
    rf"(?:{_KEEP_ON}(?:진행|조립)?{_DO}|{_KEEP_ON}{_GIVE}|이어(?:서)?가(?:자|요|줘요?|주세요)|"
    rf"재개{_DO})"
    rf"|{_ASM}(?:{_KEEP_ON}|재개)"
    rf"|나머지(?:조각)?(?:들)?(?:도|을|를)?(?:다|마저)?{_GIVE})"
)
# 혼자 쓰면 사람끼리 하는 말과 헷갈린다 — "조립을 이어서 할까요?" 의 대답으로만 받는다
_RESUME_REPLY = re.compile(rf"{_LEAD}(?:계속|이[어여]서|재개|다시(?:시작)?{_DO})")
_UNSTOP = re.compile(
    r"\s*(?:비상\s*)?정지(?:를|도)?\s*(?:풀고|풀어\s*주고|해제하고)(?:\s*나서)?[\s,]*(.+)"
)
_FOLD_FIRST = re.compile(
    r"(?:(?:두|양|로봇)?팔을?)?(?:먼저|다시)*"
    r"접(?:고(?:나서)?|었다가?|은(?:다음|뒤|후)에?)(?:그리고)?(.+)"
)
_FOLD_LAST = re.compile(
    r"(.+?)(?:하고(?:나서)?|끝나면|끝나고|끝내고|다하면|한(?:다음|뒤|후)에?)"
    r"(?:(?:두|양|로봇)?팔을?)?접(?:어|자|어줘요?|어주세요|어요)"
)


# 경우의 수 0 (#234 A4): 조립을 멈추지 않고 사람이 조각을 원래 자리에 돌려놓기(E3)를 기다린다
NO_WAY = "이 조각으로는 완성할 수 있는 경우가 없어요. 원래 자리로 돌려 주세요."
# 손바닥 전달 중 손을 뺌 (#234 E6)
KEEP_ASK = "계속 받으시겠습니까?"
# 조립 흐름이 집어 들고 기다린다는 안내 (시작 · 사람 첫 조각 뒤)
HOLD_WORDS = "띠 위에 손을 펴면 드릴게요."  # 핵심만 (12/14)
TRIES = 2  # 한 조각을 집어 보는 횟수 (실패 1번은 다시 해 본다)
# 계획에서 거절된 조각을 다시 집어 볼 만큼 옮겼나 (비전 흔들림보다 크게)
MOVED_MM, MOVED_DEG = 5.0, 5.0
LOOK_MORE = 3  # 방향을 모르는 조각은 사진을 이만큼 더 본 뒤에 못 집는다고 한다 (결정 10)
# 되돌리기 직전 칸을 다시 볼 때, 작업을 시작한 뒤 찍힌 화면을 이만큼까지 기다린다 (Codex F4-1).
# 조각 하나 인식에 2~9초 걸린 기록이 있다 (docs/guide/camgrasp-1209.md) — 그보다 넉넉히.
# 기다리는 동안 팔은 쥔 채 서 있고, 정지되면 바로 그만둔다
FRESH_WAIT_S = 12.0
# 되돌리기 옆 물체: 집을 때 화면과 같은 종류가 이만큼 안에 같은 방향으로 있으면 "그대로 있던 것"
SAME_MM = 10.0
SAME_DEG = 10.0
# 펴다가 손 정지로 선 팔(B5)을 이어 펴기 전에 보는 관절 차이 한도 (도). 넘으면 손이 팔을 밀었다고
# 보고 모두 세운다. 실물 팔의 멈춘 뒤 떨림 크기는 확인 전 — 실험실에서 다시 본다
CUT_TOL_DEG = 3.0
# "팔 N 펴기를 이어 갈까요?" 를 두뇌가 버렸을 때(다른 말 · 다른 질문) 다시 묻기까지 기다리는 시간
CUT_ASK_AGAIN_S = 10.0
DROP_WAIT_S = 3.0  # 쥔 뒤 건넴 띠 손을 기다리는 시간 — 지나면 빈 전달 칸에 놓는다 (D-08 "약 3초")
CLEAR_GAP_S = 0.5  # 손 감지 결과 사이가 이보다 길면 이만큼만 "손 없음" 으로 센다 (R9-F4)
NEW_HAND_MM = 100.0  # 여는 중 놓을 곳 밖의 손이 앞 자리에서 이보다 멀면 새로 나타난 손 (R9-F7)


def _flat(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum())


def is_start(text: str) -> bool:
    """ "조립 시작" · "이어서 줘" 류의 말인가 (말 전체 — 띄어쓰기 · 문장부호 무시)."""
    return bool(_START.fullmatch(_flat(text))) or is_resume(text)


def is_resume(text: str) -> bool:
    """이전 조립에만 적용할 명령인가. "계속해?" 처럼 묻는 말은 아니다 ("…줄래?" 는 부탁)."""
    t = _flat(text)
    if text.rstrip().endswith("?") and not re.search(r"(?:줘|주세요|래)요?$", t):
        return False
    return bool(_RESUME.fullmatch(t))


def is_resume_reply(text: str) -> bool:
    """ "이어서 할까요?" 에만 대답이 되는 짧은 말인가 ("계속" · "다시 시작해")."""
    return not text.rstrip().endswith("?") and bool(_RESUME_REPLY.fullmatch(_flat(text)))


def after_release(text: str) -> str | None:
    """ "정지 풀고 이어서 해 줘" 면 뒤의 조립 말, 아니면 None."""
    m = _UNSTOP.fullmatch(text)
    return m[1] if m and is_start(m[1]) else None


def fold_mix(text: str) -> str | None:
    """접기와 조립을 한 문장에 시켰나: "fold" = 접기가 먼저, "assemble" = 조립이 먼저."""
    t = _flat(text)
    asked = text.rstrip().endswith("?")
    if asked and not re.search(r"(?:줘|주세요|래)요?$", t):
        return None
    m = _FOLD_FIRST.fullmatch(t)
    if m and (is_start(m[1]) or re.fullmatch(rf"{_ASM}", m[1])):
        return "fold"
    m = _FOLD_LAST.fullmatch(t)
    if m and (re.fullmatch(rf"{_LEAD}(?:다시)?{_ASM}(?:이|다|다시)?(?:시작)?", m[1])):
        return "assemble"
    return None


def piece_name(piece: str) -> str:
    return f"{piece.removeprefix('soma_').upper()} 조각"


def arm_name(arm_id: str) -> str:
    return "팔 " + arm_id.rsplit("_", 1)[-1] if arm_id.startswith("follower_") else arm_id


@dataclass
class Job:
    # "pick" (집어 들고 기다리기) | "give" (손 위에 놓기) | "drop" (전달 칸에 놓기)
    # | "back" (대기 자리로 돌아가기) | "putback" (집은 자리에 되돌리기, F4)
    # | "setdown" (종료: 그 자리에 내려놓기)
    kind: str
    piece: str
    m: dict  # hub 작업
    t0: float  # 두뇌 시계로 시작한 시각
    oid: str = ""  # 집는 물건 id (World State). drop 이면 놓을 전달 칸 id, putback 이면 수납칸 id
    release: Future[float] | None = None
    release_announced: bool = False


@dataclass(frozen=True)
class PalmLook:
    """지금 위 카메라에서 손바닥 모델(hand3_v3)이 본 것. 좌표는 놓을 곳 기준 매트 mm (보정 뒤).

    결과가 없거나 낡았으면 둘 다 빈 목록 (안 보이는 것과 같다).
    """

    palms: tuple[tuple[float, float], ...] = ()  # 손바닥이 위인 손의 손바닥 중심
    grips: tuple[tuple[float, float], ...] = ()  # 손바닥 위 그리퍼 도착
    t: float = 0.0  # 그 위 카메라 화면을 받은 시각 (time.time)


class Assembly(EndFlow):
    """조립 흐름 상태와 다음 할 일.

    hub: start_job(arms=...) · arm_stops · estop · skill_arms 를 쓴다.
    make_skill(arms): app.skills.band_handover.BandHandover 와 같은 모양
        (pick_hold · hand_over · usable).
    settings: band_handover.Settings (띠 나누는 x · 왼쪽 · 오른쪽 팔).
    world_state(): 지금 World State (interfaces 1장 dict). storage_arm: 수납칸 → 그 칸 팔.
    gate(object_id, ws): 그 조각을 건네는 계획을 공통 Gate 로 검사 → 문제면 이유, 괜찮으면 None.
    guard(arm): 작업을 시작하기 직전(hub 잠금 안) 그 팔을 움직이면 안 되는 이유. 없으면 None.
    hands(): 마지막 손 감지의 손마다 판단 (두뇌 hand_seen 의 views, 모르면 None).
    bench: 다음 것 고르기 (app/core/workbench.py). 없으면 소마 (next_pieces 로).
    used(): 사람이 쓴 조각 순서 (전달 칸에서 사라짐 · 손에 건넴). None 이거나 함수가 None 을
        돌려주면 "건넨 것 = 쓴 것" 으로 본다 (두뇌의 쓴 조각 목록이 붙기 전 · 12/07 동작).
    handover_slot: 팔 → 그 팔이 놓는 전달 칸 id. 없는 팔은 전달 칸에 놓지 않는다 (손에만).
    palm_look(): 그리퍼 도착을 아는 손바닥 모델(hand3_v3)이 지금 본 것. 모델이 없거나 v2 면 None
        → 도착을 보지 않고 예전처럼 손 위치로 놓는다.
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
        bench: wb.Workbench | None = None,
        used: Callable[[], list[str] | None] | None = None,
        handover_slot: Mapping[str, str] | None = None,
        drop_wait_s: float = DROP_WAIT_S,
        unfold: Callable[[SkillResult, Mapping, dict, Callable], bool | SkillResult] | None = None,
        palm_look: Callable[[], PalmLook | None] = lambda: None,
        fold: Callable[[str, Mapping, dict, Callable], str | None] | None = None,
        loose_above_y: float | None = None,
        retry_other: bool = False,
        note: Callable[[str, dict], object] = lambda kind, data: None,
        rules: grasp_config.GraspConfig | None = None,
        cube: Callable[[], tuple[dict | None, float | None] | None] | None = None,
    ):
        from app.core import soma

        self.hub = hub
        self.make_skill = make_skill
        self.settings = settings
        self.world_state = world_state
        # 팔 쪽마다 믿는 화면 (결정 1-3): () → WorldLoop.latest(by_arm=True). runtime 이 기능을 켰을
        # 때만 끼운다. None 이면 예전처럼 두 팔이 모두 멈춘 화면(world_state)만 쓴다
        self.world_by_arm: Callable[[], dict | None] | None = None
        # 손 높이 (결정 20) · 위에서 가려진 손을 측면으로 확인 (결정 22). runtime 이 설정이 켜졌을
        # 때만 끼운다: (팔, 놓을 곳) → 손 윗면 높이 mm 또는 None(모름) · 손이 그대로면 True
        self.hand_top: Callable[[str, tuple[float, float]], float | None] | None = None
        self.side_still: Callable[[str, tuple[float, float]], bool] | None = None
        self.storage_arm = dict(storage_arm)
        # 칸 밖에 놓인 조각도 집는 곳: 이 y 보다 로봇 쪽 (결정 5-b). None = 수납칸 조각만
        self.loose_above_y = loose_above_y
        # 빗나간 뒤: 그 뒤 찍힌 사진으로, 빗나간 잡는 법은 뒤로 미루고 다시 집는다 (결정 17)
        self.retry_other = retry_other
        self.note = note  # 빗나간 자리 기록 (종류, 내용)
        self.rules = rules or grasp_config.load()  # resume_auto · back_any_slot · stop_one_arm
        self.missed: dict[str, set[str]] = {}  # 조각 → 빗나간 잡는 법 (grasp_key)
        self.gate = gate
        self.guard = guard
        self.hands = hands
        self.palm_look = palm_look
        # 빈 집게로 놓친 팔을 접힌 자세로 (작업 스레드).
        # (팔, 팔들, World State, 취소) → None: 접음 · 글: 못 접은 까닭.
        # fold_after_miss 가 켜졌을 때만 쓴다 (12/17 사용자)
        self.fold = fold
        # 큐브 판독 마지막 보고: () → (CubeReport.to_dict(), 읽은 화면 시각) 또는 None.
        # 두뇌가 만든 뒤 runtime 이 판독 스레드(CubeLoop.latest)를 끼운다. None 이면 판독 없이
        self.cube = cube
        self.advisor = None
        # 판독 스레드가 멈춘 이유를 묻는 함수 (잘 읽고 있으면 None 을 돌려준다)
        self.cube_why: Callable[[], str | None] | None = None
        self.cube_rep: dict | None = None  # 마지막으로 본 판독 보고 (이유를 말할 때)
        self.cube_held: str | None = None  # 판독 때문에 새 집기를 미루나: "unsure" | "no_way"
        self.cube_ask_t: float | None = None  # 이 시각까지 그대로면 묻는다
        self.cube_skip = False  # 사람이 판독 없이 이어 가라고 했다 (확실한 판독이 오면 풀린다)
        self.screen_rank = None  # 실시간 판독 화면과 같은 자리별 해답 수 순서
        # 빈 큐브의 첫 조각을 판독 화면에서 받는다 (집을 수 있는 조각들 → 화면 추첨 조각, 12/16)
        self.screen_opening: Callable[[set], str | None] | None = None
        # 판독기 주도 조립 (reader_plan.ReaderPlan, docs/intent/reader-led-assembly.md). runtime 이
        # config/cube_live.yaml reader_led 로 끼운다. 있으면 다음 조각 · 건넬 차례 · 되돌리기를
        # 판독기 계획만 따른다 (해답 수 · LLM 으로 고르지 않음)
        self.plan = None
        self.plan_arm: dict[str, str | None] = {}  # 계획 조각 → 집을 팔 (마지막으로 본 자리)
        # 모든 팔을 세우고 조립을 멈추는 대신 (_halt) 그 팔만 세웠다가 (자동 풀림) 대기 자리로 돌려
        # 이어 간다. 못 집은 조각은 다른 조각 뒤로 미룬다. runtime 이 config/grasp.yaml keep_going
        # 으로 켠다 (12/16 사용자: 정지는 Pico 가 맡음).
        # 정지 명령 자체가 실패하면 예전처럼 모두 세움
        self.keep_going = False
        # 건넬 때 처음 본 손바닥 자리에 고정해 놓고 손 · 도착을 다시 보지 않는다. runtime 이
        # config/grasp.yaml palm_fixed 로 켠다 (12/17 사용자: 받는 손은 움직이지 않음)
        self.palm_fixed = False
        # 못 집으면 접힌 자세로 갔다가 그 뒤 찍힌 위 카메라 화면으로 다시 보고 집는다. runtime 이
        # config/grasp.yaml fold_after_miss 로 켠다 (12/17 사용자: 대기 자리 팔이 조각을 가렸다)
        self.fold_after_miss = False
        self.screen_skip = set()
        self.last_opening: str | None = None
        self.opening: str | None = None
        self.cube_at: float | None = None  # 마지막으로 본 판독 화면 시각 (같은 보고를 다시 안 봄)
        self.cube_ok: dict[str, frozenset] = {}  # 받은 판독: 확실히 읽은 조각 → 칸 (읽은 순서)
        self.cube_used: list[str] = []  # 판독으로 센 쓴 조각 (칸에서 안 보일 때만)
        # 지난 조립 때 큐브에 있던 조각 — 판독이 큐브에서 한 번 빠진 것으로 볼 때까지 안 받는다.
        # None = 조립을 시작할 때 판독이 아직 없었다 → 처음 오는 판독의 조각으로 정한다 (R1-F5)
        self.cube_stale: set[str] | None = set()
        # 수납칸에 돌아온 조각 → 그때 판독이 말한 옛 칸. 판독이 그 조각을 빼거나 다른 칸으로 읽을
        # 때까지 옛 칸을 다시 받지 않는다 (R1-F4)
        self.cube_block: dict[str, frozenset] = {}
        # 마지막 판독이 애매하다 (판독기는 다음 읽기까지 애매함을 달아 둔다) — 그동안은 판독을 쓰지
        # 않고 조각 종류만으로 (결정 6, R1-F3). 받은 것(cube_ok)은 두고, 애매함이 풀리면 다시 쓴다
        self.cube_unsure = False
        self.cube_said: dict[str, frozenset] = {}  # 마지막으로 알림을 판단한 큐브 모습
        self.clock = clock
        self.heartbeat_s = heartbeat_s
        self.next_pieces = next_pieces or soma.next_pieces
        # 기본은 소마. next_pieces 는 테스트가 나중에 바꿔 끼울 수 있어 그때그때 읽는다
        self.bench = bench or wb.SomaBench(
            lambda seq: self.next_pieces(seq), memo=next_pieces is None
        )
        self.pieces = tuple(self.bench.items)
        self.used_fn = used
        self.handover_slot = dict(handover_slot or {})
        self.drop_wait_s = drop_wait_s
        self.fresh_wait_s = FRESH_WAIT_S
        self.table_unknown = False
        # 집기가 팔 자세(접힘 · 범위 밖) 때문에 계획에서 멈추면 팔을 펴 본다 (작업 스레드, R3).
        # (집기 결과, 팔들, World State, 취소) → False: 펼 것 아님 · True: 폈음 · 결과: 못 폈음
        self.unfold = unfold
        self.unfold_failed: dict[str, str] = {}  # 펴지 못한 팔 → 이유 ("조립 시작" 까지 안 씀)
        # 일하다가 팔 하나만 선 팔. "kind": 하던 일 (Job.kind), "human": 사람이 화면에서 풀어야 함
        # (부하 · 온도) — 풀리면 밀림을 보지 않고 이어 간다 (사람이 팔을 확인했다).
        # 펴다가 손 정지(팔 하나)로 선 팔 (B5) → {"q": Skill 이 선 직후 읽은 관절,
        # "state": "stopped" (손이 빠지길 기다림) · "asked" (이어 펼지 물음) · "go" (사람이 "응"),
        # "clear": 손이 빠진 뒤 화면 시각을 적었나, "again": 버린 질문을 다시 물을 시각}.
        # 손이 빠지면 묻지 않고 이어 간다 (결정 3-2, 12/11). resume_auto 를 끄면 예전처럼 사람이
        # "응" 해야 이어 편다. 팔이 다시 움직인 결과가 오면 지운다
        self.cut: dict[str, dict] = {}
        self.unfolded_at: dict[str, float] = {}  # 편 팔 → 편 것이 끝난 시각 (그 뒤 화면만 씀)
        # 건넨 기록: (조각, 건넨 곳 — 전달 칸 id 또는 "hand", 그때 쓴 조각 수), 건넨 순서
        self.given: list[tuple[str, str, int]] = []
        self.held_t: dict[str, float] = {}  # 팔 → 조각을 쥔 시각 (두뇌 시계)
        self.held_geom: dict[str, dict] = {}  # 팔 → 쥔 조각 모양 (pick_hold observations["held"])
        self.astray: set[str] = set()  # 대기 자리 밖에 선 팔 (전달 칸 쪽) — 돌아온 뒤 다른 일
        self.adrift: set[str] = set()  # 그중 수납칸 쪽에 선 팔 — 그 자리에서 들어 돌아온다 (3-2)
        self.reopen: set[str] = set()  # 그중 쥐다가 선 팔 — 들기 전에 그 자리에서 집게부터 연다
        # 전달 칸에 놓기가 계획에서 거절된 팔 → (그 조각, 이유). 조각이 None 이면 팔 전체
        # (가르친 자세 없음 등). 조각 모양 때문이면 그 조각을 놓아 보낸 뒤 풀린다 (P2-6)
        self.no_drop: dict[str, tuple[str | None, str]] = {}
        # 전달 칸 → "placed" (놓았고 아직 카메라가 못 봄) | "seen" (봄). 카메라가 빈 칸으로 다시
        # 볼 때까지 그 칸은 찬 것으로 본다 (카메라가 늦어 놓은 칸에 또 놓지 않게)
        self.slot_wait: dict[str, str] = {}
        self.told: set[tuple[str, str]] = set()  # 이미 말한 건너뛴 조각 (조각, 처리)
        self.ask: dict | None = None  # 두뇌가 가져갈 질문 {"piece", "slot", "prompt"}
        self.asking: dict | None = None  # 두뇌가 가져가 답을 기다리는 질문
        self.tidy: list[str] = []  # "정리할까요?" 에 "응" 한 조각 (정리 흐름이 가져감)
        # 손바닥 전달 중 손을 뺀 팔 (#234 E6): "ask" = "계속 받으시겠습니까?" 대답을 기다림,
        # "palm" = "응" — 둘 다 손바닥만 기다리고 전달 칸에 놓지 않는다. "아니" 면 지운다
        self.keep: dict[str, str] = {}
        # 사람이 "B 조각 줘" 로 달라고 한 쥔 조각 (12/17 사용자: 쥔 채 못 내리면 달라고 할 때 무조건
        # 건넨다). 순서 · 조립이 멈췄는지와 상관없이 그 팔 쪽 건넴 띠에 멈춘 손바닥이 보이면 놓는다
        self.give_asked: set[str] = set()
        # 놓친 뒤 대기 자리에서 집게를 닫아 보니 무언가 끼어 있던 팔 (12/17 사용자) — 건네지 않고
        # 집은 칸 (또는 가까운 빈 칸) 에 되돌린다 (place_back)
        self.send_back: set[str] = set()
        # "응" 한 조각: 건넨 기록(placed · given)은 그대로 두고 (두뇌가 건넨 순서로 쓴 조각을
        # 적는다) 다음 조각 고르기 · 전달 칸 판단에서만 뺀다. 다시 건네면 풀린다
        self.aside: set[str] = set()
        # 지난 조립에서 쓴 조각 — 두뇌의 쓴 조각 목록에 아직 남아 있다 (로봇이 다시 집을 때
        # 빠짐). 목록에서 한 번 빠질 때까지 이번 조립에서는 쓴 것으로 세지 않는다
        self.stale: set[str] = set()
        self.active = False
        # 정지(■ · 손 · 모두 세움)로 멈춘 조립: 정지를 풀면 두뇌가 "이어서 할까요?" 를 묻는다
        # (12/15 사용자 결정 — 풀자마자 움직이지는 않는다). start() 에서 지운다
        self.paused = False
        # 사람이 첫 조각을 놓고 시작함 (F3 · 12/10 사용자 결정): 사람이 수납칸에서 첫 조각을
        # 가져간 것(두뇌의 쓴 조각)을 볼 때까지 팔은 펴지도 집지도 않는다
        self.person_first = False
        self.done_count = 0  # 조각을 다 건네 잘 끝난 조립 수 (두뇌가 끝난 뒤 쉬는 자세로, R5)
        self.placed: list[str] = []  # 사람 손에 건넨 조각 (순서대로)
        self.holding: dict[str, tuple[str, str]] = {}  # 팔 → (조각, 물건 id) 쥐고 기다리는 중
        self.order: list[str] = []  # 쥐었거나 집는 중인 조각 (집기 시작한 순서)
        self.jobs: dict[str, Job] = {}
        self.fails: dict[str, int] = {}
        self.excluded: set[str] = set()  # 두 번 못 집어 뺀 조각 (사람이 직접 놓음)
        # 계획에서 거절된 조각 → (그때 자리 x, y, 방향, 이유). 팔이 움직이지 않았으므로 실패로
        # 세지 않고, 사람이 조각을 옮기거나 돌릴 때까지 다시 집지 않는다.
        self.unpickable: dict[str, tuple[float, float, float | None, str]] = {}
        # 같은 조각이 둘로 보일 때 (결정 7): 사람이 맞다고 한 자리 · 아니라고 한 자리들 (x, y),
        # 대답을 못 들어 다시 물을 시각
        self.same_yes: dict[str, tuple[tuple[float, float], str | None]] = {}  # 자리 · 칸
        self.same_no: dict[str, list[tuple[float, float]]] = {}
        self.same_again: dict[str, float] = {}
        self.looks: dict[str, tuple[float, int]] = {}  # 방향을 모르는 조각 → (본 사진 시각, 장수)
        self.pick_z: dict[str, float | None] = {}  # 집기 시작한 조각 → 그때 본 높이 (pose z)
        self.pick_pose: dict[str, tuple[float, float, float | None]] = {}  # 집기 시작한 조각 자리
        self.pick_slot: dict[str, str] = {}  # 집기 시작한 조각 → 그 수납칸 id
        self.pick_scene: dict[str, list] = {}  # 집기 시작한 조각 → 그때 보인 다른 물건 (ObjectInfo)
        self.held_from: dict[str, str] = {}  # 팔 → 쥔 조각을 집은 수납칸 id (되돌릴 곳, F4)
        # 집은 자리에 되돌리기가 계획에서 거절된 팔 → (그 조각, 이유). 그 조각을 놓거나 "조립
        # 시작" 까지 다시 해 보지 않는다 (팔은 안 움직였다)
        self.no_back: dict[str, tuple[str, str]] = {}
        self.wait_clear: set[str] = (
            set()
        )  # 건네기가 안 된 팔: 띠 그쪽 손이 한 번 빠질 때까지 기다림
        # 그중 그리퍼 도착이 안 보여 선 팔 → (놓을 곳, 손이 이어서 안 보인 초 · 보이면 None).
        # 그리퍼가 손을 가려 잠깐 놓칠 수 있어 arrival.hold_s 동안 이어서 안 보여야 뺀 것으로 본다
        self.no_arrival: dict[str, tuple[tuple[float, float], float | None]] = {}
        self.views_seen: list | None = None  # 마지막으로 본 손 목록 (새 손 감지 결과인지 가리려고)
        self.views_t = float("-inf")  # 그 목록을 처음 본 시각
        # 팔 → 놓을 손을 고를 때 잰 손 중심 → 손바닥 부분 중심 (mm, 손바닥 모델이 돌 때, #38)
        self.palm_shift: dict[str, tuple[float, float]] = {}
        self.waiting: str | None = None  # 마지막으로 말한 기다리는 이유 (같은 말 되풀이 안 함)
        self.speech_checks: dict[str, Callable[[], bool]] = {}  # tick 안내의 재생 조건
        self._delivery_notice: Job | None = None
        self.stop_seq = self._seq()  # 시작할 때의 ■ 정지 횟수 — 그 뒤 정지가 있었으면 멈춘다
        self._end_reset()  # [종료] (assembly_end)

    # ---------- 두뇌가 보는 것 ----------
    def arms_in_jobs(self) -> set[str]:
        """조립 작업이 도는 팔."""
        return {a for a, j in self.jobs.items() if not j.m["done"]}

    def band_arms(self) -> set[str]:
        """건넴 띠 쪽 일(집기 · 마저 펴기 · 손 위 건네기)만 하는 조립 작업 팔.

        두뇌 손 정지는 이 팔들만 전달 칸 손 표시를 보지 않는다. 전달 칸에 놓거나 그쪽에서
        돌아오는 팔(drop · back)은 전달 칸 가까이 손이 보이면 선다.
        """
        return {
            a
            for a, j in self.jobs.items()
            if not j.m["done"] and j.kind in ("pick", "give", "unfold") and a not in self.astray
        }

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
            "given": [{"piece": p, "to": w} for p, w, _ in self.given],
            "used": self._used(),
            "cube_used": list(self.cube_used),
            "astray": sorted(self.astray),
            "tidy": list(self.tidy),
        }

    # ---------- 시작 · 멈춤 ----------
    def is_new(self) -> bool:
        """새 조립인가: 지난 조립을 다 끝냈거나, 건넨 · 쥔 · 사람이 쓴 조각이 아직 없다.

        이때만 두뇌가 "조각 전달을 시작할까요?" 를 묻는다 (F3). 이어 하는 조립은 묻지 않는다.
        """
        return self._all_given() or not (self.placed or self.holding or self._used())

    def start(self, person_first: bool = False, *, resume: bool = False) -> str:
        """조립을 시작(또는 이어서)한다. 할 말을 돌려준다. 팔은 tick() 에서 움직인다.

        person_first: 사람이 첫 조각을 직접 가져가 놓는다 ("내가 할게", F3). 이미 쓴 조각이
        있으면 첫 조각은 끝났으니 무시한다.
        """
        if self.advisor is not None:
            self.advisor.reset()
        self.cube_held, self.cube_ask_t, self.cube_skip = None, None, False
        new = self.is_new()
        if self._all_given():
            self.placed, self.order, self.given, self.told = [], [], [], set()
            self.aside = set()
            getattr(self.bench, "seen", {}).clear()  # 새 큐브 (F6)
            self.stale = set(self._used_list() or ())
        if new and not self.jobs:
            self.opening = None
        if self.plan is not None:
            if new:
                self.plan.restart()
            else:
                self.plan.resume()  # 멈춘 조립 이어 하기 — 놓은 것 · 점선은 그대로
        if new:
            # 지난 큐브가 아직 판독에 남아 있을 수 있다 (앱을 새로 켠 때 포함) — 그 조각은 판독에서
            # 한 번 빠질 때까지 안 받는다. 판독은 조립 중에만 받으므로 지금 보고에서 바로 정한다
            got = self._cube_report()
            self.cube_stale = set((got[0] or {}).get("pieces") or {}) if got else None
            self.cube_ok, self.cube_used = {}, []
            self.cube_block, self.cube_said, self.cube_unsure = {}, {}, False
            if self.cube is not None:
                getattr(self.bench, "seen", {}).clear()
        self.fails, self.excluded = {}, set()  # 사람이 조각을 다시 놓았을 수 있다
        self.unpickable, self.looks = {}, {}
        self.same_yes, self.same_no, self.same_again = {}, {}, {}
        self.missed = {}
        self.send_back = {a for a in self.send_back if a in self.holding}
        self.unfold_failed = {}  # 사람이 팔을 옮겼을 수 있다
        self.cut = {}  # 사람이 다시 시작했다 — 이어 펴기 확인은 지금 관절에서 새로 세운 길로
        self.no_drop = {}
        self.no_back = {}
        # 전달 칸 쪽에 선 팔(astray)은 지우지 않는다 — 돌아온 것을 확인할 때까지 다른 일을
        # 시키지 않고 먼저 대기 자리로 돌린다 (Codex P1-2)
        # 놓았는데 카메라가 한 번도 못 본 칸: 사람이 "조립 시작" 으로 확인했으니, 이제 믿을 수
        # 있는 빈 칸을 한 번 보면 잊는다 (P2-3)
        # "이어서 줘"는 전달 칸을 비웠다는 확인이 아니다.
        if not resume:
            self.slot_wait = {sid: "seen" for sid in self.slot_wait}
        self.ask = self.asking = None
        self.keep = {}
        self._end_reset()
        self.active = True
        self.paused = False
        self.waiting = None
        self.wait_clear.clear()
        self._delivery_notice = None
        self.no_arrival.clear()
        self.stop_seq = self._seq()
        ws = self.world_state()
        seen = set() if ws is None else {o.get("cls") for o in ws.get("objects") or []}
        held = {p for p, _ in self.holding.values()}
        missing = [
            p for p in self.pieces if p not in self.placed and p not in held and p not in seen
        ]
        self.person_first = person_first and not self._used()
        first = "조립 시작할게요." if new else "조립 이어서 할게요."
        if self.person_first:
            words = "첫 조각은 직접 가져가 주세요."
        else:
            words = f"{first} {HOLD_WORDS}"
        if missing:
            words += f" {' · '.join(piece_name(p) for p in missing)}이 안 보여요."
        return words

    def stop(self, pause: bool = True) -> None:
        """조립을 멈춘다. pause: 정지로 멈춤 — 정지를 풀면 두뇌가 이어 할지 묻는다."""
        if pause:
            self._pause()
        else:
            self.paused = False
        self.active = False
        self.ending = False

    def _pause(self) -> None:
        """하던 조립이 정지로 멈춘다 — 정지를 풀면 이어 할지 묻게 적는다. 종료 중이면 아니다."""
        self.paused = self.paused or (self.active and not self.ending)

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
        self.speech_checks.clear()
        say: list[str] = []
        for arm, j in list(self.jobs.items()):
            done = j.m["done"]
            say += self._release_speech(arm, j, done=done)
            if done:
                del self.jobs[arm]
                say += self._finished(arm, j)
        if self.ending:
            return say + self._tick_end(fresh, danger)
        if not self.active:
            return say + self._give_asked_only(danger)
        if self.hub.estop or self._seq() != self.stop_seq:
            # 모두 정지가 있었다 — 그새 화면에서 풀었어도 대답 ("이어서 할까요?" · "조립 시작")
            # 전에는 다시 움직이지 않는다
            self._pause()
            self.active = False
            say.append("정지가 있어서 조립을 멈췄어요. 정지를 풀면 이어서 할지 여쭐게요.")
            return say
        # 판독기 계획: 계획대로 7개를 다 놓았으면 끝 (12/17 — 예전 판의 조각이 수납칸에 돌아와 쓴
        # 조각에서 빠져도, 남은 조각이 없어 멈춘 채 접지 않던 문제). 쥔 조각이 없을 때만.
        planned = self.plan is not None and self.plan.done() and not self.holding
        if (self._all_given() or planned) and not self.astray and not self.jobs and not self.cut:
            # 전달 칸 쪽에 선 팔이 돌아온 뒤에 끝낸다 (P2-1). 펴다가 선 팔(B5)도 마저 편 뒤에
            self.active = False
            self.done_count += 1
            handed = len(set(self.placed) - self.aside) >= len(self.pieces)
            words = "조각을 다 건넸어요." if handed else "조각을 다 썼어요. 조립 끝!"
            seq, count = self.stop_seq, self.done_count
            self.speech_checks[words] = lambda: (
                not self.active and self._seq() == seq and self.done_count == count
            )
            say.append(words)
            return say
        say += self._review()
        views = self.hands()
        self._forget_clear(views)
        if not fresh or None in danger or views is None:
            for entry in self.cut.values():
                # 손이 어느 팔 가까이인지 모른다 — 펴다 선 팔은 손이 빠진 것을 다시 본 뒤 찍힌
                # 화면부터 쓴다 (Codex B5-F4 재검토)
                entry["clear"] = False
            return say  # 손을 모르면 새로 움직이지 않는다
        stopped = set(self.hub.arm_stops)
        ws = self.world_state()
        side = self._views(ws)
        say += self._cube_sync(ws)
        self._note_slots(ws, side)
        for arm in sorted(self.astray):  # 전달 칸 쪽에 선 팔은 먼저 대기 자리로
            if arm in self.jobs or arm in danger or arm in stopped or arm in self.cut:
                continue
            if self.zone_ok(arm) if arm in self.adrift else self.slot_ok(arm):
                continue
            if arm in self.adrift and not (
                _valid(side[arm])
                and float(side[arm].get("timestamp") or 0.0)
                > self.unfolded_at.get(arm, float("-inf"))
            ):
                continue
            self._start_back(arm, side[arm])
        for arm in sorted(self.cut):  # 펴다가 손으로 선 팔 (B5) — 풀린 뒤 움직이기 전에 매번 본다
            entry = self.cut[arm]
            if arm in stopped or arm in danger:
                # 손이 가까이 있다 (선 팔은 arm_stops, 쉬는 팔은 danger 로만 보인다, Codex B5-F4)
                # — 빠지면 그 뒤 화면부터 다시 기다린다
                entry["clear"] = False
                continue
            if arm in self.jobs or arm in self.unfold_failed:
                continue
            unfolding = entry.get("kind", "unfold") == "unfold"
            # 쥐다가 선 팔은 사람이 풀었어도 밀렸으면 안 된다 — 다른 높이에서 열면 조각이 떨어진다
            pushed = arm in self.reopen or not entry.get("human")
            why = self._cut_moved(arm, pushed=pushed)
            if why:
                what = "을 펴다가" if unfolding else "이"
                return say + self._halt(f"{arm_name(arm)}{what} 멈춘 뒤 {why}.", arm)
            if not entry["clear"]:
                # 손이 빠진 뒤 찍힌 작업대 화면으로만 고른다 — 선 동안 사람이 조각을 옮겼을 수 있다
                entry["clear"] = True
                self.unfolded_at[arm] = self.clock()  # 작업대 시각과 같은 시계 (앱: time.time)
            if not unfolding:
                # 하던 일로 돌아간다: 집던 팔은 새 화면으로 다시 고르고, 쥔 팔은 아래 흐름이 잇는다
                del self.cut[arm]
                say.append(f"{arm_name(arm)}은 하던 일을 이어 갈게요.")
                continue
            if entry["state"] == "stopped" and self.rules.resume_auto:
                entry["state"] = "go"  # _pick_next 가 손이 빠진 뒤 찍힌 화면으로 마저 편다
                say.append(f"{arm_name(arm)} 펴기를 이어 갈게요.")
                continue
            if (
                entry["state"] == "stopped"
                and self.ask is None
                and self.asking is None
                and self.clock() >= entry.get("again", 0.0)
            ):
                # 사람이 팔을 보고 정한다 — "응" 전에는 이 팔을 움직이지 않는다 (12/10 사용자 결정)
                entry["state"] = "asked"
                self.ask = {
                    "kind": "unfold",
                    "arm": arm,
                    "piece": "",
                    "prompt": f"{arm_name(arm)} 펴기를 이어 갈까요?",
                }
        if self.person_first:
            used = self._used()
            if not used:
                return say  # 사람이 첫 조각을 가져갈 때까지 집지도 펴지도 않는다 (F3)
            self.person_first = False
            say.append(f"{piece_name(used[0])}을 가져가셨네요. 다음 조각 들고 기다릴게요.")
        say += self._send_back(ws, danger | stopped)
        due = self._due()
        giving = any(j.kind in ("give", "drop") for j in self.jobs.values())
        for arm, (piece, _) in list(self.holding.items()):
            if arm in self.jobs or arm in danger or arm in stopped or arm in self.wait_clear:
                continue
            if arm in self.send_back:
                continue  # 끼인 조각은 건네지 않고 칸에 되돌린다 (_send_back)
            if arm in self.astray or arm in self.cut:
                continue
            hand = self._band_hand(views, arm, still=True)
            if giving:
                continue  # 한 번에 하나씩 — 건넨 뒤 순서를 다시 본다
            if hand is None:
                if piece == due:
                    started, words = self._maybe_drop(arm, piece, views, side[arm])
                    say += words
                    giving = giving or started
                continue
            if piece != due and piece not in self.give_asked:
                # 먼저 집은 조각을 먼저 놓아야 집을 때 본 해답이 이어진다 (달라고 한 조각은 예외)
                if due is not None:  # 건넬 것이 없으면 (막힘) 아래에서 한 가지 말만 한다
                    say += self._wait(self._due_words(due))
                continue
            say += self._start_give(arm, piece, hand)
            giving = True
        stuck = due is None and bool(self.holding) and not self._picking()
        # 어느 쪽 화면이든 비어 있으면 장면을 다시 볼 때까지 막힘 판단을 미룬다.
        stuck = stuck and not self._table_unknown(ws)
        away = danger | stopped | self.astray | set(self.cut)
        picked = self._pick_next(danger | stopped | self.astray)
        if self.plan is not None:
            # 판독기 계획에 없는 쥔 조각 (못 집어 계획이 바뀜) 만 되돌린다. 다른 팔 일은 기다리지
            # 않는다 — 되돌릴 팔 자신이 쉬고 있으면 된다
            if not self.active:
                return say + picked  # 계획이 막혀 조립을 멈췄다 (_plan_miss)
            stray = self._plan_strays()
            if stray and not self._table_unknown(ws) and not self.table_unknown:
                return say + self._put_back(ws, away) + picked
            return say + picked
        stuck = stuck and not self.table_unknown
        if stuck and self.active and not self.jobs:
            # 막힘 (F4): 건넬 쥔 조각이 없고 쉬는 팔이 집기도 시작하지 못했다 → 쥔 조각 되돌리기
            say += self._put_back(ws, away)
        elif stuck:
            say += self._wait(self._due_words(None))
        return say + picked

    def _views(self, ws) -> dict[str, dict | None]:
        """팔 → 그 팔이 믿어도 되는 화면. 기능을 껐으면 두 팔 모두 ws 그대로."""
        arms = (self.settings.left_arm, self.settings.right_arm)
        if self.world_by_arm is None:
            return dict.fromkeys(arms, ws)
        now = self.world_by_arm()
        return {a: arm_view(now, a) for a in arms}

    def _table_unknown(self, ws) -> bool:
        """_pick_next 가 작업대를 몰라 기다리는가 (화면 없음 · 팔이 움직인 뒤 새 화면 전)."""
        if ws is None:
            return True
        if self.unfolded_at:
            return float(ws.get("timestamp") or 0.0) <= max(self.unfolded_at.values())
        return False

    def _cand(self, seq) -> dict[str, int]:
        return self.bench.candidates(tuple(seq))

    def _used_list(self) -> list[str] | None:
        """두뇌의 쓴 조각 목록 그대로 (모르면 None)."""
        if self.used_fn is None:
            return None
        try:
            got = self.used_fn()
        except Exception:  # 쓴 조각 목록이 깨져도 조립은 건넨 순서로 이어 간다
            return None
        return None if got is None else list(got)

    def _used(self, cube: bool = True) -> list[str]:
        """사람이 쓴 조각 순서. 모르면 건넨 순서 (12/07 동작: 건넨 것 = 쓴 것).

        지난 조립에서 쓴 조각(stale)은 목록에서 한 번 빠진 뒤 다시 들어와야 센다.
        cube: 판독으로 센 조각(cube_used)도 뒤에 붙인다. 조립 끝 판단(_all_given)은 붙이지 않는다
        — 판독으로 조립 끝 · 쉬는 자세를 정하지 않는다 (결정 6 "2안", Codex R1-F1).
        """
        got = self._used_list()
        if got is None:
            base = list(self.placed)
        else:
            self.stale &= set(got)
            base = [p for p in dict.fromkeys(got) if p in self.pieces and p not in self.stale]
        if not cube:
            return base
        # 판독으로 센 조각 (큐브에 놓였고 칸에서 안 보임) 을 뒤에 붙인다
        return base + [p for p in self.cube_used if p not in base]

    def _all_given(self) -> bool:
        """조각을 다 건넸거나 사람이 썼나 ("정리할까요?" 에 "응" 한 조각은 안 건넨 것으로 센다).

        사람이 수납칸에서 직접 가져다 쓴 조각(used 에만 있음)도 센다 (P2-7).
        """
        done = (set(self.placed) - self.aside) | set(self._used(cube=False))
        return len(done) >= len(self.pieces)

    def _picking(self) -> bool:
        # 마저 펴기(B5)도 집기의 첫 걸음이다 — 예전에는 집기 작업 안에서 폈다
        return any(j.kind in ("pick", "unfold") for j in self.jobs.values())

    def _busy(self) -> list[str]:
        """쥐었거나 집는 중인 조각 (집기 시작한 순서)."""
        held = [p for p, _ in self.holding.values()]
        busy = set(held) | {j.piece for j in self.jobs.values() if j.kind == "pick"}
        return [p for p in self.order if p in busy] + [p for p in held if p not in self.order]

    def _line(self) -> tuple[list[str], list[str], list[str]]:
        """(쓴 순서, 이어 붙인 줄, 줄에 못 든 쥔 · 집는 조각).

        줄 = 쓴 순서 + 건넸지만 안 쓴 것(건넨 순서) + 쥔 · 집는 것(집은 순서) 중 이어지는 것
        (workbench.chain). 다음 조각은 이 줄 끝에서 고른다.
        """
        used = self._used()
        out = [p for p in self.placed if p not in used and p not in self.aside]
        busy = self._busy()
        line, skipped = wb.chain(self.bench, used, out + busy)
        return used, line, [p for p in busy if p in skipped]

    def _due(self) -> str | None:
        """지금 건넬 차례인 조각: 줄(_line)에 든 쥔 · 집는 조각 중 첫 조각.

        다음 조각을 고를 때 앞 조각들을 그 순서로 놓는다고 보고 골랐으므로 (_pick_next) 그 순서로
        건넨다. 사람이 다른 순서로 써서 이어지지 않게 된 조각은 건너뛴다 (쥔 채 둔다).
        """
        if self.plan is not None:
            # 판독기 계획: 점선 조각만 건넨다. 다음 조각은 점선 조각이 놓였다고 판독한 뒤에
            first = self.plan.current()
            return first if first in self._busy() and first not in self.placed else None
        _, line, _ = self._line()
        busy = set(self._busy())
        return next((p for p in line if p in busy), None)

    def _plan_strays(self) -> list[str]:
        """되돌릴 쥔 조각을 든 팔 (일하지 않는 팔만).

        - 판독기 계획에 없는 조각 (못 집어 계획이 바뀜)
        - 다음 조각인데, 아직 아무도 안 집은 지금 조각이 그 팔 쪽에 있다 — 그대로 두면 그 팔은
          지금 조각을 못 집고 다음 조각은 지금 조각이 놓이기 전에는 못 건네 서로 기다린다 (12/17)
        """
        want = set(self.plan.wanted())
        first = self.plan.current()
        need = None
        if first and first not in self._busy() and first not in self.placed:
            need = self.plan_arm.get(first)  # 지금 조각을 집을 팔 (마지막으로 본 자리)
        return sorted(
            a
            for a, (p, _) in self.holding.items()
            if a not in self.jobs and (p not in want or (a == need and p != first))
        )

    def _due_words(self, due: str | None) -> str:
        """건넬 차례인 조각을 받는 법."""
        for arm, (piece, _) in self.holding.items():
            if piece == due:
                side = "왼쪽" if arm == self.settings.left_arm else "오른쪽"
                return f"{side}의 {piece_name(piece)}부터 받아 주세요."
        if due is not None:
            return f"{piece_name(due)}을 먼저 집는 중이에요. 잠시 기다려 주세요."
        names = " · ".join(piece_name(p) for p, _ in self.holding.values())
        if self.plan is not None:
            return f"들고 있는 {names}은 판독기 계획에 없어요."
        return (
            f"들고 있는 {names}은 지금 순서로는 놓을 수 없어요. "
            "다른 조각을 먼저 쓰시거나, 조립을 멈추고 다시 시작해 주세요."
        )

    # ---------- 쓴 순서 다시 보기 (next-piece-flow.md 3장) ----------
    def _review(self) -> list[str]:
        """사람이 전달 칸 조각을 건너뛰고 다른 것을 먼저 썼으면 알리거나 물을 것을 정한다."""
        say: list[str] = []
        for sk in wb.skipped(self.bench, self._used(), self.given):
            key = (sk.piece, sk.action)
            if sk.action == "none" or key in self.told or sk.piece in self.aside:
                continue
            where, name = wb.slot_word(sk.slot), piece_name(sk.piece)
            if sk.action == "tell":
                self.told.add(key)
                say.append(f"{where}에 있는 {name}을 먼저 하셔야 해요.")
            elif self.ask is None and self.asking is None:  # 질문은 하나씩
                self.told.add(key)
                self.ask = {
                    "piece": sk.piece,
                    "slot": sk.slot,
                    "prompt": f"{where}에 있는 {name}은 안 쓰시나요? 정리할까요?",
                }
        return say

    def take_ask(self) -> dict | None:
        """두뇌가 물을 질문을 가져간다 (없으면 None). 답은 answer() 로."""
        q, self.ask = self.ask, None
        if q is not None and q.get("kind") == "unfold":
            if (self.cut.get(q["arm"]) or {}).get("state") != "asked":
                return None  # 그새 팔이 다시 섰거나 조립이 다시 시작됐다 — 묻지 않는다
        elif q is not None and q.get("kind") == "cube":
            if self.cube_held is None or self.cube_skip:
                return None  # 그새 판독이 확실해졌다
        elif q is not None and q.get("kind") == "keep":
            if self.holding.get(q["arm"], ("",))[0] != q["piece"]:
                self.keep.pop(q["arm"], None)
                return None  # 그새 건넸거나 놓았다 — 묻지 않는다
        elif q is not None and q.get("kind") == "same":
            if q["piece"] in self._busy() or q["piece"] in self._used():
                return None  # 그새 집었거나 사람이 썼다
        elif q is not None and not self._still_out(q["piece"]):
            return None  # 그새 사람이 썼다 — 묻지 않는다 (P2-5)
        if q is not None:
            self.asking = q
        return q

    def _still_out(self, piece: str) -> bool:
        """그 조각이 아직 전달 칸에 건넨 채 안 쓰였나 ("응" 으로 뺀 것 빼고)."""
        if piece in self._used() or piece in self.aside:
            return False
        return any(p == piece and w != "hand" for p, w, _ in self.given)

    def drop_ask(self) -> None:
        """두뇌가 질문을 버렸다 (새 말 · 정지 · 취소). 그 조각은 다시 묻지 않는다.

        "계속 받으시겠습니까?" (E6) 를 버리면 그 팔은 보통대로 (손이 없으면 전달 칸에 놓기)."""
        q, self.asking = self.asking, None
        if q is not None and q.get("kind") == "keep":
            self.keep.pop(q["arm"], None)
        elif q is not None and q.get("kind") == "same":
            self.same_again[q["piece"]] = self.clock() + CUT_ASK_AGAIN_S
        elif q is not None and q.get("kind") == "unfold":
            entry = self.cut.get(q["arm"])
            if entry is not None and entry["state"] == "asked":
                # 대답을 못 들었다 — 팔은 그대로 두고 잠시 뒤 다시 묻는다
                entry["state"] = "stopped"
                entry["again"] = self.clock() + CUT_ASK_AGAIN_S

    def answer(self, piece: str, yes: bool) -> str:
        """ "안 쓰시나요? 정리할까요?" · "계속 받으시겠습니까?" (E6) 의 대답. 할 말을 돌려준다."""
        q, self.asking = self.asking, None
        if q is not None and q.get("kind") == "keep":
            return self._keep_answer(q, yes)
        if q is not None and q.get("kind") == "unfold":
            return self._cut_answer(q["arm"], yes)
        if q is not None and q.get("kind") == "same":
            return self._same_answer(q, yes)
        if q is not None and q.get("kind") == "cube":
            if yes:
                return self.go_without_cube() or "이제 큐브를 읽었어요. 이어서 할게요."
            return "알겠어요. 큐브를 다시 읽을 때까지 기다릴게요."
        slot = q["slot"] if q and q.get("piece") == piece else ""
        name = piece_name(piece)
        if not self._still_out(piece):
            return f"{name}은 이미 쓰셨네요. 그대로 이어 갈게요."  # 묻는 사이 씀 (P2-5)
        if not yes:
            return (
                f"알겠어요. {name}은 {wb.slot_word(slot) if slot else '전달 칸'}에 그대로 둘게요."
            )
        # 다음 조각을 고를 때 이 조각을 쓸 것으로 보지 않는다 (건넨 기록은 그대로).
        # 전달 칸은 팔이 집지 않으므로 (의도 1절) 사람이 옮긴 뒤 정리 흐름이 가져간다.
        self.aside.add(piece)
        if piece not in self.tidy:
            self.tidy.append(piece)
        return (
            f"알겠어요. {name}은 빼고 이어 갈게요. 전달 칸은 팔이 닿지 않으니 "
            "수납칸 근처에 두시면 정리할게요."
        )

    def _keep_answer(self, q: dict, yes: bool) -> str:
        """ "계속 받으시겠습니까?" (#234 E6) 의 대답."""
        arm, piece = q["arm"], q["piece"]
        name = piece_name(piece)
        if self.holding.get(arm, ("",))[0] != piece:
            self.keep.pop(arm, None)
            return f"{name}은 이미 놓았어요."
        if yes:
            self.keep[arm] = "palm"
            return f"알겠어요. 건넴 띠에 손을 펴고 잠깐 멈추면 {name}을 놓아 드릴게요."
        self.keep.pop(arm, None)
        # 손이 없으면 바로 전달 칸을 본다 (기다린 시간을 다시 세지 않음)
        self.held_t[arm] = self.clock() - self.drop_wait_s
        slot = self.handover_slot.get(arm)
        where = wb.slot_word(slot) if slot else "전달 칸"
        return f"알겠어요. {where}이 비어 있으면 {name}을 거기에 놓을게요."

    # ---------- 같은 조각이 둘로 보일 때 (결정 7) ----------
    def _same(self, piece: str, ws) -> list[dict]:
        """그 조각으로 보이는 것 중 집을 후보 (수납칸 먼저, 점수 높은 순).

        팔이 집지 않는 곳(전달 칸 · 건넴 띠 · 사람 쪽)의 것과 사람이 아니라고 한 자리는 뺀다.
        사람이 맞다고 한 자리의 것이 있으면 그것만.
        """
        got = [
            o
            for o in ws.get("objects") or []
            if o.get("cls") == piece and self._pick_arm(o) is not None
            if not any(_near(o, at) for at in self.same_no.get(piece, ()))
        ]
        got = [o for o in got if self._is_yes(piece, o)] or got
        return sorted(got, key=lambda o: (o.get("slot_id") is None, -float(o["confidence"])))

    def _is_yes(self, piece: str, obj: dict) -> bool:
        """사람이 "그걸 집어" 라고 고른 것인가. 같은 칸 안에서 조금 밀린 것은 그대로 그것이다."""
        yes = self.same_yes.get(piece)
        if yes is None:
            return False
        at, slot = yes
        return _near(obj, at) or (slot is not None and obj.get("slot_id") == slot)

    def _gate_one(self, obj: dict, ws: dict) -> str | None:
        """그 물건을 건네는 계획 검사. 같은 조각 후보가 하나로 정해졌으면 나머지는 빼고 본다."""
        piece = obj["cls"]
        if self.rules.ask_same and len(self._same(piece, ws)) == 1:
            objs = [o for o in ws["objects"] if o.get("cls") != piece or o["id"] == obj["id"]]
            ws = dict(ws, objects=objs)
        return self.gate(obj["id"], ws)

    def _ask_same(self, piece: str, ws) -> bool:
        """후보가 둘 이상이면 하나를 짚어 묻는다. 사람이 정하기 전에는 그 조각을 집지 않는다."""
        if not self.rules.ask_same:
            return False
        same = self._same(piece, ws)
        if not same:
            return False
        # 고른 자리의 것이 안 보이면 다시 묻는다
        gone = piece in self.same_yes and not self._is_yes(piece, same[0])
        open_ = any(
            q is not None and q.get("kind") == "same" and q["piece"] == piece
            for q in (self.ask, self.asking)
        )
        if len(same) < 2 and not gone:
            return open_  # 묻는 중에 하나가 사라져도 대답 전에는 집지 않는다
        if self.ask is None and self.asking is None:  # 질문은 하나씩
            if self.clock() >= self.same_again.get(piece, 0.0):
                where = [_where_word(o) for o in same]
                self.ask = {
                    "kind": "same",
                    "piece": piece,
                    "at": _pose(same[0])[:2],
                    "slot": same[0].get("slot_id"),
                    "prompt": f"{piece_name(piece)}이 {' · '.join(where)}에 "
                    f"{'같이 ' if len(same) > 1 else ''}보여요. {where[0]} 것을 집을까요?",
                }
        return True

    # ---------- 판독 때문에 가만히 있을 때 ----------
    def go_without_cube(self) -> str | None:
        """판독을 기다리느라 멈춰 있으면 조각 종류만으로 이어 간다. 할 말 (안 멈췄으면 None).

        12/16 부터 조립은 판독을 기다리지 않으므로 (애매하면 조각 종류만으로 고름) cube_held 가
        서지 않아 늘 None 이다. 두뇌의 "이어서 줘" 길이 부르므로 남겨 둔다.
        """
        if self.cube_held is None or self.cube_skip:
            return None
        self.cube_skip = True
        self.cube_held = self.cube_ask_t = self.waiting = None
        return "알겠어요. 놓은 자리는 보지 않고 남은 조각을 이어서 드릴게요."

    def why_waiting(self) -> str:
        """조립 중인데 지금 무엇을 기다리나 ("이어서 줘" 의 대답). 움직이는 중 · 모르면 빈 글."""
        if any(not j.m["done"] for j in self.jobs.values()) or (
            self.table_unknown and not self.holding
        ):
            return ""
        if self.holding:
            return HOLD_WORDS
        return self.waiting or ""

    def _same_answer(self, q: dict, yes: bool) -> str:
        piece, at = q["piece"], tuple(q["at"])
        if yes:
            self.same_yes[piece] = (at, q.get("slot"))
            return "알겠어요. 그걸 집을게요."
        self.same_no.setdefault(piece, []).append(at)
        return "알겠어요. 그건 집지 않을게요."

    def _cut_answer(self, arm: str, yes: bool) -> str:
        """ "팔 N 펴기를 이어 갈까요?" (B5) 의 대답. "아니" 면 예전처럼 모두 세운다."""
        entry = self.cut.get(arm)
        if entry is None or entry["state"] != "asked":
            return f"{arm_name(arm)}은 이미 다시 움직였어요."
        if not yes:
            return " ".join(self._halt(f"알겠어요. {arm_name(arm)} 펴기를 이어 가지 않을게요."))
        why = self._cut_moved(arm)  # 묻는 사이 팔이 밀렸을 수 있다 — 대답 뒤에 다시 본다
        if why:
            return " ".join(self._halt(f"{arm_name(arm)}을 펴다가 멈춘 뒤 {why}.", arm))
        entry["state"] = "go"
        # 대답 뒤 찍힌 화면으로만 이어 편다 (묻는 동안 손 · 조각이 움직였을 수 있다)
        self.unfolded_at[arm] = self.clock()
        return f"알겠어요. {arm_name(arm)} 펴기를 이어 갈게요."

    def returned(self, piece: str) -> None:
        """사람이 쓴 · 받은 조각을 수납칸에 돌려놓았다 (#234 E3, 두뇌가 알림).

        건넨 기록에서도 빼 다시 고를 수 있게 하고, 그 조각의 집기 실패 · 뺌 · 못 집는 자리 기록은
        잊는다 (자리가 바뀌었다). 다음 tick 에 남은 조각으로 다시 계산한다 (A1).
        """
        if piece in self.placed:
            self.placed = [p for p in self.placed if p != piece]
            self.given = [g for g in self.given if g[0] != piece]
        self.aside.discard(piece)
        self.fails.pop(piece, None)
        for d in (self.same_yes, self.same_no, self.same_again):
            d.pop(piece, None)  # 자리가 바뀌었다 — 둘로 보이면 새로 묻는다
        self.missed.pop(piece, None)
        self.excluded.discard(piece)
        self.unpickable.pop(piece, None)
        self.told = {k for k in self.told if k[0] != piece}
        getattr(self.bench, "seen", {}).pop(piece, None)  # 큐브에서 빠졌다 (F6)
        self._cube_forget(piece)
        if self.waiting == NO_WAY:
            self.waiting = None  # 다시 계산한 결과가 또 0 이면 다시 말한다

    def _cube_forget(self, piece: str) -> None:
        """판독이 말한 그 조각의 칸을 버리고, 판독이 그 조각을 빼거나 다른 칸으로 읽을 때까지 같은
        칸은 다시 받지 않는다 (돌려놓은 조각을 옛 판독이 되살리지 않게, R1-F4)."""
        old = self.cube_ok.pop(piece, None)
        if old is not None:
            self.cube_block[piece] = old

    # ---------- 큐브 판독 (F6 · B7 · B14, 결정 6 "조건 붙인 2안") ----------
    def _cube_report(self) -> tuple[dict, float] | None:
        """판독 스레드의 마지막 보고 (보고 dict, 읽은 화면 시각). 없거나 깨지면 None."""
        if self.cube is None:
            return None
        try:
            got = self.cube()
        except Exception:  # 판독 쪽 잘못으로 조립이 멈추지 않게 — 판독 없이 (조각 종류만)
            return None
        if not got or got[0] is None or got[1] is None:
            return None
        return got[0], got[1]

    def _cube_sure(self, rep: dict) -> dict[str, frozenset] | None:
        """판독 보고 → 확실히 읽은 조각 → 칸. 보고 전체가 애매하면 None.

        애매함: 사람에게 물을 것(ambiguous) 있음 · 형식이 틀림. 손이 보여 기다리는 중(status "hand")
        은 _cube_sync 가 먼저 거른다 (앞 판독 그대로).
        조각마다 놓은 순서(order)의 마지막 표시가 'P' 인 것만 확실 — 'P?' (확실하지 않음) ·
        'P~' (확실하지 않아 옮김으로 봄) · 표시 없음은 빼고, 그 조각은 조각 종류만으로 본다.
        """
        try:
            if rep.get("ambiguous"):
                return None
            marks: dict[str, bool] = {}
            for name in rep.get("order") or []:
                n = str(name)
                base = n.lstrip("-").rstrip("?~").lower()
                marks[f"soma_{base}"] = not n.startswith("-") and n[-1:] not in ("?", "~")
            out: dict[str, frozenset] = {}
            for piece, cells in (rep.get("pieces") or {}).items():
                if piece not in self.pieces or not marks.get(piece):
                    continue
                got = frozenset(tuple(int(v) for v in c) for c in cells)
                if not got or any(len(c) != 3 for c in got):
                    return None
                out[piece] = got
            return out
        except (AttributeError, TypeError, ValueError):
            return None  # 형식이 틀린 보고는 애매함으로 본다

    def _in_slot(self, piece: str, ws) -> bool:
        """위 카메라가 그 조각을 수납칸이나 전달 칸에서 지금 보는가."""
        slots = set(self.storage_arm) | set(self.handover_slot.values())
        return any(
            o.get("cls") == piece and o.get("slot_id") in slots for o in ws.get("objects") or []
        )

    def _cube_sync(self, ws) -> list[str]:
        """새 판독을 받고, 믿을 수 있는 화면으로 쓴 조각을 다시 센다.

        - 받은 조각이라도 위 카메라가 수납칸 · 전달 칸에서 보거나 로봇이 쥐었거나 집는 중이면 큐브에
          없는 것으로 본다 (판독이 틀렸거나 사람이 꺼냈다).
        - 판독으로 센 조각이 수납칸에 다시 보이면 돌려놓은 것으로 처리한다 (returned).
        - 믿을 수 없는 World State 로는 세지 않는다 (받은 것은 두고 다음 화면에서).
        """
        if self.cube is None:
            return []  # 판독이 안 붙었다 (가짜 장비 · 시험) — 조각 종류만으로
        if self.plan is not None:
            return []  # 판독기 계획이 판독을 직접 받는다 (CubeLoop → ReaderPlan.observe)
        got = self._cube_report()
        if got is not None and got[1] != self.cube_at:
            rep, self.cube_at = got
            self.cube_rep = rep
            waiting = self._cube_waiting(rep)
            if self.cube_stale is None and not waiting:
                # 시작 뒤 첫 실제 판독 — 지금 큐브에 있는 것은 지난 것으로. 판독기는 켤 때 손이
                # 보인 것처럼(hand) 기다린 뒤 이미 놓인 조각을 읽으므로 그 빈 보고로는 정하지 않는다
                # (R1-F5)
                self.cube_stale = set(rep.get("pieces") or {}) if isinstance(rep, dict) else set()
            self._cube_unblock(rep)
            now = self._cube_sure(rep)
            if now is None or (self.screen_rank and len(now) != len(rep.get("pieces") or {})):
                # 애매한 판독 — 손이 보여 기다리는 중이어도 (한꺼번에 놓아 다시 읽을 때 'multi')
                self.cube_unsure = True
            elif waiting:
                pass  # 손이 보여 기다리는 중 — 큐브는 앞 판독 그대로
            else:
                self.cube_unsure = False
                self.cube_stale &= set(now)  # 확실히 다시 읽은 것만 남긴다
                now = {
                    p: c
                    for p, c in now.items()
                    if p not in self.cube_stale and self.cube_block.get(p) != c
                }
                self.cube_ok = now
        if not _valid(ws):
            return []
        busy = set(self._busy())
        storage = set(self.storage_arm)
        for p in list(self.cube_ok):
            if any(
                o.get("cls") == p and o.get("slot_id") in storage for o in ws.get("objects") or []
            ):
                if p in self.cube_used:
                    self.returned(p)  # 판독으로 센 조각을 수납칸에 돌려놓았다 (E3)
                # 다시 놓으면 새 판독으로 — 애매해 세지 않던 때 돌려놓아도 옛 칸은 막는다 (R1-F4)
                self._cube_forget(p)
        if self.cube_unsure:
            self.cube_used = []
            return self._apply_seen({}, quiet=True)  # 애매한 동안은 조각 종류만으로 (말 없이)
        seen = {p: c for p, c in self.cube_ok.items() if p not in busy and not self._in_slot(p, ws)}
        self.cube_used = list(seen)
        return self._apply_seen(seen)

    @staticmethod
    def _cube_waiting(rep) -> bool:
        """판독기가 손이 보여 기다리는 중인가 (그동안 보고는 앞 판독 그대로다)."""
        return isinstance(rep, dict) and rep.get("status") == "hand"

    def _cube_unblock(self, rep) -> None:
        """판독이 돌아온 조각을 큐브에서 뺐거나 다른 칸으로 읽었으면 막아 둔 옛 칸을 푼다."""
        try:
            pieces = rep.get("pieces") or {}
            for p, old in list(self.cube_block.items()):
                cells = pieces.get(p)
                if cells is None or frozenset(tuple(int(v) for v in c) for c in cells) != old:
                    del self.cube_block[p]
        except (AttributeError, TypeError, ValueError):
            return  # 형식이 틀린 보고 — 막은 것은 그대로

    def _apply_seen(self, new: dict[str, frozenset], quiet: bool = False) -> list[str]:
        """판독으로 본 큐브 모습을 바꾼다. 할 말을 돌려준다 (팔은 움직이지 않는다).

        받은 칸과 맞는 해답만 남겨 다음 조각을 고른다 (B7). 그 때문에 준비해 둔 조각(건넨 · 쥔 ·
        집는 조각)이 이제 이어지지 않으면 "다르게 놓음" 으로 알린다 (B14). 맞는 해답이 하나도
        없으면 원래 자리로 돌려 달라고 말한다 (#234 A4) — 판독이 틀렸을 수 있어 건네기는 조각
        종류만으로 이어 간다 (workbench.SomaBench.candidates). 이어지지 않게 된 쥔 조각은 막혔을 때
        되돌리기(F4)가 처리한다.

        quiet: 말 없이 바꾸기만 한다 (애매한 동안 판독을 끌 때). 알림은 마지막으로 알림을 판단한
        모습(cube_said)과 비교한다 — 애매함이 풀려 같은 모습을 다시 쓸 때 같은 말을 되풀이하지 않게.
        """
        seen = getattr(self.bench, "seen", None)
        if seen is None:
            return []
        if quiet:
            seen.clear()
            seen.update(new)
            return []
        said = self.cube_said
        if seen == new and said == new:
            return []
        changed = [p for p in new if said.get(p) != new[p]]
        seen.clear()
        seen.update(said)
        _, before, _ = self._line()
        seen.clear()
        seen.update(new)
        self.cube_said = dict(new)
        used, after, _ = self._line()
        if not changed:  # 빠지기만 했다 — 다시 계산한 결과로 기다리는 말을 새로
            if self.waiting == NO_WAY:
                self.waiting = None
            return []
        name = " · ".join(piece_name(p) for p in changed)
        strict = getattr(self.bench, "strict", self.bench.candidates)
        if len(set(used) | set(new)) < len(self.pieces) and not strict(tuple(used)):
            self.waiting = NO_WAY
            return [
                f"{name}을 놓은 모습으로는 완성할 수 있는 경우가 없어요. 원래 자리로 돌려 주세요."
            ]
        if self.waiting == NO_WAY:
            self.waiting = None
        dropped = [p for p in before if p not in after and p not in changed]
        if not dropped:
            return []
        names = " · ".join(piece_name(p) for p in dropped)
        self.waiting = None  # 다시 고른 결과로 기다리는 말을 새로 한다
        return [
            f"{name}을 안내와 다르게 놓으셨네요. 그 모습으로는 {names}이 다음에 맞지 않아서, "
            "놓은 모습에 맞춰 다음 조각을 다시 고를게요."
        ]

    def cube_read(self, piece: str | None, cells=None) -> list[str]:
        """판독 결과 하나(조각 · 그 조각이 차지한 칸, soma 큐브 좌표)를 바로 받는다 (시험용 자리).

        실제 앱은 판독 스레드 보고를 tick 이 받는다 (_cube_sync, 애매함 · 칸 확인).
        모르면(None · 형식 틀림 · 모르는 조각) 아무것도 바꾸지 않는다 — 조각 종류만으로 고른다.
        """
        seen = getattr(self.bench, "seen", None)
        if seen is None or not piece or cells is None or piece not in self.pieces:
            return []
        try:
            got = frozenset(tuple(int(v) for v in c) for c in cells)
        except (TypeError, ValueError):
            return []  # 형식이 틀린 판독은 모름으로 본다
        if not got:
            return []
        return self._apply_seen({**seen, piece: got})

    # ---------- 전달 칸 (next-piece-flow.md 2장) ----------
    def _note_slots(self, ws, side: Mapping[str, dict | None] | None = None) -> None:
        """놓은 전달 칸을 카메라가 찬 칸으로 본 뒤 빈 칸으로 다시 보면 잊는다.

        믿을 수 없는 World State (valid=False) 로는 바꾸지 않는다 (Codex P1-1).
        side: 팔마다 믿는 화면 — 그 전달 칸 팔의 것으로 본다.
        """
        owner = {sid: a for a, sid in self.handover_slot.items()}
        for sid, st in list(self.slot_wait.items()):
            mine = (side or {}).get(owner.get(sid), ws)
            if not _valid(mine) or sid in (mine.get("unsettled_slots") or ()):
                continue
            sl = (mine.get("slots") or {}).get(sid)
            if sl is None:
                continue
            if sl.get("occupied_by"):
                self.slot_wait[sid] = "seen"
            elif st == "seen" or self._slot_used(sid):
                del self.slot_wait[sid]
            elif self._last_given(sid) in self.cube_used:
                # 카메라가 칸에서 보기 전에 가져갔다 — 큐브에서 그 조각을 읽었고 칸은 비었다 (P2-3)
                del self.slot_wait[sid]

    def _last_given(self, slot: str) -> str | None:
        """그 전달 칸에 마지막으로 놓은 조각."""
        return next((p for p, w, _ in reversed(self.given) if w == slot), None)

    def _slot_used(self, sid: str) -> bool:
        """그 전달 칸에 마지막으로 놓은 조각을 사람이 쓴 것으로 적었나 (결정 23 — 카메라가 보기
        전에 가져감). 쓴 조각 목록을 모르면 아니다."""
        got = self._used_list()
        last = next((p for p, w, _ in reversed(self.given) if w == sid), None)
        return got is not None and last is not None and last in self._used()

    def slot_ok(self, arm: str) -> str:
        """그 팔이 전달 칸 쪽으로 움직여도 되면 "", 아니면 이유.

        전달 칸 가까이 손(handover_arm) · 그 팔 가까이 로봇 구역 손 · 손 위치 모름이면 안 된다.
        작업 스레드에서도 부른다 (place_held · go_wait 의 hand_ok).
        """
        views = self.hands()
        if views is None:
            return "손 위치를 모름"
        for v in views:
            if v.get("handover_arm") == arm:
                return "전달 칸 가까이 손이 보임"
            if v.get("zone") not in hz.SAFE_ZONES and v.get("arm") in (arm, None):
                return "로봇 구역에 손이 보임"
        return ""

    def _slot_full(self, slot: str, ws) -> str | None:
        """전달 칸이 찼거나 모르면 이유, 비었으면 None.

        믿을 수 없는 World State (valid=False) 는 모름이다 — 비어 보여도 놓지 않는다 (P1-1).
        """
        sl = (ws.get("slots") or {}).get(slot) if _valid(ws) else None
        if sl is None:
            return "칸 상태를 모름"
        if sl.get("occupied_by"):
            return "앞 조각이 아직 있음"
        if self.slot_wait.get(slot) == "placed":
            return "놓은 조각을 카메라가 아직 못 봄"
        if slot in self.slot_wait:
            return "앞 조각이 아직 있음"
        used = set(self._used())
        if any(w == slot and p not in used and p not in self.aside for p, w, _ in self.given):
            return "앞 조각이 아직 있음"
        return None

    def _maybe_drop(self, arm: str, piece: str, views, ws) -> tuple[bool, list[str]]:
        """손 없이 기다린 지 drop_wait_s 가 지났고 그 팔 전달 칸이 비었으면 놓기 시작한다.

        손바닥 전달 중 손을 뺀 팔(#234 E6)은 "계속 받으시겠습니까?" 대답 전 · "응" 뒤에는 놓지
        않고 손바닥을 기다린다.
        """
        if arm in self.keep:
            return False, []
        slot = self.handover_slot.get(arm)
        refused = self.no_drop.get(arm)
        if slot is None or (refused is not None and refused[0] in (None, piece)):
            return False, []
        t = self.held_t.get(arm)
        if t is None or self.clock() - t < self.drop_wait_s:
            return False, []
        name, where = piece_name(piece), wb.slot_word(slot)
        full = self._slot_full(slot, ws)
        if full:
            if full == "칸 상태를 모름":
                return False, []
            if full == "놓은 조각을 카메라가 아직 못 봄":
                return False, self._wait(
                    f"{name}을 들고 있을게요. 이미 가져가셨으면 조립 시작이라고 다시 말해 주세요."
                )
            return False, self._wait(
                f"{where}에 앞 조각이 아직 있어서 {name}을 들고 있을게요. "
                "가져가시면 놓을게요. 건넴 띠에 손을 멈추면 바로 드려요."
            )
        if self.slot_ok(arm):
            return False, self._wait(f"{where} 가까이 손이 있어서 {name}을 들고 있을게요.")
        return self._start_drop(arm, piece, slot), []

    # ---------- 손 ----------
    def _side(self, x) -> str | None:
        s = self.settings
        return hz.side_arm(x, s.split_x_mm, s.left_arm, s.right_arm)

    def _reachable(self, arm: str, x: float, y: float) -> bool:
        """놓을 곳 (x, y) 가 그 팔이 건넬 수 있는 네모 안인가 — y 는 path_y_mm, x 는 split 그 팔 쪽
        (band_handover.Settings.side_box 와 같은 경계, 띠 x 범위는 손 구역에서 이미 봄)."""
        s = self.settings
        y0, y1 = s.path_y_mm
        if not y0 <= y <= y1:
            return False
        return x <= s.split_x_mm if arm == s.left_arm else x >= s.split_x_mm

    def _band_hand(self, views, arm: str, still: bool, near=None) -> tuple[float, float] | None:
        """건넴 띠 위 그 팔 쪽 손이 받을 자리 (still=True 면 멈춘 손만, near 를 주면 그 점에서
        release_near_mm 안의 손만). 없으면 None.

        손바닥 모델이 돌면 (view 에 palm_mm 키, #38) 받을 자리는 손바닥 부분 중심이다.
        - still=True (놓을 손을 고를 때): 손바닥이 위인 손(palm_mm 있음)만 고른다. 고른 손의
          손 중심 → 손바닥 거리를 palm_shift 에 적어 둔다.
        - 그 뒤 손바닥이 안 보이면 (팔 · 조각에 가림) 손 중심 + palm_shift 로
          어림한다 — 손이 아직 띠에 있는지 · 놓을 곳 가까이 있는지는 손 중심으로 본다.
        palm_mm 키가 없으면 (손바닥 모델 없음) 예전처럼 손 중심.
        """
        if near is not None and (
            sum(
                1
                for v in views or []
                if v.get("zone") == hz.BAND and self._side(v.get("x_mm")) == arm
            )
            > 1
        ):
            # 놓기 직전 그 팔 쪽 띠에 손이 둘 이상 — 고른 손이 바뀌었을 수 있어 열지 않는다
            # (다른 손에 고른 손의 손바닥 보정이 붙지 않게, Codex R-F5). 그리퍼 도착을 아는
            # 모델(hand3_v3)이면 이 어림을 쓰지 않으므로 여기로 오지 않는다 (_arrival_checks)
            return None
        for v in views or []:
            if v.get("zone") != hz.BAND or (still and not v.get("still")):
                continue
            if self._side(v.get("x_mm")) != arm:
                continue
            x, y = float(v["x_mm"]), float(v["y_mm"])
            palm = v.get("palm_mm")
            if still:
                if "palm_mm" in v and palm is None:
                    continue  # 손바닥이 위가 아닌 손에는 놓지 않는다
                tx, ty = (x, y) if palm is None else (float(palm[0]), float(palm[1]))
                if not self._reachable(arm, tx, ty):
                    # 그 팔이 건넬 수 있는 네모(side_box) 밖 — 고르면 계획에서 거절되니 고르지
                    # 않는다. 다른 손 · 전달 칸 쪽 흐름이 이어지게 (Codex R-F6)
                    continue
                if "palm_mm" not in v:
                    self.palm_shift.pop(arm, None)
                else:
                    self.palm_shift[arm] = (tx - x, ty - y)
            if palm is not None:
                x, y = float(palm[0]), float(palm[1])
            elif arm in self.palm_shift:
                dx, dy = self.palm_shift[arm]
                x, y = x + dx, y + dy
            if near is not None and (
                v.get("palm_down")
                or v.get("palm_unknown")
                or math.dist((x, y), near) > self.settings.release_near_mm
            ):
                # 손을 뒤집었거나 (손바닥 모델이 손등으로 봄) 손바닥 결과가 없거나 낡았으면 놓지
                # 않는다. 가려서 못 본 손만 어림한다 (Codex F2)
                continue
            return x, y
        return None

    def _forget_clear(self, views) -> None:
        """건네기가 안 된 뒤 띠 그쪽 손이 빠졌으면 다시 건넬 수 있다.

        그리퍼 도착이 안 보여 선 팔(no_arrival)은 손 감지가 새로 돌 때마다 "손 없음" 이 이어진
        시간을 더해 arrival.hold_s 가 되어야 푼다. 손 감지가 멈춰 있던 동안은 CLEAR_GAP_S 까지만
        세고, 그사이 손바닥 모델이라도 손을 보면 처음부터 다시 센다 (Codex R9-F4).
        """
        if views is None:
            for arm, (spot, _s) in self.no_arrival.items():
                self.no_arrival[arm] = (spot, None)  # 모르는 동안은 세지 않는다
            return
        now = self.clock()
        new, self.views_seen = views is not self.views_seen, views
        gap = 0.0
        if new:
            gap, self.views_t = min(now - self.views_t, CLEAR_GAP_S), now
        for arm in list(self.wait_clear):
            there = self._band_hand(views, arm, still=False) is not None
            if arm in self.no_arrival:
                spot, clear_s = self.no_arrival[arm]
                a, look = self.settings.arrival, self.palm_look()
                if look is not None:  # 낡은 화면 (t=0) 이면 손이 빠졌는지 모른다
                    seen = (*look.palms, *look.grips)
                    there = there or not look.t
                    there = there or any(math.dist(p, spot) <= a.grip_near_mm for p in seen)
                if there:
                    clear_s = None
                elif new:
                    clear_s = 0.0 if clear_s is None else clear_s + gap
                self.no_arrival[arm] = (spot, clear_s)
                if clear_s is None or clear_s < a.hold_s:
                    continue
            if not there:
                self.wait_clear.discard(arm)
                self.no_arrival.pop(arm, None)

    def hand_ok(self, arm: str, target: tuple[float, float] | None = None) -> str:
        """건네는 중: 받을 손이 아직 띠 그 팔 쪽, 놓을 곳(target) 가까이 있으면 "".

        작업 스레드에서 부른다. 가까이 = release_near_mm 안 (손이 비킨 자리에 놓지 않게).
        """
        views = self.hands()
        if views is None:
            return "손 위치를 모름"
        if self._band_hand(views, arm, still=False) is None:
            covered = not any(self._side(v.get("x_mm")) in (arm, None) for v in views)
            if covered and self._still_from_side(arm, target):
                return ""  # 위에서는 안 보이지만 측면에서 그대로 있다 (결정 22)
            return "받을 손이 건넴 띠에서 빠짐"
        if target is not None and self._band_hand(views, arm, still=False, near=target) is None:
            return "받을 손이 놓을 곳에서 벗어남"
        return ""

    def _still_from_side(self, arm: str, target: tuple[float, float] | None) -> bool:
        """위에서 손이 안 보일 때 측면 카메라가 '그대로 있다' 고 확인했나. 모르면 False."""
        if self.side_still is None or target is None or arm is None:
            return False
        try:
            return self.side_still(arm, target) is True
        except Exception:  # 측면 쪽 잘못 — 모르면 놓지 않는다
            return False

    def _arrival_checks(
        self, target: tuple[float, float]
    ) -> tuple[Callable[[], str], Callable[[], str]]:
        """hand3_v3 로 건네는 동안의 검사 (hand_ok, arrived). 작업 스레드에서 부른다.

        hand_ok: 놓을 곳 가까이 손바닥(release_near_mm)이나 그리퍼 도착(arrival.grip_near_mm)이
            보이면 "". 그리퍼가 손바닥을 가리는 순간이 있어 arrival.hold_s 까지는 안 보여도 ""
            (마지막으로 보인 화면이 찍힌 시각부터 잰다 — 같은 화면을 다시 읽어도 안 늘어난다).
        arrived: 놓을 곳 가까이 그리퍼 도착이 보여야 "" (집게를 열기 직전에만 쓴다). Skill 은 손끝이
            놓을 곳에 온 뒤에 부른다 — 처음 부른 때보다 뒤에 찍힌 화면만 믿는다. 한 번 "" 이 된 뒤
            (첫 걸음 바로 직전) 에는 받던 손이 딴 곳에 보이지 않는지도 본다 (Codex R9-F1).
        여는 동안 (arrived 가 된 뒤): 도착 · 손바닥이 안 보이는데 그때 없던 손이 놓을 곳 밖에
            나타나면 받던 손이 빠진 것이다 — hold_s 를 기다리지 않는다 (Codex R9-F7).
        손바닥이 가려졌을 때 손 중심으로 어림하지 않으므로 옆에 다른 손이 있어도 헷갈리지 않는다.
        """
        a = self.settings.arrival
        seen = {"t": self.clock()}  # 마지막으로 손바닥 · 도착을 본 시각 (방금 손을 골랐다)
        away: dict[str, list] = {}  # 도착을 봤을 때 놓을 곳 밖에 있던 손들의 자리 (그 뒤로 여는 중)
        there: dict[str, float] = {}  # 손끝이 놓을 곳에 온 시각 (화면 시각과 같은 time.time)

        def near(points, limit: float) -> bool:
            return any(math.dist(p, target) <= limit for p in points)

        def saw(look: PalmLook) -> None:
            """그 화면이 찍힌 시각을 self.clock 기준으로 적는다."""
            seen["t"] = max(seen["t"], self.clock() - max(0.0, time.time() - look.t))

        def hands_away(views) -> list[tuple[float, float]]:
            """MediaPipe 손 중 놓을 곳에서 grip_near_mm 보다 먼 것 (손바닥 쪽으로 맞춘 자리)."""
            dx, dy = self.palm_shift.get(self._side(target[0]), (0.0, 0.0))
            out = []
            for v in views or []:
                p = v.get("palm_mm")
                if p is None and v.get("x_mm") is not None and v.get("y_mm") is not None:
                    p = (float(v["x_mm"]) + dx, float(v["y_mm"]) + dy)
                if p is not None and math.dist((float(p[0]), float(p[1])), target) > a.grip_near_mm:
                    out.append((float(p[0]), float(p[1])))
            return out

        def left(views) -> bool:
            """도착을 본 뒤, 그때 없던 손이 놓을 곳 밖에 나타났나 = 받던 손이 빠짐. 처음부터 밖에
            있던 손은 조금씩 움직여도 따라간다."""
            known, new = away["at"], False
            for p in hands_away(views):
                k = min(range(len(known)), key=lambda i: math.dist(known[i], p), default=None)
                if k is None or math.dist(known[k], p) > NEW_HAND_MM:
                    new = True
                else:
                    known[k] = p
            return new

        def hand_ok() -> str:
            views = self.hands()
            if views is None:
                return "손 위치를 모름"
            gone = "at" in away and left(views)
            look = self.palm_look() or PalmLook()
            if near(look.palms, self.settings.release_near_mm) or near(look.grips, a.grip_near_mm):
                saw(look)
            elif gone:
                return "여는 중 받을 손이 놓을 곳에서 빠짐"
            if self.clock() - seen["t"] > a.hold_s:
                arm = self._side(target[0])
                moved = any(self._side(p[0]) in (arm, None) for p in hands_away(views))
                if not moved and self._still_from_side(arm, target):
                    return ""  # 위에서 가려졌지만 측면에서 그대로 있다 (결정 22)
                gone_words = f"받을 손바닥이 놓을 곳에서 {a.hold_s:.0f}초 넘게 안 보임"
                return f"{gone_words} · {seen_words(look)}"
            return ""

        def seen_words(look: PalmLook) -> str:
            """멈출 때 기록용: 놓을 곳과, 지금 보이는 손바닥 · 도착 중 가장 가까운 것의 거리."""

            def nearest(points) -> str:
                d = [math.dist(p, target) for p in points]
                return f"{min(d):.0f}mm" if d else "없음"

            age = f"{max(0.0, time.time() - look.t):.1f}초" if look.t > 0 else "결과 없음"
            return (
                f"놓을 곳 ({target[0]:.0f}, {target[1]:.0f}), 손바닥 {nearest(look.palms)}"
                f" · 도착 {nearest(look.grips)} · 손바닥 화면 나이 {age}"
            )

        def arrived() -> str:
            t0 = there.setdefault("t", time.time())
            views = self.hands()
            if "at" in away and left(views):
                return "받을 손이 놓을 곳에서 빠짐"
            look = self.palm_look() or PalmLook()
            if look.t > t0 and near(look.grips, a.grip_near_mm):
                saw(look)
                away.setdefault("at", hands_away(views))
                return ""
            return "그리퍼가 손바닥 위에 온 것이 안 보임"

        return hand_ok, arrived

    # ---------- 작업 시작 ----------
    def _start(
        self,
        arm: str,
        kind: str,
        piece: str,
        label: str,
        work,
        oid: str = "",
        *,
        release: Future[float] | None = None,
    ) -> bool:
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
        self.jobs[arm] = Job(kind, piece, m, self.clock(), oid, release=release)
        if kind in ("give", "drop") and self.plan is not None:
            self.plan.presenting(piece)  # 놓는 중이던 앞 조각 점선 → 이 조각 점선 (12/17)
        return True

    def _start_give(self, arm: str, piece: str, hand: tuple[float, float]) -> list[str]:
        geom = self.held_geom.get(arm)  # 조각이 손끝보다 얼마나 아래로 나왔나 → 놓는 높이
        release: Future[float] = Future()

        def work(cancelled, arms):
            if cancelled():
                t = time.time()
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            more: dict = {"on_release": release.set_result}
            if self.hand_top is not None:  # 손 높이를 재서 놓는다 (결정 20). 모르면 정한 높이
                try:
                    top = self.hand_top(arm, hand)
                except Exception:
                    top = None
                if top is not None:
                    more["hand_top_mm"] = float(top)
            if self.palm_fixed:
                # 처음 본 손바닥 자리에 고정해 놓는다 — 손 · 도착을 다시 보지 않는다 (12/17 사용자)
                return self.make_skill(arms).hand_over(arm, hand, held=geom, **more)
            if self.palm_look() is not None:  # hand3_v3: 그리퍼 도착이 보여야 연다
                hand_ok, arrived = self._arrival_checks(hand)
                return self.make_skill(arms).hand_over(
                    arm, hand, hand_ok=hand_ok, arrived=arrived, held=geom, **more
                )
            return self.make_skill(arms).hand_over(
                arm, hand, hand_ok=lambda: self.hand_ok(arm, hand), held=geom, **more
            )

        label = f"조립: {piece_name(piece)} 건네기 ({arm_name(arm)})"
        if self._start(arm, "give", piece, label, work, release=release):
            self.waiting = None
        return []

    def _start_drop(self, arm: str, piece: str, slot: str) -> bool:
        geom = self.held_geom.get(arm)
        release: Future[float] = Future()

        def work(cancelled, arms):
            if cancelled():
                t = time.time()
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            return self.make_skill(arms).place_held(
                arm, slot, geom, hand_ok=lambda: self.slot_ok(arm), on_release=release.set_result
            )

        label = f"조립: {piece_name(piece)} 전달 칸에 놓기 ({arm_name(arm)} → {slot})"
        if self._start(arm, "drop", piece, label, work, slot, release=release):
            self.waiting = None
            return True
        return False

    def _start_back(self, arm: str, ws) -> bool:
        piece = self.holding.get(arm, ("", ""))[0]
        slot = self.handover_slot.get(arm)
        # 쥔 채면 쥔 조각 모양으로 길을 본다 (P1-3). 모양을 모르면 빈 집게로 보지 않고 거절되게
        held = (self.held_geom.get(arm) or {"q_grasp": None}) if piece else None
        adrift = arm in self.adrift
        reopen, near = arm in self.reopen, []
        if adrift:
            try:
                near = self._not_held(self._objects(ws), arm)
            except Exception:  # World State 형식이 틀림 → 움직이지 않는다
                return False

        def work(cancelled, arms):
            t = time.time()
            if cancelled():
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            if adrift:
                return self.make_skill(arms).carry_back(
                    arm, held, hand_ok=lambda: self.zone_ok(arm), others=near, reopen=reopen
                )
            return self.make_skill(arms).go_wait(
                arm, hand_ok=lambda: self.slot_ok(arm), slot_id=slot, held=held
            )

        return self._start(arm, "back", piece, f"조립: {arm_name(arm)} 기다리는 자리로", work)

    # ---------- 막혔을 때 쥔 조각 되돌리기 (F4) ----------
    def _put_back(self, ws, blocked: set) -> list[str]:
        """막힘: 쥔 조각이 모두 지금 순서에 안 맞고 쉬는 팔이 집기를 시작하지 못했다.

        소마는 모든 해답이 7조각을 다 써서 지금 안 맞는 쥔 조각도 나중에는 맞는다. 그래서 막혔을
        때만, 새 후보가 보이는 수납칸 쪽 팔의 쥔 조각을 집은 자리에 되돌린다 (그 팔이 새 후보를
        집게). 되돌릴 수 없으면 쥔 채 이유를 말한다 (팔은 움직이지 않는다).
        """
        stuck = self._due_words(None)
        arms = self._free_for(ws)
        if not arms:
            return self._wait(stuck)  # 되돌려도 집을 새 후보가 안 보인다
        why: list[str] = []
        for arm in arms:
            piece = self.holding[arm][0]
            bad = self._back_problem(arm, piece, ws, blocked)
            if not bad:
                slots = self._back_slots(arm, piece, ws)
                if self._start_put_back(arm, piece, slots):
                    self.waiting = None
                    where = "집은 자리에" if slots[0] == self.held_from.get(arm) else "빈 칸에"
                    return [
                        f"{piece_name(piece)}은 지금 순서에 안 맞아서 {where} 되돌려 놓고 "
                        "다음 조각을 집을게요."
                    ]
                bad = "지금 팔을 움직일 수 없음"
            why.append(f"{piece_name(piece)}: {bad}")
        return self._wait(f"{stuck} 집은 자리에 되돌릴 수도 없어요 ({' · '.join(why)}).")

    def _send_back(self, ws, blocked: set) -> list[str]:
        """놓친 뒤 집게에 끼어 있던 조각을 집은 칸 (또는 가까운 빈 칸) 에 되돌린다 (12/17)."""
        out: list[str] = []
        for arm in sorted(self.send_back):
            if arm not in self.holding:
                self.send_back.discard(arm)
                continue
            if arm in self.jobs or arm in blocked or arm in self.astray or arm in self.cut:
                continue
            if not _valid(ws) or self._table_unknown(ws):
                continue  # 팔이 멈춘 뒤 찍힌 화면으로 칸을 본다
            piece = self.holding[arm][0]
            bad = self._back_problem(arm, piece, ws, blocked)
            if not bad:
                if self._start_put_back(arm, piece, self._back_slots(arm, piece, ws)):
                    continue
                bad = "지금 팔을 움직일 수 없음"
            out += self._wait(
                f"{arm_name(arm)} 집게에 {piece_name(piece)}이 끼어 있는데 칸에 되돌릴 수 없어요"
                f" ({bad}). 집게에서 빼 주세요."
            )
        return out

    def _free_for(self, ws) -> list[str]:
        """쥔 팔 중 그 팔 수납칸에 지금 순서의 새 후보가 보이는 팔 (되돌리면 그 후보를 집는다)."""
        if not _valid(ws):
            return []
        if self.plan is not None:
            return self._plan_strays()  # 계획에 없는 쥔 조각은 새 후보와 상관없이 되돌린다
        here = self._in_reach(ws)
        busy = set(self._busy())
        _, line, _ = self._line()
        want: set[str] = set()
        for p in self._cand(tuple(line)):
            if p not in here or p in busy or p in self.excluded:
                continue
            arm = self._pick_arm(here[p])
            if arm not in self.holding or arm in want or self._still_unpickable(p, here[p]):
                continue
            # 되돌린 뒤 정말 집을 수 있는 후보만 (_pick_next 와 같은 팔 · Gate 검사)
            if self._usable(arm) or self._gate_one(here[p], ws):
                continue
            want.add(arm)
        return sorted(want)

    def _back_problem(self, arm: str, piece: str, ws, blocked: set) -> str:
        """그 팔의 쥔 조각을 지금 집은 자리에 되돌릴 수 없는 이유. 되면 ""."""
        if arm in blocked or arm in self.jobs:
            return "팔 가까이 손이 보이거나 팔이 서 있음"
        refused = self.no_back.get(arm)
        if refused is not None and refused[0] == piece:
            return refused[1]
        geom = self.held_geom.get(arm) or {}
        if not all(geom.get(k) for k in ("q_grasp", "q_above", "corners")):
            return "집은 자세를 모름"
        if self._back_slots(arm, piece, ws):
            return ""
        slot = self.held_from.get(arm)
        if slot is None or self.storage_arm.get(slot) != arm:
            return "빈 칸이 없음" if self.rules.back_any_slot else "집은 칸을 모름"
        bad = self._storage_full(slot, ws) or ""
        return f"{bad}, 다른 빈 칸도 없음" if bad and self.rules.back_any_slot else bad

    def _back_slots(self, arm: str, piece: str, ws) -> list[str]:
        """쥔 조각을 되돌릴 칸 후보: 집은 칸이 비었으면 그 칸만, 아니면 빈 칸을 가까운 순 (A3)."""
        home = self.held_from.get(arm)
        if home is not None and self.storage_arm.get(home) != arm:
            home = None
        if home is not None and not self._storage_full(home, ws):
            return [home]
        if not self.rules.back_any_slot:
            return []
        slots = ws.get("slots") or {}
        at = (slots.get(home) or {}).get("center_mm") or self.pick_pose.get(piece)
        if at is None:
            return []
        free = [
            sid
            for sid, a in self.storage_arm.items()
            if a == arm and (slots.get(sid) or {}).get("center_mm")
            if not self._storage_full(sid, ws)
        ]
        return sorted(free, key=lambda s: (math.dist(slots[s]["center_mm"][:2], at[:2]), s))

    def _storage_full(self, slot: str, ws) -> str | None:
        """수납칸이 찼거나 모르면 이유, 믿을 수 있는 World State 로 비었으면 None.

        믿을 수 없는 World State (valid=False) · 칸 정보 없음은 모름이다 — 비어 보여도 놓지 않는다.
        """
        sl = (ws.get("slots") or {}).get(slot) if _valid(ws) else None
        if sl is None:
            return "칸 상태를 모름"
        taken = sl.get("occupied_by") or any(
            o.get("slot_id") == slot for o in ws.get("objects") or []
        )
        return f"{slot} 칸이 비어 있지 않음" if taken else None

    def zone_ok(self, arm: str) -> str:
        """그 팔이 수납칸 쪽으로 움직여도 되면 "", 아니면 이유 (작업 스레드에서 부른다).

        손 위치 모름 · 그 팔 가까이 (또는 어느 팔인지 모르는) 로봇 구역 손이면 안 된다.
        """
        views = self.hands()
        if views is None:
            return "손 위치를 모름"
        for v in views:
            if v.get("zone") not in hz.SAFE_ZONES and v.get("arm") in (arm, None):
                return "로봇 구역에 손이 보임"
        return ""

    def _fresh_ws(self, since: float, cancelled, arm: str) -> dict | None:
        """since (벽시계) 뒤에 찍힌 World State. FRESH_WAIT_S 안에 안 오면 None (작업 스레드).

        팔 쪽마다 믿는 화면을 쓰면 그 팔 쪽을 믿을 수 있을 때까지 기다린다."""
        end = time.time() + self.fresh_wait_s
        while not cancelled():
            if self.world_by_arm is None:
                ws = self.world_state()
            else:
                ws = arm_view(self.world_by_arm(), arm)
                ws = ws if _valid(ws) else None
            if isinstance(ws, dict) and float(ws.get("timestamp") or 0.0) > since:
                return ws
            if time.time() >= end:
                return None
            time.sleep(0.05)
        return None

    def _not_held(self, objs: list, arm: str) -> list:
        """그 팔이 쥔 조각을 뺀 물건들. 번호는 화면마다 자리 순으로 새로 붙으므로, 집을 때 옆에
        있던 같은 종류가 집은 조각의 번호를 물려받을 수 있다 — 그때 자리에 그대로 있으면 안 뺀다."""
        piece, mine = self.holding.get(arm, ("", None))
        twins = [b for b in self.pick_scene.get(piece) or () if b.cls == piece]

        def stays(o) -> bool:
            return any(math.dist(o.pose_mm[:2], b.pose_mm[:2]) <= SAME_MM for b in twins)

        return [o for o in objs if o.id != mine or stays(o)]

    @staticmethod
    def _changed(objs: list, before: list | None) -> list:
        """지금 물건 중 집을 때 화면 (before) 에 없던 것 · 움직인 것. 쥔 조각은 부르기 전에 뺀다
        (_not_held).

        집을 때 그대로 있던 물건 곁으로는 쥔 조각이 같은 길 (집은 길의 거꾸로) 로 빠져나왔다 —
        그 물건은 집을 때와 같은 조건이라 다시 보지 않는다. 새로 생기거나 움직인 물건만 Skill 이
        넉넉하게 (뒤집힌 모양 · 자세 모름 네모) 본다 (Codex F4-2 재검토). before 가 없으면 전부.
        """

        def same(o, b) -> bool:
            if o.cls != b.cls:
                return False
            if math.dist(o.pose_mm[:3], b.pose_mm[:3]) > SAME_MM:
                return False
            if b.yaw_deg is None:
                # 집을 때 방향을 몰랐으면 Skill 은 그 물건을 넉넉한 네모 (자세 모름) 로 보고 길을
                # 세웠다 → 지금 방향이 보여도 같은 자리면 그때 이미 더 넓게 본 것이다 (12/16 S4:
                # 서 있는 soma_b 가 2mm 그대로인데 방향만 새로 읽혀 되돌려 놓기가 거절됨)
                return True
            if o.yaw_deg is None:
                return False
            d = abs(float(o.yaw_deg) - float(b.yaw_deg)) % 360.0
            return min(d, 360.0 - d) <= SAME_DEG

        out = []
        for o in objs:
            if before is not None and any(same(o, b) for b in before):
                continue
            out.append(o)
        return out

    @staticmethod
    def _objects(ws) -> list:
        """World State 의 물건 + 모르는 물건이 있는 칸 (장애물로만 쓴다)."""
        from app.skills import registry
        from app.skills.pick_place import unknown_things

        got = registry.to_world(ws)
        if got is None:
            return []
        return [*got.objects, *unknown_things(got.slots, got.objects)]

    def _start_put_back(self, arm: str, piece: str, slots: list[str]) -> bool:
        """slots: 되돌릴 칸 후보 (_back_slots). 계획이 안 서면 다음 칸을 해 본다."""
        geom = self.held_geom.get(arm)
        home = self.held_from.get(arm)
        before = self.pick_scene.get(piece)

        def work(cancelled, arms):
            t = time.time()
            if cancelled():
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            # 움직이기 바로 직전, 이 작업을 시작한 뒤 찍힌 화면으로 그 칸을 다시 본다 (tick 이 본
            # 화면 · 캐시는 이미 옛것일 수 있다, Codex F4-1). 옆 물체도 이 화면으로 넘긴다 (F4-2)
            now = self._fresh_ws(t, cancelled, arm)
            if cancelled():
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            last = None
            for slot in slots:
                if now is None:
                    full = "새 작업대 화면이 오지 않음"
                else:
                    full = self._storage_full(slot, now)
                more: dict = {}
                try:
                    objs = [] if full else self._not_held(self._objects(now), arm)
                    if slot == home:
                        others = self._changed(objs, before)
                    else:  # 처음 가는 길이라 보이는 물건을 모두 본다
                        others = objs
                        if not full:
                            more["at_mm"] = tuple(now["slots"][slot]["center_mm"][:2])
                except Exception:  # World State 형식이 틀림 → 움직이지 않는다
                    full = "작업대 형식을 읽지 못함"
                if full:
                    obs = {"stage": "plan", "reason": f"움직이기 전에 다시 보니 {full}",
                           "recheck": True}  # fmt: skip
                    last = last or SkillResult("FAILED", "STATE_INVALID", obs, t, t)
                    continue
                r = self.make_skill(arms).place_back(
                    arm, geom, hand_ok=lambda: self.zone_ok(arm), others=others, **more
                )
                r.observations = {**(r.observations or {}), "slot": slot}
                if r.status == "SUCCESS" or r.observations.get("stage") != "plan":
                    return r
                last = r
                if cancelled():
                    break
            return last

        label = f"조립: {piece_name(piece)} 되돌리기 ({arm_name(arm)} → {' · '.join(slots)})"
        return self._start(arm, "putback", piece, label, work, slots[0])

    def _start_unfold(self, arm: str, ws) -> bool:
        """펴다가 손으로 섰다가 사람이 "응" 한 팔을 대기 자세까지 마저 편다 (B5). 조각 없는 작업.

        반쯤 편 자세는 접힌 자세도 출발 범위 밖도 아닐 수 있다 — 두뇌가 그 팔을 그대로 편다 (길은
        지금 관절에서 다시 봄). 편 뒤에는 _finished 가 그 뒤 찍힌 화면으로만 고르게 한다.
        모든 결과에 "unfold" 를 적어 _finished 가 펴기 결과로만 다룬다 (조각 실패로 세지 않음).
        """

        def work(cancelled, arms):
            t = time.time()
            base = {"arm": arm, "stage": "unfold", "unfold": True}
            if cancelled():
                return SkillResult("HOLD", "ESTOP", dict(base, reason="정지 — 실행 안 함"), t, t)
            got = None if self.unfold is None else self.unfold(None, arms, ws, cancelled, arm)
            if got is True:
                return SkillResult("HOLD", None, dict(base, unfolded=[arm]), t, time.time())
            if got is None or got is False:
                why = "이어 펼 준비 자세가 없어요"
                return SkillResult("HOLD", "OUT_OF_REACH", dict(base, reason=why), t, time.time())
            return got  # 못 폈음 · 다시 섰음 (observations["unfold"])

        return self._start(arm, "unfold", "", f"조립: {arm_name(arm)} 마저 펴기", work)

    def _usable(self, arm: str) -> str | None:
        try:
            return self.make_skill(self.hub.skill_arms()).usable(arm)
        except Exception as e:
            return f"{type(e).__name__}: {e}"

    def _pick_arm(self, obj: dict) -> str | None:
        """이 물건을 집을 팔. 수납칸이면 그 칸 팔, 칸 밖 로봇 쪽이면 x 로 나눈 팔 (결정 5-b).

        전달 칸 · 건넴 띠 · 사람 쪽 물건과 아직 못 믿는 물건 (arm_view.UNSURE_SLOT) 은 None
        (집지 않는다). 칸 밖 자리가 정말 닿는지는 조각마다 Gate (checked_area_mm) 와 집기 계획이
        본다.
        """
        slot = obj.get("slot_id")
        if slot is not None:
            return self.storage_arm.get(slot)
        at = _pose(obj)
        if self.loose_above_y is None or at is None or not at[1] > self.loose_above_y:
            return None
        return self._side(at[0])

    def _in_reach(self, ws: dict) -> dict[str, dict]:
        """집을 수 있는 자리에 보이는 조각 (종류 → 물건). 같은 종류면 수납칸 것을 먼저 쓴다."""
        here: dict[str, dict] = {}
        if self.rules.ask_same:
            for p in dict.fromkeys(o.get("cls") for o in ws.get("objects") or []):
                got = self._same(p, ws) if p in self.pieces else []
                if got:
                    here[p] = got[0]
            return here
        objs = [o for o in ws.get("objects") or [] if o.get("cls") in self.pieces]
        for o in sorted(objs, key=lambda o: o.get("slot_id") is None):
            if self._pick_arm(o) is not None:
                here.setdefault(o["cls"], o)
        return here

    def _pick_next(self, blocked: set) -> list[str]:
        """쉬는 팔마다 다음 조각을 골라 집기 시작한다. 할 일이 없으면 기다리는 이유를 말한다."""
        self.cube_held = None
        self.table_unknown = False  # 이번에 작업대를 몰라 기다렸나 (tick 이 막힘 말을 고를 때 봄)
        resume = [
            a
            for a in sorted(self.cut)
            if self.cut[a]["state"] == "go" and a not in self.jobs and a not in blocked
        ]
        if self._all_given() and not resume:
            return []  # 다 건넸다 — 선 팔이 돌아오면 tick 이 끝낸다 (P2-1 · P2-7)
        ws = self.world_state()
        side = self._views(ws)
        if self.world_by_arm is not None:  # 한 팔 쪽이라도 믿을 수 있으면 그 팔 일은 한다
            ws = next((w for w in side.values() if _valid(w)), ws)
        if ws is None:
            self.table_unknown = True
            return []
        if self.unfolded_at:
            # 팔을 편 뒤에는 편 것이 끝난 뒤 찍힌 화면으로만 고른다 — 움직이는 중 화면은 계획에
            # 쓰지 않는다 (interfaces 1장, Codex R3-F3 재검토).
            if float(ws.get("timestamp") or 0.0) <= max(self.unfolded_at.values()):
                self.table_unknown = True
                return []
            self.unfolded_at = {}
        for arm in resume:
            # 펴다가 손으로 섰다가 사람이 "응" 한 팔 (B5) — 집기 후보가 없어도 대기 자세까지 마저
            # 편다. 집기 계획을 먼저 하지 않는다 (Codex B5-NEW1 · NEW3)
            if self.world_by_arm is None or _valid(side[arm]):
                self._start_unfold(arm, side[arm])
        if self._all_given():
            return []
        if self.world_by_arm is None:
            here = self._in_reach(ws)
        else:  # 팔마다 그 팔 화면에서 그 팔이 집을 것만
            here = {}
            for a, w in side.items():
                got = self._in_reach(w) if _valid(w) else {}
                here |= {p: o for p, o in got.items() if self._pick_arm(o) == a and p not in here}
        busy = {p for p, _ in self.holding.values()} | {
            j.piece for j in self.jobs.values() if j.piece
        }
        if self.plan is not None:
            return self._pick_planned(here, busy, side, blocked)
        _, line, skipped = self._line()
        self.screen_skip = set(skipped)
        seq = tuple(line)
        # 실시간 조립에서는 판독한 칸과 맞는 해답이 없을 때 종류만 보고 새로 집지 않는다.
        strict = self.advisor is not None and bool(getattr(self.bench, "seen", None))
        if self.cube_skip and not self.cube_unsure and (not strict or self.bench.strict(seq)):
            self.cube_skip = False  # 확실하고 맞는 판독이 왔다 — 다시 판독에 맞춰 고른다
        # 판독이 애매하거나 (손 · 팔에 가림 포함) 판독과 맞는 해답이 없으면 기다리지 않고 조각
        # 종류만으로 고른다. 판독은 계속 읽어 고치므로 확실해지면 다음 고르기부터 다시 쓴다 (12/16)
        use_seen = strict and not self.cube_skip and not self.cube_unsure
        candidates = self.bench.strict if use_seen else self._cand
        cand = candidates(seq)
        if not cand and not busy and set(self.pieces) <= set(seq):
            return []  # 판독으로는 큐브가 다 찼다 — 끝은 건넨 · 쓴 조각으로만 정한다 (R1-F1)
        if not cand and not busy and use_seen and self._cand(seq):
            candidates = self._cand  # 판독이 틀렸을 수 있다 — 종류만으로 이어 간다
            cand = candidates(seq)
        if not cand and not busy:
            # 경우의 수 0 (#234 A4): 멈추지 않고 한 번 말한 뒤 기다린다. 사람이 조각을 수납칸에
            # 돌려놓으면(E3, 두뇌가 returned() 로 알림) 다시 계산해 이어 간다
            say = [] if self.waiting == NO_WAY else [NO_WAY]
            self.waiting = NO_WAY
            return say
        self.cube_ask_t = None
        preferred = None
        arms = (self.settings.left_arm, self.settings.right_arm)
        if self.advisor is not None:
            free = set(arms) - blocked - set(self.jobs) - set(self.holding) - set(self.cut)
            free -= set(getattr(self.hub, "arm_holds", {})) | set(self.unfold_failed)
            # 두 팔이 준비 중이면 먼저 건넬 팔이 비었을 때 쓸 후보를 미리 검토한다.
            planning = free.copy()
            if not free and len(busy) == 2:
                due = self._due()
                if due:
                    planning.update(a for a, (p, _) in self.holding.items() if p == due)
                    planning.update(a for a, j in self.jobs.items() if j.piece == due)
            options = {
                p: {"object_id": here[p]["id"], "ways": ways}
                for p, ways in cand.items()
                if cand[p] > 0
                and p in here
                and p not in busy
                and p not in self.excluded
                and self._pick_arm(here[p]) in planning
                and not self._still_unpickable(p, here[p])
            }
            # 방향을 아는 조각부터 (측면 도움은 곧 집을 조각만 맞춰서 나머지는 방향을 모를 수 있다,
            # 12/16). 모두 모르면 예전처럼 집어 보고 못 집으면 옮겨 달라고 한다
            known = {p: v for p, v in options.items() if here[p].get("yaw_deg") is not None}
            options = known or options
            if self.keep_going and options:
                # 못 집은 조각은 다른 조각 뒤로 미룬다 (12/16)
                low = min(self.fails.get(p, 0) for p in options)
                options = {p: v for p, v in options.items() if self.fails.get(p, 0) == low}
            if not seq and not busy and not self.placed and options:
                if self.screen_opening is not None:
                    # 판독 화면이 처음부터 보여 준 조각 (화면 가중치 추첨). 팔이 못 집으면 집을
                    # 수 있는 조각 안에서 화면이 다시 뽑고 화면도 그 조각으로 바뀐다 (12/16)
                    self.opening = self.screen_opening(set(options)) or self.opening
                elif self.opening not in options:
                    # 같은 조립에서 화면이 갱신될 때마다 다시 추첨하지 않는다.
                    self.opening = _opening_piece({p: cand[p] for p in options}, self.last_opening)
                preferred = self.opening
            elif (
                self.screen_rank
                and len(free) == 2
                and getattr(self.bench, "seen", None)
                and set(seq) == set(self.bench.seen)
                and options
            ):
                # 화면은 조각별 합계가 아닌 가장 좋은 한 자리의 해답 수로 정렬한다.
                preferred = next(
                    (p for p in self.screen_rank(dict(self.bench.seen)) if p in options), None
                )
                self.advisor.reset()
            elif len({self._pick_arm(here[p]) for p in options}) == 2:
                # 두 팔이 모두 비면 해답이 가장 많이 남는 조각부터 정한다.
                preferred = min(options, key=lambda p: (-cand[p], p))
            elif (
                options
                and not self.cube_unsure
                and self.cube_at is not None
                and not (self.holding and self._due() is None)
            ):
                pending, preferred = self.advisor.choose(self.bench.seen, seq, options)
                if pending:
                    return []
            else:
                self.advisor.reset()
            if preferred:
                arms = sorted(arms, key=lambda a: a != self._pick_arm(here[preferred]))
        started, asked, notes = False, False, []
        for arm in arms:
            mine = [
                p for p in cand if p in here and p not in busy and self._pick_arm(here[p]) == arm
            ]
            if arm in getattr(self.hub, "arm_holds", {}):
                notes += self._cannot_use(arm, mine)
                continue
            if arm in self.jobs or arm in self.holding or arm in blocked:
                continue
            if arm in self.cut:
                continue  # 펴다가 선 팔 (B5) — "응" 전에는 안 움직이고, 뒤에는 위에서 마저 편다
            if arm in self.unfold_failed:
                notes.append(
                    f"{arm_name(arm)}을 펴지 못했어요 ({self.unfold_failed[arm]}). "
                    "팔을 매트 위로 옮긴 뒤 '조립 시작'이라고 말해 주세요."
                )
                notes += self._cannot_use(arm, mine)
                continue
            why = self._usable(arm)
            if why:
                notes += self._cannot_use(arm, mine)
                continue
            pick = [
                p
                for p in sorted(
                    cand,
                    key=lambda p: (
                        self.fails.get(p, 0) if self.keep_going else 0,
                        p != preferred,
                        -cand[p],
                        p,
                    ),
                )
                if cand[p] > 0
                and p in here
                and p not in busy
                and p not in self.excluded
                and self._pick_arm(here[p]) == arm
            ]
            for p in [p for p in pick if self._still_unpickable(p, here[p])]:
                pick.remove(p)
                notes.append(
                    f"{arm_name(arm)}이 {piece_name(p)}을 지금 자리 · 방향으로는 못 집어요 "
                    f"({self.unpickable[p][3]}). 조각을 옮기거나 돌려 주세요."
                )
            for p in pick:
                if self._look_more(p, here[p], side[arm]):
                    asked = True  # 곧 새 사진이 온다 — 그동안 다른 조각을 본다
                    continue
                if self._ask_same(p, side[arm]):
                    asked = True  # 사람이 정할 때까지 이 조각은 두고 다른 조각을 본다
                    continue
                bad = self._gate_one(here[p], side[arm])
                if bad:
                    if bad == GATE_STATE_WAIT:
                        asked = True  # 작업대 · 팔 상태를 잠깐 못 믿음 — 말없이 기다린다 (12/17)
                    else:
                        notes.append(f"{piece_name(p)}: {bad}")
                    continue
                if self._start_pick(arm, p, here[p], side[arm]):
                    started = True
                    busy.add(p)
                    self.order = [x for x in self.order if x != p] + [p]
                    if self.advisor is not None:
                        if not seq and len(busy) == 1 and not self.placed:
                            # 안전 검사에서 바뀌었으면 실제 집기를 시작한 조각을 기억한다.
                            self.last_opening = self.opening = p
                        self.advisor.reset()
                        preferred = None
                    seq = (*seq, p)
                    cand = candidates(seq)
                break
        if started:
            self.waiting = None
            return []
        if asked:
            return []  # 질문이 곧 나간다 (두뇌 take_ask) · 사진을 더 본다 — 기다리는 말은 안 한다
        if self.jobs or set(self.holding) - set(getattr(self.hub, "arm_holds", {})):
            return []  # 하던 일 · 쥔 조각이 있다 — 기다리는 말은 되풀이하지 않는다
        left = [p for p in cand if p not in busy and p not in self.excluded]
        missing = [p for p in left if p not in here]
        if missing:
            notes.append(f"{' · '.join(piece_name(p) for p in missing)}이 수납칸에 안 보여요.")
        if not left and cand:
            self.active = False
            return ["남은 조각은 집지 못해 뺐어요. 사람이 직접 놓아 주세요. 조립을 멈출게요."]
        return self._wait(" ".join(dict.fromkeys(notes)) or "다음 조각을 집을 수 없어요.")

    # ---------- 판독기 주도 조립 (reader_plan, docs/intent/reader-led-assembly.md) ----------
    def _pick_planned(self, here: dict, busy: set, side: dict, blocked: set) -> list[str]:
        """판독기 계획의 지금 조각 · 다음 조각만 집는다 (쉬는 팔마다 그 팔 쪽에 있는 것).

        해답 수 · LLM 으로 고르지 않는다. 고르기는 ReaderPlan.ensure 가 한다 (집을 수 있는 조각
        안에서). 안전 검사 (Gate · 사진 더 보기 · 같은 조각 둘) 는 예전 집기와 같다.
        """
        given = set(self.placed)
        avail = {p for p in here if p not in given and p not in self.excluded} | (busy - given)
        self.plan.ensure(avail, fresh=not given and not busy, queue=False)
        # 조각 → 집을 (쥔) 팔. 다음 조각은 지금 조각과 다른 팔 쪽에서 먼저 고른다 (두 팔이 같이)
        self.plan_arm = {p: self._pick_arm(o) for p, o in here.items()}
        self.plan_arm.update({p: a for a, (p, _) in self.holding.items()})
        self.plan_arm.update({j.piece: a for a, j in self.jobs.items() if j.piece})
        first = self.plan.current()
        other = {p for p in avail if self.plan_arm.get(p) not in (None, self.plan_arm.get(first))}
        self.plan.ensure(avail, prefer=other)
        if self.plan.done():
            return []
        want = [p for p in self.plan.wanted() if p not in busy and p not in given]
        if not want:
            return []  # 정한 조각을 다 집었다 — 판독이 지금 조각을 확인할 때까지 쥐고 기다린다
        holds = set(getattr(self.hub, "arm_holds", {}))
        started, asked, notes = False, False, []
        for arm in (self.settings.left_arm, self.settings.right_arm):
            mine = [p for p in want if p in here and self._pick_arm(here[p]) == arm]
            if first in mine:
                # 지금 조각이 이 팔 쪽에 있으면 그것만 — 지금 조각을 못 집는 동안 다음 조각을 먼저
                # 쥐면 서로 기다리게 된다 (12/17 실물: Z 를 쥐고 A 를 못 집음)
                mine = [first]
            if arm in holds:
                notes += self._cannot_use(arm, mine)
                continue
            if arm in self.jobs or arm in self.holding or arm in blocked or arm in self.cut:
                continue
            if arm in self.unfold_failed:
                notes.append(
                    f"{arm_name(arm)}을 펴지 못했어요 ({self.unfold_failed[arm]}). "
                    "팔을 매트 위로 옮긴 뒤 '조립 시작'이라고 말해 주세요."
                )
                notes += self._cannot_use(arm, mine)
                continue
            if self._usable(arm):
                notes += self._cannot_use(arm, mine)
                continue
            for p in mine:
                if self._still_unpickable(p, here[p]):
                    # 계획에서 거절된 자리 · 방향 그대로 — 미루고 계획을 바꾼다 (다음 tick 에 다시)
                    return self._plan_miss(p, self.unpickable[p][3])
                if self._look_more(p, here[p], side[arm]):
                    asked = True
                    continue
                if self._ask_same(p, side[arm]):
                    asked = True
                    continue
                bad = self._gate_one(here[p], side[arm])
                if bad:
                    if bad == GATE_STATE_WAIT:
                        asked = True  # 작업대 · 팔 상태를 잠깐 못 믿음 — 말없이 기다린다 (12/17)
                    else:
                        notes.append(f"{piece_name(p)}: {bad}")
                    continue
                if self._start_pick(arm, p, here[p], side[arm]):
                    started = True
                    busy.add(p)
                    self.order = [x for x in self.order if x != p] + [p]
                break
        if started:
            self.waiting = None
            return []
        if asked or self.jobs or set(self.holding) - holds:
            return []  # 하던 일 · 쥔 조각이 있다 — 그 팔이 끝나면 다시 본다
        missing = [p for p in want if p not in here]
        if missing:
            notes.append(f"{' · '.join(piece_name(p) for p in missing)}이 수납칸에 안 보여요.")
        return self._wait(" ".join(dict.fromkeys(notes)) or "다음 조각을 집을 수 없어요.")

    def _plan_miss(self, piece: str, why: str) -> list[str]:
        """팔이 그 조각을 끝내 못 집었다 → 판독기 계획에 알린다 (미루고 다른 조각부터).

        미룬 조각밖에 놓을 것이 없는데 또 못 집으면 조립을 멈춘다 (사람에게 가져가 달라고 하지
        않는다). 쥔 조각이 계획에서 빠지면 tick 이 되돌려 놓는다 (F4 팔 동작).
        """
        got = self.plan.pick_failed(piece)
        self.fails.pop(piece, None)  # 나중에 다시 집을 때 처음부터 센다
        name = piece_name(piece)
        if got == "stuck":
            if self.keep_going:
                # 12/17 사용자: 멈추지 않는다. 팔은 빈 집게로 대기 자리에 돌아와 있다 — 그 뒤 찍힌
                # 위 카메라 화면으로 조각 자리를 다시 보고 (손목 맞추기까지) 집힐 때까지 다시 집는다
                self.plan.unstick()
                return self._wait(f"{name}을 못 집어서 위 카메라로 자리를 다시 보고 집을게요.")
            self.active = False
            return [
                f"{name}을 집지 못했는데 지금 놓을 수 있는 조각이 {name}뿐이에요 ({why}). "
                "조립을 멈출게요."
            ]
        now = self.plan.current()
        if got == "promoted" and now:
            first = f"{piece_name(now)}부터"
        else:
            first = "다른 조각부터"
        return [f"{name}을 집지 못해서 {first} 놓을게요. {name}은 나중에 다시 집을게요."]

    def ask_give(self, piece: str) -> str:
        """사람이 쥔 조각을 달라고 했다 ("B 조각 줘", 12/17 사용자). 순서 · 조립이 멈췄는지와
        상관없이 건넴 띠의 멈춘 손바닥에 놓는다. 할 말을 돌려준다. 두뇌 잠금 안에서 부른다.

        piece: 조각 종류 (soma_b) 나 물건 id (soma_b_0)."""
        want = re.sub(r"_\d+$", "", piece)  # soma_b_0 → soma_b
        for arm, (p, oid) in self.holding.items():
            if want == p or piece == oid:
                self.give_asked.add(p)
                self.waiting = None
                side = "왼쪽" if arm == self.settings.left_arm else "오른쪽"
                return f"{piece_name(p)}을 드릴게요. {side} 건넴 띠에 손을 펴고 잠깐 멈춰 주세요."
        return f"{piece_name(want)}은 지금 쥐고 있지 않아요."

    def _give_asked_only(self, danger: set[str | None]) -> list[str]:
        """조립이 멈춘 동안: 사람이 달라고 한 쥔 조각만 건넨다 (다른 조각은 집지 않음)."""
        if not self.give_asked or self.hub.estop or None in danger:
            return []
        if any(j.kind in ("give", "drop") for j in self.jobs.values()):
            return []  # 한 번에 하나씩
        views = self.hands()
        if views is None:
            return []
        stopped = set(self.hub.arm_stops)
        for arm, (piece, _) in sorted(self.holding.items()):
            if piece not in self.give_asked:
                continue
            if arm in self.jobs or arm in danger or arm in stopped or arm in self.wait_clear:
                continue
            hand = self._band_hand(views, arm, still=True)
            if hand is None:
                continue
            return self._start_give(arm, piece, hand)
        return []

    def _cannot_use(self, arm: str, pieces: list[str]) -> list[str]:
        """담당 팔을 못 쓸 때 사람이 할 일 (결정 9). 그 팔이 집을 조각이 없으면 빈 목록."""
        if not pieces:
            return []
        s = self.settings
        other = s.right_arm if arm == s.left_arm else s.left_arm
        names = " · ".join(p.removeprefix("soma_").upper() for p in pieces)
        where = "초록 지역에" if self.loose_above_y is not None else "수납칸에"
        return [
            f"{arm_name(arm)}을 지금 못 써요. {names} 은 직접 가져가시거나 "
            f"{arm_name(other)} 쪽 {where} 옮겨 주세요."
        ]

    def _look_more(self, piece: str, obj: dict, ws: dict) -> bool:
        """방향을 모르는 조각인데 아직 사진을 더 볼 차례인가 (결정 10). 새 사진 LOOK_MORE 장까지."""
        at = _pose(obj)
        if not self.rules.trust_flat or at is None or at[2] is not None:
            self.looks.pop(piece, None)
            return False
        t = float(ws.get("timestamp") or 0.0)
        seen, n = self.looks.get(piece, (None, 0))
        if t != seen:
            n += 1
            self.looks[piece] = (t, n)
        return n <= LOOK_MORE

    def _still_unpickable(self, piece: str, obj: dict) -> bool:
        """계획에서 거절된 그 자리 · 방향 그대로인가 (옮기거나 돌렸으면 잊고 다시 집어 본다)."""
        got = self.unpickable.get(piece)
        now = _pose(obj)
        if got is None or now is None:
            return False
        x, y, yaw, _ = got
        was_z, z = self.pick_z.get(piece), _pose_z(obj)
        if was_z is not None and z is not None and abs(z - was_z) > MOVED_MM:
            # 다음 사진이 높이를 다르게 봤다 — 앞에서 자세를 잘못 봤을 수 있다 (결정 10)
            del self.unpickable[piece]
            return False
        if yaw is None or now[2] is None:  # 방향을 모름 — 둘 다 모를 때만 그대로로 본다
            same_turn = yaw is None and now[2] is None
        else:
            same_turn = abs((now[2] - yaw + 180.0) % 360.0 - 180.0) <= MOVED_DEG
        if abs(now[0] - x) <= MOVED_MM and abs(now[1] - y) <= MOVED_MM and same_turn:
            return True
        del self.unpickable[piece]
        return False

    def _note_miss(self, arm: str, piece: str, r: SkillResult, obs: dict) -> None:
        """빗나간 자리 · 잡는 법을 적는다. 다시 집을 때 새 사진과 다른 잡는 법을 쓴다 (결정 17)."""
        key = obs.get("grasp_key")
        if key is None:
            return  # 움직이기 전에 실패 — 빗나간 것이 아니다
        pose = self.pick_pose.get(piece)
        data = {
            "arm": arm,
            "piece": piece,
            "piece_pose": None if pose is None else list(pose),
            "grasp_key": key,
            "grasp_at_mm": obs.get("grasp_at_mm"),
            "grasp_yaw_deg": obs.get("grasp_yaw_deg"),
            "run_status": obs.get("run_status"),
        }
        try:
            self.note("grasp_miss", data)
        except Exception:  # 기록을 못 남겨도 조립은 이어 간다
            pass
        if self.retry_other:
            self.missed.setdefault(piece, set()).add(key)
            # 집게가 조각을 밀었을 수 있다 — 끝난 뒤 찍힌 화면으로만 다시 고른다
            self.unfolded_at[arm] = r.finished_at

    def _start_pick(self, arm: str, piece: str, obj: dict, ws: dict) -> bool:
        from app.skills import standby as sb

        try:
            objs = self._objects(ws)
        except Exception:  # World State 형식이 틀림 → 집지 않는다
            return False
        info = next((o for o in objs if o.id == obj["id"]), None)
        if info is None:
            return False

        avoid = frozenset(self.missed.get(piece, ()))  # 앞서 빗나간 잡는 법은 뒤로

        def work(cancelled, arms):
            if cancelled():
                t = time.time()
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            skill = self.make_skill(arms)
            skill.cancelled = cancelled  # 손목 맞추기가 걸음 사이마다 본다
            # 본 가장 높은 물체: 접힌 자세 등에서 바로 갈 때 높이 지나는 바닥 (Codex 12/13 F1)
            others = [o for o in objs if o.id != info.id]  # 내려오는 길 옆 물체 검사 (F1)
            more = {"avoid": avoid} if avoid else {}
            r = skill.pick_hold(arm, info, seen_top_mm=sb.obstacle_top(ws), others=others, **more)
            if r.status != "SUCCESS" and (r.observations or {}).get("back_from_miss"):
                return self._fold_after_miss(arm, arms, ws, cancelled, r)
            if self.unfold is None or r.status == "SUCCESS" or cancelled():
                return r
            # 접힌 팔이면 펴기가 첫 걸음 (R3, 12/09). 편 뒤 여기서 바로 집지 않는다 — 다음
            # tick 이 새 작업대 · 조각별 Gate 로 다시 골라 집는다 (Codex R3-F3)
            got = self.unfold(r, arms, ws, cancelled)
            if got is False:
                return r
            if got is not True:
                return got  # 못 폈음 (observations["unfold"])
            t = time.time()
            done = {"arm": arm, "stage": "unfold", "unfold": True, "unfolded": [arm]}
            return SkillResult("HOLD", None, done, t, t)

        label = f"조립: {piece_name(piece)} 집기 ({arm_name(arm)})"
        pose = _pose(obj)
        if pose is not None:
            self.pick_pose[piece] = pose
            self.pick_z[piece] = _pose_z(obj)
        self.pick_slot.pop(piece, None)  # 칸 밖에서 집으면 되돌릴 칸이 없다 (앞 기록을 안 쓰게)
        if obj.get("slot_id") in self.storage_arm:
            self.pick_slot[piece] = obj["slot_id"]
        self.pick_scene[piece] = [o for o in objs if o.id != info.id]
        return self._start(arm, "pick", piece, label, work, info.id)

    def _fold_after_miss(self, arm, arms, ws, cancelled, r: SkillResult) -> SkillResult:
        """놓치고 대기 자리로 돌아온 팔: 집게를 닫아 빈 집게인지 보고 접힌 자세로 (작업 스레드,
        12/17 사용자).

        - 빈 집게: 접는다. observations["folded_after_miss"] = 접기가 끝난 시각 — 다음 집기는 그 뒤
          찍힌 화면으로 조각 자리를 다시 본다. 못 접었으면 "fold_failed" (팔은 대기 자리 그대로).
        - 무언가 끼어 덜 닫힘: "grip_stuck" — 접지 않고 _finished 가 칸에 되돌리게 한다.
        - 모름 (집게가 반쯤 닫힘 · 못 읽음 · 정지): 접지 않는다 ("fold_failed").
        """
        if not self.fold_after_miss or self.fold is None or cancelled():
            return r
        obs = dict(r.observations or {})
        try:
            chk = self.make_skill(arms).grip_check(arm)
            grip = (chk.observations or {}).get("grip") if chk.status == "SUCCESS" else None
            if grip == "held":
                obs["grip_stuck"] = True
                why = "집게에 무언가 끼어 있음"
            elif grip == "empty":
                why = self.fold(arm, arms, ws, cancelled)
            else:
                why = (chk.observations or {}).get("reason") or chk.failure_code or chk.status
        except Exception as e:  # 깨져도 집기 실패 처리는 그대로 (팔은 대기 자리)
            why = f"{type(e).__name__}: {e}"
        if why is None:
            obs["folded_after_miss"] = time.time()
        else:
            obs["fold_failed"] = str(why)
        return SkillResult(r.status, r.failure_code, obs, r.started_at, r.finished_at)

    def _wait(self, why: str) -> list[str]:
        if why == self.waiting:
            return []
        self.waiting = why
        return [f"기다릴게요. {why}"]

    # ---------- 끝난 작업 ----------
    def _finished(self, arm: str, j: Job) -> list[str]:
        from app.skills.band_handover import CLOSING_STEP, HELD_STEPS

        out = j.m.get("out")
        r = out if isinstance(out, SkillResult) else None
        obs = (r.observations or {}) if r is not None else {}
        if r is None or r.status == "SUCCESS" or j.kind == "unfold" or obs.get("unfold"):
            return self._job_done(arm, j)
        load = self._load_cut(j, obs)
        go_on = self.rules.resume_auto or self.ending
        hand = not load and go_on and self._cut_by_hand(j, r, obs)
        if not load and not hand:
            return self._job_done(arm, j)
        why = _why(r)
        said = []
        if load:
            # keep_going: 사람이 풀 때까지 두지 않고 그 팔만 잠깐 세웠다가 두뇌가 풂 (12/16)
            hold = self.hub.stop_arm if self.keep_going else self.hub.hold_arm
            if not hold(arm, why):
                return self._halt(f"{arm_name(arm)}이 무리해서 멈췄는데 그 팔만 세우지 못했어요.")
            then = (
                "잠깐 쉬었다가 이어 갈게요."
                if self.keep_going
                else "팔을 확인한 뒤 화면에서 정지를 풀어 주세요."
            )
            said = [
                f"{arm_name(arm)}이 무리해서 그 팔만 멈췄어요 ({obs.get('run_message') or why}). "
                f"다른 팔은 계속할게요. {then}"
            ]
        name, at = piece_name(j.piece) if j.piece else "", obs.get("run_at")
        if j.kind == "putback" and obs.get("release_unknown"):
            return said + self._job_done(arm, j)  # 놓았는지 모름 — 모두 세운다
        # 하던 일은 정지가 풀린 뒤 tick 이 잇는다 (펴기와 같은 자리에 적어 밀림을 본다)
        held = j.kind == "pick" and at in HELD_STEPS and isinstance(obs.get("held"), dict)
        if j.kind == "pick" and at in HELD_STEPS and not held:
            return said + self._halt(
                f"{name}을 쥔 채 {arm_name(arm)}이 멈췄어요 (쥔 자세를 모름).", arm
            )
        back = j.kind == "putback" and obs.get("stage") == "run"
        if back and obs.get("hand_gone") and not self.hub.stop_arm(arm, str(obs["hand_gone"])):
            return self._halt(f"손이 보였는데 {arm_name(arm)} 하나만 세우지 못했어요.")
        q = [float(v) for v in obs.get("stop_joints") or []]
        self.cut[arm] = {"q": q, "state": "stopped", "clear": False, "kind": j.kind, "human": load}
        if held:
            self._hold(arm, j, obs)
        closing = j.kind == "pick" and at == CLOSING_STEP  # 쥐었는지 모름 — 그 자리에서 연 뒤 다시
        if closing:
            self.reopen.add(arm)
        if held or back or closing:
            self.astray.add(arm)  # 먼저 그 자리에서 들어 대기 자리로 돌아온다
            self.adrift.add(arm)
            if obs.get("released"):
                self._let_go(arm, j.piece)
                said.append(f"{name}을 칸에 놓았어요.")
            if not closing:
                return said
        if self.ending and j.kind == "give" and not obs.get("released"):
            self.astray.add(arm)  # 종료: 손 위에서 들어 대기 자리로 돌아온 뒤 칸에 놓는다
            self.adrift.add(arm)
        if j.kind == "pick":
            self.order = [x for x in self.order if x != j.piece]
            return said  # 안 쥐었다 — 풀린 뒤 찍힌 화면으로 다시 고른다 (사라졌으면 다른 조각)
        return said + self._job_done(arm, j, stopped_here=load)

    def _load_cut(self, j: Job, obs: dict) -> bool:
        """모터 부하 · 온도로만 섰나 (결정 19). 정지 명령이 실패했거나 모두 정지 중이면 아니다."""
        return (
            self.rules.stop_one_arm
            and obs.get("stop_cause") == "load"
            and "stop_failed" not in obs
            and "error" not in obs
            and not j.m.get("lost")
            and not self.hub.estop
            and self._seq() == self.stop_seq
        )

    def _cut_by_hand(self, j: Job, r: SkillResult, obs: dict) -> bool:
        """손 때문에 그 팔만 섰고 선 자리를 아나 (결정 3-2)."""
        if not obs.get("stop_joints"):
            return False
        if self._hand_cut(j, r, obs):
            return True
        return (
            obs.get("stop_cause") == "hand"
            and bool(obs.get("hand_gone"))
            and "stop_failed" not in obs
            and not j.m.get("lost")
            and not self.hub.estop
            and self._seq() == self.stop_seq
        )

    def _hold(self, arm: str, j: Job, obs: dict) -> None:
        """그 팔이 조각을 쥐었다고 적는다."""
        self.holding[arm] = (j.piece, j.oid)
        self.same_yes.pop(j.piece, None)  # 고른 것을 집었다 — 되돌려 놓으면 새 자리로 본다
        self.held_t[arm] = self.clock()
        if j.piece in self.pick_slot:
            self.held_from[arm] = self.pick_slot[j.piece]
        if isinstance(obs.get("held"), dict):
            self.held_geom[arm] = obs["held"]

    def _grip_held(self, arm: str) -> bool:
        """그 팔 집게가 조각을 쥔 것을 마지막 집게 걸음에서 확인했나 (motion.note_grip)."""
        from app.skills import motion

        slot = self.hub.follower_ids().get(arm)
        return motion.grip_state(self.hub.arms.get(slot)) == motion.GRIP_HELD

    def _job_done(self, arm: str, j: Job, stopped_here: bool = False) -> list[str]:
        """stopped_here: 그 팔을 이미 hub 에 세워 두었다 (모두 세우지 않는다)."""
        out = j.m.get("out")
        r = out if isinstance(out, SkillResult) else None
        err = j.m.get("error")
        name = piece_name(j.piece)
        ok = r is not None and r.status == "SUCCESS" and not j.m.get("lost")
        obs = (r.observations or {}) if r is not None else {}
        # hub 가 세운 작업 (■ · 손 · 팔 하나 정지 · 소식 끊김). 말 · 풀기는 두뇌 · hub 가 맡는다
        stopped = bool(
            stopped_here
            or j.m.get("cancel")
            or j.m.get("lost")
            or self.hub.estop
            or arm in self.hub.arm_stops
        )
        # Skill 이 움직이다 끝까지 못 가 팔을 그 자리에 세웠다 (motion.execute → arm.stop() 걸림)
        latched = not ok and ("error" in obs or obs.get("run_status") not in (None, "DONE"))
        why = err or _why(r)
        moved = ok or bool(obs.get("unfolded")) or "run_status" in obs or "error" in obs
        if arm in self.cut and moved and self.cut[arm].get("kind", "unfold") == "unfold":
            # 팔이 다시 움직였다 — 확인한 자리에서 출발했다. 다시 손으로 섰으면 아래에서 새로 적는다
            # 움직이기 전에 섰으면(계획 · 취소) 적어 둔 자리를 그대로 둔다 (Codex B5-F5)
            del self.cut[arm]
        if j.kind == "unfold":
            obs = dict(obs, unfold=obs.get("unfold") or True)  # 펴기 결과로만 다룬다 (B5)
        if j.kind in ("pick", "unfold"):
            if ok and j.kind == "pick":
                self._hold(arm, j, obs)
                side = "왼쪽" if arm == self.settings.left_arm else "오른쪽"
                words = f"{name} 들고 있어요. {side}에 손을 펴 주세요."
                if obs.get("wrist_aligned") is False and obs.get("wrist_reason"):
                    # 맞추기를 켰는데 못 쓰고 위 카메라 값으로 집음
                    # — 맞춘 성공으로 세지 않게 (12/09 Codex F7)
                    words += f" (손목 맞추기 없이 집었어요: {obs['wrist_reason']})"
                self.note(
                    "pick_ready",
                    {"ts": r.finished_at, "arm": arm, "piece": j.piece, "text": words},
                )
                held = self.holding[arm]
                seq = self.stop_seq
                self.speech_checks[words] = lambda: (
                    self.active
                    and self._seq() == seq
                    and arm not in self.hub.arm_stops
                    and arm not in self.jobs
                    and self.holding.get(arm) is held
                )
                return [words]
            self.order = [x for x in self.order if x != j.piece]
            if j.kind == "pick" and obs.get("grip_stuck") and not stopped:
                # 놓친 뒤 대기 자리에서 닫아 보니 끼어 있다 — 쥔 것으로 적고 칸에 되돌린다 (12/17)
                self.fails[j.piece] = self.fails.get(j.piece, 0) + 1
                # 집은 자세: 손목 없이 놓쳤으면 그 집기 계획, 손목으로 못 집었으면 처음 위 카메라
                # 값으로 계산한 집기 (held_guess)
                geom = obs.get("held")
                if not isinstance(geom, dict):
                    geom = obs.get("held_guess")
                obs = {**obs, "held": geom}
                if not isinstance(geom, dict):
                    return self._halt(
                        f"{arm_name(arm)} 집게에 무언가 끼어 있어요 (집은 자세를 몰라 되돌릴 수 "
                        "없음). 집게에서 빼 주세요.",
                        arm,
                    )
                self._hold(arm, j, obs)
                self.send_back.add(arm)
                # 놓칠 때 조각이 밀렸을 수 있다 — 그 뒤 찍힌 화면으로 되돌릴 칸을 본다
                self.unfolded_at[arm] = time.time()
                return [f"{name}이 집게에 끼어 있어서 칸에 되돌려 놓을게요."]
            if j.kind == "pick" and self._grip_held(arm) and isinstance(obs.get("held"), dict):
                # 쥔 것을 확인한 뒤 섰다 — 쥔 팔로 적어 두지 않으면 다시 시작할 때 빈 팔로 보고
                # 집게를 열어 떨어뜨린다. 다시 시작하면 먼저 그 자리에서 들어 대기 자리로 돌아온다
                self._hold(arm, j, obs)
                self.astray.add(arm)
                self.adrift.add(arm)
            unfold = bool(obs.get("unfold"))
            if unfold and obs.get("unfolded"):
                # 팔을 폈다 — 그 뒤 찍힌 화면으로만 고르게 끝난 시각을 적는다. 팔 하나 정지가
                # 같이 걸렸어도 적는다 (다른 팔이 옛 화면으로 집지 않게, Codex R3-F3 마지막 리뷰)
                self.unfolded_at[arm] = r.finished_at if r is not None else time.time()
            if unfold and not obs.get("unfolded") and self._hand_cut(j, r, obs):
                # 펴다가 손 정지(그 팔 하나)로 섰다 (B5, 12/10 사용자 결정) — 모두 세우지 않고
                # 선 자리 관절을 적어 둔다. 손이 빠지면 토크 · 관절을 보고 이어 펼지 묻는다
                q = obs.get("stop_joints")
                if not isinstance(q, list) or not q:
                    return self._halt(
                        f"{arm_name(arm)}을 펴다가 멈췄어요 (선 자리 관절을 모름).", arm
                    )
                self.cut[arm] = {"q": [float(v) for v in q], "state": "stopped", "clear": False}
                # 팔이 움직였다 — 그 뒤 찍힌 화면으로만 고른다 (편 것과 같은 규칙)
                self.unfolded_at[arm] = r.finished_at if r is not None else time.time()
                if self.rules.resume_auto:
                    return [f"손이 비키면 {arm_name(arm)} 펴기를 이어 갈게요."]
                return [f"손이 비키면 {arm_name(arm)} 펴기를 이어 갈지 여쭐게요."]
            if unfold and not obs.get("unfolded") and ("run_status" in obs or "error" in obs):
                # 펴다가 팔이 움직인 뒤 멈춤 · 도착 확인 실패 — 팔 자리를 모른다. 팔 하나 정지가
                # 같이 걸렸어도 먼저 본다 (Codex R3-F5 재검토)
                return self._halt(f"{arm_name(arm)}을 펴다가 멈췄어요 ({why}).", arm)
            if stopped:
                return []  # 정지는 두뇌가 말한다. 조각 실패로 세지 않는다
            if unfold:  # 펴기 결과 — 조각 탓이 아니므로 조각 실패로 세지 않는다
                if obs.get("unfolded"):
                    # 폈다. 팔이 막 움직여 작업대 결과가 잠깐 없다 — 그 기다리는 말은 하지 않고
                    # 편 뒤 찍힌 작업대로 다시 골라 집는다 (_pick_next, 위에서 시각을 적음)
                    return []
                if latched:
                    return self._halt(f"{arm_name(arm)}을 펴다가 멈췄어요 ({why}).", arm)
                if r is not None and r.failure_code == "STATE_INVALID":
                    # 작업대 높이를 잠깐 모름 (팔 안 움직임) — 다시 보면 다음 tick 에 다시 해 본다
                    return []
                self.unfold_failed[arm] = why  # 길이 안 섬 (팔 안 움직임) — 다시 시작까지 안 씀
                what = f"{name}을 집지 않았어요" if j.piece else "그 자리에 둘게요"
                return [
                    f"{arm_name(arm)}을 펴지 못해 {what} ({why}). "
                    "팔을 매트 위로 옮긴 뒤 '조립 시작'이라고 말해 주세요."
                ]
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
                if self.plan is not None:
                    return self._plan_miss(j.piece, reason)  # 사람에게 옮겨 달라지 않고 미룬다
                return [
                    f"{arm_name(arm)}이 {name}을 지금 자리 · 방향으로는 못 집어요 ({reason}). "
                    "조각을 옮기거나 돌려 주세요."
                ]
            if latched and obs.get("run_status") != "MISSED":
                if not self.keep_going:
                    return self._halt(f"{name}을 집다가 {arm_name(arm)}이 멈췄어요 ({why}).")
                # 그 팔만 세우고 (아래) 풀리면 대기 자리로 먼저 돌아온다. 조각은 실패로 세어 미룬다
                self.astray.add(arm)
            # 못 쥠: 빈 집게로 그 자리에 섰다 → 팔 하나 정지로 hub 에 알린다. 가까이 로봇 구역
            # 손이 없으면 두뇌가 풀고 (자동 풀림), 그다음 tick 에서 다시 집는다
            if latched and not self.hub.stop_arm(arm, "집기 실패 — 다시 집기 전"):
                return self._halt(f"{name}을 못 집었는데 {arm_name(arm)}을 세워 두지 못했어요.")
            if r is not None and r.failure_code == "GRASP_FAILED":
                self._note_miss(arm, j.piece, r, obs)
            folded = obs.get("folded_after_miss")
            if folded is not None:
                self.unfolded_at[arm] = float(folded)  # 접은 뒤 찍힌 화면으로만 다시 고른다
            tried = obs.get("attempts")
            if (
                not self.keep_going
                and r is not None
                and r.failure_code == "GRASP_FAILED"
                and obs.get("wrist_aligned")
                and isinstance(tried, int)
                and tried > 0
            ):
                # 손목 맞추기가 Skill 안에서 이미 다시 잡아 봤다 → 또 집지 않고 뺀다
                # (12/09 Codex F3, 설계 docs/plan/proposals/2026-12-07_wrist-grasp-auto.md 3))
                if self.plan is not None:
                    return self._plan_miss(j.piece, why)
                self.excluded.add(j.piece)
                return [f"{name}은 직접 가져가 주세요."]  # 까닭은 기록에 (말은 짧게)
            self.fails[j.piece] = self.fails.get(j.piece, 0) + 1
            if self.fails[j.piece] >= TRIES:
                if self.plan is not None:
                    return self._plan_miss(j.piece, why)  # 빼지 않고 미뤘다가 나중에 다시
                self.excluded.add(j.piece)
                return [f"{name}은 직접 가져가 주세요."]
            if folded is not None:
                return [f"{name}을 못 집어서 팔을 접었다가 자리를 다시 보고 집을게요."]
            return [f"{name} 다시 집을게요."]
        if j.kind == "drop":
            return self._dropped(arm, j, r, ok, stopped, latched, why)
        if j.kind == "back":
            return self._backed(arm, r, ok, stopped, latched, why)
        if j.kind == "putback":
            return self._put_back_done(arm, j, r, ok, stopped, why)
        if j.kind == "setdown":
            return self._set_down_done(arm, j.piece, r, ok, stopped, why)
        # give — 집게를 열었으면(released) 물러나기가 멈춰도 조각은 건넨 것이다
        if ok or obs.get("released"):
            self._gave(arm, j.piece, "hand")
            said = [] if j.release_announced else [f"{name}을 놓았어요."]
            if ok and said:
                self._check_delivery_speech(said[0])
            if ok or stopped:
                return said
            if obs.get("hand_gone"):  # 집게를 여는 중에 손이 빠졌다 — 떨어졌을 수 있다
                said = [
                    f"{name}을 놓았어요. 여는 중에 손이 빠졌으니 조각을 확인해 주세요."
                    f" ({obs['hand_gone']})"  # 정확한 이유도 기록에 (Codex 12/14 F8)
                ]
                if self.hub.stop_arm(arm, str(obs["hand_gone"])):
                    return said
                return said + self._halt(f"{arm_name(arm)} 하나만 세우지 못했어요.")
            return said + self._halt(f"물러나다가 {arm_name(arm)}이 멈췄어요 ({why}).", arm)
        if stopped:
            return []  # 정지는 두뇌가 말한다. 풀린 뒤 띠에 멈춘 손이 있으면 다시 건넨다
        if obs.get("hand_gone"):
            # Skill 이 그 자리에 세운 팔을 hub 에 알린다 → 가까이 로봇 구역 손이 없으면 두뇌가 푼다
            if not self.hub.stop_arm(arm, str(obs["hand_gone"])):
                return self._halt(f"손이 벗어났는데 {arm_name(arm)} 하나만 세우지 못했어요.")
            # 정확한 이유를 괄호로 붙인다 — 기록에 남겨 원인을 가르려고 (12/14 7판: 손을 그대로
            # 뒀는데 4번 섬, 이유 글자가 기록에 없었음)
            why_gone = f" ({obs['hand_gone']})"
            stopped_words = f"손이 놓을 곳에서 벗어나서 {arm_name(arm)}을 세웠어요.{why_gone}"
            if obs.get("no_arrival"):
                # 손은 그대로일 수 있다 — 같은 손에 바로 다시 가서 또 서지 않게 빠지길 기다린다
                self.wait_clear.add(arm)
                x, y = obs["hand_mm"]
                self.no_arrival[arm] = ((float(x), float(y)), None)
                stopped_words = (
                    f"손바닥 위에 온 것이 안 보여서 놓지 않고 {arm_name(arm)}을 세웠어요. "
                    f"손을 뺐다가 다시 내밀어 주세요.{why_gone}"
                )
            if self.ask is None and self.asking is None:  # 질문은 하나씩
                # #234 E6: "계속 받으시겠습니까?" — 대답 전에는 전달 칸에 놓지 않는다
                self.keep[arm] = "ask"
                self.ask = {"kind": "keep", "piece": j.piece, "arm": arm, "prompt": KEEP_ASK}
                return [stopped_words]
            return [f"{stopped_words} 다시 손을 멈추면 놓아 드려요."]
        if latched:
            if r is not None and r.failure_code == "PLACE_MISMATCH":
                return self._halt(f"{arm_name(arm)} 집게가 열리지 않았어요.", arm)
            return self._halt(f"{name}을 건네다가 {arm_name(arm)}이 멈췄어요 ({why}).", arm)
        self.wait_clear.add(arm)  # 같은 손에 바로 다시 가지 않는다 (손이 한 번 빠진 뒤 다시)
        if "쥔 조각 없음" in str(obs.get("reason", "")):
            self._let_go(arm, j.piece)
            return [f"{name}을 놓친 것 같아요. 수납칸에 다시 놓아 주세요."]
        if "손이 너무 높음" in str(obs.get("reason", "")):
            return ["손이 높아서 놓지 못했어요. 손을 뺐다가 조금 낮게 다시 내밀어 주세요."]
        return [f"손 위로 가지 못했어요 ({why}). 손을 띠 가운데 쪽으로 옮겨 주세요."]

    def _let_go(self, arm: str, piece: str) -> None:
        refused = self.no_drop.get(arm)
        if refused is not None and refused[0] == piece:
            del self.no_drop[arm]  # 그 조각 때문인 거절은 그 조각과 함께 잊는다 (P2-6)
        self.holding.pop(arm, None)
        self.held_t.pop(arm, None)
        self.held_geom.pop(arm, None)
        self.held_from.pop(arm, None)
        self.no_back.pop(arm, None)
        self.send_back.discard(arm)
        self.keep.pop(arm, None)
        self.give_asked.discard(piece)
        self.order = [x for x in self.order if x != piece]

    def _gave(self, arm: str, piece: str, where: str) -> None:
        """건넸다 (손 또는 전달 칸). 그때 쓴 조각 수를 같이 적는다 (건너뛰기 판단, 3-3)."""
        n = len(self._used())
        self._let_go(arm, piece)
        self.aside.discard(piece)
        self.placed.append(piece)
        self.given.append((piece, where, n))

    def _check_delivery_speech(self, text: str) -> None:
        """같은 조립에서 더 최근에 건넨 조각이 있으면 지난 안내는 자막으로 남긴다."""
        self._delivery_notice = None
        receipt, seq = self.given[-1], self.stop_seq

        def current() -> bool:
            latest = self.given[-1:]
            return (
                self._delivery_notice is None
                and bool(latest)
                and latest[0] is receipt
                and self._seq() == seq
            )

        self.speech_checks[text] = current

    def _release_speech(self, arm: str, j: Job, *, done: bool) -> list[str]:
        """복귀 중에도 열기 성공을 알린다. 전달 집계와 다음 동작은 작업이 끝날 때 처리한다."""
        release = j.release
        if release is None or not release.done():
            return []
        j.release = None
        piece = piece_name(j.piece)
        where = f" {wb.slot_word(j.oid)}에" if j.kind == "drop" else ""
        words = f"{piece}을{where} 놓았어요."
        self.note(
            "delivery_release",
            {
                "ts": release.result(),
                "arm": arm,
                "piece": j.piece,
                "where": j.oid or "hand",
                "text": words,
            },
        )
        if done or not self.active or self.hub.estop or self._seq() != self.stop_seq:
            return []
        self._delivery_notice = j
        j.release_announced = True
        seq = self.stop_seq
        self.speech_checks[words] = lambda: self._delivery_notice is j and self._seq() == seq
        return [words]

    def _dropped(self, arm, j: Job, r, ok, stopped, latched, why) -> list[str]:
        """전달 칸에 놓기가 끝났다."""
        obs = (r.observations or {}) if r is not None else {}
        name, slot = piece_name(j.piece), j.oid
        where = wb.slot_word(slot)
        moved = obs.get("stage") == "run"
        if obs.get("release_unknown"):
            # 열기 명령은 보냈는데 열렸는지 못 읽음 — 쥐었는지 모른다 (P2-2). 칸은 찬 것으로 본다
            self.astray.add(arm)
            self.slot_wait[slot] = "placed"
            return self._halt(
                f"{name}을 {where}에 놓았는지 몰라요 ({why}). 팔과 전달 칸을 확인해 주세요.", arm
            )
        if ok or obs.get("released"):
            self._gave(arm, j.piece, slot)
            self.slot_wait[slot] = "placed"
            said = [] if j.release_announced else [f"{name}을 {where}에 놓았어요."]
            if ok:
                if said:
                    self._check_delivery_speech(said[0])
                return said
            self.astray.add(arm)  # 놓은 뒤 돌아오다 섰다 — 대기 자리로 먼저 돌아온다
            if stopped:
                return said
            if obs.get("hand_gone"):
                if self.hub.stop_arm(arm, str(obs["hand_gone"])):
                    return said + [f"손이 보여서 {arm_name(arm)}을 세웠어요. 손을 빼면 돌아갈게요."]
                return said + self._halt(f"{arm_name(arm)} 하나만 세우지 못했어요.")
            return said + self._halt(
                f"{where}에서 돌아오다가 {arm_name(arm)}이 멈췄어요 ({why}).", arm
            )
        if moved:
            self.astray.add(arm)  # 쥔 채 전달 칸 쪽에서 섰다
        if stopped:
            return []  # 정지는 두뇌가 말한다. 풀린 뒤 대기 자리로 돌아와 다시 본다
        if obs.get("hand_gone"):
            if self.hub.stop_arm(arm, str(obs["hand_gone"])):
                return [
                    f"{where} 가까이 손이 보여서 {arm_name(arm)}을 세웠어요. "
                    f"손을 빼면 {name}을 들고 기다리는 자리로 돌아갈게요."
                ]
            return self._halt(f"손이 보였는데 {arm_name(arm)} 하나만 세우지 못했어요.")
        if latched or moved:
            if r is not None and r.failure_code == "PLACE_MISMATCH":
                return self._halt(f"{arm_name(arm)} 집게가 열리지 않았어요.", arm)
            return self._halt(f"{name}을 {where}에 놓다가 {arm_name(arm)}이 멈췄어요 ({why}).", arm)
        if "쥔 조각 없음" in str(obs.get("reason", "")):
            self._let_go(arm, j.piece)
            return [f"{name}을 놓친 것 같아요. 수납칸에 다시 놓아 주세요."]
        # 계획에서 거절 — 팔은 안 움직였다. 조각 모양 때문이면 그 조각만, 아니면 이 팔은
        # 이번 조립에서 전달 칸에 놓지 않는다 (P2-6)
        self.no_drop[arm] = (j.piece if obs.get("piece_refused") else None, why)
        return [
            f"{name}을 {where}에 놓지 못해요 ({why}). 건넴 띠에 손을 멈춰 주시면 손에 드릴게요."
        ]

    def _backed(self, arm, r, ok, stopped, latched, why) -> list[str]:
        """대기 자리로 돌아가기가 끝났다."""
        obs = (r.observations or {}) if r is not None else {}
        if ok:
            self.astray.discard(arm)
            if arm in self.adrift:  # 팔이 작업대 위를 지났다 — 그 뒤 찍힌 화면으로만 고른다
                self.adrift.discard(arm)
                self.reopen.discard(arm)
                self.unfolded_at[arm] = r.finished_at
            return []
        if stopped:
            return []  # 풀린 뒤 다시 돌아간다
        if arm in self.holding and "쥔 조각 없음" in str(obs.get("reason", "")):
            name = piece_name(self.holding[arm][0])
            self._let_go(arm, self.holding[arm][0])
            return [f"{name}을 놓친 것 같아요. 수납칸에 다시 놓아 주세요."]
        if obs.get("hand_gone"):
            if self.hub.stop_arm(arm, str(obs["hand_gone"])):
                return [f"손이 보여서 {arm_name(arm)}을 세웠어요. 손을 빼면 돌아갈게요."]
            return self._halt(f"손이 보였는데 {arm_name(arm)} 하나만 세우지 못했어요.")
        if latched or obs.get("stage") == "run":
            return self._halt(f"{arm_name(arm)}이 기다리는 자리로 돌아가다 멈췄어요 ({why}).", arm)
        if self.ending:
            self.end_noback.add(arm)  # 선 자리에서 바로 놓을 길을 본다
            return []
        self.active = False
        if obs.get("away_from_slot"):
            # 손끝이 전달 칸에서 멀다 (사람이 옮겨 둠) — 전달 칸 쪽에 선 팔이 아니다 (P1-2)
            self.astray.discard(arm)
            return [
                f"{arm_name(arm)}이 기다리는 자리 쪽 길 밖에 있어요 ({why}). "
                "팔을 기다리는 자리 쪽으로 옮긴 뒤 조립 시작이라고 말해 주세요."
            ]
        return [
            f"{arm_name(arm)}을 기다리는 자리로 돌리지 못했어요 ({why}). "
            "팔을 확인한 뒤 조립 시작이라고 말해 주세요."
        ]

    def _put_back_done(self, arm, j: Job, r, ok, stopped, why) -> list[str]:
        """집은 자리에 되돌리기가 끝났다 (F4)."""
        obs = (r.observations or {}) if r is not None else {}
        name = piece_name(j.piece)
        if ok:
            home = self.held_from.get(arm)
            self._let_go(arm, j.piece)
            # 팔이 움직였다 — 그 뒤 찍힌 화면으로만 다음 조각을 고른다 (되돌린 조각이 칸에 보이고
            # 옛 화면으로 집지 않게, 편 뒤와 같은 규칙). 기다리는 말은 하지 않는다
            self.unfolded_at[arm] = r.finished_at
            slot = obs.get("slot")
            if slot is not None and slot != home:
                return [f"{name}을 빈 {slot} 칸에 놓았어요."]
            return [f"{name}을 집은 자리에 되돌려 놓았어요."]
        if obs.get("release_unknown"):
            return self._halt(
                f"{name}을 집은 자리에 놓았는지 몰라요 ({why}). 팔과 수납칸을 확인해 주세요.", arm
            )
        if obs.get("released"):
            self._let_go(arm, j.piece)  # 조각은 수납칸에 놓았다
            return self._halt(f"{name}을 놓고 돌아오다가 {arm_name(arm)}이 멈췄어요 ({why}).", arm)
        if obs.get("stage") == "run":
            # 쥔 채 대기 자리 밖에 섰다 — 손 · 정지 때문이어도 자리를 모르니 모두 세운다
            return self._halt(
                f"{name}을 집은 자리에 되돌리다가 {arm_name(arm)}이 멈췄어요 ({why}).", arm
            )
        if stopped:
            return []  # 움직이기 전 정지 — 정지는 두뇌가 말한다. 풀린 뒤 다시 본다
        if self.ending and "쥔 조각 없음" not in str(obs.get("reason", "")):
            if not (obs.get("recheck") and self._end_again(arm)):
                self.no_back[arm] = (j.piece, why)  # 다음 tick 이 그 자리에 내려놓는다
            return []
        if obs.get("recheck"):  # 칸이 그새 찼거나 모름 — 팔은 안 움직였다. 다음 tick 에 다시 본다
            return self._wait(
                f"{self._due_words(None)} 집은 자리에 되돌릴 수도 없어요 ({name}: {why})."
            )
        if "쥔 조각 없음" in str(obs.get("reason", "")):
            self._let_go(arm, j.piece)
            return [f"{name}을 놓친 것 같아요. 수납칸에 다시 놓아 주세요."]
        self.no_back[arm] = (j.piece, why)  # 계획에서 거절 — 팔은 안 움직였다
        return [
            f"{name}을 집은 자리에 되돌리지 못해요 ({why}). 들고 있을게요. "
            "다른 조각을 먼저 쓰시거나, 조립을 멈추고 다시 시작해 주세요."
        ]

    def _hand_cut(self, j: Job, r: SkillResult | None, obs: dict) -> bool:
        """펴기가 그 팔 하나 정지(손)로만 섰나 (B5). 모두 정지 · 소식 끊김 · 오류 · 도착 확인
        실패(STATE_INVALID)는 아니다 — 그건 예전처럼 모두 세운다 (Codex R3-F5).

        Skill 이 취소만으로 섰다고 적은 결과(standby: stop_cause "cancel", 모터 위험 · 길 검사 ·
        정지 명령 실패가 아님)만 본다. 걸음 사이에 섰거나(run_status ESTOP), 명령을 다 보낸 뒤
        도착 확인 전에 취소를 봤다(run_status DONE). 선 자리는 Skill 이 선 직후 읽은 관절
        (stop_joints)로 적고, 이어 펴기 전에 다시 비교한다 (Codex B5-F1 · F2).
        """
        return (
            r is not None
            and r.failure_code == "ESTOP"
            and obs.get("stop_cause") == "cancel"
            and "stop_failed" not in obs
            and obs.get("run_status") in ("ESTOP", "DONE")
            and "error" not in obs
            and bool(j.m.get("cancel"))  # hub.stop_arm 이 그 팔 작업에 건 취소
            and not j.m.get("lost")
            and not self.hub.estop
            and self._seq() == self.stop_seq  # 그사이 모두 정지가 없었다
        )

    def _read_joints(self, arm: str) -> list[float] | None:
        slot = self.hub.follower_ids().get(arm)
        a = self.hub.arm(slot) if slot else None
        try:
            q = a.read_joints() if a is not None else None
        except Exception:
            return None
        return [float(v) for v in q] if q else None

    def _cut_moved(self, arm: str, pushed: bool = True) -> str:
        """펴다가 선 팔을 이어 펴도 되나 (B5). 안 되면 이유, 되면 "".

        토크가 꺼졌거나(사람이 팔을 받쳤을 수 있음) 관절이 선 자리에서 CUT_TOL_DEG 넘게 달라졌으면
        (손이 밀었음) 팔 자리를 믿지 않는다. 길은 이어 펼 때 지금 관절에서 다시 본다.
        pushed=False: 사람이 팔을 확인하고 풀었다 — 토크만 본다.
        """
        slot = self.hub.follower_ids().get(arm)
        a = self.hub.arm(slot) if slot else None
        try:
            torque = a.read_torque() if a is not None else None
        except Exception:
            torque = None
        if torque is not True:
            return "토크가 켜져 있는지 확인하지 못했어요"
        if not pushed:
            return ""
        q = self._read_joints(arm)
        was = (self.cut.get(arm) or {}).get("q") or []
        if q is None or len(q) != len(was):
            return "관절을 읽지 못했어요"
        moved = [(i + 1, abs(a1 - b1)) for i, (a1, b1) in enumerate(zip(q, was, strict=True))]
        far = [(i, d) for i, d in moved if d > CUT_TOL_DEG]
        if far:
            i, d = max(far, key=lambda x: x[1])
            return f"팔이 움직였어요 (관절 {i} {d:.1f}도)"
        return ""

    def _halt(self, what: str, arm: str | None = None) -> list[str]:
        """Skill 이 손 · 정지 때문이 아닌 까닭(모터 · 범위 · 통신 · 집게)으로 팔을 세웠다.

        팔 · 조각 상태를 모르므로 모두 세우고 조립을 멈춘다. 사람이 확인한 뒤 화면에서 정지를
        풀면 두뇌가 "이어서 할까요?" 를 묻는다 ("응" 이면 이어 감, 12/15 사용자 결정).
        keep_going 이고 arm 을 주면 그 팔만 세우고 (두뇌가 자동으로 풂) 대기 자리로 돌려 이어 간다.
        """
        if arm is not None and self.keep_going:
            if self.hub.stop_arm(arm, what):
                self.astray.add(arm)  # 풀리면 먼저 대기 자리로 돌아온 뒤 다른 일
                return [f"{what} {arm_name(arm)}을 대기 자리로 돌리고 이어 갈게요."]
            what = f"{what} {arm_name(arm)} 하나만 세우지 못했어요."
        failed = self.hub.stop_all()
        self._pause()
        self.active = False
        words = (
            f"{what} 모든 팔을 세우고 조립을 멈출게요. 확인한 뒤 화면에서 정지를 풀어 주세요. "
            "풀면 이어서 할지 여쭐게요."
        )
        if failed:
            words += f" {', '.join(failed)} 정지 명령이 실패했어요. 멀티탭을 꺼 주세요."
        return [words]


def _valid(ws) -> bool:
    """믿을 수 있는 World State 인가. valid=True 가 적힌 것만 믿는다 (interfaces 1장 규칙:
    계획 · 결과 확인에는 valid=True 만). 없거나 valid 가 빠졌거나 False 면 아니다."""
    return isinstance(ws, dict) and ws.get("valid") is True


def _where_word(obj: dict) -> str:
    """물건이 있는 곳을 말로 ("S1 칸", 칸 밖이면 매트 자리)."""
    slot = obj.get("slot_id")
    if slot is not None:
        return f"{slot} 칸"
    x, y = _pose(obj)[:2]
    return f"칸 밖 (x {x:.0f} · y {y:.0f})"


def _near(obj: dict, at) -> bool:
    """물건이 그 자리 (x, y) 에서 SAME_MM 안인가. 자리를 모르면 아니다."""
    p = _pose(obj)
    return p is not None and math.dist(p[:2], at) <= SAME_MM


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


def _pose_z(obj: dict) -> float | None:
    """World State 물건의 높이 값 (pose z = 높이 절반). 모르면 None."""
    try:
        return float(obj["pose_mm"][2])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _why(r: SkillResult | None) -> str:
    if r is None:
        return "결과 없음"
    obs = r.observations or {}
    return (
        " · ".join(str(x) for x in (r.failure_code, obs.get("reason"), obs.get("run_message")) if x)
        or r.status
    )
