"""정면(위) 카메라가 주, 측면 카메라가 돕는다 — World State 를 만든 뒤에 덧붙이는 확인 (#183).

언제 측면을 보나 (조각마다)
  - 위 카메라의 자세 점수 차가 작다 (눕는 면이 헷갈림. P · A · B 는 문턱을 더 높게)
  - 위 카메라 실루엣이 잘 안 맞는다 (팔 · 손에 일부 가림)
  - 부른 쪽이 always=True (집기 직전에 칸 · 방향까지 다시 확인)
  - 위에는 없는데 측면에만 보이는 조각 (팔에 완전히 가림)

어떻게 맞추나
  - 두 카메라가 '같은 자세 · 같은 각도'를 만족해야 하되, 위치는 카메라마다 따로 맞춘다
    (fit_shared_yaw). soma_pose.fit_piece_views 처럼 위치를 평균 하나로 두면 두 보정이 12mm
    어긋날 때 (실물 위 · 측면 차이 평균 11.5mm) 자세를 가리는 점수 차가 크게 줄었다 (합성 데이터).
  - 위치는 위 카메라 값이 답이다. 위가 가렸을 때만 측면 값을 쓴다.

위와 측면이 크게 다르면 '집지 말고 알림': 그 조각의 yaw_deg 를 None 으로 하고 자세(fits)에서
뺀다. pick_place 가 이미 그런 조각을 집지 않는다 (Safety Gate 규칙은 바꾸지 않는다).

앱에서는 SideBuilder 를 쓴다 (설정 camera_assist.side 가 켜졌을 때만, app/ui/v2/runtime.py).

쓰는 법 (apply 의 설명도 볼 것)
    rec = RecordingSegmenter(vw.default_segmenter())
    res = vw.build_world_state(top_rgb, H=H, slots=slots, segment=rec)  # slot_filter 는 안 넘김
    side = load_side_camera(side_rgb=side_rgb)
    out = apply(res, top_dets=rec.last, top_H=H, side=side, side_rgb=side_rgb,
                side_segment=seg, slot_filter=slot_filter)

추론은 부른 쪽이 넘긴 분할 함수(world_state.default_segmenter)만 쓴다. 카메라 보정은
table_calib.load() (팀 값 + 이 PC 값) 에서 읽는다.

한계
  - 문턱 값(SideConfig)은 합성 데이터로 정한 처음 값이다. 실사진으로 확인하지 않았다.
  - 팀 분할 모델이 측면 사진에서 조각을 잘 알아보는지 확인하지 않았다.
  - 위에서 확정하지 못한 검출이 있는 칸(VisionResult.unknown)은 측면이 그 칸에서 조각을 찾지 못하면
    그대로 '모름' 이다. 위에서 둘로 보여 물어야 하는 종류(ask)는 측면으로 정하지 않는다.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

import numpy as np

from app.vision import soma_pose as sp
from app.vision import table_calib as tc
from app.vision import world_state as vw

SIDE_CAM_KEY = tc.CAM_KEY["side"]
FACE_PIECES = ("soma_p", "soma_a", "soma_b")  # 위에서 본 모양이 비슷해 눕는 면이 헷갈리는 조각
SAME_MASK_IOU = 0.92  # 마스크가 이만큼 겹치면 '안 바뀐 장면' (cache 를 다시 씀)


@dataclass(frozen=True)
class SideConfig:
    """판단 문턱 (처음 값 — 실사진으로 다시 정해야 함)."""

    top_margin: float = 0.10  # 위 1 · 2등 자세 점수 차가 이보다 작으면 측면을 본다
    face_margin: float = 0.15  # P · A · B 는 이 문턱
    top_iou_poor: float = 0.75  # 위 실루엣 겹침이 이보다 작으면 가림을 의심
    top_area_poor: float = 0.80  # 위 마스크 넓이 / 그림자 넓이가 이보다 작으면 가림을 의심
    side_iou_min: float = vw.FIT_IOU_MIN  # 측면이 이보다 안 맞으면 측면 답은 쓰지 않는다
    side_area: tuple[float, float] = (0.7, 1.4)  # 측면 넓이 비가 이 밖이면 쓰지 않는다
    unsure_margin: float = 0.05  # 두 카메라를 합쳐도 점수 차가 이보다 작으면 '모름'
    max_pos_diff_mm: float = 25.0  # 위 · 측면 위치가 이보다 다르면 '크게 다름'
    max_iou_drop: float = 0.15  # 합친 답이 한 카메라의 1등보다 이만큼 나쁘면 '크게 다름'
    hidden_visible: float = 0.75  # 측면 답으로 그린 위 모양 중 이만큼도 안 보이면 가린 것
    hidden_cover: float = 0.60  # 그때 보이는 부분은 이만큼 이상 그 모양 안에 있어야 함
    max_skew_s: float = 0.5  # 위 · 측면 화면 시각 차이 한도 (팔이 움직이던 화면이 안 섞이게)
    step_deg: float = 6.0
    # '모름'(측면이 도움이 안 됨 포함)인 조각은 집지 않고 알린다 (12/08 사용자 결정)
    block_unsure: bool = True
    # 앱은 조각이 기본 자세(grasp.SHAPES, pick_place.canonical_posture)라고 보고 집는다. 맞춘 자세가
    # 기본 자세가 아니면 yaw 가 다른 칸 기준이라 엉뚱한 곳을 잡는다 → 집지 않고 알린다.
    # 맞춘 칸을 Skill 에 넘기는 PR #212 가 들어오면 False 로 바꾼다 (12/09 Codex F1).
    canonical_only: bool = True


# ---------------- 시차 보정 (spikes/arm_follow.py #209 박휘성 에서 옮김) ----------------
def at_height(cam_c, floor_xy, h: float) -> tuple[float, float]:
    """바닥이라고 본 점(floor_xy) → 같은 시선에서 높이 h 인 곳의 (x, y)."""
    c = np.asarray(cam_c, float)
    s = (c[2] - h) / c[2]
    x, y = c[:2] + (np.asarray(floor_xy, float) - c[:2]) * s
    return float(x), float(y)


def ground_point(H, cam: sp.CameraModel, mask, h: float) -> tuple[float, float] | None:
    """마스크 가운데 → 높이 h 에서의 작업대 (x, y). 두 카메라의 검출을 짝지을 때 쓰는 어림값."""
    vs, us = np.nonzero(np.asarray(mask, bool))
    if not len(us):
        return None
    p = np.asarray(H, float) @ np.array([us.mean(), vs.mean(), 1.0])
    if not abs(p[2]) > 1e-12:
        return None
    return at_height(cam.center(), (p[0] / p[2], p[1] / p[2]), h)


# ---------------- 측면 카메라 보정 ----------------
@dataclass(frozen=True)
class SideCamera:
    model: sp.CameraModel | None  # None 이면 측면을 쓰지 않는다
    H: np.ndarray | None
    image_size: tuple[int, int] | None
    note: str  # 못 쓰는 이유 또는 어느 값을 쓰는지
    verified: bool = False  # 지금 화면의 마커로 맞는 것을 확인했나 (측면 위치만으로 집으려면 필요)


def load_side_camera(
    cfg: Mapping | None = None,
    *,
    side_rgb: np.ndarray | None = None,
    image_size: tuple[int, int] = (640, 480),
) -> SideCamera:
    """측면 카메라 보정. cfg 를 안 주면 table_calib.load() (팀 값 + 이 PC 값).

    side_rgb 를 주면 지금 화면의 마커로 보정이 아직 맞는지 본다. 카메라를 옮겼는데 옛 값이면
    (table_calib.check 가 warn) 쓰지 않는다. 마커가 가려 확인 못 하면 (또는 side_rgb 없음)
    verified=False: 위 카메라와 맞춰 보는 데는 쓰지만 측면 위치만으로는 집지 않는다.
    """
    cfg = tc.load() if cfg is None else cfg

    def off(why: str) -> SideCamera:
        return SideCamera(None, None, None, why)

    bad = vw.calibration_problem(cfg, SIDE_CAM_KEY)
    if bad:
        return off(bad.replace("정면 카메라", "측면 카메라").replace("'top'", "'side'"))
    cam = cfg["cameras"][SIDE_CAM_KEY]
    size = tuple(int(v) for v in cam.get("image_size") or image_size)
    if side_rgb is not None and size != (side_rgb.shape[1], side_rgb.shape[0]):
        return off(f"측면 사진 크기 {side_rgb.shape[1]}x{side_rgb.shape[0]} ≠ 보정 크기 {size}")
    used = f"측면 카메라 보정: {cam.get('source', '?')} 값 · {cam.get('date', '날짜 없음')}"
    try:
        H = np.asarray(cam["H"], float)
        if H.shape != (3, 3) or not np.all(np.isfinite(H)):
            raise ValueError(f"H 모양 {H.shape} 또는 값이 이상함")
        with np.errstate(divide="ignore", invalid="ignore"):
            model = sp.CameraModel.from_homography(H, size)
    except (ValueError, TypeError, np.linalg.LinAlgError) as e:
        return off(f"측면 카메라 보정(H)을 못 씀: {e}")
    verified = False
    if side_rgb is not None:
        try:
            r = tc.check(tc.detect(side_rgb), dict(cfg), "side")
        except Exception as e:  # 마커 검사를 못 해도 이유만 남긴다
            used += f" · 마커 검사 못 함 ({type(e).__name__})"
        else:
            if r["status"] == "warn":
                return off(f"{used} 이 지금 화면과 {r['max_mm']}mm 어긋남 → 측면을 다시 맞춰야 함")
            verified = r["status"] == "ok"
            used += f" · 마커 검사 {r['max_mm']}mm" if verified else " · 마커가 안 보여 확인 못 함"
    return SideCamera(model, H, size, used, verified)


# ---------------- 맞추기 ----------------
@dataclass(frozen=True)
class JointFit:
    fit: sp.PieceFit  # pose_mm 은 첫 카메라 위치, iou 는 카메라 평균, view_ious 는 카메라별
    xys: tuple[tuple[float, float], ...]  # 카메라별로 맞춘 위치


def _wrap(yaw: float, period: float) -> float:
    return (yaw + period / 2) % period - period / 2


def fit_shared_yaw(
    views: Sequence[tuple[np.ndarray, sp.CameraModel]],
    piece: str,
    cube_mm: float = vw.CUBE_MM,
    shapes: Mapping | None = None,
    step_deg: float = 6.0,
) -> list[JointFit]:
    """자세 · 각도는 모든 카메라가 같이, 위치는 카메라마다 따로. 자세마다 하나, 잘 맞는 순."""
    vs = [sp._View(m, c) for m, c in views]
    if not vs or not all(v.ok for v in vs):
        return []
    out = []
    for p in sp.resting_postures((shapes or sp.SHAPES)[piece]):

        def place(yaw, p=p):
            xys = [v.align(p, yaw, cube_mm) for v in vs]
            ious = [
                v.iou(v.render(p.cells, yaw, xy, cube_mm)) for v, xy in zip(vs, xys, strict=True)
            ]
            return float(np.mean(ious)), xys, ious

        grid = np.arange(0.0, p.period_deg, step_deg)
        scores = [place(y)[0] for y in grid]
        best = (-1.0, 0.0)
        for yaw in grid[np.argsort(scores)[::-1][:3]]:
            for step in (step_deg / 3, step_deg / 12):
                fine = np.arange(yaw - 3 * step, yaw + 3 * step + 1e-9, step)
                yaw = float(max(fine, key=lambda y: place(y)[0]))
            best = max(best, (place(yaw)[0], float(yaw)))
        score, xys, ious = place(best[1])
        xys = tuple((round(float(x), 2), round(float(y), 2)) for x, y in xys)
        ratio = np.mean(
            [
                v.mask.sum() / max(v.render(p.cells, best[1], xy, cube_mm).sum(), 1)
                for v, xy in zip(vs, xys, strict=True)
            ]
        )
        fit = sp.PieceFit(
            piece,
            p.index,
            p.cells,
            round(_wrap(best[1], p.period_deg), 2),
            (*xys[0], p.layers * cube_mm / 2),
            p.layers,
            round(score, 4),
            round(float(ratio), 3),
            tuple(round(float(i), 4) for i in ious),
        )
        out.append(JointFit(fit, xys))
    return sorted(out, key=lambda j: -j.fit.iou)


def margin(fits: Sequence[sp.PieceFit]) -> float:
    """1등과 2등 자세의 점수 차 (자세가 하나뿐이면 큰 값). fits 는 잘 맞는 순."""
    return fits[0].iou - fits[1].iou if len(fits) > 1 else 9.0


def need_side(top_fits: Sequence[sp.PieceFit], cfg: SideConfig = SideConfig()) -> str | None:
    """위 카메라 결과만으로 부족하면 그 이유, 충분하면 None. top_fits 는 잘 맞는 순."""
    best = top_fits[0]
    if best.iou < cfg.top_iou_poor or best.area_ratio < cfg.top_area_poor:
        return f"위에서 일부가 가린 것 같음 (겹침 {best.iou:.2f} · 넓이 비 {best.area_ratio:.2f})"
    want = cfg.face_margin if best.piece in FACE_PIECES else cfg.top_margin
    if margin(top_fits) < want:
        return f"위에서 눕는 면이 헷갈림 (점수 차 {margin(top_fits):.2f} < {want})"
    return None


@dataclass(frozen=True)
class Decision:
    """조각 하나를 두 카메라로 본 판단."""

    status: str  # "ok" 확인됨 · "top_only" 측면 도움 없음 · "unsure" 모름 · "conflict" 크게 다름
    source: str  # 답으로 쓴 것: "top" · "top+side" · "side"
    fit: sp.PieceFit | None  # 답 자세 (status 가 conflict 면 참고용)
    reason: str
    blocked: bool  # True 면 집지 말고 알림
    pos_diff_mm: float | None = None  # 같은 자세로 놓았을 때 위 · 측면 위치 차이
    xys: tuple[tuple[float, float], ...] = ()  # (위, 측면) 위치


def _side_ok(fits: Sequence[sp.PieceFit], cfg: SideConfig) -> bool:
    if not fits:
        return False
    lo, hi = cfg.side_area
    return fits[0].iou >= cfg.side_iou_min and lo <= fits[0].area_ratio <= hi


def _single(fits: Sequence[sp.PieceFit], source: str, why: str, cfg: SideConfig) -> Decision:
    """카메라 한 대의 답. 그 한 대로도 자세가 헷갈리면 모름 → 집지 않음."""
    if margin(fits) < cfg.top_margin:
        why = f"{why} · 한 대로는 자세가 헷갈림 (점수 차 {margin(fits):.2f})"
        return Decision("unsure", source, fits[0], why, True)
    return Decision("ok", source, fits[0], why, False)


def assist_piece(
    piece: str,
    top_mask: np.ndarray,
    top_cam: sp.CameraModel,
    side_mask: np.ndarray | None,
    side_cam: sp.CameraModel | None,
    *,
    top_fits: Sequence[sp.PieceFit] | None = None,
    height_mm: float | None = None,
    why: str | None = None,
    cfg: SideConfig = SideConfig(),
    cube_mm: float = vw.CUBE_MM,
    shapes: Mapping | None = None,
) -> Decision | None:
    """위 마스크 + 측면 마스크 → 자세 판단. 위 마스크로 아무것도 못 맞추면 None.

    height_mm: 위 깊이 카메라로 잰 조각 높이 (있으면 비슷한 자세 중 고른다, world_state 와 같음).
    """
    top_fits = list(
        top_fits or sp.fit_piece_image(top_mask, piece, top_cam, cube_mm, shapes, cfg.step_deg)
    )
    if not top_fits:
        return None
    why = why or need_side(top_fits, cfg) or "다시 확인"
    top_best = sp.choose_by_height(top_fits, height_mm)

    def no_help(text: str) -> Decision:
        unsure = need_side(top_fits, cfg) is not None and height_mm is None
        return Decision(
            "unsure" if unsure else "top_only",
            "top",
            top_best,
            f"{why} · {text}",
            unsure and cfg.block_unsure,
        )

    if side_mask is None or side_cam is None:
        return no_help("측면에서 이 조각이 안 보임")
    side_fits = sp.fit_piece_image(side_mask, piece, side_cam, cube_mm, shapes, cfg.step_deg)
    if not _side_ok(side_fits, cfg):
        return no_help("측면 실루엣이 잘 안 맞아 쓰지 않음")

    # 가림: 위 실루엣이 나쁘고, 측면 답으로 그려 본 위 모양의 일부만 보인다
    best = top_fits[0]
    if best.iou < cfg.top_iou_poor or best.area_ratio < cfg.top_area_poor:
        s = side_fits[0]
        seen = np.asarray(top_mask, bool)
        want = sp.render_mask(top_cam, s.cells, s.yaw_deg, s.pose_mm[:2], cube_mm, seen.shape)
        visible = seen.sum() / max(want.sum(), 1)
        cover = (seen & want).sum() / max(seen.sum(), 1)
        if visible < cfg.hidden_visible:
            if cover < cfg.hidden_cover:
                text = f"위에 보이는 부분이 측면이 본 자리와 다름 (겹침 {cover:.0%})"
                return Decision("conflict", "side", s, text, True)
            return _single(side_fits, "side", f"위에서 가려 측면으로 봄 ({visible:.0%} 보임)", cfg)

    joint = fit_shared_yaw(
        [(top_mask, top_cam), (side_mask, side_cam)], piece, cube_mm, shapes, cfg.step_deg
    )
    if not joint:
        return no_help("두 카메라를 같이 맞추지 못함")
    chosen = sp.choose_by_height([j.fit for j in joint], height_mm)
    j = next(j for j in joint if j.fit.posture == chosen.posture)
    diff = math.dist(*j.xys)

    def done(status: str, text: str, blocked: bool) -> Decision:
        return Decision(status, "top+side", chosen, text, blocked, round(diff, 1), j.xys)

    bad = []
    if diff > cfg.max_pos_diff_mm:
        bad.append(f"위치가 {diff:.0f}mm 다름 (한도 {cfg.max_pos_diff_mm:.0f})")
    side_best = side_fits[0]
    if (
        side_best.posture != best.posture
        and margin(top_fits) >= cfg.top_margin
        and margin(side_fits) >= cfg.top_margin
    ):
        bad.append(f"눕는 면이 다름 (위 {best.posture}번 · 측면 {side_best.posture}번)")
    for name, own, now in zip(
        ("위", "측면"), (top_best.iou, side_best.iou), chosen.view_ious, strict=True
    ):
        if own - now > cfg.max_iou_drop:
            bad.append(f"{name} 카메라 모양과 맞지 않음 (겹침 {own:.2f} → {now:.2f})")
    if bad:
        return done("conflict", f"위 · 측면이 크게 다름: {', '.join(bad)}", True)
    # 한 카메라라도 world_state 기준보다 안 맞으면 각도 · 위치를 모른다 (평균이 가리지 않게)
    if min(chosen.view_ious) < vw.FIT_IOU_MIN:
        low = " · ".join(f"{v:.2f}" for v in chosen.view_ious)
        return done("unsure", f"{why} · 모양이 안 맞는 카메라가 있음 (위 · 측면 {low})", True)
    gap = margin([x.fit for x in joint])
    if gap < cfg.unsure_margin and height_mm is None:
        return done("unsure", f"{why} · 두 카메라로도 헷갈림 (점수 차 {gap:.2f})", cfg.block_unsure)
    return done("ok", f"{why} · 측면까지 맞춰 확인", False)


# ---------------- World State 에 덧붙이기 ----------------
class RecordingSegmenter:
    """분할 함수를 감싸 마지막 검출을 남긴다 (build_world_state 는 마스크를 돌려주지 않아서)."""

    def __init__(self, segment: vw.Segmenter):
        self.segment = segment
        self.last: list[vw.Detection] = []

    def __call__(self, rgb: np.ndarray) -> list[vw.Detection]:
        self.last = []
        self.last = list(self.segment(rgb))
        return self.last


@dataclass(frozen=True)
class Assist:
    object_id: str
    piece: str
    slot_id: str | None  # 이번 화면의 자리 (3프레임 규칙 전)
    decision: Decision

    @property
    def message(self) -> str:
        """화면 · 음성 알림에 쓸 한 줄."""
        where = f"{self.slot_id} 칸 " if self.slot_id else ""
        tail = " → 집지 않아요. 조각을 확인해 주세요" if self.decision.blocked else ""
        return f"{where}{self.object_id}: {self.decision.reason}{tail}"


@dataclass
class Assisted:
    result: vw.VisionResult
    assists: list[Assist]

    @property
    def alerts(self) -> list[str]:
        return [a.message for a in self.assists if a.decision.blocked]


def _check_side_only(d: Decision, side: SideCamera) -> Decision:
    """측면 위치만 쓰는 답은 측면 보정이 마커로 확인됐을 때만 집게 한다."""
    if d.source != "side" or d.blocked or side.verified:
        return d
    text = f"{d.reason} · 측면 보정을 마커로 확인하지 못함"
    return replace(d, status="unsure", reason=text, blocked=True)


def _norm_cells(cells) -> list[tuple[int, int, int]]:
    low = [min(c[i] for c in cells) for i in range(3)]
    return sorted(tuple(int(round(c[i] - low[i])) for i in range(3)) for c in cells)


def _check_canonical(d: Decision, piece: str, shapes, cfg: SideConfig) -> Decision:
    """답 자세가 기본 자세가 아니면 집지 않게 (cfg.canonical_only)."""
    if not cfg.canonical_only or d.blocked or d.fit is None:
        return d
    cells = (shapes or sp.SHAPES).get(piece)
    if cells is None or _norm_cells(d.fit.cells) == _norm_cells(cells):
        return d
    text = f"{d.reason} · 기본 자세가 아님 ({d.fit.posture}번) — 앱은 기본 자세만 집음"
    return replace(d, status="unsure", reason=text, blocked=True)


def _top_canonical_only(res: vw.VisionResult, cfg: SideConfig) -> vw.VisionResult:
    """측면 화면 없이 위 카메라만으로 낸 결과에도 기본 자세 약속을 건다 (재검토 F1).

    측면 도움을 켰는데 측면 화면이 끊겨도 기본 자세가 아닌 조각은 집지 않게 한다.
    """
    if not cfg.canonical_only:
        return res
    world = copy.deepcopy(res.world)
    fits, notes = dict(res.fits), list(res.notes)
    for o in world["objects"]:
        fit = fits.get(o["id"])
        cells = sp.SHAPES.get(o["cls"])
        if fit is None or cells is None or _norm_cells(fit.cells) == _norm_cells(cells):
            continue
        o["yaw_deg"] = None
        fits.pop(o["id"])
        notes.append(f"{o['id']}: 기본 자세가 아님 ({fit.posture}번) — 집지 않음")
    return replace(res, world=world, fits=fits, notes=notes)


def _slot_of(xy, slots: Mapping) -> str | None:
    return vw.slot_of(xy, slots)


def _pair(objects, dets, H, cam) -> dict[str, int]:
    """위의 물건 ↔ 같은 종류 검출을 가까운 것부터 하나씩 짝짓는다. {물건 ID: 검출 번호}"""
    cand = []
    for o in objects:
        for i, (raw, _, mask) in enumerate(dets):
            if vw._cls(raw) != o["cls"]:
                continue
            p = ground_point(H, cam, mask, o["pose_mm"][2])
            if p is not None:
                cand.append((math.dist(p, o["pose_mm"][:2]), o["id"], i))
    out: dict[str, int] = {}
    for _, oid, i in sorted(cand):
        if oid not in out and i not in out.values():
            out[oid] = i
    return out


def _on_mat(xy) -> bool:
    xs = [c[0] for c in vw.D16_GRID.values()]
    ys = [c[1] for c in vw.D16_GRID.values()]
    return min(xs) <= xy[0] <= max(xs) and min(ys) <= xy[1] <= max(ys)


def _same(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    union = (a | b).sum()
    return bool(union) and (a & b).sum() >= SAME_MASK_IOU * union


def _cached(cache: dict | None, key, masks, extra, make):
    """마스크가 안 바뀌었으면 앞 계산을 다시 쓴다. 기준 마스크는 계산할 때 것 (조금씩 밀림 방지)."""
    if cache is None:
        return make()
    old = cache.get(key)
    if old and old[1] == extra and all(_same(a, b) for a, b in zip(old[0], masks, strict=True)):
        return old[2]
    value = make()
    cache[key] = ([None if m is None else np.array(m, bool) for m in masks], extra, value)
    return value


def _fill_slots(
    world: dict,
    notes: list[str],
    slot_filter: vw.SlotFilter | None,
    unknown: Iterable[str] = (),
) -> None:
    """build_world_state 의 칸 배정 · 3프레임 규칙을 측면을 반영한 물건으로 다시 한다.

    unknown: 위에서 정체 모를 물건이 보인 칸 (VisionResult.unknown). 조각이 없으면 '모름' 으로 둔다.
    """
    slots = world["slots"]
    raw, _ = vw.assign_slots(world["objects"], slots)  # 위에서 본 것이 앞, 측면만 본 것이 뒤
    counted = list(slots) if world["valid"] else []
    closed = vw.close_unknown(slots, unknown, world["objects"], slot_filter, counted)
    unsettled = vw.clearing(closed, unknown, counted)
    raw = {sid: oid for sid, oid in raw.items() if sid not in closed}
    if slot_filter is None:
        occupied = raw
    elif not world["valid"]:
        occupied = {sid: slot_filter.stable.get(sid) for sid in raw}
    else:
        occupied = slot_filter.update(raw)
        pending = [sid for sid in raw if occupied[sid] != raw[sid]]
        if pending:
            world["valid"] = False
            unsettled |= set(pending)
            notes.append(f"칸 상태 바뀌는 중 {pending} (3프레임 규칙) → 확정될 때까지 valid=False")
    if world.get("trusted_arms") is not None:
        world["unsettled_slots"] = [sid for sid in slots if sid in unsettled]
    for sid, oid in occupied.items():
        slots[sid]["occupied_by"] = oid
    where = {oid: sid for sid, oid in occupied.items() if oid}
    for o in world["objects"]:
        o["slot_id"] = where.get(o["id"])
    for sid, name in closed.items():
        slots[sid]["occupied_by"] = name


def apply(
    result: vw.VisionResult,
    *,
    top_dets: Sequence[vw.Detection],
    top_H,
    side: SideCamera,
    side_rgb: np.ndarray | None = None,
    side_segment: vw.Segmenter | None = None,
    side_time: float | None = None,
    targets: Iterable[str] | None = None,
    always: bool = False,
    always_for: Iterable[str] = (),
    only_for: bool = False,
    find_hidden: bool = True,
    depth_mm: np.ndarray | None = None,
    empty_depth_mm: np.ndarray | None = None,
    slot_filter: vw.SlotFilter | None = None,
    cache: dict | None = None,
    cfg: SideConfig = SideConfig(),
    cube_mm: float = vw.CUBE_MM,
    shapes: Mapping | None = None,
) -> Assisted:
    """build_world_state 결과에 측면 카메라를 보태 새 결과를 만든다 (받은 것은 안 바꿈).

    result 는 slot_filter 없이 만든 것이어야 한다. 3프레임 규칙은 여기 slot_filter 로 한다.
    top_dets: 그 결과를 만든 검출 (RecordingSegmenter.last).
    side_segment: 측면 rgb → 검출. 안 주면 world_state.default_segmenter() (팀 모델).
    side_time: 측면 화면을 받은 시각. 위 화면(world timestamp)과 max_skew_s 넘게 다르면 안 씀.
    targets: 볼 물건 ID · 칸 ID. 안 주면 모든 물건 (조각마다 위 다시 맞추기 0.5~1.5초가 든다).
    always: 헷갈리지 않아도 측면으로 위치 · 칸 · 방향을 확인한다 (집기 직전).
    always_for: always 가 아니어도 헷갈리지 않을 때까지 확인할 조각 종류 · 물건 ID (곧 집을 조각).
    only_for: True 면 always_for 밖의 조각은 측면으로 보지 않는다. 위에서 헷갈리면 측면 계산 없이
        각도를 모름(집지 않음)으로 두고, 곧 집을 차례가 되면 그때 측면으로 본다 (12/16).
    find_hidden: 위에 없는 조각을 측면에서 찾아 더한다.
    cache: 연속 프레임에 같은 dict 를 넘기면 마스크가 안 바뀐 조각은 다시 맞추지 않는다.
        카메라를 다시 맞추거나 cfg 를 바꾸면 새 dict 를 넘긴다.
    """
    world = copy.deepcopy(result.world)
    fits = dict(result.fits)
    notes = list(result.notes)
    assists: list[Assist] = []

    def finish() -> Assisted:
        _fill_slots(world, notes, slot_filter, result.unknown)
        alerts = [a.message for a in assists if a.decision.blocked]
        out = replace(result, world=world, fits=fits, notes=alerts + notes)
        return Assisted(out, assists)

    if not world["valid"]:  # 못 믿는 화면은 계산하지 않는다
        return finish()
    skew = None if side_time is None else abs(side_time - world["timestamp"])
    usable = side.model is not None and side_rgb is not None
    if usable and (side_rgb.shape[1], side_rgb.shape[0]) != side.image_size:
        usable = False
        notes.append("측면 사진 크기가 보정과 달라 쓰지 않음")
    if usable and skew is not None and skew > cfg.max_skew_s:
        usable = False
        notes.append(f"측면 화면 시각이 위와 {skew:.1f}초 달라 쓰지 않음")
    if side.model is None:
        notes.append(f"측면 도움 없음: {side.note}")
    elif side_rgb is None:
        notes.append("측면 도움 없음: 측면 사진 없음")

    objects = list(world["objects"])
    accepted = {id(m) for m in result.masks.values()}  # 버린 검출은 짝짓지 않는다
    good = [d for d in top_dets if id(d[2]) in accepted]
    top_cam = None
    if good:
        shape = np.asarray(good[0][2]).shape
        top_cam, bad = vw._camera(top_H, (shape[1], shape[0]))
        if top_cam is None:
            notes.append(f"측면 도움 없음: {bad}")
            return finish()

    side_dets: list[vw.Detection] | None = None

    def look_side() -> list[vw.Detection]:
        nonlocal side_dets
        if side_dets is None:
            side_dets = []
            if usable:
                try:
                    run = side_segment or vw.default_segmenter()
                    side_dets = [d for d in run(side_rgb) if d[1] >= vw.MIN_CONFIDENCE]
                except Exception as e:  # 측면이 안 돼도 위 카메라 결과는 그대로 쓴다
                    notes.append(f"측면 조각 분할 실패: {type(e).__name__}: {e}")
        return side_dets

    top_pair = _pair(objects, good, top_H, top_cam) if good else {}
    wanted = None if targets is None else set(targets)
    check = set(always_for)
    side_pair: dict[str, int] | None = None

    for o in objects:
        oid, piece = o["id"], o["cls"]
        if wanted is not None and not wanted & {oid, o["slot_id"]}:
            continue
        if oid not in top_pair:
            continue
        mask = good[top_pair[oid]][2]
        top_fits = _cached(
            cache,
            ("top", oid),
            [mask],
            piece,
            lambda m=mask, c=piece: sp.fit_piece_image(
                m, c, top_cam, cube_mm, shapes, cfg.step_deg
            ),
        )
        if not top_fits:
            continue
        why = need_side(top_fits, cfg)
        mine = bool(check & {oid, piece})
        if why is None and not always and not mine:
            continue
        if only_for and not mine:  # 위에서 헷갈림 — 곧 집을 차례에 측면으로 본다
            o["yaw_deg"] = None
            fits.pop(oid, None)
            notes.append(f"{oid}: {why} · 곧 집을 차례에 측면으로 확인")
            continue
        side_mask = None
        found = look_side()
        if found and side_pair is None:
            side_pair = _pair(objects, found, side.H, side.model)
        if side_pair and oid in side_pair:
            side_mask = found[side_pair[oid]][2]
        height = None
        if depth_mm is not None and empty_depth_mm is not None:
            height = sp.depth_height_mm(depth_mm, empty_depth_mm, mask)
        how = dict(
            top_fits=top_fits,
            height_mm=height,
            why=why or "집기 전 확인",
            cfg=cfg,
            cube_mm=cube_mm,
            shapes=shapes,
        )
        d = _cached(
            cache,
            ("both", oid),
            [mask, side_mask],
            (piece, why is None, None if height is None else round(height / 10)),
            lambda m=mask, s=side_mask, c=piece, kw=how: assist_piece(
                c, m, top_cam, s, side.model, **kw
            ),
        )
        if d is None:
            continue
        d = _check_canonical(_check_side_only(d, side), piece, shapes, cfg)
        # 측면이 같은 자리에서 다른 종류를 본다 (같은 종류는 어디에도 없을 때)
        if side_mask is None:
            for raw, _, m in found:
                p = ground_point(side.H, side.model, m, o["pose_mm"][2])
                other = vw._cls(raw)
                if (
                    other != piece
                    and p is not None
                    and math.dist(p, o["pose_mm"][:2]) < cfg.max_pos_diff_mm
                    and not any(x["cls"] == other for x in objects)
                ):
                    text = f"종류가 다름: 위 {piece} · 측면 {other}"
                    d = replace(d, status="conflict", reason=text, blocked=True)
                    break
        # 두 카메라 위치가 서로 다른 칸이면 칸을 모르는 것
        if len(d.xys) == 2 and not d.blocked:
            a, b = (_slot_of(xy, world["slots"]) for xy in d.xys)
            if a and b and a != b:
                text = f"칸이 다름: 위 {a} · 측면 {b}"
                d = replace(d, status="conflict", reason=text, blocked=True)
        if d.blocked:
            o["yaw_deg"] = None
            fits.pop(oid, None)
        elif d.source != "top" and d.fit is not None:
            o["pose_mm"] = [float(v) for v in d.fit.pose_mm]
            o["yaw_deg"] = d.fit.yaw_deg
            fits[oid] = d.fit
        assists.append(Assist(oid, piece, _slot_of(o["pose_mm"], world["slots"]), d))

    if find_hidden and usable:
        found = look_side()
        if side_pair is None:
            side_pair = _pair(objects, found, side.H, side.model)
        used = set(side_pair.values())
        seen_cls = {o["cls"] for o in objects} | set(result.ask)
        for i, (raw, score, mask) in enumerate(found):
            piece = vw._cls(raw)
            if i in used or piece in seen_cls or piece not in (shapes or sp.SHAPES):
                continue
            side_fits = _cached(
                cache,
                ("hidden", piece),
                [mask],
                None,
                lambda m=mask, c=piece: sp.fit_piece_image(
                    m, c, side.model, cube_mm, shapes, cfg.step_deg
                ),
            )
            if not _side_ok(side_fits, cfg) or not _on_mat(side_fits[0].pose_mm):
                continue
            xy = side_fits[0].pose_mm[:2]
            if any(math.dist(xy, o["pose_mm"][:2]) < cfg.max_pos_diff_mm for o in objects):
                continue  # 위에서 본 다른 종류와 같은 자리 → 새 조각으로 더하지 않음
            d = _check_side_only(
                _single(side_fits, "side", "위에서 안 보여 측면으로만 찾음", cfg), side
            )
            d = _check_canonical(d, piece, shapes, cfg)
            taken = {o["id"] for o in world["objects"]}
            oid = next(f"{piece}_{n}" for n in range(len(taken) + 1) if f"{piece}_{n}" not in taken)
            world["objects"].append(
                {
                    "id": oid,
                    "cls": piece,
                    "confidence": round(float(score), 3),
                    "pose_mm": [float(v) for v in d.fit.pose_mm],
                    "yaw_deg": None if d.blocked else d.fit.yaw_deg,
                    "slot_id": None,
                }
            )
            if not d.blocked:
                fits[oid] = d.fit
            assists.append(Assist(oid, piece, _slot_of(xy, world["slots"]), d))
    return finish()


# ---------------- 앱 연결 ----------------
class SideBuilder:
    """작업대 보기의 한 장 계산: 위 카메라 결과 → 측면 도움 (설정 camera_assist.side 일 때만).

    side_frame: () → (측면 rgb | None, 받은 시각 | None).
    측면 화면이 없으면 위 카메라만으로 지금과 똑같이 계산하고 이유 한 줄만 보탠다.
    """

    def __init__(
        self,
        side_frame: Callable[[], tuple],
        *,
        cfg: SideConfig = SideConfig(),
        load_camera: Callable[..., SideCamera] = load_side_camera,
        targets: Callable[[], Iterable[str] | None] | None = None,
    ):
        self.side_frame, self.cfg, self.load_camera = side_frame, cfg, load_camera
        # () → 곧 집을 조각 (None 이면 모든 조각). 조립 중에는 이 조각만 측면으로 다시 맞추고,
        # 나머지는 위에서 헷갈리면 집지 않음으로 둔다 — 모두 맞추면 한 장에 4초 넘게 걸린다
        # (12/16 실측 4.3초, 작업대 7개 중 5개가 위에서 헷갈림)
        self.targets = targets
        self.reset()

    def reset(self) -> None:
        """카메라를 다시 맞췄다: 앞 계산을 버린다."""
        self.cache: dict = {}
        self._H: np.ndarray | None = None

    def __call__(
        self,
        rgb: np.ndarray,
        *,
        H,
        slots,
        image_size,
        segment: vw.Segmenter,
        slot_filter: vw.SlotFilter | None,
        timestamp: float,
        sides: vw.ArmSides | None = None,
        moving_arms: Iterable[str] = (),
    ) -> vw.VisionResult:
        # 위 분할보다 먼저 읽는다: 분할하는 동안 두 화면의 시각 차이가 벌어지지 않게
        side_rgb, side_time = self.side_frame()
        moving_arms = set(moving_arms)
        top = dict(
            H=H,
            slots=slots,
            image_size=image_size,
            timestamp=timestamp,
            sides=sides,
            moving_arms=moving_arms,
            trust_flat=False,  # 여기서는 자세를 두 카메라로 확인하고 기본 자세가 아니면 막는다
        )
        if side_rgb is None or moving_arms:  # 움직이는 팔은 측면에서 반대쪽까지 가릴 수 있다
            res = vw.build_world_state(
                rgb, segment=segment, slot_filter=slot_filter, side_off=bool(moving_arms), **top
            )
            note = "측면 도움 없음: " + (
                "팔이 움직이는 중" if moving_arms else "측면 카메라 화면 없음 (연결 확인)"
            )
            return _top_canonical_only(replace(res, notes=[*res.notes, note]), self.cfg)
        rec = RecordingSegmenter(segment)
        pairs = slot_filter.pairs if slot_filter is not None else None
        # 3프레임 규칙은 apply 에서
        sights = slot_filter.sights if slot_filter is not None else None
        res = vw.build_world_state(rgb, segment=rec, pairs=pairs, sights=sights, **top)
        try:
            side = self.load_camera(side_rgb=side_rgb)
        except Exception as e:  # 측면 보정 파일이 망가져도 위 카메라로는 계속 본다
            side = SideCamera(None, None, None, f"측면 보정을 못 읽음: {type(e).__name__}: {e}")
        if side.H is not None:
            if self._H is not None and not np.allclose(self._H, side.H):
                self.cache = {}  # 다른 보정으로 맞춘 결과는 쓰지 않는다
            self._H = np.array(side.H, float)
        try:
            want = None if self.targets is None else self.targets()
        except Exception:  # 고를 조각을 몰라도 계산은 한다 — 모든 조각을 본다
            want = None
        out = apply(
            res,
            top_dets=rec.last,
            top_H=H,
            side=side,
            side_rgb=side_rgb,
            side_segment=segment,
            side_time=side_time,
            slot_filter=slot_filter,
            cache=self.cache,
            # 칸 · 방향까지 늘 다시 확인 (헷갈릴 때만 보면 놓치는 경우가 있었다). 곧 집을 조각을
            # 알면 그 조각만 늘 확인하고, 나머지는 위에서 헷갈릴 때만 본다 (12/16)
            always=want is None,
            always_for=() if want is None else want,
            only_for=want is not None,
            cfg=self.cfg,
        ).result
        # 측면으로 안 본 조각에도 기본 자세 약속을 건다 (본 조각은 apply 가 이미 걸었다)
        return _top_canonical_only(out, self.cfg)
