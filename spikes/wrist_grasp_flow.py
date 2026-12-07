"""모든 카메라로 집기 준비 (#183): 위 · 옆 카메라로 찾기 → 손목 카메라로 맞추기 → 집을 자리.

팔에 명령하지 않는다. 계산 · 사진 읽기만 한다. 팔은 사람이 움직인다 (AGENTS.md 4번).
  - 보는 자세 · 고친 자세: 한방에 관절값을 넣고 사람이 '이 자세로 가기'.
  - 실제 관절: 한방 '지금 자세 저장'으로 읽어 --joints 로 넘긴다 (팔이 명령한 각도에 정확히 안 감, 12/07).
  - 집기: 마지막에 나오는 spikes/ik_pick_place.py 명령을 사람이 실행한다 (한방은 먼저 끈다).

정답 사진 (ref)
  12/07 실물 시험 2 (조각 L 을 (100, 265) 에 고정, 팔을 17자세로 옮겨 찍음)의 정답 1장 + 맞추기 8장.
  정답 사진은 '조각에 대한 집게 자리'가 같으면 매트 어디서든 같아 보인다 → 조각이 다른 곳 · 다른 각도에
  있어도 위 카메라로 찾은 자세만큼 옮기고 돌린 자리에서 같은 사진을 기대한다.
  이 정답은 L 을 눕힌 바닥 자세 0번 하나뿐이다. 다른 조각 · 자세는 정답 사진을 새로 찍어야 한다.

순서 (PowerShell, 레포 폴더에서)
    .venv\\Scripts\\python.exe spikes/wrist_grasp_flow.py ref                      # 정답 만들기 (한 번)
    .venv\\Scripts\\python.exe spikes/wrist_grasp_flow.py find                     # 위 · 옆 카메라로 찾기
    .venv\\Scripts\\python.exe spikes/wrist_grasp_flow.py find --corner 150 300 --yaw 20   # 카메라 없이
    .venv\\Scripts\\python.exe spikes/wrist_grasp_flow.py align --joints -28.5 22.6 -10.4 89.8 -19.8
        → 손목 사진 1장으로 고칠 양 · 다음 자세. 1mm 안이면 집을 자리와 ik_pick_place 명령.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import wrist_align as wa  # noqa: E402
from spikes import wrist_align_check as wc  # noqa: E402
from spikes import wrist_ruler_ui as ui  # noqa: E402

OUT = ROOT / "logs" / "wrist_grasp"
REF_FOLDER = wc.OUT / "follower_1" / "ruler_20261207_102936"
REF_PIECE = "soma_l"
CUBE = 25.0
STOP_MM = 1.0  # 고칠 양이 이 안이면 맞춤 끝 → 집기
MAX_STEPS = 4  # 이만큼 고쳐도 안 줄면 멈추고 사람이 본다
MATCH_RMS_MM = 6.0  # 위 카메라 칸 배치가 정답 조각과 이보다 다르면 다른 조각 · 뒤집힘으로 본다
MAX_OPEN_MM = CUBE + 5  # 집게 최대 벌림 (soma_codex.top_layer_grasp 와 같음)
# ik_pick_place 로 집기를 실제 팔로 확인한 범위 (그 파일 CHECKED_AREA 와 같음)
CHECKED = {"follower_1": ((95.0, 255.0), (260.0, 375.0))}


@dataclass(frozen=True)
class RefSet:
    """정답 사진과, 그때 조각 · 집게 자리 (매트 mm)."""

    ref: wa.WristRef
    g_ref: np.ndarray  # 정답 사진 때 실제 집게 끝 (x, y, z) — 실제 관절 fk
    foot: np.ndarray  # 정답 조각 칸 가운데 (N, 2)
    grasp: np.ndarray  # 정답 조각에서 집을 칸 가운데 (x, y)
    grasp_yaw: float  # 그 칸을 집을 때 닫히는 방향 (°)
    view_yaw: float  # 정답 사진 때 닫히는 방향 (°, 명령값)
    view_z: float  # 정답 사진 때 명령한 높이 (mm)
    arm: str
    piece: str


# ---------------- 조각 칸 배치 ----------------
def cell_centers(cells, yaw_deg: float, center_xy) -> np.ndarray:
    """칸 가운데 (N, 2). soma_pose 와 같은 방식으로 놓는다 (center = 칸 무게중심)."""
    from app.vision import soma_pose as sp

    return sp._cube_corners(cells, yaw_deg, tuple(center_xy), CUBE).mean(axis=1)[:, :2]


def ref_footprint(piece: str, corner_xy, yaw_deg: float = 0.0):
    """모서리 A 를 corner 에 둔 바닥 자세 0번 → (칸들, 칸 가운데 (N, 2), 무게중심)."""
    from app.vision import soma_pose as sp
    from spikes import soma_table_check as stc

    cells = sp.resting_postures(wc.SHAPES[piece])[0].cells
    center = stc.piece_center_from_corner(piece, corner_xy, yaw_deg)
    return cells, cell_centers(cells, yaw_deg, center), center


def match_footprint(foot_ref: np.ndarray, foot_now: np.ndarray) -> tuple[float, np.ndarray, float]:
    """정답 칸 배치를 돌리고(θ) 옮겨(t) 지금 배치에 맞춤 → (θ°, t, 남는 차이 rms mm).

    칸 짝은 모든 순서를 해 본다 (칸 4개 → 24가지). 거울상(뒤집힌 조각)은 돌리기만으로 안 맞아 rms 가 크다.
    """
    a, b = np.asarray(foot_ref, float), np.asarray(foot_now, float)
    if a.shape != b.shape:
        return 0.0, np.zeros(2), math.inf
    best = (0.0, np.zeros(2), math.inf)
    for perm in itertools.permutations(range(len(b))):
        bb = b[list(perm)]
        ca, cb = a.mean(0), bb.mean(0)
        h = (a - ca).T @ (bb - cb)
        th = math.atan2(h[0, 1] - h[1, 0], h[0, 0] + h[1, 1])
        r = rot(math.degrees(th))
        t = cb - r @ ca
        rms = float(np.sqrt(((a @ r.T + t - bb) ** 2).sum(1).mean()))
        if rms < best[2]:
            best = (math.degrees(th), t, rms)
    return best


def rot(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[c, -s], [s, c]])


def wrap90(deg: float) -> float:
    """닫히는 방향은 180° 돌려도 같다 → (-90, 90]. 앞뒤로 닫힘은 +90 (ik_pick_place 안내와 같게)."""
    return -((-deg + 90.0) % 180.0 - 90.0)


def wrap180(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


# ---------------- 정답 ----------------
def ref_grasp(piece: str, corner_xy) -> tuple[np.ndarray, float]:
    """정답 조각에서 집을 칸: plan_grasps 의 첫 후보 (무게중심에 가까운 순)."""
    from app.skills.grasp import plan_grasps

    cells, _, center = ref_footprint(piece, corner_xy)
    gs = plan_grasps(cells, tuple(center), 0.0, CUBE, MAX_OPEN_MM)
    if not gs:
        raise SystemExit(f"{piece}: 집을 자리가 없습니다")
    return np.array(gs[0].center_mm[:2]), wrap90(float(gs[0].yaw_deg))


def build_ref(folder: Path = REF_FOLDER, piece: str = REF_PIECE) -> RefSet:
    """팔 방식 시험 폴더 → RefSet. 마스크는 jpg 에서 지금 손목 마스크(상자 넓힘)로 다시 딴다."""
    import cv2

    rows = [
        json.loads(s)
        for s in (folder / "captures.jsonl").read_text(encoding="utf-8-sig").splitlines()
        if s.strip()
    ]
    arm = wc.folder_arm(folder, rows)
    plan = wc.actual_plan(folder, rows, arm)
    masks = []
    for r in rows:
        bgr = cv2.imread(str(folder / r["image"]))
        masks.append(ui.pick_mask(wc.all_masks(bgr[:, :, ::-1]), piece))
    roles = [p[0] for p in plan]
    i0 = roles.index("ref")
    cal = [
        (masks[i], (-plan[i][1], -plan[i][2]))
        for i in range(len(plan))
        if roles[i] == "calib" and masks[i] is not None
    ]
    ref = wa.fit_ref(masks[i0], cal)
    acts = {}
    for s in (folder / "joints_actual.jsonl").read_text(encoding="utf-8-sig").splitlines():
        if s.strip():
            j = json.loads(s)
            acts[j["n"]] = j["actual"]
    g_ref = wc.grip_mat(acts[i0 + 1], arm)
    _, foot, _ = ref_footprint(piece, ui.CORNER0)
    grasp, gyaw = ref_grasp(piece, ui.CORNER0)
    return RefSet(ref, g_ref, foot, grasp, gyaw, ui.VIEW_YAW, ui.ARM_Z, arm, piece)


def ref_path(arm: str, piece: str) -> Path:
    return OUT / f"ref_{piece}_{arm}.npz"


def save_ref(rs: RefSet, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        mask=rs.ref.mask,
        J=rs.ref.J,
        k_yaw=rs.ref.k_yaw,
        g_ref=rs.g_ref,
        foot=rs.foot,
        grasp=rs.grasp,
        meta=json.dumps(
            {
                "grasp_yaw": rs.grasp_yaw,
                "view_yaw": rs.view_yaw,
                "view_z": rs.view_z,
                "arm": rs.arm,
                "piece": rs.piece,
            }
        ),
    )


def load_ref(path: Path) -> RefSet:
    d = np.load(path)
    m = json.loads(str(d["meta"]))
    ref = wa.WristRef(d["mask"].astype(bool), d["J"], float(d["k_yaw"]))
    return RefSet(
        ref,
        d["g_ref"],
        d["foot"],
        d["grasp"],
        m["grasp_yaw"],
        m["view_yaw"],
        m["view_z"],
        m["arm"],
        m["piece"],
    )


# ---------------- 단계 계산 ----------------
def ik_joints(arm: str, x, y, z, yaw, seed=None, from_folded=False) -> list[float] | None:
    """매트 자리 → 한방에 넣을 관절 5개. 못 닿으면 None."""
    from app.skills import ik

    seed = list(seed)[:5] if seed is not None else list(ui.ARM_SEED)
    r = ik.mat_to_joints(arm, x, y, z, yaw, seed_deg=seed, from_folded=from_folded)
    if r is None or r.pos_err_mm > 0.5:
        return None
    return [round(float(v), 1) for v in r.q_deg]


def view_target(rs: RefSet, theta: float, t: np.ndarray) -> dict:
    """찾은 조각 자세 (θ, t) → 정답 사진과 같아 보일 집게 자리 (명령 높이 · 방향)."""
    xy = rot(theta) @ rs.g_ref[:2] + t
    return {
        "x": round(float(xy[0]), 2),
        "y": round(float(xy[1]), 2),
        "z": rs.view_z,
        "yaw": round(wrap180(rs.view_yaw + theta), 2),
    }


def grasp_from(rs: RefSet, theta: float, t: np.ndarray) -> dict:
    xy = rot(theta) @ rs.grasp + t
    return {
        "x": round(float(xy[0]), 1),
        "y": round(float(xy[1]), 1),
        "yaw": round(wrap90(rs.grasp_yaw + theta), 1),
    }


def align_step(rs: RefSet, mask, q_actual, theta: float) -> dict:
    """손목 사진 1장 + 실제 관절 → 고칠 양 · 다음 보는 자세 · (끝났으면) 집을 자리.

    compare_ref 의 고칠 양은 정답 사진 방향(조각 θ=0) 기준 → θ 만큼 돌려 매트로.
    조각 자세는 '고친 집게 자리 = 정답 사진 때 집게 자리' 로 다시 잡는다 (위 카메라 값보다 정확).
    돌림(dyaw)은 실물로 확인 안 함 (정답 시험에 돌린 사진 없음) → 보여 주기만, 자세에 안 넣음.
    """
    off = wa.compare_ref(rs.ref, mask)
    out = {"status": off.status}
    if off.status != "OK":
        return out
    corr = np.array([off.dx_mm, off.dy_mm])
    g_now = wc.grip_mat(q_actual, rs.arm)
    target = g_now[:2] + rot(theta) @ corr
    t_new = target - rot(theta) @ rs.g_ref[:2]  # 고친 자리에서 다시 잡은 조각 자리
    dist = float(np.hypot(*corr))
    view = view_target(rs, theta, t_new)
    out |= {
        "corr_mm": [round(float(v), 2) for v in rot(theta) @ corr],
        "dist_mm": round(dist, 2),
        "dyaw_deg_unused": round(off.dyaw_deg, 1),
        "iou": round(off.iou, 3),
        "grip_now": [round(float(v), 1) for v in g_now],
        "next_view": view,
        "next_joints": ik_joints(
            rs.arm, view["x"], view["y"], view["z"], view["yaw"], seed=q_actual
        ),
        "done": dist <= STOP_MM,
        "grasp": grasp_from(rs, theta, t_new),
        "piece_t": [round(float(v), 2) for v in t_new],
    }
    return out


def area_note(arm: str, x: float, y: float) -> str | None:
    if arm not in CHECKED:
        return f"{arm} 은 집기를 실제로 확인한 범위가 없습니다 (ik_pick_place --allow-outside 필요)"
    (x0, x1), (y0, y1) = CHECKED[arm]
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return f"({x}, {y}) 는 집기 확인 범위 x {x0}~{x1} · y {y0}~{y1} 밖입니다"
    return None


def pick_command(arm: str, grasp: dict) -> str:
    """사람이 실행할 집기 명령. 같은 자리에 다시 놓는다 (집어 들었다 놓기). 집게 값은 한방에서 확인."""
    spot = f"{grasp['x']} {grasp['y']} {grasp['yaw']}"
    return (
        f".venv\\Scripts\\python.exe -X utf8 spikes\\ik_pick_place.py --arm {arm} "
        f"--from {spot} --to {spot} --open <연 값> --close <닫은 값>"
    )


# ---------------- 실행 ----------------
def new_session(found: dict) -> Path:
    d = OUT / time.strftime("grasp_%Y%m%d_%H%M%S")
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(found, ensure_ascii=False, indent=1), "utf-8")
    return d


def last_session() -> Path:
    ds = sorted(OUT.glob("grasp_*"))
    if not ds:
        raise SystemExit("찾기(find)를 먼저 하세요")
    return ds[-1]


def find_from_cameras(piece: str, source: str, calib: str | None) -> np.ndarray:
    """위 · 옆 카메라 한 장씩 → 3D 맞춤 → 칸 가운데 (N, 2)."""
    import cv2

    from spikes import soma_table_check as stc
    from spikes.soma_multiview import View

    cams = stc.open_cameras(source)
    if "top" not in cams:
        raise SystemExit("위 카메라가 안 열립니다")
    photos = {}
    for k, c in cams.items():
        for _ in range(10):  # 노출이 자리 잡게 몇 장 버림
            rgb, _ = c.read()
        if rgb is not None:
            photos[k] = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        c.close()
    stamp = time.strftime("%H%M%S")
    for k, bgr in photos.items():
        cv2.imwrite(str(OUT / f"find_{stamp}_{k}.jpg"), bgr)
    masks, grays = stc.masks_from_photos(photos, piece)
    if "top" not in masks:
        raise SystemExit("위 카메라 사진에서 조각을 못 찾았습니다")
    Hs = stc.load_h(calib)
    views = [
        View(masks[k], stc.camera(Hs[k], masks[k].shape[::-1]), grays[k])
        for k in ("top", "side")
        if k in masks
    ]
    _, fit = stc.fit_3d(views, piece)
    print("3D 맞춤:", np.round(fit.params, 1).tolist(), "IoU", [round(v, 3) for v in fit.ious])
    return cell_centers(fit.cells, fit.yaw_deg, fit.xy)


def cmd_ref(a) -> int:
    rs = build_ref(Path(a.folder), a.piece)
    p = ref_path(rs.arm, rs.piece)
    save_ref(rs, p)
    print("저장:", p)
    print("J (px/mm):", np.round(rs.ref.J, 2).tolist(), " 집게(정답):", np.round(rs.g_ref, 1))
    print("집을 칸 (정답):", rs.grasp.tolist(), "닫힘", rs.grasp_yaw)
    return 0


def cmd_find(a) -> int:
    rs = load_ref(ref_path(a.arm, a.piece))
    OUT.mkdir(parents=True, exist_ok=True)
    if a.corner:
        _, foot, _ = ref_footprint(a.piece, a.corner, a.yaw)
        how = f"손으로 입력 (모서리 {a.corner}, {a.yaw}°)"
    else:
        foot = find_from_cameras(a.piece, a.source, a.calib)
        how = "위 · 옆 카메라"
    theta, t, rms = match_footprint(rs.foot, foot)
    if rms > MATCH_RMS_MM:
        raise SystemExit(
            f"칸 배치가 정답 조각과 {rms:.1f}mm 다름 — 다른 자세 · 뒤집힘이면 정답 사진이 없습니다"
        )
    view = view_target(rs, theta, t)
    q = ik_joints(rs.arm, view["x"], view["y"], view["z"], view["yaw"], from_folded=True)
    grasp = grasp_from(rs, theta, t)
    state = {
        "how": how,
        "piece": a.piece,
        "arm": rs.arm,
        "theta_deg": round(theta, 2),
        "t": [round(float(v), 2) for v in t],
        "match_rms_mm": round(rms, 2),
        "view": view,
        "view_joints": q,
        "grasp_rough": grasp,
        "steps": [],
    }
    d = new_session(state)
    print(json.dumps(state, ensure_ascii=False))
    print("저장 폴더:", d)
    if q is None:
        print("⚠ 보는 자세에 IK 가 닿지 않습니다 — 조각을 팔 가까이로 옮겨 주세요")
        return 1
    print(f"한방에 넣을 보는 자세 (관절 5개): {q}  → 사람이 '이 자세로 가기'")
    print("도착하면 한방 '지금 자세 저장'으로 실제 관절을 읽어 align --joints 로 넘깁니다")
    return 0


def grab_wrist(arm: str, src: str | None) -> np.ndarray:
    cam = wc.open_wrist(arm, src)
    try:
        rgb = None
        for _ in range(15):
            rgb, _ = cam.read()
            time.sleep(0.03)
        if rgb is None:
            raise SystemExit("손목 카메라 사진이 없습니다")
        return wc.rotate(rgb, wc.ROT[arm])
    finally:
        cam.close()


def cmd_align(a) -> int:
    import cv2

    d = Path(a.session) if a.session else last_session()
    state = json.loads((d / "state.json").read_text(encoding="utf-8"))
    rs = load_ref(ref_path(state["arm"], state["piece"]))
    if a.image:
        rgb = cv2.imread(a.image)[:, :, ::-1]
    else:
        rgb = grab_wrist(rs.arm, a.src)
    n = len(state["steps"]) + 1
    cv2.imwrite(str(d / f"wrist_{n:02d}.jpg"), rgb[:, :, ::-1])
    mask = ui.pick_mask(wc.all_masks(rgb), state["piece"])
    step = align_step(rs, mask, a.joints, state["theta_deg"])
    step |= {"n": n, "joints_actual": list(a.joints)}
    state["steps"].append(step)
    (d / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(step, ensure_ascii=False))
    if step["status"] != "OK":
        print(f"조각 비교 실패 ({step['status']}) — 사진 {d / f'wrist_{n:02d}.jpg'} 를 보세요")
        return 1
    if step["done"]:
        g = step["grasp"]
        print(f"맞춤 끝 ({step['dist_mm']}mm ≤ {STOP_MM}). 집을 칸 가운데 {g}")
        note = area_note(rs.arm, g["x"], g["y"])
        if note:
            print("⚠", note)
        print("한방을 끄고 사람이 실행:")
        print("  " + pick_command(rs.arm, g))
        return 0
    if n >= MAX_STEPS:
        print(f"{MAX_STEPS}번 고쳐도 {STOP_MM}mm 안으로 안 들어옴 — 멈추고 사진 · 기록을 봅니다")
        return 1
    if step["next_joints"] is None:
        print("⚠ 고친 자세에 IK 가 닿지 않습니다")
        return 1
    print(
        f"고칠 양 {step['corr_mm']} mm ({step['dist_mm']}mm). 한방에 넣을 다음 자세: {step['next_joints']}"
    )
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("ref", help="정답 사진 세트 만들기")
    r.add_argument("--folder", default=str(REF_FOLDER))
    r.add_argument("--piece", default=REF_PIECE)
    f = sub.add_parser("find", help="조각 찾기 → 보는 자세")
    f.add_argument("--arm", default="follower_1")
    f.add_argument("--piece", default=REF_PIECE)
    f.add_argument("--corner", type=float, nargs=2, help="카메라 대신 모서리 A 매트 x y")
    f.add_argument("--yaw", type=float, default=0.0, help="--corner 와 함께: 조각 돌림 (°)")
    f.add_argument("--source", default="auto", help="HP60C: auto · bridge · usb")
    f.add_argument("--calib", help="카메라 보정 파일 (기본: soma_table_check 의 H)")
    g = sub.add_parser("align", help="손목 사진 1장 → 고칠 양 · 다음 자세 · 집을 자리")
    g.add_argument("--joints", type=float, nargs="+", required=True, help="실제 관절 (5~6개)")
    g.add_argument("--session", help="find 가 만든 폴더 (기본: 마지막)")
    g.add_argument("--image", help="카메라 대신 손목 사진 파일")
    g.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
    a = ap.parse_args(argv)
    if a.cmd == "align" and len(a.joints) < 5:
        ap.error("--joints 는 5개 이상")
    return {"ref": cmd_ref, "find": cmd_find, "align": cmd_align}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
