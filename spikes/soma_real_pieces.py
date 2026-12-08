"""매트 위에 낱개로 놓인 소마 조각을 위 카메라 사진 한 장으로 읽어 보는 확인 도구 (#16).

큐브 조립 판독(`soma_real_test.py run`)과 같은 계산을 쓴다.
- 조각 이름: 팀 소마 분할 모델 (`--no-seg` 이면 깊이만)
- 자리 · 높이: 깊이 (`cube_reader.read_placement`)
- 사진 겹침: 그 자리에 3D 정육면체를 그려 모델 마스크와 IoU

자리 찾기 순서 (12/08 PR #216 리뷰 반영):
1. 깊이로 거칠게 (10 mm · 10°) → 곱게 (2 mm · 2°)
2. 사진 겹침이 가장 큰 자리를 깊이 답에서 다시 찾음 — 2 mm · 2° 씩 겹침이 커지는 쪽으로, 최대 20 mm · 20° (`--no-photo-fine` 이면 안 함)
   거친 격자에 걸려 0.62~0.80 으로 낮게 나오던 겹침을, 사진만으로 찾은 최고값(0.85~0.90)과 비교하려고.

사용 예 (저장소 폴더에서):
    .venv\\Scripts\\python.exe spikes\\soma_real_pieces.py --session logs\\soma_real\\20261208_113302
    .venv\\Scripts\\python.exe spikes\\soma_real_pieces.py --session ... --at 284,287 --at 201,345

세션 폴더(calib.json)는 `soma_real_test.py start` 로 만든다. 로봇팔은 쓰지 않는다.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.vision import cube_reader as cr  # noqa: E402
from app.vision import depth_topview as dt  # noqa: E402
from app.vision import soma_real as sr  # noqa: E402

# 12/07 사진에서 조각 하나씩 찍은 픽셀 (색 이름은 사람이 본 것)
PIX_20261207 = {
    "빨강": (284, 287),
    "주황": (201, 345),
    "노랑": (502, 162),
    "초록": (276, 341),
    "갈색": (213, 282),
}
LOOSE = {"blur_mm": 7.0, "min_margin": 0, "seat_mm": 99, "lift_mm": 99, "new_col_mm": 99}


def _search(view, poses, who):
    best = None
    for q in poses:
        g = cr.read_placement({}, view, q, left=who, **LOOSE)
        if g.piece and (best is None or g.score < best[0]):
            best = (g.score, g, q)
    return best


def _grid(q: cr.CubePose, step_mm: float, step_deg: float, n: int) -> list[cr.CubePose]:
    r = range(-n, n + 1)
    return [
        cr.CubePose(q.x + i * step_mm, q.y + j * step_mm, q.yaw_deg + k * step_deg)
        for k in r
        for i in r
        for j in r
    ]


def photo_fine(cal: sr.Calib, q: cr.CubePose, piece: str, cells, mask, limit=20.0, step=2.0):
    """깊이 답에서 시작해 사진 겹침이 커지는 쪽으로 한 걸음(2 mm · 2°)씩 옮김. (IoU, 자리).

    깊이 답에서 limit(mm · °) 넘게는 가지 않는다 (조각 이름 · 칸 모양은 깊이 답 그대로).
    """

    def iou(p):
        return sr.photo_iou(replace(cal, pose=[p.x, p.y, p.yaw_deg]), {}, piece, cells, mask)

    best = (iou(q), q)
    for _ in range(50):
        nxt = max(
            (
                (iou(p), p)
                for p in _grid(best[1], step, step, 1)
                if abs(p.x - q.x) <= limit
                and abs(p.y - q.y) <= limit
                and abs(p.yaw_deg - q.yaw_deg) <= limit
            ),
            key=lambda r: r[0],
        )
        if nxt[0] <= best[0]:
            break
        best = nxt
    return best


def _draw(col, m, q, g, mask, label_at):
    ids, _ = sr.render_ids(m, q, {g.piece: g.cells}, col.shape[:2])
    cnt, _ = cv2.findContours(
        (ids > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    cv2.drawContours(col, cnt, -1, (0, 255, 255), 1)  # 노랑: 그린 조각
    if mask is not None:
        cnt, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(col, cnt, -1, (255, 255, 0), 1)  # 하늘: 모델 마스크
    cv2.putText(col, g.piece[5:].upper(), label_at, 0, 0.6, (255, 0, 255), 2)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--session", type=Path, required=True, help="calib.json 이 있는 세션 폴더")
    ap.add_argument("--depth", type=Path, default=Path("logs/soma_real/20261207_top_depth.npy"))
    ap.add_argument("--color", type=Path, default=Path("logs/soma_real/20261207_top_color.png"))
    ap.add_argument("--at", action="append", default=[], help="조각 픽셀 u,v (여러 번)")
    ap.add_argument("--no-seg", action="store_true", help="분할 모델 없이 깊이만")
    ap.add_argument("--no-photo-fine", action="store_true", help="사진 겹침으로 다시 찾지 않음")
    ap.add_argument("--out", type=Path, default=None, help="결과 그림 (기본: 세션/pieces_read.png)")
    a = ap.parse_args(argv)

    cal = sr.Session.load(a.session).cal
    m = cal.model()
    d = np.load(a.depth)
    col = cv2.imread(str(a.color))
    if col is None:
        print(f"컬러 사진을 못 읽음: {a.color}")
        return 1
    pix = (
        {f"#{i + 1}": tuple(int(v) for v in s.split(",")) for i, s in enumerate(a.at)}
        if a.at
        else PIX_20261207
    )
    X, Y, Z = m.table_points(d)
    h = Z - cal.mat_plane().z(X, Y)

    dets, labels, pm = [], None, {}
    if not a.no_seg:
        from app.vision import world_state as ws

        dets = ws.default_segmenter()(col[:, :, ::-1].copy())
        print("모델이 찾은 조각:", [(n, round(sc, 2), int(mk.sum())) for n, sc, mk in dets])
        labels = sr.label_image(dets, col.shape)
        pm = sr.piece_masks(dets)

    out = col.copy()
    for name, (u, v) in pix.items():
        t0 = time.time()
        win = (slice(v - 40, v + 40), slice(u - 40, u + 40))
        hm = np.nan_to_num(h[win]) > 10
        if not hm.any():
            print(f"{name}: 매트보다 10 mm 넘게 솟은 곳이 없음 → 모름")
            continue
        cx, cy = float(np.mean(X[win][hm])), float(np.mean(Y[win][hm]))
        view = dt.make_topview(
            m,
            d,
            cr.CubePose(cx - 37.5, cy - 37.5),
            plane=cal.mat_plane(),
            margin_mm=90,
            labels=labels,
        )
        who = None
        if labels is not None:
            names, cnt = np.unique(labels[win][labels[win] != ""], return_counts=True)
            who = [str(names[np.argmax(cnt)])] if len(names) else None
        coarse = [
            cr.CubePose(cx + dx, cy + dy, yaw)
            for yaw in range(-40, 41, 10)
            for dx in range(-55, 1, 10)
            for dy in range(-55, 1, 10)
        ]
        r = _search(view, coarse, who)
        if r is None:
            print(f"{name}: 모델 {who} · 9칸 안에 맞는 자리 없음 → 모름")
            continue
        r = _search(view, _grid(r[2], 2, 2, 2), who) or r
        sc, g, q = r
        gs = cr.read_placement({}, view, q, blur_mm=7.0, left=who)
        verdict = gs.piece[5:].upper() if gs.piece else "모름 — " + gs.reason
        print(f"{name}: 모델 {who} · 깊이 {g.piece[5:].upper()} 점수 {sc:.1f} → 판정 {verdict}")
        mask = pm.get(g.piece)
        if mask is not None:
            iou = sr.photo_iou(replace(cal, pose=[q.x, q.y, q.yaw_deg]), {}, g.piece, g.cells, mask)
            line = f"   사진 겹침: 깊이 자리 {iou:.2f}"
            if not a.no_photo_fine:
                iou2, q2 = photo_fine(cal, q, g.piece, g.cells, mask)
                dmm = float(np.hypot(q2.x - q.x, q2.y - q.y))
                line += f" → 사진으로 다시 찾음 {iou2:.2f} (깊이 자리와 {dmm:.1f} mm · {q2.yaw_deg - q.yaw_deg:+.0f}°)"
                q = q2
            print(line)
        _draw(out, m, q, g, mask, (u + 28, v - 22))
        print(f"   ({time.time() - t0:.0f}초)")
    dst = a.out or a.session / "pieces_read.png"
    cv2.imwrite(str(dst), out)
    print(f"그림: {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
