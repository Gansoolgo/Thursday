"""질문에 말로 대답하기 (작업 3.5).

동작 명령이 아닌 말(질문 · 인사)은 계획기 · Gate · Skill 로 보내지 않고 말로만 대답한다.
팔은 움직이지 않는다. 계획기(plan_hybrid)처럼 규칙이 먼저, 나머지만 모델:

- 사실 질문 (어디 있어 · 칸에 뭐 있어 · 뭐 보여 · 몇 개 · 뭐 하고 있어) → 작업대 상태로 바로 (규칙)
  작은 모델(Phi-4-mini int4)은 사실을 옮기다 틀리거나 빠뜨려서 (실험 기록 3.5) 맡기지 않는다.
- 그 밖의 말 (인사 · 감사 · 이름 · 기분 · 잡담) → 언어 모델이 자유롭게 1~2문장

    is_question(말, 물건 목록) → 대답 길로 갈 말인가
    reply(말, World State, 물건 목록, generate, doing) → {"text", "route"}
        route: "rule" (작업대 상태) · "llm" (모델) · "fallback" (모델 실패)
"""

from __future__ import annotations

import re
from collections.abc import Callable

from app.core import planner

# 실물 조각 색 (docs/plan/decisions.md D-14 · spikes/soma_seg/colors.py) → 말할 때 꾸밈 꼴
COLOR_NAMES = ("빨강", "주황", "노랑", "파랑", "갈색", "초록", "보라")
_COLOR_ADJ = {"빨강": "빨간", "노랑": "노란", "파랑": "파란"}
# 질문 · 인사로 보는 말 (띄어쓰기를 뺀 글자에서 찾는다)
_ASK_WORDS = (
    "뭐", "뭘", "무엇", "무슨", "어디", "어느", "몇", "어때", "어떻", "왜", "누구", "언제",
    "있어", "있니", "있나", "있냐", "없어", "보여", "보이", "하고있", "하는중", "알아", "맞아",
    "상태", "이름",
)  # fmt: skip
_SOCIAL = ("고마워", "고맙", "감사", "안녕", "잘했", "수고", "반가", "미안", "좋아", "대단")
_SLOT = re.compile(r"(?<![A-Za-z])([SsHh])\s?([1-9])(?!\d)")
_DOING = ("하고있", "뭐해", "뭐하", "하는중", "무슨일")
_SEE = ("보여", "보이", "몇", "있는조각", "조각뭐", "무슨조각", "어떤조각")
_WHERE = ("어디", "있어", "있니", "있나", "있냐", "보여", "보이", "없어")
NO_CAMERA = "카메라로 작업대를 아직 못 봤어요. 카메라를 연결하면 알려 드릴게요."
SYSTEM = (
    "너는 작업실 조수 로봇팔 '써스데이'다. 사람이 건넨 말에 한국어 존댓말(~요)로 1~2문장, "
    "짧고 다정하게 대답한다.\n"
    "[나에 대해]\n"
    "- 이름: 써스데이 (꼭 이 글자로 쓴다)\n"
    "- 할 수 있는 일: 조각 건네기, 조각을 칸에 놓기, 작업대 정리, 소마큐브 조립 돕기, "
    "녹화 · 사진, 작업대 상태 알려 주기\n"
    "- 소마큐브: 모양이 다른 조각 7개(V · L · T · Z · A · B · P, 색이 모두 다름)로 "
    "3×3×3 정육면체를 만드는 퍼즐\n"
    "[규칙]\n"
    "- 사람 이름, 지금 하는 일, 작업대 상태를 지어내지 않는다. 작업대에 무엇이 있는지 물으면 "
    "모른다고 하고 '써스데이, 뭐 보여?' 라고 물어 달라고 한다.\n"
    "- 팔을 움직이겠다고 약속하지 않는다. 시키려면 '써스데이, 빨간 조각 줘' 처럼 말하면 "
    "된다고 안내할 수 있다.\n"
    "- 고맙다는 말이 아니면 '천만에요' 로 시작하지 않는다. 사람 말을 되풀이하지 않는다.\n"
    "- 할 수 없는 일(요리 · 심부름 등)은 할 수 없다고 솔직히 말한다.\n"
    "- JSON · 목록 · 따옴표 없이 말할 문장만 쓴다."
)
# 예시 대화 (작은 모델은 시스템 문장 속 예보다 주고받은 대화를 더 잘 따른다)
EXAMPLES = (
    ("고마워", "천만에요. 또 필요하면 불러 주세요."),
    ("너 이름이 뭐야?", "저는 작업실 조수 로봇팔 써스데이예요."),
    ("오늘 기분 어때?", "좋아요! 오늘도 같이 조립해 봐요."),
    ("너는 뭘 할 수 있어?", "조각을 건네 드리거나 칸에 놓고, 작업대를 정리할 수 있어요."),
    ("배고파", "저는 음식을 드릴 수는 없어요. 잠깐 쉬면서 간식 드시고 오세요."),
)
_FALLBACK_TALK = (
    "네, 저는 써스데이예요. 필요한 조각이 있으면 '써스데이, 빨간 조각 줘' 처럼 말해 주세요."
)


def is_question(text: str, world: dict) -> bool:
    """대답 길로 갈 말인가. 동작 말 · 위험한 말이 있으면 아니다 (계획기로).

    조각 · 칸 이름이 있으면 질문 모양일 때만 ("T 조각 어디 있어?"), 없으면 모두 대화
    ("고마워" · "배고프다"). "T 조각" 처럼 이름만 있는 말은 덜 말한 명령이라 계획기로 간다.
    """
    t = (text or "").strip()
    if not t or planner.dangerous_request(t):
        return False
    p = planner.parse_utterance(t, world)
    if p.get("verbs"):  # "T 조각 줄래?" 처럼 질문 모양이어도 부탁이면 계획으로
        return False
    if not (p.get("objects") or _SLOT.search(t)):
        return True
    flat = re.sub(r"\s+", "", t)
    if t.endswith("?") or any(w in flat for w in _ASK_WORDS):
        return True
    return any(w in flat for w in _SOCIAL)


def _cls(obj_id: str) -> str:
    return re.sub(r"_\d+$", "", obj_id)


def _piece(obj_id: str, world: dict) -> str:
    """물건 id → "빨간 V 조각". 색을 모르면 이름만, 모르는 물건은 id 그대로."""
    o = world.get(_cls(obj_id)) or {}
    name = o.get("display_name") or obj_id
    color = o.get("color")
    return f"{_COLOR_ADJ.get(color, color)} {name}" if color else name


def _josa(word: str, with_batchim: str, without: str) -> str:
    """마지막 글자 받침에 따라 조사 고르기 ("조각은" · "칸에는")."""
    ch = word[-1] if word else ""
    has = "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0
    return with_batchim if has else without


def facts(ws: dict | None, world: dict, doing: str = "") -> str:
    """모델에 줄 사실 줄들. 좌표는 넣지 않는다 (칸 이름만)."""
    from app.ui import logic

    lines = []
    if not ws:
        lines.append("[작업대] 카메라로 작업대를 아직 못 봤어요 (조각 위치를 몰라요)")
    else:
        here = logic.visible_objects(ws)
        seen = [
            f"{_piece(i, world)} {s} 칸" if s else f"{_piece(i, world)} 칸 밖"
            for i, s in sorted(here.items())
        ]
        lines.append("[보이는 조각] " + (", ".join(seen) or "없음"))
        seen_cls = {_cls(i) for i in here}
        missing = [
            _piece(k, world) for k, o in world.items() if o.get("color") and k not in seen_cls
        ]
        lines.append("[안 보이는 조각] " + (", ".join(missing) or "없음"))
        slots = ws.get("slots") or {}
        empty = sorted(sid for sid, s in slots.items() if not s.get("occupied_by"))
        lines.append("[빈 칸] " + (" ".join(empty) or "없음"))
        for rid, r in sorted((ws.get("robots") or {}).items()):
            if r.get("holding"):
                lines.append(f"[로봇] {rid} 쥐고 있음: {_piece(r['holding'], world)}")
    lines.append(f"[지금 하는 일] {doing or '쉬는 중'}")
    return "\n".join(lines)


def _visible_line(here: dict, world: dict) -> str:
    if not here:
        return "지금 보이는 조각이 없어요."
    # 수납칸(S) → 전달 칸(H) → 칸 밖 순서로
    order = sorted(
        here.items(), key=lambda kv: (kv[1] is None, (kv[1] or "")[:1] != "S", kv[1] or "", kv[0])
    )
    items = ", ".join(f"{_piece(i, world)}({s} 칸)" if s else _piece(i, world) for i, s in order)
    return f"지금 보이는 조각은 {len(here)}개예요: {items}."


def rule_answer(text: str, ws: dict | None, world: dict, doing: str = "") -> str | None:
    """작업대 상태로 바로 답할 수 있는 사실 질문이면 그 대답, 아니면 None (모델로)."""
    from app.ui import logic

    flat = re.sub(r"\s+", "", text)
    if any(w in flat for w in _DOING):
        if doing:
            return f"지금 {doing}{_josa(doing, '을', '를')} 하고 있어요."
        return "지금은 쉬고 있어요. 필요한 조각이 있으면 말씀해 주세요."
    slot = _SLOT.search(text)
    objs = [o for o in planner.parse_utterance(text, world).get("objects") or [] if o in world]
    asks_see = any(w in flat for w in _SEE)
    if not (slot or (objs and any(w in flat for w in _WHERE)) or asks_see):
        return None
    if not ws:
        return NO_CAMERA
    here = logic.visible_objects(ws)
    if slot:
        sid = f"{slot.group(1).upper()}{slot.group(2)}"
        inside = [i for i, s in sorted(here.items()) if s == sid]
        if not inside:
            return f"{sid} 칸은 비어 있어요."
        names = ", ".join(_piece(i, world) for i in inside)
        return f"{sid} 칸에는 {names}{_josa(names, '이', '가')} 있어요."
    if objs:
        said = []
        for cls in objs:
            name = _piece(cls, world)
            at = [s for i, s in sorted(here.items()) if _cls(i) == cls]
            if not at:
                said.append(f"{name}{_josa(name, '은', '는')} 지금 안 보여요.")
            elif at[0]:
                said.append(f"{name}{_josa(name, '은', '는')} {at[0]} 칸에 있어요.")
            else:
                said.append(f"{name}{_josa(name, '은', '는')} 보이는데 칸 밖에 있어요.")
        return " ".join(said)
    return _visible_line(here, world)


def _clean(out: str) -> str:
    """모델 글에서 말할 문장만: 따옴표 · 줄바꿈 정리, 앞 2문장."""
    t = (out or "").strip().strip("\"'“”‘’").strip()
    if not t or t.startswith(("{", "[")):
        return ""
    t = " ".join(t.split())
    if "→" in t:  # "사람 말 → 대답" 꼴로 되받아 적으면 대답만
        t = t.rsplit("→", 1)[1].strip()
    parts = re.findall(r"[^.!?。]+[.!?。]?", t)
    return " ".join(p.strip() for p in parts[:2] if p.strip())


def reply(
    text: str,
    ws: dict | None,
    world: dict,
    generate: Callable[[list[dict]], str],
    doing: str = "",
) -> dict:
    """질문에 대한 대답. 사실 질문은 규칙, 그 밖은 generate(messages) → 모델 글자."""
    said = rule_answer(text, ws, world, doing)
    if said:
        return {"text": said, "route": "rule"}
    messages = [{"role": "system", "content": SYSTEM}]
    for q, a in EXAMPLES:
        messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
    messages += [
        # 작업대 목록은 주지 않는다 — 작업대 질문은 규칙이 답하고, 모델은 상관없는 말에도
        # 목록을 옮겨 적었다 (작업 3.5 실험)
        {"role": "user", "content": f"[사실]\n[지금 하는 일] {doing or '쉬는 중'}\n\n사람: {text}"},
    ]
    try:
        said = _clean(generate(messages))
    except Exception:  # 모델 없음 · 오류 — 정해진 문장으로
        said = ""
    if said:
        return {"text": said, "route": "llm"}
    return {"text": _FALLBACK_TALK, "route": "fallback"}
