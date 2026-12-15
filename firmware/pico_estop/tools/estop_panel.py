"""Pico 비상 정지 패널 (GUI) — 노트북 쪽 (#13).

쓰기 (저장소 맨 위에서, pyserial 이 있는 Python):
    python firmware/pico_estop/tools/estop_panel.py   # Pico 포트는 USB 인터페이스 번호로 찾음
    python firmware/pico_estop/tools/estop_panel.py --port COM10

보이는 것: 큰 상태 배너(정상 / 정지 + 원인 · 정지한 시간), 비상 정지 · 풀기 버튼 · 위험 신호,
heartbeat, 팔별 카드(넘김 · 막음 · 마지막 정지 시간), 색으로 나눈 기록.
할 수 있는 것: [노트북에서 정지] · heartbeat 켜기/끄기. **풀기는 Pico 의 실물 풀기 버튼으로만.**
팔은 움직이지 않는다 (Pico 에 정지 · heartbeat 만 보냄). tkinter 만 쓴다 (따로 설치 없음).
"""

from __future__ import annotations

import argparse
import queue
import sys
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import motion_test as mt  # noqa: E402
import pico_link as pl  # noqa: E402

REASON_TEXT = {
    "BUTTON": "비상 정지 버튼",
    "DANGER": "위험 신호",
    "HOST": "노트북 정지",
    "HEARTBEAT": "heartbeat 끊김",
    "WATCHDOG": "Pico 재시작",
}
STATUS_EVERY_S = 2.0

# 색 (밝은 바탕 + 흰 카드)
BG = "#f3f5f8"
CARD = "#ffffff"
LINE = "#e3e7ee"
INK = "#1f2933"
SUB = "#6b7785"
GREEN, GREEN_SOFT = "#16a34a", "#dcfce7"
RED, RED_SOFT, RED_DARK = "#dc2626", "#fee2e2", "#b91c1c"
AMBER, AMBER_SOFT = "#d97706", "#fef3c7"
GRAY, GRAY_SOFT = "#94a3b8", "#eef1f5"
FONT = "Malgun Gothic"
K = 1.0  # 화면 배율 (고해상도면 1.5 등). main() 에서 정함


def px(v: float) -> int:
    """96dpi 기준 픽셀 → 지금 화면 픽셀 (글자와 같이 커지게)."""
    return int(round(v * K))


def reasons_text(reasons: list[str]) -> str:
    return ", ".join(REASON_TEXT.get(r, r) for r in reasons) or "-"


def since_text(seconds: float) -> str:
    """정지한 지 얼마나 됐나: 8초 · 2분 5초 · 1시간 3분."""
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}초"
    if s < 3600:
        return f"{s // 60}분 {s % 60}초"
    return f"{s // 3600}시간 {s % 3600 // 60}분"


# ---------------- 둥근 모양 위젯 (Canvas) ----------------
def round_rect(cv: tk.Canvas, x0, y0, x1, y1, r, **kw):
    r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]  # fmt: skip
    return cv.create_polygon(pts, smooth=True, **kw)


class Pill(tk.Canvas):
    """둥근 이름표 (상태 표시)."""

    def __init__(self, master, width=150, height=34, **kw):
        width, height = px(width), px(height)
        super().__init__(master, width=width, height=height, bg=CARD, highlightthickness=0, **kw)
        self.w, self.h = width, height
        self.set("-", GRAY_SOFT, SUB)

    def set(self, text, fill, fg):
        self.delete("all")
        round_rect(self, 1, 1, self.w - 1, self.h - 1, self.h / 2, fill=fill, outline="")
        d = px(5)
        self.create_oval(
            px(16) - d, self.h / 2 - d, px(16) + d, self.h / 2 + d, fill=fg, outline=""
        )
        self.create_text(
            px(30), self.h / 2, text=text, fill=fg, font=(FONT, 11, "bold"), anchor="w"
        )


class RoundButton(tk.Canvas):
    """둥근 버튼 (마우스를 올리면 진해짐)."""

    def __init__(self, master, text, command, fill, hover, width=260, height=52, bg=CARD,
                 size=14):  # fmt: skip
        width, height = px(width), px(height)
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0,
                         cursor="hand2")  # fmt: skip
        self.text, self.command, self.fill, self.hover = text, command, fill, hover
        self.size = size
        self.w, self.h = width, height
        self._draw(fill)
        self.bind("<Enter>", lambda _e: self._draw(self.hover))
        self.bind("<Leave>", lambda _e: self._draw(self.fill))
        self.bind("<ButtonRelease-1>", lambda _e: self.command())

    def _draw(self, color):
        self.delete("all")
        round_rect(self, 1, 1, self.w - 1, self.h - 1, px(14), fill=color, outline="")
        self.create_text(self.w / 2, self.h / 2, text=self.text, fill="white",
                         font=(FONT, self.size, "bold"))  # fmt: skip


class Switch(tk.Canvas):
    """켜기/끄기 스위치."""

    def __init__(self, master, command, bg=CARD):
        super().__init__(master, width=px(52), height=px(28), bg=bg, highlightthickness=0,
                         cursor="hand2")  # fmt: skip
        self.on, self.command = False, command
        self._draw()
        self.bind("<ButtonRelease-1>", self._toggle)

    def _toggle(self, _e=None):
        self.on = not self.on
        self._draw()
        self.command(self.on)

    def _draw(self):
        self.delete("all")
        w, h = px(52), px(28)
        round_rect(
            self, 1, 1, w - 1, h - 1, h / 2, fill=GREEN if self.on else "#cbd5e1", outline=""
        )
        x = w - h / 2 if self.on else h / 2
        r = h / 2 - px(4)
        self.create_oval(x - r, h / 2 - r, x + r, h / 2 + r, fill="white", outline="")

    def set(self, on: bool):
        self.on = on
        self._draw()


def card(master, title: str | None = None) -> tk.Frame:
    """흰 카드 + 위쪽 제목. 안쪽 프레임을 돌려준다."""
    outer = tk.Frame(master, bg=CARD, highlightthickness=1, highlightbackground=LINE)
    outer.pack(fill="x", pady=(0, 12))
    if title:
        tk.Label(outer, text=title, bg=CARD, fg=SUB, font=(FONT, 10, "bold")).pack(
            anchor="w", padx=16, pady=(12, 0)
        )
    inner = tk.Frame(outer, bg=CARD)
    inner.pack(fill="both", expand=True, padx=16, pady=(8, 14))
    return inner


# ---------------- 패널 ----------------
class Panel:
    def __init__(self, root: tk.Tk, link: pl.PicoLink):
        self.root, self.link = root, link
        self.last_state = None
        self.stop_since: float | None = None
        self.last_status_t = 0.0
        root.title("Thursday · Pico 비상 정지")
        root.geometry(f"{px(1120)}x{px(840)}")
        root.minsize(px(1000), px(810))
        root.configure(bg=BG)

        # 머리줄
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=16, pady=(16, 12))
        tk.Label(head, text="Pico 비상 정지", bg=BG, fg=INK, font=(FONT, 18, "bold")).pack(
            side="left"
        )
        tk.Label(head, text="  Thursday · #13", bg=BG, fg=SUB, font=(FONT, 11)).pack(
            side="left", pady=(6, 0)
        )
        self.conn = tk.Label(head, text="● 연결 중…", bg=BG, fg=SUB, font=(FONT, 11, "bold"))
        self.conn.pack(side="right")

        # 상태 배너
        # 두 칸: 왼쪽 = 상태 · 입력 · 조작, 오른쪽 = 팔 · 기록
        self.foot = tk.Label(root, text="", anchor="w", bg=BG, fg=SUB, font=(FONT, 9))
        self.foot.pack(side="bottom", fill="x", padx=18, pady=(0, 10))
        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=16)
        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 6))
        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(6, 0))

        self.hero = tk.Frame(left, bg=GRAY, height=px(150))
        self.hero.pack(fill="x", pady=(0, 12))
        self.hero.pack_propagate(False)
        self.hero_icon = tk.Label(self.hero, text="…", bg=GRAY, fg="white", font=(FONT, 44, "bold"))
        self.hero_icon.pack(side="left", padx=(28, 16))
        box = tk.Frame(self.hero, bg=GRAY)
        box.pack(side="left", fill="y", pady=px(26))
        self.hero_title = tk.Label(
            box, text="연결 중", bg=GRAY, fg="white", font=(FONT, 28, "bold")
        )
        self.hero_title.pack(anchor="w")
        self.hero_sub = tk.Label(box, text="", bg=GRAY, fg="white", font=(FONT, 13))
        self.hero_sub.pack(anchor="w", pady=(4, 0))
        self._hero_widgets = (self.hero, self.hero_icon, box, self.hero_title, self.hero_sub)

        # 입력
        inp = card(left, "Pico 입력")
        self.pills = {}
        for col, (key, name, hint) in enumerate(
            (
                ("estop", "비상 정지 버튼", "GP14 · NC"),
                ("release", "풀기 버튼", "GP17 · NO"),
                ("danger", "위험 신호", "GP16 · 비움"),
            )
        ):
            cell = tk.Frame(inp, bg=CARD)
            cell.grid(row=0, column=col, sticky="w", padx=(0, 18))
            tk.Label(cell, text=name, bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(anchor="w")
            tk.Label(cell, text=hint, bg=CARD, fg=SUB, font=(FONT, 9)).pack(anchor="w", pady=(0, 6))
            pill = Pill(cell, width=180)
            pill.pack(anchor="w")
            self.pills[key] = pill
            inp.columnconfigure(col, weight=1)

        # 조작
        ctl = card(left, "조작")
        RoundButton(ctl, "■  노트북에서 정지", self.on_stop, RED, RED_DARK, width=280).pack(
            side="left"
        )
        hb = tk.Frame(ctl, bg=CARD)
        hb.pack(side="left", padx=(28, 0))
        row = tk.Frame(hb, bg=CARD)
        row.pack(anchor="w")
        self.switch = Switch(row, self.on_hb)
        self.switch.set(self.link.hb_enabled)
        self.switch.pack(side="left")
        tk.Label(row, text="  heartbeat 보내기", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(
            side="left"
        )
        row2 = tk.Frame(hb, bg=CARD)
        row2.pack(anchor="w", pady=(6, 0))
        tk.Label(row2, text="끊기면 정지", bg=CARD, fg=SUB, font=(FONT, 10)).pack(side="left")
        self.hb_ms = tk.IntVar(value=500)
        tk.Spinbox(row2, from_=200, to=5000, increment=100, width=6, textvariable=self.hb_ms,
                   font=(FONT, 10), relief="flat", bg=GRAY_SOFT, justify="center").pack(
            side="left", padx=6)  # fmt: skip
        tk.Label(row2, text="ms", bg=CARD, fg=SUB, font=(FONT, 10)).pack(side="left")
        tk.Label(
            ctl.master,
            text="🔒 풀기는 Pico 의 실물 풀기 버튼으로만 — 비상 정지 버튼을 돌려 올린 뒤 누릅니다.",
            bg=CARD, fg=SUB, font=(FONT, 10),
        ).pack(anchor="w", padx=16, pady=(0, 12))  # fmt: skip

        # 팔
        arms = card(right, "팔 (서보 버스)")
        self.arm_labels = {}
        for col, arm in enumerate(("follower_1", "follower_2")):
            box = tk.Frame(arms, bg=GRAY_SOFT)
            box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
            arms.columnconfigure(col, weight=1)
            tk.Label(
                box, text=f"팔로워 {col + 1}", bg=GRAY_SOFT, fg=INK, font=(FONT, 12, "bold")
            ).grid(row=0, column=0, columnspan=3, sticky="w", padx=14, pady=(10, 4))
            labels = {}
            for c in range(3):
                box.columnconfigure(c, weight=1)
            for c, (key, name) in enumerate(
                (("forwarded", "넘긴 패킷"), ("blocked", "막은 쓰기"), ("hold", "마지막 정지"))
            ):
                tk.Label(box, text=name, bg=GRAY_SOFT, fg=SUB, font=(FONT, 9)).grid(
                    row=1, column=c, sticky="w", padx=14
                )
                v = tk.Label(box, text="-", bg=GRAY_SOFT, fg=INK, font=(FONT, 15, "bold"))
                v.grid(row=2, column=c, sticky="w", padx=14)
                labels[key] = v
            note = tk.Label(box, text="", bg=GRAY_SOFT, fg=SUB, font=(FONT, 9))
            note.grid(row=3, column=2, sticky="w", padx=14, pady=(0, 12))
            labels["hold_note"] = note
            tk.Label(box, text="", bg=GRAY_SOFT).grid(row=3, column=0, pady=(0, 12))
            self.arm_labels[arm] = labels

        # 움직임 시험 (사람이 버튼을 눌러야 움직임)
        # 직접 모드: Pico 없이 기판(점퍼 B) USB 에 바로 → 정지는 노트북 소프트웨어가
        self.direct_mode = False
        self.sw_stop, self.sw_stop_t = False, None
        self.board_serials = mt.board_serials()
        self.direct_arm = None
        self.motion = mt.MotionWorker(
            self._find_follower_port,
            self._motion_stopped,
            lambda: self.sw_stop_t if self.direct_mode else self.link.state.stop_t,
            lambda: self.link.state.arms.get("follower_1", {}).get("blocked"),
            lambda: self.link.send("STATUS"),
        )
        mv = card(left, "움직임 시험 · 팔로워 1 — 왕복하다가 비상 정지로 서는지")
        BLUE, BLUE_DARK = "#2563eb", "#1d4ed8"
        SLATE, SLATE_DARK = "#64748b", "#475569"

        def small(master, text, cmd, fill, hover, w=120):
            return RoundButton(master, text, cmd, fill, hover, width=w, height=36, size=10)

        r1 = tk.Frame(mv, bg=CARD)
        r1.pack(fill="x")
        on = small(r1, "토크 켜기", lambda: self.motion.torque(True), SLATE, SLATE_DARK)
        on.pack(side="left")
        small(r1, "토크 끄기", self.on_torque_off, SLATE, SLATE_DARK).pack(side="left", padx=8)
        tk.Label(r1, text="끄기 전에 팔을 손으로 받치기", bg=CARD, fg=SUB,
                 font=(FONT, 9)).pack(side="left", padx=4)  # fmt: skip
        self.pose_labels = []
        for slot in (0, 1):
            r = tk.Frame(mv, bg=CARD)
            r.pack(fill="x", pady=(8, 0))
            small(r, f"자세 {slot + 1} 저장", lambda s=slot: self.motion.save_pose(s),
                  BLUE, BLUE_DARK).pack(side="left")  # fmt: skip
            lb = tk.Label(r, text="저장 안 됨", bg=CARD, fg=SUB, font=("Consolas", 9))
            lb.pack(side="left", padx=10)
            self.pose_labels.append(lb)
        r3 = tk.Frame(mv, bg=CARD)
        r3.pack(fill="x", pady=(10, 0))
        tk.Label(r3, text="속도", bg=CARD, fg=INK, font=(FONT, 10, "bold")).pack(side="left")
        self.speed = tk.IntVar(value=mt.SPEED_DEFAULT)
        tk.Scale(r3, from_=mt.SPEED_MIN, to=mt.SPEED_MAX, resolution=10, orient="horizontal",
                 variable=self.speed, showvalue=True, length=px(170), bg=CARD, fg=INK,
                 highlightthickness=0, troughcolor=GRAY_SOFT, font=(FONT, 8),
                 command=lambda v: setattr(self.motion, "speed", int(float(v)))).pack(
            side="left", padx=(6, 12))  # fmt: skip
        small(r3, "▶  왕복 시작", self.motion.start, GREEN, "#15803d", w=130).pack(side="left")
        small(r3, "멈춤", self.motion.halt, SLATE, SLATE_DARK, w=70).pack(side="left", padx=8)
        r5 = tk.Frame(mv, bg=CARD)
        r5.pack(fill="x", pady=(8, 0))
        tk.Label(r5, text="서보 경로", bg=CARD, fg=INK, font=(FONT, 10, "bold")).pack(side="left")
        self.mode_var = tk.StringVar(value="pico")
        for val, txt in (
            ("pico", "Pico 거쳐 (점퍼 A)"),
            ("direct", "직접 · 기판 USB (점퍼 B, Pico 없음)"),
        ):
            tk.Radiobutton(r5, text=txt, value=val, variable=self.mode_var, command=self.on_mode,
                           bg=CARD, fg=INK, activebackground=CARD, font=(FONT, 9)).pack(
                side="left", padx=(8, 0))  # fmt: skip
        small(r5, "소프트 정지 풀기", self.on_sw_release, SLATE, SLATE_DARK, w=130).pack(
            side="right"
        )
        r4 = tk.Frame(mv, bg=CARD)
        r4.pack(fill="x", pady=(8, 0))
        self.stream_var = tk.BooleanVar(value=False)
        self.stream_check = tk.Checkbutton(
            r4,
            text="정지 중에도 계속 보내기 (막기 시험 · 20ms 마다 쓰기, 풀리면 바로 세우고 끝냄)",
            variable=self.stream_var,
            command=lambda: setattr(self.motion, "stream", self.stream_var.get()),
            bg=CARD, fg=INK, activebackground=CARD, font=(FONT, 9), anchor="w",
        )  # fmt: skip
        self.stream_check.pack(side="left")
        self.motion_status = tk.Label(mv, text="", bg=CARD, fg=SUB, font=(FONT, 9))
        self.motion_status.pack(anchor="w", pady=(6, 0))

        # 기록
        lg_outer = tk.Frame(right, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        lg_outer.pack(fill="both", expand=True, pady=(0, 12))
        tk.Label(lg_outer, text="기록", bg=CARD, fg=SUB, font=(FONT, 10, "bold")).pack(
            anchor="w", padx=16, pady=(12, 4)
        )
        self.log = tk.Text(lg_outer, bg=CARD, fg=INK, relief="flat", font=(FONT, 10), height=8,
                           wrap="none", padx=16, pady=4, cursor="arrow")  # fmt: skip
        self.log.pack(fill="both", expand=True, pady=(0, 10))
        for tag, color in (("stop", RED), ("run", GREEN), ("warn", AMBER), ("info", SUB)):
            self.log.tag_configure(tag, foreground=color)
        self.log.tag_configure("time", foreground="#9aa5b1", font=("Consolas", 10))
        self.log.configure(state="disabled")

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.tick)

    # ----- 조작 -----
    def _find_follower_port(self):
        if self.direct_mode:
            from serial.tools import list_ports

            found = mt.find_board_port(list_ports.comports(), self.board_serials)
            if not found:
                return None
            arm, port = found
            if arm != self.direct_arm:
                self.direct_arm = arm
                self.motion.events.put(("info", f"직접 연결: {arm} 기판 ({port})"))
            return port
        return pl.scan().get("follower_1")

    def _motion_stopped(self) -> bool:
        if self.direct_mode:
            return self.sw_stop
        return not (self.link.state.connected and self.link.state.state == "RUN")

    def on_mode(self):
        direct = self.mode_var.get() == "direct"
        if self.motion.running:
            self.mode_var.set("direct" if self.direct_mode else "pico")
            self.add_log("움직이는 중에는 경로를 못 바꿈 — 멈춤 먼저", "warn")
            return
        self.direct_mode = direct
        self.motion.software_stop = direct
        self.sw_stop, self.sw_stop_t = False, None
        if direct:  # 막아 줄 Pico 가 없으니 계속 보내기는 끈다
            self.stream_var.set(False)
            self.motion.stream = False
            self.stream_check.configure(state="disabled")
        else:
            self.stream_check.configure(state="normal")
        self.motion.reconnect()
        self.add_log(
            "서보 경로: 직접 (기판 USB) — 정지는 [노트북에서 정지]"
            if direct
            else "서보 경로: Pico 거쳐",
            "info",
        )

    def on_sw_release(self):
        if not self.direct_mode:
            self.add_log("Pico 경로에서는 Pico 의 실물 풀기 버튼으로만 풉니다", "warn")
            return
        if self.sw_stop:
            self.sw_stop, self.sw_stop_t = False, None
            self.add_log("소프트 정지 풀림 — 왕복 시작을 다시 눌러야 움직임", "run")

    def on_stop(self):
        if self.direct_mode:  # Pico 없이: 이 프로그램이 세운다
            self.sw_stop_t = time.perf_counter()
            self.sw_stop = True
            self.add_log("노트북 정지 (소프트웨어) — 이 프로그램이 위치를 읽어 세움", "stop")
            return
        ok = self.link.stop("panel")
        self.add_log(
            "노트북에서 정지를 보냄" if ok else "정지를 못 보냄 (연결 안 됨)",
            "stop" if ok else "warn",
        )

    def on_hb(self, on: bool):
        ms = max(200, int(self.hb_ms.get() or 500))
        self.link.set_heartbeat(on, ms)
        self.add_log(
            f"heartbeat 켬 — {ms}ms 넘게 끊기면 Pico 가 정지" if on else "heartbeat 끔", "info"
        )

    def on_torque_off(self):
        from tkinter import messagebox

        if messagebox.askokcancel("토크 끄기", "토크를 끄면 팔이 처집니다. 팔을 손으로 받쳤나요?"):
            self.motion.torque(False)

    def on_close(self):
        if (
            self.link.hb_enabled
        ):  # 정상 종료면 heartbeat 검사도 끄고 닫음 (멈춤 · 강제 종료는 Pico 가 정지)
            self.link.set_heartbeat(False)
            time.sleep(0.1)
        self.motion.halt()
        self.link.close()
        self.root.destroy()

    # ----- 기록 -----
    def add_log(self, text: str, tag: str = "info"):
        self.log.configure(state="normal")
        self.log.insert("1.0", f"{text}\n", tag)
        self.log.insert("1.0", f"{time.strftime('%H:%M:%S')}   ", "time")
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 300:
            self.log.delete("301.0", "end")
        self.log.configure(state="disabled")

    def handle(self, ev: dict):
        k = ev["kind"]
        if k == "state":
            key = (ev["state"], tuple(ev["reasons"]))
            if key != self.last_state:
                was_run = self.last_state is None or self.last_state[0] != "STOP"
                self.last_state = key
                if ev["state"] == "RUN":
                    self.stop_since = None
                    self.add_log("정상 — 움직일 수 있음", "run")
                else:
                    if was_run:
                        self.stop_since = time.time()
                    self.add_log(f"정지 — {reasons_text(ev['reasons'])}", "stop")
        elif k == "hold":
            self.add_log(
                f"{ev['arm']} 세움 · 모터 {ev['ok']}/{ev['total']} · {ev['us'] / 1000:.1f}ms",
                "stop" if ev["ok"] == ev["total"] and ev["total"] else "warn",
            )
        elif k == "release_blocked":
            self.add_log(f"풀기 거부 — 아직 {reasons_text(ev['reasons'])}", "warn")
        elif k == "connected":
            self.add_log(f"Pico 연결됨 ({ev['port']})", "info")
        elif k == "disconnected":
            self.add_log(f"연결 끊김 — {ev['text']}", "warn")
        elif k == "err" and ev.get("text"):
            self.add_log(ev["text"], "warn")

    # ----- 화면 갱신 -----
    def tick(self):
        try:
            while True:
                self.handle(self.link.events.get_nowait())
        except queue.Empty:
            pass
        try:
            while True:
                kind, text = self.motion.events.get_nowait()
                self.add_log(text, kind)
        except queue.Empty:
            pass
        for lb, pose in zip(self.pose_labels, self.motion.poses, strict=True):
            lb.configure(text=mt.pose_text(pose), fg=INK if pose else SUB)
        self.motion_status.configure(
            text=f"상태: {self.motion.status}", fg=GREEN if self.motion.running else SUB
        )
        if self.link.state.connected and time.time() - self.last_status_t > STATUS_EVERY_S:
            self.last_status_t = time.time()
            self.link.send("STATUS")
        self.redraw()
        self.root.after(100, self.tick)

    def _hero(self, color, icon, title, sub):
        for w in self._hero_widgets:
            w.configure(bg=color)
        self.hero_icon.configure(text=icon)
        self.hero_title.configure(text=title)
        self.hero_sub.configure(text=sub)

    def redraw(self):
        s = self.link.state
        if self.direct_mode:  # Pico 없이 기판에 바로 — 정지는 노트북 소프트웨어만
            if self.sw_stop:
                self._hero(RED, "■", "정지 (소프트웨어)", "직접 모드 · [소프트 정지 풀기] 로 풂")
            else:
                self._hero(
                    AMBER, "!", "직접 모드", "Pico 없음 · 정지는 [노트북에서 정지] 뿐 (12V 가까이)"
                )
            self.conn.configure(text="● 직접 · 기판 USB", fg=AMBER)
        elif not s.connected:
            self._hero(GRAY, "…", "연결 안 됨", s.error or "Pico 를 찾는 중")
            self.conn.configure(text="● 연결 안 됨", fg=GRAY)
        else:
            self.conn.configure(text=f"● 연결됨 · {s.port}", fg=GREEN)
            if s.state == "RUN":
                self._hero(
                    GREEN, "✓", "정상", "움직일 수 있음 · 위험 신호가 오면 Pico 가 바로 세웁니다"
                )
            elif s.state == "STOP":
                since = (
                    f" · {since_text(time.time() - self.stop_since)}째" if self.stop_since else ""
                )
                self._hero(RED, "■", "정지", f"원인: {reasons_text(s.reasons)}{since}")
        p = s.pins
        if p:
            if p["estop_open"]:
                self.pills["estop"].set("눌림 · 정지", RED_SOFT, RED)
            else:
                self.pills["estop"].set("올라옴", GREEN_SOFT, GREEN)
            if p["release_down"]:
                self.pills["release"].set("누르는 중", AMBER_SOFT, AMBER)
            else:
                self.pills["release"].set("안 누름", GRAY_SOFT, SUB)
            if p["danger"]:
                self.pills["danger"].set("위험", RED_SOFT, RED)
            else:
                self.pills["danger"].set("없음", GREEN_SOFT, GREEN)
        for arm, labels in self.arm_labels.items():
            a, h = s.arms.get(arm, {}), s.holds.get(arm)
            labels["forwarded"].configure(text=f"{a['forwarded']:,}" if "forwarded" in a else "-")
            labels["blocked"].configure(text=f"{a['blocked']:,}" if "blocked" in a else "-")
            if h:
                ok = h["ok"] == h["total"] and h["total"]
                labels["hold"].configure(text=f"{h['us'] / 1000:.1f}ms", fg=INK if ok else AMBER)
                labels["hold_note"].configure(
                    text=f"모터 {h['ok']}/{h['total']} 세움", fg=SUB if ok else AMBER
                )
        hb = f"heartbeat {'켬' if self.link.hb_enabled else '끔'} (Pico 검사 {s.hb_timeout_ms}ms)"
        self.foot.configure(text=f"{hb}   ·   루프 한 바퀴 최대 {s.loop_max_us / 1000:.1f}ms")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Pico 비상 정지 패널 (#13)")
    ap.add_argument("--port", help="제어 포트 (없으면 USB 인터페이스 번호로 찾음)")
    args = ap.parse_args(argv)
    link = pl.PicoLink(args.port)
    link.start()
    root = make_root()
    Panel(root, link)
    root.mainloop()


def make_root() -> tk.Tk:
    """고해상도 화면에서 흐리지 않게 창을 만들고, 화면 배율 K 를 정한다."""
    global K
    try:
        from ctypes import windll

        windll.shcore.SetProcessDpiAwareness(1)  # 창을 만들기 전에
    except Exception:
        pass
    root = tk.Tk()
    K = root.winfo_fpixels("1i") / 96.0
    # 창 아이콘 (노란 안전모). exe 로 묶으면 압축 푼 임시 폴더(sys._MEIPASS)에 있다
    icon = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "helmet.ico"
    try:
        root.iconbitmap(default=str(icon))
    except Exception:
        pass  # 아이콘이 없어도 패널은 뜬다
    return root


if __name__ == "__main__":
    main()
