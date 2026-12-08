"""정면(위) · 측면 카메라 사진을 한 번에 저장 (#183, 12/09 가림 · 자세 사진).

팔에 명령하지 않는다. 사진만 저장한다.

HP60C 는 bridge(hp60c_bridge.exe)의 공유 메모리를 읽으므로 한방 앱이 켜진 채로 같이 쓸 수 있다.
bridge 는 켜져 있어야 한다 (한방에서 위 · 측면 화면이 나오면 켜져 있는 것).

쓰는 법: 장면을 만들고, 라벨을 적고 Enter. 같은 라벨로 한 번 더 찍으려면 그냥 Enter. q 면 끝.
라벨 예: S1 L0 clear / S1 L0 arm (팔이 가림) / S5 P1 clear
  (칸 · 조각과 자세 번호 · 상태. 자세 번호를 모르면 말로: S2 Z standing arm)

저장: logs/scene_photos/<날짜_시각>/ 아래 번호_라벨_top.jpg · _side.jpg · 깊이 _depth.npy,
photos.jsonl (라벨 · 시각). logs/ 는 Git 에 올라가지 않는다.

실행 (PowerShell, 레포 폴더에서):
    ..\\Thursday-v2int\\.venv\\Scripts\\python.exe -X utf8 spikes\\scene_photo.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = ROOT / "logs" / "scene_photos"
SOURCES = {"top": "hp60c:0", "side": "hp60c:1"}  # app.hw.hub.HP60C_RULE 과 같음
FRESH_WAIT_S = 2.0


def safe_name(label: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", label.strip()).strip("_") or "photo"


def fresh_frame(cam, wait_s: float = FRESH_WAIT_S, sleep=time.sleep, clock=time.monotonic):
    """부른 뒤 새로 온 (rgb, depth). bridge 가 멈춰 같은 화면만 있으면 (None, None).

    frame_seq 가 없는 카메라(USB)는 몇 장 버리고 마지막 것을 쓴다.
    """
    rgb, depth = cam.read()
    first = getattr(cam, "frame_seq", None)
    if first is None:
        for _ in range(8):
            rgb, depth = cam.read()
        return rgb, depth
    end = clock() + wait_s
    while clock() < end:
        sleep(0.05)
        rgb, depth = cam.read()
        if cam.frame_seq != first:
            return rgb, depth
    return None, None


def save_shot(cams: dict, folder: Path, n: int, label: str, **kw) -> tuple[list[str], list[str]]:
    """카메라마다 한 장 저장 → (저장한 파일 이름, 못 찍은 카메라 이름)."""
    import cv2

    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{n:03d}_{safe_name(label)}"
    saved, missing = [], []
    for name, cam in cams.items():
        rgb, depth = fresh_frame(cam, **kw)
        if rgb is None:
            missing.append(name)
            continue
        file = f"{stem}_{name}.jpg"
        # imwrite 는 한글 경로에서 조용히 실패해 인코딩해서 직접 쓴다
        cv2.imencode(".jpg", rgb[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tofile(
            str(folder / file)
        )
        saved.append(file)
        if depth is not None:
            np.save(folder / f"{stem}_{name}_depth.npy", depth)
    row = {"n": n, "label": label, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "files": saved}
    with (folder / "photos.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return saved, missing


def run(cams: dict, folder: Path, ask=input, say=print) -> int:
    n, label = 0, ""
    while True:
        text = ask(f"라벨 [{label}] (q = 끝): ").strip()
        if text.lower() == "q":
            return n
        label = text or label
        if not label:
            say("  첫 장은 라벨을 적어야 합니다 (예: S1 L0 clear)")
            continue
        n += 1
        saved, missing = save_shot(cams, folder, n, label)
        say(f"  저장 {len(saved)}장: {', '.join(saved)}")
        if missing:
            say(f"  못 찍음: {', '.join(missing)} — bridge 창과 USB 를 확인하세요")


def open_cameras(sources: dict[str, str]) -> dict:
    from app.hw.hub import make_camera

    cams = {}
    for name, source in sources.items():
        cam = make_camera(source)
        cam.open()
        if cam.status != "연결됨":
            for other in cams.values():
                other.close()
            raise SystemExit(f"{name} ({source}): {cam.status} {cam.error}")
        cams[name] = cam
    return cams


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--top", default=SOURCES["top"], help="hp60c:<번호> 또는 usb:<번호>")
    ap.add_argument("--side", default=SOURCES["side"])
    ap.add_argument("--out", type=Path, help="저장 폴더 (기본 logs/scene_photos/<날짜_시각>)")
    a = ap.parse_args(argv)
    folder = a.out or OUT / time.strftime("%Y%m%d_%H%M%S")
    cams = open_cameras({"top": a.top, "side": a.side})
    print("저장 폴더:", folder)
    print("첫 장을 찍은 뒤 열어서 top 이 위에서, side 가 옆에서 본 사진인지 확인하세요.")
    try:
        n = run(cams, folder)
    finally:
        for cam in cams.values():
            cam.close()
    print(f"끝: {n}번 찍음 → {folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
