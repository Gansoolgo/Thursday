"""아무렇게나 놓은 조각 계산 (#183): 눕는 자세 24가지 × 임의 위치 · 각도.

팔 · 카메라를 열지 않는다. 계산만 한다.

pick    자세마다 그 팔 칸 안 임의 자리 · 각도에 놓았을 때 집기 · 놓기 · 손목 보기 계획이 서는가.
        팔 2 는 두 가지: "now" = 지금 코드 (잰 자리만), "any" = 가정 (팔 1 처럼 칸 어디서나 잡을 수
        있게 쟀다면). "any" 는 계산용이며 실제 안전 제한을 바꾸지 않는다.
vision  자세를 카메라가 구분할 수 있는가. 보정값으로 만든 가짜 마스크(잡음 없음)를 위 카메라만 /
        위 + 측면으로 맞춰 본다. 잡음이 없는 가장 좋은 경우라 실물은 이보다 나쁘다.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes/posture_check.py pick --out logs/posture_pick.json
    .venv\\Scripts\\python.exe -X utf8 spikes/posture_check.py vision --out logs/posture_vision.json
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.layout import load_soma_slots  # noqa: E402
from app.core.types import ObjectInfo, Slot  # noqa: E402
from app.skills import band_handover as bh  # noqa: E402
from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from app.vision import soma_pose as sp  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402
from spikes import slot_layout_check as lay  # noqa: E402

OFFSET_MM = 20.0  # 칸 가운데에서 이만큼까지 벗어난 자리
SEED = 183
VIEW_YAW = 90.0


def postures() -> list[tuple[str, int]]:
    return [(p, po.index) for p, c in grasp.SHAPES.items() for po in sp.resting_postures(c)]


def posture_cells(piece: str, index: int):
    return sp.resting_postures(grasp.SHAPES[piece])[index].cells


def setups_for(scenario: str) -> dict:
    """ "now" = 코드 값. "any" = 팔 2 의 잰 자리 제한이 없다고 가정 (범위 = S4~S7 칸)."""
    setups = dict(pk.DEFAULT_SETUPS)
    if scenario == "now":
        return setups
    storage, arm_of, _ = load_soma_slots()
    xy = np.array([s.center_mm[:2] for s in storage if arm_of[s.id] == "follower_2"])
    lo, hi = xy.min(0) - OFFSET_MM - 15, xy.max(0) + OFFSET_MM + 15
    area = ((float(lo[0]), float(hi[0])), (float(lo[1]), float(hi[1])))
    f1 = setups["follower_1"]
    setups["follower_2"] = replace(
        setups["follower_2"],
        slot_grips=None,
        area=area,
        grasp_shift=f1.grasp_shift,
        mat_bias=f1.mat_bias,
    )
    return setups


def pick_cases(n: int) -> list[tuple]:
    """(scenario, 팔, 조각, 자세, 칸, x, y, yaw). 같은 SEED 면 같은 목록."""
    storage, arm_of, _ = load_soma_slots()
    rng = np.random.default_rng(SEED)
    out = []
    for arm_id in lay.ARMS:
        slots = [s for s in storage if arm_of[s.id] == arm_id]
        for piece, index in postures():
            for _ in range(n):
                s = slots[int(rng.integers(len(slots)))]
                dx, dy = rng.uniform(-OFFSET_MM, OFFSET_MM, 2)
                yaw = float(rng.uniform(0, 360))
                x, y = float(s.center_mm[0] + dx), float(s.center_mm[1] + dy)
                scenarios = ("now",) if arm_id == "follower_1" else ("now", "any")
                out += [(sc, arm_id, piece, index, s.id, x, y, yaw) for sc in scenarios]
    return out


def view_why(arm_id, cells, xy, yaw, area) -> str:
    a = wr.wrap180(VIEW_YAW + yaw)
    x, y = (float(v) for v in wr.view_tip(xy, a))
    z = wr.view_height(cells)
    if not motion.inside(area, x, y):
        return "보는 자리 확인 범위 밖"
    if pk.real_kinematics(arm_id).solve(x, y, z, a, None, False) is None:
        return f"보는 자리 IK 못 풂 (높이 {z:.0f})"
    return ""


def check_pick(case: tuple) -> dict:
    scenario, arm_id, piece, index, slot_id, x, y, yaw = case
    setups = setups_for(scenario)
    settings = bh.load_settings()
    storage, _, cfg = load_soma_slots()
    slots = {s.id: s for s in storage}
    size = tuple(float(v) for v in cfg["slot_mm"])
    hand_slots = {
        str(h): Slot(str(h), "handover", (*map(float, v["center_mm"]), 0.0), size, None)
        for h, v in cfg["handover"].items()
    }
    from app.core import hand_zone as hz

    cells = posture_cells(piece, index)
    layers = pk._layers(cells)
    obj = ObjectInfo(f"{piece}_0", piece, 1.0, (x, y, layers * pk.CUBE_MM / 2), yaw, None)
    arm = lay._PlanArm(lay.wait_joints(arm_id, settings))
    band = lay._PlanOnly(
        {arm_id: arm},
        settings,
        hz.load().band_x_mm,
        setups=setups,
        posture=lambda o: cells,
        slots=slots,
        handover_slots=hand_slots,
        handover_poses=pk.load_handover_poses(),
    )
    out = dict(
        zip(("scenario", "arm", "piece", "posture", "slot", "x", "y", "yaw"), case, strict=True)
    )
    out["layers"] = layers
    got = band.pick_hold(arm_id, obj)
    out["pick"] = got.status == "SUCCESS"
    out["place"] = False
    why = ""
    if out["pick"]:
        placed = band.place_held(arm_id, lay.HAND_ID[arm_id], got.observations["held"])
        out["place"] = placed.status == "SUCCESS"
    else:
        reasons = got.observations.get("reasons") or [got.observations.get("reason", "")]
        why = str(reasons[0])[:200]
    bad = view_why(arm_id, cells, (x, y), yaw, setups[arm_id].area)
    out.update(view=not bad, why=why, view_why=bad)
    return out


def cameras(local: Path | None) -> dict:
    """{"front": CameraModel, "side": CameraModel, "size": (w, h)} — 보정값 파일에서."""
    from app.vision import table_calib as tc

    cfg = tc.load() if local is None else tc.load(local=local)
    out = {}
    for name in ("front", "side"):
        c = cfg["cameras"][name]
        size = tuple(c.get("image_size") or (640, 480))
        out[name] = sp.CameraModel.from_homography(np.array(c["H"], float), size)
        out[f"{name}_shape"] = (size[1], size[0])
        out[f"{name}_source"] = f"{c.get('source')} {c.get('date')}"
    return out


def check_vision(case: tuple) -> dict:
    """(조각, 자세, x, y, yaw, local) → 위만 / 위 + 측면이 맞춘 자세와 다음 후보와의 점수 차."""
    piece, index, x, y, yaw, local = case
    cams = cameras(None if local is None else Path(local))
    cells = posture_cells(piece, index)
    masks = {
        n: sp.render_mask(cams[n], cells, yaw, (x, y), pk.CUBE_MM, cams[f"{n}_shape"])
        for n in ("front", "side")
    }
    out = {"piece": piece, "posture": index, "x": x, "y": y, "yaw": yaw}
    for name, use in (("top", ("front",)), ("both", ("front", "side"))):
        fits = sp.fit_piece_views([(masks[n], cams[n]) for n in use], piece, pk.CUBE_MM)
        if not fits:
            out[name] = {"ok": False, "got": None, "margin": 0.0}
            continue
        others = [f.iou for f in fits[1:]]
        out[name] = {
            "ok": fits[0].posture == index,
            "got": fits[0].posture,
            "margin": round(float(fits[0].iou - max(others)), 4) if others else 1.0,
        }
    return out


def vision_cases(local: str | None) -> list[tuple]:
    storage, _, _ = load_soma_slots()
    slots = {s.id: s.center_mm[:2] for s in storage}
    spots = [("S1", 17.0), ("S3", 118.0), ("S5", 233.0), ("S7", 321.0)]
    return [
        (p, i, float(slots[s][0]), float(slots[s][1]), yaw, local)
        for p, i in postures()
        for s, yaw in spots
    ]


def report_pick(rows: list[dict]) -> str:
    lines = []
    for scenario, arm_id in (("now", "follower_1"), ("now", "follower_2"), ("any", "follower_2")):
        part = [r for r in rows if r["scenario"] == scenario and r["arm"] == arm_id]
        if not part:
            continue
        n = len(part)
        lines.append(
            f"== {arm_id} ({scenario}) {n}번: 집기 {sum(r['pick'] for r in part)} · "
            f"집기+놓기 {sum(r['pick'] and r['place'] for r in part)} · "
            f"집기+놓기+보기 {sum(r['pick'] and r['place'] and r['view'] for r in part)}"
        )
        for piece, index in postures():
            p = [r for r in part if r["piece"] == piece and r["posture"] == index]
            if p:
                lines.append(
                    f"  {piece[5:].upper()}{index} {p[0]['layers']}층: 집기 "
                    f"{sum(r['pick'] for r in p)}/{len(p)} · 놓기까지 "
                    f"{sum(r['pick'] and r['place'] for r in p)} · 보기 {sum(r['view'] for r in p)}"
                )
    return "\n".join(lines)


def report_vision(rows: list[dict]) -> str:
    lines = []
    for name, label in (("top", "위 카메라만"), ("both", "위 + 측면")):
        ok = sum(r[name]["ok"] for r in rows)
        sure = sum(r[name]["ok"] and r[name]["margin"] >= 0.05 for r in rows)
        lines.append(f"{label}: 자세 맞음 {ok}/{len(rows)} · 점수 차 0.05 이상으로 맞음 {sure}")
    for piece, index in postures():
        p = [r for r in rows if r["piece"] == piece and r["posture"] == index]
        lines.append(
            f"  {piece[5:].upper()}{index}: 위 {sum(r['top']['ok'] for r in p)}/{len(p)} "
            f"(최소 차 {min(r['top']['margin'] for r in p):.2f}) · 위+측면 "
            f"{sum(r['both']['ok'] for r in p)}/{len(p)} (최소 차 {min(r['both']['margin'] for r in p):.2f})"
        )
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("pick", "vision"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--samples", type=int, default=8, help="pick: 자세 · 팔마다 임의 자리 수")
    ap.add_argument("--local", help="vision: 이 PC 카메라 보정 파일 (logs/hanbang/...yaml)")
    ap.add_argument("--from-json", help="계산하지 않고 저장한 결과로 표만 다시 출력")
    a = ap.parse_args(argv)
    report = report_pick if a.what == "pick" else report_vision
    if a.from_json:
        print(report(json.loads(Path(a.from_json).read_text(encoding="utf-8"))))
        return 0
    todo = pick_cases(a.samples) if a.what == "pick" else vision_cases(a.local)
    run = check_pick if a.what == "pick" else check_vision
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for i, r in enumerate(pool.map(run, todo), 1):
            rows.append(r)
            if i % 20 == 0 or i == len(todo):
                print(f"{i}/{len(todo)}", flush=True)
                out.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print("저장:", out)
    print(report(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
