"""실물 소마 조립 판독 시험 (#16, 개인 시험) — 카메라 없이도 돌아가는 계산 부분.

순서: 빈 받침 보정(calibrate) → 블록으로 높이 비율 · 흐림 재기(measure_blocks)
→ 조각마다 읽기(read_step)
→ 사람이 맞음 · 틀림을 적음(record) → 표(summarize).
카메라 읽기와 사람 입력은 spikes/soma_real_test.py 가 한다. 팔은 쓰지 않는다.
세션 폴더(logs/soma_real/<시각>/, Git 제외)에 보정 · 단계 기록 · 사진을 남긴다.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from app.core import soma
from app.vision import cube_reader as cr
from app.vision import depth_topview as dt

SITUATIONS = {
    "1": "정상으로 놓음",
    "2": "덜 끼움 (눌러 달라고 해야 함)",
    "3": "비스듬히 걸침",
    "4": "손이 큐브 위에",
    "5": "두 조각 한꺼번에",
    "6": "놓았다가 다시 뺌 · 그대로",
    "7": "큐브를 밀거나 돌림",
    "8": "기타",
}
BLURS = tuple(np.arange(2.0, 14.1, 0.5))  # 블록으로 흐림을 찾을 범위 (mm)
SHOULD_READ = {"정상으로 놓음"}  # 이 상황만 '조각 하나'로 읽어야 맞다. 나머지는 되물어야 맞다.


@dataclass
class Calib:
    """한 세션의 보정. 카메라나 받침을 옮기면 새로 한다."""

    K: list
    R: list
    c: list
    plane: list  # [a, b, c] 빈 매트 평면 (작업대 mm)
    pose: list  # 큐브 (0,0,0) 칸 모서리 [x, y, yaw_deg] — 받침이 정한 자리
    fit_err_mm: float
    plane_resid_mm: float
    scale: float = 1.0  # 깊이 높이 비율 (블록으로 잼)
    blur_mm: float = 7.0  # 높이 흐림 (블록으로 잼, 12/07 실측 약 7)
    blocks: dict = field(default_factory=dict)  # 잰 블록 기록

    def model(self) -> dt.CameraModel:
        return dt.CameraModel(
            np.asarray(self.K), np.asarray(self.R), np.asarray(self.c), 1.0, self.fit_err_mm
        )

    def mat_plane(self) -> dt.MatPlane:
        a, b, c = self.plane
        return dt.MatPlane(a, b, c, self.plane_resid_mm, 0)

    def cube_pose(self) -> cr.CubePose:
        return cr.CubePose(*self.pose)

    def topview(self, depth: np.ndarray, use_scale: bool = True, labels=None) -> cr.TopView:
        return dt.make_topview(
            self.model(),
            depth,
            self.cube_pose(),
            plane=self.mat_plane(),
            scale=self.scale if use_scale else 1.0,
            labels=labels,
        )


def calibrate(H_px_to_table, empty_depth: np.ndarray, pose: cr.CubePose) -> Calib:
    """빈 받침(조각 없음) 깊이로 카메라 · 매트 평면을 맞춘다."""
    m = dt.CameraModel.fit(H_px_to_table, empty_depth)
    pl = dt.fit_mat_plane(m, empty_depth)
    return Calib(
        K=m.K.tolist(),
        R=m.R.tolist(),
        c=m.c.tolist(),
        plane=[pl.a, pl.b, pl.c],
        pose=[pose.x, pose.y, pose.yaw_deg],
        fit_err_mm=m.fit_err_mm,
        plane_resid_mm=pl.resid_mm,
    )


def check_empty(cal: Calib, depth: np.ndarray, tol_mm: float = 4.0) -> tuple[bool, np.ndarray]:
    """큐브 자리 9칸이 모두 비었는지 (보정 직후 · 시작 전 확인)."""
    hts, _ = cr.columns(cal.topview(depth), cal.cube_pose())
    ok = bool(np.all(np.abs(np.nan_to_num(hts, nan=99.0)) < tol_mm))
    return ok, hts


def parse_blocks(text: str) -> np.ndarray:
    """'0,0=25 1,0=50' → 칸별 높이 3×3 (적지 않은 칸 0)."""
    g = np.zeros((3, 3))
    for part in text.split():
        cell, h = part.split("=")
        i, j = (int(v) for v in cell.split(","))
        g[i, j] = float(h)
    return g


def measure_blocks(cal: Calib, depth: np.ndarray, truth: np.ndarray, blurs: tuple = BLURS) -> dict:
    """높이를 아는 블록을 칸에 올려 찍은 깊이 → 높이 비율 · 흐림.

    비율: 블록 칸의 '흐림 반영 예상'과 측정의 최소제곱 비율. 흐림: 9칸 전체 차이가 가장 작은 값.
    """
    hts, _ = cr.columns(cal.topview(depth, use_scale=False), cal.cube_pose())
    ok = ~np.isnan(hts)
    best = None
    for b in blurs:
        e = cr._expect(truth, float(b))
        k = float(np.dot(hts[ok], e[ok]) / max(np.dot(e[ok], e[ok]), 1e-9))
        err = float(np.abs(hts[ok] - k * e[ok]).mean())
        if best is None or err < best[2]:
            best = (float(b), k, err)
    blur, scale, err = best
    return {
        "blur_mm": blur,
        "scale": scale,
        "err_mm": err,
        "measured": np.round(hts, 1).tolist(),
        "truth": truth.tolist(),
    }


def _block_err(
    view: cr.TopView, pose: cr.CubePose, truth: np.ndarray, near_mm: float, blur_mm: float
) -> float:
    """이 큐브 자리라면 블록 높이 지도가 잰 높이와 얼마나 다른가 (mm 평균, 비율은 맞춰서).

    카메라 깊이는 모서리가 흐리게 나오므로 예상 지도도 같은 만큼(blur_mm) 흐려서 비교한다.
    흐리지 않으면 키 큰 블록 쪽으로 자리가 몇 mm 끌려간다 (가짜 깊이로 확인).
    """
    import cv2

    X, Y = view.grid()
    u, v = pose.to_cube(X, Y)
    i = np.floor(u / cr.CUBE_MM).astype(int)
    j = np.floor(v / cr.CUBE_MM).astype(int)
    inside = (i >= 0) & (i < 3) & (j >= 0) & (j < 3)
    exp = np.zeros(u.shape, np.float32)
    exp[inside] = truth[i[inside], j[inside]]
    if blur_mm > 0:
        exp = cv2.GaussianBlur(exp, (0, 0), blur_mm / view.mm_per_px)
    near = (u > -near_mm) & (u < 75 + near_mm) & (v > -near_mm) & (v < 75 + near_mm)
    sel = near & ~np.isnan(view.height)
    e = exp[sel].astype(float)
    h = view.height[sel]
    k = float(np.dot(h, e) / max(np.dot(e, e), 1e-9))  # 높이 비율 (아직 안 잰 값)
    return float(np.abs(h - k * e).mean())


def refine_pose(
    cal: Calib,
    depth: np.ndarray,
    truth: np.ndarray,
    span_mm: float = 10.0,
    span_deg: float = 5.0,
    near_mm: float = 15.0,
    blur_mm: float | None = None,
) -> dict:
    """높이를 아는 블록 깊이로 큐브 자리(자로 잰 --origin · --yaw)를 다듬는다.

    blur_mm: 예상 지도를 흐릴 양 (기본 0 — 흐려도 가짜 흐림 깊이에서 나아지지 않음, 12/08 확인).

    자로 잰 자리에서 ±span_mm · ±span_deg 안을 찾아, 블록 높이 지도가 잰 깊이와 가장 잘 맞는
    자리를 고른다 (2 mm · 1° 로 넓게 → 0.5 mm · 0.5° 로 좁게). 범위 끝에 걸리면 자가 많이
    틀렸거나 받침이 밀린 것이라 ok False. 돌려주는 값: pose [x, y, yaw], moved_mm, turned_deg,
    err_before_mm, err_mm, ok, reason.
    """
    x0, y0, a0 = (float(v) for v in cal.pose)
    blur_mm = 0.0 if blur_mm is None else blur_mm
    out = {"pose": list(cal.pose), "moved_mm": 0.0, "turned_deg": 0.0, "ok": False}
    if np.count_nonzero(truth) < 2:
        return {**out, "reason": "블록이 두 개 이상 있어야 자리를 다듬을 수 있어요"}
    view = cal.topview(depth, use_scale=False)  # 지도는 넉넉해서(대각선 + 30 mm) 다시 안 만든다

    def err(dx, dy, da):
        return _block_err(view, cr.CubePose(x0 + dx, y0 + dy, a0 + da), truth, near_mm, blur_mm)

    before = err(0.0, 0.0, 0.0)
    best = (before, 0.0, 0.0, 0.0)
    for da in np.arange(-span_deg, span_deg + 0.01, 1.0):
        for dx in np.arange(-span_mm, span_mm + 0.01, 2.0):
            for dy in np.arange(-span_mm, span_mm + 0.01, 2.0):
                e = err(dx, dy, da)
                if e < best[0]:
                    best = (e, dx, dy, da)
    _, bx, by, ba = best
    for da in np.arange(-1.0, 1.01, 0.5):
        for dx in np.arange(-1.5, 1.51, 0.5):
            for dy in np.arange(-1.5, 1.51, 0.5):
                cx, cy = (
                    float(np.clip(bx + dx, -span_mm, span_mm)),
                    float(np.clip(by + dy, -span_mm, span_mm)),
                )
                ca = float(np.clip(ba + da, -span_deg, span_deg))
                e = err(cx, cy, ca)
                if e < best[0]:
                    best = (e, cx, cy, ca)
    e, bx, by, ba = best
    edge = max(abs(bx), abs(by)) >= span_mm - 0.25 or abs(ba) >= span_deg - 0.25
    return {
        "pose": [round(x0 + bx, 2), round(y0 + by, 2), round(a0 + ba, 2)],
        "moved_mm": round(float(np.hypot(bx, by)), 2),
        "turned_deg": round(float(ba), 2),
        "err_before_mm": round(before, 2),
        "err_mm": round(e, 2),
        "ok": not edge,
        "reason": (
            f"다듬는 범위(±{span_mm:.0f} mm · ±{span_deg:.0f}°) 끝에 걸렸어요 — "
            "받침 · 모서리 자 · --origin 을 다시 확인하세요"
            if edge
            else ""
        ),
    }


@dataclass
class Session:
    folder: Path
    cal: Calib | None = None
    placed: dict = field(default_factory=dict)  # 조각 → 칸 목록 (사람이 확인한 지금 상태)

    @classmethod
    def new(cls, root: Path, name: str) -> Session:
        f = root / name
        f.mkdir(parents=True, exist_ok=True)
        return cls(f)

    @classmethod
    def load(cls, folder: Path) -> Session:
        s = cls(folder)
        if (folder / "calib.json").exists():
            s.cal = Calib(**json.loads((folder / "calib.json").read_text(encoding="utf-8")))
        if (folder / "placed.json").exists():
            raw = json.loads((folder / "placed.json").read_text(encoding="utf-8"))
            s.placed = {p: [tuple(c) for c in cs] for p, cs in raw.items()}
        return s

    def save(self) -> None:
        if self.cal is not None:
            (self.folder / "calib.json").write_text(
                json.dumps(asdict(self.cal), ensure_ascii=False, indent=1), encoding="utf-8"
            )
        (self.folder / "placed.json").write_text(
            json.dumps({p: [list(c) for c in cs] for p, cs in self.placed.items()}),
            encoding="utf-8",
        )

    def before(self) -> dict[str, frozenset]:
        return {p: frozenset(tuple(c) for c in cs) for p, cs in self.placed.items()}

    def base_view(self) -> cr.TopView | None:
        """빈 받침 지도 (start 때 찍은 것) — 받침 · 모서리 자 높이를 바깥 검사에서 뺀다."""
        f = self.folder / "00_empty_depth.npy"
        return self.cal.topview(np.load(f)) if f.exists() and self.cal else None

    def steps(self) -> list[dict]:
        f = self.folder / "steps.jsonl"
        if not f.exists():
            return []
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]

    def record(self, entry: dict) -> None:
        with (self.folder / "steps.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def render_ids(
    model: dt.CameraModel, pose: cr.CubePose, asm: dict, shape: tuple[int, int]
) -> tuple[np.ndarray, list[str]]:
    """조립 상태를 사진에 그린다 (팀 soma_pose.render_mask 와 같은 방법 + 가림).

    칸마다 정육면체 꼭짓점 8개를 사진에 옮겨 볼록 껍질을 칠한다. 카메라에서 먼 칸부터 칠해
    가까운 칸이 덮게 한다. 돌려주는 값: 픽셀마다 (조각 번호 + 1, 0 = 없음), 조각 이름 목록.
    """
    import itertools

    import cv2

    names = list(asm)
    box = np.array(list(itertools.product((0, 1), repeat=3)), float) * cr.CUBE_MM
    cubes = []
    for k, p in enumerate(names):
        for x, y, z in asm[p]:
            corner = box + np.array([x, y, z], float) * cr.CUBE_MM
            tx, ty = pose.to_table(corner[:, 0], corner[:, 1])
            pts = np.stack([tx, ty, corner[:, 2]], 1)
            dist = float(np.linalg.norm(pts.mean(0) - model.center))
            cubes.append((dist, k + 1, pts))
    img = np.zeros(shape, np.uint8)
    for _, k, pts in sorted(cubes, key=lambda t: -t[0]):
        hull = cv2.convexHull(np.round(model.project(pts) * 16).astype(np.int32))
        cv2.fillConvexPoly(img, hull, k, shift=4)
    return img, names


def mask_iou(a: np.ndarray, b: np.ndarray) -> float:
    u = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / u) if u else 0.0


def piece_masks(detections) -> dict[str, np.ndarray]:
    """팀 분할 결과 → 조각 이름마다 마스크 (같은 조각이 여러 개 잡히면 합침)."""
    out: dict[str, np.ndarray] = {}
    for name, _, mask in detections:
        p = "_".join(name.split("_")[:2])
        out[p] = out[p] | mask if p in out else mask.copy()
    return out


def photo_iou(cal: Calib, before: dict, piece: str, cells, mask: np.ndarray) -> float:
    """이 자리에 이 조각을 놓았다면 사진에 보일 모양 vs 모델 마스크 겹침."""
    ids, names = render_ids(cal.model(), cal.cube_pose(), {**before, piece: cells}, mask.shape)
    return mask_iou(ids == names.index(piece) + 1, mask)


def label_image(detections, shape) -> np.ndarray:
    """팀 분할 결과 [(ID 'soma_z_0', 점수, 마스크)] → 픽셀마다 조각 이름 (점수 높은 것이 위)."""
    lab = np.full(shape[:2], "", dtype=object)
    for name, _, mask in sorted(detections, key=lambda d: d[1]):
        lab[mask] = "_".join(name.split("_")[:2])
    return lab


def new_pieces(view: cr.TopView, pose: cr.CubePose, before: dict, min_px: int = 25) -> list[str]:
    """큐브 9칸 안에 보이는 조각 이름 중 아직 안 놓인 것 (분할 모델이 본 것, 작은 조각은 무시)."""
    X, Y = view.grid()
    u, v = pose.to_cube(X, Y)
    inside = (u >= 0) & (u < 75) & (v >= 0) & (v < 75)
    names, counts = np.unique(view.color[inside & (view.color != "")], return_counts=True)
    return sorted(
        str(n) for n, c in zip(names, counts, strict=True) if c >= min_px and n not in before
    )


def read_step(
    sess: Session,
    depth: np.ndarray,
    labels: np.ndarray | None = None,
    detections: list | None = None,
    min_iou: float = 0.35,
    pick_iou: float = 0.5,
    lead_iou: float = 0.15,
) -> tuple[cr.Guess, np.ndarray]:
    """지금 깊이 (+ 분할 모델 조각 이름) → 판독.

    조각 이름은 팀 분할 모델이 정하고(새 조각 하나만 보이면 그 조각만 후보),
    깊이는 자리 · 높이만 정한다.
    새 조각이 둘 이상 보이면 묻는다. 모델이 못 보면 깊이만으로 (모든 남은 조각).
    detections(모델 마스크)를 주면 사진 겹침(IoU)으로 확인한다 (팀 3D 자세 맞추기와 같은 방법):
    - 깊이 답의 겹침이 min_iou 보다 작으면 묻는다 (깊이와 사진이 다른 말을 함).
    - 깊이가 '두 가지 이상'이면 그럴듯한 후보 중 겹침이 pick_iou 이상이고 2등보다 lead_iou
      앞서면 그 자리로 정한다.
    """
    if detections is not None and labels is None:
        labels = label_image(detections, depth.shape)
    cal = sess.cal
    view = cal.topview(depth, labels=labels)
    before = sess.before()
    kw = {}
    if labels is not None:
        seen = new_pieces(view, cal.cube_pose(), before)
        if len(seen) >= 2:
            hts, _ = cr.columns(view, cal.cube_pose())
            names = ", ".join(n.replace("soma_", "").upper() for n in seen)
            return cr.Guess(None, None, 0.0, 0.0, 0, f"새 조각이 둘 이상 보여요 ({names})"), hts
        if len(seen) == 1:
            kw["left"] = seen
    g = cr.read_with_tracking(
        before, view, cal.cube_pose(), blur_mm=cal.blur_mm, base=sess.base_view(), **kw
    )
    masks = piece_masks(detections) if detections else {}
    if g.piece is not None and g.piece in masks:
        iou = photo_iou(cal, before, g.piece, g.cells, masks[g.piece])
        if iou < min_iou:
            g = cr.Guess(
                None,
                None,
                g.score,
                g.margin,
                g.n_cand,
                f"사진 모양과 깊이가 안 맞아요 (겹침 {iou:.2f})",
            )
    elif g.piece is None and g.reason.startswith("두 가지") and masks:
        cands = [c for c in candidates(sess, depth, n=12) if c[0] <= 6.0 and c[1] in masks]
        if kw.get("left"):
            cands = [c for c in cands if c[1] in kw["left"]]
        scored = sorted(
            (
                (photo_iou(cal, before, p, frozenset(map(tuple, c)), masks[p]), p, c)
                for _, p, c in cands
            ),
            reverse=True,
        )
        if scored and scored[0][0] >= pick_iou:
            lead = scored[0][0] - (scored[1][0] if len(scored) > 1 else 0.0)
            if lead >= lead_iou:
                iou, p, c = scored[0]
                g = cr.Guess(
                    p,
                    frozenset(map(tuple, c)),
                    g.score,
                    lead,
                    g.n_cand,
                    f"사진 겹침으로 정함 ({iou:.2f})",
                )
    hts, _ = cr.columns(view, cal.cube_pose())
    return g, hts


def candidates(sess: Session, depth: np.ndarray, n: int = 6) -> list[tuple[float, str, list]]:
    """정답을 고를 때 보여 줄 후보 (점수 순). 판독이 틀렸거나 모를 때 사람이 고른다."""
    cal = sess.cal
    view = cal.topview(depth)
    before = sess.before()
    filled = frozenset().union(*before.values()) if before else frozenset()
    hts, _ = cr.columns(view, cal.cube_pose())
    ok = ~np.isnan(hts)
    out = []
    for p in soma.SHAPES:
        if p in before:
            continue
        for c in soma.placements(p):
            if not c.isdisjoint(filled) or not soma.supported(c, filled):
                continue
            eh, _ = cr._levels({**before, p: c})
            e = cr._expect(eh, cal.blur_mm)
            out.append((float(np.abs(hts - e)[ok].mean()), p, sorted(c)))
    out.sort(key=lambda t: t[0])
    return out[:n]


def judge(guess_piece, guess_cells, situation: str, truth_piece, truth_cells) -> str:
    """맞음 · 모름 · 틀림. 정상 배치가 아니면 되물어야(모름) 맞고, 읽어 버리면 틀림."""
    if guess_piece is None:
        return "모름"
    if situation not in SHOULD_READ:
        return "틀림"
    ok = guess_piece == truth_piece and sorted(map(tuple, guess_cells)) == sorted(
        map(tuple, truth_cells or [])
    )
    return "맞음" if ok else "틀림"


def summarize(steps: list[dict]) -> str:
    """상황별 맞음 · 모름 · 틀림 표 (마크다운)."""
    rows: dict[str, dict[str, int]] = {}
    for s in steps:
        r = rows.setdefault(s["situation"], {"맞음": 0, "모름": 0, "틀림": 0})
        r[s["result"]] += 1
    lines = ["| 상황 | 맞음 | 모름(되물음) | 틀림 |", "|---|---:|---:|---:|"]
    for k, r in rows.items():
        lines.append(f"| {k} | {r['맞음']} | {r['모름']} | {r['틀림']} |")
    tot = {k: sum(r[k] for r in rows.values()) for k in ("맞음", "모름", "틀림")}
    lines.append(f"| 합계 | {tot['맞음']} | {tot['모름']} | {tot['틀림']} |")
    return "\n".join(lines)
