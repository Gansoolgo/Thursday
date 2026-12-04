"""손목 카메라 집기 맞추기 1단계 시험 도구 (#183). 팔은 움직이지 않는다 — 사람이 세워 둔다.

하는 일
  live   손목 화면에 조각 마스크와 어긋남(mm · 도)을 띄운다. s = 사진 저장, q = 끝.
  calib  같은 보는 자세에서 찍은 사진들에 기준점을 클릭해 픽셀 ↔ mm 맞추기 값을 만든다.
  still  저장한 사진 한 장의 어긋남을 계산한다 (실물 8곳 시험).

순서 (사람)
  1. 팔을 보는 자세(집을 칸 위, 집게 수직)에 세워 두고 토크를 유지한다. 이 도구는 팔에 명령하지 않는다.
  2. 맞추기: 매트에 조각을 4곳 이상 (집게 기준 mm 를 자로 재서) 놓고 live 에서 s 로 저장.
     points.csv (image,x_mm,y_mm) 를 쓰고 calib 실행 → 사진마다 기준점(집을 칸 윗면 가운데) 클릭.
  3. 시험: 조각을 손으로 x · y 0 / ±5 / ±10mm 옮기며 live 숫자와 자로 잰 값을 비교.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py live --arm follower_1 --piece soma_l --target 1,0,0
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py calib --arm follower_1 logs\\wrist_align\\follower_1\\points.csv
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py still 사진.jpg --arm follower_1 --piece soma_l --target 1,0,0

맞추기 값은 logs/wrist_align/calib_<팔>.json 에 둔다 (Git 제외). 실물 확인 뒤 config 로 옮길지 정한다.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills.grasp import SHAPES  # noqa: E402
from app.vision import soma_pose as sp  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402

OUT = ROOT / "logs" / "wrist_align"
SLOT = {"follower_1": "left", "follower_2": "right"}  # config/devices.yaml cameras 자리
ROT = {"follower_1": 0, "follower_2": 180}  # 오른쪽 손목은 거꾸로 달림 (soma_seg_v1 데이터 카드)


def calib_path(arm: str) -> Path:
    return OUT / f"calib_{arm}.json"


def load_calib(arm: str) -> wa.WristCalib | None:
    p = calib_path(arm)
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    box = tuple(d["held_box_px"]) if d.get("held_box_px") else None
    return wa.WristCalib(H=np.array(d["H"], float), held_box_px=box)


def model_path() -> Path:
    import yaml

    cfg = yaml.safe_load((ROOT / "config/devices.yaml").read_text(encoding="utf-8"))
    return ROOT / cfg["models"]["soma_seg"] / "best.xml"


def piece_mask(rgb: np.ndarray, piece: str) -> np.ndarray | None:
    """그 조각 마스크 (같은 조각이 여럿이면 가장 큰 것)."""
    from app.vision.backend import soma_segmentation

    hits = [m for pid, _, m in soma_segmentation(model_path(), "CPU", rgb) if pid[:-2] == piece]
    return max(hits, key=lambda m: m.sum()) if hits else None


def posture_cells(piece: str, posture: int) -> tuple:
    return sp.resting_postures(SHAPES[piece])[posture].cells


def parse_target(text: str) -> tuple[int, int, int]:
    v = tuple(int(t) for t in text.split(","))
    if len(v) != 3:
        raise argparse.ArgumentTypeError("--target 은 x,y,z 칸 번호 (예: 1,0,0)")
    return v


def open_wrist(arm: str, src: str | None):
    from app.hw import usb_location as ul
    from app.ui import devices as dv
    from app.ui.cam_view import open_source, resolve

    slot = SLOT[arm]
    s = src or resolve(slot, dv.cam_default(slot), ul.list_cameras())
    if s == "none":
        raise SystemExit(f"{slot} 손목 카메라를 못 찾았습니다 (--src usb:<번호> 로 지정)")
    cam = open_source(s)
    if cam.status != "연결됨":
        raise SystemExit(f"{s}: {cam.status} {cam.error}")
    return cam


def rotate(rgb: np.ndarray, deg: int) -> np.ndarray:
    return np.ascontiguousarray(np.rot90(rgb, -(deg // 90))) if deg else rgb


def measure(rgb, a, calib):
    mask = piece_mask(rgb, a.piece)
    if calib is None:
        return mask, None
    cells = posture_cells(a.piece, a.posture)
    return mask, wa.measure_offset(mask, calib, cells, a.target, a.yaw)


def draw(rgb, mask, off, calib):
    import cv2

    img = rgb[:, :, ::-1].copy()
    if mask is not None:
        cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(img, cs, -1, (0, 0, 255), 2)
    if calib is not None:  # 집게 밑(원점) 표시
        o = np.linalg.inv(calib.H) @ [0, 0, 1]
        cv2.drawMarker(
            img, (int(o[0] / o[2]), int(o[1] / o[2])), (0, 255, 0), cv2.MARKER_CROSS, 30, 2
        )
    text = "no calib (run calib first)" if calib is None else "piece not found"  # cv2 글자는 영어만
    if off is not None:
        text = f"{off.status} dx {off.dx_mm:+.1f} dy {off.dy_mm:+.1f} mm  yaw {off.dyaw_deg:+.1f}  IoU {off.iou:.2f}"
    cv2.rectangle(img, (0, 0), (img.shape[1], 28), (0, 0, 0), -1)
    cv2.putText(img, text, (6, 20), 0, 0.6, (255, 255, 255), 1)
    return img


def cmd_live(a) -> int:
    import cv2

    calib = load_calib(a.arm)
    cam = open_wrist(a.arm, a.src)
    folder = OUT / a.arm
    folder.mkdir(parents=True, exist_ok=True)
    try:
        while True:
            rgb, _ = cam.read()
            if rgb is None:
                time.sleep(0.05)
                continue
            rgb = rotate(rgb, ROT[a.arm])
            mask, off = measure(rgb, a, calib)
            cv2.imshow("wrist_align", draw(rgb, mask, off, calib))
            k = cv2.waitKey(1) & 0xFF
            if k == ord("q"):
                break
            if k == ord("s"):
                p = folder / f"{time.strftime('%Y%m%d_%H%M%S')}.jpg"
                cv2.imwrite(str(p), rgb[:, :, ::-1])
                print("저장:", p, "" if off is None else off)
    finally:
        cam.close()
        cv2.destroyAllWindows()
    return 0


def click_point(img_bgr, title) -> tuple[float, float] | None:
    import cv2

    got = []
    cv2.namedWindow(title)
    cv2.setMouseCallback(
        title, lambda e, x, y, *_: got.append((x, y)) if e == cv2.EVENT_LBUTTONDOWN else None
    )
    while not got:
        cv2.imshow(title, img_bgr)
        if cv2.waitKey(30) & 0xFF == ord("q"):
            break
    cv2.destroyWindow(title)
    return (float(got[0][0]), float(got[0][1])) if got else None


def cmd_calib(a) -> int:
    import cv2

    rows = list(csv.DictReader(open(a.csv, encoding="utf-8-sig")))
    px, mm = [], []
    for r in rows:
        img = cv2.imread(str(Path(a.csv).parent / r["image"]))
        p = click_point(img, f"{r['image']}: click ({r['x_mm']}, {r['y_mm']} mm)")
        if p is not None:
            px.append(p)
            mm.append((float(r["x_mm"]), float(r["y_mm"])))
    calib = wa.fit_calib(px, mm)
    # 하나 빼고 맞춘 뒤 그 점 예측 차이 (맞추기 값이 얼마나 믿을 만한지)
    loo = []
    for i in range(len(px)):
        if len(px) - 1 < 4:
            break
        c = wa.fit_calib(px[:i] + px[i + 1 :], mm[:i] + mm[i + 1 :])
        loo.append(float(np.linalg.norm(wa.px_to_mm(c.H, [px[i]])[0] - mm[i])))
    OUT.mkdir(parents=True, exist_ok=True)
    out = {
        "arm": a.arm,
        "H": calib.H.tolist(),
        "points_px": px,
        "points_mm": mm,
        "leave_one_out_mm": loo,
    }
    calib_path(a.arm).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("저장:", calib_path(a.arm), "하나 빼고 예측 차이 mm:", [round(v, 2) for v in loo])
    return 0


def cmd_still(a) -> int:
    import cv2

    calib = load_calib(a.arm)
    if calib is None:
        raise SystemExit(f"맞추기 값이 없습니다: {calib_path(a.arm)}")
    rgb = cv2.imread(a.image)[:, :, ::-1]
    _, off = measure(rgb, a, calib)
    print(json.dumps(off.__dict__, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("live", "calib", "still"):
        p = sub.add_parser(name)
        p.add_argument("--arm", choices=sorted(SLOT), default="follower_1")
        if name == "calib":
            p.add_argument("csv")
            continue
        if name == "still":
            p.add_argument("image")
        else:
            p.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
        p.add_argument("--piece", default="soma_l")
        p.add_argument(
            "--posture", type=int, default=0, help="resting_postures 번호 (0 = 바닥에 눕힘)"
        )
        p.add_argument("--target", type=parse_target, default=(1, 0, 0), help="집을 칸 x,y,z")
        p.add_argument("--yaw", type=float, default=0.0, help="집게 기준 조각 방향 (도)")
    a = ap.parse_args(argv)
    return {"live": cmd_live, "calib": cmd_calib, "still": cmd_still}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
