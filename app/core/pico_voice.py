"""Pico 비상 정지 상태가 바뀌면 사람에게 할 말을 고른다 (12/14).

- 읽기만 한다. Pico 에 명령을 보내지 않고, 앱 정지(hub.estop) 도 건드리지 않는다.
- 비상 정지는 사람이 버튼으로만 푼다: 정지 버튼을 돌려 올린 뒤 재시작(풀기) 버튼을 누른다
  (firmware/pico_estop/README.md "풀기").
"""

from __future__ import annotations

import re

BUTTON_SAY = "비상정지했어요. 주변을 확인하고 빨간 버튼을 돌려 주세요."
OTHER_SAY = "비상정지 중이에요. 화면에서 정지 원인을 확인해 주세요."
CLEAR_TABLE = "작업대를 정리하고 손을 뺀 뒤 초록 버튼을 눌러 주세요."
TURNED_SAY = "빨간 비상정지 버튼이 해제됐어요. " + CLEAR_TABLE
TURN_FIRST_SAY = "빨간 버튼을 먼저 돌려 주세요."
DANGER_SAY = "위험 신호가 있어서 아직 못 풀어요."
BLOCKED_SAY = "아직 풀 수 없어요. 화면을 봐 주세요."
RELEASED_SAY = "비상정지가 풀렸어요."
START_SAY = " 앱이 다시 켜지면 팔이 처음 자세로 돌아가요."
HOW_SAY = "빨간 버튼을 돌린 뒤 " + CLEAR_TABLE
NOT_STOPPED_SAY = "지금은 비상정지가 걸려 있지 않아요."
# 무슨 버튼인지 묻는 말 ("미상정지 버튼은 뭐야?") — 정지가 아닐 때는 상태 대신 버튼을 설명한다
STOP_WHAT_SAY = "빨간 버튼이 비상정지 버튼이에요. 누르면 팔이 바로 멈춰요."
RESTART_WHAT_SAY = "초록 버튼은 비상정지를 푸는 버튼이에요. 빨간 버튼을 돌린 뒤 눌러요."
_WHAT = re.compile(r"뭐야|뭔데|뭐예요|뭐에요|뭐지|무슨버튼|무엇|뭐하는|뭘하는|어떤버튼|용도")
# Pico 가 정지할 때 앱도 세운다 (brain.pico_seen) — 풀린 뒤 앱 정지는 사람이 따로 푼다
APP_STOP_SAY = " 다시 움직이려면 '정지 풀어 줘' 해 주세요."


# 버튼을 부르는 여러 이름 (띄어쓰기 · 문장부호 뺀 꼴, 음성 인식이 자주 틀리는 꼴 포함)
STOP_BUTTON = (
    "미상정지버튼",
    "비상정지", "비상전지", "비상정치", "비상정찌", "비상버튼", "비상스위치", "비상단추", "비상벨",
    "긴급정지", "긴급버튼", "긴급스위치", "정지버튼", "정지스위치", "정지단추", "멈춤버튼",
    "스톱버튼", "스탑버튼", "빨간버튼", "빨간색버튼", "빨강버튼", "빨간단추", "빨간스위치",
    "빨간거눌", "큰버튼", "버섯버튼", "동그란버튼", "이스탑", "이스톱",
    "estop", "e-stop", "킬스위치",
)  # fmt: skip
RESTART_BUTTON = (
    "재시작", "제시작", "재시착", "재가동", "다시시작", "시작버튼", "풀기버튼", "푸는버튼",
    "해제버튼", "해제스위치", "리셋", "리셑", "초기화버튼", "복구버튼", "복귀버튼", "작은버튼",
    "초록버튼", "초록색버튼", "초록단추", "초록색스위치", "녹색버튼", "파란버튼", "옆버튼",
    "택트", "릴리즈", "릴리스", "resume", "reset", "restart",
)  # fmt: skip
# 어떻게 하는지 묻는 꼴 — 이런 말은 정지 명령이 아니라 물음이다
HOW = re.compile(
    r"어떻게|어떡해|어케|어찌|어디|뭐야|뭔데|뭐예요|뭐에요|방법|알려|가르쳐|"
    r"풀려면|푸는|풀어야|풀리|풀려|안풀|못풀|해제하려면|해제는|하는법|해야돼|해야해|해야되|"
    r"왜안|왜못|다시움직|켜려면|살리|언제눌|언제누르|눌러도|누르면|풀었는데|돌렸는데"
)
# 사람이 이미 버튼을 눌렀다 · 돌렸다고 알리는 꼴
TOLD = re.compile(r"눌렀|눌러졌|눌림|눌렸|돌렸|돌려놨|올렸|당겼|뽑았|켰어|잠겼")


_OTHER_RESTART = ("녹화", "녹음", "조립", "작업", "정리", "전달", "앱", "프로그램", "서버")


def _flat(text: str) -> str:
    return re.sub(r"[\s,.!?~·]+", "", (text or "").lower())


def button_talk(text: str) -> str | None:
    """비상 정지 · 재시작 버튼 이야기인가: "how" (어떻게 풀어?) · "told" (눌렀어) · None."""
    t = _flat(text)
    if not any(w in t for w in STOP_BUTTON + RESTART_BUTTON):
        return None
    if (
        not any(w in t for w in STOP_BUTTON)
        and not re.search(r"(?:초록색?|녹색)버튼", t)
        and any(w in t for w in _OTHER_RESTART)
    ):
        return None  # "녹화 다시 시작할 수 있어?" · "조립 재시작" 은 버튼 이야기가 아니다
    if HOW.search(t) or "?" in (text or ""):
        return "how"
    if TOLD.search(t):
        return "told"
    return None


class PicoVoice:
    """Pico 상태(PicoStatus 모양)를 차례로 받아 새로 할 말을 돌려준다. 할 말이 없으면 None."""

    def __init__(self) -> None:
        self.stopped: bool | None = None  # 모르면 None (연결 전 · 끊김)
        self.opened: bool | None = None
        self.blocked = 0
        self._button_stop = False
        self._turned = False
        self._blocked_line: str | None = None

    def explain(self, text: str) -> str:
        """무슨 버튼인지 묻는 말이면 버튼 설명, 아니면 지금 상태에 맞춘 푸는 방법."""
        t = _flat(text)
        if _WHAT.search(t) and not self.stopped:
            return STOP_WHAT_SAY if any(w in t for w in STOP_BUTTON) else RESTART_WHAT_SAY
        return self.guide()

    def guide(self) -> str:
        """지금 Pico 상태에 맞춘 푸는 방법."""
        if self.stopped is None:
            return HOW_SAY
        if not self.stopped:
            return NOT_STOPPED_SAY
        if self._blocked_line:
            return self._blocked_line
        if not self._button_stop:
            return OTHER_SAY
        return TURNED_SAY if self._turned else HOW_SAY

    def step(self, st, app_stopped: bool = False) -> str | None:
        if st is None or not getattr(st, "connected", False) or st.state not in ("RUN", "STOP"):
            self.stopped = self.opened = None  # 모르는 동안의 값으로 말하지 않는다
            self._button_stop = False
            self._blocked_line = None
            return None
        stop = st.state == "STOP"
        opened, blocked = st.estop_open, int(getattr(st, "blocked", 0) or 0)
        ready = getattr(st, "ready", None)
        if stop and ready is not None and set(st.reasons or []) == {"BUTTON"}:
            # 새 펌웨어 (#273): 버튼만 원인이면 ready 가 핀보다 빠르다 (핀은 0.5초마다 묻는다).
            # 위험 신호 등 다른 원인이 있으면 ready=0 이어도 버튼이 눌린 것은 아니다 → 핀 그대로
            opened = not ready
        was_stopped, was_open, was_blocked = self.stopped, self.opened, self.blocked
        self.stopped, self.opened, self.blocked = stop, opened, blocked
        if not stop:
            self._blocked_line = None
            if was_stopped:
                # 앱 재시작과 초기 자세 복귀는 외부 시작 절차가 맡는다. 여기서는 말만 한다.
                if app_stopped:
                    return RELEASED_SAY + APP_STOP_SAY
                return RELEASED_SAY + (START_SAY if self._button_stop else "")
            return None

        button_only = set(st.reasons or []) == {"BUTTON"}
        first = not was_stopped
        if first:
            self._blocked_line = None
        if first or opened is True:
            self._turned = False
        was_button = self._button_stop
        self._button_stop = button_only
        if not first and blocked > was_blocked:
            why = st.blocked_reasons or []
            if "DANGER" in why:
                self._blocked_line = DANGER_SAY
            elif "BUTTON" in why or opened:
                return TURN_FIRST_SAY
            else:
                self._blocked_line = BLOCKED_SAY
            return self._blocked_line
        if opened is True and (first or was_open is False or not was_button):
            return BUTTON_SAY
        if self._blocked_line:
            return None
        if not button_only:
            return OTHER_SAY if first or was_open or was_button else None
        if first:
            # STOP과 핀은 따로 도착한다. 직전 RUN의 핀 값만 보고 해제를 알리지 않는다.
            return BUTTON_SAY
        if opened is False and was_open is not False and not self._turned:
            self._turned = True
            return TURNED_SAY
        return None
