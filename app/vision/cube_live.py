"""소마 큐브 판독 부품 — 화면 없이 '지금 큐브에 무엇이 어디 놓였나'를 읽는다 (#228).

한방 v2 · 대화 · 팔이 같은 판독 결과를 쓰게 하려고, 실물 시험 도구(#216)와 12/09~10 녹화로
고친 판독 방법을 화면 없는 함수로 옮긴다. 로봇을 움직이지 않는다.

PR1 (이 파일의 지금 내용): 읽기 핵심
- read_view: 위 카메라 높이 지도(TopView) 한 장 + 놓기 전 상태 → 새 조각 판독
  - 큐브 자리 다듬기 (칸 안 높이가 가장 고른 자리, ±10 mm · ±4°)
  - 가려진 기둥 채우기: 맨 위 조각에 가려 기둥이 3~6개만 재지면, 못 잰 기둥은 '놓기 전 높이'로 본다
  - 첫 조각 다시 읽기: 조각 1개일 때 다음 조각이 안 맞으면 첫 조각 자리를 바닥 자리 전부로 바꿔 봄
  - 첫 조각을 각도부터 다시: 그래도 안 맞으면 두 조각을 처음부터 같이 읽음 (12/10 녹화 P → A)
  - 격자 한 칸 밀기: 큐브가 작을 때 3×3 격자가 한 칸 밀린 경우
- side_camera: 팀 보정(config/camera_calibration.yaml)의 옆 카메라 H → 3D 카메라 모델

PR2a: 시간 흐름 — CubeLive.step_view(Obs) → CubeReport
- 손이 빠지고 1초 조용하면 한 번 읽기. 칸으로 돌아온 · 보관대에 보이는 조각은 큐브에서 뺌
- 칸에서 꺼낸 조각을 먼저 후보로, 못 읽으면 뺌 · 옮김 · 바꿔 끼움 · 건드림 · '?' 받기 순서로 판단
- 두 개 넘게 한꺼번에 놓으면 한 번 더 읽기, 다 치우면 처음부터, 남은 해답 수(ways_left)

숫자 출처: 12/09~10 녹화 9개 채점 (조각 73/83). 카메라 → 관찰 바꾸기 · 애매함 판단은 다음 PR.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import numpy as np

from app.core import soma
from app.skills.grasp import SHAPES
from app.vision import cube_reader as cr
from app.vision.soma_pose import CameraModel

REF_SPAN_MM, REF_STEP_MM, REF_YAW_DEG = 10.0, 2.5, 4.0  # 큐브 자리 다듬기 범위
COLOR_W = 15.0  # 두 카메라 색과 표면 높이의 오차 비율에 곱할 가중치
FILL_MIN_SEEN = 3  # 가려진 기둥 채우기: 그래도 이만큼은 재져야 읽는다
FILL_BELOW = 7  # 이보다 적게 재질 때만 채운다 (원래 판독이 포기하던 때만 — 7 이상이면 그대로)
REREAD_SCORE = 10.0  # 조각 1개일 때 다음 조각 점수가 이보다 나쁘면 첫 조각도 다시 읽기
REREAD_MAX = 12.0  # 다시 읽은 점수가 이보다 좋을 때만 받는다 (나쁘면 둘 다 틀린 것)
REREAD_GAIN = 4.0  # 이만큼은 좋아져야 첫 조각 자리를 바꾼다 (녹화: 2~3 좋아진 건 오히려 틀림)
LOOSE = dict(min_margin=0.0, max_score=1e9, seat_mm=1e9, lift_mm=1e9, new_col_mm=1e9)


@dataclass
class Reading:
    """판독 한 번의 결과."""

    guess: cr.Guess  # 새 조각 (piece None = 모름, reason 에 사람에게 할 말)
    pose: cr.CubePose | None  # 이번 큐브 자리 — guess.cells · before 의 칸 번호가 이 자리 기준
    before: dict[
        str, frozenset
    ]  # 놓기 전 상태를 이번 번호로 옮긴 것 (첫 조각을 다시 읽었으면 바뀜)
    note: str = ""  # 무엇을 했는지 (로그용, 예: "첫 조각을 처음부터 다시 읽음")

    @property
    def state(self) -> dict[str, frozenset]:
        """새 조각까지 넣은 상태 (모르면 놓기 전 그대로)."""
        if self.guess.piece is None:
            return dict(self.before)
        return {**self.before, self.guess.piece: self.guess.cells}


def side_camera(cfg: dict, slot: str = "side", focal_px: float | None = None) -> CameraModel:
    """카메라 보정(table_calib.load / team_only)의 H(픽셀 → 매트 mm) → 3D 카메라 모델.

    렌즈 값은 H 에서 어림한다 (soma_pose.CameraModel.from_homography). 파일은 읽기만.
    """
    c = cfg["cameras"][slot]
    return CameraModel.from_homography(np.asarray(c["H"], float), tuple(c["image_size"]), focal_px)


# ---------------- 큐브 자리 ----------------
def _pose_cost(h: np.ndarray, X: np.ndarray, Y: np.ndarray, q: cr.CubePose) -> float:
    """자리 q 의 칸마다 안쪽(가장자리 4 mm 빼고) 높이가 얼마나 고른지 + 큐브 밖으로 솟은 양."""
    u, v = q.to_cube(X, Y)
    i, j = np.floor(u / cr.CUBE_MM), np.floor(v / cr.CUBE_MM)
    fu, fv = u - i * cr.CUBE_MM, v - j * cr.CUBE_MM
    inside = (i >= 0) & (i < 3) & (j >= 0) & (j < 3)
    inner = inside & (fu > 4) & (fu < 21) & (fv > 4) & (fv < 21)
    out = (~inside) & (h > 12.5) & (u > -25) & (u < 100) & (v > -25) & (v < 100)
    # 9칸을 따로 자르지 않고 각 칸의 개수, 높이 합, 제곱합을 한 번에 모은다.
    group = (3 * i[inner] + j[inner]).astype(int)
    values = h[inner].astype(float, copy=False)
    counts = np.bincount(group, minlength=9)
    high = np.bincount(group[values >= 12.5], minlength=9)
    valid = (counts >= 8) & (high > 0)
    if not valid.any():
        return float("inf")
    n = counts[valid]
    total = np.bincount(group, values, minlength=9)[valid]
    squares = np.bincount(group, values * values, minlength=9)[valid]
    weighted_std = np.sqrt(np.maximum(n * squares - total * total, 0))
    return float(weighted_std.sum() / n.sum() + 0.02 * out.sum())


def _pose_costs(h: np.ndarray, X: np.ndarray, Y: np.ndarray, st: cr.CubePose, dyaws, shifts):
    """_pose_cost 를 st 둘레 자리 여러 개(각도 dyaws × dx shifts × dy shifts)에 한꺼번에.

    자리 하나씩 부르면 numpy 를 1458 번 따로 불러 느렸다 (12/16 재보니 큐브 자리 찾기 한 번에
    0.2 초 넘음). 여기서는 자리 하나를 한 줄로 쌓은 2차원 배열(자리 수 × 점 수)로 한 번에 센다.
    계산 식 · 더하는 순서는 _pose_cost 와 같게 해서 소수점 끝자리까지 같은 값이 나온다.
    돌려줌: (점수 배열, [(각도 차, dx, dy)]) — 각도 바깥 · dx · dy 안쪽 순서 (원래 반복 순서).
    """
    combos = [(dyaw, dx, dy) for dyaw in dyaws for dx in shifts for dy in shifts]
    qx = np.array([st.x + dx for dx in shifts for _ in shifts])[:, None]  # (dx·dy 자리 수, 1)
    qy = np.array([st.y + dy for _ in shifts for dy in shifts])[:, None]
    dx_all, dy_all = X[None, :] - qx, Y[None, :] - qy
    high_pt = h > 12.5
    # 한 번에 다루는 줄 수: 배열 하나가 약 6000 칸(48 KB) 안이 되게. 윈도우에서는 큰 임시 배열을
    # 만들 때마다 메모리를 새로 받아 오느라 몇 배 느려졌다 (12/16 실측) → 작은 조각으로 나눠 계산
    step = max(1, min(len(qx), 6000 // max(1, len(X))))
    parts = []
    for dyaw in dyaws:
        a = math.radians(st.yaw_deg + dyaw)  # CubePose.to_cube 와 똑같이 math 로
        for r0 in range(0, len(qx), step):
            dx_, dy_ = dx_all[r0 : r0 + step], dy_all[r0 : r0 + step]
            u = dx_ * math.cos(a) + dy_ * math.sin(a)  # CubePose.to_cube 와 같은 식
            v = -dx_ * math.sin(a) + dy_ * math.cos(a)
            i, j = np.floor(u / cr.CUBE_MM), np.floor(v / cr.CUBE_MM)
            fu, fv = u - i * cr.CUBE_MM, v - j * cr.CUBE_MM
            inside = (i >= 0) & (i < 3) & (j >= 0) & (j < 3)
            inner = inside & (fu > 4) & (fu < 21) & (fv > 4) & (fv < 21)
            far = (~inside) & high_pt & (u > -25) & (u < 100) & (v > -25) & (v < 100)
            # 자리마다 9칸 → (자리 번호 × 9 + 칸 번호) 로 한 번에 센다 (칸 안 더하는 순서는 그대로)
            rows, cols = np.nonzero(inner)
            group = 9 * rows + (3 * i[inner] + j[inner]).astype(int)
            values = h[cols].astype(float, copy=False)
            m = 9 * len(dx_)
            parts.append(
                (
                    np.bincount(group, minlength=m).reshape(-1, 9),
                    np.bincount(group[values >= 12.5], minlength=m).reshape(-1, 9),
                    np.bincount(group, values, minlength=m).reshape(-1, 9),
                    np.bincount(group, values * values, minlength=m).reshape(-1, 9),
                    far.sum(axis=1),
                )
            )
    counts, high, total, squares, out = (np.concatenate(x) for x in zip(*parts, strict=True))
    valid = (counts >= 8) & (high > 0)
    weighted_std = np.sqrt(np.maximum(counts * squares - total * total, 0))
    cost = np.full(len(combos), np.inf)
    # 쓸 칸 모양(valid)이 같은 자리끼리 묶어 더한다: 줄마다 따로 .sum() 한 것과 같은 값
    # (같은 길이 줄을 axis=1 로 더하면 numpy 가 줄마다 같은 순서로 더함 — 12/16 확인)
    pattern = valid @ (1 << np.arange(9))
    for pat in np.unique(pattern):
        if pat == 0:
            continue  # 쓸 칸이 없으면 inf (원래와 같음)
        r = np.flatnonzero(pattern == pat)
        cols = np.flatnonzero(valid[r[0]])
        ws = weighted_std[r][:, cols].sum(axis=1)
        n = counts[r][:, cols].sum(axis=1)
        cost[r] = ws / n + 0.02 * out[r]
    return cost, combos


def find_cube(view: cr.TopView, prev: cr.CubePose | None = None, yaw_fn=None) -> cr.CubePose | None:
    """cube_reader.find_cube 자리에서 출발해 x · y · 각도를 함께 바꿔 칸이 가장 고른 자리.

    한 장면(step_view 한 번) 안에서 같은 지도로 또 부르면 (읽기 · 다시 읽기 · 옮김 확인)
    처음 결과를 그대로 돌려준다 (cube_reader.memo_scope — 결과는 같고 빠르다)."""
    return cr._recall(
        ("find_cube", id(view), prev, id(yaw_fn)),
        (view, yaw_fn),
        lambda: _find_cube(view, prev, yaw_fn),
    )


def _find_cube(view: cr.TopView, prev: cr.CubePose | None, yaw_fn) -> cr.CubePose | None:
    p0 = cr.find_cube(view, prev, yaw_fn=yaw_fn)
    if p0 is None:
        return None
    h = cr._fill_holes(view.height, 12.5)
    X, Y = view.grid()
    sel = h > 3
    if sel.sum() < 30:
        return p0
    hs, Xs, Ys = h[sel], X[sel], Y[sel]
    starts = [p0]
    if prev is not None and abs(((prev.yaw_deg - p0.yaw_deg + 45) % 90) - 45) < 6:
        starts.append(prev)
    best = (_pose_cost(hs, Xs, Ys, p0), p0)
    shifts = np.arange(-REF_SPAN_MM, REF_SPAN_MM + 1e-9, REF_STEP_MM)
    dyaws = np.arange(-REF_YAW_DEG, REF_YAW_DEG + 1e-9, 1.0)
    for st in starts:
        cost, combos = _pose_costs(hs, Xs, Ys, st, dyaws, shifts)
        for c, (dyaw, dx, dy) in zip(cost.tolist(), combos, strict=True):  # 원래 반복 순서 그대로
            if c < best[0] - 0.05:
                best = (c, cr.CubePose(st.x + dx, st.y + dy, st.yaw_deg + dyaw))
    return best[1]


# ---------------- 가려진 기둥 ----------------
def fill_hidden(
    view: cr.TopView, pose: cr.CubePose, before: dict, blur_mm: float = 0.0
) -> cr.TopView:
    """맨 위 조각 뒤 낮은 기둥은 카메라에서 가려져 깊이가 없다 (12/10 녹화: 9개 중 5개만 잼).

    재진 기둥이 FILL_MIN_SEEN ~ FILL_BELOW-1 개면, 못 잰 기둥을 '놓기 전 높이'로 채운 새 지도.
    그 밖이면 원래 지도 그대로.
    """
    hts, _ = cr.columns(view, pose)
    bad = np.isnan(hts)
    if not (FILL_MIN_SEEN <= int((~bad).sum()) < FILL_BELOW):
        return view
    bh = cr._levels(before)[0] if before else np.zeros((3, 3))
    exp = cr._expect(bh, blur_mm)
    X, Y = view.grid()
    u, v = pose.to_cube(X, Y)
    height = view.height.copy()
    for i, j in zip(*np.nonzero(bad), strict=True):
        sel = (
            (u >= i * cr.CUBE_MM)
            & (u < (i + 1) * cr.CUBE_MM)
            & (v >= j * cr.CUBE_MM)
            & (v < (j + 1) * cr.CUBE_MM)
        )
        height[sel & np.isnan(height)] = exp[i, j]
    return replace(view, height=height)


# ---------------- 읽기 ----------------
def _kw(left, color_for_pose, pose, blur_mm, loose) -> dict:
    kw: dict = dict(blur_mm=blur_mm, clear_rule=True)
    if left is not None:
        kw["left"] = list(left)
    if color_for_pose is not None:
        kw.update(color_check=color_for_pose(pose), color_check_weight=COLOR_W)
    if loose:
        kw.update(LOOSE)
    return kw


def _read(
    before, view, prev, left=None, color_for_pose=None, yaw_fn=None, blur_mm=0.0, loose=False
):
    """cube_reader.read_auto 와 같은 흐름 + 자리 다듬기 + 가려진 기둥 채우기."""
    found = find_cube(view, prev, yaw_fn)
    if found is None:
        g = cr.Guess(None, None, float("inf"), 0.0, 0, "큐브가 안 보여요 (또는 3칸보다 넓어요)")
        return Reading(g, prev, dict(before))
    moved: dict = {}
    if before:
        if prev is None:
            raise ValueError("놓기 전 상태가 있으면 그때 큐브 자리(prev)도 줘야 해요")
        moved = cr.reindex(before, prev, found)
        if moved is None:
            g = cr.Guess(
                None, None, float("inf"), 0.0, 0, "큐브 자리가 맞지 않아요 — 큐브가 움직였나요?"
            )
            return Reading(g, prev, dict(before))
    v2 = fill_hidden(view, found, moved, blur_mm)
    g = cr.read_placement(moved, v2, found, **_kw(left, color_for_pose, found, blur_mm, loose))
    return Reading(g, found, moved)


def _reread_first(state, view, pose, left, color_for_pose, blur_mm) -> Reading | None:
    """첫 조각 자리를 바닥 자리 전부로 바꿔 보며 새 조각과 함께 가장 잘 맞는 것."""
    (q,) = state
    cand = list(left) if left is not None else [k for k in SHAPES if k not in state]
    best = None
    # 같은 격자에서는 카메라 광선과 실제 픽셀 색을 한 번만 구한다.
    kw = _kw(cand, color_for_pose, pose, blur_mm, True)
    for c in soma.placements(q):
        if min(z for _, _, z in c) != 0:
            continue
        before = {q: c}
        g = cr.read_placement(
            before,
            fill_hidden(view, pose, before, blur_mm),
            pose,
            **kw,
        )
        if g.piece is not None and (best is None or g.score < best.guess.score):
            best = Reading(g, pose, before, "첫 조각 자리를 다시 읽음")
    return best


def _rigid_states(state):
    """조립을 통째로 돌리고 옮긴다. 조각 사이의 상대 위치는 바꾸지 않는다."""
    for _ in range(4):
        cells = frozenset().union(*state.values())
        xs, ys, _zs = zip(*cells, strict=True)
        for dx in range(-min(xs), 3 - max(xs)):
            for dy in range(-min(ys), 3 - max(ys)):
                yield {
                    p: frozenset((x + dx, y + dy, z) for x, y, z in cs) for p, cs in state.items()
                }
        state = {p: frozenset((2 - y, x, z) for x, y, z in cs) for p, cs in state.items()}


def _refit_added(state, pieces, view, color, yaw, blur):
    """큐브가 통째로 움직였을 때 상대 배치를 보존한 채 놓을 수 있는 자리를 찾는다."""
    pose = cr.find_cube(view, yaw_fn=yaw)
    if pose is None:
        return None
    candidates = []
    for before in _rigid_states(state):
        filled = frozenset().union(*before.values())
        for piece in pieces:
            for cells in soma.placements(piece):
                if not cells.isdisjoint(filled) or not soma.supported(cells, filled):
                    continue
                # 새 격자는 점유한 최소 모서리에서 시작한다. 같은 배치의 중복을 뺀다.
                all_cells = filled | cells
                if min(x for x, y, z in all_cells) or min(y for x, y, z in all_cells):
                    continue
                heights = cr._levels({**before, piece: cells})[0]
                candidates.append((cr._expect(heights, blur), before, piece, cells))
    if not candidates:
        return None
    expected = np.array([e for e, *_ in candidates])
    scores = []
    # 깊이로 먼저 후보를 좁힌 뒤 상위 후보만 두 카메라에 투영한다.
    offsets = np.arange(-cr.CUBE_MM / 2, cr.CUBE_MM / 2 + 0.1, cr.CUBE_MM / 5)
    for dx in offsets:
        for dy in offsets:
            q = cr.CubePose(pose.x + dx, pose.y + dy, pose.yaw_deg)
            h = cr.columns(view, q)[0]
            if np.isfinite(h).sum() < CLEAR_MIN_COLS:
                continue
            err = np.nanmean(np.abs(expected - h), axis=(1, 2))
            for i in np.argsort(err, kind="stable")[:4]:
                scores.append((float(err[i]), i, q))
    scores.sort(key=lambda row: row[0])
    cache = {}
    best = None
    for err, i, q in scores[:20]:
        key = (q.x, q.y)
        if key not in cache:
            cache[key] = color(q)
        _, before, piece, cells = candidates[i]
        score = err + COLOR_W * cache[key]({**before, piece: cells})
        if best is None or score < best.guess.score:
            guess = cr.Guess(piece, cells, score, 0.0, len(candidates))
            best = Reading(guess, q, before, "기존 조립을 통째로 돌려 다시 맞춤")
    return best


def _shift_read(state, view, pose, left, color_for_pose, blur_mm, loose=False) -> Reading | None:
    """3×3 격자가 한 칸 밀린 경우: 앞 상태를 칸 단위로 옮겨 보며 가장 잘 맞는 것.
    loose=False 엄격한 기준 · True 1등 후보 (받을지는 부르는 쪽이 높아진 양으로 정함)."""
    best = None
    for dx in range(-2, 3):
        for dy in range(-2, 3):
            moved = {k: frozenset((x + dx, y + dy, z) for x, y, z in cs) for k, cs in state.items()}
            if any(not (0 <= x <= 2 and 0 <= y <= 2) for cs in moved.values() for x, y, _ in cs):
                continue
            x0, y0 = pose.to_table(np.array(-dx * cr.CUBE_MM), np.array(-dy * cr.CUBE_MM))
            p = cr.CubePose(float(x0), float(y0), pose.yaw_deg)
            g = cr.read_placement(
                moved,
                fill_hidden(view, p, moved, blur_mm),
                p,
                **_kw(left, color_for_pose, p, blur_mm, loose),
            )
            if g.piece is not None and (best is None or g.score < best.guess.score):
                best = Reading(g, p, moved, "격자 한 칸 밀림 → 옮겨서 읽음")
    return best


def read_view(
    state: dict[str, frozenset],
    view: cr.TopView,
    pose: cr.CubePose | None,
    *,
    left: list[str] | None = None,
    color_for_pose=None,
    yaw_fn=None,
    blur_mm: float = 0.0,
    fresh: bool = True,
    loose: bool = False,
    shift: bool = True,
) -> Reading:
    """놓기 전 상태(state, 칸 번호는 pose 기준) + 지금 높이 지도 → 새 조각 판독.

    left: 후보 조각 (None = 큐브에 없는 조각 전부). color_for_pose(자리) → 조립 → 0~1 색 틀림 비율.
    fresh: 첫 조각을 각도부터 다시 찾기까지 할지 (새 조각 읽을 때 True, 옮김 확인은 False).
    """
    r = _read(state, view, pose, left, color_for_pose, yaw_fn, blur_mm, loose)
    g = r.guess
    better = lambda s: s <= REREAD_MAX and (g.piece is None or s <= g.score - REREAD_GAIN)  # noqa: E731
    if len(state) == 1 and (g.piece is None or g.score > REREAD_SCORE):
        p = r.pose if r.pose is not None else pose
        if fresh and g.reason.startswith("큐브 자리가 맞지 않아요"):
            # 남은 한 조각까지 돌렸으면 옛 원점에서 두 조각을 맞출 수 없다.
            p = find_cube(view, yaw_fn=yaw_fn) or p
        rr = _reread_first(state, view, p, left, color_for_pose, blur_mm) if p is not None else None
        if rr is not None and better(rr.guess.score):
            return rr
        if fresh:
            (q,) = state
            r1 = _read({}, view, None, [q], color_for_pose, yaw_fn, blur_mm, loose=True)
            if r1.guess.piece == q and r1.pose is not None:
                st1 = {q: r1.guess.cells}
                r2 = _read(st1, view, r1.pose, left, color_for_pose, yaw_fn, blur_mm)
                if r2.guess.piece is not None and better(r2.guess.score):
                    return replace(r2, note="첫 조각을 처음부터 (각도까지) 다시 읽음")
    if shift and state and pose is not None and g.reason.startswith("큐브 자리가 맞지 않아요"):
        s = _shift_read(state, view, pose, left, color_for_pose, blur_mm)
        if s is not None:
            return s
    return r


# ---------------- 남은 해답 ----------------
_SOLS = soma.solutions()
_INDEX: dict[tuple, set[int]] = {}  # (조각, 칸들) → 그 자리를 쓰는 해답 번호들
_WAYS: dict[frozenset, int] = {}


def _matching_ids(placed: dict) -> set[int]:
    if not _INDEX:
        for i, sol in enumerate(_SOLS):
            for p, c in sol.items():
                _INDEX.setdefault((p, c), set()).add(i)
    ids: set[int] | None = None
    for p, c in placed.items():
        got = _INDEX.get((p, frozenset(c)), set())
        ids = got if ids is None else ids & got
        if not ids:
            return set()
    return ids if ids is not None else set(range(len(_SOLS)))


def ways_left(state: dict[str, frozenset]) -> int:
    """지금 상태에서 이어지는 해답 수. 첫 조각은 3×3 아무 데나 둔다 → 칸 단위로 옮겨 보며 센다."""
    if not state:
        return len(_SOLS)
    key = frozenset(state.items())
    if key not in _WAYS:
        n = 0
        for dx in range(-2, 3):
            for dy in range(-2, 3):
                mv = {k: frozenset((x + dx, y + dy, z) for x, y, z in c) for k, c in state.items()}
                if all(0 <= x <= 2 and 0 <= y <= 2 for c in mv.values() for x, y, _ in c):
                    n += len(_matching_ids(mv))
        _WAYS[key] = n
    return _WAYS[key]


# ---------------- 시간 흐름 ----------------
QUIET_S = 1.0  # 손이 빠지고 이만큼 조용하면 읽기
# 조용할 때도 계속 다시 읽어 틀린 것을 고친다 (12/15). 바뀐 결과는 두 번 연속 같을 때만 받는다
# (깊이 흔들림으로 한 번 잘못 본 헛조각을 막음). REREAD_S: 다시 읽는 간격, 0 = 매 장면, None = 안 함
REREAD_S: float | None = 0.0
NEAR_CONFIRM = 3  # 손이 큐브에 닿아 있을 때 바뀐 결과는 이만큼 연속 같아야 받는다 (평소 2)
_KEEP = ("state", "pose", "order", "new", "history", "last_px", "multi", "ambiguous", "slots")
_KEEP += ("busy", "quiet_t", "tries", "log")
RAISED_MM = 12.0  # 작업대 위 '솟은' 점 (솟은 양 = 이런 점 수)
SLOT_PRIOR_MAX = 3  # 밖에 나간 조각이 이 수 이하일 때만 후보를 좁힌다
SLOT_TRUST = 4.0  # 칸 후보 점수가 1등보다 이만큼 나빠도 칸 후보를 믿는다
MIN_ADDED = 0.6  # 확실하지 않을 때: 새 조각 칸 수 × 이 비율만큼은 높이가 늘어야 받는다
MIN_ADDED_SLOT = 0.3  # 칸에서 조각이 빠졌으면 그 기준을 낮춤
REMOVE_GAIN_MM = 3.0  # 'X 없는 상태' 가 지금 높이를 이만큼 더 잘 설명하면 X 를 뺀 것
REMOVE_KEEP = 0.75  # 솟은 양이 마지막 읽을 때의 이 비율 밑으로 줄어야 '뺌' (아니면 옮김)
MOVE_SAME = 1.3  # 조각 1개: 솟은 양이 이 배 안이면 '옮김'
MULTI_SAME = 1.2  # 조각 여러 개: 솟은 양이 이 배 안이면 그대로 (12/09: 1.13 안 뺌, 1.28 뺌)
NO_SOL_PENALTY = 3.0  # 확실하지 않을 때 해답이 0개가 되는 풀이는 이만큼 손해
MOVE_PENALTY = 1.0  # '옮김' 은 '새 조각' 보다 이만큼 좋아야 고른다
MULTI_MORE = 2.5  # 받은 뒤에도 이만큼(칸) 더 높으면 한꺼번에 놓은 것 → 한 번 더 읽기
CUBE_GONE_MM = 12.0  # 잰 기둥이 모두 이보다 낮으면 큐브를 다 치운 것
CLEAR_MIN_COLS = 6  # 9기둥 중 이만큼은 깊이를 재야 '다 치움' 으로 본다 (못 잰 것 ≠ 빈 것)
RETRY = 5  # 큐브를 못 찾으면 1초 뒤 다시 (이만큼)

# ---------------- 애매함 (사람에게 물을 것) — 숫자는 실물 판독기 12/10 녹화 ----------------
SEAT_LIFT_MM = 15.0  # 새 조각 기둥이 예상보다 평균 이만큼 높으면 '덜 끼움' (정상도 ±10 mm 흔들림)
CHECK_LIFT_MM = 25.0  # 이보다 크게 다르면 덜 끼움보다 '잘못 읽음' 이 많았음 → 확인 질문
OFFSET_MM = 12.0  # 큐브 바로 바깥 띠에서 이만큼 솟은 점 = 삐져나옴
OFFSET_BAND = (8.0, 30.0)  # 큐브 밖 거리 mm
OFFSET_PX = 40  # 그런 점이 새 조각 옆에 이만큼(지도 칸 수) 넘으면 '비켜 놓음'
UNREAD_CELLS = 2.5  # 아무것도 안 받았는데 이만큼(칸) 높아졌으면 '못 읽음'
AMBIG_MARGIN = 1.0  # 받은 자리와 점수 차가 이보다 작은 다른 자리가 있으면 '자리 애매'
COLOR_MISS = 0.85  # 위 · 옆 카메라 둘 다 새 조각 자리의 이 비율 넘게 다른 색이면 '맞게 읽었나'
COLOR_MIN_PX = 40  # 그 판단에 필요한 예측 픽셀 수


@dataclass
class Obs:
    """카메라 한 번 본 것을 정리한 관찰 (사진 → 관찰은 다음 PR)."""

    view: cr.TopView | None  # 작업대(조립 구역) 위 높이 지도 (손이 있으면 None 이어도 됨)
    t: float  # 초
    hand: bool = False  # 작업대 위에 손 · 팔이 있음
    near: bool = False  # 손이 큐브에 닿아 있지만 손 자리만 지우고 읽음 → 더 여러 번 확인
    slots: dict[str, str] | None = None  # 칸 이름 → 들어 있는 조각 (None = 칸 정보 없음)
    seen: frozenset[str] = frozenset()  # 보관대 어딘가에 보이는 조각 (칸 밖이어도)
    raised_px: int | None = None  # 작업대 전체 솟은 점 수 (None = 지도에서 셈) — 뺌 · 옮김 판단
    fill: Callable | None = None  # 읽을 때만 → (칸 출석, 보관대, 색 비교, 사진 각도, 모양 비교)


@dataclass
class CubeReport:
    """한방 v2 · 대화 · 팔이 받는 판독 결과. to_dict / from_dict 로 JSON 주고받기."""

    pieces: dict[str, frozenset]  # 조각 → 칸들 (pose 기준 번호)
    order: list[str]  # 놓은 순서: 'P' 확실 · 'P?' 확실하지 않음 · 'P~' 옮김 · '-P' 뺌
    pose: cr.CubePose | None  # 큐브 (0,0,0) 칸 모서리 자리 · 각도
    new: str | None  # 방금 놓은 조각
    ways_left: int  # 이어지는 해답 수
    status: str  # hand (손 · 기다림) · reading · done · dead_end
    # 사람에게 물을 것 — 방금 읽은 일에 대해서만: {"kind", "say", "options", "t"}
    #   kind: multi · unread · seat · check · offset · place · color
    ambiguous: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "pieces": {p: sorted(map(list, c)) for p, c in self.pieces.items()},
            "order": list(self.order),
            "pose": None if self.pose is None else [self.pose.x, self.pose.y, self.pose.yaw_deg],
            "new": self.new,
            "ways_left": self.ways_left,
            "status": self.status,
            "ambiguous": list(self.ambiguous),
        }

    @classmethod
    def from_dict(cls, d: dict) -> CubeReport:
        return cls(
            pieces={p: frozenset(tuple(map(int, c)) for c in cs) for p, cs in d["pieces"].items()},
            order=list(d["order"]),
            pose=None if d["pose"] is None else cr.CubePose(*map(float, d["pose"])),
            new=d["new"],
            ways_left=int(d["ways_left"]),
            status=d["status"],
            ambiguous=list(d.get("ambiguous", [])),
        )


def _name(p: str) -> str:
    return p[5:].upper()


def _none(reason: str) -> cr.Guess:
    return cr.Guess(None, None, float("inf"), 0.0, 0, reason)


def score_all(before, view, pose, left, chk, blur_mm) -> list[tuple[float, str, frozenset]]:
    """read_view 와 같은 점수로 모든 후보 (점수, 조각, 칸) — 1 · 2등을 꺼내 보려고."""
    filled = frozenset().union(*before.values()) if before else frozenset()
    hts, cols = cr.columns(view, pose)
    ok = ~np.isnan(hts)
    out = []
    for q in left:
        for c in soma.placements(q):
            if not c.isdisjoint(filled) or not soma.supported(c, filled):
                continue
            asm = {**before, q: c}
            eh, et = cr._levels(asm)
            err = float(np.abs(hts - cr._expect(eh, blur_mm))[ok].mean()) if ok.any() else 0.0
            bad = sum(
                1 for i in range(3) for j in range(3) if cols[i][j] and cols[i][j] != et[i][j]
            )
            pen = chk(asm) * COLOR_W if chk else 0.0
            out.append((err + bad * 10.0 / 9 + pen, q, c))
    out.sort(key=lambda t: t[0])
    return out


class CubeLive:
    """화면 없는 판독기. 매 프레임 step_view(관찰) → CubeReport."""

    def __init__(self, blur_mm: float = 0.0, cams=None):
        self.cams = cams  # 사진 → 관찰 (cube_live_cam.CubeCameras). step_view 만 쓰면 None
        self.blur_mm = getattr(cams, "blur_mm", blur_mm)
        self.slots: dict[str, str] = {}  # 지난 칸 출석
        self._color = None  # 이번 읽기의 색 비교 (자리 → 조립 → 0~1)
        self._yaw = None  # 이번 읽기의 사진 각도 (작은 조각 각도는 깊이로 못 정함)
        self.ambiguous: list[dict] = []
        self._view = None  # 이번 읽기의 높이 지도 · 보관대 · 모양 비교 (애매함 검사용)
        self._seen: frozenset = frozenset()
        self._shape = None
        self.log: list[
            tuple[float, str]
        ] = []  # (시각, 무엇을 판단했나) — 로그 · 화면 · 채점 비교용
        self.t = 0.0
        self.reset()
        self.busy = True  # 켤 때 이미 놓인 조각도 한 번 읽는다 (12/09)
        self.quiet_t: float | None = None
        self.read_t = -1e9  # 마지막으로 읽은 때
        self._seat_ok = False
        self._pending: tuple | None = None  # 다시 읽기에서 처음 본 바뀐 결과 (한 번 더 보면 받음)
        self._seen_n = 0  # 그 결과를 연속 몇 번 봤나
        self.tries = 0

    def reset(self) -> None:
        self.state: dict[str, frozenset] = {}
        self.pose: cr.CubePose | None = None
        self.order: list[str] = []
        self.new: str | None = None
        self.history: list[tuple] = []
        self.last_px = 0
        self.multi = 0

    # ---- 높이 지도로 보는 것들 ----
    def _hts(self, view: cr.TopView, pose: cr.CubePose) -> np.ndarray:
        return cr.columns(view, pose)[0]

    def _expect(self, state: dict) -> np.ndarray:
        bh = cr._levels(state)[0] if state else np.zeros((3, 3))
        return cr._expect(bh, self.blur_mm)

    def added_cells(self, state: dict, pose: cr.CubePose | None, view: cr.TopView) -> float:
        """놓기 전 상태보다 높이가 몇 칸(25 mm) 늘었나 — 9기둥 합."""
        if pose is None:
            return 0.0
        d = np.nan_to_num(self._hts(view, pose) - self._expect(state), nan=0.0)
        return float(np.clip(d, 0, None).sum() / cr.CUBE_MM)

    def _remaining(self, view: cr.TopView, pose: cr.CubePose) -> tuple[str | None, dict] | None:
        """큐브가 돌아갔어도 아홉 기둥이 모두 맞고 빠진 조각이 하나로 정해지는지 본다."""
        h, colors = cr.columns(view, pose)
        if not np.isfinite(h).all():
            return None
        same_height = np.max(np.abs(h - self._expect(self.state))) < cr.CUBE_MM / 2
        if same_height and not self._color and not any(any(row) for row in colors):
            return None
        if cr.outside_height(view, pose) > RAISED_MM:
            return None
        # 빠진 조각 위에 다른 조각이 남아 공중에 뜨는 가설은 제외한다.
        matches = []
        # 완성된 큐브는 돌려도 높이가 똑같다. 색으로 방향만 확인한다.
        for gone in [None] if same_height else [None, *self.state]:
            rest = {k: v for k, v in self.state.items() if k != gone}
            filled = frozenset().union(*rest.values())
            if not soma.supported(filled, frozenset()):
                continue
            for moved in _rigid_states(rest):
                levels, top = cr._levels(moved)
                delta = np.abs(h - cr._expect(levels, self.blur_mm))
                if delta.max() >= cr.CUBE_MM / 2:
                    continue
                if any(
                    c and t and c != t
                    for row, exp in zip(colors, top, strict=True)
                    for c, t in zip(row, exp, strict=True)
                ):
                    continue
                matches.append((float(delta.mean()), gone, moved))
        if not matches or len({m[1] for m in matches}) > 1:
            return None
        if len(matches) > 1 and not self._color:
            return None  # 높이만으로 회전 방향을 구분할 수 없다
        if len(matches) > 1 and self._color:
            check = self._color(pose)
            matches = [(err + COLOR_W * check(st), gone, st) for err, gone, st in matches]
            matches.sort(key=lambda m: m[0])
            if matches[1][0] - matches[0][0] < AMBIG_MARGIN:
                return None
        _, gone, moved = matches[0]
        if moved == self.state and pose == self.pose:
            return None
        return gone, moved

    def removed_piece(self, view: cr.TopView) -> str | None:
        """'X 없는 상태' 가 지금 높이를 REMOVE_GAIN_MM 넘게 더 잘 설명하면 X."""
        if not self.state or self.pose is None:
            return None
        hts = self._hts(view, self.pose)
        ok = ~np.isnan(hts)
        if not ok.any():
            return None

        def err(asm):
            return float(np.abs(hts - self._expect(asm))[ok].mean())

        base = err(self.state)
        best = min((err({k: v for k, v in self.state.items() if k != q}), q) for q in self.state)
        return best[1] if best[0] < base - REMOVE_GAIN_MM else None

    def cube_gone(self, view: cr.TopView) -> bool:
        if self.pose is None:
            return False
        hts = self._hts(view, self.pose)
        ok = ~np.isnan(hts)
        if int(ok.sum()) < CLEAR_MIN_COLS:  # 깊이가 비거나 구멍 (어두운 조각) → 모른다
            return False
        return bool(hts[ok].max() < CUBE_GONE_MM)

    # ---- 상태 바꾸기 ----
    def note(self, text: str) -> None:
        self.log.append((self.t, text))

    def _push(self) -> None:
        self.history.append((dict(self.state), self.pose, list(self.order)))

    def _take(self, r: Reading, sure: bool, cur_px: int) -> None:
        self._push()
        self.state, self.pose, self.new = r.state, r.pose, r.guess.piece
        self.last_px = cur_px
        self.order.append(_name(r.guess.piece) + ("" if sure else "?"))
        self.note(f"읽음 {self.order[-1]} (점수 {r.guess.score:.2f}) {r.note}".rstrip())
        self._check(r)

    # ---- 애매함 ----
    def _ask(self, kind: str, say: str, options: list) -> None:
        self.ambiguous.append({"kind": kind, "say": say, "options": options, "t": float(self.t)})
        self.note(f"애매({kind}): {say}")

    def _check(self, r: Reading) -> None:
        """방금 받은 조각: 덜 끼웠나 · 비켜 놓았나 · 다른 자리일 수도 · 색이 다른가."""
        view, pose, piece, cells = self._view, r.pose, r.guess.piece, r.guess.cells
        if view is None or pose is None:
            return
        P, before = _name(piece), r.before
        asm = {**before, piece: cells}
        hts = self._hts(view, pose)
        ok = ~np.isnan(hts)
        eh, et = cr._levels(asm)
        e = cr._expect(eh, self.blur_mm)
        mine = np.array([[et[i][j] == piece for j in range(3)] for i in range(3)])
        checked = False
        if (ok & mine).any():
            lift = float((hts - e)[ok & mine].mean())
            if lift > CHECK_LIFT_MM:
                checked = True
                say = (
                    f"{P} 를 읽었는데 높이가 {lift:.0f} mm 나 달라요. 제가 맞게 읽었는지 봐 주세요."
                )
                self._ask("check", say, [P])
            elif lift > SEAT_LIFT_MM:
                say = f"{P} 가 {lift:.0f} mm 떠 있는 것 같아요. 꾹 눌러 끼워 주세요."
                self._ask("seat", say, [P])
        # 비켜 놓음: 큐브 바로 바깥 띠의 솟은 점 중 새 조각 기둥 옆인 것
        X, Y = view.grid()
        u, v = pose.to_cube(X, Y)
        side = 3 * cr.CUBE_MM
        dist = np.hypot(
            np.maximum(np.maximum(-u, u - side), 0), np.maximum(np.maximum(-v, v - side), 0)
        )
        with np.errstate(invalid="ignore"):
            up = (dist >= OFFSET_BAND[0]) & (dist <= OFFSET_BAND[1]) & (view.height > OFFSET_MM)
        if up.sum() > OFFSET_PX:
            i = np.clip(np.floor(np.clip(u[up], 0, side - 1e-3) / cr.CUBE_MM).astype(int), 0, 2)
            j = np.clip(np.floor(np.clip(v[up], 0, side - 1e-3) / cr.CUBE_MM).astype(int), 0, 2)
            nn = mine[i, j]
            if nn.sum() > OFFSET_PX and nn.mean() > 0.5:
                say = f"{P} 가 큐브 밖으로 비켜 있어요. 큐브 쪽으로 붙여 주세요."
                self._ask("offset", say, [P])
        # 자리 애매: 받은 자리와 점수가 가까운 다른 후보 (이름 애매는 녹화에서 맞은 데만 떠서 안 씀)
        left = [piece] + [k for k in SHAPES if k not in asm and k not in self._seen]
        chk = self._color(pose) if self._color else None
        sc = score_all(before, view, pose, left, chk, self.blur_mm)
        mine_s = next((t[0] for t in sc if t[1] == piece and t[2] == cells), None)
        if mine_s is not None:
            rivals = [
                t
                for t in sc
                if not (t[1] == piece and t[2] == cells) and t[0] < mine_s + AMBIG_MARGIN
            ]
            if rivals:
                say = f"{P} 자리가 두 가지로 보여요. 맞는 쪽을 골라 주세요."
                opts = [sorted(map(list, cells)), sorted(map(list, rivals[0][2]))]
                self._ask("place", say, opts)
        # 색: 예측 그림 ↔ 실제 색 (깊이보다 가장자리가 또렷함)
        if self._shape is not None and not checked:
            try:
                sd, td = self._shape(piece, asm, pose)
            except Exception as ex:  # 카메라 쪽 계산 실패 → 색 질문만 건너뜀
                self.note(f"모양 비교 실패: {ex}")
                sd = td = None
            if (
                sd is not None
                and td is not None
                and min(sd["n"], td["n"]) >= COLOR_MIN_PX
                and min(sd["miss"], td["miss"]) >= COLOR_MISS
            ):
                say = f"{P} 를 놓았다고 읽었는데 그 자리 색이 달라요. 제가 맞게 읽었는지 봐 주세요."
                self._ask("color", say, [P])

    def _drop(self, q: str, why: str = "") -> None:
        self._push()
        self.state = {k: v for k, v in self.state.items() if k != q}
        self.order.append("-" + _name(q))
        self.new = None
        self.note(f"뺌 {_name(q)} {why}".rstrip())

    def _patch_size(self, r: Reading) -> int | None:
        """두 카메라 중 새 조각 색이 더 크게 이어진 쪽. 측정 불가와 0을 구분한다."""
        if self._shape is None:
            return None
        try:
            views = self._shape(r.guess.piece, r.state, r.pose)
        except Exception as ex:
            self.note(f"모양 비교 실패: {ex}")
            return None
        if any(v is None or v.get("known", 0) < COLOR_MIN_PX for v in views):
            return None
        return max(v["patch"] for v in views)

    def _verify_weak(self, r: Reading, cand, view) -> Reading | None:
        """높이가 잘 안 맞으면 두 사진에서 실제로 보이는 색 덩어리로 후보를 가른다."""
        if r.guess.score <= REREAD_MAX or self._shape is None:
            return r
        if (
            len(self.state) >= 2
            and self._color is not None
            and cand
            and len(cand) <= SLOT_PRIOR_MAX
        ):
            fit = _refit_added(self.state, cand, view, self._color, self._yaw, self.blur_mm)
            if fit and fit.guess.score + REREAD_GAIN < r.guess.score:
                r = fit
        size = self._patch_size(r)
        if size is None:
            return r
        best = r
        if cand and 1 < len(cand) <= SLOT_PRIOR_MAX:
            for piece in cand:
                if piece == r.guess.piece:
                    continue
                g = cr.read_placement(
                    r.before,
                    fill_hidden(view, r.pose, r.before, self.blur_mm),
                    r.pose,
                    **_kw([piece], self._color, r.pose, self.blur_mm, True),
                )
                if not g.piece or g.score > r.guess.score + AMBIG_MARGIN:
                    continue
                alt = Reading(g, r.pose, r.before, "두 카메라 색 덩어리 비교")
                support = self._patch_size(alt)
                if support is not None and support >= max(2 * size, COLOR_MIN_PX // 2):
                    best, size = alt, support
        if size < 3:
            self.note(f"보류: {_name(r.guess.piece)} 색이 두 카메라에 없음")
            return None
        return best

    def _shift(self, view, left) -> Reading | None:
        """격자 한 칸 밀림을 느슨하게 → 1등 후보 (없으면 None)."""
        if not self.state or self.pose is None:
            return None
        return _shift_read(self.state, view, self.pose, left, self._color, self.blur_mm, True)

    def _read(self, view, state=None, main=False, **kw) -> Reading:
        """main = 새 조각을 읽는 첫 읽기 (첫 조각 각도부터 다시 · 격자 밀림은 여기서만)."""
        st = self.state if state is None else state
        return read_view(
            st,
            view,
            self.pose,
            blur_mm=self.blur_mm,
            color_for_pose=self._color,
            yaw_fn=self._yaw,
            fresh=main,
            shift=main,
            **kw,
        )

    # ---- 한 프레임 ----
    def step(self, top_rgb, top_depth, side_rgb, t: float) -> CubeReport:
        """카메라 사진 3장 → 관찰(cams.observe) → step_view."""
        if self.cams is None:
            raise ValueError("사진으로 읽으려면 CubeLive(cams=CubeCameras(...)) 로 만드세요")
        return self.step_view(
            self.cams.observe(top_rgb, top_depth, side_rgb, t, self.pose, self.slots)
        )

    def step_view(self, obs: Obs) -> CubeReport:
        with cr.memo_scope():  # 이 장면 동안만 같은 계산을 기억 (다음 장면엔 새 지도라 비움)
            return self._step_view(obs)

    def _step_view(self, obs: Obs) -> CubeReport:
        self.t = obs.t
        if obs.hand:
            self._seat_ok = False
            self._pending = None
            self.busy, self.quiet_t, self.tries = True, None, 0
            return self.report()
        if self.quiet_t is None:
            self.quiet_t = obs.t
        if self.busy and obs.t - self.quiet_t >= QUIET_S - 1e-6:
            self.busy = False
            old = self.state.copy()
            seats = [a for a in self.ambiguous if a["kind"] == "seat"]
            self._read_once(obs)
            if old == self.state and not self.ambiguous:
                self.ambiguous = seats
            self.read_t = obs.t
        elif (
            not self.busy
            and REREAD_S is not None
            and obs.view is not None
            and obs.t - self.read_t >= REREAD_S - 1e-6
        ):
            self._reread(obs)
        return self.report()

    def _seat_normal(self, obs: Obs, asks: list[dict]) -> bool:
        """같은 조각의 보이는 모든 기둥이 정상 오차 안에 들어왔는지 확인한다."""
        if len(asks) != 1 or asks[0]["kind"] != "seat" or self.pose is None or obs.view is None:
            return False
        levels, top = cr._levels(self.state)
        mask = np.zeros((3, 3), dtype=bool)
        for piece in self.state:
            if asks[0]["options"] == [_name(piece)]:
                mask = np.asarray(top) == piece
                break
        if not mask.any():
            return False
        delta = self._hts(obs.view, self.pose)[mask] - cr._expect(levels, self.blur_mm)[mask]
        return bool(np.all(np.isfinite(delta) & (np.abs(delta) <= 10.0)))

    def _reread(self, obs: Obs) -> None:
        """다시 읽기: 바뀐 게 없으면 그대로. 바뀌었으면 두 번 연속 같은 결과일 때만 받는다."""
        keep = {k: copy.copy(getattr(self, k)) for k in _KEEP}
        self._read_once(obs)
        self.read_t = obs.t
        got = (
            tuple(self.order),
            tuple(sorted((k, tuple(sorted(v))) for k, v in self.state.items())),
        )
        if self.order == keep["order"] and self.state == keep["state"]:
            self._pending = None
            normal = not self.ambiguous and self._seat_normal(obs, keep["ambiguous"])
            if not self.ambiguous and not (normal and self._seat_ok):
                self.ambiguous = keep["ambiguous"]
            self._seat_ok = normal and bool(self.ambiguous)
            return
        self._seat_ok = False
        self._seen_n = self._seen_n + 1 if self._pending == got else 1
        if self._seen_n >= (NEAR_CONFIRM if obs.near else 2):
            self._pending, self._seen_n = None, 0  # 연속 같은 결과 → 받음
            return
        self._pending = got  # 아직 → 되돌리고 다음 장면에서 한 번 더 확인
        for k, v in keep.items():
            setattr(self, k, v)

    def _read_once(self, obs: Obs) -> None:
        view = obs.view
        cur_px = obs.raised_px
        if (
            cur_px is None
        ):  # 지도는 큐브 둘레뿐 → 멀리 옮긴 조각은 못 셈 (카메라 쪽이 작업대 전체로 줌)
            cur_px = int((np.nan_to_num(view.height) > RAISED_MM).sum())
        n_hist = len(self.history)
        if not self.multi:  # 새 읽기 → 지난 질문은 지움 (한꺼번에 놓아 이어 읽을 때는 둠)
            self.ambiguous = []
        filled = obs.fill() if obs.fill else (obs.slots, obs.seen, None, None, None)
        slots, seen, self._color, self._yaw, self._shape = filled
        self._view, self._seen = view, frozenset(seen)
        if slots is not None:
            self.slots = dict(slots)
        in_slots = set(slots.values()) if slots else set()
        # 큐브에 있다던 조각이 칸으로 돌아옴 · 보관대에 보임 → 큐브에서 뺌
        shr_px, returned = float(self.last_px), False
        for q in [k for k in self.state if k in in_slots or k in seen]:
            tot = sum(len(v) for v in self.state.values())
            shr_px = shr_px * (tot - len(self.state[q])) / tot
            self._drop(q, "(칸으로 돌아옴)" if q in in_slots else "(보관대에 보임)")
            returned = True
        if not self.state:
            self.pose = None
        if returned:
            self.last_px = cur_px
        elif self.pose is not None and len(self.state) > 1 and cur_px <= MULTI_SAME * self.last_px:
            pose = self.pose
            match = self._remaining(view, pose)
            if match is None:
                # 조각을 빼며 비스듬히 돌렸으면 이전 격자의 기둥을 그대로 비교할 수 없다.
                delta = self._expect(self.state) - self._hts(view, pose)
                if np.nansum(delta) > 1.5 * cr.CUBE_MM:
                    found = find_cube(view, pose, self._yaw)
                    if found is not None:
                        match = self._remaining(view, found)
                        pose = found
            if match is not None:
                gone, moved = match
                if gone:
                    self._drop(gone, "(남은 기둥 높이 일치)")
                self.state, self.pose = moved, pose
                self.last_px = cur_px
                self.multi = 0
                return
        out = [p for p in SHAPES if p not in in_slots and p not in self.state and p not in seen]
        cand = out or None
        no_out = bool(in_slots) and cand is None  # 모든 조각이 칸이나 큐브에 있음 → 새 조각 없음

        # 하나를 빼고 다른 조각을 놓으면 두 조각이 모두 칸 밖에 있을 수 있다.
        if (
            len(self.state) == 1
            and (in_slots or seen)
            and cand
            and cur_px < REMOVE_KEEP * self.last_px
        ):
            old = next(iter(self.state))
            single = _read(
                {}, view, None, [old, *cand], self._color, self._yaw, self.blur_mm, loose=True
            )
            if single.guess.piece in cand and single.guess.score <= REREAD_MAX:
                self._drop(old, "(한 조각 교체)")
                self._take(single, False, cur_px)
                self.multi = 0
                return

        free = [p for p in SHAPES if p not in self.state and p not in seen] if seen else None
        r = self._read(view, left=free, main=True)
        g = r.guess
        if g.reason.startswith("큐브 자리가 맞지 않아요") and not no_out:
            # 엄격하게는 격자를 옮겨도 안 맞음 → 느슨하게 1등 후보, 충분히 높아졌으면 '?' 로 받기
            rs = self._shift(view, free)
            if rs and self.added_cells(rs.before, rs.pose, view) >= MIN_ADDED * len(rs.guess.cells):
                rs = self._verify_weak(rs, cand, view)
                if rs is None:
                    return
                self._take(rs, False, cur_px)
                g = _none("새로 놓인 조각이 없어요 (격자 밀림 → 받음)")
        if (
            cand
            and len(cand) <= SLOT_PRIOR_MAX
            and (g.piece is None or g.piece not in cand)
            and not g.reason.startswith("새로 놓인 조각이 없어요")
        ):
            rl = self._read(view, left=cand, loose=True)
            if rl.guess.piece is None and rl.guess.reason.startswith("큐브 자리가 맞지 않아요"):
                rl = self._shift(view, cand) or rl
            gl = rl.guess
            if (
                gl.piece
                and (g.piece is None or gl.score <= g.score + SLOT_TRUST)
                and self.added_cells(rl.before, rl.pose, view) >= MIN_ADDED_SLOT * len(gl.cells)
            ):
                r, g = rl, gl
        if g.piece is not None and no_out:
            g = _none("칸에서 꺼낸 조각 없음")
        if g.piece is not None:
            checked = self._verify_weak(r, cand, view)
            if checked is None:
                return
            self._take(checked, checked.guess.score <= REREAD_MAX, cur_px)
        elif g.reason.startswith("새로 놓인 조각이 없어요"):
            pass
        elif g.reason.startswith("큐브가 안 보여요"):
            if self.state and self.cube_gone(view):
                self.note("큐브 자리가 비었음 → 처음부터 (다른 곳에 놓았으면 바로 다시 읽기)")
                self.reset()
                self.busy, self.quiet_t = True, obs.t - QUIET_S
            elif self.state and self.tries < RETRY:
                self.tries += 1
                self.busy, self.quiet_t = True, obs.t
        else:
            self._unsure(view, obs.t, cur_px, cand, no_out, returned, shr_px)
        # 두 개 넘게 한꺼번에 놓음: 방금 하나 받았는데 아직 조각 하나만큼 더 높으면 한 번 더
        if (
            len(self.history) > n_hist
            and self.pose is not None
            and any(p not in in_slots | seen | set(self.state) for p in SHAPES)  # 지금도 칸 밖 조각
            and self.multi < 3
            and self.added_cells(self.state, self.pose, view) >= MULTI_MORE
        ):
            self.multi += 1
            self.busy, self.quiet_t = True, obs.t - QUIET_S
            # 더 놓은 조각 때문에 높았던 것 → 덜 끼움 · 확인 질문은 지움
            self.ambiguous = [a for a in self.ambiguous if a["kind"] not in ("seat", "check")]
            if self.multi == 1:
                say = "두 개 이상을 같이 놓으셨네요. 하나씩 놓아 주시면 더 정확해요."
                self._ask("multi", say, [])
        else:
            self.multi = 0
            if (
                len(self.history) == n_hist
                and self.pose is not None
                and self.state
                and self.added_cells(self.state, self.pose, view) >= UNREAD_CELLS
            ):
                left = [_name(k) for k in SHAPES if k not in self.state]
                self._ask(
                    "unread", "새로 놓은 것 같은데 못 읽었어요. 어떤 조각인지 알려 주세요.", left
                )

    def _unsure(self, view, t, cur_px, cand, no_out, returned, shr_px) -> None:
        """새 조각으로 확실히 못 읽음 → 뺌 · 옮김 · 바꿔 끼움 · 건드림 · '?' 받기."""
        gone = self.removed_piece(view)
        last = self.last_px
        if gone and len(self.state) == 1 and no_out and cur_px and self._shape:
            # 어두운 조각을 돌리면 깊이 구멍 때문에 넓이가 줄어도 양쪽 사진에는 남는다.
            single = _read({}, view, None, [gone], self._color, self._yaw, self.blur_mm, True)
            if (
                single.guess.piece == gone
                and single.guess.score <= REREAD_SCORE
                and (self._patch_size(single) or 0) >= COLOR_MIN_PX
            ):
                self._push()
                self.state, self.pose = single.state, single.pose
                self.last_px, self.new = cur_px, gone
                self.order.append(_name(gone) + "~")
                self.note(f"{_name(gone)} 위치를 색과 높이로 다시 확인")
                return
        if (
            gone is not None
            and len(self.state) <= 1
            and (
                REMOVE_KEEP * last <= cur_px <= MOVE_SAME * last
                or (returned and cur_px >= REMOVE_KEEP * shr_px)
            )
        ):
            # 옛 자리 높이는 사라졌는데 솟은 양은 그대로 → 뺀 게 아니라 옮김 → 처음부터 다시 읽기
            self.note(f"{_name(gone)} 를 옮김 (솟은 양 {cur_px}/{last}) → 다시 읽기")
            self.reset()
            self.busy, self.quiet_t = True, t - QUIET_S
            return
        same = len(self.state) > 1 and REMOVE_KEEP * last <= cur_px <= MULTI_SAME * last
        if gone is not None and not same:
            self.last_px = cur_px
            self._drop(gone, f"(높이로, 솟은 양 {cur_px}/{last})")
            return
        r2 = self._read(view, left=cand, loose=True)
        g2 = _none("칸에서 꺼낸 조각 없음") if no_out else r2.guess  # 그래도 '옮김' 은 본다
        added = self.added_cells(r2.before, r2.pose, view) if g2.piece else 0.0
        need = (MIN_ADDED_SLOT if cand else MIN_ADDED) * (len(g2.cells) if g2.piece else 0)
        new_ok = bool(g2.piece) and added >= need
        new_sc = g2.score + (NO_SOL_PENALTY if g2.piece and not ways_left(r2.state) else 0.0)
        # 고쳐 놓기: 최근 놓은 조각(2개) 중 하나를 다른 자리로 옮겼나 / 다른 조각으로 바꿨나
        recent = [n.rstrip("?~") for n in self.order if not n.startswith("-")][::-1]
        recent = [f"soma_{n.lower()}" for n in recent if f"soma_{n.lower()}" in self.state][:2]
        best = None
        for q in recent:
            rest = {k: v for k, v in self.state.items() if k != q}
            left = [q] + (cand or ([] if no_out else [k for k in SHAPES if k not in self.state]))
            r3 = self._read(view, state=rest, left=left, loose=True)
            g3 = r3.guess
            if g3.piece and not (g3.piece == q and g3.cells == self.state.get(q)):
                sc = g3.score + (NO_SOL_PENALTY if not ways_left(r3.state) else 0.0)
                if best is None or sc < best[0]:
                    best = (sc, r3, q)
        if best and (not new_ok or best[0] + MOVE_PENALTY < new_sc):
            _, r3, q = best
            self._push()
            self.state, self.pose, self.new = r3.state, r3.pose, r3.guess.piece
            if r3.guess.piece == q:
                self.order.append(_name(q) + "~")
            else:
                self.order += ["-" + _name(q), _name(r3.guess.piece) + "?"]
            self.note(f"고쳐 놓음 {' '.join(self.order[-2:])} (점수 {r3.guess.score:.2f})")
            return
        if new_ok:
            self._take(r2, False, cur_px)
        elif g2.piece:
            self.note(f"건드림: 1등 {_name(g2.piece)} 이지만 높아진 양 {added:.1f}칸 < {need:.1f}")
        else:
            self.note(f"못 읽음: {g2.reason}")

    def report(self) -> CubeReport:
        ways = ways_left(self.state)
        if self.busy:
            status = "hand"
        elif len(self.state) == 7:
            status = "done"
        elif self.state and ways == 0:
            status = "dead_end"
        else:
            status = "reading"
        return CubeReport(
            dict(self.state),
            list(self.order),
            self.pose,
            self.new,
            ways,
            status,
            [dict(a) for a in self.ambiguous],
        )
