"""Pico 비상 정지 상태가 바뀌면 사람에게 할 말을 고른다 (12/14).

- 읽기만 한다. Pico 에 명령을 보내지 않고, 앱 정지(hub.estop) 도 건드리지 않는다.
- 비상 정지는 사람이 버튼으로만 푼다: 정지 버튼을 돌려 올린 뒤 재시작(풀기) 버튼을 누른다
  (firmware/pico_estop/README.md "풀기").
"""

from __future__ import annotations

BUTTON_SAY = "비상정지가 눌렸어요. 풀려면 정지 버튼을 돌리고 재시작 버튼을 눌러 주세요."
OTHER_SAY = "비상정지가 걸렸어요. 주변을 확인하고 재시작 버튼을 눌러 주세요."
TURNED_SAY = "이제 재시작 버튼을 눌러 주세요."
TURN_FIRST_SAY = "정지 버튼을 먼저 돌려 주세요."
DANGER_SAY = "위험 신호가 있어서 아직 못 풀어요."
BLOCKED_SAY = "아직 풀 수 없어요. 화면을 봐 주세요."
RELEASED_SAY = "비상정지가 풀렸어요."
APP_STOP_SAY = " 다시 움직이려면 '정지 풀어 줘' 해 주세요."


class PicoVoice:
    """Pico 상태(PicoStatus 모양)를 차례로 받아 새로 할 말을 돌려준다. 할 말이 없으면 None."""

    def __init__(self) -> None:
        self.stopped: bool | None = None  # 모르면 None (연결 전 · 끊김)
        self.opened: bool | None = None
        self.blocked = 0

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
