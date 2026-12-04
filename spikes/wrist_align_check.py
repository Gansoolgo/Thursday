"""손목 카메라 집기 맞추기 1단계 시험 도구 (#183). 팔은 움직이지 않는다 — 사람이 세워 둔다.

하는 일
  live   손목 화면에 조각 마스크와 어긋남(mm · 도)을 띄운다. s = 사진 저장, q = 끝.
  calib  같은 보는 자세에서 찍은 사진들에 기준점을 클릭해 픽셀 ↔ mm 맞추기 값을 만든다.
  still  저장한 사진 한 장의 어긋남을 계산한다 (실물 8곳 시험).
  capture 사람이 팔을 움직이다 멈추면 자동으로 사진 · 마스크 · 팔 관절 각도를 남긴다.
         관절은 읽기만 한다 (토크 · 설정을 쓰지 않음). 토크는 사람이 한방에서 끄고 한방 연결을 끊은 뒤.
  ref    capture 폴더의 정답 사진 1장 + 조금씩 옮긴 사진들로 '정답 사진과 비교' 값을 만들고
         하나씩 빼서 맞는지 본다 (옮긴 양은 관절 각도로 계산, 자 필요 없음).

순서 (사람)
  1. 팔을 보는 자세(집을 칸 위, 집게 수직)에 세워 두고 토크를 유지한다. 이 도구는 팔에 명령하지 않는다.
  2. 맞추기: 매트에 조각을 4곳 이상 (집게 기준 mm 를 자로 재서) 놓고 live 에서 s 로 저장.
     points.csv (image,x_mm,y_mm) 를 쓰고 calib 실행 → 사진마다 기준점(집을 칸 윗면 가운데) 클릭.
  3. 시험: 조각을 손으로 x · y 0 / ±5 / ±10mm 옮기며 live 숫자와 자로 잰 값을 비교.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py live --arm follower_1 --piece soma_l --target 1,0,0
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py calib --arm follower_1 logs\\wrist_align\\follower_1\\points.csv
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py still 사진.jpg --arm follower_1 --piece soma_l --target 1,0,0
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py capture --arm follower_1
    .venv\\Scripts\\python.exe spikes/wrist_align_check.py ref logs\\wrist_align\\follower_1\\capture_<시각> --ref 001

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


class JointReader:
    """팔 관절 각도를 **읽기만** 한다 (모터에 아무것도 쓰지 않음).

    SOFollower.connect() 는 모터 설정을 쓰고 토크를 켜므로 쓰지 않는다. 같은 설정으로 버스만
    만들어 포트를 열고(모터 응답 확인만) Present_Position 만 읽는다. 닫을 때도 토크는 건드리지 않는다.
    토크가 켜져 있으면 손으로 못 움직이니, 토크는 사람이 한방에서 끄고 한방 연결을 끊은 뒤 쓴다.
    """

    def __init__(self, arm: str):
        import yaml
        from lerobot.robots.so_follower import SOFollower, SOFollowerRobotConfig

        from app.hw import robot as rb

        cfg = yaml.safe_load((ROOT / "config/devices.yaml").read_text(encoding="utf-8"))
        slot = next(v for v in cfg["robots"].values() if v.get("id") == arm)
        port = rb.pick_port(rb.find_ports(), slot.get("port"), slot.get("serial"))
        if port is None:
            raise SystemExit(f"{arm} 포트를 못 찾았습니다 (USB 연결 · 한방 연결 끊기 확인)")
        # disable_torque_on_disconnect=False: SOFollower 는 지워질 때(__del__) disconnect 를 부르는데,
        # 기본값(True)이면 그때 토크를 끈다 → 꼭 False. dev 도 들고 있어야 바로 지워지지 않는다.
        cfg_r = SOFollowerRobotConfig(
            port=port, id=arm, use_degrees=True, disable_torque_on_disconnect=False
        )
        self.dev = SOFollower(cfg_r)
        self.bus, self.port = self.dev.bus, port
        try:
            self.bus.connect(handshake=True)  # 포트 열기 + 모터 응답 확인 (쓰기 없음)
        except ConnectionError as e:
            raise SystemExit(
                f"{port} 를 열 수 없습니다 — 한방(0-7)에서 {arm} 를 '끊기' 했는지 확인하세요.\n{e}"
            ) from None

    def read(self) -> list[float] | None:
        from app.hw.robot import JOINTS

        try:
            pos = self.bus.sync_read("Present_Position")
            return [round(float(pos[n]), 2) for n in JOINTS]
        except Exception as e:  # 한 번 못 읽어도 사진은 계속 (같은 문구는 한 번만 출력)
            if str(e) != getattr(self, "_last_err", None):
                print("관절 읽기 실패:", e)
                self._last_err = str(e)
            return None

    def close(self) -> None:
        try:
            self.bus.disconnect(disable_torque=False)  # 토크는 건드리지 않음
        except Exception:
            pass


def all_masks(rgb: np.ndarray) -> list[tuple[str, float, np.ndarray]]:
    from app.vision.backend import soma_segmentation

    return soma_segmentation(model_path(), "CPU", rgb)


def cmd_capture(a) -> int:
    """팔을 사람이 움직이고, 멈추면 자동으로 사진 · 마스크 · 관절 각도를 남긴다."""
    import cv2

    cam = open_wrist(a.arm, a.src)
    joints = None if a.no_joints else JointReader(a.arm)
    folder = OUT / a.arm / time.strftime("capture_%Y%m%d_%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    log = open(folder / "captures.jsonl", "a", encoding="utf-8")
    prev, still_since, last_saved, last_q, flash = None, None, None, None, 0.0
    n = 0
    print("저장 폴더:", folder)
    try:
        while True:
            rgb, _ = cam.read()
            if rgb is None:
                time.sleep(0.05)
                continue
            rgb = rotate(rgb, ROT[a.arm])
            small = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (80, 60)).astype(float)
            now = time.time()
            moving = prev is not None and np.abs(small - prev).mean() > a.still_diff
            prev = small
            still_since = None if moving else (still_since or now)
            still = still_since is not None and now - still_since >= a.still_s
            hits = all_masks(rgb)
            # 마지막 저장과 충분히 다른가 (화면 또는 관절)
            q = joints.read() if (joints and still) else None
            new = last_saved is None or np.abs(small - last_saved).mean() > a.new_diff
            if q is not None and last_q is not None:
                new = new or np.abs(np.subtract(q, last_q)).max() > a.new_deg
            k = cv2.waitKey(1) & 0xFF
            manual = k == ord("s")
            if k == ord("q"):
                break
            if (still and new and hits) or manual:
                n += 1
                name = f"{n:03d}"
                cv2.imwrite(str(folder / f"{name}.jpg"), rgb[:, :, ::-1])
                masks = {pid: m for pid, _, m in hits}
                if masks:
                    np.savez_compressed(folder / f"{name}_masks.npz", **masks)
                q = q if q is not None else (joints.read() if joints else None)
                row = {
                    "image": f"{name}.jpg",
                    "time": round(now, 2),
                    "arm": a.arm,
                    "joints": q,
                    "pieces": [(pid, round(float(s), 3), int(m.sum())) for pid, s, m in hits],
                    "manual": manual,
                }
                log.write(json.dumps(row, ensure_ascii=False) + "\n")
                log.flush()
                last_saved, last_q, flash = small, q, now
                print("저장", name, row["pieces"], "관절", q)
            img = rgb[:, :, ::-1].copy()
            for _, _, m in hits:
                cs, _ = cv2.findContours(
                    m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                cv2.drawContours(img, cs, -1, (0, 0, 255), 2)
            state = "SAVED" if now - flash < 0.8 else ("still" if still else "moving")
            text = f"{state}  saved {n}  pieces {len(hits)}  (s = save, q = quit)"
            cv2.rectangle(img, (0, 0), (img.shape[1], 28), (0, 0, 0), -1)
            color = (0, 255, 0) if state == "SAVED" else (255, 255, 255)
            cv2.putText(img, text, (6, 20), 0, 0.6, color, 1)
            cv2.imshow("wrist_capture", img)
    finally:
        log.close()
        cam.close()
        if joints:
            joints.close()
        cv2.destroyAllWindows()
    print(f"끝: {n}장 → {folder}")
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


def moves_from_ref(
    rows: list[dict], ref_i: int, arm: str
) -> list[tuple[float, float, float, float]]:
    """captures.jsonl 줄마다 정답 사진 대비 집게가 움직인 양 (dx, dy, dz mm · dyaw 도, 정답 집게 기준)."""
    from app.skills import ik

    off = ik.CALIB_MAT[arm].offsets_deg
    m0 = ik.fk(np.array(rows[ref_i]["joints"][:5]), offsets_deg=off)
    R0, p0 = m0[:3, :3], m0[:3, 3]
    out = []
    for r in rows:
        m = ik.fk(np.array(r["joints"][:5]), offsets_deg=off)
        d = R0.T @ (m[:3, 3] - p0)
        Rr = R0.T @ m[:3, :3]
        out.append(
            (
                float(d[0]),
                float(d[1]),
                float(d[2]),
                float(np.degrees(np.arctan2(Rr[1, 0], Rr[0, 0]))),
            )
        )
    return out


def load_piece_mask(folder: Path, image: str, piece: str | None) -> np.ndarray | None:
    p = folder / (Path(image).stem + "_masks.npz")
    if not p.exists():
        return None
    z = np.load(p)
    keys = [piece] if piece else list(z.files)
    ms = [z[k].astype(bool) for k in keys if k in z.files]
    return max(ms, key=lambda m: m.sum()) if ms else None


def cmd_ref(a) -> int:
    """capture 폴더: 정답 사진 1장 + 조금씩 옮겨 찍은 사진 → 정답 비교 값을 만들고, 나머지로 맞는지 본다.

    사진마다 관절 각도(fk)로 '정답에서 얼마나 옮겼는지'를 알기 때문에 자로 잴 필요가 없다.
    맞추기에 쓰는 사진: 높이 차 --max-dz 이내. 그중 돌림 1.5° 미만은 옮김, 옮김 3mm 미만은 돌림.
    """
    folder = Path(a.folder)
    rows = [
        json.loads(s)
        for s in (folder / "captures.jsonl").read_text(encoding="utf-8").splitlines()
        if s
    ]
    names = [r["image"] for r in rows]
    ref_i = names.index(a.ref if a.ref.endswith(".jpg") else f"{a.ref}.jpg")
    if any(r["joints"] is None for r in rows):
        raise SystemExit(
            "관절 각도 없는 줄이 있습니다 (capture --no-joints 로 찍은 폴더는 쓸 수 없음)"
        )
    mv = moves_from_ref(rows, ref_i, rows[ref_i]["arm"])
    masks = [load_piece_mask(folder, n, a.piece) for n in names]
    if masks[ref_i] is None:
        raise SystemExit(f"정답 사진에 조각 마스크가 없습니다: {names[ref_i]}")
    use = [
        i
        for i in range(len(rows))
        if i != ref_i and masks[i] is not None and abs(mv[i][2]) <= a.max_dz
    ]
    shift = [i for i in use if abs(mv[i][3]) < 1.5 and 0 < np.hypot(*mv[i][:2]) <= 15]
    turn = [i for i in use if abs(mv[i][3]) >= 1.5 and np.hypot(*mv[i][:2]) < 3]
    report = []
    for i in use:  # 하나씩 빼고 맞춘 뒤 그 사진으로 확인
        s = [(masks[j], mv[j][:2]) for j in shift if j != i]
        y = [(masks[j], mv[j][3]) for j in turn if j != i]
        try:
            ref = wa.fit_ref(masks[ref_i], s, y)
        except ValueError as e:
            report.append({"image": names[i], "error": str(e)})
            continue
        off = wa.compare_ref(ref, masks[i])
        want = (-mv[i][0], -mv[i][1], -mv[i][3])
        got = (off.dx_mm, off.dy_mm, off.dyaw_deg)
        report.append(
            {
                "image": names[i],
                "moved": [round(v, 1) for v in mv[i]],
                "status": off.status,
                "want": [round(v, 1) for v in want],
                "got": [round(v, 1) for v in got],
                "err_mm": round(float(np.hypot(got[0] - want[0], got[1] - want[1])), 1),
                "err_deg": round(got[2] - want[2], 1),
                "iou": round(off.iou, 2),
            }
        )
    for r in report:
        print(json.dumps(r, ensure_ascii=False))
    errs = [r["err_mm"] for r in report if r.get("status") == "OK"]
    print(f"정답 {names[ref_i]} · 옮김 {len(shift)}장 · 돌림 {len(turn)}장 · 확인 {len(report)}장")
    if errs:
        print(f"고칠 양 차이 mm: 가운데 {np.median(errs):.1f}, 최대 {max(errs):.1f}")
    (folder / f"ref_{Path(names[ref_i]).stem}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--arm", choices=sorted(SLOT), default="follower_1")
    c.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
    c.add_argument("--no-joints", action="store_true", help="팔 각도는 안 읽음 (카메라만)")
    c.add_argument("--still-s", type=float, default=1.0, help="이만큼 멈춰 있으면 저장 (초)")
    c.add_argument("--still-diff", type=float, default=2.0, help="화면 변화 문턱 (밝기 평균)")
    c.add_argument(
        "--new-diff", type=float, default=6.0, help="지난 저장과 이만큼 달라야 새로 저장"
    )
    c.add_argument("--new-deg", type=float, default=2.0, help="또는 관절이 이만큼 (도) 바뀌면")
    r = sub.add_parser("ref")
    r.add_argument("folder", help="capture 폴더 (captures.jsonl 이 있는 곳)")
    r.add_argument("--ref", default="001", help="정답 사진 번호 (예: 001)")
    r.add_argument("--piece", help="조각 이름 (없으면 사진에서 가장 큰 조각)")
    r.add_argument("--max-dz", type=float, default=3.0, help="정답과 높이 차가 이 안인 사진만 (mm)")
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
    cmds = {
        "live": cmd_live,
        "calib": cmd_calib,
        "still": cmd_still,
        "capture": cmd_capture,
        "ref": cmd_ref,
    }
    return cmds[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
