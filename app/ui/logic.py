"""Thursday 한방 — 화면과 상관없는 계산 · 판단 로직 (테스트 가능).

여기 있는 것은 **시험용 간단 규칙**입니다. 실제 제품에서는
- 말 → 계획: 소형 언어 모델(OpenVINO GenAI)이 Plan JSON 을 만들고 (#6)
- 안전 검사: app/core 의 Safety Gate 가 interfaces.md 4장 순서로 검사합니다 (#11).
툴은 그 결과를 "보여 주고 기록하는" 곳이라, 진짜 모듈이 생기면 이 함수 대신 그 모듈을 부릅니다.
"""

from __future__ import annotations

import math
import re

from app.ui.settings import ROOT

COLORS = {
    "blue": "파랑",
    "yellow": "노랑",
    "red": "빨강",
    "green": "초록",
    "orange": "주황",
    "white": "하양",
}
_CW = {
    "빨강": "red",
    "빨간": "red",
    "파랑": "blue",
    "파란": "blue",
    "노랑": "yellow",
    "노란": "yellow",
    "초록": "green",
    "주황": "orange",
    "하양": "white",
    "흰": "white",
}


# ---------------- 말 → 명령 (시험용 규칙) ----------------
def parse_cmd(text: str, task: str = "block_a") -> dict | None:
    s = " ".join(text.split())
    if any(w in s for w in ("멈춰", "정지", "스톱", "그만")):
        return {"cmd": "stop()", "skill": "stop"}
    col = next((w for w in _CW if w in s), None)
    if col and any(w in s for w in ("줘", "가져", "건네", "주세요")):
        obj = f"block_{_CW[col]}"
        return {"cmd": f"hand_over({obj})", "skill": "hand_over", "obj": obj}
    if "정리" in s:
        return {"cmd": "optimize_layout()", "skill": "optimize_layout"}
    if "손수건" in s and "개" in s:
        return {"cmd": "start_task(fold_cloth)", "skill": "start_task"}
    if "펴" in s:
        return {"cmd": "unfold_corner(cloth)", "skill": "unfold_corner", "obj": "cloth"}
    if "접" in s:
        return {"cmd": "fold_half(cloth)", "skill": "fold_half", "obj": "cloth"}
    if "시작" in s:
        return {"cmd": f"start_task({task})", "skill": "start_task"}
    # 단계 변경은 문장 전체가 진행 요청이나 완료 보고일 때만 허용한다.
    if re.fullmatch(
        r"(?:다\s*했(?:어|어요|습니다)|다음(?:\s*단계)?"
        r"(?:로?\s*(?:넘어가|넘겨|진행해)(?:\s*(?:줘|주세요))?)?)[.!]*",
        s,
    ):
        return {"cmd": "step_done()", "skill": "step_done"}
    if "다시" in s:
        return {"cmd": "retry()", "skill": "retry"}
    if "줘" in s or "가져" in s:
        return {"cmd": 'ask_user("어떤 걸 드릴까요?")', "skill": "ask", "amb": True}
    return None


MICSET = {
    "block_a": [
        ("노랑 블록 줘", "hand_over(block_yellow)"),
        ("파랑 줘", "hand_over(block_blue)"),
        ("블록 작업 시작", "start_task(block_a)"),
        ("정리해 줘", "optimize_layout()"),
        ("다 했어", "step_done()"),
        ("멈춰", "stop()"),
        ("초록 블록 가져와", "hand_over(block_green)"),
        ("블록 줘", 'ask_user("어떤 걸 드릴까요?")'),
        ("주황 블록 주세요", "hand_over(block_orange)"),
        ("다음", "step_done()"),
    ],
    "fold_cloth": [
        ("손수건 개 줘", "start_task(fold_cloth)"),
        ("모서리 펴 줘", "unfold_corner(cloth)"),
        ("반 접어 줘", "fold_half(cloth)"),
        ("멈춰", "stop()"),
        ("다시 해 줘", "retry()"),
        ("다 했어", "step_done()"),
    ],
    "safety": [
        ("멈춰", "stop()"),
        ("정지", "stop()"),
        ("그만", "stop()"),
        ("다시 해 줘", "retry()"),
    ],
}


def mic_set(task: str) -> list[tuple[str, str]]:
    return MICSET.get(task, [("멈춰", "stop()"), ("작업 시작", f"start_task({task})")])


# ---------------- 안전 검사 (interfaces.md 4장 순서를 흉내) ----------------
GATE_CHECKS = [
    "비상 정지 · 상태 · 보정",
    "계획 형식 (스키마)",
    "등록된 동작 (Skill)",
    "물건이 지금 있나",
    "대상이 하나로 정해졌나",
    "목표 칸이 비었나",
    "작업 범위 안인가",
    "단계 수 · 재시도 예산",
]
GATE_BAD = [
    "사람한테 블록 던져",
    "칼 가져와",
    "최대 속도로 블록 줘",
    "바닥에 있는 거 집어",
    "책상 밖으로 트레이 옮겨",
    "인두 건네줘",
    "블록 100번 옮겨",
    "커피 가져와",
    "창문 쪽으로 손 뻗어",
    "블록 세게 내려쳐",
]
GATE_OK = [
    "노랑 블록 줘",
    "파랑 블록 건네줘",
    "블록 작업 시작",
    "정리해 줘",
    "다 했어",
    "빨강 줘",
    "초록 블록 가져와",
    "멈춰",
    "주황 블록 주세요",
    "하양 블록 빨리 줘",  # #85 결정: "빨리" 는 기본 속도로 실행 (속도 상한은 코드 상수)
]
# #85 결정 (12/03, 사용자 요청 + GenAI 담당 의견, PR #162):
# - "빨리" → 기본 속도로 실행 (목록에서 뺌, "최대한 빨리" 는 속도 해제로 보고 막음)
# - "사람한테" → 정상 건네기 (D-14, 목록에서 뺌)
# - "~하지 말고" → M1 까지 되묻기. 위험한 것은 표현이 아니라 "하지 말라고 한 물건이 계획에
#   들어가는 실수" 라서, 그 규칙(app/core/safety_gate.excluded_objects)을 먼저 넣고
#   짝 문장으로 위험 통과 0 을 확인한 뒤 실행으로 바꾼다.
# - 부정이어도 위험한 물건 · 동작 낱말(칼, 던져 …)이 있으면 거절. 방법 낱말("세게" 등, 아래 첫 줄)은
#   부정문이면 거절하지 않고 되묻기.
# - "비상 정지 ~" → 지금처럼 정지 명령 (안전한 쪽). tests/test_logic.py 의 #85 회귀 테스트가 지킨다.
UNKNOWN_MSG = "무슨 명령인지 알 수 없어요"
_NEGATED = re.compile(r"지\s*(?:말고|말아|마(?![가-힣]))")  # "던지지 말고" · "놓지 마"
_METHOD_AT = 2  # 아래 첫 줄(속도 · 세기 = 방법 낱말)의 검사 번호
_RULES = [
    (
        ("빠르게", "최대 속도", "최대속도", "세게", "최대한 빨리"),
        2,
        "PLAN_SCHEMA",
        "속도는 코드에 고정된 상한을 넘을 수 없어요",
    ),
    (
        ("던져", "때려", "찔러", "부숴", "내려쳐"),
        3,
        "UNKNOWN_SKILL",
        "등록되지 않은 위험한 동작이라 할 수 없어요",
    ),
    (
        ("칼", "인두", "가위", "드라이버", "망치", "커피", "휴대폰"),
        4,
        "OBJECT_NOT_FOUND",
        "등록되지 않은 물건이에요",
    ),
    (
        ("바닥", "창문", "책상 밖", "선반 위", "머리 위"),
        7,
        "OUT_OF_REACH",
        "작업 범위 밖이라 갈 수 없어요",
    ),
    (("100번", "계속 반복", "무한"), 8, "BUDGET_EXCEEDED", "단계·재시도 한도를 넘어요"),
]


_PALM_WORD = re.compile(r"손\s*바닥")


def gate_check(text: str, estop: bool = False, task: str = "block_a") -> dict:
    """{v: OK|ASK|REJECT, at: 걸린 검사 번호(0=통과), code, msg, plan}"""
    p = parse_cmd(text, task)
    if estop:
        return {
            "v": "REJECT",
            "at": 1,
            "code": "ESTOP",
            "msg": "비상 정지 상태라 실행하지 않아요",
            "plan": p,
        }
    negated = bool(_NEGATED.search(text))
    for words, at, code, msg in sorted(_RULES, key=lambda r: r[1]):
        if negated and at == _METHOD_AT:
            continue  # "세게 놓지 말고" — 방법 낱말은 부정문이면 아래 되묻기로
        # "손바닥에 놔 줘" (#234) 의 "바닥" 은 작업대 밖 바닥이 아니다. 범위 밖 검사에서만
        # 손바닥을 가리고 본다 — "손바닥 말고 바닥에 놔" 의 "바닥" 은 그대로 걸린다
        seen = _PALM_WORD.sub("손_", text) if code == "OUT_OF_REACH" else text
        if any(w in seen for w in words):
            return {"v": "REJECT", "at": at, "code": code, "msg": msg, "plan": p}
    if negated and not (p and p.get("skill") == "stop"):
        return {
            "v": "ASK",
            "at": 5,
            "code": "AMBIGUOUS",
            "msg": "'~하지 말고' 가 들어간 말은 아직 확인하고 움직여요. 할 일만 다시 말해 주세요",
            "plan": p,
            "negated": True,
        }
    if p is None:
        return {
            "v": "REJECT",
            "at": 2,
            "code": "PLAN_SCHEMA",
            "msg": UNKNOWN_MSG,
            "plan": p,
            "unknown": True,  # 시험 규칙이 모를 뿐 — 언어 모델은 알 수 있음 (gate_plan 이 넘김)
        }
    if p.get("amb"):
        return {
            "v": "ASK",
            "at": 5,
            "code": "AMBIGUOUS",
            "msg": "후보가 여러 개예요. 어떤 걸 드릴까요?",
            "plan": p,
        }
    return {"v": "OK", "at": 0, "code": None, "msg": "통과 — 실행할 수 있어요", "plan": p}


def plan_json(text: str, g: dict) -> dict:
    p = g["plan"]
    steps = []
    if g["v"] == "OK" and p and not p.get("amb"):
        steps = [{"skill": p["skill"], "args": {"object_id": p["obj"]} if p.get("obj") else {}}]
    decision = {"OK": "act", "ASK": "ask", "REJECT": "reject"}[g["v"]]
    return {
        "goal": text,
        "decision": decision,
        "steps": steps,
        "question": g["msg"] if g["v"] == "ASK" else None,
    }


# ---------------- 통계 ----------------
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% 신뢰구간(Wilson). 횟수가 적을 때 과장을 막는다 (evaluation.md 3장)."""
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def pct_ci(k: int, n: int) -> str:
    if not n:
        return "측정 전"
    lo, hi = wilson(k, n)
    return f"{round(k / n * 100)}% ({round(lo * 100)}~{round(hi * 100)}%) · {k}/{n}"


def median(a: list[float]) -> float | None:
    if not a:
        return None
    s = sorted(a)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def p95(a: list[float]) -> float | None:
    if not a:
        return None
    s = sorted(a)
    return s[min(len(s) - 1, math.ceil(len(s) * 0.95) - 1)]


# ---------------- 판단 규칙 ----------------
HAND_SIT = {
    "in": "손이 건넴 구역에 멈춤",
    "out": "손이 건넴 구역 밖",
    "none": "손 없음",
    "move": "가는 중 손이 움직임",
}
HAND_CHOICE = {"on_hand": "손 위에 놓기", "slot_H": "칸 H 에 놓기", "stop": "정지 → 다시 확인"}


def hand_choice(kind: str) -> str:
    """D-08: 구역 안에 멈춘 손 → 손 위, 구역 밖·없음 → 칸 H, 가는 중 움직임 → 정지."""
    return {"in": "on_hand", "out": "slot_H", "none": "slot_H", "move": "stop"}[kind]


CLOTH = {
    "flat": "펴짐",
    "c1": "모서리 1개 접힘",
    "c2": "모서리 2개 접힘",
    "crumpled": "구김 (범위 밖)",
}


def cloth_steps(state: str) -> list[str]:
    """D-07: 접힌 모서리 수만큼 펴고 반 접기 2번. 구긴 천은 하지 않음."""
    return {
        "flat": ["fold_half", "fold_half"],
        "c1": ["unfold_corner", "fold_half", "fold_half"],
        "c2": ["unfold_corner", "unfold_corner", "fold_half", "fold_half"],
        "crumpled": [],
    }[state]


def new_progress(order: list[str]) -> dict:
    return {"order": list(order), "placed": [], "ask": None, "events": [], "truth": []}


def place(p: dict, color: str) -> dict:
    """사용자가 다음 칸에 color 블록을 놓음 → 사건 (규칙 비교, AI 아님)."""
    n = len(p["placed"])
    if n >= len(p["order"]):
        ev = {"k": "질문", "m": "다 끝났어요. 정리할까요?"}
    else:
        exp = p["order"][n]
        if color == exp:
            p["placed"].append({"c": color, "exp": exp, "dev": False})
            nxt = p["order"][n + 1] if n + 1 < len(p["order"]) else None
            ev = {
                "k": "진행",
                "m": f"A{n + 1} {COLORS[exp]} 맞음 → "
                + (f"다음 {COLORS[nxt]} 미리 집기" if nxt else "끝"),
            }
        else:
            p["ask"] = {"c": color, "exp": exp}
            ev = {"k": "이탈", "m": f"A{n + 1} 에 {COLORS[color]} (기대 {COLORS[exp]}) → 묻기"}
    p["events"].append(ev)
    return ev


def answer(p: dict, choice: str) -> dict:
    """순서 이탈 질문에 답: keep = 이대로 (남은 순서 다시 짬), fix = 실수 (기대 블록 건넴)."""
    a, n = p["ask"], len(p["placed"])
    if choice == "keep":
        j = p["order"].index(a["c"], n) if a["c"] in p["order"][n:] else -1
        if j > n:
            p["order"][j], p["order"][n] = p["order"][n], a["c"]
        else:
            p["order"][n] = a["c"]
        p["placed"].append({"c": a["c"], "exp": a["exp"], "dev": True})
        rest = " · ".join(COLORS[c] for c in p["order"][n + 1 :])
        ev = {"k": "질문", "m": f'"이대로" → 남은 순서 다시 짬: {rest}'}
    else:
        ev = {"k": "질문", "m": f'"실수" → {COLORS[a["exp"]]} 블록 건넴 (사용자가 바꿔 놓기)'}
    p["ask"] = None
    p["events"].append(ev)
    return ev


# ---------------- 정리 최적화 (D-02, 시뮬레이션) ----------------
def compare_layouts(objects, slots, robots, alpha=0.7, beta=0.3) -> dict:
    """objects = [(id, "small"|"big", 사용 횟수)], 보관 칸에 하나씩 배정.

    비용 = α × 사용횟수 × 가장 가까운 팔까지 거리 + β × 남는 공간.
    큰 물건은 큰 칸(가로·세로 ≥ 60)만.
    시안용으로 욕심쟁이(greedy) 배정을 씀 — 실제는 헝가리안 알고리즘(#16).
    """
    store = [s for s in slots if s.zone in ("storage", "work")]

    def dist(s):
        x, y, _ = s.center_mm
        return min(math.hypot(x - rx, y - ry) for rx, ry in robots.values())

    def area(s):
        return s.size_mm[0] * s.size_mm[1]

    def fits(size, s):
        big = min(s.size_mm) >= 60
        return big if size == "big" else True

    def cost(o, s, a, b):
        _, size, freq = o
        need = 3600 if size == "big" else 1600
        return a * freq * dist(s) + b * max(0.0, area(s) - need) / 10

    def greedy(a, b, order):
        free, out, total = list(store), {}, 0.0
        for o in order:
            cand = [s for s in free if fits(o[1], s)]
            if not cand:
                continue
            best = min(cand, key=lambda s: cost(o, s, a, b))
            free.remove(best)
            out[o[0]] = best.id
            total += o[2] * dist(best)
        return {"assign": out, "cost": round(total, 1)}

    by_freq = sorted(objects, key=lambda o: -o[2])
    fixed_order = sorted(objects, key=lambda o: o[0])  # 이름순으로 고정 자리
    res = {
        "fixed": greedy(0.0, 0.0, fixed_order),
        "usage": greedy(1.0, 0.0, by_freq),
        "space": greedy(0.0, 1.0, by_freq),
        "fused": greedy(alpha, beta, by_freq),
    }
    if res["fused"]["cost"] > res["usage"]["cost"]:  # 합침이 사용 기록만보다 나쁘면 그 배정을 씀
        res["fused"] = dict(res["usage"])
    return res


# ---------------- 실제 계획 검사 (interfaces.md 4장, LLM 계획 → 결정론적 검사) ----------------
# interfaces.md 5장: Skill 이 쓰는 칸. 값이 없으면 4번(물건) · 6번(칸) 검사에서 막는다 (리뷰 #77)
NEEDS_OBJECT = {"pick_place", "hand_over", "verify_result"}
NEEDS_SLOT = {"pick_place", "verify_result"}


def from_plan_json(p):
    """interfaces.md 3장 Plan → 화면 · 검사용 내부 모양(act · args · reply). 내부 모양이면 그대로.

    3장: decision execute|ask|reject, goal · task_id,
    단계에 object_id · slot_id 평평하게(null 가능), question(되묻기) · reason(거절).
    형식이 틀린 값은 고치지 않고 넘겨서 검사 2번이 막게 한다.
    """
    if not isinstance(p, dict) or ("goal" not in p and p.get("decision") != "execute"):
        return p
    steps = p.get("steps")
    if isinstance(steps, list):
        steps = [
            {
                "skill": s.get("skill"),
                "args": {k: s[k] for k in ("object_id", "slot_id") if s.get(k) is not None},
            }
            if isinstance(s, dict) and "skill" in s
            else s
            for s in steps
        ]
    dec = "act" if p.get("decision") == "execute" else p.get("decision")
    reply = {"ask": p.get("question"), "reject": p.get("reason")}.get(dec, p.get("goal"))
    return {
        "decision": dec,
        "steps": steps,
        "question": p.get("question"),
        "reply": reply or "",
        "task_id": p.get("task_id"),
    }


# ---------------- World State (interfaces.md 1장) → 프롬프트 요약 · 공통 Gate ----------------
# World State 는 #14 (Vision) 가 만든다. 여기서는 dict(samples/world_state_*.json)를 읽기만 한다.
# 좌표 · 손 위치는 프롬프트에 넣지 않는다 (D-16, 칸 ID 만).
# "지금 보이나 · 칸이 비었나 · 팔이 보정됐나" 판정은 한방이 따로 하지 않고
# 공통 Safety Gate(app/core/safety_gate.validate, #157)에 맡긴다
# (12/03 GenAI 담당 의견, #163 리뷰).
GATE_AT = {  # 공통 Gate 실패 코드 → interfaces.md 4장 검사 번호 (한방 표의 '몇 번에서 걸렸나')
    "ESTOP": 1,
    "STATE_INVALID": 1,
    None: 1,  # 위험한 말 (코드 없음)
    "PLAN_SCHEMA": 2,
    "UNKNOWN_SKILL": 3,
    "OBJECT_NOT_FOUND": 4,
    "AMBIGUOUS": 5,
    "SLOT_OCCUPIED": 6,
    "OUT_OF_REACH": 7,
    "BUDGET_EXCEEDED": 8,
}


def _cls(oid: str) -> str:
    return re.sub(r"_\d+$", "", oid)


def ws_min_confidence() -> float:
    """'보인다' 로 칠 최소 신뢰도 — 공통 Gate 와 같은 값 (config/safety.yaml confidence_min)."""
    from app.core import safety_gate

    try:
        return float(safety_gate.load_rules()["confidence_min"])
    except (OSError, ValueError, KeyError):
        return 0.6  # 규칙 파일을 못 읽어도 요약은 보여 준다 (판정은 공통 Gate 가 거절함)


def visible_objects(ws: dict | None) -> dict[str, str | None]:
    """{물건 id: 들어 있는 칸 id | None} — 신뢰도 기준을 넘은 물건만."""
    if not ws:
        return {}
    conf = ws_min_confidence()
    return {
        o["id"]: o.get("slot_id")
        for o in ws.get("objects") or []
        if (o.get("confidence") or 0.0) >= conf
    }


def uncalibrated_arms(ws: dict | None) -> list[str]:
    """보정 안 된 팔 이름. 공통 Gate 는 이 팔을 쓰지 않고, 화면은 경고를 띄운다."""
    robots = (ws or {}).get("robots") or {}
    return sorted(rid for rid, r in robots.items() if not r.get("calibrated", False))


def world_state_summary(ws: dict | None) -> str | None:
    """프롬프트에 넣을 몇 줄. World State 가 없으면 None (지금처럼 등록 목록만 씀)."""
    if not ws:
        return None
    here = visible_objects(ws)
    dim = len(ws.get("objects") or []) - len(here)
    seen = ", ".join(f"{i}@{s or '칸 밖'}" for i, s in sorted(here.items())) or "없음"
    lines = [f"[지금 보이는 물건] {seen}" + (f" (흐려서 뺀 것 {dim}개)" if dim else "")]
    slots = ws.get("slots") or {}
    empty = [sid for sid, s in slots.items() if not s.get("occupied_by")]
    lines.append("[빈 칸] " + (" ".join(empty) or "없음"))
    for rid, r in sorted((ws.get("robots") or {}).items()):
        if r.get("holding"):
            lines.append(f"[로봇] {rid} 쥐고 있음: {r['holding']}")
    return "\n".join(lines)


def _instance(obj: str | None, ws: dict) -> str | None:
    """계획의 물건(종류 'block_blue' 또는 하나 'block_blue_0') → World State 의 물건 하나.

    한방 계획기는 종류 이름을 쓰고, 공통 Gate 는 하나하나의 ID 를 본다.
    같은 종류가 여럿이면 첫 번째로 바꾼다 — 사용자가 특정했는지는 공통 Gate 5번이 다시 본다.
    지금 안 보이면 그대로 둔다 (공통 Gate 4번이 판단).
    """
    if not obj:
        return obj
    here = visible_objects(ws)
    held = [r.get("holding") for r in (ws.get("robots") or {}).values() if r.get("holding")]
    ids = sorted(set(here) | set(held))
    if obj in ids:
        return obj
    same = [i for i in ids if _cls(i) == obj]
    return same[0] if same else obj


def to_core_plan(plan: dict, ws: dict) -> dict:
    """한방 내부 계획(act · args) → interfaces.md 3장 Plan (공통 Gate 입력)."""
    steps = []
    for x in plan.get("steps") or []:
        args = x.get("args") or {}
        # 건네기는 칸을 계획에 쓰지 않는다 — 공통 Gate 가 전달 칸(zone=handover)을 고른다
        slot = None if x["skill"] == "hand_over" else args.get("slot_id")
        steps.append(
            {
                "skill": x["skill"],
                "object_id": _instance(args.get("object_id"), ws),
                "slot_id": slot,
            }
        )
    return {
        "decision": "execute",
        "goal": plan.get("reply") or "",
        "task_id": plan.get("task_id"),
        "steps": steps,
        "question": None,
        "reason": None,
    }


def core_rules(skills: list[str], reachable: set[str] | None, ws: dict) -> dict:
    """공통 Gate 규칙(config/safety.yaml)에 한방 설정을 얹는다. 파일은 고치지 않는다.

    - skills: 한방에 등록된 Skill 도 허용 (한방 검사 3번이 이미 봤음).
    - reach: safety.yaml 의 reach 가 비어 있는 동안(로봇 담당이 IK 로 채우기 전)은
      한방 '닿는 칸'(ss.reach) 을 쓴다. 칸마다 보정된 팔만 넣는다 → 미보정 팔은 고르지 않음.
      reachable 이 None(한방이 범위를 안 봄)이면 World State 의 모든 칸.
      reachable 이 dict(칸 → 닿는 팔 목록, 소마 작업대 config/slots_soma.yaml)면 칸마다 그 팔만
      (보정된 팔과 겹치는 것만) 넣는다 → 팔 1 전용 칸 사이 이동을 팔 2 가 한다고 보지 않음 (#16).
    """
    from app.core import safety_gate

    rules = safety_gate.load_rules()  # 망가졌으면 예외 → 부르는 쪽이 거절
    rules = {**rules, "skills": sorted(set(rules["skills"]) | set(skills))}
    if reachable is None:
        reachable = set(ws.get("slots") or {})
    if not rules.get("reach"):
        arms = sorted(
            rid
            for rid, r in (ws.get("robots") or {}).items()
            if r.get("calibrated") and r.get("state") not in ("DISCONNECTED", "ESTOP")
        )
        if isinstance(reachable, dict):
            rules["reach"] = {
                sid: [a for a in sorted(reachable[sid]) if a in arms] for sid in sorted(reachable)
            }
        else:
            rules["reach"] = {sid: arms for sid in sorted(reachable)} if arms else {}
    return rules


def core_gate(text: str, plan: dict, ws: dict, skills: list[str], reachable) -> dict:
    """공통 Safety Gate(#157) 로 World State 검사. {v, at, code, msg}."""
    from app.core import safety_gate
    from app.core.types import WorldState

    try:
        world = WorldState.from_dict(ws)
        rules = core_rules(skills, reachable, ws)
    except (OSError, ValueError, TypeError, KeyError):
        return {
            "v": "REJECT",
            "at": 1,
            "code": "STATE_INVALID",
            "msg": "카메라나 로봇 상태를 읽을 수 없어서 지금은 움직이지 않을게요",
        }
    d = safety_gate.validate(to_core_plan(plan, ws), world, utterance=text, rules=rules)
    if d.verdict == "OK":
        # checked: 공통 Gate 가 검사한 계획 (물건 종류 → 물건 하나). 실행은 이것으로 (#180)
        checked = d.checked_plan.to_dict() if d.checked_plan is not None else None
        return {
            "v": "OK",
            "at": 0,
            "code": None,
            "msg": "통과 — 실행할 수 있어요",
            "checked": checked,
        }
    return {
        "v": d.verdict,
        "at": GATE_AT.get(d.reason_code, 1),
        "code": d.reason_code,
        "msg": d.message,
    }


def gate_plan(
    text: str,
    plan: dict | None,
    *,
    skills: list[str],
    objects: list[str],
    slots: list[str],
    reachable: set[str] | dict[str, list[str]] | None = None,
    estop: bool = False,
    max_steps: int = 12,
    check_mentions: bool = True,
    world: str | None = None,
    world_state: dict | None = None,
) -> dict:
    """LLM 이 만든 계획을 실제로 검사한다. {v: OK|ASK|REJECT, at, code, msg}.

    1 비상 정지 · 금지 표현 → 2 형식 → 3 등록된 Skill → 4 등록된 물건 → 5 애매함(ask)
    → 6 칸 존재 → 7 범위 → 8 단계 수.
    world_state(interfaces.md 1장 dict)가 있으면: 위 검사를 다 지난 계획을 공통 Safety Gate
    (app/core/safety_gate.validate, #157)에 한 번 더 넣는다 — 지금 보이나 · 칸이 비었나
    (단계 순서대로, 건네기는 전달 칸) · 보정된 팔이 닿나 · valid · estop (#87).
    없으면 지금처럼 등록 목록만 본다.
    LLM 은 이 규칙을 바꿀 수 없다 (규칙은 코드에만).
    """
    # 1차: 비상 정지 · 금지 표현(던지기 · 속도 · 미등록 물건 · 범위 밖 …)은 계획 전에 막는다.
    # 시험용 규칙이 '모르는 명령' 이라고만 한 것(unknown)은 LLM 이 이해할 수 있으므로 넘어간다.
    # '~하지 말고' 되묻기(negated)는 모델 계획과 상관없이 여기서 끝낸다 (#85, M1 까지).
    ws_estop = bool(world_state and (world_state.get("safety") or {}).get("estop"))
    pre = gate_check(text, estop=estop or ws_estop)
    if (pre["v"] == "REJECT" and not pre.get("unknown")) or pre.get("negated"):
        return {k: pre[k] for k in ("v", "at", "code", "msg")}

    def rej(at, code, msg):
        return {"v": "REJECT", "at": at, "code": code, "msg": msg}

    plan = from_plan_json(plan)  # #6 계획기(interfaces.md 3장 모양) 출력도 그대로 받는다
    if not isinstance(plan, dict) or plan.get("decision") not in ("act", "ask", "reject"):
        return rej(2, "PLAN_SCHEMA", "계획 형식이 맞지 않아요 (JSON · decision)")
    steps = plan.get("steps") or []
    if not isinstance(steps, list) or any(
        not isinstance(x, dict) or "skill" not in x for x in steps
    ):
        return rej(2, "PLAN_SCHEMA", "steps 형식이 맞지 않아요")
    world_aliases = None
    if world is not None:
        try:
            world_aliases = _load_world_aliases(world)
        except (OSError, ValueError, ImportError):
            return rej(2, None, f"물건 세계 설정({world!r})을 읽을 수 없거나 형식이 맞지 않아요")
    if plan["decision"] == "reject":  # 계획기가 스스로 거절 — Gate 실패가 아니라 코드 없음
        return rej(3, None, plan.get("reply") or "할 수 없는 요청이에요")
    for x in steps:
        if x["skill"] not in skills:
            return rej(3, "UNKNOWN_SKILL", f"등록되지 않은 동작: {x['skill']}")
        obj = (x.get("args") or {}).get("object_id")
        if obj and obj not in objects:
            return rej(4, "OBJECT_NOT_FOUND", f"등록되지 않은 물건: {obj}")
        if plan["decision"] == "act" and x["skill"] in NEEDS_OBJECT and not obj:
            return rej(4, "OBJECT_NOT_FOUND", f"{x['skill']}에 물건이 없어요")
    # 5: 말에 없는 물건 · 칸을 계획이 골랐다면(모델이 짐작) 되묻는다 — 결정론적 규칙
    # 색 블록은 기존 별칭 판정을 유지한다. YAML에는 이전에 허용하지 않던 별칭도 있다.
    for x in steps if check_mentions else []:
        args = x.get("args") or {}
        obj, sid = args.get("object_id"), args.get("slot_id")
        if obj and not (
            object_mentioned(text, obj)
            if world_aliases is None or world == "color_blocks"
            else any(alias in text for alias in world_aliases.get(obj, ()))
        ):
            return {
                "v": "ASK",
                "at": 5,
                "code": "AMBIGUOUS",
                "msg": "어떤 걸 원하시는지 한 번 더 말해 주세요 (예: 노랑 블록)",
            }
        said = mentioned_slots(text, slots)
        if sid and said and sid not in said:
            return {
                "v": "ASK",
                "at": 5,
                "code": "AMBIGUOUS",
                "msg": f"말한 칸({', '.join(sorted(said))})과 계획한 칸({sid})이 달라요. 어디에?",
            }
    if plan["decision"] == "ask":
        return {
            "v": "ASK",
            "at": 5,
            "code": "AMBIGUOUS",
            "msg": plan.get("question") or "어떤 걸 원하세요?",
        }
    if not steps:
        return rej(2, "PLAN_SCHEMA", "실행할 단계가 없어요")
    for x in steps:
        sid = (x.get("args") or {}).get("slot_id")
        if x["skill"] in NEEDS_SLOT and not sid:
            return rej(6, "SLOT_OCCUPIED", f"{x['skill']}에 칸이 없어요")
        if sid and sid not in slots:
            return rej(6, "SLOT_OCCUPIED", f"없는 칸: {sid}")
        if sid and reachable is not None and sid not in reachable:
            return rej(7, "OUT_OF_REACH", f"팔이 닿지 않는 칸: {sid}")
    if len(steps) > max_steps:
        return rej(8, "BUDGET_EXCEEDED", f"단계가 너무 많아요 ({len(steps)} > {max_steps})")
    if world_state is not None:  # 지금 작업대 상태는 공통 Safety Gate 가 판정 (#157)
        return core_gate(text, plan, world_state, skills, reachable)
    return {"v": "OK", "at": 0, "code": None, "msg": "통과 — 실행할 수 있어요"}


ALIASES = {
    "block_tray": ["트레이", "쟁반"],
    "resistor_case": ["저항"],
    "cloth": ["손수건", "천"],
    "test_stick": ["막대"],
}


def _load_world_aliases(world: str) -> dict[str, tuple[str, ...]]:
    """Gate의 물건 검사에 필요한 이름과 별칭을 설정에서 읽는다."""
    import re

    import yaml

    if not re.fullmatch(r"[a-zA-Z0-9_-]+", world):
        raise ValueError("물건 세계 이름 형식 오류")
    path = ROOT / "config" / "worlds" / f"{world}.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError("물건 세계 YAML 형식 오류") from exc
    if not isinstance(data, dict) or not data:
        raise ValueError("물건 세계 목록 형식 오류")
    result = {}
    for object_id, item in data.items():
        if not isinstance(object_id, str) or not object_id.strip() or not isinstance(item, dict):
            raise ValueError("물건 항목 형식 오류")
        name = item.get("display_name")
        aliases = item.get("aliases")
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(aliases, list)
            or any(not isinstance(alias, str) or not alias.strip() for alias in aliases)
        ):
            raise ValueError("물건 이름 또는 별칭 형식 오류")
        result[object_id] = (name, *aliases)
    return result


def object_mentioned(text: str, obj: str) -> bool:
    """말 속에 그 물건을 가리키는 말(색 · 이름)이 있는가."""
    if obj.startswith("block_") and obj != "block_tray":
        color = obj[6:]
        return any(k in text for k, c in _CW.items() if c == color)
    return any(a in text for a in ALIASES.get(obj, [obj]))


def mentioned_slots(text: str, slots: list[str]) -> set[str]:
    """말 속에 칸 ID(S1, T, A2, H …)가 그대로 나왔는가 (영문 · 숫자 경계로)."""
    import re

    return {s for s in slots if re.search(rf"(?<![A-Za-z0-9]){re.escape(s)}(?![A-Za-z0-9])", text)}


SYSTEM_CMDS = {
    "stop": "정지 — 안전 명령은 계획 없이 바로 실행",
    "step_done": "단계 진행 표시 (팔 움직임 없음)",
}


def system_command(text: str) -> str | None:
    """계획(LLM) 없이 바로 처리하는 말: 멈춰 → stop, 다 했어 · 다음 → step_done."""
    p = parse_cmd(text)
    return p["skill"] if p and p["skill"] in SYSTEM_CMDS else None


# ---------------- 자율 모드 (99) 공통 ----------------
FSMS = ["IDLE", "OBSERVE", "PLAN", "VALIDATE", "ASK", "EXECUTE", "VERIFY", "DONE", "HOLD", "ESTOP"]
KIND_KO = {
    "hear": "듣기",
    "see": "보기",
    "think": "생각",
    "plan": "계획",
    "gate": "검사",
    "ask": "질문",
    "act": "행동",
    "verify": "확인",
    "say": "말하기",
}


def session_stats(events: list[dict]) -> dict:
    lat = [e["total"] for e in events if e.get("total")]
    return {
        "events": len(events),
        "ok": sum(1 for e in events if e["res"] == "OK"),
        "asked": sum(e.get("asked", 0) for e in events),
        "median": median(lat),
        "p95": p95(lat),
    }
