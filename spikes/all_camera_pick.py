"""모든 카메라로 집기 — 팀 모듈만 이어 붙인 시험 (#183, 로컬 전용).

흐름 (팔은 움직이지 않는다. 계획만 보여 준다):
  1. 위 HP60C 사진 — bridge 가 없으면 MSMF 로 열고 뒤집어 640x480 (bridge 사진과 같음)
  2. 팀 World State (#14 · #195): 팀 보정 H (camera_calibration.yaml 'front', 재석님 12/02 값)
  3. 말 → 팀 계획기 (planner.plan_hybrid, 소마 세계) → 팀 Safety Gate (logic.gate_plan + World State)
  4. 팀 pick_place Skill (#182) choose(): 어느 팔로 · 어떻게 잡아 · 어디에 놓을지 (출발 전 계획)
  5. 손목 맞추기 (#183 wrist_grasp_flow) 는 그 다음 사람이 팔을 움직여 한다

쓰기:
  python spikes/all_camera_pick.py --bridge 0 "L 조각 1번 칸에 놔 줘"   (bridge 켜 둔 채)
  python spikes/all_camera_pick.py --top 4 "L 조각 1번 칸에 놔 줘"     (bridge 없을 때)
  python spikes/all_camera_pick.py --image 사진.jpg "V 조각 나한테 줘"
번호 0 (노트북 웹캠) 은 열지 않는다.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "logs" / "all_camera_pick"
HP60C_RAW = (642, 640)  # MSMF 로 연 HP60C 컬러 (높이, 너비) — 위아래가 뒤집혀 나온다


def fix_msmf(bgr: np.ndarray) -> np.ndarray:
    """MSMF 로 받은 HP60C 사진 → bridge 사진과 같은 모양 (뒤집기 + 640x480)."""
    import cv2

    if bgr.shape[:2] == HP60C_RAW:
        bgr = cv2.resize(cv2.flip(bgr, 0), (640, 480))
    return bgr


def grab(index: int, wait_s: float = 8.0) -> np.ndarray | None:
    """카메라 한 장 (BGR). 멈추면 None. 0번 (노트북 웹캠) 은 거절."""
    import cv2

    if index == 0:
        raise ValueError("0번은 노트북 웹캠이라 열지 않습니다")
    cap = cv2.VideoCapture(index, cv2.CAP_MSMF)
    got: list = [None]

    def loop():
        for _ in range(5):  # 처음 몇 장은 어둡다
            ok, f = cap.read()
            if ok:
                got[0] = f

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    t.join(wait_s)
    if not t.is_alive():
        cap.release()  # 멈춘 카메라는 release 도 멈출 수 있어 놓아 둔다
    return None if got[0] is None else fix_msmf(got[0])


def grab_bridge(index: int) -> np.ndarray | None:
    """팀 bridge 리더 (app/hw/camera.HP60CCamera) 로 한 장 (BGR)."""
    from app.hw.camera import HP60CCamera

    cam = HP60CCamera(index)
    if cam.open(wait_s=3.0) != "연결됨":
        print(cam.error)
        return None
    try:
        for _ in range(40):
            rgb, _depth = cam.read()
            if rgb is not None:
                return rgb[:, :, ::-1].copy()
            time.sleep(0.05)
        return None
    finally:
        cam.close()


def ready_robots(arms: list[str]) -> dict:
    """사람이 '연결 · 보정 됨' 이라고 한 팔만 IDLE. 나머지는 World State 기본(모름)."""
    from app.core.types import ARM_IDS

    return {
        a: (
            {"state": "IDLE", "calibrated": True, "holding": None}
            if a in arms
            else {"state": "DISCONNECTED", "calibrated": False, "holding": None}
        )
        for a in ARM_IDS
    }


LOCAL_CALIB = False  # --local-calib: 한방 0-8 로 다시 계산한 '이 PC' 위 카메라 보정을 씀 (시험용)


def see(rgb: np.ndarray, arms: list[str]):
    """사진 → 팀 World State (VisionResult)."""
    from app.ui import slots as sl
    from app.vision import table_calib as tc
    from app.vision import world_state as ws

    if LOCAL_CALIB:
        # world_state 는 '이 PC' 값을 일부러 안 받는다 (좌표 기록이 없어서). 여기서만 시험으로 쓴다.
        cam = tc.load()["cameras"][ws.TOP_CAM_KEY]
        H, size = np.asarray(cam["H"], float), tuple(cam.get("image_size") or (640, 480))
        src = f"위 카메라 보정: {cam.get('source')} 값 · {cam.get('date')} (시험용, 팀 값 아님)"
    else:
        H, size, src = ws.load_top_h()
    print(f"[보정] {src}")
    return ws.build_world_state(
        rgb, H=H, image_size=size, slots=sl.soma_slots(), robots=ready_robots(arms)
    )


def think(text: str, world: dict) -> tuple[dict, dict]:
    """말 → 팀 계획기 (소마 세계 + 보이는 물건 요약) → 팀 Gate."""
    from app.core import planner
    from app.ui import ai
    from app.ui import logic as lg
    from app.ui import pages_common as pc
    from app.ui import pages_think as pt
    from app.ui import slots as sl
    from app.vision import backend

    objects = [o["id"] for o in pc.objects_list("soma")]
    slots = sl.soma_slots()
    slot_ids = [s.id for s in slots]
    reach_of = sl.soma_reach()
    reachable = {s.id: reach_of[s.id] for s in slots if s.id in reach_of}
    catalog = planner.load_world("soma", objects)

    def generate(messages, schema):
        path = ai.model_path("llm")
        if path is None:
            raise FileNotFoundError("AI 계획 모델이 없습니다")
        messages = ai.with_world_state(messages, world)
        return backend.llm_generate_json(path, ai.default_device("llm"), messages, schema)

    t0 = time.perf_counter()
    pj, _raw, route = planner.plan_hybrid(text, "soma", catalog, pt.SKILL_NAMES, slot_ids, generate)
    plan = lg.from_plan_json(pj)
    print(f"[계획] {route} · {int((time.perf_counter() - t0) * 1000)} ms · {pj}")
    gate = lg.gate_plan(
        text,
        plan,
        skills=pt.SKILL_NAMES,
        objects=objects,
        slots=slot_ids,
        reachable=reachable,
        world="soma",
        world_state=world,
    )
    return plan, gate


class _NoMove:
    """팔 대신 넣는 값. 어떤 동작이든 부르면 에러 → 이 스크립트는 로봇을 움직일 수 없다."""

    def __init__(self, arm_id: str, joints: list[float] | None = None):
        self.arm_id = arm_id
        self.joints = joints  # 사람이 한방에서 연결한 팔의 지금 관절 (화면 값을 옮겨 적음)

    def read_joints(self) -> list[float] | None:
        return None if self.joints is None else list(self.joints)

    def __getattr__(self, name):
        raise RuntimeError(f"계획 전용: {self.arm_id}.{name} 는 부를 수 없음")


def choose(plan: dict, vision, start: dict[str, list[float]] | None = None) -> None:
    """Gate 를 지난 계획 → 팀 pick_place Skill 의 출발 전 계획 (팔은 안 움직임)."""
    from app.core.types import ARM_IDS, PlanStep
    from app.skills.pick_place import HandOverSkill, PickPlaceSkill
    from app.ui import logic as lg

    world = vision.world_state()
    core = lg.to_core_plan(plan, vision.world)
    for st in core["steps"]:
        if st["skill"] not in ("pick_place", "hand_over"):
            print(f"[Skill] {st['skill']}: 이 시험은 집기 · 건네기만 계획합니다")
            continue
        step = PlanStep(st["skill"], st["object_id"], st["slot_id"])
        obj = next((o for o in world.objects if o.id == step.object_id), None)
        if obj is None:
            print(f"[Skill] {step.object_id}: World State 에 없음")
            continue
        cls = PickPlaceSkill if step.skill == "pick_place" else HandOverSkill
        # 팔 자리에는 '움직이지 못하는 가짜'를 둔다: choose() 는 팔을 부르지 않고, 혹시 부르면 에러
        skill = cls(
            arms={a: _NoMove(a, (start or {}).get(a)) for a in ARM_IDS}, posture=vision.posture
        )
        got, why = skill.choose(step, world, obj)
        if got is None:
            print(f"[Skill] {step.object_id}: 계획 실패 {why}")
            continue
        g = got.grasp
        print(
            f"[Skill] {got.arm_id} 이 {obj.id} (x {obj.pose_mm[0]:.0f}, y {obj.pose_mm[1]:.0f}, "
            f"{obj.yaw_deg:.0f}°) 를 잡아 {got.dest.id} 에 놓음 · 잡는 자리 {g}"
        )
        for n in got.notes + got.plan.notes:
            print(f"   - {n}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--bridge", type=int, help="bridge 카메라 번호 (포트 표: 0 = 위)")
    src.add_argument("--top", type=int, help="위 HP60C 번호 (MSMF, 0 금지)")
    src.add_argument("--image", type=Path, help="저장한 위 카메라 사진 (640x480 BGR)")
    ap.add_argument("--arms", default="follower_1", help="연결 · 보정 된 팔 (쉼표로)")
    ap.add_argument("--local-calib", action="store_true", help="이 PC 위 카메라 보정 (시험용)")
    ap.add_argument(
        "--start",
        action="append",
        default=[],
        help="팔의 지금 관절 (읽기 값만): follower_1=j1,j2,j3,j4,j5,그리퍼",
    )
    ap.add_argument("text", nargs="?", help="시킬 말 (없으면 보이는 것만)")
    a = ap.parse_args(argv)

    import cv2

    global LOCAL_CALIB
    LOCAL_CALIB = a.local_calib
    if a.image:
        bgr = fix_msmf(cv2.imread(str(a.image)))
    else:
        bgr = grab_bridge(a.bridge) if a.bridge is not None else grab(a.top)
        if bgr is None:
            print("위 카메라가 사진을 안 줍니다 (bridge 창 · USB 확인)")
            return 2
        OUT.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(OUT / f"top_{time.strftime('%Y%m%d_%H%M%S')}.jpg"), bgr)
    vision = see(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), [s for s in a.arms.split(",") if s])
    w = vision.world
    print(f"[보임] valid={w['valid']}")
    for o in w["objects"]:
        x, y, _ = o["pose_mm"]
        yaw = "?" if o["yaw_deg"] is None else f"{o['yaw_deg']:.0f}°"
        print(
            f"   {o['id']:10s} {o['confidence']:.2f}  x {x:5.0f}  y {y:5.0f}  {yaw}  칸 {o['slot_id']}"
        )
    for n in vision.notes:
        print(f"   ! {n}")
    if not a.text:
        return 0
    plan, gate = think(a.text, w)
    print(f"[가드레일] {gate['v']} ({gate.get('code')}) {gate.get('msg', '')}")
    if gate["v"] == "OK":
        start = {}
        for item in a.start:
            arm, vals = item.split("=", 1)
            start[arm] = [float(v) for v in vals.split(",")]
        choose(plan, vision, start)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
