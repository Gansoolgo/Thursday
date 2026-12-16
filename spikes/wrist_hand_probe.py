"""손목 카메라 손 감지 재기 (사람 여러 명, 팔 하나씩) — 준비 자세에서 멈춰 두고 Enter 마다 한 장.

⚠ 실제 팔이 움직인다 (준비 자세로 가기 · 끝에 접기). 사람이 실행한다. AI 는 실행하지 않는다
(AGENTS.md 4번). 앱 (한방) 은 먼저 끈다 (팔 포트 · 손목 카메라를 이 도구가 연다).

12/16: 손목 사진 살색 검사 (wrist_ref.hand_fraction, 문턱 HAND_MAX) 가 노란 조각을 손으로 잘못 보고
조립을 세웠고, 화면을 가득 채운 큰 손은 못 잡았다 (색이 날아가 살색 범위 밖). 사람 · 팔마다 얼마나
다른지 재서 문턱 · 기준을 정하는 근거를 만든다. 팔을 움직이는 부분은 다른 도구와 같은 코드다
(ik_pick_place.leave_fold · standby.go_fold).

한 번 실행 = 팔 하나:
 1. 접힌 자세면 앱 대기 자세로 옮긴다 (Enter). 그 뒤 팔은 움직이지 않는다.
 2. 손 없는 빈 화면을 3장 잰다.
 3. 사람마다 (--people, 기본 3) "손가락 조금 (화면 10~20%)" · "손 크게 (화면 약 40%)" 를 Enter 로 한 장씩.
 4. 끝나면 Enter 로 접는다.
손가락을 집게 · 관절 사이에 넣지 말 것. 팔이 움직이기 시작하면 Ctrl+C (멈춤 명령).

결과: logs/hand_probe/<시각>_<팔>/ 에 사진 · result.csv. 새 기준 = 지금 앱 (색상 상한 있음),
예전 기준 = 12/16 오전 (상한 없음). 이 도구는 조각을 빼지 않는다 (준비 자세에는 조각이 없음).

    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_hand_probe.py --arm follower_1
    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_hand_probe.py --arm follower_2
"""

from __future__ import annotations

import argparse
import csv
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import wrist_ref as wr  # noqa: E402

SLOT = {"follower_1": "left", "follower_2": "right"}  # config/devices.yaml cameras 자리
KINDS = (
    ("조금", "창에서 손이 화면 가장자리에 조금 (10~20%) 보이게"),
    ("크게", "창에서 손이 화면의 한참 (약 40%) 을 가리게"),
)
EMPTY_SHOTS = 3
AFTER_ENTER_S = 0.6  # Enter 친 뒤 손을 자리 잡을 시간 (화면은 snapshot 이 새로 읽는다)


def old_fraction(rgb: np.ndarray) -> float:
    """12/16 오전까지의 살색 비율 (색상 상한 없음, 조각을 빼지 않음) — 비교용."""
    import cv2

    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb).astype(int)
    y, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    skin = (cr >= 135) & (cr <= 170) & (cb >= 85) & (cb <= 128) & (y > 60)
    skin = cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    return float(skin.mean())


def measure(rgb: np.ndarray) -> dict:
    """한 장의 손 검사 값: 새 기준 · 예전 기준 비율 (0~1) 과 문턱을 넘었나."""
    new = float(wr.hand_fraction(rgb, None))
    old = old_fraction(rgb)
    return {
        "new": new,
        "old": old,
        "new_detect": new > wr.HAND_MAX,
        "old_detect": old > wr.HAND_MAX,
    }


def skin_mask(rgb: np.ndarray) -> np.ndarray:
    """앱이 살색으로 세는 화소 (wr.hand_fraction 과 같은 식, 조각은 빼지 않음) — 미리보기에 색칠용."""
    import cv2

    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb).astype(int)
    y, cr, cb = ycc[..., 0], ycc[..., 1], ycc[..., 2]
    skin = (cr >= 135) & (cr <= 170) & (cb >= 85) & (cb <= 128) & (y > 60)
    hue = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[..., 0].astype(float) * 2
    lo, hi = wr.HAND_NOT_SKIN_HUE
    skin &= ~((hue > lo) & (hue < hi))
    return cv2.morphologyEx(skin.astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7), np.uint8)) > 0


class Preview:
    """손목 카메라 실시간 미리보기 창 (살색으로 센 부분은 초록, 위에 비율).

    카메라는 이 스레드 하나만 읽는다. 저장하는 사진도 여기서 본 마지막 화면이다.
    창을 못 열면 (화면 없는 환경) 경고하고 미리보기 없이 계속한다.
    """

    def __init__(self, cams, slot: str, title: str):
        self.cams, self.slot, self.title = cams, slot, title
        self.frame: tuple[np.ndarray, float] | None = None
        self.show = True
        self._stop = False
        self._lock = threading.Lock()
        self._t = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._t.start()

    def stop(self) -> None:
        self._stop = True
        self._t.join(timeout=3)
        if self.show:
            import cv2

            try:
                cv2.destroyAllWindows()
            except cv2.error:
                pass

    def _run(self) -> None:
        import cv2

        while not self._stop:
            rgb, t = self.cams.snapshot(self.slot)
            if rgb is None or t is None:
                time.sleep(0.2)
                continue
            with self._lock:
                self.frame = (rgb, time.time())
            if not self.show:
                continue
            try:
                m = measure(rgb)
                vis = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                vis[skin_mask(rgb)] = (
                    0.4 * vis[skin_mask(rgb)] + 0.6 * np.array([0, 255, 0])
                ).astype(np.uint8)
                color = (0, 0, 255) if m["new_detect"] else (255, 255, 255)
                text = f"{m['new']:.1%} (old {m['old']:.1%}) limit {wr.HAND_MAX:.0%}"
                cv2.putText(vis, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4)
                cv2.putText(vis, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
                tag = "HAND DETECTED" if m["new_detect"] else "no hand"
                cv2.putText(vis, tag, (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4)
                cv2.putText(vis, tag, (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
                cv2.imshow(self.title, vis)
                cv2.waitKey(1)
            except cv2.error:
                print("  (미리보기 창을 열 수 없어 화면 없이 계속합니다)")
                self.show = False

    def fresh(self, after: float, wait_s: float = 5.0) -> np.ndarray:
        """after 보다 뒤에 받은 화면 (저장 · 측정에 쓴다)."""
        end = time.time() + wait_s
        while time.time() < end:
            with self._lock:
                f = self.frame
            if f is not None and f[1] > after:
                return f[0]
            time.sleep(0.05)
        raise SystemExit("손목 사진을 못 읽었습니다 (카메라 확인)")


def ask(text: str) -> bool:
    """빈 Enter 만 계속, q 는 끝 (다른 글자는 다시 묻는다)."""
    while True:
        s = input(text)
        if s == "":
            return True
        if s.strip().lower() == "q":
            return False
        print("  Enter (계속) 또는 q (끝) 만 받습니다.")


def fold_back(arm, arm_id: str) -> None:
    """끝에 접는다 — spikes/fold_arm.py 와 같은 코드 (standby.go_fold)."""
    from app.core import config_v2
    from app.skills import standby as sb

    cfg = config_v2.load()
    fold_q = cfg.fold_joints(arm_id)
    if fold_q is None:
        print("config 에 fold 값이 없어 접지 않습니다 — 팔은 준비 자세 그대로입니다.")
        return
    roll = cfg.roll_deg(arm_id)
    grip = sb.empty_close_pct(arm_id)
    top = sb.STANDING_TOP_MM
    why = sb.dry_run("fold", arm, arm_id, fold_q, obstacle_top_mm=top, roll=roll, close_pct=grip)
    if why:
        print(f"접기 출발 안 함: {why} — 팔은 준비 자세 그대로입니다.")
        return
    if input("집게 안이 비었고 팔 둘레를 비웠으면 Enter 로 접기 (다른 글자 = 그대로 둠): ") != "":
        print("접지 않고 끝냅니다 (팔은 준비 자세 그대로).")
        return
    arm.release_stop()
    r = sb.go_fold(arm, arm_id, fold_q, obstacle_top_mm=top, roll=roll, close_pct=grip)
    print(f"접기: {r.status} {r.failure_code or ''}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=sorted(SLOT), required=True)
    ap.add_argument("--people", type=int, default=3, help="사람 수 (기본 3)")
    ap.add_argument("--src", help="손목 카메라 직접 지정 (예: usb:2)")
    ap.add_argument("--no-fold", action="store_true", help="끝에 접지 않고 준비 자세로 둠")
    a = ap.parse_args(argv)

    import cv2

    from app.hw.wrist_camera import WristCameras, rotations
    from app.ui import settings
    from spikes.ik_pick_place import STOPPED_NOTE, connect, leave_fold
    from spikes.wrist_align_check import open_wrist

    out = ROOT / "logs" / "hand_probe" / f"{datetime.now():%Y%m%d_%H%M%S}_{a.arm}"
    out.mkdir(parents=True, exist_ok=True)
    slot = SLOT[a.arm]
    rows: list[dict] = []

    def record(label: str, kind: str, rgb: np.ndarray) -> None:
        m = measure(rgb)
        name = f"{label}_{kind}".replace(" ", "")
        # 경로에 한글이 있으면 cv2.imwrite 는 말없이 실패한다 → 바이트로 직접 쓴다
        ok, png = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        if not ok:
            raise SystemExit("사진을 png 로 바꾸지 못했습니다")
        (out / f"{len(rows) + 1:02d}_{name}.png").write_bytes(png.tobytes())
        rows.append({"label": label, "kind": kind, **m})
        print(
            f"  → 새 {m['new']:.1%} ({'잡음' if m['new_detect'] else '못 잡음'}) · "
            f"예전 {m['old']:.1%} ({'잡음' if m['old_detect'] else '못 잡음'}) · "
            f"문턱 {wr.HAND_MAX:.0%}"
        )

    cam = open_wrist(a.arm, a.src)
    arm = None
    try:
        cams = WristCameras({slot: cam}, rotate=rotations(settings.devices_config()))
        arm = connect(a.arm)
        if not leave_fold(arm, a.arm):
            return 1
        print(f"\n{a.arm} 준비 자세. 사진은 {out} 에 저장합니다.")
        view = Preview(cams, slot, f"{a.arm} wrist camera (green = counted as skin)")
        view.start()
        try:
            print("카메라 화면 창이 뜹니다 (초록 = 살색으로 센 부분). 창을 보면서 손을 맞추세요.")
            if not ask("먼저 손 없는 빈 화면을 3장 잽니다. 카메라 앞을 비우고 Enter (q = 끝): "):
                return 1
            for _ in range(EMPTY_SHOTS):
                record("빈화면", "손없음", view.fresh(time.time()))
            for p in range(1, a.people + 1):
                for kind, how in KINDS:
                    if not ask(f"\n사람{p} — {how} 넣고 Enter (q = 끝): "):
                        raise SystemExit(0)
                    time.sleep(AFTER_ENTER_S)
                    record(f"사람{p}", kind, view.fresh(time.time()))
        except KeyboardInterrupt:
            arm.stop()
            print(STOPPED_NOTE)
            return 1
        except SystemExit:
            pass
        finally:
            view.stop()
            if rows:
                with (out / "result.csv").open("w", newline="", encoding="utf-8-sig") as f:
                    w = csv.DictWriter(f, fieldnames=list(rows[0]))
                    w.writeheader()
                    w.writerows(rows)
                print(f"\n결과: {out / 'result.csv'}")
        if not a.no_fold:
            fold_back(arm, a.arm)
    finally:
        if arm is not None:
            arm.close()
        cam.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
