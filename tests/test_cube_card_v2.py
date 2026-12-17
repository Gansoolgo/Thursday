"""한방 v2 화면 「소마 큐브」 카드 — PR-B (#235).

상태 소식 snapshot["cube"] (app/ui/v2/cube.py 가 만든 것) 을 받아 운영 탭 카드에 보인다:
상태 · 놓은 순서 · 이어지는 해답 수 · 다음 조각 후보 · 물을 것 · 최근 판단, 그리고 3D 큐브 그림.
그림은 canvas 2D. 놓인 조각은 불투명, 다음 자리는 어두운 조각 색 + 조각 색 점선 테두리 (12/17).

node 와 DOM 대역(tests/js/dom_stub.cjs)으로 cube.js 를 그대로 돌린다. node 가 없으면 건너뛴다.
"""

from __future__ import annotations

import json
import re

import pytest
from test_ui_js_v2 import NODE, ROOT, STATIC, run_js

from app.core import soma
from app.ui.v2 import cube

needs_node = pytest.mark.skipif(NODE is None, reason="node 가 없어 화면 JS 동작 시험을 건너뜀")
HEX = re.compile(r"^#[0-9a-f]{6}$")


def sample(k: int, **over) -> dict:
    """가짜 장비 보고에서 k 조각 놓인 때의 snapshot["cube"]."""
    clock = [0.0]
    s = cube.SampleCube(period_s=1.0, wall=lambda: clock[0])
    clock[0] = k + 0.5
    st = s.status()
    st.update(over)
    return st


PAGE = """
const { doc, win } = S.makeDom();
const subs = [];
const HB = { onState: (fn) => subs.push(fn) };
const card = S.el(doc, "div", { id: "cube-card", class: "card" });
const canvas = S.el(doc, "canvas", { id: "cube-view" }, card);
const fills = [];
const ctx = new Proxy({}, {
  get: (t, k) => (k in t ? t[k] : () => {}),
  set: (t, k, v) => { t[k] = v; if (k === "fillStyle") fills.push(v); return true; },
});
canvas.getContext = () => ctx;
canvas.clientWidth = 300; canvas.clientHeight = 220;
const ids = ["cube-status", "cube-order", "cube-ways", "cube-next", "cube-ask", "cube-ask-text",
  "cube-reason", "cube-log"];
const E = {};
for (const id of ids) E[id] = S.el(doc, id.endsWith("next") || id.endsWith("log") ? "ol" : "p",
  { id }, card);
S.load(`${STATIC}/cube.js`, { doc, win }, { HB });
const push = (c) => subs.forEach((fn) => fn({ cube: c }));
const texts = (e) => e.children.map((c) => c.textContent);
const view = () => ({
  status: E["cube-status"].textContent, order: E["cube-order"].textContent,
  ways: E["cube-ways"].textContent, next: texts(E["cube-next"]),
  ask: E["cube-ask"].hidden ? null : E["cube-ask-text"].textContent,
  reason: E["cube-reason"].hidden ? null : E["cube-reason"].textContent,
  log: texts(E["cube-log"]), fills, alpha: "globalAlpha" in ctx ? ctx.globalAlpha : null,
});
"""


def show(c) -> dict:
    return run_js(PAGE + f"push({json.dumps(c)}); out(view());")


@needs_node
def test_card_shows_order_ways_and_next():
    """놓은 순서 · 해답 수 · 다음 후보 (조각 · 해답 수) 를 글로 보인다."""
    c = sample(2)
    v = show(c)
    letters = c["report"]["order"]
    assert all(p in v["order"] for p in letters)
    assert v["ways"] == f"남은 해답 {c['report']['ways_left']}가지"
    assert len(v["next"]) == len(c["next"]) and c["next"][0]["piece"] in v["next"][0]
    assert v["next"] == [f"{m['piece']} · {m['ways']}가지" for m in c["next"]]
    assert v["log"] and v["ask"] is None


@needs_node
@pytest.mark.parametrize(
    "status, word", [("hand", "기다"), ("reading", "읽"), ("done", "다 맞"), ("dead_end", "해답")]
)
def test_status_words(status, word):
    c = sample(2)
    c["report"]["status"] = status
    assert word in show(c)["status"]


@needs_node
def test_question_is_shown_only_when_asked():
    """판독기가 물을 것(ambiguous)이 있으면 그 말을 보이고, 없으면 숨긴다."""
    c = sample(3)
    assert c["report"]["ambiguous"], "가짜 보고 3조각째에는 질문이 하나 있다"
    assert show(c)["ask"] == c["report"]["ambiguous"][-1]["say"]
    assert show(sample(4))["ask"] is None


@needs_node
def test_off_shows_reason():
    """판독이 꺼졌으면(보정 없음) 이유를 보이고 큐브 글은 비운다."""
    v = show(
        {
            "on": False,
            "reason": "config/cube_live.yaml 에 경로를 넣어 주세요",
            "age_s": None,
            "report": None,
            "next": [],
            "log": [],
        }
    )
    assert "꺼" in v["status"] and "cube_live.yaml" in v["reason"]
    assert v["next"] == [] and v["fills"] == []


@needs_node
def test_only_show_the_delivery_target():
    c = sample(2)
    c["target"] = "soma_" + c["next"][-1]["piece"].lower()
    assert show(c)["next"] == [show(sample(2))["next"][-1]]
    c["uncertain"] = True
    assert show(c)["next"] == []
    assert show(sample(3))["next"] == []


@needs_node
def test_not_connected():
    """두뇌에 판독기가 없으면(cube None) 연결 안 됨이라고만."""
    assert "연결" in show(None)["status"]


@needs_node
def test_next_spot_is_see_through_with_piece_color_edge():
    """놓인 조각은 불투명. 다음 자리도 불투명(어두운 조각 색)이고 테두리를 조각 색으로 (12/17)."""
    c = sample(2)
    r = run_js(
        PAGE
        + f"const c = {json.dumps(c)};"
        + "push(c); const f = win.HBCube.faces(c.report.pieces, c.next[0]);"
        + "out({ view: view(), faces: f, base: win.HBCube.color(c.next[0].piece) });"
    )
    v, faces = r["view"], r["faces"]
    assert v["fills"] and all(HEX.match(x) for x in v["fills"])
    assert v["alpha"] in (None, 1)  # 다 그린 뒤에는 불투명으로 돌아옴
    nxt = [f for f in faces if f["next"]]
    placed = [f for f in faces if not f["next"]]
    n_cells = sum(len(cs) for cs in c["report"]["pieces"].values())
    assert len({tuple(f["cell"]) for f in placed}) == n_cells
    assert len({tuple(f["cell"]) for f in nxt}) == len(c["next"][0]["cells"])

    assert all(f["edge"] == r["base"] for f in nxt)  # 테두리 = 조각 색
    assert all(f["edge"] != r["base"] for f in placed)  # 놓인 조각은 검은 테두리
    assert [f["color"] for f in nxt if f["face"] == "top"] == [r["base"]] * len(
        c["next"][0]["cells"]
    )


@needs_node
def test_next_piece_panel_shows_only_the_next_piece_with_its_name():
    """옆 「다음 조각」 칸: 다음 조각 이름 · 색 글, 조각 색 테두리. 없으면 숨김 (12/17)."""
    c = sample(2)
    extra = """
const box = S.el(doc, "div", { id: "cube-piece" }, card);
const name = S.el(doc, "p", { id: "cube-piece-name" }, box);
const pv = S.el(doc, "canvas", { id: "cube-piece-view" }, box);
pv.getContext = () => ctx; pv.clientWidth = 120; pv.clientHeight = 120;
"""
    r = run_js(
        PAGE.replace("S.load(", extra + "S.load(")
        + f"const c = {json.dumps(c)}; push(c);"
        + "const a = { hidden: box.hidden, name: name.textContent, border: box.style.borderColor,"
        + " base: win.HBCube.color(c.next[0].piece) };"
        + "push({ ...c, next: [] }); out({ a, hidden: box.hidden });"
    )
    a, letter = r["a"], c["next"][0]["piece"]
    assert a["hidden"] is False and a["name"].startswith(letter + " (") and a["border"] == a["base"]
    assert r["hidden"] is True


@needs_node
def test_faces_are_drawn_back_to_front():
    """뒤(먼) 칸부터 앞 칸 순서로 그린다 (투명 없이 가려진 면이 덮이도록)."""
    sol = soma.solutions()[0]
    pieces = {p: sorted(map(list, c)) for p, c in sol.items()}
    r = run_js(PAGE + f"out(win.HBCube.faces({json.dumps(pieces)}, null));")
    keys = [(x + y, z) for x, y, z in (f["cell"] for f in r)]
    assert keys == sorted(keys) and len({tuple(f["cell"]) for f in r}) == 27


def test_page_has_card_and_script():
    """운영 탭 카메라 옆에 카드, cube.js 를 불러온다. 글은 textContent 로만.

    로봇이 묻는 칸은 카메라 · 큐브보다 위다 (말로만 대답하는 질문이라 화면 밖에 있으면 놓친다).
    운영 탭 재배치에서 묻는 칸이 오른쪽 열에서 맨 위 「지금 하는 일」 안으로 옮겨졌다.
    """
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    now = html.index('id="now-card"')
    grid = html.index('class="ops-grid"')
    assert now < html.index('id="doing"') < grid and now < html.index('id="ops-ask"') < grid
    assert html.index('class="ops-right"') < html.index('id="cube-card"')
    for i in ("cube-view", "cube-status", "cube-order", "cube-ways", "cube-next", "cube-ask"):
        assert f'id="{i}"' in html
    assert '<script src="/static/cube.js" defer></script>' in html
    src = (STATIC / "cube.js").read_text(encoding="utf-8")
    assert "innerHTML" not in src and "rgba(" not in src
    assert (ROOT / "app" / "ui" / "v2" / "static" / "style.css").read_text(encoding="utf-8").count(
        "#cube-"
    ) >= 1


@needs_node
def test_shifted_t_and_p_fit_without_moving_camera_cells():
    """사진의 T와 P. 카메라용 y=3을 보존하고 그림에서만 둘 다 한 칸 옮긴다."""
    t = [[0, 1, 0], [1, 1, 0], [2, 1, 0], [1, 2, 0]]
    move = cube.next_moves({"soma_t": frozenset(map(tuple, t))})[0]
    assert move["piece"] == "P" and move["ways"] == 93
    assert max(c[1] for c in move["cells"]) == 3
    result = run_js(
        PAGE
        + f"const t={json.dumps(t)}, p={json.dumps(move)};"
        + "out([win.HBCube.faces({soma_t:t},p),t,p]);"
    )
    faces, original, proposal = result
    assert original == t and proposal == move
    for letter, cells in [("T", t), ("P", move["cells"])]:
        got = frozenset(tuple(f["cell"]) for f in faces if f["piece"] == letter)
        assert got == {(x, y - 1, z) for x, y, z in cells}
        assert got in soma.placements("soma_" + letter.lower())
    assert len({tuple(f["cell"]) for f in faces}) == 8


def test_all_complete_layouts_can_be_stacked():
    """받침이 있는 조각을 먼저 놓아도 다른 조각의 받침은 줄지 않는다."""
    for sol in soma.solutions():
        filled = set()
        while filled != soma.CUBE:
            ready = [c for c in sol.values() if not c & filled and soma.supported(c, filled)]
            assert ready
            filled.update(*ready)
