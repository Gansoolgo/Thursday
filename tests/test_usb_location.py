"""app/hw/usb_location.py 테스트 (#106).

CI 에는 카메라가 없으므로 문자열 다루기 · 찾기 규칙만 시험한다 (AGENTS.md 3번).
실제 카메라 확인은 사람이 `python -m app.hw.usb_location` 으로.
"""

from app.hw import usb_location as ul

# 11-30 신재석 노트북 기록(progress)과 같은 모양: 손목 카메라 2대가 허브에
WRIST_1 = "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(4)#USB(4)#USB(4)#USBMI(0)"  # 허브 안쪽 4-4
WRIST_2 = "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(4)#USB(1)#USBMI(0)"  # 허브 1번


def test_parse_location_path():
    assert ul.parse_location_path(WRIST_1) == (4, 4, 4)
    assert ul.parse_location_path(WRIST_2) == (4, 1)
    # 노트북 내장 카메라 (11-30 실제 값)
    assert ul.parse_location_path("PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(6)#USBMI(0)") == (6,)
    assert ul.parse_location_path("ACPI(_SB_)#ACPI(PC00)#ACPI(XHCI)#ACPI(RHUB)#ACPI(HS06)") == ()


def test_device_path_to_id():
    dp = (
        "\\\\?\\usb#vid_32e6&pid_9211&mi_00#7&2a3b&0&0000"
        "#{65e8773d-8f56-11d0-a3b9-00a0c9223196}\\global"
    )
    assert ul.device_path_to_id(dp) == "USB\\VID_32E6&PID_9211&MI_00\\7&2A3B&0&0000"
    assert ul.device_path_to_id("") == ""
    assert ul.device_path_to_id("@device:sw:{860BB310}") == ""  # 가상 카메라 등


def test_linux_ports():
    dev = "/sys/devices/platform/axi/1000120000.pcie/usb1/1-1/1-1.4/1-1.4.4/1-1.4.4:1.0"
    assert ul.linux_ports(dev) == (1, 4, 4)
    assert ul.linux_ports("/sys/devices/platform/soc/fe801000.csi") == ()


def cams(*chains):
    return [ul.CameraLoc(i, "icspring camera", "", c) for i, c in enumerate(chains)]


def test_saved_location_drops_laptop_port():
    a, b, direct, unknown = cams((4, 4, 4), (4, 1), (6,), ())
    assert ul.saved_location(a) == "4.4"
    assert ul.saved_location(b) == "1"
    assert ul.saved_location(direct) == "6"  # 허브 없이 노트북에 바로
    assert ul.saved_location(unknown) == ""


def test_find_index_same_hole_even_if_number_changes():
    # 꽂는 순서가 바뀌어 번호가 바뀌어도 같은 구멍이면 같은 카메라
    assert ul.find_index(cams((4, 4, 4), (4, 1)), "4.4") == 0
    assert ul.find_index(cams((4, 1), (4, 4, 4)), "4.4") == 1
    # 허브를 노트북 다른 쪽(3번)에 꽂아도
    assert ul.find_index(cams((3, 1), (3, 4, 4)), "4.4") == 1


def test_find_index_none_when_missing_or_ambiguous():
    assert ul.find_index(cams((4, 4, 4)), "1") is None  # 안 꽂힘
    # 허브 1번 카메라가 빠지고 안쪽 허브 1번(4.1)만 남아도 다른 카메라를 고르지 않음 (Codex 리뷰)
    assert ul.find_index(cams((4, 4, 1)), "1") is None
    assert ul.find_index(cams((4, 4, 1)), "4.1") == 0
    assert ul.find_index(cams((4, 1), (3, 1)), "1") is None  # 둘 다 끝이 1 → 헷갈리면 사람이 고름
    assert ul.find_index(cams((4, 1)), None) is None
    assert ul.find_index(cams((4, 1)), "") is None
    assert ul.find_index(cams((4, 1)), "abc") is None
    assert ul.find_index(cams(()), "1") is None


def test_list_cameras_never_raises(monkeypatch):
    def boom():
        raise OSError("장치 목록 실패")

    monkeypatch.setattr(ul.sys, "platform", "win32")
    monkeypatch.setattr(ul, "_windows_cameras", boom)
    assert ul.list_cameras() == []
    monkeypatch.setattr(ul.sys, "platform", "darwin")
    assert ul.list_cameras() == []


def test_linux_cameras_from_sysfs(tmp_path, monkeypatch):
    # /sys 흉내 (Windows CI 에서도 돌게 장치 경로는 문자열로 바꿔 끼움)
    for n, idx in [(0, "0"), (1, "1"), (10, "0")]:
        node = tmp_path / f"video{n}"
        node.mkdir()
        (node / "index").write_text(idx)
        (node / "name").write_text("icspring camera")
    usb = {
        "video0": "/sys/devices/usb1/1-1/1-1.4/1-1.4.4/1-1.4.4:1.0",
        "video1": "/sys/devices/usb1/1-1/1-1.4/1-1.4.4/1-1.4.4:1.0",
        "video10": "/sys/devices/usb1/1-1/1-1.1/1-1.1:1.0",
    }
    monkeypatch.setattr(ul, "_sysfs_device", lambda node: usb[node.name])
    got = ul._linux_cameras(tmp_path)
    assert [c.index for c in got] == [0, 10]  # 메타데이터 노드(index 1)는 빼고, 번호 순서대로
    assert [c.ports for c in got] == [(1, 4, 4), (1, 1)]
    assert ul.find_index(got, "4.4") == 0


# ---------------- 0-7 에서 쓰는 쪽 (app/ui/devices.py, #106 2단계) ----------------
def test_pick_cam_by_hub_hole():
    from app.ui import devices as dv

    found = cams((4, 1), (4, 4, 4))  # 번호 0 = 허브 1번, 1 = 허브 안쪽 4-4번
    assert dv.pick_cam("usb@4.4", found, [0, 1]) == "usb:1"
    assert dv.pick_cam("usb@1", found, [0, 1]) == "usb:0"
    assert dv.pick_cam("usb@4.4", found, [0]) is None  # 위치는 있는데 열리지 않는 카메라
    assert dv.pick_cam("usb@2", found, [0, 1]) is None  # 그 구멍에 없음
    assert dv.pick_cam("hp60c:0", found, [0, 1]) == "hp60c:0"  # 다른 형식은 그대로
    assert dv.pick_cam("none", found, [0, 1]) is None
    assert dv.pick_cam("", found, [0, 1]) is None


def test_cam_pairs_saved_on_this_pc_only(tmp_path):
    from app.ui import devices as dv

    p = tmp_path / "cam_pairs.yaml"
    assert dv.load_cam_pairs(p) == {}
    assert dv.cam_default("left", p) == "usb@4.4"  # 없으면 config/devices.yaml (배정표)
    dv.save_cam_pair("left", "4.2", p)
    dv.save_cam_pair("nowhere", "9", p)  # 모르는 자리는 저장 안 함
    assert dv.load_cam_pairs(p) == {"left": "4.2"}
    assert dv.cam_default("left", p) == "usb@4.2"  # 짝 맞추기가 먼저
    dv.save_cam_pair("left", "", p)  # 비우면 config 기본값으로
    assert dv.cam_default("left", p) == "usb@4.4"
    p.write_text(":: 깨진 yaml ::", encoding="utf-8")
    assert dv.load_cam_pairs(p) == {}


def test_devices_yaml_wrist_cams_match_hub_table():
    """config 의 손목 카메라 위치가 docs/plan/hardware.md 6-2 구멍 배정표와 같아야 함."""
    from app.ui import settings

    doc = (settings.ROOT / "docs" / "plan" / "hardware.md").read_text(encoding="utf-8")
    assert settings.camera_default("left") == "usb@4.4" and "`…허브.4.4`" in doc
    assert settings.camera_default("right") == "usb@1" and "`…허브.1`" in doc
