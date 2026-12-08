"""위층 잡기 동작 후보 비교 (#183): 지금 계획기로 안 되는 경우를 어느 동작이 푸는가.

팔 · 카메라를 열지 않는다. 계산만 한다. 앱 코드 · 안전 제한은 바꾸지 않는다.

지금 계획기는 위층(2 · 3층) 칸을 잡는 높이에서 "내려가기 전 높이 50mm" 검사에 걸린다.
대상은 posture_check.py pick 결과에서 집기가 안 된 경우다 (팔 1 지금, 팔 2 는 "any" 가정).
위층 잡는 칸만 시험한다.

후보
  tall   지금 pick_hold 계산 그대로, 내려가기 전 높이만 잡는 높이 + 27.5mm (수직), 더 들기 없음
  low    내려가기 전 높이 = 잡는 높이 + 20mm (수직). 옮길 높이까지 모자란 만큼만 기울여 든다
  tilt±N 집게를 받침 쪽 수직면에서 N도 기울여 잡는다 (+ = 손가락이 받침 바깥쪽을 향함).
         5축이라 옆으로는 못 기울인다 → 닫는 방향이 칸 면과 어긋나는 각이 생긴다 (10° 까지 허용)

보지 않은 것: 손가락 · 집게 몸통과 조각의 부딪힘, 손 위 · 전달 칸에 놓는 단계, 실제 팔의 처짐.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes/upper_grasp_check.py
        --from-json logs/posture_pick.json --out logs/upper_grasp.json
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.types import ObjectInfo  # noqa: E402
from app.skills import band_handover as bh  # noqa: E402
from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from app.skills.upper_grasp import (  # noqa: E402, F401 — 테스트가 쓰는 이름
    MISALIGN_MAX_DEG,
    misalign_deg,
    path_problem,
    tilted_ik,
)
from spikes import posture_check as pc  # noqa: E402
from spikes import slot_layout_check as lay  # noqa: E402

TILTS = (15.0, -15.0, 30.0, -30.0)


def check(row: dict) -> dict:
    """posture_pick.json 의 한 줄 → 후보마다 되는지 (None = 됨, 아니면 마지막 이유)."""
    arm_id, piece = row["arm"], row["piece"]
    setups = pc.setups_for(row["scenario"])
    s = setups[arm_id]
    settings = bh.load_settings()
    from app.core import hand_zone as hz

    kin = pk.real_kinematics(arm_id)
    cells = pc.posture_cells(piece, row["posture"])
    xy = (row["x"], row["y"])
    obj = ObjectInfo(f"{piece}_0", piece, 1.0, (*xy, 0.0), row["yaw"], None)
    start = lay.wait_joints(arm_id, settings)[:5]
    wait = settings.wait_mm[arm_id]
    wait_box = settings.side_box(arm_id, hz.load().band_x_mm)
    corners = grasp.piece_corners(cells, obj.pose_mm[:2], obj.yaw_deg, pk.CUBE_MM)
    grasps = [
        g
        for g in grasp.plan_grasps(cells, obj.pose_mm[:2], obj.yaw_deg, pk.CUBE_MM, s.max_open_mm)
        if g.center_mm[2] > pk.CUBE_MM
    ]
    out = {k: row[k] for k in ("scenario", "arm", "piece", "posture", "x", "y", "yaw", "layers")}
    methods = ("tall", "low", *(f"tilt{t:+.0f}" for t in TILTS))
    got: dict[str, dict] = {m: {"ok": False, "why": "위층 잡는 칸 없음"} for m in methods}
    for g in grasps:
        gz = float(g.center_mm[2])
        a = motion.Spot(g.center_mm[0], g.center_mm[1], g.yaw_deg)
        if not motion.inside(s.area, a.x, a.y):
            for v in got.values():
                if not v["ok"]:
                    v["why"] = "확인 범위 밖"
            continue
        for name in methods:
            if got[name]["ok"]:
                continue
            try:
                why, extra = _try(name, kin, arm_id, s, a, gz, start, wait, wait_box, corners)
            except ValueError as e:
                why, extra = str(e), {}
            got[name] = {"ok": not why, "why": why[:120], "grasp_z": gz, **extra}
    out["methods"] = got
    return out


def _try(name, kin, arm_id, s, a, gz, start, wait, wait_box, corners) -> tuple[str, dict]:
    top = gz + pk.CUBE_MM / 2
    if name in ("tall", "low"):
        above = gz + (27.5 if name == "tall" else 20.0)
        ga = motion.aim_grasp(kin.solve, kin.axes, a, above, None, s.grasp_shift, s.mat_bias)
        if name == "tall":
            plan = bh.plan_pick_hold(
                kin.solve,
                kin.tip,
                (*start, s.open_pct),
                ga.tip,
                wait,
                wait_box,
                s.open_pct,
                s.close_pct,
                gz,
                above,
                s.area,
                kin.limits,
                lambda q: motion.held_low(kin.tip, kin.frame, q, corners),
                lift_mm=0.0,
                a_seed=ga.seed,
            )
            down = next(st for st in plan.steps if st.name == "A 로 내려감")
            return motion.jaw_problem(kin.axes, down.joints, ga), {}
        up = kin.solve(ga.tip.x, ga.tip.y, above, ga.tip.yaw, list(ga.seed), False)
        dn = None if up is None else kin.solve(ga.tip.x, ga.tip.y, gz, ga.tip.yaw, list(up), True)
        if up is None or dn is None:
            return "집게 수직으로 못 풂", {}
        bad = motion.jaw_problem(kin.axes, dn, ga)
        if bad:
            return bad, {}
        xy = (ga.tip.x, ga.tip.y)
        return path_problem(kin, start, xy, dn, up, corners, wait, wait_box, s.area, top), {}
    tilt = float(name[4:])
    first = tilted_ik(arm_id, a.x, a.y, gz, a.yaw, tilt, down=True)
    if first is None:
        return "그 기울기로 못 풂 (닿지 않거나 어긋남 큼)", {}
    gx, gy = kin.axes(first[0])
    off = s.grasp_shift[0] * np.asarray(gx) + s.grasp_shift[1] * np.asarray(gy)
    off = off + np.asarray(s.mat_bias, float)
    x, y = a.x - float(off[0]), a.y - float(off[1])
    dn = tilted_ik(arm_id, x, y, gz, a.yaw, tilt, seed=first[0], down=True)
    up = None if dn is None else tilted_ik(arm_id, x, y, gz + 20.0, a.yaw, tilt, seed=dn[0])
    if dn is None or up is None:
        return "그 기울기로 위 · 아래를 못 풂", {}
    why = path_problem(kin, start, (x, y), dn[0], up[0], corners, wait, wait_box, s.area, top)
    return why, {"misalign_deg": round(dn[1], 1)}


def report(rows: list[dict]) -> str:
    methods = list(rows[0]["methods"])
    lines = []
    for scenario, arm_id in (("now", "follower_1"), ("any", "follower_2")):
        part = [r for r in rows if r["scenario"] == scenario and r["arm"] == arm_id]
        if not part:
            continue
        lines.append(f"== {arm_id} ({scenario}) 지금 안 되는 {len(part)}번 중 새로 되는 수")
        lines.append("  자세     시도 " + " ".join(f"{m:>7}" for m in methods) + "  하나라도")
        keys = sorted({(r["piece"], r["posture"]) for r in part})
        for key in [*keys, None]:
            p = part if key is None else [r for r in part if (r["piece"], r["posture"]) == key]
            label = "합계" if key is None else f"{key[0][5:].upper()}{key[1]}"
            cells = " ".join(f"{sum(r['methods'][m]['ok'] for r in p):>7}" for m in methods)
            either = sum(any(v["ok"] for v in r["methods"].values()) for r in p)
            lines.append(f"  {label:<7} {len(p):>4} {cells}  {either}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--from-json", default="logs/posture_pick.json", help="posture_check.py pick 결과"
    )
    ap.add_argument("--out", default="logs/upper_grasp.json")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--report-only", action="store_true", help="--out 의 저장 결과로 표만 출력")
    a = ap.parse_args(argv)
    out = Path(a.out)
    if a.report_only:
        print(report(json.loads(out.read_text(encoding="utf-8"))))
        return 0
    rows = json.loads(Path(a.from_json).read_text(encoding="utf-8"))
    todo = [
        r
        for r in rows
        if not r["pick"] and r["scenario"] == ("now" if r["arm"] == "follower_1" else "any")
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    done = []
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for i, r in enumerate(pool.map(check, todo), 1):
            done.append(r)
            if i % 10 == 0 or i == len(todo):
                print(f"{i}/{len(todo)}", flush=True)
                out.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
    print("저장:", out)
    print(report(done))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
