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


# ---------------- 정지 화면 안전 (UI 점검 A, 12/12) ----------------
# 가짜 시계: 1초 누르기를 실제로 기다리지 않고 밀어서 확인한다.
SAFE_PAGE = """
const { doc, win } = S.makeDom();
const stopBtn = S.el(doc, "button", { id: "stop-btn" });
S.el(doc, "span", { id: "stop-label" }, stopBtn);
const sendFail = S.el(doc, "div", { id: "banner-stopsend", hidden: true });
S.el(doc, "span", { id: "stopsend-why" }, sendFail);
const estop = S.el(doc, "div", { id: "banner-estop", hidden: false });
const rel = S.el(doc, "button", { id: "release-btn" }, estop);
const noteBox = S.el(doc, "div", { id: "banner-note", hidden: true });
class WS { constructor() { this.readyState = 0; } send() {} close() {} }
WS.OPEN = 1;
let now = 0;
const timers = [];
const fakeSet = (fn, ms) => { timers.push({ fn, at: now + ms }); return timers.length; };
const fakeClear = (id) => { if (timers[id - 1]) timers[id - 1].dead = true; };
const tick = (ms) => {
  now += ms;
  for (const t of timers) if (!t.dead && !t.done && t.at <= now) { t.done = true; t.fn(); }
};
let posted = 0;
let FAIL = false;
const fetch = async () => {
  posted += 1;
  if (FAIL) throw new Error("끊김");
  return { json: async () => ({ ok: true, failed: {} }) };
};
const ctx = S.load(`${STATIC}/app.js`, { doc, win }, {
  WebSocket: WS, fetch, setTimeout: fakeSet, clearTimeout: fakeClear,
  performance: { now: () => now },
  location: { hash: "", protocol: "http:", host: "127.0.0.1:8502" },
  history: { replaceState() {} },
});
const HB = ctx.window.HB;
const sent = [];
const sentArgs = [];
HB.send = async (op, args) => { sent.push(op); sentArgs.push(args); return { ok: true }; };
const flush = () => new Promise((r) => setImmediate(r));
const press = (key, extra = {}) => doc.dispatchEvent({ type: "keydown", key, ...extra });
"""


def test_stop_send_failure_stays_on_screen_until_a_stop_gets_through():
    """S1: 정지 명령이 서버에 안 갔으면 빨간 줄이 자동으로 사라지지 않는다."""
    r = run_js(
        SAFE_PAGE
        + "FAIL = true; await HB.stop();"
        + "const shown = !sendFail.hidden;"
        + "tick(60000); const after60s = !sendFail.hidden;"  # 한참 뒤에도 그대로
        + "FAIL = false; await HB.stop();"
        + "out({ shown, after60s, goneAfterSuccess: sendFail.hidden, noteShown: !noteBox.hidden });"
    )
    assert r["shown"] is True and r["after60s"] is True
    assert r["goneAfterSuccess"] is True
    assert r["noteShown"] is False  # 파란 정보 줄(자동으로 사라짐)로 알리지 않는다


def test_esc_stops_except_while_composing_hangul():
    """S4: Esc 는 정지다. 한글 조합 중 Esc(조합 취소)와 키 반복은 정지로 보내지 않는다."""
    r = run_js(
        SAFE_PAGE
        + "press('Escape', { isComposing: true }); await flush(); const composing = posted;"
        + "press('Escape', { keyCode: 229 }); await flush(); const ime = posted;"
        + "press('Escape', { repeat: true }); await flush(); const repeat = posted;"
        + "press('a'); await flush(); const other = posted;"
        + "press('Escape'); await flush();"
        + "out({ composing, ime, repeat, other, plain: posted });"
    )
    assert r == {"composing": 0, "ime": 0, "repeat": 0, "other": 0, "plain": 1}


def test_release_needs_a_one_second_hold():
    """S2: 정지 풀기는 1초 누르고 있어야 보내진다. 톡 누르거나 중간에 떼면 풀리지 않는다."""
    r = run_js(
        SAFE_PAGE
        # 톡 (눌렀다 바로 뗌) + 뒤따르는 click
        + "rel.dispatch('pointerdown', { button: 0 }); tick(200);"
        + "rel.dispatch('pointerup'); rel.dispatch('click', { detail: 1 }); tick(2000);"
        + "const tap = sent.length;"
        # 0.5초에서 뗌
        + "rel.dispatch('pointerdown', { button: 0 }); tick(500);"
        + "rel.dispatch('pointerup'); rel.dispatch('click', { detail: 1 }); tick(2000);"
        + "const early = sent.length;"
        # 끝까지 누름
        + "rel.dispatch('pointerdown', { button: 0 }); tick(999); const justBefore = sent.length;"
        + "tick(2); rel.dispatch('pointerup'); rel.dispatch('click', { detail: 1 }); tick(2000);"
        + "out({ tap, early, justBefore, held: sent.slice() });"
    )
    assert r["tap"] == 0 and r["early"] == 0 and r["justBefore"] == 0
    assert r["held"] == ["release"]  # 누르고 있은 한 번만, click 이 또 보내지 않는다


def test_release_by_keyboard_hold_and_not_when_already_released():
    r = run_js(
        SAFE_PAGE
        + "rel.dispatch('keydown', { key: ' ' }); tick(400);"
        + "rel.dispatch('keyup', { key: ' ' }); tick(2000);"
        + "const early = sent.length;"
        + "rel.dispatch('keydown', { key: 'Enter' }); tick(1001);"
        + "rel.dispatch('keyup', { key: 'Enter' });"
        + "const held = sent.length;"
        # 누르는 사이 정지가 이미 풀렸으면(줄이 숨음) 보내지 않는다
        + "rel.dispatch('pointerdown', { button: 0 }); estop.hidden = true; tick(1500);"
        + "out({ early, held, afterGone: sent.length });"
    )
    assert r == {"early": 0, "held": 1, "afterGone": 1}


def test_release_click_without_press_needs_two_clicks():
    """보조기기가 누르기 없이 보내는 click(detail 0)은 5초 안에 두 번 와야 푼다."""
    r = run_js(
        SAFE_PAGE
        + "rel.click(); const first = sent.length;"
        + "tick(6000); rel.click(); const late = sent.length;"  # 너무 늦은 두 번째 = 새 첫 번째
        + "tick(1000); rel.click(); const second = sent.length;"
        + "out({ first, late, second });"
    )
    assert r == {"first": 0, "late": 0, "second": 1}


def test_stop_button_text_follows_estop_and_pico_cut_is_shown():
    """S3 · S7: 정지 중이면 '■ 정지됨', Pico 가 끊기면 맨 위 줄 칩과 알림 줄이 보인다."""
    r = run_js(
        SAFE_PAGE
        + "const ws = HB._ws; ws.onmessage({ data: JSON.stringify({ type: 'state',"
        + "  snapshot: { estop: true, fsm: 'ESTOP', steps: [] },"
        + "  server: { pico: { connected: false } } }) });"
        + "const q = (id) => doc.querySelector('#' + id);"
        + "const cut = { chip: !q('pico-chip').hidden, banner: !q('banner-pico').hidden,"
        + "  label: q('stop-label').textContent, estop: stopBtn.dataset.estop };"
        + "ws.onmessage({ data: JSON.stringify({ type: 'state',"
        + "  snapshot: { estop: false, fsm: 'IDLE', steps: [] },"
        + "  server: { pico: { connected: true } } }) });"
        + "out({ cut, ok: { chip: !q('pico-chip').hidden, label: q('stop-label').textContent,"
        + "  estop: stopBtn.dataset.estop || null } });"
    )
    assert r["cut"] == {"chip": True, "banner": True, "label": "■ 정지됨", "estop": "1"}
    assert r["ok"] == {"chip": False, "label": "■ 정지", "estop": None}


# ---------------- Codex 리뷰(d73d920) 지적 재현 ----------------
def test_short_taps_never_count_as_assistive_clicks():
    """F2(P1): 100ms 톡을 250ms 간격으로 세 번 해도 풀리지 않는다 (옛 코드는 세 번째에 풀렸다)."""
    r = run_js(
        SAFE_PAGE
        + "for (let i = 0; i < 3; i++) {"
        + "  rel.dispatch('pointerdown', { button: 0 }); tick(100);"
        + "  rel.dispatch('pointerup'); rel.dispatch('click', { detail: 1 }); tick(250);"
        + "}"
        + "tick(6000); out({ sent: sent.length });"
    )
    assert r == {"sent": 0}


def test_release_is_dropped_when_a_new_stop_was_pressed_during_the_hold():
    """F1(P1, 화면 쪽): 누르는 사이 이 화면에서 ■ 정지(Esc 포함)가 다시 눌렸으면 풀지 않는다."""
    r = run_js(
        SAFE_PAGE
        + "rel.dispatch('pointerdown', { button: 0 }); tick(500);"
        + "press('Escape'); await flush(); tick(600); rel.dispatch('pointerup');"
        + "const held = sent.length;"
        # 보조기기 두 번 클릭 사이에 정지가 눌린 경우
        + "rel.click(); await HB.stop(); tick(100); rel.click();"
        + "out({ held, at: sent.length, noteShown: !noteBox.hidden });"
    )
    assert r["held"] == 0 and r["at"] == 0
    assert r["noteShown"] is True  # 왜 안 풀렸는지 알린다


def test_touch_slide_off_the_button_cancels_the_hold():
    """F5(P2): 손가락이 버튼 밖으로 나가면(pointerleave 없이 pointermove 만 옴) 풀리지 않는다."""
    r = run_js(
        SAFE_PAGE
        + "rel.getBoundingClientRect = () => ({ left: 0, top: 0, right: 100, bottom: 50 });"
        + "rel.dispatch('pointerdown', { button: 0 }); tick(300);"
        + "rel.dispatch('pointermove', { clientX: 50, clientY: 25 }); tick(100);"  # 안쪽: 계속
        + "rel.dispatch('pointermove', { clientX: 250, clientY: 25 }); tick(2000);"  # 밖: 취소
        + "out({ sent: sent.length });"
    )
    assert r == {"sent": 0}


def test_send_failed_banner_is_not_cleared_by_an_unchanged_estop_latch():
    """F3(P2): 이미 정지 중일 때 다시 보낸 정지가 실패하면, 같은 정지 상태가 그 줄을 안 지운다."""
    state = (
        "const push = (estop) => HB._ws.onmessage({ data: JSON.stringify({ type: 'state',"
        "  snapshot: { estop, fsm: estop ? 'ESTOP' : 'IDLE', steps: [] }, server: {} }) });"
    )
    r = run_js(
        SAFE_PAGE
        + state
        + "push(true); FAIL = true; await HB.stop();"  # 정지 중에 재시도 실패
        + "const shown = !sendFail.hidden;"
        + "push(true); const afterSame = !sendFail.hidden;"  # 같은 정지 상태: 그대로
        + "FAIL = false; await HB.stop(); const afterAck = !sendFail.hidden;"  # 서버가 받았다: 지움
        # 정지 아닐 때 실패 → 서버가 정지를 받으면(정지로 바뀜) 지움
        + "push(false); FAIL = true; await HB.stop(); const shown2 = !sendFail.hidden;"
        + "push(false); const still = !sendFail.hidden; push(true); const gone = !sendFail.hidden;"
        # 정지 중 실패 → 정지가 풀리면 지움
        + "FAIL = true; await HB.stop(); const shown3 = !sendFail.hidden;"
        + "push(false); const released = !sendFail.hidden;"
        + "out({ shown, afterSame, afterAck, shown2, still, gone, shown3, released });"
    )
    assert r == {
        "shown": True, "afterSame": True, "afterAck": False,
        "shown2": True, "still": True, "gone": False,
        "shown3": True, "released": False,
    }  # fmt: skip


def test_stop_button_label_does_not_claim_all_arms_stopped():
    """F4(P2): 정지 걸림 글에 '모든 팔이 멈췄다' 는 말이 없고, 실패한 팔이 있으면 그것을 알린다."""
    r = run_js(
        SAFE_PAGE
        + "const push = (snap) => HB._ws.onmessage({ data: JSON.stringify({ type: 'state',"
        + "  snapshot: { fsm: 'ESTOP', steps: [], ...snap }, server: {} }) });"
        + "const label = () => stopBtn.getAttribute('aria-label');"
        + "push({ estop: true, stop_failed: {} }); const plain = label();"
        + "push({ estop: true, stop_failed: { follower_a: 'x' } }); const failed = label();"
        + "out({ plain, failed });"
    )
    assert "모든 팔이 멈춰" not in r["plain"] and "정지가 걸려" in r["plain"]
    assert "실패" not in r["plain"] and "실패했어요" in r["failed"]


def test_pico_banner_does_not_rule_out_the_hardware_stop():
    """F6(P2): Pico 를 못 읽는 것과 장치 버튼이 안 되는 것은 다르다 — 단정하지 않는다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    banner = html[html.index('id="banner-pico"') :].split("</div>", 1)[0]
    assert "확인할 수 없어요" in banner and "직접 확인" in banner
    assert "만 쓸 수" not in banner


def test_release_carries_the_stop_number_seen_when_the_press_started():
    """F1(P1): 풀기는 누르기 시작 때 서버가 알려 준 정지 번호를 싣는다 (서버가 어긋나면 거절)."""
    push = (
        "const push = (n) => HB._ws.onmessage({ data: JSON.stringify({ type: 'state',"
        "  snapshot: { estop: true, fsm: 'ESTOP', steps: [] }, server: { stop_seq: n } }) });"
    )
    r = run_js(
        SAFE_PAGE
        + push
        # 길게 누르기: 누르는 사이 다른 창의 정지로 번호가 7 → 8 이 돼도 보내는 것은 시작 때의 7
        + "push(7); rel.dispatch('pointerdown', { button: 0 }); tick(300); push(8); tick(800);"
        + "const held = sentArgs.slice();"
        # 보조기기 두 번 클릭: 첫 클릭 때의 번호 8
        + "rel.click(); push(9); tick(100); rel.click();"
        + "out({ held, at: sentArgs.slice(1) });"
    )
    assert r["held"] == [{"stop_seq": 7, "holds": []}]
    assert r["at"] == [{"stop_seq": 8, "holds": []}]


def test_release_without_a_stop_number_sends_no_number():
    """서버가 번호를 안 주는 때(옛 서버)는 번호 없이 보낸다 — 예전 동작 그대로."""
    r = run_js(
        SAFE_PAGE
        + "rel.dispatch('pointerdown', { button: 0 }); tick(1001);"
        + "out({ args: sentArgs.slice() });"
    )
    assert r["args"] == [{}]
