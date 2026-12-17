"""손목 맞추기를 앱의 집기에 끼우기 (#183): 팔 · 조각에 맞는 `WristAligner` 를 만든다.

⚠ 실물 팔 · 손목 카메라로 돌린 적 없다. 기본은 꺼져 있다 (camera_assist.wrist_align).

band_handover.BandHandover(aligner=factory(...)) 가 집을 때마다 부른다. 돌려주는 값:
  None         그 팔 (또는 그 팔 · 조각) 은 맞추기를 끔 → 지금 방식
  글 (이유)    맞추기를 못 씀 (정답 세트 · 손목 화면 · 모델 없음) → 위 카메라 값으로 집음
  WristAligner 맞춘 뒤 집음
잡힘 네모 (config/calibration/wrist_held.yaml) 가 없는 팔 · 조각은 맞추기까지만 하고
집기 전에 멈춘다 (설계 12/07 리뷰 ①).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np

from app.skills import grasp
from app.skills import wrist_grasp as wg
from app.vision import soma_pose as sp
from app.vision import wrist_align as wa
from app.vision import wrist_ref as wr

# 팔 → 손목 카메라 자리 (config/devices.yaml cameras: left = 팔 1, right = 팔 2)
CAMERA_SLOT = {"follower_1": "left", "follower_2": "right"}
HELD_PATH = wr.ROOT / "config" / "calibration" / "wrist_held.yaml"
PHOTO_DIR = wr.ROOT / "logs" / "wrist_align"  # 맞추기가 멈춘 시도의 손목 사진 (12/15)
# 팔마다 손목 회전 중심 어긋남 d (매트 mm, AlignConfig.rot_offset_mm). 12/15 팔 2 V 를 정답 자리에
# 0 · 45 · 90 · −90° 로 놓고 잼 (spikes/wrist_view_error.py): 어긋남 = (R(θ) − I) d + c,
# d = (−13.0, 12.6), c = (−1.2, −0.7), 네 점 모두 1.0mm 안. 팔 1 은 아직 안 잼 → (0, 0).
HELD_BY = "grip"  # 앱의 잡힘 판정: 집게 위치 + 부하 (12/15 사용자 결정, wrist_grasp.AlignConfig)
# 앱의 멈춤 확인: 0.4초 떨어진 두 관절 값이 0.15° 안 (최대 2.5초). 서보 I 항 (devices.yaml pid
# [32, 2, 32]) 으로 작은 이동 뒤 1초쯤 천천히 더 가는 것을 끝까지 기다린다 (12/15 측정 최대 1°/s
# → 0.4초면 0.4° 로 걸림). 사진이 움직이는 중에 찍히면 고칠 양이 틀어진다
SETTLE = {"settle_window_s": 0.4, "settle_tol_deg": 0.15, "settle_max_s": 2.5}
# 앱의 맞추기 값 (12/16 사용자): 첫 시도는 손목 없이 위 · 측면 값으로 바로 집고, 집게 부하가 없으면
# 그때 손목으로 고친다. 3mm 안이면 더 고치지 않고 내려간다 (1mm 는 다 맞았는데도 자꾸 고쳤다).
# 시간 상한 · 손목 사진 손 정지는 없고, 맞추기가 막히면 팔을 세우지 않고 그 조각 실패로 끝낸다
# (조립이 그 조각을 미루고 계속). 정지는 Pico 가 맡는다
APP_ALIGN = {
    "stop_mm": 3.0,
    "plain_first": True,
    "timeout_s": None,
    "hand_max": None,
    "keep_going": True,
}
VIEW_ROT_OFFSET_MM: dict[str, tuple[float, float]] = {"follower_2": (-13.0, 12.6)}


def load_held(
    arm_id: str, path: Path = HELD_PATH, piece: str | None = None
) -> wa.WristCalib | None:
    """그 팔 · 조각의 잡힘 확인 네모 · 문턱. 없으면 None, 값이 틀리면 ValueError.

    파일 모양 (spikes/wrist_held_box.py 가 씀):
    `follower_1: {soma_l: {held_box_px: [x0, y0, x1, y1], held_min_frac: 0.3}}`
    조각 이름 없이 팔 아래 바로 적은 값은 그 팔의 모든 조각에 쓴다 (조각 값이 있으면 그것이 먼저).
    """
    import yaml

    if not Path(path).exists():
        return None
    got = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get(arm_id)
    if not got:
        return None
    if piece in got:
        got = got[piece] or {}
    elif "held_box_px" not in got:
        return None  # 다른 조각 값만 있다 → 이 조각은 집기 전에 멈춘다
    box = got.get("held_box_px")
    if not (
        isinstance(box, list)
        and len(box) == 4
        and all(isinstance(v, int) and v >= 0 for v in box)
        and box[0] < box[2]
        and box[1] < box[3]
    ):
        raise ValueError(f"{path}: {arm_id}.held_box_px 는 [x0, y0, x1, y1] 이어야 합니다: {box!r}")
    frac = float(got.get("held_min_frac", wa.WristCalib.held_min_frac))
    if not 0.0 < frac <= 1.0:
        raise ValueError(f"{path}: {arm_id}.held_min_frac 는 0~1 이어야 합니다: {frac}")
    # H 는 잡힘 확인에 쓰지 않는다
    return wa.WristCalib(H=np.eye(3), held_box_px=tuple(box), held_min_frac=frac)


def posture_index(piece: str, cells: Sequence) -> int | None:
    """칸 모양 → 바닥 자세 번호 (soma_pose.resting_postures). 목록에 없으면 None."""
    if piece not in grasp.SHAPES:
        return None

    def norm(cs):
        low = [min(c[i] for c in cs) for i in range(3)]
        return sorted(tuple(int(round(c[i] - low[i])) for i in range(3)) for c in cs)

    want = norm(cells)
    postures = sp.resting_postures(grasp.SHAPES[piece])
    return next((i for i, p in enumerate(postures) if norm(p.cells) == want), None)


def _yaw_checked(path: Path) -> bool:
    """이 세트가 쓰는 J 파일이 돌림 확인을 지났나 (한 파일 세트는 False)."""
    import json

    with np.load(path) as d:
        name = json.loads(str(d["meta"])).get("j_name")
    return bool(name) and wr.load_j(path.parent / f"{name}.npz")["yaw_checked"]


def _model_segment() -> Callable:
    model = wr.seg_model()
    return lambda rgb, piece: wr.wrist_mask(rgb, piece, model)


def _model_pieces() -> Callable:
    """손목 사진 → 보이는 모든 조각 마스크를 합친 것 (손 검사에서 뺄 자리)."""
    model = wr.seg_model()

    def pieces(rgb):
        out = None
        for _, _, m in wr.all_masks(rgb, model):
            out = m if out is None else (out | m)
        return out

    return pieces


def factory(
    arms_on: Sequence[str],
    cams,
    *,
    ref_dir: Path = wr.REF_DIR,
    held_path: Path = HELD_PATH,
    load_segment: Callable[[], Callable] = _model_segment,
    # 손 검사에서 뺄 조각 자리: () → (rgb → 모든 조각 마스크). None 이면 집을 조각만 뺀다 (예전).
    # 12/15: 옆 칸 빨간 V · 노란 T 가 살색으로 잡혀 손 없이 "손이 보임 2.7%" → 모든 조각을 빼면 0.9%
    load_pieces: Callable[[], Callable] | None = None,
    hand_fraction: Callable = wr.hand_fraction,
    config: wg.AlignConfig | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    photo_dir: Path | None = None,
) -> Callable:
    """arms_on: 맞추기를 켠 "팔" 또는 "팔:조각" (config_v2.wrist_align_arms).

    cams: snapshot(자리) → (rgb, 찍힌 시각).

    load_segment() → segment(rgb, 조각) (모델은 처음 쓸 때 한 번 읽는다).
    """
    on = frozenset(arms_on)
    loaded: dict = {}

    def make(arm_id, arm, obj, cells, *, setup, kin, danger=None, cancelled=None):
        if arm_id not in on and f"{arm_id}:{obj.cls}" not in on:
            return None
        cam = CAMERA_SLOT.get(arm_id)
        if cam is None:
            return f"{arm_id} 의 손목 카메라 자리를 모름"
        index = posture_index(obj.cls, cells)
        if index is None:
            return f"{obj.cls} 의 바닥 자세 번호를 모름"
        try:
            path = wr.find_ref(arm_id, obj.cls, index, ref_dir)
            if path is None:
                return f"정답 세트 없음 ({arm_id} {obj.cls} 자세 {index})"
            rs = wr.load_ref(path)
            yaw_checked = _yaw_checked(path)
            held = load_held(arm_id, held_path, obj.cls)
            if "segment" not in loaded:
                loaded["segment"] = load_segment()
            if load_pieces is not None and "pieces" not in loaded:
                loaded["pieces"] = load_pieces()
        except Exception as e:  # 파일이 깨짐 · 값이 틀림 · 모델 없음
            return f"손목 맞추기 준비 실패: {type(e).__name__}: {e}"
        if cams.snapshot(cam)[0] is None:
            return "손목 카메라 화면 없음 (연결 확인)"
        run = loaded["segment"]
        last: list = [None, None]  # 같은 사진은 한 번만 분할

        def segment(rgb):
            if last[0] is not rgb:
                last[0], last[1] = rgb, run(rgb, obj.cls)
            return last[1]

        def hand_skip(rgb):
            """손 검사에서 뺄 자리: 집을 조각 + (켜져 있으면) 보이는 다른 조각들."""
            m = segment(rgb)
            others = loaded.get("pieces")
            if others is None:
                return m
            o = others(rgb)
            if o is None:
                return m
            return o if m is None else (np.asarray(m, bool) | np.asarray(o, bool))

        def pick_ref(_arm_id, o):
            foot = wr.cell_centers(cells, o.yaw_deg, o.pose_mm[:2])
            return wg.ref_pick(rs, o.cls, index, foot, yaw_checked)

        return wg.WristAligner(
            arm,
            arm_id,
            setup=setup,
            solve=kin.solve,
            tip=kin.tip,
            cams=cams,
            cam_name=cam,
            segment=segment,
            hand_frac=lambda rgb: hand_fraction(rgb, hand_skip(rgb)),
            pick_ref=pick_ref,
            held_calib=held,
            danger=danger,
            cancelled=cancelled,
            config=replace(
                config or wg.AlignConfig(**APP_ALIGN),  # 시험이 config 를 주면 그 값 그대로
                rot_offset_mm=VIEW_ROT_OFFSET_MM.get(arm_id, (0.0, 0.0)),
                held_by=HELD_BY,
                **SETTLE,
            ),
            clock=clock,
            sleep=sleep,
            photo_dir=photo_dir,
        )

    return make
