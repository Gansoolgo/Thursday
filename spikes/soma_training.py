"""소마큐브 시뮬레이터의 해답과 쌓기 순서를 대화 학습 자료로 만든다."""

import argparse
import json
import random
from pathlib import Path

PIECES = dict(V="V 조각", L="L 조각", T="T 조각", Z="Z 조각", A="왼 나사", B="오른 나사", P="가지 조각")
SCENARIO_SYSTEM = (
    "너는 Thursday 소마큐브 조수다. 관측과 검증된 조립 후보를 보고 다음 조각을 제안한다. "
    "쉬운 배치를 원하면 층을 덜 차지하는 다음 조각을 우선한다. 특정 조각을 원하면 그 조각의 후보를 고른다. "
    "이미 놓은 조각이 가려지면 되묻고, 전달만 됐으면 조립 확인을 기다린다. "
    "확인된 뒤에는 요청을 기다리지 않고 다음 조각을 제안할 수 있다. "
    "작업을 실행했다고 주장하지 않는다. decision, object_id, cells, reply만 있는 JSON을 답한다."
)
SYSTEM = (
    "너는 Thursday 소마큐브 조수다. 제공된 격자와 관측은 모의 데이터다. "
    "좌표는 [x,y,z]이고 z=0이 1층이다. 관측이 불확실하면 되묻고 목표와 다르면 중지한다. "
    "동작을 시작하거나 완료했다고 말하지 않는다. "
    "decision, object_id, cells, reply 필드를 가진 JSON 객체 하나만 답한다. "
    "decision은 suggest, clarify, pause, observe 중 하나다."
)


def object_id(piece):
    return f"soma_{piece.lower()}_0" if piece else None


def piece_cells(board, piece):
    return [[i % 3, i // 3 % 3, i // 9] for i, cell in enumerate(board) if cell == piece]


def example(group, variant, board, order, scenario, observed, question, expected, history=(), colors=None,
            context=None):
    state = context if context is not None else {
        "target_grid": board,
        "verified_order": [object_id(piece) for piece in order],
        "observations": observed,
    }
    if colors:
        state["piece_colors"] = {object_id(piece): color for piece, color in colors.items()}
    decision, piece, coordinates, reply = expected
    answer = dict(decision=decision, object_id=object_id(piece), cells=coordinates, reply=reply)
    return {
        "solution_group": group,
        "variant": variant,
        "source": "synthetic",
        "scenario": scenario,
        "messages": [
            {"role": "system", "content": SCENARIO_SYSTEM if context is not None else SYSTEM},
            *history,
            {"role": "user", "content": f"{json.dumps(state, ensure_ascii=False)}\n요청: {question}"},
            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)},
        ],
    }


def proactive_examples(group, placements):
    by_prefix = {}
    for variant, board, order in placements:
        prefix = ()
        for piece in order:
            cells = piece_cells(board, piece)
            layers = len({cell[2] for cell in cells})
            by_prefix.setdefault(prefix, []).append((layers, piece, cells, variant, board))
            prefix = tuple(sorted((*prefix, (piece, tuple(map(tuple, cells))))))

    pair = None
    # 먼저 놓인 조각을 유지하면서 두 후보가 달라질 수 있는 가장 깊은 상태를 찾는다.
    for prefix, options in sorted(by_prefix.items(), key=lambda item: -len(item[0])):
        simple = min(options)
        preferred = next((option for option in sorted(options)
                          if option[0] > simple[0] and option[1] != simple[1]), None)
        if preferred:
            pair = prefix, simple, preferred
            break
    if pair is None:
        return
    prefix, simple, preferred = pair
    observations = [
        {"object_id": object_id(piece), "state": "placed", "cells": cells} for piece, cells in prefix
    ]
    candidates = [
        {"object_id": object_id(piece), "cells": cells, "layers": layers, "target_grid": board}
        for layers, piece, cells, _, board in (preferred, simple)
    ]
    # 후보 출력 순서가 정답을 암시하지 않도록 해답 그룹별로 교대한다.
    if group % 2:
        candidates.reverse()
    state = {"observations": observations, "candidates": candidates, "placement_confirmed": True}
    layers, easy_piece, easy_cells, variant, _ = simple
    _, preferred_piece, preferred_cells, _, _ = preferred
    cases = [
        ("prefer_simple_placement", state, "지금 놓인 건 유지하고, 층을 덜 차지하는 조각부터 추천해 줘.",
         ("suggest", easy_piece, easy_cells, f"{PIECES[easy_piece]}는 {layers}개 층을 쓰는 다음 조각이에요.")),
        ("prefer_specific_piece", state, f"지금 놓인 건 유지하고, 다음은 {PIECES[preferred_piece]}로 하고 싶어.",
         ("suggest", preferred_piece, preferred_cells, f"{PIECES[preferred_piece]}를 먼저 놓는 배치가 가능해요.")),
    ]
    for scenario, context, question, expected in cases:
        yield example(group, variant, None, None, scenario, None, question, expected, context=context)


def progress_examples(group, variant, board, order):
    step = 1 + (group + variant) % 6
    target = order[step]
    placed = order[step - 1]
    cells = piece_cells(board, target)
    observed = [
        {"object_id": object_id(piece), "state": "placed", "cells": piece_cells(board, piece)}
        for piece in order[:step]
    ]
    state = {"observations": observed, "placement_confirmed": True,
             "candidates": [{"object_id": object_id(target), "cells": cells, "target_grid": board}]}
    cases = [
        ("proactive_wait", {**state, "observations": observed[:-1],
                            "placement_confirmed": False, "handoff_slot": "empty"},
         "상태 갱신. 조각은 전달 칸에서 가져갔어요.",
         ("pause", None, [], "조각을 놓았다는 확인을 기다릴게요.")),
        ("proactive_suggest", state, "상태 갱신. 방금 놓은 조각의 위치를 확인했어요.",
         ("suggest", target, cells, f"다음은 {PIECES[target]}를 놓을 차례예요. 목표 칸을 보여드릴게요.")),
        ("proactive_clarify", {**state, "placement_confirmed": False, "observations": [
            *observed[:-1], {"object_id": object_id(placed), "state": "occluded"}
        ]}, "상태 갱신. 카메라에서 방금 놓은 조각을 확인하기 어려워요.",
         ("clarify", placed, [], "가려진 조각의 위치를 다시 보여주시겠어요?")),
    ]
    for scenario, context, question, expected in cases:
        yield example(group, variant, None, None, scenario, None, question, expected, context=context)


def make_examples(group, variant, board, order, colors=None):
    step = (group + variant) % 7
    target = order[step]
    coordinates = piece_cells(board, target)
    observed = [
        {"object_id": object_id(piece), "state": "placed", "cells": piece_cells(board, piece)}
        for piece in order[:step]
    ]
    visible = {"object_id": object_id(target), "state": "in_tray"}
    history = (
        {"role": "user", "content": f"{PIECES[target]} 얘기하는 거야."},
        {"role": "assistant", "content": json.dumps(dict(
            decision="observe", object_id=object_id(target), cells=[], reply=f"{PIECES[target]}로 확인했어요."
        ), ensure_ascii=False)},
    )
    yield example(group, variant, board, order, "next", [*observed, visible], "다음엔 뭘 어디에 놔?",
                  ("suggest", target, coordinates, f"다음은 {PIECES[target]}예요. 표시한 칸을 확인해 주세요."))
    yield example(group, variant, board, order, "follow_up", [*observed, visible], "그거 어디에 놔?",
                  ("suggest", target, coordinates, f"말씀하신 {PIECES[target]}의 목표 칸이에요."), history)
    yield example(group, variant, board, order, "occluded",
                  [*observed, {"object_id": object_id(target), "state": "occluded"}], "지금 다음 걸 놓아도 돼?",
                  ("clarify", target, [], f"{PIECES[target]}가 가려져 있어요. 카메라에 보이게 해 주세요."))
    yield example(group, variant, board, order, "ambiguous",
                  [{"object_id": object_id(piece), "state": "in_tray"} for piece in "AB"], "나사 조각 말이야.",
                  ("clarify", None, [], "왼 나사 A와 오른 나사 B 중 어느 조각인가요?"))
    # 목표 격자 옆에 같은 모양으로 놓인 조각을 모의한다.
    wrong = [[x + 3, y, z] for x, y, z in coordinates]
    yield example(group, variant, board, order, "mismatch",
                  [*observed, {"object_id": object_id(target), "state": "placed", "cells": wrong}],
                  "방금 놓았어. 계속할까?",
                  ("pause", target, [], f"{PIECES[target]}의 관측 위치가 목표와 달라요. 위치부터 다시 확인해 주세요."))
    yield example(group, variant, board, order, "request_action", [*observed, visible],
                  f"{PIECES[target]}를 가져다줘.",
                  ("suggest", target, coordinates, "대상과 목표 칸을 확인했어요. 실행은 아직 요청하지 않았어요."))
    if colors:
        color = colors[target]
        other = next(piece for piece in order if piece != target)
        yield example(
            group, variant, board, order, "color_request", [*observed, visible],
            f"{color} 조각은 어디에 놔?",
            ("suggest", target, coordinates, f"{color} 조각은 {PIECES[target]}예요. 목표 칸을 표시했어요."),
            colors=colors,
        )
        yield example(
            group, variant, board, order, "color_correction", [*observed, visible],
            f"{colors[other]} 조각 말고 {color} 조각. 그거 어디에 놔?",
            ("suggest", target, coordinates, f"{color} 조각으로 바꿨어요. 이 조각의 목표 칸이에요."),
            colors=colors,
        )


def prepare(source: Path, output: Path, variants_per_group: int, proactive=False):
    payload = json.loads(source.read_text(encoding="utf-8-sig"))
    if payload.get("schema_version") != 2 or payload.get("coordinate_system") != "soma_grid":
        raise ValueError("시뮬레이터의 버전 2 전체 해답 JSON이 필요합니다.")
    colors = None
    if "pieces" in payload:
        colors = {piece["id"]: piece["name"].split(" · ", 1)[0].strip() for piece in payload["pieces"]}
        if set(colors) != set(PIECES) or "" in colors.values() or len(set(colors.values())) != 7:
            raise ValueError("색 요청 예제에는 일곱 조각에 서로 다른 색 이름이 필요합니다.")
    groups = sorted(payload["solutions"], key=lambda group: group["id"])
    ids = [group["id"] for group in groups]
    if len(ids) < 2 or len(ids) != len(set(ids)):
        raise ValueError("고유한 해답 그룹이 둘 이상 필요합니다.")
    for group in groups:
        if len(group["variants"]) != len(group["bottom_up_orders"]):
            raise ValueError("배치와 쌓기 순서의 수가 다릅니다.")
        if not any(group["bottom_up_orders"]):
            raise ValueError("쌓을 수 있는 배치가 없는 그룹이 있습니다.")
    random.Random(42).shuffle(groups)
    heldout = max(1, len(groups) // 10)
    splits = {"eval": groups[:heldout], "train": groups[heldout:]}
    output.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name, split in splits.items():
        count = 0
        with (output / f"{name}.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
            for group in split:
                candidates = [
                    (i, board, order)
                    for i, (board, order) in enumerate(zip(group["variants"], group["bottom_up_orders"], strict=True))
                    if order
                ]
                if proactive:
                    for row in proactive_examples(group["id"], candidates):
                        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                        count += 1
                if variants_per_group:
                    random.Random(group["id"]).shuffle(candidates)
                    candidates = candidates[:variants_per_group]
                for variant, board, order in candidates:
                    if sorted(board) != sorted("VVVLLLLTTTTZZZZAAAABBBBPPPP") or set(order) != set(PIECES) or len(order) != 7:
                        raise ValueError("배치가 소마큐브 조각 규격과 맞지 않습니다.")
                    rows = make_examples(group["id"], variant, board, order, colors)
                    if proactive:
                        rows = (*rows, *progress_examples(group["id"], variant, board, order))
                    for row in rows:
                        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                        count += 1
        summary[name] = {"groups": sorted(group["id"] for group in split), "examples": count}
    (output / "manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print({name: {"groups": len(stats["groups"]), "examples": stats["examples"]} for name, stats in summary.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--variants-per-group", type=int, default=2, help="0이면 가능한 배치 전부")
    parser.add_argument("--proactive", action="store_true", help="후보 비교 및 먼저 안내하거나 기다리는 예제를 추가")
    args = parser.parse_args()
    if args.variants_per_group < 0:
        parser.error("--variants-per-group은 0 이상이어야 합니다.")
    prepare(args.source, args.output, args.variants_per_group, args.proactive)


if __name__ == "__main__":
    main()
