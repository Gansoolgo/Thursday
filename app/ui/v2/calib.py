"""한방 v2 카메라 보정 검사 · 다시 맞추기 · 시간순 기록 (위 · 측면, 코너 마커 0~3번).

계산은 `app/vision/table_calib.py` (check · recalibrate · swap_check · save_local) 를 그대로 쓴다.
이 파일은 언제 부르고, 결과를 어디에 남기고, 바뀐 값을 누구에게 알릴지만 한다. 팔은 움직이지 않는다.

- 카메라가 (다시) 연결되고 첫 화면이 들어오면 한 번 저절로 검사한다. 틀어진 것은 알리기만 한다.
  정면 카메라가 **분명히** 틀어졌을 때만 block_reason() 이 까닭을 내고 두뇌가 팔을 막는다
  (결정 2-3).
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
NAMES = {"top": "정면 카메라", "side": "측면 카메라"}
HISTORY_NAME = "calibration_history.jsonl"
HISTORY_ROWS = 20
# 정면 카메라 마커 이 수 이상이 크게 틀어져야 "분명히" (하나만이면 그 마커 쪽 문제일 수 있음)
BLOCK_MARKERS = 2
SETTLE_S = 1.0  # 첫 화면이 온 뒤 이만큼 지나 검사 (켜자마자는 밝기가 흔들린다)
MIN_FRESH_FRAMES = 3  # 다시 맞추기에 필요한 새 화면 수 (v1 보정 창과 같음)
# 새 값을 받아들이는 한도 (mm). 12/07 팀 값: 맞춘 오차 최대 2.0 · 마커 빼고 평균 4.11 · 최대 8.55.
MAX_FIT_ERR_MM = tc.WARN_MM  # 맞춘 점 최대 오차
MAX_HOLDOUT_MEAN_MM = 10.0  # spikes/calibration.py GO 기준 (Issue #5)
MAX_HOLDOUT_MAX_MM = 20.0


def quality_problem(res: dict) -> str | None:
    """다시 계산한 값이 쓸 만한가. 아니면 이유."""
    limits = (
        ("fit_err_max_mm", "맞춘 오차 최대", MAX_FIT_ERR_MM),
        ("holdout_err_mean_mm", "마커 빼고 잰 오차 평균", MAX_HOLDOUT_MEAN_MM),
        ("holdout_err_max_mm", "마커 빼고 잰 오차 최대", MAX_HOLDOUT_MAX_MM),
    )
    if not np.all(np.isfinite(np.asarray(res["H"], float))):
        return "계산 결과가 이상해요"
    for key, label, limit in limits:
        if not res[key] <= limit:  # nan 도 거절
            return (
                f"{label}가 {res[key]}mm 로 커요 (한도 {limit:g}mm). "
                "카메라가 흔들리지 않게 두고 다시"
            )
    return None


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
        self._swap_seen: dict[str, object] = {}  # 자리 → 바뀜 경고를 보여 준 카메라
        # 팔을 막는 기준 (mm, 앱이 config calib_block_mm 을 넣는다). None = 막지 않음
        self.block_mm: float | None = None
        self._blocked: tuple[object, str] | None = None  # (저절로 검사한 정면 카메라, 까닭)
        self._not_applied = False  # 다시 맞춘 값을 앱에 적용하지 못함 — 앱은 아직 옛 값으로 돈다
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
                try:
                    self.check(slot, auto=True)
                finally:  # 실패해도 되풀이하지 않는다 ([다시 검사] 로)
                    self._done[slot] = cam

    # ---------- 팔 막기 (결정 2-3) ----------
    def _far_off(self, r: dict) -> str | None:
        """정면 카메라가 분명히 틀어졌으면 그 까닭. 가려서 모름 · 화면 없음 · 보정 없음은 None."""
        if self.block_mm is None or r.get("no_frame") or r.get("status") != "warn":
            return None
        off = [v for v in (r.get("err_mm") or {}).values() if v > self.block_mm]
        if len(off) < BLOCK_MARKERS:
            return None
        return (
            f"정면 카메라 보정이 {max(off):.0f}mm 틀어져서 팔을 막았어요. "
            "설정 탭에서 보정을 다시 맞춰 주세요."
        )

    def block_reason(self) -> str | None:
        """켤 때 · 다시 연결될 때 검사에서 분명히 틀어졌으면 까닭. 카메라가 바뀌면 새로 검사한다."""
        b = self._blocked
        return None if b is None or self.hub.cam("top") is not b[0] else b[1]

    def checking(self) -> bool:
        """정면 카메라가 연결됐는데 첫 검사가 아직인가 (저절로 움직이는 일은 이걸 기다린다)."""
        cam = self.hub.cam("top")
        return cam is not None and self._done.get("top") is not cam

    # ---------- 화면 읽기 ----------
    def _grab(self, slot: str) -> tuple[dict, tuple[int, int] | None, int]:
        """부른 뒤 새로 들어온 화면들의 마커 검출 평균, 화면 크기 (너비, 높이), 새 화면 수.

        이미 들고 있던 화면은 쓰지 않는다 (멈춘 bridge 의 마지막 화면으로 맞추지 않게).
        """
        last = [self.hub.frame_time(slot)]
        size: list = [None]
        count = [0]

        def read():
            t = self.hub.frame_time(slot)
            if not t or t == last[0]:
                return None
            rgb, _ = self.hub.frame(slot)
            if rgb is None:
                return None
            last[0] = t
            size[0] = (int(rgb.shape[1]), int(rgb.shape[0]))
            count[0] += 1
            return rgb

        return tc.grab(read, timeout_s=self.grab_s), size[0], count[0]

    def _measure(self, slot: str) -> tuple[object, dict, dict, tuple | None, int, dict]:
        """(카메라, 설정, 마커 검출, 화면 크기, 새 화면 수, 검사 결과)."""
        cam = self.hub.cam(slot)
        cfg = tc.load(self.team, self.local)
        detected, size, frames = self._grab(slot)
        r = tc.check(detected, cfg, slot)
        r["no_frame"] = frames == 0
        # 위 카메라: 앱(작업대 보기 · 손 판단)이 이 값을 못 쓰는 이유가 있으면 같이 알린다
        r["problem"] = vw.calibration_problem(cfg) if slot == "top" else None
        r["time"] = time.strftime("%H:%M:%S")
        return cam, cfg, detected, size, frames, r

    # ---------- 검사 ----------
    def check(self, slot: str, auto: bool = False) -> dict:
        """[다시 검사] · 자동 검사. 돌려주는 값은 ack 에 합쳐진다.

        auto: 켤 때 · 다시 연결될 때 검사 — 정면 카메라가 분명히 틀어졌으면 팔을 막는다.
        [다시 검사] 는 막힌 것을 풀 수만 있다 (맞거나, 마커가 다 보이는데 막을 만큼이 아닐 때).
        """
        if self.hub.cam(slot) is None:
            return {"ok": False, "msg": f"{NAMES[slot]}가 연결돼 있지 않아요"}
        with self._op:
            cam, _, _, _, _, r = self._measure(slot)
            if cam is None or self.hub.cam(slot) is not cam:
                return {"ok": False, "msg": f"{NAMES[slot]} 연결이 검사 중에 바뀌었어요"}
            self._keep(slot, cam, r)
            if slot == "top":
                why = self._far_off(r)
                old = self._blocked
                if self._not_applied and old is not None:
                    # 파일은 새 값이라 검사는 맞게 나오지만 앱은 옛 값으로 움직인다 — 풀지 않는다
                    self._blocked = (cam, old[1])
                elif auto:
                    self._blocked = None if why is None else (cam, why)
                elif not r["no_frame"] and (
                    r["status"] == "ok"
                    or (r["status"] == "warn" and why is None and not r["missing"])
                ):
                    self._blocked = None  # 다시 검사해 보니 맞다 · 막을 만큼은 아니다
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

        force: 위 · 측면이 바뀐 것 같다는 경고를 사람이 확인했다. 그 경고를 본 연결에만 통한다.
        작업 · 원격조작 중에는 바꾸지 않고, 바꾸는 동안은 새로 시작하지 못하게 잡는다.
        """
        name = NAMES[slot]
        if self.hub.cam(slot) is None:
            return {"ok": False, "msg": f"{name}가 연결돼 있지 않아요"}
        if self.hub.busy() or any(self.hub.teleop.values()):
            return {
                "ok": False,
                "msg": "작업 · 원격조작 중에는 보정을 바꾸지 않아요. 끝낸 뒤 눌러 주세요",
            }
        with self._op:
            cam, cfg, detected, size, frames, before = self._measure(slot)

            def refuse(why: str, **extra) -> dict:
                self._log(slot, "recalibrate", "refused", before, reason=why)
                return {"ok": False, "msg": f"{name}: {why} — 저장하지 않았어요", **extra}

            if cam is None or self.hub.cam(slot) is not cam:
                return refuse("카메라 연결이 바뀌었어요")
            if frames < MIN_FRESH_FRAMES or size is None:
                return refuse("새 화면이 안 들어와요 (브리지 · 케이블 확인)")
            res = tc.recalibrate(detected, cfg["markers"])
            if not res["ok"]:
                self._keep(slot, cam, before)
                return refuse(res["reason"])
            why = quality_problem(res)
            if why:
                return refuse(why)
            res["image_size"] = list(size)
            if slot == "top":  # 앱(작업대 보기 · 손 판단)이 못 읽을 값은 저장하지 않는다
                new_cam = {**res, "source": "이 PC"}
                why = vw.calibration_problem(
                    {"markers": cfg["markers"], "cameras": {tc.CAM_KEY[slot]: new_cam}}
                )
                if why:
                    return refuse(
                        "마커 좌표가 12/03 작업대 좌표가 아니라 앱이 쓸 수 없어요 "
                        "(팀 파일 config/camera_calibration.yaml 확인)"
                    )
            swap = tc.swap_check(res, tc.team_only(self.team), slot)
            if swap and not (force and self._swap_seen.get(slot) is cam):
                self._swap_seen[slot] = cam
                return refuse(swap, swap=True)
            old = (cfg["cameras"].get(tc.CAM_KEY[slot]) or {}).get("H")
            shift = corner_shift_mm(old, res["H"], cfg["markers"])
            applied = ""
            # 저장 · 적용하는 동안 작업 · 원격조작이 새로 시작하지 못하게 (■ 정지는 그대로 된다)
            with self.hub.hold_motion("카메라 보정을 바꾸는 중입니다") as free:
                if not free:  # 화면을 읽는 사이 시작됨
                    return refuse("작업 · 원격조작이 시작됐어요")
                # 잡은 뒤에는 카메라가 바뀌지 않는다. 그 전에 바뀌었으면 옛 화면의 값이다
                if self.hub.cam(slot) is not cam:
                    return refuse("카메라 연결이 바뀌었어요")
                try:
                    tc.save_local(slot, res, local=self.local)
                except OSError as e:
                    return refuse(f"파일을 못 썼어요 ({type(e).__name__}: {e})")
                if self.on_change is not None:
                    try:
                        self.on_change(slot)
                    except Exception as e:  # 저장은 됐다 — 다시 켜면 새 값을 읽는다
                        applied = (
                            f" · 바로 적용 실패, 앱을 다시 켜 주세요 ({type(e).__name__}: {e})"
                        )
            self._swap_seen.pop(slot, None)
            after_cfg = tc.load(self.team, self.local)
            after = tc.check(detected, after_cfg, slot)
            after.update(no_frame=False, time=time.strftime("%H:%M:%S"))
            after["problem"] = vw.calibration_problem(after_cfg) if slot == "top" else None
            self._keep(slot, cam, after)
            if slot == "top":
                self._not_applied = bool(applied)
                if not applied:
                    self._blocked = None  # 다시 맞췄고 앱도 새 값으로 돈다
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
