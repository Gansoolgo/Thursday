"""위에서 본 깊이(+색)로 큐브에 무엇이 어디 놓였는지 읽기 (#16, 개인 시험).

생각: 새 조각은 지금 쌓인 것 위에 올라간다 → 놓기 전 · 후의 3×3 기둥 높이 차이가 곧 새로 찬 칸.
칸 모양으로 조각을 고르고(7조각은 모양이 모두 다름), 맨 위 색으로 한 번 더 확인한다.
잡음 · 어긋남이 있으므로 '정확히 같은가' 대신, 놓을 수 있는 후보(남은 조각 × 자리)를 모두
그려 보고 측정 높이 · 색과 가장 가까운 것을 고른다. 1등과 2등 차이가 작으면 '모름'.

입력은 작업대 좌표(mm, 위에서 봄)의 높이 지도 — 실제 깊이 카메라(HP60C)도 보정 뒤 같은 모양으로
만들 수 있다. 큐브 자리(원점 · 돌아간 각도)는 따로 준다 (실물에서는 꼭짓점 · 테두리로 맞출 값).
"""

from __future__ import annotations

import math
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from app.core import soma

CUBE_MM = 25.0

# ---------------- 한 장면 기억장소 (속도, 12/16) ----------------
# 판독기(cube_live)는 한 장면에서 같은 지도 · 같은 큐브 자리로 기둥 높이를 수십 번 다시 쟀다.
# memo_scope() 안에서만 처음 잰 값을 기억해 두고 그대로 돌려준다 (결과는 똑같고 빠르다).
# 밖에서는 기억하지 않는다 — 지도를 그 자리에서 고쳐 쓰는 시험 코드도 있어서 (안전하게).
# threading.local = 실(스레드)마다 따로 쓰는 상자 — 판독 실과 다른 실이 서로 섞이지 않게.
_LOCAL = threading.local()


def _memo() -> dict | None:
    """지금 쓰는 기억장소 (memo_scope 밖이면 None = 기억 안 함)."""
    return getattr(_LOCAL, "memo", None)


@contextmanager
def memo_scope():
    """with memo_scope(): 안에서는 같은 지도 · 자리의 계산을 기억한다 (안쪽에서 또 열면 바깥 것).

    약속: 이 안에서는 지도(TopView)의 높이 배열을 그 자리에서 고치지 않는다 (새 지도를 만든다)."""
    if _memo() is not None:
        yield _memo()
        return
    _LOCAL.memo = {}
    try:
        yield _LOCAL.memo
    finally:
        _LOCAL.memo = None


def _recall(key: tuple, owners: tuple, make):
    """기억장소에 key 가 있고 그때 물건들(owners)이 지금과 같은 물건이면 그 값, 아니면 make().

    key 에는 id(물건) 을 넣는다 — id 는 물건이 살아 있을 때만 믿을 수 있어 물건 자체도 같이
    기억해 두고 is 로 확인한다."""
    memo = _memo()
    if memo is None:
        return make()
    hit = memo.get(key)
    if hit is not None and all(a is b for a, b in zip(hit[0], owners, strict=True)):
        return hit[1]
    val = make()
    memo[key] = (owners, val)
    return val


@dataclass(frozen=True)
class CubePose:
    """큐브 (0, 0, 0) 칸 모서리의 작업대 위치 (mm) 와 z 축으로 돌아간 각도 (도)."""

    x: float
    y: float
    yaw_deg: float = 0.0

    def to_table(self, u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """큐브 좌표 (mm, 큐브 x · y) → 작업대 (mm)."""
        a = math.radians(self.yaw_deg)
        return self.x + u * math.cos(a) - v * math.sin(a), self.y + u * math.sin(a) + v * math.cos(
            a
        )

    def to_cube(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        a = math.radians(self.yaw_deg)
        dx, dy = x - self.x, y - self.y
        return dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)


@dataclass
class TopView:
    """위에서 본 지도: 높이 (mm, NaN = 못 잰 곳) · 맨 위 색 (조각 이름 또는 '' ) · 칸 크기."""

    height: np.ndarray  # (H, W) float
    color: np.ndarray  # (H, W) object
    x0: float  # 지도 (0, 0) 픽셀의 작업대 x (mm)
    y0: float
    mm_per_px: float

    def grid(self) -> tuple[np.ndarray, np.ndarray]:
        h, w = self.height.shape
        xs = self.x0 + (np.arange(w) + 0.5) * self.mm_per_px
        ys = self.y0 + (np.arange(h) + 0.5) * self.mm_per_px
        return np.meshgrid(xs, ys)


def columns(view: TopView, pose: CubePose, inner: float = 0.6) -> tuple[np.ndarray, list]:
    """3×3 기둥마다 (높이 mm 중앙값, 맨 위 색 최빈값).

    기둥 가운데 inner 비율만 본다 (틈 · 모서리 피함).
    """
    hts, cols = _recall(
        ("columns", id(view), pose, inner), (view,), lambda: _columns(view, pose, inner)
    )
    return hts.copy(), [row[:] for row in cols]  # 받은 쪽이 고쳐도 기억한 값은 그대로


def _columns(view: TopView, pose: CubePose, inner: float) -> tuple[np.ndarray, list]:
    X, Y = view.grid()
    u, v = pose.to_cube(X, Y)
    hts = np.full((3, 3), np.nan)
    cols: list[list[str]] = [["" for _ in range(3)] for _ in range(3)]
    m = (1 - inner) / 2 * CUBE_MM
    for i in range(3):
        for j in range(3):
            sel = (
                (u >= i * CUBE_MM + m)
                & (u < (i + 1) * CUBE_MM - m)
                & (v >= j * CUBE_MM + m)
                & (v < (j + 1) * CUBE_MM - m)
            )
            h = view.height[sel]
            h = h[~np.isnan(h)]
            if len(h):
                hts[i, j] = float(np.median(h))
            c = [x for x in view.color[sel] if x]
            if c:
                cols[i][j] = max(set(c), key=c.count)
    return hts, cols


def outside_height(
    view: TopView,
    pose: CubePose,
    base: TopView | None = None,
    near: float = 10.0,
    far: float = 30.0,
) -> float:
    """큐브 바깥 띠(테두리에서 near~far mm)의 높이 90% 값. base(빈 받침 지도)가 있으면 뺀다.

    흐림이 큐브 안 높이를 바깥으로 번지게 하므로 테두리 10 mm 안은 보지 않는다 (시그마 7 mm 에서
    50 mm 턱이 10 mm 밖에서 약 4 mm). 받침 · 모서리 자는 base 로 빠진다.
    """
    return _recall(
        ("outside", id(view), pose, near, far, id(base)),
        (view, base),
        lambda: _outside_height(view, pose, base, near, far),
    )


def _outside_height(view: TopView, pose: CubePose, base, near: float, far: float) -> float:
    X, Y = view.grid()
    u, v = pose.to_cube(X, Y)
    side = 3 * CUBE_MM
    du = np.maximum(np.maximum(-u, u - side), 0)
    dv = np.maximum(np.maximum(-v, v - side), 0)
    dist = np.hypot(du, dv)
    band = (dist >= near) & (dist <= far)
    h = view.height
    if base is not None and base.height.shape == h.shape:
        h = h - base.height
    vals = h[band]
    vals = vals[~np.isnan(vals)]
    return float(np.percentile(vals, 90)) if vals.size > 20 else 0.0


def _levels(asm: dict[str, frozenset]) -> tuple[np.ndarray, list]:
    """조립 상태 → 기둥 높이 (mm) · 맨 위 조각."""
    hts = np.zeros((3, 3))
    top = [["" for _ in range(3)] for _ in range(3)]
    best = np.full((3, 3), -1)
    for p, cs in asm.items():
        for x, y, z in cs:
            if z > best[x, y]:
                best[x, y] = z
                hts[x, y] = (z + 1) * CUBE_MM
                top[x][y] = p
    return hts, top


@lru_cache(maxsize=16)
def _blur_matrix(blur_mm: float, inner: float = 0.6, step: float = 1.0) -> np.ndarray:
    """흐린 깊이에서 기둥 가운데 평균이 어느 칸 높이에서 얼마씩 오는지 (9×9).

    실제 HP60C 위 카메라는 높이가 약 7 mm(가우스 시그마) 흐리게 나온다 (12/07 실측). 그래서
    기둥 가운데에도 이웃 칸 높이가 섞인다. 예상 높이도 같은 만큼 흐려서 비교한다.
    """
    pad = 4 * blur_mm + CUBE_MM
    xs = np.arange(-pad, 3 * CUBE_MM + pad, step) + step / 2
    U, V = np.meshgrid(xs, xs, indexing="ij")
    m = (1 - inner) / 2 * CUBE_MM
    W = np.zeros((9, 9))
    for a in range(9):
        i, j = divmod(a, 3)
        src = (
            (U >= i * CUBE_MM)
            & (U < (i + 1) * CUBE_MM)
            & (V >= j * CUBE_MM)
            & (V < (j + 1) * CUBE_MM)
        ).astype(float)
        src = cv2.GaussianBlur(src, (0, 0), blur_mm / step)
        for b in range(9):
            row, col = divmod(b, 3)
            sel = (
                (U >= row * CUBE_MM + m)
                & (U < (row + 1) * CUBE_MM - m)
                & (V >= col * CUBE_MM + m)
                & (V < (col + 1) * CUBE_MM - m)
            )
            W[b, a] = src[sel].mean()
    return W


def _expect(hts: np.ndarray, blur_mm: float) -> np.ndarray:
    """칸 높이 → 카메라에 보일 기둥 높이 (흐림 반영)."""
    if not blur_mm:
        return hts
    return (_blur_matrix(round(float(blur_mm), 1)) @ hts.reshape(9)).reshape(3, 3)


@dataclass
class Guess:
    piece: str | None
    cells: frozenset | None
    score: float  # 작을수록 잘 맞음 (높이 차 mm 평균 + 색 벌점)
    margin: float  # 2등과 점수 차 — 작으면 헷갈림
    n_cand: int
    reason: str = ""  # 모를 때 사람에게 할 말


def _candidates(filled: frozenset, left) -> tuple:
    """남은 조각 × 겹치지 않고 받침 있는 자리."""
    cand = {(p, c) for p in left for c in soma.placements(p) if c.isdisjoint(filled)}
    return tuple((p, c) for p, c in cand if soma.supported(c, filled))


def _masked_mean_max(vals: np.ndarray, mask: np.ndarray) -> tuple[list, list]:
    """줄마다 mask 인 값들의 (평균, 최댓값) — 없으면 0.0. 같은 mask 모양 줄끼리 묶어 한꺼번에.

    줄마다 vals[r][mask[r]].mean() 한 것과 같은 값 (같은 길이 줄을 axis=1 로 더하면 numpy 가
    줄마다 같은 순서로 더한다 — 12/16 확인)."""
    means, maxs = [0.0] * len(vals), [0.0] * len(vals)
    pattern = mask @ (1 << np.arange(mask.shape[1]))
    for pat in np.unique(pattern):
        if pat == 0:
            continue
        rows = np.flatnonzero(pattern == pat)
        sub = vals[rows][:, mask[rows[0]]]
        for r, m, x in zip(rows, sub.mean(axis=1), sub.max(axis=1), strict=True):
            means[r], maxs[r] = float(m), float(x)
    return means, maxs


def read_placement(
    before: dict[str, frozenset],
    view: TopView,
    pose: CubePose,
    left: list[str] | None = None,
    only_solutions: bool = False,
    color_weight: float = 10.0,
    min_margin: float = 3.0,
    max_score: float = 6.0,
    still_mm: float = 6.0,
    seat_mm: float = 6.0,
    blur_mm: float = 0.0,
    lift_mm: float = 3.5,
    new_col_mm: float = 7.0,
    clear_rule: bool = True,
    outside_mm: float = 12.0,
    base: TopView | None = None,
    color_check=None,
    color_check_weight: float = 6.0,
) -> Guess:
    """놓기 전 조립 상태 + 지금 본 지도 → 새로 놓인 조각과 자리.

    후보: 남은 조각 × (겹치지 않고 받침 있는 자리). only_solutions=True 면 해답과 맞는 자리만.
    점수: 기둥마다 |측정 높이 − 예상 높이| 의 평균 (mm) + 색이 다른 기둥 수 × color_weight / 9.
    blur_mm > 0 (실물 카메라): 예상 높이도 그만큼 흐려 비교하고, 층 사이 높이 검사 대신
    가장 잘 맞는 후보와 어느 기둥이든 seat_mm + 2 * still_mm / 3 넘게 다르면
    '덜 끼움 · 걸침'으로 본다. 또 새 조각이 맨 위인 기둥들이 예상보다 평균 lift_mm 넘게
    높으면(부호 있는 평균 — 잡음은 상쇄되고 뜬 조각은 쌓인다) 덜 끼움으로 본다.
    흐림만으로는 9 mm 뜬 조각의 기둥이 6~8 mm 만 높아 보여 한 기둥 한도(10 mm)를 빠져나갔다.
    color_check(조립) → 0~1 (두 카메라 픽셀 색이 다른 비율, cube_colors) 을 주면
    × color_check_weight 를 점수에 더한다. 분할 모델이 조립된 큐브를 못 알아봐서 넣었다 (12/08).
    """
    left = left if left is not None else [p for p in soma.SHAPES if p not in before]
    filled = frozenset().union(*before.values()) if before else frozenset()
    if only_solutions:
        cand = {(p, s[p]) for s in soma.matching(before) for p in left}
        cand = [(p, c) for p, c in cand if soma.supported(c, filled)]
    else:
        # 같은 장면에서 (찬 칸, 남은 조각) 이 같으면 후보도 같다 → 기억해 둔 것 (memo_scope 안)
        cand = _recall(("cand", filled, tuple(left)), (), lambda: _candidates(filled, left))
    hts, cols = columns(view, pose)
    ok = ~np.isnan(hts)
    if ok.sum() < 7:
        return Guess(
            None, None, math.inf, 0.0, 0, "큐브 위가 잘 안 보여요 (깊이 못 잰 기둥이 많음)"
        )
    bh, _ = _levels(before)
    bh = _expect(bh, blur_mm)
    if float(np.abs(hts - bh)[ok].mean()) < still_mm / 3:
        return Guess(None, None, 0.0, 0.0, 0, "새로 놓인 조각이 없어요")
    if float(np.nanmax(hts)) > 3 * CUBE_MM + 20:
        return Guess(None, None, math.inf, 0.0, 0, "큐브 위에 손 · 다른 물건이 있어요")
    # 큐브 밖으로 삐져나온 조각은 9칸 안만 보면 작은 조각처럼 맞아 버린다 (12/08 실사진에서
    # 주황 L · 초록 조각을 V 로 읽음) → 큐브 바로 바깥에 높은 게 있으면 묻는다.
    if outside_height(view, pose, base) > outside_mm:
        return Guess(None, None, math.inf, 0.0, 0, "큐브 밖으로 삐져나온 조각 · 물건이 있어요")
    off = np.abs(hts - np.round(hts / CUBE_MM) * CUBE_MM)  # 층(25 mm) 사이에 뜬 기둥
    if not blur_mm and ok.any() and float(np.nanmax(np.where(ok, off, 0))) > seat_mm:
        return Guess(None, None, math.inf, 0.0, 0, "조각이 덜 들어갔거나 걸쳐 있어요 — 눌러 주세요")
    scored = []
    asms = [{**before, p: c} for p, c in cand]  # 후보마다 놓은 뒤 조립
    # 색 확인을 후보 전부에 한꺼번에 물을 수 있으면 (cube_live_cam 의 many) 미리 구해 둔다
    # (하나씩 물을 때와 값은 같고 빠름, 12/16)
    many = getattr(color_check, "many", None)
    pens = many(asms) if many is not None and color_check else None
    if cand:
        # 속도 (12/16): 후보마다 따로 하던 높이 비교를 (후보 수, 3, 3) 배열로 한꺼번에 한다.
        # 줄(후보)마다 같은 식 · 같은 순서로 더하므로 하나씩 할 때와 소수점 끝자리까지 같다.
        lv = [_levels(a) for a in asms]
        diff = hts - np.array([_expect(eh, blur_mm) for eh, _ in lv])  # (후보 수, 3, 3)
        d_ok = np.abs(diff)[:, ok]  # 잰 기둥만 (후보 수, 잰 기둥 수)
        errs = d_ok.mean(axis=1) if ok.any() else np.zeros(len(cand))
        d_max = d_ok.max(axis=1)
        new = np.array(
            [
                [[et[i][j] == p for j in range(3)] for i in range(3)]
                for (p, _), (_, et) in zip(cand, lv, strict=True)
            ]
        )
        new &= ok
        lifts, tops = _masked_mean_max(diff.reshape(len(cand), 9), new.reshape(len(cand), 9))
    for k, (p, c) in enumerate(cand):
        et = lv[k][1]
        err = float(errs[k])
        bad = sum(1 for i in range(3) for j in range(3) if cols[i][j] and cols[i][j] != et[i][j])
        lift, top = lifts[k], tops[k]  # 새 조각 기둥 평균 · 가장 뜬 곳
        if pens is not None:
            pen = pens[k] * color_check_weight
        else:
            pen = color_check(asms[k]) * color_check_weight if color_check else 0.0
        scored.append((err + bad * color_weight / 9 + pen, p, c, float(d_max[k]), lift, top))
    if not scored:
        return Guess(None, None, math.inf, 0.0, 0, "놓을 수 있는 조각 · 자리가 없어요")
    scored.sort(key=lambda t: (t[0], t[1], sorted(t[2])))
    best = scored[0]
    margin = scored[1][0] - best[0] if len(scored) > 1 else math.inf
    if best[0] > max_score:
        return Guess(
            None,
            None,
            best[0],
            margin,
            len(scored),
            "어느 조각 하나로도 설명이 안 돼요 (둘 이상 · 덜 끼움?)",
        )
    if blur_mm and (
        best[3] > seat_mm + 2 * still_mm / 3 or best[4] > lift_mm or best[5] > new_col_mm
    ):
        return Guess(
            None,
            None,
            best[0],
            margin,
            len(scored),
            "조각이 덜 들어갔거나 걸쳐 있어요 — 눌러 주세요",
        )
    if margin < min_margin:
        # 평균 차이는 9기둥으로 나눠 작아진다 (한 기둥 25 mm 차이 = 2.8). 1등이 모든 기둥을
        # 잘 설명하고, 가까운 경쟁자는 모두 어느 기둥에서 반 층(12.5 mm) 넘게 어긋나면 정한다.
        rivals = [t for t in scored[1:] if t[0] - best[0] < min_margin]
        # 자리를 옮겨 읽을 때(clear_rule=False)는 이 규칙 없이 평균 차이만 (툭 친 큐브 2/140 틀림)
        # 1등은 거의 완벽해야 한다 (평균 1.5 · 기둥 5 mm 안): 큐브가 밀린 채 평균 2.1 로 틀린 일
        clear = best[0] <= 1.5 and best[3] <= 5.0 and all(t[3] >= CUBE_MM / 2 for t in rivals)
        if not (clear_rule and clear):
            return Guess(None, None, best[0], margin, len(scored), "두 가지 이상으로 보여요")
    return Guess(best[1], best[2], best[0], margin, len(scored))


def track_pose(
    before: dict[str, frozenset],
    view: TopView,
    pose: CubePose,
    yaw_span: float = 15.0,
    shift_span: float = 12.0,
    min_gain: float = 3.0,
    blur_mm: float = 0.0,
) -> CubePose:
    """큐브가 밀리거나 돌았을 때 자리 다시 찾기 (실물에서 꼭짓점 · 테두리가 할 일을 높이로 대신).

    놓기 전 상태(before)의 기둥 높이와 가장 잘 맞는 자리를 거칠게 → 곱게 찾는다. 새 조각이 바꾼
    기둥은 많아야 4개라 기둥 오차의 중앙값(9개 중)으로 비교한다. 아직 아무것도 없으면 그대로.
    """
    if not before:
        return pose
    bh = _expect(_levels(before)[0], blur_mm)

    def err(p: CubePose) -> float:
        h, _ = columns(view, p)
        d = np.abs(h - bh)
        d = d[~np.isnan(d)]
        return float(np.median(d)) if len(d) >= 5 else math.inf

    start_e = err(pose)
    best, best_e = pose, start_e
    for yaw_step, shift_step, yspan, sspan in (
        (5.0, 6.0, yaw_span, shift_span),
        (1.0, 2.0, 4.0, 5.0),
    ):
        c = best
        for dyaw in np.arange(-yspan, yspan + 1e-9, yaw_step):
            for dx in np.arange(-sspan, sspan + 1e-9, shift_step):
                for dy in np.arange(-sspan, sspan + 1e-9, shift_step):
                    q = CubePose(c.x + dx, c.y + dy, c.yaw_deg + dyaw)
                    e = err(q)
                    if e < best_e - 1e-9:
                        best, best_e = q, e
    return best if start_e - best_e > min_gain else pose  # 조금 나아진 것은 잡음 — 그대로


def read_with_tracking(before, view, pose, **kw) -> Guess:
    """먼저 아는 자리로 읽고, 설명이 안 되면(모름) 그때만 자리를 다시 찾아 한 번 더 읽는다.

    처음부터 자리를 찾으면 조각이 적을 때(빈 기둥이 많을 때) 엉뚱한 자리에 맞춰질 수 있다.
    """
    if kw.get("blur_mm") and "min_margin" not in kw:
        # 실물 흐림에서는 1 · 2등 차이를 더 요구한다 (툭 친 큐브에서 차이 3.1 로 틀린 일, 12/08)
        kw = {**kw, "min_margin": 4.0}
    if not before:  # 첫 조각: 쌓인 게 없어 자리를 맞춰 볼 기준이 없다 → 자리와 답을 함께 찾음
        return _first_piece(view, pose, **kw)
    g = read_placement(before, view, pose, **kw)
    # 자리를 다시 찾는 것은 '설명이 안 됨 · 헷갈림 · 층 사이 높이'일 때만
    # (큐브가 밀려도 이렇게 보임).
    # 손 · 변화 없음은 그대로 알린다. 놓기 전 상태가 지금 자리에서도 잘 맞으면 큐브는 안 움직인
    # 것이라 자리를 옮기지 않는다 (track_pose 의 min_gain) — 옮겨 보면 뜬 기둥을 피해 걸침을 놓쳤음.
    if g.piece is not None or not g.reason.startswith(("어느 조각", "두 가지", "조각이 덜")):
        return g
    if kw.get("blur_mm") and g.reason.startswith("조각이 덜"):
        return g  # 흐림에서는 자리를 옮겨 보면 뜬 조각이 가려진다 (걸침 1/140 틀림, 12/08)
    moved = track_pose(before, view, pose, blur_mm=kw.get("blur_mm", 0.0))
    if moved == pose:
        return g
    # 자리를 새로 찾은 뒤엔 더 확실할 때만 받는다 (12° 에서 1/140 틀림 → 2등과 차이를 두 배로)
    kw2 = {**kw, "min_margin": 2 * kw.get("min_margin", 3.0), "clear_rule": False}
    g2 = read_placement(before, view, moved, **kw2)
    if g2.piece is not None:
        return g2
    return Guess(
        None, None, g.score, g.margin, g.n_cand, "큐브가 밀리거나 돌았어요 — 반듯이 놓아 주세요"
    )


def _first_piece(view: TopView, pose: CubePose, **kw) -> Guess:
    """첫 조각: 자리 후보(돌림 ±15° · 밀림 ±8 mm)마다 읽어 가장 잘 맞는 것.

    12° 돌아간 큐브에서 납작한 V 를 옆 자리로 잘못 읽은 일이 있어(1/140) 자리도 함께 찾는다.
    밀림을 반 칸(12.5 mm) 넘게 찾으면 안 된다: 조각 하나만 있으면 '큐브가 한 칸 밀림'과
    '조각이 한 칸 옆'이 똑같이 보인다 (±25 mm 로 넓혔더니 기본 상황에서도 9% 틀림).
    그래서 첫 조각은 큐브 자리를 정해 주는 기준(조립 받침 · 모서리 자)이 있어야 한다.
    가장 잘 맞는 자리가 찾는 범위 끝이면 믿지 않는다.
    자리는 덜 끼움 검사를 끈 채 점수로만 고르고, 고른 자리에서 검사를 켜고 다시 읽는다
    (검사를 켠 채 고르면 '뜬 게 안 보이는 자리'를 골라 덜 끼움 · 걸침을 놓쳤다, 12/08).
    """
    best: tuple[float, Guess, CubePose] | None = None

    def search(c: CubePose, yaws, shifts) -> None:
        nonlocal best
        for dyaw in yaws:
            for dx in shifts:
                for dy in shifts:
                    q = CubePose(c.x + dx, c.y + dy, c.yaw_deg + dyaw)
                    g = read_placement({}, view, q, **{**kw, **loose})
                    # 점수가 같으면 받침 자리에 가까운 쪽 (선명한 지도에서 여러 자리가 똑같이 맞음)
                    key = g.score + 0.02 * (abs(dx) + abs(dy) + abs(dyaw))
                    if g.piece is not None and (best is None or key < best[0]):
                        best = (key, g, q)

    loose = {"min_margin": 0.0, "seat_mm": math.inf, "lift_mm": math.inf, "new_col_mm": math.inf}
    search(pose, np.arange(-15.0, 15.1, 3.0), np.arange(-8.0, 8.1, 4.0))
    if best is None:
        return read_placement({}, view, pose, **kw)
    _, g, q = best
    g = read_placement({}, view, q, **{**kw, "clear_rule": q == pose})  # 검사까지 켜고 다시
    if g.piece is None:
        return g
    # 받침이 정한 자리에서도 뜬 곳이 없어야 한다 (자리를 옮기면 뜬 기둥이 가려짐, 12/08 1/140)
    g0 = read_placement({}, view, pose, **{**kw, "min_margin": 0.0})
    if g0.reason.startswith("조각이 덜"):
        return g0
    # 받침 자리에서는 어느 조각으로도 설명이 안 되는데 자리를 옮겨야만 맞으면 믿지 않는다
    # (두 조각을 한꺼번에 놓은 모양이 옮긴 자리의 한 조각처럼 보인 일, 12/08 1/140)
    if q != pose and g0.piece is None and g0.reason.startswith("어느 조각"):
        return Guess(
            None,
            None,
            g.score,
            g.margin,
            g.n_cand,
            "큐브가 움직였거나 두 조각 이상이 놓였어요 — 확인해 주세요",
        )
    if abs(q.yaw_deg - pose.yaw_deg) >= 15 or max(abs(q.x - pose.x), abs(q.y - pose.y)) >= 8:
        return Guess(
            None, None, g.score, g.margin, g.n_cand, "큐브가 많이 움직였어요 — 반듯이 놓아 주세요"
        )
    return g


# ---------------- 원점(받침) 없이 큐브 자리 찾기 (12/08 실물 녹화 뒤) ----------------
# 큐브가 책상 어디에 있든 조각끼리의 관계만 읽는다. 원점 = 차지한 칸들을 감싸는 상자의 모서리.
# 첫 조각은 그 조각 상자의 모서리가 원점, 다음 조각이 바깥쪽에 붙으면 칸 번호를 다시 매긴다.


def _norm_yaw(yaw: float) -> float:
    """정사각 격자는 90° 마다 같다 → [-45, 45) 로."""
    return (yaw + 45.0) % 90.0 - 45.0


def find_cube(
    view: TopView,
    prev: CubePose | None = None,
    min_mm: float = CUBE_MM / 2,
    min_area_mm2: float = 0.5 * CUBE_MM**2,
    yaw_fn=None,
) -> CubePose | None:
    """솟은 덩어리(1층 높이의 반 넘게)에 25 mm 격자를 맞춘다. 없거나 3칸보다 크면 None.

    각도: 높이 경사 방향의 평균 (90° 주기, 깊이 구멍은 이웃 높이로 채운 뒤).
    격자: 그 각도에서 덩어리를 감싸는 상자 — 칸 수 = 너비 ÷ 25, 원점 = 상자의 최소 모서리.
    prev 를 주면 같은 격자 중 prev 각도에 가까운 표시(90°×k)로 돌려준다 (칸 번호가 안 돌게).
    yaw_fn(덩어리 점 (N, 3) 작업대 mm) → 각도 또는 None: 주면 그 각도를 먼저 쓴다
    (cube_colors.image_yaw — 위 카메라 사진 모서리. 깊이 각도는 조각이 적으면 틀림).
    """
    h = _fill_holes(view.height, min_mm)
    mask = (h > min_mm).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return None
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[k, cv2.CC_STAT_AREA] * view.mm_per_px**2 < min_area_mm2:
        return None
    X, Y = view.grid()
    blob = lab == k
    # 각도: 높이 경사의 방향 (모서리는 흐려도 방향은 그대로). 90° 마다 같으므로 4배 각도로 평균.
    # 한계 (12/09 비교): 조각이 한두 개뿐이면 흐림(약 7 mm) 때문에 깊이만으로는 각도가 틀린다
    # (가짜 32경우 중 12경우 4° 넘게, 실물 P 하나는 33°). 큐브가 반 넘게 차면 맞는다.
    gx = cv2.Sobel(cv2.GaussianBlur(h, (0, 0), 1.0), cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(cv2.GaussianBlur(h, (0, 0), 1.0), cv2.CV_64F, 0, 1, ksize=3)
    ring = cv2.dilate(blob.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    mag = np.hypot(gx, gy)[ring]
    ang = np.arctan2(gy, gx)[ring]
    best_yaw = math.degrees(np.angle(np.sum(mag**2 * np.exp(4j * ang)))) / 4.0
    px, py = X[blob], Y[blob]
    span = 3.0
    if yaw_fn is not None:
        img_yaw = yaw_fn(np.c_[px, py, h[blob]])
        if img_yaw is not None:
            best_yaw, span = float(img_yaw), 1.0  # 사진 각도는 믿고 조금만 다듬는다
    best = None
    for yaw in np.arange(best_yaw - span, best_yaw + span + 0.01, 0.5):
        r = math.radians(yaw)
        u = px * math.cos(r) + py * math.sin(r)
        v = -px * math.sin(r) + py * math.cos(r)
        lo_u, hi_u = np.percentile(u, [1, 99])
        lo_v, hi_v = np.percentile(v, [1, 99])
        area = (hi_u - lo_u) * (hi_v - lo_v)
        if best is None or area < best[0]:
            best = (area, float(yaw), lo_u, hi_u, lo_v, hi_v)
    _, yaw, lo_u, hi_u, lo_v, hi_v = best
    if hi_u - lo_u > 3 * CUBE_MM + 20 or hi_v - lo_v > 3 * CUBE_MM + 20:
        return None
    # 칸 수 = 너비 ÷ 25 (반올림), 원점 = 테두리 가운데에서 반 너비. 흐림 번짐은 양쪽이 비슷해
    # 가운데는 안 움직인다 (칸 가운데 높이로 맞추면 실물에서 반 칸 밀렸다, 12/08 녹화).
    nu = int(np.clip(round((hi_u - lo_u) / CUBE_MM), 1, 3))
    nv = int(np.clip(round((hi_v - lo_v) / CUBE_MM), 1, 3))
    ou = (lo_u + hi_u) / 2 - nu * CUBE_MM / 2
    ov = (lo_v + hi_v) / 2 - nv * CUBE_MM / 2
    a = math.radians(yaw)
    full = np.array([(i, j) for i in range(nu) for j in range(nv)])
    x0, y0 = ou * math.cos(a) - ov * math.sin(a), ou * math.sin(a) + ov * math.cos(a)
    pose = CubePose(float(x0), float(y0), float(yaw))
    if prev is not None:
        pose = _same_grid_near(pose, prev, full, yaw)
    return pose


def _fill_holes(height: np.ndarray, min_mm: float, reach_px: int = 10) -> np.ndarray:
    """깊이가 빈 곳(NaN) 중 솟은 곳에 둘러싸인 곳만 이웃 높이로 채우고, 나머지는 0.

    어두운 조각(보라 P · 갈색 B) 윗면은 깊이 카메라 빛을 먹어 통째로 빈다 (12/08 녹화).
    빈 곳을 바닥(0)으로 보면 덩어리 모양이 깨진다.
    '둘러싸임' = 위 · 아래 · 왼 · 오른 네 방향 중 셋 이상에 reach_px 안 솟은 곳이 있음.
    높은 조각 옆 깊이 그림자(한쪽만 조각)까지 채우면 덩어리가 한 칸 커졌다 (12/09).
    """
    nan = np.isnan(height)
    h = np.where(nan, 0.0, height).astype(np.float32)
    raised = h > min_mm
    sides = np.zeros(h.shape, np.int8)
    for axis, sign in ((0, 1), (0, -1), (1, 1), (1, -1)):
        seen = np.zeros(h.shape, bool)
        for s in range(1, reach_px + 1):
            seen |= np.roll(raised, sign * s, axis=axis)
        sides += seen
    todo = nan & (sides >= 3)
    k = np.ones((3, 3), np.uint8)
    filled = h.copy()
    for _ in range(2 * reach_px):  # 이웃 높이(가장 높은 값)를 한 칸씩 번지게
        if not todo.any():
            break
        grown = cv2.dilate(filled, k)
        filled[todo] = grown[todo]
        todo = todo & (filled <= min_mm)
    return filled.astype(float)


def _same_grid_near(pose: CubePose, prev: CubePose, full: np.ndarray, yaw: float) -> CubePose:
    """같은 격자를 prev 각도에 가까운 표시로 (90°×k 돌리고 원점은 감싸는 상자의 최소 모서리)."""
    k = round((prev.yaw_deg - yaw) / 90.0)
    if k == 0:
        return pose
    su = (np.ptp(full[:, 0]) + 1) * CUBE_MM
    sv = (np.ptp(full[:, 1]) + 1) * CUBE_MM
    q = CubePose(0.0, 0.0, yaw + 90.0 * k)
    loc = []
    for cu, cv in ((0, 0), (su, 0), (0, sv), (su, sv)):
        tx, ty = pose.to_table(np.array(float(cu)), np.array(float(cv)))
        loc.append(q.to_cube(tx, ty))
    mu = min(float(c[0]) for c in loc)
    mv = min(float(c[1]) for c in loc)
    x0, y0 = q.to_table(np.array(mu), np.array(mv))
    return CubePose(float(x0), float(y0), q.yaw_deg)


def reindex(asm: dict[str, frozenset], old: CubePose, new: CubePose) -> dict | None:
    """이전 격자를 새 격자로 옮긴다. 조각이 휘어지거나 겹치는 반올림은 거부한다."""
    out = {}
    turns = round((old.yaw_deg - new.yaw_deg) / 90) % 4
    offset = None
    for p, cs in asm.items():
        moved = []
        for x, y, z in cs:
            tx, ty = old.to_table(np.array((x + 0.5) * CUBE_MM), np.array((y + 0.5) * CUBE_MM))
            u, v = new.to_cube(tx, ty)
            i, j = int(np.floor(float(u) / CUBE_MM)), int(np.floor(float(v) / CUBE_MM))
            if not (0 <= i < 3 and 0 <= j < 3):
                return None
            for _ in range(turns):
                x, y = -y, x
            shift = (i - x, j - y)
            if offset is not None and shift != offset:
                return None
            offset = shift
            moved.append((i, j, z))
        out[p] = frozenset(moved)
    return out


def read_auto(
    before: dict[str, frozenset],
    view: TopView,
    prev: CubePose | None,
    color_for_pose=None,
    yaw_fn=None,
    **kw,
) -> tuple[Guess, CubePose | None, dict | None]:
    """원점 없이 읽기: 지금 지도에서 큐브 자리를 찾고, 놓기 전 상태를 그 번호로 옮긴 뒤 읽는다.

    돌려주는 것: (판독, 이번 자리, 이번 번호로 옮긴 놓기 전 상태).
    자리를 못 찾으면 (모름, prev, None).
    color_for_pose(자리) → color_check 를 주면 두 카메라 픽셀 색도 점수에 넣는다 (cube_colors).
    """
    found = find_cube(view, prev, yaw_fn=yaw_fn)
    if found is None:
        return (
            Guess(None, None, math.inf, 0.0, 0, "큐브가 안 보여요 (또는 3칸보다 넓어요)"),
            prev,
            None,
        )
    if before:
        if prev is None:
            raise ValueError("놓기 전 상태가 있으면 그때 큐브 자리(prev)도 줘야 해요")
        moved = reindex(before, prev, found)
        if moved is None:
            return (
                Guess(None, None, math.inf, 0.0, 0, "큐브 자리가 맞지 않아요 — 큐브가 움직였나요?"),
                prev,
                None,
            )
    else:
        moved = {}
    if color_for_pose is not None:
        kw = {**kw, "color_check": color_for_pose(found)}
    g = read_placement(moved, view, found, clear_rule=True, **kw)
    return g, found, moved
