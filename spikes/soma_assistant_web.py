"""한방 웹에서 검증된 소마큐브 다음 수를 안내한다."""

import json
import re
from functools import lru_cache
from math import hypot
from pathlib import Path

import streamlit as st

from spikes.soma_training import PIECES, piece_cells

VOICE_ALIASES = {
    "V": ("빨강", "빨간", "브이", "v"),
    "L": ("주황", "엘", "l"),
    "T": ("노랑", "노란", "티", "t"),
    "Z": ("파랑", "파란", "제트", "z"),
    "A": ("갈색", "왼나사", "왼쪽나사", "a"),
    "B": ("초록", "오른나사", "오른쪽나사", "b"),
    "P": ("보라", "가지조각", "p"),
}
CONFIRMATIONS = {"놓았어요", "놓았어", "놨어요", "놨어", "다놓았어요", "다놨어"}
RESUME = {"안내재개", "계속안내해줘", "계속하자"}
PAUSE = {"잠깐기다려", "기다려", "대기", "안내대기"}


@lru_cache(maxsize=4096)
def supported(cells, feet):
    points = sorted({(x + dx, y + dy) for x, y in feet for dx in (-.5, .5) for dy in (-.5, .5)})
    if not points:
        return False
    cx, cy = (sum(cell[axis] for cell in cells) / len(cells) for axis in (0, 1))

    def turn(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    def half(ordered):
        chain = []
        for point in ordered:
            while len(chain) >= 2 and turn(chain[-2], chain[-1], point) <= 0:
                chain.pop()
            chain.append(point)
        return chain[:-1]

    hull = half(points) + half(reversed(points))
    return all(turn(a, b, (cx, cy)) >= .05 * hypot(b[0] - a[0], b[1] - a[1])
               for a, b in zip(hull, hull[1:] + hull[:1], strict=True))


@lru_cache(maxsize=12000)
def board_positions(board):
    return {piece: tuple(map(tuple, piece_cells(board, piece))) for piece in PIECES}


def fitting_boards(candidates, placed):
    wanted = {piece: tuple(map(tuple, cells)) for piece, cells in placed}
    return ((board, order) for board, order in candidates
            if all(board_positions(board)[piece] == cells for piece, cells in wanted.items()))


@lru_cache(maxsize=32768)
def viable_steps(board, used):
    """이미 놓인 조각의 순서와 무관하게, 끝까지 이어지는 다음 수를 찾는다."""
    positions = board_positions(board)
    remaining = [piece for piece in PIECES if piece not in used]
    if not remaining:
        return ()
    lowest = min(positions[piece][0][2] for piece in remaining)
    occupied = {cell for piece in used for cell in positions[piece]}
    viable = []
    for piece in remaining:
        cells = positions[piece]
        if cells[0][2] != lowest or any(
            (x, y, above) in occupied for x, y, z in cells for above in range(z + 1, 3)
        ):
            continue
        feet = tuple((x, y) for x, y, z in cells if z == 0 or (x, y, z - 1) in occupied)
        if supported(cells, feet) and (len(remaining) == 1 or viable_steps(board, used | {piece})):
            viable.append(piece)
    return tuple(viable)


@lru_cache(maxsize=32768)
def reachable_subset(board, used):
    return not used or any(
        piece in viable_steps(board, used - {piece}) and reachable_subset(board, used - {piece})
        for piece in used
    )


def apply_observation(candidates, placed, piece, cells, offer):
    """관측된 배치가 현재 진행 상태와 양립하는 해답을 찾는다."""
    if not isinstance(cells, list) or any(
        not isinstance(cell, list) or len(cell) != 3 or any(type(value) is not int for value in cell)
        for cell in cells
    ):
        return "관측 좌표는 [x,y,z] 목록으로 입력해 주세요.", None, False
    actual = sorted(cells, key=lambda cell: cell[::-1])
    expected = 3 if piece == "V" else 4
    if len(actual) != expected or len({tuple(cell) for cell in actual}) != expected or any(
        not 0 <= value < 3 for cell in actual for value in cell
    ):
        return f"{PIECES[piece]}의 칸 {expected}개를 0~2 범위에서 중복 없이 알려주세요.", None, False
    used = frozenset(item for item, _ in placed)
    replacing = piece in used
    updated = [(item, actual if item == piece else position) for item, position in placed]
    if not replacing:
        updated.append((piece, actual))
    compatible = [
        (board, order) for board, order in fitting_boards(candidates, updated)
        if (reachable_subset(board, used) if replacing else piece in viable_steps(board, used))
    ]
    if not compatible:
        message = f"{PIECES[piece]}의 관측 위치에서 이어갈 순서를 찾지 못했어요. 다음 단계는 보류할게요."
        if offer and offer[0] == piece:
            return f"{message} 직전 안내에 표시된 칸으로 옮긴 뒤 실제 위치를 알려주세요.", None, False
        return f"{message} 실제로 놓인 위치를 다시 확인해 주세요.", None, False
    placed[:] = updated
    following = recommend(compatible, placed)
    if following is None:
        return "관측과 일치하는 해답으로 7개 조각의 놓기 확인이 끝났어요.", None, True
    prefix_message = "안내와 다른 위치지만 이어갈 해답을 찾았어요." if offer and offer != (piece, actual) else (
        "관측된 위치에서 이어갈 해답을 찾았어요."
    )
    return (
        f"{prefix_message} 다음은 {PIECES[following[0]]} ({following[0]})예요. 표시된 칸을 확인해 주세요.",
        following,
        True,
    )


def request_step(candidates, state, text, offer=None, interpret=None):
    """공유 조립 상태를 사용해 입력을 해석하고 검증된 다음 후보를 고른다."""
    text = re.sub(r"^(thursday|써스데이)(?=$|[\s,.!?])[\s,.!?]*", "", text, flags=re.IGNORECASE)
    compact = re.sub(r"[^가-힣a-z0-9_]", "", text.lower())
    placed = state["placed"]
    if state["waiting"]:
        if compact not in RESUME:
            return "조립 안내가 대기 중이에요. 계속하려면 ‘안내 재개’라고 말해 주세요.", None
        state["waiting"] = False
    if compact in PAUSE:
        state["waiting"] = True
        return "조립 안내를 잠시 멈췄어요. 준비되면 ‘안내 재개’라고 말해 주세요.", offer
    if text.startswith("관측"):
        try:
            _, piece, payload = text.split(maxsplit=2)
            cells = json.loads(payload)
            piece = piece.upper()
            if piece not in PIECES:
                raise ValueError("invalid piece")
        except ValueError:
            state["observation_pending"] = True
            return "‘관측 B [[0,0,0], …]’ 형식으로 조각과 칸을 알려주세요.", None
        message, following, matched = apply_observation(candidates, placed, piece, cells, offer)
        state["observation_pending"] = not matched
        return message, following
    uncertain = ("다른곳", "다른칸", "틀린곳", "잘못놓", "다르게놓", "가려졌", "가려져", "안보여")
    if any(word in compact for word in uncertain):
        state["observation_pending"] = True
        return "다음 단계는 보류할게요. 어느 조각을 어떤 칸에 놓았는지 알려주세요.", None
    if state.get("observation_pending"):
        return "먼저 실제로 놓인 조각과 칸을 알려주세요. 위치가 확인될 때까지 다음 안내는 보류할게요.", None
    if compact in CONFIRMATIONS:
        if not offer:
            return "먼저 어떤 조각을 놓을지 안내받아 주세요.", None
        placed.append(offer)
        offer = None
    if len(placed) == 7:
        return "사람이 조각 7개를 놓았다고 확인했어요.", None
    if compact in CONFIRMATIONS or compact in RESUME:
        wanted = None
    else:
        # 정정 표현의 뒤쪽에서 최종 조각을 찾는다.
        phrase = compact.rsplit("말고", 1)[-1]
        letter = re.search(r"(?<![a-z])([vltzabp])(?![a-z])", text.lower().rsplit("말고", 1)[-1])
        named = {piece for piece, aliases in VOICE_ALIASES.items()
                 if any(alias in phrase for alias in aliases if len(alias) > 1)
                 or f"soma_{piece.lower()}_0" in phrase
                 or (letter and letter[1] == piece.lower())}
        if len(named) > 1 or (not named and "나사" in phrase):
            return "왼나사 A와 오른나사 B 중 어느 조각을 말하나요?" if "나사" in phrase else (
                "어느 조각 하나를 추천할지 말해 주세요."
            ), None
        if any(word in phrase for word in ("놓지마", "하지마", "안놔", "안놨", "안놓", "아직")):
            return "확인할 때까지 다음 조각으로 넘어가지 않을게요.", offer
        if not named and interpret and not any(word in phrase for word in ("그거", "어디")):
            available = [piece for piece in PIECES if recommend(candidates, placed, piece)]
            intent = interpret(text, placed, offer, available)
            if intent == "wait":
                return "확인할 때까지 다음 조각으로 넘어가지 않을게요.", offer
            if intent in available or intent == "recommend":
                # LLM은 조각 선택만 한다. 확인 상태와 위치는 기존 로직에서 관리한다.
                named = {intent} if intent in available else set()
                phrase = "추천"
        if not named and not any(word in phrase for word in ("소마", "다음", "추천", "어디", "그거", "쉬운", "골라")):
            return "조각 이름을 말하거나 다음 조각을 추천해 달라고 해 주세요.", None
        wanted = next(iter(named), None)
        if wanted is None and offer and ("그거" in phrase or "어디" in phrase):
            wanted = offer[0]
    result = recommend(candidates, placed, wanted)
    if result is None:
        return "지금 놓인 조각을 유지하면서 그 조각을 다음에 놓는 순서를 찾지 못했어요.", None
    piece, cells = result
    layers = ", ".join(f"{z+1}층" for z in sorted({cell[2] for cell in cells}))
    return f"다음은 {PIECES[piece]} ({piece})예요. {layers}의 표시된 칸에 놓은 뒤 ‘놓았어요’라고 말해 주세요.", result


@st.cache_data
def load_candidates(source):
    data = json.loads(source)
    if data.get("schema_version") != 2 or data.get("coordinate_system") != "soma_grid":
        raise ValueError("소마큐브 격자 버전 2가 필요합니다.")
    return [
        (board, order)
        for group in data["solutions"]
        for board, order in zip(group["variants"], group.get("balanced_orders", group["bottom_up_orders"]), strict=True)
        if order
    ]


def recommend(candidates, placed, wanted=None):
    step = len(placed)
    choices = {}
    prefix = [piece for piece, _ in placed]
    used = frozenset(prefix)
    for board, order in fitting_boards(candidates, placed):
        if step >= len(order):
            continue
        known = order[step] if list(order[:step]) == prefix else None
        if known and (not wanted or known == wanted):
            options = (known,)
        elif not step:
            # 빈 조립판의 조각별 시작 후보는 미리 계산한 순서에서 찾는다.
            continue
        else:
            options = viable_steps(board, used)
        for piece in options:
            if not wanted or piece == wanted:
                cells = board_positions(board)[piece]
                choices[piece, cells] = list(map(list, cells))
    if not choices:
        return None
    selected = min(choices, key=lambda key: (len({z for _, _, z in key[1]}), key))
    return selected[0], choices[selected]


def assembly_state():
    return st.session_state.setdefault("soma_assistant", {"placed": [], "waiting": False})


def show_layers(placed, result):
    piece, cells = result
    occupied = {tuple(cell): item for item, cells_ in placed for cell in cells_}
    target = {tuple(cell) for cell in cells}
    for z, column in enumerate(st.columns(3)):
        column.write(f"{z+1}층")
        layer = [" ".join(f"[{piece}]" if (x,y,z) in target else f" {occupied.get((x,y,z), '·')} "
                          for x in range(3)) for y in range(3)]
        column.code("\n".join(layer), language=None)


def render(root: Path):
    st.subheader("소마큐브 조립 조수")
    st.caption("검증된 해답을 조회해 다음 조각을 고릅니다. 직접 놓고 확인하면 다음 수를 제안해요.")
    path = root / "outputs" / "soma_training_color" / "source.json"
    if not path.is_file():
        uploaded = st.file_uploader("시뮬레이터 해답 JSON", type="json", key="soma_source")
        if uploaded is None:
            return
        source = uploaded.getvalue()
    else:
        source = path.read_bytes()
    try:
        candidates = load_candidates(source)
    except (KeyError, TypeError, ValueError) as error:
        st.error(f"해답 데이터를 읽을 수 없어요. {error}")
        return
    state = assembly_state()
    restart, pause = st.columns(2)
    if restart.button("처음부터", key="soma_restart"):
        state.update(placed=[], waiting=False, observation_pending=False)
        st.rerun()
    if pause.button("안내 재개" if state["waiting"] else "확인할 때까지 대기", key="soma_wait"):
        state["waiting"] = not state["waiting"]
        st.rerun()
    placed = state["placed"]
    st.progress(len(placed) / 7, text=f"사람이 확인한 조각 {len(placed)} / 7")
    if state.get("observation_pending"):
        st.info("작업 계획 대화에서 실제 조각의 위치를 확인하면 안내를 이어갈 수 있어요.")
        return
    if len(placed) == 7:
        st.success("조각 7개의 놓기 확인이 끝났어요.")
        return
    goal = st.selectbox("다음 조각 선호", [None, *(piece for piece in PIECES
                                                     if piece not in {item[0] for item in placed})],
                        format_func=lambda piece: PIECES[piece] if piece else "한 층부터 놓기 쉬운 후보",
                        key="soma_goal", disabled=state["waiting"])
    if state["waiting"]:
        st.info("놓은 조각이 맞는지 확인해 주세요. 준비되면 안내를 재개할 수 있어요.")
        return
    result = recommend(candidates, placed, goal)
    if result is None:
        st.warning("지금까지 놓은 조각을 유지하면서 그 조각부터 놓는 순서를 찾지 못했어요. 선호를 바꿔 주세요.")
        return
    piece, _ = result
    st.markdown(f"**다음 조각은 {PIECES[piece]} ({piece})예요.**")
    show_layers(placed, result)
    st.caption("대괄호 칸에 이번 조각을 놓으세요. 위에서 내려다본 배치예요.")
    def confirm():
        placed.append(result)
        st.session_state.pop("soma_goal", None)

    st.button("놓았어요", key="soma_confirm", type="primary", on_click=confirm)
