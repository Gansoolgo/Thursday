"""한방 v2 앱 조작 (작업 1.6, PRD F9 · F6).

말 한 마디가 정해진 앱 조작 문장이면 AppCommand 로 바꾸고, 장치 모음(hub) · 화면 이동만 부른다.

- 규칙으로만 맞춘다 (LLM 없음). 말 전체가 문장 하나와 맞을 때만 잡는다.
  "다 연결하고 정리해 줘" 처럼 섞인 말은 None → 로봇 명령 길로 간다 (PRD 5절).
- 계획기(app.ui.ai) · Gate(app.ui.logic) · Skill(app.skills) 을 import 하지 않는다.
  팔을 움직이는 함수(start_job · move_joints)를 부르지 않는다. 그래서 Gate 를 거치지 않는다.
- 토크 끄기는 확인을 기다린다. confirm_timeout_s(기본 10초) 안에 confirm() 이 없으면 취소한다.
  확인은 말 · 마우스 · 손짓 집기 어느 것이든 된다 (로봇 계획의 "응" 과 다르다, PRD F6).
- 정지 풀기는 목록에 없다. 화면, 또는 두뇌의 말 확인("정지를 풀까요?" → "응")으로 푼다.
- "녹화 멈춰" 는 목록에 없다. "멈춰" 가 들어간 말은 두뇌가 먼저 정지로 처리한다.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from app.hw import hub as hb

TABS = ("main", "log", "graph", "settings")  # 운영 · 기록 · 그래프 · 설정
# 녹화 · 사진: 팔도 장치 연결도 건드리지 않아서, 기다리던 확인(토크 끄기)을 취소하지 않는다.
RECORD_KINDS = ("record_start", "record_stop", "photo")

# ---------------- 문장 목록 ----------------
# 비교는 띄어쓰기 · 문장 부호를 뺀 글자로 한다 ("다 연결해 줘" → "다연결해줘").
_POLITE = r"(?:줘|줘요|주세요|줄래|줄래요|주라)?"
_ALL = r"(?:다|모두|전부|전부다|장치다|장치모두|장치전부)"
_NUM = r"(?P<n>1|2|하나|둘)"
_WHO = r"(?P<who>팔로워|리더|팔)"
_ONOFF = r"(?P<onoff>꺼|풀어|켜|걸어)"

_RULES: list[tuple[str, str]] = [
    ("connect_all", rf"{_ALL}연결(?:해|하자)?{_POLITE}"),
    ("disconnect_all", rf"(?:연결)?{_ALL}(?:연결)?끊어{_POLITE}"),
    # "로그 좀 보여 줘" · "설정 화면 켜 줘" · "그래프 띄워 줘" (시나리오 시험 12/10)
    ("goto_log", rf"(?:기록|로그)(?:화면)?(?:좀)?(?:(?:보여|열어|켜|띄워){_POLITE}|으로|로)"),
    ("goto_graph", rf"그래프(?:화면)?(?:좀)?(?:(?:보여|열어|켜|띄워){_POLITE}|으로|로)"),
    ("goto_settings", rf"설정(?:화면)?(?:좀)?(?:(?:보여|열어|켜|띄워){_POLITE}|으로)"),
    (
        "goto_main",
        rf"(?:메인|운영|처음)(?:화면)?(?:으로|로)(?:가|돌아가|이동해?)?{_POLITE}"
        rf"|(?:메인|운영)화면(?:보여|열어){_POLITE}",
    ),
    ("torque", rf"{_WHO}{_NUM}번?(?:의)?토크(?:를)?{_ONOFF}{_POLITE}"),
    ("torque", rf"{_NUM}번{_WHO}(?:의)?토크(?:를)?{_ONOFF}{_POLITE}"),
    ("torque", rf"토크(?:를)?{_ONOFF}{_POLITE}"),  # 어느 팔인지 없음 → 되묻기
    ("teleop", rf"원격(?:조작|조종){_NUM}번?(?:을|를)?{_ONOFF}{_POLITE}"),
    ("teleop", rf"{_NUM}번원격(?:조작|조종)(?:을|를)?{_ONOFF}{_POLITE}"),
    ("teleop", rf"원격(?:조작|조종)(?:을|를)?{_ONOFF}{_POLITE}"),  # 번호 없음
    ("record_start", rf"녹화(?:를)?(?:시작(?:해)?|켜|해){_POLITE}"),
    ("record_stop", rf"녹화(?:를)?(?:끝(?:내)?|꺼|그만(?:해)?|종료(?:해)?){_POLITE}"),
    ("photo", rf"사진(?:한장|하나)?(?:을|를)?(?:찍어|찍자)?{_POLITE}"),
]
_COMPILED = [(kind, re.compile(rf"(?:{pat})요?")) for kind, pat in _RULES]

# 각 종류의 대표 문장 (도움말 · 테스트). PRD F9 P0 목록.
PHRASES: dict[str, str] = {
    "connect_all": "다 연결해 줘",
    "disconnect_all": "다 끊어 줘",
    "goto_log": "기록 보여 줘",
    "goto_graph": "그래프 보여 줘",
    "goto_settings": "설정 열어 줘",
    "goto_main": "메인으로",
    "torque_off": "팔 1 토크 꺼 줘",
    "torque_on": "팔 1 토크 켜 줘",
    "teleop_on": "원격조작 1 켜 줘",
    "teleop_off": "원격조작 1 꺼 줘",
    "record_start": "녹화 시작해 줘",
    "record_stop": "녹화 끝",
    "photo": "사진 찍어 줘",
}

CONFIRM_QUESTION = "팔을 받치고 계신가요?"


@dataclass(frozen=True)
class AppCommand:
    """앱 조작 하나. kind: connect_all · disconnect_all · connect_arm · disconnect_arm · goto ·
    torque · teleop · record_start · record_stop · photo.
    target: 탭 이름 · 팔 자리 · 원격조작 짝(없으면 None)."""

    kind: str
    target: str | None = None
    on: bool | None = None
    text: str = ""

    @property
    def needs_confirm(self) -> bool:
        """한 번 더 확인해야 하는 조작 (토크 끄기)."""
        return self.kind == "torque" and self.on is False and self.target is not None


@dataclass
class AppResult:
    """조작 결과. say = 소리 내어 말할 문장, tab = 옮겨 갈 화면, rows = 장치별 결과."""

    cmd: AppCommand | None
    ok: bool
    say: str
    tab: str | None = None
    rows: list[dict] = field(default_factory=list)
    asking: bool = False  # 확인을 기다리는 중 (토크 끄기)
    need_input: bool = False  # 빠진 것을 사람이 다시 말해야 함 (두뇌가 소리로 낸다)


@dataclass(frozen=True)
class Pending:
    """확인을 기다리는 조작. deadline 이 지나면 취소."""

    cmd: AppCommand
    question: str
    deadline: float


def _squash(text: str) -> str:
    """비교용: 자모 합치기 · 소문자 · 띄어쓰기와 문장 부호 빼기 (estop._squash 와 같다)."""
    text = unicodedata.normalize("NFC", text or "").lower()
    return re.sub(r"[\s\W_]+", "", text)


def parse(text: str, wake_words: tuple[str, ...] = ("써스데이", "thursday")) -> AppCommand | None:
    """말 한 마디 → AppCommand. 목록에 없거나 다른 말이 섞였으면 None (로봇 명령 길로)."""
    if "?" in (text or "") or "？" in (text or ""):
        return None  # "다 연결해 줄래?" 같은 물음은 명령으로 보지 않는다
    s = _squash(text)
    for w in sorted((_squash(w) for w in wake_words), key=len, reverse=True):
        if w and s.startswith(w):
            s = s[len(w) :]
            break
    if not s:
        return None
    for kind, rx in _COMPILED:
        m = rx.fullmatch(s)
        if m is None:
            continue
        g = m.groupdict()
        on = None if g.get("onoff") is None else g["onoff"] in ("켜", "걸어")
        pair = None if g.get("n") is None else ("a" if g["n"] in ("1", "하나") else "b")
        if kind.startswith("goto_"):
            return AppCommand("goto", kind[5:], text=text)
        if kind == "torque":
            slot = None
            if pair is not None:
                role = "leader" if g.get("who") == "리더" else "follower"
                slot = f"{role}_{pair}"
            return AppCommand("torque", slot, on, text)
        if kind == "teleop":
            return AppCommand("teleop", pair, on, text)
        return AppCommand(kind, text=text)
    return None


def _num(pair: str) -> int:
    return 1 if pair == "a" else 2


class AppControl:
    """앱 조작을 실행한다. 장치 모음 · 기록 · 녹화기만 쓴다.

    - hub: app.hw.hub.Hub (connect_all · disconnect_all · set_torque · teleop_set · arm · busy).
    - eventlog: app.core.eventlog.EventLog (기록 · 그래프 화면 요약). 없으면 요약 없이.
    - recorder: start() · stop() · photo() 가 .ok · .msg 를 가진 값을 돌려주는 녹화기 (작업 2.9).
      없으면 "녹화 기능이 아직 없어요".
    """

    def __init__(
        self,
        hub,
        *,
        eventlog=None,
        recorder=None,
        clock: Callable[[], float] = time.time,
        confirm_timeout_s: float = 10.0,
        wake_words: tuple[str, ...] = ("써스데이", "thursday"),
    ):
        self.hub = hub
        self.eventlog = eventlog
        self.recorder = recorder
        self.clock = clock
        self.confirm_timeout_s = confirm_timeout_s
        self.wake_words = wake_words
        self.pending: Pending | None = None

    def parse(self, text: str) -> AppCommand | None:
        return parse(text, self.wake_words)

    # ---------- 실행 ----------
    def run(self, cmd: AppCommand) -> AppResult:
        """조작 하나를 실행한다. 새 조작이 오면 기다리던 확인은 취소한다 (질문 자리는 하나).

        녹화 · 사진은 예외 — 화면 버튼으로 누르는 동안에도 토크 끄기 확인은 그대로 기다린다.
        """
        if cmd.kind not in RECORD_KINDS:
            self.pending = None
        fn = getattr(self, f"_run_{cmd.kind}", None)
        if fn is None:
            return AppResult(cmd, False, "모르는 앱 조작이에요.")
        return fn(cmd)

    def _arm_name(self, slot: str) -> str:
        return hb.arm_name(slot, getattr(self.hub, "names_path", hb.NAMES_PATH))

    def _run_connect_all(self, cmd: AppCommand) -> AppResult:
        rows = self.hub.connect_all()
        if len(rows) == 1 and rows[0].get("slot") == "-":  # 작업 중이라 안 함
            return AppResult(cmd, False, f"지금은 연결할 수 없어요. {rows[0]['msg']}.", rows=rows)
        ok = [r for r in rows if r["ok"]]
        fail = [r for r in rows if not r["ok"] and not r.get("skip")]
        say = f"장치 {len(ok)}개를 연결했어요."
        if fail:
            names = ", ".join(r["name"] for r in fail[:3])
            more = f" 외 {len(fail) - 3}개" if len(fail) > 3 else ""
            say += f" {len(fail)}개는 안 됐어요: {names}{more}. 이유는 설정 화면에 있어요."
        return AppResult(cmd, not fail, say, rows=rows)

    def _run_disconnect_all(self, cmd: AppCommand) -> AppResult:
        rows = self.hub.disconnect_all()
        if len(rows) == 1 and rows[0].get("slot") == "-":
            return AppResult(cmd, False, f"지금은 끊을 수 없어요. {rows[0]['msg']}.", rows=rows)
        return AppResult(cmd, True, "모두 끊었어요. 팔 토크는 그대로예요.", rows=rows)

    def _run_connect_arm(self, cmd: AppCommand) -> AppResult:
        """설정 탭 팔 카드의 연결 스위치 (말 목록에는 없음)."""
        if cmd.target not in hb.ARM_SLOTS:
            return AppResult(cmd, False, "어느 팔인지 알 수 없어요.")
        name = self._arm_name(cmd.target)
        r = self.hub.connect_one_arm(cmd.target)
        say = f"{name} 연결했어요." if r.ok else f"{name} 연결이 안 됐어요: {r.msg}"
        return AppResult(cmd, r.ok, say)

    def _run_disconnect_arm(self, cmd: AppCommand) -> AppResult:
        if cmd.target not in hb.ARM_SLOTS:
            return AppResult(cmd, False, "어느 팔인지 알 수 없어요.")
        name = self._arm_name(cmd.target)
        r = self.hub.disconnect_arm(cmd.target)
        say = (
            f"{name} 연결을 끊었어요. 토크는 그대로예요." if r.ok else f"{name} 못 끊어요. {r.msg}"
        )
        return AppResult(cmd, r.ok, say)

    def _run_goto(self, cmd: AppCommand) -> AppResult:
        tab = cmd.target if cmd.target in TABS else "main"
        say = {
            "main": "운영 화면이에요.",
            "log": self._log_summary(),
            "graph": self._graph_summary(),
            "settings": "설정 화면이에요.",
        }[tab]
        return AppResult(cmd, True, say, tab=tab)

    def _log_summary(self) -> str:
        events = self.eventlog.events(important_only=True) if self.eventlog else []
        if not events:
            return "기록 화면이에요. 아직 남은 사건이 없어요."
        last = events[-1]
        return f"기록 화면이에요. 사건 {len(events)}개, 마지막은 {last['label']}, {last['kind']}."

    def _graph_summary(self) -> str:
        temps = self.eventlog.temps() if self.eventlog else {}
        now = [pts[-1]["max"] for pts in temps.values() if pts and pts[-1]["max"] is not None]
        if not now:
            return "그래프 화면이에요. 아직 모터 온도 자료가 없어요."
        return f"그래프 화면이에요. 지금 가장 뜨거운 모터는 {max(now):.0f}도예요."

    def _run_torque(self, cmd: AppCommand) -> AppResult:
        if cmd.target is None:
            say = "어느 팔인지 말해 주세요. 예: 팔 1 토크 꺼 줘."
            return AppResult(cmd, False, say, need_input=True)
        name = self._arm_name(cmd.target)
        if self.hub.arm(cmd.target) is None:
            return AppResult(cmd, False, f"{name} 연결이 안 돼 있어요.")
        if cmd.on:
            r = self.hub.set_torque(cmd.target, True)
            say = f"{name} 토크를 켰어요." if r.ok else f"{name} 토크를 켜지 못했어요: {r.msg}"
            return AppResult(cmd, r.ok, say)
        if cmd.target.startswith("follower") and self.hub.busy():
            return AppResult(cmd, False, "작업 중에는 팔로워 토크를 끌 수 없어요.")
        q = f"{name} 토크를 끌게요. {CONFIRM_QUESTION} 받치고 있으면 '응'이라고 해 주세요."
        self.pending = Pending(cmd, q, self.clock() + self.confirm_timeout_s)
        return AppResult(cmd, True, q, asking=True)

    def _run_teleop(self, cmd: AppCommand) -> AppResult:
        if cmd.target is None:
            if cmd.on:
                say = "몇 번 원격조작인지 말해 주세요. 예: 원격조작 1 켜 줘."
                return AppResult(cmd, False, say, need_input=True)
            for p in hb.PAIRS:  # 번호 없이 끄기는 둘 다 끈다 (끄는 쪽은 안전)
                self.hub.teleop_set(p, False)
            return AppResult(cmd, True, "원격조작을 모두 껐어요.")
        n = _num(cmd.target)
        r = self.hub.teleop_set(cmd.target, bool(cmd.on))
        if not cmd.on:
            return AppResult(cmd, True, f"원격조작 {n}번을 껐어요.")
        say = f"원격조작 {n}번을 켰어요." if r.ok else f"원격조작 {n}번을 켤 수 없어요. {r.msg}."
        return AppResult(cmd, r.ok, say)

    def _recorder_call(self, cmd: AppCommand, method: str, done: str, fail: str) -> AppResult:
        if self.recorder is None:
            return AppResult(cmd, False, "녹화 기능이 아직 없어요.")
        r = getattr(self.recorder, method)()
        return AppResult(cmd, r.ok, done if r.ok else f"{fail}: {r.msg}")

    def _run_record_start(self, cmd: AppCommand) -> AppResult:
        return self._recorder_call(cmd, "start", "녹화를 시작했어요.", "녹화를 시작하지 못했어요")

    def _run_record_stop(self, cmd: AppCommand) -> AppResult:
        return self._recorder_call(cmd, "stop", "녹화를 끝냈어요.", "녹화를 끝내지 못했어요")

    def _run_photo(self, cmd: AppCommand) -> AppResult:
        return self._recorder_call(cmd, "photo", "사진을 찍었어요.", "사진을 찍지 못했어요")

    # ---------- 확인 (토크 끄기) ----------
    def confirm(self) -> AppResult | None:
        """기다리던 조작을 확인한다 (말 · 마우스 · 손짓 집기). 기다리는 것이 없으면 None."""
        p = self.pending
        if p is None:
            return None
        self.pending = None
        if self.clock() > p.deadline:
            return AppResult(p.cmd, False, "시간이 지나 토크 끄기를 취소했어요.")
        name = self._arm_name(p.cmd.target)
        r = self.hub.set_torque(p.cmd.target, False, confirmed=True)
        say = f"{name} 토크를 껐어요." if r.ok else f"{name} 토크를 끄지 못했어요: {r.msg}"
        return AppResult(p.cmd, r.ok, say)

    def cancel(self, say: str = "알겠어요, 토크를 그대로 둘게요.") -> AppResult | None:
        """기다리던 조작을 취소한다. 기다리는 것이 없으면 None."""
        p, self.pending = self.pending, None
        return None if p is None else AppResult(p.cmd, False, say)

    def expire(self) -> AppResult | None:
        """확인 시간이 지났으면 취소하고 결과를 돌려준다. 두뇌가 주기적으로 부른다."""
        p = self.pending
        if p is None or self.clock() <= p.deadline:
            return None
        return self.cancel("시간이 지나 토크 끄기를 취소했어요.")
