"""작업대 좌표를 12/03 기준(D-16)으로 옮기는 한 번짜리 도구 — Issue #9 · #167.

옛 기준 (12/02, #141): 원점 = 0번 마커 쪽 격자 모서리, y = 사용자 쪽.
새 기준 (12/03 회의, PR #168): 원점 = 2번 마커 바깥 모서리 = 사용자가 볼 때 매트 왼쪽 아래 눈금 (0, 0),
  x = 사용자가 볼 때 오른쪽, y = 로봇 쪽. 0번 마커 쪽이 (+, +).
→ 같은 매트 위에서 180° 돌린 것: x_새 = 580 − x_옛, y_새 = 420 − y_옛 (격자 580 × 420).
  회전이라 오른손(반시계) 방향은 그대로, 거리도 그대로 → 다시 재지 않고 값만 바꾸면 된다.

바꾸는 것
- 카메라 보정 yaml: 마커 중심, 카메라마다 H 앞에 회전 행렬을 곱함 (같은 픽셀이 새 좌표로 나옴)
- 팔 보정 yaml: 받침 x · y 회전, forward_deg + 180°. 관절 보정 · 높이는 그대로
- 팔 터치 점 기록 json: target_mm · targets · cam_markers 의 x · y

두 번 바꾸지 않게 새 기준 파일에는 표시가 있다 (yaml 머리 주석의 FRAME_TAG, json 의 "frame").
바꾸기 전 파일은 logs/frame1202_backup/ 에 같은 경로로 남긴다 (git 밖).

    python spikes/table_frame_1203.py            # 바꿀 파일과 결과만 보여 줌 (안 씀)
    python spikes/table_frame_1203.py --write    # 실제로 바꿈
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
GRID_W_MM, GRID_H_MM = 580.0, 420.0
FRAME_TAG = "D-16 12/03"  # 새 기준 파일 머리 주석 · json "frame" 에 들어가는 표시
BACKUP_DIR = ROOT / "logs" / "frame1202_backup"


# ---------------- 계산 ----------------
def rotate_xy(
    x: float, y: float, w: float = GRID_W_MM, h: float = GRID_H_MM
) -> tuple[float, float]:
    """옛 좌표 → 새 좌표 (180° 회전). 두 번 하면 제자리."""
    return w - x, h - y


def rotation_matrix(w: float = GRID_W_MM, h: float = GRID_H_MM) -> np.ndarray:
    """동차 좌표 (x, y, 1) 에 곱하는 3×3."""
    return np.array([[-1.0, 0.0, w], [0.0, -1.0, h], [0.0, 0.0, 1.0]])


def rotate_h(h_old) -> list[list[float]]:
    """픽셀 → 옛 작업대 H 를 픽셀 → 새 작업대 H 로. 마지막 줄은 그대로라 H[2][2] = 1 이 유지된다."""
    hn = rotation_matrix() @ np.asarray(h_old, float)
    hn = hn / hn[2, 2]
    return [[round(float(v), 10) for v in row] for row in hn]


def rotate_forward(deg: float) -> float:
    """팔 앞 방향 + 180°, (−180, 180] 로."""
    d = (deg + 180.0) % 360.0
    return round(d - 360.0 if d > 180.0 else d, 3)


def rotate_arm(d: dict) -> dict:
    """팔 보정 yaml 의 팔 하나 (dict) → 새 기준."""
    out = dict(d)
    out["x_mm"], out["y_mm"] = (round(v, 2) for v in rotate_xy(d["x_mm"], d["y_mm"]))
    out["forward_deg"] = rotate_forward(d["forward_deg"])
    return out


def rotate_points_file(d: dict) -> dict:
    """팔 터치 점 기록 (spikes/robot_calib.py collect 가 쓴 json) → 새 기준."""
    out = copy.deepcopy(d)
    for p in out.get("points", []):
        x, y, *rest = p["target_mm"]
        p["target_mm"] = [*rotate_xy(x, y), *rest]
    out["targets"] = {k: list(rotate_xy(*v[:2])) for k, v in out.get("targets", {}).items()}
    for m in out.get("cam_markers", []):
        m["cams"] = {c: [round(v, 2) for v in rotate_xy(*xy)] for c, xy in m["cams"].items()}
    out["frame"] = FRAME_TAG
    return out


def rotate_camera_cfg(cfg: dict) -> dict:
    """카메라 보정 yaml 내용 → 새 기준 (마커 번호 키 모양은 그대로)."""
    out = copy.deepcopy(cfg)
    mk = out.get("markers")
    if mk and "centers_mm" in mk:
        mk["centers_mm"] = {k: list(rotate_xy(*v)) for k, v in mk["centers_mm"].items()}
    for cam in out.get("cameras", {}).values():
        if cam.get("H") is not None:
            cam["H"] = rotate_h(cam["H"])
    return out


# ---------------- 파일 ----------------
def _yaml():
    import yaml  # noqa: PLC0415

    return yaml


def _is_new(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.loads(text).get("frame") == FRAME_TAG
    head = "".join(line for line in text.splitlines(True) if line.startswith("#"))
    return FRAME_TAG in head


def migrate_camera_yaml(path: Path, write: bool) -> str:
    yaml = _yaml()
    sys.path.insert(0, str(ROOT / "spikes"))
    import calibration as cal  # noqa: PLC0415  (새 HEADER)

    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    new = rotate_camera_cfg(cfg)
    if write:
        head = cal.HEADER if path.resolve() == cal.CONFIG_PATH.resolve() else _keep_head(path)
        body = yaml.safe_dump(new, allow_unicode=True, sort_keys=False, default_flow_style=None)
        path.write_text(head + body, encoding="utf-8")
    cams = ", ".join(new.get("cameras", {}))
    return f"카메라 보정: 마커 {new.get('markers', {}).get('centers_mm', '-')} · H 회전 ({cams})"


def _keep_head(path: Path) -> str:
    """로컬 yaml: 원래 머리 주석 + 새 기준 표시 한 줄."""
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines(True) if ln.startswith("#")]
    return (
        "".join(lines)
        + f"# 작업대 좌표 = {FRAME_TAG} (매트 왼쪽 아래 (0, 0), y = 로봇 쪽) — table_frame_1203.py 로 옮김\n"
    )


def migrate_robot_yaml(path: Path, write: bool) -> str:
    yaml = _yaml()
    sys.path.insert(0, str(ROOT))
    from app.vision import robot_calib as rc  # noqa: PLC0415  (새 HEADER)

    d = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    arms = {k: rotate_arm(v) for k, v in d.get("arms", {}).items()}
    if write:
        body = yaml.safe_dump({"arms": arms}, allow_unicode=True, sort_keys=False)
        path.write_text(rc.HEADER + body, encoding="utf-8")
    return "팔 보정: " + "; ".join(
        f"{k} 받침 ({v['x_mm']}, {v['y_mm']}) 앞 {v['forward_deg']}°" for k, v in arms.items()
    )


def migrate_points_json(path: Path, write: bool) -> str:
    d = json.loads(path.read_text(encoding="utf-8"))
    new = rotate_points_file(d)
    if write:
        path.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    return f"터치 점 {len(new.get('points', []))}개 · 표적 {len(new.get('targets', {}))}개"


def targets() -> list[tuple[Path, object]]:
    out = [
        (ROOT / "config" / "camera_calibration.yaml", migrate_camera_yaml),
        (ROOT / "logs" / "hanbang" / "camera_calibration.yaml", migrate_camera_yaml),
        (ROOT / "config" / "robot_calibration.yaml", migrate_robot_yaml),
    ]
    out += [
        (p, migrate_points_json)
        for p in sorted((ROOT / "logs" / "robot_calib").glob("*_follower_*.json"))
    ]
    return [(p, fn) for p, fn in out if p.exists()]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(
        description="작업대 좌표를 12/03 기준(매트 왼쪽 아래 0,0)으로 옮기기"
    )
    ap.add_argument("--write", action="store_true", help="실제로 바꿈 (없으면 보여 주기만)")
    args = ap.parse_args(argv)
    for path, fn in targets():
        rel = path.relative_to(ROOT)
        if _is_new(path):
            print(f"[그대로] {rel} — 이미 새 기준")
            continue
        if args.write:
            bak = BACKUP_DIR / rel
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, bak)
        print(f"[{'바꿈' if args.write else '바꿀 것'}] {rel}: {fn(path, args.write)}")
    if not args.write:
        print("→ --write 를 붙이면 바꿉니다 (원본은 logs/frame1202_backup/)")


if __name__ == "__main__":
    main()
