"""소마 큐브 판독 부품의 '눈' — 카메라 사진 3장 → CubeLive 가 읽을 관찰(Obs) (#228 PR2b).

위 HP60C (깊이 + 색) 와 옆 HP60C (색) 사진을 받아:
- 작업대 높이 지도 (수납칸 · 전달 칸은 0 mm 로 지워 큐브로 안 봄)
- 손 (작업대 위 높은 점 · 가장자리로 들어온 팔 · 조각 색이 아닌 솟은 점 · 밝기 변화)
- 칸 출석 (칸 둘레 높은 점의 색 투표) · 보관대 어딘가에 보이는 조각
- 두 카메라 색과 위 카메라 깊이 비교 함수 (앞을 가린 픽셀은 뺀다) → read_view 점수에 넣음

설정은 읽기만: config/zones.yaml (건넴 띠) · config/slots_soma.yaml (수납칸 · 전달 칸) ·
config/camera_calibration.yaml (옆 카메라 H). 위 카메라 3D 모델은 soma_real 세션(calib.json).
숫자 출처: 실물 판독기(#216) 12/09~10 녹화. 로봇을 움직이지 않는다.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml

from app.skills.grasp import SHAPES
from app.vision import cube_colors as cc
from app.vision import cube_live as cl
from app.vision import cube_reader as cr
from app.vision import depth_topview as dt
from app.vision import soma_real as sr
from app.vision import table_calib as tc

ROOT = Path(__file__).resolve().parents[2]
MAT_X, MAT_Y = 580.0, 420.0  # 매트 크기 mm
HIGH_MM, HIGH_PX = 95.0, 150  # 이보다 높은 점이 이만큼 넘으면 손
ARM_MM, ARM_PX, EDGE_MM = 30.0, 200, 15.0  # 매트 가장자리 띠에 솟은 점 → 들어온 팔
HAND_UNK = 1000  # 작업대 위 '솟았는데 조각 색이 아닌' 점 (12/09: 손 4500~5600, 없을 때 120 이하)
MOVE_PX = 1500  # 앞 프레임과 밝기가 크게 다른 픽셀 수 → 움직임
# 손이 큐브에서 떨어져 있으면 손 자리만 지우고 계속 읽는다 (12/15).
# 큐브 둘레 HAND_NEAR_MM 안에 손 자리가 HAND_NEAR_PX 넘게 있으면 기다림.
HAND_NEAR_MM, HAND_NEAR_PX = 35.0, 60
# 손이 큐브에 닿아 있어도 기다리지 않고 손 자리만 지우고 계속 읽는다 (12/16 사용자: "손 있으면 계속
# 멈춰"). 손이 닿아 있을 때 바뀐 결과는 cube_live.NEAR_CONFIRM 번 연속 같아야 받는다.
# False = 예전처럼 손이 빠질 때까지 기다림.
HAND_KEEP_READING = True
RAISED_MM = 12.0  # 솟은 점
SLOT_NEAR_MM = 55.0  # 칸 가운데에서 이 안의 높은 점은 그 칸 것
SLOT_MIN_PTS = 60  # 높은 점이 이만큼 있어야 '조각 있음'
SLOT_KEEP_FRAC = 0.3  # 원래 칸 조각: 그 색 표가 이 비율 아래면 빠진 것 (옆 조각이 걸쳐도)
SLOT_MIN_FRAC = 0.5  # 새로 찬 칸: 그 조각 색 표가 이 비율 넘어야 '그 조각이 들어옴'
SEEN_MIN = 120  # 보관대 덩어리가 이만큼 커야 색을 본다
OCCL_MM = 8.0  # 큐브 상자 들어가는 곳보다 이만큼 더 가까우면 가림 (색 비교에서 뺌)
ZONE_MARGIN_MM = 60.0  # 높이 지도: 큐브 75 mm + 둘레
SHAPE_PAD_PX, SHAPE_STEP = 40, 3  # 색 확인: 큐브 상자가 비치는 곳 둘레 · 픽셀 간격


@dataclass
class Layout:
    """작업대 구역 · 칸 자리 (팀 config 읽기만)."""

    asm_y_max: float  # 영상 판독 범위의 y 끝 (손 안전 구역과 별개)
    handover: list[tuple[float, float]]  # 전달 칸 가운데
    slot_half: float  # 칸 반 + 둘레 10 mm
    storage: dict[str, tuple[float, float]]  # 수납칸 가운데

    @classmethod
    def from_config(cls, root: Path = ROOT) -> Layout:
        z = yaml.safe_load((root / "config" / "zones.yaml").read_text(encoding="utf-8"))
        s = yaml.safe_load((root / "config" / "slots_soma.yaml").read_text(encoding="utf-8"))
        handover = [tuple(v["center_mm"]) for v in s["handover"].values()]
        half = float(s["slot_mm"][0]) / 2 + 10.0
        # 손 기준 건넴 띠가 가까워져도 두 전달 칸 사이의 큐브는 끝까지 본다.
        limit = float(z["handover_band"]["y_min"]) - 5.0
        return cls(
            max([limit, *(y + half for _, y in handover)]),
            handover,
            half,
            {k: tuple(v["center_mm"]) for k, v in s["storage"].items()},
        )

    def in_assembly(self, X, Y) -> np.ndarray:
        """작업대 안인가 — 매트 안, 판독 범위 안, 전달 칸 밖."""
        X, Y = np.asarray(X, float), np.asarray(Y, float)
        with np.errstate(invalid="ignore"):
            ok = (X > 5) & (X < MAT_X - 5) & (Y > 5) & (Y < self.asm_y_max)
            for hx, hy in self.handover:
                ok &= ~((np.abs(X - hx) < self.slot_half) & (np.abs(Y - hy) < self.slot_half))
        return ok

    def in_storage(self, X, Y) -> np.ndarray:
        """보관대 구역 (건넴 띠 뒤 로봇 쪽, 매트 안)."""
        with np.errstate(invalid="ignore"):
            return (Y > self.asm_y_max + 20) & (Y < 400) & (X > 15) & (X < MAT_X - 15)


def _inmat(X, Y) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return (X > 0) & (X < MAT_X) & (Y > 0) & (Y < MAT_Y)


def hand_seen(h, X, Y, layout: Layout, unknown_px: int = 0, moving_px: int = 0) -> bool:
    """작업대(+3 cm) 위 손 · 팔. 보관대 쪽 손은 읽기를 막지 않는다."""
    with np.errstate(invalid="ignore"):
        near = _inmat(X, Y) & (Y < layout.asm_y_max + 30)
        high = int(((h > HIGH_MM) & near).sum())
        edge = near & ((X < EDGE_MM) | (X > MAT_X - EDGE_MM) | (Y < EDGE_MM))
        arm = int(((h > ARM_MM) & edge).sum())
    return high > HIGH_PX or arm > ARM_PX or unknown_px > HAND_UNK or moving_px > MOVE_PX


def assembly_view(view: cr.TopView, layout: Layout) -> cr.TopView:
    """작업대 밖(수납칸 · 전달 칸)은 0 mm 로 지운 지도."""
    X, Y = view.grid()
    return cr.TopView(
        np.where(layout.in_assembly(X, Y), view.height, 0.0),
        view.color,
        view.x0,
        view.y0,
        view.mm_per_px,
    )


def _frac(votes, s, p) -> float:
    return votes[s][1].get(p, 0) / max(1, sum(votes[s][1].values()))


def assign_slots(prev: dict[str, str], votes: dict[str, tuple[int, dict[str, int]]]) -> dict:
    """칸 → 조각. 그대로 차 있는 칸은 앞 이름, 새로 찬 칸은 남은 조각 중 색 표가 가장 많은 짝.

    votes: 칸 → (높은 점 수, {조각: 색 표 수}). 한 조각은 한 칸.
    """
    keep = {
        s: p
        for s, p in prev.items()
        if s in votes
        and votes[s][0] >= SLOT_MIN_PTS
        and (sum(votes[s][1].values()) < 10 or _frac(votes, s, p) >= SLOT_KEEP_FRAC)
    }
    new = [s for s in votes if votes[s][0] >= SLOT_MIN_PTS and s not in keep]
    free = [p for p in SHAPES if p not in keep.values()]
    if not new:
        return keep
    if len(new) <= len(free):
        best, best_sc = None, -1.0
        for perm in itertools.permutations(free, len(new)):
            sc = sum(_frac(votes, s, p) for s, p in zip(new, perm, strict=True))
            if sc > best_sc:
                best, best_sc = perm, sc
        for s, p in zip(new, best, strict=True):
            if _frac(votes, s, p) >= SLOT_MIN_FRAC:  # 옆 칸 조각이 걸친 것 · 손 그림자 빼기
                keep[s] = p
    else:  # 칸이 남은 조각보다 많음 (조각 아닌 물건?) → 표 많은 칸부터
        for s in sorted(new, key=lambda s: -sum(votes[s][1].values())):
            if free:
                p = max(free, key=lambda p: votes[s][1].get(p, 0))
                if _frac(votes, s, p) >= SLOT_MIN_FRAC:
                    keep[s] = p
                    free.remove(p)
    return keep


# 색표 파일에 적는 A · B 약속. 12/15 전 파일은 이 표시가 없고 갈색을 A 로 적었다
# (실물은 초록 A · 갈색 B, app/vision/backend.py soma_segmentation).
AB_KEY, AB_GREEN_A = "_ab", "green_a"
_AB_SWAP = {"soma_a": "soma_b", "soma_b": "soma_a"}


def _swap_ab(name: str) -> str:
    for old, new in _AB_SWAP.items():
        if name == old or name.startswith(old + "_"):
            return new + name[len(old) :]
    return name


def save_colors(tables: dict[str, cc.ColorTable], path: Path) -> None:
    data: dict = {
        k: {"names": t.names, "lab": np.asarray(t.lab).tolist(), "max_dist": t.max_dist}
        for k, t in tables.items()
    }
    data[AB_KEY] = AB_GREEN_A
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def load_colors(path: Path) -> dict[str, cc.ColorTable]:
    """색표 파일을 읽는다. 12/15 전 파일 (갈색을 A 로 적음) 은 A · B 이름을 맞바꿔 읽는다."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    old = data.pop(AB_KEY, None) != AB_GREEN_A
    return {
        k: cc.ColorTable(
            [_swap_ab(n) if old else n for n in v["names"]],
            np.asarray(v["lab"], float),
            float(v["max_dist"]),
        )
        for k, v in data.items()
    }


def learn_colors(top_rgb, side_rgb, segment) -> dict[str, cc.ColorTable]:
    """조각 7개를 펼쳐 둔 사진 두 장 + 분할 모델(rgb → [(조각 ID, 점수, 마스크)]) → 색표."""
    tables = {}
    for key, rgb in (("top", top_rgb), ("side", side_rgb)):
        masks: dict[str, np.ndarray] = {}
        for raw, _, m in segment(rgb):
            name = "_".join(raw.split("_")[:2])  # soma_p_0 → soma_p
            if name not in masks or m.sum() > masks[name].sum():
                masks[name] = m
        tables[key] = cc.ColorTable.learn(rgb, masks)
    return tables


def _count(names) -> dict[str, int]:
    out: dict[str, int] = {}
    for n in names:
        if n:
            out[n] = out.get(n, 0) + 1
    return out


class CubeCameras:
    """사진 → 관찰. CubeLive(cams=CubeCameras(...)).step(top_rgb, top_depth, side_rgb, t)."""

    def __init__(self, cal: sr.Calib, side, colors: dict[str, cc.ColorTable], layout: Layout):
        self.cal, self.layout, self.colors = cal, layout, colors
        self.model = cal.model()
        self.plane = cal.mat_plane()
        self.top_cam = cc.from_depth_model(self.model)
        self.side_cam = side
        self.blur_mm = cal.blur_mm
        self.use_motion = True  # 녹화(1~2초 간격)는 밝기 변화로 못 봄 → False
        self.zone: cr.CubePose | None = None
        self._gray = None
        # 한 장면 안에서 같은 X · Y 로 여러 번 구하던 구역 표시를 한 번만 (속도, 12/16)
        self._masks: tuple | None = None

    @classmethod
    def from_session(cls, folder: Path, colors: Path, cfg: dict | None = None) -> CubeCameras:
        """위 카메라 = soma_real 세션 calib.json, 옆 카메라 = 팀 보정 H (읽기만)."""
        cal = sr.Session.load(Path(folder)).cal
        if cal is None:
            raise FileNotFoundError(f"{folder} 에 calib.json 이 없어요 (빈 작업대로 보정 먼저)")
        side = cl.side_camera(cfg if cfg is not None else tc.load())
        return cls(cal, side, load_colors(colors), Layout.from_config())

    # ---- 사진에서 보는 것들 ----
    def _area(self, X, Y) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(매트 안, 작업대 안, 보관대 구역) 표시 — 같은 X · Y 면 앞에서 구한 것을 그대로.

        640×480 점마다 구역을 따지는 일이 한 장면에 열 번쯤 반복돼 느렸다 (12/16).
        X 배열이 같은 물건(is)일 때만 다시 쓰므로 다음 장면 사진에는 새로 구한다."""
        masks = getattr(self, "_masks", None)  # (__init__ 없이 만든 시험용 물건도 되게)
        if masks is None or masks[0] is not X or masks[1] is not Y:
            inmat = np.empty(X.shape, bool)
            area = np.empty(X.shape, bool)
            store = np.empty(X.shape, bool)
            # 32 줄씩 나눠 따진다 (큰 임시 배열이 느려서 — 점마다 따로 보는 일이라 결과는 같음)
            for r0 in range(0, X.shape[0], 32):
                x, y = X[r0 : r0 + 32], Y[r0 : r0 + 32]
                inmat[r0 : r0 + 32] = _inmat(x, y)
                area[r0 : r0 + 32] = inmat[r0 : r0 + 32] & self.layout.in_assembly(x, y)
                store[r0 : r0 + 32] = self.layout.in_storage(x, y)
            self._masks = (X, Y, inmat, area, store)
        return self._masks[2], self._masks[3], self._masks[4]

    def _unknown(self, h, X, Y, top_rgb, seeds: np.ndarray | None = None) -> int:
        """작업대 위 솟았는데 어느 조각 색도 아닌 점 수 (어림) — 책상에 얹은 손 · 소매.

        seeds 를 주면 그런 점 자리를 True 로 적는다 (손 자리 찾기용)."""
        with np.errstate(invalid="ignore"):
            m = self._area(X, Y)[1] & (h > RAISED_MM)
        rr, cc_ = np.nonzero(m)
        if len(rr) < HAND_UNK:
            return 0
        st = max(1, len(rr) // 400)
        nm = self.colors["top"].classify(top_rgb, np.c_[cc_[::st], rr[::st]])
        if seeds is not None:
            no = nm == ""
            seeds[rr[::st][no], cc_[::st][no]] = True
        return int((nm == "").sum()) * st

    def _hand_region(self, h, X, Y, seeds) -> np.ndarray:
        """손 자리: 손 씨앗(높은 점 · 가장자리 팔 · 조각 색 아닌 점 · 움직임)이 닿은 솟은 덩어리."""
        with np.errstate(invalid="ignore"):
            near = self._area(X, Y)[0] & (Y < self.layout.asm_y_max + 30)
            raised = (near & (h > RAISED_MM)).astype(np.uint8)
            edge = near & ((X < EDGE_MM) | (X > MAT_X - EDGE_MM) | (Y < EDGE_MM))
            seeds = seeds | (near & (h > HIGH_MM)) | (edge & (h > ARM_MM))
        k = np.ones((9, 9), np.uint8)
        seeds = cv2.dilate(seeds.astype(np.uint8), k) > 0
        n, lab = cv2.connectedComponents(raised)
        hit = np.unique(lab[seeds & (raised > 0)])
        region = np.isin(lab, hit[hit > 0]) | seeds
        return cv2.dilate(region.astype(np.uint8), k) > 0

    def _hand_near(self, region, X, Y, pose) -> bool:
        """손 자리가 큐브(읽는 자리) 둘레 HAND_NEAR_MM 안에 걸치나."""
        if pose is None:
            return True
        # 회전한 정사각형에서 손까지의 실제 거리. 둘레를 감싼 큰 상자는
        # 꼭짓점 밖의 빈 공간까지 손이 큐브에 닿은 것으로 보았다.
        u, v = pose.to_cube(X[region], Y[region])
        side = 3 * cr.CUBE_MM
        du = u - np.clip(u, 0, side)
        dv = v - np.clip(v, 0, side)
        return int(np.count_nonzero(np.hypot(du, dv) < HAND_NEAR_MM)) > HAND_NEAR_PX

    def _hi_storage(self, h, X, Y) -> np.ndarray:
        with np.errstate(invalid="ignore"):
            return (h > RAISED_MM) & (h < 85) & self._area(X, Y)[2]

    def slot_votes(self, h, X, Y, Z, top_rgb) -> dict:
        """칸마다 (높은 점 수, {조각: 표 수}) — 칸 둘레 높은 점의 사진 색으로 투표."""
        names = list(self.layout.storage)
        out: dict = {s: (0, {}) for s in names}
        hi = self._hi_storage(h, X, Y)
        xs, ys, zs = X[hi], Y[hi], Z[hi]
        if len(xs) == 0:
            return out
        sc = np.array([self.layout.storage[s] for s in names], float)
        d = np.hypot(xs[:, None] - sc[None, :, 0], ys[:, None] - sc[None, :, 1])
        k = np.argmin(d, axis=1)
        near = d[np.arange(len(k)), k] < SLOT_NEAR_MM
        for i, s in enumerate(names):
            m = near & (k == i)
            n = int(m.sum())
            if n < SLOT_MIN_PTS:
                out[s] = (n, {})
                continue
            idx = np.flatnonzero(m)[:: max(1, n // 80)]  # 80 점 정도만 색 보기
            px = self.top_cam.project(np.stack([xs[idx], ys[idx], zs[idx]], 1))
            out[s] = (n, _count(self.colors["top"].classify(top_rgb, px)))
        return out

    def storage_seen(self, h, X, Y, top_rgb) -> frozenset[str]:
        """보관대 구역 솟은 덩어리마다 색 다수결 → 확실히 보이는 조각.
        전체 색을 한꺼번에 세면 갈색 B 의 어두운 곳을 보라 P 로 셌다 (12/09)."""
        hi = self._hi_storage(h, X, Y)
        n, lab, stats, _ = cv2.connectedComponentsWithStats(hi.astype(np.uint8), connectivity=8)
        seen = set()
        for k in range(1, n):
            if stats[k, cv2.CC_STAT_AREA] < SEEN_MIN:
                continue
            rr, cc_ = np.nonzero(lab == k)
            step = max(1, len(rr) // 150)
            names = self.colors["top"].classify(top_rgb, np.c_[cc_[::step], rr[::step]])
            cnt = _count(names)
            if not cnt:
                continue
            top2 = sorted(cnt.values(), reverse=True) + [0]
            if top2[0] >= 0.6 * len(names) and top2[0] >= 2 * top2[1]:
                seen.add(max(cnt, key=cnt.get))
        return frozenset(seen)

    def _occluded(self, p: cr.CubePose, px: np.ndarray, X, Y, Z) -> np.ndarray:
        """픽셀마다: 깊이로 본 점이 큐브 상자(75 mm) 빛 입구보다 OCCL_MM 넘게 가까우면 True."""
        cam = self.top_cam
        u = np.clip(np.round(px[:, 0]).astype(int), 0, X.shape[1] - 1)
        v = np.clip(np.round(px[:, 1]).astype(int), 0, X.shape[0] - 1)
        P = np.c_[X[v, u], Y[v, u], Z[v, u]]
        c = cam.center()
        d_obs = np.linalg.norm(P - c, axis=1)
        d = (np.c_[px, np.ones(len(px))] @ np.linalg.inv(cam.K).T) @ cam.R
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        cu, cv_ = p.to_cube(np.array(c[0]), np.array(c[1]))
        a = np.radians(p.yaw_deg)
        D = np.c_[
            d[:, 0] * np.cos(a) + d[:, 1] * np.sin(a),
            -d[:, 0] * np.sin(a) + d[:, 1] * np.cos(a),
            d[:, 2],
        ]
        o = np.array([float(cu), float(cv_), c[2]])
        with np.errstate(divide="ignore", invalid="ignore"):
            t1, t2 = (0.0 - o) / D, (3 * cr.CUBE_MM - o) / D
            tmin = np.nanmax(np.minimum(t1, t2), axis=1)
            return np.isfinite(d_obs) & (d_obs < tmin - OCCL_MM)

    def color_for_pose(self, top_rgb, side_rgb, X, Y, Z) -> Callable:
        """자리 p → (조립 → 색과 표면 높이의 오차 0~1) 함수.

        같은 자리 · 같은 조립을 여러 번 물어도 처음 계산한 값을 돌려준다 (이 장면 사진 안에서만,
        결과는 같고 빠르다 — 12/16 재보니 한 장면에 같은 자리를 수십 번 계산했음)."""
        poses: dict = {}
        # 조각 이름 → 번호 ('' = 0). 글자 비교는 느려서 번호로 비교한다 (같은 이름 = 같은 번호)
        code: dict[str, int] = {"": 0}

        def codes(names) -> np.ndarray:
            return np.array([code.setdefault(n, len(code)) for n in names], dtype=np.int64)

        def at(p: cr.CubePose):
            key = (p.x, p.y, p.yaw_deg)
            if key not in poses:
                poses[key] = _at(p)
            return poses[key]

        def _at(p: cr.CubePose):
            vs = []
            for cam, rgb, key in (
                (self.top_cam, top_rgb, "top"),
                (self.side_cam, side_rgb, "side"),
            ):
                rays = cc.CubeRays.grid(cam, p, rgb.shape, 4)
                obs = self.colors[key].classify(rgb, rays.px)
                depth = None
                if key == "top" and len(rays.px):
                    hidden = self._occluded(p, rays.px, X, Y, Z)
                    obs[hidden] = ""
                    u, v = rays.px.astype(int).T
                    depth = Z[v, u] - self.plane.z(X[v, u], Y[v, u])
                    depth[hidden] = np.nan
                vs.append((rays, codes(obs), depth))

            done: dict = {}

            def _key(asm):
                try:
                    key = tuple(asm.items())  # 순서까지 같은 조립만 같은 것으로 (안전하게)
                    hash(key)
                    return key
                except TypeError:  # 칸 목록이 list 처럼 기억 못 하는 꼴이면 기억 안 함
                    return None

            def f(asm):
                return many([asm])[0]

            def many(asms):
                """조립 여러 개의 오차를 한꺼번에 (하나씩 f 로 부른 것과 같은 값, 더 빠름)."""
                keys = [_key(a) for a in asms]
                todo = [i for i, k in enumerate(keys) if k is None or k not in done]
                got = dict(zip(todo, _many([asms[i] for i in todo]), strict=True))
                out = []
                for i, k in enumerate(keys):
                    if i in got:
                        if k is not None:
                            done[k] = got[i]
                        out.append(got[i])
                    else:
                        out.append(done[k])
                return out

            cell_ids: dict = {}

            def cells_of(cs) -> np.ndarray:
                """조각 칸들 → 칸 번호 배열 (x*9 + y*3 + z). 같은 칸 모음이면 앞에서 만든 것."""
                try:
                    return cell_ids[cs]
                except (KeyError, TypeError):
                    got = np.array([x * 9 + y * 3 + z for x, y, z in cs], dtype=np.int64)
                    try:
                        cell_ids[cs] = got
                    except TypeError:  # 기억 못 하는 꼴 (list 등) → 그냥 씀
                        pass
                    return got

            def _many(asms, chunk: int = 64):
                res = []
                for c0 in range(0, len(asms), chunk):  # 작은 묶음씩 (큰 임시 배열은 느림)
                    res += _batch(asms[c0 : c0 + chunk])
                return res

            def _batch(asms):
                # rays.visible(asm) 과 같은 일을 번호로: 조립마다 칸 주인 조각 번호 · 찬 칸 표시
                owner = np.zeros((len(asms), 28), dtype=np.int64)
                occupied = np.zeros((len(asms), 28), dtype=bool)
                for r, asm in enumerate(asms):
                    for piece, cs in asm.items():  # 조각 순서대로 (겹치면 뒤 조각이 이김)
                        c = code.setdefault(piece, len(code))
                        at_ = cells_of(cs)
                        owner[r, at_] = c
                        occupied[r, at_] = True
                bad = [0] * len(asms)
                n = [0] * len(asms)
                surface: list = [None] * len(asms)
                for rays, obs, depth in vs:
                    idx, heights = rays.first_hit_many(occupied)  # (조립 수, 픽셀 수)
                    # 칸 번호 -1 (없음) → 27 (늘 빈 칸, 주인 0 = '')
                    exp = np.take_along_axis(owner, np.where(idx < 0, 27, idx), axis=1)
                    known = (exp != 0) & (obs != 0)
                    ks = known.sum(axis=1)
                    bads = np.count_nonzero(known & (exp != obs), axis=1)
                    for r in np.flatnonzero(ks >= 20):
                        bad[r] += int(bads[r])
                        n[r] += int(ks[r])
                    if depth is not None:
                        # 예측 윤곽 밖으로 튀어나온 부분도 센다. 깊이 구멍과 앞의 손은 제외한다.
                        valid = np.isfinite(depth) & ((heights > 0) | (depth > RAISED_MM))
                        for r in np.flatnonzero(valid.sum(axis=1) >= 20):
                            ok = valid[r]
                            delta = np.abs(heights[r][ok] - depth[ok])
                            surface[r] = float(np.minimum(delta / cr.CUBE_MM, 1.0).mean())
                out = []
                for r in range(len(asms)):
                    color = bad[r] / n[r] if n[r] else 0.0
                    out.append(color if surface[r] is None else 0.7 * color + 0.3 * surface[r])
                return out

            f.many = many  # read_placement 가 후보 전부를 한꺼번에 물을 때 씀
            return f

        return at

    def shape_diff(self, piece, asm, p, rgb, cam, key, xyz=None) -> dict | None:
        """예측 그림(이 조립이면 픽셀마다 보일 조각) ↔ 실제 색.

        돌려줌: dict(n=예측에서 새 조각 픽셀 수, miss=그중 다른 색으로 보인 비율) 또는 None.
        xyz 를 주면(위 카메라) 큐브 앞을 가린 픽셀은 뺀다.
        """
        side = 3 * cr.CUBE_MM
        corners = []
        for u in (0, side):
            for v in (0, side):
                x, y = p.to_table(np.array(float(u)), np.array(float(v)))
                for z in (0, side):
                    corners.append([float(x), float(y), z])
        uv = cam.project(np.asarray(corners))
        h, w = rgb.shape[:2]
        u0, v0 = np.clip(np.floor(uv.min(0)) - SHAPE_PAD_PX, 0, [w - 1, h - 1]).astype(int)
        u1, v1 = np.clip(np.ceil(uv.max(0)) + SHAPE_PAD_PX, 0, [w - 1, h - 1]).astype(int)
        us, vs = np.meshgrid(np.arange(u0, u1 + 1, SHAPE_STEP), np.arange(v0, v1 + 1, SHAPE_STEP))
        px = np.c_[us.ravel(), vs.ravel()].astype(float)
        rays = cc.CubeRays.at_points(cam, p, px)
        exp = rays.expected(asm)
        obs = self.colors[key].classify(rgb, px)
        if xyz is not None:
            obs[self._occluded(p, px, *xyz)] = ""
        # 격자가 밀렸을 때도 큐브 안에서 같은 색이 한 덩어리로 보이는지 확인한다.
        inside = rays.cells[:, 0] >= 0
        if xyz is not None:
            X, Y, Z = xyz
            depth = Z[vs, us] - self.plane.z(X[vs, us], Y[vs, us])
            inside &= depth.ravel() > RAISED_MM
        mine = exp == piece
        n = int(mine.sum())
        if n == 0:
            return None
        mask = (inside & (obs == piece)).reshape(us.shape).astype(np.uint8)
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        return dict(
            n=n,
            miss=float((obs[mine] != piece).mean()),
            known=int(np.count_nonzero(inside & (obs != ""))),
            patch=int(stats[1:, cv2.CC_STAT_AREA].max(initial=0)),
        )

    def _zone(self, h, X, Y, pose) -> cr.CubePose:
        """읽을 범위: 큐브가 있으면 큐브를 따라가고, 없으면 작업대에서 가장 큰 솟은 덩어리."""
        if pose is not None:
            cx, cy = pose.to_table(np.array(37.5), np.array(37.5))
            return cr.CubePose(float(cx) - 37.5, float(cy) - 37.5, 0.0)
        with np.errstate(invalid="ignore"):
            m = (self._area(X, Y)[1] & (h > 12.5)).astype(np.uint8)
        n, lab, st, _ = cv2.connectedComponentsWithStats(m)
        if n >= 2:
            k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
            if st[k, cv2.CC_STAT_AREA] >= 150:
                cx, cy = float(np.median(X[lab == k])), float(np.median(Y[lab == k]))
                self.zone = cr.CubePose(cx - 37.5, cy - 37.5, 0.0)
        return self.zone or cr.CubePose(MAT_X / 2 - 37.5, 80.0, 0.0)

    def observe(self, top_rgb, top_d, side_rgb, t, pose, slots) -> cl.Obs:
        X, Y, Z = self.model.table_points(top_d)  # 깊이 → 작업대 점 (한 장면에 한 번만)
        with np.errstate(invalid="ignore"):
            Zt = Z - self.plane.z(X, Y)  # 매트에서 잰 높이 (못 잰 곳 NaN) — 높이 지도에도 씀
            h = np.nan_to_num(Zt, nan=0.0)
        moving, near = 0, False
        seeds = np.zeros(h.shape, bool)
        if self.use_motion:
            gray = cv2.GaussianBlur(cv2.cvtColor(top_rgb, cv2.COLOR_RGB2GRAY), (5, 5), 0)
            if self._gray is not None:
                on_mat = self._area(X, Y)[0] & (Y < self.layout.asm_y_max + 30)
                mv = (cv2.absdiff(gray, self._gray) > 25) & on_mat
                moving = int(mv.sum())
                seeds |= mv
            self._gray = gray
        unknown = self._unknown(h, X, Y, top_rgb, seeds)
        if hand_seen(h, X, Y, self.layout, unknown, moving):
            # 손이 큐브에서 떨어져 있으면 손 자리를 '못 잰 곳' 으로 지우고 계속 읽는다 (12/15)
            region = self._hand_region(h, X, Y, seeds)
            zone = self._zone(np.where(region, 0.0, h), X, Y, pose)
            if pose is None and self.zone is None:
                return cl.Obs(None, t, hand=True)  # 큐브를 아직 못 찾음 → 손이 빠질 때까지
            near = self._hand_near(region, X, Y, pose or zone)
            if near and not HAND_KEEP_READING:
                return cl.Obs(None, t, hand=True)
            # 깊이 0 (= 못 잼) 과 같은 뜻: 그 점의 Z 를 NaN 으로 → 높이 지도에서 빠짐
            Zt = np.where(region, np.nan, Zt)
            h = np.where(region, 0.0, h)
        zone = self._zone(h, X, Y, pose)
        view = dt.make_topview(
            self.model,
            top_d,
            zone,
            plane=None,  # 매트 높이는 위 Zt 에서 이미 뺐음 (같은 계산을 두 번 안 함)
            scale=self.cal.scale,
            margin_mm=ZONE_MARGIN_MM,
            points=(X, Y, Zt),
        )

        def fill():  # 읽을 때만 (칸 출석 · 보관대 · 색 비교는 무거움)
            sl = assign_slots(slots or {}, self.slot_votes(h, X, Y, Z, top_rgb))
            seen = self.storage_seen(h, X, Y, top_rgb)
            color = self.color_for_pose(top_rgb, side_rgb, X, Y, Z)

            yaws: dict = {}

            def yaw(pts):  # 같은 덩어리 점이면 앞에서 구한 사진 각도 그대로
                pts = np.ascontiguousarray(pts, float)
                key = (pts.shape, pts.tobytes())
                if key not in yaws:
                    yaws[key] = cc.image_yaw(top_rgb, self.top_cam, pts)
                return yaws[key]

            def shape(piece, asm, p):  # 새 조각 자리 색 확인 (옆 · 위 카메라)
                return (
                    self.shape_diff(piece, asm, p, side_rgb, self.side_cam, "side"),
                    self.shape_diff(piece, asm, p, top_rgb, self.top_cam, "top", (X, Y, Z)),
                )

            return sl, seen, color, yaw, shape

        with np.errstate(invalid="ignore"):
            raised = int((self._area(X, Y)[1] & (h > RAISED_MM)).sum())
        return cl.Obs(assembly_view(view, self.layout), t, near=near, raised_px=raised, fill=fill)
