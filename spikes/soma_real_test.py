"""실물 소마 조립 판독 시험 (#16, 개인 시험). 사람이 PowerShell 에서 직접 실행한다. 팔은 안 쓴다.

준비: HP60C 위 카메라를 꽂고 bridge 를 켠다 (spikes/hp60c/README.md). 큐브 받침(모서리 자)을 매트에 고정.

    python spikes/soma_real_test.py check                          # 카메라 · 깊이가 들어오는지
    python spikes/soma_real_test.py start --origin 262.5 92.5      # 빈 받침 보정 → 세션 폴더
    python spikes/soma_real_test.py blocks "0,0=25 2,0=50 1,2=75"   # 높이 아는 블록 → 비율 · 흐림 (+ 자리 제안)
    python spikes/soma_real_test.py run                            # 조각을 하나씩 놓으며 읽기 · 기록
    python spikes/soma_real_test.py summary                        # 상황별 맞음 · 모름 · 틀림 표

--session 을 안 주면 가장 최근 세션. --depth 파일.npy 를 주면 카메라 대신 그 깊이로 (연습용).
--origin: 큐브 (0,0,0) 칸 모서리의 작업대 좌표 mm (매트 왼쪽 아래 눈금 0,0, x 오른쪽, y 로봇 쪽).
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.vision import cube_reader as cr  # noqa: E402
from app.vision import depth_topview as dt  # noqa: E402
from app.vision import soma_real as sr  # noqa: E402

LOG = ROOT / "logs" / "soma_real"
NAMES = {p: p.replace("soma_", "").upper() for p in sr.soma.SHAPES}


# ---------------- 카메라 ----------------
def grab(args, n: int | None = None) -> tuple[np.ndarray | None, np.ndarray]:
    """(컬러 BGR, 깊이 중앙값). --depth 가 있으면 그 파일."""
    if args.depth:
        d = np.load(args.depth)
        c = args.depth.with_name(args.depth.stem.replace("depth", "color") + ".png")
        return (cv2.imread(str(c)) if c.exists() else None), d
    from app.hw.camera import HP60CCamera

    cam = HP60CCamera(args.camera)
    if cam.open(2.0) != "연결됨":
        sys.exit(f"카메라 연결 실패: {cam.error}")
    frames, rgb, last, t0 = [], None, None, time.monotonic()
    try:
        while len(frames) < (n or args.frames):
            if time.monotonic() - t0 > 15:
                sys.exit("15초 동안 새 깊이 프레임이 부족해요 — bridge 창을 확인하세요")
            c, d = cam.read()
            if d is None or cam.frame_seq in (last, cam.initial_seq):
                time.sleep(0.02)
                continue
            last = cam.frame_seq
            frames.append(d)
            rgb = c
    finally:
        cam.close()
    return (rgb[:, :, ::-1].copy() if rgb is not None else None), dt.median_depth(frames)


def grab_still(args) -> tuple[np.ndarray | None, np.ndarray]:
    """두 번 찍어 큐브 자리가 같을 때까지 (손이 움직이는 중이면 기다림)."""
    if args.depth:
        return grab(args)
    for _ in range(5):
        c1, d1 = grab(args)
        c2, d2 = grab(args)
        a, b = d1.astype(float), d2.astype(float)
        ok = (a > 0) & (b > 0)
        if ok.any() and float(np.median(np.abs(a - b)[ok])) < 2.0:
            return c2, d2
        print("  움직임이 있어요 — 손을 떼고 기다립니다…")
    return c2, d2


def load_H():
    from app.vision import world_state as ws

    H, size, src = ws.load_top_h()
    if H is None:
        sys.exit(f"위 카메라 보정값 문제: {src}")
    print(f"  {src}")
    return H


# ---------------- 그림 ----------------
def overlay(cal: sr.Calib, color: np.ndarray | None, hts=None) -> np.ndarray | None:
    """컬러 사진 위에 큐브 9칸(바닥 · 맨 위 75 mm)을 그린다 — 받침이 맞는 자리인지 눈으로 확인."""
    if color is None:
        return None
    img = color.copy()
    m, pose = cal.model(), cal.cube_pose()
    for z, col in ((0.0, (0, 255, 0)), (75.0, (0, 200, 255))):
        for k in range(4):
            for a, b in (((k * 25, 0), (k * 25, 75)), ((0, k * 25), (75, k * 25))):
                xs, ys = pose.to_table(np.array([a[0], b[0]], float), np.array([a[1], b[1]], float))
                px = m.project(np.stack([xs, ys, [z, z]], 1))
                cv2.line(img, tuple(map(int, px[0])), tuple(map(int, px[1])), col, 1)
    if hts is not None:
        for i in range(3):
            for j in range(3):
                x, y = pose.to_table(np.array((i + 0.5) * 25), np.array((j + 0.5) * 25))
                p = m.project(np.array([[float(x), float(y), 0.0]]))[0]
                t = "-" if np.isnan(hts[i, j]) else f"{hts[i, j]:.0f}"
                cv2.putText(img, t, (int(p[0]) - 8, int(p[1]) + 4), 0, 0.35, (255, 255, 255), 1)
    return img


def save_pics(folder: Path, tag: str, cal, color, depth, hts=None) -> None:
    np.save(folder / f"{tag}_depth.npy", depth)
    if color is not None:
        cv2.imwrite(str(folder / f"{tag}_color.png"), color)
        ov = overlay(cal, color, hts)
        if ov is not None:
            cv2.imwrite(str(folder / f"{tag}_grid.png"), ov)
    view = cal.topview(depth)
    hv = np.clip(np.nan_to_num(view.height, nan=-10) / 80 * 255, 0, 255).astype(np.uint8)
    hv = cv2.applyColorMap(hv, cv2.COLORMAP_JET)
    hv[np.isnan(view.height)] = 0
    cv2.imwrite(str(folder / f"{tag}_height.png"), cv2.resize(hv, None, fx=3, fy=3))


# ---------------- 명령 ----------------
def session(args) -> sr.Session:
    if args.session:
        return sr.Session.load(Path(args.session))
    olds = sorted(p for p in LOG.glob("2*") if (p / "calib.json").exists())
    if not olds:
        sys.exit("세션이 없어요 — 먼저 start")
    print(f"  세션: {olds[-1]}")
    return sr.Session.load(olds[-1])


def cmd_check(args) -> None:
    color, d = grab(args, 3)
    v = d[d > 0]
    print(
        f"깊이 {d.shape} 잰 비율 {100 * v.size / d.size:.0f}%  가까운 {v.min()} · 가운데 {int(np.median(v))} mm"
    )
    print("컬러", None if color is None else color.shape)
    LOG.mkdir(parents=True, exist_ok=True)
    if color is not None:
        cv2.imwrite(str(LOG / "check_color.png"), color)
        print(f"사진: {LOG / 'check_color.png'}")


def cmd_start(args) -> None:
    H = load_H()
    print("빈 받침을 찍습니다 (큐브 자리에 아무것도 없어야 해요)…")
    color, d = grab(args, max(args.frames, 20))
    pose = cr.CubePose(args.origin[0], args.origin[1], args.yaw)
    cal = sr.calibrate(H, d, pose)
    s = sr.Session.new(LOG, datetime.now().strftime("%Y%m%d_%H%M%S"))
    s.cal = cal
    s.save()
    ok, hts = sr.check_empty(cal, d)
    save_pics(s.folder, "00_empty", cal, color, d, hts)
    m = cal.model()
    print(f"초점 {m.K[0, 0]:.0f} px · 카메라 위치 {np.round(m.c).tolist()} mm")
    print(
        f"매트 맞춤 남은 차이 {cal.fit_err_mm:.1f} mm · 평면 남은 차이 {cal.plane_resid_mm:.1f} mm"
    )
    print("빈 칸 높이 (mm):\n", np.round(hts, 1))
    if not ok:
        print("※ 큐브 자리가 비어 보이지 않아요 — 받침 · 자리를 확인하고 다시 start")
    if cal.fit_err_mm > 4 or cal.plane_resid_mm > 3:
        print("※ 맞춤 차이가 커요 — 카메라가 움직였으면 팀 보정부터 (메모리: 팀 값 하나)")
    print(f"세션 폴더: {s.folder}\n격자 그림: {s.folder / '00_empty_grid.png'} (초록 = 바닥 9칸)")


def cmd_blocks(args) -> None:
    s = session(args)
    truth = sr.parse_blocks(args.layout)
    color, d = grab_still(args)
    # 큐브 자리 제안 (저장은 자로 잰 값 그대로). 흐린 깊이에서 몇 mm 비켜 갈 수 있어
    # 실물 블록 사진으로 맞는지 확인하기 전에는 바꾸지 않는다 (12/08 가짜 흐림 시험).
    f = sr.refine_pose(s.cal, d, truth)
    if "err_mm" in f:
        x, y, yaw = f["pose"]
        print(
            f"큐브 자리 제안 (적용 안 함): {f['moved_mm']:.1f} mm · {f['turned_deg']:+.1f}° 옮기면 "
            f"높이 차 {f['err_before_mm']:.1f} → {f['err_mm']:.1f} mm"
            f"  (--origin {x:.1f} {y:.1f} --yaw {yaw:.1f})"
        )
        if not f["ok"] or f["moved_mm"] > 8 or abs(f["turned_deg"]) > 4:
            print("※ 자로 잰 값과 많이 달라 보여요 — 받침 · 모서리 자 · --origin 을 확인하세요")
    r = sr.measure_blocks(s.cal, d, truth)
    save_pics(s.folder, "01_blocks", s.cal, color, d, np.array(r["measured"]))
    print("잰 높이 (mm):\n", np.array(r["measured"]))
    print(
        f"높이 비율 {r['scale']:.3f} · 흐림 {r['blur_mm']:.1f} mm · 남은 차이 {r['err_mm']:.1f} mm"
    )
    if not 0.85 < r["scale"] < 1.15:
        print("※ 비율이 많이 달라요 — 블록 자리 · 높이를 다시 확인하세요 (저장 안 함)")
        return
    s.cal.scale, s.cal.blur_mm = r["scale"], r["blur_mm"]
    s.cal.blocks = {**r, "pose_hint": f}
    s.save()
    print("저장했어요. 블록을 치우고 run")


def ask(prompt: str, default: str = "") -> str:
    v = input(prompt).strip()
    return v or default


def cmd_run(args) -> None:
    s = session(args)
    print(
        f"높이 비율 {s.cal.scale:.3f} · 흐림 {s.cal.blur_mm:.1f} mm · 이미 놓인 조각 {list(s.placed)}"
    )
    n = len(s.steps())
    seg = None
    if not args.no_seg:
        from app.vision import world_state as ws

        seg = ws.default_segmenter()  # 팀 소마 분할 모델 — 조각 이름은 모델, 자리 · 높이는 깊이
    while len(s.placed) < 7:
        if ask("\n조각을 놓고(또는 시험할 상황을 만들고) Enter · q = 끝: ") == "q":
            break
        color, d = grab_still(args)
        dets = None
        if seg is not None and color is not None:
            dets = seg(color[:, :, ::-1].copy())
            seen = [f"{NAMES['_'.join(n.split('_')[:2])]} {sc:.2f}" for n, sc, _ in dets]
            print("  모델이 본 조각:", ", ".join(seen) or "없음")
        g, hts = sr.read_step(s, d, detections=dets)
        n += 1
        tag = f"{n:02d}"
        save_pics(s.folder, tag, s.cal, color, d, hts)
        print("기둥 높이 (mm, [x칸][y칸]):\n", np.round(hts, 0))
        if g.piece:
            print(
                f"▶ 판독: {NAMES[g.piece]} {sorted(g.cells)} (점수 {g.score:.1f}, 2등과 {g.margin:.1f})"
            )
        else:
            print(f"▶ 판독: 모름 — {g.reason}")
        print("  상황:", " · ".join(f"{k} {v}" for k, v in sr.SITUATIONS.items()))
        sit = sr.SITUATIONS.get(ask("  실제 상황 번호 [1]: ", "1"), "기타")
        tp, tc = None, None
        if sit in sr.SHOULD_READ:
            if g.piece and ask("  판독이 맞아요? [Y/n]: ", "y").lower() == "y":
                tp, tc = g.piece, sorted(g.cells)
            else:
                cands = sr.candidates(s, d)
                for i, (sc, p, c) in enumerate(cands, 1):
                    print(f"   {i}. {NAMES[p]} {c} (차이 {sc:.1f})")
                k = ask("  정답 번호 (없으면 Enter = 이번 기록 안 함): ")
                if k.isdigit() and 1 <= int(k) <= len(cands):
                    _, tp, tc = cands[int(k) - 1]
        result = sr.judge(g.piece, sorted(g.cells) if g.cells else None, sit, tp, tc)
        if sit in sr.SHOULD_READ and tp is None:
            print("  정답을 몰라 기록하지 않았어요 — 큐브를 바로잡고 다시 Enter")
            continue
        s.record(
            {
                "step": tag,
                "time": datetime.now().isoformat(timespec="seconds"),
                "placed_before": {p: [list(c) for c in cs] for p, cs in s.placed.items()},
                "situation": sit,
                "guess": g.piece,
                "guess_cells": sorted(g.cells) if g.cells else None,
                "reason": g.reason,
                "score": g.score,
                "margin": g.margin,
                "truth": tp,
                "truth_cells": tc,
                "columns": np.round(hts, 1).tolist(),
                "result": result,
            }
        )
        print(f"  기록: {result}" + ("  ← 위험! 사진을 남겨 두세요" if result == "틀림" else ""))
        if tp:
            s.placed[tp] = [tuple(c) for c in tc]
            s.save()
        else:
            print("  (정상 배치가 아니라 상태는 그대로 — 바로잡은 뒤 다음 단계)")
    print("\n" + sr.summarize(s.steps()))


def cmd_summary(args) -> None:
    s = session(args)
    print(sr.summarize(s.steps()))
    print(f"\n단계 {len(s.steps())}개 · 사진: {s.folder}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["check", "start", "blocks", "run", "summary"])
    ap.add_argument("layout", nargs="?", default="", help='blocks: "0,0=25 2,0=50"')
    ap.add_argument("--camera", type=int, default=0, help="bridge 카메라 번호 (0 = 위)")
    ap.add_argument("--frames", type=int, default=10, help="한 번 읽을 때 모을 깊이 장 수")
    ap.add_argument("--origin", type=float, nargs=2, default=[262.5, 92.5])
    ap.add_argument("--yaw", type=float, default=0.0)
    ap.add_argument("--session", default="")
    ap.add_argument("--no-seg", action="store_true", help="분할 모델 없이 깊이만으로")
    ap.add_argument("--depth", type=Path, default=None, help="카메라 대신 저장한 깊이 .npy")
    args = ap.parse_args()
    {"check": cmd_check, "start": cmd_start, "blocks": cmd_blocks, "run": cmd_run}.get(
        args.cmd, cmd_summary
    )(args)


if __name__ == "__main__":
    main()
