"""한방 v2 카메라 보정 검사 · 다시 맞추기 · 시간순 기록 (위 · 측면, 코너 마커 0~3번).

계산은 `app/vision/table_calib.py` (check · recalibrate · swap_check · save_local) 를 그대로 쓴다.
이 파일은 언제 부르고, 결과를 어디에 남기고, 바뀐 값을 누구에게 알릴지만 한다. 팔은 움직이지 않는다.

- 카메라가 (다시) 연결되고 첫 화면이 들어오면 한 번 저절로 검사한다. 틀어져도 작업을 막지 않는다
  (알림만).
- 다시 맞추기는 코너 마커 4개가 보일 때만 이 PC 값(logs/hanbang/camera_calibration.yaml)에
  저장한다. 팀 값 config/ 는 쓰지 않는다.
- 검사 · 다시 맞추기마다 calibration_history.jsonl 에 한 줄.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from app.vision import table_calib as tc
from app.vision import world_state as vw

SLOTS = ("top", "side")
NAMES = {"top": "위 카메라", "side": "측면 카메라"}
HISTORY_NAME = "calibration_history.jsonl"
HISTORY_ROWS = 20
SETTLE_S = 1.0  # 첫 화면이 온 뒤 이만큼 지나 검사 (켜자마자는 밝기가 흔들린다)


def corner_shift_mm(old_h, new_h, markers: dict) -> list[float] | None:
    """매트 네 모서리가 이전 값과 새 값 사이에서 몇 mm 움직였나 (0,0 에서 시계 방향 순서).

    새 값으로 모서리가 보이는 픽셀을 구해, 이전 값은 그 픽셀을 어디로 봤는지와 비교한다.
    """
    if old_h is None:
        return None
    centers = np.array(list(markers["centers_mm"].values()), float)
    half = float(markers["size_mm"]) / 2
    (x0, y0), (x1, y1) = centers.min(axis=0) - half, centers.max(axis=0) + half
    corners = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
    try:
        px = tc.apply_h(np.linalg.inv(np.asarray(new_h, float)), corners)
        d = np.linalg.norm(tc.apply_h(old_h, px) - corners, axis=1)
    except (np.linalg.LinAlgError, ValueError):
        return None
    return [round(float(v), 1) for v in d] if np.all(np.isfinite(d)) else None


class CalibMonitor:
    """보정 상태를 들고 있는 것 하나. `start()` · `stop()` · `check()` · `fit()` · `status()`.

    hub      cam(slot) · frame(slot) · frame_time(slot) · busy() 를 쓴다.
    on_change(slot)  이 PC 값을 새로 저장한 뒤 부른다 (앱이 쓰는 H 를 바꾸게).
    """

    def __init__(
        self,
        hub,
        *,
        team: Path = tc.TEAM_PATH,
        local: Path = tc.LOCAL_PATH,
        history: Path = tc.LOCAL_PATH.parent / HISTORY_NAME,
        on_change: Callable[[str], None] | None = None,
        poll_s: float = 0.5,
        settle_s: float = SETTLE_S,
        grab_s: float = 3.0,
    ):
        self.hub = hub
        self.team, self.local, self.history_path = Path(team), Path(local), Path(history)
        self.on_change = on_change
        self.poll_s, self.settle_s, self.grab_s = poll_s, settle_s, grab_s
        self._op = threading.Lock()  # 검사 · 다시 맞추기는 한 번에 하나
        self._lock = threading.Lock()  # 결과 · 기록 파일
        self._last: dict[str, tuple[object, dict]] = {}  # 자리 → (그때 카메라, 결과)
        self._seen: dict[str, tuple[object, float]] = {}  # 자리 → (카메라, 첫 화면 본 시각)
        self._done: dict[str, object] = {}  # 자리 → 자동 검사를 마친 카메라
        self.seq = 0  # 기록이 늘 때마다 (화면이 다시 받게)
        self.error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------- 자동 검사 ----------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(self._stop,), name="calib", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        th, self._thread = self._thread, None
        if th is not None:
            th.join(timeout=self.grab_s + 1.0)

    def _run(self, ev: threading.Event) -> None:
        while not ev.wait(self.poll_s):
            try:
                self.poll()
            except Exception as e:  # 검사 오류로 서버가 흔들리지 않게 — 이유만 남긴다
                self.error = f"{type(e).__name__}: {e}"

    def poll(self) -> None:
        """새로 연결된 카메라에 첫 화면이 들어왔으면 한 번 검사한다."""
        for slot in SLOTS:
            cam = self.hub.cam(slot)
            if cam is None:
                self._seen.pop(slot, None)
                self._done.pop(slot, None)
                continue
            if self._done.get(slot) is cam or not self.hub.frame_time(slot):
                continue
            seen = self._seen.get(slot)
            if seen is None or seen[0] is not cam:
                seen = self._seen[slot] = (cam, time.monotonic())
            if time.monotonic() - seen[1] >= self.settle_s:
                self._done[slot] = cam  # 실패해도 되풀이하지 않는다 ([다시 검사] 로)
                self.check(slot)

    # ---------- 화면 읽기 ----------
    def _grab(self, slot: str) -> tuple[dict, tuple[int, int] | None]:
        """새로 들어온 화면 여러 장의 마커 검출 평균, 화면 크기 (너비, 높이). 화면이 없으면 None."""
        last = [0.0]
        size: list = [None]

        def read():
            t = self.hub.frame_time(slot)
            if not t or t == last[0]:
                return None
            rgb, _ = self.hub.frame(slot)
            if rgb is None:
                return None
            last[0] = t
            size[0] = (int(rgb.shape[1]), int(rgb.shape[0]))
            return rgb

        return tc.grab(read, timeout_s=self.grab_s), size[0]

    def _measure(self, slot: str) -> tuple[object, dict, dict, tuple | None, dict]:
        """(카메라, 설정, 마커 검출, 화면 크기, 검사 결과)."""
        cam = self.hub.cam(slot)
        cfg = tc.load(self.team, self.local)
        detected, size = self._grab(slot)
        r = tc.check(detected, cfg, slot)
        r["no_frame"] = size is None
        # 위 카메라: 앱(작업대 보기 · 손 판단)이 이 값을 못 쓰는 이유가 있으면 같이 알린다
        r["problem"] = vw.calibration_problem(cfg) if slot == "top" else None
        r["time"] = time.strftime("%H:%M:%S")
        return cam, cfg, detected, size, r

    # ---------- 검사 ----------
    def check(self, slot: str) -> dict:
        """[다시 검사] · 자동 검사. 돌려주는 값은 ack 에 합쳐진다."""
        if self.hub.cam(slot) is None:
            return {"ok": False, "msg": f"{NAMES[slot]}가 연결돼 있지 않아요"}
        with self._op:
            cam, _, _, _, r = self._measure(slot)
            if cam is None or self.hub.cam(slot) is not cam:
                return {"ok": False, "msg": f"{NAMES[slot]} 연결이 검사 중에 바뀌었어요"}
            self._keep(slot, cam, r)
            self._log(slot, "check", r["status"], r)
        word = {
            "ok": f"보정이 맞아요 (최대 {r['max_mm']}mm)",
            "warn": f"보정이 틀어졌어요 (최대 {r['max_mm']}mm)",
            "unknown": "코너 마커가 2개 미만이라 판단 못 했어요",
            "none": "보정값이 없어요",
        }[r["status"]]
        if r["no_frame"]:
            word = "화면이 안 와서 판단 못 했어요"
        return {"ok": True, "msg": f"{NAMES[slot]}: {word}", "status": r["status"]}

    # ---------- 다시 맞추기 ----------
    def fit(self, slot: str, *, force: bool = False) -> dict:
        """코너 마커 4개가 보이면 다시 계산해 이 PC 값에 저장하고 앱이 쓰는 H 를 바꾼다.

        force: 위 · 측면이 바뀐 것 같다는 경고를 사람이 확인했다.
        """
        name = NAMES[slot]
        if self.hub.cam(slot) is None:
            return {"ok": False, "msg": f"{name}가 연결돼 있지 않아요"}
        if self.hub.busy():
            return {"ok": False, "msg": "작업 중에는 보정을 바꾸지 않아요. 끝난 뒤 눌러 주세요"}
        with self._op:
            cam, cfg, detected, size, before = self._measure(slot)

            def refuse(why: str, **extra) -> dict:
                self._log(slot, "recalibrate", "refused", before, reason=why)
                return {"ok": False, "msg": f"{name}: {why} — 저장하지 않았어요", **extra}

            if cam is None or self.hub.cam(slot) is not cam:
                return refuse("카메라 연결이 바뀌었어요")
            if size is None:
                return refuse("화면이 안 와요 (브리지 · 케이블 확인)")
            res = tc.recalibrate(detected, cfg["markers"])
            if not res["ok"]:
                self._keep(slot, cam, before)
                return refuse(res["reason"])
            swap = tc.swap_check(res, tc.team_only(self.team), slot)
            if swap and not force:
                return refuse(swap, swap=True)
            if self.hub.busy():  # 화면을 읽는 사이 작업이 시작됨
                return refuse("작업이 시작됐어요")
            old = (cfg["cameras"].get(tc.CAM_KEY[slot]) or {}).get("H")
            shift = corner_shift_mm(old, res["H"], cfg["markers"])
            res["image_size"] = list(size)
            try:
                tc.save_local(slot, res, local=self.local)
            except OSError as e:
                return refuse(f"파일을 못 썼어요 ({type(e).__name__}: {e})")
            applied = ""
            if self.on_change is not None:
                try:
                    self.on_change(slot)
                except Exception as e:  # 저장은 됐다 — 다시 켜면 새 값을 읽는다
                    applied = f" · 바로 적용 실패, 앱을 다시 켜 주세요 ({type(e).__name__}: {e})"
            after_cfg = tc.load(self.team, self.local)
            after = tc.check(detected, after_cfg, slot)
            after.update(no_frame=False, time=time.strftime("%H:%M:%S"))
            after["problem"] = vw.calibration_problem(after_cfg) if slot == "top" else None
            self._keep(slot, cam, after)
            # 어긋남 · 쓴 값은 다시 맞추기 전 기준
            self._log(
                slot,
                "recalibrate",
                "saved",
                before,
                moved_mm=shift,
                new_date=after.get("date"),
                fit_err_max_mm=res["fit_err_max_mm"],
            )
        moved = "" if shift is None else f" · 매트 모서리 최대 {max(shift)}mm 움직임"
        return {
            "ok": not applied,
            "msg": f"{name}: 다시 맞췄어요 (맞춘 오차 최대 {res['fit_err_max_mm']}mm{moved})"
            + applied,
        }

    def top_h(self) -> tuple:
        """앱이 쓸 수 있는 위 카메라 (H, 화면 크기). 못 쓰면 (None, None)."""
        H, size, _ = vw.load_top_h(tc.load(self.team, self.local))
        return H, size

    # ---------- 결과 · 기록 ----------
    def _keep(self, slot: str, cam: object, r: dict) -> None:
        with self._lock:
            self._last[slot] = (cam, r)

    def status(self) -> dict:
        """화면 상태 소식에 넣을 값. 지금 연결과 다른 카메라의 결과는 내지 않는다."""
        cams = {}
        for slot in SLOTS:
            cam = self.hub.cam(slot)
            with self._lock:
                last = self._last.get(slot)
            r = last[1] if last is not None and cam is not None and last[0] is cam else None
            cams[slot] = {"name": NAMES[slot], "connected": cam is not None, "result": r}
        return {"cameras": cams, "warn_mm": tc.WARN_MM, "seq": self.seq, "error": self.error}

    def _log(self, slot: str, kind: str, result: str, r: dict, **extra) -> None:
        row = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "camera": slot,
            "kind": kind,
            "result": result,
            "err_mm": r.get("err_mm") or {},
            "max_mm": r.get("max_mm"),
            "source": r.get("source"),
            "date": None if r.get("date") is None else str(r["date"]),
            **extra,
        }
        try:
            with self._lock:
                self.history_path.parent.mkdir(parents=True, exist_ok=True)
                with self.history_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                self.seq += 1
            self.error = None
        except OSError as e:
            self.error = f"보정 기록을 못 썼어요: {type(e).__name__}: {e}"

    def history(self, n: int = HISTORY_ROWS) -> list[dict]:
        """최근 n 줄, 새 것 위. 깨진 줄은 건너뛴다."""
        try:
            lines = self.history_path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        rows: list[dict] = []
        for line in reversed(lines):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
            if len(rows) >= n:
                break
        return rows
