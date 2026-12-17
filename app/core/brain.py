"""한방 v2 두뇌 (작업 1.7 · 1.8, PRD F1 · F3 · F8 · F13).

v1 `app/ui/pages_auto.py` 의 말 처리 · 확인 · 실행 · 정리 제안 · 먼저 말 걸기 · 손 정지 ·
화면 소식 감시를 Streamlit 없이 옮겼다.
v1 파일은 고치지 않는다 (같은 로직이 두 벌, 설계 7절 위험 2).

말 한 마디가 지나는 길 (hear):
  "멈춰" 류            → stop()  (계획기 · Gate 안 거침)
  기다리던 질문의 대답 → 그 질문 처리 (질문이 나오기 전에 한 대답은 받지 않음)
  앱 조작 목록         → app_control (Gate 없음, 팔 안 움직임)
  그 밖               → 계획(별도 스레드) → Gate → 묻기 → "응" → 다시 Gate → Skill

지키는 v1 안전 동작 (#180, PRD F1 — tests/test_brain_v2.py 에 하나씩):
  1. 실행 직전 지금 World State 로 다시 안전 검사한다.
  2. 손 감지가 hand_fresh_s(4초) 넘게 안 돌았으면 팔을 움직이지 않는다.
  3. 팔이 움직이는 중 위험한 손이 보이면 팔을 세운다 (D-20 · eyes()):
     사람 구역 · 건넴 띠 손은 두고, 로봇 구역 손은 그 손에서 가까운 팔이 움직일 때 그 팔만
     세운다 (hub.stop_arm). 그 팔 가까이 위험한 손이 release_frames(3)번 연속 안 보이면 푼다.
     구역 · 가까운 팔 · 움직이는 팔을 모르면 손이 보이는 것만으로 모두 세운다 (대비책).
  4. 실행 중 손 감지가 멈추면 팔을 세운다.
  5. 화면 소식이 heartbeat_s(3초) 넘게 끊기면 팔을 세운다 (hub.start_job 의 감시 스레드).
  6. 질문이 나오기 전에 한 대답은 대답으로 받지 않는다.
  7. 새 말이 오면 기다리던 제안은 취소한다.
  8. 움직이기 전에는 늘 묻는다 (v2 에는 자동 모드가 없다). 설정 confirm_commands: false 면
     D-18 확인 모드 표대로 사람이 시킨 일은 Gate 통과 뒤 바로 실행하고, 로봇이 먼저 하는 일
     (정리 제안 · 범위 밖 팔 대기 자세 제안)과 Gate 되묻기만 묻는다 (12/08).
     예외 하나: "응" 한(또는 바로 실행한) 명령이 로봇 구역 손 때문에 팔 하나만 멈췄다가
     손이 비켜 풀리면, 묻지 않고 남은 단계를 이어 간다 (12/08 사용자 결정, _try_resume).
     이때도 지금 작업대로 다시 검사하고, ■ · 새 말 · 60초가 지나면 버린다.
     정리 제안은 "응" 직전에 다시 계산 · 검사한다.
     예외: "조립 시작" (D-01 · D-14) — 이 말이 확인이고, 그 뒤 조각마다 묻지 않는다
     (app/core/assembly.py, 조각마다 Gate 는 거친다).
     대기 자세로 옮기기(config standby)도 로봇 계획 질문과 같은 자리 · 같은 "응" 으로만 움직인다.
     예외: 사람이 말로 시킨 "대기 자세로 가" · "팔 접어 줘" (D-18 확인 규칙: 사람이 시킨 일은
     바로 실행) — 그 말이 확인이다. ■ 정지 · 손 정지 · 작업대 상태 검사는 그대로 거친다.

로봇 계획의 "응" 은 말(또는 설정 탭 글자 칸)로만 받는다.
화면 버튼으로 승인하는 함수는 만들지 않는다.
화면 확인 창(confirm_app)은 앱 조작(토크 끄기)만 확인한다.

소리로 내는 말 (12/08 사용자 결정: 말할 것만 소리로). 나머지는 자막 · 진행 기록에만 남긴다.
  소리: 질문 전부("응"을 말로 받아야 함) · 안전 정지와 정지 실패 경고 · 팔이 움직이기 직전 알림 ·
        질문 · 인사에 대한 대답 · 작업 결과(못 함 · 거절 포함) · 조립 흐름의 안내.
  화면: 말을 안 받은 까닭 · 제안 취소 · 앱 조작 결과 · 정지 풀림 · 설정 · 모델 확인 안내.
        (앱 조작이 빠진 것을 되묻는 말과, 명령 처리에 실패했다는 짧은 말은 소리)
  새 말을 더할 때: 안전이나 사람의 행동에 필요하면 _say, 아니면 _note (_app_say 는 화면만).
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from app.core import app_control as ac
from app.core import assembly as asm
from app.core import errand as er
from app.core import grasp_config
from app.core import hand_zone as hz
from app.core import pico_voice as pv
from app.core import readiness as rd
from app.core import safety_gate as sg
from app.core.config_v2 import V2Config, from_dict
from app.core.estop import is_release_request, is_stop_command
from app.core.eventlog import EventLog
from app.core.finish import BUSY_SAY, Finish
from app.core.pico_voice import PicoVoice
from app.core.planner import is_handover_id
from app.core.recorder import RecorderControl
from app.core.used_watch import UsedWatch
from app.core.voice import fix_heard, strip_wake
from app.hw import hub as hb

STAGES = ("듣기", "계획", "가드레일", "확인", "실행", "결과")
_STAGE_OF = {"hear": 0, "plan": 1, "gate": 2, "ask": 3, "act": 4, "say": 5}

# 기다리던 질문에 대한 짧은 대답 (말 전체가 이것일 때만 — "응 그리고 A 줘" 는 새 명령). v1 과 같다.
# '어' · '음' 같은 머뭇거림은 넣지 않는다. 물음표가 붙으면("좋아?") 대답이 아님.
YES = {"응", "네", "예", "그래", "좋아", "옮겨", "옮겨줘", "해줘", "그렇게해줘", "응해줘"}
NO = {"아니", "아니야", "아니요", "아뇨", "싫어", "하지마", "됐어", "취소", "취소해줘"}

# 대상만 되물은 직후에만 허용한다. 부정·질문·복합 요청은 새 문장으로 해석한다.
HANDOVER_TARGET = re.compile(
    r"(?:(?:아니|아니요)[, ]+)?"
    r"(?P<target>(?:빨간|빨강|빨간색|주황색?|노란색?|노랑|파란색?|파랑|갈색|초록색?|보라색?)"
    r"(?:\s*(?:조각|블록|거|것))?|[VLTZABP]\s*조각)"
    r"(?:으로|로|이요|요|이야)?[.!]*",
    re.IGNORECASE,
)
STOP_STATUS = re.compile(
    r"(?:지금\s*)?(?:(?:정지|멈춘)\s*상태(?:야|예요|인가요)|멈춰\s*있(?:어|어요|나요))[.?]*"
)
ASSEMBLY_PROGRESS = re.compile(r"(?:지금\s*)?(?:조립\s*)?몇\s*단계(?:야|예요|인가요)[.?]*")

# 먼저 말 걸기 (v1 pages_auto 와 같은 값)
NUDGE_IDLE_S = 20.0  # 마지막 말 · 동작 뒤 이만큼 조용해야 먼저 말을 건다
NUDGE_STABLE = 3  # 새 World State 판단이 몇 번 연속 같은 작업대여야
NUDGE_GAP_S = 60.0  # 먼저 물은 뒤 다음에 먼저 묻기까지 최소 간격
# 쓴 조각 (decisions 9-2 #8): 로봇이 전달 칸에 놓은 조각이 새 World State 판단에서 이만큼 연속
# 그 칸에 안 보이면 사람이 가져가 쓴 것으로 본다
USED_MISSES = 3
USED_HAND_NEAR_MM = 100.0  # 칸 가운데에서 이 안에 손이 있으면 손에 가린 것일 수 있어 세지 않는다
# 전달 칸만: 손 윤곽으로 가림을 모를 때 쓰는 손 거리. 받는 손을 내미는 자리
# (y 125~137, 12/11 재기)가 전달 칸 (y 105~155) 과 겹쳐 100mm 면 다음 조각을 받는 동안 앞 조각을
# 세지 못한다. 옆으로 가리는 폭 = 손바닥 절반 약 40 + 칸 절반 25 = 65 → 70
# (12/12 재석 결정, 실물 확인 전)
HANDOVER_HAND_NEAR_MM = 70.0
# 작업을 시작한 뒤 이만큼은 작업에 잡힌 팔이 다 움직이는 것으로 본다 — 명령한 팔이 아직
# 관절값에 안 잡혔을 수 있다 (D-20 · Codex F3 선택 A, runtime.HAND_MOVING_S 와 같은 값)
HAND_START_S = 1.0

SKILL_NAMES = [  # v1 pages_think.SKILL_NAMES 와 같다 (그 파일은 Streamlit 을 import 해서 복사)
    "detect_objects",
    "pick_place",
    "hand_over",
    "optimize_layout",
    "verify_result",
    "unfold_corner",
    "fold_half",
]


# 질문을 다시 해 달라는 말 (띄어쓰기 · 문장부호 뺀 꼴)
_AGAIN = re.compile(
    r"(?:방금|아까)?(?:다시(?:한번만?더?)?|한번만?더|한번만?다시|천천히)(?:말해|말씀해|얘기해|들려|물어)"
    r"(?:줘|줄래|주세요|줄래요|봐)?요?|(?:방금|아까)뭐(?:랬어|라고했어|라고했지)요?|"
    r"뭐(?:라고|라구)(?:요|했어|했어요|하셨어요)?|잘못들었어요?|못들었어요?|"
    r"뭐(?:라고)?하셨어요|다시요"
)
# 짐작한 조각이 작업대 상태로 막혔을 때만 짐작을 말한다 (이름이 틀린 것 · 위험 · 금지는 빼고)
_GUESS_STATE = {"HANDOVER_FULL", "HANDOVER_MINE_FULL", "OUT_OF_AREA", "OUT_OF_REACH",
                "NOT_VISIBLE", "SLOT_OCCUPIED", "HAND_IN_AREA"}  # fmt: skip


def _has_batchim(word: str) -> bool:
    c = (word or " ")[-1]
    return "가" <= c <= "힣" and (ord(c) - 0xAC00) % 28 != 0


# 버튼을 묻는 말이어도 이 말이 있으면 정지가 먼저다 ("멈춰! 비상정지 어디야?")
_STRONG_STOP = re.compile(r"멈춰|멈춰요|멈추라|스톱|스탑|stop|그만|위험|서\s*[!]|세워")


def reply_kind(text: str) -> str | None:
    """'응' 류면 "yes", '아니' 류면 "no", 그 밖은 None (새 명령)."""
    if "?" in text or "？" in text:
        return None
    t = "".join(ch for ch in text if ch.isalnum())  # 띄어쓰기 · 문장부호 빼고 비교
    return "yes" if t in YES else "no" if t in NO else None


# "조립 시작" 뒤 "조각 전달을 시작할까요?" 의 대답 (F3 · 12/10 사용자 결정)
START_ASK = "조각 전달을 시작할까요?"  # "내가 할게" 도 그대로 받는다
START_YES = YES | {"시작", "시작해", "시작해줘", "전달해", "전달해줘", "줘"}
START_CANCEL = {"취소", "취소해줘", "하지마", "됐어"}  # 조립을 시작하지 않는다
START_PERSON = ("아니", "아뇨", "싫어", "내가", "제가", "직접")  # 이 말로 시작하면 사람이 첫 조각
# 정지로 멈춘 조립: 정지를 풀면 묻는다. "응" 이면 이어 간다 (12/15 사용자 결정)
RESUME_ASK = "조립을 이어서 할까요?"


def start_reply(text: str) -> str | None:
    """ "조각 전달을 시작할까요?" 의 대답: "robot" (로봇이 첫 조각부터) · "person" (사람이 첫 조각,
    "아니" · "내가 할게" · "내가 가져올래") · "cancel" (시작 안 함). 그 밖은 None (새 명령)."""
    if "?" in text or "？" in text:
        return None
    t = "".join(ch for ch in text if ch.isalnum())
    if t in START_CANCEL or "취소" in t:
        return "cancel"
    if t in START_YES:
        return "robot"
    if t.startswith(START_PERSON):
        return "person"
    return None


# 실패 코드만 남았을 때 사람에게 들려줄 말 (I8 — "끝내지 못했어요. GRASP_FAILED" 를 읽지 않게)
_CODE_WORDS = {
    "ESTOP": "정지돼서 멈췄어요",
    "STATE_INVALID": "안전하게 진행할 수 없어요",
    "OBJECT_NOT_FOUND": "조각을 찾지 못했어요",
    "AMBIGUOUS": "어느 조각인지 하나로 정하지 못했어요",
    "SLOT_OCCUPIED": "놓을 칸이 차 있어요",
    "OUT_OF_REACH": "팔이 닿지 않거나 확인한 범위 밖이에요",
    "ARM_CONFLICT": "다른 팔과 길이 겹쳐요",
    "GRASP_FAILED": "조각을 쥐지 못했어요",
    "PLACE_MISMATCH": "놓은 자리가 맞지 않아요",
    "TIMEOUT": "시간 안에 끝나지 않았어요",
    "BUDGET_EXCEEDED": "한 번에 할 수 있는 동작 수를 넘었어요",
}


def code_words(why) -> str:
    """이유가 실패 코드 하나뿐이면 사람 말로 바꾼다 (코드 이름은 읽지 않음). 아니면 그대로."""
    text = str(why or "").strip()
    return _CODE_WORDS.get(text) or text


@dataclass(frozen=True)
class Utterance:
    """말 한 마디. 설정 탭 글자 칸도 같은 모양(source="text")으로 들어온다.

    - started_at: 마이크로 들은 말이 시작된 시각 (두뇌 clock 과 같은 시계). 모르면 None.
    - seen_q: 글자 칸으로 보낼 때 화면에 떠 있던 질문 번호 (snapshot()["question"]["qid"]).
    """

    text: str
    source: str = "voice"  # voice | text
    asr_ms: int | None = None
    started_at: float | None = None
    seen_q: int | None = None


# 손 때문에 팔 하나가 멈춘 한 번짜리 명령을 손이 비킨 뒤 이어 가기 (12/08 사용자 결정: 묻지 않고).
RESUME_WINDOW_S = 60.0  # 멈춘 뒤 이만큼 안에 풀려야 이어 간다
# 말로 시킨 집기를 놓쳤을 때 (시나리오 A8): 한 번만 다시 집는다. 팔이 멈춘 뒤 새로 찍힌 작업대
# 화면을 이만큼 기다린다 (못 받으면 그만두고 알린다)
REGRASP_WAIT_S = 10.0
# 자동 정리로 조각을 옮기는 중에 시킨 일 — 놓을 때까지 기다린다
TIDY_STEP = "자동 정리로 조각을 옮기는 중 — 놓은 뒤 시작"
TIDY_WORDS = "옮기던 조각만 칸에 놓고 바로 시작할게요."
TIDY_LATE = "옮기던 조각을 놓는 데 오래 걸려 시작하지 않았어요. 다시 말해 주세요."
TIDY_BAD = "옮기던 조각을 칸에 놓지 못해서 시작하지 않았어요. 다시 말해 주세요."
RESUME_MAX = 3  # 한 명령을 이어 가는 최대 횟수 (손이 계속 들어오면 그만)
# 대기 자세 · 접기: "응" 때 작업대 결과가 낡았으면 새 결과를 이만큼 기다린다 (12/08: 위 카메라
# 계산이 한 장에 7 ~ 8초라 결과가 10초 기준을 자주 넘음). 기다리는 동안 팔은 안 움직인다.
POSE_WORLD_WAIT_S = 15.0


@dataclass
class Parts:
    """두뇌가 쓰는 바깥 부품. 테스트에서는 가짜로 바꿔 끼운다 (default_parts 가 실제 부품)."""

    plan: Callable[[str, dict], dict]  # (말, 문맥) → {"plan": dict | None, "raw": str, "ms": int}
    gate: Callable[..., dict]  # app.ui.logic.gate_plan 과 같은 모양
    run_steps: Callable[..., list]  # app.skills.registry.run_steps 와 같은 모양
    context: Callable[[], dict]  # {"world_name", "objects", "skills", "slots", "reachable"}
    world_state: Callable[[], dict | None]  # 지금 World State (믿을 수 있는 결과가 없으면 None)
    layout: object | None = None  # propose(ws) · execute(step, ws) — app.skills.optimize_layout
    system_command: Callable[[str], str | None] = lambda text: None  # "다 했어" → step_done
    # 질문 · 인사 → {"text", "ms", "route"} 이면 말로만 대답, None 이면 계획기로 (작업 3.5)
    answer: Callable[[str, dict], dict | None] = lambda text, c: None
    # 계획기가 준비 안 된 까닭 (없으면 None) — 준비 점검(R1)이 화면 · 켤 때 말로 알린다
    planner_problem: Callable[[], str | None] = lambda: None
    # 팔이 움직인 뒤 새로 찍힌 World State 를 기다려 받는다 (runtime: WorldLoop.observe, R6-F1).
    # None 이면 world_state 를 기다려 본다 (시험)
    observe: Callable[[], dict | None] | None = None


def layout_offer_plan(proposal: dict) -> dict:
    """정리 제안 → 계획 모양 (pick_place 단계들, 말할 문장). v1 과 같다."""
    steps = [
        {"skill": s["skill"], "args": {"object_id": s["object_id"], "slot_id": s["slot_id"]}}
        for s in proposal["steps"]
    ]
    return {"decision": "act", "steps": steps, "question": None, "reply": proposal["message"]}


def is_layout_plan(plan: dict | None) -> bool:
    """정리 하나만 있는 계획인가 ('정리해 줘')."""
    return [s.get("skill") for s in (plan or {}).get("steps") or []] == ["optimize_layout"]


def _table_print(ws: dict) -> tuple:
    """작업대 모양 (물건 → 칸, 칸 → 든 것). 같으면 같은 상태로 본다."""
    objs = tuple(sorted((o["id"], o.get("slot_id")) for o in ws.get("objects") or []))
    slots = tuple(sorted((k, v.get("occupied_by")) for k, v in (ws.get("slots") or {}).items()))
    return objs, slots


def _piece(object_id: str) -> str:
    """물건 ID → 조각 종류 ('soma_t_0' → 'soma_t'). 조립 · 순서 계산(soma)이 쓰는 이름."""
    return re.sub(r"_\d+$", "", object_id)


def _hand_over_slot(ws: dict, slot: dict, near_mm: float = HANDOVER_HAND_NEAR_MM) -> bool:
    """칸 가까이 (가운데에서 near_mm 안) 손이 보이나. 손 · 칸 위치를 모르면 가까운 것으로 본다."""
    for h in ws.get("hands") or []:
        pose, center = h.get("pose_mm"), slot.get("center_mm")
        if not pose or not center or math.dist(pose[:2], center[:2]) < near_mm:
            return True
    return False


def _seg_dist(x: float, y: float, a, b) -> float:
    """점 (x, y) 에서 선분 a–b 까지 거리 (mm)."""
    ax, ay, bx, by = float(a[0]), float(a[1]), float(b[0]), float(b[1])
    dx, dy = bx - ax, by - ay
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / n))
    return math.hypot(x - ax - t * dx, y - ay - t * dy)


HALT_WORDS = "다른 팔이 멈춰서 같이 멈췄어요"
FOLD_SAY = "팔을 접을게요."  # 켤 때 · 일이 끝나고 바로 접을 때 (12/11 결정)
FOLD_AGAIN_SAY = "손이 비켜서 팔을 이어서 접을게요."


def _halted(r) -> bool:
    """같이 가던 다른 팔이 멈춰서 따라 멈춘 (또는 출발하지 않은) 팔의 결과인가 (_start_pose)."""
    return bool((getattr(r, "observations", None) or {}).get("halted"))


def _stop_kind(r) -> str:
    """대기 · 접기 한 팔이 선 까닭: "halt" (다른 팔이 멈춰서) · "cancel" (손 정지 등 부르는 쪽
    취소, 출발 전 취소 포함) · "own" (모터 위험 · 통신 · 길 검사 — 저절로 다시 하지 않는다)."""
    obs = getattr(r, "observations", None) or {}
    if r.failure_code != "ESTOP" or obs.get("stop_failed"):
        return "own"
    if obs.get("halted") or obs.get("run_message") == HALT_WORDS:
        return "halt"
    if obs.get("stop_cause") == "cancel" or "run_status" not in obs:
        return "cancel"
    return "own"


def _own_trouble(m: dict, arm_ids) -> bool:
    """arm_ids 중 손이 아니라 제 문제로 선 팔이 있나 (대기 · 접기 작업 m 의 결과로 봄)."""
    return any(
        (r.observations or {}).get("arm") in arm_ids and _stop_kind(r) == "own"
        for r in m.get("out") or []
        if r.status != "SUCCESS"
    )


def _robot_side(views: list[dict]) -> list[dict]:
    """멈춤을 생각해야 하는 손: 사람 구역 · 건넴 띠가 아닌 손 (모르는 구역 값도 여기, D-20)."""
    return [v for v in views if v.get("zone") not in hz.SAFE_ZONES]


def _danger_marks(views: list[dict]) -> set[tuple[str, str | None]]:
    """손 때문에 움직이면 안 되는 팔과 그 까닭 {("robot" | "handover", 팔 id)} (팔 None = 모름).

    - "robot": 로봇 구역 손(모르는 구역 값 포함) → 그 손에서 가까운 팔 (D-20). 사람 쪽에서
      돌아오는 팔 여럿에 가까우면 ("arms", _with_far) 그 팔 모두.
    - "handover": 전달 칸 가까이 손 → 그 칸에 놓는 팔, 구역 상관없이 (D-01: 놓으려는데 전달 칸에
      손이 있으면 놓지 않는다. 전달 칸 H1 · H2 는 사람 구역 안이라 구역만 보면 놓친다).
    까닭을 같이 적는 것은 Skill 이 둘을 다르게 피하기 때문 (로봇 구역 손 → 팔을 빼고 고름,
    전달 칸 손 → 그 칸을 빼고 고름).
    """
    out = {("robot", a) for v in _robot_side(views) for a in v.get("arms") or (v.get("arm"),)}
    out |= {("handover", v["handover_arm"]) for v in views if v.get("handover_arm") is not None}
    return out


def _danger_arms(views: list[dict]) -> set[str | None]:
    """손 때문에 움직이면 안 되는 팔 (None = 어느 팔인지 모름)."""
    return {arm for _, arm in _danger_marks(views)}


def _odd_zone(views: list[dict]) -> bool:
    """구역 값이 셋(사람 · 건넴 띠 · 로봇) 중 하나가 아닌 손이 있나 (구역 모름 → 대비책)."""
    return any(v.get("zone") not in (hz.HUMAN, hz.BAND, hz.ROBOT) for v in views)


def _robot_only(views: list[dict] | None, arms) -> bool:
    """세울 팔이 모두 로봇 구역 손 때문이고 전달 칸 손 표시는 없나 (이어 가기 조건, F3)."""
    if views is None or arms is None or _odd_zone(views):
        return False
    marks = _danger_marks(views)
    robot = {a for k, a in marks if k == "robot"}
    over = {a for k, a in marks if k == "handover"}
    return set(arms) <= robot and not set(arms) & over


def _side_hand(hands: list, views: list[dict] | None) -> bool:
    """로봇 쪽에 손이 있나: 로봇 구역 · 건넴 띠 · 전달 칸 · 구역을 모르는 손 (자동 정리가 본다)."""
    return bool(hands) and (
        views is None
        or any(v.get("zone") != hz.HUMAN or v.get("handover_arm") is not None for v in views)
    )


def _robot_arms(views: list[dict] | None) -> set[str | None]:
    """로봇 구역 손 때문에 움직이면 안 되는 팔 (손 위치 · 구역을 모르면 {None}).

    건넴 띠 건네기(조립)는 전달 칸 H1 · H2 에 놓지 않으므로 전달 칸 표시("handover")는 안 본다.
    """
    if views is None or _odd_zone(views):
        return {None}
    return {arm for kind, arm in _danger_marks(views) if kind != "handover"}


def _arm_name(arm_id: str) -> str:
    return "팔 " + arm_id.rsplit("_", 1)[-1] if arm_id.startswith("follower_") else arm_id


def _left_note(left) -> str:
    """시켰지만 지금 못 써서 그대로 두는 팔 안내. 없으면 ""."""
    names = ", ".join(_arm_name(a) for a in left)
    return f"{names}는 지금 쓸 수 없어 그대로 둬요. " if left else ""


# ---------- 말로 대기 자세 (12/11) ----------
# 설정 탭 [대기 자세로] 버튼과 같은 길이다: confirm_commands 가 false 면 바로 (D-18), 아니면 묻는다.
# LLM 을 거치지 않는다 — 정해 둔 말만 알아듣는다.
# 대기 자세 = 집기 직전 자세 · 접힌 자세 = 맨 처음 시작할 때 자세 (12/11 팀 뜻).
# 그래서 "처음 자리 · 원위치 · 제자리 · 돌아가" 는 접힌 자세(_HOME_SAY) 로 간다
_STANDBY_SAY = re.compile(
    r"대[기개게]\s*(?:자\s*[세새셰]|상태|위치)|대기\s*(?:해|하자|할래|해\s*줘|시켜)|"
    r"준비\s*자\s*[세새셰]|집기\s*전\s*(?:자\s*[세새셰]|자리|위치)|"
    r"팔\S{0,3}\s*(?:쭉\s*)?펴|일어나"
)
_HOME_SAY = re.compile(
    r"(?:처음|원래|시작|기본|맨\s*처음)\s*(?:자\s*[세새셰]|자리|위치)|원\s*위치|"
    r"홈\s*(?:자세|위치|포지션)|제\s*자리|"
    r"^\s*돌아\s*가(?:\s*줘|\s*주세요|자|라)?[.!]?\s*$"
)
# 묻는 말 · 하지 말라는 말 · 조각을 놓으라는 말은 대기 자세가 아니다
_STANDBY_NOT = re.compile(
    r"뭐|뭔|무슨|어떻게|왜|설명|어디|지\s*마|지\s*말|말고|않|안\s*(?:가|해)|못\s*가|"
    r"놔|놓|둬|두어|넣|집어|가져"
)
_ARM_SAID = (
    ("follower_1", re.compile(r"왼|(?<!\d)1\s*번|팔(?:로워)?\s*1(?!\d)|일\s*번|첫\s*번째")),
    (
        "follower_2",
        re.compile(r"오른|(?<!\d)2\s*번|팔(?:로워)?\s*2(?!\d)|이\s*번\s*(?:로봇\s*)?팔|두\s*번째"),
    ),
)
# 없는 팔 · 팔로워가 아닌 팔 · 앞말을 알아야 아는 팔 — 다른 팔 이름이 같이 있어도 되묻는다
_ARM_WRONG = re.compile(r"[삼사오육칠팔구]\s*번|[세네]\s*번째|리더|반대|다른")
_ARM_ONE = re.compile(
    r"\d|이\s*번|팔로워\s*\S|한\s*(?:쪽|로봇|팔)|하나"
)  # 하나를 고른 것 같은데 모름
_ARM_BOTH = re.compile(r"둘\s*다|두\s*팔|양\s*팔|양\s*쪽|모두|전부|랑|하고|와|과")
ARM_UNSURE = "unsure"
# 묻지 않고 움직이는 말이라, 말 전체가 아래 낱말로만 된 시키는 말일 때만 받는다 (Codex 12/13).
# 모르는 낱말이 하나라도 있으면 ("대기 자세인지 확인해 줘" · "블록을 원위치로") 팔 명령이 아니다.
# 띄어쓰기 · 문장부호를 뺀 글로 본다
_POSE_PLEASE = r"(?:줄래요?|주실래요?|주시겠어요|줄수있어요?|줄수있을까요?)"
_POSE_WORD = re.compile(
    # 팔
    r"(?:(?:왼|오른|양|한|반대|다른)(?:쪽)?|둘다|두|\d+번(?:째)?|[일이삼사오육칠팔구]번|"
    r"(?:첫|두|세|네)번째|리더)(?:로봇)?(?:팔)?(?:들)?(?:을|를|은|는|도|만|이랑|랑|하고|와|과)?|"
    r"(?:로봇)?팔(?:로워)?(?:\d+번?)?(?:하나)?(?:들)?(?:을|를|은|는|도|만|이랑|랑|하고|와|과)?|"
    # 자세
    r"(?:대[기개게]|준비|집기전|접[힌는]|맨?처음|원래|시작|기본|홈)(?:자[세새셰]|상태|자리|위치|포지션)|"
    r"대기|원위치|제자리|(?:으?로|에)|"
    # 시키는 동사
    r"(?:돌아가|가있어|가|해|시켜|펴|일어나|일어서|접어|옮겨|보내|움직여)"
    rf"(?:요|라|줘요?|주세요|주라|둬요?|놔요?|{_POSE_PLEASE})?|"
    r"(?:돌아가|가|하|접|펴|옮기|일어나)자|할래|(?:돌아가|가|하|접으|펴|일어나)세요|"
    # 부사
    r"이제|지금|그럼|그러면|좀|다시|천천히|빨리|얼른|어서|일단|먼저|바로|쭉|다|모두|전부|같이|그냥"
)
_POSE_ASK = re.compile(rf"(?:{_POSE_PLEASE}|할래)$")
_POSE_WORD_MAX = (
    14  # 낱말 하나의 가장 긴 글자 수 ("일어나줄수있을까요" 9 · "왼쪽로봇팔들이랑" 8 에 여유)
)
_POSE_MAX = 40  # 이보다 긴 말 (글자 수, 띄어쓰기 빼고) 은 자세 명령으로 보지 않는다


# 시키는 말의 표시: 동사가 있거나 "… 자세로". 둘 다 없으면 팔 · 자세 이름만 있는 짧은 말("왼팔 대기
# 자세")만 시키는 말이다. "왼팔은 지금 준비 자세" 는 상태를 말한 것일 수 있다 (Codex 12/13)
_POSE_DO = re.compile(
    r"가|해|시켜|펴|일어[나서]|접[어자으]|옮[겨기]|보내|움직|하자|하세요|할래|"
    r"(?:자[세새셰]|상태|자리|위치|포지션|대기)으?로"
)
_POSE_BARE = re.compile(
    r"(?:(?:왼|오른|양)(?:쪽)?(?:로봇)?팔?|둘다|두팔다?|[\d일이삼사오육칠팔구]+번(?:로봇)?팔?|"
    r"팔(?:로워)?\d*번?|모두|전부|다)*"
    r"(?:대[기개게]|준비|집기전|접[힌는]|맨?처음|원래|시작|기본|홈)(?:자[세새셰]|상태|자리|위치|포지션)|"
    r"(?:(?:왼|오른|양)(?:쪽)?(?:로봇)?팔?|둘다|두팔다?)*(?:원위치|제자리)"
)


def _pose_flat(t: str) -> str:
    return re.sub(r"[\s,.!?~]+", "", t)


def _all_pose_words(flat: str) -> bool:
    """글 전체가 _POSE_WORD 낱말로 나뉘는가. 닿은 자리만 이어 가므로 긴 말에도 느려지지 않는다."""
    reach = {0}
    for i in range(len(flat)):
        if i in reach:
            for j in range(i + 1, min(len(flat), i + _POSE_WORD_MAX) + 1):
                if _POSE_WORD.fullmatch(flat, i, j):
                    reach.add(j)
    return bool(flat) and len(flat) in reach


def _is_asking(t: str) -> bool:
    """부탁("… 줄래?")이 아닌 물음이 들어 있는가. 물음 뒤에 말이 더 있어도 묻는 말이다."""
    return any(not _POSE_ASK.search(_pose_flat(q)) for q in t.split("?")[:-1])


def _pose_command(t: str) -> bool:
    """말 전체가 자세를 시키는 말인가. 묻는 말 · 안 하겠다는 말 · 다른 일이 섞인 말은 아니다."""
    flat = _pose_flat(t)
    if len(flat) > _POSE_MAX or _is_asking(t) or not _all_pose_words(flat):
        return False
    return bool(_POSE_DO.search(flat) or _POSE_BARE.fullmatch(flat))


def _strip_call(text: str, wake_words=()) -> str:
    """맨 앞의 부르는 말 (기본 호출어 · 설정한 호출어) 을 뗀다. 호출어 속 숫자를 팔로 읽지 않게."""
    t = (text or "").strip()
    for w in sorted(("".join(w.split()) for w in wake_words), key=len, reverse=True):
        m = w and re.match(r"\s*".join(map(re.escape, w)) + r"[\s,.!?]*", t, re.IGNORECASE)
        if m:
            return t[m.end() :].strip()
    return strip_wake(t).strip()


def _piece_target(p: dict) -> bool:
    """조각 · 칸을 가리키는 말인가 (이름 · "그거" · "블록" · "나사" 처럼 여럿일 수 있는 이름)."""
    return any(p.get(k) for k in ("objects", "slots", "groups", "demo", "generic"))


def _said_arm(t: str) -> str:
    """말한 팔: 팔 id · "both" (말 안 함 · 둘 다) · ARM_UNSURE (없는 팔 · 어느 팔인지 모름)."""
    if _ARM_WRONG.search(t) or any(n not in ("1", "2") for n in re.findall(r"\d+", t)):
        return ARM_UNSURE
    arms = [a for a, pat in _ARM_SAID if pat.search(t)]
    if len(arms) == 1:
        return arms[0]
    if arms or _ARM_ONE.search(t):  # 둘을 이어 말한 것("1번이랑 2번")이 아니면 되묻는다
        return "both" if _ARM_BOTH.search(t) else ARM_UNSURE
    return "both"


def standby_request(text: str, world: dict | None = None, wake_words=()) -> str | None:
    """'대기 자세로 가' 류의 시키는 말이면 팔 (_said_arm), 아니면 None.

    조각 · 칸 이름이 있으면 ("빨간 거 원래 자리로 가져가") 조각 옮기기라 None.
    """
    t = _strip_call(text, wake_words)
    if not t or not _STANDBY_SAY.search(t) or _STANDBY_NOT.search(t) or not _pose_command(t):
        return None
    if world:
        from app.core import planner

        if _piece_target(planner.parse_utterance(t, world)):
            return None
    return _said_arm(t)


# 접힌 자세 (신재석 12/09 실측 값 · standby.go_fold). 정한 문구(standby.FOLD_WORDS) 에 더해
# "팔 좀 접어 줄래" · "두 팔 다 접자" · "접힌 자세로 가" 처럼 팔 + 접 / 접힌 자세 를 알아듣는다
_FOLD_SAY = re.compile(
    r"팔\S{0,3}(?:\s+(?:좀|다|모두|전부|둘\s*다))?\s*(?:다\s*)?접[어자을]|"
    r"접[힌는]\s*자\s*[세새셰]|접어\s*(?:둬|놔|줘|주세요)"
)
_FOLD_NOT = re.compile(
    r"뭐|뭔|무슨|어떻게|왜|설명|어디|지\s*마|지\s*말|말고|않|안\s*접|못\s*접|조각|칸|종이|상자|박스"
)


# 팔이라고도 자세라고도 하지 않은 "제자리" 류의 말에 이런 말이 붙으면 조각 정리로 본다
_HOME_TIDY = re.compile(r"다(?!시|른)|모두|전부|같이|정리|치[우워]|옮|보내|움직|시켜|해")


def fold_request(text: str, world: dict | None = None, wake_words=()) -> str | None:
    """'팔 접어 줘' 류의 시키는 말이면 팔 (_said_arm), 아니면 None.

    wake_words: 설정의 부르는 말 — 정한 문구("다 끝났어") 앞에 붙어 있어도 알아듣게.
    """
    from app.skills import standby as sb

    t = _strip_call(text, wake_words)
    if not t or _is_asking(t):  # "다 끝났어?" 는 묻는 말
        return None
    if not sb.is_fold_request(t):
        fold_say = _FOLD_SAY.search(t) and not _FOLD_NOT.search(t)
        home_say = _HOME_SAY.search(t) and not _STANDBY_NOT.search(t)
        if not (fold_say or home_say) or not _pose_command(t):
            return None
        # "다 제자리로 해 줘" · "원래 자리로 보내 줘" → 계획기 (조각 목록을 못 읽었어도 거른다)
        if not fold_say and not re.search(r"팔|자\s*[세새셰]", t) and _HOME_TIDY.search(t):
            return None
        if world:
            from app.core import planner

            if _piece_target(planner.parse_utterance(t, world)):
                return None
    return _said_arm(t)


# 말로 [종료] (12/14): "종료해 줘" · "그만하자" · "끝내자" · "마무리하자" · "오늘은 여기까지"
# 처럼 일을 끝내자는 말이면 [종료] 버튼과 같이 하던 일을 세우고,
# 쥔 조각을 놓은 뒤 팔을 접는다 (finish.py).
# "그만" · "그만해" 한 마디는 지금처럼 정지다 — 놀라서 한 말에 팔이 접으러 움직이지 않게.
# 말 전체가 아래 낱말로만 된 말일 때만 받는다 (띄어쓰기 · 문장부호 뺀 글).
_END_LEAD = (
    r"(?:이제|그럼|그러면|자|좋아|됐어|오케이|수고했어요?|수고하셨어요|오늘(?:은|도)?|"
    r"일단|그냥|우리|다|작업|조립|일)*"
)
_END_CORE = (
    r"(?:종료|셧다운)(?:해|하자|할게요?|합시다|해줘요?|해주세요|해요|하세요|할래|시켜(?:줘)?)?|"
    r"끝(?:내|내자|내요|내줘요?|내주세요|냅시다|낼게요?|낼래|이야|이에요|이다|났어요?|났다|났습니다)?|"
    r"그만(?:하자|할게요?|합시다|하세요|할래|쉬어|쉬자|하고쉬어)|"
    r"마무리(?:하자|해|해줘요?|할게요?|합시다|하세요)?|"
    r"(?:이만|여기까지)(?:하자|할게요?|합시다|해요?|야|요)?|"
    r"(?:쉬어|쉬자|쉬세요|들어가|들어가자|들어가세요|퇴근(?:하자|해|할게요?|합시다)?)(?:요)?"
)
_END_SAY = re.compile(rf"{_END_LEAD}(?:{_END_CORE})")
_END_NOT = re.compile(r"지마|지말|말고|않|안끝|안해|아직|못")


def end_request(text: str, world: dict | None = None, wake_words=()) -> bool:
    """일을 끝내자는 말("종료해 줘" · "그만하자" · "끝내자")이면 True.

    묻는 말 · 안 하겠다는 말 · 조각 · 칸 이름이 섞인 말은 아니다.
    """
    from app.skills import standby as sb

    t = _strip_call(text, wake_words)
    if not t or "?" in t or _is_asking(t):  # "끝났어?" 는 묻는 말
        return False
    if sb.is_fold_request(t):  # "다 끝났어" · "팔 접어 줘" 는 원래 접기 길 (confirm_commands 따름)
        return False
    flat = _pose_flat(t)
    if _END_NOT.search(flat) or not _END_SAY.fullmatch(flat):
        return False
    if world:
        from app.core import planner

        if _piece_target(planner.parse_utterance(t, world)):
            return False
    return True


# "빨간 거 S4에 갖다 놓고 접어" · "파란 거 주고 종료해" (12/14): 앞 일을 먼저 하고,
# 잘 끝나면 접는다. 앞 일은 원래 길(계획기 · Gate)을 그대로 지나고, 접기는 끝난 뒤 접기(rest)로.
_THEN_WORD = r"(?:그리고|그\s*다음에?|다음에|하고\s*나서|그러고\s*나서|끝나면)"
_THEN = re.compile(rf"(?<=고)\s+|\s+(?={_THEN_WORD}\s)")
_THEN_TAIL = re.compile(rf"\s*{_THEN_WORD}$")
_THEN_NOT = re.compile(r"말고|지\s*마|지\s*말|않")  # "놓지 말고 접어" 는 떼지 않는다 (되묻기)
_THEN_LEAD = re.compile(rf"^(?:{_THEN_WORD}|나서)\s*,?\s*")


def then_fold(text: str, world: dict | None = None, wake_words=()) -> str | None:
    """'○○ 하고 접어 · 종료해' 꼴이면 앞의 일 (말), 아니면 None. 앞 일에 조각 · 칸이 있어야 한다."""
    t = _strip_call(text, wake_words)
    for m in reversed(list(_THEN.finditer(t))):
        head, tail = t[: m.start()].strip(" ,"), _THEN_LEAD.sub("", t[m.end() :].strip())
        head = _THEN_TAIL.sub("", head).strip(" ,")  # "빨간 거 줘 그리고" → "빨간 거 줘"
        if not head or not tail or _THEN_NOT.search(head):
            continue
        if fold_request(tail, world) is None and not end_request(tail, world):
            continue
        if world:
            from app.core import planner

            if not _piece_target(planner.parse_utterance(head, world)):
                return None
        return head
    return None


def _human_todo(r) -> str:
    """팔이 움직이기 전에 막힌 이유 중 사람이 할 일이 있는 것을 말로. 없으면 ''."""
    if r.failure_code != "OUT_OF_REACH":
        return ""
    obs = r.observations or {}
    if obs.get("ask"):  # 어디에 있든 접기도 길이 없다 (standby.far_plan)
        return str(obs["ask"])
    outside = obs.get("start_outside")
    if outside:
        names = " · ".join(_arm_name(a) for a in outside)
        tip = next(iter(outside.values())).get("tip_mm") or []
        where = f" (지금 손끝 {tip[0]:.0f}, {tip[1]:.0f})" if len(tip) >= 2 else ""
        return (
            f"{names}이 매트 확인 범위 밖에 있어요{where}. "
            "원격조작이나 손으로 팔을 매트 위로 옮긴 뒤 다시 말해 주세요. 팔은 움직이지 않았어요."
        )
    no_area = obs.get("no_area_arms")
    if no_area:
        names = " · ".join(_arm_name(a) for a in no_area)
        return f"{names}는 아직 확인 범위가 없어 움직이지 않아요."
    return ""


def _step_sig(steps) -> list:
    """계획 단계의 (동작, 칸) 목록 — 확인한 동작과 다시 검사한 동작이 같은지 비교한다."""
    out = []
    for s in steps or []:
        args = s.get("args") or {}
        out.append((s.get("skill"), args.get("slot_id") or s.get("slot_id")))
    return out


RESUME_SAME_MM = 15.0  # 이어 갈 때 집을 조각이 처음 확인한 자리에서 이만큼 안에 있어야 한다
# 집게를 닫기 전 동작 단계 이름 (motion.plan_pick_place · band_handover). 여기서 멈췄으면 조각을
# 쥐지 않았다. 그 뒤 단계에서 멈췄으면 조각을 쥐었을 수 있어 처음부터 다시 하면 첫 단계
# "A 위 (집게 열기)" 에서 조각을 떨어뜨린다 → 이어 가지 않는다 (R-resume F12).
# 접힌 자세에서 바로 출발할 때 그 자리에서 들기 · 높이 지나기도 집게를 닫기 전이다 (결정 4, 12/12)
_BEFORE_GRIP = frozenset(
    {
        "그 자리에서 높이 들기",
        "높은 곳으로 A 위까지",
        "A 위 (집게 열기)",
        "A 로 내려감",
        "A 위",
    }
)


def _fold_tip_only(folds) -> str:
    """접힌 자세가 관절 5개가 아닌 (손끝 값) 팔이 있으면 그 이유 글, 없으면 "".

    손끝 값이면 관절 1~4 를 새로 계산하고 손목은 그대로라, 가르친 접힌 모양과 달라져 정면 카메라
    거치대에 부딪힌다 (12/09 실물). 그래서 앱은 관절 5개로 정한 접힌 자세로만 접는다.
    """
    bad = [a for a, v in folds if v is not None and len(v) != 5]
    if not bad:
        return ""
    names = ", ".join(_arm_name(a) for a in bad)
    return (
        f"{names}의 접힌 자세가 손끝 값이라 가르친 모양으로 접을 수 없어요 (카메라 거치대에 "
        "부딪힐 수 있어요). 팔을 손으로 접어 두고 설정 탭 [지금 자세 기록] 의 접힌 자세 관절값 "
        "5개를 config/hanbang_v2.yaml 의 fold 에 넣어 주세요."
    )


def _maybe_holding(r) -> bool:
    """멈춘 단계 결과(r)로 보아 팔이 조각을 쥐고 있을 수 있나. 모르면 True (안전한 쪽)."""
    if r is None:
        return True
    obs = getattr(r, "observations", None) or {}
    at = obs.get("run_at")  # 움직이다 멈춘 동작 이름 (움직이기 전에 멈췄으면 없음)
    return at is not None and at not in _BEFORE_GRIP


def _sources(steps, ws) -> list | None:
    """단계마다 집을 조각의 (칸, 손끝 x · y) — 이어 갈 때 같은 조각인지 본다 (R-resume F4).

    물건 ID 는 화면마다 다시 붙으므로 ID 가 아니라 그 조각이 있던 칸 · 자리로 비교한다.
    World State 가 dict 가 아니면 None (비교할 수 없음 → 이어 가지 않음).
    """
    if not isinstance(ws, dict):
        return None
    where = {}
    for o in ws.get("objects") or []:
        if isinstance(o, dict) and o.get("id") is not None:
            xy = o.get("pose_mm") or o.get("center_mm")
            where[o["id"]] = (o.get("slot_id"), tuple(xy[:2]) if xy else None)
    out = []
    for st in steps or []:
        a = st.get("args") or {}
        oid = a.get("object_id") or st.get("object_id")
        out.append(where.get(oid, (None, None)) if oid else None)
    return out


def _same_sources(old, new) -> bool:
    """처음 확인한 조각 자리(old)와 지금 집을 조각 자리(new)가 같은가."""
    if old is None or new is None or len(old) != len(new):
        return False
    for a, b in zip(old, new, strict=True):
        if a is None and b is None:
            continue
        if a is None or b is None or a[0] != b[0]:
            return False
        if a[1] is not None and b[1] is not None and math.dist(a[1], b[1]) > RESUME_SAME_MM:
            return False
        if (a[1] is None) != (b[1] is None) or (a[0] is None and a[1] is None):
            return False  # 자리를 모르면 같은 조각이라 할 수 없다
    return True


_SKILL_SAY = {  # 확인 질문에 쓰는 말 (코드 이름을 사람에게 읽어 주지 않는다)
    "pick_place": "옮길게요",
    "hand_over": "건네 드릴게요",
    "optimize_layout": "작업대를 정리할게요",
    "detect_objects": "작업대를 살펴볼게요",
    "verify_result": "결과를 확인할게요",
    "unfold_corner": "모서리를 펼게요",
    "fold_half": "반으로 접을게요",
}


def _gate_color_words(gate, text: str, plan, world: dict, kw: dict) -> dict:
    """가드레일 규칙은 그대로 두고, 색만 말한 조각("파랑 줘")을 "말에 없는 물건" 으로 되묻지 않게.

    위험 · 금지 검사는 늘 원래 말로 한다. 원래 말이 '말에 없는 물건' 하나로만 걸렸을 때
    (물건 검사를 끈 원래 말 검사는 통과), 색을 조각 이름으로 읽은 말로 물건 검사만 다시 한다.
    """
    from app.core import planner

    g = gate(text, plan, **kw)
    said = planner.color_words_to_piece(text, world)
    if said == text or g.get("v") != "ASK" or g.get("code") != "AMBIGUOUS":
        return g
    plain = gate(text, plan, **{**kw, "check_mentions": False})
    if plain.get("v") != "OK":  # 다른 이유(조각이 안 보임 · 위험)면 그 이유를 말한다
        return plain
    return gate(said, plan, **kw)


# 계획기가 대상 · 칸 하나만 되묻는 질문 — 다음 짧은 대답을 앞 말에 이어 붙인다
_TARGET_ASK = re.compile(r"(?:드릴까요|놓을까요)\?(?:\s*\([^)]*\))?$")
_SLOT_WORD = re.compile(r"[SH]\s*[1-7]|번\s*칸|칸", re.IGNORECASE)
_VERB = re.compile(r"줘|주세|줄래|해|놔|놓아|가져|옮겨|멈|정리|치워|하지|말고|싫|됐|그만")


_JOIN_MAX_S = 30.0  # 되묻기에 짧게 대답할 수 있는 시간 — 지나면 새 말로 본다 (Codex 12/10)
_OBJ_WORDS = re.compile(
    r"(?:[^\s,]+\s*)?(?:조각|블록)|그거|이거|저거|추천한\s*거|다음\s*거|아무거나"
)


def _join_target(q: dict, text: str) -> str | None:
    """되묻기 뒤의 짧은 대답("왼쪽 나사" · "S7" · "보라 조각")을 앞 말과 합친 새 말. 아니면 None.

    앞 말의 다른 조건("손바닥에")은 남긴다. 무엇을 채울지 모르는 질문(조각과 칸을 함께 묻거나
    출발 칸을 묻는 질문)은 합치지 않는다.
    """
    from app.core import planner

    frag = (text or "").strip().rstrip(".!?")
    base, prompt = str(q.get("text") or ""), str(q.get("prompt") or "")
    if not frag or not base or len(re.sub(r"\s", "", frag)) > 15 or _VERB.search(frag):
        return None
    if "써스데이" in frag or ("조각" in prompt and "칸" in prompt and "어떤" in prompt):
        return None  # 새로 부른 말 · 두 가지를 한꺼번에 묻는 질문
    if "어느 칸에 놓을까요" in prompt:
        return f"{base} {frag}" if _SLOT_WORD.search(frag) else None
    if "놓을까요" in prompt:  # "어떤 물건을 S7에 놓을까요?" → 물건만 채운다
        joined = f"{frag} {base}"
    elif "드릴까요" in prompt and "칸에 있는" not in prompt:
        rest = re.sub(r"\s+", " ", _OBJ_WORDS.sub(" ", base)).strip() or "줘"
        joined = f"{frag} {rest}"
    else:
        return None
    world = planner.load_world("soma")
    objs = planner.parse_utterance(planner.color_words_to_piece(joined, world), world)
    if objs.get("objects"):
        return joined
    # "어떤 걸 드릴까요?" 바로 뒤 짧은 대답은 조각 이름이 잘못 들려도("발간 거" · "초로 거")
    # 조각을 고르는 대답으로 본다. 대답 길(잡담)로 보내지 않고 계획기로 — 계획기가 못 정하면
    # 다시 묻고, 모델이 짐작하면 "○○ 드릴까요?" 로 한 번 더 묻는다 (바로 실행하지 않음)
    if "드릴까요" in prompt and "칸에 있는" not in prompt and _looks_like_piece_reply(text):
        return joined
    return None


_NOT_PIECE_REPLY = re.compile(
    r"뭐|뭘|무슨|어디|어느|몇|왜|누구|언제|어때|어떻|알아|몰라|모르|"
    r"고마|감사|안녕|잘했|수고|미안|좋아|대단|잠깐|기다|나중|취소|아무|둘\s*다|전부|모두|다\s*줘"
)


def _looks_like_piece_reply(text: str) -> bool:
    """조각을 고르는 짧은 대답으로 볼 수 있는가 (질문 · 인사 · 미루기 말은 아님)."""
    t = (text or "").strip()
    if HANDOVER_TARGET.fullmatch(t):  # "아니, 노란색으로" 는 원래 길이 "노란색 줘" 로 바꾼다
        return False
    return bool(t) and not t.endswith("?") and not _NOT_PIECE_REPLY.search(t)


def _piece_name(obj) -> str:
    """물건 번호(soma_v · soma_v_0)를 "빨간 V 조각" 처럼. 모르면 번호 그대로."""
    from app.core import planner

    try:
        world = planner.load_world("soma")
    except (OSError, ValueError):
        return str(obj)
    key = str(obj)
    o = world.get(key) or world.get(key.rsplit("_", 1)[0]) or world.get(f"soma_{key.lower()}")
    if not o:
        return str(obj)
    color = {"빨강": "빨간", "노랑": "노란", "파랑": "파란"}.get(o.get("color"), o.get("color"))
    return f"{color} {o.get('display_name')}" if color else str(o.get("display_name") or obj)


def _describe(steps) -> str:
    """검사한 단계에서 만든 설명 (계획기가 쓴 문장이 아니라 실제 동작)."""
    parts = []
    for s in steps or []:
        a = s.get("args") or {}
        obj, slot = a.get("object_id") or s.get("object_id"), a.get("slot_id") or s.get("slot_id")
        skill = s.get("skill")
        if skill == "pick_place" and obj and slot:
            parts.append(f"{_piece_name(obj)}을 {slot} 칸에 놓을게요")
        elif skill == "hand_over" and obj:
            parts.append(f"{_piece_name(obj)}을 건네 드릴게요")
        else:
            parts.append(_SKILL_SAY.get(skill, "그 동작을 할게요"))
    return ", ".join(parts)


def _guess_question(plan: dict) -> str:
    """모델 추측을 확인하는 질문: "파란 Z 조각 드릴까요?" · "빨간 V 조각을 S2 칸에 놓을까요?"."""
    s = (plan.get("steps") or [{}])[0]
    a = s.get("args") or {}
    obj, slot = a.get("object_id") or s.get("object_id"), a.get("slot_id") or s.get("slot_id")
    if s.get("skill") == "pick_place" and slot:
        return f"{_piece_name(obj)}을 {slot} 칸에 놓을까요?"
    return f"{_piece_name(obj)} 드릴까요?"


def _spoken(plan: dict) -> str:
    """확인 질문에 쓸 문장. 계획기의 reply 가 실제 단계(물건 · 칸)와 다르면 단계로 만든다."""
    reply = plan.get("reply") or "이렇게 할게요"
    steps = plan.get("steps") or []
    # 실제 단계로 만든 문장만 쓴다 — 계획기 문장엔 코드 이름 · 다른 설명이 섞인다 (Codex 12/10)
    return _describe(steps) or reply


def _skill_why(r, skill: str | None = None) -> str:
    todo = _human_todo(r)
    if todo:
        return todo
    if skill == "hand_over" and r.failure_code == "SLOT_OCCUPIED":  # 시나리오 A6
        return sg.MESSAGES["HANDOVER_FULL"]
    obs = r.observations or {}
    return " · ".join(str(x) for x in (r.failure_code, obs.get("reason"), obs.get("error")) if x)


def _missed(m: dict) -> bool:
    """실행이 집게가 빈 채 닫혀 끝났나 (GRASP_FAILED + MISSED + 빈 집게 확인, 정지 실패 없음).

    MISSED 는 집게를 못 읽었거나 덜 닫힌 때(걸림 · 쥐었을 수 있음)에도 나온다. 그때는 다시
    집거나 저절로 풀지 않는다 (Codex R-errand F2, pick_place 가 grip_empty 를 붙인다).
    """
    outs = m.get("out") or []
    if m.get("error") or m.get("lost") or not outs:
        return False
    r = outs[-1]
    obs = r.observations or {}
    return (
        r.failure_code == "GRASP_FAILED"
        and obs.get("run_status") == "MISSED"
        and obs.get("grip_empty") is True
        and not obs.get("stop_failed")
    )


def _grasp_unknown(m: dict) -> bool:
    """못 끝낸 단계인데 집게에 조각이 있을 수 있나: 놓쳤는데 빈 집게인지 모름 · 집게가 안 열림 ·
    집은 뒤 움직이다 멈춤. 끝까지 움직였으면 (DONE) 놓은 것이다."""
    outs = m.get("out") or []
    if not outs:
        return False
    obs = outs[-1].observations or {}
    st = obs.get("run_status")
    if st == "MISSED":
        return obs.get("grip_empty") is not True
    return st not in (None, "DONE") and _errand_may_hold(outs[-1])


def _errand_may_hold(r) -> bool:
    """맡긴 정리 단계가 멈췄는데 집게가 조각을 쥐었을 수 있나 (이어 가면 안 됨).

    집게를 닫기 전에 멈춘 것이 확실할 때만 False: 멈춘 동작이 닫기 전 동작이거나, 움직이기 전
    (run_at · run_status · error 모두 없음). 실행 오류로 어디서 멈췄는지 모르면 True
    (R-errand 2 F11).
    """
    if r is None:
        return True
    obs = getattr(r, "observations", None) or {}
    at = obs.get("run_at")
    if at is not None:
        return at not in _BEFORE_GRIP
    return "error" in obs or bool(obs.get("run_status"))  # 빈 오류 글도 오류 (R-errand 3 F11)


def _thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, name="brain-think", daemon=True).start()


class Brain:
    """6단계 진행 · 말 나누기 · 확인 대기 · 안전 감시.

    부르는 쪽:
    - 귀(음성) · 설정 탭 글자 칸 → hear(Utterance)
    - 눈(위 카메라 손 감지, eyes_period_s 마다) → eyes(손 목록)
    - 화면 서버: beat() (0.5초마다) · stop() · release() · confirm_app() · cancel_question() ·
      snapshot() (초당 10번)
    - 두뇌 시계 스레드: tick() (0.2초쯤마다)
      — 실행 결과 기록 · 손 감지 멈춤 · 확인 시간 · 먼저 말 걸기
    """

    def __init__(
        self,
        hub,
        parts: Parts,
        *,
        config: V2Config | None = None,
        eventlog: EventLog | None = None,
        app: ac.AppControl | None = None,
        recorder=None,
        speak: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.time,
        spawn: Callable[[Callable[[], None]], None] = _thread,
        speech_style=None,
    ):
        self.hub = hub
        # 소리로 낼 말만 짧게 다듬는 것 (app.core.speech_style.SpeechStyle, #280). None 이면 그대로.
        # 두뇌는 들고만 있고 입 스레드(voice_loop._speak_one)가 스피커 바로 전에 쓴다 — 질문 · 대답
        # 비교는 원래 문장으로 해야 해서 (PR #281 리뷰 1번)
        self.speech_style = speech_style
        self.parts = parts
        self.cfg = config or from_dict(None)
        self.log = eventlog or EventLog(clock=clock)
        self.clock = clock
        self.recorder = recorder  # app.core.recorder.Recorder 또는 None (녹화 · 사진, 작업 2.9)
        self.voice = None  # app.core.voice_loop.VoiceLoop 또는 None (귀 · 입 스레드, 작업 3.3)
        self.gesture = None  # app.core.gesture_loop.GestureLoop 또는 None (손짓 스레드, 작업 4.2)
        self.eyes_loop = None  # app.core.eyes_loop.EyesLoop 또는 None (위 카메라 손 감지, 작업 4.8)
        self.app = app or ac.AppControl(
            hub,
            eventlog=self.log,
            recorder=None if recorder is None else RecorderControl(recorder),
            clock=clock,
            confirm_timeout_s=self.cfg.confirm_timeout_s,
            wake_words=self.cfg.wake_words,
        )
        self.speak = speak or (lambda text: None)
        self.spawn = spawn
        self._lock = threading.RLock()
        self.question: dict | None = None  # 질문 자리는 하나 (kind: plan | app)
        self._piece_reference: tuple[str, int, float] | None = None
        self._last_reply: tuple[dict, int, int, float] | None = None
        self.qid = 0
        self.job: dict | None = None
        self.gen = 0  # 말 세대 — 새 말 · 정지가 오면 늘어 생각 중이던 계획을 버린다
        self.thinking: int | None = None  # 지금 계획 중인 말 세대
        self.hand_at = float("-inf")  # 손 감지가 마지막으로 돈 시각
        self.stop_t = float(
            "-inf"
        )  # 두뇌가 마지막으로 정지한 시각 (그 전에 말하기 시작한 명령은 버림)
        self.hands: list = []
        # 손 목록과 손마다 구역 판단 [{"x_mm", "y_mm", "zone", "arm"}] (같은 순서) 을 한 번에 바꾼다
        # (다른 스레드가 짝이 안 맞는 두 값을 읽지 않게). 판단이 None = 구역 모름 → 대비책 (D-20).
        self.hand_seen: tuple[list, list[dict] | None] = ([], [])
        # hand_seen 과 far_arms 를 같이 바꿀 때만 잠깐 쥔다 — 손 감지가 옛 far_arms 로 본 판단을
        # 뒤늦게 덮어쓰지 않게 (12/13). 두뇌 잠금과 달리 기다리는 일 없이 바로 놓는다
        self._seen_lock = threading.Lock()
        # 아래 둘은 runtime 이 채운다. 없으면 구역 · 움직이는 팔을 모르는 것으로 본다 (대비책).
        self.judge_hands: Callable[[list], list[dict] | None] | None = None  # 손 → 구역 판단
        self.moving_arms: Callable[[], set[str]] | None = None  # 지금 움직이는 팔 (보정 id)
        # 멈춘 손 (HandInfo.still) · 팔 하나 정지 자동 풀림 (D-20). runtime 이 설정값으로 바꾼다.
        self.still = hz.StillTracker()
        self.release_frames = 3
        # 손 때문에 팔을 세우는 소프트웨어 정지 (로봇 구역 손 · 손 감지 멈춤 · 시작 전 손 확인).
        # runtime 이 config/grasp.yaml keep_going 이 켜져 있으면 끈다 (12/16 사용자: 정지는 Pico)
        self.hand_stops = True
        self.arm_clear: dict[str, int] = {}  # 팔 하나만 세운 팔 → 위험한 손이 안 보인 연속 횟수
        self.hand_stopped: set[str] = set()  # 두뇌가 손 때문에 세운다고 말한 팔 (풀 때도 말함)
        # 손 때문에 팔 하나가 멈춰 못 끝낸 명령 — 손이 비키면 남은 단계를 이어 감 (_try_resume)
        self.resume: dict | None = None
        self.regrasp: dict | None = None  # 놓친 집기를 한 번 더 (A8) — 새 작업대 화면을 기다림
        self.errand: er.Errand | None = None  # 맡긴 정리 (F1) — 사람이 비운 사이 한 단계씩
        # 새 말로 끝났는데 그 한 단계가 아직 도는 맡김 — 결과를 거둔 뒤 말한다 (R-errand F9)
        self.errand_wait: er.Errand | None = None
        # 자동 정리를 언제 시작할지 (auto_tidy_s)
        self.tidy = er.TidyWatch(seq=self._stop_seq(), touched=getattr(hub, "touched", 0))
        self.side_t = float("-inf")  # 로봇 쪽 손을 봤거나 손 감지가 끊겼던 마지막 시각 (eyes)
        self._tidy_asm = (False, 0)  # 앞 tick 의 조립 (하는 중인가, 잘 끝난 횟수)
        # 손 때문에 팔 하나를 세운 까닭 {팔: (이어 가도 되는 정지인지, 세운 시각)} —
        # 로봇 구역 손으로 그 팔 하나만 세운 경우만 이어 간다 (R-resume F3 · F8 · F9)
        self.arm_cause: dict[str, tuple[bool, float]] = {}
        self.auto_freed: dict[str, float] = {}  # 손이 비켜 저절로 풀린 팔 → 풀린 시각 (F5)
        self.assembly: asm.Assembly | None = None  # 조립 흐름 (runtime 이 끼운다)
        self.assembly_error: str | None = None  # 조립을 끼우지 못한 이유 (설정 없음 등)
        # 명령 직전 손 확인(작업 스레드)이 세운 팔 — 말 · 기록은 tick 이 두뇌 잠금 안에서 한다
        self._cmd_stops: list[tuple[str, str, object]] = []
        self._cmd_lock = threading.Lock()
        if hasattr(hub, "command_check"):
            hub.command_check = self._command_check
        self.t_active = clock()
        # 준비 점검 (R1 · R2): 앱이 켜질 때 start_ready_check 가 시각을 적으면 tick 이 한 번
        # 말한다. 테스트 · 두뇌만 쓰는 곳에서는 켜지 않는다 (None)
        self.ready_t0: float | None = None
        self.ready_said: str | None = None
        # 잠깐 모르면 기다리기 (R4 · WBS R.2): 기다리는 일 {"what", "since", "gen", "seq"} 또는
        # None. 기다리는 스레드는 늘 따로 돈다 (spawn 을 바로 부르는 테스트에서도 안 막히게)
        self.waiting: dict | None = None
        self.wait_spawn: Callable[[Callable[[], None]], None] = _thread
        # 끝난 뒤 쉬는 자세로 (R5 · WBS R.4): 잘 끝난 시각 · 그때 정지 번호. None = 셀 것 없음
        self.rest_since: float | None = None
        self.rest_seq: int | None = None
        # 접는다고 말한 뒤 그 말이 다 나오기를 기다리는 중 {"arms", "seq", "gen", "t_active", "t"}
        self.rest_pending: dict | None = None
        # 쉬는 자세 접기가 못 끝난 것을 거둔 때의 말 세대 — 그 전에 들은 일은 시작하지 않는다
        self.rest_fail_gen: int | None = None
        self.rest_ws: dict | None = None  # 쉬는 자세로 접기 직전 작업대 (접는 중 시킨 일 비교용)
        # 켤 때 접기 (start_fold, 12/11 결정) · 손 때문에 멈춘 쉬는 접기 이어 가기:
        # {"arms": 접을 팔, "seq": 정지 번호, "tries": 이어 간 횟수, "next": 이 시각부터} 또는 None
        self.fold_todo: dict | None = None
        self.fold_after = False  # "○○ 하고 접어" — 이번 일이 잘 끝나면 바로 접는다 (then_fold)
        self.pico_voice = PicoVoice()  # Pico 비상 정지를 말로 안내 (12/14)
        self.pico_phase = "?"  # Pico 정지 3가지 상태 (pico_seen)
        self.rest_wait_once: float | None = None  # 이번 끝난 뒤 접기만 쓰는 기다림 (초)
        self.fin = Finish(self)  # [종료] 버튼 (app/core/finish.py)
        self.fold_seen: set[str] = set()  # 앱을 켠 뒤 한 번 연결된 팔 (켤 때 접기는 팔마다 한 번)
        # Pico 초록 버튼으로 다시 켠 앱인가 (__main__ 이 정함). 그러면 켤 때 접기는 집게가 반쯤
        # 닫혀 있어도 접는다 — 정지한 자리의 집게가 그대로라서 (12/17 재석 결정)
        self.pico_restarted = False
        self.rest_next = float("-inf")  # 접는다는 말을 다시 해도 되는 시각 (손이 들락거릴 때)
        # 사람 구역 · 건넴 띠에 나가 있다가 돌아오는 팔 {팔: 출발 손끝 xy} — 그동안은 그 팔 가까이
        # 있는 사람 구역 손도 로봇 구역 손처럼 본다 (_with_far)
        self.far_arms: dict[str, tuple[float, float]] = {}
        self.fold_stuck: dict[str, list[float]] = {}  # 혼자 돌아올 길이 없던 팔 → 그때 관절
        self.calib = None  # 카메라 보정 검사 (서버가 끼운다) — block_reason() · checking()
        self._calib_said: str | None = None  # 보정 때문에 막았다고 이미 말한 까닭
        if hasattr(hub, "start_block"):
            hub.start_block = self._calib_block
        self._asm_seq: int | None = None  # 조립을 시작할 때 정지 번호 (끝난 뒤 쉬는 자세 셈)
        self._asm_done_seen = 0  # 조립이 끝난 횟수 중 이미 센 것
        self.closing = False  # 앱을 끄는 중 (server.begin_close) — 로봇이 먼저 움직이지 않는다
        self.said: list[dict] = []
        self.tab = "main"
        self.tab_seq = 0
        self.last_rows: list[dict] = []
        self.ear = "대기"  # 귀 상태: 대기 · 부름 받음 · 듣는 중 · 생각 중 · 말하는 중 (작업 3.3)
        self.speak_error: str | None = None
        self.nudge_seen: dict | None = None
        self.nudge_judged: list = []
        self.nudge_t = float("-inf")
        # 대기 자세 계산: 팔 id → Kinematics. None = 실제 (pick_place.real_kinematics)
        self.standby_kinematics = None
        # 사람이 가져가 쓴 조각 (쓴 순서): {"piece", "object_id", "via": "hand" | 전달 칸, "at"}.
        # 읽기만 한다 (바꿀 때는 새 목록으로 갈아 끼움). 종류 이름만 필요하면 used_pieces().
        self.used: list[dict] = []
        # 수납칸에서 사람이 가져간 조각 세기 (F2 · WBS 2.1). 전달 칸과 같은 횟수 · 손 거리
        self.used_watch = UsedWatch(misses=USED_MISSES, hand_near_mm=USED_HAND_NEAR_MM)
        # 로봇이 전달 칸에 놓고 사라지기를 기다리는 조각: 종류 → 보는 중인 값
        self._on_handover: dict[str, dict] = {}
        self._assembly_noted: list = []  # 조립이 건넨 기록(given) 중 이미 적은 항목
        # 전달 칸이 지금 손에 가렸나 (손바닥 모델 윤곽, 실장비에서 runtime 이 붙임):
        # (칸 dict, World State 시각) → True 가림 · False 안 가림 · None 모름 (→ 손 거리로 판단)
        self.slot_covered: Callable[[dict, float | None], bool | None] | None = None
        # 그리퍼 도착을 아는 손바닥 모델(hand3_v3)이 지금 본 것 (runtime 이 끼운다). None 이거나
        # None 을 돌려주면 조립 흐름이 예전처럼 손 위치로 놓는다
        self.palm_look: Callable[[], asm.PalmLook | None] | None = None

    # ---------- 기록 · 말하기 ----------
    def _step(self, k: str, f: str, t: str, ms=None, **kw) -> dict:
        return self.log.step(k, f, t, ms, **kw)

    def _event(self, label: str, res: str, lat: dict, asked: int = 0) -> dict:
        return self.log.event(label, res, lat, asked)

    def pico_seen(self, st) -> str | None:
        """Pico 비상 정지 상태를 받아 바뀌었으면 말로 알린다 (12/14 휘성 님과 맞춘 흐름).

        ① 비상 정지 눌림 (run → pressed · waiting_restart): 앱도 하던 일을 세운다 (■ 정지와 같음).
           안 그러면 Pico 를 재시작하는 순간 앱이 하던 동작을 이어 보내 팔이 움직일 수 있다.
        ② 버튼을 돌려 풂 (waiting_restart): 작업대를 정리하고 초록 버튼을 누르라고 안내한다.
        ③ 초록 버튼 (pressed · waiting_restart → run): "restart" 를 돌려준다. 화면 서버가 앱을
           다시 켜는 종료 코드로 끝난다 (런처가 다시 켬). 앱 정지를 여기서 풀지 않는다.
        연결이 있다가 끊기면 (→ "?") 앱도 세운다. 처음부터 Pico 가 없으면 세우지 않는다.
        Pico 에는 명령을 보내지 않는다.
        """
        if st is None:
            return None
        phase = getattr(st, "phase", "?") or "?"
        was, self.pico_phase = self.pico_phase, phase
        held = ("pressed", "waiting_restart")
        if phase in held and was not in held and not self.hub.estop:
            self.stop("pico", quiet=True)  # 말은 아래 Pico 안내 한 번만
        elif phase == "?" and was in ("run", *held):
            if not self.hub.estop:
                self.stop("pico-cut", quiet=True)
            self._step("see", "OBSERVE", "Pico: 연결 끊김 — 앱도 세움")
            self._talk(pv.CUT_SAY)
        line = self.pico_voice.step(st, app_stopped=bool(self.hub.estop))
        if line:
            self._step("see", "OBSERVE", f"Pico: {st.state} {'|'.join(st.reasons or [])}")
            self._talk(line)
        if phase == "run" and was in held:
            self._step("app", "RESTART", "Pico 초록 버튼 — 앱을 다시 켬 (팔은 움직이지 않음)")
            return "restart"
        return None

    def _talk(
        self, text: str, aloud: bool = True, *, current: Callable[[], bool] | None = None
    ) -> None:
        """자막(said)에 남기고, aloud 면 소리로도 낸다 (맨 위 설명의 "소리로 내는 말")."""
        self.said.append({"t": self.clock(), "text": text})
        del self.said[:-20]
        if not aloud:
            return
        try:
            if current is not None and self.voice is not None:
                self.voice.say(text, current=current)
            else:
                self.speak(text)
            self.speak_error = None
        except Exception as e:  # 소리가 안 나도 자막 · 기록은 남는다
            self.speak_error = f"{type(e).__name__}: {e}"

    def _say(
        self,
        text: str,
        f: str = "IDLE",
        aloud: bool = True,
        *,
        current: Callable[[], bool] | None = None,
    ) -> None:
        self._step("say", f, f'로봇 말: "{text}"')
        self._talk(text, aloud, current=current)

    def _note(self, text: str, f: str = "IDLE") -> None:
        """_say 와 같게 기록하되 소리는 내지 않는다."""
        self._say(text, f, aloud=False)

    def _ask(self, prompt: str) -> None:
        self._step("ask", "ASK", f'로봇: "{prompt}"')
        self._talk(prompt)

    def _app_say(self, text: str, aloud: bool = False) -> None:
        self._step("app", "IDLE", f'로봇 말: "{text}"')  # 앱 조작은 6단계를 움직이지 않는다
        self._talk(text, aloud)  # 앱 조작 결과는 화면만 (되묻기 · 확인 질문은 _app_done)

    def _new_q(self, kind: str, prompt: str, **kw) -> dict:
        self.qid += 1
        return {
            "kind": kind,
            "qid": self.qid,
            "prompt": prompt,
            "asked_t": self.clock(),
            "stop_seq": self._stop_seq(),  # 이 질문이 나온 뒤 정지가 있었는지 보려고
            **kw,
        }

    def _stop_seq(self) -> int:
        return int(getattr(self.hub, "stop_seq", 0))

    def _expire_after_stop(self) -> None:
        """질문이 나온 뒤 정지(■ · 손 · 감시기)가 있었으면 그 로봇 계획 질문은 버린다.

        정지가 풀린 뒤 '응' 으로 옛 계획이 되살아나지 않게 한다 (자동 정지도 같다).
        """
        q = self.question
        if (
            q is None
            or q["kind"] not in {"plan", "asm_start", "asm_resume", "target"}
            or q.get("stop_seq") in (None, self._stop_seq())
        ):
            return
        self.question = None
        self.gen += 1
        self.thinking = None
        self._event(q["text"], "CANCEL", q["lat"], 0)
        self._note("정지가 있어서 앞의 제안은 취소했어요. 필요하면 다시 말해 주세요.", self.log.fsm)

    def _note_stop(self) -> None:
        self.stop_t = self.clock()

    # ---------- 말 나누기 (1.8) ----------
    def hear(self, utt: Utterance) -> str:
        """말 한 마디를 네 갈래로 나눈다. "stop" · "answer" · "app" · "robot" · "ignored"."""
        # 말 앞의 호출어("써스데이, T 조각 줘")를 뗀다. Whisper 가 자주 틀리는 글자는
        # 마이크로 들은 말만 고친다 (글자 칸에 친 "T 조각초" 를 명령으로 바꾸지 않게)
        text = strip_wake((utt.text or "").strip())
        if utt.source == "voice":
            text = fix_heard(text)
        if not text:
            return "ignored"
        after = asm.after_release(text) if self.assembly is not None else None
        if after is not None:
            # "정지 풀고 이어서 해 줘" 는 세우라는 말이 아니다. 정지 중이면 푸는 말로만 받는다 —
            # 풀지 · 이어 할지는 평소처럼 하나씩 묻는다. 정지가 아니면 조립 말만 본다
            stopped = self.hub.estop or self.hub.arm_stops or self.pico_voice.stopped
            self._step("hear", "OBSERVE", f'들은 말 그대로: "{text}"')
            text = "정지 풀어 줘" if stopped else after
        stop_status = STOP_STATUS.fullmatch(text)
        button = None if stop_status else pv.button_talk(text)
        pico_held = self.pico_voice.stopped and is_release_request(text)
        if (button == "how" and not _STRONG_STOP.search(text)) or pico_held:
            # "비상정지 어떻게 풀어?" · "빨간 버튼 어디 있어?" 는 정지 명령이 아니라 물음이다.
            # Pico 비상 정지는 노트북이 풀 수 없다 — "정지 풀어 줘" 에도 버튼 푸는 법을 알린다
            with self._lock:
                self._step("hear", "OBSERVE", f'들음: "{text}"', utt.asr_ms, source=utt.source)
            self._talk(self.pico_voice.explain(text))
            return "answer"
        if not stop_status and end_request(text, self._catalog(), self.cfg.wake_words):
            # 말로 [종료]: "그만하자" 처럼 정지 말과 겹쳐도 버튼과 같이 세운 뒤 놓고 접는다
            with self._lock:
                self._step("hear", "OBSERVE", f'들음: "{text}"', utt.asr_ms, source=utt.source)
            self.finish()
            return "fold"
        if not stop_status and self._is_stop(text):  # 기록보다 먼저 — 정지는 기다리지 않는다
            self.stop("voice" if utt.source == "voice" else "text", heard=text)
            if button == "told":  # "비상정지 버튼 눌렀어" — 세운 뒤 푸는 법도 알린다
                self._talk(self.pico_voice.guide())
            return "stop"
        if button == "told":  # "리셋 버튼 눌렀어" · "빨간 버튼 돌렸어"
            with self._lock:
                self._step("hear", "OBSERVE", f'들음: "{text}"', utt.asr_ms, source=utt.source)
            self._talk(self.pico_voice.guide())
            return "answer"
        record = None
        with self._lock:
            self.t_active = self.clock()
            self._expire_after_stop()
            self._step("hear", "OBSERVE", f'들음: "{text}"', utt.asr_ms, source=utt.source)
            if utt.started_at is not None and utt.started_at < self.stop_t:
                # 정지 전에 말하기 시작한 말이 정지 뒤에 인식됐다 — 실행하지 않는다
                self._note(
                    "정지 전에 들은 말이라 실행하지 않았어요. 다시 말해 주세요.", self.log.fsm
                )
                return "ignored"
            if stop_status or ASSEMBLY_PROGRESS.fullmatch(text):
                # 상태를 묻는 말도 새 말이다 — 기다리던 질문 · 이어 가기 · 다시 집기를 버린다
                # (안전 7, 12/11 병합 Codex F2). 나중의 "응" 이 옛 제안을 실행하지 않게 한다
                if self.question is not None:
                    self._drop_question()
                # 세대를 넘겨야 결과를 아직 거두지 않은 작업이 이어 가기를 다시 등록하지 않는다
                self.gen += 1
                self.thinking = None
                self.resume = None
                self.regrasp = None
                self._errand_new_words()
            if stop_status:
                self._app_say(
                    "비상 정지 상태예요."
                    if self.hub.estop
                    else "일부 팔이 정지 상태예요."
                    if self.hub.arm_stops
                    else "비상 정지가 걸려 있지 않아요."
                )
                return "app"
            if ASSEMBLY_PROGRESS.fullmatch(text):
                placed = len(self.assembly.status()["placed"]) if self.assembly else 0
                self._app_say(
                    f"배치를 확인한 조각은 7개 중 {placed}개예요."
                    if self.assembly
                    else "아직 조립 진행 상태를 확인할 수 없어요."
                )
                return "app"
            q = self.question
            again = _AGAIN.fullmatch("".join(ch for ch in text if ch.isalnum()))
            if again and q is None and self._last_reply:
                # 말로만 답한 마지막 문장만 다시 읽는다. 명령이나 확인을 재실행하지 않는다.
                last, gen, seq, original_at = self._last_reply
                if (
                    self.said
                    and self.said[-1] is last
                    and self.gen == gen
                    and seq == self._stop_seq()
                    and 0 <= self.clock() - original_at <= 20
                    and (utt.started_at is None or utt.started_at >= last["t"])
                ):
                    self._talk(last["text"])
                    self._last_reply = (self.said[-1], gen, seq, original_at)
                    self._step("say", self.log.fsm, "직전 대답 다시 읽기")
                    return "answer"
            reference = self._piece_reference
            self._piece_reference = None
            if (
                q is None
                and reference
                and reference[1] == self._stop_seq()
                and 0 <= self.clock() - reference[2] <= 20
            ):
                followup = re.fullmatch(
                    r"(?:그거|그\s*조각|그\s*블록)(?:를|은|는)?\s*"
                    r"(줘(?:요)?|주세요|어디\s*있(?:어(?:요)?|니|나요))[.!?]*",
                    text,
                )
                if followup:
                    text = f"{reference[0]} {followup[1]}"
                elif re.fullmatch(
                    r"(?:그거|그건|그게|그조각|그블록)(?:은|는|이|가)?(?:지금)?"
                    r"(?:어디(?:야|예요|지|죠|에있어|있지|있죠|에있나요)|몇번칸(?:이야|이에요|이지|에있어))",
                    re.sub(r"[\s.!?~]", "", text),
                ):
                    # 위치는 직전 대답을 복사하지 않고 새 작업대 화면으로 다시 확인한다.
                    text = f"{reference[0]} 어디 있어?"
            if q is None and utt.source == "text" and utt.seen_q is not None and reply_kind(text):
                self._note("이미 끝난 질문에 대한 대답이라 받지 않았어요.", self.log.fsm)
                return "ignored"
            if q is not None and again:
                # 질문 뒤 "다시 말해 줘" · "뭐라고?" → 같은 질문을 다시 한다 (12/14 되묻기 조사)
                if self._after_question(q, utt):
                    self._ask(q["prompt"])
                    return "answer"
            if q is not None and q["kind"] == "asm_start":
                kind = start_reply(text)  # "응" · "내가 할게" · "취소" (F3)
            else:
                kind = reply_kind(text) if q else None
            if q is not None and kind is None and self._resume_reply(q, text):
                kind = "yes"  # "이어서 할까요?" · "계속 받으시겠습니까?" → "이어서 해 줘"
            fresh_q = q is not None and 0 <= self.clock() - q["asked_t"] <= _JOIN_MAX_S
            joined = (
                _join_target(q, text) if fresh_q and q["kind"] == "target" and not kind else None
            )
            if (
                joined
            ):  # "어느 것을 드릴까요?" → "왼쪽 나사" · "어느 칸에?" → "S7" (시연 대화 12/10)
                if not self._after_question(q, utt):
                    return "ignored"
                text = joined
                self.question = q = None
            if q and q["kind"] == "target":
                # 어느 조각을 건넬지 되묻는 질문("…드릴까요?")만 "○○ 줘" 로 바꾼다. 칸을 묻는
                # 질문(놓을 칸 · 집을 칸)에 색만 대답한 것을 건네기로 바꾸면 시키지 않은 동작이
                # 된다 (12/11 병합 Codex F1)
                asks_piece = "드릴까요" in q["prompt"] and "칸에 있는" not in q["prompt"]
                target = HANDOVER_TARGET.fullmatch(text) if asks_piece else None
                if target or kind:
                    if not self._after_question(q, utt):
                        return "ignored"
                    if target:
                        text = f"{target['target']} 줘"
                        self.question = q = None
                    elif kind == "yes":
                        self._ask(q["prompt"])
                        return "answer"
            if q and q["kind"] == "release" and kind == "yes":
                if "".join(ch for ch in text if ch.isalnum()) not in {"응", "네", "예", "그래"}:
                    self._ask(q["prompt"])
                    return "ignored"
            if kind:
                if not self._after_question(q, utt):
                    self._note(
                        "질문이 나오기 전에 들은 말이라 대답으로 받지 않았어요. "
                        "질문을 듣고 다시 대답해 주세요."
                    )
                    return "ignored"
                self._answer(q, kind)
                return "answer"
            if q is not None:
                # 새 말이 앞 제안을 대신한다 — 옛 계획이 '응' 으로 실행되지 않게 (안전 7)
                self._drop_question()
            if self._keep_waiting(text):
                return "answer"
            self.gen += 1
            self.resume = None  # 새 말이 오면 손 정지 뒤 이어 가기는 버린다
            self.regrasp = None  # 다시 집기도 같다 — 새 말이 먼저다
            # 맡긴 정리 중 새 말 → 사람이 돌아왔다. 맡김을 끝내고 결과를 먼저 말한다 (F1)
            self._errand_new_words()
            if is_release_request(text):
                self.thinking = None
                if self.hub.arm_stops:
                    self._app_say("팔별 정지 원인을 화면에서 확인해 주세요.")
                    return "app"
                if not self.hub.estop:
                    self._app_say("현재 정지 상태가 아니에요.")
                    return "app"
                prompt = "작업대를 확인해 주세요. 정지를 풀까요?"
                self.question = self._new_q("release", prompt)
                self._ask(prompt)
                return "app"
            if er.is_errand(text):
                self.thinking = None
                self._arm_errand(text)
                return "errand"
            # 접기가 끝나기 전에 조립을 예약하거나 한쪽 명령만 실행하지 않는다.
            mix = asm.fold_mix(text)
            if mix is not None:
                self.thinking = None
                if self.assembly is None:
                    words = "조립 기능이 꺼져 있어요. 팔도 접지 않았어요."
                elif mix == "fold":
                    words = (
                        "먼저 ‘팔 접어 줘’라고 말해 주세요. "
                        "팔이 접히면 ‘조립 시작’이라고 말해 주세요."
                    )
                elif self.assembly.active:
                    words = "조립이 끝나면 ‘팔 접어 줘’라고 말해 주세요."
                else:
                    words = (
                        "먼저 ‘조립 시작’이라고 말해 주세요. "
                        "조립이 끝나면 ‘팔 접어 줘’라고 말해 주세요."
                    )
                self._app_say(words, aloud=True)
                return "app"
            if self.assembly is None and asm.is_resume(text):
                self.thinking = None
                self._app_say("이어서 할 일이 없어요. 할 일을 다시 말해 주세요.", aloud=True)
                return "app"
            if self.assembly is not None and asm.is_start(text):
                self.thinking = None
                self._start_assembly(text)
                return "assembly"
            # 호출어를 떼기 전 말로 본다 — 설정한 호출어가 기본 호출어로 시작해도 통째로 떼게
            raw = fix_heard(utt.text or "") if utt.source == "voice" else utt.text or ""
            which = fold_request(raw, self._catalog(), self.cfg.wake_words)
            if which is not None:
                self.thinking = None
                self._voice_pose(which, fold=True)
                return "fold"
            which = standby_request(raw, self._catalog(), self.cfg.wake_words)
            if which is not None:
                self.thinking = None
                self._voice_pose(which)
                return "standby"
            # "빨간 거 S4에 갖다 놓고 접어" → 앞 일만 계획하고, 잘 끝나면 바로 접는다 (_rest_due)
            head = then_fold(text, self._catalog(), self.cfg.wake_words)
            self.fold_after = head is not None
            if head is not None:
                self._step("hear", "OBSERVE", f'"{head}" 를 한 뒤 접기')
                text = head
            cmd = self.app.parse(text)
            if cmd is not None:
                self.thinking = None
                if cmd.kind not in ac.RECORD_KINDS:
                    self._run_app(cmd)
                    return "app"
                record = cmd
            else:
                my = self.thinking = self.gen
                seq0 = self._stop_seq()
                e = None if self.job is None else self.job["p"].get("errand")
                own = self.job if isinstance(e, er.Errand) and e.auto else None
        if record is not None:
            r = self.app.run(record)  # 녹화 끝내기는 오래 걸릴 수 있다 — 두뇌 잠금 밖에서
            with self._lock:
                self._app_done(r)
            return "app"
        self.spawn(lambda: self._think(text, utt, my, seq0, own))
        return "robot"

    def _resume_reply(self, q: dict, text: str) -> bool:
        """이어 할지 묻는 질문에 "응" 대신 "이어서 해 줘" 라고 했나. 다른 질문에는 안 쓴다."""
        if q["kind"] == "asm_resume":  # 긴 말("이어서 해 줘")은 아래 조립 명령이 받는다
            return asm.is_resume_reply(text)
        if q["kind"] != "assembly":
            return False
        asking = getattr(self.assembly, "asking", None) or {}
        # "안 쓰시나요? 정리할까요?" · "이것을 집을까요?" 에는 어느 쪽 대답인지 알 수 없다
        return asking.get("kind") in ("keep", "unfold", "cube") and (
            asm.is_resume(text) or asm.is_resume_reply(text)
        )

    def _keep_waiting(self, text: str) -> bool:
        """손이 비키기를 기다리는 일이 있을 때의 "이어서 해 줘" — 그 일을 버리지 않는다.

        기다리는 일은 그대로 두고 말만 한다. 움직일 때는 _try_resume 이 평소 조건을 다 본다.
        """
        r = self.resume
        if r is None or not asm.is_resume(text):
            return False
        if r["gen"] != self.gen or r["stop_seq"] != self._stop_seq() or self.hub.estop:
            return False
        self._app_say("손이 비키면 하던 일을 이어서 할게요.", aloud=True)
        return True

    def _is_stop(self, text: str) -> bool:
        """정지 말인가: "멈춰" 류(estop) 또는 공통 규칙이 정지로 읽는 말("그만").

        "녹화 그만" 처럼 앱 조작 목록에 있는 말은 정지가 아니다 (녹화만 끝낸다).
        """
        if is_release_request(text):
            return False
        if is_stop_command(text):
            return True
        if self.app.parse(text) is not None:
            return False
        try:
            return self.parts.system_command(text) == "stop"
        except Exception:
            return False

    def _stopped_words(self, ok_text: str, failed: dict) -> str:
        """정지 뒤에 할 말. 정지 명령이 실패한 팔이 있으면 멀티탭 경고 (estop.py 약속)."""
        if failed:
            return f"{', '.join(failed)} 정지 명령이 실패했어요. 멀티탭을 꺼 주세요."
        return ok_text

    def _after_question(self, q: dict, utt: Utterance) -> bool:
        """이 대답이 질문이 나온 뒤에 한 말인가. 모르면 받지 않는다 (안전한 쪽)."""
        if utt.source == "text":
            return utt.seen_q is not None and utt.seen_q == q["qid"]
        return utt.started_at is not None and utt.started_at >= q["asked_t"]

    def _answer(self, q: dict, kind: str) -> None:
        self.question = None
        if q["kind"] == "asm_start":  # "조각 전달을 시작할까요?" (F3)
            self.t_active = self.clock()
            if kind == "cancel":
                self._note("알겠어요, 조립을 시작하지 않을게요.")
                self._event(q["text"], "CANCEL", q["lat"], 1)
                return
            self._start_assembly(q["text"], first=kind)  # 그새 바뀐 것은 다시 본다
            return
        if q["kind"] == "asm_resume":  # 정지를 푼 뒤 "조립을 이어서 할까요?" (12/15)
            self.t_active = self.clock()
            if kind != "yes":
                self.assembly.paused = False
                self._note(
                    "알겠어요, 조립은 멈춘 채로 둘게요. 다시 하려면 '조립 시작'이라고 말해 주세요."
                )
                self._event(q["text"], "CANCEL", q["lat"], 1)
                return
            # 이 대답으로 이어하기 요청은 쓴 것이다 — 손 감지 · 작업대를 기다리는 동안 같은
            # 질문을 또 만들지 않는다 (Codex F2)
            self.assembly.paused = False
            if self.assembly._all_given():
                # 마지막 조각까지 건넨 뒤 정지였다 — 이어 갈 조립이 없다. 새 큐브를 시작하면
                # 건넨 기록이 지워지므로 시작하지 않는다 (Codex F1)
                self._note(
                    "조각은 이미 다 건넸어요. 조립은 끝난 걸로 둘게요. "
                    "새로 하려면 '조립 시작'이라고 말해 주세요."
                )
                self._event(q["text"], "CANCEL", q["lat"], 1)
                return
            # 첫 조각을 누가 하는지는 멈추기 전 그대로 ("조각 전달을 시작할까요?" 를 다시
            # 묻지 않음). 정지 · 손 감지 · 보정 · 작업대 검사는 "조립 시작" 과 같이 다시 한다
            first = "person" if self.assembly.person_first else "robot"
            self._start_assembly(q["text"], first=first)
            return
        if q["kind"] == "release":
            if kind == "yes":
                if self.hub.arm_stops:
                    self._app_say("팔별 정지 원인을 화면에서 확인해 주세요.")
                else:
                    self.release(
                        q["stop_seq"], aloud=True, holds_seen=()
                    )  # 말로 풀면 결과도 소리로
            else:
                self._app_say("정지 상태를 유지할게요.")
            return
        if q["kind"] == "assembly":  # 조립 흐름의 "안 쓰시나요? 정리할까요?" (팔은 안 움직임)
            self.t_active = self.clock()
            self._say(self.assembly.answer(q["piece"], kind == "yes"))
            return
        if q["kind"] == "app":
            r = self.app.confirm() if kind == "yes" else self.app.cancel()
            if r is not None:
                self._app_say(r.say)
            return
        if kind == "yes":
            self._execute(q, asked=1)
            return
        self.t_active = self.clock()
        self._note("알겠어요, 안 할게요.")
        self._event(q["text"], "CANCEL", q["lat"], 1)

    def _drop_question(self) -> None:
        q, self.question = self.question, None
        if q is None:
            return
        if q["kind"] == "release":
            return
        if q["kind"] == "asm_resume":
            # 다른 말로 대신함 — 다시 묻지 않는다 (이어 하려면 "조립 시작")
            self.assembly.paused = False
        if q["kind"] == "assembly":
            self.assembly.drop_ask()  # 그 조각은 다시 묻지 않는다
            return
        if q["kind"] == "app":
            self.app.cancel()
            self._app_say("앞의 토크 끄기는 취소했어요.")
            return
        self._note(f"앞의 제안({q['text']})은 취소했어요.")
        self._event(q["text"], "CANCEL", q["lat"], 0)  # 사람이 답한 게 아니라 새 말로 대신함

    def run_app(self, cmd: ac.AppCommand) -> ac.AppResult:
        """화면 설정 탭 버튼: 앱 조작 하나를 말과 같은 길로 실행한다 (같은 기록 · 같은 확인).

        새 말이 오는 것과 같게 다룬다 — 기다리던 질문은 취소하고 생각 중이던 계획은 버린다
        (옛 계획이 나중에 "응" 으로 실행되지 않게). 팔을 움직이는 일은 하지 않는다.
        토크 끄기는 확인 질문이 되고, 확인은 confirm_app 으로만 받는다.
        """
        if cmd.kind in ac.RECORD_KINDS:
            # 녹화 · 사진 버튼은 로봇이 묻는 중이어도 그 질문을 취소하지 않는다.
            # 녹화 끝내기는 오래 걸릴 수 있어 잠금 밖에서 한다 (tick 의 손 감지 감시가 안 막히게)
            with self._lock:
                self.t_active = self.clock()
            r = self.app.run(cmd)
            with self._lock:
                return self._app_done(r)
        with self._lock:
            self.t_active = self.clock()
            if self.question is not None:
                self._drop_question()
            self.gen += 1
            self.thinking = None
            return self._run_app(cmd)

    def _hand_block(self, teleop: bool = False) -> str | None:
        """팔을 움직이는 일을 시작하면 안 되는 이유 (손 감지가 안 돎 · 위험한 손이 보임).

        - 구역을 모르는 손이 보이면 막는다 (대비책, D-20).
        - 작업 시작: 로봇 구역 손은 막지 않는다. Skill 이 World State 의 손을 보고 그 손에서
          가까운 팔을 빼고 고른다 (pick_place._free_arms). 사람 구역 · 건넴 띠 손도 막지 않는다.
        - 원격조작 켜기(teleop): 로봇 구역 손이 있으면 막는다 (어느 팔을 움직일지 사람이 정함).
        """
        if not self._hand_fresh():
            return "손 감지가 꺼져 있어요."
        hands, views = self.hand_seen
        if not hands:
            return None
        if views is None:
            return "작업 구역에 손이 보여요. 손을 빼고 다시 말해 주세요."
        if teleop and _danger_arms(views):
            return "로봇 구역이나 전달 칸에 손이 보여요. 손을 빼고 다시 말해 주세요."
        return None

    def _judge(self, hands: list) -> list[dict] | None:
        """손마다 구역 · 가까운 팔. 판단할 수 없으면 None (→ 손이 보이면 다 멈춤, D-20)."""
        if not hands:
            return []
        if self.judge_hands is None:
            return None
        try:
            views = self.judge_hands(list(hands))
        except Exception:  # 판단이 깨져도 손 감지는 계속 — 모르는 것으로
            return None
        if views is None or len(views) != len(hands):
            return None
        return self._with_far([dict(v) for v in views])

    FAR_HAND_MM = 150.0  # 사람 쪽에서 돌아오는 팔에서 이 안의 손은 로봇 구역 손처럼 본다

    def _with_far(self, views: list[dict]) -> list[dict]:
        """사람 쪽에 나가 있다 돌아오는 팔(far_arms) 가까이 있는 사람 구역 · 건넴 띠 손을 로봇 구역
        손으로 바꿔 적는다 — 정지 · 정지 풀기 · 시작 막기가 모두 그 손을 본다.

        사람 구역 손은 보통 팔을 세우지 않는다 (D-20) — 팔이 거기 없기 때문이다. 팔이 사람 쪽에서
        출발하면 그 손이 팔 옆일 수 있다. 팔 = 받침 축에서 지금 손끝까지 곧은 선.
        """
        if not self.far_arms:
            return views
        from app.skills import pick_place as pk

        lines = {}
        slots = self.hub.follower_ids()
        for a, spot in list(self.far_arms.items()):
            try:
                q = self.hub.joints(slots[a])
                # 로봇 쪽으로 들어온 뒤에도 이번 일이 끝날 때까지 거리로 본다 (경계 바로 밖의 손)
                tip = spot if q is None else self._standby_kin(a).tip(q)[:2]
                lines[a] = (pk._pan_xy(a), (float(tip[0]), float(tip[1])))
            except Exception:
                lines[a] = None  # 어디 있는지 모름 — 사람 쪽 손이면 모두 가까운 것으로
        for v in views:
            if v.get("zone") not in hz.SAFE_ZONES and "arms" not in v:
                continue  # 진짜 로봇 구역 손 (arms 가 있으면 앞서 여기서 바꿔 적은 손 — 다시 잰다)
            hit = []
            for a, line in lines.items():
                try:
                    near = line is None or (
                        _seg_dist(float(v["x_mm"]), float(v["y_mm"]), *line) <= self.FAR_HAND_MM
                    )
                except (KeyError, TypeError, ValueError):
                    near = True
                if near:
                    hit.append(a)
            if hit:
                v["zone"], v["arm"], v["arms"] = hz.ROBOT, hit[0], tuple(hit)
        return views

    def _mark_far(self, arm_ids) -> set[str]:
        """사람 쪽에 나가 있는 팔을 far_arms 에 적고, 마지막 손 감지를 그 기준으로 다시 적는다."""
        from app.skills import standby as sb

        arms, far = self.hub.skill_arms(), {}
        for a in arm_ids:
            try:
                q = arms[a].read_joints()
                tip = self._standby_kin(a).tip(q)
                if sb.on_user_side(a, tip):
                    far[a] = (float(tip[0]), float(tip[1]))
            except Exception:  # 못 읽으면 움직이지도 못한다 (계획이 거절)
                continue
        if far:
            with self._seen_lock:
                self.far_arms = {**self.far_arms, **far}
                hands, views = self.hand_seen
                if views:
                    self.hand_seen = (hands, self._with_far([dict(v) for v in views]))
        return set(far)

    def _moving(self) -> set[str] | None:
        """지금 움직이는(방금 움직인) 팔. 모르면 None."""
        if self.moving_arms is None:
            return None
        try:
            return set(self.moving_arms())
        except Exception:
            return None

    def _known_danger(self) -> set[tuple[str, str | None]]:
        """마지막 손 감지에서 손 때문에 움직이면 안 되는 팔과 까닭. 구역을 모르면 {("?", None)}."""
        hands, views = self.hand_seen
        if not hands:
            return set()
        return {("?", None)} if views is None else _danger_marks(views)

    def _starting_arms(self) -> set[str]:
        """막 시작한 작업이 잡은 팔 — 명령한 팔이 아직 관절값에 안 잡혔을 수 있다 (Codex F3 · A).

        두뇌 · 조립이 시작하지 않은 작업(시작 시각을 모름)도 그렇게 본다. 팔을 정하지 않은
        작업은 모든 팔로워를 잡은 것으로 본다. 원격조작만 돌면 빈 집합 (관절값으로 본다).
        """
        starts = {} if self.job is None else {id(self.job["m"]): self.job["t0"]}
        if self.assembly is not None:
            starts.update(self.assembly.job_starts())
        out: set[str] = set()
        for m in self.hub.running_jobs():
            t0 = starts.get(id(m))
            if t0 is None or self.clock() - t0 < HAND_START_S:
                arms = m.get("arms")
                out |= set(self.hub.follower_ids()) if arms is None else set(arms)
        return out

    def _hand_stop(self, views: list[dict] | None) -> tuple[str | None, set[str] | None]:
        """팔이 움직이는 중 본 손 때문에 세울 팔과 이유 (D-20). (None, None) = 세우지 않음.

        세울 팔이 None 이면 모두 세운다 (구역 · 가까운 팔 · 움직이는 팔 중 하나라도 모름).
        움직이는 팔 = 관절값으로 본 팔 ∪ 작업이 움직이라고 명령한 팔(hub.commanded_arms) ∪
        막 시작한 작업이 잡은 팔. 조립 작업 팔은 전달 칸 손 표시를 보지 않는다 (_robot_arms).
        """
        if not self.hand_stops:
            return None, None
        if views is None:
            return "손 위치를 몰라 모든 팔", None
        if _odd_zone(views):
            return "손 구역을 몰라 모든 팔", None
        band = set() if self.assembly is None else self.assembly.band_arms()
        near = {a for k, a in _danger_marks(views) if not (k == "handover" and a in band)}
        if not near:
            return None, None  # 사람 구역 · 건넴 띠 손만 (전달 칸에서 먼 손) → 계속 (12/07)
        if None in near:
            return "가까운 팔을 몰라 모든 팔", None
        moving = self._moving()
        if moving is None:
            return "움직이는 팔을 몰라 모든 팔", None
        starting = self._starting_arms()
        known = moving | self.hub.commanded_arms()
        hit = {a for a in near if a in known | starting}
        if not hit:
            return None, None  # 손에서 먼 팔만 움직임 → 계속
        names = " · ".join(_arm_name(a) for a in sorted(hit))
        if hit <= starting - known:
            return f"작업을 막 시작해 움직일 수 있는 {names}", hit
        return f"손 가까이 있는 {names}", hit

    def _run_app(self, cmd: ac.AppCommand) -> ac.AppResult:
        if cmd.kind == "teleop" and cmd.on:  # 원격조작도 손 감지 없이는 켜지 않는다 (안전 2 · 3)
            why = self._hand_block(teleop=True)
            if why:
                return self._app_done(ac.AppResult(cmd, False, f"원격조작을 켜지 않았어요. {why}"))
        return self._app_done(self.app.run(cmd))

    def _app_done(self, r: ac.AppResult) -> ac.AppResult:
        """앱 조작 결과를 기록 · 화면에 반영한다 (두뇌 잠금 안에서)."""
        if r.tab:
            self.tab, self.tab_seq = r.tab, self.tab_seq + 1
        if r.rows:
            self.last_rows = r.rows
        if r.asking and self.app.pending is not None:
            self.question = self._new_q("app", r.say, deadline=self.app.pending.deadline)
            self._step("app", "ASK", f'로봇: "{r.say}"')
            self._talk(r.say)
            return r
        self._app_say(r.say, aloud=r.need_input)
        # 다른 장치(카메라 등) 하나가 실패해도 연결된 팔은 본다 (r.ok 는 전체 결과, R-standby F5).
        # 연결 안 된 팔은 _standby_outside 가 건너뛴다 (hub.skill_arms 에 없음)
        if r.cmd is not None and r.cmd.kind in ("connect_all", "connect_arm"):
            # 앱을 켠 뒤 처음 연결된 팔은 묻지 않고 접는다 (tick 의 _maybe_todo_fold, 12/11 결정)
            new = self._todo_start_fold()
            left = [a for a, _ in self.cfg.standby if a not in new] if new else None
            # 접힌 자세도 준비된 자세다 — 묻지 않는다. 시키면 펴기부터 한다 (R3, 12/09)
            self._offer_standby_outside(left, skip_folded=True)
        return r

    # ---------- 계획 · 검사 ----------
    def _think(
        self, text: str, utt: Utterance, my: int, seq0: int | None = None, own: dict | None = None
    ) -> None:
        """별도 스레드: 계획(LLM, 몇 초) → Gate. 그동안 귀는 "멈춰" 를 계속 듣는다.

        own: 말을 들을 때 돌던 자동 정리 작업 — 그 조각을 놓은 뒤의 작업대로 계획한다."""
        err = None
        try:
            r = self._pipeline(text, utt.asr_ms, own and (own, my, seq0))
        except Exception as e:  # 모델 없음 · 계획기 오류
            r, err = None, f"{type(e).__name__}: {e}"
        with self._lock:
            if self.thinking == my:
                self.thinking = None
            if my != self.gen or (seq0 is not None and seq0 != self._stop_seq()):
                # 그 사이 새 말 · 정지가 왔다. 버린 계획이 지금의 진행 상태(fsm · 단계)를 덮지 않게
                # 6단계에 안 들어가는 종류("app")로 남기고 상태는 그대로 둔다
                self._step("app", self.log.fsm, f'계획 버림: "{text}" 뒤에 새 말 · 정지가 왔어요')
                return
            if r is None:
                self._step("plan", "HOLD", f"계획 실패: {err}")
                # 못 했다는 것은 짧게 소리로, 설정할 사람이 보는 안내는 화면에만
                self._say("명령을 처리하지 못했어요. 다시 말해 주세요.")
                self._note("계획을 만들지 못했어요. 설정 화면에서 계획 모델을 확인해 주세요.")
                self._event(text, "FAILED", {"asr": utt.asr_ms, "plan": None, "gate": None})
                return
            if "answer" in r:  # 질문 · 인사 — 말로만 대답 (작업 3.5, 팔은 안 움직임)
                said = r["answer"]["text"]
                if reference := r["answer"].get("piece_reference"):
                    self._piece_reference = (reference, self._stop_seq(), self.clock())
                self._step("say", self.log.fsm, f'대답: "{said}"', r["answer"].get("ms"))
                self._talk(said)
                self._last_reply = (self.said[-1], self.gen, self._stop_seq(), self.said[-1]["t"])
                self._event(text, "ANSWER", r["lat"])
                return
            if "give_held" in r and self.assembly is not None:  # 조립이 쥔 조각을 달라고 함
                said = self.assembly.ask_give(r["give_held"])
                self._step("act", "EXECUTE", f"조립이 쥔 조각 건네기: {said}")
                self._talk(said)
                self._event(text, "OK", r["lat"])
                return
            if "hold" in r:  # 자동 정리가 옮기던 조각을 놓지 못함
                self._hold({"text": text, "lat": r["lat"]}, 0, r["hold"])
                return
            self._after_plan(text, r, seq0)

    def _doing(self) -> str:
        """대답할 때 쓰는 '지금 하는 일' 한 줄 (없으면 빈 글자)."""
        with self._lock:
            job, q = self.job, self.question
        if job is not None and not job["m"]["done"]:
            return str(job["m"]["label"])
        if q is not None:
            return f'대답을 기다리는 중: "{q["prompt"]}"'
        return ""

    def _gate(self, text: str, plan, check: bool, ws, ctx: dict | None = None) -> dict:
        ctx = ctx or self.parts.context()
        objects = list(ctx["objects"])
        # 카메라가 본 조각 번호(예: soma_l_0)도 등록된 종류(cls)일 때만 물건으로 넘긴다.
        # 정리 제안은 조각 번호로 나오므로 종류 목록만 주면 Gate 가 "등록 안 됨" 으로 거절한다.
        for o in (ws.get("objects") or []) if isinstance(ws, dict) else []:
            if o.get("cls") in ctx["objects"] and o.get("id") and o["id"] not in objects:
                objects.append(o["id"])
        return self.parts.gate(
            text,
            plan,
            skills=ctx["skills"],
            objects=objects,
            slots=ctx["slots"],
            reachable=ctx["reachable"],
            estop=bool(self.hub.estop),
            max_steps=self.cfg.max_steps,
            check_mentions=check,
            world=ctx["world_name"],
            world_state=ws,
        )

    def _held_by_assembly(self, checked) -> str | None:
        """말로 시킨 계획이 조립 흐름이 쥐고 기다리는 조각을 쓰면 그 까닭 (시나리오 A3).

        쥔 팔은 음성 작업에 주지 않는다 (D-20). 그 조각을 다른 팔이 집으러 가지도 않게 계획을
        시작하기 전에 거절한다. 조립 흐름 자신의 건네기 검사(_gate)에는 쓰지 않는다.
        """
        if self.assembly is None or not isinstance(checked, dict):
            return None
        held = self.assembly.held_ids()  # 팔 → 물건 id
        for s in checked.get("steps") or []:
            oid = (s.get("args") or {}).get("object_id") or s.get("object_id")
            for arm, hid in held.items():
                if oid and (oid == hid or oid == _piece(hid)):
                    name = sg.display_names().get(_piece(hid), "그 조각")
                    eun = "은" if sg._has_batchim(name) else "는"
                    return (
                        f"{name}{eun} 조립에 쓰려고 {_arm_name(arm)}로 쥐고 있어요. "
                        "조립에서 건넬 때까지 기다려 주세요."
                    )
        return None

    def _give_held(self, checked) -> str | None:
        """계획이 조립이 쥔 조각 하나를 건네 달라는 것뿐이면 그 물건 id ("B 조각 줘", 12/17).

        쥔 채 못 내리는 조각은 사람이 달라고 하면 순서와 상관없이 건넨다 (12/17 사용자)."""
        if self.assembly is None or not isinstance(checked, dict):
            return None
        steps = checked.get("steps") or []
        held = set(self.assembly.held_ids().values())
        if len(steps) != 1 or steps[0].get("skill") != "hand_over":
            return None
        oid = (steps[0].get("args") or {}).get("object_id") or steps[0].get("object_id")
        if oid and any(oid == h or oid == _piece(h) for h in held):
            return str(oid)
        return None

    def _tidy_put_down(self, job: dict, my: int, seq0: int | None) -> str | None:
        """자동 정리로 옮기던 조각을 놓고 작업대가 다시 보일 때까지 기다린다 (생각 스레드, 두뇌 잠금
        밖). 못 놓았거나 너무 오래 걸리면 그 까닭. 그 사이 새 말 · 정지가 오면 바로 돌아온다
        (_think 가 계획을 버린다)."""

        def dropped() -> bool:
            return self.gen != my or (seq0 is not None and seq0 != self._stop_seq())

        m = job["m"]
        if not m["done"]:
            with self._lock:
                self._step("act", "VALIDATE", f"기다림: {TIDY_STEP}")
                self._talk(TIDY_WORDS)
        end = time.monotonic() + self.TIDY_WAIT_S
        while not m["done"]:
            if dropped():
                return None
            if time.monotonic() >= end:
                return TIDY_LATE
            time.sleep(self.WAIT_POLL_S)
        if not self._rest_ok(job):
            return TIDY_BAD
        end = time.monotonic() + self.WAIT_S
        while self._loop_running(getattr(self, "world_loop", None)) and not dropped():
            ws = self.parts.world_state()  # 팔이 막 멈췄다 — 새 화면이 올 때까지 잠깐
            if time.monotonic() >= end or (isinstance(ws, dict) and ws.get("valid") is not False):
                break
            time.sleep(self.WAIT_POLL_S)
        return None

    def _pipeline(self, text: str, asr_ms: int | None, own: tuple | None = None) -> dict:
        """말 → 계획 → 검사 (v1 pages_think.run_pipeline). 잠금 밖에서 돈다."""
        ctx = self.parts.context()
        ws = self.parts.world_state()
        sc = self.parts.system_command(text)
        if not sc:
            # 질문 · 인사는 계획기 · Gate 로 가지 않고 말로만 대답 (작업 3.5)
            a = self.parts.answer(text, dict(ctx, world_state=ws, doing=self._doing()))
            if a:
                return {"answer": a, "lat": {"asr": asr_ms, "plan": a.get("ms"), "gate": None}}
        if own and not sc:
            why = self._tidy_put_down(*own)
            if why is not None:
                return {"hold": why, "lat": {"asr": asr_ms, "plan": None, "gate": None}}
            ctx, ws = self.parts.context(), self.parts.world_state()  # 놓은 뒤의 작업대로
        raw, plan_ms = "", 0
        if sc:
            plan = {"decision": "act", "steps": [], "system": sc, "reply": "단계 진행"}
        else:
            r = self.parts.plan(text, dict(ctx, world_state=ws))
            plan, raw, plan_ms = r.get("plan"), r.get("raw", ""), r.get("ms")
            guess = r.get("guess")
        g0 = time.perf_counter()
        if sc:
            g = (
                {"v": "REJECT", "at": 1, "code": "ESTOP", "msg": "비상 정지 상태"}
                if self.hub.estop
                else {"v": "OK", "at": 0, "code": None, "msg": "단계 진행"}
            )
        else:
            g = self._gate(text, plan, True, ws, ctx)
            held = self._held_by_assembly(g.get("checked"))
            give = self._give_held(g.get("checked")) if g["v"] == "OK" and held else None
            if give:
                # 조립이 쥔 그 조각을 달라고 함 → 거절하지 않고 그 팔이 건넨다 (12/17 사용자)
                return {"give_held": give, "lat": {"asr": asr_ms, "plan": plan_ms, "gate": None}}
            if g["v"] == "OK" and held:  # 시나리오 A3 — 말하기 · 확인 묻기 전에 거절
                g = {"v": "REJECT", "at": 4, "code": "HELD_BY_ASSEMBLY", "msg": held}
        guess_ok = guess_why = None
        if not sc and guess and g["v"] == "ASK":
            # 잘못 들린 조각 이름을 모델이 짐작한 계획: 이름 대조만 빼고 Gate 를 모두 지나야
            # "○○ 드릴까요?" 로 묻는다. 실행은 사람이 "응" 한 뒤에만 (그때 Gate 를 다시 본다)
            gg = self._gate(text, guess, False, ws, ctx)
            held = self._held_by_assembly(gg.get("checked"))
            if gg["v"] == "OK" and not held:
                guess_ok = guess
            elif held or (gg["v"] != "OK" and gg.get("code") in _GUESS_STATE):
                # 작업대 상태로 막힌 짐작 — 버리지 않고 짐작과 까닭을 말한다 (12/14 되묻기 조사)
                guess_why = (guess, held or gg.get("msg", ""))
        gate_ms = round((time.perf_counter() - g0) * 1000, 2)
        checked = g.get("checked")
        return {
            "guess": guess_ok,
            "guess_why": guess_why,
            "plan": plan,
            # 이 말을 검사한 작업대의 집을 조각 자리 — 쉬는 자세로 접는 사이 바뀌었는지 본다
            "src0": _sources(checked["steps"], ws) if isinstance(checked, dict) else None,
            "raw": raw,
            "v": g["v"],
            "at": g.get("at"),
            "code": g.get("code"),
            "msg": g.get("msg", ""),
            "check": True,
            "lat": {"asr": asr_ms, "plan": plan_ms, "gate": gate_ms},
        }

    def _after_plan(self, text: str, r: dict, seq0: int | None = None) -> None:
        plan = r["plan"]
        shown = json.dumps(plan, ensure_ascii=False) if plan else f"JSON 아님 ({r['raw'][:60]})"
        self._step("plan", "PLAN", f"계획: {shown}", r["lat"]["plan"])
        bad = f" — {r['at']}번 {r['code']} {r['msg']}" if r["v"] != "OK" else ""
        self._step(
            "gate",
            "VALIDATE",
            f"가드레일 검사: {r['v']}{bad}",
            r["lat"]["gate"],
            bad=r["v"] == "REJECT",
        )
        lat = r["lat"]
        if r["v"] == "REJECT":
            if r.get("code") == "ESTOP":  # 멈춘 뒤 무엇을 하면 되는지도 알려 준다 (시연 대화 12/10)
                self._say("정지 중이에요. '정지 풀어 줘' 해 주세요.")
                self._event(text, "REJECT", lat)
                return
            self._say(r["msg"])
            self._event(text, "REJECT", lat)
            return
        if r["v"] == "ASK" and r.get("guess"):
            prompt = _guess_question(r["guess"])
            self._step("ask", "ASK", f"확인 못 한 모델 추측을 물음: {prompt}")
            self.question = self._new_q(
                "plan", prompt, text=text, plan=r["guess"], check=False, lat=lat, guess=True
            )
            self._ask(prompt)
            self._event(text, "ASK", lat, asked=1)
            return
        if r["v"] == "ASK" and r.get("guess_why"):
            gp, why = r["guess_why"]
            st = (gp.get("steps") or [{}])[0]
            name = _piece_name((st.get("args") or {}).get("object_id") or st.get("object_id"))
            say = f"{name}{'이요' if _has_batchim(name) else '요'}? {why}".strip()
            self._step("ask", "ASK", f"짐작은 했지만 작업대 상태로 막힘: {say}")
            self._ask(say)
            self._event(text, "ASK", lat, asked=1)
            return
        if r["v"] == "ASK":
            if (
                plan
                and plan.get("decision") == "ask"
                and (r["msg"] == "어떤 걸 드릴까요?" or _TARGET_ASK.search(r["msg"] or ""))
            ):
                self.question = self._new_q("target", r["msg"], text=text, lat=lat)
                self._ask(r["msg"])
            else:
                # 이미 "…주세요" 로 부탁하는 질문이면 "다시 말해 주세요" 를 또 붙이지 않는다
                msg = (r["msg"] or "").strip()
                if re.search(r"주세요[.!]?$", msg):
                    self._ask(msg if msg.endswith((".", "!")) else msg + ".")
                else:
                    self._ask(f"{msg} 다시 말해 주세요.")
            self._event(text, "ASK", lat, asked=1)
            return
        if plan.get("system") == "stop":  # 계획기를 거쳐 온 정지 말도 묻지 않고 바로
            self.stop("plan", heard=text)
            return
        if plan.get("system") == "step_done":
            # 한방 v2 에는 단계 표시가 없다. 시연에서 "다 했어" · "다음" 에 알맞게 대답만 한다
            self._say(
                "다음 조각이 필요하면 '써스데이, 빨간 조각 줘' 처럼 말씀해 주세요."
                if "다음" in text
                else "수고하셨어요! 더 필요한 게 있으면 말씀해 주세요."
            )
            self._event(text, "OK", lat)
            return
        skills = [x.get("skill") for x in plan.get("steps") or []]
        if "optimize_layout" in skills and len(skills) > 1:  # 정리 뒤 단계가 사라지지 않게 (#16)
            self._ask("정리는 따로 말해 주세요.")
            self._event(text, "ASK", lat, asked=1)
            return
        if is_layout_plan(plan):
            self._run_layout(text, lat)
            return
        if self.parts.world_state() is None and self._transient_unknown() is None:
            # 칸 상태를 모르고 기다려도 알 수 없으면(보기 부품 없음 · 꺼짐) 바로 보류를 알린다.
            # 잠깐 모르는 것(첫 화면 전 · 팔이 막 움직임)은 실행 직전에 기다린다 (R4)
            self._hold(
                {"text": text, "lat": lat},
                0,
                "작업대 칸 상태를 아직 몰라요.",
                words="잠시 뒤 다시 요청해 주세요.",
            )
            return
        kw = {} if seq0 is None else {"stop_seq": seq0}  # 말을 들은 뒤 정지가 있었는지 본다
        # 이 말의 세대 · 검사한 조각 자리 — 쉬는 자세로 접는 중에 들은 일인지 보려고 (R4 재검토)
        kw.update(heard_gen=self.gen, src0=r.get("src0"))
        if not self.cfg.confirm_commands:  # D-18: 사람이 시킨 일은 Gate 통과 뒤 바로 실행
            q = self._new_q(
                "plan", "", text=text, plan=plan, check=r.get("check", True), lat=lat, **kw
            )
            q["announce_start"] = True
            self.t_active = self.clock()
            self._start_skills(q, 0)  # 지금 작업대로 Gate · 손 · 단계를 다시 본다
            return
        prompt = f"{_spoken(plan)}. 괜찮으세요?"
        self.question = self._new_q(
            "plan", prompt, text=text, plan=plan, check=r.get("check", True), lat=lat, **kw
        )
        self._ask(prompt)

    # ---------- 실행 ----------
    def _hand_fresh(self) -> bool:
        """손 감지가 최근에 실제로 돌았는가 (위 카메라 · 손 모델이 있어야 eyes 가 불림)."""
        age = self.clock() - self.hand_at
        # 시계가 거꾸로 가면(음수) 신선하다고 믿지 않는다. 0.5초는 두 시계의 작은 어긋남 몫
        return -0.5 <= age <= self.cfg.hand_fresh_s

    def _hold(self, p: dict, asked: int, why: str, *, words: str | None = None) -> None:
        p["held"] = why  # 맡긴 정리가 시작 못 한 까닭으로 쓴다
        self._step("act", "HOLD", f"실행 안 함: {why}")
        if p.get("todo") or (isinstance(p.get("errand"), er.Errand) and p["errand"].auto):
            return  # 켤 때 접기 · 이어 접기 · 자동 정리: 로봇이 먼저 하는 일 — 조금 뒤 다시 본다
        self._event(p["text"], "FAILED", dict(p["lat"], motion=None), asked)
        self._say(words or f"지금은 못 움직여요. {why}", "HOLD")

    def _execute(self, q: dict, asked: int) -> None:
        """'응': 정리 제안이면 다시 계산 · 검사, 그다음 실행."""
        self.t_active = self.clock()
        self.question = None
        if q.get("layout") and not self._recheck_layout(q):
            return
        self._start_skills(q, asked)

    def _start_skills(self, p: dict, asked: int) -> None:
        """Plan 단계를 hub 작업 스레드에서 실행 (v1 _start_skills, #180)."""
        if self.fin.on and not p.get("rest"):
            self._hold(p, asked, BUSY_SAY)
            return
        e = p.get("errand")
        if isinstance(e, er.Errand) and not self._errand_live(e):
            # 기다렸다 시작하는 사이(_wait_then) 맡김이 끝났다 (유효 시간 · 정지 · 새 말)
            self._step("act", "HOLD", f"맡긴 정리가 끝나 시작하지 않음 ({e.ended})")
            return
        if p.get("stop_seq") is not None and p["stop_seq"] != self._stop_seq():
            self._hold(p, asked, "질문한 뒤 정지가 눌렸어요. 필요하면 다시 말해 주세요.")
            return
        job = self.job
        if job is not None:
            if not job["m"]["done"]:
                if self._own_job(job) and not p.get("after_rest"):
                    # 쉬는 자세로 접는 중 · 자동 정리 중 (로봇이 먼저 함) — 거절하지 않고 끝난 뒤
                    # 시작. 접기면 지금 집을 조각 자리를 적어 두고 다 접은 뒤 같은 조각인지 본다
                    # (Codex P2). 정리는 로봇이 조각을 옮기므로 자리 대신 Gate 로만 다시 본다
                    src = self._plan_sources(p) if job["p"].get("rest") else None
                    nxt = dict(p, after_rest=True, rest_src=src)
                    self._after_rest(
                        job,
                        lambda: self._start_skills(nxt, asked),
                        lambda why: self._hold(nxt, asked, why),
                    )
                    return
                self._hold(p, asked, "앞 실행이 아직 도는 중이에요.")
                return
            self._finish_skills()  # 끝났지만 아직 기록 안 한 앞 실행을 먼저 기록
        fail = self.rest_fail_gen
        if (
            not asked
            and fail is not None
            and p.get("heard_gen") is not None
            and p["heard_gen"] <= fail
        ):
            # 쉬는 자세로 접는 중에 들은 일인데 접기가 못 끝났다 — 계획이 늦게 나와 기다리기
            # (_after_rest) 를 거치지 않았어도 시작하지 않는다 (Codex R4 재검토 F10)
            self._hold(p, asked, "팔을 다 접지 못해서 시작하지 않았어요. 다시 말해 주세요.")
            return
        if self.hub.estop:
            self._step("act", "ESTOP", "비상 정지 — 실행 안 함")
            self._event(p["text"], "ESTOP", dict(p["lat"], motion=None), asked)
            self._say("정지 상태라 움직이지 않아요. 화면에서 정지를 풀어 주세요.", "ESTOP")
            return
        # 손 감지 · 작업대 보기가 잠깐 결과를 못 냈으면(켠 직후 · 팔이 막 움직임) 거절하지 않고
        # 기다렸다가 이 검사를 처음부터 다시 한다 (R4). 한 번 기다린 뒤에도 모르면 아래에서 보류
        if not p.get("waited"):
            what = self._transient_unknown()
            if what is not None:
                self._wait_then(what, lambda: self._start_skills(dict(p, waited=True), asked))
                return
        why = self._calib_block()
        if why is not None:  # 정면 카메라가 분명히 틀어짐 (결정 2-3)
            self._hold(p, asked, why)
            return
        # 손 감지 없이 · 마지막 손 감지에 위험한 손이 있으면 시작하지 않는다 (안전 2 · 3, D-20)
        why = self._hand_block()
        if why is not None:
            self._hold(p, asked, self._waited_words(p) + why)
            return
        # World State 를 읽기 전에 막힌 팔을 적어 둔다. 읽은 뒤 들어온 손은 Skill 이 모르므로
        # 시작 직전(guard)에 새로 막힌 팔이 생겼으면 시작하지 않는다 (Codex F2)
        known = self._known_danger()
        if p.get("standby"):  # 대기 자세로 옮기기 — Gate 없이 묻던 팔들만
            self._start_standby(p, asked, known)
            return
        if p.get("fold"):  # 접힌 자세로 — 대기 자세와 같은 길 (팔들을 같이)
            self._start_fold(p, asked, known)
            return
        ws = self.parts.world_state()
        if ws is None:
            self._hold(
                p,
                asked,
                self._waited_words(p) + "작업대 칸 상태를 아직 몰라요.",
                words="잠시 뒤 다시 요청해 주세요.",
            )
            return
        if p.get("still") is not None and not (
            isinstance(ws, dict) and er.same_table(p["still"], er.snapshot(ws))
        ):
            # 맡긴 정리: 멈춘 것을 본 뒤 새로 읽은 작업대가 움직였다 — 말없이 다시 본다
            # (R-errand 2 F6)
            p["held"] = "작업대가 다시 움직임"
            self._step("act", "HOLD", "맡긴 정리: 시작 직전 작업대가 움직여 다시 봄")
            return
        # 확인을 기다리는 사이 작업대가 바뀌었을 수 있다 → 지금 World State 로 다시 검사 (안전 1)
        g = self._gate(p["text"], p["plan"], p.get("check", True), ws)
        if g["v"] != "OK":
            self._hold(p, asked, f"지금 작업대로 다시 검사했더니 {g['v']}: {g.get('msg', '')}")
            return
        checked = g.get("checked")
        held = self._held_by_assembly(checked)
        if held:  # 확인을 기다리는 사이 조립 흐름이 그 조각을 집어 들었다 (시나리오 A3)
            self._hold(p, asked, held)
            return
        if checked is None:  # 공통 Gate 가 World State 로 검사한 계획이 없으면 실행 안 함
            self._hold(p, asked, "지금 작업대로 검사하지 않은 계획이에요. 다시 말해 주세요.")
            return
        if _step_sig(p["plan"].get("steps")) != _step_sig(checked["steps"]):
            # 확인한 동작(물건 · 칸)과 지금 다시 검사한 동작이 다르면 그대로 실행하지 않는다
            self._hold(p, asked, "작업대가 바뀌어 동작이 달라졌어요. 다시 말해 주세요.")
            return
        if p.get("src") is not None and not _same_sources(p["src"], _sources(checked["steps"], ws)):
            # 이어 가기 · 다시 집기: 처음 확인한 조각이 아닌 같은 종류 조각을 집지 않게
            # (R-resume F4 · R-errand F8)
            why = (
                "놓친 조각 자리가 바뀌어 다시 집지 않았어요. 다시 말해 주세요."
                if p.get("regrasp")
                else "멈춘 사이 조각 자리가 바뀌어 이어 가지 않았어요. 다시 말해 주세요."
            )
            self._hold(p, asked, why)
            return
        if p.get("rest_src") is not None and not _same_sources(
            p["rest_src"], _sources(checked["steps"], ws)
        ):
            # 접기를 기다리는 사이 처음 말한 조각이 아닌 같은 종류 조각을 집지 않게 (Codex P2).
            # 접기 전 자리를 알 수 없었으면([]) 같은 조각인지 모르므로 하지 않는다 (재검토 F11)
            why = (
                "팔을 접기 전 조각 자리를 확인하지 못해 하지 않았어요. 다시 말해 주세요."
                if p["rest_src"] == []
                else "팔을 접는 사이 조각 자리가 바뀌어 하지 않았어요. 다시 말해 주세요."
            )
            self._hold(p, asked, why)
            return
        steps = list(checked["steps"])
        run_steps = self.parts.run_steps
        blocked: list[str] = []
        # 쉬는 팔만 잡는다 (D-20) — 조립이 쥐고 기다리는 팔 · 손 때문에 세운 팔 · 다른 작업 팔 빼고
        free = set(self.hub.follower_ids()) - self.hub.busy_arms() - set(self.hub.arm_stops)
        if self.assembly is not None:
            free -= self.assembly.holding_arms()
        if not free:
            self._hold(p, asked, "쓸 수 있는 팔이 없어요 (다른 동작 · 정지 중).")
            return

        guard = self._start_guard(p, known, blocked)
        started, m = self.hub.start_job(
            f"v2: {p['text']}",
            # 접힌 자세 · 범위 밖 팔이 맡게 되면 그 팔을 먼저 펴고 그 단계를 다시 한다 (R3)
            self._unfold_first(steps, ws, run_steps, p),
            pick=self.hub.skill_arms,
            heartbeat_s=self.cfg.heartbeat_s,
            guard=guard,
            arms=free,
        )
        self._job_started(p, asked, steps, started, m, blocked)
        if self.job is not None and self.job["m"] is m:
            job = self.job
            job["ws"] = ws  # 이어 가기가 집을 조각 자리를 보려고
            if p.get("announce_start"):
                self._say(
                    f"{_spoken(checked)}.",
                    "EXECUTE",
                    current=lambda: (
                        self.job is job
                        and not m["done"]
                        and not job.get("stopped")
                        and self._stop_seq() == job["seq"]
                        and not self.hub.estop
                    ),
                )

    def _start_guard(self, p: dict, known: set, blocked: list[str]) -> Callable[[], str | None]:
        def guard() -> str | None:
            # World State 를 다시 읽고 검사하는 사이 손이 들어왔을 수 있다 →
            # hub 가 자리 잡기와 같은 잠금 안에서 마지막으로 다시 본다 (안전 2 · 3)
            if p.get("rest") and (self.closing or not self._torque_all_on()):
                # 로봇이 먼저 하는 접기: 버스를 읽는 토크 확인을 손 확인보다 먼저 — 읽는 사이
                # 들어온 손도 아래에서 본다 (Codex R4 재검토 F8). hub 잠금 안이라 확인한 뒤
                # 토크를 끄는 조작(set_torque)이 끼어들 수 없다 (P1-1)
                blocked.append("토크가 꺼진 팔이 있거나 끄는 중이라 팔을 접지 않았어요.")
            elif p.get("stop_seq") is not None and p["stop_seq"] != self._stop_seq():
                blocked.append("질문한 뒤 정지가 눌렸어요. 필요하면 다시 말해 주세요.")
            elif isinstance(p.get("errand"), er.Errand) and (
                why := self._errand_stale(p["errand"])
            ):
                # 마지막 검사 사이 유효 시간이 지났거나 앱을 끄기 시작함 (R-errand 2 F5 · F12)
                blocked.append(why)
            elif (why := self._calib_block()) is not None:
                blocked.append(why)
            elif (why := self._hand_block()) is not None:
                blocked.append(why)
            elif p.get("todo"):
                # 켤 때 접기는 손이 보여도 간다 (12/11 결정) — 그 팔 가까이 손일 때만 기다린다
                if self._danger_to(p["fold"]):
                    blocked.append("팔 가까이 손이 보여서 접기를 기다려요.")
            elif not self._known_danger() <= known:
                blocked.append("작업대를 읽은 뒤 손이 들어왔어요. 다시 말해 주세요.")
            elif p.get("resumed") and self._known_danger():
                # 묻지 않고 이어 가는 일은 위험한 손이 하나라도 보이면 시작하지 않는다 (F13).
                # hub 잠금 안이라 eyes 가 두뇌 잠금을 기다리며 막 적은 손도 여기서 본다.
                blocked.append("이어 가려는데 손이 다시 보여요. 필요하면 다시 말해 주세요.")
            elif p.get("rest") and self._known_danger():
                # 로봇이 먼저 하는 접기도 같다 — 다른 팔 가까이 손이어도 시작하지 않는다 (Codex P1)
                blocked.append("손이 보여서 팔을 접지 않았어요.")
            elif p.get("regrasp") and self.closing:
                blocked.append("앱을 끄는 중이라 다시 집지 않아요.")
            elif p.get("errand") and not self._torque_all_on():
                # 토크가 꺼진 팔도 목표를 받으면 켜진다 — 사람이 팔을 받치고 있을 수 있다 (N2)
                blocked.append("토크가 꺼진 팔이 있어서 정리를 시작하지 않아요.")
            elif p.get("errand") and self._known_danger():
                # 맡긴 정리는 로봇 구역 전체가 빌 때만 (A14). eyes 는 두뇌 잠금 없이 손을 적으므로
                # 계산하는 사이 들어온 손도 여기서 본다 (R-errand F7)
                blocked.append("로봇 구역에 손이 보여서 정리를 기다려요.")
            return blocked[-1] if blocked else None

        return guard

    def _job_started(self, p: dict, asked: int, steps, started: str, m, blocked) -> None:
        if started == "BLOCKED":
            self._hold(p, asked, blocked[-1] if blocked else "지금은 시작할 수 없어요.")
            return
        if started != "STARTED":
            why = {"ESTOP": "정지 상태예요.", "ARM_STOPPED": "손 때문에 세운 팔이 있어요."}
            self._hold(p, asked, why.get(started, "다른 동작이 도는 중이에요."))
            return
        if not p.get("rest"):
            # 새 일을 시작했다 — 앞 일 성공으로 센 쉬는 자세 셈은 버린다. 이 일이 잘 끝나야
            # 다시 센다 (실패한 뒤 저절로 접지 않게, Codex P1)
            self.rest_since = None
            self.rest_pending = None
            self.fold_todo = None  # 시킨 일 먼저 — 잘 끝나면 어차피 접는다
        self.job = {
            "m": m,
            "p": p,
            "asked": asked,
            "steps": steps,
            "t0": self.clock(),
            "gen": self.gen,  # 이어 가기: 시작한 뒤 새 말 · ■ 정지가 있었는지 (R-resume F1)
            "seq": self._stop_seq(),
        }
        self._step("act", "EXECUTE", f"실행 시작: 단계 {len(steps)}개 (■ 정지로 언제든 멈춤)")

    def _finish_skills(self) -> None:
        """끝난 실행의 단계별 결과를 기록하고 결과를 말한다."""
        job, self.job = self.job, None
        m, p, asked = job["m"], job["p"], job["asked"]
        statuses, whys = [], []
        for step, r in zip(job["steps"], m["out"] or [], strict=False):
            args = step.get("args") or {
                k: step.get(k) for k in ("object_id", "slot_id") if step.get(k)
            }
            status = "ESTOP" if r.failure_code == "ESTOP" else r.status
            unfolded = (r.observations or {}).get("unfolded")
            if unfolded:  # 접힌 팔을 먼저 편 뒤 이 단계를 했다 (R3)
                names = ", ".join(_arm_name(a) for a in unfolded)
                self._step("act", "EXECUTE", f"펴기: {names}을 준비 자세로 편 뒤 이 단계를 함")
            self._note_moved(step["skill"], args.get("object_id"), r)
            statuses.append(status)
            why = _skill_why(r, step.get("skill"))
            whys.append(why)
            msg = (
                "Skill 구현 전"
                if status == "UNAVAILABLE"
                else f"{status} (OUT_OF_REACH · 실행하지 않음: {why})"
                if _human_todo(r)
                else f"{status} ({why})"
                if why
                else status
            )
            ms = None if status == "UNAVAILABLE" else int((r.finished_at - r.started_at) * 1000)
            self._step(
                "act",
                "EXECUTE" if status == "SUCCESS" else "HOLD",
                f"실행: {step['skill']}({json.dumps(args, ensure_ascii=False)}) → {msg}",
                ms,
            )
        if m["error"]:
            self._step("act", "HOLD", f"실행 오류: {m['error']}")
            statuses.append("FAILED")
            whys.append(m["error"])
        if m.get("lost"):  # 화면 소식이 끊겨 감시 스레드가 팔을 세움 (안전 5)
            self._step("act", "ESTOP", "화면 연결이 끊겨 팔 정지 (사람이 확인 후 '정지 풀기')")
        # 정지 · 소식 끊김이 걸린 실행. 팔 하나 정지("arm")는 단계 결과로 본다 — 다른 팔로 끝난
        # 단계는 성공이고, 세운 팔의 단계 · 뒤 단계는 ESTOP · HOLD 로 남는다
        aborted = bool(m.get("lost") or job.get("stopped") not in (None, "arm"))
        ok = bool(statuses) and all(s == "SUCCESS" for s in statuses) and not aborted
        lat = dict(p["lat"], motion=m["ms"] if statuses and statuses[0] == "SUCCESS" else None)
        res = "OK" if ok else statuses[-1] if statuses else "FAILED"
        if aborted and res == "SUCCESS":  # 정지 뒤에 끝난 단계가 성공을 돌려줘도 결과는 정지다
            res = "ESTOP"
        if not ok and (m.get("res") == "ESTOP" or "ESTOP" in statuses) and self.hub.estop:
            # 앞 팔의 정지가 실패해 ■ 정지로 올라갔는데 뒤 팔은 끝났어도 결과는 정지다 — 멀티탭
            # 경고를 빠뜨리지 않게 (hub.start_job · 두 팔 대기 · 접기, Codex 4차 NEW-2)
            res = "ESTOP"
        self._step("say", "DONE" if ok else "HOLD", f"결과: {res}")
        self._event(
            p["text"], res if res in ("OK", "ESTOP", "UNAVAILABLE") else "FAILED", lat, asked
        )
        was_blocked = self.tidy.blocked
        if not ok and not p.get("errand"):
            self.tidy.blocked = True  # 일이 못 끝났다 — 자동 정리가 먼저 나서지 않게
        if not ok and not p.get("rest"):
            self.fold_after = False  # 앞 일이 못 끝났다 — "하고 접어" 는 하지 않는다
        if p.get("rest") and not ok:
            self.rest_fail_gen = self.gen  # 이 접기 중에 들은 일은 시작하지 않는다 (재검토 F10)
        if ok:
            if p.get("errand"):  # 맡긴 정리: 사람이 없으니 말하지 않고 적어 둔다 (F1)
                self._errand_result(job, None)
            elif not p.get("rest"):  # 쉬는 자세로 접기는 시작할 때 말했다
                gen, seq = self.gen, self._stop_seq()
                self._talk(
                    "다 했어요.",
                    current=lambda: (
                        self.job is None and self.gen == gen and self._stop_seq() == seq
                    ),
                )
            if p.get("plan") and not p.get("errand"):
                self.tidy.job_ok()
            if not p.get("fold"):
                # 잘 끝남 — 조용하면 rest_fold_s 뒤 접힌 자세로 (R5). 정지 번호는 이 일을 시작한
                # 때 것 — 끝난 뒤 tick 이 거두기 전에 정지 · 풀기가 있었으면 접지 않게 (Codex P1)
                self._rest_due(job.get("seq"))
        elif (
            (job.get("stopped") == "arm" or (job.get("stopped") is None and self._hand_hits(job)))
            and not m.get("lost")
            and not self.hub.estop
        ):
            if self._keep_resume(job, statuses):
                self._talk("손 때문에 멈췄어요. 비키면 이어 할게요.")
            elif self._keep_fold(job, statuses):
                self.tidy.blocked = was_blocked  # 곧 이어 접는다
                self._talk("손 때문에 멈췄어요. 비키면 이어 접을게요.")
            elif p.get("errand"):
                # 맡긴 정리: 손이 빠지면 지금 작업대로 다시 계산해 이어 간다 (12/10 사용자 결정).
                # 조각을 쥔 채 멈췄을 수 있으면 더 하지 않고 바로 알린다 (집게를 열면 떨어뜨린다)
                outs = m.get("out") or []
                if _errand_may_hold(outs[-1] if outs else None):
                    self._errand_result(job, "팔이 쥔 채 멈춤")
                    p["errand"].end("held")
                    self._say_errand(p["errand"])
                elif p["errand"].ended is not None:
                    # 그사이 새 말 · 정지로 끝난 맡김 — 이어 가지 않고 보고에 넣는다 (R-errand 3 F9)
                    self._errand_result(job, "손 때문에 멈춤")
                else:
                    self._talk("손 때문에 멈췄어요. 비키면 이어 정리할게요.")
            else:
                self._talk("손 때문에 멈췄어요. 다시 말해 주세요.")
        elif job.get("stopped") == "finish" and not m.get("lost") and not self.hub.estop:
            pass  # [종료] 로 멈춤 — 종료가 이미 말했고 이어서 놓고 접는다
        elif res == "ESTOP" or m.get("lost") or job.get("stopped"):
            # 화면 소식이 끊겨 감시 스레드가 세운 정지도 실패한 팔이 있으면 멀티탭 경고
            failed = self.hub.stop_failed
            if m.get("lost"):  # 감시 스레드가 작업에 붙여 둔 정지 결과 (그사이 풀려도 남음)
                failed = m.get("stop_failed") or {}
            if m.get("lost") and m.get("stop_unknown"):  # 정지가 제때 끝나지 않음
                self._talk("팔 정지 결과를 확인하지 못했어요. 멀티탭을 꺼 주세요.")
            else:
                ok_text = "팔을 멈췄어요. 확인한 뒤 화면에서 정지를 풀어 주세요."
                self._talk(self._stopped_words(ok_text, failed))
            if p.get("errand"):
                self._errand_result(job, "멈춤")
                p["errand"].end("stopped")
        elif res == "UNAVAILABLE":
            self._talk("그 동작은 아직 만들어지지 않았어요.")
            if p.get("errand"):
                self._errand_result(job, "그 동작은 아직 만들어지지 않음")
        elif _missed(m) and not self._latch_missed(m):
            # 팔 하나 세우기가 실패 — 모든 팔을 세운다 (interfaces 단일 팔 정지 실패, R-errand F4)
            failed = self.hub.stop_all()
            name = self._missed_name(job)
            ok_text = (
                f"{name} 놓쳤는데 그 팔만 세우지 못해서 모든 팔을 멈췄어요. "
                "확인한 뒤 화면에서 정지를 풀어 주세요."
            )
            self._talk(self._stopped_words(ok_text, failed))
            if p.get("errand"):
                self._errand_result(job, "놓침 · 팔을 세우지 못함")
                p["errand"].end("stopped")
        elif self._regrasp_due(job, m):
            name = self._missed_name(job)
            self._talk(f"{name} 놓쳤어요. 다시 집을게요.")
        elif _missed(m) and p.get("regrasp"):
            self._talk(f"{self._missed_name(job)} 두 번 놓쳤어요. 칸을 봐 주세요.")
        else:
            why = next((w for w in reversed(whys) if w), res)
            if p.get("errand"):
                self._errand_result(job, why)  # 그 조각만 빼고 다음 조각으로 (A16)
                if _grasp_unknown(m):  # 빈 집게인지 모름 — 쥐었을 수 있어 더 하지 않는다
                    p["errand"].end("held")
                    self._say_errand(p["errand"])
            else:
                last = (m["out"] or [None])[-1]
                if last is not None and (last.observations or {}).get("world_view_missing"):
                    self._talk("잠시 뒤 다시 요청해 주세요.")
                else:
                    self._talk(f"끝내지 못했어요. {code_words(why)}")

    # ---------- 손 정지 뒤 이어 가기 (12/08) ----------
    def _hand_hits(self, job: dict) -> dict[str, tuple[bool, float]]:
        """이 작업이 도는 동안 손 때문에 세운 그 작업의 팔 {팔: (이어 가도 되는지, 세운 시각)}."""
        mine = job["m"].get("arms")
        return {
            a: c
            for a, c in self.arm_cause.items()
            if c[1] >= job["t0"] and (mine is None or a in mine)
        }

    def _keep_resume(self, job: dict, statuses: list[str]) -> bool:
        """손 때문에 팔 하나가 멈춰 못 끝낸 명령의 남은 단계를 기억한다. 기억했으면 True.

        - 로봇 구역 손으로 그 작업의 팔 하나만 세운 경우만 (전달 칸 손 · 두 팔 정지는 아님, F3).
        - 작업을 시작한 뒤 새 말 · ■ 정지가 있었으면 안 한다 (F1).
        - 로봇 계획(Gate 거친 단계) · 대기 자세 · 접기만. 정리 제안(layout)은 뺀다 (다시 계산 필요).
        - 남은 단계 = 처음으로 성공하지 못한 단계부터 (앞에서 끝난 단계는 다시 하지 않는다).
          그 단계가 정지(ESTOP)로 끝났고 집게를 닫기 전에 멈췄을 때만 (F12).
          대기 자세 · 접기는 아직 도착하지 못한 팔만 (F7).
        - 시간은 팔을 세운 때부터 잰다 (F9). 한 명령은 RESUME_MAX 번까지.
        """
        p = job["p"]
        n = int(p.get("resumed", 0))
        if n >= RESUME_MAX or p.get("layout") or p.get("rest") or p.get("errand"):
            # 맡긴 정리도 뺀다 — 유효 시간 · 지금 작업대로 다시 계산하는 길로 (R-errand F5)
            # 쉬는 자세로 접기(로봇이 먼저 함)는 손에 멈췄으면 다시 하지 않는다 (Codex P1)
            return False
        if job.get("gen") != self.gen or job.get("seq") != self._stop_seq():
            return False
        hits = self._hand_hits(job)
        if len(hits) != 1:
            return False
        ((arm, (ok, t_stop)),) = hits.items()
        if not ok:
            return False
        kind = "standby" if p.get("standby") else "fold" if p.get("fold") else None
        if kind:
            arms = p[kind] if isinstance(p[kind], tuple) else (p[kind],)
            left = tuple(
                a for a, st in zip(arms, statuses, strict=False) if st != "SUCCESS"
            ) + tuple(arms[len(statuses) :])
            # 같이 가던 팔은 그 팔이 멈춰서 같이 멈춘 것만 (F16). 그 팔도 손이 비키면 저절로 풀린다
            # (_start_pose 가 hub.arm_stops 에 적음, 12/13) — 그래서 둘 다 이어 간다
            outs = job["m"].get("out") or []
            halted = {(r.observations or {}).get("arm") for r in outs if _halted(r)}
            if arm not in left or not set(left) <= {arm} | halted or _own_trouble(job["m"], left):
                return False
            nxt = dict(p, **{kind: left})
        else:
            steps = list((p.get("plan") or {}).get("steps") or [])
            i = next((k for k, st in enumerate(statuses) if st != "SUCCESS"), len(statuses))
            if not steps or i >= len(steps) or i >= len(statuses):
                return False
            # 멈춘 단계가 정지(ESTOP)로 끝났고 집게를 닫기 전에 멈췄을 때만 (F12).
            # 다른 실패(못 잡음 등)를 조용히 다시 하지 않고, 쥔 조각을 떨어뜨리지 않게.
            outs = job["m"].get("out") or []
            if statuses[i] != "ESTOP" or _maybe_holding(outs[i] if i < len(outs) else None):
                return False
            src = _sources(job["steps"][i:], job.get("ws"))
            if src is None:
                return False
            nxt = dict(p, plan=dict(p["plan"], steps=steps[i:]), src=src)
        nxt["resumed"] = n + 1
        self.resume = {
            "p": nxt,
            "asked": job["asked"],
            "t": t_stop,
            "arm": arm,
            "gen": job["gen"],
            "stop_seq": job["seq"],
        }
        return True

    def _try_resume(self) -> None:
        """손이 비켜 멈춘 팔이 저절로 풀렸으면 기억한 명령을 묻지 않고 이어 간다 (12/08 결정).

        버림: 그사이 새 말 · ■ 정지 · 다른 질문 · RESUME_WINDOW_S 지남 · 화면에서 풀기 (F5).
        기다림: 아직 멈춘 팔 · 도는 작업 · 화면 신호 끊김 (F2) · 작업대를 아직 모름 (F6) ·
        손이 비킨 뒤 찍은 작업대 화면이 아직 없음 (F11).
        이어 갈 때도 _start_skills 가 지금 작업대로 다시 검사한다 (Gate · 손 · 단계 · 조각 자리).
        두뇌 잠금 안에서 부른다.
        """
        r = self.resume
        if r is None:
            return
        arm = r["arm"]
        if (
            r["gen"] != self.gen
            or r["stop_seq"] != self._stop_seq()
            or self.hub.estop
            or self.question is not None
        ):
            self.resume = None  # 사람이 새로 한 일이 있다 — 그 일이 이미 말해졌다
            return
        if self.clock() - r["t"] > RESUME_WINDOW_S:
            self.resume = None  # "이어서 할게요" 라고 했으니 그만둔 것도 말한다
            self._talk("하던 일은 그만둘게요.")
            return
        if self.hub.arm_stops or self.job is not None or self.hub.busy():
            return  # 아직 멈춘 팔이 있거나 작업이 도는 중 — 다음에 다시 본다
        if self.auto_freed.get(arm, float("-inf")) < r["t"]:
            self.resume = None  # 손이 비켜 풀린 게 아니다 (화면에서 풀기) → 이어 가지 않음
            return
        hs, beat = self.cfg.heartbeat_s, getattr(self.hub, "last_beat", None)
        if hs and (beat is None or time.time() - beat > hs):
            return  # 화면이 끊겼다 — 다시 이어지면 본다 (시간이 지나면 버림)
        ws = self.parts.world_state()
        if ws is None or (isinstance(ws, dict) and ws.get("valid") is False):
            return  # 멈춘 뒤 작업대를 아직 못 봤다 — 새 화면을 기다린다
        # 손이 비킨 뒤에 찍은 화면이어야 한다 (F11). 손이 로봇 구역에 있던 때 화면에는 그 손이
        # 옮기거나 바꾼 조각이 안 보인다. 화면 시각(timestamp)과 두뇌 시계는 둘 다 time.time()
        # (runtime 이 clock 을 따로 주지 않는다). 시각을 모르면 기다린다 (시간이 지나면 버림).
        if r.get("dirty") and r.get("clear_t") is None:
            return  # 기다리는 사이 손이 다시 들어왔다 — 다시 비킬 때까지 (F13)
        clear = max(self.auto_freed[arm], r.get("clear_t") or float("-inf"))
        ts = ws.get("timestamp") if isinstance(ws, dict) else None
        if not isinstance(ts, (int, float)) or ts <= clear:
            return
        if self._known_danger():
            # eyes 는 hand_seen 을 두뇌 잠금 없이 먼저 적는다. 작업대를 읽는 사이 손이 다시
            # 들어왔는데 _watch_resume 이 이 잠금을 기다리는 중일 수 있다 → 여기서도 본다 (F13)
            r["dirty"], r["clear_t"], r["clear_n"] = True, None, 0  # dirty 먼저
            return
        self.resume = None
        # 작업을 시작할 때의 정지 횟수를 그대로 넘긴다 (지금 값으로 새로 찍지 않는다, F14).
        # 위에서 본 뒤 작업대를 읽는 사이 ■ 정지 · 풀기가 끝나도 _start_skills 가 막는다.
        p = dict(r["p"], stop_seq=r["stop_seq"])
        self.t_active = self.clock()
        self._step("act", "EXECUTE", f"손이 비켜서 이어서 해요 ({r['p']['resumed']}번째)")
        self._talk("손이 비켜서 하던 것을 이어서 할게요.")
        self._start_skills(p, r["asked"])

    # ---------- 놓친 집기 한 번 더 (시나리오 A8) ----------
    def _regrasp_due(self, job: dict, m: dict) -> bool:
        """말로 시킨 한 단계 집기에서 집게가 빈 채 닫혔으면(MISSED) 다시 집기를 기억한다.

        한 단계 계획만 (앞 단계를 다시 하지 않게). 대기 · 접기 · 정리 제안 · 이어 가기 중인 일 ·
        이미 다시 집은 일은 하지 않는다. 정지 · 손 정지는 _finish_skills 앞 갈래가 먼저 맡는다.
        """
        p = job["p"]
        steps = job["steps"]
        src = _sources(steps, job.get("ws"))  # 놓친 조각 자리 — 다시 집을 때 같은 조각인지 본다
        if (
            src is None
            or any(x is None or x[1] is None for x in src)  # 자리를 모르면 같은 조각인지 모름
            or len(steps) != 1
            or steps[0].get("skill") not in ("hand_over", "pick_place")
            or not _missed(m)
            or any(
                p.get(k)
                for k in ("rest", "fold", "standby", "layout", "regrasp", "resumed", "errand")
            )
        ):
            return False
        self.regrasp = {
            "p": dict(p, regrasp=1, src=src),
            "asked": job["asked"],
            "t": self.clock(),
            "gen": job["gen"],
            "stop_seq": job["seq"],
        }
        return True

    def _latch_missed(self, m: dict) -> bool:
        """놓친 팔은 Skill 이 그 자리에 세웠다 (arm.stop). 팔 하나 정지로 hub 에 알려 로봇 구역
        손이 없으면 두뇌가 저절로 풀게 한다 (조립 흐름 assembly._finished 와 같음).
        못 알렸으면 False."""
        arm = ((m.get("out") or [None])[-1].observations or {}).get("arm")
        return bool(arm) and self.hub.stop_arm(arm, "집기 실패 — 다시 집기 전")

    def _missed_name(self, job: dict) -> str:
        """놓친 조각 이름 + 을/를 ("T 조각을")."""
        a = job["steps"][0].get("args") or {}
        oid = a.get("object_id") or job["steps"][0].get("object_id") or ""
        name = sg.display_names().get(_piece(oid), "조각")
        return name + ("을" if sg._has_batchim(name) else "를")

    def _try_regrasp(self) -> None:
        """놓친 뒤 새로 찍힌 작업대 화면이 오면 같은 말을 다시 검사해 한 번 더 집는다.

        버림: 그사이 새 말 · ■ 정지 · 다른 질문. 기다림: 도는 작업 · 멈춘 팔 · 작업대 결과 없음 ·
        놓친 뒤 찍은 화면이 아직 없음. REGRASP_WAIT_S 가 지나면 그만두고 알린다.
        다시 할 때도 _start_skills 가 지금 작업대로 Gate · 손 · 단계를 다시 검사한다.
        잠금 안에서 부른다.
        """
        g = self.regrasp
        if g is None:
            return
        if (
            g["gen"] != self.gen
            or g["stop_seq"] != self._stop_seq()
            or self.hub.estop
            or self.question is not None
            or self.closing  # 앱을 끄는 중 — 로봇이 먼저 움직이지 않는다 (R-errand 3 N1)
        ):
            self.regrasp = None
            return
        if self.clock() - g["t"] > REGRASP_WAIT_S:
            self.regrasp = None
            self._talk("다시 집지 않을게요.")
            return
        if self.hub.arm_stops or self.job is not None or self.hub.busy():
            return
        ws = self.parts.world_state()
        if ws is None or (isinstance(ws, dict) and ws.get("valid") is False):
            return
        ts = ws.get("timestamp") if isinstance(ws, dict) else None
        if not isinstance(ts, (int, float)) or ts <= g["t"]:
            return  # 놓치기 전 화면 — 조각이 밀렸을 수 있다
        self.regrasp = None
        self.t_active = self.clock()
        self._step("act", "EXECUTE", "놓친 조각을 한 번 더 집어요")
        self._start_skills(g["p"], g["asked"])

    # ---------- 맡긴 정리 (시나리오 F1, app/core/errand.py) ----------
    def _arm_errand(self, text: str) -> None:
        """ "다녀올게, 정리해 둬": 묻지 않고 맡는다. 이 말이 확인이다 ("조립 시작" 과 같은 모양).

        팔은 여기서 움직이지 않는다. tick 이 조건을 보고 한 단계씩 시작한다 (_try_errand).
        지금 ■ 정지 번호를 적어 둔다 — 그 뒤 정지가 있었으면 다시 움직이지 않는다 (R-errand F3).
        """
        now = self.clock()
        self.errand = er.Errand(now, now + er.ERRAND_TTL_S, self.gen, seq=self._stop_seq())
        lat = {"asr": None, "plan": None, "gate": None}
        self._step("plan", "PLAN", "맡긴 정리: 로봇 구역 조각을 수납칸에 (묻지 않음, 10분)")
        self._event(text, "OK", lat)
        self._say("알겠어요. 비우시는 동안 로봇 구역 조각을 수납칸에 넣어 둘게요.")

    def _errand_live(self, e: er.Errand) -> bool:
        """맡김이 아직 유효한가. 유효 시간이 지났거나 맡은 뒤 ■ 정지가 있었으면 여기서 끝낸다."""
        if e.ended is not None:
            return False
        if self.clock() > e.until:
            e.end("expired")
            self._step("act", "HOLD", f"{e.title}: 유효 시간(10분) 지남 → 그만")
            return False
        if self.hub.estop or e.seq != self._stop_seq():
            e.end("stopped")
            return False
        return True

    def _errand_stale(self, e: er.Errand) -> str | None:
        """맡긴 정리 단계를 지금 시작하면 안 되는 까닭 (끝남 · 유효 시간 지남 · 앱 끄는 중).

        상태를 바꾸지 않는다 — hub 작업 스레드의 시작 guard 에서도 부른다."""
        if e.ended is not None:
            return "맡긴 정리가 끝났어요."
        if self.clock() > e.until:
            return "맡긴 정리 유효 시간(10분)이 지났어요."
        if self.closing:
            return "앱을 끄는 중이라 정리를 시작하지 않아요."
        off = self._tidy_off(e) if e.auto else None
        return off and f"자동 정리를 다시 세요 ({off})."

    def _tidy_off(self, e: er.Errand) -> str | None:
        """시작한 자동 정리를 그만둘 까닭 (Errand.ended 이름). 말하는 동안 · 조각 사이 · 시작 직전에
        본다. 상태를 바꾸지 않는다 — hub 잠금 안 guard 에서도 부른다."""
        if getattr(self.hub, "touched", 0) != e.touched:
            return "torque"  # 토크를 껐다 켬 · 원격조작 · 다시 연결 — 사람이 집게에 물렸을 수 있다
        if self.side_t >= e.t0:
            return "hand"  # 그사이 로봇 쪽에 손이 다녀갔다 (지금은 없어도) — 5초를 다시 센다
        if not self._screen_on():
            return "screen"
        return None if self._calib_block() is None else "calib"

    def _errand_new_words(self) -> None:
        """맡긴 정리 중이거나 끝나고 아직 말 안 했는데 새 말이 왔다 → 끝내고 결과를 말한다.

        그 맡김의 한 단계가 아직 도는 중(결과를 안 거둠)이면 결과를 거둔 뒤 말한다 (R-errand F9).
        """
        e = self.errand
        if e is None:
            return
        e.end("new_words")
        self.errand = None
        job = self.job
        if job is not None and job["p"].get("errand") is e:
            self.errand_wait = e
        else:
            self._say_errand(e)

    def _errand_busy(self) -> bool:
        """맡긴 정리가 다음 단계를 기다려야 하나 (다른 일 · 질문 · 정지 · 조립 등, 거절 아님)."""
        return bool(
            self.job is not None
            or self.hub.busy()
            or self.question is not None
            or self.thinking is not None
            or self.waiting is not None
            or self.closing
            or self.resume is not None
            or self.regrasp is not None
            or self.hub.arm_stops
            or (
                self.assembly is not None and (self.assembly.active or self.assembly.holding_arms())
            )
        )

    def _try_errand(self) -> None:
        """맡긴 정리의 다음 한 단계 (두뇌 잠금 안, tick 에서).

        기다림 (거절하지 않음): _errand_busy · 손 감지가 신선하지 않음 · 로봇 구역 손 (A14) ·
        작업대가 NUDGE_STABLE 번 같게 보이기 전 (A13, 조각 자리 · 방향까지 비교).
        끝: 유효 시간 지남 · 정지 · 옮길 것 없음. 단계마다 지금 작업대로 다시 계산 · Gate 검사한다.
        """
        e = self.errand
        if e is None or not self._errand_live(e) or self._errand_busy():
            return
        if e.auto:
            why = self._tidy_off(e)
            if why is not None:
                e.end(why)  # 조건이 돌아오면 처음부터 다시 세고 다시 말한다 (torque 는 막힘)
                return
            if not self._tidy_said(e) or self.ear in ("부름 받음", "듣는 중", "생각 중"):
                return  # 말하는 중 · 사람이 말하는 중
        if not self._hand_fresh() or self._known_danger():
            e.reset_seen()  # 손이 빠진 뒤 작업대가 다시 멈춘 것을 본다
            return
        ws = self.parts.world_state()
        if not isinstance(ws, dict) or ws.get("valid") is False:
            e.reset_seen()  # 못 본 판단이 끼면 처음부터 다시 센다 (R-errand F6)
            return
        if e.note_seen(er.snapshot(ws), ws.get("timestamp")) < NUDGE_STABLE:
            return
        still = e.seen["fp"]  # 멈춤 연속의 첫 모양 — 시작 직전 작업대도 이것과 비교 (R-errand 3 F6)
        if self.parts.context()["world_name"] != "soma" or self.parts.layout is None:
            e.end("done")
            return
        try:
            prop = self.parts.layout.propose(er.without(ws, e.out()) if e.auto else ws)
        except ValueError:
            e.end("done")
            return
        if prop.get("preview"):
            return  # 칸 상태를 모름 — 다시 볼 때까지
        step = e.pick(prop)
        if step is None:
            if not prop.get("steps"):  # 빈 수납칸이 모자람 등 — 돌아오면 알린다 (R-errand F10)
                e.note = er.block_note(prop.get("message"))
            e.end("done")
            self._step("act", "DONE", f"{e.title}: 더 옮길 조각 없음")
            return
        piece = er.piece_of(step["object_id"])
        plan = layout_offer_plan(dict(prop, steps=[step]))
        g = self._gate(e.title, plan, False, ws)
        if g["v"] != "OK":
            e.failed[piece] = g.get("msg") or g["v"]
            self._step("gate", "VALIDATE", f"{e.title} {step['object_id']}: {g['v']}", bad=True)
            return
        if not self._torque_all_on():
            # 사람이 토크를 끄고 팔을 다루는 중 — 돌아온 것으로 보고 맡김을 끝낸다 (R-errand 3 N2)
            e.end("torque")
            self._step("act", "HOLD", f"{e.title}: 토크가 꺼진 팔이 있어 그만")
            return
        e.current = piece
        mid = ((ws.get("slots") or {}).get(step["slot_id"]) or {}).get("center_mm")
        e.aim[piece] = None if mid is None else tuple(float(v) for v in mid[:2])
        e.reset_seen()  # 팔이 움직인다 — 다음 단계도 멈춘 작업대를 다시 보고
        self.t_active = self.clock()
        self._step(
            "act", "EXECUTE", f"{e.title}: {step['object_id']} → {step['slot_id']} (한 단계)"
        )
        p = {
            "text": e.title,
            "plan": plan,
            "check": False,
            "lat": {"asr": None, "plan": None, "gate": None},
            "errand": e,  # 이 단계를 시작한 맡김 — 결과는 이 맡김에 적는다 (R-errand F9)
            "stop_seq": e.seq,  # 맡은 뒤 ■ 정지가 있었으면 시작 직전(guard)에도 막는다 (F3)
            "still": still,  # 시작 직전 다시 읽은 작업대도 이 모양이어야 한다 (R-errand 2 F6)
        }
        self._start_skills(p, 0)
        if self.job is not None:
            return
        # 시작하지 못함 (손 · 작업대 움직임 · 기다림 등 대개 잠깐) — 바로 실패로 세지 않고 다시
        # 본다. 같은 조각이 ERRAND_TRIES 번 막히면 이번에 뺀다 (되풀이 막기, R-errand 2 F7)
        e.current = None
        n = e.tries[piece] = e.tries.get(piece, 0) + 1
        if n >= er.ERRAND_TRIES and self.waiting is None:
            e.failed.setdefault(piece, p.get("held") or "시작하지 못함")

    def _errand_result(self, job: dict, why: str | None) -> None:
        """맡긴 정리 한 단계가 끝났다: why 가 None 이면 넣음, 아니면 못 넣음 (다시 안 함).

        결과는 그 단계를 시작한 맡김에 적는다 (그사이 새 말로 끝났어도, R-errand F9).
        """
        e = job["p"].get("errand")
        if not isinstance(e, er.Errand):
            return
        a = job["steps"][0].get("args") or job["steps"][0]
        piece = er.piece_of(a.get("object_id") or "")
        if why is None:
            e.done.append((piece, a.get("slot_id") or ""))
        else:
            e.failed[piece] = why
        e.current = None

    def _errand_report(self) -> None:
        """끝난 맡김의 결과를 한 번 말한다. 새 말 · 정지로 끝났으면 바로, 아니면 사람이 돌아오면
        (손이 보이면). 그 맡김의 단계가 아직 돌면 결과를 거둔 뒤."""
        w = self.errand_wait
        if w is not None and (self.job is None or self.job["p"].get("errand") is not w):
            self._say_errand(w)
        e = self.errand
        if e is None or e.ended is None or self.job is not None:
            return
        if e.ended != "stopped" and not self.hands and not e.auto:
            return
        self._say_errand(e)

    def _say_errand(self, e: er.Errand) -> None:
        if self.errand is e:
            self.errand = None
        if self.errand_wait is e:
            self.errand_wait = None
        if e.reported:
            return
        e.reported = True
        names = sg.display_names()

        def slot(sid: str) -> str:
            return f"칸 {sid[1:]}" if sid[:1] == "S" and sid[1:].isdigit() else sid

        self._step("say", "DONE", f"{e.title} 결과 ({e.ended})")
        # 로봇이 옮겨 본 조각은 그 자리에 있는 동안 저절로 다시 하지 않는다 (놓은 자리가 칸 밖으로
        # 보여도 되풀이하지 않게). 자동 정리를 새 말로 그만뒀으면 남은 조각도 그대로 둔다
        tried = {p for p, _ in e.done} | set(e.failed)
        self.tidy.put_off(tried, "tried", {p: e.aim.get(p) for p, _ in e.done})
        if e.auto and e.ended == "new_words":
            self.tidy.put_off(e.left - tried, "words")
        if e.ended in ("held", "torque", "unsaid") or (e.failed and not e.auto):
            self.tidy.blocked = True
        elif e.done and not e.auto:
            self.tidy.job_ok()  # 맡긴 정리도 시킨 일이다 — 다 잘 끝났다
        words = e.report(lambda p: names.get(p, p), slot)
        if words:
            self._talk(words)

    # ---------- 자동 정리 (auto_tidy_s, 12/11 결정) ----------
    TIDY_SAY = "칸 밖 조각을 칸에 정리할게요."

    def _maybe_auto_tidy(self) -> None:
        """칸 밖 조각이 놓이고 auto_tidy_s 동안 로봇 쪽에 손이 없으면 묻지 않고 정리를 시작한다.

        맡긴 정리와 같은 길 (_try_errand: 한 번에 한 단계 · 단계마다 다시 계산 · Gate · 손 · 토크).
        여기서는 시작할지만 정하고, 말한 뒤 그 길에 넘긴다. tick 에서 두뇌 잠금 안에 부른다.
        - 로봇 쪽 손 = 로봇 구역 · 건넴 띠 · 전달 칸 · 구역 모르는 손. 사람 구역 손은 안 본다.
        - 조립 · 다른 일 · 질문 · 사람 말 · 접기 · 원격조작 중에는 처음부터 다시 센다.
        - 저절로 나서면 안 되는 때와 그대로 둘 조각은 er.TidyWatch.
        """
        from app.skills import motion

        wait, w, hub = self.cfg.auto_tidy_s, self.tidy, self.hub
        if wait is None or self.closing:
            return
        seq, teleop = self._stop_seq(), any(hub.teleop.values())
        asm_on = self.assembly is not None and self.assembly.active
        done = getattr(self.assembly, "done_count", 0)
        (was_on, was_done), self._tidy_asm = self._tidy_asm, (asm_on, done)
        if done > was_done:
            w.job_ok()  # 조립을 잘 끝냈다
        elif was_on and not asm_on:
            w.blocked = True  # 조립이 중간에 그만둬졌다
        touched = getattr(hub, "touched", 0)
        if hub.estop or seq != w.seq or teleop or touched != w.touched:
            w.seq, w.touched, w.blocked = seq, touched, True
        if (
            hub.estop
            or teleop
            or self.errand is not None
            or self.errand_wait is not None
            or self._errand_busy()
            or self.rest_pending is not None
            or self.fold_todo is not None
            or self.ear in ("부름 받음", "듣는 중", "생각 중")
            or not self._hand_fresh()
        ):
            w.reset()
            return
        grips = {a: motion.grip_state(arm) for a, arm in hub.skill_arms().items()}
        if _side_hand(*self.hand_seen):
            w.hand(empty=bool(grips) and set(grips.values()) == {motion.GRIP_EMPTY})
            return
        ws = self.parts.world_state()
        if (
            w.blocked
            or not grips
            or motion.GRIP_HELD in grips.values()
            or not isinstance(ws, dict)
            or ws.get("valid") is False
        ):
            w.reset()
            return
        now, fp = self.clock(), er.snapshot(ws)
        n, quiet = w.look(fp, ws.get("timestamp"), now)
        if n < NUDGE_STABLE:
            return
        leave = w.leave(fp)
        if min(quiet, now - self.side_t) < wait or now < w.next:
            return
        if self.parts.context()["world_name"] != "soma" or self.parts.layout is None:
            return
        if not self._screen_on() or self._calib_block() is not None:
            return
        w.next = now + wait  # 옮길 것이 없으면 조금 뒤 다시 계산 (팔이 새로 연결될 수 있다)
        try:
            prop = self.parts.layout.propose(er.without(ws, leave))
        except ValueError:
            return
        e = er.Errand(now, now + er.ERRAND_TTL_S, self.gen, seq=seq, auto=True, leave=leave)
        e.touched = touched
        if prop.get("preview") or e.pick(prop) is None:
            return
        if not self._torque_all_on():
            w.blocked = True
            return
        e.say = {"t": now, "fails": self._mouth_fails(), "cuts": self._mouth_cuts()}
        self.errand = e
        w.reset()
        self.t_active = now
        self._step("see", "OBSERVE", f"봄: 칸 밖 조각 · 로봇 쪽 손 {wait:.0f}초 없음 → 자동 정리")
        self._say(self.TIDY_SAY)

    def _tidy_said(self, e: er.Errand) -> bool:
        """자동 정리를 시작한다는 말이 다 나왔나. 소리로 못 냈으면 움직이지 않고 끝낸다."""
        if e.say is None:
            return True
        if self._mouth_busy():
            if self.clock() - e.say["t"] >= self.REST_SAY_MAX_S:
                e.end("unsaid")
            return False
        if self._mouth_fails() != e.say["fails"]:
            self._note("정리한다는 말을 소리로 내지 못해 정리하지 않았어요.")
            e.end("unsaid")
            return False
        if self._mouth_cuts() != e.say["cuts"]:
            e.end("cut")  # 사람이 끼어들어 말이 끊겼다 — 처음부터 다시 세고 다시 말한다
            return False
        e.say = None
        return True

    # ---------- 쓴 조각 (전달 칸에서 사라짐 · 손에 건넴) ----------
    def used_pieces(self) -> list[str]:
        """사람이 가져가 쓴 조각 종류 (쓴 순서, 예: ["soma_t", "soma_l"])."""
        return [u["piece"] for u in self.used]

    def _forget_piece(self, piece: str) -> None:
        """로봇이 그 조각을 다시 움직였다 — 앞에서 보던 것 · 적은 것은 지금 상태가 아니다."""
        self._on_handover.pop(piece, None)
        self.used_watch.forget(piece)
        self.used = [u for u in self.used if u["piece"] != piece]

    def _mark_used(
        self, piece: str, object_id: str | None, via: str, slot: str | None = None
    ) -> None:
        """쓴 조각으로 적는다. via: "hand" (손에 건넴) · 전달 칸 id · "storage" (수납칸 slot 에서
        사람이 가져감, F2)."""
        self._forget_piece(piece)
        entry = {"piece": piece, "object_id": object_id, "via": via, "at": self.clock()}
        if slot is not None:
            entry["slot"] = slot
        self.used = [*self.used, entry]
        if via == "hand":
            where = "손에 건넴"
        elif via == "storage":
            where = f"수납칸 {slot} 에서 사라짐"
        else:
            where = f"전달 칸 {via} 에서 사라짐"
        self._step("see", "OBSERVE", f"봄: {object_id or piece} {where} → 쓴 조각으로 기록")

    def _robot_pieces(self) -> set[str]:
        """로봇이 지금 집는 중이거나 쥔 조각 종류 — 수납칸에서 사라져도 사람이 가져간 것이 아니다.

        시킨 일의 단계가 다루는 조각, 조립이 쥐고 기다리는 조각 · 집는 중인 조각.
        """
        out: set[str] = set()
        job = self.job
        if job is not None:
            for st in job.get("steps") or []:
                a = st.get("args") or {}
                oid = a.get("object_id") or st.get("object_id")
                if oid:
                    out.add(_piece(oid))
        if self.assembly is not None:
            out |= {piece for piece, _oid in getattr(self.assembly, "holding", {}).values()}
            jobs = getattr(self.assembly, "jobs", {}).values()
            out |= {j.piece for j in jobs if getattr(j, "piece", None)}
        return out

    def _watch_storage(self) -> None:
        """수납칸에서 사람이 가져간 조각 = 쓴 조각 (F2 · WBS 2.1, 계산은 used_watch.UsedWatch).

        전달 칸(_watch_handover)과 같은 규칙: USED_MISSES 번 연속 안 보이면 적고, 못 믿는 판단 ·
        같은 판단 다시 읽기 · 칸 가까이 손 · 손 감지 멈춤 · 수납칸 밖에서 보임은 세지 않는다.
        로봇이 집는 중 · 쥔 조각(_robot_pieces)도 세지 않는다.
        """
        try:
            ws = self.parts.world_state()
        except Exception:
            return
        used = {u["piece"] for u in self.used}
        placed = set(getattr(self.assembly, "placed", ()) or ())
        newly = self.used_watch.update(
            ws,
            hand_fresh=self._hand_fresh(),
            robot_moved=self._robot_pieces(),
            used=used | placed,  # 건넨 조각도 수납칸에 돌아오면 다시 쓸 수 있다 (E3)
        )
        for u in newly:
            if u.piece in used:
                continue  # 이미 쓴 조각 (한 번 잘못 보인 뒤 다시 사라짐) — 쓴 순서를 바꾸지 않는다
            self._mark_used(u.piece, None, "storage", slot=u.slot)
        for piece in self.used_watch.came_back():
            self._unuse(piece)

    def _unuse(self, piece: str) -> None:
        """사람이 쓴 · 받은 조각을 수납칸에 돌려놓았다 (#234 E3): 쓴 조각에서 빼고, 조립 흐름이
        남은 조각으로 다시 계산하게 한다 (A1)."""
        self._on_handover.pop(piece, None)
        self.used = [u for u in self.used if u["piece"] != piece]
        if self.assembly is not None:
            self.assembly.returned(piece)
        self._step("see", "OBSERVE", f"봄: {piece} 수납칸에 돌아옴 → 쓴 조각에서 뺌")

    def _note_moved(self, skill: str, object_id: str | None, r) -> None:
        """실행한 단계 하나: 어느 조각을 전달 칸 · 손에 놓았는지 적는다."""
        if skill not in ("pick_place", "hand_over") or not object_id:
            return
        obs = r.observations or {}
        if obs.get("unfold"):
            return  # 팔을 펴다 멈춤 — 그 조각은 집지도 않았다 (Codex R3-F8)
        ok = r.status == "SUCCESS"
        # 실행 중 오류는 놓을 칸(placed_on)까지 정한 뒤다. Skill 을 만들다 난 오류에는 없다.
        if not (ok or "run_status" in obs or ("error" in obs and "placed_on" in obs)):
            return  # 팔이 움직이지 않은 실패
        piece, dest = _piece(object_id), obs.get("placed_on")
        self._forget_piece(piece)
        if ok and dest == "hand":
            self._mark_used(piece, object_id, "hand")
        elif is_handover_id(dest):
            # 성공이 아니면 칸에 놓였는지 몰라서, 그 칸에서 한 번 본 뒤부터 사라짐을 센다
            self._on_handover[piece] = {
                "object_id": object_id,
                "slot": dest,
                "seen": ok,
                "misses": 0,
                "ts": None,
            }

    def _note_assembly(self) -> None:
        """조립 흐름: 다시 집어 쥔 조각은 목록에서 빼고, 손에 건넨 조각은 쓴 것으로 적는다.

        전달 칸에 놓은 조각은 사라지기를 기다린다 (_watch_handover). 조립 흐름의 `given` 은
        (조각, 건넨 곳 "hand" 또는 전달 칸 id, 그때 쓴 조각 수) 를 건넨 순서대로 적는다
        (`placed` 에는 전달 칸에 놓은 조각도 들어가서 쓴 것으로 바로 적으면 안 된다).
        """
        for piece, _oid in self.assembly.holding.values():
            self._forget_piece(piece)
        given = self.assembly.given
        # 개수가 아니라 항목으로 센다 — 돌아온 조각이 빠져도(returned) 나머지를 다시 적지 않는다
        for entry in given:
            if any(entry is n for n in self._assembly_noted):
                continue
            piece, where, _n = entry
            if where == "hand":
                self._mark_used(piece, None, "hand")
                continue
            self._forget_piece(piece)
            # 한 번 본 뒤부터 사라짐을 센다 (카메라가 늦어 놓자마자 "사라짐" 으로 세지 않게)
            self._on_handover[piece] = {
                "object_id": None,
                "slot": where,
                "seen": False,
                "misses": 0,
                "ts": None,
                "at": self.clock(),
                "assembly": True,
            }
        self._assembly_noted = list(given)
        waiting = getattr(self.assembly, "slot_wait", {})
        for w in self._on_handover.values():
            if w.get("assembly") and not w["seen"] and w["slot"] not in waiting:
                # 카메라가 찬 칸을 못 봤어도 조립 흐름이 칸을 비었다고 확인했다 ("조립 시작"
                # 뒤 믿을 수 있는 빈 칸) — 여기부터 사라짐을 센다 (next-piece-flow.md 2장)
                w["seen"] = True

    def _slot_hidden(self, ws: dict, slot: dict, ts) -> bool:
        """전달 칸이 손에 가렸을 수 있나. 손 윤곽으로 알면 그 답, 모르거나 깨지면 손 거리로."""
        covered = None
        if self.slot_covered is not None:
            try:
                covered = self.slot_covered(slot, ts)
            except Exception:  # 손바닥 쪽 잘못은 모름으로 — 손 거리 판단은 그대로
                covered = None
        if covered is None:
            return _hand_over_slot(ws, slot)
        return bool(covered)

    def _watch_handover(self) -> None:
        """전달 칸에 놓은 조각이 USED_MISSES 번 연속 안 보이면 쓴 것으로 적는다.

        못 믿는 World State 와 같은 판단을 다시 읽은 것은 세지 않는다. 칸이 손에 가렸으면 처음부터
        다시 센다: 손바닥 모델 윤곽이 칸과 겹치는지로 보고 (slot_covered), 그걸 모르면 칸
        가까이 (HANDOVER_HAND_NEAR_MM) 손이 보이는지로 본다. 손 감지가 멈췄을 때도 다시 센다
        (World State 의 손 목록이 옛것이라 칸이 가려졌는지 모른다).
        """
        if not self._on_handover:
            return
        if not self._hand_fresh():
            for w in self._on_handover.values():
                w["misses"] = 0
            return
        ws = self.parts.world_state()
        if not ws or not ws.get("valid", True):
            return
        ts = ws.get("timestamp")
        for piece, w in list(self._on_handover.items()):
            slot = (ws.get("slots") or {}).get(w["slot"])
            if slot is None or ts == w["ts"]:
                continue
            w["ts"] = ts
            if self._slot_hidden(ws, slot, ts):
                w["misses"] = 0
                continue
            here = [slot.get("occupied_by")] + [
                o["id"] for o in ws.get("objects") or [] if o.get("slot_id") == w["slot"]
            ]
            ids = {o["id"] for o in ws.get("objects") or []}
            if any(oid and _piece(oid) == piece for oid in here):
                w["seen"], w["misses"] = True, 0
            elif here[0] and here[0] not in ids:
                w["misses"] = 0  # 칸에 무엇이 있는데 무엇인지 모른다 — 사라진 것이 아니다
            elif w["seen"] or self._unseen_taken(w, here):
                w["misses"] += 1
                if w["misses"] >= USED_MISSES:
                    self._mark_used(piece, w["object_id"], w["slot"])

    def _unseen_taken(self, w: dict, here: list) -> bool:
        """조립이 놓은 조각을 카메라가 한 번도 못 본 채 시간이 지났고 칸이 비었나 (결정 23).

        카메라가 보기 전에 사람이 바로 가져간 것으로 본다 (부르는 쪽이 여러 번 이어서 확인).
        """
        wait = grasp_config.load().taken_after_s
        if not wait or any(here) or "at" not in w:
            return False
        return self.clock() - w["at"] >= wait

    # ---------- 정리 (optimize_layout, #16) ----------
    def _layout_compute(self, ws, world_name: str) -> tuple[str, int | None, dict]:
        """정리 계산 → (상태, ms, observations). 팔은 안 움직임. 소마가 아니면 UNAVAILABLE."""
        if world_name != "soma" or self.parts.layout is None:
            return "UNAVAILABLE", None, {}
        t0 = time.perf_counter()
        try:
            res = self.parts.layout.execute({"skill": "optimize_layout", "args": {}}, ws)
            status, obs = res.status, res.observations or {}
        except Exception as e:  # 계산 안의 오류는 실패로 기록
            status, obs = f"FAILED ({type(e).__name__})", {}
        return status, int((time.perf_counter() - t0) * 1000), obs

    def _run_layout(self, text: str, lat: dict) -> None:
        """'정리해 줘': 계산만 하고(팔은 안 움직임) 제안을 안전 검사 → 묻기."""
        if self.hub.estop:
            self._step("act", "ESTOP", "비상 정지 — 실행 안 함")
            self._event(text, "ESTOP", dict(lat, motion=None))
            self._say("정지 상태라 정리하지 않아요. 화면에서 정지를 풀어 주세요.", "ESTOP")
            return
        status, ms, obs = self._layout_compute(
            self.parts.world_state(), self.parts.context()["world_name"]
        )
        offer = obs.get("proposal") if status == "HOLD" else None
        if offer is not None:
            msg = f"배치 계산 (옮기기 {offer['moves']}번 제안, 팔은 안 움직임)"
        else:
            msg = "Skill 구현 전 · 이 작업대는 정리 못 함" if status == "UNAVAILABLE" else status
        self._step("act", "HOLD", f"실행: optimize_layout → {msg}", ms)
        res = status if status in ("HOLD", "UNAVAILABLE") else "FAILED"
        self._step("say", "HOLD", f"결과: {status}")
        self._event(text, res, dict(lat, motion=None))
        if offer is not None:
            self._offer_layout(text, offer)
        elif status == "UNAVAILABLE":
            self._talk("이 작업대는 아직 정리할 수 없어요.")
        else:
            self._talk("정리를 시작하지 못했어요. 잠시 뒤 다시 요청해 주세요.")

    def _gate_layout(self, text: str, plan: dict) -> tuple[dict, float]:
        """정리 제안(pick_place 목록)을 지금 상태로 안전 검사. 칸 · 물건은 최적화가 정하므로
        말에 물건 이름이 있는지는 검사하지 않는다."""
        g0 = time.perf_counter()
        g = self._gate(text, plan, False, self.parts.world_state())
        gate_ms = round((time.perf_counter() - g0) * 1000, 2)
        bad = f" — {g.get('at')}번 {g.get('code')} {g.get('msg')}" if g["v"] != "OK" else ""
        self._step(
            "gate",
            "VALIDATE",
            f"가드레일 검사(정리 제안): {g['v']}{bad}",
            gate_ms,
            bad=g["v"] == "REJECT",
        )
        return g, gate_ms

    def _offer_layout(self, text: str, proposal: dict, quiet: bool = False) -> None:
        """정리 제안을 안전 검사에 넣고, 통과하면 묻는다 (안전 8).

        칸 상태를 모르는 미리보기 · 옮길 것 없음이면 말만 하고 묻지 않는다.
        quiet: 로봇이 먼저 꺼낸 제안이면 검사를 못 지났을 때 사람에게 말하지 않는다 (기록만).
        """
        if proposal.get("preview") or not proposal["steps"]:
            self._say(proposal["message"])
            return
        plan = layout_offer_plan(proposal)
        g, gate_ms = self._gate_layout(text, plan)
        if g["v"] != "OK":
            if not quiet:
                self._say("지금은 정리할 수 없어요.")
            return
        moves = ", ".join(
            f"{a['args']['object_id']} → {a['args']['slot_id']}" for a in plan["steps"]
        )
        prompt = f"{proposal['message']} 옮길까요?"
        self.question = self._new_q(
            "plan",
            prompt,
            text=f"{text} (정리 제안)",
            plan=plan,
            check=False,  # 실행 직전 다시 검사할 때도 물건 이름 검사는 끈다
            lat={"asr": None, "plan": None, "gate": gate_ms},
            layout={"text": text, "steps": proposal["steps"]},
            moves=moves,
        )
        self._ask(prompt)

    def _recheck_layout(self, q: dict) -> bool:
        """'응' 직전: 지금 상태로 다시 계산 · 검사. 같은 목록이고 검사를 지나면 True (안전 8)."""
        text = q["layout"]["text"]
        status, _ms, obs = self._layout_compute(
            self.parts.world_state(), self.parts.context()["world_name"]
        )
        prop = obs.get("proposal") if status == "HOLD" else None
        if prop is None or prop.get("preview"):
            self._say("정리를 시작하지 않았어요. 필요하면 다시 요청해 주세요.")
            self._event(q["text"], "CANCEL", q["lat"], 1)
            return False
        if prop["steps"] != q["layout"]["steps"]:
            self._note("작업대가 바뀌어서 정리 제안을 다시 만들었어요.")
            self._event(q["text"], "CANCEL", q["lat"], 1)
            self._offer_layout(text, prop)
            return False
        g, _gate_ms = self._gate_layout(text, q["plan"])
        if g["v"] != "OK":
            self._say(f"지금은 옮길 수 없어요: {g.get('msg', '')}")
            self._event(q["text"], "REJECT", q["lat"], 1)
            return False
        return True

    # ---------- 먼저 말 걸기 ----------
    def nudge_proposal(self, ws: dict | None, world_name: str, now: float) -> dict | None:
        """먼저 '정리할까요?' 를 물을 때면 정리 제안(dict), 아니면 None (v1 nudge_proposal).

        묻지 않는 때: 소마 작업대가 아님 · 칸 상태 모름 · 이미 묻는 중 · 팔이 움직이는 중 ·
        비상 정지 · 사람 손이 작업 구역에 있음 · 최근에 말 · 동작이 있었음 · 최근에 먼저 물었음 ·
        작업대가 아직 바뀌는 중 · 이 작업대로 이미 판단함(거절했으면 다시 조르지 않음).
        묻는 이유는 _tidy_reason() 이 정한다.
        """
        if world_name != "soma" or self.question is not None or self.parts.layout is None:
            return None
        if self.thinking is not None:  # 계획을 만드는 중에는 먼저 묻지 않는다
            return None
        if not ws or not ws.get("valid", True):  # 못 봄 → 세던 것을 처음부터
            self.nudge_seen = None
            return None
        safety = ws.get("safety") or {}
        robot_estop = any(r.get("state") == "ESTOP" for r in (ws.get("robots") or {}).values())
        if (
            self.hub.busy()
            or self.hub.estop
            or robot_estop
            or safety.get("estop")
            or safety.get("human_in_zone")
            or ws.get("hands")
            or self.hands
        ):
            self.nudge_seen = None  # 사람이 작업 중 — 조용해질 때부터 다시 센다
            return None
        if now - self.t_active < NUDGE_IDLE_S or now - self.nudge_t < NUDGE_GAP_S:
            return None
        fp, ts = _table_print(ws), ws.get("timestamp")
        seen = self.nudge_seen or {"fp": None, "ts": None, "n": 0}
        if seen["fp"] == fp and seen["ts"] == ts:
            return None  # 같은 판단을 다시 읽은 것 — 새로 본 게 아님
        seen = {"fp": fp, "ts": ts, "n": seen["n"] + 1 if seen["fp"] == fp else 1}
        self.nudge_seen = seen
        if seen["n"] < NUDGE_STABLE or fp in self.nudge_judged:
            return None
        self.nudge_judged.append(fp)  # 이 작업대는 판단 끝 (묻든 안 묻든)
        try:
            prop = self.parts.layout.propose(ws)
        except ValueError:
            return None
        if prop["preview"] or not prop["steps"]:
            return None
        why = self._tidy_reason(ws)
        if why is None:
            return None
        self.nudge_t = now
        return dict(prop, message=f"{why} {prop['message']}")

    def _tidy_reason(self, ws: dict) -> str | None:
        """먼저 정리를 물을 이유 한 줄. 지금은 정한 이유가 없어 먼저 묻지 않는다.

        전달 칸(H1 · H2)의 조각은 이유가 아니다: 전달 칸은 로봇이 사람에게 건네는 칸이고
        로봇이 다시 집지 않는다 (decisions 9-2 #8, 12/07 실물 시험에서 OUT_OF_REACH).
        """
        return None

    def _maybe_nudge(self) -> None:
        ws = self.parts.world_state()
        if not ws:
            return
        prop = self.nudge_proposal(ws, self.parts.context()["world_name"], self.clock())
        if prop is None:
            return
        self._step("see", "OBSERVE", "봄: 한동안 조용하고 작업대가 그대로 → 정리 제안을 먼저 꺼냄")
        self._offer_layout("로봇이 먼저 (정리)", prop, quiet=True)

    # ---------- 눈 · 시계 ----------
    def eyes(self, hands: list, t: float | None = None) -> None:
        """위 카메라 손 감지가 한 번 돌았다. 팔이 움직이는 중 위험한 손이 보이면 정지 (안전 3).

        D-20 (12/07): 사람 구역 · 건넴 띠 손은 세우지 않는다. 로봇 구역 손은 그 손에서 가까운 팔이
        움직이는 중일 때 그 팔만 세우고 (hub.stop_arm), 먼 팔은 계속한다. 그 팔 가까이 위험한
        손이 release_frames 번 연속 안 보이면 정지를 푼다 (하던 작업은 되살리지 않는다).
        구역 · 가까운 팔 · 움직이는 팔 중 하나라도 모르면 손이 보이는 것만으로 모두 세운다
        (손 인식이 불안정할 때의 대비책, 사람이 화면에서 풂).
        손마다 멈춘 손(still, 0.5초 · 20mm)도 여기서 정해 구역 판단에 붙인다 (건넴 띠 건네기 신호).
        """
        now = self.clock() if t is None else t
        hands = list(hands or [])
        far = self.far_arms
        views = self._judge(hands)
        pts = [] if views is None else [(v.get("x_mm"), v.get("y_mm")) for v in views]
        for v, still in zip(views or [], self.still.update(now, pts), strict=False):
            v["still"] = still
        # 손을 먼저 적고 busy() 를 본다 (start_job 의 guard 와 틈 없음). 시각은 새 손 목록을 적은
        # 뒤에 쓴다 — 먼저 쓰면 구역 판단 동안 옛 손 목록(· 손바닥)이 신선해 보인다 (Codex R-F2).
        # 그 사이에는 새 목록이 옛 시각으로 보여 더 낡게 (안전한 쪽으로) 본다
        if _side_hand(hands, views) or not self._hand_fresh():
            self.side_t = now  # 손을 적기 전에 — 자동 정리 시작 검사가 놓치지 않게
        with self._seen_lock:
            if views and self.far_arms is not far:  # 판단하는 사이 돌아오는 팔이 바뀌었다
                views = self._with_far(views)
            self.hand_seen = (hands, views)
        self.hands = hands
        self.hand_at = now
        teleop = any(self.hub.teleop.values())  # 원격조작으로 움직이는 팔도 (안전 3)
        if hands and (self.hub.busy() or teleop):
            why, arms = self._hand_stop(views)
            if why is not None:
                self._stop_for_hand(why, arms, teleop, _robot_only(views, arms))
        self._auto_release(views)
        # 두뇌 잠금을 잡지 않는다 — tick 이 잠금을 쥔 사이 이 스레드가 멈추면 다음 손 프레임을
        # 못 읽어 다시 들어온 손을 놓친다 (F13). 시작 직전 검사 · hub guard 가 hand_seen 을 본다.
        self._watch_resume(hands, views)
        self._log_hands(views)  # 기록은 맨 뒤 — 파일 쓰기가 느려도 정지 판단을 늦추지 않게 (F17)

    def _watch_resume(self, hands: list, views: list[dict] | None) -> None:
        """이어 가기를 기다리는 사이 위험한 손이 다시 보이면 앞의 '손 비킴' 을 무효로 한다 (F13).

        팔이 이미 풀려 작업이 없으면 손이 들어와도 팔을 세우지 않으므로 (_auto_release 도 안 셈)
        여기서 따로 센다. 어느 팔 가까이든 로봇 구역 · 전달 칸 손 · 구역 모르는 손이 보이면
        다시 release_frames 번 연속 안 보여야 하고, 그 뒤 찍은 작업대 화면이 와야 이어 간다.
        손 감지 스레드에서 두뇌 잠금 없이 부른다 (dict 값 하나씩 바꿈). tick 과 엇갈려도
        hand_seen 을 먼저 적었으므로 _try_resume 의 시작 직전 검사와 hub guard 가 그 손을 본다.
        """
        r = self.resume
        if r is None:
            return
        risky = bool(hands) and (views is None or bool(_danger_marks(views)))
        if risky:
            r["dirty"], r["clear_t"], r["clear_n"] = True, None, 0  # dirty 먼저
        elif r.get("dirty") and r.get("clear_t") is None:
            r["clear_n"] = r.get("clear_n", 0) + 1
            if r["clear_n"] >= self.release_frames:
                r["clear_t"] = self.clock()

    HAND_LOG_GAP_S = 0.5  # 손 좌표 기록 간격 (12/08 건넴 띠 위치 맞추기)

    def _log_hands(self, views) -> None:
        """보이는 손의 매트 좌표 · 구역 · 멈춤을 logs/hanbang2/hands-날짜.jsonl 에 남긴다.

        건넴 띠에 손을 두었는데 받는 손으로 안 쳐지는 까닭을 보려고 (12/08). 기록 폴더가 없으면
        (테스트) 쓰지 않는다. 실패해도 손 판단은 그대로 간다.
        """
        log_dir = self.log.log_dir
        if log_dir is None or not views:
            return
        now = self.clock()
        if now - getattr(self, "_hand_log_t", float("-inf")) < self.HAND_LOG_GAP_S:
            return
        self._hand_log_t = now
        pts = [dict(v) for v in views]  # 매트 좌표 x_mm · y_mm · 구역 · 가까운 팔 · 멈춤
        rec = {"t": time.strftime("%H:%M:%S", time.localtime(now)), "hands": pts}
        try:
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            with (log_dir / f"hands-{day}.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        except (OSError, ValueError, TypeError):
            pass

    def _stop_for_hand(
        self, why: str, arms: set[str] | None, teleop: bool, robot_only: bool = False
    ) -> None:
        """손 때문에 팔을 세운다. arms 가 None 이거나 팔 하나 세우기가 실패하면 모두 세운다.

        robot_only: 로봇 구역 손으로 세우는 정지인지 (이어 가기 조건, R-resume F3).
        """
        if arms is not None:
            new = sorted(a for a in arms if a not in self.hub.arm_stops)
            self._mark_cause(new, robot_only and len(arms) == 1)
            bad = [a for a in new if not self.hub.stop_arm(a, why)]  # 브레인 잠금 없이 먼저
            if not bad:
                if new:
                    self._note_arm_stop(why, new)
                return
            why = f"{why} — {' · '.join(_arm_name(a) for a in bad)} 하나만 세우지 못해 모든 팔"
        failed = self.hub.stop_all()  # 브레인 잠금 없이 먼저 세운다
        self._note_hand_stop_all(why, failed, teleop)

    def _note_hand_stop_all(self, why: str, failed: dict, teleop: bool) -> None:
        with self._lock:
            self._note_stop()
            self._expire_after_stop()  # 기다리던 계획 질문은 버린다 (정지가 풀려도 안 되살아나게)
            job = self.job
            first = teleop
            if job is not None and not job.get("stopped"):
                job["stopped"] = first = "hand"
            if first:
                what = "원격조작 팔" if teleop else "움직이던 팔"
                self._step(
                    "see",
                    "HOLD",
                    f"봄: 작업 구역에 사람 손 ({why}) → {what} 정지 (사람이 확인 후 '정지 풀기')",
                )
                self._talk(self._stopped_words("손이 보여서 팔을 멈췄어요.", failed))

    def _command_check(self, arm: str) -> None:
        """작업이 그 팔에 움직이라는 명령을 보내기 직전 (작업 스레드, hub.command_check).

        손 감지와 손 감지 사이에 나가는 첫 명령도, 마지막 손 감지에서 그 팔 가까이 로봇 구역
        손이 보였으면 명령 전에 그 팔을 세운다 (Codex F4). 구역 · 가까운 팔을 모르면 모두
        세운다 (eyes 와 같은 대비책). 두뇌 잠금은 잡지 않는다 — 말 · 기록은 tick 이 한다.
        """
        try:
            hands, views = self.hand_seen
            if not hands or self.hub.estop or arm in self.hub.arm_stops:
                return
            why, arms = self._hand_stop(views)
            if why is None or (arms is not None and arm not in arms):
                return  # 이 팔은 괜찮다 (다른 팔은 eyes 가 본다)
        except Exception as e:  # 확인이 깨지면 안전한 쪽 — 모두 세운다
            why, arms = f"명령 직전 손 확인 오류 ({type(e).__name__})", None
        if arms is not None:
            self._mark_cause([arm], len(arms) == 1 and _robot_only(views, {arm}))
        if arms is not None and self.hub.stop_arm(arm, why):
            note: tuple[str, str, object] = ("arm", why, [arm])
        else:
            note = ("all", why, self.hub.stop_all())
        with self._cmd_lock:
            self._cmd_stops.append(note)

    def _mark_cause(self, arms, ok: bool) -> None:
        """팔을 세우기 직전 그 까닭과 시각을 적는다 (작업이 먼저 끝나도 남게, R-resume F8)."""
        now = self.clock()
        for a in arms:
            self.arm_cause[a] = (bool(ok), now)
            self.auto_freed.pop(a, None)

    def _note_command_stops(self) -> None:
        """명령 직전 손 확인이 세운 팔을 기록 · 말한다 (tick, 두뇌 잠금 안)."""
        with self._cmd_lock:
            notes, self._cmd_stops = self._cmd_stops, []
        for kind, why, x in notes:
            if kind == "arm":
                arms = [a for a in x if a in self.hub.arm_stops]  # 그새 풀렸으면 말하지 않음
                if arms:
                    self._note_arm_stop(why, arms)
            else:
                self._note_hand_stop_all(why, x, False)

    def _note_arm_stop(self, why: str, arms: list[str]) -> None:
        with self._lock:
            for a in arms:
                self.arm_clear[a] = 0
                self.hand_stopped.add(a)
            job = self.job
            if job is not None and not job["m"]["done"] and not job.get("stopped"):
                mine = job["m"].get("arms")
                if mine is None or set(arms) & set(mine):
                    job["stopped"] = "arm"
            names = " · ".join(_arm_name(a) for a in arms)
            self._step(
                "see", "HOLD", f"봄: 로봇 구역 사람 손 ({why}) → {names}만 정지 (손이 비키면 풀림)"
            )
            self._talk(f"손이 가까워서 {names}을 멈췄어요.")

    def _auto_release(self, views: list[dict] | None) -> None:
        """팔 하나만 세운 팔: 그 팔 가까이 로봇 구역 손이 release_frames 번 연속 안 보이면 푼다.

        손 위치를 모르는 손 감지는 안 보인 것으로 세지 않는다. 그 팔 작업이 아직 끝나지
        않았거나 모두 정지 중이면 hub 가 풀지 않고, 다음 손 감지에서 다시 해 본다.
        조립 흐름이 세운 팔(집기 실패 · 받을 손이 벗어남)도 같이 풀고, 그때는 말하지 않는다
        (조립 흐름이 이미 말했다).
        """
        stops = set(self.hub.arm_stops)
        for a in list(self.arm_clear):
            if a not in stops:
                del self.arm_clear[a]  # 사람이 화면에서 모두 풀었다
        self.hand_stopped &= stops
        danger = _robot_arms(views) if self.hand_stops else set()  # 손을 안 보면 바로 셈
        freed = []
        for a in sorted(stops):
            if None in danger or a in danger:
                self.arm_clear[a] = 0
                continue
            n = self.arm_clear[a] = self.arm_clear.get(a, 0) + 1
            if n < self.release_frames:
                continue
            done = self.hub.release_arm(a)
            if not done.ok:
                continue  # 작업이 아직 끝나지 않음 · 정지 중 — 다음 손 감지에서 다시
            self.arm_clear.pop(a, None)
            # 이번 부름으로 정말 풀었을 때만 '손이 비켜 풀림' 으로 적는다. 그사이 화면에서 먼저
            # 풀었으면 ok 여도 msg 가 다르다 (화면 풀기 뒤에는 이어 가지 않음, F5 · F15)
            if done.msg == hb.ARM_RELEASED:
                self.auto_freed[a] = self.clock()
                freed.append(a)
        if freed:
            with self._lock:
                names = " · ".join(_arm_name(a) for a in freed)
                self._step(
                    "see",
                    "IDLE",
                    f"봄: {names} 가까이 손이 {self.release_frames}번 연속 안 보임 → 정지 풀림",
                )
                told = [a for a in freed if a in self.hand_stopped]
                self.hand_stopped -= set(freed)
                had = self.resume is not None
                self._try_resume()  # 바로 이어 가면 그쪽이 말한다
                if told:
                    names = " · ".join(_arm_name(a) for a in told)
                    if not had:
                        # 정지 풀림만은 화면 자막으로 (말 줄이기 분류)
                        self._talk(f"손이 비켜서 {names} 정지를 풀었어요.", aloud=False)
                    elif self.resume is not None:
                        # 새 화면을 기다리는 동안에도 곧 움직인다는 것을 미리 알린다 (F11).
                        # 팔이 곧 다시 움직이므로 소리로 낸다
                        self._talk("손이 비켜서 이어 할게요.")

    def tick(self) -> None:
        """주기적으로: 실행 결과 기록 · 손 감지 멈춤 정지 · 토크 확인 시간 · 먼저 말 걸기."""
        with self._lock:
            self._note_command_stops()
            self._expire_after_stop()
            if self.far_arms and not self.hub.busy():  # 다 돌아왔거나 손 때문에 선 팔만 남긴다
                stops = set(self.hub.arm_stops)
                self.far_arms = {a: s for a, s in self.far_arms.items() if a in stops}
            self._say_calib_block()
            if self.hand_stops and any(self.hub.teleop.values()) and not self._hand_fresh():
                failed = self.hub.stop_all()  # 원격조작 중 손 감지가 멈춤 (안전 4)
                self._note_stop()
                self._step("act", "ESTOP", "손 감지가 멈춰 원격조작 팔 정지 (확인 후 '정지 풀기')")
                self._talk(self._stopped_words("손 감지가 멈춰서 팔을 세웠어요.", failed))
            job = self.job
            if (
                self.hand_stops
                and self.hub.busy()
                and not self.hub.estop
                and not self._hand_fresh()
            ):
                failed = self.hub.stop_all()  # 실행 중 손 감지가 멈춤 (안전 4, 조립 작업도)
                self._note_stop()
                if job is not None and not job["m"]["done"]:
                    job["stopped"] = "nohand"
                self._step("act", "ESTOP", "손 감지가 멈춰 팔 정지 (카메라 확인 후 '정지 풀기')")
                self._talk(self._stopped_words("손 감지가 멈춰서 팔을 세웠어요.", failed))
            if job is not None and job["m"]["done"]:
                self._finish_skills()
                if not self.fin.on:
                    self._offer_standby_after(job)
            self._try_resume()
            self._try_regrasp()
            self._try_errand()
            self._errand_report()
            if self.assembly is not None:
                fresh = self._hand_fresh()
                was = self.hub.estop
                try:
                    said = self.assembly.tick(fresh, _robot_arms(self.hand_seen[1]))
                except Exception as e:  # 조립 오류로 두뇌 시계가 멈추지 않게 — 조립만 멈춘다
                    self.assembly.stop(pause=False)  # 정지가 아니다 — 이어 할지 묻지 않는다
                    self._step("act", "HOLD", f"조립 오류: {type(e).__name__}: {e}")
                    said = ["조립에 오류가 나서 멈췄어요."]  # 오류 내용은 기록에만
                if self.hub.estop and not was:  # 조립이 모두 세웠다 (모터 · 집게 이상 등)
                    self._note_stop()
                    self._expire_after_stop()
                    job = self.job
                    if job is not None and not job["m"]["done"] and not job.get("stopped"):
                        job["stopped"] = "assembly"
                checks = getattr(self.assembly, "speech_checks", {})
                for text in said:
                    if (
                        text
                        != "기다릴게요. 조각 위치가 불확실해요. 다시 읽고 다음 조각을 고를게요."
                    ):
                        self._say(text, self.log.fsm, current=checks.get(text))
                # 조립이 정지를 늦게 알아챘다 (그새 화면에서 이미 풀림) — 풀 때 못 물었으니
                # 지금 묻는다
                self._ask_resume()
                done = getattr(self.assembly, "done_count", 0)
                if done > self._asm_done_seen:  # 조립이 잘 끝남 (조각을 다 건넴) — R5
                    self._asm_done_seen = done
                    # 조립을 시작할 때 정지 번호로 — 그 뒤 정지가 있었으면 접지 않는다 (재검토 F4)
                    self._rest_due(self._asm_seq)
                self._note_assembly()  # 질문 전에 쓴 조각을 적는다 (그새 쓴 조각은 묻지 않게)
                q = self.question
                if (
                    q is not None
                    and q["kind"] == "assembly"
                    and (self.assembly.asking or {}).get("kind") == "cube"
                    and self.assembly.cube_held is None
                ):
                    self._drop_question()  # 판독이 돌아와 조립을 이었으면 대기 중인 질문도 거둔다.
                    q = None
                if self.assembly.asking is not None and (q is None or q["kind"] != "assembly"):
                    # 묻던 질문이 다른 질문에 덮였다 — 묻는 중 표시를 풀어
                    # 다른 조각을 물을 수 있게 (P2-4)
                    self.assembly.drop_ask()
                if q is None and self.thinking is None and self.assembly.active:
                    # 계획을 만드는 중에는 묻지 않는다 — 곧 나올 계획 질문과 겹친다 (P2-4)
                    ask = self.assembly.take_ask()
                    if ask is not None:
                        prompt = (
                            "큐브에 놓은 자리는 건너뛰고 다음 조각을 드릴까요?"
                            if ask.get("kind") == "cube"
                            else ask["prompt"]
                        )
                        self.question = self._new_q("assembly", prompt, piece=ask["piece"])
                        self._ask(prompt)
            r = self.app.expire()
            if r is not None:
                if self.question is not None and self.question["kind"] == "app":
                    self.question = None
                self._app_say(r.say)
            self._watch_handover()
            self._watch_storage()
            self.fin.tick()
            if self.fin.on:  # 종료하는 중 — 로봇이 먼저 나서는 다른 일은 하지 않는다
                return
            self._maybe_todo_fold()
            self._say_ready_once()
            self._maybe_nudge()
            self._maybe_rest_fold()
            self._maybe_auto_tidy()

    # ---------- 대기 자세 (config standby) ----------
    def _standby_kin(self, arm_id: str):
        if self.standby_kinematics is not None:
            return self.standby_kinematics(arm_id)
        from app.skills import pick_place as pk

        return pk.real_kinematics(arm_id)

    def _ask_standby(self, arm_ids, prompt: str) -> dict:
        """대기 자세로 옮기기 질문. 로봇 계획 질문과 같은 자리 · 같은 대답(말 · 글자 칸 "응").

        arm_ids: 팔 id 튜플 — 여럿이면 "응" 한 번에 같이 움직인다.
        """
        arm_ids = tuple(arm_ids)
        text = f"{', '.join(_arm_name(a) for a in arm_ids)} 준비 자세로"
        lat = {"asr": None, "plan": None, "gate": None}
        self.question = self._new_q("plan", prompt, text=text, plan=None, lat=lat, standby=arm_ids)
        self._ask(prompt)
        return self.question

    def offer_standby(self, arm_id: str) -> dict:
        """설정 탭 [대기 자세로]: 묻기만 한다. 움직이는 것은 사람이 "응" 한 뒤 (안전 8)."""
        with self._lock:
            goal = self.cfg.standby_mm(arm_id)
            if goal is None:
                return {
                    "ok": False,
                    "msg": f"{_arm_name(arm_id)} 준비 자세가 설정에 없어요 "
                    "(config/hanbang_v2.yaml 의 standby).",
                }
            self.t_active = self.clock()
            if self.question is not None:
                self._drop_question()
            self.gen += 1
            self.thinking = None
            if not self.cfg.confirm_commands:  # 사람이 누른 버튼 — 바로 (D-18)
                self._say(f"{_arm_name(arm_id)}을 준비 자세로 천천히 옮길게요.")
                if not self._go_now("standby", (arm_id,), f"{_arm_name(arm_id)} 준비 자세로"):
                    return {"ok": False, "msg": "지금은 움직이지 않아요 (이유는 말로 알려요)."}
                return {"ok": True, "msg": "준비 자세로 옮겨요."}
            prompt = f"{_arm_name(arm_id)}을 준비 자세로 옮길까요?"
            self._ask_standby((arm_id,), prompt)
            return {"ok": True, "msg": f"{prompt} 말이나 글자 칸으로 '응' 하면 움직여요."}

    def _catalog(self) -> dict | None:
        """조각 이름 목록 (말에 조각 · 칸 이름이 있는지 볼 때). 못 읽으면 None."""
        if getattr(self, "_catalog_cache", None) is None:
            try:
                from app.core import planner

                self._catalog_cache = planner.load_world(self.cfg.world)
            except Exception:
                return None
        return self._catalog_cache

    def _voice_pose(self, which: str, fold: bool = False) -> None:
        """말로 '대기 자세로 가' · '팔 접어 줘'. 두 팔이면 같이 간다 (_start_pose).

        사람이 시킨 일이라 바로 저속 이동한다 (D-18). 설정 confirm_commands 가 true 면 먼저 묻는다.
        두 팔이라고 했는데 한 팔을 못 쓰면 (연결 안 됨 · 정지 · 조립 중 조각을 쥠) 쓸 수 있는
        팔만 옮긴다. 이 말을 받은 뒤 정지가 있었으면 (풀렸어도) 움직이지 않는다 (Codex R15-F1).
        """
        seq = self._stop_seq()
        if which == ARM_UNSURE:
            self._say("어느 팔인지 모르겠어요. '왼팔' 이나 '오른팔' 로 다시 말해 주세요.")
            return
        table = dict(self.cfg.fold if fold else self.cfg.standby)
        what = "접힌 자세" if fold else "준비 자세"
        arms = list(table) if which == "both" else [which]
        ready = [a for a in arms if table.get(a) is not None]
        if not ready:
            names = " · ".join(_arm_name(a) for a in arms) or "팔"
            self._say(
                f"{names} {what}가 아직 정해지지 않았어요. 설정 파일에 {what}를 먼저 넣어 주세요."
            )
            return
        msg = _fold_tip_only([(a, table[a]) for a in ready]) if fold else ""
        if msg:
            self._say(msg)
            return
        here = set(self.hub.skill_arms())
        if self.assembly is not None:
            here -= self.assembly.holding_arms()
        can = [a for a in ready if a in here]
        left = [a for a in ready if a not in here] if can else []
        ready = can or ready  # 다 못 쓰면 시작 검사가 이유를 말한다
        ready = [a for a in ready if not self._already_there(a, fold)]
        if not ready:
            self._say(f"{_left_note(left)}이미 {what}예요.")
            return
        self.t_active = self.clock()
        if self.question is not None:
            self._drop_question()
        self.gen += 1
        self.thinking = None
        self._go_or_ask("fold" if fold else "standby", tuple(ready), left, seq)

    def _go_or_ask(self, kind: str, arm_ids: tuple, left=(), seq: int | None = None) -> dict:
        """접힌 자세 · 대기 자세로: 사람이 시킨 일이라 바로 (D-18), confirm_commands 면 묻는다.

        left: 시켰지만 지금 못 써서 빼는 팔 (그렇다고 말한다).
        seq: 말을 받은 때의 정지 번호 (없으면 지금). 말하는 사이 정지가 있었으면 시작하지 않는다.
        """
        seq = self._stop_seq() if seq is None else seq
        names = ", ".join(_arm_name(a) for a in arm_ids)
        what = "접힌 자세" if kind == "fold" else "준비 자세"
        # 말은 짧게 (12/14): "팔을 접을게요" · "팔 1을 준비 자세로 옮길게요"
        who = "두 팔을 같이" if len(arm_ids) > 1 else f"{names}을"
        act = "접을" if kind == "fold" else "준비 자세로 옮길"
        skip = _left_note(left)
        if not self.cfg.confirm_commands:
            self._say(f"{skip}{who} {act}게요.")
            if not self._go_now(kind, arm_ids, f"{names} {what}로", seq=seq):
                return {"ok": False, "msg": "지금은 움직이지 않아요 (이유는 말로 알려요)."}
            return {"ok": True, "msg": f"{what}로 옮겨요."}
        prompt = f"{skip}{who} {act}까요?"
        lat = {"asr": None, "plan": None, "gate": None}
        self.question = self._new_q(
            "plan", prompt, text=f"{names} {what}로", plan=None, lat=lat, **{kind: arm_ids}
        )
        self.question["stop_seq"] = seq
        self._ask(prompt)
        return {"ok": True, "msg": f"{prompt} 말이나 글자 칸으로 '응' 하면 움직여요."}

    def _already_there(self, arm_id: str, fold: bool) -> bool:
        """그 팔이 이미 접힌 · 대기 자세인가 (다시 옮기지 않게). 연결 안 됨 · 모르면 False.

        손목이 돌아 있거나 빈 집게가 열려 있으면 아직 아니다 — 옮기는 길이 그것도 맞춘다.
        """
        from app.skills import motion
        from app.skills import standby as sb

        arm = self.hub.skill_arms().get(arm_id)
        if arm is None:
            return False
        if fold:
            return arm_id not in self._fold_arms()
        try:
            q = arm.read_joints()
            if q is None or sb.roll_off(q, self.cfg.roll_deg(arm_id)):
                return False
            # 빈 집게로 확인된 팔만 집게를 본다 (모르면 _start_pose 도 닫지 않는다)
            empty = motion.grip_state(arm) == motion.GRIP_EMPTY
            if empty and sb.grip_open(q, sb.empty_close_pct(arm_id)):
                return False
            goal = self.cfg.standby_mm(arm_id)
            return math.dist(self._standby_kin(arm_id).tip(q)[:3], goal) <= sb.ARRIVE_TOL_MM
        except Exception:
            return False

    def _standby_outside(self, arm_id: str) -> tuple[float, float, float] | None:
        """대기 자세가 있는 팔의 지금 손끝이 Skill 출발 범위 밖이고 복귀 범위 안이면 그 손끝.

        복귀 범위 밖(사람 구역 · 건넴 띠 위 등)이면 묻지 않는다 — 옮길 수 없는 자리라
        Skill 의 안내대로 사람이 옮긴다 (R-standby F1). 받침 가까이 접힌 자세는 묻는다
        (standby.folded, 12/08). 모르면 None.
        """
        from app.skills import motion
        from app.skills import standby as sb

        arm = self.hub.skill_arms().get(arm_id)  # 연결됨 · 원격조작 꺼짐 · 정지 아님
        if arm is None:
            return None
        try:
            q = arm.read_joints()
            if q is None:
                return None
            tip = self._standby_kin(arm_id).tip
            out = sb.start_outside(tip, q, motion.CHECKED_AREA.get(arm_id))
            env = sb.envelope(arm_id)
            able = self.cfg.fold_anywhere or sb.can_start(tip, q, env, arm_id)
            return out if out is not None and able else None
        except Exception:  # 계산이 깨져도 연결 결과는 그대로 — 묻지 않을 뿐
            return None

    def _folded_now(self, arm_id: str) -> bool:
        """팔이 지금 받침 가까이 접힌 자세인가 (standby.folded). 모르면 False."""
        return self._is_folded(self.hub.skill_arms().get(arm_id), arm_id)

    def _offer_standby_outside(self, arm_ids=None, why: str = "", skip_folded=False) -> None:
        """대기 자세가 있는 팔이 출발 범위 밖이면 묻는다. 여럿이면 한 질문으로 (같이 움직임).

        skip_folded: 접힌 자세인 팔은 묻지 않는다 — 준비된 자세이고, 시키면 펴기부터 한다 (R3).
        """
        if self.question is not None or self.hub.busy() or self.hub.estop:
            return
        out = []
        for arm_id, _goal in self.cfg.standby:
            if arm_ids is not None and arm_id not in arm_ids:
                continue
            if skip_folded and self._folded_now(arm_id):
                continue
            tip = self._standby_outside(arm_id)
            if tip is not None:
                out.append((arm_id, tip))
        if not out:
            return
        where = ", ".join(_arm_name(a) for a, _ in out)  # 손끝 mm 는 기록에만
        together = " 같이" if len(out) > 1 else ""
        self._ask_standby(
            tuple(a for a, _ in out),
            f"{why}{where}이 매트 밖이에요. 준비 자세로{together} 옮길까요?",
        )

    def _offer_standby_after(self, job: dict) -> None:
        """Skill 이 출발 범위 밖이라 못 간 팔에 대기 자세가 있으면 옮길지 묻는다."""
        arms: set[str] = set()
        for r in job["m"].get("out") or []:
            arms |= set((getattr(r, "observations", None) or {}).get("start_outside") or {})
        if arms:
            # 접힌 팔은 묻지 않는다 — 준비된 자세이고 다음에 시키면 펴기부터 한다 (R3)
            self._offer_standby_outside(arms, skip_folded=True)

    def _start_standby(self, p: dict, asked: int, known: set) -> None:
        """'응' 뒤: 묻던 팔들을 대기 자세로 같이 옮긴다 (_start_pose)."""
        arm_ids = p["standby"] if isinstance(p["standby"], tuple) else (p["standby"],)
        goals = {a: self.cfg.standby_mm(a) for a in arm_ids}
        if any(v is None for v in goals.values()):
            self._hold(p, asked, "준비 자세가 설정에 없어요.")
            return
        self._start_pose(p, asked, known, "standby", goals)

    def _start_pose(self, p: dict, asked: int, known: set, kind: str, targets: dict) -> None:
        """대기 자세 · 접힌 자세로 팔들을 같이 옮기는 hub 작업 (■ · 손 정지 · 감시 그대로).

        두 팔이 다니는 범위는 x 300 경계의 제 쪽뿐이라 (standby.envelope · fold_envelope)
        같이 움직여도 범위가 겹치지 않는다. 움직이기 전에 모든 팔의 길을 먼저 보고 (dry_run)
        하나라도 못 가면 아무 팔도 움직이지 않는다. 움직이는 중 한 팔이 멈추면 다른 팔도 멈춘다.
        """
        from app.core.types import SkillResult
        from app.skills import motion
        from app.skills import standby as sb

        arm_ids = list(targets)
        free = set(self.hub.follower_ids()) - self.hub.busy_arms() - set(self.hub.arm_stops)
        if self.assembly is not None:
            free -= self.assembly.holding_arms()
        busy = [a for a in arm_ids if a not in free]
        if busy:
            names = ", ".join(_arm_name(a) for a in busy)
            self._hold(p, asked, f"{names}을 지금 쓸 수 없어요 (다른 동작 · 정지 · 조각 쥠).")
            return
        # 말로 시킨 건네기가 정지로 끝나 쥔 채 남은 팔은 조립 목록에 없다 → 집게로 본다 (12/15)
        held = self._holding(arm_ids, unsure=False) if kind == "fold" else []
        if held:
            names = ", ".join(_arm_name(a) for a in held)
            self._hold(
                p,
                asked,
                f"{names}이 조각을 쥐고 있는 것 같아 접지 않을게요. "
                "[종료] 를 누르면 내려놓고 접어요.",
            )
            return
        # 길 바닥 = 매트 위 가장 높은 물체 위 — 작업대를 모르면 움직이지 않는다 (R-standby F3).
        # 모든 팔이 같이 출발하므로 출발 전 한 번 본 작업대로 모두 계획한다 (움직인 팔이 없음).
        # 결과가 낡아 지금 모르면 작업 스레드에서 POSE_WORLD_WAIT_S 까지 새 결과를 기다린다 (12/08)
        read_world = self.parts.world_state
        top0 = sb.obstacle_top(read_world())
        if top0 is None:
            self._step("act", "HOLD", "새 작업대 화면을 기다림")
        kin, hub = self._standby_kin, self.hub
        go = sb.go_standby if kind == "standby" else sb.go_fold
        anywhere = self.cfg.fold_anywhere
        if anywhere:
            self._mark_far(arm_ids)  # 사람 쪽에서 출발하는 팔 — 그 옆 손도 보고 멈추게
        # 다른 팔 쪽에 넘어간 팔이 있으면 그 사이 다른 팔이 움직이지 않게 모두 잡는다
        hold = set(arm_ids)
        if anywhere and self._crossing(arm_ids):
            hold |= set(self.hub.skill_arms())
            if hold - free:
                names = ", ".join(_arm_name(a) for a in sorted(hold - free))
                self._hold(p, asked, f"{names}이 멈춰 있거나 일하는 중이라 지금은 못 옮겨요.")
                return
        rolls = {a: self.cfg.roll_deg(a) for a in arm_ids}  # 손목 돌림 (config wrist_roll)
        # 빈 집게 닫기값 — 쥔 조각이 있는 팔은 위 free 에서 이미 뺐다 (12/09). 실제로 닫는 것은
        # 마지막 집게 걸음이 빈 집게를 확인한 팔만 (motion.grip_state, Codex 재검토 F3 — 아래 work)
        grips = {a: sb.empty_close_pct(a) for a in arm_ids}

        def work(cancelled, arms):
            t = time.time()
            got = {a: (arms or {}).get(a) for a in arm_ids}
            miss = [a for a, arm in got.items() if arm is None]
            if miss:
                names = ", ".join(_arm_name(a) for a in miss)
                why = f"{names}: 쓸 수 있는 팔이 아니에요 (연결 · 원격조작 확인)"
                return [SkillResult("HOLD", None, {"reason": why}, t, t)]
            top, end = top0, time.monotonic() + POSE_WORLD_WAIT_S
            while top is None:  # 새 작업대 결과 기다리기 — 팔은 안 움직인다
                if cancelled():
                    return [SkillResult("HOLD", "ESTOP", {"reason": "정지"}, t, time.time())]
                if time.monotonic() >= end:
                    why = f"작업대 칸 상태를 아직 몰라요 ({POSE_WORLD_WAIT_S:.0f}초 기다림)"
                    obs = {"reason": why, "world_view_missing": True}
                    return [SkillResult("HOLD", "STATE_INVALID", obs, t, time.time())]
                time.sleep(0.2)
                try:
                    top = sb.obstacle_top(read_world())
                except Exception:  # 읽기가 깨지면 모르는 것으로 — 계속 기다린다
                    top = None
            if cancelled():  # 기다리는 사이 ■ · 손 정지 — 보인 직후라도 움직이지 않는다
                return [SkillResult("HOLD", "ESTOP", {"reason": "정지"}, t, time.time())]
            # 놓기 · 다 닫힘으로 빈 집게를 확인한 팔만 닫는다. 모르면 (앱을 막 켬 · 원격조작 뒤 ·
            # 쥔 채 멈춤) 집게 그대로 — 쥔 조각을 조이지 않게
            shut = {
                a: grips[a] if motion.grip_state(got[a]) == motion.GRIP_EMPTY else None
                for a in arm_ids
            }
            plans, starts = {}, {}

            def ask_words(a) -> str:
                return (
                    f"{_arm_name(a)}을 혼자 옮길 수 없는 자리예요. "
                    "원격조작이나 손으로 팔을 매트 로봇 쪽 위로 들어 준 뒤 다시 말해 주세요."
                )

            def lost(a, why):
                """이 팔은 못 간다 — 아무 팔도 움직이지 않는다. 어디서든 접기면 사람에게 부탁."""
                obs = {"arm": a, "reason": why, "others": "다른 팔도 움직이지 않았어요"}
                if anywhere:
                    if a in starts:
                        self.fold_stuck[a] = starts[a]
                    obs["ask"] = ask_words(a)
                return [SkillResult("FAILED", "OUT_OF_REACH", obs, t, time.time())]

            for a in arm_ids:  # 먼저 모든 팔의 길을 본다 — 하나라도 못 가면 아무도 안 움직임
                try:
                    q = got[a].read_joints()
                    if q is not None:
                        starts[a] = [float(v) for v in q]
                    starts[a], plans[a] = sb.plan_for(
                        kind,
                        got[a],
                        a,
                        targets[a],
                        kinematics=kin,
                        obstacle_top_mm=top,
                        roll=rolls[a],
                        close_pct=shut[a],
                        anywhere=anywhere,
                    )
                except ValueError as e:
                    return lost(a, str(e))
            # 모두 제 쪽이면 한꺼번에, 다른 팔 쪽에 넘어간 팔이 있으면 부딪히지 않는 차례로 한 팔씩
            order = [tuple(arm_ids)]
            if anywhere:
                try:
                    order = self._return_order(plans, starts, hold)
                except ValueError as e:
                    return lost(arm_ids[0], str(e))
            # 한 팔씩 갈 때: 앞 팔이 정말 선 자리와 이번에 정말 갈 길로 움직이기 직전에 다시 본다
            way_ok = {
                a: lambda q, plan, a=a: self._way_problem(a, q, plan, hold)
                for g in order
                if anywhere and len(g) == 1
                for a in g
            }
            halt = threading.Event()

            def danger(arm):
                d = motion.danger_check(arm)
                return lambda: d() or (HALT_WORDS if halt.is_set() else "")

            res: dict = {}

            def one(a):
                try:
                    r = go(
                        got[a],
                        a,
                        targets[a],
                        cancelled=cancelled,
                        kinematics=kin,
                        danger=danger,
                        obstacle_top_mm=top,
                        roll=rolls[a],
                        close_pct=shut[a],
                        anywhere=anywhere,
                        path_ok=way_ok.get(a),
                    )
                except Exception as e:  # 한 팔 스레드가 깨져도 다른 팔은 멈추게
                    got[a].stop()
                    now = time.time()
                    r = SkillResult("HOLD", "STATE_INVALID", {"arm": a, "error": str(e)}, t, now)
                if r.status != "SUCCESS":
                    obs = dict(r.observations or {})
                    if r.failure_code == "OUT_OF_REACH" and anywhere:
                        obs["ask"] = ask_words(a)
                    # 다른 팔의 손 정지는 작업 전체를 취소하므로, 이 팔은 그 취소를 먼저 보고 설
                    # 수도 있다 (까닭이 HALT_WORDS 가 아님) — 선 까닭과 그때 세운 팔로 가린다
                    kind_, others = _stop_kind(r), set(hub.arm_stops) & (set(arm_ids) - {a})
                    followed = kind_ == "halt" or (kind_ == "cancel" and bool(others))
                    if followed and a not in hub.arm_stops and not hub.estop:
                        # 제 문제로 선 것이 아니다 — 손 때문에 세운 팔처럼 적어 두면 손이 비킬 때
                        # 같이 풀린다 (안 적으면 사람이 화면에서 풀 때까지 선 채로 남는다, 12/13)
                        obs["halted"] = True
                        if "run_status" in obs and not hub.stop_arm(a, HALT_WORDS):
                            obs["stop_failed"] = True  # 못 세움 → 아래에서 모두 정지
                    r = replace(r, observations=obs)
                    halt.set()
                res[a] = r

            for group in order:
                if halt.is_set() or cancelled():
                    break
                threads = [threading.Thread(target=one, args=(a,), daemon=True) for a in group]
                for th in threads:
                    th.start()
                for th in threads:
                    th.join()
            for a in arm_ids:
                if a not in res:  # 앞 차례 팔이 멈춰서 출발하지 않음
                    now, why = time.time(), {"arm": a, "reason": HALT_WORDS, "halted": True}
                    res[a] = SkillResult("HOLD", "ESTOP", why, t, now)
            out = [res[a] for a in arm_ids]
            if any((r.observations or {}).get("stop_failed") for r in out):
                # 정지 명령 실패 → 모두 정지로 올려 실패를 기록한다 (멀티탭 경고, F2)
                hub.stop_all()
                out = [
                    replace(r, status="HOLD", failure_code="ESTOP")
                    if (r.observations or {}).get("stop_failed")
                    else r
                    for r in out
                ]
            return out

        blocked: list[str] = []
        steps = [{"skill": kind, "args": {"arm": a}} for a in arm_ids]
        started, m = self.hub.start_job(
            f"v2: {p['text']}",
            work,
            pick=self.hub.skill_arms,
            heartbeat_s=self.cfg.heartbeat_s,
            guard=self._start_guard(p, known, blocked),
            arms=hold,
        )
        self._job_started(p, asked, steps, started, m, blocked)

    def _crossing(self, arm_ids) -> bool:
        """이 팔들 중 지금 뼈대가 다른 팔 쪽 (경계 x 300 너머) 인 것이 있는가. 모르면 아니오."""
        from app.skills import standby as sb

        arms = self.hub.skill_arms()
        for a in arm_ids:
            try:
                if sb.line_crosses(a, arms[a].read_joints()):
                    return True
            except Exception:  # 못 읽으면 계획이 거절한다
                continue
        return False

    def _return_order(self, plans: dict, starts: dict, mine) -> list[tuple[str, ...]]:
        """같이 돌아올 팔들의 차례 (standby.return_order). 안 움직이는 팔 자리도 넣어 본다.

        mine: 이 작업이 잡은 팔. 잡지 않은 팔은 언제든 다른 작업으로 움직일 수 있으므로 자리를
        모르는 것으로 본다 — 넘어간 팔이 있으면 거절된다.
        """
        from app.skills import standby as sb

        starts, unknown = dict(starts), set()
        for a, slot in self.hub.follower_ids().items():
            if a in starts:
                continue
            arm = self.hub.arm(slot)
            try:
                q = None if arm is None or a not in mine else arm.read_joints()
            except Exception:
                q = None
            if q is None:
                unknown.add(a)
            else:
                starts[a] = [float(v) for v in q]
        return sb.return_order(plans, starts, unknown)

    def _way_problem(self, arm_id: str, q, plan, mine) -> str:
        """arm_id 가 지금 관절 q 에서 plan 대로 가면 다른 팔과 가까워지나. 괜찮으면 ""."""
        try:
            self._return_order({arm_id: plan}, {arm_id: [float(v) for v in q]}, mine)
        except ValueError as e:
            return str(e)
        return ""

    # ---------- 접힌 자세 (config fold, 12/08) ----------
    def _holding(self, arm_ids, unsure: bool = True) -> list[str]:
        """쥔 것이 있거나 있어 보이는 팔 (접으면 쥔 조각이 끼이거나 떨어진다).

        집게 상태가 '쥠' 으로 적힌 팔과 조립이 쥔 팔. unsure 면 적힌 것이 없는데 집게가 반쯤 닫힌
        팔도 ([종료] 와 같은 기준, Finish._maybe_held). 사람이 시킨 접기는 unsure=False — 놓다가
        손이 빠져 빈 집게가 반쯤 열린 채 남은 팔 (12/14 18) 은 "팔 접어줘" 로만 접을 수 있다.
        관절을 못 읽으면 넣지 않는다 (접기가 다시 읽는다).
        """
        from app.core.finish import Finish
        from app.skills import motion

        arms = self.hub.skill_arms()
        asm = self.assembly.holding_arms() if self.assembly is not None else set()
        out = []
        for a in arm_ids:
            arm = arms.get(a)
            if a in asm:
                out.append(a)
            elif arm is None:
                continue
            elif (st := motion.grip_state(arm)) == motion.GRIP_HELD or (
                unsure and st is None and Finish._maybe_held(a, arm)
            ):
                out.append(a)
        return out

    def _say_holding(self, held: set) -> None:
        """저절로 접지 않은 까닭을 팔마다 한 번만 말한다 (다시 비면 다음에 또 말함)."""
        said = getattr(self, "_held_said", set())
        new = held - said
        self._held_said = set(held)
        if new:
            names = ", ".join(_arm_name(a) for a in sorted(new))
            self._talk(
                f"{names}이 조각을 쥐고 있는 것 같아 접지 않았어요. "
                "[종료] 를 누르면 내려놓고 접어요."
            )

    def _fold_arms(self) -> list[str]:
        """접을 팔: 접힌 자세가 있고 · 쓸 수 있고 (연결 · 정지 아님) · 아직 안 접힌 팔."""
        from app.skills import motion
        from app.skills import standby as sb

        arms = self.hub.skill_arms()
        out = []
        for arm_id, fold_q in self.cfg.fold:
            arm = arms.get(arm_id)
            if arm is None:
                continue
            try:
                tip = self._standby_kin(arm_id).tip
                q = arm.read_joints()
                roll = self.cfg.roll_deg(arm_id)
                # 빈 집게로 확인된 팔만 "집게도 닫혀야 접힌 것" 으로 본다 (모르면 집게는 안 봄)
                empty = motion.grip_state(arm) == motion.GRIP_EMPTY
                grip = sb.empty_close_pct(arm_id) if empty else None
                if sb.at_fold(tip, q, fold_q, roll, grip):
                    continue  # 이미 접혀 있음 (손목 · 집게까지 — 돈 손목 · 열린 집게면 다시 접기)
            except Exception:  # 계산이 깨지면 묻기는 한다 — 움직이기 전에 Skill 이 다시 본다
                pass
            out.append(arm_id)
        return out

    def offer_fold(self) -> dict:
        """접힌 자세로 옮기기: 묻기만 한다. 움직이는 것은 사람이 "응" 한 뒤 (안전 8)."""
        with self._lock:
            self.t_active = self.clock()
            if self.question is not None:
                self._drop_question()
            self.gen += 1
            self.thinking = None
            if not self.cfg.fold:
                msg = "접힌 자세가 설정에 없어요 (config/hanbang_v2.yaml 의 fold)."
                self._note(msg)
                return {"ok": False, "msg": msg}
            msg = _fold_tip_only(self.cfg.fold)
            if msg:
                self._say(msg)
                return {"ok": False, "msg": msg}
            arms = self._fold_arms()
            if not arms:
                msg = "접을 팔이 없어요 (연결 안 됨 · 원격조작 중 · 정지 · 이미 접힘)."
                self._say(msg)
                return {"ok": False, "msg": msg}
            return self._go_or_ask("fold", tuple(arms))

    def _go_now(
        self,
        kind: str,
        arm_ids: tuple,
        text: str,
        rest: bool = False,
        seq: int | None = None,
        todo: int | None = None,
        grip_ok: bool = False,
    ) -> bool:
        """묻지 않고 대기 자세 · 접힌 자세로 (사람이 시킨 일, D-18). 두뇌 잠금 안에서 부른다.

        작업을 시작했으면 True. 막혔으면 (정지 · 손 감지 · 다른 작업) False — 이유는 _hold 가
        말한다. rest: 끝난 뒤 쉬는 자세로 접기 (로봇이 먼저 함, R5).
        seq: 이 정지 번호 뒤로 정지가 있었으면 시작하지 않는다 (없으면 지금 번호).
        todo: 켤 때 접기 · 손 때문에 멈춘 접기 이어 가기 (fold_todo) 의 번째 (0 부터).
        grip_ok: Pico 로 다시 켠 뒤 켤 때 접기 — 손이 비켜 이어 접을 때도 반쯤 닫힌 집게를 접는다.
        """
        lat = {"asr": None, "plan": None, "gate": None}
        extra = {kind: tuple(arm_ids), "rest": True} if rest else {kind: tuple(arm_ids)}
        if todo is not None:
            extra.update(todo=True, tries=todo)
        if grip_ok:
            extra["grip_ok"] = True
        q = self._new_q("plan", "", text=text, plan=None, lat=lat, **extra)
        if seq is not None:
            q["stop_seq"] = seq  # 시작 검사 · hub 잠금 안 guard 가 이 번호와 지금 번호를 본다
        self.t_active = self.clock()
        self._start_skills(q, 0)
        return self.job is not None and self.job["p"] is q

    def _start_fold(self, p: dict, asked: int, known: set) -> None:
        """'응' 뒤: 묻던 팔들을 접힌 자세로 같이 옮긴다 (_start_pose)."""
        folds = {a: self.cfg.fold_joints(a) for a in p["fold"]}
        if any(v is None for v in folds.values()):
            self._hold(p, asked, "접힌 자세가 설정에 없어요.")
            return
        msg = _fold_tip_only(folds.items())
        if msg:
            self._hold(p, asked, msg)
            return
        self._start_pose(p, asked, known, "fold", folds)

    # ---------- 끝난 뒤 쉬는 자세로 (R5 · WBS R.4, 12/09) ----------
    def _rest_due(self, seq: int | None = None) -> None:
        """할 일이 잘 끝났다 — rest_fold_s 동안 조용하면 접힌 자세로 옮길 때를 센다.

        seq: 그 일을 시작할 때 정지 번호 (없으면 지금). 그 뒤 정지가 있었으면 접지 않는다.
        """
        told, self.fold_after = self.fold_after, False
        self.rest_wait_once = 0.0 if told else None  # "○○ 하고 접어" — 바로 접는다
        if (self.cfg.rest_fold_s is None and not told) or not self.cfg.fold or self.fin.on:
            return  # 종료하는 중이면 접을 팔 · 두는 팔은 종료가 정한다
        self.rest_since = self.clock()
        self.rest_seq = self._stop_seq() if seq is None else seq

    def begin_close(self) -> None:
        """앱을 끄기 시작함 (server.begin_close). 로봇이 먼저 하는 움직임(쉬는 자세로 접기)과
        기다렸다 시작할 일을 버린다 — 끄는 사이 팔이 새로 움직이지 않게 (Codex P1)."""
        self.closing = True  # 잠금 전에 — tick · hub guard 가 바로 본다
        with self._lock:
            self.rest_since = None
            self.rest_pending = None
            self.fold_todo = None
            self.waiting = None  # 기다리는 스레드는 토큰이 바뀐 것을 보고 그냥 끝난다
            self.regrasp = None  # 놓친 집기 한 번 더도 버린다 (R-errand 3 N1)
            self.fin.close()
            job = self.job
            if job is not None and self._own_job(job) and not job["m"]["done"]:
                # 이미 guard 를 지난 접기 · 자동 정리도 다음 걸음(길 보기 · 첫 명령) 전에 멈춘다
                # (재검토 F7). guard 는 closing 을 보므로, 이 잠금을 쥔 뒤에는 새로 시작되지 않는다
                job["m"]["cancel"] = job["m"]["quit"] = True

    def _mouth_fails(self) -> int:
        """입 스레드가 소리 내기에 실패한 횟수 (입 스레드가 없으면 0)."""
        try:
            return int(getattr(self.voice, "say_failures", 0) or 0)
        except Exception:
            return 0

    def _mouth_cuts(self) -> int:
        """끼어들기로 말이 끊긴 횟수 (입 스레드가 없으면 0)."""
        return int(getattr(self.voice, "say_cuts", 0) or 0)

    def _mouth_busy(self) -> bool:
        """넣은 말을 아직 소리 내는 중인가 (귀 · 입 스레드가 없으면 자막뿐 — False)."""
        busy = getattr(self.voice, "mouth_busy", None)
        if not callable(busy):
            return False
        try:
            return bool(busy())
        except Exception:
            return False

    def _torque_all_on(self) -> bool:
        """쓸 수 있는 팔로워가 모두 토크 켜짐인가 (모터에서 읽음). 모르면 False.

        STS3215 는 토크를 꺼도 목표를 받으면 다시 켜진다 — 사람이 토크를 끄고 팔을 받치고 있으면
        로봇이 먼저 움직이지 않는다 (Codex P1, robot.stop 설명).
        """
        for arm in self.hub.skill_arms().values():
            try:
                if arm.read_torque() is not True:
                    return False
            except Exception:
                return False
        return True

    def _danger_to(self, arm_ids) -> set[str]:
        """arm_ids 중 지금 손 때문에 움직이면 안 되는 팔 (어느 팔인지 모르는 손이면 모두)."""
        bad = {arm for _, arm in self._known_danger()}
        return set(arm_ids) if None in bad else set(arm_ids) & bad

    def _rest_check(self, seq: int | None, only=None, grip_ok=False) -> tuple[str, list[str]]:
        """쉬는 자세로 접어도 되는지 — ("go", 접을 팔) · ("wait", []) · ("cancel", []) ·
        ("stopped", []) (정지 · 끄는 중). 두뇌 잠금 안에서 부른다.

        only: 켤 때 접기 · 이어 접기 (fold_todo) 에서 접을 팔. 이때는 손이 보여도 그 팔 가까이만
        아니면 간다 (12/11 결정) — 가까운 팔은 빼고, 손이 비킨 뒤에 접는다.
        grip_ok: Pico 로 다시 켠 뒤 켤 때 접기 — 집게가 반쯤 닫힌 팔도 접는다 (12/17 결정).
        집게가 '쥠' 으로 적힌 팔 · 조립이 쥔 팔은 그래도 접지 않는다.
        """
        from app.skills import standby as sb

        hub = self.hub
        if self.closing or seq != self._stop_seq() or hub.estop:
            return "stopped", []  # 정지가 있었다 · 끄는 중 — 저절로 움직이지 않는다
        if (
            self.job is not None
            or self.ear in ("부름 받음", "듣는 중", "생각 중")  # 사람이 말하는 중
            or self.question is not None
            or self.thinking is not None
            or self.waiting is not None
            or hub.busy()
            or hub.arm_stops
            or any(hub.teleop.values())
            or (self.errand is not None and self.errand.ended is None)  # 정리가 남음 — 다 하고 접기
            or (
                self.assembly is not None and (self.assembly.active or self.assembly.holding_arms())
            )
        ):
            return "wait", []
        if only is not None and not self._screen_on():
            return "wait", []  # 화면이 아직 안 열림 · 끊김 — 출발해도 감시기가 중간에 세운다
        if _fold_tip_only(self.cfg.fold):
            return "cancel", []
        if not self._torque_all_on():
            return "cancel", []  # 사람이 토크를 끄고 팔을 만지는 중일 수 있다
        arms = self._fold_arms()
        if only is not None:
            arms = [a for a in arms if a in only]
        # 쥔 것이 있거나 있어 보이는 팔은 저절로 접지 않는다 (12/14 17 · 12/15 쥔 채 접음)
        held = set(self._holding(arms, unsure=not grip_ok))
        self._say_holding(held)
        arms = [a for a in arms if a not in held]
        if not arms:
            return "cancel", []  # 이미 접힘 · 쓸 팔 없음
        if self._calib_block() is not None:
            return "wait", []  # 정면 카메라 보정 — 검사가 끝나고 맞을 때까지 (결정 2-3)
        if self.cfg.fold_anywhere:
            self._mark_far(arms)
        if only is not None and self._hand_block() is None:
            near = self._danger_to(arms)
            arms = [a for a in arms if a not in near]
            if not arms:
                return "wait", []
        elif self._hand_block() is not None or self._known_danger():
            return "wait", []  # 손 — 비킬 때까지
        try:
            top = sb.obstacle_top(self.parts.world_state())
        except Exception:
            top = None
        if top is None:
            return "wait", []  # 작업대 높이를 모름 — 보일 때까지
        return "go", arms

    def _screen_on(self) -> bool:
        """화면 신호가 heartbeat_s 안에 왔나 (신호를 안 보는 설정이면 참)."""
        hs, beat = self.cfg.heartbeat_s, getattr(self.hub, "last_beat", None)
        return not hs or (beat is not None and time.time() - beat <= hs)

    REST_SAY_MAX_S = 20.0  # 접는다는 말을 다 하기를 기다리는 최대 시간 — 넘으면 움직이지 않음

    def _maybe_rest_fold(self) -> None:
        """할 일이 잘 끝나고 rest_fold_s 동안 아무 일이 없으면 접힌 자세로 옮긴다 (R5).

        로봇이 먼저 하는 움직임이라 움직이기 전에 말하고, 그 말이 다 나온 뒤에 처음부터 다시 보고
        움직인다 (_rest_go). 사람이 시킨 접기와 같은 길 (_start_pose: 저속 · 모든 팔 길 먼저
        보기 · 손 정지 · ■)이고, hub 잠금 안 guard 는 손이 하나라도 보이거나 토크가 꺼진 팔이
        있으면 시작하지 않는다.
        - 새 말 · 질문 · 작업 · 기다림 · 조립 · 원격조작 · 팔 정지가 있으면 하지 않는다.
        - 그 일을 시작한 뒤 ■ 이 눌렸거나 끄는 중이면 이번 셈은 버린다 (풀어도 저절로 안 움직임).
        - 토크가 꺼진 팔이 있으면 이번 셈은 버린다.
        - 손 감지를 모르거나 위험한 손이 보이거나 작업대 높이를 모르면 말없이 기다린다.
        - 한 번 시작했으면 (막혔어도) 다음 할 일이 잘 끝날 때까지 다시 하지 않는다.
        """
        if self.rest_pending is not None:
            self._rest_go()
            return
        since, wait = self.rest_since, self.cfg.rest_fold_s
        if self.rest_wait_once is not None:
            wait = self.rest_wait_once
        if since is None or wait is None:
            return
        if self.closing or self.rest_seq != self._stop_seq() or self.hub.estop:
            self.rest_since = None
            return
        now = self.clock()
        if now < self.rest_next or now - (max(since, self.t_active) if wait else since) < wait:
            return
        state, arms = self._rest_check(self.rest_seq)
        if state in ("cancel", "stopped"):
            self.rest_since = None
            return
        if state == "wait":
            return
        self.rest_since = self.rest_wait_once = None
        names = ", ".join(_arm_name(a) for a in arms)
        together = " 같이" if len(arms) > 1 else ""
        quiet = f"할 일이 끝나고 {wait:.0f}초 조용함" if wait else "할 일이 끝남"
        self._step("see", "OBSERVE", f"봄: {quiet} → 접힌 자세로 (R5)")
        self._say_then_fold(
            f"할 일이 없어서 {names}을{together} 접을게요." if wait else FOLD_SAY,
            arms,
            self.rest_seq,
        )

    def _say_then_fold(self, words: str, arms: list[str], seq: int | None, todo=None) -> None:
        """접는다고 말하고, 그 말이 다 나오면 접는다 (_rest_go). todo: fold_todo 면 그 dict."""
        fails = self._mouth_fails()  # 말하기 전에 — 이 경고가 실패했는지 보려고 (재검토 F5)
        self._say(words)
        self.rest_pending = {
            "todo": todo,
            "arms": arms,
            "seq": seq,
            "gen": self.gen,
            "t_active": self.t_active,
            "t": self.clock(),
            "fails": fails,
        }
        self._rest_go()

    def _rest_go(self) -> None:
        """접는다고 말한 것이 다 나왔으면 처음부터 다시 보고 접기를 시작한다 (Codex P1 — 실제
        말하기는 줄에 넣고 바로 돌아오므로, 팔이 경고보다 먼저 움직이지 않게)."""
        pend = self.rest_pending
        todo = pend.get("todo")

        def again() -> None:
            """조건이 바뀌었다 — 조금 뒤 처음부터 (다시 말한 뒤 움직임)."""
            self.rest_next = self.clock() + self.REST_AGAIN_S
            if todo is None:
                self.rest_since, self.rest_seq = self.clock(), pend["seq"]

        stopped = self.closing or pend["seq"] != self._stop_seq() or self.hub.estop
        if not stopped and self._mouth_busy():
            if self.clock() - pend["t"] < self.REST_SAY_MAX_S:
                return  # 아직 말하는 중
            self.rest_pending = None  # 말이 끝나지 않는다 — 움직이지 않고 셈을 처음부터
            again()
            self._note("말이 끝나지 않아 팔을 접지 않았어요.")
            return
        self.rest_pending = None
        if self.gen != pend["gen"] or self.t_active != pend["t_active"]:
            again()  # 사람이 말했다 — 그 말 먼저
            return
        if self._mouth_fails() != pend.get("fails", 0):
            # 소리 내기가 실패했다 — 경고가 안 들렸을 수 있으니 움직이지 않는다 (재검토 F5).
            # 스피커가 고쳐지고 다음 일이 잘 끝나야 다시 센다
            self._note("접는다는 말을 소리로 내지 못해 팔을 접지 않았어요.")
            self.fold_todo = None
            return
        state, arms = self._rest_check(
            pend["seq"],
            None if todo is None else todo["arms"],
            grip_ok=todo is not None and bool(todo.get("grip_ok")),
        )
        if state == "stopped":
            return  # 정지 · 끄기 — 정지가 따로 말한다
        if todo is not None and state == "go" and set(pend["arms"]) <= set(arms):
            arms = pend["arms"]  # 그사이 갈 수 있는 팔이 늘었다 — 말한 팔부터
        if state != "go" or arms != pend["arms"]:
            # 손 · 작업대 — 비키면 셈을 처음부터 다시 (다시 말한 뒤 움직임)
            if state == "wait" or (
                state == "go" and (todo is not None or not self.cfg.rest_fold_s)
            ):
                again()
            elif todo is not None:
                self.fold_todo = None  # 토크를 끔 · 이미 접힘 — 다시 켜도 저절로 하지 않는다
            if todo is None and self.cfg.rest_fold_s:
                self._say("지금은 팔을 접지 않을게요.")
            return
        names = ", ".join(_arm_name(a) for a in arms)
        self.rest_ws = self.parts.world_state()  # 접는 중 시킨 일의 조각 자리 비교용 (재검토 F11)
        go = self._go_now(
            "fold",
            tuple(arms),
            f"{names} 접힌 자세로",
            rest=True,
            seq=pend["seq"],
            todo=None if todo is None else todo["tries"],
            grip_ok=todo is not None and bool(todo.get("grip_ok")),
        )
        if todo is None:
            return
        if go:
            todo["arms"] = todo["arms"] - set(arms)
            if not todo["arms"]:
                self.fold_todo = None
        else:
            again()

    # ---------- 켜면 접기 (start_fold, 12/11 결정) · 손 때문에 멈춘 접기 이어 가기 ----------
    REST_AGAIN_S = 3.0  # 접으려다 손 등으로 그만뒀을 때 다시 말하기까지

    def _todo_start_fold(self) -> set[str]:
        """방금 연결된 팔 중 앱을 켠 뒤 처음 보는 팔을 '켤 때 접기' 에 넣고 그 팔들을 돌려준다."""
        if not self.cfg.start_fold or not self.cfg.fold or _fold_tip_only(self.cfg.fold):
            return set()
        here = set(self.hub.skill_arms())
        new = {a for a, _ in self.cfg.fold if a in here} - self.fold_seen
        if new:
            self.fold_seen |= new
            old, seq = self.fold_todo, self._stop_seq()
            # 정지 전에 적은 것은 이어받지 않는다 (■ 로 그만둔 접기를 되살리지 않게)
            keep = old["arms"] if old is not None and old["seq"] == seq else set()
            self.fold_todo = {"arms": keep | new, "seq": seq, "tries": 0}
            if self.pico_restarted:
                self.fold_todo["grip_ok"] = True  # 반쯤 닫힌 집게도 접기 (12/17 결정)
        return new

    def _keep_fold(self, job: dict, statuses: list[str]) -> bool:
        """로봇이 먼저 접다가 손 때문에 멈췄으면 손이 비킨 뒤 이어 접게 적어 둔다 (결정 3-2).

        그사이 새 말 · ■ 정지가 있었거나 RESUME_MAX 번 이어 했으면 하지 않는다.
        """
        p = job["p"]
        n = int(p.get("tries", 0))
        if not p.get("rest") or not p.get("fold") or n >= RESUME_MAX or self.closing:
            return False
        if job.get("gen") != self.gen or job.get("seq") != self._stop_seq():
            return False
        done = {a for a, st in zip(p["fold"], statuses, strict=False) if st == "SUCCESS"}
        left = set(p["fold"]) - done
        if not left or _own_trouble(job["m"], left):
            return False  # 모터 위험 · 통신 실패로 선 팔 — 손이 비켜도 저절로 다시 하지 않는다
        old = self.fold_todo
        more = old["arms"] if old is not None and old["seq"] == job["seq"] else set()
        self.fold_todo = {"arms": left | more, "seq": job["seq"], "tries": n + 1}
        if p.get("grip_ok") or (old is not None and old.get("grip_ok") and more):
            self.fold_todo["grip_ok"] = True
        return True

    def _maybe_todo_fold(self) -> None:
        """켤 때 접기 · 이어 접기: 조건이 되면 "팔을 접을게요" 하고 접는다 (tick, 두뇌 잠금 안).

        쉬는 자세로 접기 (_maybe_rest_fold) 와 같은 검사 · 같은 길. 다른 것은 손 하나 — 그 팔 가까이
        손만 기다린다. 손 감지 · 작업대 · 보정 검사가 아직이면 말없이 기다린다.
        """
        todo = self.fold_todo
        if todo is None or self.rest_pending is not None:
            return  # 말하는 중이면 _maybe_rest_fold → _rest_go 가 잇는다
        if self.closing or todo["seq"] != self._stop_seq() or self.hub.estop:
            self.fold_todo = None
            return
        if self.clock() < self.rest_next:
            return
        state, arms = self._rest_check(todo["seq"], todo["arms"], grip_ok=bool(todo.get("grip_ok")))
        if state in ("cancel", "stopped"):
            self.fold_todo = None  # 이미 접혀 있음 · 토크를 끔 · 정지
            return
        if state == "wait":
            return
        what = "켜고 연결됨" if not todo["tries"] else "손이 비킴"
        self._step("see", "OBSERVE", f"봄: {what} → 접힌 자세로")
        self._say_then_fold(
            FOLD_SAY if not todo["tries"] else FOLD_AGAIN_SAY, arms, todo["seq"], todo
        )

    # ---------- 카메라 보정이 크게 틀어지면 팔 막기 (결정 2-3) ----------
    def _calib_bad(self) -> str | None:
        """정면 카메라 보정이 분명히 틀어져 팔을 막는 까닭. 아니면 None (검사가 없어도 None)."""
        if self.calib is None or self.cfg.calib_block_mm is None:
            return None
        try:
            return self.calib.block_reason()
        except Exception:
            return None

    def _calib_checking(self) -> bool:
        """정면 카메라가 막 (다시) 연결돼 첫 보정 검사가 아직인가 (1~2초)."""
        if self.calib is None or self.cfg.calib_block_mm is None:
            return False
        try:
            return bool(self.calib.checking())
        except Exception:
            return False

    def _calib_block(self) -> str | None:
        """지금 보정 때문에 새 작업을 시작하면 안 되는 까닭 (틀어짐 · 첫 검사 전). 없으면 None."""
        bad = self._calib_bad()
        if bad is None and self._calib_checking():
            return "정면 카메라 보정을 확인하는 중이에요. 잠시 뒤 다시 말해 주세요."
        return bad

    def _say_calib_block(self) -> None:
        """막힌 것은 한 번 말하고, 풀리면 화면에만 적는다 (tick)."""
        why = self._calib_bad()
        if why == self._calib_said:
            return
        self._calib_said = why
        if why is None:
            self._note("보정이 맞아서 팔을 다시 움직일 수 있어요.")
            return
        self._step("see", "HOLD", f"봄: {why}")
        self._talk(why)

    REST_WAIT_S = 30.0  # 쉬는 자세로 접는 중에 시킨 일을 기다려 주는 최대 시간
    TIDY_WAIT_S = 60.0  # 자동 정리로 조각 하나를 옮기는 중에 시킨 일을 기다려 주는 최대 시간

    @staticmethod
    def _own_job(job: dict) -> bool:
        """로봇이 스스로 시작한 작업인가 (쉬는 자세로 접기 · 자동 정리) — 그 사이 사람이 시킨 일은
        거절하지 않고 이 작업이 끝난 뒤 한다."""
        e = job["p"].get("errand")
        return bool(job["p"].get("rest") or (isinstance(e, er.Errand) and e.auto))

    def _rest_ok(self, job: dict) -> bool:
        """쉬는 자세로 접기 (자동 정리 한 조각) 가 정지 · 손 정지 · 실패 없이 다 끝났는가."""
        m = job["m"]
        outs = m["out"] or []
        return (
            bool(m["done"])
            and not m["error"]
            and not m.get("lost")
            and job.get("stopped") is None
            and not self.hub.estop
            and bool(outs)
            and all(r.status == "SUCCESS" for r in outs)
        )

    def _plan_sources(self, p: dict) -> list | None:
        """접기를 기다리기 전 이 일의 집을 조각 자리 (Codex P2 · 재검토 F11).

        먼저 이 말을 검사한 작업대(src0), 없으면 지금 작업대 · 접기 직전 작업대로 검사해 본다.
        대기 · 접기 · 집을 조각이 없는 계획이면 None (비교할 것 없음). 집을 조각이 있는데 어느
        작업대로도 자리를 알 수 없으면 [] — 다 접은 뒤 같은 조각인지 모르므로 하지 않는다.
        """
        if p.get("standby") or p.get("fold") or not p.get("plan"):
            return None
        steps = list(p["plan"].get("steps") or [])
        if not any((s.get("args") or {}).get("object_id") or s.get("object_id") for s in steps):
            return None
        if p.get("src0") is not None:
            return p["src0"]
        for ws in (self.parts.world_state(), self.rest_ws):
            if ws is None:
                continue
            try:
                g = self._gate(p["text"], p["plan"], p.get("check", True), ws)
            except Exception:
                continue
            if g.get("v") == "OK" and g.get("checked") is not None:
                return _sources(g["checked"]["steps"], ws)
        return []

    def _after_rest(
        self, job: dict, resume: Callable[[], None], hold: Callable[[str], None]
    ) -> None:
        """두뇌 잠금 안에서 부른다. 쉬는 자세로 접는 작업 · 자동 정리로 옮기던 조각이 잘 끝나면
        resume (시킨 일 시작 검사를 처음부터 다시). 못 끝냈거나 너무 오래 걸리면 hold(이유) —
        시작하지 않는다 (Codex P1).
        그 사이 새 말 · 정지 · 끄기가 오면 말없이 버린다. 팔은 기다리는 동안 새로 안 움직인다.
        """
        gen0, seq0, m = self.gen, self._stop_seq(), job["m"]
        if job["p"].get("rest"):
            what, wait_s = "접기", self.REST_WAIT_S
            step = "팔 접는 중 — 다 접은 뒤 시작"
            words = "팔을 접는 중이에요. 다 접으면 바로 시작할게요."
            late = "팔을 접는 데 오래 걸려 시작하지 않았어요. 다시 말해 주세요."
            bad = "팔을 다 접지 못해서 시작하지 않았어요. 다시 말해 주세요."
        else:
            what, wait_s = "정리", self.TIDY_WAIT_S
            step, words, late, bad = TIDY_STEP, TIDY_WORDS, TIDY_LATE, TIDY_BAD
        token = {"what": what, "since": self.clock(), "gen": gen0, "seq": seq0}
        self.waiting = token
        self._step("act", "VALIDATE", f"기다림: {step}")
        self._talk(words)
        poll_s = self.WAIT_POLL_S

        def run() -> None:
            end = time.monotonic() + wait_s
            while True:
                time.sleep(poll_s)
                with self._lock:
                    if self.waiting is not token:
                        return
                    if self.closing or self.gen != gen0 or self._stop_seq() != seq0:
                        self.waiting = None
                        return
                    if not m["done"] and time.monotonic() < end:
                        continue
                    self.waiting = None
                    try:
                        if not m["done"]:
                            hold(late)
                        elif not self._rest_ok(job):
                            hold(bad)
                        else:
                            resume()
                    except Exception as e:
                        self._step("act", "HOLD", f"{what} 뒤 시작 오류: {type(e).__name__}: {e}")
                        self._talk("시작하지 못했어요. 다시 말해 주세요.")
                    return

        self.wait_spawn(run)

    def standby_note(self, arm_id: str) -> dict:
        """설정 탭 [지금 자세 기록]: 지금 손끝을 설정 파일 모양으로 보여 준다 (파일은 안 씀).

        손목 돌림(관절 5)도 wrist_roll 모양으로 같이 보여 준다 (roll_line).
        손목이 반듯할 때 재서 넣는다.
        """
        from app.core import config_v2 as cv

        slot = self.hub.follower_ids().get(arm_id)
        arm = self.hub.arm(slot) if slot else None
        if arm is None:
            return {"ok": False, "msg": f"{_arm_name(arm_id)}이 연결돼 있지 않아요."}
        try:
            q = self.hub.joints(slot) or arm.read_joints()
            if q is None:
                return {"ok": False, "msg": "관절을 읽지 못했어요."}
            tip = self._standby_kin(arm_id).tip
            x, y, z = (round(float(v), 1) for v in tip(q)[:3])
            from app.skills import standby as sb

            is_folded = sb.folded(tip, q, arm_id)
        except Exception as e:
            return {"ok": False, "msg": f"손끝 계산 실패: {type(e).__name__}: {e}"}
        fold_line = None
        if is_folded:  # 받침 가까이 — 접힌 자세(fold) 값도 같이 보여 준다 (대기 자세 값은 그대로)
            fold_line = f"{arm_id}: {[round(float(v), 1) for v in q[:5]]}"
        line = f"{arm_id}: [{x}, {y}, {z}]"
        roll = round(float(q[4]), 1)
        roll_line = f"{arm_id}: {roll}"
        try:
            cv.from_dict({"wrist_roll": {arm_id: roll}})
            roll_ok = ""
        except ValueError as e:
            roll_ok = f" (이 값은 못 써요: {e})"
        try:
            cv.from_dict({"standby": {arm_id: [x, y, z]}})
            ok_text = "이 값은 쓸 수 있어요."
        except ValueError as e:
            ok_text = f"이 값은 지금은 못 써요: {e}"
        out = {
            "ok": True,
            "line": line,
            "roll_line": roll_line,
            "msg": f"{line}  ← config/hanbang_v2.yaml 의 standby 에 붙여 넣고 앱을 다시 켜세요. "
            + ok_text
            + f" 손목 돌림: {roll_line}  ← 손목이 반듯하면 wrist_roll 에 붙여 넣기.{roll_ok}",
        }
        if fold_line is not None:
            out["fold_line"] = fold_line
            out["msg"] += f" 접힌 자세로 쓰려면: {fold_line}  ← fold 에 붙여 넣기."
        return out

    # ---------- 조립 (건넴 띠 건네기, D-14 · D-20) ----------
    def attach_assembly(
        self,
        make_skill,
        settings,
        storage_arm,
        handover_slot=None,
        bench=None,
        loose_above_y=None,
        retry_other=False,
    ) -> asm.Assembly:
        """조립 흐름을 끼운다 (runtime). settings = band_handover.Settings.

        멈춘 손 기준(still) · 팔 하나 정지 자동 풀림 횟수(release_frames)도 이 설정으로 바꾼다.
        handover_slot: 팔 → 전달 칸 id (손이 없으면 놓는 곳). bench: 다음 것 고르기 (기본 소마).
        loose_above_y: 이 y 보다 로봇 쪽이면 칸 밖 조각도 집는다 (None = 수납칸 조각만).
        retry_other: 빗나가면 새 사진 · 다른 잡는 법으로 다시 집는다.
        """
        self.still = hz.StillTracker(settings.still_window_s, settings.still_tol_mm)
        self.release_frames = settings.release_frames
        self.assembly = asm.Assembly(
            self.hub,
            make_skill,
            settings,
            world_state=self.parts.world_state,
            storage_arm=storage_arm,
            gate=self._assembly_gate,
            guard=self._assembly_guard,
            hands=lambda: self.hand_seen[1] if self._hand_fresh() else None,  # 오래되면 모름
            clock=self.clock,
            heartbeat_s=self.cfg.heartbeat_s,
            bench=bench,
            used=self._assembly_used,
            handover_slot=handover_slot,
            unfold=self._assembly_unfold,
            fold=self._assembly_fold,
            palm_look=lambda: None if self.palm_look is None else self.palm_look(),
            loose_above_y=loose_above_y,
            retry_other=retry_other,
            note=self.log.note,
        )
        return self.assembly

    def _assembly_unfold(self, r, arms, ws, cancelled, resume: str | None = None):
        """조립 집기(작업 스레드)가 팔 자세 때문에 계획에서 멈췄으면 그 팔을 대기 자세로 편다 (R3).

        펼 것이 아니면 False, 폈으면 True, 못 폈으면 그 결과 (observations["unfold"]).
        "조립 시작" 이 확인이다 — 따로 묻지 않는다. 길 · 손 · 정지 검사는 _unfold 와 같다.
        resume: 펴다가 손으로 섰고 사람이 "이어 갈까요?" 에 "응" 한 팔 (B5, r 없음). 반쯤 편 자세는
        접힌 자세도 출발 범위 밖도 아닐 수 있다 — 그 팔을 그대로 대기 자세까지 편다 (Codex B5-F3 ·
        B5-NEW1). 길은 _unfold 가 지금 관절에서 다시 본다.
        """
        if resume:
            ok = resume in (arms or {}) and self.cfg.standby_mm(resume) is not None
            targets = [resume] if ok else []
        else:
            targets = self._unfold_targets(r, arms)
        if not targets:
            return False
        bad = self._unfold(targets, arms, ws, cancelled)
        return True if bad is None else bad

    def _assembly_fold(self, arm_id: str, arms, ws, cancelled) -> str | None:
        """조립 집기가 빈 집게로 놓친 뒤 그 팔을 접힌 자세로 (작업 스레드, 12/17 사용자).

        접었으면 None, 못 접었으면 까닭. 빈 집게를 확인한 팔만 접는다 (쥐었을 수 있으면 접지 않음).
        길 · 속도 · 정지 검사는 사람이 시킨 접기 (_start_pose) 와 같은 standby.go_fold 를 쓴다.
        """
        from app.skills import motion
        from app.skills import standby as sb

        arm = (arms or {}).get(arm_id)
        fold_q = self.cfg.fold_joints(arm_id)
        if arm is None or fold_q is None or _fold_tip_only(self.cfg.fold):
            return "접힌 자세 설정 없음"
        if motion.grip_state(arm) != motion.GRIP_EMPTY:
            return "빈 집게를 확인하지 못함"
        top = sb.obstacle_top(ws)
        if top is None:
            return "작업대 높이를 모름"
        anywhere = self.cfg.fold_anywhere
        kw = {
            "kinematics": self._standby_kin,
            "obstacle_top_mm": top,
            "roll": self.cfg.roll_deg(arm_id),
            "close_pct": sb.empty_close_pct(arm_id),
            "anywhere": anywhere,
        }
        try:
            sb.plan_for("fold", arm, arm_id, fold_q, **kw)  # 움직이기 전에 길을 본다
        except ValueError as e:
            return str(e)
        mine = {arm_id}
        r = sb.go_fold(
            arm,
            arm_id,
            fold_q,
            cancelled=cancelled,
            path_ok=(lambda q, plan: self._way_problem(arm_id, q, plan, mine))
            if anywhere
            else None,
            **kw,
        )
        if r.status == "SUCCESS":
            return None
        return str((r.observations or {}).get("reason") or r.failure_code or r.status)

    def _assembly_used(self) -> list[str] | None:
        """사람이 쓴 조각 순서 — 조립 흐름에 넘기는 얇은 층 (next-piece-flow.md 3-1).

        두뇌의 "쓴 조각" 목록 `used_pieces()` (전달 칸에서 사라짐 · 손에 건넴, 조각 종류를 쓴
        순서대로, v2-nudge-fix 7e27c42) 를 그대로 넘긴다. 없으면 None (→ 건넨 것 = 쓴 것).
        """
        fn = getattr(self, "used_pieces", None)
        if not callable(fn):
            return None
        got = fn()
        return None if got is None else list(got)

    def _start_assembly(
        self, text: str, waited: bool = False, after_rest: bool = False, first: str | None = None
    ) -> None:
        """ "조립 시작": 이 말이 확인이다 (D-01). 팔은 tick() 에서 조립 흐름이 움직인다.

        새 조립이면 먼저 "조각 전달을 시작할까요?" 를 묻는다 (F3). first 는 그 대답:
        "robot" = 로봇이 첫 조각부터, "person" = 사람이 첫 조각을 가져간 뒤 두 번째 조각부터
        (두 번째 조각은 다시 묻지 않는다). 대답 뒤에도 아래 검사를 다시 한다.

        손 감지 · 작업대 보기가 잠깐 결과를 못 냈으면 기다렸다가 다시 본다 (R4, waited).
        쉬는 자세로 접는 중이면 다 접은 뒤 시작한다 — 조립이 다른 팔을 먼저 움직이지 않게
        (Codex P2).
        """
        lat = {"asr": None, "plan": None, "gate": None}
        if self.fin.on:
            self._say(BUSY_SAY, "HOLD")
            return
        job = self.job
        if not after_rest and job is not None and not job["m"]["done"] and self._own_job(job):

            def hold(why: str) -> None:
                self._step("act", "HOLD", f'조립 시작 안 함: "{text}"')
                self._event(text, "FAILED", dict(lat, motion=None))
                self._say(why, "HOLD")

            self._after_rest(
                job,
                lambda: self._start_assembly(text, waited=waited, after_rest=True, first=first),
                hold,
            )
            return
        why = words = None
        what = None if waited or self.hub.estop else self._transient_unknown()
        if what is not None:
            self._wait_then(what, lambda: self._start_assembly(text, waited=True, first=first))
            return
        if self.hub.estop:
            why = "정지 상태라 조립을 시작하지 않았어요. 화면에서 정지를 풀어 주세요."
        elif not self._hand_fresh():
            why = (
                "손 감지가 안 돌아서 조립을 시작하지 않았어요. "
                "정면 카메라와 손 모델을 확인해 주세요."
            )
        elif (bad := self._calib_block()) is not None:
            why = bad
        elif self.parts.world_state() is None:
            why = "작업대 칸 상태를 아직 몰라서 조립을 시작하지 않았어요."
            words = "잠시 뒤 ‘조립 시작’이라고 다시 말해 주세요."
        if why:
            self._step("act", "HOLD", f'조립 시작 안 함: "{text}" ({why})')
            self._event(text, "FAILED", dict(lat, motion=None))
            self._say(words or self._waited_words({"waited": waited}) + why, "HOLD")
            return
        resume = asm.is_resume(text)
        if resume:
            if self.assembly.ending:
                self._say("조립을 마무리하고 있어요.", "HOLD")
                return
            if self.assembly.active:
                # 판독을 기다리느라 멈춰 있으면 판독 없이 이어 가고, 아니면 기다리는 이유를 말한다
                go = self.assembly.go_without_cube()
                why = "" if go else self.assembly.why_waiting()
                self._say(go or f"이미 조립을 진행하고 있어요. {why}".strip(), "HOLD")
                return
            if self.assembly.is_new():
                self._say("이어서 할 조립이 없어요. ‘조립 시작’으로 새로 시작해 주세요.", "HOLD")
                return
        if first is None and self.assembly.is_new():
            self._step("ask", "ASK", f'조립 시작 전 첫 조각을 물음: "{text}"')
            self.question = self._new_q("asm_start", START_ASK, text=text, plan=None, lat=lat)
            self._ask(START_ASK)
            return
        self._step("act", "EXECUTE", f'조립 시작: "{text}" (이 말이 확인 — 조각마다 가드레일 검사)')
        self._event(text, "OK", lat)
        self.rest_since = None  # 새 일 — 조립이 잘 끝나야 다시 센다 (Codex P1)
        self.rest_pending = None
        self.fold_todo = None
        self._asm_seq = self._stop_seq()
        self._talk(self.assembly.start(person_first=first == "person", resume=resume))

    def _assembly_gate(self, object_id: str, ws: dict) -> str | None:
        """조각 하나를 사람에게 건네는 계획을 공통 Gate 로 검사한다. 괜찮으면 None.

        건넴 띠에는 전달 칸(H1 · H2)이 없다. 그래서 전달 칸을 띠 그 팔 쪽의 대신으로 보고
        (H1 = 팔 1 쪽, H2 = 팔 2 쪽), 칸에 무엇이 있든 빈 칸으로 놓고 검사한다 — 전달 칸에 놓인
        물건 때문에 띠 건네기를 막지 않는다. 팔 · 물건 · 정지 · 닿는 범위 검사는 그대로다.
        """
        plan = {
            "decision": "act",
            "steps": [{"skill": "hand_over", "args": {"object_id": object_id}}],
            "reply": "",
        }
        slots = {
            sid: dict(s, occupied_by=None) if s.get("zone") == "handover" else s
            for sid, s in (ws.get("slots") or {}).items()
        }
        g = self._gate("조립 시작", plan, False, dict(ws, slots=slots))
        self._step("gate", "VALIDATE", f"가드레일 검사 (조립 {object_id} 건네기): {g['v']}")
        return None if g["v"] == "OK" else (g.get("msg") or g["v"])

    def _assembly_guard(self, arm: str) -> str | None:
        """조립 작업 시작 직전(hub 잠금 안) 막는 이유: 손 감지 안 돎 · 그 팔 가까이 로봇 구역 손."""
        if self.closing:
            return "앱을 끄는 중이에요."
        if not self.hand_stops:
            return None
        if not self._hand_fresh():
            return "손 감지가 안 돌아요."
        danger = _robot_arms(self.hand_seen[1])
        if None in danger or arm in danger:
            return "로봇 구역에 손이 보여요."
        return None

    # ---------- 화면에서 ----------
    def beat(self) -> None:
        """화면이 살아 있다 (0.5초마다). 끊기면 hub 감시 스레드가 팔을 세운다 (안전 5)."""
        self.hub.beat()

    def stop(
        self, source: str = "screen", heard: str | None = None, quiet: bool = False
    ) -> dict[str, str]:
        """■ 정지 (화면 · "멈춰" · 손짓 · Pico). 팔을 먼저 세우고 그다음 기록한다.

        세우지 못한 팔을 돌려준다.

        heard: 정지를 부른 말 (기록에 남김). quiet: "멈췄어요." 를 말하지 않음 (Pico 가 따로 안내,
        세우지 못한 팔이 있으면 그래도 말한다).
        """
        failed = self.hub.stop_all()  # 브레인 잠금을 기다리지 않는다
        with self._lock:
            self._note_stop()
            self.gen += 1  # 생각 중이던 계획은 버린다
            self.thinking = None
            self.resume = None  # ■ 정지 뒤에는 이어 가지 않는다
            self.fold_after = False  # "하고 접어" 약속도 버린다
            self.regrasp = None
            if self.errand is not None:
                self.errand.end("stopped")  # 맡김도 끝 (A17) — 결과는 tick 에서 한 번 말함
            q, self.question = self.question, None
            if q is not None and q["kind"] == "app":
                self.app.cancel()
            elif q is not None and q["kind"] == "assembly":
                self.assembly.drop_ask()  # 계획 질문이 아니라 기록할 계획이 없다 (Codex P1-4)
            elif q is not None and q["kind"] != "release":
                self._event(q["text"], "CANCEL", q["lat"], 0)
            job = self.job
            if job is not None and not job["m"]["done"]:
                job["stopped"] = source
            if self.assembly is not None and self.assembly.active:
                self.assembly.stop()  # 풀려도 저절로 이어 가지 않는다 — 풀면 이어 할지 묻는다
                self._step("act", "ESTOP", "조립 멈춤 (정지를 풀면 이어 할지 물음)")
            said = f' "{heard}"' if heard else ""
            self._step("act", "ESTOP", f"■ 정지 ({source}{said}) — 팔로워 정지 · 리더 토크 풀림")
            lat = {"asr": None, "plan": None, "gate": None}
            self._event(f"정지 ({source}{said})", "STOPPED", lat)
            if not quiet or failed:
                self._talk(self._stopped_words("멈췄어요.", failed))
        return failed

    def finish(self, stop_seen: int | None = None) -> dict:
        """[종료]: 하던 일을 바로 멈추고, 쥔 것을 놓은 뒤 팔을 접는다 (결정 3, finish.py).

        stop_seen: 종료를 받아들인 순간의 정지 횟수. 그 뒤 정지가 있었으면 풀렸어도 하지 않는다.
        """
        with self._lock:
            seq = self._stop_seq() if stop_seen is None else stop_seen
            if seq != self._stop_seq():
                msg = "종료를 누른 뒤 정지가 있었어요. 팔 주변을 확인하고 종료를 다시 눌러 주세요."
                self._say(msg)
                return {"ok": False, "msg": msg}
            if not (self.closing or self.hub.estop or self.fin.on):
                self.gen += 1  # 생각 중이던 계획 · 기다리던 질문은 버린다
                self.thinking = self.waiting = None
                self.resume = self.regrasp = self.fold_todo = None
                self.rest_since = self.rest_pending = None
                if self.errand is not None:
                    self.errand.end("stopped")
                if self.question is not None:
                    self._drop_question()
                self.t_active = self.clock()
            if getattr(self.assembly, "paused", False):
                self.assembly.paused = False  # 종료 — 정지를 풀어도 이어 할지 묻지 않는다
            return self.fin.begin(seq)

    def release(self, stop_seen: int | None = None, aloud: bool = False, holds_seen=None):
        """화면 요청이나 확인을 마친 음성 요청으로 정지를 푼다.

        stop_seen: 화면이 풀기를 받아들인 순간의 정지 횟수 (그 뒤 정지가 있었으면 풀지 않는다).
        holds_seen: 사람이 보고 누른, 확인이 필요한 팔들 (그 밖의 팔이 또 섰으면 풀지 않는다).
        """
        r = self.hub.release_all(stop_seen, holds_seen)
        with self._lock:
            self._step("act", "IDLE" if r.ok else "ESTOP", f"정지 풀기: {r.msg}")
            self._talk(r.msg, aloud=aloud)
            if r.ok:
                self._ask_resume()
        return r

    def _ask_resume(self) -> None:
        """정지로 멈춘 조립이 있으면 정지를 푼 뒤 "조립을 이어서 할까요?" 를 묻는다 (12/15).

        풀자마자 움직이지 않는다 — "응" 이면 _start_assembly 로 이어 간다. 아직 모두 정지 ·
        팔 하나 정지가 남았거나 · 종료 중이거나 · 다른 질문을 기다리면 묻지 않는다.
        """
        a = self.assembly
        if (
            a is None
            or not getattr(a, "paused", False)
            or getattr(a, "active", False)
            or self.hub.estop
            or self.hub.arm_stops
            or self.fin.on
            or self.question is not None
        ):
            return
        lat = {"asr": None, "plan": None, "gate": None}
        self.question = self._new_q(
            "asm_resume", RESUME_ASK, text="조립 이어 하기", plan=None, lat=lat
        )
        self._ask(RESUME_ASK)

    def confirm_app(self, qid: int) -> bool:
        """화면 확인 창 · 손짓 집기로 앱 조작(토크 끄기)을 확인한다.

        qid: 사람이 본 확인 창의 질문 번호. 지금 질문과 다르면 받지 않는다
        (팔 1 확인 창을 누르는 사이 팔 2 질문으로 바뀌었으면 팔 2 토크를 끄지 않게).
        로봇 계획은 이 함수로 승인되지 않는다 — 기다리는 질문이 로봇 계획이면 아무것도 하지 않는다.
        """
        with self._lock:
            q = self.question
            if q is None or q["kind"] != "app" or q["qid"] != qid:
                return False
            self.question = None
            r = self.app.confirm()
            if r is not None:
                self._app_say(r.say)
            return bool(r and r.ok)

    def cancel_question(self, qid: int | None = None) -> bool:
        """화면 '취소': 기다리던 질문을 취소한다 (취소는 팔을 움직이지 않으므로 화면에서도 된다).

        qid 를 주면 그 질문일 때만 취소한다.
        """
        with self._lock:
            q = self.question
            if q is None or (qid is not None and q["qid"] != qid):
                return False
            self.question = None
            if q["kind"] == "app":
                r = self.app.cancel()
                self._app_say(r.say if r else "취소했어요.")
            elif q["kind"] == "assembly":
                self.assembly.drop_ask()
                self._note("알겠어요, 그대로 둘게요.")
            elif q["kind"] == "release":
                self._app_say("정지 상태를 유지할게요.")
            elif q["kind"] == "asm_resume":
                self.assembly.paused = False  # 다시 묻지 않는다 (Codex F3)
                self._note(
                    "알겠어요, 조립은 멈춘 채로 둘게요. 다시 하려면 '조립 시작'이라고 말해 주세요."
                )
                self._event(q["text"], "CANCEL", q["lat"], 1)
            else:
                self._note("알겠어요, 안 할게요.")
                self._event(q["text"], "CANCEL", q["lat"], 1)
            return True

    # ---------- 스냅숏 ----------
    def missing(self, ws=None) -> list[str]:
        """아직 없는 부분 (PRD F13): 화면이 "준비 안 됨" 으로 보여 준다."""
        out = []
        if ws is None:
            out.append("작업대 칸 상태(World State) 없음 — 로봇 명령은 보류")
        if not self._hand_fresh():
            out.append("손 감지 안 돎 — 로봇 명령은 보류")
        if self.parts.layout is None:
            out.append("정리 계산 없음")
        if self.assembly_error:
            out.append(f"조립 흐름 없음 — {self.assembly_error}")
        return out

    # ---------- 접힌 자세에서 바로 시작 — 펴기를 첫 걸음으로 (R3 · WBS R.3, 12/09) ----------
    def _unfold_targets(self, r, arms) -> list[str]:
        """Skill 이 출발 범위 밖이라 계획만 하고 멈춘 팔 중 펼 팔: 지금 접힌 자세이고 대기 자세가
        설정에 있고 이 작업이 쓰는 팔 (arms).

        팔이 움직이기 전(stage "plan")의 OUT_OF_REACH 만 본다 — 움직이다 멈춘 결과는 다시
        하지 않는다. 접히지 않은 범위 밖 팔(사람이 옮긴 팔 등)은 fold_anywhere 일 때만 스스로
        돌아온다 (12/11 결정 "돌아오기"). 꺼져 있으면 예전처럼 따로 묻는다 (Codex R3-F4).
        """
        obs = getattr(r, "observations", None) or {}
        if r.status == "SUCCESS" or r.failure_code != "OUT_OF_REACH" or obs.get("stage") != "plan":
            return []
        return sorted(
            a
            for a in obs.get("start_outside") or {}
            if a in (arms or {})
            and self.cfg.standby_mm(a) is not None
            and (self.cfg.fold_anywhere or self._is_folded(arms[a], a))
        )

    def _is_folded(self, arm, arm_id: str) -> bool:
        """그 팔이 지금 받침 가까이 접힌 자세인가 (standby.folded). 모르면 False."""
        from app.skills import standby as sb

        try:
            q = None if arm is None else arm.read_joints()
            return q is not None and sb.folded(self._standby_kin(arm_id).tip, q, arm_id)
        except Exception:
            return False

    def _unfold(self, arm_ids, arms, ws, cancelled):
        """arm_ids 를 대기 자세로 편다 (시킨 일의 첫 걸음, 작업 스레드). 다 폈으면 None.

        대기 자세로 옮기기(_start_pose)와 같은 길 · 속도 · 손 검사 · 정지를 쓴다. 먼저 모든 팔의
        길을 보고(dry_run) 하나라도 못 가면 아무 팔도 움직이지 않는다. 못 폈으면 그 결과.
        """
        from app.core.types import SkillResult
        from app.skills import motion
        from app.skills import standby as sb

        t = time.time()
        top = sb.obstacle_top(ws)
        if top is None:
            why = "작업대 높이를 몰라 팔을 펴지 않았어요"
            obs = {"reason": why, "unfold": True, "world_view_missing": True}
            return SkillResult("HOLD", "STATE_INVALID", obs, t, t)
        kin, anywhere = self._standby_kin, self.cfg.fold_anywhere
        if anywhere:
            self._mark_far(arm_ids)
        how = {}
        for a in arm_ids:
            arm = arms[a]
            roll = self.cfg.roll_deg(a)
            empty = motion.grip_state(arm) == motion.GRIP_EMPTY
            shut = sb.empty_close_pct(a) if empty else None  # 쥔 조각은 조이지 않게
            goal = self.cfg.standby_mm(a)
            try:
                q, plan = sb.plan_for(
                    "standby",
                    arm,
                    a,
                    goal,
                    kinematics=kin,
                    obstacle_top_mm=top,
                    roll=roll,
                    close_pct=shut,
                    anywhere=anywhere,
                )
                if anywhere:  # 다른 팔 쪽에 넘어가 있으면 그 팔과 부딪히지 않는지
                    self._return_order({a: plan}, {a: q}, arms)
            except ValueError as why:
                obs = {"arm": a, "reason": f"팔을 펴지 못했어요: {why}", "unfold": True}
                return SkillResult("FAILED", "OUT_OF_REACH", obs, t, time.time())
            how[a] = (goal, roll, shut)
        for a in arm_ids:
            goal, roll, shut = how[a]
            r = sb.go_standby(
                arms[a],
                a,
                goal,
                cancelled=cancelled,
                kinematics=kin,
                obstacle_top_mm=top,
                roll=roll,
                close_pct=shut,
                anywhere=anywhere,
                path_ok=(lambda q, plan, a=a: self._way_problem(a, q, plan, arms))
                if anywhere
                else None,
            )
            if r.status != "SUCCESS":
                return SkillResult(
                    r.status,
                    r.failure_code,
                    dict(r.observations or {}, unfold=True),
                    r.started_at,
                    r.finished_at,
                )
        return None

    def _fresh_world(self, cancelled):
        """작업 스레드: 팔이 움직인 뒤 찍힌 믿을 수 있는(valid) World State. 못 받으면 None.

        실제 부품(parts.observe)은 팔이 멈춘 뒤 새 화면을 기다린다 (R6-F1 · runtime 의 다음 단계와
        같은 길). observe 가 없으면 world_state 를 WAIT_S 까지 본다. valid 가 아니면 못 받은 것.
        """

        def ok(w):
            return isinstance(w, dict) and w.get("valid") is True

        if self.parts.observe is not None:
            try:
                w = self.parts.observe(cancelled=cancelled)
            except Exception:
                w = None
            return w if ok(w) and not cancelled() else None
        end = time.monotonic() + self.WAIT_S
        while not cancelled():
            try:
                w = self.parts.world_state()
            except Exception:
                w = None
            if ok(w):
                return w
            if time.monotonic() >= end:
                return None
            time.sleep(self.WAIT_POLL_S)
        return None

    def _look_again(self, r) -> bool:
        """조각의 방향을 몰라 움직이기 전에 거절된 단계인가 — 새 사진으로 다시 본다 (결정 10)."""
        obs = getattr(r, "observations", None) or {}
        return (
            grasp_config.load().trust_flat
            and r.failure_code == "GRASP_FAILED"
            and obs.get("stage") == "precondition"
            and bool(obs.get("pose_unknown"))
        )

    def _recheck_after_unfold(
        self, p: dict, i: int, src: list | None, after: dict, when: str = "펴는 사이"
    ):
        """편 뒤 i 번째 단계부터를 새 작업대로 Gate 에 다시 묻는다 (Codex R3-F1 재검토).

        계획기가 낸 원래 계획(p["plan"])의 남은 단계를 그 모양 그대로 넘긴다 — 시작 때
        (_start_skills) 와 같은 검사. 물건 ID 는 화면마다 다시 붙어 같은 ID 가 다른 조각일 수
        있다 → 이어 가기와 같이 동작 · 칸이 같고 집을 조각이 Gate 가 처음 본 자리(src)에 그대로인지
        본다 (_same_sources). Gate 가 돌려준 단계 목록 또는 이유(str).
        """
        plan = p.get("plan") or {}
        rest = list(plan.get("steps") or [])[i:]
        try:
            g = self._gate(p["text"], dict(plan, steps=rest), p.get("check", True), after)
        except Exception as e:
            return f"작업대를 다시 검사하지 못했어요 ({type(e).__name__})"
        if g.get("v") != "OK" or g.get("checked") is None:
            return f"{when} 작업대가 바뀌어 다시 검사했더니 {g.get('v')}: {g.get('msg', '')}"
        new = list(g["checked"]["steps"])
        if not rest or _step_sig(rest) != _step_sig(new):
            return f"{when} 작업대가 바뀌어 동작이 달라졌어요. 다시 말해 주세요"
        if not _same_sources(src, _sources(new, after)):
            return f"{when} 조각 자리가 바뀌어 하지 않았어요. 다시 말해 주세요"
        return new

    def _unfold_first(self, steps, ws, run_steps, p=None):
        """시킨 일의 작업 함수: 단계를 돌리다 접힌 팔 때문에 계획에서 멈추면 그 팔을 대기 자세로
        편 뒤 그 단계부터 다시 한다 (R3). 사람의 확인("응" · D-18 바로 실행)이 펴기도 덮는다 —
        따로 묻지 않는다. 결과 목록은 단계와 같은 길이다 (펴기는 단계가 아님).

        - 단계마다 펴기는 한 번까지 (뒤 단계가 다른 접힌 팔을 쓰면 그 단계에서 또 편다).
        - 펴는 길 바닥: 첫 단계면 마지막에 검사한 작업대 (그 뒤 팔이 안 움직임), 아니면 앞 단계가
          움직인 뒤 새로 받은 작업대. 편 뒤에는 새로 찍힌 작업대로 그 단계를 다시 계획한다
          (Codex R3-F1 · F2). 못 받으면 움직이지 않고 멈춘다.
        - ■ 정지 · 취소 뒤에는 펴지도, 다시 하지도 않는다.
        """
        from app.core.types import SkillResult

        def held(cancelled, why, *, world_view_missing=False):
            t = time.time()
            if cancelled():
                return SkillResult("HOLD", "ESTOP", {"reason": "■ 정지 — 실행 안 함"}, t, t)
            obs = {"reason": why}
            if world_view_missing:
                obs["world_view_missing"] = True
            return SkillResult("HOLD", "STATE_INVALID", obs, t, t)

        def work(cancelled, arms):
            out: list = []
            todo, src = list(steps), _sources(steps, ws)  # 집을 조각이 Gate 때 있던 자리
            start, world, tried, unfolded = 0, ws, set(), None
            looks: dict[int, int] = {}  # 단계마다 방향을 몰라 사진을 더 본 횟수
            while True:
                rest = list(run_steps(todo[start:], world, arms, cancelled))
                if rest and unfolded:
                    obs = dict(rest[0].observations or {}, unfolded=unfolded)
                    rest[0] = replace(rest[0], observations=obs)
                out += rest
                if not rest or cancelled():
                    return out
                i = len(out) - 1
                seen = looks.get(i, 0)
                if p is not None and seen < asm.LOOK_MORE and self._look_again(out[i]):
                    looks[i] = seen + 1
                    after = self._fresh_world(cancelled)
                    if after is None:
                        if cancelled():
                            out[i] = held(cancelled, "")
                        return out
                    tail = None if src is None else src[i:]
                    new = self._recheck_after_unfold(p, i, tail, after, "다시 보는 사이")
                    if isinstance(new, str):
                        out[i] = held(cancelled, new)
                        return out
                    todo = [*todo[:i], *new]
                    out, start, world = out[:i], i, after
                    continue
                targets = [] if i in tried else self._unfold_targets(out[i], arms)
                if not targets:
                    return out
                tried.add(i)
                before = world if i == 0 else self._fresh_world(cancelled)
                if before is None:
                    out[i] = held(cancelled, "펴기 전 새 작업대 화면 없음", world_view_missing=True)
                    return out
                bad = self._unfold(targets, arms, before, cancelled)
                if bad is not None:
                    out[i] = bad
                    return out
                after = self._fresh_world(cancelled)
                if after is None:
                    out[i] = held(cancelled, "펴기 뒤 새 작업대 화면 없음", world_view_missing=True)
                    return out
                if p is not None:
                    tail = None if src is None else src[i:]
                    new = self._recheck_after_unfold(p, i, tail, after)
                    if isinstance(new, str):
                        out[i] = held(cancelled, new)
                        return out
                    todo = [*todo[:i], *new]
                out, start, world, unfolded = out[:i], i, after, targets

        return work

    # ---------- 잠깐 모르면 기다리기 (R4 · WBS R.2, 12/09) ----------
    WAIT_S = POSE_WORLD_WAIT_S  # 대기 자세 · 접기의 작업대 기다리기와 같은 값
    WAIT_POLL_S = 0.2

    def _loop_running(self, loop) -> bool:
        """보기 부품이 돌고 있어 곧 결과가 올 수 있나. 모델이 없으면 기다려도 안 온다."""
        if loop is None:
            return False
        try:
            st = loop.status()
        except Exception:
            return False
        return bool(st.get("on")) and "모델이 없" not in str(st.get("reason") or "")

    def _transient_unknown(self) -> str | None:
        """지금 모르는 것이 잠깐인가 — 그렇다면 무엇을 기다리는지 ("손 감지 · 작업대 보기").

        정면 카메라가 연결돼 있고 그 보기 부품(손 감지 · 작업대 보기)이 도는데 결과가 아직 없을
        때만 잠깐으로 본다 (켠 직후 · 첫 화면 전 · 팔이 막 움직임 · 3프레임 규칙). 카메라 · 부품이
        없거나 꺼졌으면(진짜 고장) None — 지금처럼 이유를 말하고 멈춘다.
        """
        cam = getattr(self.hub, "cam", None)
        if not callable(cam) or cam("top") is None:
            return None
        waits = []
        if not self._hand_fresh() and self._loop_running(self.eyes_loop):
            waits.append("손 감지")
        if self._loop_running(getattr(self, "world_loop", None)):
            try:
                ws = self.parts.world_state()
            except Exception:
                ws = None
            if ws is None:
                waits.append("작업대 보기")
        if self._calib_checking():
            waits.append("보정 검사")
        return " · ".join(waits) or None

    def _waited_words(self, p: dict) -> str:
        return f"{self.WAIT_S:.0f}초 기다렸지만 " if p.get("waited") else ""

    def _wait_then(self, what: str, resume: Callable[[], None]) -> None:
        """두뇌 잠금 안에서 부른다. what 이 보일 때까지 (최대 WAIT_S) 기다렸다가 resume.

        팔은 기다리는 동안 움직이지 않는다. resume 은 두뇌 잠금 안에서 시작 검사(정지 · 손 ·
        Gate)를 처음부터 다시 한다. 그 사이 새 말 · 정지가 오면 버린다 (말 세대 · 정지 번호).
        """
        gen0, seq0 = self.gen, self._stop_seq()
        token = {"what": what, "since": self.clock(), "gen": gen0, "seq": seq0}
        self.waiting = token
        note = f"기다림: {what} 결과가 아직 없어요 (최대 {self.WAIT_S:.0f}초)"
        self._step("act", "VALIDATE", note)
        wait_s, poll_s = self.WAIT_S, self.WAIT_POLL_S

        def run() -> None:
            end = time.monotonic() + wait_s
            while True:
                time.sleep(poll_s)
                with self._lock:
                    if self.waiting is not token:
                        return  # 다른 기다림이 대신함
                    if self.gen != gen0 or self._stop_seq() != seq0:
                        self.waiting = None  # 새 말 · 정지 — 버린다
                        return
                    if self._transient_unknown() is None or time.monotonic() >= end:
                        self.waiting = None
                        try:
                            resume()
                        except Exception as e:  # 기다린 뒤 시작이 깨져도 이유는 남긴다
                            err = f"기다린 뒤 시작 오류: {type(e).__name__}: {e}"
                            self._step("act", "HOLD", err)
                            self._talk("시작하지 못했어요. 다시 말해 주세요.")
                        return

        self.wait_spawn(run)

    # ---------- 준비 점검 (R1 · R2, 12/09) ----------
    def _arm_pose(self, arm_id: str, slot: str) -> str | None:
        """팔 자세 이름 (readiness.arm_pose). 관절을 모르면 None."""
        from app.skills import motion
        from app.skills import standby as sb

        try:
            q = self.hub.joints(slot)
            pose = rd.arm_pose(
                self._standby_kin(arm_id).tip,
                q,
                arm_id,
                fold=dict(self.cfg.fold).get(arm_id),
                standby=self.cfg.standby_mm(arm_id),
                area=motion.CHECKED_AREA.get(arm_id),
                env=sb.envelope(arm_id),
            )
            if pose == rd.STUCK and self.cfg.fold_anywhere:
                bad = self.fold_stuck.get(arm_id)  # 길이 없던 그 자세 그대로일 때만 STUCK
                if bad is None or not sb.same_pose(q, bad):
                    return rd.MOVABLE
            return pose
        except Exception:  # 점검이 두뇌 시계를 멈추지 않게
            return None

    def readiness(self, settled: bool | None = None) -> rd.Report:
        """지금 준비 상태 (화면 · 켤 때 한 번 말하기). settled None 이면 켠 뒤 시간으로 정한다."""
        if settled is None:
            t0 = self.ready_t0
            settled = t0 is not None and self.clock() - t0 >= rd.SETTLE_S
        followers = self.hub.follower_ids()
        try:
            ws_ok = self.parts.world_state() is not None
        except Exception:
            ws_ok = False
        world = getattr(self, "world_loop", None)
        try:
            problem = self.parts.planner_problem()
        except Exception as e:
            problem = f"{type(e).__name__}: {e}"
        return rd.check(
            devices=self.hub.status(),
            followers=followers,
            names={a: _arm_name(a) for a in followers},
            poses={a: self._arm_pose(a, slot) for a, slot in followers.items()},
            world=None if world is None else world.status(),
            world_state=ws_ok,
            eyes=None if self.eyes_loop is None else self.eyes_loop.status(),
            hand_fresh=self._hand_fresh(),
            voice=None if self.voice is None else self.voice.status(),
            planner_problem=problem,
            assembly_problem=self.assembly_error,
            settled=settled,
        )

    def start_ready_check(self) -> None:
        """앱이 켜질 때 부른다: 이 시각부터 준비 점검을 하고, tick 이 한 번 결과를 말한다 (R2)."""
        with self._lock:
            self.ready_t0, self.ready_said = self.clock(), None

    READY_CACHE_S = 1.0  # 화면이 자주 묻는다 — 팔 자세 계산(IK 풀이 만들기)을 1초 동안 다시 쓴다

    def _ready_dict(self) -> dict | None:
        """화면 스냅숏의 준비 상태. 점검이 깨져도 화면은 그린다 (None)."""
        now = time.monotonic()
        cache = getattr(self, "_ready_cache", None)
        if cache is not None and now - cache[0] < self.READY_CACHE_S:
            return cache[1]
        try:
            d = self.readiness().to_dict()
        except Exception:
            d = None
        self._ready_cache = (now, d)
        return d

    READY_MIN_S = 3.0  # 켠 뒤 이만큼은 장치 연결 · 첫 결과를 기다리고 말한다

    def _say_ready_once(self) -> None:
        """켤 때 준비 상태를 한 번 말한다 (R2). 빠진 것은 이유와 할 일, 다 되면 "준비됐어요".

        잠깐 없는 것(첫 화면 전)만 남았으면 SETTLE_S 까지 기다렸다가 말한다. 그 사이 사람이
        먼저 시켰으면 준비됐다는 말은 하지 않고, 빠진 것만 화면에 남긴다.
        """
        t0 = self.ready_t0
        if t0 is None or self.ready_said is not None:
            return
        job = self.job
        if self.rest_pending is not None or (
            job is not None and job["p"].get("todo") and not job["m"]["done"]
        ):
            return  # 켤 때 접는 중 — 다 접은 뒤 말한다
        age = self.clock() - t0
        if age < self.READY_MIN_S:
            return
        settled = age >= rd.SETTLE_S
        r = self.readiness(settled)
        if r.state == "waiting" and not settled:
            return
        text = r.speech()
        self.ready_said = text
        busy = self.question is not None or self.thinking is not None or self.hub.busy()
        self._step("app", "IDLE", f"준비 점검: {r.state} — " + (" / ".join(r.to_dict()["lines"])))
        if busy:
            if r.state != "ready":
                self._talk(text, aloud=False)  # 사람이 이미 시킨 중 — 소리로 끼어들지 않는다
            return
        self._talk(text)

    def snapshot(self) -> dict:
        """화면이 그릴 지금 상태 (JSON 으로 바꿀 수 있는 dict)."""
        steps = self.log.steps(last=30)
        stage = next((_STAGE_OF[s["k"]] for s in reversed(steps) if s["k"] in _STAGE_OF), None)
        q = self.question
        job = self.job
        m = job["m"] if job else None
        try:
            ws = self.parts.world_state()
        except Exception:
            ws = None
        return {
            "stage": stage,
            "stages": list(STAGES),
            "fsm": self.log.fsm,
            "doing": steps[-1]["t"] if steps else "",
            "question": None
            if q is None
            else {
                "kind": q["kind"],
                "qid": q["qid"],
                "prompt": q["prompt"],
                # 로봇 계획 · 조립 시작 질문은 말로만 대답 ("응" 이면 팔이 움직인다)
                "voice_only": q["kind"] in {"plan", "asm_start", "asm_resume", "release", "target"},
                "deadline": q.get("deadline"),
                # 남은 시간(초): 화면 시계와 맞출 필요 없다 (확인 창 카운트다운)
                "remaining_s": None
                if q.get("deadline") is None
                else max(0.0, round(q["deadline"] - self.clock(), 1)),
            },
            "thinking": self.thinking is not None and self.thinking == self.gen,
            "job": None
            if m is None or m["done"]
            else {"label": m["label"], "elapsed_s": round(time.time() - m["t0"], 1)},
            "estop": bool(self.hub.estop),
            "finishing": self.fin.on,
            "arm_stops": dict(getattr(self.hub, "arm_stops", {})),
            "arm_holds": dict(getattr(self.hub, "arm_holds", {})),
            "assembly": None if self.assembly is None else self.assembly.status(),
            "used": [dict(u) for u in self.used],
            "stop_failed": dict(self.hub.stop_failed),
            "hand_fresh": self._hand_fresh(),
            "hands": len(self.hands),
            "said": list(self.said[-5:]),
            "speak_error": self.speak_error,
            "steps": steps,
            "tab": {"name": self.tab, "seq": self.tab_seq},
            "rows": list(self.last_rows),
            "ear": self.ear,
            "world_state": ws is not None,
            "missing": self.missing(ws),
            "ready": self._ready_dict(),
            "devices": self.hub.status(),
            "record": None if self.recorder is None else self.recorder.status(),
            "voice": None if self.voice is None else self.voice.status(),
            "gesture": None if self.gesture is None else self.gesture.status(),
            "eyes": None if self.eyes_loop is None else self.eyes_loop.status(),
            # 설정 파일의 대기 자세 {팔 id: [x, y, z] 또는 None} — 설정 탭 [대기 자세로] 가 쓴다
            "standby": {a: self.cfg.standby_mm(a) for a in ("follower_1", "follower_2")},
        }


def default_parts(cfg: V2Config, world_state: Callable[[], dict | None] = lambda: None) -> Parts:
    """실제 부품: 소마 작업대 문맥 · 계획기(규칙 + 소형 LLM) · Gate · Skill 실행 · 정리 계산.

    모델은 계획을 처음 만들 때 읽는다 (여기서는 읽지 않음). World State 는 world_state 가 준다.
    한방 v2 는 runtime.build_brain 이 작업대 보기(WorldLoop) 결과를 넘긴다. 안 넘기면 늘 None.
    """
    from app.core import planner
    from app.skills import optimize_layout, registry
    from app.ui import logic
    from app.ui import slots as sl

    if cfg.world != "soma":
        raise ValueError(f"이 앱은 소마 작업대(soma)만 씁니다: {cfg.world}")
    gate_world = planner.load_world(cfg.world)
    objects = list(gate_world)
    slots = [s.id for s in sl.soma_slots()]
    reach = sl.soma_reach()
    ctx = {
        "world_name": cfg.world,
        "objects": objects,
        "skills": list(SKILL_NAMES),
        "slots": slots,
        "reachable": {s: reach[s] for s in slots if s in reach},  # 확인 안 한 칸은 Gate 가 거절
    }

    def plan(text: str, c: dict) -> dict:
        from app.ui import ai
        from app.vision import backend

        t0 = time.perf_counter()
        world = planner.load_world(cfg.world, c["objects"])

        def generate(messages, schema):
            path = ai.model_path("llm")
            if path is None:
                raise FileNotFoundError("AI 계획 모델이 없습니다")
            messages = ai.with_world_state(messages, c.get("world_state"))
            return backend.llm_generate_json(path, ai.default_device("llm"), messages, schema)

        guess: dict = {}
        plan_json, raw, route = planner.plan_hybrid(
            text, cfg.world, world, c["skills"], c["slots"], generate, guess=guess
        )
        out = {
            "plan": logic.from_plan_json(plan_json),
            "raw": raw,
            "ms": int((time.perf_counter() - t0) * 1000),
            "route": route,
        }
        if guess.get("plan"):  # 확인 못 한 모델 추측 — 실행하지 않고 사람에게 묻는 데만 쓴다
            out["guess"] = logic.from_plan_json(guess["plan"])
        return out

    def answer(text: str, c: dict) -> dict | None:
        """질문 · 인사면 Phi 가 작업대 사실을 보고 말로 대답 (작업 3.5). 아니면 None → 계획기."""
        from app.core import answer as an

        catalog = planner.load_world(cfg.world)  # 색 · 이름이 있는 전체 목록
        if not an.is_question(text, catalog):
            return None
        t0 = time.perf_counter()

        def generate(messages):
            from app.ui import ai
            from app.vision import backend

            path = ai.model_path("llm")
            if path is None:
                raise FileNotFoundError("AI 계획 모델이 없습니다")
            device = ai.default_device("llm")
            return backend.llm_generate_json(path, device, messages, None, max_new_tokens=96)

        r = an.reply(text, c.get("world_state"), catalog, generate, c.get("doing", ""))
        reference = (
            an.described_piece(text, c.get("world_state"), catalog)
            if r["route"] == "rule"
            else None
        )
        return {**r, "piece_reference": reference, "ms": int((time.perf_counter() - t0) * 1000)}

    def planner_problem() -> str | None:
        """AI 계획 모델 파일이 있나 (읽지는 않는다 — 처음 계획할 때 읽는다)."""
        from app.ui import ai

        return None if ai.model_path("llm") is not None else "AI 계획 모델 파일이 없어요"

    return Parts(
        plan=plan,
        answer=answer,
        planner_problem=planner_problem,
        gate=lambda text, plan, **kw: _gate_color_words(
            logic.gate_plan, text, plan, gate_world, kw
        ),
        # 둘째 단계부터는 새 World State 로 (observe 가 없으면 둘째 단계가 HOLD 가 된다)
        run_steps=lambda steps, ws, arms, cancelled: registry.run_steps(
            steps, ws, arms, cancelled, observe=world_state
        ),
        context=lambda: dict(ctx),
        world_state=world_state,
        layout=optimize_layout,
        system_command=logic.system_command,
    )
