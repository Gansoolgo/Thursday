"""측면 화면을 모아 두고 받는 손의 높이 · 그대로 있는지를 묻는 묶음 (결정 20 · 22).

아직 어디에도 연결하지 않았다 (기본 꺼짐). 계산은 hand_height.py 가 한다.

    watch = SideHandWatcher()
    watch.feed(side_rgb, side_t, side_depth, hands)                  # 측면 스레드, 새 화면마다
    got = watch.height(top_cam, hand["mask"], hand["palm"], top_t)   # 놓는 높이
    watch.hold(top_cam, hand["mask"], hand["palm"], top_t, away_mm)  # 위에서 손이 보이는 동안
    if watch.still(time.time()).ok is True: ...                      # 가려진 뒤: True 만 놓는다

- 손바닥 모델(hand3)이 측면 화면의 손을 잘 찾는지는 재지 않았다 (위 카메라 사진으로만 학습).
- 시각은 모두 같은 시계 (time.time, hub.frame_time 과 같음).
- feed 는 한 스레드에서만 부른다. 나머지는 다른 스레드에서 불러도 된다.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np

from app.vision import hand_height as hh
from app.vision import side_assist as sa
from app.vision import soma_pose as sp
from app.vision.palm import HAND_KINDS, PalmFinder

# 아래 숫자는 모두 시작값이다 (실물로 확인하지 않음)
KEEP_S = 1.5  # 측면 화면을 모아 두는 시간 (위 카메라 화면과 시각이 맞는 것을 고르려고)
CHECK_S = 1.0  # 측면 보정을 이만큼마다 다시 읽고 마커로 확인한다
VERIFY_KEEP_S = 60.0  # 마커가 가려진 동안 앞의 확인을 믿는 시간 (건네는 동안 팔 · 손이 가린다)
HOLD_MAX_S = 10.0  # 저장한 손 윤곽을 쓰는 시간


@dataclass(frozen=True)
class _Frame:
    t: float
    masks: tuple[np.ndarray, ...]
    depth_mm: np.ndarray | None
    side: sa.SideCamera


@dataclass(frozen=True)
class _Held:
    t: float  # 측면 화면의 시각
    mask: np.ndarray
    depth_mm: np.ndarray | None
    palm_xyz: tuple[float, float, float]
    away_mm: float


def _same_calib(a: sa.SideCamera | None, b: sa.SideCamera | None) -> bool:
    if a is None or b is None or a.H is None or b.H is None:
        return False
    return np.allclose(a.H, b.H)


class SideHandWatcher:
    """find: 측면 사진 → 손 목록 (palm.default_palm_finder(cache_tag=...)). feed 에 hands 를 주면
    쓰지 않는다."""

    def __init__(
        self,
        find: PalmFinder | None = None,
        *,
        load_camera: Callable[..., sa.SideCamera] = sa.load_side_camera,
    ):
        self.find, self.load_camera = find, load_camera
        self._lock = threading.Lock()
        self._gen = 0
        self._clear()

    def _clear(self) -> None:
        self._frames: deque[_Frame] = deque()
        self._held: _Held | None = None
        self._side: sa.SideCamera | None = None
        self._checked_t = self._verified_t = float("-inf")
        self._why = "측면 화면을 아직 못 받음"

    def reset(self) -> None:
        """받을 사람 · 카메라 보정이 바뀌었거나 건네기가 끝났다: 모아 둔 것을 모두 버린다."""
        with self._lock:
            self._gen += 1
            self._clear()

    # ---------- 측면 스레드 ----------
    def feed(
        self,
        rgb: np.ndarray,
        t: float,
        depth_mm: np.ndarray | None = None,
        hands: list[dict] | None = None,
    ) -> None:
        """새 측면 화면 한 장. 손 찾기가 실패한 화면은 '손 없음'이 아니라 안 본 것으로 둔다."""
        with self._lock:
            gen = self._gen
            if self._frames and t <= self._frames[-1].t:
                return
        side = self._camera(rgb, t, gen)
        why = None
        if hands is None:
            try:
                if self.find is None:
                    raise ValueError("손 찾는 모델이 없음")
                hands = self.find(rgb)
            except Exception as e:  # 모델이 깨져도 부르는 쪽은 계속 — 여기서는 '모름'이 된다
                why = f"측면 손 찾기 실패: {type(e).__name__}: {e}"
        with self._lock:
            if gen != self._gen:
                return  # 보는 동안 reset — 옛 화면이다
            if why is not None:
                self._why = why
                return
            masks = tuple(np.asarray(h["mask"], bool) for h in hands if h["kind"] in HAND_KINDS)
            self._frames.append(_Frame(float(t), masks, depth_mm, side))
            while self._frames[0].t < t - KEEP_S:
                self._frames.popleft()

    def _camera(self, rgb, t: float, gen: int) -> sa.SideCamera:
        """측면 보정. 마커가 가려졌을 때만 앞의 확인을 이어 쓴다 (어긋남이 보이면 바로 안 쓴다)."""
        with self._lock:
            old, checked, verified = self._side, self._checked_t, self._verified_t
        if old is not None and t - checked < CHECK_S:
            return old
        try:
            side = self.load_camera(side_rgb=rgb)
        except Exception as e:  # 보정 파일이 망가져도 '모름'으로 계속
            side = sa.SideCamera(None, None, None, f"측면 보정을 못 읽음: {type(e).__name__}: {e}")
        same = _same_calib(old, side)
        if side.verified:
            verified = t
        elif not same:
            verified = float("-inf")
        elif t - verified <= VERIFY_KEEP_S:
            side = replace(side, verified=True, note=f"{side.note} · {t - verified:.0f}초 전 확인")
        with self._lock:
            if gen == self._gen:
                if not same:
                    self._frames.clear()  # 다른 보정으로 본 화면과 섞지 않는다
                    self._held = None
                self._side, self._checked_t, self._verified_t = side, t, verified
        return side

    # ---------- 묻는 쪽 ----------
    def _near(self, t: float) -> tuple[_Frame | None, str]:
        with self._lock:
            return min(self._frames, key=lambda f: abs(f.t - t), default=None), self._why

    def height(
        self,
        top_cam: sp.CameraModel,
        top_mask: np.ndarray,
        palm_px: tuple[float, float],
        top_t: float,
        depth_mm: np.ndarray | None = None,
        empty_mm: np.ndarray | None = None,
    ) -> hh.HandHeight:
        """결정 20. depth_mm · empty_mm: 위 카메라 깊이 (측면으로 못 쟀을 때 쓴다)."""
        f, why = self._near(top_t)
        if f is None:
            f = _Frame(top_t, (), None, sa.SideCamera(None, None, None, why))
        return hh.hand_height(
            top_cam, top_mask, palm_px, f.side, f.masks, top_t - f.t, depth_mm, empty_mm
        )

    def hold(
        self,
        top_cam: sp.CameraModel,
        top_mask: np.ndarray,
        palm_px: tuple[float, float],
        top_t: float,
        away_mm: float,
    ) -> str | None:
        """위에서 손이 보이는 동안 화면마다: 그 손의 측면 윤곽을 저장한다. 못 하면 이유.

        away_mm: 그 화면에서 손바닥이 놓을 곳과 떨어진 거리. 못 저장해도 앞에 저장한 것은 남는다
        (움직인 거리는 저장한 순간부터 재므로 그대로 맞다).
        """
        if not 0 <= away_mm < float("inf"):
            return f"놓을 곳과의 거리가 이상함 ({away_mm})"
        with self._lock:
            gen = self._gen
        f, why = self._near(top_t)
        if f is None:
            return why
        got = hh.side_height(top_cam, top_mask, f.side, f.masks, top_t - f.t)
        if got.hand is None:
            return got.why
        xyz = tuple(float(v) for v in top_cam.ray_to_plane(palm_px, got.z_mm))
        held = _Held(f.t, f.masks[got.hand], f.depth_mm, xyz, float(away_mm))
        with self._lock:
            if gen != self._gen or not _same_calib(self._side, f.side):
                return "재는 동안 측면 보정이 바뀜"
            self._held = held
        return None

    def still(self, now_t: float, near_mm: float = hh.NEAR_MM) -> hh.HandStill:
        """결정 22: 위에서 가려진 손이 저장한 자리에 그대로 있나. ok 가 True 일 때만 놓는다.

        손은 저장한 순간 이미 놓을 곳에서 away_mm 떨어져 있었으므로 near_mm 에서 그만큼 뺀다.
        """
        with self._lock:
            held, f, why = self._held, (self._frames[-1] if self._frames else None), self._why
        if held is None:
            return hh.HandStill(None, None, "가려지기 전 측면 손 윤곽이 없음")
        if f is None:
            return hh.HandStill(None, None, why)
        if not 0 <= now_t - held.t <= HOLD_MAX_S:
            return hh.HandStill(None, None, f"저장한 손 윤곽이 {now_t - held.t:.1f}초 전 것")
        left = near_mm - held.away_mm
        if not left > 0:
            return hh.HandStill(None, None, f"저장할 때 이미 {held.away_mm:.0f}mm 벗어남")
        if f.t <= held.t:
            return hh.HandStill(None, None, "저장한 뒤 새 측면 화면이 없음")
        return hh.side_still(
            f.side,
            held.mask,
            f.masks,
            held.palm_xyz,
            now_t - f.t,
            held.depth_mm,
            f.depth_mm,
            left,
        )
