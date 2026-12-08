"""손목 맞추기 자로 잰 실물 시험 화면 (#183). 팔에 명령하지 않는다 — 팔은 사람이 한방에서 움직인다.

화면 왼쪽: 손목 카메라 (조각 윤곽 · 정답 윤곽 · 가장자리 잘림 경고).
화면 오른쪽: 17곳 순서 그림 (지금 놓을 자리 · 찍은 자리 · 시험 결과), 보는 자세 관절값 안내.
사람이 조각을 놓고 손을 뺀 뒤 스페이스 = 찍기 (--auto 면 2.5초 멈추면 자동), 백스페이스 = 하나 취소, q = 끝.
다 찍으면 판정을 화면과 screen_last.png · ruler_result.json 으로 남긴다.
팔 방식(--mode arm)은 정답이 명령 위치뿐이라 '참고값'만 보인다. 공식 판정은 사진마다 실제 관절을 읽어
joints_actual.jsonl 로 남긴 뒤 `wrist_align_check.py ref <폴더> --ruler` 로 낸다.

창을 띄우므로 GUI 가 있는 OpenCV 가 필요하다. requirements.txt 의 opencv-python-headless 만 있으면
창이 안 뜬다 → 이 PC 처럼 opencv-contrib-python (또는 opencv-python) 을 따로 설치한다 (팀 공통 설치는 안 바꿈).
한글 글꼴은 Windows 글꼴 폴더에서 찾고, 없으면 matplotlib 이 있을 때만 그것으로 찾는다.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe spikes/wrist_ruler_ui.py --arm follower_1
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import wrist_align as wa  # noqa: E402
from spikes import wrist_align_check as wc  # noqa: E402

# 정답 자리 L 조각 왼쪽 아래 모서리 (매트 mm). 처음엔 (100, 280) 이었으나 12/07 실물에서 조각 윗변이
# 사진 맨 위(16px)에 닿아 로봇 쪽 +6mm 사진이 잘림 → 팔은 그대로 두고 조각을 사람 쪽으로 15mm.
CORNER0 = (100, 265)
VIEW_XYZ = (137.5, 292.5, 55.0)  # 보는 자세: 조각 가운데 칸 위 집게 끝 (매트 mm)
VIEW_YAW = 90.0  # 손가락이 y 방향으로 마주 봄
# 팔 움직이기 방식 (--mode arm): 조각은 CORNER0 에 그대로, 집게를 ARM_BASE 에서 −p 만큼 옮긴다
# (조각을 +p 옮긴 것과 사진이 같음). 높이 55mm 는 손목 꺾기가 한계(95°)라 몇 mm 만 옮겨도 IK 가
# 손목을 반 바퀴 뒤집음 → 45mm (17곳 모두 손목돌리기 그대로, 손목꺾기 최대 93.4°, 12/07 계산).
ARM_BASE = (137.5, 292.5)
ARM_Z = 45.0
ARM_SEED = (-28.3, 21.3, -19.9, 95.0, -19.5)  # 한방 "칸3 보기 (#183)" (지금 서 있는 자세)
JOINT_NAMES = ("받침", "어깨", "팔꿈치", "손목꺾기", "손목돌리기")
QUIT_KEYS = {ord("q"), ord("Q"), 27}  # Esc 도 (한글 입력이면 q 가 안 들어옴)
ROLE_NAME = {"ref": "정답", "calib": "맞추기", "test": "시험"}
ROLE_COLOR = {"ref": (192, 57, 43), "calib": (36, 113, 163), "test": (30, 132, 73)}  # RGB


def touches_border(mask: np.ndarray, margin: int = 3) -> bool:
    """조각이 사진 가장자리에 닿았나 (잘렸으면 비교가 틀림)."""
    return bool(
        mask[:margin].any()
        or mask[-margin:].any()
        or mask[:, :margin].any()
        or mask[:, -margin:].any()
    )


HAND_MAX = 0.02  # 조각 밖 살색이 사진의 이만큼 넘으면 손이 있다고 봄 (12/07 실물 10장: 손 4.8~13%, 없음 0~0.6%)


def hand_fraction(rgb: np.ndarray, mask: np.ndarray | None) -> float:
    """조각(조금 넓힌 자리) 밖에서 살색 비율 (YCrCb). 손이 조각을 잡고 멈춰 있을 때 찍지 않게."""
    import cv2

    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb).astype(int)
    y, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    skin = (cr >= 135) & (cr <= 170) & (cb >= 85) & (cb <= 128) & (y > 60)
    if mask is not None:
        skin &= ~(cv2.dilate(mask.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0)
    skin = cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    return float(skin.mean())


def centroid(mask: np.ndarray) -> np.ndarray:
    v, u = np.nonzero(mask)
    return np.array([u.mean(), v.mean()])


@dataclass
class RulerSession:
    """13곳 순서 · 멈춤 판단 · 자동 찍기 · 판정 (카메라 · 화면과 따로, 시험하기 쉽게)."""

    plan: list = field(default_factory=lambda: list(wc.RULER_PLAN))
    still_s: float = 2.5
    still_diff: float = 2.0
    min_shift_px: float = 3.0
    masks: list = field(default_factory=list)
    _prev: np.ndarray | None = None
    _still_since: float | None = None
    ref: wa.WristRef | None = None
    result: tuple | None = None
    arm_steps: list | None = None  # --mode arm: 순서마다 (집게 x, 집게 y, 관절)
    arm: str = "follower_1"

    @property
    def k(self) -> int:
        return len(self.masks)

    @property
    def done(self) -> bool:
        return self.k >= len(self.plan)

    def still_for(self, small: np.ndarray, now: float) -> float:
        moving = self._prev is not None and np.abs(small - self._prev).mean() > self.still_diff
        self._prev = small
        self._still_since = None if moving else (self._still_since or now)
        return 0.0 if self._still_since is None else now - self._still_since

    def check(self, mask: np.ndarray | None, hand: float = 0.0) -> str | None:
        """찍으면 안 되는 이유 (없으면 None). hand = hand_fraction 값."""
        if self.done:
            return "끝"
        if hand > HAND_MAX:
            return "손이 보임 — 손을 화면 밖으로"
        if mask is None or not mask.any():
            return "조각이 안 보임"
        if touches_border(mask):
            return "조각이 사진 가장자리에 잘림 — 팔 자세 조정"
        if (
            self.masks
            and np.linalg.norm(centroid(mask) - centroid(self.masks[-1])) < self.min_shift_px
        ):
            return "앞 사진과 같은 자리 — 조각을 옮겨 주세요"
        return None

    def add(self, mask: np.ndarray) -> None:
        self.masks.append(mask)
        self._still_since = None
        self._refit()

    def undo(self) -> None:
        if self.masks:
            self.masks.pop()
            self._refit()

    def _refit(self) -> None:
        roles = [p[0] for p in self.plan]
        self.ref, self.result = None, None
        n_cal = roles.count("calib")
        if self.k >= 1 + n_cal:
            cal = [
                (self.masks[i], (-self.plan[i][1], -self.plan[i][2]))
                for i in range(self.k)
                if roles[i] == "calib"
            ]
            self.ref = wa.fit_ref(self.masks[0], cal)
        if self.done:
            # 팔 방식: 정답이 명령 위치뿐 (팔이 정확히 안 감) → 참고값. 공식 판정은 실제 관절을 읽어
            # `wrist_align_check.py ref <폴더> --ruler` 로 (joints_actual.jsonl)
            self.result = wc.ruler_report(self.masks, self.plan, official=not self.arm_steps)

    def live_offset(self, mask: np.ndarray | None) -> wa.WristOffset | None:
        return None if self.ref is None or mask is None else wa.compare_ref(self.ref, mask)


def arm_plan(arm: str, plan: list) -> list[tuple[float, float, list[float]]]:
    """순서마다 (집게 x, 집게 y, 관절 5개). 손목이 뒤집히거나 못 닿으면 멈춘다."""
    from app.skills import ik

    out, bad = [], []
    base = ik.mat_to_joints(arm, *ARM_BASE, ARM_Z, VIEW_YAW, seed_deg=list(ARM_SEED))
    if base is None:
        raise SystemExit("정답 자세에 IK 가 닿지 않습니다")
    for i, (_, px, py) in enumerate(plan, 1):
        gx, gy = ARM_BASE[0] - px, ARM_BASE[1] - py
        r = ik.mat_to_joints(arm, gx, gy, ARM_Z, VIEW_YAW, seed_deg=list(base.q_deg))
        if r is None or r.pos_err_mm > 0.1 or abs(r.q_deg[4] - base.q_deg[4]) > 20:
            bad.append(i)
            continue
        out.append((gx, gy, [round(float(v), 1) for v in r.q_deg]))
    if bad:
        raise SystemExit(f"IK 실패 또는 손목 뒤집힘: {bad}번")
    return out


def view_joints(arm: str) -> list[float] | None:
    from app.skills import ik

    r = ik.mat_to_joints(arm, *VIEW_XYZ, VIEW_YAW, from_folded=True)  # 한방 "칸3 보기" 와 같은 값
    return None if r is None else [round(float(v), 1) for v in r.q_deg]


FONT_FILES = {"Malgun Gothic": "malgun.ttf", "NanumGothic": "NanumGothic.ttf"}


def _safe_findfont(name: str):
    import os

    f = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / FONT_FILES.get(name, "")
    if name in FONT_FILES and f.exists():
        return str(f)
    try:
        from matplotlib import font_manager
    except ImportError:
        return None
    try:
        return font_manager.findfont(name, fallback_to_default=False)
    except ValueError:
        return None


def gui_problem() -> str | None:
    """창을 띄울 수 없는 OpenCV(headless) 면 이유."""
    import cv2

    try:
        cv2.namedWindow("_check", cv2.WINDOW_AUTOSIZE)
        cv2.destroyWindow("_check")
    except cv2.error:
        return (
            "이 OpenCV 는 창을 못 띄웁니다 (opencv-python-headless). "
            "pip install opencv-contrib-python 으로 GUI 판을 설치하세요."
        )
    return None


FONTS: dict = {}


def font(size: int):
    from PIL import ImageFont

    if size not in FONTS:
        f = None
        for name in ("Malgun Gothic", "NanumGothic", "Noto Sans CJK KR"):
            p = _safe_findfont(name)
            if p:
                f = ImageFont.truetype(p, size)
                break
        FONTS[size] = f or ImageFont.load_default()
    return FONTS[size]


def draw_screen(
    rgb: np.ndarray,
    mask: np.ndarray | None,
    s: RulerSession,
    still: float,
    why: str | None,
    joints: list[float] | None,
    auto: bool = False,
) -> np.ndarray:
    """화면 한 장 (RGB). 왼쪽 손목 카메라 640×480, 오른쪽 안내 520 폭."""
    import cv2
    from PIL import Image, ImageDraw

    live = cv2.resize(rgb, (640, 480))
    sx, sy = 640 / rgb.shape[1], 480 / rgb.shape[0]

    def contour(m, color, th):
        mm = cv2.resize(m.astype(np.uint8), (640, 480), interpolation=cv2.INTER_NEAREST)
        cs, _ = cv2.findContours(mm, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(live, cs, -1, color, th)

    if s.masks:
        contour(s.masks[0], ROLE_COLOR["ref"], 1)  # 정답 윤곽 (가는 빨강)
    if mask is not None:
        bad = touches_border(mask)
        contour(mask, (255, 60, 60) if bad else (255, 220, 0), 3)
        c = centroid(mask)
        cv2.drawMarker(
            live, (int(c[0] * sx), int(c[1] * sy)), (255, 220, 0), cv2.MARKER_CROSS, 16, 2
        )

    H, W = 760, 640 + 520
    img = Image.new("RGB", (W, H), (250, 250, 250))
    img.paste(Image.fromarray(live), (0, 0))
    d = ImageDraw.Draw(img)

    # 아래 상태 줄 (카메라 밑)
    y = 492
    if s.done:
        d.text((12, y), f"{len(s.plan)}장 다 찍음 — 판정은 오른쪽", font=font(22), fill=(0, 0, 0))
    else:
        role, x, yy = s.plan[s.k]
        if s.arm_steps:
            gx, gy, _ = s.arm_steps[s.k]
            head = (
                f"{s.k + 1}번 ({ROLE_NAME[role]}): 한방 R{s.k + 1:02d} 가기 → 집게 ({gx:g}, {gy:g})"
            )
        else:
            head = f"{s.k + 1}번 ({ROLE_NAME[role]}): 모서리를 ({CORNER0[0] + x}, {CORNER0[1] + yy}) 에"
        d.text((12, y), head, font=font(24 if s.arm_steps else 26), fill=ROLE_COLOR[role])
        if why:
            d.text((12, y + 40), f"! {why}", font=font(20), fill=(200, 40, 40))
        elif auto:
            bar = min(still / s.still_s, 1.0)
            d.rectangle((12, y + 44, 12 + 400, y + 62), outline=(120, 120, 120))
            d.rectangle((12, y + 44, 12 + int(400 * bar), y + 62), fill=(30, 132, 73))
            d.text((420, y + 40), "멈춤 → 자동 찍기", font=font(18), fill=(60, 60, 60))
        else:
            msg = (
                "팔이 멈췄으면 스페이스 = 찍기" if s.arm_steps else "자리 맞췄으면 스페이스 = 찍기"
            )
            d.text((12, y + 40), msg, font=font(20), fill=(30, 132, 73))
        if s.k:
            d.text(
                (12, y + 106),
                f"방금 {s.k}번 찍음 — 틀렸으면 백스페이스 (다시 {s.k}번)",
                font=font(17),
                fill=(90, 90, 90),
            )
    off = s.live_offset(mask) if not s.done else None
    if off is not None and off.status == "OK":
        d.text(
            (12, y + 76),
            f"지금 계산: 조각이 x {off.dx_mm:+.1f} · y {off.dy_mm:+.1f} mm 옮겨짐 (정답 대비)",
            font=font(19),
            fill=(40, 40, 40),
        )
    d.text(
        (12, H - 120),
        "스페이스 = 찍기 · 백스페이스 = 하나 취소 · Esc 또는 창 닫기 = 끝",
        font=font(17),
        fill=(90, 90, 90),
    )
    d.text(
        (12, H - 92),
        "팔은 이 화면이 움직이지 않습니다. 팔 조정은 한방에서 사람이 (천천히).",
        font=font(17),
        fill=(90, 90, 90),
    )
    if s.arm_steps and not s.done:
        q = s.arm_steps[s.k][2]
        txt = " · ".join(f"{n} {v:+.1f}" for n, v in zip(JOINT_NAMES, q, strict=False))
        d.text(
            (12, H - 60), f"한방 R{s.k + 1:02d} 관절값 (계산값):", font=font(17), fill=(60, 60, 60)
        )
        d.text((12, H - 36), txt, font=font(17), fill=(60, 60, 60))
    elif joints:
        txt = " · ".join(f"{n} {v:+.1f}" for n, v in zip(JOINT_NAMES, joints, strict=False))
        d.text((12, H - 60), "보는 자세 참고 관절값 (계산값):", font=font(17), fill=(60, 60, 60))
        d.text((12, H - 36), txt, font=font(17), fill=(60, 60, 60))

    # 오른쪽: 순서 그림 (매트 좌표 가운데 ±15mm). 조각 방식 = 조각 모서리, 팔 방식 = 집게 끝
    ox, oy, sc = 692, 60, 15.0  # 1mm = 15px
    center, sign = (ARM_BASE, -1) if s.arm_steps else (CORNER0, 1)
    gx0, gy0 = int(round(center[0])) - 15, int(round(center[1])) - 15

    def P(mx, my):
        return ox + (mx - gx0) * sc, oy + (gy0 + 30 - my) * sc

    title = "집게 끝 자리 (매트 mm)" if s.arm_steps else "조각 왼쪽 아래 모서리 자리 (매트 mm)"
    d.text((ox, 14), title, font=font(20), fill=(0, 0, 0))
    for v in range(gx0, gx0 + 31, 5):
        d.line([P(v, gy0), P(v, gy0 + 30)], fill=(215, 215, 215))
        d.text((P(v, gy0)[0] - 10, P(v, gy0)[1] + 4), str(v), font=font(13), fill=(120, 120, 120))
    for v in range(gy0, gy0 + 31, 5):
        d.line([P(gx0, v), P(gx0 + 30, v)], fill=(215, 215, 215))
        d.text((ox - 32, P(gx0, v)[1] - 8), str(v), font=font(13), fill=(120, 120, 120))
    rows = {r["n"]: r for r in s.result[0]} if s.result else {}
    for i, (role, x, yy) in enumerate(s.plan):
        px, py = P(center[0] + sign * x, center[1] + sign * yy)
        col = ROLE_COLOR[role]
        if i < s.k:
            fill = col
        else:
            fill = (255, 255, 255)
        r = 13 if i == s.k else 10
        if i == s.k:
            d.ellipse((px - 20, py - 20, px + 20, py + 20), outline=(255, 160, 0), width=4)
        d.ellipse((px - r, py - r, px + r, py + r), fill=fill, outline=col, width=3)
        d.text(
            (px, py),
            str(i + 1),
            font=font(13),
            fill=(255, 255, 255) if i < s.k else col,
            anchor="mm",
        )
        if i + 1 in rows and rows[i + 1]["err_mm"] is not None:
            e = rows[i + 1]["err_mm"]
            ok = e <= wc.PASS_MAX_MM
            d.text(
                (px + 14, py + 8),
                f"{e:.1f}mm",
                font=font(13),
                fill=(30, 132, 73) if ok else (200, 40, 40),
            )
    # 판정
    if s.result:
        sm = s.result[1]
        ok = sm["pass"]
        bg = (235, 235, 235) if ok is None else (225, 245, 230) if ok else (250, 228, 228)
        fg = (90, 90, 90) if ok is None else (30, 132, 73) if ok else (200, 40, 40)
        d.rectangle((660, 540, W - 12, 700), fill=bg)
        d.text((676, 550), wc.verdict(sm), font=font(34 if ok is not None else 24), fill=fg)
        d.text(
            (676, 600),
            f"찾음 {sm['found']}/{sm['test']} · 평균 {sm['mean_mm']} mm · 최대 {sm['max_mm']} mm",
            font=font(19),
            fill=(0, 0, 0),
        )
        d.text((676, 632), f"기준: {sm['criteria']}", font=font(16), fill=(60, 60, 60))
        d.text(
            (676, 660),
            "Esc 또는 창 닫기 = 끝 (결과는 폴더에 저장됨)",
            font=font(16),
            fill=(60, 60, 60),
        )
    else:
        n_test = sum(1 for p in s.plan if p[0] == "test")
        d.text(
            (660, 560),
            f"합격 기준: 시험 {n_test}곳 모두 찾음 · 평균 ≤ {wc.PASS_MEAN_MM} · 최대 ≤ {wc.PASS_MAX_MM} mm",
            font=font(16),
            fill=(60, 60, 60),
        )
        tip = (
            f"조각은 모서리 ({CORNER0[0]}, {CORNER0[1]}) 에 그대로 · 건드리지 않기"
            if s.arm_steps
            else "조각 방향은 끝까지 그대로 · 놓고 손을 화면 밖으로"
        )
        d.text((660, 588), tip, font=font(16), fill=(60, 60, 60))
        if not s.done:
            _, x, yy = s.plan[s.k]
            corner = CORNER0 if s.arm_steps else (CORNER0[0] + x, CORNER0[1] + yy)
            piece_guide(d, (660, 616), corner)
    return np.asarray(img)


L_CELLS = ((0, 0), (1, 0), (2, 0), (0, 1))  # L 조각 눕힘: 긴 막대 좌우 + 왼쪽 끝 로봇 쪽 1칸


def piece_guide(d, top_left: tuple[int, int], corner: tuple[float, float]) -> None:
    """L 조각 놓는 모습 (위에서 본 작은 그림): 정답 자리(흐림) · 지금 놓을 자리 · 모서리."""
    x0, y0 = top_left
    sc = 1.8  # 1mm = 1.8px, 매트 x 정답-15 ~ +85 · y 정답-12 ~ +63
    mx0, my1 = CORNER0[0] - 15, CORNER0[1] + 63

    def P(mx, my):
        return x0 + (mx - mx0) * sc, y0 + (my1 - my) * sc

    d.rectangle(
        (*P(mx0, my1), *P(mx0 + 100, my1 - 75)), fill=(255, 255, 255), outline=(200, 200, 200)
    )
    d.rectangle((*P(110, 320), *P(160, 270)), outline=(170, 170, 170), width=4)  # 칸 3 테두리
    for cx, cy in L_CELLS:  # 정답 자리 (흐림)
        a = P(CORNER0[0] + cx * 25, CORNER0[1] + (cy + 1) * 25)
        b = P(CORNER0[0] + (cx + 1) * 25, CORNER0[1] + cy * 25)
        d.rectangle((*a, *b), outline=(220, 180, 120))
    for cx, cy in L_CELLS:  # 지금 놓을 자리
        a = P(corner[0] + cx * 25, corner[1] + (cy + 1) * 25)
        b = P(corner[0] + (cx + 1) * 25, corner[1] + cy * 25)
        d.rectangle((*a, *b), fill=(245, 176, 65), outline=(125, 78, 0), width=2)
    c = P(*corner)
    d.ellipse((c[0] - 5, c[1] - 5, c[0] + 5, c[1] + 5), fill=(192, 57, 43))
    tx = x0 + 100 * sc + 14  # 글자는 그림 오른쪽
    d.text((tx, y0), "L 조각 (ㄴ 모양) 눕힘", font=font(16), fill=(0, 0, 0))
    d.text((tx, y0 + 24), "긴 막대 = 좌우", font=font(15), fill=(60, 60, 60))
    d.text((tx, y0 + 46), "1칸 = 왼쪽 끝, 로봇 쪽", font=font(15), fill=(60, 60, 60))
    d.text(
        (tx, y0 + 72),
        f"● 모서리 → ({corner[0]:g}, {corner[1]:g})",
        font=font(16),
        fill=(192, 57, 43),
    )
    d.text((tx, y0 + 100), "↑ 로봇 쪽 · ↓ 나", font=font(15), fill=(60, 60, 60))


largest_blob = wc.largest_blob  # 옮김 (12/07): 손목 마스크 공통


def pick_mask(hits, piece: str | None) -> np.ndarray | None:
    ms = [m for pid, _, m in hits if piece is None or pid[:-2] == piece]
    return largest_blob(max(ms, key=lambda m: m.sum())) if ms else None


def run(a, cam, segment, show, wait_key, clock=time.time) -> RulerSession:
    """화면 반복. cam · segment · show · wait_key 를 바꿔 끼우면 카메라 없이 시험할 수 있다."""
    import cv2

    s = RulerSession(still_s=a.still_s, arm=a.arm)
    if getattr(a, "mode", "piece") == "arm":
        s.arm_steps = arm_plan(a.arm, s.plan)
        (wc.OUT / a.arm).mkdir(parents=True, exist_ok=True)
    folder = wc.OUT / a.arm / time.strftime("ruler_%Y%m%d_%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    joints = view_joints(a.arm) if a.arm == "follower_1" else None
    print("저장 폴더:", folder)
    last = None
    while True:
        rgb, _ = cam.read()
        if rgb is None:
            if wait_key(30) in QUIT_KEYS:
                break
            continue
        rgb = wc.rotate(rgb, wc.ROT[a.arm])
        small = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (80, 60)).astype(float)
        now = clock()
        still = s.still_for(small, now)
        mask = pick_mask(segment(rgb), a.piece)
        # 팔 방식은 손을 넣을 일이 없고, 조각 옆면(살색과 비슷)이 손으로 잘못 잡혀 막는다 → 손 검사 끔
        hand = 0.0 if s.arm_steps else hand_fraction(rgb, mask)
        why = s.check(mask, hand)
        k = wait_key(1)
        if k in QUIT_KEYS:
            break
        if k == 8 and s.k:  # 백스페이스
            s.undo()
            _rewrite_log(folder, s)
            (folder / "ruler_result.json").unlink(missing_ok=True)  # 옛 판정이 남지 않게
        manual = k == ord(" ")
        if why is None and (manual or (a.auto and still >= s.still_s)):
            n = s.k + 1
            cv2.imwrite(str(folder / f"{n:03d}.jpg"), rgb[:, :, ::-1])
            np.savez_compressed(folder / f"{n:03d}_masks.npz", piece=mask)
            s.add(mask)
            _rewrite_log(folder, s)
            print(f"찍음 {n}/{len(s.plan)}")
            if s.done:
                _save_result(folder, s)
        last = draw_screen(rgb, mask, s, still, why, joints, a.auto)
        show(last[:, :, ::-1])
    if last is not None:
        cv2.imwrite(str(folder / "screen_last.png"), last[:, :, ::-1])
    return s


def _rewrite_log(folder: Path, s: RulerSession) -> None:
    rows = []
    for i in range(s.k):
        role, x, y = s.plan[i]
        row = {
            "image": f"{i + 1:03d}.jpg",
            "arm": s.arm,
            "joints": None,
            "role": role,
            "moved_mm": [x, y],  # 조각을 옮긴 것과 같은 양 (팔 방식이면 집게는 반대로)
        }
        if s.arm_steps:
            gx, gy, q = s.arm_steps[i]
            row.update(mode="arm", corner_mm=list(CORNER0), grip_mm=[gx, gy, ARM_Z], cmd_joints=q)
        else:
            row.update(mode="piece", corner_mm=[CORNER0[0] + x, CORNER0[1] + y])
        rows.append(row)
    (folder / "captures.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )


def _save_result(folder: Path, s: RulerSession) -> None:
    rows, sm = s.result
    (folder / "ruler_result.json").write_text(
        json.dumps({"rows": rows, "summary": sm}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps(sm, ensure_ascii=False))
    print(wc.verdict(sm))


def main(argv=None) -> int:
    import cv2

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=sorted(wc.SLOT), default="follower_1")
    ap.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
    ap.add_argument("--piece", help="조각 이름 (예: soma_l). 없으면 가장 큰 조각")
    ap.add_argument(
        "--mode",
        choices=("piece", "arm"),
        default="piece",
        help="piece = 조각을 손으로 옮김, arm = 조각 그대로 두고 한방에서 팔을 옮김",
    )
    ap.add_argument(
        "--auto", action="store_true", help="멈추면 자동으로 찍기 (기본: 스페이스로 찍기)"
    )
    ap.add_argument("--still-s", type=float, default=2.5, help="이만큼 멈춰 있으면 찍기 (초)")
    a = ap.parse_args(argv)
    why = gui_problem()
    if why:
        print(why)
        return 1
    cam = wc.open_wrist(a.arm, a.src)
    win = "wrist_ruler (#183)"

    def key(ms):
        k = cv2.waitKey(ms) & 0xFF
        try:  # 창 X 를 눌러 닫으면 끝
            if cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                return 27
        except cv2.error:
            return 27
        return k

    shown = {"n": 0}

    def show(bgr):
        cv2.imshow(win, bgr)
        shown["n"] += 1

    try:
        s = run(
            a, cam, wc.all_masks, show, lambda ms: key(ms) if shown["n"] else cv2.waitKey(ms) & 0xFF
        )
    finally:
        cam.close()
        cv2.destroyAllWindows()
    print(f"끝: {s.k}/{len(s.plan)}장")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
