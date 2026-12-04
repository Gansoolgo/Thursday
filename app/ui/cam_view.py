"""카메라 4대 한 창 + 사진 촬영 · 녹화 (한방 [📺 카메라 크게 보기] 가 따로 실행하는 프로그램, 시안).

실행 (PowerShell, Thursday 폴더에서) — HP60C 는 브리지(hp60c_bridge.exe)가 먼저 켜져 있어야 나옴:
    $env:PYTHONUTF8 = '1'; .venv\\Scripts\\python.exe -m app.ui.cam_view
    (한방에서 버튼으로 켜면 작업 · 저장 폴더 · 드라이브 폴더를 알아서 넘겨 줌)

카메라 고르기 (한방 0-7 과 같은 규칙):
    손목 카메라 left · right = config/devices.yaml 의 usb@<허브 구멍>
        (0-7 '짝 맞추기' 가 있으면 그것)
    top = HP60C 0번 (정면/상단), side = HP60C 1번 (측면)
        — config 가 none 일 때의 기본값 (#37 번호 규칙)
    바꾸려면: --src left=usb:2 --src top=hp60c:0  처럼

화면 공유 (#150): 창이 떠 있는 동안 카메라마다 최신 화면을 logs/hanbang/cam_share/ 에
    0.2초마다 덮어씀 → 한방 99 자율 모드의 '눈'이 그 화면으로 판단 (app/ui/frame_share.py).

주의: 카메라 하나는 프로그램 하나만 열 수 있음 → 한방이 카메라를 잡고 있으면 여기서 안 열림
      (한방 버튼은 카메라를 먼저 놓고 이 창을 띄움).
"""

from __future__ import annotations

import argparse
from types import SimpleNamespace

from app.hw import camera as cm
from app.hw import usb_location as ul
from app.ui import cam_window as cw
from app.ui import devices as dv
from app.ui import frame_share as fs
from app.ui import photo_store as ps

ORDER = ["left", "right", "top", "side"]  # 화면 칸 순서: 손목 2대 위 · HP60C 2대 아래
FALLBACK = {"top": "hp60c:0", "side": "hp60c:1"}  # config 가 none 일 때 (브리지 0 = 상단, 1 = 측면)


def resolve(slot: str, default: str, locs) -> str:
    """자리의 기본 연결 → 'usb:<번호>' · 'hp60c:<번호>' · 'none'."""
    default = str(default or "").strip()
    if default.startswith("usb@"):
        i = ul.find_index(locs, default[4:])
        return f"usb:{i}" if i is not None else "none"
    if default in ("", "none"):
        return FALLBACK.get(slot, "none")
    return default


def pretty(src: str) -> str:
    """'usb:3' → 'USB 3', 'hp60c:1' → 'HP60C 1'."""
    kind, _, num = src.partition(":")
    return f"{'HP60C' if kind == 'hp60c' else 'USB'} {num or 0}"


def open_source(src: str):
    """'usb:2' · 'hp60c:1' → 열린 카메라 (실패해도 status 에 이유가 들어 있음)."""
    kind, _, num = src.partition(":")
    cam = cm.HP60CCamera(int(num or 0)) if kind == "hp60c" else cm.USBCamera(int(num))
    cam.open()
    return cam


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="카메라 4대 한 창 + 사진 촬영 · 녹화")
    p.add_argument("--task", default="block_a", help="작업 이름 (저장 폴더 위)")
    p.add_argument("--folder", default="", help="저장 폴더 이름 (비우면 카메라창_<날짜>)")
    p.add_argument("--drive", default=None, help="구글 드라이브 폴더 (안 주면 한방에 저장된 값)")
    p.add_argument("--src", action="append", default=[], help="자리=연결, 예: left=usb:2")
    args = p.parse_args(argv)

    over = dict(s.split("=", 1) for s in args.src if "=" in s)
    locs = ul.list_cameras()  # 허브 구멍 위치 (카메라를 열지 않고 읽음)
    names = dv.cam_names()
    slots = {s: names.get(s, s) for s in ORDER}
    cams, workers = {}, {}
    for slot in ORDER:
        src = over.get(slot) or resolve(slot, dv.cam_default(slot), locs)
        if src == "none":
            print(f"{slots[slot]}: 연결 안 함")
            continue
        cam = open_source(src)
        print(f"{slots[slot]}: {src} → {cam.status} {cam.error}")
        slots[slot] += f" · {pretty(src)}"  # 칸 이름 옆에 실제 카메라 (이름과 다르면 바로 보이게)
        cams[slot] = cam
        if cam.status == "연결됨":
            workers[slot] = dv.CamWorker(cam)
            workers[slot].start()

    drive = ps.load_drive_dir() if args.drive is None else args.drive
    target = cw.Target(ps.ROOT / "logs" / "hanbang" / "photos", args.task, args.folder, drive)
    print(f"저장: {target.base}" + (f" → 드라이브 {drive}" if drive else ""))
    reg = SimpleNamespace(cams=cams, cam_workers=workers)
    # 한방 '눈'이 이 창의 최신 화면으로 판단하게 (#150).
    # 다른 카메라 창이 이미 쓰는 자리는 쓰지 않는다 (두 창 화면이 섞이지 않게).
    taken = fs.others(workers)
    for slot in taken:
        print(f"화면 공유 안 함: {slots[slot]} — 다른 카메라 창이 이미 쓰는 중")
    mine = {k: v for k, v in workers.items() if k not in taken}
    fs.clear([s for s in ORDER if s not in taken])  # 지난번 강제 종료로 남은 파일 정리
    sharer = fs.Sharer(mine)
    sharer.start()
    print(f"화면 공유: {fs.SHARE_DIR} ({fs.WRITE_EVERY}초마다)")
    try:
        cw.CamWindow(reg, slots, target).run()  # 창은 이 프로그램의 맨 처음 스레드에서
    finally:
        sharer.stop()
        sharer.join(timeout=2.0)  # 쓰던 한 장이 끝나길 기다린 뒤 지움
        # 창을 닫으면 한방이 바로 '카메라 화면 없음'을 알게 (남이 쓰는 자리는 두기)
        for f in fs.clear(mine):
            print(f"화면 공유 파일을 지우지 못함: {f} (2초 뒤 '오래됨'으로 쓰이지 않음)")
        for w in workers.values():
            w.stop()
        for w in workers.values():
            w.join(timeout=1.0)
        for c in cams.values():
            c.close()


if __name__ == "__main__":
    main()
