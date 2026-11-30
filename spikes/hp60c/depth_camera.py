"""HP60C 2대 시험: 동시 보기, 간섭 측정, 결과 비교 (#37).

먼저 다른 창에서 bridge 를 켜 둔다:  C:\\hp60c\\bridge\\hp60c_bridge.exe C:\\hp60c\\bridge\\configurationfiles
카메라 번호는 bridge 의 포트 표(hp60c_ports.txt)로 고정한다 (권장: 0번 = 정면, 1번 = 측면).
표가 없으면 연결된 순서. README "카메라 2대" 참고.

    python depth_camera.py view                         # 두 대 나란히 (컬러 | 깊이), 카메라별 fps
    python depth_camera.py measure --cam 0 --label single --pick-roi
    python depth_camera.py measure --cam 0 --label dual --roi 120,80,520,80,520,380,120,380
    python depth_camera.py compare logs/hp60c/cam0_single_*.json logs/hp60c/cam0_dual_*.json

간섭 시험 순서 (README "카메라 2대" 참고):
    1) 0번만 꽂고 bridge 실행 → measure --label single (ROI 를 정해 두고 같은 ROI 를 계속 씀)
    2) 1번을 꽂음 (bridge 가 자동으로 엶) → 0번을 다시 measure --label dual
    3) compare 로 두 결과 비교

코드에서:
    from depth_camera import read_frames
    color, depth_mm = read_frames(0)   # depth: uint16 mm, 0 = 깊이 없음
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from hp60c_reader import CameraReader

# 저장소 루트의 logs/hp60c (Git 제외, interfaces.md 0장). 어느 폴더에서 실행해도 같은 곳에 저장
LOG_DIR = Path(__file__).resolve().parents[2] / "logs" / "hp60c"
NEAR, FAR = 200, 2000  # 깊이 색 입힐 범위 mm
VIEW_MAX_H = 720  # 보기 창 최대 높이 (픽셀)

_readers: dict[int, CameraReader] = {}
_last_fid: dict[int, int] = {}


# ── 읽기 ──────────────────────────────────────────────


def read_frames(cam_id: int = 0, timeout: float = 1.0):
    """cam_id 번 카메라의 새 프레임 (color BGR uint8, depth uint16 mm). 새 프레임이 없으면 (None, None)."""
    if cam_id not in _readers:
        _readers[cam_id] = CameraReader(index=cam_id, wait_timeout=5.0)
        _last_fid[cam_id] = 0
    rgb, depth, fid = _readers[cam_id].read_blocking(_last_fid[cam_id], timeout=timeout)
    if depth is None and rgb is None:
        return None, None
    _last_fid[cam_id] = fid
    return rgb, depth


def close_all() -> None:
    for r in _readers.values():
        r.close()
    _readers.clear()
    _last_fid.clear()


# ── 측정 (카메라 없이도 시험 가능한 순수 함수) ────────────────


@dataclass
class DepthStats:
    cam: int
    label: str
    frames: int
    seconds: float
    fps: float
    roi: list[list[int]]  # 다각형 꼭짓점 [[x, y], ...] (깊이 영상 픽셀)
    hole_ratio: float  # ROI 안 0 값(깊이 없음) 비율, 프레임 평균
    hole_ratio_max: float  # 가장 나빴던 프레임
    mean_depth_mm: float  # ROI 안 유효 픽셀 평균 깊이 (전체 프레임)
    temporal_noise_mm: (
        float  # 떨림: 대부분 프레임(80%+)에서 유효한 픽셀의, 유효한 값만의 시간 표준편차 평균
    )
    stable_pixel_ratio: float  # 대부분 프레임(80%+)에서 유효했던 픽셀 비율
    created: str


STABLE_FRACTION = 0.8  # "안정 픽셀" 기준: 이 비율 이상의 프레임에서 깊이가 있었던 픽셀


Roi = list[tuple[int, int]]  # 다각형 꼭짓점 (x, y), 깊이 영상 픽셀


def rect_roi(x: int, y: int, w: int, h: int) -> Roi:
    return [(x, y), (x + w - 1, y), (x + w - 1, y + h - 1), (x, y + h - 1)]


def roi_bbox(roi: Roi) -> tuple[int, int, int, int]:
    """다각형을 감싸는 사각형 x, y, w, h."""
    xs = [p[0] for p in roi]
    ys = [p[1] for p in roi]
    return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


def roi_mask(roi: Roi) -> np.ndarray:
    """roi_bbox 크기의 bool 마스크 (다각형 안쪽 True)."""
    import cv2

    x, y, w, h = roi_bbox(roi)
    m = np.zeros((h, w), np.uint8)
    pts = np.array([(px - x, py - y) for px, py in roi], np.int32)
    cv2.fillPoly(m, [pts], 1)
    return m.astype(bool)


def format_roi(roi: Roi) -> str:
    return ",".join(f"{x},{y}" for x, y in roi)


def crop(depth: np.ndarray, roi: Roi | None) -> np.ndarray:
    """다각형을 감싸는 사각형으로 자른다 (다각형 밖은 compute_stats 의 mask 로 뺀다)."""
    if roi is None:
        return depth
    x, y, w, h = roi_bbox(roi)
    return depth[y : y + h, x : x + w]


def compute_stats(
    stack: np.ndarray,
    roi: Roi,
    *,
    cam: int,
    label: str,
    seconds: float,
    mask: np.ndarray | None = None,
) -> DepthStats:
    """stack: (N, H, W) uint16 mm 깊이 프레임 묶음 (crop 으로 자른 것).

    mask: (H, W) bool, True 인 픽셀(다각형 안쪽)만 계산한다. None 이면 전부.
    """
    if stack.ndim != 3 or stack.shape[0] == 0:
        raise ValueError("stack 은 (N, H, W) 이고 N >= 1 이어야 합니다")
    # (N, K): 계산할 픽셀만 한 줄로 편다
    stack = stack[:, mask] if mask is not None else stack.reshape(len(stack), -1)
    if stack.shape[1] == 0:
        raise ValueError("ROI 안에 픽셀이 없습니다")
    valid = stack > 0
    per_frame_hole = 1.0 - valid.mean(axis=1)
    vals = stack[valid].astype(np.float64)
    n = len(stack)
    # 구멍이 프레임마다 다른 곳에 생기면 "모든 프레임 유효" 픽셀은 거의 없다 (간섭이 그런 모양일 수 있음).
    # 그래서 80% 이상 프레임에서 유효한 픽셀만 고르고, 그 픽셀의 유효한 값만으로 표준편차를 낸다.
    stable = valid.sum(axis=0) >= max(2, int(np.ceil(STABLE_FRACTION * n)))
    if stable.any():
        sel = np.where(valid[:, stable], stack[:, stable].astype(np.float64), np.nan)
        noise = float(np.nanstd(sel, axis=0).mean())
    else:
        noise = float("nan")
    return DepthStats(
        cam=cam,
        label=label,
        frames=n,
        seconds=round(seconds, 3),
        fps=round(n / seconds, 2) if seconds > 0 else 0.0,
        roi=[[int(x), int(y)] for x, y in roi],
        hole_ratio=round(float(per_frame_hole.mean()), 5),
        hole_ratio_max=round(float(per_frame_hole.max()), 5),
        mean_depth_mm=round(float(vals.mean()), 2) if vals.size else float("nan"),
        temporal_noise_mm=round(noise, 3),
        stable_pixel_ratio=round(float(stable.mean()), 5),
        created=time.strftime("%Y-%m-%d %H:%M:%S"),
    )


def compare_stats(a: dict, b: dict) -> list[tuple[str, float, float, float]]:
    """(지표, a, b, b - a) 목록."""
    keys = [
        "fps",
        "hole_ratio",
        "hole_ratio_max",
        "mean_depth_mm",
        "temporal_noise_mm",
        "stable_pixel_ratio",
    ]
    return [(k, a[k], b[k], b[k] - a[k]) for k in keys]


def parse_roi(text: str | None) -> Roi | None:
    """ "x1,y1,x2,y2,x3,y3,..." (점 3개 이상) 또는 예전 형식 "x,y,w,h" (사각형)."""
    if not text:
        return None
    try:
        nums = [int(p) for p in text.replace(";", ",").split(",") if p.strip()]
    except ValueError as e:
        raise argparse.ArgumentTypeError("--roi 는 정수만") from e
    if len(nums) == 4:
        x, y, w, h = nums
        if w <= 0 or h <= 0:
            raise argparse.ArgumentTypeError("--roi x,y,w,h 는 w,h > 0")
        return rect_roi(x, y, w, h)
    if len(nums) >= 6 and len(nums) % 2 == 0:
        return list(zip(nums[0::2], nums[1::2], strict=True))
    raise argparse.ArgumentTypeError("--roi 는 x1,y1,x2,y2,x3,y3,... (점 3개 이상) 또는 x,y,w,h")


# ── 화면 ──────────────────────────────────────────────


def colorize(depth: np.ndarray) -> np.ndarray:
    import cv2

    d = np.clip((depth.astype(np.float32) - NEAR) / (FAR - NEAR), 0, 1)
    c = cv2.applyColorMap((d * 255).astype(np.uint8), cv2.COLORMAP_JET)
    c[depth == 0] = 0  # 0 = 깊이 없음 (검정)
    return c


def _put_lines(img, lines):
    import cv2

    for i, t in enumerate(lines):
        org = (10, 24 + 22 * i)
        cv2.putText(img, t, org, cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3)
        cv2.putText(img, t, org, cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)


def cmd_view(args) -> int:
    import cv2

    win = "HP60C x2 (q/ESC: quit, s: save)"
    state = {}  # cam -> dict(rgb, depth, t, fps)
    for cam in args.cams:
        try:
            read_frames(cam, timeout=3)
            state[cam] = {"rgb": None, "depth": None, "t": time.monotonic(), "fps": 0.0}
        except TimeoutError as e:
            print(e)
    if not state:
        return 1
    print("열린 카메라:", list(state))
    out_dir = LOG_DIR / "snapshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    while True:
        rows = []
        for cam, s in state.items():
            rgb, depth = read_frames(cam, timeout=0.05)
            now = time.monotonic()
            if depth is not None:
                dt = max(now - s["t"], 1e-6)
                s["fps"] = 0.9 * s["fps"] + 0.1 / dt if s["fps"] else 1 / dt
                s["t"], s["depth"] = now, depth
                s["rgb"] = rgb if rgb is not None else s["rgb"]
            if s["depth"] is None:
                continue
            d = s["depth"]
            h, w = d.shape
            left = s["rgb"] if s["rgb"] is not None else np.zeros((h, w, 3), np.uint8)
            if left.shape[:2] != (h, w):
                left = cv2.resize(left, (w, h))
            row = np.hstack([left, colorize(d)])
            stale = now - s["t"] > 1.0
            if stale:
                row = (row * 0.4).astype(np.uint8)
                _put_lines(row, [f"cam{cam} NO SIGNAL {now - s['t']:.0f}s"])
            else:
                _put_lines(
                    row,
                    [f"cam{cam}  {s['fps']:4.1f} fps", f"valid depth {(d > 0).mean() * 100:4.1f}%"],
                )
            rows.append(row)
        if rows:
            width = max(r.shape[1] for r in rows)
            rows = [r if r.shape[1] == width else cv2.resize(r, (width, r.shape[0])) for r in rows]
            both = np.vstack(rows)
            # 두 대(1280x960)가 노트북 화면(배율 150% 등)에 안 들어가 아래가 잘리는 문제 → 높이 720 이하로 줄임
            if both.shape[0] > VIEW_MAX_H:
                scale = VIEW_MAX_H / both.shape[0]
                both = cv2.resize(both, (int(both.shape[1] * scale), VIEW_MAX_H))
            cv2.imshow(win, both)
        k = cv2.waitKey(1) & 0xFF
        if k in (ord("q"), ord("Q"), 27) or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
            break
        if k in (ord("s"), ord("S")) and rows:
            ts = time.strftime("%Y%m%d_%H%M%S")
            cv2.imwrite(str(out_dir / f"both_{ts}.png"), np.vstack(rows))
            for cam, s in state.items():
                if s["depth"] is not None:
                    cv2.imwrite(
                        str(out_dir / f"cam{cam}_depth_{ts}.png"), s["depth"]
                    )  # 16비트, 값 = mm
            print("저장:", out_dir, ts)
    cv2.destroyAllWindows()
    return 0


def _roi_view(rgb, depth):
    """컬러 위에 깊이를 옅게 겹친 화면 (깊이 색만으로는 작업대 위치를 알기 어려움)."""
    import cv2

    img = colorize(depth)
    if rgb is None:
        return img
    if rgb.shape[:2] != depth.shape[:2]:  # ROI 좌표는 깊이 영상 기준
        rgb = cv2.resize(rgb, (depth.shape[1], depth.shape[0]))
    return cv2.addWeighted(rgb, 0.7, img, 0.3, 0)


def pick_roi(cam: int) -> Roi | None:
    """점을 찍어 다각형 영역을 고른다. 왼쪽 클릭: 점 추가, 오른쪽 클릭/Backspace: 되돌리기,
    ENTER/SPACE: 완료(점 3개 이상), ESC/c/창 닫기: 취소. 화면은 계속 실시간으로 바뀐다."""
    import cv2

    rgb, depth = read_frames(cam, timeout=3)
    if depth is None:
        print("깊이 프레임이 없습니다.")
        return None
    base = _roi_view(rgb, depth)
    pts: list[tuple[int, int]] = []

    def on_mouse(event, x, y, _flags, _param):
        if event == cv2.EVENT_LBUTTONDOWN:
            pts.append((int(x), int(y)))
        elif event == cv2.EVENT_RBUTTONDOWN and pts:
            pts.pop()

    # 창 제목은 영어 (OpenCV 창 제목에 한글이 깨짐)
    win = f"cam{cam} ROI: click points, ENTER done, right-click undo, ESC cancel"
    cv2.namedWindow(win, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(win, on_mouse)
    done = False
    while True:
        rgb, depth = read_frames(cam, timeout=0.03)
        if depth is not None:
            base = _roi_view(rgb, depth)
        disp = base.copy()
        if pts:
            poly = np.array(pts, np.int32)
            if len(pts) >= 3:
                fill = disp.copy()
                cv2.fillPoly(fill, [poly], (0, 255, 0))
                disp = cv2.addWeighted(fill, 0.25, disp, 0.75, 0)
            cv2.polylines(disp, [poly], len(pts) >= 3, (0, 255, 0), 2)
            for p in pts:
                cv2.circle(disp, p, 4, (0, 0, 255), -1)
        _put_lines(
            disp,
            [
                f"points: {len(pts)}  ENTER/SPACE: done (3+)",
                "right-click/BACKSPACE: undo  ESC: cancel",
            ],
        )
        cv2.imshow(win, disp)
        k = cv2.waitKey(20) & 0xFF
        if k in (13, 10, 32) and len(pts) >= 3:
            done = True
            break
        if k == 8 and pts:
            pts.pop()
        if k in (27, ord("c")):
            break
        if cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
            break
    cv2.destroyAllWindows()
    return list(pts) if done else None


def cmd_measure(args) -> int:
    roi = args.roi
    if args.pick_roi:
        roi = pick_roi(args.cam)
        if roi is None:
            print("영역이 선택되지 않았습니다 (점 3개 이상 찍고 ENTER. ESC·c·창 닫기는 취소).")
            return 1
        print(f"선택한 영역 (점 {len(roi)}개): {format_roi(roi)}")
    print(f"{args.frames}프레임 측정 중 (약 10초)...")
    frames = []
    # 시작 전에 몇 프레임 버림 (자동 노출 등 안정화)
    for _ in range(args.warmup):
        read_frames(args.cam, timeout=1.0)
    t0 = time.monotonic()
    deadline = t0 + args.max_seconds
    while len(frames) < args.frames and time.monotonic() < deadline:
        _, depth = read_frames(args.cam, timeout=1.0)
        if depth is None:
            continue
        if roi is None:
            roi = rect_roi(0, 0, depth.shape[1], depth.shape[0])
        frames.append(crop(depth, roi).copy())
    seconds = time.monotonic() - t0
    if not frames:
        print("프레임을 하나도 못 받았습니다. bridge 창을 확인하세요.")
        return 1
    stats = compute_stats(
        np.stack(frames), roi, cam=args.cam, label=args.label, seconds=seconds, mask=roi_mask(roi)
    )
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = LOG_DIR / f"cam{args.cam}_{args.label}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(json.dumps(asdict(stats), ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in asdict(stats).items():
        print(f"{k:>20}: {v}")
    print("저장:", out)
    print(f"같은 영역으로 다시 재려면: --roi {format_roi(roi)}")
    return 0


def cmd_compare(args) -> int:
    a = json.loads(Path(args.a).read_text(encoding="utf-8"))
    b = json.loads(Path(args.b).read_text(encoding="utf-8"))
    if a["roi"] != b["roi"]:
        # 기호(—, ⚠ 등)는 한글 Windows 콘솔(cp949)에서 출력 오류가 나므로 쓰지 않는다
        print(
            f"[주의] ROI 가 다릅니다: {a['roi']} vs {b['roi']} - 같은 영역으로 다시 재는 것을 권장"
        )
    print(f"{'지표':>20} | {a['label']:>10} | {b['label']:>10} | {'차이(b-a)':>10}")
    for k, va, vb, diff in compare_stats(a, b):
        print(f"{k:>20} | {va:>10} | {vb:>10} | {diff:>+10.4f}")
    hole_up = (b["hole_ratio"] - a["hole_ratio"]) * 100
    print(
        f"\n깊이 구멍 비율 변화: {hole_up:+.2f}%p  (GO 기준(안): 크게 늘지 않음, 수치는 팀이 정함)"
    )
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("view", help="두 대 나란히 보기")
    v.add_argument("--cams", type=int, nargs="+", default=[0, 1])

    m = sub.add_parser("measure", help="한 카메라의 ROI 깊이 통계")
    m.add_argument("--cam", type=int, default=0)
    m.add_argument("--label", required=True, help="예: single / dual")
    m.add_argument("--frames", type=int, default=100)
    m.add_argument("--warmup", type=int, default=10)
    m.add_argument("--max-seconds", type=float, default=60.0)
    m.add_argument("--roi", type=parse_roi, help="x,y,w,h (깊이 영상 픽셀)")
    m.add_argument("--pick-roi", action="store_true", help="마우스로 영역 고르기")

    c = sub.add_parser("compare", help="두 measure 결과 비교")
    c.add_argument("a")
    c.add_argument("b")

    args = p.parse_args(argv)
    try:
        return {"view": cmd_view, "measure": cmd_measure, "compare": cmd_compare}[args.cmd](args)
    finally:
        close_all()


if __name__ == "__main__":
    sys.exit(main())
