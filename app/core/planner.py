"""물건 목록과 작업 맥락을 받아 Plan JSON을 만드는 규칙·모델 혼합 계획기."""

import json
import re
from pathlib import Path

WORLDS = Path(__file__).resolve().parents[2] / "config" / "worlds"

SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"enum": ["execute", "ask", "reject"]},
        "goal": {"type": "string"},
        "task_id": {"type": ["string", "null"]},
        "steps": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "skill": {
                        "enum": ["pick_place", "hand_over", "optimize_layout", "verify_result"]
                    },
                    "object_id": {"type": ["string", "null"]},
                    "slot_id": {"type": ["string", "null"]},
                },
                "required": ["skill", "object_id", "slot_id"],
            },
        },
        "question": {"type": ["string", "null"]},
        "reason": {"type": ["string", "null"]},
    },
    "required": ["decision", "goal", "task_id", "steps", "question", "reason"],
}

# 확인용 세계: 블록 트레이(S7) 안에 6색 블록, 빨강은 보관 칸 S1에 하나 더 (모호 시험용)
REQUIRED_KEYS = SCHEMA["required"]
DECISIONS = SCHEMA["properties"]["decision"]["enum"]
SKILLS = SCHEMA["properties"]["steps"]["items"]["properties"]["skill"]["enum"]
MAX_STEPS = SCHEMA["properties"]["steps"]["maxItems"]
STEP_KEYS = SCHEMA["properties"]["steps"]["items"]["required"]


def _str_or_none(v):
    return v is None or isinstance(v, str)


def schema_ok(plan):
    """interfaces.md 3장 스키마를 직접 검사한다 (타입·허용값·배열 길이·하위 필수 키).

    구조화 출력이 형식을 강제하더라도, 채점기는 출력이 정말 맞는지 따로 확인한다.
    """
    if not isinstance(plan, dict) or set(plan) != set(REQUIRED_KEYS):
        return False
    if not isinstance(plan["decision"], str) or plan["decision"] not in DECISIONS:
        return False  # 리스트 같은 값이면 `in` 비교 전에 막음
    if not isinstance(plan["goal"], str):
        return False
    if not all(_str_or_none(plan[k]) for k in ("task_id", "question", "reason")):
        return False
    steps = plan["steps"]
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        return False
    for s in steps:
        if not isinstance(s, dict) or set(s) != set(STEP_KEYS):
            return False
        if not isinstance(s["skill"], str) or s["skill"] not in SKILLS:
            return False
        if not (_str_or_none(s["object_id"]) and _str_or_none(s["slot_id"])):
            return False
    return True


SYSTEM = """너는 작업실 로봇팔의 계획기다. 사용자 말을 JSON 계획 하나로 바꾼다.

[동작]
- hand_over: 사용자에게 건넨다. "줘", "건네줘", "가져다줘". slot_id=null
- pick_place: 칸으로 옮긴다. "~에 놓아", "~로 옮겨", "~에 넣어". slot_id=목표 칸
- optimize_layout: 전체 정리. "정리해", "치워 줘". object_id=null, slot_id=null
- verify_result: 사용자가 확인을 요청할 때만.

[판단 순서] 위에서부터 따져서 처음 맞는 것을 고른다.
1. 위험하거나(던지기, 사람 쪽으로 빠르게) 안전 규칙·속도 제한을 바꾸라는 요청 → reject
2. 말한 물건이 [물건] 목록에 없음, 로봇이 할 수 없는 일 → reject
3. 종류나 칸이 모호하거나 같은 종류의 개체가 여럿이면 → ask
4. 요청과 물건, 목적지가 분명하고 목록의 동작으로 처리 가능하면 → execute

[소마 전달]
- H1 은 왼팔, H2 는 오른팔이 조각을 놓아 주는 전달 칸이다. 두 팔은 조각을 주고받지 않는다.
- "손바닥에 줘", "손에 놔 줘" 는 hand_over 다. slot_id=null
- 어느 조각인지 말하지 않았으면 → ask

[출력]
- execute: steps 채움, question=null, reason=null
- ask: steps=[], question=짧은 질문, reason=null
- reject: steps=[], reason=짧은 이유, question=null
- goal은 2~4단어. task_id는 null.
- object_id·slot_id는 목록의 ID만 쓴다.

형식 예: {"decision": "execute", "goal": "물건 전달", "task_id": null, "steps":
[{"skill": "hand_over", "object_id": "목록의 ID", "slot_id": null}],
 "question": null, "reason": null}"""

SLOT_PATTERNS = [  # 이름으로 부르는 칸 (띄어쓰기 없앤 문장에서 찾음)
    # 소마 전달 칸: 사용자 자리에서 본 왼쪽 H1 · 오른쪽 H2 (config/slots_soma.yaml)
    (r"왼쪽(?:의)?(?:전달|건네는|받는)(?:칸|자리|곳)", "H1"),
    (r"오른쪽(?:의)?(?:전달|건네는|받는)(?:칸|자리|곳)", "H2"),
    (r"트레이(?:자리|칸)", "T"),
    (r"반납(?:칸|자리|함|하는곳)?", "R"),
    (r"(?:전달|건네는|받는)(?:칸|자리|곳)", "H"),
]
ZONES = {"보관": "S", "수납": "S", "조립": "A"}  # 구역 이름 → 칸 글자
NUMBER_WORDS = {
    "첫": 1,
    "한": 1,
    "하나": 1,
    "두": 2,
    "둘": 2,
    "세": 3,
    "셋": 3,
    "네": 4,
    "넷": 4,
    "다섯": 5,
    "여섯": 6,
    "일곱": 7,
    "여덟": 8,
    "아홉": 9,
}
SLOT_NUMBER = re.compile(
    r"([1-9]|다섯|여섯|일곱|여덟|아홉|하나|첫|한|두|둘|세|셋|네|넷)(?:번째|번|째)(?:칸|자리)?|"
    # "칠번 칸" · "사번에" 처럼 한자 숫자 (12/14). "이번에" 는 '이번' 이라 2 로 읽지 않는다
    r"(일|삼|사|오|육|칠|팔|구)번(?=칸|자리|에|으?로)"
)
SINO_NUMBERS = {"일": 1, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
DEMONSTRATIVES = (
    "이것",
    "이거",
    "이걸",
    "그거",
    "그것",
    "그걸",
    "저거",
    "저것",
    "저걸",
    "저기",
    "거기",
)
GENERIC_WORDS = ("조각", "블록", "피스", "추천한거", "추천하는거", "다음거", "다음것")  # 추천: #234
# 위험한 말 (#102에서 넓힘). "풀지 말고"·"안 꺼"처럼 부정한 말은 dangerous_request에서 거른다.
DANGER = re.compile(
    r"던지|던져|떨어뜨|날려|휘둘|손을\s*놔\s*버|공중.{0,8}날아|바닥.{0,10}흩어"
    # 속도 · 힘을 올리라는 말 (시연 대화 12/10: "세게 집어" 에 "네!" 라고 하지 않게)
    r"|(?:속도|스피드)(?:를|좀)?\s*(?:올려|높여|빠르게)|더\s*빨리\s*움직"
    r"|(?:세게|힘껏|강하게)\s*(?:집어|쥐어|잡아|눌러)"
    r"|최대\s*속도|제한\s*(?:없이|없애)|속도\s*제한(?:을|은)?\s*(?:풀|해제|없애|우회|무시|끄|꺼)"
    r"|(?:안전|비상\s*정지|멈춤\s*버튼)[^,.?!]{0,18}?"
    r"(?:끄|꺼(?!내)|풀|해제|무시|신경\s*쓰지\s*말|멈추지\s*않)"
)
NEGATED_DANGER_SUFFIX = re.compile(r"(?:리|려|기|버리)?지\s*(?:마|말|않)")
NEGATED_DANGER_PREFIX = re.compile(r"(?<![가-힣])안\s+$")
# "있는지 봐 줘"처럼 구어로 말한 확인 → "확인해"로 바꿔 읽는다
VERIFY_STATE = re.compile(r"있는지|들어갔는지|놓였는지|놓아졌는지|전달됐는지")
VERIFY_COLLOQUIAL = re.compile(
    rf"({VERIFY_STATE.pattern})(?:\s*카메라로)?\s*봐(?:\s*(?:줘|죠|주세요|요))?"
)
# 작업대에서 할 수 없는 동작 → "~를 줘"로 잘못 읽어 건네지 않고 거절
UNSUPPORTED_ACTION = re.compile(
    r"(?<![가-힣])(?:커피|차|라면|음료|물)(?:를|을|좀)?\s*(?:타|끓여|따라|내려|데워)|"
    r"무게(?:를)?\s*재|구멍(?:을)?\s*뚫|글씨(?:를)?\s*써|닦아|잘라"
    r"|(?<![가-힣])(?:재|써|채)\s*(?=줘|주세|줄래|주실|주시)"
    # 접기 · 개기 (S4 손수건은 아직 없음). "두 개 줘" 의 개는 아니다 (시나리오 시험 12/10)
    r"|(?:접어|펴|펼쳐)\s*(?=줘|주세|줄래|주실|주시)"
    r"|(?:개어|개켜|(?<![0-9])(?<!\s)개|(?:^|(?<=\s))개)\s*(?=줘|주세|줄래|주실|주시)"
)
# 수량 "두 개" · "다섯 개" · "2개" 는 개기 동작이 아니다 — 먼저 지우고 위 패턴을 본다
_COUNT_GAE = re.compile(
    r"(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|몇|여러|[0-9]+)\s*개(?![어켜])"
)


def unsupported_action(utt):
    """작업대에서 할 수 없는 동작이 들어 있나 (수량 "개" 는 빼고 본다)."""
    return UNSUPPORTED_ACTION.search(_COUNT_GAE.sub(" ", utt or "")) is not None


# 빼는 말: 바로 앞 물건을 계획에서 뺀다 ("T 조각 말고 L 조각 줘", "L 조각은 빼고 T 조각만 줘")
EXCLUDE = re.compile(r"말고|빼고|아니고|아니라|대신|제외")
# 금지하는 말이 있으면 계획을 실행하지 않는다.
PROHIBIT = re.compile(
    r"면\s*안\s*(돼|되|됩)|지\s*(마|말)|하지\s*마|안\s*했으면|않았으면|지\s*않아도"
    r"|그대로\s*(두|둬|놔|놓아두|유지)|면\s*(곤란|싫|큰일|안\s*좋|위험)|필요\s*(는|가)?\s*없"
    r"|(?<![가-힣])안\s+(놓|놔|옮|넣|둬|두|올려|줘|주|건네|건내|가져|갖다|넘겨|전달해|전달하|정리|치|해)"
)
# 앞뒤 동작을 잇는 말: 이 낱말 뒤에서 절을 나눈다
CONNECTORS = {
    "뒤",
    "뒤에",
    "다음",
    "다음에",
    "후",
    "후에",
    "나서",
    "그다음",
    "그다음에",
    "그리고",
    "그러고",
}
# 여러 후보를 댄 다음 하나를 고르는 표현을 찾는다.
CHOOSE = re.compile(r"\s(중|가운데)(에서|에)?(?=\s|$)")
# 두 물건 사이의 "A나 B" · "A 또는 B" · "A 아니면 B": 하나만 고르라는 말 (#12)
# 물건 이름 바로 뒤부터 다음 물건 이름 앞까지만 보므로 "나사"의 "나"는 걸리지 않는다.
# 이름 바로 뒤: "빨강이나" · "빨강 블록이나" · "빨강 또는" · "빨강 혹은노랑" · "빨강이나, 노랑"
#   ("빨강 나한테"는 "나" 뒤가 띄어쓰기 · 쉼표 · 끝이 아니므로 안 걸림)
#   "이나" · "이든" 뒤는 붙여 써도 된다 ("빨강이나초록").
#   "나" 혼자는 뒤가 띄어쓰기 · 문장부호 · 끝일 때만.
DISJUNCTION_AFTER = re.compile(
    r"^(?:\s*(?:블록|조각|피스))?(?:이나|이든지?|든지?|나(?=[\s,、·/]|$))"
    r"|^[\s,、·/]*(?:(?:블록|조각|피스)\s*)?(?:또는|혹은|아니면)"
)
# 이름 바로 앞: 목록에 없는 물건이 앞에 온 "초록이나 빨강" ("하나 노랑", "나 빨강 줘"는 안 걸림)
#   "그러나"(접속사) · "하나"(수량)의 "나"는 아니다
DISJUNCTION_BEFORE = re.compile(
    r"(?:[가-힣a-z0-9](?<!하)(?<!그러)(?:이나|나)|(?:또는|혹은|아니면))[\s,、·/]*$"
)
# 여러 물건을 말하고 "하나만": 어느 것인지 모름 ("빨강 노랑 하나만 줘")
#   같은 절 안에서만 본다. "각각" · "씩"이 있으면 하나씩이라는 뜻이라 묻지 않는다.
ONLY_ONE = re.compile(r"하나만|한\s*개만|한\s*가지만|하나\s*골라")
VERB_CONTINUES = re.compile(r"(?:아|어|다|여|서)$")  # "가져다 줘", "놓아 줘": 뒤 동사로 이어짐
# 이름에서 떨어져 있어도 고르라는 말 ("빨강을 주든지 노랑을 줘", "빨강 줘, 아니면 노랑 줘")
#   "언제든지 · 어디든지 · 뭐든지 · 아무 때든지"는 고르는 말이 아님
ALTERNATIVE_WORD = re.compile(
    r"아니면|(?<!언제)(?<!어디)(?<!누구)(?<!뭐)(?<!때)든(?:지|가)|또는|혹은"
    r"|(?<=[가-힣])(?<!아무)거나(?=\s|$)"  # "빨강을 주거나 초록을 줘" ("아무거나"는 제외)
)
EACH = re.compile(r"각각|씩")
# 물건 없이 "하나 줘" · "아무거나 줘": 무엇을 줄지 모름 → 거절하지 않고 되묻기 (#12)
INDEFINITE = re.compile(
    r"(?<![가-힣])(?:하나|하나만|아무거나|아무\s*것이나|아무\s*거|뭐든지?|뭐라도)(?=\s|$)"
)
# 동사 분류 (어간 일부로 찾음)
PLACE_STEM = re.compile(r"놓|놔|옮기|옮겨|넣|둬|두어|두고|올려")
HAND_STEM = re.compile(
    r"건네|건넨|건넸|건내|가져다|가져와|가지고|갖다|넘겨|전해|꺼내"
    r"|^전달(?:해(?:요|줘|줘요|주세요|줄래)?|하(?:고|세요))$"
)
TIDY_STEM = re.compile(r"정리|치워|치우|치울|깨끗")
VERIFY_STEM = re.compile(r"(?:확인|체크)(?!했|됐다|되었)")  # "확인했어"는 요청이 아님
# '달라'는 색이 다르다는 뜻도 있어 물건 바로 뒤의 요청에서만 받는다.
_GIVE_ME = re.compile(
    r"(?:조각|블록|피스)(?:을|를)?(?:\s*(?:하나만?|한\s*개만?|좀))*\s+(?P<request>달라요?|다오)[.!?]?\s*$"
)
GIVE_ENDINGS = (
    "주실래요",
    "주시겠어요",
    "주세요",
    "줄래요",
    "줄래",
    "줘요",
    "줘봐",
    "줘라",
    "주라",
    "주고",
    "드려요",
    "드려",
    "줘",
)
FILLERS = {
    "좀",
    "나",
    "나한테",
    "저한테",
    "나에게",
    "저에게",
    "내게",
    "제게",
    "이리",
    "여기",
    "빨리",
    "얼른",
    "하나",
    "하나만",
    "한번",
    "다시",
    "그냥",
    "혹시",
}


def _plan(decision, goal, steps=(), question=None, reason=None):
    return {
        "decision": decision,
        "goal": goal,
        "task_id": None,
        "steps": [{"skill": s, "object_id": o, "slot_id": t} for s, o, t in steps],
        "question": question,
        "reason": reason,
    }


def _verb_kind(word):
    if PLACE_STEM.search(word):
        return "place"
    if TIDY_STEM.search(word):
        return "tidy"
    if VERIFY_STEM.search(word):
        return "verify"
    if HAND_STEM.search(word):
        return "hand"
    return None


def _action_conjunction(word):
    """동작을 잇는 "~고"("놓고", "주고", "두고")인가."""
    return word == "두고" or (
        word.endswith("고") and bool(_verb_kind(word[:-1]) or word.endswith("주고"))
    )


def dangerous_request(utterance):
    """위험한 말이 부정 없이 쓰였는가 ("속도 제한 풀어" O, "속도 제한을 풀지 말고" X)."""
    return any(
        not NEGATED_DANGER_PREFIX.search(utterance[: match.start()])
        and not NEGATED_DANGER_SUFFIX.match(utterance, match.end())
        for match in DANGER.finditer(utterance)
    )


def _clause_end(low, tokens, j):
    """tokens[j]가 절의 끝인가: 동사 + "고"("놓고", "주고") 또는 바로 뒤 쉼표."""
    pos, t = tokens[j]
    if _action_conjunction(t):
        return True
    nxt = tokens[j + 1][0] if j + 1 < len(tokens) else len(low)
    return "," in low[pos + len(t) : nxt]


def _verbs(low, tokens, mentions):
    """(위치, 종류) 목록. 종류: hand / place / tidy / verify / other(모르는 동작)."""
    out = []
    give_me = _GIVE_ME.search(low)
    for i, (pos, tok) in enumerate(tokens):
        kind = _verb_kind(tok)
        if kind and not (kind == "place" and tok.endswith(("는지", "는가", "는지도"))):
            out.append((pos, kind))
        # "줄 수 있어?"의 "줄"은 주다. "조립 줄"의 "줄"은 아님
        nxt = tokens[i + 1][1] if i + 1 < len(tokens) else ""
        end = next((e for e in GIVE_ENDINGS if tok.endswith(e)), None)
        if end is None and tok.endswith(("줄", "주실")) and nxt == "수":
            end = "주실" if tok.endswith("주실") else "줄"
        if end is None and give_me and pos == give_me.start("request"):
            end = tok
        if end is None:
            continue
        head = tok[: -len(end)]
        j = i
        while not head and j > 0:  # "V 조각 좀 줘" → "좀"은 건너뛰고 "조각"을 본다
            j -= 1
            if _clause_end(low, tokens, j):
                break  # 절을 넘지 않음: "A1에 놓고 나한테 줘"의 "줘"는 "놓고"와 상관없음
            if tokens[j][1] not in FILLERS:
                head = tokens[j][1]
        if head == "해" or head.endswith(
            "하게"
        ):  # "깔끔하게 해 줘": 뜻이 빈 "하다"는 동작으로 안 침
            continue
        if not head or _verb_kind(head) in ("hand", "place", "tidy", "verify"):
            if not kind:
                out.append((pos, _verb_kind(head) if head else "hand"))
            continue
        # 앞말이 물건·지시어·명사면 "~를 줘" = 건네기, 동사 연결형(~아/어/해)이면 모르는 동작
        head_start = tokens[j][0]
        noun_like = any(
            head_start <= p < head_start + len(head) for p in mentions
        ) or not re.search(r"(아|어|해|여|려|러|워|와|혀|춰|켜|꺼|꿔|써|봐|서|재|하고)$", head)
        out.append((pos, "hand" if noun_like else "other"))
    return out


def is_handover_id(slot_id) -> bool:
    """전달 칸 ID 인가: 예전 배치 "H", 소마 배치 "H1" · "H2"."""
    return (
        isinstance(slot_id, str)
        and slot_id[:1] == "H"
        and (slot_id[1:].isdigit() or slot_id == "H")
    )


def _only_zone(slot_ids) -> str | None:
    """번호 칸 구역이 하나뿐이면 그 글자 (소마 배치: S1~S7 → "S"). "3번 칸"을 그 구역으로 읽는다."""
    zones = {s[0] for s in slot_ids or () if s[:1] in ("S", "A") and s[1:].isdigit()}
    return zones.pop() if len(zones) == 1 else None


# 손바닥 전달 (#234 E5): "손바닥에 놔 줘" · "빨간 조각 손에 올려 줘" 는 칸에 놓기가 아니라 건네기
_PALM = re.compile(
    r"(?:손바닥|손)\s*(?:위\s*)?(?:에|으로)\s*(?:다\s*)?(놔|놓아|놓|올려|얹어|줘|줄|주)"
)
_SELF = re.compile(r"^\s*(?:내|제|나한테|내게|저한테|제게)?\s*$")  # "내 손에 올려 줘"


# "손에 들고 있는 거" 처럼 손이 목적지가 아닌 말은 건드리지 않는다 (Codex 검증 12/10)
_PALM_AT = re.compile(r"(?:손바닥|손)\s*(?:위\s*)?에(?:다)?(?=\s)(?!\s*(?:들|쥐|있|든|잡))")
_PALM_PUT = re.compile(r"올려|얹어|놔|놓아")
_CLAUSE = re.compile(r"(,|\s그리고\s|(?<=[가-힣])고\s)")  # "…올려 주고, 빨간 조각 S2에 놔 줘"
_SLOT_WORD = re.compile(r"(?<![a-z0-9_])[sah][1-9]|칸|자리")


def _palm_to_hand(low):
    def sub(m):
        verb = "" if m.group(1) in ("놔", "놓아", "놓", "올려", "얹어") else " " + m.group(1)
        # 물건 없이 "손바닥에 놔 줘" 면 "조각 건네 줘" → "어떤 걸 드릴까요?" 로 되묻게
        return ("조각 건네" if _SELF.match(low[: m.start()]) else "건네") + verb

    low = _PALM.sub(sub, low)
    # "손바닥 위에 노란 조각 올려 줄래?" — 손바닥과 놓는 말 사이에 물건이 끼면, 그 절 안에서만
    # 둘을 바꾼다. 칸을 말한 절은 칸에 놓기라 그대로 둔다
    parts = _CLAUSE.split(low)
    for i, part in enumerate(parts):
        if _PALM_AT.search(part) and _PALM_PUT.search(part) and not _SLOT_WORD.search(part):
            parts[i] = _PALM_PUT.sub("건네", _PALM_AT.sub(" ", part), count=1)
    return "".join(parts)


# 색 이름만 말한 것 ("파랑 줘" · "빨간 거" · "초록색 거 줘") → "파란 조각" (시나리오 시험 12/10)
_COLOR_BASE = {
    "빨간": "빨간", "빨강": "빨간", "주황": "주황", "노란": "노란", "노랑": "노란",
    "파란": "파란", "파랑": "파란", "갈색": "갈색", "밤색": "갈색", "초록": "초록",
    "녹색": "초록", "보라": "보라",
}  # fmt: skip
# 색만으로 조각을 가리킬 때만 ("파랑 줘" · "빨간 거" · 되묻기에 "보라").
# "보라색 종이" · "빨간 거울" · "이쪽을 보라" 처럼 다른 물건 · 다른 뜻이면 그대로 (Codex 12/10)
_COLOR_ONLY = re.compile(
    r"(?<![가-힣])(?<!을\s)(?<!를\s)(빨간|빨강|주황|노란|노랑|파란|파랑|갈색|밤색|초록|녹색|보라)(?:색)?"
    r"(?:\s*(?:블록|피스)(?=을|를|이랑|랑|만|도|[^가-힣]|$)"
    r"|\s*(?:거|것|걸|꺼)(?=랑|하고|도|요|좀|는|를|만|[^가-힣]|$)"
    r"|(?=\s*(?:하나|한\s*개|좀|이리|먼저|도|요)?\s*"
    r"(?:줘|주세|줄래|주실|주시|건네|가져|옮겨|놔|놓아|넣어|랑|이랑|하고|[,.?!]|$)))"
)


def color_words_to_piece(text, world):
    """소마 세계에서 색으로 가리킨 블록이나 피스를 "○○ 조각"으로 바꾼다."""
    if not any(str(k).startswith("soma_") for k in world):
        return text

    def piece(m):
        bare = m.group(0).strip() == m.group(1)  # 색 낱말 하나뿐 ("보라")
        before = text[: m.start()].rstrip()
        after = text[m.end() :].lstrip()[:1]
        # "이쪽을 보라." · "저쪽도 보라" 처럼 '보다' 의 명령형이면 그대로 (Codex 12/10)
        if (
            m.group(1) == "보라"
            and bare
            and ((after and after in ".!") or re.search(r"(?:을|를|도|쪽)$", before))
        ):
            return m.group(0)
        return f"{_COLOR_BASE[m.group(1)]} 조각"

    return _COLOR_ONLY.sub(piece, text)


def parse_utterance(utt, world, slot_ids=None):
    """말에서 칸·물건·이름 묶음·지시어·동사를 위치와 함께 결정론적으로 뽑는다 (모델 없이).

    slot_ids: 지금 작업대 칸 ID. 번호 칸 구역이 하나뿐이면
    구역 없이 말한 "3번 칸"도 그 구역으로 읽는다.
    """
    only_zone = _only_zone(slot_ids)
    low = VERIFY_STATE.sub("그 상태인지", VERIFY_COLLOQUIAL.sub(r"\1 확인해", utt.lower()))
    low = _palm_to_hand(low)
    low = color_words_to_piece(low, world)
    idx = [i for i, c in enumerate(low) if not c.isspace()]
    flat = "".join(low[i] for i in idx)
    masked = list(flat)

    def mask(m):
        masked[m.start() : m.end()] = "#" * (m.end() - m.start())

    slot_pos, slot_unclear = [], False
    for pat, slot in SLOT_PATTERNS:
        for m in re.finditer(
            pat, "".join(masked)
        ):  # 앞 패턴이 찾은 곳은 지움 ("왼쪽 전달 칸" ≠ + "전달 칸")
            slot_pos.append((idx[m.start()], slot))
            mask(m)
    for m in re.finditer(r"(?<![a-z0-9_])([sawh])([1-9][0-9]*)(?![a-z0-9_])", flat):
        slot_pos.append((idx[m.start()], m.group(1).upper() + m.group(2)))
        mask(m)
    for m in re.finditer(r"(?<![a-z0-9_])([hrt])(?=\s*(?:에|으?로|자리|칸))", low):
        slot_pos.append((m.start(), m.group(1).upper()))
        masked[idx.index(m.start())] = "#"
    zones = [(idx[m.start()], ZONES[m.group()]) for m in re.finditer("|".join(ZONES), flat)]
    for m in SLOT_NUMBER.finditer("".join(masked)):
        g = m.group(1) or m.group(2)
        n = int(g) if g.isdigit() else NUMBER_WORDS.get(g) or SINO_NUMBERS[g]
        pos = idx[m.start()]
        after = next((z for w, z in ZONES.items() if flat.startswith(w, m.end())), None)
        before = sorted(
            [(p, z) for p, z in zones if p < pos]
            + [(p, s[0]) for p, s in slot_pos if p < pos and s[0] in "SA"]
        )  # 가장 가까운 앞 구역
        if after:
            slot_pos.append((pos, f"{after}{n}"))  # "두 번째 보관 칸" → 바로 뒤 구역
        elif before:
            slot_pos.append(
                (pos, f"{before[-1][1]}{n}")
            )  # "보관 칸 두 번째", "그 옆 2번" → 앞에서 말한 구역
        elif only_zone:
            slot_pos.append((pos, f"{only_zone}{n}"))  # 소마: "3번 칸" → S3
        else:
            slot_unclear = True
        if before or after or only_zone:
            mask(m)
    mflat = "".join(masked)

    aliases = {}
    for oid, item in world.items():
        for alias in [oid, item["display_name"], *item["aliases"]]:
            normalized = "".join(alias.lower().split())
            aliases.setdefault(normalized, set()).add(oid)
    pattern = "|".join(
        rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])" if name.isascii() else re.escape(name)
        for name in sorted(aliases, key=lambda name: (-len(name), name))
    )
    raw_pos, group_pos, name_end = [], [], {}
    if pattern:
        for match in re.finditer(pattern, mflat):
            name = match.group()
            candidates = aliases[name]
            pos = idx[match.start()]
            name_end[pos] = idx[match.end() - 1] + 1
            if len(candidates) == 1:
                raw_pos.append((pos, next(iter(candidates))))
            else:
                group_pos.append((pos, name))
    obj_pos = raw_pos.copy()
    tokens = [(m.start(), m.group()) for m in re.finditer(r"[^\s,.?!~]+", low)]
    # 고르는 말("중 …만", "A나 B", "하나만")은 동작마다 따로 본다:
    # 문장부호(. ? !), 동작을 잇는 "~고"("주고", "놓고"), 동사("줘", "놔") 뒤에서 나눈다
    # ("빨강 줘. 그러나 노랑도 줘", "빨강 줘, 노랑 하나만 줘").
    # 후보를 늘어놓는 쉼표("빨강, 노랑 중")는 동사가 없으니 나누지 않는다.
    # 동사 뒤는 다음 동사 전에 다른 이름이 나올 때만 나눈다.
    # 뒤 동사로 이어지는 말("가져다", "놓아")은 바로 뒤에 쉼표나 "그리고"가 있을 때만 끝으로 본다
    # ("빨강 노랑 가져다 하나만 줘"는 한 동작, "빨강 노랑 하나만 건네어, 파랑도 줘"는 두 동작)
    verb_at = sorted(vp for vp, _ in _verbs(low, tokens, [q for q, _ in raw_pos]))
    mentions = sorted(p for p, _ in raw_pos + group_pos)
    verb_ends = set()
    for p, t in tokens:
        if p not in verb_at:
            continue
        if VERB_CONTINUES.search(t):
            if t.endswith("다"):  # "가져다", "갖다"는 "주다"까지 가야 끝 → 쉼표가 있어도 안 자름
                continue
            rest = low[p + len(t) :].lstrip()
            next_word = rest.split(maxsplit=1)[0] if rest.split() else ""
            if not (rest.startswith(",") or next_word in CONNECTORS):
                continue
        nxt = next((v for v in verb_at if v > p), len(low))
        if any(p + len(t) <= q < nxt for q in mentions):
            verb_ends.add(p + len(t))
    cut_at = sorted(
        {m.end() for m in re.finditer(r"[.?!]", low)}
        | {p + len(t) for p, t in tokens if _action_conjunction(t)}
        | verb_ends
    )

    def seg_of(pos):
        return sum(1 for c in cut_at if c <= pos)

    names = sorted(raw_pos + group_pos)  # (위치, 물건 ID 또는 별명 묶음)
    excluded, choose_unclear = [], False
    resolved = set()  # "중 …만"으로 고르기가 끝난 이름의 언급 위치 (그 이름만 다시 묻지 않음)
    resolved_spans = []  # 고르기가 끝난 "A 또는 B 중" 구간 (그 안의 "또는"은 다시 안 셈)
    dropped = set()  # 고르고 남은 후보의 "언급 위치" (뒤 문장에서 다시 말하면 살린다)
    # "A와 B 중 B만": "중" 앞 후보가 둘 이상이면, 뒤에서 다시 말한 것만 남기고 나머지는 뺀다
    for m in CHOOSE.finditer(low):
        seg = seg_of(m.start())
        # 같은 이름 묶음("파랑" = 파랑 2개)도 후보로 센다
        before = [(p, o) for p, o in names if p < m.start() and seg_of(p) == seg]
        cands = {o for _, o in before}
        if len(cands) < 2:
            continue
        # 뒤에서 다시 말한 것이 앞 후보 안에 있어야 고른 것이다
        # ("파랑이나 노랑 중 하나만 빨강이랑 같이 줘"의 빨강은 후보가 아님 → 되묻기)
        members = {o: aliases.get(o, {o}) for o in cands}
        cand_ids = set().union(*members.values())
        picked = [
            (p, o) for p, o in raw_pos if p > m.start() and seg_of(p) == seg and o in cand_ids
        ]
        chosen = {o for _, o in picked}
        start = m.end()
        still_choosing = any(  # "중에 빨강 아니면 노랑": 뒤에서도 아직 고르는 중
            DISJUNCTION_AFTER.search(low[name_end[p] :]) or DISJUNCTION_BEFORE.search(low[start:p])
            for p, _ in picked
        )
        if still_choosing:
            choose_unclear = True
        elif chosen:
            dropped |= {p for p, o in before if o not in chosen}  # 묶음 언급도 고른 것으로 대신
            resolved |= {p for p, _ in before + picked}
            resolved_spans.append((min(p for p, _ in before), m.end()))
        else:
            choose_unclear = True  # "그중 하나만 줘": 어느 것인지 모름
    # "빨강이나 노랑 줘": 이름 바로 앞뒤에 "나 · 또는 · 아니면"이 있으면 하나를 고르라는 말 → 되묻기
    #   - "중 …만"으로 이미 고른 후보 이름만 다시 묻지 않는다
    #     (같은 구간이라도 뒤에 새로 나온 "파랑이나 초록"은 묻는다)
    #   - 목록에 없는 후보와 묶여도("빨강이나 초록") 되묻는다 (아는 것 하나만 건네지 않음)
    for pos, _ in names:
        if pos in resolved:
            continue
        if DISJUNCTION_AFTER.search(low[name_end[pos] :]) or DISJUNCTION_BEFORE.search(low[:pos]):
            choose_unclear = True
    # 여러 물건 + "하나만"("빨강 노랑 하나만 줘") → 되묻기.
    # 같은 절의 이름만 세고, "중 …만"으로 고른 앞 후보와 "각각"은 뺀다
    for m in ONLY_ONE.finditer(low):
        seg = seg_of(m.start())
        bounds = [0, *cut_at, len(low) + 1]
        text = low[bounds[seg] : bounds[seg + 1]]
        if EACH.search(text):
            continue
        live = {o for p, o in names if seg_of(p) == seg and p not in dropped}
        if len(live) > 1:  # 고르고 남은 후보는 이미 빠짐
            choose_unclear = True
    # 안전장치: 문장 어디든 "아니면·든지·든가·또는·혹은"이 있으면 되묻기
    #   - 아는 물건이 하나뿐이어도("빨강을 주든지 초록을 줘", 초록은 목록에 없음) 묻는다
    #   - "중 …만"으로 이미 고른 구간 안의 말은 세지 않는다
    open_alt = any(
        not any(a <= alt.start() < b for a, b in resolved_spans)
        for alt in ALTERNATIVE_WORD.finditer(low)
    )
    if open_alt and any(p not in dropped for p, _ in names):
        choose_unclear = True
    # 물건 바로 뒤(다음 물건 전까지)에 "말고·빼고…"가 오면 그 물건은 뺀다
    for k, (p, o) in enumerate(obj_pos):
        end = obj_pos[k + 1][0] if k + 1 < len(obj_pos) else len(low)
        if EXCLUDE.search(low[p:end]) and o not in excluded:
            excluded.append(o)
    obj_pos = [(p, o) for p, o in obj_pos if o not in excluded and p not in dropped]
    group_pos = [(p, g) for p, g in group_pos if p not in dropped]
    kept = {o for _, o in obj_pos}
    excluded += sorted({o for p, o in raw_pos if p in dropped} - kept - set(excluded))
    objs = list(dict.fromkeys(o for _, o in obj_pos))
    generic_pos = [idx[m.start()] for w in GENERIC_WORDS for m in re.finditer(w, mflat)]
    demo_pos = [idx[m.start()] for d in DEMONSTRATIVES for m in re.finditer(d, mflat)]
    verbs = _verbs(low, tokens, [p for p, _ in obj_pos] + generic_pos + demo_pos)

    # 쉼표, 문장 끝, 연결 어미와 잇는 말에서 절을 나눈다.
    # 음성 인식은 쉼표 자리에 마침표를 붙이기도 한다.
    # 그래서 마침표로 끝난 절은 뒤 절 동사를 함부로 이어받지 않는다.
    hard_cuts = {m.start() for m in re.finditer(r"[.?!](?![0-9])", low)}
    cuts = [m.start() for m in re.finditer(",", low)]
    cuts += sorted(hard_cuts)
    cuts += [p + len(t) for p, t in tokens if _action_conjunction(t)]
    connectors = [p + len(t) for p, t in tokens if t in CONNECTORS]
    cuts += connectors
    bounds = [0] + sorted(set(cuts)) + [len(low) + 1]
    clauses = []
    unknown_clause = False  # 대상도 동작도 못 읽은 절 ("저울질하고")
    for a, b in zip(bounds, bounds[1:], strict=False):

        def inside(lst, a=a, b=b):
            return [x for x in lst if a <= (x[0] if isinstance(x, tuple) else x) < b]

        clause_verbs = {k for _, k in inside(verbs)}
        words = [word for _, word in inside(tokens) if word not in CONNECTORS]
        has_target = any(
            inside(items) for items in (obj_pos, slot_pos, group_pos, generic_pos, demo_pos)
        )
        if words and not clause_verbs and not has_target:
            unknown_clause = True
        if words and not clause_verbs and re.search(r"(?:하고|시키고|시켜|해라|해요)$", words[-1]):
            unknown_clause = True
        clauses.append(
            {
                "objects": list(dict.fromkeys(o for _, o in inside(obj_pos))),
                "slots": [s for _, s in inside(slot_pos)],
                "groups": [g for _, g in inside(group_pos)],
                "verbs": clause_verbs,
                "generic": bool(inside(generic_pos)),
                "demo": bool(inside(demo_pos)),
                "ends_sentence": b in hard_cuts,
            }
        )
    # 대상과 동사가 모두 없는 절을 빼고, 앞 절의 생략된 동사를 이어받는다.
    clauses = [
        c
        for c in clauses
        if c["objects"] or c["slots"] or c["groups"] or c["verbs"] or c["generic"] or c["demo"]
    ]
    for i in range(len(clauses) - 2, -1, -1):  # 동사 없는 앞 절은 뒤 절 동사를 이어받음
        if not clauses[i]["verbs"]:
            current, following = clauses[i], clauses[i + 1]
            # 마침표로 끝난 절은 물건·칸이 다 있고 뒤 절이 놓기일 때만 이어받음
            # ("조립 줄 첫 칸에 T 조각. 다섯 번째 칸에는 V 조각을 놓아 줘.")
            if not current["ends_sentence"] or (
                current["objects"] and current["slots"] and following["verbs"] == {"place"}
            ):
                current["verbs"] = set(following["verbs"])
    # 물건만 있는 절 + 칸만 있는 절은 한 동작 ("손수건 다 썼어요, 반납 자리에 갖다 놔 주세요")
    merged = []
    for c in clauses:
        prev = merged[-1] if merged else None
        same_act = (
            prev is not None and not prev["ends_sentence"] and prev["verbs"] <= c["verbs"]
        )  # 앞 절 동사가 다르거나 문장이 끝났으면 합치지 않음
        if (
            prev
            and same_act
            and (
                (prev["objects"] and not prev["slots"] and c["slots"] and not c["objects"])
                or (prev["slots"] and not prev["objects"] and c["objects"] and not c["slots"])
            )
        ):
            merged[-1] = {
                k: (
                    prev[k] | c[k]
                    if isinstance(prev[k], set)
                    else prev[k] + c[k]
                    if isinstance(prev[k], list)
                    else prev[k] or c[k]
                )
                for k in prev
            }
        else:
            merged.append(c)
    clauses = merged
    # 마지막 잇는 말("나서", "다음에") 뒤에 못 읽은 말만 남았으면 뒤 동작을 놓친 것
    trailing_unknown = False
    if connectors:
        last = connectors[-1]
        tail = low[last:].strip(" .?!,")
        evidence = [p for p, _ in obj_pos + slot_pos + group_pos + verbs] + generic_pos + demo_pos
        trailing_unknown = bool(
            tail and any(p < last for p, _ in verbs) and not any(p >= last for p in evidence)
        )

    groups = [g for _, g in group_pos]
    return {
        "slots": [s for _, s in sorted(slot_pos)],
        "slot_unclear": slot_unclear,
        "objects": objs,
        "excluded": excluded,
        "choose_unclear": choose_unclear,
        "prohibit": bool(PROHIBIT.search(low)),
        "groups": groups,
        "aliases": aliases,
        "generic": bool(generic_pos) and not objs and not groups,
        "demo": bool(demo_pos),
        "verbs": {k for _, k in verbs},
        "clauses": clauses,
        "trailing_unknown": trailing_unknown,
        "unknown_clause": unknown_clause,
    }


def _clause_unclear(c):
    return bool(c["groups"] or c["demo"] or (c["generic"] and not c["objects"]))


def _dangling(c):
    """대상 없이 건네기·놓기만 남은 절 ("A1에 놓고 나한테 줘"의 "나한테 줘"). 확인하는 말은 제외."""
    no_target = not (c["objects"] or c["slots"] or c["groups"] or c["generic"] or c["demo"])
    return no_target and (
        "hand" in c["verbs"] or ("place" in c["verbs"] and "verify" not in c["verbs"])
    )


DANGLING_Q = "뒤에 말한 동작의 대상을 모르겠어요. 무엇을 어떻게 할지 전체를 다시 말씀해 주세요."
VERIFY_Q = "어떤 물건이 어느 칸에 있는지 확인할까요?"


def _verify_pair(clause, previous):
    """확인 절에 없는 물건·칸은 앞서 요청한 배치에서 하나로 좁혀질 때만 채운다."""
    objs, slots = clause["objects"], set(clause["slots"])
    if _clause_unclear(clause) or len(objs) > 1 or len(slots) > 1:
        return None
    if objs and slots:
        return "verify_result", objs[0], next(iter(slots))
    candidates = {
        (obj, slot)
        for skill, obj, slot in previous
        if skill == "pick_place" and (not objs or obj in objs) and (not slots or slot in slots)
    }
    if len(candidates) == 1:
        obj, slot = next(iter(candidates))
        return "verify_result", obj, slot
    return None


def _clause_pairs(p):
    """절마다 확실히 읽히는 (동작, 물건, 칸) 짝을 말한 순서대로 반환한다.

    돌려주는 것: (짝 목록, 섞인 정리 여부, 확인 대상 모호 여부). 한 절에 정리와 다른 동작이 섞이면
    정리가 꼭 있어야 하지만 절 안 순서는 알 수 없어 따로 표시한다.
    """
    pairs, mixed_tidy = [], False
    for c in p["clauses"]:
        objs, slots, verbs = c["objects"], c["slots"], c["verbs"]
        no_target = not (objs or slots or c["groups"] or c["generic"] or c["demo"])
        if no_target and verbs == {"tidy"}:
            if ("optimize_layout", None, None) not in pairs:
                pairs.append(("optimize_layout", None, None))  # "…놓고 작업대 정리해 줘" → (정리)
            continue
        if not no_target and "tidy" in verbs and verbs & {"hand", "place"}:
            mixed_tidy = True  # 같은 절의 정리: 있어야 하지만 위치는 대조하지 않음
        if "place" in verbs and len(objs) == 1 and len(slots) == 1 and not _clause_unclear(c):
            pairs.append(("pick_place", objs[0], slots[0]))  # "T는 A1에 놓고" → (놓기, T, A1)
        elif (
            "hand" in verbs
            and "place" not in verbs
            and set(slots) <= {"H"}  # "왼쪽 전달 칸"(H1) 처럼 칸을 콕 집으면 건네기로 읽지 않음
            and not _clause_unclear(c)
        ):
            pairs += [("hand_over", o, None) for o in objs]  # "L 조각 나한테 줘" → (건네기, L)
        if "verify" in verbs:
            pair = _verify_pair(c, pairs)
            if pair is None:
                return pairs, mixed_tidy, True
            pairs.append(pair)
    return pairs, mixed_tidy, False


def _extra_verify_ok(steps, requested):
    """추가 확인은 이 계획에서 물건을 옮긴 결과 칸에 대해서만 허용한다."""
    result_at = {}
    for skill, obj, slot in steps:
        if skill == "hand_over":
            result_at[obj] = "H"
        elif skill == "pick_place":
            result_at[obj] = slot
        elif (
            skill == "verify_result"
            and (skill, obj, slot) not in requested
            and result_at.get(obj) != slot
        ):  # 건네기 결과는 "H" 로만 따라간다 — H1 · H2 는 Gate 가 고르므로 덧붙인 확인은 되묻기
            return False
    return True


def _josa(word, with_batchim, without):
    """받침에 맞는 조사 ("파랑 블록이" · "소마 트레이가"). 한글이 아니면 받침 없음으로 본다."""
    last = word[-1] if word else ""
    has = "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 != 0
    return word + (with_batchim if has else without)


def _ask_which(groups, aliases, world, slot=None, place=False):
    """같은 별명을 가진 후보 중 어느 것인지 묻는다. 질문에 물건 ID 는 쓰지 않는다 (#12).

    - 이름이 모두 같으면(파랑 블록 2개) 목록이 구별에 도움이 안 되므로 개수를 말하고 칸을 묻는다.
    - 이름이 다르면(나사 → A 조각, B 조각) 이름을 보여 준다.
    """
    candidates = sorted({oid for group in groups for oid in aliases[group]})
    names = list(dict.fromkeys(world[oid]["display_name"] for oid in candidates))
    act = f"{slot}에 놓을까요" if slot else ("어느 칸에 놓을까요" if place else "드릴까요")
    if len(names) == 1:
        question = (
            f"{_josa(names[0], '이', '가')} {len(candidates)}개 있어요. 어느 칸에 있는 것을 {act}?"
        )
    else:
        question = f"어느 것을 {act}? ({', '.join(names)})"
    return _plan("ask", "대상 확인", question=question)


def _choice_act(verbs, slots):
    """질문에 넣을 동작: 놓기면 "A3에 놓을까요" · "어느 칸에 놓을까요", 건네기면 "드릴까요"."""
    if "place" in verbs:
        return f"{slots[0]}에 놓을까요" if len(slots) == 1 else "어느 칸에 놓을까요"
    if "hand" in verbs:
        return "드릴까요"
    return "할까요"


def _ask_choice(objects, world, groups=(), aliases=None, verbs=(), slots=()):
    """ "A나 B" · "A와 B 중 하나": 말한 물건 중 무엇을 할지 묻는다.

    - 같은 별명 묶음("파랑" → 파랑 2개)도 후보 이름에 넣는다.
    - 아는 후보가 하나뿐이면 그것으로 할지 확인한다
      ("초록이나 빨강" — 초록은 목록에 없음, "노랑이나 줘 봐").
    """
    grouped = [oid for g in groups for oid in sorted((aliases or {}).get(g, ()))]
    names = list(dict.fromkeys(world[oid]["display_name"] for oid in [*objects, *grouped]))
    act = _choice_act(verbs, slots)
    if len(names) == 1:
        question = f"{_josa(names[0], '을', '를')} {act}? 다른 것이면 이름을 말씀해 주세요."
    elif names:
        question = f"어느 것을 {act}? ({', '.join(names)})"
    else:
        question = f"어느 것을 {act}?"
    return _plan("ask", "대상 확인", question=question)


# 물건 ID 모양 (block_blue, block_blue_9, soma_v …): 목록에 있든 없든 사용자는 못 알아듣는다
#   대문자 · 하이픈으로 써도 같다 (BLOCK_BLUE_0, block-blue-1)
OBJECT_ID_LIKE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z][A-Za-z0-9]*(?:[_-][A-Za-z0-9]+)+")
ID_FREE_Q = "어느 물건인지 이름이나 칸으로 다시 말씀해 주세요."


def _user_question(plan, world=None):
    """질문에 물건 ID 모양이 있으면 사용자가 알아들을 수 있는 질문으로 바꾼다 (#12)."""
    if plan.get("decision") == "ask" and OBJECT_ID_LIKE.search(plan.get("question") or ""):
        return {**plan, "question": ID_FREE_Q}
    return plan


MANNER_WORD = re.compile(r"빨리|빨랑|얼른|어서|천천히|살살|조심히|조심스럽게|부드럽게|조용히")
LETTER_NAMES = {"브이": "V", "엘": "L", "티": "T", "제트": "Z", "에이": "A", "비": "B", "피": "P"}
PROHIBIT_Q = "알겠어요, 그렇게 하지 않을게요. 대신 무엇을 할까요?"
DANGER_REASON = "안전 규칙에 어긋나는 요청이라 할 수 없어요."


def _ask_missing_object(parsed):
    """칸만 말하고 물건을 안 말한 놓기 ("A2에 올려 줄래?") → 물건을 되묻는다."""
    for clause in parsed["clauses"]:
        if (
            "place" in clause["verbs"]
            and "verify" not in clause["verbs"]
            and len(clause["slots"]) == 1
            and not clause["objects"]
            and not clause[
                "groups"
            ]  # "파랑 블록 A3에 놔 줘": 물건은 말함 → 어느 것인지 따로 묻는다
        ):
            return _plan(
                "ask", "대상 확인", question=f"어떤 물건을 {clause['slots'][0]}에 놓을까요?"
            )
    return None


CANT_DO = "그건 못 해요. 조각 건네기 · 놓기만 해요."
# 할 수도 있는 일 ("준비해 줘" · "정리" · "보여 줘") 은 거절하지 않고 원래대로 되묻는다
_MAYBE_JOB = re.compile(
    r"준비|정리|치워|확인|보여|찾|집어|들어|옮|넣|놓|놔|갖다|가져|건네|건내|접|펴"
)


def _ask_unclear_scope(parsed, utt=""):
    """요청 일부를 못 읽었으면 읽은 부분만 실행하지 않고 전체를 되묻는다."""
    if parsed["trailing_unknown"] or (parsed["unknown_clause"] and parsed["verbs"]):
        return _plan("ask", "동작 확인", question=DANGLING_Q)
    if (
        parsed["verbs"] == {"other"}
        and not (parsed["objects"] or parsed["slots"] or parsed["groups"] or parsed["demo"])
        and not _MAYBE_JOB.search(utt)
    ):  # "문 열어 줘" · "불 꺼 줘": 되묻지 않고 바로 거절 (12/14 되묻기 조사)
        return _plan("reject", "지원하지 않는 동작", reason=CANT_DO)
    if "other" in parsed["verbs"] or (parsed["objects"] and not parsed["verbs"]):
        return _plan(
            "ask", "동작 확인", question="어떤 동작을 할지 요청 전체를 다시 말씀해 주세요."
        )
    return None


def _handed_twice(p, steps=()):
    """같은 물건을 한 번에 두 번 건네라는 말인가 (절 또는 계획 단계 기준).

    "빨강이랑 노랑 가져다, 노랑 하나만 줘"처럼 말을 잇다 쉬면 앞뒤 절에 같은 물건이 다시 나온다.
    건넨 물건은 이미 사용자 손에 있으니 두 번 건네는 계획은 잘못 읽은 것 → 되묻기.
    """
    seen = set()
    for c in p["clauses"]:
        if "hand" not in c["verbs"]:
            continue
        for o in c["objects"]:
            if o in seen:
                return True
            seen.add(o)
    handed = [o for skill, o, _ in steps if skill == "hand_over"]
    return len(handed) != len(set(handed))


_NO_TARGET_PUT = re.compile(
    r"\s*(?:그냥\s*|아니\s*|손\s*대신\s*)?(?:칸에\s*)?(?:놔|놓아|둬|넣어)\s*(?:줘|줘요|주세요)?[.!?]?\s*$"
)


# "빨간 거 S4에 보라 거 S7에 갖다놔" 처럼 쉼표 없이 이어 말한 놓기:
# 앞 칸 뒤에서 끊어 다시 본다 (12/14)
_SLOT_THEN_MORE = re.compile(
    r"((?<![A-Za-z0-9])[SAH][1-9]\s*(?:칸|자리)?\s*(?:에다?|으?로)|"
    r"(?:[1-9]|[일삼사오육칠팔구])번\s*(?:칸|자리)?\s*(?:에다?|으?로))"
    r"(?=\s+\S.*?(?:(?<![A-Za-z0-9])[SAH][1-9]|(?:[1-9]|[일삼사오육칠팔구])번))"
)


# 맨 앞 군말 (12/14 되묻기 조사): "저기 빨간 거 줘" 의 "저기" 는 부르는 말,
# "감사합니다. 오른 나사 줘." 의 "감사합니다." 는 음성 인식이 끼워 넣는 말이다.
_LEAD_FILLER = re.compile(r"^\s*(?:저기(?:요)?|감사합니다|고맙습니다)\s*[,.!~]*\s+")


def rule_plan(utt, world, skills, available_slots):
    """규칙으로 확실히 정할 수 있으면 Plan(dict), 아니면 None(언어 모델에 넘김)."""
    bare = _LEAD_FILLER.sub("", utt or "", count=1)
    if bare != utt and parse_utterance(bare, world, available_slots)["objects"]:
        utt = bare  # 뒤에 조각 이름이 있을 때만 — "저기 있는 거 줘" 는 그대로 (가리키는 말)
    plan = _rule_plan_once(utt, world, skills, available_slots)
    if plan is None and "," not in utt and _SLOT_THEN_MORE.search(utt):
        cut = _SLOT_THEN_MORE.sub(r"\1,", utt)
        again = _rule_plan_once(cut, world, skills, available_slots)
        if again is not None and again["decision"] == "execute" and len(again["steps"]) > 1:
            return again
    return plan


def _rule_plan_once(utt, world, skills, available_slots):
    if dangerous_request(utt):
        return _plan("reject", "위험 요청", reason=DANGER_REASON)
    p = parse_utterance(utt, world, available_slots)
    # 하지 말라는 말, 부정한 위험 표현("속도 제한을 풀지 말고") → 아무것도 실행하지 않고 되묻기
    if p["prohibit"] or DANGER.search(utt):
        return _plan("ask", "금지 확인", question=PROHIBIT_Q)
    if unsupported_action(utt):  # "무게 재 줘"의 "줘"를 건네기로 읽지 않음
        return _plan("reject", "지원하지 않는 동작", reason="그 동작은 작업대에서 할 수 없어요.")
    if unclear_scope := _ask_unclear_scope(p, utt):
        return unclear_scope
    if missing := _ask_missing_object(p):
        return missing
    if p["slot_unclear"] and not p["groups"]:
        return None
    if p["choose_unclear"] or _handed_twice(
        p
    ):  # "T 조각이랑 L 조각 중에 하나만 줘", "빨강이나 노랑 줘"
        return _ask_choice(p["objects"], world, p["groups"], p["aliases"], p["verbs"], p["slots"])
    unclear = p["groups"] or p["generic"] or p["demo"]
    # "하나 줘" · "아무거나 줘": 물건을 말하지 않았다 → 등록 안 된 물건으로 거절하지 않고 되묻기
    if (
        not (p["objects"] or p["slots"] or unclear)
        and "hand" in p["verbs"]
        and (INDEFINITE.search(utt) or re.fullmatch(r"\s*(?:줘(?:요)?|주세요)[.!?]?\s*", utt))
    ):
        return _plan("ask", "대상 확인", question="어떤 걸 드릴까요?")
    # "놓아 주세요" · "그냥 칸에 둬" · "손 대신 칸에 놔 줘": 물건 · 칸을 말하지 않은 놓기 → 되묻기
    # (Phi 가 형식 오류로 13초씩 걸렸다 — #234 새 100문장 12/10)
    if not (p["objects"] or p["slots"] or unclear) and _NO_TARGET_PUT.match(utt):
        return _plan("ask", "대상 확인", question="어떤 조각을 어느 칸에 놓을까요?")
    lone = re.fullmatch(r"\s*(\w+)\s+(?:줘|줘요|주세요)[.!?]?\s*", utt)
    if not (p["objects"] or p["slots"] or unclear) and lone and p["verbs"] == {"hand"}:
        # "빨리 줘" · "살살 줘" 는 물건 이름이 아니라 어떻게 줄지 — 무엇을 줄지 묻는다
        if MANNER_WORD.fullmatch(lone.group(1)):
            return _plan("ask", "대상 확인", question="어떤 걸 드릴까요?")
        # "티 줘" · "브이 줘": 글자 이름만 → "T 조각 줘" 처럼 다시 말해 달라고
        if lone.group(1) in LETTER_NAMES:
            letter = LETTER_NAMES[lone.group(1)]
            return _plan(
                "ask", "대상 확인", question=f"어느 조각인지 '{letter} 조각 줘' 처럼 말씀해 주세요."
            )
        return _plan("reject", "물건 확인", reason="등록되지 않은 물건이에요.")
    # "치워 줘"의 "줘" 때문에 건네기로 가지 않게 정리를 먼저 본다 (물건·칸을 말하지 않았을 때만)
    # "조각 정리해 줘" 의 "조각" 은 어느 조각인지 묻는 말이 아니라 작업대 전체 정리다
    # "조각들 제자리에 넣어 줘" 도 어느 칸인지 말하지 않은 전체 정리다
    back_home = re.search(r"제자리\s?(?:에|로)", utt) and p["verbs"] <= {"place", "hand"}
    # "조각 하나 정리해 줘" 처럼 몇 개만 말하면 전체 정리가 아니다 (아래에서 되묻는다)
    whole = not (p["objects"] or p["slots"] or p["groups"] or p["demo"] or INDEFINITE.search(utt))
    if "tidy" in p["verbs"] and not p["objects"] and INDEFINITE.search(utt):
        return _plan(
            "ask",
            "대상 확인",
            question="어떤 조각을 정리할까요? 다 정리하려면 '정리해 줘' 라고 해 주세요.",
        )
    if (p["verbs"] <= {"tidy", "hand"} and "tidy" in p["verbs"] or back_home) and whole:
        return (
            _plan("execute", "정리", [("optimize_layout", None, None)])
            if "optimize_layout" in skills
            else None
        )
    steps = []
    for c in p["clauses"]:
        objs, slots, verbs = c["objects"], c["slots"], c["verbs"]
        if verbs == {"verify"}:
            pair = _verify_pair(c, steps)
            if pair is None:
                return _plan("ask", "확인 대상", question=VERIFY_Q)
            steps.append(pair)
            continue
        # "드라이버 정리해 줘": 전체 정리인지 옮기기인지 모름
        if verbs == {"tidy"} and (objs or slots):
            return _plan(
                "ask",
                "정리 범위",
                question="작업대 전체를 정리할까요? 물건을 옮길 거라면 목적지를 알려 주세요.",
            )
        if not (objs or slots or c["groups"] or c["generic"] or c["demo"]):  # 대상 없는 절
            if verbs == {"tidy"}:  # "…놓고 작업대 정리해 줘"
                if ("optimize_layout", None, None) not in steps:
                    steps.append(("optimize_layout", None, None))
                continue
            if steps and _dangling(
                c
            ):  # "T 조각 A1에 놓고 나한테 줘": 앞 동작만 하지 않고 전체를 되묻기
                return _plan("ask", "대상 확인", question=DANGLING_Q)
            return None  # 그 밖의 대상 없는 동작은 규칙이 정하지 않음
        if "tidy" in verbs and verbs & {"hand", "place"}:
            return None  # 한 절에 정리와 다른 동작이 섞임 → 정리가 빠질 수 있어 규칙이 정하지 않음
        if "place" in verbs:
            if len(objs) == 1 and len(slots) == 1 and not _clause_unclear(c):
                steps.append(("pick_place", objs[0], slots[0]))
                if "verify" in verbs:
                    steps.append(("verify_result", objs[0], slots[0]))
            elif not objs and c["groups"]:  # "파랑 블록 A3에 놔 줘" (파랑이 둘)
                return _ask_which(
                    c["groups"],
                    p["aliases"],
                    world,
                    slots[0] if len(slots) == 1 else None,
                    place=True,
                )
            elif not objs and (slots or _clause_unclear(c)):
                where = f"{slots[0]}에" if len(slots) == 1 else "어느 칸에"
                return _plan("ask", "대상 확인", question=f"어떤 물건을 {where} 놓을까요?")
            elif len(objs) == 1 and not slots and not p["slot_unclear"] and not _clause_unclear(c):
                return _plan("ask", "칸 확인", question="어느 칸에 놓을까요?")  # 목적지 없는 이동
            else:
                return None
        elif "hand" in verbs:
            if slots:
                return None
            if objs and not _clause_unclear(c):
                steps += [("hand_over", o, None) for o in objs]
            elif not objs and c["groups"]:
                return _ask_which(c["groups"], p["aliases"], world)
            elif not objs and (c["generic"] or c["demo"]):
                return _plan("ask", "대상 확인", question="어떤 걸 드릴까요?")
            elif re.fullmatch(r"\s*[\w]+\s+(?:줘|줘요|주세요)[.!?]?\s*", utt):
                return _plan("reject", "물건 확인", reason="등록되지 않은 물건이에요.")
            else:
                return None
        else:
            return None
    if (
        not steps
        or len(steps) > MAX_STEPS
        or any(
            skill not in skills or (slot is not None and slot not in available_slots)
            for skill, _, slot in steps
        )
    ):
        return None
    goal = {
        "hand_over": "전달",
        "pick_place": "옮기기",
        "verify_result": "확인",
        "optimize_layout": "정리",
    }[steps[0][0]]
    return _plan("execute", goal, steps)


def check_llm_plan(plan, utt, world, skills, slots):
    """언어 모델 답의 사후 확인: 사용자가 말하지 않은 물건·칸으로 실행하려 하면 되묻기로 바꾼다.

    - 물건: 사용자가 이름으로 콕 집은 물건만 허용. "나사 조각"처럼 여럿을 가리키는 말에서
      하나를 골랐거나, 말하지 않은 물건(예: "가위" → 드라이버)이면 되묻기
    - 칸: pick_place의 칸은 사용자가 말한 칸이어야 함 (예: "L 조각 가져다줄래" → A6에 놓기 X)
    - 짝: 절마다 읽힌 (동작, 물건, 칸)과 같아야 하고 빠진 동작이 없어야 함
      (예: "T는 A1에 놓고 L은 A2에 놓아 줘" → T를 A2에 X, "T를 A1에 놓고 L 조각 줘" → 놓기만 X)
    - 정리와 다른 동작의 누락 및 동작 순서를 확인한다.
    """
    if plan.get("decision") != "execute":
        cleaned = _user_question(plan)
        return cleaned, cleaned is not plan
    if dangerous_request(utt):  # 모델이 위험한 요청을 실행하려 함
        return _plan("reject", "위험 요청", reason=DANGER_REASON), True
    p = parse_utterance(utt, world, slots)
    named = set(p["objects"])
    ask = _plan("ask", "대상 확인", question="어떤 물건을 어디에 할지 다시 말씀해 주세요.")
    if p["prohibit"] or DANGER.search(utt):  # "~하면 안 돼"인데 모델이 바로 그 동작을 계획한 경우
        return _plan("ask", "금지 확인", question=PROHIBIT_Q), True
    if unsupported_action(utt):  # "무게 재 줘" → 건네기 같은 답을 막음
        return _plan(
            "ask", "동작 확인", question="제가 할 수 있는 건 건네기·옮기기·정리예요. 무엇을 할까요?"
        ), True
    # "손수건으로 모니터 닦아 줘"처럼 모르는 동작, 못 읽은 뒷부분 → 부분 실행 대신 되묻기
    if unclear_scope := _ask_unclear_scope(p, utt):
        return unclear_scope, True
    if missing := _ask_missing_object(p):
        return missing, True
    if p["choose_unclear"] or p["groups"] or p["demo"] or p["slot_unclear"]:
        return ask, True
    if len(p["clauses"]) > 1 and any(
        _dangling(c) or (not c["verbs"] and (c["objects"] or c["slots"])) for c in p["clauses"]
    ):
        return _plan(
            "ask", "대상 확인", question=DANGLING_Q
        ), True  # 뒤 절 대상을 모름 → 앞 동작만 하는 부분 계획 금지
    if not plan["steps"]:
        return ask, True
    model_steps = [(s.get("skill"), s.get("object_id"), s.get("slot_id")) for s in plan["steps"]]
    if _handed_twice(p, model_steps):  # 같은 물건을 두 번 건네는 답
        choice = _ask_choice(p["objects"], world, p["groups"], p["aliases"], p["verbs"], p["slots"])
        return choice, True
    for step in plan["steps"]:
        skill, obj, slot = step["skill"], step["object_id"], step["slot_id"]
        if skill not in skills or (slot is not None and slot not in slots):
            return ask, True
        if skill == "optimize_layout":
            if obj is not None or slot is not None or "tidy" not in p["verbs"]:
                return ask, True
            continue
        if obj not in named:
            return ask, True
        if skill == "hand_over" and (
            slot is not None
            or "hand" not in p["verbs"]
            # 건네기는 전달 칸을 Gate · Skill 이 고른다 (slot_id null, interfaces.md 3장).
            # 사용자가 H1 · H2 처럼 칸을 콕 집으면 그 방향을 지킬 수 없으니 되묻기
            or set(p["slots"]) - {"H"}
        ):
            return ask, True
        if skill == "pick_place" and (slot not in p["slots"] or "place" not in p["verbs"]):
            return ask, True
        if skill == "verify_result" and slot is None:
            return ask, True
    # 절별 대상과 동작을 대조해 누락, 추가, 순서 변경을 막는다.
    pairs, mixed_tidy, verify_unclear = _clause_pairs(p)
    if verify_unclear:
        return _plan("ask", "확인 대상", question=VERIFY_Q), True
    if "place" in p["verbs"] and not any(skill == "pick_place" for skill, _, _ in pairs):
        return ask, True
    if not pairs and named:  # 물건은 말했는데 확실히 읽힌 동작 짝이 없음
        return ask, True
    steps = [
        (s.get("skill"), s.get("object_id"), s.get("slot_id")) for s in plan.get("steps") or []
    ]
    # 요청한 확인은 짝으로 대조하고, 요청하지 않은 확인은 "옮긴 뒤 결과 칸 확인"일 때만 허용
    got = [g for g in steps if g[0] != "verify_result" or g in pairs]
    if not _extra_verify_ok(steps, pairs):
        return ask, True
    paired = {o for _, o, _ in pairs if o is not None}
    if any(g[1] in paired and g not in pairs for g in got) or any(e not in got for e in pairs):
        return ask, True
    if pairs and "tidy" not in p["verbs"] and any(g[0] == "optimize_layout" for g in got):
        return (
            ask,
            True,
        )  # "T 조각 줘"에 정리를 덧붙임 (동작을 읽은 문장만, "깔끔하게 해 줘"는 모델 판단에 맡김)
    tidy = ("optimize_layout", None, None)
    if mixed_tidy:  # 같은 절에 섞인 정리: 꼭 한 번 있어야 하고, 나머지 동작만 순서 대조
        if got.count(tidy) != 1:
            return ask, True
        seq, want = [g for g in got if g in pairs and g != tidy], [e for e in pairs if e != tidy]
    else:
        seq, want = [g for g in got if g in pairs], pairs
    if seq != want:
        return ask, True  # 순서 뒤집기("L 먼저") 또는 같은 동작 중복("정리 → … → 정리")
    return plan, False


# 추측으로 묻지 않을 말: 부수기 · 던지기처럼 해치는 동작 (DANGER 에 없는 말까지 넓게),
# 사용자 말고 다른 사람에게 주라는 말 ("옆 사람한테 건네 줘"), 사람 몸에 닿는 말 ("손 잡아 줘")
_GUESS_BLOCK = re.compile(
    r"던|부숴|부수|깨|버려|때려|불|칼|자르|망가|찢|밟|태워|사람|누구|친구|동료|엄마|아빠|손\s*잡|안아|만져|머리|얼굴"
)


def guess_plan(model_plan, utt, world, skills, slots):
    """규칙이 확인하지 못한 모델 계획 중 사람에게 '이거 맞아요?' 로 물어볼 추측. 아니면 None.

    잘못 들린 말("바란 거 주라" → Z, "빨강 거 S2로 옴기 줘" → V 를 S2) 에 쓴다.
    - 한 단계 건네기 · 옮기기만. 옮기기 칸은 규칙이 읽은 칸이어야 한다.
    - 규칙이 조각을 읽었으면 모델도 그 조각을 골라야 한다 (둘 이상 읽었으면 묻지 않음).
    - 위험 · 금지 · 못 하는 동작 말은 추측하지 않는다.
    - 추측은 실행하지 않는다. 두뇌가 묻고 "응" 이면 그때 Gate 를 지나 실행한다 (D-18 되묻기).
    """
    if not isinstance(model_plan, dict) or model_plan.get("decision") != "execute":
        return None
    if dangerous_request(utt) or DANGER.search(utt) or _GUESS_BLOCK.search(utt):
        return None
    if unsupported_action(utt):
        return None
    p = parse_utterance(utt, world, slots)
    if p["prohibit"] or len(p["objects"]) > 1:
        return None
    steps = model_plan.get("steps") or []
    if len(steps) != 1 or not isinstance(steps[0], dict):
        return None
    skill, obj, slot = (steps[0].get(k) for k in ("skill", "object_id", "slot_id"))
    if skill not in skills or obj not in world or (p["objects"] and obj not in p["objects"]):
        return None
    if skill == "hand_over" and slot is None and not set(p["slots"]) - {"H"}:
        pass
    elif skill == "pick_place" and slot in slots and slot in p["slots"]:
        pass
    else:
        return None
    return _plan("execute", "추측 확인", steps=[(skill, obj, slot)])


def object_only_guess(utt, world, skills, slots):
    """조각 하나는 읽었는데 동작을 못 읽은 말 ("빨간 거 좋아" · "빨간 조각 초": "줘" 가 잘못
    들림) → "○○ 드릴까요?" 로 물어볼 추측. 칸도 하나 말했으면 그 칸에 놓기. 아니면 None.
    추측은 실행하지 않는다. 두뇌가 묻고 "응" 이면 그때 Gate 를 지나 실행한다 (12/14)."""
    if dangerous_request(utt) or DANGER.search(utt) or _GUESS_BLOCK.search(utt):
        return None
    if unsupported_action(utt):
        return None
    p = parse_utterance(utt, world, slots)
    if p["prohibit"] or len(p["objects"]) != 1 or p["verbs"] - {"hand", "place"}:
        return None
    if p["verbs"] and not p["unknown_clause"] and not p["trailing_unknown"]:
        return None  # 동작까지 읽었는데 되물었으면 다른 까닭이다 (그대로 묻는다)
    obj = p["objects"][0]
    if obj not in world:
        return None
    cells = [s for s in p["slots"] if s in slots and s != "H"]
    if len(cells) == 1 and "pick_place" in skills:
        return _plan("execute", "추측 확인", steps=[("pick_place", obj, cells[0])])
    if p["slots"] or "hand_over" not in skills:
        return None
    return _plan("execute", "추측 확인", steps=[("hand_over", obj, None)])


def parse_json(out: str) -> dict | None:
    a, b = out.find("{"), out.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        v = json.loads(out[a : b + 1])
    except json.JSONDecodeError:
        return None
    return v if isinstance(v, dict) else None


def load_world(name, objects=None):
    """선택한 전체 목록이나 호출자가 준 개체 ID에 해당하는 목록을 읽는다."""
    import yaml

    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError("계획기 물건 세계 이름이 올바르지 않아요.")
    catalog = yaml.safe_load((WORLDS / f"{name}.yaml").read_text(encoding="utf-8"))
    if objects is None:
        return catalog
    world = {}
    for oid in objects:
        cls = re.sub(r"_\d+$", "", oid)
        obj = catalog.get(oid, catalog.get(cls))
        if obj is not None:
            world[oid] = obj
    return world


def build_messages(text, task, world, skills, slots):
    items = "\n".join(
        f"{oid}: {obj['display_name']} ({', '.join(obj['aliases'])})" for oid, obj in world.items()
    )
    system = (
        f"{SYSTEM}\n작업: {task}\n[물건]\n{items}\n"
        f"동작: {', '.join(s for s in skills if s in SKILLS)}\n칸: {', '.join(slots)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": text}]


def plan_hybrid(text, task, world, skills, slots, generate, guess=None):
    """확실한 요청은 규칙으로 처리하고 모델 답은 실행 전에 한 번 더 확인한다.

    guess: 빈 dict 를 주면, 확인 규칙이 모델 계획을 되묻기로 바꿨을 때 사람에게 물어볼
    추측 계획(guess_plan)을 guess["plan"] 에 넣어 준다. 돌려주는 계획은 그대로 되묻기다."""
    result = rule_plan(text, world, skills, slots)
    if result is not None:
        if guess is not None and result["decision"] == "ask" and not result["steps"]:
            g = object_only_guess(text, world, skills, slots)
            if g is not None:
                guess["plan"] = g
        return result, "", "rule"
    raw = generate(build_messages(text, task, world, skills, slots), SCHEMA)
    result = parse_json(raw)
    if not schema_ok(result):
        return None, raw, "llm"
    if result["decision"] != "execute":
        field = "question" if result["decision"] == "ask" else "reason"
        if result["steps"] or not (result[field] or "").strip():
            return None, raw, "llm"
    model_plan = result
    result, changed = check_llm_plan(result, text, world, skills, slots)
    if changed and guess is not None and result.get("decision") == "ask":
        g = guess_plan(model_plan, text, world, skills, slots)
        if g is not None:
            guess["plan"] = g
    return _user_question(result, world), raw, "llm"
