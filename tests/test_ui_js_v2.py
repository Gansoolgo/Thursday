"""한방 v2 화면 JS 동작 시험 — Codex 리뷰(PR #197) 지적 재현 (F2 · F3 · F4 · F5 · F20).

브라우저 대신 node 와 아주 작은 DOM 대역(tests/js/dom_stub.cjs)으로 화면 파일을 그대로 돌린다.
node 가 없는 PC 에서는 건너뛴다 (그때는 test_server_v2 의 구조 시험만 돈다).
고치기 전 코드에서 실패하는 것을 먼저 확인하고 고쳤다.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "ui" / "v2" / "static"
STUB = Path(__file__).resolve().parent / "js" / "dom_stub.cjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node 가 없어 화면 JS 동작 시험을 건너뜀")


def run_js(body: str) -> dict:
    """body 는 async 함수 몸통. 마지막에 out(값) 으로 결과를 돌려준다."""
    src = (
        f"const S = require({json.dumps(str(STUB))});\n"
        f"const STATIC = {json.dumps(str(STATIC))};\n"
        "const out = (v) => { process.stdout.write(JSON.stringify(v)); process.exit(0); };\n"
        f"(async () => {{\n{body}\n}})().catch((e) => {{ console.error(e); process.exit(1); }});\n"
    )
    r = subprocess.run(
        [NODE, "-e", src],
        capture_output=True,
        text=True,
        # node 출력은 UTF-8. Windows 기본(cp949 등)으로 풀면 stdout 이 None 이 된다
        encoding="utf-8",
        timeout=30,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# ---------------- 손짓 (hand.js) ----------------
HAND_PAGE = """
const { doc, win } = S.makeDom({ width: 1000, height: 1000 });
const subs = [];
const HB = { onState: (fn) => subs.push(fn) };
const push = (g) => subs.forEach((fn) => fn({ gesture: { present: true, pinch: false, ...g } }));
// 화면 픽셀 → 0~1 (창 1000×1000)
const at = (px, py, seq, cx = px, cy = py) =>
  ({ x: px / 1000, y: py / 1000, click_seq: seq, click_x: cx / 1000, click_y: cy / 1000 });
const top = S.el(doc, "header");
const stop = S.el(doc, "button", { id: "stop-btn", rect: [0, 0, 100, 50] }, top);
const estop = S.el(doc, "div", { id: "banner-estop" });
const release = S.el(doc, "button", { id: "release-btn", rect: [200, 0, 300, 50] }, estop);
const form = S.el(doc, "form", { id: "text-form" });
const input = S.el(doc, "input", { id: "text-input", type: "text" }, form);
const send = S.el(doc, "button", { type: "submit", rect: [0, 100, 100, 150] }, form);
const a = S.el(doc, "button", { id: "a", rect: [0, 300, 100, 350] });
const b = S.el(doc, "button", { id: "b", rect: [500, 500, 600, 550] });
const under = S.el(doc, "button", { id: "under", rect: [400, 700, 600, 750] });
const modal = S.el(doc, "div",
  { id: "confirm-modal", class: "modal", role: "alertdialog", hidden: true });
const yes = S.el(doc, "button", { id: "confirm-yes", rect: [400, 700, 600, 750] }, modal);
S.load(`${STATIC}/hand.js`, { doc, win }, { HB });
"""


def test_hand_can_press_stop():
    r = run_js(HAND_PAGE + "push(at(50, 25, 0)); push(at(50, 25, 1)); out({ stop: stop.clicks });")
    assert r["stop"] == 1  # ■ 정지는 손짓으로도 눌린다


def test_hand_cannot_press_release():
    """F2: 정지 풀기는 사람이 마우스 · 터치로만. 손 인식 오탐으로 풀리지 않는다."""
    r = run_js(
        HAND_PAGE
        + "push(at(250, 25, 0)); push(at(250, 25, 1)); push(at(250, 25, 2));"
        + "out({ release: release.clicks, hover: release.classList.contains('hand-hover') });"
    )
    assert r == {"release": 0, "hover": False}


def test_hand_cannot_press_text_send():
    """F3: 글자 칸 보내기는 계획 승인("응")이 될 수 있으므로 손짓 대상이 아니다."""
    r = run_js(
        HAND_PAGE + "push(at(50, 125, 0)); push(at(50, 125, 1)); out({ send: send.clicks });"
    )
    assert r["send"] == 0


def test_hand_clicks_where_the_pinch_happened_not_where_the_hand_is_now():
    """F4: 집은 뒤 손을 옮겨도 집은 자리(click_x · click_y)의 버튼이 눌린다."""
    r = run_js(
        HAND_PAGE
        + "push(at(50, 325, 0));"  # a 위
        + "push(at(550, 525, 1, 50, 325));"  # 집기는 a 위에서, 지금 손은 b 위
        + "out({ a: a.clicks, b: b.clicks });"
    )
    assert r == {"a": 1, "b": 0}


def test_hand_does_not_press_a_window_that_opened_after_the_pinch():
    """F4: 집은 사이에 새로 뜬 확인 창(토크 끄기)의 버튼은 누르지 않는다.

    창이 뜬 것을 본 뒤 다시 집으면 눌린다.
    """
    r = run_js(
        HAND_PAGE
        + "push(at(500, 725, 0));"  # 창이 없을 때 under 위
        + "modal.hidden = false;"  # 그 사이 확인 창이 뜸
        + "push(at(500, 725, 1));"
        + "const first = { yes: yes.clicks, under: under.clicks };"
        + "push(at(500, 725, 2));"  # 창이 뜬 것을 본 뒤 다시 집음
        + "out({ first, yes: yes.clicks, under: under.clicks });"
    )
    assert r["first"] == {"yes": 0, "under": 0}
    assert r["yes"] == 1 and r["under"] == 0


def test_hand_does_not_click_on_first_sight_of_a_counter():
    r = run_js(HAND_PAGE + "push(at(50, 325, 7)); out({ a: a.clicks });")
    assert r["a"] == 0


# ---------------- ■ 정지 HTTP 길 (app.js) ----------------
APP_PAGE = """
const { doc, win } = S.makeDom();
const stopBtn = S.el(doc, "button", { id: "stop-btn" });
const failBanner = S.el(doc, "div", { id: "banner-stopfail", hidden: true });
const failList = S.el(doc, "span", { id: "stopfail-list" }, failBanner);
const note = S.el(doc, "div", { id: "banner-note", hidden: true });
class WS { constructor() { this.readyState = 0; } send() {} close() {} }  // 열리지 않는 연결
WS.OPEN = 1;
let posted = 0;
const fetch = async (url, opt) => { posted += 1; return { json: async () => RESPONSE }; };
const ctx = S.load(`${STATIC}/app.js`, { doc, win }, {
  WebSocket: WS, fetch,
  location: { hash: "", protocol: "http:", host: "127.0.0.1:8502" },
  history: { replaceState() {} },
});
"""


def test_http_stop_failure_per_arm_is_shown_right_away():
    """F5: WebSocket 이 끊겨 HTTP 로 정지했을 때 팔별 실패를 바로 보인다 (멀티탭 안내)."""
    r = run_js(
        'const RESPONSE = { ok: true, failed: { follower_a: "OSError: 끊김" } };\n'
        + APP_PAGE
        + "await ctx.window.HB.stop();"
        + "out({ posted, banner: !failBanner.hidden, list: failList.textContent,"
        + "  note: note.hidden ? '' : note.textContent });"
    )
    assert r["posted"] == 1 and r["banner"] is True
    assert "follower_a" in r["list"]
    assert "follower_a" in r["note"] and "멀티탭" in r["note"]


def test_http_stop_success_shows_no_failure():
    r = run_js(
        "const RESPONSE = { ok: true, failed: {} };\n"
        + APP_PAGE
        + "await ctx.window.HB.stop();"
        + "out({ banner: !failBanner.hidden, note: !note.hidden });"
    )
    assert r == {"banner": False, "note": False}


# ---------------- Pico 칸 (settings.js) ----------------
PICO = """
const { doc, win } = S.makeDom();
const card = S.el(doc, "div", { id: "pico-card" });
const $ = (sel) => doc.querySelector(sel);
const document = doc;
const vm = require("vm");
const f = `${STATIC}/settings.js`;
const src = ["el", "chip", "renderPico"].map((n) => S.extractFunction(f, n)).join("\\n");
const ctx = vm.createContext({ document: doc, $ });
vm.runInContext(src, ctx);
const show = (p) => { ctx.renderPico(p); const c = card.children[0];
  return [c.textContent, c.dataset.state, card.children.slice(1).map((x) => x.textContent)]; };
"""


def test_pico_disconnected_shows_cut_even_if_last_state_was_stop():
    """F20: 끊긴 Pico 의 마지막 STOP 보다 끊김을 먼저 보인다 (지금 정지인지 알 수 없다)."""
    r = run_js(
        PICO
        + "out({ cut: show({ connected: false, state: 'STOP', reasons: ['button'], port: 'COM5' }),"
        + "  live: show({ connected: true, state: 'STOP', reasons: ['button'], port: 'COM5' }),"
        + "  ok: show({ connected: true, state: 'RUN', reasons: [] }) });"
    )
    assert r["cut"][:2] == ["끊김", "off"]
    assert any("마지막" in t for t in r["cut"][2])  # 마지막으로 본 상태는 참고로만
    assert r["live"][:2] == ["정지 중", "stop"] and "이유: button" in r["live"][2]
    assert r["ok"][:2] == ["연결됨", "on"]
