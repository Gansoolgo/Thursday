"""손목 카메라 열기 (wrist_align_check.open_wrist): 설정이 없거나 비면 --src 안내로 끝낸다.

카메라 없음.
"""

import pytest

pytest.importorskip("cv2")

from app.hw import hub as hb  # noqa: E402
from app.hw import usb_location as ul  # noqa: E402
from spikes import wrist_align_check as wc  # noqa: E402


@pytest.mark.parametrize("setting", ["none", "", "   "])
def test_missing_or_blank_setting_shows_src_hint(monkeypatch, setting):
    real = hb.cam_default
    monkeypatch.setattr(
        hb, "cam_default", lambda slot: real(slot, devices={"cameras": {slot: setting}})
    )
    monkeypatch.setattr(hb, "make_camera", lambda s: pytest.fail(f"열면 안 됨: {s!r}"))
    with pytest.raises(SystemExit, match="--src"):
        wc.open_wrist("follower_1", None)


def test_hub_hole_not_found_shows_src_hint(monkeypatch):
    monkeypatch.setattr(hb, "cam_default", lambda slot: "usb@4.4")
    monkeypatch.setattr(ul, "list_cameras", lambda: [])
    monkeypatch.setattr(hb, "make_camera", lambda s: pytest.fail(f"열면 안 됨: {s!r}"))
    with pytest.raises(SystemExit, match="--src"):
        wc.open_wrist("follower_1", None)
