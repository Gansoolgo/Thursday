"""손 위치 재기 - 위 카메라로 본 손을 매트 mm · 구역으로 터미널에 찍는다 (건넴 띠 정하기, #38).

앱과 같은 계산을 쓴다: MediaPipe 손 중심 (손 정지 · 구역 판단) + 손바닥 모델 (놓을 자리),
runtime.load_hand_judge (위 카메라 보정 · config/zones.yaml · 전달 칸) · palm.merge.
로봇은 움직이지 않는다 (카메라 읽기만).

실행 (Thursday 폴더에서, 카메라 bridge 를 먼저 켜고 앱은 끈다):
  .venv\\Scripts\\python.exe spikes\\hand_probe.py
  옵션: --cam 0 (0 = 위) · --every 0.3 (찍는 간격 초)
키 (터미널 창을 누른 채로): Enter = 지금 손 위치를 기록 · q = 끝
  기록은 logs/hand_probe/<날짜시각>.csv 에 쌓인다 (Claude 에게 이 파일을 읽어 달라고 하면 된다).
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
for _s in (sys.stdout, sys.stderr):  # 콘솔 글자표(cp949)에 없는 글자가 있어도 끝나지 않게
    _s.reconfigure(errors="replace")

ZONE_KO = {"human": "사람", "handover_band": "건넴 띠", "robot": "로봇"}


def key() -> str | None:
    """눌린 키 하나 (없으면 None). Windows 터미널에서만 키를 받는다."""
    try:
        import msvcrt
    except ImportError:
        return None
    if not msvcrt.kbhit():
        return None
    ch = msvcrt.getwch()
    return "enter" if ch in ("\r", "\n") else ch.lower()


def fmt(xy) -> str:
    return "-" if xy is None else f"({xy[0]:5.0f}, {xy[1]:5.0f})"


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--cam", type=int, default=0, help="bridge 카메라 번호 (0 = 위)")
    ap.add_argument("--every", type=float, default=0.3, help="터미널에 찍는 간격 (초)")
    a = ap.parse_args()

    from app.hw.camera import HP60CCamera
    from app.ui import ai
    from app.ui.v2.runtime import load_hand_judge
    from app.vision import backend, palm

    hand_model = ai.model_path("hand")
    if hand_model is None:
        sys.exit("MediaPipe 손 모델(hand_landmarker.task)이 없습니다.")
    find_palms = palm.default_palm_finder()
    if find_palms is None:
        print("손바닥 모델이 없어 손 중심만 잽니다 (models/hand3).", flush=True)
    size: dict = {}
    judge = load_hand_judge(frame_size=lambda: size.get("wh"))

    cam = HP60CCamera(a.cam)
    if cam.open(wait_s=2.0) != "연결됨":
        sys.exit(f"카메라 연결 실패: {cam.error}")
    out_dir = REPO / "logs" / "hand_probe"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{datetime.now():%Y%m%d_%H%M%S}.csv"
    f = path.open("w", newline="", encoding="utf-8-sig")
    w = csv.writer(f)
    w.writerow(
        [
            "no",
            "time",
            "hand",
            "center_x_mm",
            "center_y_mm",
            "zone",
            "near_arm",
            "handover_arm",
            "palm_x_mm",
            "palm_y_mm",
            "palm",
        ]
    )
    print(f"기록 파일: {path}\nEnter = 기록 · q = 끝\n", flush=True)

    rows: list[list] = []
    last_print, n = 0.0, 0
    try:
        while True:
            rgb, _depth = cam.read()
            if rgb is None:
                time.sleep(0.01)
                continue
            size["wh"] = (int(rgb.shape[1]), int(rgb.shape[0]))
            hands = backend.hand_centers(hand_model, rgb)
            if find_palms is not None:
                hands = palm.merge(hands, find_palms(rgb))
            views = judge(hands)
            rows = []
            if views is None:
                line = "구역을 모름 (보정 · 구역 파일 · 화면 크기 확인)" if hands else "손 없음"
            else:
                parts = []
                for i, (_h, v) in enumerate(zip(hands, views, strict=True), 1):
                    c = (v["x_mm"], v["y_mm"])
                    pm = v.get("palm_mm")
                    st = (
                        "손바닥 위"
                        if pm is not None
                        else "손바닥 아님"
                        if v.get("palm_down")
                        else "모름"
                        if "palm_mm" in v
                        else "-"
                    )
                    zone = ZONE_KO.get(v["zone"], v["zone"])
                    parts.append(
                        f"손{i} 중심 {fmt(c)} [{zone}] 팔 {v.get('arm') or '-'}"
                        + (f" · 전달칸 {v['handover_arm']}" if v.get("handover_arm") else "")
                        + f" | 손바닥 {fmt(pm)} {st}"
                    )
                    rows.append(
                        [
                            i,
                            *map(lambda x: round(x, 1), c),
                            v["zone"],
                            v.get("arm"),
                            v.get("handover_arm"),
                            *(("", "") if pm is None else (round(pm[0], 1), round(pm[1], 1))),
                            st,
                        ]
                    )
                line = "   ".join(parts) or "손 없음"
            now = time.monotonic()
            if now - last_print >= a.every:
                print(line, flush=True)
                last_print = now
            k = key()
            if k == "q":
                break
            if k == "enter":
                n += 1
                stamp = datetime.now().strftime("%H:%M:%S")
                for r in rows or [[0, "", "", "손 없음", "", "", "", "", ""]]:
                    w.writerow([n, stamp, *r])
                f.flush()
                print(f">>> 기록 {n}: {line}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        cam.close()
        f.close()
        print(f"\n끝. 기록 {n}개 → {path}", flush=True)


if __name__ == "__main__":
    main()
