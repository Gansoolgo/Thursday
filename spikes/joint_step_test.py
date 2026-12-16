"""관절 작은 걸음 측정 — 명령을 0.5~3° 바꾸면 관절이 실제로 얼마나 움직이나 (12/15).

⚠ 실제 팔이 움직인다. 사람이 실행한다. AI 는 실행하지 않는다 (AGENTS.md 4번).
- 먼저 --plan-only 로 본다 (팔을 열지 않고 자세 · 걸음 · 길 검사만 계산).
- 앱 (한방) 은 먼저 끈다. 팔 아래 매트 위 조각 · 손을 치운다.
- 걸음마다 길이 확인 범위 안 · 바닥 높이 위인지 먼저 계산하고, 아니면 움직이지 않는다.
- Ctrl+C = 그 자리에 세움 (토크 유지).

왜: 12/15 조립에서 팔 2 가 손목 맞추기를 끝내지 못했다. 맞추기가 보낸 1~2.6° 고침에
shoulder_lift · elbow 가 0~0.4° 만 (반대로도) 움직였다. 서보 (P=16, I=0) 가 작은 명령을 무시하는
범위가 있는지, 그것이 팔 2 만의 문제 (기계) 인지 두 팔 공통 (제어 · 자세) 인지 가른다.

방법: 그 조각 정답 사진 자리의 보는 자세 (앱이 맞추기를 하는 자세) 로 간다 → 관절 하나만
+s · −s 로 명령 → 멈춘 뒤 실제 관절 · 손끝 → 다시 원래 명령으로 → 멈춘 뒤 실제. 다른 관절 명령은
그대로다. 명령은 "앞 명령 기준" 으로 바꾼다 (앱 맞추기와 같음).

실행 (PowerShell, 레포 폴더에서, 한방은 먼저 끈다):
    .venv\\Scripts\\python.exe -X utf8 spikes\\joint_step_test.py --arm follower_2 --plan-only
    .venv\\Scripts\\python.exe -X utf8 spikes\\joint_step_test.py --arm follower_2
    .venv\\Scripts\\python.exe -X utf8 spikes\\joint_step_test.py --arm follower_1
    # 한 자세로 오래 버틸 때 처짐 · 흔들림 · 온도 (12/16, I 항이 쌓이는지) — 걸음 없이 버티기만:
    .venv\\Scripts\\python.exe -X utf8 spikes\\joint_step_test.py --arm follower_1 --piece soma_p --pid 32 2 32 --hold 180 --hold-only
결과: logs/joint_step/<시각>_<팔>_<조각>/report.json (+ 화면에 표)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from spikes import wrist_ref_capture as rc  # noqa: E402
from spikes import wrist_view_error as wve  # noqa: E402

LOG_DIR = ROOT / "logs" / "joint_step"
JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll"]
DEFAULT_JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_roll"]
DEFAULT_STEPS = [0.5, 1.0, 2.0, 3.0]
MAX_STEP = 4.0  # 이보다 큰 걸음은 받지 않는다 (보는 높이 근처라 손끝이 크게 움직이지 않게)
SETTLE_WAIT_S = 0.8  # 이동이 끝나고 첫 읽기까지
SETTLE_TOL_DEG = 0.15  # 앞뒤 두 읽기 차이가 모든 관절 이 안이면 멈춤
SETTLE_MAX_S = 3.0


def settle(arm, wait: float = SETTLE_WAIT_S) -> tuple[list[float], bool]:
    """관절이 멈출 때까지 기다림 → (실제 관절 6개, 멈춤 확인 여부)."""
    time.sleep(wait)
    prev = arm.read_joints()
    if prev is None:
        raise rc.Stop(f"관절 읽기 실패: {arm.error}")
    t0 = time.time()
    while time.time() - t0 < SETTLE_MAX_S:
        time.sleep(0.15)
        cur = arm.read_joints()
        if cur is None:
            raise rc.Stop(f"관절 읽기 실패: {arm.error}")
        if all(abs(a - b) <= SETTLE_TOL_DEG for a, b in zip(cur, prev, strict=True)):
            return [float(v) for v in cur], True
        prev = cur
    return [float(v) for v in prev], False


JITTER_N, JITTER_GAP_S = 8, 0.12  # 멈춘 뒤 이만큼 더 읽어 흔들림 (최대 − 최소) 을 잰다


def jitter(arm) -> list[float]:
    """멈춘 뒤 약 1초 동안 관절마다 (최대 − 최소). 게인을 올려 떠는지 보려고 (12/15)."""
    reads = []
    for _ in range(JITTER_N):
        q = arm.read_joints()
        if q is not None:
            reads.append(q[:5])
        time.sleep(JITTER_GAP_S)
    if not reads:
        return [float("nan")] * 5
    r = np.asarray(reads, float)
    return [round(float(v), 2) for v in r.max(axis=0) - r.min(axis=0)]


def motors(arm) -> dict:
    """모터 부하 % · 온도 °C 최대 (관절 5개 + 집게). 못 읽으면 빈 dict."""
    try:
        ms = arm.read_motors() or []
    except Exception:
        return {}
    loads = {m.name: float(m.load_pct) for m in ms}
    temps = {m.name: m.temp_c for m in ms if m.temp_c is not None}
    return {"load": loads, "temp": temps}


HOLD_EVERY_S = 15.0  # 버티는 동안 이 간격으로 재 본다
HOLD_MAX_S = 900.0
HOLD_STOP_TEMP_C = 55  # 이 온도를 넘는 모터가 있으면 버티기를 그만둔다 (서보 과열 방지)


def hold_samples(arm, kin, base, seconds: float, every: float = HOLD_EVERY_S) -> list[dict]:
    """재는 자세 그대로 seconds 초 버티며 every 초마다 재 본다 (12/16, I 항이 쌓이는지).

    팔은 움직이지 않는다 (명령을 더 보내지 않음). 재는 것: 명령 대비 관절 오차 · 손끝 높이 ·
    흔들림 (약 1초) · 모터 온도 · 부하. 온도가 HOLD_STOP_TEMP_C 를 넘으면 그만둔다.
    Ctrl+C 는 바깥에서 받는다.
    """
    out: list[dict] = []
    t0 = time.time()
    while True:
        wait = (len(out) + 1) * every - (time.time() - t0)
        if wait > 0:
            time.sleep(min(wait, every))
        q = arm.read_joints()
        if q is None:
            raise rc.Stop(f"버티는 중 관절 읽기 실패: {arm.error}")
        mot = motors(arm)
        temps = list((mot.get("temp") or {}).values())
        tip = np.asarray(kin.tip([float(v) for v in q[:5]]), float)
        t = time.time() - t0
        row = {
            "t_s": round(t, 1),
            "err": [round(float(q[k]) - base[k], 2) for k in range(5)],
            "tip_z": round(float(tip[2]), 1),
            "jitter": jitter(arm),
            "motors": mot,
        }
        out.append(row)
        hot = max(temps) if temps else None
        print(
            f"  버티기 {t:5.0f}초: 오차 {row['err']}° · 손끝 높이 {row['tip_z']:.1f}mm · "
            f"흔들림 최대 {max(row['jitter']):.2f}° · 온도 최대 "
            + ("모름" if hot is None else f"{hot:.0f}°C")
        )
        if hot is not None and hot >= HOLD_STOP_TEMP_C:
            row["stopped"] = f"온도 {hot:.0f}°C ≥ {HOLD_STOP_TEMP_C}°C — 버티기를 그만둠"
            print("  ", row["stopped"])
            return out
        if t >= seconds:
            return out


def check_path(kin, area, floor: float, q_from, q_to) -> str:
    for p in motion.path_tips(kin.tip, q_from, q_to):
        if not motion.inside(area, p[0], p[1], motion.AREA_MARGIN_MM):
            return f"길이 확인한 범위 밖 ({p[0]:.0f}, {p[1]:.0f})"
        if p[2] < floor:
            return f"길이 너무 낮음 (높이 {p[2]:.0f} < {floor:.0f}mm)"
    return ""


def step_cmds(base, joint: int, steps, dirs=(1, -1)) -> list[tuple[float, list[float]]]:
    out = []
    for s in steps:
        for d in dirs:
            q = list(base)
            q[joint] += d * s
            out.append((d * s, q))
    return out


def plan_check(kin, area, floor, base, joints, steps) -> list[str]:
    """모든 걸음 명령의 길 검사 (출발 = 보는 자세 명령). 문제 목록."""
    bad = []
    for j in joints:
        for ds, q in step_cmds(base, j, steps):
            why = check_path(kin, area, floor, base, q) or check_path(kin, area, floor, q, base)
            if why:
                bad.append(f"{JOINTS[j]} {ds:+.1f}°: {why}")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--arm", choices=sorted(wve.SPOTS), required=True)
    ap.add_argument("--piece", choices=sorted(grasp.SHAPES), default="soma_l")
    ap.add_argument(
        "--spot", default="정답 자리", help="wrist_view_error 의 자리 이름 (기본 정답 자리)"
    )
    ap.add_argument("--joints", nargs="+", choices=JOINTS, default=DEFAULT_JOINTS)
    ap.add_argument("--steps", nargs="+", type=float, default=DEFAULT_STEPS)
    ap.add_argument("--repeat", type=int, default=2, help="걸음마다 되풀이 횟수")
    ap.add_argument("--speed", type=float, default=motion.SPEED_PCT)
    ap.add_argument(
        "--raise",
        dest="raise_mm",
        type=float,
        default=0.0,
        help="보는 자세보다 이만큼 (mm, 0~30) 높은 자세에서 잰다 — 팔이 처져 길 검사에 걸릴 때 (12/15 팔 1)",
    )
    ap.add_argument(
        "--pid",
        nargs=3,
        type=int,
        metavar=("P", "I", "D"),
        help="팔로워 서보 위치 제어 게인 (기본 = LeRobot 16 0 32). 연결할 때 쓰고, 앱을 다시 켜면 "
        "LeRobot 기본으로 돌아간다",
    )
    ap.add_argument(
        "--hold",
        type=float,
        default=0.0,
        metavar="초",
        help=f"걸음을 다 잰 뒤 재는 자세로 이만큼 (초, 최대 {HOLD_MAX_S:.0f}) 버티며 "
        f"{HOLD_EVERY_S:.0f}초마다 오차 · 흔들림 · 온도를 잰다 (I 항이 쌓이는지)",
    )
    ap.add_argument("--hold-only", action="store_true", help="걸음은 건너뛰고 --hold 만 잰다")
    ap.add_argument("--plan-only", action="store_true", help="계산만 (팔 안 엶)")
    a = ap.parse_args(argv)
    try:
        if a.pid is not None:
            from app.hw import robot as rb

            p, i, d = a.pid
            if not (
                rb.PID_P_RANGE[0] <= p <= rb.PID_P_RANGE[1]
                and 0 <= i <= rb.PID_I_MAX
                and 0 <= d <= 255
            ):
                raise rc.Stop(f"--pid 범위: P {rb.PID_P_RANGE} · I 0~{rb.PID_I_MAX} · D 0~255")
        if not 0.0 <= a.hold <= HOLD_MAX_S:
            raise rc.Stop(f"--hold 는 0~{HOLD_MAX_S:.0f}초")
        if a.hold_only and a.hold <= 0:
            raise rc.Stop("--hold-only 는 --hold 초를 같이 줘야 합니다")
        if any(not 0 < s <= MAX_STEP for s in a.steps):
            raise rc.Stop(f"걸음은 0 ~ {MAX_STEP}° 사이만")
        if not 1 <= a.speed <= motion.SPEED_MAX:
            raise rc.Stop(f"속도는 1~{motion.SPEED_MAX:.0f}%")
        kin = pk.real_kinematics(a.arm)
        setup = pk.DEFAULT_SETUPS[a.arm]
        jobs = [j for j in wve.plan(a.arm, a.piece, kin, setup.area) if j[0] == a.spot]
        if not jobs:
            raise rc.Stop(f"자리 '{a.spot}' 를 못 풂 (위 '건너뜀' 이유 확인)")
        _, job, q, _ = jobs[0]
        if not 0.0 <= a.raise_mm <= 30.0:
            raise rc.Stop("--raise 는 0~30mm")
        base = [float(v) for v in q["base"][:5]]
        if a.raise_mm:
            x, y = (float(v) for v in job.view_xy)
            up = kin.solve(x, y, job.view_z + a.raise_mm, job.view_yaw, base, False)
            if up is None:
                raise rc.Stop(f"보는 자세 위 {a.raise_mm:.0f}mm 를 IK 로 못 풂 — 더 작게")
            if max(abs(float(up[k]) - base[k]) for k in range(5)) > 20.0:
                raise rc.Stop(
                    f"보는 자세 위 {a.raise_mm:.0f}mm 해가 보는 자세와 너무 다름 "
                    f"({[round(float(v), 1) for v in up[:5]]}, 손목 뒤집힘 등) — 다른 값으로"
                )
            base = [float(v) for v in up[:5]]
        way = [q["high"], base] if q["high"] is not None else [base]
        floor = float(job.floor)
        idx = [] if a.hold_only else [JOINTS.index(n) for n in a.joints]
        tip0 = np.asarray(kin.tip(base), float)
        print(
            f"{a.arm} · {a.piece} {a.spot}: 보는 자세 명령 {[round(v, 1) for v in base]} · "
            f"손끝 ({tip0[0]:.0f}, {tip0[1]:.0f}, {tip0[2]:.0f}) · 바닥 {floor:.0f}mm"
        )
        bad = plan_check(kin, setup.area, floor, base, idx, a.steps)
        if bad:
            print("길 검사에 걸린 걸음 (움직이지 않음):")
            for b in bad:
                print("  ", b)
            raise rc.Stop("--steps 를 줄이거나 --joints 를 빼고 다시")
        n = len(idx) * len(a.steps) * 2 * a.repeat
        print(f"걸음 {n}개 (관절 {a.joints} · 걸음 {a.steps}° · ± · {a.repeat}번) 길 검사 통과")
        if a.hold:
            print(
                f"버티기 {a.hold:.0f}초 ({HOLD_EVERY_S:.0f}초마다 재기 · 모터 {HOLD_STOP_TEMP_C}°C 이상이면 그만둠)"
            )
        if a.plan_only:
            return 0

        from spikes.ik_pick_place import connect, leave_fold

        tag = "" if a.pid is None else "_P{}I{}D{}".format(*a.pid)
        folder = LOG_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}_{a.arm}_{a.piece}{tag}"
        if a.pid is not None and not rc._enter(
            f"\n게인 P{a.pid[0]} I{a.pid[1]} D{a.pid[2]} 로 연결합니다. 연결하는 순간 토크가 잠깐 풀려 "
            "팔이 처질 수 있습니다 — 팔을 접힌 자세 · 매트 위에 두고 Enter (q = 끝): "
        ):
            return 1
        arm = connect(a.arm, pid=None if a.pid is None else tuple(a.pid))
        danger = motion.danger_check(arm)
        rows: list[dict] = []
        meta: dict = {}

        def move(name: str, q5) -> None:
            now = arm.read_joints()
            if now is None:
                raise rc.Stop(f"{name}: 관절 읽기 실패")
            # 팔이 처져 이미 바닥 기준보다 낮게 서 있으면 (12/15 팔 1: 명령 50 → 실제 30mm),
            # 지금 높이보다 더 내려가지 않는 길만 허락한다 (올라가는 길은 가고, 더 낮아지는 길은 막음)
            here = float(np.asarray(kin.tip(now[:5]), float)[2])
            low = min(floor, here - 1.0)
            if why := check_path(kin, setup.area, low, now, q5):
                raise rc.Stop(f"{name}: {why} — 움직이지 않았습니다")
            step = motion.Step(name, (*(float(v) for v in q5[:5]), float(setup.open_pct)))
            r = motion.execute(
                arm, motion.Plan([step]), a.speed, setup.close_pct, setup.open_pct, danger
            )
            if r.status != "DONE":
                raise rc.Stop(f"{name}: {r.status} {r.message}")

        try:
            if not leave_fold(arm, a.arm):
                return 1
            if not rc._enter(
                f"\n{a.arm} 를 {a.piece} {a.spot} 보는 자세로 옮깁니다. 팔 아래 매트를 비우고 Enter (q = 끝): "
            ):
                return 1
            for i, p in enumerate(way):
                if i == len(way) - 1:
                    break
                move("위 자리", p)
            move("재는 자세", base)
            a0, ok0 = settle(arm, 1.5)
            t_cmd = np.asarray(kin.tip(base), float)
            t_act = np.asarray(kin.tip(a0[:5]), float)
            meta = {
                "arm": a.arm,
                "piece": a.piece,
                "spot": a.spot,
                "raise_mm": a.raise_mm,
                "base_cmd": base,
                "base_actual": a0,
                "base_err": [round(a0[k] - base[k], 2) for k in range(5)],
                "tip_cmd": [round(float(v), 1) for v in t_cmd],
                "tip_actual": [round(float(v), 1) for v in t_act],
                "speed": a.speed,
                "pid": None if a.pid is None else list(a.pid),
                "base_jitter": jitter(arm),
                "base_motors": motors(arm),
            }
            print(
                "재는 자세 실제 − 명령:",
                meta["base_err"],
                f"· 손끝 높이 명령 {t_cmd[2]:.1f} → 실제 {t_act[2]:.1f}mm",
                f"· 흔들림 {meta['base_jitter']}°",
                "" if ok0 else "(멈춤 확인 못 함)",
            )
            for j in idx:
                for rep in range(a.repeat):
                    for ds, qs in step_cmds(base, j, a.steps):
                        start, _ = settle(arm, 0.2)
                        move(f"{JOINTS[j]} {ds:+.1f}°", qs)
                        mid, ok1 = settle(arm)
                        shake = jitter(arm)
                        move(f"{JOINTS[j]} 돌아옴", base)
                        end, ok2 = settle(arm)
                        mot = motors(arm)
                        t_s = np.asarray(kin.tip(start[:5]), float)
                        t_m = np.asarray(kin.tip(mid[:5]), float)
                        row = {
                            "joint": JOINTS[j],
                            "rep": rep,
                            "cmd_step": ds,
                            "moved": round(mid[j] - start[j], 2),
                            "back": round(end[j] - mid[j], 2),
                            "err_after_step": round(mid[j] - qs[j], 2),
                            "err_after_back": round(end[j] - base[j], 2),
                            "others_moved": round(
                                max(abs(mid[k] - start[k]) for k in range(5) if k != j), 2
                            ),
                            "tip_mm": round(float(np.linalg.norm(t_m - t_s)), 2),
                            "settled": ok1 and ok2,
                            "jitter": shake,
                            "motors": mot,
                            "start": start,
                            "mid": mid,
                            "end": end,
                        }
                        rows.append(row)
                        print(
                            f"  {JOINTS[j]:13} {ds:+4.1f}° → 움직임 {row['moved']:+5.2f}° "
                            f"(돌아옴 {row['back']:+5.2f}°) 손끝 {row['tip_mm']:4.1f}mm "
                            f"남은 오차 {row['err_after_step']:+5.2f}°"
                            + ("" if row["settled"] else "  (멈춤 확인 못 함)")
                        )
            if a.hold:
                print(f"\n재는 자세로 {a.hold:.0f}초 버팁니다 (Ctrl+C = 그 자리에 세움)")
                meta["hold"] = hold_samples(arm, kin, base, a.hold)
            move("위로", way[0])
        except KeyboardInterrupt:
            arm.stop()
            meta["stopped"] = "Ctrl+C"
            raise rc.Stop("Ctrl+C — 그 자리에 멈췄습니다 (토크 유지)") from None
        except rc.Stop as e:
            meta["stopped"] = str(e)  # 멈춘 이유도 기록에 남긴다
            raise
        finally:
            if rows or meta.get("hold"):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "report.json").write_text(
                    json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False, indent=1),
                    encoding="utf-8",
                )
                print("기록:", folder / "report.json")
                summary(rows)
                hold_summary(meta.get("hold") or [])
            arm.close()
        return 0
    except (rc.Stop, ValueError) as e:
        print(f"멈춤: {e}")
        return 1


def summary(rows: list[dict]) -> None:
    """관절 · 걸음마다 명령 대비 실제 움직임 비율 (1.0 = 그대로 따라감, 0 = 안 움직임)."""
    print("\n요약: 움직임 / 명령 (+ 방향 · − 방향), 손끝 mm 평균")
    keys = sorted({(r["joint"], abs(r["cmd_step"])) for r in rows}, key=lambda k: (k[0], k[1]))
    for jn, s in keys:
        parts = []
        for sign in (1, -1):
            rs = [r for r in rows if r["joint"] == jn and r["cmd_step"] == sign * s]
            if rs:
                ratio = np.mean([r["moved"] / r["cmd_step"] for r in rs])
                parts.append(f"{'+' if sign > 0 else '-'} {ratio:4.2f}")
        tip = np.mean([r["tip_mm"] for r in rows if r["joint"] == jn and abs(r["cmd_step"]) == s])
        print(f"  {jn:13} {s:3.1f}°: {' · '.join(parts)}  손끝 {tip:4.1f}mm")
    shakes = [r["jitter"] for r in rows if r.get("jitter")]
    if shakes:
        worst = np.nanmax(np.asarray(shakes, float), axis=0)
        print("흔들림 최대 (멈춘 뒤 1초, 관절별 °):", [round(float(v), 2) for v in worst])
    temps = [t for r in rows for t in ((r.get("motors") or {}).get("temp") or {}).values()]
    loads = [v for r in rows for v in ((r.get("motors") or {}).get("load") or {}).values()]
    if temps:
        print(f"모터 온도 최대 {max(temps):.0f}°C · 부하 최대 {max(loads):.0f}%")


def hold_summary(hold: list[dict]) -> None:
    """버티기 요약: 처음과 끝의 오차 · 손끝 높이 · 온도 (쌓이면 끝이 더 크다)."""
    if len(hold) < 1:
        return
    f, last = hold[0], hold[-1]

    def hottest(r):
        t = list(((r.get("motors") or {}).get("temp") or {}).values())
        return max(t) if t else float("nan")

    print(f"\n버티기 요약 ({last['t_s']:.0f}초, 재기 {len(hold)}번):")
    print(f"  관절 오차 처음 {f['err']} → 끝 {last['err']}°")
    print(f"  손끝 높이 처음 {f['tip_z']:.1f} → 끝 {last['tip_z']:.1f}mm")
    print(f"  모터 온도 최대 처음 {hottest(f):.0f} → 끝 {hottest(last):.0f}°C")
    print(f"  흔들림 최대 {max(max(r['jitter']) for r in hold):.2f}°")
    if "stopped" in last:
        print("  ", last["stopped"])


if __name__ == "__main__":
    raise SystemExit(main())
