"""Pico 비상 정지 패널 (GUI) — 노트북 쪽 (#13).

쓰기 (저장소 맨 위에서, pyserial 이 있는 Python):
    python firmware/pico_estop/tools/estop_panel.py   # Pico 포트는 USB 인터페이스 번호로 찾음
    python firmware/pico_estop/tools/estop_panel.py --port COM10

보이는 것: 큰 상태(초록 RUN / 빨강 STOP + 원인), 비상 정지 버튼 · 풀기 버튼 · 위험 신호,
heartbeat, 팔별 숫자(넘김 · 막음 · 마지막 정지 시간), 기록.
할 수 있는 것: [노트북에서 정지] · heartbeat 켜기/끄기. **풀기는 Pico 의 실물 풀기 버튼으로만.**
팔은 움직이지 않는다 (Pico 에 정지 · heartbeat 만 보냄).
"""

from __future__ import annotations

import argparse
import queue
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pico_link as pl  # noqa: E402

REASON_TEXT = {
    "BUTTON": "비상 정지 버튼",
    "DANGER": "위험 신호",
    "HOST": "노트북 정지",
    "HEARTBEAT": "heartbeat 끊김",
    "WATCHDOG": "Pico 재시작",
}
GREEN, RED, GRAY, AMBER = "#1e8e3e", "#d93025", "#9aa0a6", "#f29900"
STATUS_EVERY_S = 2.0


def reasons_text(reasons: list[str]) -> str:
    return ", ".join(REASON_TEXT.get(r, r) for r in reasons) or "-"


class Panel:
    def __init__(self, root: tk.Tk, link: pl.PicoLink):
        self.root, self.link = root, link
        self.last_state = None
        self.last_status_t = 0.0
        root.title("Thursday Pico 비상 정지")
        root.geometry("760x620")
        root.minsize(680, 560)
        font = ("Malgun Gothic", 11)
        big = ("Malgun Gothic", 30, "bold")

        # 상태 (크게)
        self.state_box = tk.Label(root, text="연결 중…", font=big, fg="white", bg=GRAY, height=2)
        self.state_box.pack(fill="x", padx=10, pady=(10, 4))
        self.reason_lbl = tk.Label(root, text="", font=("Malgun Gothic", 13))
        self.reason_lbl.pack(fill="x", padx=10)

        # 입력 상태
        f = ttk.LabelFrame(root, text="Pico 입력")
        f.pack(fill="x", padx=10, pady=6)
        self.pin_lbls = {}
        for col, (key, name) in enumerate(
            (("estop", "비상 정지 버튼"), ("release", "풀기 버튼"), ("danger", "위험 신호"))
        ):
            tk.Label(f, text=name, font=font).grid(row=0, column=col, padx=14, pady=(6, 0))
            lbl = tk.Label(
                f, text="-", font=("Malgun Gothic", 12, "bold"), width=14, fg="white", bg=GRAY
            )
            lbl.grid(row=1, column=col, padx=14, pady=6)
            self.pin_lbls[key] = lbl
            f.columnconfigure(col, weight=1)

        # 조작
        c = ttk.Frame(root)
        c.pack(fill="x", padx=10, pady=4)
        self.stop_btn = tk.Button(
            c,
            text="■ 노트북에서 정지",
            font=("Malgun Gothic", 14, "bold"),
            fg="white",
            bg=RED,
            activebackground="#b3261e",
            command=self.on_stop,
        )
        self.stop_btn.pack(side="left", padx=(0, 12), ipadx=10, ipady=4)
        self.hb_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(c, text="heartbeat 보내기", variable=self.hb_var, command=self.on_hb).pack(
            side="left"
        )
        ttk.Label(c, text="  끊기면 정지(ms)").pack(side="left")
        self.hb_ms = tk.IntVar(value=500)
        ttk.Spinbox(c, from_=200, to=5000, increment=100, width=6, textvariable=self.hb_ms).pack(
            side="left"
        )
        tk.Label(
            root,
            text="풀기는 Pico 의 실물 풀기 버튼으로만 합니다 (비상 정지 버튼을 돌려 올린 뒤).",
            font=("Malgun Gothic", 10),
            fg="#5f6368",
        ).pack(fill="x", padx=10)

        # 팔별
        a = ttk.LabelFrame(root, text="팔 (서보 버스)")
        a.pack(fill="x", padx=10, pady=6)
        cols = ("arm", "forwarded", "blocked", "hold")
        self.arm_tbl = ttk.Treeview(a, columns=cols, show="headings", height=2)
        for col, name, w in zip(
            cols,
            ("팔", "넘긴 패킷", "막은 쓰기", "마지막 정지 (세운 모터 · 시간)"),
            (110, 110, 110, 330),
            strict=True,
        ):
            self.arm_tbl.heading(col, text=name)
            self.arm_tbl.column(col, width=w, anchor="center")
        self.arm_tbl.pack(fill="x", padx=6, pady=6)
        for arm in ("follower_1", "follower_2"):
            self.arm_tbl.insert("", "end", iid=arm, values=(arm, "-", "-", "-"))

        # 기록
        lg = ttk.LabelFrame(root, text="기록")
        lg.pack(fill="both", expand=True, padx=10, pady=(4, 6))
        self.log = tk.Listbox(lg, font=("Consolas", 10))
        self.log.pack(fill="both", expand=True, padx=6, pady=6)

        self.foot = tk.Label(root, text="", anchor="w", font=("Malgun Gothic", 9), fg="#5f6368")
        self.foot.pack(fill="x", padx=10, pady=(0, 6))

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.tick)

    # ----- 조작 -----
    def on_stop(self):
        ok = self.link.stop("panel")
        self.add_log("노트북에서 정지 보냄" if ok else "정지를 못 보냄 (연결 안 됨)")

    def on_hb(self):
        on = self.hb_var.get()
        ms = max(200, int(self.hb_ms.get() or 500))
        self.link.set_heartbeat(on, ms)
        self.add_log(f"heartbeat 켬 ({ms}ms 끊기면 정지)" if on else "heartbeat 끔")

    def on_close(self):
        if (
            self.link.hb_enabled
        ):  # 정상 종료면 heartbeat 검사도 끄고 닫음 (멈춤 · 강제 종료는 Pico 가 정지)
            self.link.set_heartbeat(False)
            time.sleep(0.1)
        self.link.close()
        self.root.destroy()

    # ----- 화면 갱신 -----
    def add_log(self, text: str):
        self.log.insert(0, f"{time.strftime('%H:%M:%S')}  {text}")
        if self.log.size() > 300:
            self.log.delete(300, "end")

    def handle(self, ev: dict):
        k = ev["kind"]
        if k == "state":
            key = (ev["state"], tuple(ev["reasons"]))
            if key != self.last_state:
                self.last_state = key
                self.add_log(
                    "정상 (RUN)"
                    if ev["state"] == "RUN"
                    else f"정지 — {reasons_text(ev['reasons'])}"
                )
        elif k == "hold":
            self.add_log(
                f"{ev['arm']} 세움: 모터 {ev['ok']}/{ev['total']} · {ev['us'] / 1000:.1f}ms"
            )
        elif k == "release_blocked":
            self.add_log(f"풀기 거부 — 아직: {reasons_text(ev['reasons'])}")
        elif k in ("connected", "disconnected"):
            self.add_log(
                f"연결됨 ({ev['port']})" if k == "connected" else f"연결 끊김: {ev['text']}"
            )
        elif k in ("ok", "err", "text") and ev.get("text"):
            self.add_log(ev["text"])

    def tick(self):
        try:
            while True:
                self.handle(self.link.events.get_nowait())
        except queue.Empty:
            pass
        if self.link.state.connected and time.time() - self.last_status_t > STATUS_EVERY_S:
            self.last_status_t = time.time()
            self.link.send("STATUS")
        self.redraw()
        self.root.after(100, self.tick)

    def redraw(self):
        s = self.link.state
        if not s.connected:
            self.state_box.config(text="연결 안 됨", bg=GRAY)
            self.reason_lbl.config(text=s.error)
        elif s.state == "RUN":
            self.state_box.config(text="정상 · 움직일 수 있음", bg=GREEN)
            self.reason_lbl.config(text="")
        elif s.state == "STOP":
            self.state_box.config(text="■ 정지", bg=RED)
            self.reason_lbl.config(text=f"원인: {reasons_text(s.reasons)}")
        p = s.pins
        if p:
            self._pin(
                "estop",
                "눌림 (정지)" if p["estop_open"] else "올라옴",
                RED if p["estop_open"] else GREEN,
            )
            self._pin(
                "release",
                "누르는 중" if p["release_down"] else "-",
                AMBER if p["release_down"] else GRAY,
            )
            self._pin("danger", "위험" if p["danger"] else "없음", RED if p["danger"] else GREEN)
        for arm in ("follower_1", "follower_2"):
            a, h = s.arms.get(arm, {}), s.holds.get(arm)
            hold = f"{h['ok']}/{h['total']} · {h['us'] / 1000:.1f}ms" if h else "-"
            self.arm_tbl.item(
                arm, values=(arm, a.get("forwarded", "-"), a.get("blocked", "-"), hold)
            )
        hb = f"heartbeat {'켬' if self.link.hb_enabled else '끔'} (Pico 검사 {s.hb_timeout_ms}ms)"
        self.foot.config(
            text=f"포트 {s.port or '-'} · {hb} · 루프 최대 {s.loop_max_us / 1000:.1f}ms"
        )

    def _pin(self, key, text, color):
        self.pin_lbls[key].config(text=text, bg=color)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Pico 비상 정지 패널 (#13)")
    ap.add_argument("--port", help="제어 포트 (없으면 USB 인터페이스 번호로 찾음)")
    args = ap.parse_args(argv)
    link = pl.PicoLink(args.port)
    link.start()
    root = tk.Tk()
    Panel(root, link)
    root.mainloop()


if __name__ == "__main__":
    main()
