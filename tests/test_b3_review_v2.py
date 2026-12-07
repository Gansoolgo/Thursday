"""한방 v2 B3(화면 정적 파일 · 실행 진입점 · 손 마디 백엔드) Codex 리뷰 R6 회귀 테스트.

JS 는 node 가 있을 때만 가짜 화면(tests/js/confirm_harness.mjs)에서 돌린다. 실제 장비는 쓰지 않는다.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ui.v2 import __main__ as v2main
from app.vision import backend

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "ui" / "v2" / "static"


def css():
    return (STATIC / "style.css").read_text(encoding="utf-8")


def js(name):
    return (STATIC / name).read_text(encoding="utf-8")


# ---------------- 실행 진입점 ----------------
def test_main_refuses_an_explicit_config_that_does_not_exist(capsys, monkeypatch):
    """[R6-F16] 사람이 적은 설정 경로가 없으면 기본값으로 켜지 않는다."""
    monkeypatch.setattr(
        v2main.runtime, "build_hub", lambda *a, **k: pytest.fail("서버를 만들면 안 된다")
    )
    assert v2main.main(["--mock", "--config", "없는-설정.yaml"]) == 2
    assert "설정 파일을 찾을 수 없어요" in capsys.readouterr().err


def test_main_refuses_an_empty_mock_hand_value(monkeypatch):
    """[R6-F17] --mock-hand "" 가 조용히 지나가 실장비 모드로 켜지지 않는다."""
    monkeypatch.setattr(
        v2main.runtime, "build_hub", lambda *a, **k: pytest.fail("서버를 만들면 안 된다")
    )
    assert v2main.main(["--mock-hand", ""]) == 2
    assert v2main.main(["--mock", "--mock-hand", ""]) == 2


# ---------------- 손 마디 백엔드 ----------------
def test_hand_landmarks_keep_the_pinch_distance_for_points_outside_the_frame(monkeypatch):
    """[R6-F5] 화면 밖 두 손끝이 같은 점으로 잘려 '집기' 가 되지 않는다."""
    hand = [SimpleNamespace(x=0.5, y=0.5) for _ in range(21)]
    hand[4] = SimpleNamespace(x=0.50, y=-0.02)
    hand[8] = SimpleNamespace(x=0.50, y=-0.09)
    fake = SimpleNamespace(detect=lambda image: SimpleNamespace(hand_landmarks=[hand]))
    fake_mp = SimpleNamespace(Image=lambda **k: None, ImageFormat=SimpleNamespace(SRGB=1))
    monkeypatch.setattr(backend, "_get", lambda key, make: (fake_mp, fake))
    import numpy as np

    got = backend.hand_landmarks(Path("x"), np.zeros((4, 4, 3), np.uint8))
    assert got[0][4] != got[0][8]  # 잘리지 않아 두 점이 다르다
    assert got[0][4][1] == pytest.approx(-0.02) and got[0][8][1] == pytest.approx(-0.09)


def test_hand_landmarks_drop_a_hand_with_non_finite_points(monkeypatch):
    bad = [SimpleNamespace(x=float("nan"), y=0.5) for _ in range(21)]
    ok = [SimpleNamespace(x=0.4, y=0.4) for _ in range(21)]
    fake = SimpleNamespace(detect=lambda image: SimpleNamespace(hand_landmarks=[bad, ok]))
    fake_mp = SimpleNamespace(Image=lambda **k: None, ImageFormat=SimpleNamespace(SRGB=1))
    monkeypatch.setattr(backend, "_get", lambda key, make: (fake_mp, fake))
    import numpy as np

    got = backend.hand_landmarks(Path("x"), np.zeros((4, 4, 3), np.uint8))
    assert len(got) == 1 and got[0][0] == (0.4, 0.4)


# ---------------- 확인 창 (node 가짜 화면) ----------------
@pytest.fixture(scope="module")
def confirm_run():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 가 없어요")
    out = subprocess.run(
        [node, str(ROOT / "tests" / "js" / "confirm_harness.mjs"), str(STATIC / "confirm.js")],
        capture_output=True,
        text=True,
        # node 출력은 UTF-8. Windows 기본(cp949 등)으로 풀면 stdout 이 None 이 된다
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


def test_confirm_ignores_a_yes_right_after_a_new_question_opens(confirm_run):
    """[R6-F1] 새 질문이 뜬 직후(같은 순간 앞 질문에 간 집기)의 확인은 받지 않는다."""
    assert confirm_run["guard_sends_during_guard"] == 0
    assert confirm_run["guard_sends_after"] == ["confirm_app:2"]


def test_confirm_treats_the_same_number_with_other_text_as_a_new_question(confirm_run):
    """[R6-F2] 서버가 다시 켜져 번호가 겹쳐도 글이 다르면 새 질문으로 다시 띄운다."""
    assert confirm_run["reopened_text"] == "팔 2 토크를 끌까요?"


def test_late_answer_for_an_old_question_does_not_close_the_new_window(confirm_run):
    """[R6-F6]"""
    assert confirm_run["late_ack_modal_hidden"] is False
    assert confirm_run["late_ack_text"] == "팔 2 토크를 끌까요?"


def test_failed_send_keeps_the_window_and_buttons_usable(confirm_run):
    """[R6-F7]"""
    assert confirm_run["fail_modal_hidden"] is False
    assert confirm_run["fail_cancel_disabled"] is False
    assert confirm_run["fail_still_open"] is True


def test_background_is_inert_only_while_the_confirm_window_is_open(confirm_run):
    """[R6-F8] 창 뒤 화면은 키보드로 못 가고, ■ 정지가 든 맨 위 줄은 그대로다."""
    assert confirm_run["inert_when_open"] is True
    assert confirm_run["inert_when_closed"] is False
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    header = html[html.index("<header") : html.index("</header>")]
    assert 'id="stop-btn"' in header and "<main" not in header


def test_banners_with_the_release_button_are_inert_too_while_the_window_is_open(confirm_run):
    """[R6-F8'] 확인 창이 떠 있으면 알림 줄의 '정지 풀기' 로 Shift+Tab 해 갈 수 없다."""
    assert confirm_run["banners_inert_when_open"] is True
    assert confirm_run["banners_inert_when_closed"] is False


def test_confirm_window_starts_below_the_tall_header_so_the_cancel_button_is_reachable(
    confirm_run,
):
    """[R6-F9'] 쌓인 맨 위 줄이 창을 덮지 않게 창을 그 높이만큼 아래에서 시작한다."""
    assert confirm_run["modal_topbar_h"] == "150px"
    text = css()
    modal = text[text.index(".modal {") :].split("}", 1)[0]
    assert "var(--topbar-h" in modal


@pytest.fixture(scope="module")
def ops_run():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 가 없어요")
    out = subprocess.run(
        [node, str(ROOT / "tests" / "js" / "ops_harness.mjs"), str(STATIC / "ops.js")],
        capture_output=True,
        text=True,
        # node 출력은 UTF-8. Windows 기본(cp949 등)으로 풀면 stdout 이 None 이 된다
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


def test_camera_stream_is_requested_again_after_the_retry_timer(ops_run):
    """[R6-F10'] 영상 오류 뒤 재시도 타이머가 지나면 같은 연결 상태에서도 다시 받는다."""
    assert ops_run["first_src"] is True
    assert ops_run["src_after_error"] is False
    assert ops_run["src_after_retry"] is True


def test_header_wraps_before_it_overflows_so_the_stop_button_stays_on_screen():
    """[R6-F3'] 녹화 중 880px 에서도 맨 위 줄이 줄바꿈한다 (줄바꿈 기준이 880 보다 크다)."""
    text = css()
    topbar = text[text.index(".topbar {") :].split("}", 1)[0]
    assert "flex-wrap: wrap" in topbar  # 모든 너비에서 넘치면 줄을 바꾼다
    widths = [int(w) for w in re.findall(r"@media \(max-width: (\d+)px\)\s*\{\s*\.topbar", text)]
    assert widths and max(widths) >= 1000


# ---------------- 화면 코드 · 스타일 ----------------
def test_narrow_screens_keep_the_stop_button_reachable_and_the_modal_scrolls():
    """[R6-F3 · F9]"""
    text = css()
    narrow = text[text.index("@media (max-width: 480px)") :].split("}\n}", 1)[0]
    assert ".topbar-right" in narrow and "flex-wrap: wrap" in narrow
    modal = text[text.index(".modal {") :].split("}", 1)[0]
    assert "overflow-y: auto" in modal


def test_remote_control_toggle_ignores_a_press_whose_state_flipped_underneath():
    """[R6-F4] 누르는 동안 상태가 뒤집히면 그 입력은 버린다."""
    src = js("ops.js")
    assert 'addEventListener("pointerdown"' in src and "pressedOn" in src


def test_camera_stream_retries_after_an_error_and_stage_bar_only_marks_seen_stages():
    """[R6-F10 · F11 · F18]"""
    src = js("ops.js")
    assert 'img.addEventListener("error"' in src and "v.retry" in src
    assert "STAGE_NO" in src and "seen.has(i)" in src
    assert "${last.k}|${last.t}" in src


def test_log_tab_times_out_marks_failed_lists_and_hides_a_missing_overlay_link():
    """[R6-F12 · F13 · F14 · F15 · F19]"""
    src = js("log.js")
    assert "AbortController" in src and "FETCH_TIMEOUT_MS" in src
    assert "filesErr" in src and "받지 못했어요" in src
    assert "(r.frames || {}).top" in src
    assert "지금은 못 읽어요" in src and "byNew" in src
    assert "focusHref" in src


def test_static_files_still_never_use_inner_html_or_eval():
    for name in ("ops.js", "log.js", "confirm.js"):
        src = js(name)
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|eval\(", src), name
