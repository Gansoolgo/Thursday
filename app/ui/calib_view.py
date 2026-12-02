# ruff: noqa: E501  — 화면 안내 문장(한글)이 길어서 이 화면 파일만 줄 길이 검사를 풉니다 (views.py 와 같은 이유)
"""보정 실시간 창 — HP60C 위 · 측면을 끊김 없이 보면서 코너 마커 검사 · 보정값 재계산 (Issue #129, 방식 A).

한방 0-8 보정값 재계산의 [📺 보정 창 열기] 가 따로 실행한다. 직접 실행 (Thursday 폴더, 브리지 켜 둔 뒤):
    $env:PYTHONUTF8 = '1'; .venv\\Scripts\\python.exe -m app.ui.calib_view

- HP60C 는 브리지 공유 메모리로 읽어서 한방이 같은 카메라를 열고 있어도 같이 읽힌다 (충돌 없음).
- 화면마다: 초록 테두리 = 지금 찾은 마커, 빨간 + = 보정이 기대하는 코너 마커 자리, 마커별 어긋남(mm).
- [위 다시 계산] · [측면 다시 계산]: 최근 10장 평균으로 계산 (코너 마커 4개가 다 보일 때만).
  계산하면 그 보정으로 바로 다시 그려서 빨간 + 가 초록에 붙는지 보여 줌 (아직 저장 전).
- [저장]: 이 PC 에만 (logs/hanbang/camera_calibration.yaml). 팀 config/ 는 그대로. 한방은 0-8 [검사] 로 다시 확인.
- [닫기] · 창의 X · q · ESC: 끝 (저장 안 한 계산은 버림).
고칠 숫자: TILE_W · TILE_H (한 칸 크기), AVG_N (평균할 장수).
"""

from __future__ import annotations

import argparse
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.hw import camera as cm
from app.ui import devices as dv
from app.vision import table_calib as tc

WIN = "Thursday calibration"  # OpenCV 창 제목은 한글이 깨져서 영어
TILE_W, TILE_H = 640, 480
TEXT_H = 120  # 칸 아래 상태 글씨 줄 (4줄)
BAR_H = 64
AVG_N = 10
FONT = Path(r"C:\Windows\Fonts\malgun.ttf")
SOURCES = {"top": "hp60c:0", "side": "hp60c:1"}  # #37 번호 규칙: 0 = 위, 1 = 측면
BTN_COLOR = {"fit": (40, 90, 170), "save": (40, 130, 60), "close": (80, 80, 80)}


def buttons(width: int, can_save: bool) -> list[tuple[str, str, tuple[int, int, int, int], bool]]:
    """(이름, 글자, (x0, y0, x1, y1), 누를 수 있음). 좌표는 버튼 줄 안 기준."""
    pad, h, w = 10, BAR_H - 20, 200
    out, x = [], pad
    for slot in SOURCES:
        out.append(
            (f"fit_{slot}", f"{dv.cam_name(slot)} 다시 계산", (x, pad, x + w, pad + h), True)
        )
        x += w + pad
    out.append(("save", "저장 (이 PC)", (x, pad, x + 160, pad + h), can_save))
    out.append(("close", "닫기", (width - pad - 100, pad, width - pad, pad + h), True))
    return out


def hit(btns, x: int, y: int) -> str | None:
    for name, _l, (x0, y0, x1, y1), ok in btns:
        if ok and x0 <= x <= x1 and y0 <= y <= y1:
            return name
    return None


def status_lines(slot: str, r: dict, pending: dict | None) -> list[tuple[str, tuple]]:
    """칸 아래 글씨 (글자, 색 RGB)."""
    per = " · ".join(f"{i}번 {e}mm" for i, e in r["err_mm"].items()) or "-"
    head = {
        "ok": (f"[맞음] 보정 맞음 · 최대 {r['max_mm']} mm", (120, 230, 120)),
        "warn": (f"[틀어짐] 최대 {r['max_mm']} mm", (255, 170, 60)),
        "unknown": ("[모름] 코너 마커 2개 미만 — 판단 못 함", (200, 200, 200)),
        "none": ("[없음] 보정값 없음", (200, 200, 200)),
    }[r["status"]]
    lines = [head, (f"마커별: {per}", (220, 220, 220))]
    miss = (
        f"안 보임 {r['missing']} — 팔 · 손 · 물건을 치우면 다시 계산 가능"
        if r["missing"]
        else "4개 다 보임 → 다시 계산 가능"
    )
    lines.append((miss, (180, 180, 180)))
    lines.append((tc.used_text(r) or "기준 값 없음", (150, 170, 200)))  # 어느 파일 · 언제 값 (#133)
    if pending:
        lines[0] = (
            f"[새 보정 · 저장 전] 맞춘 오차 최대 {pending['fit_err_max_mm']} mm · "
            f"holdout 최대 {pending.get('holdout_err_max_mm', '-')} mm · " + head[0],
            (120, 200, 255),
        )
    return lines


class CalibWindow:
    def __init__(self):
        self.cams = {s: cm.HP60CCamera(int(src.split(":")[1])) for s, src in SOURCES.items()}
        for c in self.cams.values():
            c.open()
        self.hist = {s: deque(maxlen=AVG_N) for s in SOURCES}  # 최근 검출 (평균용)
        self.last_img = {s: None for s in SOURCES}
        self.last_sample = {s: None for s in SOURCES}
        self.fps = {s: [0, time.time(), 0.0] for s in SOURCES}
        self.pending: dict[str, dict] = {}  # 다시 계산했지만 아직 저장 안 한 값
        self.swap_warn: dict[str, str] = {}  # 위 · 측면이 바뀐 것 같다는 경고 (#133)
        self.swap_ok = False
        self.msg, self.msg_t = "", 0.0
        self.click = None
        try:
            self.font = ImageFont.truetype(str(FONT), 17)
            self.font_b = ImageFont.truetype(str(FONT), 19)
        except OSError:
            self.font = self.font_b = ImageFont.load_default()

    def cfg(self) -> dict:
        cfg = tc.load()
        for slot, p in self.pending.items():  # 저장 전 새 보정으로 미리 보기
            cfg["cameras"][tc.CAM_KEY[slot]] = {**cfg["cameras"].get(tc.CAM_KEY[slot], {}), **p}
        return cfg

    def _read(self, slot: str):
        rgb, _ = self.cams[slot].read()
        if rgb is None:
            return self.last_img[slot]
        s = rgb[::40, ::40]
        if self.last_sample[slot] is None or not np.array_equal(s, self.last_sample[slot]):
            self.last_sample[slot] = s.copy()
            self.last_img[slot] = rgb
            f = self.fps[slot]
            f[0] += 1
            self.hist[slot].append(tc.detect(rgb))  # 새 그림만 평균에 넣음
        f = self.fps[slot]
        if time.time() - f[1] >= 1.0:
            f[2], f[0], f[1] = f[0] / (time.time() - f[1]), 0, time.time()
        return self.last_img[slot]

    def _tile(self, slot: str, cfg: dict):
        rgb = self._read(slot)
        if rgb is None:
            img = np.zeros((TILE_H, TILE_W, 3), np.uint8)
            return img, None
        det = self.hist[slot][-1] if self.hist[slot] else {}
        img = cv2.resize(tc.overlay(rgb, det, cfg, slot), (TILE_W, TILE_H))
        return img, tc.check(det, cfg, slot)

    def _say(self, m: str) -> None:
        self.msg, self.msg_t = m, time.time()

    def _fit(self, slot: str) -> None:
        if len(self.hist[slot]) < 3:
            self._say(f"{dv.cam_name(slot)}: 화면이 아직 안 옵니다")
            return
        res = tc.recalibrate(tc.average(list(self.hist[slot])), tc.load()["markers"])
        if not res["ok"]:
            self._say(f"{dv.cam_name(slot)}: {res['reason']}")
            return
        self.pending[slot] = res
        swap = tc.swap_check(res, tc.team_only(), slot)  # 위 · 측면 바뀜 확인 (#133)
        if swap:
            self.swap_warn[slot] = swap
            self._say(f"⚠ {dv.cam_name(slot)}: {swap}")
            return
        self.swap_warn.pop(slot, None)
        self._say(
            f"{dv.cam_name(slot)}: 새 보정 계산됨 (맞춘 오차 최대 {res['fit_err_max_mm']} mm) — [저장] 해야 적용"
        )

    def _save(self) -> None:
        if self.swap_warn and not self.swap_ok:  # 바뀐 것 같으면 한 번 더 눌러야 저장
            self.swap_ok = True
            self._say(
                "위 · 측면이 바뀐 것 같다는 경고가 있어요. 화면을 확인했으면 [저장] 을 한 번 더"
            )
            return
        self.swap_ok, self.swap_warn = False, {}
        for slot, res in self.pending.items():
            tc.save_local(slot, res)
        names = ", ".join(dv.cam_name(s) for s in self.pending)
        self.pending = {}
        self._say(f"저장함: {names} → logs/hanbang/camera_calibration.yaml (한방 0-8 에서 [검사])")

    def frame(self) -> np.ndarray:
        cfg = self.cfg()
        tiles, texts = [], []
        for slot in SOURCES:
            img, r = self._tile(slot, cfg)
            tiles.append(img)
            texts.append((slot, r))
        top = np.hstack(tiles)
        w = top.shape[1]
        pil = Image.fromarray(np.vstack([top, np.full((TEXT_H + BAR_H, w, 3), 30, np.uint8)]))
        d = ImageDraw.Draw(pil)
        for k, (slot, r) in enumerate(texts):
            x0 = k * TILE_W
            label = f"{dv.cam_name(slot)} · HP60C {SOURCES[slot][-1]} · {self.fps[slot][2]:.0f} fps"
            d.rectangle(
                [x0, 0, x0 + d.textlength(label, font=self.font_b) + 16, 28], fill=(0, 0, 0)
            )
            d.text((x0 + 8, 3), label, font=self.font_b, fill=(255, 255, 0))
            if r is None:
                d.text(
                    (x0 + 10, TILE_H + 8),
                    "화면이 안 옵니다 (브리지 · 케이블 확인)",
                    font=self.font,
                    fill=(255, 120, 120),
                )
                continue
            for i, (t, col) in enumerate(status_lines(slot, r, self.pending.get(slot))):
                d.text((x0 + 10, TILE_H + 6 + i * 27), t, font=self.font, fill=col)
        y0 = TILE_H + TEXT_H
        for name, label, (bx0, by0, bx1, by1), ok in buttons(w, bool(self.pending)):
            col = BTN_COLOR.get(name.split("_")[0], (80, 80, 80)) if ok else (55, 55, 55)
            d.rounded_rectangle(
                [bx0, y0 + by0, bx1, y0 + by1], 8, fill=col, outline=(200, 200, 200)
            )
            tw = d.textlength(label, font=self.font_b)
            d.text(
                (bx0 + (bx1 - bx0 - tw) / 2, y0 + by0 + 9),
                label,
                font=self.font_b,
                fill=(255, 255, 255) if ok else (140, 140, 140),
            )
        if self.msg and time.time() - self.msg_t < 6:
            d.text(
                (buttons(w, True)[2][2][2] + 20, y0 + 22),
                self.msg,
                font=self.font,
                fill=(150, 230, 150),
            )
        return np.asarray(pil)[:, :, ::-1].copy()

    def _mouse(self, event, x, y, _f, _p) -> None:
        if event == cv2.EVENT_LBUTTONDOWN:
            self.click = (x, y)

    def run(self) -> None:
        cv2.namedWindow(WIN, cv2.WINDOW_AUTOSIZE)
        cv2.setMouseCallback(WIN, self._mouse)
        try:
            while True:
                img = self.frame()
                cv2.imshow(WIN, img)
                k = cv2.waitKey(15) & 0xFF
                if k in (27, ord("q")) or cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:
                    break
                if self.click:
                    x, y = self.click
                    self.click = None
                    name = hit(buttons(img.shape[1], bool(self.pending)), x, y - TILE_H - TEXT_H)
                    if name == "close":
                        break
                    if name == "save":
                        self._save()
                    elif name and name.startswith("fit_"):
                        self._fit(name[4:])
        finally:
            for c in self.cams.values():
                c.close()
            cv2.destroyAllWindows()


def main(argv=None) -> None:
    argparse.ArgumentParser(description="보정 실시간 창 (HP60C 위 · 측면)").parse_args(argv)
    CalibWindow().run()


if __name__ == "__main__":
    main()
