"""써스데이가 소리로 할 말을 짧게 다듬는다 (#280, 12/16 팀 말투 결정).

화면 글자(brain.said)는 그대로 두고, 스피커로 보내는 말만 다듬는다.
그래서 소리에서 뺀 안내 · 자세한 이유는 화면에서 그대로 볼 수 있다.

말투 규칙 (thursday/써스데이_말_소리_화면_v2.xlsx 에서 팀이 고친 말):
1. 이유 + 결과를 한 문장으로 ("조각을 놓쳐 끝내지 못했어요.").
2. 뒤에 붙는 안내("~해 주세요", "다시 말해 주세요", "기다릴게요")는 화면에만.
3. 영어 코드(GRASP_FAILED) · follower_a · 괄호 · 좌표 · 파일 이름은 읽지 않는다.
4. 조각이 3개 이상이면 "조각들" (2개까지는 이름을 말함).
5. 20번 말할 때 1번은 앞에 "휘성님, " 을 붙인다.
6. 안전 말(멀티탭을 꺼 주세요 · 팔을 받치고 계신가요?)은 남긴다.

표에 없는 말은 규칙 3 · 4 · 5 와 같은 말 두 번 겹침만 고친다.
다듬기는 입 스레드(voice_loop._speak_one)가 스피커 바로 전에 부른다 (SpeechStyle.sound).
두뇌에서 먼저 줄이면 질문 · 대답 비교가 어긋나 "응" 을 못 듣는다 (PR #281 리뷰 1번).
로봇은 움직이지 않는다. 문자열만 바꾼다.
"""

from __future__ import annotations

import re
from collections.abc import Callable

NAME = "휘성님, "
NAME_EVERY = 20  # 이 횟수마다 한 번 이름을 부른다

# 팔 아이디 → 소리 (app/hw/hub.py: follower_a = 팔로워 1, follower_b = 팔로워 2)
_ARM_IDS = {"follower_a": "팔 1", "follower_b": "팔 2", "follower_1": "팔 1", "follower_2": "팔 2"}

# 실패 코드 → "~해" (이유 + 결과 한 문장용). 없는 코드는 읽지 않고 뺀다.
_FAIL_CODES = {
    "GRASP_FAILED": "조각을 놓쳐",
    "PLACE_MISMATCH": "조각이 칸 밖에 놓여",
    "OBJECT_NOT_FOUND": "조각을 찾지 못해",
    "SLOT_OCCUPIED": "놓을 칸이 차 있어",
    "OUT_OF_REACH": "팔이 닿지 않아",
    "ARM_CONFLICT": "다른 팔과 길이 겹쳐",
    "ESTOP": "정지돼서",
}

# "~어요." 로 끝나는 이유 문장 → "~어" (뒤에 "끝내지 못했어요" 를 붙이려고)
_LINK_ENDS = (
    ("못했어요", "못해"),
    ("놓쳤어요", "놓쳐"),
    ("있어요", "있어"),
    ("없어요", "없어"),
    ("겹쳐요", "겹쳐"),
    ("멈췄어요", "멈춰"),
    ("않았어요", "않아"),
    ("않아요", "않아"),
    ("넘었어요", "넘어"),
    ("이에요", "이라"),
    ("예요", "라"),
)

_CODE = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b|\b[A-Z]{3,}\b")
_PIECE = r"\S+ 조각"
_MANY = re.compile(rf"{_PIECE}(?: · {_PIECE}){{2,}}")  # 조각 3개 이상
_SLOTS = re.compile(r"칸 \d+(?: · 칸 \d+)+에")  # 칸 여러 개
_PAREN = re.compile(r"\s*\((?:[^()]|\([^()]*\))*\)")  # 괄호 (안에 괄호 하나까지)
_FIRST = r"첫 조각은 직접 가져가 주세요\."
_SENT = re.compile(r"(?:[^.?!]|\.(?=\d))+[.?!]?")  # "1.5" 의 점은 문장 끝이 아니다 (효신 리뷰)
# 소수점 · 각도 · mm 가 든 실패 이유는 소리로 읽지 않는다 — 화면 글자에서 본다 (12/16 결정)
_MEASURE = re.compile(r"\d\.\d|°|\d\s*mm\b")

# 읽는 소리로 받침이 있는지 (1 일 · 2 이 · 3 삼 …) — "팔 2이" → "팔 2가"
_NUM_BATCHIM = {"0": True, "1": True, "2": False, "3": True, "4": False, "5": False,
                "6": True, "7": True, "8": True, "9": False}  # fmt: skip


def _link(reason: str) -> str | None:
    """ "조각을 쥐지 못했어요" → "조각을 쥐지 못해". 바꿀 수 없으면 None."""
    reason = reason.strip().rstrip(".")
    reason = reason.replace("매트 확인 범위 밖에", "매트 밖에")
    for end, link in _LINK_ENDS:
        if reason.endswith(end):
            return reason[: -len(end)] + link
    return None


def _code_words() -> dict[str, str]:
    """두뇌의 실패 코드 → 사람 말 표 (부를 때 가져온다: 두뇌 ↔ 이 파일이 서로 import 하지 않게)."""
    from app.core.brain import _CODE_WORDS

    return _CODE_WORDS


def _failed(m: re.Match) -> str:
    """ "끝내지 못했어요. {이유}" → "{이유}해 끝내지 못했어요." (뒤 안내는 화면에만).

    이어 붙이지 못하는 이유는 버리지 않고 그대로 읽는다 (PR #281 리뷰 3번).
    안전 말은 SpeechStyle.short 가 다시 붙인다 (리뷰 4번).
    """
    rest = _PAREN.sub("", m.group(1)).strip()
    if "돌려야" in rest:  # wrist_grasp: "한 번에 1.5° 돌려야 함 — 돌리지 않음"
        return "끝내지 못했어요. 큐브를 돌려야 해요."
    if _MEASURE.search(rest):  # 값은 화면에만
        return "끝내지 못했어요."
    first = next((s.strip() for s in _SENT.findall(rest) if s.strip()), "")
    if not first:
        return "끝내지 못했어요."
    code = _CODE.search(first)
    if code:
        name = code.group(0)
        link = _FAIL_CODES.get(name) or _link(_code_words().get(name, ""))
        return f"{link} 끝내지 못했어요." if link else "끝내지 못했어요."
    link = _link(first)
    return f"{link} 끝내지 못했어요." if link else f"끝내지 못했어요. {first.rstrip('.')}."


def _cant_move(m: re.Match) -> str:
    """ "지금은 못 움직여요. {이유}" → "{이유}해 못 움직여요."."""
    why = _CODE.sub("", m.group(1)).replace(":", " ").strip()
    for key, say in _CANT_MOVE:
        if key in why:
            return say
    return f"지금은 못 움직여요. {why}"


_CANT_MOVE = (
    ("손 감지가 꺼져", "손 감지가 꺼져 있어 못 움직여요."),
    ("칸 상태를 아직 몰라", "잠시 뒤 다시 요청해 주세요."),
    ("작업 구역에 손이 보여", "손을 빼 주세요. 작업 구역에 손이 보여요."),
    ("칸이 찼어요", "칸이 차서 못 움직여요."),
    ("앞 실행이 아직 도는 중", "앞 실행이 아직 도는 중이라 못 움직여요."),
    ("읽은 뒤 손이 들어왔", "작업대를 읽은 뒤 손이 들어와 못 움직여요."),
    ("팔을 다 접지 못해", "팔을 다 접지 못해 못 움직여요."),
)

Rule = tuple[re.Pattern, str | Callable[[re.Match], str]]


def _r(pattern: str, repl: str | Callable[[re.Match], str]) -> Rule:
    return re.compile(pattern), repl


# 팀이 고친 표 (엑셀 줄 번호). 위에서부터 차례로 바꾼다.
_RULES: list[Rule] = [
    # 1. 확인 질문 (5 · 6 · 8)
    _r(r"^(.+?)[을를] 건네 드릴게요\. 괜찮으세요\?$", r"\1 드릴까요?"),
    _r(r"게요\. 괜찮으세요\?$", "까요?"),
    _r(r"^어느 것을 드릴까요\?.*$", "어느 조각 드릴까요?"),
    _r(r"^명령을 처리하지 못했어요\. 다시 말해 주세요\.$", "다시 말해 주세요."),  # 10
    _r(r"^수고하셨어요! .*$", "수고하셨어요!"),  # 12
    # 3. 실패 (13 ~ 18)
    _r(r"^끝내지 못했어요\.\s*(.*)$", _failed),
    _r(
        r"^(.+?)이 (.+?)을 지금 자리 · 방향으로는 못 집어요.*$",
        r"\1이 \2을 지금 자리 · 방향으로는 못 집어요. 조각을 옮겨 주세요.",
    ),  # fmt: skip
    _r(rf"^({_PIECE}) 놓쳤어요\. 다시 집을게요\.$", r"\1을 놓쳐 다시 집을게요."),
    # 4. 지금 못 움직일 때 (19 ~ 25)
    _r(r"^지금은 못 움직여요\.\s*(.*)$", _cant_move),
    # 5. 손 (29 ~ 34)
    _r(r"^손 때문에 멈췄어요\. .*$", "손 때문에 멈췄어요."),
    _r(r"^손이 비켜서 하던 것을 이어서 할게요\.$", "손이 비켜서 이어 할게요."),
    _r(r"손 감지가 멈춰서 팔을 세웠어요\.", "손 감지가 멈춰 팔을 세웠어요."),
    # 6. 정지 (36 ~ 43)
    _r(r" ?(?:팔을 )?확인한 뒤 화면에서 정지를 풀어 주세요\.", ""),
    _r(r"^작업대를 확인해 주세요\. 정지를 풀까요\?$", "작업대를 확인하고 정지를 풀까요?"),
    _r(r"^비상정지했어요\. .*$", "비상정지했어요."),
    _r(r"^빨간 비상정지 버튼이 해제됐어요\..*$", "빨간 버튼이 풀렸어요."),
    _r(r" 앱을 다시 켤게요\. 팔은 움직이지 않아요\.$", ""),
    _r(r"^비상정지 장치 연결이 끊겨서 멈췄어요\..*$", "비상정지 장치 연결이 끊겨 멈췄어요."),
    _r(r"^정지 풀림\b.*$", "정지를 풀었어요."),
    # 7. 조립 (45 ~ 57)
    _r(r"^(?:기다릴게요\. )?작업대 칸 상태를 몰라 다음 조각을 집지 못해요\.$", "잠시만요."),
    _r(r"띠 위에 손을 펴면 드릴게요\.", "손을 펴면 드릴게요."),
    _r(rf"^((?:조립 .+?할게요\.|{_FIRST}).*?) {_MANY.pattern}이 안 보여요\.$", r"\1"),
    _r(r"^(.+?) 들고 있어요\. \S+에 손을 펴 주세요\.$", r"\1 들고 있어요."),
    _r(r" 다음 조각 들고 기다릴게요\.", ""),
    _r(r"^기다릴게요\. ", ""),
    _r(r" 가져가시면 놓을게요\.", ""),
    _r(r" 건넴 띠에 손을 멈추면 바로 드려요\.", ""),
    _r(r"^.+?에 있는 (.+?)[은는] 안 쓰시나요\? 정리할까요\?$", r"\1 정리할까요?"),
    _r(r"^작업대를 보는 중이에요\. 보이면 바로 시작할게요\.$", "작업대를 보는 중이에요."),
    # 8. 정리 (59 ~ 65)
    _r(
        r"^알겠어요\. 비우시는 동안 로봇 구역 조각을 수납칸에 넣어 둘게요\.$",
        "알겠어요. 조각들을 수납칸에 넣어 둘게요.",
    ),  # fmt: skip
    _r(r"^비우신 동안 (.+?)[을를] .+?에 넣었어요\. .+? 넣지 못했어요.*$", r"\1만 칸에 넣었어요."),
    _r(r"^팔이 조각을 쥔 채 멈춰서 정리를 그만뒀어요\..*$", "조각을 쥔 채 멈춰 정리를 그만뒀어요."),
    _r(r"^([A-Z]) 를 (\S+) 로 옮기면 가까워요\. 옮길까요\?$", r"\1 조각을 \2 칸으로 옮길까요?"),
    _r(r"^옮기던 조각만 칸에 놓고 바로 시작할게요\.$", "옮기던 조각만 놓고 시작할게요."),
    # 9. 팔 접기 (67 ~ 72)
    _r(r"할 일이 없어서 ", "할 일이 없어 "),
    _r(r"이 매트 밖이에요\. 준비 자세로", "이 매트 밖이라 준비 자세로"),
    _r(r"^팔을 접는 중이에요\. 다 접으면 바로 시작할게요\.$", "팔을 접는 중이에요."),
    _r(r"^(.+?)의 접힌 자세가 손끝 값이라.*$", r"\1의 접힌 자세가 아직 없어서 접을 수 없어요."),
    # 10. 종료 (73 ~ 76)
    _r(r"^종료할게요\. 쥔 조각은 놓고 팔을 접을게요\.$", "종료할게요."),
    _r(r"^종료했어요\. .+?[은는] 확인해 주세요\.$", "종료했어요."),
    _r(
        r"^(.+?)[은는] 접지 못했어요\. 집게가 반쯤 닫혀 있어요\..*$",
        r"집게가 반쯤 닫혀 \1을 접지 못했어요.",
    ),
    # 11. 토크 · 연결 · 카메라 (77 ~ 79)
    _r(r"(토크를 끌게요\. .+?\?) 받치고 있으면 '응'이라고 해 주세요\.$", r"\1"),
    _r(r"^준비가 덜 됐어요\..*$", "연결이 필요해요."),
    _r(
        r"^정면 카메라(?:가| 보정이 \S+) 틀어져서 팔을 막았어요\..*$",
        "정면 카메라가 틀어져 팔을 막았어요.",
    ),
]


def _tidy(text: str) -> str:
    """표에 없는 말도 거치는 정리: 코드 · 괄호 · 겹친 말 · 끝의 "다시 말해 주세요"."""
    text = _PAREN.sub("", text)
    text = re.sub(r"\s*\[[^\]]*\]", "", text)
    text = text.replace(" — ", ". ").replace("—", ". ")
    text = _CODE.sub("", text)
    text = re.sub(r"\s*·\s*([.?!])", r"\1", text)  # 코드를 뺀 뒤 남은 "·"
    text = _MANY.sub("조각들", text)
    if "조각들" in text:
        text = _SLOTS.sub("칸에", text)
    sents = [s.strip() for s in _SENT.findall(text) if s.strip()]
    out: list[str] = []
    for s in sents:
        if out and (s == out[-1] or out[-1].endswith(" " + s)):  # "…옮길까요? 옮길까요?"
            continue
        out.append(s)
    if len(out) > 1 and out[-1] == "다시 말해 주세요.":
        out.pop()
    text = " ".join(out)
    text = re.sub(
        r"(팔 (\d))([이가]) ",
        lambda m: m.group(1) + ("이 " if _NUM_BATCHIM[m.group(2)] else "가 "),
        text,
    )
    return re.sub(r"\s{2,}", " ", text).strip()


# 안전 말: 어떤 규칙을 거쳐도 소리에서 빠지면 안 된다 (PR #281 리뷰 4번)
SAFETY_WORDS = ("정지 명령이 실패", "멀티탭", "받치고 계신가요")
# 다듬지 않는 말: 듣는 창을 여는 "네?" · 되묻기 (voice_loop.LISTEN_AGAIN 과 같은 글자)
KEEP_AS_IS = ("네?", "다시 말씀해 주실래요?")


def _bare(s: str) -> str:
    return s.strip().rstrip(".?!").strip()


def _keep_safety(original: str, out: str) -> str:
    """원래 문장에 있던 안전 말이 out 에서 빠졌으면 원래 차례대로 뒤에 다시 붙인다."""
    kept = [_bare(s) for s in _SENT.findall(out)]
    add = []
    for s in _SENT.findall(_PAREN.sub("", original)):
        s = s.strip()
        if s and any(w in s for w in SAFETY_WORDS) and _bare(s) not in kept:
            add.append(s if s[-1] in ".?!" else s + ".")
    return " ".join([out, *add]).strip() if add else out


class SpeechStyle:
    """Brain 이 스피커로 보내기 전에 부른다. 화면 글자는 바꾸지 않는다."""

    def __init__(self, name: str = NAME, every: int = NAME_EVERY):
        self.name = name
        self.every = every
        self.count = 0

    def sound(self, text: str) -> str:
        """입 스레드가 스피커로 보내기 바로 전에 부른다. "네?" · 되묻기는 그대로 (이름도 안 셈)."""
        if text in KEEP_AS_IS:
            return text
        return self.shape(text)

    def shape(self, text: str) -> str:
        """소리로 할 말. 20번에 1번 앞에 "휘성님, "."""
        out = self.short(text)
        self.count += 1
        if self.every and self.count % self.every == 0 and out:
            out = self.name + out
        return out

    @staticmethod
    def short(text: str) -> str:
        """이름 없이 짧게만 다듬는다."""
        out = str(text or "").strip()
        for key, say in _ARM_IDS.items():
            out = out.replace(key, say)
        original = out
        for pattern, repl in _RULES:
            out = pattern.sub(repl, out)
        return _keep_safety(original, _tidy(out))
