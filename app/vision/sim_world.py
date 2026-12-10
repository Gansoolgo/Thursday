"""가짜 소마 작업대 (시뮬레이션, #16) — 카메라 · 팔 없이 World State 를 만든다.

실물 대신 쓰는 것:
- 위 카메라 → World State (app/vision/world_state.py, #14): 이 작업대가 칸 상태를 바로 안다.
- 사람이 쌓는 모습 보기 (3단계, 아직 없음): 큐브 안 어느 칸을 차지했는지 바로 안다 (assembly).
- 팔이 옮기기 (pick_place · hand_over Skill, #10): 조각 자리만 바꾼다.

World State 모양은 interfaces.md 1장 그대로 (단위 mm, 좌표 table). 큐브에 놓인 조각은
칸 밖(slot_id None) 물건이다 — 실물과 같이 Gate 7번이 집기를 거절한다.
로봇 · 카메라 · 마이크를 쓰지 않는다.
"""

from __future__ import annotations

import random

from app.core import layout as lo
from app.core import soma

CUBE_MM = 25.0  # 한 칸 (world_state.CUBE_MM 과 같음)
CUBE_ORIGIN_MM = (262.5, 92.5)  # 큐브 (0, 0, 0) 칸의 모서리 — 사람 구역 가운데 (H1 · H2 사이)
OUTSIDE_MM = (300.0, 200.0, 12.5)  # 칸 밖에 내려놓은 조각 자리 (사람 구역 위쪽)
ARMS = ("follower_1", "follower_2")
START = {  # 처음 자리 — 팔 1 수납 3칸 · 팔 2 수납 4칸
    "soma_z": "S1",
    "soma_l": "S2",
    "soma_b": "S3",
    "soma_p": "S4",
    "soma_v": "S5",
    "soma_t": "S6",
    "soma_a": "S7",
}


class SimTable:
    """조각마다 '어디 있나' 하나: 칸 ID · 'cube'(큐브에 놓임) · None(칸 밖)."""

    def __init__(self, start: dict[str, str | None] | None = None, seed: int | None = None):
        slots, ctx = lo.soma_context()
        self.centers = {s.id: s.center_mm for s in slots}
        self.zone = {s.id: "storage" for s in slots}
        for arm, hid in ctx.buffer_by_arm.items():
            self.centers[hid] = (*ctx.handover_mm[arm][:2], 0.0)
            self.zone[hid] = "handover"
        self.arm_of = {**ctx.arm_of, **{h: a for a, h in ctx.buffer_by_arm.items()}}
        self.handover_of = dict(ctx.buffer_by_arm)  # 팔 → 전달 칸
        self.where: dict[str, str | None] = dict(START if start is None else start)
        self.cells: dict[str, frozenset] = {}  # 큐브에 놓인 조각 → 차지한 칸 (놓은 순서대로)
        self.loose_at: dict[str, tuple[float, float]] = {}  # 칸 밖 조각을 둔 매트 자리 (x, y mm)
        self.tick = 0
        self.rng = random.Random(seed)
        self.log: list[str] = []

    @classmethod
    def from_world(cls, ws: dict, seed: int | None = None) -> SimTable:
        """실제 World State(사진에서 만든 것)의 칸 상태로 시작. 조각 ID 는 종류(cls)로 맞춘다.

        같은 종류가 둘 이상 보이면 확신이 큰 것 하나만, 안 보인 조각은 칸 밖에 둔다.
        """
        best: dict[str, dict] = {}
        for o in ws.get("objects") or []:
            if o["cls"] in START and o["confidence"] > best.get(o["cls"], {}).get("confidence", -1):
                best[o["cls"]] = o
        where: dict[str, str | None] = {p: None for p in START}
        for p, o in best.items():
            sid = o.get("slot_id")
            if sid and sid not in where.values():
                where[p] = sid
        return cls(where, seed)

    # ---------------- 보기 ----------------
    def occupant(self, slot_id: str) -> str | None:
        return next((p for p, w in self.where.items() if w == slot_id), None)

    def piece_arm(self, piece: str) -> str | None:
        """그 조각이 든 칸에 닿는 팔 (칸 밖 · 큐브면 None)."""
        return self.arm_of.get(self.where.get(piece) or "")

    def _pose(self, piece: str) -> tuple[float, float, float]:
        w = self.where[piece]
        if w == "cube":
            cs = self.cells[piece]
            x = sum(c[0] for c in cs) / len(cs)
            y = sum(c[1] for c in cs) / len(cs)
            z = sum(c[2] for c in cs) / len(cs)
            return (
                CUBE_ORIGIN_MM[0] + (x + 0.5) * CUBE_MM,
                CUBE_ORIGIN_MM[1] + (y + 0.5) * CUBE_MM,
                (z + 0.5) * CUBE_MM,
            )
        if w is None:
            if piece in self.loose_at:
                return (*self.loose_at[piece], CUBE_MM / 2)
            return OUTSIDE_MM
        x, y, _ = self.centers[w]
        return (float(x), float(y), CUBE_MM / 2)

    def world_state(self, hands: bool = False) -> dict:
        """interfaces.md 1장 World State dict. hands=True 면 사람 손이 작업 구역에 있음."""
        self.tick += 1
        return {
            "scene_id": f"sim-{self.tick}",
            "timestamp": float(self.tick),  # 새로 본 판단마다 바뀜 (먼저 묻기가 셈)
            "objects": [
                {
                    "id": p,
                    "cls": p,
                    "confidence": 0.95,
                    "pose_mm": list(self._pose(p)),
                    "yaw_deg": 0.0,
                    "slot_id": w if w in self.centers else None,
                }
                for p, w in sorted(self.where.items())
            ],
            "slots": {
                sid: {
                    "id": sid,
                    "zone": self.zone[sid],
                    "center_mm": list(c),
                    "size_mm": [50.0, 50.0],
                    "occupied_by": self.occupant(sid),
                }
                for sid, c in self.centers.items()
            },
            "robots": {a: {"state": "IDLE", "calibrated": True, "holding": None} for a in ARMS},
            "hands": [{"pose_mm": [300.0, 130.0, 80.0], "still": False, "zone": "human"}]
            if hands
            else [],
            "safety": {"estop": False, "human_in_zone": hands},
            "valid": True,
        }

    def assembly(self) -> dict[str, frozenset]:
        """큐브에 놓인 조각 → 차지한 칸 (3단계 비전이 줄 값 대신)."""
        return dict(self.cells)

    # ---------------- 팔 (pick_place · hand_over 대신) ----------------
    def robot_pick_place(self, object_id: str, slot_id: str) -> str | None:
        """칸 → 칸 옮기기. 못 하면 이유(사람 말), 하면 None."""
        src = self.where.get(object_id)
        loose = src is None and object_id in self.loose_at  # 팔이 닿는 매트 자리에 둔 조각
        if src not in self.centers and not loose:
            return f"{object_id} 는 칸에 없어 집을 수 없어요"
        if slot_id not in self.centers:
            return f"없는 칸 {slot_id}"
        if self.occupant(slot_id):
            return f"{slot_id} 에 이미 {self.occupant(slot_id)} 가 있어요"
        if not loose and self.arm_of[src] != self.arm_of[slot_id]:
            return f"{src} 와 {slot_id} 는 다른 팔 쪽이라 한 팔로 못 옮겨요"
        self.where[object_id] = slot_id
        self.loose_at.pop(object_id, None)
        self.log.append(f"팔: {object_id} {src or '칸 밖'} → {slot_id}")
        return None

    def hand_over(self, piece: str) -> str | None:
        """조각을 그 팔 쪽 전달 칸에 놓기 (사람이 가져가게)."""
        arm = self.piece_arm(piece)
        if arm is None:
            return f"{piece} 는 칸에 없어 건넬 수 없어요"
        return self.robot_pick_place(piece, self.handover_of[arm])

    # ---------------- 사람 ----------------
    def human_place(self, piece: str, mode: str = "follow") -> str | None:
        """사람이 조각을 가져가 큐브에 놓는다. mode: follow = 완성할 수 있게,
        wrong = 버티기는 하지만 어떤 해답과도 안 맞게 (막힘 시험)."""
        if self.where.get(piece) == "cube":
            return f"{piece} 는 이미 큐브에 있어요"
        filled = frozenset().union(*self.cells.values()) if self.cells else frozenset()
        if mode == "follow":
            options = sorted(
                {s[piece] for s in soma.matching(self.cells) if soma.supported(s[piece], filled)},
                key=sorted,
            )
        else:
            good = {s[piece] for s in soma.matching(self.cells)}
            options = [
                c
                for c in soma.placements(piece)
                if c.isdisjoint(filled) and soma.supported(c, filled) and c not in good
            ]
        if not options:
            return f"{piece} 를 그렇게 놓을 자리가 없어요"
        src = self.where[piece]
        self.cells[piece] = self.rng.choice(options)
        self.where[piece] = "cube"
        self.log.append(f"사람: {piece} ({src or '칸 밖'}) → 큐브")
        return None

    def human_put(
        self, piece: str, slot_id: str | None, at: tuple[float, float] | None = None
    ) -> str | None:
        """사람이 조각을 칸(또는 칸 밖, None)에 내려놓는다. 큐브에서 빼면 그 위 조각도 같이 뺀다.

        at: 칸 밖에 둘 때 매트 자리 (x, y mm). 없으면 팔이 닿지 않는 OUTSIDE_MM.
        """
        if slot_id is not None and self.occupant(slot_id):
            return f"{slot_id} 에 이미 {self.occupant(slot_id)} 가 있어요"
        if self.where.get(piece) == "cube":
            order = list(self.cells)
            for p in order[
                order.index(piece) + 1 :
            ]:  # 뒤에 놓은 것부터 다시 받쳐 볼 수 없으니 함께 뺌
                self.cells.pop(p)
                self.where[p] = None
            self.cells.pop(piece)
        self.where[piece] = slot_id
        self.loose_at.pop(piece, None)
        if slot_id is None and at is not None:
            self.loose_at[piece] = (float(at[0]), float(at[1]))
        self.log.append(f"사람: {piece} → {slot_id or '칸 밖'}")
        return None
