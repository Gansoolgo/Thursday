"""0-7 USB 카메라 찾기는 프로그램 전체에 한 번만 (Issue #136).

찾는 데 10초 넘게 걸려서, 화면 기억(session_state)에만 두면 그 사이 다시 그려질 때 끊겨
처음부터 다시 찾는 일이 끝없이 반복됐다.
"""

from app.hw import camera as cm
from app.ui import pages_common as pc


def test_usb_scan_runs_once_until_rescan(monkeypatch):
    calls = []
    monkeypatch.setattr(cm, "list_usb_cameras", lambda: calls.append(1) or [1, 2])
    pc._usb_scan.clear()
    assert pc._usb_scan() == [1, 2]
    assert pc._usb_scan() == [1, 2]
    assert len(calls) == 1  # 두 번째는 기억한 값
    pc._usb_scan.clear()  # [포트 · 카메라 다시 찾기]
    pc._usb_scan()
    assert len(calls) == 2
    pc._usb_scan.clear()
