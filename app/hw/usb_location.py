"""USB 카메라를 꽂은 구멍 위치로 찾기 — Issue #106.

손목 카메라 2대는 이름이 같고(icspring camera) 시리얼도 없어서, 프로그램은
OpenCV 번호(0, 1, 2…)로만 구분한다. 그런데 번호는 꽂는 순서 · 노트북마다 바뀐다.
그래서 **꽂은 USB 구멍 위치**로 같은 카메라를 찾는다.

- 구멍 위치 = USB 포트 번호 사슬. 예: (4, 4, 4) = 노트북 4번 구멍 → 허브 4번 → 허브 안쪽 4번
- 저장하는 값은 노트북 쪽 첫 번호를 뺀 "허브 안 위치" (예: "4.4")
  → 허브를 노트북 왼쪽 · 오른쪽 어디에 꽂아도, 다른 노트북이어도 같은 값.
  찾을 때는 끝부분이 같은 카메라를 고른다 (하나일 때만).

OS 별로 다른 코드는 이 파일 안에만 둔다 (D-17).
- Windows: DirectShow 가 카메라를 나열하는 순서 = OpenCV(CAP_DSHOW) 번호. 각 카메라의 장치 경로 →
  장치 ID → LocationPaths("…#USBROOT(0)#USB(4)#USB(4)#USBMI(0)") 에서 번호 사슬을 읽는다.
  새 패키지 없이 ctypes 로 Windows 기본 DLL(ole32 · oleaut32 · cfgmgr32)만 씀.
- Linux (Pi, 2단계): /sys/class/video4linux 에서 읽음 (Pi 에서 확인 필요).

확인용 (읽기만 — 카메라를 열지 않음. --snap 일 때만 번호마다 사진 한 장):
    python -m app.hw.usb_location
    python -m app.hw.usb_location --snap
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CameraLoc:
    index: int  # OpenCV 번호 (Windows: CAP_DSHOW, Linux: /dev/videoN)
    name: str
    device_id: str = ""  # Windows 장치 ID · Linux sysfs 경로 (확인용)
    ports: tuple[int, ...] = ()  # USB 구멍 번호 사슬, 노트북 쪽부터. 모르면 ()


# ---------------- 문자열 다루기 (OS 와 상관없음, 테스트 대상) ----------------
def parse_location_path(path: str) -> tuple[int, ...]:
    """Windows LocationPaths 한 줄 → USB 구멍 번호 사슬. USB 가 아니면 ()."""
    if "USBROOT(" not in path.upper():
        return ()
    tail = path.upper().split("USBROOT(", 1)[1]
    return tuple(int(n) for n in re.findall(r"#USB\((\d+)\)", tail))


def device_path_to_id(device_path: str) -> str:
    r"""DirectShow 장치 경로 → Windows 장치 ID.

    \\?\usb#vid_32e6&pid_9211&mi_00#7&2a3b&0&0000#{65e8…}
    → USB\VID_32E6&PID_9211&MI_00\7&2A3B&0&0000
    """
    p = device_path.strip()
    for head in ("\\\\?\\", "\\\\.\\", "\\??\\"):
        if p.startswith(head):
            p = p[len(head) :]
    parts = p.split("#")
    if len(parts) < 3:
        return ""
    return "\\".join(parts[:3]).upper()


def linux_ports(sysfs_device: str) -> tuple[int, ...]:
    """/sys/…/1-1.4.4/1-1.4.4:1.0 → (1, 4, 4). USB 가 아니면 ()."""
    for part in reversed(sysfs_device.replace("\\", "/").split("/")):
        m = re.fullmatch(r"\d+-([\d.]+)", part.split(":")[0])
        if m:
            return tuple(int(x) for x in m.group(1).split("."))
    return ()


def port_text(ports: tuple[int, ...]) -> str:
    return ".".join(str(p) for p in ports)


def saved_location(cam: CameraLoc) -> str:
    """config 에 저장할 값: 노트북 쪽 첫 번호를 뺀 허브 안 위치. 노트북에 바로 꽂았으면 전체."""
    if not cam.ports:
        return ""
    return port_text(cam.ports[1:] if len(cam.ports) > 1 else cam.ports)


def find_index(cams: list[CameraLoc], location: str | None) -> int | None:
    """저장한 구멍 위치 → 지금의 OpenCV 번호.

    허브 안 위치가 같은 카메라가 딱 하나일 때만, 아니면 None (→ 사람이 번호로 고름).
    """
    if not location or not str(location).strip():
        return None
    try:
        want = port_text(tuple(int(x) for x in str(location).strip().split(".")))
    except ValueError:
        return None
    # 끝부분만 비교하면 "1"(허브 1번)을 찾다가 그 카메라가 빠졌을 때 "4.1"(안쪽 허브 1번)을
    # 잘못 고른다 → 같은 방식으로 만든 허브 안 위치 전체가 같아야 함 (#106 Codex 리뷰)
    hits = [c.index for c in cams if c.ports and saved_location(c) == want]
    return hits[0] if len(hits) == 1 else None


# ---------------- Windows ----------------
def _windows_cameras() -> list[CameraLoc]:
    names_paths = _dshow_devices()
    out = []
    for i, (name, dpath) in enumerate(names_paths):
        dev_id = device_path_to_id(dpath)
        locs = _location_paths(dev_id) if dev_id else []
        ports = next((p for p in (parse_location_path(x) for x in locs) if p), ())
        out.append(CameraLoc(i, name, dev_id, ports))
    return out


def _dshow_devices() -> list[tuple[str, str]]:
    """DirectShow 영상 입력 장치 [(이름, 장치 경로)] — OpenCV CAP_DSHOW 번호 순서와 같음."""
    import ctypes
    from ctypes import POINTER, byref, c_long, c_ulong, c_void_p, c_wchar_p

    ole32, oleaut32 = ctypes.windll.ole32, ctypes.windll.oleaut32

    class GUID(ctypes.Structure):
        _fields_ = [
            ("d1", ctypes.c_uint32),
            ("d2", ctypes.c_uint16),
            ("d3", ctypes.c_uint16),
            ("d4", ctypes.c_ubyte * 8),
        ]

    class VARIANT(ctypes.Structure):  # vt + 예약 3개 + 값 (x64 24바이트)
        _fields_ = [
            ("vt", ctypes.c_ushort),
            ("r1", ctypes.c_ushort),
            ("r2", ctypes.c_ushort),
            ("r3", ctypes.c_ushort),
            ("val", c_void_p),
            ("pad", c_void_p),
        ]

    def guid(s: str) -> GUID:
        g = GUID()
        ole32.CLSIDFromString(c_wchar_p(s), byref(g))
        return g

    def method(obj: c_void_p, index: int, *argtypes):
        """COM 객체 vtable 의 index 번째 함수."""
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(c_long, c_void_p, *argtypes)(vtbl[index])
        return lambda *a: fn(obj, *a)

    def release(obj: c_void_p) -> None:
        if obj:
            method(obj, 2)()

    clsid_sys_dev_enum = guid("{62BE5D10-60EB-11d0-BD3B-00A0C911CE86}")
    iid_create_dev_enum = guid("{29840822-5B84-11D0-BD3B-00A0C911CE86}")
    clsid_video_input = guid("{860BB310-5D01-11d0-BD3B-00A0C911CE86}")
    iid_property_bag = guid("{55272A00-42CB-11CE-8135-00AA004BB851}")

    hr_init = ole32.CoInitializeEx(
        None, 2
    )  # 이미 다른 방식으로 초기화된 스레드면 실패해도 그대로 씀
    out: list[tuple[str, str]] = []
    dev_enum, enum_mon = c_void_p(), c_void_p()
    try:
        if ole32.CoCreateInstance(
            byref(clsid_sys_dev_enum), None, 1, byref(iid_create_dev_enum), byref(dev_enum)
        ):
            return out
        create_enum = method(dev_enum, 3, POINTER(GUID), POINTER(c_void_p), c_ulong)
        if create_enum(byref(clsid_video_input), byref(enum_mon), 0) != 0 or not enum_mon:
            return out  # S_FALSE = 카메라 없음
        nxt = method(enum_mon, 3, c_ulong, POINTER(c_void_p), POINTER(c_ulong))
        while True:
            mon, fetched = c_void_p(), c_ulong()
            if nxt(1, byref(mon), byref(fetched)) != 0 or fetched.value != 1:
                break
            bag = c_void_p()
            try:
                bind = method(mon, 9, c_void_p, c_void_p, POINTER(GUID), POINTER(c_void_p))
                if bind(None, None, byref(iid_property_bag), byref(bag)) != 0:
                    out.append(("", ""))  # 번호 순서를 지키려고 자리는 남김
                    continue
                read = method(bag, 3, c_wchar_p, POINTER(VARIANT), c_void_p)

                def prop(key: str, read=read) -> str:
                    v = VARIANT()
                    if read(key, byref(v), None) != 0:
                        return ""
                    s = ctypes.wstring_at(v.val) if v.vt == 8 and v.val else ""  # VT_BSTR
                    oleaut32.VariantClear(byref(v))
                    return s

                out.append((prop("FriendlyName"), prop("DevicePath")))
            finally:
                release(bag)
                release(mon)
    finally:
        release(enum_mon)
        release(dev_enum)
        if hr_init in (0, 1):
            ole32.CoUninitialize()
    return out


def _location_paths(device_id: str) -> list[str]:
    """Windows 장치 ID → LocationPaths 여러 줄 (DEVPKEY_Device_LocationPaths)."""
    import ctypes
    from ctypes import byref, c_ulong, c_wchar_p

    cfg = ctypes.windll.cfgmgr32

    class DEVPROPKEY(ctypes.Structure):
        _fields_ = [
            ("d1", ctypes.c_uint32),
            ("d2", ctypes.c_uint16),
            ("d3", ctypes.c_uint16),
            ("d4", ctypes.c_ubyte * 8),
            ("pid", c_ulong),
        ]

    # {a45c254e-df1c-4efd-8020-67d146a850e0}, 37
    key = DEVPROPKEY(
        0xA45C254E,
        0xDF1C,
        0x4EFD,
        (ctypes.c_ubyte * 8)(0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0),
        37,
    )
    inst = c_ulong()
    if cfg.CM_Locate_DevNodeW(byref(inst), c_wchar_p(device_id), 0) != 0:
        return []
    ptype, size = c_ulong(), c_ulong(0)
    cfg.CM_Get_DevNode_PropertyW(inst, byref(key), byref(ptype), None, byref(size), 0)
    if not size.value:
        return []
    buf = ctypes.create_string_buffer(size.value)
    if cfg.CM_Get_DevNode_PropertyW(inst, byref(key), byref(ptype), buf, byref(size), 0) != 0:
        return []
    text = buf.raw[: size.value].decode("utf-16-le", errors="replace")
    return [s for s in text.split("\x00") if s]


# ---------------- Linux (Pi, 2단계 — Pi 에서 확인 필요) ----------------
def _sysfs_device(node: Path) -> str:
    """/sys/class/video4linux/videoN/device 가 가리키는 실제 장치 경로."""
    return str((node / "device").resolve())


def _linux_cameras(root: Path = Path("/sys/class/video4linux")) -> list[CameraLoc]:
    out = []
    for node in sorted(root.glob("video*"), key=lambda p: int(p.name[5:] or 0)):
        try:
            if (
                node / "index"
            ).read_text().strip() != "0":  # 카메라마다 메타데이터 노드가 하나 더 있음
                continue
            name = (node / "name").read_text().strip()
            dev = _sysfs_device(node)
        except OSError:
            continue
        out.append(CameraLoc(int(node.name[5:]), name, dev, linux_ports(dev)))
    return out


def list_cameras() -> list[CameraLoc]:
    """지금 꽂힌 카메라와 구멍 위치. 실패하면 빈 목록 (한방은 그대로 번호로 고름)."""
    try:
        if sys.platform == "win32":
            return _windows_cameras()
        if sys.platform.startswith("linux"):
            return _linux_cameras()
    except Exception:  # 장치 목록 실패가 한방을 멈추면 안 됨
        return []
    return []


# ---------------- 확인용 (사람이 실행) ----------------
def main() -> None:
    ap = argparse.ArgumentParser(description="USB 카메라 구멍 위치 보기 (읽기만)")
    ap.add_argument("--snap", action="store_true", help="번호마다 사진 한 장 → logs/usb_location/")
    a = ap.parse_args()
    cams = list_cameras()
    if not cams:
        print("카메라를 찾지 못했습니다.")
        return
    print(f"{'번호':<4} {'저장할 위치':<10} {'전체 구멍 사슬':<14} 이름 · 장치 ID")
    for c in cams:
        print(
            f"{c.index:<4} {saved_location(c) or '-':<10} {port_text(c.ports) or '-':<14} "
            f"{c.name} · {c.device_id}"
        )
    if a.snap:
        from app.hw import camera as cm

        out = Path("logs/usb_location")
        out.mkdir(parents=True, exist_ok=True)
        for c in cams:
            cam = cm.USBCamera(c.index)
            if cam.open() == "연결됨":
                rgb, _ = cam.read()
                if rgb is not None:
                    import cv2

                    f = out / f"cam{c.index}_{saved_location(c) or 'nohub'}.jpg"
                    cv2.imwrite(str(f), rgb[:, :, ::-1])
                    print("사진:", f)
            cam.close()


if __name__ == "__main__":
    main()
