"""팔 하나가 믿어도 되는 작업대 화면 (interfaces.md 1장 trusted_arms, 결정 1-3 · 1-4).

한 팔이 움직이는 동안에도 다른 팔은 자기 쪽 화면을 쓴다. 그 팔 몫으로 바꾼 World State 는
valid 만 보는 예전 코드(조립 · 가드레일)가 그대로 읽는다. 기능이 꺼져 있으면(trusted_arms None)
손대지 않는다.
"""

from __future__ import annotations

from collections.abc import Mapping

UNKNOWN_OBJECT = "_0"  # app/vision/world_state.py 와 같은 값 (core 는 vision 을 import 하지 않는다)


def arm_view(ws, arm: str):
    """ws 를 arm 쪽에서 본 World State. 원래 dict 는 바꾸지 않는다.

    - trusted_arms 가 None 이거나 없으면 ws 그대로 (valid 만 본다).
    - arm 이 믿을 수 있는 팔이 아니면 valid=False.
    - 믿을 수 있으면 valid=True 로 하고, 아직 못 믿는 칸(unsettled_slots)은 '모르는 물건이 있는
      칸' 으로 바꾼다 — 그 칸 조각은 집지 않고 놓지도 않지만, 장애물로는 피한다.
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
    out["objects"] = [o for o in ws.get("objects") or [] if o.get("slot_id") not in off]
    return out
