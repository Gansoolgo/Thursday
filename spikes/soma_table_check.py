"""위 · 측면 카메라 사진 + #144 3D 맞춤 → 새 작업대 좌표(#167)의 조각 모서리 (spike, #167 · #144).

재석이형 7곳 시험(docs/records/experiments/2026-12-03_167_vision-position-check.md)을 3D 맞춤으로
다시 한다. 그 시험은 마스크 화소를 매트 바닥(z=0)으로 옮겨 윗면 높이만큼 6~12mm 밀렸다.
여기서는 조각을 3D 정육면체로 사진에 그려 맞추므로 높이가 저절로 들어간다.

좌표
- 보정값: #141 (spike/9-robot-calib) config/camera_calibration.yaml 의 12/02 17:29 front · side H.
  이미 새 작업대 좌표(D-16)다: 매트 왼쪽 아래 (0, 0), x 오른쪽, y 로봇 쪽. --calib 로 다른 파일.
- 맞춤 코드(soma_codex)는 "카메라 보정 좌표" (x, −y) 를 쓰므로 H 에 그 뒤집기를 더해 넘긴다.
- 모서리 A = 맨 아래층 칸 바닥 꼭짓점 중 x + y 가 가장 작은 것 (사용자 쪽 · 왼쪽, 기록과 같은 정의).
- 견줄 값 세 가지: 3D 맞춤 (위만 / 위+측면), 바닥 자세 맞춤, 재석이형 방법(마스크를 z=0 으로).

실행 (PowerShell, 레포 폴더에서). 팔은 움직이지 않는다 — 조각만 손으로 놓는다.
    .venv\\Scripts\\python.exe spikes/soma_table_check.py synth          # 가짜 사진으로 좌표 확인
    .venv\\Scripts\\python.exe spikes/soma_table_check.py capture        # HP60C 2대로 찍고 바로 계산
    .venv\\Scripts\\python.exe spikes/soma_table_check.py batch logs\\soma_table_check\\<날짜>\\spots.csv

capture: HP60C 2대를 꽂는다. bridge 가 켜져 있으면 bridge(0번 = 위, 1번 = 측면), 아니면 일반 USB 로
  컬러만 연다 (SDK 필요 없음). 창에서 m = 마커로 보정값 확인, w = 위 · 측면 바꾸기,
  Space = 찍기 → 콘솔에 모서리 A 눈금 x y 입력, q = 끝.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills.grasp import SHAPES  # noqa: E402
from app.vision import soma_pose as sp  # noqa: E402
from spikes import soma_codex as cx  # noqa: E402
from spikes.soma_keypoints import render_faces  # noqa: E402
from spikes.soma_multiview import View, fit_views  # noqa: E402

CUBE = cx.CUBE_MM
OUT = ROOT / "logs" / "soma_table_check"
# #141 config/camera_calibration.yaml (12/02 17:29, 새 작업대 좌표). 픽셀 → 작업대 mm.
H_TABLE = {
    "top": np.array(
        [
            [-1.6051704877, 0.0874487798, 922.9297549953],
            [-0.1809382592, 1.8979969259, -128.1419574162],
            [-5.2185e-06, 0.0008079001, 1.0],
        ]
    ),
    "side": np.array(
        [
            [-0.1716274485, 5.1024662898, -563.8140990005],
            [2.359679317, 0.8164252394, -544.7238869289],
            [-0.0002164095, 0.0038215203, 1.0],
        ]
    ),
}
YAML_NAME = {"top": "front", "side": "side"}
HP60C_INDEX = {"top": 0, "side": 1}
TO_FIT = np.diag([1.0, -1.0, 1.0])  # 작업대 → 맞춤 코드의 카메라 보정 좌표 (FRAME 원점 0,0)
SHADE = {1: 150, 2: 120, 3: 170, 4: 110, 5: 210, 6: 90}  # 가짜 사진 면 밝기 (윗면이 가장 밝게)
SPOTS = [(235, 321), (276, 263), (150, 330), (450, 330), (350, 250), (100, 360), (480, 360)]
KEYS = ("corner_flat_mask", "corner_floor", "corner_3d_top", "corner_3d_both")


def load_h(calib: str | None) -> dict[str, np.ndarray]:
    if not calib:
        return dict(H_TABLE)
    import yaml

    c = yaml.safe_load(Path(calib).read_text(encoding="utf-8"))["cameras"]
    return {k: np.array(c[v]["H"], float) for k, v in YAML_NAME.items() if v in c}


def camera(H_table: np.ndarray, size=(640, 480)) -> sp.CameraModel:
    return sp.CameraModel.from_homography(TO_FIT @ H_table, size)


def piece_center_from_corner(piece: str, corner_xy, yaw_deg: float = 0.0) -> np.ndarray:
    """모서리 A 를 이 자리에 둘 때 칸 무게중심 (바닥 자세 0번, yaw 0 은 SHAPES 그대로)."""
    cells = sp.resting_postures(SHAPES[piece])[0].cells
    boxes = sp._cube_corners(cells, yaw_deg, (0.0, 0.0), CUBE).reshape(-1, 3)
    bottom = boxes[boxes[:, 2] == 0]
    a = bottom[np.argmin(bottom[:, 0] + bottom[:, 1])]
    return np.asarray(corner_xy, float) - a[:2]


def fit_corner(fit: cx.TiltFit) -> np.ndarray:
    """맞춘 자세의 모서리 A (x, y) — 기울기 · 뜸까지 넣어 바닥(z 최소) 꼭짓점 중 x + y 최소."""
    x, y, gap, roll, pitch, yaw = fit.params
    boxes = sp._cube_corners(fit.cells, yaw, (x, y), CUBE).reshape(-1, 3)
    cr, cp = np.cos(np.deg2rad([roll, pitch]))
    sr, st = np.sin(np.deg2rad([roll, pitch]))
    tilt = np.array([[cp, st * sr, st * cr], [0, cr, -sr], [-st, cp * sr, cp * cr]])
    p = ((boxes - [x, y, 0]) * [1, -1, 1]) @ tilt.T
    p = p * [1, -1, 1] + [x, y, gap - p[:, 2].min()]
    low = p[p[:, 2] <= p[:, 2].min() + 3.0]
    return low[np.argmin(low[:, 0] + low[:, 1]), :2]


def floor_corner(seed: sp.PieceFit) -> np.ndarray:
    boxes = sp._cube_corners(seed.cells, seed.yaw_deg, seed.pose_mm[:2], CUBE).reshape(-1, 3)
    low = boxes[boxes[:, 2] == 0]
    return low[np.argmin(low[:, 0] + low[:, 1]), :2]


def mask_corner_flat(mask: np.ndarray, H_table: np.ndarray) -> np.ndarray:
    """재석이형 방법: 마스크 화소를 z=0 으로 옮겨 x + y 최소 (비교용)."""
    ys, xs = np.nonzero(mask)
    p = np.c_[xs, ys, np.ones(len(xs))] @ H_table.T
    p = p[:, :2] / p[:, 2:]
    return p[np.argmin(p[:, 0] + p[:, 1])]


def fit_3d(views: list, piece: str):
    scored = fit_views(views, piece, cx.FRAME)
    return scored, cx.refine(views, scored)


def fit_scene(masks: dict, grays: dict, piece: str, Hs: dict) -> dict:
    """masks · grays: {"top": ..., "side": ...} (side 는 없어도 됨)."""
    views = {k: View(masks[k], camera(Hs[k], masks[k].shape[::-1]), grays[k]) for k in masks}
    scored, top = fit_3d([views["top"]], piece)
    out = {
        "corner_flat_mask": mask_corner_flat(masks["top"], Hs["top"]).round(1).tolist(),
        "corner_floor": floor_corner(scored[0][1]).round(1).tolist(),
        "corner_3d_top": fit_corner(top).round(1).tolist(),
        "pose_top": dict(
            zip("x y gap roll pitch yaw".split(), np.round(top.params, 1).tolist(), strict=True)
        ),
        "iou_top": [round(v, 3) for v in top.ious],
    }
    if "side" in views and views["side"].ok:
        _, both = fit_3d([views["top"], views["side"]], piece)
        out |= {
            "corner_3d_both": fit_corner(both).round(1).tolist(),
            "pose_both": dict(
                zip(
                    "x y gap roll pitch yaw".split(), np.round(both.params, 1).tolist(), strict=True
                )
            ),
            "iou_both": [round(v, 3) for v in both.ious],
        }
        g, _ = cx.top_layer_grasp(both)
        if g is not None:
            out["grasp_contacts"] = cx.tilted_contacts(both, g).round(1).tolist()
    return out


def errors(res: dict, truth) -> dict:
    t = np.asarray(truth, float)
    return {k: round(float(np.linalg.norm(np.asarray(res[k]) - t)), 2) for k in KEYS if k in res}


def synth_image(piece, corner_xy, cam, yaw_deg=0.0, size=(480, 640)):
    center = piece_center_from_corner(piece, corner_xy, yaw_deg)
    cells = sp.resting_postures(SHAPES[piece])[0].cells
    lab = render_faces(cam, cx.FRAME, cells, yaw_deg, center, CUBE, size)
    gray = np.full(size, 200, np.uint8)
    for k, v in SHADE.items():
        gray[lab == k] = v
    return lab > 0, gray


def cmd_synth(a) -> int:
    Hs = load_h(a.calib)
    cams = {k: camera(H) for k, H in Hs.items()}
    for t in SPOTS:
        imgs = {k: synth_image(a.piece, t, c) for k, c in cams.items()}
        res = fit_scene(
            {k: m for k, (m, _) in imgs.items()}, {k: g for k, (_, g) in imgs.items()}, a.piece, Hs
        )
        print(t, json.dumps(errors(res, t)))
    return 0


def masks_from_photos(photos: dict, piece: str):
    from spikes.soma_codex import predicted_mask

    masks, grays = {}, {}
    for k, bgr in photos.items():
        m = predicted_mask(bgr, piece)  # 이 함수가 BGR → RGB 로 바꿔 모델에 넣는다
        if m is not None:
            masks[k], grays[k] = m, cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return masks, grays


def run_spot(photos: dict, truth, piece: str, Hs: dict) -> dict:
    masks, grays = masks_from_photos(photos, piece)
    if "top" not in masks:
        return {"status": "mask_missing_top", "truth": list(truth)}
    res = fit_scene(masks, grays, piece, Hs) | {"status": "ok", "truth": list(truth)}
    if "side" in photos and "side" not in masks:
        res["note"] = "측면 마스크 없음 (위만)"
    return res | {"err": errors(res, truth)}


def summarize(rows: list[dict]) -> None:
    ok = [r for r in rows if r["status"] == "ok"]
    print(f"\n{len(ok)}/{len(rows)}곳 계산됨 (모서리 A 차이, mm)")
    names = {
        "corner_flat_mask": "재석이형 방법 (z=0)",
        "corner_floor": "바닥 자세 맞춤 (위)",
        "corner_3d_top": "3D 맞춤 (위)",
        "corner_3d_both": "3D 맞춤 (위+측면)",
    }
    for k in KEYS:
        v = np.array([r["err"][k] for r in ok if k in r["err"]])
        if len(v):
            print(f"  {names[k]:<18} 중간값 {np.median(v):5.1f}  최대 {v.max():5.1f}  ({len(v)}곳)")


MARKERS_MM = {0: (540.0, 380.0), 1: (40.0, 380.0), 2: (40.0, 40.0), 3: (540.0, 40.0)}  # D-16, 12/16 80mm
HP60C_UVC_NAMES = ("ASJ ZNX_NVT",)  # spikes/detect.py 와 같은 이름 (컬러만, SDK 없이)


def marker_check(rgb: np.ndarray, H_table: np.ndarray) -> str:
    """매트 마커 중심을 H 로 옮겨 알려진 자리와 몇 mm 다른지. 보정값이 이 화면에 맞는지 확인용."""
    det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50))
    corners, ids, _ = det.detectMarkers(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
    if ids is None:
        return "마커를 못 찾음"
    errs = {}
    for c, i in zip(corners, ids.ravel(), strict=True):
        if int(i) in MARKERS_MM:
            q = np.r_[c[0].mean(axis=0), 1.0] @ H_table.T
            errs[int(i)] = round(float(np.linalg.norm(q[:2] / q[2] - MARKERS_MM[int(i)])), 1)
    if not errs:
        return "0~3번 마커가 안 보임"
    return f"마커별 차이 mm {errs} (5mm 안팎이면 보정값이 맞음)"


class _UVC:
    """HP60C 컬러를 일반 USB 카메라로 (bridge 없이). HP60CCamera 와 같은 read() 모양 (RGB 640x480).

    12/07 확인: DSHOW(USBCamera)로 열면 642x640 검은 화면(전부 0). MSMF 로 열면 영상이 나오지만
    642x640 에 위아래가 뒤집혀 있다 → 위아래 뒤집고 640x480 으로 줄이면 bridge 화면과 같아져
    12/02 보정값(H_TABLE)이 그대로 맞는다 (측면 0번 마커 4.7mm). 해상도를 정하면 프레임이 안 온다
    (spikes/hp60c/camera_view.py). 읽기가 멈추는 카메라가 있어 읽기는 따로 돌리고 기다림에 한도를 둔다.
    """

    def __init__(self, index: int, wait_s: float = 8.0):
        import threading

        import cv2

        self.cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
        self.frame, self.stop = None, False
        if not self.cap.isOpened():
            self.status, self.error = "연결 실패", f"카메라 {index} 번을 열 수 없습니다"
            return
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        t0 = time.time()
        while self.frame is None and time.time() - t0 < wait_s:
            time.sleep(0.05)
        ok = self.frame is not None and self.frame.mean() > 1
        self.status = "연결됨" if ok else "연결 실패"
        self.error = (
            ""
            if ok
            else f"카메라 {index} 번 화면이 {wait_s:.0f}초 안에 안 옴 (USB 구멍을 바꿔 보세요)"
        )

    def _loop(self):
        while not self.stop:
            ok, bgr = self.cap.read()
            if ok:
                self.frame = bgr

    def read(self):
        if self.frame is None:
            return None, None
        return fix_msmf(self.frame)[:, :, ::-1].copy(), None

    def close(self):
        self.stop = True  # 읽기가 멈춘 카메라는 스레드가 남을 수 있다 (daemon)
        try:
            self.cap.release()
        except Exception:  # noqa: BLE001
            pass


def fix_msmf(bgr: np.ndarray) -> np.ndarray:
    """MSMF 로 받은 HP60C 사진 → bridge 와 같은 640x480 (위아래 뒤집힘 · 크기)."""
    if bgr.shape[:2] == (642, 640):
        return cv2.resize(cv2.flip(bgr, 0), (640, 480), interpolation=cv2.INTER_AREA)
    return bgr


def open_cameras(source: str) -> dict:
    """{"top": 카메라, "side": 카메라}. bridge 가 있으면 bridge, 없으면 USB(컬러만)."""
    cams = {}
    if source in ("auto", "bridge"):
        from app.hw.camera import HP60CCamera

        for k, i in HP60C_INDEX.items():
            try:
                c = HP60CCamera(i)
                c.open(wait_s=0.5)
            except Exception as e:  # noqa: BLE001 — bridge 없으면 공유 메모리가 없음
                print(f"{k} bridge: {e}")
                continue
            print(f"{k} (bridge {i}): {c.status} {c.error}")
            if c.status == "연결됨":
                cams[k] = c
        if cams or source == "bridge":
            return cams
    from app.hw import usb_location as ul

    found = [
        c for c in ul.list_cameras() if any(n.lower() in c.name.lower() for n in HP60C_UVC_NAMES)
    ]
    print("USB 로 보이는 HP60C:", [(c.index, c.ports) for c in found])
    # 12/07 이 PC: 먼저 잡히는 것(허브 4-3)이 측면이었다 (측면 보정값으로 0번 마커 4.7mm).
    # 바뀌면 창에서 w 로 바꾸거나 --swap.
    for k, c in zip(("side", "top"), found, strict=False):
        cam = _UVC(c.index)
        print(f"{k} (USB {c.index}): {cam.status} {cam.error}")
        if cam.status == "연결됨":
            cams[k] = cam
    if len(cams) == 2:
        print("왼쪽 화면이 위 카메라가 아니면 창에서 w 를 눌러 바꾸세요.")
    return cams


def cmd_capture(a) -> int:
    Hs = load_h(a.calib)
    cams = open_cameras(a.source)
    if "top" not in cams:
        print("위 카메라를 못 열었습니다. HP60C 2대를 이 노트북에 꽂았는지 확인하세요.")
        return 2
    folder = OUT / time.strftime("%Y%m%d_%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    rows, n = [], 0
    with (folder / "spots.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["top", "side", "x", "y"])
        try:
            while True:
                frames = {k: c.read()[0] for k, c in cams.items()}
                if any(v is None for v in frames.values()):
                    cv2.waitKey(30)
                    continue
                view = np.hstack([cv2.resize(v[:, :, ::-1], (480, 360)) for v in frames.values()])
                cv2.imshow(
                    "soma_table_check  (Space=capture  m=marker check  w=swap  q=quit)", view
                )
                key = cv2.waitKey(30) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("w") and "side" in cams:
                    cams["top"], cams["side"] = cams["side"], cams["top"]
                    print("위 · 측면을 바꿨습니다 (왼쪽 화면 = 위)")
                    continue
                if key == ord("m"):
                    for k, v in frames.items():
                        print(k, marker_check(v, Hs[k]))
                    continue
                if key != ord(" "):
                    continue
                text = input("모서리 A 의 매트 눈금 x y (mm, 예: 235 321, 빈칸 = 취소): ").split()
                if len(text) != 2:
                    continue
                truth = (float(text[0]), float(text[1]))
                n += 1
                names = {}
                for k, v in frames.items():
                    names[k] = f"spot{n:02d}_{k}.jpg"
                    cv2.imwrite(str(folder / names[k]), v[:, :, ::-1])
                w.writerow([names["top"], names.get("side", ""), *truth])
                f.flush()
                r = run_spot({k: v[:, :, ::-1] for k, v in frames.items()}, truth, a.piece, Hs)
                rows.append(r)
                print(
                    f"spot{n:02d} {truth}:",
                    json.dumps(r.get("err", r["status"]), ensure_ascii=False),
                )
        finally:
            for c in cams.values():
                c.close()
            cv2.destroyAllWindows()
    (folder / "results.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    summarize(rows)
    print("저장:", folder)
    return 0


def cmd_batch(a) -> int:
    Hs = load_h(a.calib)
    base = Path(a.csv).parent
    rows = []
    with open(a.csv, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            photos = {"top": cv2.imread(str(base / r["top"]))}
            if r.get("side"):
                photos["side"] = cv2.imread(str(base / r["side"]))
            rows.append(run_spot(photos, (float(r["x"]), float(r["y"])), a.piece, Hs))
            print(r["top"], json.dumps(rows[-1].get("err", rows[-1]["status"]), ensure_ascii=False))
    summarize(rows)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--piece", default="soma_z")
    ap.add_argument("--calib", help="camera_calibration.yaml (D-16 작업대 좌표, front · side H)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("synth")
    c = sub.add_parser("capture")
    c.add_argument("--source", choices=("auto", "bridge", "usb"), default="auto")
    b = sub.add_parser("batch")
    b.add_argument("csv")
    a = ap.parse_args(argv)
    return {"synth": cmd_synth, "capture": cmd_capture, "batch": cmd_batch}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
