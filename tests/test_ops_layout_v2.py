"""한방 v2 운영 탭 배치 (docs/intent/ui-ops-redesign.md).

맨 위 "지금 하는 일" 이 상태(대기 · 실행 · 물음 · 정지)를 따르는지, 접어 둔 줄이 접힌 채로도
꼭 알아야 할 상태(토크 꺼짐 · 원격조작 켜짐 · 손 감지 안 됨)를 보이는지 본다.
node 와 DOM 대역(tests/js/dom_stub.cjs)으로 ops.js 를 그대로 돌린다.
실제 창 크기에서 어떻게 보이는지는 여기서 확인하지 않는다 (브라우저 캡처로 본다).
"""

from __future__ import annotations

import json
import re

import pytest
from test_ui_js_v2 import NODE, STATIC, run_js

needs_node = pytest.mark.skipif(NODE is None, reason="node 가 없어 화면 JS 동작 시험을 건너뜀")

PAGE = """
const { doc, win } = S.makeDom();
const make = doc.createElement.bind(doc);
const ctx2d = new Proxy({}, { get: () => () => ({ width: 0 }), set: () => true });
doc.createElement = (tag) => {
  const e = make(tag);
  e.getContext = () => ctx2d;
  e.removeAttribute = (k) => { delete e.attrs[k]; };
  return e;
};
S.el(doc, "svg", { class: "orb" });
const doing = S.el(doc, "p", { id: "doing" });
const warn = S.el(doc, "ul", { id: "calib-warn-main" });
const subs = [];
const HB = { tab: "main", overlay: [], overlaySide: [], onState: (fn) => subs.push(fn) };
S.load(`${STATIC}/doing.js`, { doc, win }, { HB });
S.load(`${STATIC}/ops.js`, { doc, win }, { HB });
const arm = (o = {}) => ({ name: "팔", ok: true, torque_on: true, ...o });
const base = () => ({ fsm: "IDLE", stage: null, steps: [], estop: false, question: null, said: [],
  hand_fresh: true, hands: 0, voice: null, record: { recording: false },
  devices: { arms: { follower_a: arm(), follower_b: arm() }, teleop: {}, cams: {} } });
const push = (over = {}) => { const s = { ...base(), ...over }; subs.forEach((fn) => fn(s)); };
const $ = (id) => doc.querySelector("#" + id);
const nowIs = () => [$("now-card").dataset.now, $("now-state").textContent];
const fold = (id) => [$(id).textContent, $(id).dataset.warn];
"""

ASK = {"kind": "plan", "qid": 1, "prompt": "T 조각을 건네도 될까요?", "voice_only": True}


def read_static(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def now_for(**over) -> list[str]:
    return run_js(PAGE + f"push({json.dumps(over)}); out(nowIs());")


@needs_node
@pytest.mark.parametrize(
    "over, want",
    [
        ({"fsm": "IDLE"}, "idle"),
        ({"fsm": "DONE", "stage": 5}, "idle"),
        ({"fsm": "PLAN", "stage": 1}, "work"),
        ({"fsm": "EXECUTE", "stage": 4}, "work"),
        ({"fsm": "ASK", "stage": 3, "question": ASK}, "ask"),
        ({"fsm": "ESTOP", "stage": 4, "estop": True}, "stop"),
    ],
)
def test_now_card_follows_state(over, want):
    assert now_for(**over)[0] == want


@needs_node
def test_moving_arm_is_never_called_idle():
    """작업이 도는 사이 로봇이 말해서 진행 상태가 대기로 바뀌어도 "대기 중" 이라고 하지 않는다."""
    assert now_for(fsm="IDLE", job={"label": "v2: T 조각 줘"})[0] == "work"
    jobs = {"active": True, "jobs": {"follower_1": "pick:soma_t"}}
    assert now_for(fsm="IDLE", assembly=jobs)[0] == "work"


@needs_node
def test_hold_heading_only_when_nothing_moves():
    """팔 하나만 멈추고 다른 팔이 움직이면 "보류했어요" 라고 하지 않는다 (Codex R13-F3)."""
    stops = {"follower_1": "손"}
    both = {"follower_1": "give:soma_t", "follower_2": "pick:soma_l"}
    only = {"follower_1": "give:soma_t"}
    moving = now_for(fsm="HOLD", arm_stops=stops, assembly={"active": True, "jobs": both})
    still = now_for(fsm="HOLD", arm_stops=stops, assembly={"active": True, "jobs": only})
    assert moving == ["work", "지금 하는 중"] and still == ["work", "보류했어요"]
    tele = {"arms": {}, "cams": {}, "teleop": {"b": {"on": True}}}
    assert now_for(fsm="HOLD", arm_stops=stops, devices=tele) == ["work", "지금 하는 중"]


def test_line_to_an_unreached_stage_is_not_painted():
    """정지를 푼 뒤 "실행" 만 거쳤는데 "결과" 까지 초록 선이 이어지지 않는다."""
    rule = '.stage-step[data-state="done"]:has(+ [data-state="pending"])::before'
    assert rule + " { background: var(--line); }" in read_static("style.css")


@needs_node
def test_stop_wins_over_a_pending_question():
    """정지 중이면 질문이 남아 있어도 노랑이 아니라 빨강이다."""
    assert now_for(fsm="ASK", estop=True, question=ASK) == ["stop", "정지 중"]


@needs_node
def test_app_question_is_not_shown_as_a_robot_question():
    """토크 끄기 확인(kind app)은 확인 창이 따로 뜬다: 지금 하는 일은 물음 상태가 아니다."""
    q = {"kind": "app", "qid": 1, "prompt": "토크를 끌까요?", "voice_only": False}
    r = run_js(
        PAGE + f"push({{ question: {json.dumps(q)} }}); out([nowIs()[0], $('ops-ask').hidden]);"
    )
    assert r == ["idle", True]


@needs_node
def test_long_sentence_gets_smaller_type():
    r = run_js(
        PAGE
        + "const say = (n) => push({ job: { label: 'v2: ' + '가'.repeat(n) } });"
        + "say(5); const a = doing.dataset.long; say(120); out([a, doing.dataset.long]);"
    )
    assert r == ["0", "1"]


@needs_node
def test_calib_warning_folds_to_one_line_and_hides_when_empty():
    r = run_js(
        PAGE
        + "push(); const none = $('calib-fold').hidden;"
        + "for (const t of ['정면 경고', '측면 경고']) {"
        + " const li = make('li'); li.textContent = t; warn.append(li); }"
        + "push(); out([none, $('calib-fold').hidden, $('calib-fold-text').textContent]);"
    )
    assert r == [True, False, "카메라 보정 경고 2건: 정면 경고"]


@needs_node
def test_folded_rows_still_tell_what_matters():
    """접혀 있어도 토크 꺼짐 · 원격조작 켜짐 · 녹화 중 · 손 감지 안 됨이 제목 줄에 보인다."""
    r = run_js(
        PAGE
        + "push(); const calm = [fold('fold-arms'), fold('fold-voice')];"
        + "const d = base().devices; d.arms.follower_b = arm({ torque_on: false });"
        + "d.teleop = { a: { on: true } };"
        + "push({ devices: d, hand_fresh: false, record: { recording: true, elapsed_s: 65 } });"
        + "out({ calm, arms: fold('fold-arms'), voice: fold('fold-voice'),"
        + " rec: fold('fold-rec') });"
    )
    assert r["calm"] == [["팔 2개 중 2개 연결됨", "0"], ["음성 없음 · 손 감지 중", "0"]]
    assert r["arms"] == ["팔 2개 중 2개 연결됨 · 토크 꺼짐 1개 · 원격조작 1 켜짐", "1"]
    assert r["voice"] == ["음성 없음 · 손 감지 안 됨", "1"]
    assert r["rec"] == ["녹화 중 1:05", "1"]


@needs_node
def test_one_stopped_arm_shows_while_folded():
    """손 감지가 팔 하나만 세우면 전체 정지(estop)는 꺼져 있다. 접힌 줄이 알려야 한다."""
    r = run_js(
        PAGE
        + "const d = base().devices; d.arms.follower_a = arm({ stopped: true });"
        + "push({ devices: d }); out(fold('fold-arms'));"
    )
    assert r == ["팔 2개 중 2개 연결됨 · 정지 중 1개", "1"]


@needs_node
def test_recording_with_an_error_still_says_it_is_recording():
    r = run_js(
        PAGE
        + "push({ record: { recording: true, elapsed_s: 65, error: 'x' } }); out(fold('fold-rec'));"
    )
    assert r == ["녹화 중 1:05 · 오류", "1"]


def test_now_card_holds_sentence_question_and_stages_above_the_cameras():
    html = read_static("index.html")
    card = html[html.index('id="now-card"') : html.index('class="ops-grid"')]
    for ident in ("now-state", "doing", "said", "ops-ask", "ops-ask-text", "stage-bar"):
        assert f'id="{ident}"' in card, ident
    assert "<button" not in card  # 승인 버튼이 없다


def test_call_scene_sits_inside_the_now_card_and_keeps_its_height():
    """호출 장면은 카드 왼쪽 칸이다. 글을 줄 수로 막아, 긴 말을 들어도 카메라가 밀리지 않는다."""
    html = read_static("index.html")
    assert html.index('id="now-card"') < html.index('id="call-scene"') < html.index('id="doing"')
    css = read_static("style.css")
    assert re.search(r"\.scene-text \{[^}]*-webkit-line-clamp: 2", css)
    assert re.search(r"\.scene-plan \{[^}]*-webkit-line-clamp: 1", css)
    # 부를 때 어두워지는 것은 호출 장면이 든 카드를 뺀 나머지다
    assert '#tab-main[data-call="1"] > :not(#now-card)' in css


@needs_node
def test_banner_height_is_measured_so_stacked_stop_banners_do_not_push_the_camera_out():
    """정지 · 정지 실패 · Pico 알림이 겹쳐도 높이를 재서 카메라 폭 계산에 넘긴다."""
    r = run_js(
        """
const { doc, win } = S.makeDom();
const box = S.el(doc, "div", { class: "banners" });
S.el(doc, "svg", { class: "orb" });
const root = S.el(doc, "html"); doc.documentElement = root;
let fire = null;
const HB = { tab: "main", onState() {} };
S.load(`${STATIC}/ops.js`, { doc, win }, { HB,
  ResizeObserver: class { constructor(fn) { fire = fn; } observe() {} } });
box.offsetHeight = 159; fire();
out(root.style.getPropertyValue("--banners-h"));
"""
    )
    assert r == "159px"
    css = read_static("style.css")
    rule = re.search(r"body:has\(:is\(([^)]*)\):not\(\[hidden\]\)\) \.ops-grid \{([^}]*)\}", css)
    assert rule and "var(--banners-h" in rule.group(2)
    for ident in ("#banner-estop", "#banner-stopsend", "#banner-stopfail"):
        assert ident in rule.group(1), ident


def test_text_box_is_never_folded():
    """글자 칸은 로봇이 물을 때 대답하는 곳이라 접어 두지 않는다."""
    html = read_static("index.html")
    more = html[html.index('class="more"') : html.index('id="tab-log"')]
    assert 'id="text-box"' not in more
    for ident in (
        "ops-arms",
        "rec-toggle",
        "photo-btn",
        "step-list",
        "missing",
        "wave",
        "hand-line",
    ):
        assert f'id="{ident}"' in more, ident
    css = read_static("style.css")
    assert re.search(r'\.now\[data-now="ask"\] ~ \.ops-grid #text-box \{[^}]*order: -1', css)


def test_pulse_only_without_reduced_motion():
    """지금 단계의 점 깜빡임은 움직임을 줄이는 설정이 아닐 때만 있다."""
    css = read_static("style.css")
    assert css.count("animation: step-pulse") == 1
    before = css[: css.index("animation: step-pulse")]
    last_media = before[before.rindex("@media") :]
    assert last_media.startswith("@media (prefers-reduced-motion: no-preference)")
