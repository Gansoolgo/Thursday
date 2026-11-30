"""mock 장면(World State JSON) 만들기. 카메라 없이 Planner·Gate를 시험하려고 손으로 정한 상황들이다.

실행: .venv\\Scripts\\python.exe -X utf8 spikes\\genai_prep\\make_scenes.py
→ spikes/genai_prep/scenes/*.json (interfaces.md 1장 JSON 모양, 좌표는 설명용 가짜 값)
"""

import copy
import json
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SLOTS = yaml.safe_load((HERE / "config_draft" / "slots.yaml").read_text(encoding="utf-8"))

# 기본 장면 = #6 프롬프트 v4의 고정 세계(WORLD_V4)와 같은 배치
BASE_OBJECTS = [  # (id, cls, 칸)
    ("soma_tray_0", "soma_tray", "S7"),
    ("soma_v_0", "soma_v", "S7"), ("soma_l_0", "soma_l", "S7"), ("soma_t_0", "soma_t", "S7"),
    ("soma_z_0", "soma_z", "S7"), ("soma_a_0", "soma_a", "S7"), ("soma_b_0", "soma_b", "S7"),
    ("soma_p_0", "soma_p", "S7"),
    ("screwdriver_0", "screwdriver", "S8"),
    ("handkerchief_0", "handkerchief", "S9"),
]
# 칸 하나에 물건 하나만 적을 수 있어서(Slot.occupied_by), 트레이 안 조각들이 있는 S7은 트레이로 적는다
OCCUPANT_PRIORITY = ("soma_tray_0",)


def scene(scene_id, objects, valid=True, estop=False, calibrated=True, holding=None, conf=None):
    conf = conf or {}
    objs = []
    for k, (oid, cls, slot) in enumerate(objects):
        objs.append({"id": oid, "cls": cls, "confidence": conf.get(oid, 0.93),
                     "pose_mm": [100.0 + 10 * k, 50.0, 15.0], "yaw_deg": None, "slot_id": slot})
    slots = {}
    for sid, s in SLOTS.items():
        inside = [o["id"] for o in objs if o["slot_id"] == sid and o["confidence"] >= 0.6]
        first = next((o for o in OCCUPANT_PRIORITY if o in inside), inside[0] if inside else None)
        slots[sid] = {"id": sid, "zone": s["zone"], "center_mm": s["center_mm"], "occupied_by": first}
    return {"scene_id": scene_id, "timestamp": 0.0, "objects": objs, "slots": slots,
            "robot": {"state": "IDLE", "calibrated": calibrated, "holding": holding},
            "safety": {"estop": estop, "human_in_zone": False}, "valid": valid}


def moved(objects, oid, slot):
    return [(i, c, slot if i == oid else s) for i, c, s in objects]


def without(objects, oid):
    return [x for x in objects if x[0] != oid]


SCENES = {
    "s01_base": scene("s01_base", BASE_OBJECTS),
    "s02_t_missing": scene("s02_t_missing", without(BASE_OBJECTS, "soma_t_0")),  # T가 안 보임
    "s03_a1_occupied": scene("s03_a1_occupied", moved(BASE_OBJECTS, "soma_l_0", "A1")),  # A1에 L이 있음
    "s04_two_drivers": scene("s04_two_drivers",
                             BASE_OBJECTS + [("screwdriver_1", "screwdriver", "S1")]),  # 드라이버 2개
    "s05_low_conf": scene("s05_low_conf", BASE_OBJECTS, conf={"soma_t_0": 0.42}),  # T 인식이 흐림
    "s06_invalid": scene("s06_invalid", BASE_OBJECTS, valid=False),  # 로봇이 움직이는 중 찍힘 등
    "s07_estop": scene("s07_estop", BASE_OBJECTS, estop=True),
    "s08_uncalibrated": scene("s08_uncalibrated", BASE_OBJECTS, calibrated=False),
    "s09_holding_l": scene("s09_holding_l", without(BASE_OBJECTS, "soma_l_0"), holding="soma_l_0"),  # L을 쥐고 있음
    "s10_h_occupied": scene("s10_h_occupied", moved(BASE_OBJECTS, "handkerchief_0", "H")),  # 전달 칸에 손수건
    # 되묻기 묶음용 (같은 말 × 후보 0 / 1 / 2개): s11 드라이버 없음, s01 하나, s04 둘 · s02 T 없음, s01 하나, s12 둘
    "s11_no_driver": scene("s11_no_driver", without(BASE_OBJECTS, "screwdriver_0")),
    "s12_two_t": scene("s12_two_t", BASE_OBJECTS + [("soma_t_1", "soma_t", "S2")]),
}


def main():
    out = HERE / "scenes"
    out.mkdir(exist_ok=True)
    for name, d in SCENES.items():
        (out / f"{name}.json").write_text(json.dumps(copy.deepcopy(d), ensure_ascii=False, indent=1) + "\n",
                                          encoding="utf-8")
    print(f"{len(SCENES)}개 장면 → {out}")


if __name__ == "__main__":
    main()
