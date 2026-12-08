"""한방 v2 호출 장면 (작업 4.6, F11).

브라우저 없이 파이썬만으로 정적 파일 · 서버가 주는 파일을 확인한다.
실제 브라우저에서 어떻게 보이는지는 여기서 확인하지 않는다 (사람이 눈으로 본다).
"""

import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from app.core import brain as br
from app.core.config_v2 import from_dict
from app.ui.v2 import runtime, server

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "ui" / "v2" / "static"
ORIGIN = "http://127.0.0.1:8502"
CFG = from_dict(None)

SCENES = ["대기", "부름", "듣는 중", "생각 중", "대답"]
EARS = ["대기", "부름 받음", "듣는 중", "생각 중", "말하는 중"]


def read_static(name):
    return (STATIC / name).read_text(encoding="utf-8")


def parts():
    return br.Parts(
        plan=lambda text, ctx: {"plan": None, "raw": "", "ms": 0},
        gate=lambda *a, **k: {"ok": True, "reasons": []},
        run_steps=lambda *a, **k: [],
        context=lambda: {
            "world_name": "soma",
            "objects": ["T"],
            "skills": br.SKILL_NAMES,
            "slots": ["S1", "S3"],
            "reachable": {},
        },
        world_state=lambda: None,
    )


@pytest.fixture
def hub():
    h = runtime.build_mock_hub(CFG)
    h.arm_hz, h.temp_s = 100.0, 0.05
    yield h
    h.close()


@pytest.fixture
def client(hub):
    brain = br.Brain(hub, parts(), config=CFG)
    app = server.create_app(brain, CFG, snapshot_hz=50.0, tick_s=None)
    with TestClient(app, base_url=ORIGIN) as c:
        yield c


# ---------------- 정적 파일 ----------------
def test_index_has_call_scene_area_inside_ops_tab():
    html = read_static("index.html")
    assert html.count('id="call-scene"') == 1
    ops = html[html.index('id="tab-main"') : html.index('id="tab-log"')]
    assert 'id="call-scene"' in ops
    assert " style=" not in html  # 인라인 style 금지 (CSP)
    scene = html[html.index('id="call-scene"') :].split('class="ops-grid"', 1)[0]
    assert "<button" not in scene and "onclick" not in scene.lower()  # 읽기 전용
    assert "<canvas" not in scene  # 막대는 span 으로 그린다


def test_css_has_think_variable_reduced_motion_and_five_scene_selectors():
    css = read_static("style.css")
    assert re.search(r"--think:\s*#[0-9a-fA-F]{6}", css)
    assert "prefers-reduced-motion: reduce" in css
    for scene in SCENES:
        assert f'[data-scene="{scene}"]' in css, scene
    # 기존 변수 값은 그대로
    for name in ("--bg: #0b0f14", "--accent: #38bdf8", "--busy: #fb923c", "--stop: #ef4444"):
        assert name in css


def test_ops_js_has_render_scene_and_obeys_screen_rules():
    js = read_static("ops.js")
    assert "renderScene" in js
    assert len(re.findall(r"renderScene\(s\)", js)) >= 2  # 정의 + render 안에서 부름
    assert "innerHTML" not in js
    assert "style.cssText" not in js
    assert 'setAttribute("style"' not in js and "setAttribute('style'" not in js
    scene_js = js[js.index("function buildScene") :].split("function render(")[0]
    assert 'el("canvas"' not in scene_js  # 막대는 span 으로
    assert 'setProperty("--h"' in scene_js  # 막대 높이는 setProperty 로
    assert "setInterval" not in scene_js and "setTimeout" not in scene_js
    assert "requestAnimationFrame" not in scene_js


def test_ops_js_maps_all_five_ear_states_to_scene_names():
    js = read_static("ops.js")
    block = js[js.index("SCENE_OF_EAR") :].split("};", 1)[0]
    pairs = dict(re.findall(r'"([^"]+)":\s*"([^"]+)"', block))
    assert pairs == dict(zip(EARS, SCENES, strict=True))
    text_block = js[js.index("const SCENE_TEXT") :].split("};", 1)[0]
    assert "써스데이라고 불러 보세요" in text_block
    assert "네, 말씀하세요" in text_block
    assert "생각하는 중…" in text_block
    assert "BAR_COUNT = 40" in js


def test_ops_js_does_not_add_new_ops_or_touch_existing_chip_text():
    js = read_static("ops.js")
    # 기존 서버 테스트가 지키는 것: 운영 탭이 보내는 조작은 torque · teleop 뿐
    assert set(re.findall(r'act\(\w+, "(\w+)"', js)) == {"torque", "teleop"}
    assert "`귀: ${s.ear" in js  # #ear-chip 글자는 그대로
    scene_js = js[js.index("function buildScene") :].split("function render(")[0]
    assert "HB.send" not in scene_js and "addEventListener" not in scene_js


def test_listening_scene_has_no_repeating_ring_animation():
    """듣는 중은 하늘색 링 + 소리 막대. 링이 반복해서 커졌다 작아지지 않는다."""
    css = read_static("style.css")
    assert "scene-pulse" not in css
    for rule in re.findall(r"[^{}]*\{[^{}]*animation:[^{}]*\}", css):
        if "듣는 중" in rule.split("{")[0]:
            raise AssertionError(rule)
    assert '.scene[data-scene="듣는 중"] .scene-bars' in css  # 막대는 그대로
    assert "transition:" in css  # 상태 전환 효과는 남는다


def test_scene_text_is_written_only_when_it_changes():
    """aria-live 칸 글자는 달라졌을 때만 쓴다 (같은 안내를 스크린 리더가 되풀이하지 않게)."""
    js = read_static("ops.js")
    assert re.search(r"node\.textContent !== text\)\s*node\.textContent = text", js)
    scene_js = js[js.index("function renderScene") :].split("function render(")[0]
    assert '$("#scene-text").textContent' not in scene_js  # 곧바로 덮어쓰지 않는다
    assert 'setText($("#scene-text"), text)' in scene_js


def test_orb_reacts_to_mic_levels_and_hides_big_view_when_screen_is_needed():
    html = read_static("index.html")
    for i in range(4):
        assert html.count(f'id="orb-p{i}"') == 1
    js = read_static("ops.js")
    scene_js = js[js.index("function canShowBig") :].split("function render(")[0]
    assert "v.levels" in scene_js  # 원은 마이크 소리 크기로 일렁인다
    # 작업 · 원격조작 중, 대답 대기, 정지 · 경고 알림이면 크게 띄우지 않는다
    guard = scene_js.split("function buildScene")[0]
    for word in ("s.devices.busy", "s.devices.teleop", "!teleop", "!s.question", "ALERTS"):
        assert word in guard, word
    assert '".banners > .banner:not([hidden])"' in js  # 정지 요청 실패 안내(banner-note)까지
    assert "other.inert = on" in scene_js  # 가려진 버튼은 키보드로도 못 누른다
    assert "MutationObserver" in scene_js  # 상태 소식 없이 뜨는 알림에도 바로 작아진다
    css = read_static("style.css")
    big = css[css.index('.scene[data-big="1"] {') :].split("}", 1)[0]
    assert "pointer-events" not in big  # 가려진 버튼이 눌리지 않게 누르기를 여기서 막는다
    assert "z-index: 4" in big  # ■ 정지 줄 · 확인 창보다 아래
    body = css[css.index('.scene[data-big="1"] .scene-body {') :].split("}", 1)[0]
    assert "overflow-y: auto" in body  # 창이 낮아도 긴 글을 끝까지 읽을 수 있다


# ---------------- 서버가 파일을 돌려준다 ----------------
def test_server_serves_call_scene_and_keeps_csp(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "call-scene" in r.text
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "style-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert r.headers["cache-control"] == "no-store"
    assert "--think" in client.get("/static/style.css").text
    assert "renderScene" in client.get("/static/ops.js").text
