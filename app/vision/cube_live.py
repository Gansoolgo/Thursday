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

숫자 출처: 12/09~10 녹화 9개 채점 (조각 73/83). 시간 흐름 · 칸 출석 · 애매함 판단은 다음 PR.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from app.core import soma
from app.skills.grasp import SHAPES
from app.vision import cube_reader as cr
from app.vision.soma_pose import CameraModel

REF_SPAN_MM, REF_STEP_MM, REF_YAW_DEG = 10.0, 2.5, 4.0  # 큐브 자리 다듬기 범위
COLOR_W = (
    15.0  # 두 카메라 색이 틀린 비율 × 이 값을 점수에 (돌려 놓은 큐브는 높이가 흐려 색을 더 믿음)
)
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
    cost, n = 0.0, 0
    for a in range(3):
        for b in range(3):
            hv = h[inner & (i == a) & (j == b)]
            if len(hv) < 8 or hv.max() < 12.5:
                continue
            cost += float(hv.std()) * len(hv)
            n += len(hv)
    if n == 0:
        return float("inf")
    return cost / n + 0.02 * float(out.sum())


def find_cube(view: cr.TopView, prev: cr.CubePose | None = None, yaw_fn=None) -> cr.CubePose | None:
    """cube_reader.find_cube 자리에서 출발해 x · y · 각도를 함께 바꿔 칸이 가장 고른 자리."""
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
    for st in starts:
        for dyaw in np.arange(-REF_YAW_DEG, REF_YAW_DEG + 1e-9, 1.0):
            for dx in np.arange(-REF_SPAN_MM, REF_SPAN_MM + 1e-9, REF_STEP_MM):
                for dy in np.arange(-REF_SPAN_MM, REF_SPAN_MM + 1e-9, REF_STEP_MM):
                    q = cr.CubePose(st.x + dx, st.y + dy, st.yaw_deg + dyaw)
                    c = _pose_cost(hs, Xs, Ys, q)
                    if c < best[0] - 0.05:
                        best = (c, q)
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
    for c in soma.placements(q):
        if min(z for _, _, z in c) != 0:
            continue
        before = {q: c}
        g = cr.read_placement(
            before,
            fill_hidden(view, pose, before, blur_mm),
            pose,
            **_kw(cand, color_for_pose, pose, blur_mm, True),
        )
        if g.piece is not None and (best is None or g.score < best.guess.score):
            best = Reading(g, pose, before, "첫 조각 자리를 다시 읽음")
    return best


def _shift_read(state, view, pose, left, color_for_pose, blur_mm) -> Reading | None:
    """3×3 격자가 한 칸 밀린 경우: 앞 상태를 칸 단위로 옮겨 보며 가장 잘 맞는 것 (엄격한 기준)."""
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
                **_kw(left, color_for_pose, p, blur_mm, False),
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
) -> Reading:
    """놓기 전 상태(state, 칸 번호는 pose 기준) + 지금 높이 지도 → 새 조각 판독.

    left: 후보 조각 (None = 큐브에 없는 조각 전부). color_for_pose(자리) → 조립 → 0~1 색 틀림 비율.
    fresh: 첫 조각을 각도부터 다시 찾기까지 할지 (새 조각 읽을 때 True, 옮김 확인은 False).
    """
    r = _read(state, view, pose, left, color_for_pose, yaw_fn, blur_mm)
    g = r.guess
    better = lambda s: s <= REREAD_MAX and (g.piece is None or s <= g.score - REREAD_GAIN)  # noqa: E731
    if len(state) == 1 and (g.piece is None or g.score > REREAD_SCORE):
        p = r.pose if r.pose is not None else pose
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
    if state and pose is not None and g.reason.startswith("큐브 자리가 맞지 않아요"):
        s = _shift_read(state, view, pose, left, color_for_pose, blur_mm)
        if s is not None:
            return s
    return r
