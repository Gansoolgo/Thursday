"""음성 인식 후보가 다르면 실행 전에 확인한다. 로봇이나 마이크를 제어하지 않는다."""

import re
import unicodedata

from types_draft import GateDecision
from world_gate import OBJECTS, blocked, cls_of, handle, lp

PIECE_MENTION = re.compile(r"(?<![가-힣])([가-힣]{1,5}(?:\s+[가-힣]{1,4})?)\s*조각")
EXPLICIT_PIECE = re.compile(
    rf"(?<![a-z0-9가-힣])([vltzabp]|{'|'.join(lp.KOREAN_LETTERS)})\s*조각", re.IGNORECASE,
)
NEAR_VOWELS = {frozenset(pair) for pair in ("ᅮᅳ", "ᅱᅵ")}
SLOT_WITH_LETTER_O = re.compile(r"(?<![a-z0-9])([as])o(?=\s*(?:칸|자리|에|로))", re.IGNORECASE)
REPEATED_FRAGMENT = re.compile(r"(.{4,32}?)\1{3,}")


def _looks_repeated(utterance):
    """잡음 입력에서 관측된 긴 반복 출력은 명령으로 사용하지 않는다."""
    compact = re.sub(r"[\W_]+", "", utterance.casefold())
    if len(compact) < 32:
        return False
    return any(
        match.end() - match.start() >= len(compact) * 0.75
        for match in REPEATED_FRAGMENT.finditer(compact)
    )


def _sounds_close(heard, alias):
    if len(heard) != len(alias):
        return False
    changes = [frozenset((a, b)) for a, b in zip(heard, alias, strict=True) if a != b]
    return len(changes) == 1 or (len(changes) == 2 and all(pair in NEAR_VOWELS for pair in changes))


def _similar_piece_utterances(utterance):
    """같은 길이의 등록 별명과 자모를 비교한다. 추정한 후보는 질문에만 사용한다."""
    choices = {}
    for entry in OBJECTS.values():
        name = entry["display_name"]
        if not name.endswith(" 조각"):
            continue
        for alias in entry["aliases"]:
            bare = re.sub(r"조각$", "", "".join(alias.split()))
            if re.fullmatch(r"[가-힣]+", bare):
                key = unicodedata.normalize("NFD", bare)
                choices.setdefault(key, set()).add(name)
    for match in PIECE_MENTION.finditer(utterance):
        heard = unicodedata.normalize("NFD", "".join(match[1].split()))
        if heard in choices:
            continue
        close = {
            name
            for key, names in choices.items()
            if _sounds_close(heard, key)
            for name in names
        }
        if len(close) == 1:
            yield utterance[:match.start()] + next(iter(close)) + utterance[match.end():]


def _signature(gate):
    return tuple(
        (step["skill"], step["object_id"], step["slot_id"])
        for step in gate.checked_plan["steps"]
    )


def _question(signature):
    actions = []
    if len(signature) > 2:
        return "인식 결과가 달라요. 요청 전체를 다시 말씀해 주세요."
    for skill, object_id, slot_id in signature:
        name = OBJECTS.get(cls_of(object_id), {}).get("display_name") if object_id else None
        if name and skill == "hand_over":
            actions.append(f"{name} 전달")
        elif name and skill == "pick_place":
            actions.append(f"{slot_id}에 {name} 놓기")
        elif skill == "optimize_layout":
            actions.append("작업대 정리")
        else:
            return "인식 결과가 달라요. 요청 전체를 다시 말씀해 주세요."
    description = ", ".join(actions)
    return f"혹시 ‘{description}’ 요청인가요? 원하신 동작을 다시 말씀해 주세요."


def handle_speech(utterance, world, engine=None, *, alternatives=(), require_agreement=False, layout="user"):
    """주 인식 결과만 실행 후보가 된다. 보조 결과는 확인 질문에만 사용한다."""
    if blocked(world):
        return handle(utterance, world, engine, "hybrid", layout)
    if not utterance.strip():
        gate, ask = _clarification("음성을 듣지 못했어요. 다시 말씀해 주세요.")
        return gate, ask, "speech-check", 0.0, 0
    if _looks_repeated(utterance):
        gate, ask = _clarification("같은 말이 반복해서 들렸어요. 한 번만 다시 말씀해 주세요.")
        return gate, ask, "speech-check", 0.0, 0
    parsed = lp.parse_utterance(utterance)
    explicitly_blocked = lp.DANGER.search(utterance) or parsed["prohibit"] or lp.UNSUPPORTED_ACTION.search(utterance)
    if not parsed["verbs"] and not explicitly_blocked:
        message = "어떤 동작을 할까요?" if parsed["objects"] else "물건과 동작을 다시 말씀해 주세요."
        gate, ask = _clarification(message)
        return gate, ask, "speech-check", 0.0, 0

    has_target = any(parsed[key] for key in ("objects", "groups", "generic", "demo", "slots"))
    if parsed["verbs"] == {"hand"} and not has_target and not explicitly_blocked:
        primary, plan = _clarification("어떤 물건을 건네드릴까요?")
        route, ttft, tokens = "speech-check", 0.0, 0
    else:
        primary, plan, route, ttft, tokens = handle(utterance, world, engine, "hybrid", layout)
    if primary is None:
        primary, plan = _clarification("어떤 물건을 어떻게 할지 다시 말씀해 주세요.")
    if primary.verdict == "REJECT":
        return primary, plan, route, ttft, tokens
    if primary.verdict == "OK":
        signature = _signature(primary)
        if len(signature) == 1 and signature[0][0] == "pick_place":
            names = [lp.KOREAN_LETTERS.get(part.lower(), part.lower())
                     for part in EXPLICIT_PIECE.findall(utterance)]
            if len(names) > len(set(names)):
                gate, ask = _clarification("같은 조각 이름이 반복됐어요. 놓을 조각과 칸을 다시 말씀해 주세요.")
                return gate, ask, route + "→speech-check", ttft, tokens

    signatures = set()
    protected = False
    nearby = []
    repaired_slots = []
    if primary.verdict == "ASK" and not parsed["objects"] and not parsed["prohibit"]:
        nearby = list(_similar_piece_utterances(utterance))
    if primary.verdict == "ASK" and parsed["objects"] and "place" in parsed["verbs"] and not parsed["slots"]:
        if len(matches := list(SLOT_WITH_LETTER_O.finditer(utterance))) == 1:
            match = matches[0]
            repaired_slots.append(utterance[:match.start()] + match[1].upper() + "5" + utterance[match.end():])
    candidates = (*alternatives, *nearby, *repaired_slots)
    for alternative in dict.fromkeys(candidates):
        if alternative == utterance and not require_agreement:
            continue
        if not alternative.strip() or _looks_repeated(alternative):
            continue
        if (lp.DANGER.search(alternative) or lp.PROHIBIT.search(alternative)
                or lp.UNSUPPORTED_ACTION.search(alternative)):
            protected = True
            continue
        candidate, _, _, _, _ = handle(alternative, world, mode="rule")
        if candidate is not None and candidate.verdict == "OK":
            signatures.add(_signature(candidate))

    if primary.verdict == "OK":
        signature = _signature(primary)
        if require_agreement and signature not in signatures:
            protected = True
        signatures.discard(signature)
    else:
        if primary.reason_code or parsed["prohibit"] or parsed["choose_unclear"]:
            return primary, plan, route, ttft, tokens
        if parsed["groups"] and not nearby:
            return primary, plan, route, ttft, tokens
        if parsed["slots"] and not (parsed["objects"] or parsed["generic"] or nearby):
            return primary, plan, route, ttft, tokens

    if not protected and not signatures:
        return primary, plan, route, ttft, tokens
    question = "인식 결과가 달라요. 요청 전체를 다시 말씀해 주세요."
    if not protected and primary.verdict == "ASK" and len(signatures) == 1:
        question = _question(next(iter(signatures)))
    gate, ask = _clarification(question)
    return gate, ask, route + "→speech-check", ttft, tokens


def _clarification(question):
    ask = lp._plan("ask", "음성 확인", question=question)
    return GateDecision("ASK", None, question), ask
