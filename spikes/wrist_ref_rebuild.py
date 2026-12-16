"""손목 정답 세트의 마스크 · J 를 저장된 사진으로 다시 만든다 — 팔 · 카메라 없이 (12/15).

왜: 정답 마스크를 "가장 큰 덩어리 하나" 로 만들어, 집게 손가락에 가린 옆 칸이 빠진 채 저장됐다
(팔 1 Z). J 도 같은 마스크로 맞춰 틀어졌다 (팔 2 J_2 k_yaw −0.495, 다른 J 는 약 −0.9).
마스크 고르는 법을 조각 색으로 바꾼 뒤 (wrist_ref.piece_mask), 같은 사진으로 다시 만든다.

- 정답 세트: 원래 찍은 폴더 (logs/wrist_ref/…) 의 "기준" 사진으로 마스크만 바꾼다. 손끝 자리 ·
  칸 배치 · 집을 칸 · meta 는 그대로 둔다. 원래 폴더가 맞는지 손끝 자리 (기준 관절 fk) 로 확인한다.
- J: J 폴더의 맞추기 · 돌림 맞추기 사진으로 다시 맞춘다 (wrist_ref_capture 와 같은 계산).
  J 를 잰 방향 · yaw_checked 는 그대로 둔다.
- 쓰기 전에 지금 파일을 logs/wrist_ref_backup/<시각>/ 에 복사한다.

실행 (레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_rebuild.py            # 비교만 (쓰지 않음)
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_rebuild.py --write    # 백업 후 씀
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import pick_place as pk  # noqa: E402
from app.vision import wrist_align as wa  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402
from spikes import wrist_ref_capture as rc  # noqa: E402

PHOTOS = ROOT / "logs" / "wrist_ref"
BACKUP = ROOT / "logs" / "wrist_ref_backup"
G_TOL_MM = 0.5  # 정답 파일 손끝 자리와 원래 폴더 기준 관절 fk 가 이보다 다르면 그 폴더가 아님

# (팔, 조각) → 정답 세트를 찍은 폴더. 12/15 지금 방식 마스크로 저장된 정답과 IoU 0.98 이상.
# 팔 2 P 만 맞는 폴더가 없어 (0.75) J 폴더 기준 사진을 쓴다 — 손끝 자리 검사로 확인한다.
SOURCES = {
    ("follower_1", "soma_a"): "20261215_170544_follower_1_soma_a_p1_ref",
    ("follower_1", "soma_b"): "20261215_170713_follower_1_soma_b_p2_ref",
    ("follower_1", "soma_l"): "20261215_162247_follower_1_soma_l_p0_ref",
    ("follower_1", "soma_p"): "20261215_170416_follower_1_soma_p_p0_j",
    ("follower_1", "soma_t"): "20261215_161849_follower_1_soma_t_p0_ref",
    ("follower_1", "soma_v"): "20261215_162036_follower_1_soma_v_p0_ref",
    ("follower_1", "soma_z"): "20261215_162138_follower_1_soma_z_p0_ref",
    ("follower_2", "soma_a"): "20261215_165539_follower_2_soma_a_p1_ref",
    ("follower_2", "soma_b"): "20261215_170221_follower_2_soma_b_p2_ref",
    ("follower_2", "soma_l"): "20261215_163511_follower_2_soma_l_p0_j",
    ("follower_2", "soma_p"): "20261215_164423_follower_2_soma_p_p0_j",
    ("follower_2", "soma_t"): "20261215_164021_follower_2_soma_t_p0_ref",
    ("follower_2", "soma_v"): "20261215_164120_follower_2_soma_v_p0_ref",
    ("follower_2", "soma_z"): "20261215_164228_follower_2_soma_z_p0_ref",
}
# (팔, 층) → J 를 잰 폴더 (맞추기 8장 · 돌림 맞추기 2장이 있는 폴더)
J_SOURCES = {
    ("follower_1", 1): "20261215_160251_follower_1_soma_l_p0_j",
    ("follower_1", 2): "20261215_170416_follower_1_soma_p_p0_j",
    ("follower_2", 1): "20261215_163511_follower_2_soma_l_p0_j",
    ("follower_2", 2): "20261215_164423_follower_2_soma_p_p0_j",
}


def photos(folder: str) -> list[tuple[str, Path, list[float]]]:
    rows = json.loads((PHOTOS / folder / "joints.json").read_text(encoding="utf-8"))
    return [(r["name"], PHOTOS / folder / f"{r['n']:02d}.jpg", r["joints"]) for r in rows]


def load_rgb(path: Path) -> np.ndarray:
    import cv2

    bgr = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise rc.Stop(f"사진을 못 읽음: {path}")
    return bgr[:, :, ::-1].copy()


def iou(a: np.ndarray, b: np.ndarray) -> float:
    return float((a & b).sum() / max(1, (a | b).sum()))


def rebuild_ref(arm: str, piece: str, folder: str, segment) -> tuple[Path, dict, str]:
    """→ (정답 파일, 새 배열들, 한 줄 보고). 손끝 자리가 안 맞으면 Stop."""
    path = wr.find_ref(arm, piece, wr.canonical_index(piece))
    if path is None:
        raise rc.Stop(f"{arm} {piece}: 정답 파일 없음")
    base = [p for p in photos(folder) if p[0] == "기준"]
    if not base:
        raise rc.Stop(f"{folder}: 기준 사진 없음")
    _, jpg, q = base[0]
    with np.load(path) as d:
        arrays = {k: d[k] for k in d.files}
    g = np.asarray(pk.real_kinematics(arm).tip(q[:5]), float)
    dg = float(np.linalg.norm(g - np.asarray(arrays["g_ref"], float)))
    if dg > G_TOL_MM:
        raise rc.Stop(
            f"{arm} {piece}: 정답 손끝 자리와 {folder} 기준 사진 자리가 {dg:.1f}mm 다름 — 다른 촬영"
        )
    m = segment(load_rgb(jpg), piece)
    if m is None or not m.any():
        raise rc.Stop(f"{arm} {piece}: {jpg.name} 에서 조각을 못 찾음")
    if rc.touches_border(m):
        raise rc.Stop(f"{arm} {piece}: 새 마스크가 사진 끝에 닿음")
    old = np.asarray(arrays["mask"], bool)
    line = (
        f"{arm} {piece:7} {folder[16:]:34} 손끝 차이 {dg:.2f}mm · "
        f"화소 {int(old.sum())} → {int(m.sum())} · 지금과 IoU {iou(old, m):.3f}"
    )
    return path, {**arrays, "mask": m.astype(bool)}, line


def refit_j(arm: str, layer: int, folder: str, segment) -> tuple[Path, dict, str]:
    """J 폴더 사진으로 J · k_yaw 다시 맞춤 → (J 파일, save_j 인자, 한 줄 보고)."""
    path = wr.j_path(arm, layer)
    old = wr.load_j(path)
    kin = pk.real_kinematics(arm)
    shots = photos(folder)
    piece = "_".join(folder.split("_")[4:6])
    base = [p for p in shots if p[0] == "기준"][0]
    m0 = segment(load_rgb(base[1]), piece)
    g0 = np.asarray(kin.tip(base[2][:5]), float)
    a0 = rc.grip_angle(kin, base[2])
    samples, yaw = [], []
    for name, jpg, q in shots:
        if name.startswith("맞추기"):
            d = np.asarray(kin.tip(q[:5]), float)[:2] - g0[:2]
            samples.append((segment(load_rgb(jpg), piece), d))
        elif name.startswith("돌림 맞추기"):
            yaw.append((segment(load_rgb(jpg), piece), wr.wrap180(rc.grip_angle(kin, q) - a0)))
    if len(samples) < 2:
        raise rc.Stop(f"{folder}: 맞추기 사진이 2장보다 적음")
    ref = wa.fit_ref(m0, samples, yaw)
    line = (
        f"{arm} J_{layer} {folder[16:]:34} J {np.round(old['J'], 2).tolist()} → "
        f"{np.round(ref.J, 2).tolist()} · k_yaw {old['k_yaw']:.3f} → {ref.k_yaw:.3f}"
    )
    kw = {
        "J": ref.J,
        "k_yaw": ref.k_yaw,
        "view_yaw": old["view_yaw"],
        "yaw_checked": old["yaw_checked"],
    }
    return path, kw, line


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="백업한 뒤 정답 · J 파일을 고쳐 씀")
    a = ap.parse_args(argv)
    try:
        model = wr.seg_model()
        model = (model[0], "CPU")  # 앱이 켜져 있어도 겹치지 않게 CPU 로

        def segment(rgb, piece):
            return wr.wrist_mask(rgb, piece, model)

        refs = [rebuild_ref(arm, pc, f, segment) for (arm, pc), f in sorted(SOURCES.items())]
        js = [refit_j(arm, ly, f, segment) for (arm, ly), f in sorted(J_SOURCES.items())]
        for _, _, line in refs + js:
            print(line)
        if not a.write:
            print("\n비교만 했습니다. 쓰려면 --write")
            return 0
        dst = BACKUP / time.strftime("%Y%m%d_%H%M%S")
        dst.mkdir(parents=True, exist_ok=True)
        for p in sorted(wr.REF_DIR.glob("*.npz")):
            shutil.copy2(p, dst / p.name)
        for path, arrays, _ in refs:
            np.savez_compressed(path, **arrays)
        for path, kw, _ in js:
            wr.save_j(path, **kw)
        print(f"\n썼습니다: 정답 {len(refs)}개 · J {len(js)}개. 지난 파일: {dst}")
        return 0
    except rc.Stop as e:
        print(f"멈춤: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
