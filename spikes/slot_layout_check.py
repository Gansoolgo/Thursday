"""7조각을 어느 칸 · 방향에 두면 지금 계획기로 집히는지 계산한다 (#183, 12/14 데모 준비).

팔 · 카메라를 쓰지 않는다. 계산만 한다 (실제 IK, 한 번에 몇 분). 옆 조각을 알려 주지 않으므로
집게를 똑바로 세워 집는 것만 센다 — 기울여 잡기 (config/grasp.yaml tilt_max_deg) 는 안 들어간다.

경우 하나 = 칸 하나 · 조각 하나 · 방향 (--yaw-step 간격, 기본 90°). 조각은 칸 가운데에 기본 자세
(grasp.SHAPES, 뒤집지 않음) 로 놓였다고 본다. 세 가지를 따로 본다.

- 집기: 조립 흐름 `BandHandover.pick_hold` 계획이 서는가 (집어 대기 자리로).
- 놓기: 이어서 그 팔 전달 칸에 `place_held` 계획이 서는가.
- 보기: 손목 맞추기 보는 자세가 확인 범위 안이고 IK 가 풀리는가. 기준 촬영 도구
  (spikes/wrist_ref_capture.py) 가 방향 --view-yaw 로 세트를 찍었다고 보고, 앱(WristAligner)처럼
  조각이 돈 만큼 보는 자리 · 방향을 같이 돌린다. 조각과 손끝의 관계는 12/07 팔 1 · L 값이라
  팔 2 와 다른 조각에서는 실물 확인이 필요하다.

기본은 지금 코드 값 (pick_place.DEFAULT_SETUPS) 만 센다. --r1r2 를 주면 팔 2 에 12/07 실측 목록
R1 · R2 자리를 더한 가정도 센다 (docs/plan/proposals/2026-12-07_arm2-measure-list.md). 12/09 부터
팔 2 는 칸별 값을 쓰지 않아 이 가정은 지금 코드와 맞지 않는다 — 예전 결과를 다시 볼 때만 쓴다.

실행 (PowerShell, 레포 폴더에서):
    .venv\\Scripts\\python.exe -X utf8 spikes/slot_layout_check.py --out logs/slot_layout.json
    # 15° 간격으로 계산하고 그림 페이지 만들기 (logs/slot_layout.html)
    .venv\\Scripts\\python.exe -X utf8 spikes/slot_layout_check.py --yaw-step 15 --out logs/slot_layout_15.json
    .venv\\Scripts\\python.exe -X utf8 spikes/slot_layout_page.py logs/slot_layout_15.json
    # 저장한 결과로 보기만 다시 (보는 방향 후보마다 몇 가지가 되는지)
    .venv\\Scripts\\python.exe -X utf8 spikes/slot_layout_check.py --from-json logs/slot_layout.json --scan-view
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.layout import load_soma_slots  # noqa: E402
from app.core.types import ObjectInfo, SkillResult, Slot  # noqa: E402
from app.skills import band_handover as bh  # noqa: E402
from app.skills import grasp, motion  # noqa: E402
from app.skills import pick_place as pk  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402

ARMS = ("follower_1", "follower_2")
YAW_STEP = 90.0  # 조각 방향 간격 기본값 (°)
GRIP_HOLD_PCT = 15.0  # 쥔 조각에 막혀 멈춘 집게 (앱 가짜 팔 MOCK_GRIP_HOLD_PCT 와 같음)
VIEW_YAW = 90.0  # 기준 촬영 방향 기본값 (wrist_ref_capture.VIEW_YAW 와 같음)
VIEW_YAWS = (90.0, -90.0, 0.0, 180.0)  # --scan-view 가 견줄 방향
HAND_ID = {"follower_1": "H1", "follower_2": "H2"}
# R1 · R2 를 재면 더해질 값: (칸, SlotGrip)
R1R2 = (
    ("S4", pk.SlotGrip(90.0, -8.0, 9.0, (366.25, 352.5))),
    ("S5", pk.SlotGrip(90.0, -8.0, 9.0, (446.25, 352.5))),
    ("S6", pk.SlotGrip(0.0, -2.0, 11.0, (385.0, 313.75))),
    ("S7", pk.SlotGrip(0.0, -2.0, 11.0, (465.0, 313.75))),
)


def setups_for(scenario: str) -> dict:
    """scenario: "now" (코드 값) · "r1r2" (팔 2 에 R1 · R2 자리를 더하고 범위를 넓힘)."""
    setups = dict(pk.DEFAULT_SETUPS)
    if scenario == "now":
        return setups
    s = setups["follower_2"]
    grips = {k: tuple(v) for k, v in (s.slot_grips or {}).items()}
    for slot_id, g in R1R2:
        grips[slot_id] = (*grips.get(slot_id, ()), g)
    (x0, x1), (y0, y1) = s.area
    d = pk.SLOT_GRIP_NEAR_MM
    xs = [g.at_mm[0] for _, g in R1R2]
    ys = [g.at_mm[1] for _, g in R1R2]
    area = (
        (min(x0, min(xs) - d), max(x1, max(xs) + d)),
        (min(y0, min(ys) - d), max(y1, max(ys) + d)),
    )
    setups["follower_2"] = replace(s, slot_grips=grips, area=area)
    return setups


def piece_obj(piece: str, center_xy, yaw: float) -> ObjectInfo:
    layers = pk._layers(grasp.SHAPES[piece])
    return ObjectInfo(
        f"{piece}_0",
        piece,
        1.0,
        (float(center_xy[0]), float(center_xy[1]), layers * pk.CUBE_MM / 2),
        float(yaw),
        None,
    )


class _PlanArm:
    """계획만 보려는 가짜 팔: 읽기는 마지막 계획의 끝 자세를 돌려주고 움직이지 않는다."""

    stopped = False

    def __init__(self, q):
        self.q = [float(v) for v in q]

    def read_joints(self):
        return list(self.q)


class _PlanOnly(bh.BandHandover):
    """실행 대신 계획 끝 자세만 기억한다."""

    def _run(
        self, arm_id, plan, obs, t0, box, hand_ok=None, sent=None, back_from=None
    ) -> SkillResult:
        q = [float(v) for v in plan.steps[-1].joints]
        # 집기 (obs 에 object) 는 닫기 값으로 끝나지만 실제 팔은 조각에 막혀 덜 닫힌다.
        # 닫기 값을 그대로 돌려주면 place_held 가 늘 "쥔 조각 없음" 으로 거절한다.
        if "object" in obs:
            q[motion.GRIPPER] = max(q[motion.GRIPPER], GRIP_HOLD_PCT)
        self.arms[arm_id].q = q
        return self._result("SUCCESS", None, obs, t0)


def wait_joints(arm_id: str, settings) -> list[float]:
    """대기 자리 근처의 출발 자세 (손끝만 맞춤) + 집게."""
    kin = pk.real_kinematics(arm_id)
    seed = (0.0, -30.0, 20.0, 80.0, 0.0)
    q = motion.reach_pose(kin.tip, seed, settings.wait_mm[arm_id], kin.limits)
    return [*(float(v) for v in q[:5]), 40.0]


def view_why(arm_id: str, piece: str, slot_xy, yaw: float, area, view_yaw: float) -> str:
    """보는 자세가 되면 "", 아니면 이유. 앱처럼 정답 칸 배치를 지금 배치에 맞춰 θ 를 구한다."""
    cells = grasp.SHAPES[piece]
    foot_ref = wr.cell_centers(cells, 0.0, (0.0, 0.0))
    theta = wr.match_footprint(foot_ref, wr.cell_centers(cells, yaw, slot_xy))[0]
    a = wr.wrap180(view_yaw + theta)
    x, y = (float(v) for v in wr.view_tip(slot_xy, a))
    z = wr.view_height(cells)
    if not motion.inside(area, x, y):
        return f"보는 자리 ({x:.0f}, {y:.0f}) 확인 범위 밖"
    if pk.real_kinematics(arm_id).solve(x, y, z, a, None, False) is None:
        return f"보는 자리 ({x:.0f}, {y:.0f}, 높이 {z:.0f}) IK 못 풂"
    return ""


def recheck_view(results: list[dict], view_yaw: dict[str, float]) -> list[dict]:
    """저장한 결과의 보기 항목만 팔별 방향으로 다시 계산한다."""
    storage, _arm_of, _cfg = load_soma_slots()
    center = {s.id: s.center_mm[:2] for s in storage}
    out = []
    for r in results:
        arm_id = r["arm"]
        area = setups_for(r["scenario"])[arm_id].area
        bad = view_why(arm_id, r["piece"], center[r["slot"]], r["yaw"], area, view_yaw[arm_id])
        out.append({**r, "view": not bad, "why": r["why"] if not r["pick"] else bad[:160]})
    return out


def check_case(case: tuple[str, str, str, str, float]) -> dict:
    """(scenario, 팔, 칸, 조각, 방향) → 집기 · 놓기 · 보기 결과."""
    scenario, arm_id, slot_id, piece, yaw = case
    setups = setups_for(scenario)
    settings = bh.load_settings()
    storage, _arm_of, cfg = load_soma_slots()
    slots = {s.id: s for s in storage}
    size = tuple(float(v) for v in cfg["slot_mm"])
    hand_slots = {
        str(hid): Slot(str(hid), "handover", (*map(float, h["center_mm"]), 0.0), size, None)
        for hid, h in cfg["handover"].items()
    }
    from app.core import hand_zone as hz

    arm = _PlanArm(wait_joints(arm_id, settings))
    band = _PlanOnly(
        {arm_id: arm},
        settings,
        hz.load().band_x_mm,
        setups=setups,
        posture=pk.canonical_posture,
        slots=slots,
        handover_slots=hand_slots,
        handover_poses=pk.load_handover_poses(),
    )
    obj = piece_obj(piece, slots[slot_id].center_mm[:2], yaw)
    out = {"scenario": scenario, "arm": arm_id, "slot": slot_id, "piece": piece, "yaw": yaw}
    got = band.pick_hold(arm_id, obj)
    out["pick"] = got.status == "SUCCESS"
    if not out["pick"]:
        reasons = got.observations.get("reasons") or [got.observations.get("reason", "")]
        out.update(place=False, view=False, why=str(reasons[0])[:160])
        return out
    out["place"] = (
        band.place_held(arm_id, HAND_ID[arm_id], got.observations["held"]).status == "SUCCESS"
    )
    bad = view_why(arm_id, piece, slots[slot_id].center_mm[:2], yaw, setups[arm_id].area, VIEW_YAW)
    out.update(view=not bad, why=bad[:160])
    return out


def yaws_for(step: float) -> tuple[float, ...]:
    """0° 부터 step 간격으로 360° 앞까지."""
    if not 0 < step <= 360:
        raise ValueError(f"각도 간격은 0 보다 크고 360 이하여야 합니다: {step}")
    return tuple(i * step for i in range(math.ceil(360 / step - 1e-9)))


def cases(yaw_step: float = YAW_STEP, r1r2: bool = False) -> list[tuple]:
    storage, arm_of, _cfg = load_soma_slots()
    yaws = yaws_for(yaw_step)
    out = []
    for s in storage:
        arm_id = arm_of[s.id]
        scenarios = ("now", "r1r2") if r1r2 and arm_id == "follower_2" else ("now",)
        out += [
            (sc, arm_id, s.id, p, y)
            for sc in scenarios
            for p, y in itertools.product(grasp.SHAPES, yaws)
        ]
    return out


def layouts(results: list[dict], scenario: str, need: tuple[str, ...]) -> list[dict]:
    """칸마다 조각 하나씩 (7개 모두 다름) 놓아, need 항목이 모두 되는 방향이 있는 배치들."""
    ok: dict[tuple[str, str], list[float]] = {}
    slots: dict[str, str] = {}
    for r in results:
        if r["scenario"] != (scenario if r["arm"] == "follower_2" else "now"):
            continue
        slots[r["slot"]] = r["arm"]
        if all(r[k] for k in need):
            ok.setdefault((r["slot"], r["piece"]), []).append(r["yaw"])
    ids = sorted(slots)
    found = []
    for perm in itertools.permutations(grasp.SHAPES, len(ids)):
        if all((s, p) in ok for s, p in zip(ids, perm, strict=True)):
            found.append({s: (p, ok[(s, p)]) for s, p in zip(ids, perm, strict=True)})
    # 방향 선택지가 많은 배치가 실물에서 덜 까다롭다
    return sorted(
        found,
        key=lambda d: (-min(len(v[1]) for v in d.values()), -sum(len(v[1]) for v in d.values())),
    )


def scenarios_in(results: list[dict]) -> tuple[str, ...]:
    return ("now", "r1r2") if any(r["scenario"] == "r1r2" for r in results) else ("now",)


def report(results: list[dict]) -> str:
    lines = []
    for scenario in scenarios_in(results):
        lines.append(
            f"== 팔 2 {'지금 코드' if scenario == 'now' else 'R1 · R2 를 잰 뒤 (가정)'} =="
        )
        for arm_id in ARMS:
            rows = [
                r
                for r in results
                if r["arm"] == arm_id
                and r["scenario"] == (scenario if arm_id == "follower_2" else "now")
            ]
            n = len(rows)
            lines.append(
                f"{arm_id}: 집기 {sum(r['pick'] for r in rows)}/{n} · "
                f"놓기까지 {sum(r['pick'] and r['place'] for r in rows)}/{n} · "
                f"보기까지 {sum(r['pick'] and r['place'] and r['view'] for r in rows)}/{n}"
            )
        for need in (("pick",), ("pick", "place"), ("pick", "place", "view")):
            found = layouts(results, scenario, need)
            lines.append(f"  7조각 배치 ({'+'.join(need)}): {len(found)}가지")
            if found:
                best = found[0]
                lines.append(
                    "    예: "
                    + " · ".join(
                        f"{s}={p[5:].upper()}({'/'.join(f'{y:.0f}' for y in yaws)}°)"
                        for s, (p, yaws) in best.items()
                    )
                )
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(ROOT / "logs" / "slot_layout.json"))
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--yaw-step", type=float, default=YAW_STEP, help="조각 방향 간격 (°)")
    ap.add_argument(
        "--r1r2", action="store_true", help="팔 2 R1 · R2 가정도 센다 (12/09 뒤 코드와 안 맞음)"
    )
    ap.add_argument("--from-json", help="집기 · 놓기는 저장한 결과를 쓰고 보기만 다시 계산")
    ap.add_argument(
        "--view-yaw",
        type=float,
        nargs=2,
        default=(VIEW_YAW, VIEW_YAW),
        metavar=("ARM1", "ARM2"),
        help="--from-json 에서 팔별 보는 방향",
    )
    ap.add_argument("--scan-view", action="store_true", help="보는 방향 후보마다 되는 수를 센다")
    a = ap.parse_args(argv)
    if not 0 < a.yaw_step <= 360:
        ap.error("--yaw-step 은 0 보다 크고 360 이하여야 합니다")
    if a.from_json:
        saved = json.loads(Path(a.from_json).read_text(encoding="utf-8"))
        if a.scan_view:
            for v in VIEW_YAWS:
                got = recheck_view(saved, {arm_id: v for arm_id in ARMS})
                for arm_id in ARMS:
                    sc = scenarios_in(saved)[-1] if arm_id == "follower_2" else "now"
                    rows = [r for r in got if r["arm"] == arm_id and r["scenario"] == sc]
                    for layers in (1, 2):
                        part = [
                            r
                            for r in rows
                            if wr.view_height(grasp.SHAPES[r["piece"]]) == layers * 25 + 20
                        ]
                        print(
                            f"방향 {v:+.0f} {arm_id} {layers}층: 보기 {sum(r['view'] for r in part)}/{len(part)} · "
                            f"집기+놓기+보기 {sum(r['pick'] and r['place'] and r['view'] for r in part)}",
                            flush=True,
                        )
            return 0
        results = recheck_view(saved, dict(zip(ARMS, a.view_yaw, strict=True)))
    else:
        todo = cases(a.yaw_step, a.r1r2)
        results = []
        with ProcessPoolExecutor(max_workers=a.workers) as pool:
            for i, r in enumerate(pool.map(check_case, todo), 1):
                results.append(r)
                if i % 20 == 0 or i == len(todo):
                    print(f"{i}/{len(todo)}", flush=True)
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        print("저장:", out)
    print(report(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
