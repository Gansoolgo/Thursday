"""Pico 비상 정지 상태가 바뀌면 사람에게 할 말을 고른다 (12/14).

- 읽기만 한다. Pico 에 명령을 보내지 않고, 앱 정지(hub.estop) 도 건드리지 않는다.
- 비상 정지는 사람이 버튼으로만 푼다: 정지 버튼을 돌려 올린 뒤 재시작(풀기) 버튼을 누른다
  (firmware/pico_estop/README.md "풀기").
"""

from __future__ import annotations

import re

BUTTON_SAY = "비상정지가 눌렸어요. 풀려면 정지 버튼을 돌리고 재시작 버튼을 눌러 주세요."
OTHER_SAY = "비상정지가 걸렸어요. 주변을 확인하고 재시작 버튼을 눌러 주세요."
TURNED_SAY = "이제 재시작 버튼을 눌러 주세요."
TURN_FIRST_SAY = "정지 버튼을 먼저 돌려 주세요."
DANGER_SAY = "위험 신호가 있어서 아직 못 풀어요."
BLOCKED_SAY = "아직 풀 수 없어요. 화면을 봐 주세요."
RELEASED_SAY = "비상정지가 풀렸어요."
HOW_SAY = "정지 버튼을 돌려 올리고, 재시작 버튼을 눌러 주세요."
NOT_STOPPED_SAY = "지금은 비상정지가 걸려 있지 않아요."
APP_STOP_SAY = " 다시 움직이려면 '정지 풀어 줘' 해 주세요."


# 버튼을 부르는 여러 이름 (띄어쓰기 · 문장부호 뺀 꼴, 음성 인식이 자주 틀리는 꼴 포함)
STOP_BUTTON = (
    "비상정지", "비상전지", "비상정치", "비상정찌", "비상버튼", "비상스위치", "비상단추", "비상벨",
    "긴급정지", "긴급버튼", "긴급스위치", "정지버튼", "정지스위치", "정지단추", "멈춤버튼",
    "스톱버튼", "스탑버튼", "빨간버튼", "빨강버튼", "빨간단추", "빨간스위치", "빨간거눌", "큰버튼",
    "버섯버튼", "동그란버튼", "이스탑", "이스톱", "estop", "e-stop", "킬스위치",
)  # fmt: skip
RESTART_BUTTON = (
    "재시작", "제시작", "재시착", "재가동", "다시시작", "시작버튼", "풀기버튼", "푸는버튼",
    "해제버튼", "해제스위치", "리셋", "리셑", "초기화버튼", "복구버튼", "복귀버튼", "작은버튼",
    "초록버튼", "초록색버튼", "녹색버튼", "파란버튼", "옆버튼", "택트", "릴리즈", "릴리스",
    "resume", "reset", "restart",
)  # fmt: skip
# 어떻게 하는지 묻는 꼴 — 이런 말은 정지 명령이 아니라 물음이다
HOW = re.compile(
    r"어떻게|어떡해|어케|어찌|어디|뭐야|뭔데|뭐예요|뭐에요|방법|알려|가르쳐|"
    r"풀려면|푸는|풀어야|풀리|풀려|안풀|못풀|해제하려면|해제는|하는법|해야돼|해야해|해야되|"
    r"왜안|왜못|다시움직|켜려면|살리"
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
    if not any(w in t for w in STOP_BUTTON) and any(w in t for w in _OTHER_RESTART):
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

    def guide(self) -> str:
        """지금 Pico 상태에 맞춘 푸는 방법."""
        if self.stopped is None:
            return HOW_SAY
        if not self.stopped:
            return NOT_STOPPED_SAY
        return TURNED_SAY if self.opened is False else HOW_SAY

    def step(self, st, app_stopped: bool = False) -> str | None:
        if st is None or not getattr(st, "connected", False) or st.state not in ("RUN", "STOP"):
            self.stopped = self.opened = None  # 모르는 동안의 값으로 말하지 않는다
            return None
        stop, button = st.state == "STOP", "BUTTON" in (st.reasons or [])
        opened, blocked = st.estop_open, int(getattr(st, "blocked", 0) or 0)
        was_stopped, was_open, was_blocked = self.stopped, self.opened, self.blocked
        self.stopped, self.opened, self.blocked = stop, opened, blocked
        if stop and not was_stopped:
            return BUTTON_SAY if button or opened else OTHER_SAY
        if not stop:
            if was_stopped:
                return RELEASED_SAY + (APP_STOP_SAY if app_stopped else "")
            return None
        if blocked > was_blocked:
            why = list(getattr(st, "blocked_reasons", None) or [])
            if "BUTTON" in why or opened:
                return TURN_FIRST_SAY
            return DANGER_SAY if "DANGER" in why else BLOCKED_SAY
        if was_open and opened is False:
            return TURNED_SAY
        return None
