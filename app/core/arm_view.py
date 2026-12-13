"""팔 하나가 믿어도 되는 작업대 화면 (interfaces.md 1장 trusted_arms, 결정 1-3 · 1-4).

한 팔이 움직이는 동안에도 다른 팔은 자기 쪽 화면을 쓴다. 그 팔 몫으로 바꾼 World State 는
valid 만 보는 예전 코드(조립 · 가드레일)가 그대로 읽는다. 기능이 꺼져 있으면(trusted_arms None)
손대지 않는다.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.core import grasp_config

UNKNOWN_OBJECT = "_0"  # app/vision/world_state.py 와 같은 값 (core 는 vision 을 import 하지 않는다)
# 아직 못 믿는 칸 자리에 새로 보인 조각의 slot_id. 없는 칸이라 어느 팔도 집지 않고, 장애물로만 쓴다
UNSURE_SLOT = "_unsure"


def arm_view(ws, arm: str):
    """ws 를 arm 쪽에서 본 World State. 원래 dict 는 바꾸지 않는다.

    - trusted_arms 가 None 이거나 없으면 ws 그대로 (valid 만 본다).
    - arm 이 믿을 수 있는 팔이 아니면 valid=False.
    - 믿을 수 있으면 valid=True 로 하고, 아직 못 믿는 칸(unsettled_slots)은 '모르는 물건이 있는
      칸' 으로 바꾼다 — 그 칸 조각은 집지 않고 놓지도 않지만, 장애물로는 피한다.
    새로 놓인 조각은 3프레임 전까지 slot_id 가 없다. 못 믿는 칸 자리에 있으면 집지 않게
    UNSURE_SLOT 으로 적고 장애물로는 남긴다 — 칸보다 넓게 뻗은 몫은 '모르는 물건' 네모가 못 덮는다.
    다른 팔 쪽 물건은 그대로 둔다 (옆 물체 검사가 본다). 어느 칸이 이 팔 것인지는 부르는 쪽이 안다.
    """
    if not isinstance(ws, Mapping) or ws.get("trusted_arms") is None:
        return ws
    out = dict(ws, trusted_arms=None)
    if arm not in ws["trusted_arms"]:
        out["valid"] = False
        return out
    off = set(ws.get("unsettled_slots") or ())
    out["valid"] = True
    out["slots"] = {
        sid: dict(s, occupied_by=UNKNOWN_OBJECT) if sid in off else s
        for sid, s in (ws.get("slots") or {}).items()
    }
    boxes = [s for sid, s in (ws.get("slots") or {}).items() if sid in off]
    out["objects"] = [
        dict(o, slot_id=UNSURE_SLOT)
        if o.get("slot_id") is None and any(_over(o, s) for s in boxes)
        else o
        for o in ws.get("objects") or []
        if o.get("slot_id") not in off
    ]
    return out


def _over(o: Mapping, slot: Mapping) -> bool:
    """조각 가운데가 칸 네모 (+ 칸 여유) 안인가. 자리를 읽지 못하면 안이라고 본다."""
    try:
        r = grasp_config.load()
        gap = r.slot_margin_mm if slot.get("zone") == "storage" else r.handover_margin_mm
        return all(
            abs(float(o["pose_mm"][i]) - float(slot["center_mm"][i]))
            <= float(slot["size_mm"][i]) / 2 + gap
            for i in (0, 1)
        )
    except (KeyError, IndexError, TypeError, ValueError):
        return True
