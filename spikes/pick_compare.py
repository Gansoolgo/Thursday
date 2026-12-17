"""집기만 비교: 위 카메라만 (A) vs 손목 맞추기 포함 (B) — 앱 없이 터미널로.

⚠ 실제 팔이 움직인다. 사람이 실행한다. AI 는 실행하지 않는다 (AGENTS.md 4번).
- 앱 (한방 v2) 은 먼저 끈다 (팔 포트 · 카메라를 이 도구가 연다). HP60C 브리지는 켜 둔다.
- 수납칸 S1~S7 에 조각을 하나씩 놓는다 (팔 1: S1~S3, 팔 2: S4~S7 — config/slots_soma.yaml).
- 두 팔이 동시에, 각자 자기 칸의 조각을 하나씩: 집는다 → 바로 그 자리에 내려놓는다 → 다음 칸.
  집기에 실패하면 (그 칸은 다시 하지 않고) 다음 칸으로 간다. 건네기는 하지 않는다.
- 한 판 = 7칸을 한 번씩. 판 A = 위 카메라 값만 / 판 B = 손목 카메라로 한 번 더 맞춰서 집기.
  (판 B 는 config/hanbang_v2.yaml camera_assist.wrist_align 이 켜진 팔만 맞춘다.)
- 집기 값 · 안전 검사는 앱과 같은 코드 (band_handover.pick_hold · place_back).
- 손 감지는 이 도구에 없다 (앱의 손 감지 스레드를 켜지 않음) — 시험 중 손을 작업대 밖에 둔다.
- Ctrl+C = 두 팔 그 자리에 정지 (토크 유지, 쥐고 있던 조각도 그대로). 팔을 받친 뒤 풀어 준다.
- "성공" 은 pick_hold 가 SUCCESS 를 돌려준 것 (집게가 조각 폭에서 멈춤). 실제로 제대로 쥐었는지는
  눈으로 본 것과 같이 적어 두자 — 결과 파일 logs/pick_compare/ 에 칸마다 한 줄씩 남는다.

실행 (PowerShell, 레포 폴더에서, 앱은 먼저 끈다):
    & "..\\Thursday-v2int\\.venv\\Scripts\\python.exe" -X utf8 spikes\\pick_compare.py --plan-only
    & "..\\Thursday-v2int\\.venv\\Scripts\\python.exe" -X utf8 spikes\\pick_compare.py --slots S1,S4
    & "..\\Thursday-v2int\\.venv\\Scripts\\python.exe" -X utf8 spikes\\pick_compare.py
    --plan-only : 카메라만 열어 칸마다 무슨 조각이 보이는지 본다 (팔을 열지 않음)
    --slots S1,S4 : 그 칸만 (처음엔 팔마다 한 칸씩 해 보기)
    --passes A / B / AB : 어느 판을 할지 (기본 AB)
    --mock : 가짜 장비로 흐름만 확인 (팔 안 움직임)
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "logs" / "pick_compare"
FRESH_WAIT_S = 120.0  # 두 팔이 다 서서 새 작업대 화면이 올 때까지 기다리는 한도
FIRST_WS_WAIT_S = 60.0
BLIND_WS_WAIT_S = 10.0  # 시작 접기: 펴진 팔에 가려 안 보이면 이만 기다리고 높게 접는다
JOB_WAIT_S = 600.0

PASS_NAMES = {"A": "위 카메라만", "B": "손목 맞추기 포함"}
_say_lock = threading.Lock()


def say(msg: str) -> None:
    with _say_lock:
        print(msg, flush=True)


class StubBrain:
    """WorldLoop 이 두뇌에서 읽는 값만 흉내 낸다 (손 없음 · 조립 없음)."""

    hands: list = []
    log = None
    assembly = None


def connect(hub, plan_only: bool, mock: bool) -> None:
    if plan_only and not mock:
        got = hub._connect_all_cams()  # 팔은 열지 않는다
    else:
        got = hub.connect_all()
    for g in got:
        mark = "OK " if g["ok"] else "-- "
        if g["slot"] in ("follower_a", "follower_b", "top", "side", "left", "right") or not g["ok"]:
            say(f"  {mark}{g['name']}: {g['msg']}")


def start_world(cfg, hub, mock: bool):
    from app.ui.v2 import runtime as rt

    make = rt.build_world(cfg, hub, mock=mock)
    world = make(StubBrain())
    world.start()
    return world


def usable_ws(world) -> dict | None:
    ws = world.latest()
    return ws if isinstance(ws, dict) and ws.get("valid") is not False else None


def fresh_ws(world, since: float, timeout_s: float, stop: threading.Event) -> dict | None:
    """since (벽시계) 뒤에 찍힌 믿을 수 있는 작업대 화면. 한도 안에 안 오면 None."""
    end = time.time() + timeout_s
    while not stop.is_set():
        ws = usable_ws(world)
        if ws is not None and float(ws.get("timestamp") or 0.0) > since:
            return ws
        if time.time() >= end:
            return None
        time.sleep(0.1)
    return None


def pieces_by_slot(ws: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for o in ws.get("objects") or []:
        sid = o.get("slot_id")
        if sid and sid not in out:
            out[str(sid)] = o
    return out


def objects_of(ws: dict) -> list:
    """앱 assembly._objects 와 같다 — 물건 + 모르는 물건이 있는 칸 (장애물로만)."""
    from app.skills import registry
    from app.skills.pick_place import unknown_things

    got = registry.to_world(ws)
    if got is None:
        return []
    return [*got.objects, *unknown_things(got.slots, got.objects)]


def skill_factory(world, aligner):
    """runtime.attach_assembly 와 같은 값으로 BandHandover 를 만드는 함수."""
    from app.core import grasp_config
    from app.core import hand_zone as hz
    from app.core.layout import load_soma_slots
    from app.core.types import Slot
    from app.skills import band_handover as bh
    from app.skills import pick_place as pk
    from app.ui.v2 import runtime as rt

    settings = bh.load_settings()
    grasp_config.load()
    zones = hz.load()
    band_x, band_y = zones.band_x_mm, zones.band_y_mm
    storage, _arm_of, cfg = load_soma_slots()
    slots = {sl.id: sl for sl in storage}
    size = tuple(float(v) for v in cfg["slot_mm"])
    hand_slots = {
        str(hid): Slot(str(hid), "handover", (*map(float, h["center_mm"]), 0.0), size, None)
        for hid, h in (cfg.get("handover") or {}).items()
    }
    poses = pk.load_handover_poses()
    sees_all = rt.world_sees_all(world)

    def make(arms):
        return bh.BandHandover(
            arms,
            settings,
            band_x,
            posture=pk.canonical_posture,
            slots=slots,
            handover_slots=hand_slots,
            handover_poses=poses,
            aligner=aligner,
            band_y=band_y,
            sees_all=sees_all,
        )

    return make


def short(obs: dict | None) -> dict:
    keep = ("stage", "reason", "reasons", "wrist_aligned", "wrist_reason", "grasp_key", "code")
    keep += ("grasp_cells", "grasp_at_mm", "grasp_yaw_deg")  # 노린 칸 · 위치 · 손가락 방향
    keep += ("run_status", "grip_empty", "back_from_miss", "back_failed", "attempts")
    return {k: obs[k] for k in keep if obs and k in obs}


def save_top(hub, name: str) -> str | None:
    """집기 직전 위 카메라 화면을 남긴다 — 빗나갔을 때 조각이 놓인 모습과 읽은 방향을 맞춰 본다.

    저장 못 해도 시험은 이어 간다 (None).
    """
    import cv2

    try:
        rgb, _ = hub.frame("top")
        if rgb is None:
            return None
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        if not ok:
            return None
        buf.tofile(str(OUT_DIR / name))  # 한글 경로라 imwrite 대신
        return name
    except Exception as e:
        say(f"    (화면 저장 못 함: {type(e).__name__}: {e})")
        return None


def brief(o) -> dict:
    """옆 물건 하나의 기록 — 되돌려 놓기가 거절될 때 무엇이 바뀐 것으로 보였는지 읽는다."""
    return {
        "id": o.id,
        "mm": [round(float(v), 1) for v in o.pose_mm[:3]],
        "yaw": None if o.yaw_deg is None else round(float(o.yaw_deg), 1),
    }


def run_one(
    hub, world, make, arm_id: str, info, ws: dict, stop: threading.Event, avoid=frozenset()
) -> dict:
    """한 칸: 집기 → (성공이면) 바로 그 자리에 되돌려 놓기. 허브 작업 하나로 (앱과 같은 보호)."""
    from app.core import assembly as asm
    from app.skills import standby as sb

    others = [o for o in objects_of(ws) if o.id != info.id]
    seen_top = sb.obstacle_top(ws)

    def work(cancelled, arms):
        skill = make(arms)
        skill.cancelled = cancelled
        more = {"avoid": avoid} if avoid else {}
        pick = skill.pick_hold(arm_id, info, seen_top_mm=seen_top, others=others, **more)
        put = None
        put_note = None
        near = None
        if pick.status == "SUCCESS" and not cancelled():
            held = (pick.observations or {}).get("held")
            # 앱 (assembly._start_put_back) 과 같이: 팔이 선 뒤 새 화면을 보고, 집을 때 이미 있던
            # 옆 물건은 빼고 (집은 길의 거꾸로 빠져나왔다) 새로 생기거나 움직인 것만 본다.
            # 쥔 조각 (같은 종류 하나뿐) 도 뺀다. 팔에 가린 옆 조각은 world_state 가 앞서 본
            # 자세를 낸다 (12/16).
            now = fresh_ws(world, time.time(), FRESH_WAIT_S, stop)
            save_top(hub, f"{datetime.now():%Y%m%d_%H%M%S}_put_{arm_id}.jpg")  # 놓기 직전
            if now is None:
                put_note = "새 작업대 화면이 오지 않아 되돌려 놓지 않음"
            else:
                seen = [o for o in objects_of(now) if o.cls != info.cls]
                changed = asm.Assembly._changed(seen, others)
                near = {
                    "before": [brief(o) for o in others],
                    "after": [brief(o) for o in seen],
                    "changed": [o.id for o in changed],
                }
                put = skill.place_back(arm_id, held, hand_ok=None, others=changed)
        back = None
        po = pick.observations or {}
        if (
            pick.status != "SUCCESS"
            and po.get("stage") == "run"  # 팔이 실제로 움직인 뒤 실패
            and not po.get("back_from_miss")  # Skill 이 이미 올라와 있다
            and not po.get("back_failed")
            and not cancelled()
        ):
            # 못 쥐고 그 자리에 서 있으면 화면을 가리고 다음 칸 길도 막는다 → 그 자리에서 들어
            # 대기 자리로 (수납칸 쪽 팔의 복귀. 팔에 정지가 걸려 있으면 움직이지 않는다)
            back = skill.carry_back(arm_id, None, others=[*others, info])
        return {"pick": pick, "put": put, "back": back, "put_note": put_note, "near": near}

    label = f"집기 비교: {info.cls} ({arm_id})"
    status, m = hub.start_job(label, work, pick=hub.skill_arms, arms=[arm_id])
    if m is None:
        return {"started": False, "start_status": status}
    t0 = time.time()
    while not m["done"] and time.time() - t0 < JOB_WAIT_S:
        if stop.is_set():
            break
        time.sleep(0.1)
    if not m["done"]:
        return {"started": True, "finished": False, "error": "끝나지 않음 (정지 또는 시간 초과)"}
    if m.get("error"):
        return {"started": True, "finished": True, "error": str(m["error"])}
    out = m.get("out") or {}
    pick, put, back = out.get("pick"), out.get("put"), out.get("back")
    rec = {"started": True, "finished": True, "secs": round(time.time() - t0, 1)}
    if out.get("near") is not None:
        rec["near"] = out["near"]
    if back is not None:
        rec.update(
            back_status=back.status,
            back_code=back.failure_code,
            back_obs=short(back.observations),
        )
    if pick is not None:
        rec.update(
            pick_status=pick.status,
            pick_code=pick.failure_code,
            pick_obs=short(pick.observations),
            ok=pick.status == "SUCCESS",
        )
        failed = (pick.observations or {}).get("back_failed")
        if failed:
            rec.update(back_status="FAILED", back_obs={"reason": failed})
    if put is None and pick is not None and pick.status == "SUCCESS":
        rec.update(put_status="SKIPPED", put_code=out.get("put_note"))
    if put is not None:
        rec.update(
            put_status=put.status, put_code=put.failure_code, put_obs=short(put.observations)
        )
    return rec


def dropped(r: dict) -> bool:
    """집기는 SUCCESS 였는데 되돌려 놓기 계획이 집게가 비었다고 거절 — 들다가 놓친 것.

    plan_place_back 이 지금 집게 값으로 "쥔 조각 없음" 을 낸다 (12/16 팔 2 soma_b: 닫다 12.1 에서
    멈췄다가 들어 올리는 사이 7.3 까지 닫힘). 쥔 조각이 없으니 팔을 세울 까닭이 없다.
    """
    why = str((r.get("put_obs") or {}).get("reason") or "")
    return r.get("put_status") not in (None, "SUCCESS") and "쥔 조각 없음" in why


def can_retry(r: dict) -> bool:
    """못 집었고 팔이 대기 자리에 돌아온 시도만 다시 한다 (움직이기 전 거절은 다시 해도 같다)."""
    po = r.get("pick_obs") or {}
    returned = po.get("back_from_miss") or r.get("back_status") == "SUCCESS"
    return r.get("pick_code") == "GRASP_FAILED" and bool(returned)


def wrist_gave_up(r: dict) -> bool:
    """손목으로 맞추다가 한 번도 닫아 보지 않고 그만뒀나."""
    po = r.get("pick_obs") or {}
    return bool(po.get("wrist_aligned")) and po.get("run_status") != "MISSED"


def say_back(arm_id: str, r: dict) -> bool:
    """실패 뒤 팔이 어디 있는지 알린다. 대기 자리로 못 돌아왔으면 False."""
    if (r.get("pick_obs") or {}).get("back_from_miss") or r.get("back_status") == "SUCCESS":
        say(f"    {arm_id} 대기 자리로 돌아옴")
    elif r.get("back_status") is not None:
        say(f"    ⚠ {arm_id} 대기 자리로 못 돌아옴 ({r.get('back_code')})")
        say(f"    이유: {(r.get('back_obs') or {}).get('reason')}")
        return False
    return True


def retry_missed(
    hub, world, retries, arm_id: str, sid: str, cls: str, row: dict, pass_key: str, stop
) -> None:
    """빗나간 칸: 새 화면으로 다시 보고 한 번 더 (12/16 사용자 결정).

    retries = (손목 대조 make | None, 위 카메라만 make). 손목으로 대조하고, 손목이 닫아 보지도
    못하고 그만두면 위 카메라 값으로 집는다. 첫 시도 결과 (row["ok"]) 는 그대로 두어 비교가 흐려지지
    않게 하고, 다시 한 것은 row["retries"] 에 따로 적는다.
    """
    from app.core import grasp_config

    wrist, top = retries
    plan = [("손목 카메라로 대조해", wrist), ("위 카메라 값으로", top)] if wrist else []
    plan = plan or [("위 카메라 값으로", top)]
    last = row
    for i, (how, make) in enumerate(plan):
        if stop.is_set() or not can_retry(last) or (i and not wrist_gave_up(last)):
            return
        ws = fresh_ws(world, time.time(), FRESH_WAIT_S, stop)
        info = None
        for o in objects_of(ws) if ws is not None else []:
            if getattr(o, "slot_id", None) == sid and getattr(o, "cls", None) == cls:
                info = o
                break
        if info is None:
            say(f"    {sid} 에서 {cls} 를 다시 못 찾아 다시 집지 않습니다.")
            return
        key = (last.get("pick_obs") or {}).get("grasp_key")
        avoid = frozenset([key]) if key and grasp_config.load().retry_other else frozenset()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        again = {
            "how": how,
            "pose_mm": [round(v, 1) for v in info.pose_mm[:2]],
            "yaw_deg": None if info.yaw_deg is None else round(info.yaw_deg, 1),
            "top_image": save_top(hub, f"{stamp}_{pass_key}_{arm_id}_{sid}_again.jpg"),
        }
        say(
            f"[{pass_key}] {arm_id} {sid}: 다시 보니 {cls} {again['pose_mm']} 각도 {again['yaw_deg']}"
            f" — {how} 한 번 더"
        )
        again.update(run_one(hub, world, make, arm_id, info, ws, stop, avoid))
        row.setdefault("retries", []).append(again)
        for k in ("put_status", "back_status", "finished"):  # 팔이 지금 어디 있나 (stuck_arms)
            row[k] = again.get(k)
        last = again
        if again.get("ok"):
            row["ok_after_retry"] = True
            put_ok = again.get("put_status") == "SUCCESS"
            say(
                f"[{pass_key}] {arm_id} {sid}: 다시 집기 성공"
                f" · 되돌려 놓기 {'성공' if put_ok else '실패 ' + str(again.get('put_code'))}"
            )
            return
        why = (again.get("pick_obs") or {}).get("reason")
        say(
            f"[{pass_key}] {arm_id} {sid}: 다시 집기 실패 — {again.get('pick_code')}"
            + (f" ({why})" if why else "")
        )
        if not say_back(arm_id, again):
            return


def arm_loop(
    hub,
    world,
    make,
    arm_id: str,
    slot_ids: list[str],
    pass_key: str,
    stop,
    rows: list,
    retries=None,
    recover=None,
):
    """그 팔의 칸을 차례로. 못 집으면 다시 하지 않고 다음 칸으로 (--retry 면 한 번 더).

    대기 자리로 못 돌아왔으면 recover(arm_id) 로 대기 자세에 다시 보내고 이어 간다 (12/16).
    """

    def back_or_stop(row) -> bool:
        if recover is not None and not stop.is_set() and recover(arm_id):
            row["recovered"] = True
            return True
        return False

    since = time.time()
    for sid in slot_ids:
        if stop.is_set():
            break
        row = {"pass": pass_key, "arm": arm_id, "slot": sid}
        ws = fresh_ws(world, since, FRESH_WAIT_S, stop)
        if ws is None:
            row.update(skipped="새 작업대 화면이 오지 않음")
            say(f"[{pass_key}] {arm_id} {sid}: 건너뜀 — 새 작업대 화면이 오지 않음")
            rows.append(row)
            break  # 이 팔은 더 못 본다
        info = None
        for o in objects_of(ws):
            if getattr(o, "slot_id", None) == sid and getattr(o, "cls", None):
                info = o
                break
        if info is None:
            row.update(skipped="그 칸에 조각이 안 보임")
            say(f"[{pass_key}] {arm_id} {sid}: 건너뜀 — 조각이 안 보임")
            rows.append(row)
            since = time.time()
            continue
        row.update(piece=info.cls, pose_mm=[round(v, 1) for v in info.pose_mm[:2]],
                   yaw_deg=None if info.yaw_deg is None else round(info.yaw_deg, 1))  # fmt: skip
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        row["top_image"] = save_top(hub, f"{stamp}_{pass_key}_{arm_id}_{sid}.jpg")
        say(f"[{pass_key}] {arm_id} {sid}: {info.cls} 집으러 갑니다")
        r = run_one(hub, world, make, arm_id, info, ws, stop)
        row.update(r)
        since = time.time()
        rows.append(row)
        if r.get("ok"):
            put_ok = r.get("put_status") == "SUCCESS"
            say(
                f"[{pass_key}] {arm_id} {sid}: 집기 성공 ({r.get('secs')}초)"
                f" · 되돌려 놓기 {'성공' if put_ok else '실패 ' + str(r.get('put_code'))}"
            )
            if not put_ok and dropped(r):
                say(f"    {arm_id} 집게가 비어 있음 — 들다가 놓친 것으로 봅니다 (실패로 셈).")
                row.update(ok=False, dropped=True)
                if back_or_stop(row):
                    continue
                break
            if not put_ok:
                near = r.get("near") or {}
                for n in near.get("after") or []:
                    if n["id"] in near.get("changed", []):
                        was = [b for b in near["before"] if b["id"] == n["id"]]
                        say(f"    바뀐 것으로 본 옆 물건: 지금 {n} / 집을 때 {was or '없음'}")
                say(f"    ⚠ {arm_id} 가 조각을 쥐고 있을 수 있어요 — 이 팔은 여기서 멈춥니다.")
                break
        else:
            why = r.get("pick_code") or r.get("start_status") or r.get("error")
            wr = (r.get("pick_obs") or {}).get("reason")
            say(f"[{pass_key}] {arm_id} {sid}: 집기 실패 — {why}" + (f" ({wr})" if wr else ""))
            if r.get("started") is False:
                break  # 팔을 쓸 수 없음 (정지 · 다른 작업)
            if (not say_back(arm_id, r) or r.get("error")) and not back_or_stop(row):
                break
            if retries is not None:
                retry_missed(hub, world, retries, arm_id, sid, info.cls, row, pass_key, stop)
                since = time.time()
                if row.get("put_status") not in (None, "SUCCESS"):
                    say(f"    ⚠ {arm_id} 가 조각을 쥐고 있을 수 있어요 — 이 팔은 여기서 멈춥니다.")
                    break
                if (
                    row.get("back_status") not in (None, "SUCCESS") or row.get("finished") is False
                ) and not back_or_stop(row):
                    break


def recover_standby(hub, world, cfg, arm_id: str, stop: threading.Event) -> bool:
    """대기 자리로 못 돌아온 팔을 대기 자세로 한 번 더 보낸다 (12/16: 실패해도 멈추지 말고 다음 조각).

    앱의 "대기 자세" 와 같은 standby.go_standby (길 · 속도 · 범위 검사 그대로). 길이 없거나
    정지가 걸린 팔은 움직이지 않고 False. 집게는 빈 집게로 확인된 경우만 닫는다.
    """
    from app.skills import motion
    from app.skills import pick_place as pk
    from app.skills import standby as sb

    goal = cfg.standby_mm(arm_id)
    if goal is None:
        say(f"    {arm_id}: config 에 대기 자세가 없어 다시 보내지 못합니다.")
        return False
    ws = fresh_ws(world, time.time(), FRESH_WAIT_S, stop)
    top = sb.obstacle_top(ws) if ws is not None else None
    if top is None:  # 팔에 가려 모르면 가장 높이 세운 조각이 있다고 보고 길을 높게
        top = max(sb.STANDING_TOP_MM, pk.UNKNOWN_TOP_MM)

    def work(cancelled, arms):
        arm = (arms or {}).get(arm_id)
        if arm is None:
            return {"fail": "쓸 수 있는 팔이 아님 (정지 · 연결 확인)"}
        roll = cfg.roll_deg(arm_id)
        empty = motion.grip_state(arm) == motion.GRIP_EMPTY
        r = sb.go_standby(
            arm,
            arm_id,
            goal,
            cancelled=cancelled,
            kinematics=pk.real_kinematics,
            obstacle_top_mm=top,
            roll=roll,
            close_pct=sb.empty_close_pct(arm_id) if empty else None,
        )
        if r.status != "SUCCESS":
            why = (r.observations or {}).get("reason")
            return {"fail": f"{r.status} {r.failure_code}" + (f" ({why})" if why else "")}
        return {}

    say(f"    {arm_id}: 대기 자세로 다시 보냅니다")
    status, m = hub.start_job("대기 자세로", work, pick=hub.skill_arms, arms=[arm_id])
    if m is None:
        say(f"    {arm_id}: 시작하지 못함 ({status}) — 이 팔은 여기서 멈춥니다.")
        return False
    t0 = time.time()
    while not m["done"] and time.time() - t0 < JOB_WAIT_S and not stop.is_set():
        time.sleep(0.1)
    out = m.get("out") or {}
    if not m["done"] or m.get("error") or out.get("fail"):
        why = m.get("error") or out.get("fail") or "끝나지 않음 (정지 또는 시간 초과)"
        say(f"    ⚠ {arm_id}: 대기 자세로 못 감 ({why}) — 이 팔은 여기서 멈춥니다.")
        return False
    say(f"    {arm_id}: 대기 자세로 돌아옴 — 다음 조각으로")
    return True


def unfold_if_folded(hub, world, cfg, arm_ids: list[str], stop: threading.Event) -> bool:
    """접힌 팔은 먼저 대기 자세로 편다 (앱이 조립 첫 걸음으로 하는 것과 같은 길 · 속도 · 검사).

    접힌 자세에서 바로 집으면 "접힌 자세에서 들기" 계획이 거절된다. 다 폈거나 펼 팔이 없으면 True.
    """
    from app.skills import motion
    from app.skills import pick_place as pk
    from app.skills import standby as sb

    ws = usable_ws(world)
    top = sb.obstacle_top(ws) if ws is not None else None
    arms_now = hub.skill_arms()
    todo = []
    for a in arm_ids:
        arm = arms_now.get(a)
        try:
            q = None if arm is None else arm.read_joints()
            if q is not None and sb.folded(pk.real_kinematics(a).tip, q, a):
                todo.append(a)
        except Exception:
            pass
    if not todo:
        return True
    if top is None:
        say("접힌 팔이 있는데 작업대 높이를 몰라 펴지 않습니다. 작업대 화면을 확인하세요.")
        return False
    say(f"접힌 팔을 대기 자세로 폅니다: {todo} (팔 둘레를 비우세요)")

    def work(cancelled, arms):
        how = {}
        for a in todo:
            goal = cfg.standby_mm(a)
            if goal is None:
                return {"fail": f"{a}: config 에 대기 자세가 없음"}
            roll = cfg.roll_deg(a)
            empty = motion.grip_state(arms[a]) == motion.GRIP_EMPTY
            shut = sb.empty_close_pct(a) if empty else None
            try:  # 먼저 모든 팔의 길을 본다 — 하나라도 못 가면 아무 팔도 안 움직인다
                sb.plan_for(
                    "standby",
                    arms[a],
                    a,
                    goal,
                    kinematics=pk.real_kinematics,
                    obstacle_top_mm=top,
                    roll=roll,
                    close_pct=shut,
                    anywhere=False,
                )
            except ValueError as e:
                return {"fail": f"{a}: 팔을 펴지 못해요: {e}"}
            how[a] = (goal, roll, shut)
        for a in todo:
            goal, roll, shut = how[a]
            r = sb.go_standby(
                arms[a],
                a,
                goal,
                cancelled=cancelled,
                kinematics=pk.real_kinematics,
                obstacle_top_mm=top,
                roll=roll,
                close_pct=shut,
            )
            if r.status != "SUCCESS":
                return {"fail": f"{a}: {r.status} {r.failure_code}"}
        return {}

    status, m = hub.start_job("펴기", work, pick=hub.skill_arms, arms=todo)
    if m is None:
        say(f"펴기를 시작하지 못했습니다: {status}")
        return False
    t0 = time.time()
    while not m["done"] and time.time() - t0 < JOB_WAIT_S and not stop.is_set():
        time.sleep(0.1)
    if not m["done"]:
        say("펴기가 끝나지 않았습니다 (정지 또는 시간 초과).")
        return False
    out = m.get("out") or {}
    if m.get("error") or out.get("fail"):
        say(f"펴기 실패: {m.get('error') or out.get('fail')}")
        return False
    say("  펴기 끝.")
    return True


def fold_arms(
    hub, world, cfg, arm_ids: list[str], stop: threading.Event, blind_ok: bool = False
) -> bool:
    """시험이 끝난 팔을 접힌 자세로 (앱의 "팔 접어 줘" 와 같은 standby.go_fold · 길 · 속도 · 검사).

    12/16: 매번 앱을 켜서 접기가 번거로워 넣었다. 먼저 모든 팔의 길을 보고 하나라도 못 가면
    아무 팔도 움직이지 않는다. 집게는 빈 집게로 확인된 팔만 닫는다 (쥔 조각을 조이지 않게).
    다 접었거나 접을 팔이 없으면 True.
    blind_ok: 시작할 때 — 펴진 팔이 위 카메라를 가려 작업대를 모르면 가장 높이 세운 조각
      (pick_place.UNKNOWN_TOP_MM) 이 매트 어디에나 있다고 보고 길을 높게 잡는다.
    """
    from app.skills import motion
    from app.skills import pick_place as pk
    from app.skills import standby as sb

    say("접기 전에 작업대 화면을 새로 봅니다…")
    ws = fresh_ws(world, time.time(), BLIND_WS_WAIT_S if blind_ok else FIRST_WS_WAIT_S, stop)
    top = sb.obstacle_top(ws) if ws is not None else None
    if top is None and blind_ok:
        top = max(sb.STANDING_TOP_MM, pk.UNKNOWN_TOP_MM)
        say(f"  작업대가 안 보여 매트 위 {top:.0f}mm 물체가 있다고 보고 높게 접습니다.")
    if top is None:
        say("작업대 높이를 몰라 접지 않습니다. 작업대 화면을 확인하세요.")
        return False

    def work(cancelled, arms):
        how = {}
        for a in arm_ids:
            arm = (arms or {}).get(a)
            fold_q = cfg.fold_joints(a)
            if arm is None or fold_q is None:
                return {"fail": f"{a}: 쓸 수 있는 팔이 아니거나 config 에 접힌 자세가 없음"}
            roll = cfg.roll_deg(a)
            shut = sb.empty_close_pct(a) if motion.grip_state(arm) == motion.GRIP_EMPTY else None
            if sb.at_fold(pk.real_kinematics(a).tip, arm.read_joints(), fold_q, roll, shut):
                continue
            why = sb.dry_run(
                "fold",
                arm,
                a,
                fold_q,
                kinematics=pk.real_kinematics,
                obstacle_top_mm=top,
                roll=roll,
                close_pct=shut,
            )
            if why:  # 하나라도 못 가면 아무 팔도 안 움직인다
                return {"fail": f"{a}: 접지 못해요: {why}"}
            how[a] = (fold_q, roll, shut)
        for a, (fold_q, roll, shut) in how.items():
            r = sb.go_fold(
                arms[a],
                a,
                fold_q,
                cancelled=cancelled,
                kinematics=pk.real_kinematics,
                obstacle_top_mm=top,
                roll=roll,
                close_pct=shut,
            )
            if r.status != "SUCCESS":
                return {"fail": f"{a}: {r.status} {r.failure_code}"}
        return {}

    say(f"팔을 접습니다: {arm_ids} (팔 둘레를 비우세요, Ctrl+C = 정지)")
    status, m = hub.start_job("접기", work, pick=hub.skill_arms, arms=list(arm_ids))
    if m is None:
        say(f"접기를 시작하지 못했습니다: {status}")
        return False
    t0 = time.time()
    while not m["done"] and time.time() - t0 < JOB_WAIT_S and not stop.is_set():
        time.sleep(0.1)
    if not m["done"]:
        say("접기가 끝나지 않았습니다 (정지 또는 시간 초과).")
        return False
    out = m.get("out") or {}
    if m.get("error") or out.get("fail"):
        say(f"접기 실패: {m.get('error') or out.get('fail')}")
        return False
    say("  접기 끝.")
    return True


def run_pass(
    hub, world, cfg, pass_key: str, plan: dict[str, list[str]], stop, retry: bool = False
) -> list[dict]:
    from app.ui.v2 import runtime as rt

    aligner = None
    if pass_key == "B":
        aligner = rt.wrist_aligner(cfg, hub)
        if aligner is None:
            say(
                "판 B 를 못 합니다: config/hanbang_v2.yaml camera_assist.wrist_align 이 모두 꺼져 있어요."
            )
            return []
        say(f"  손목 맞추기 켠 팔: {sorted(cfg.wrist_align_arms)}")
    if not unfold_if_folded(hub, world, cfg, [x for x, sids in plan.items() if sids], stop):
        return []
    make = skill_factory(world, aligner)
    retries = None
    if retry:  # --retry: 빗나간 칸을 그 자리에서 한 번 더 (기본은 다음 칸으로)
        wrist = aligner or rt.wrist_aligner(cfg, hub)  # 빗나간 뒤 다시 할 때 대조
        retries = (
            None if wrist is None else skill_factory(world, wrist),
            skill_factory(world, None),
        )

    def recover(arm_id: str) -> bool:
        return recover_standby(hub, world, cfg, arm_id, stop)

    rows: list[dict] = []
    threads = [
        threading.Thread(
            target=arm_loop,
            args=(hub, world, make, arm, sids, pass_key, stop, rows, retries, recover),
            daemon=True,
        )
        for arm, sids in plan.items()
        if sids
    ]
    for t in threads:
        t.start()
    while any(t.is_alive() for t in threads):
        time.sleep(0.2)
    return rows


def count(rows: list[dict], pass_key: str, arm: str | None = None):
    mine = [r for r in rows if r["pass"] == pass_key and (arm is None or r["arm"] == arm)]
    tried = [r for r in mine if "ok" in r]
    ok = [r for r in tried if r["ok"]]
    return len(ok), len(tried), len(mine)


def summary(rows: list[dict], passes: str, arms: list[str]) -> None:
    say("\n===== 결과 =====")
    for p in passes:
        ok, tried, total = count(rows, p)
        say(f"판 {p} ({PASS_NAMES[p]}): {ok} / {total} 성공 (시도 {tried}, 건너뜀 {total - tried})")
        again = sum(1 for r in rows if r["pass"] == p and r.get("ok_after_retry"))
        if again:
            say(f"   첫 시도에서 놓치고 다시 잡아 성공: {again} (위 성공 수에는 넣지 않음)")
        for a in arms:
            ok, tried, total = count(rows, p, a)
            say(f"   {a}: {ok} / {total}")
    for p in passes:
        for r in rows:
            if r["pass"] != p:
                continue
            if r.get("ok"):
                res = "성공"
            elif "skipped" in r:
                res = f"건너뜀({r['skipped']})"
            else:
                res = f"실패 {r.get('pick_code') or r.get('start_status') or r.get('error')}"
            wr = (r.get("pick_obs") or {}).get("wrist_aligned")
            why = (r.get("pick_obs") or {}).get("reason") or (r.get("pick_obs") or {}).get(
                "wrist_reason"
            )
            tail = f" | 맞추기 {wr}" if wr is not None else ""
            tail += f" | {why}" if why and not r.get("ok") else ""
            if r.get("retries"):
                tail += f" | 다시 {len(r['retries'])}번 → "
                tail += "성공" if r.get("ok_after_retry") else "실패"
            say(f" {p} {r['arm'][-1]} {r['slot']} {r.get('piece', '-'):9s} {res}{tail}")


def stuck_arms(rows: list[dict]) -> list[str]:
    """조각을 쥐었거나 대기 자리로 못 돌아왔을 수 있는 팔.

    대기 자세로 다시 보낸 줄 (recovered) 은 자리 문제가 풀린 것으로 본다. 쥐었을 수 있는 팔
    (되돌려 놓기 실패) 은 그대로 막는다 — 쥔 채 다음 집기를 하면 첫 걸음에서 떨어뜨린다.
    """
    out = set()
    for r in rows:
        if r.get("dropped") and r.get("recovered"):
            continue  # 집게가 빈 것을 확인했고 대기 자세로 돌아옴
        if r.get("put_status") not in (None, "SUCCESS"):
            out.add(r["arm"])
        elif not r.get("recovered") and (
            r.get("back_status") not in (None, "SUCCESS") or r.get("finished") is False
        ):
            out.add(r["arm"])
    return sorted(out)


def save(rows: list[dict], stamp: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{stamp}.json"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return path


def release_held(hub, arm_id: str) -> int:
    """그 팔의 집게만 연다 (조각을 쥔 채 멈춘 팔용). 다른 관절은 그대로. 손으로 조각을 받친 뒤.

    확인은 팔을 열기 **전에** 받는다: 연결할 때 게인을 쓰느라 토크가 잠깐 꺼진다
    (robot.configure_follower) — 그 순간 조각이 빠지거나 팔이 조금 처질 수 있다.
    """
    from app.skills import pick_place as pk

    slot = hub.follower_ids().get(arm_id)
    say(f"{arm_id}: 팔을 여는 순간 토크가 잠깐 꺼집니다. 조각과 집게를 손으로 먼저 받치세요.")
    say("Enter 를 누르면 연결한 뒤 바로 집게가 열립니다.")
    if input("조각을 손으로 받쳤으면 Enter (다른 글자 = 취소): ") != "":
        say("취소했습니다.")
        return 0
    got = hub.connect_one_arm(slot) if slot else None
    arm = hub.arm(slot) if slot else None
    if arm is None or not getattr(got, "ok", False):
        say(f"{arm_id} 를 못 엽니다: {getattr(got, 'msg', '자리를 모름')}")
        return 1
    q = arm.read_joints()
    open_pct = pk.DEFAULT_SETUPS[arm_id].open_pct
    if q is None:
        say("관절을 읽지 못했습니다.")
        return 1
    target = list(q)
    target[5] = float(open_pct)
    say(f"{arm_id}: 집게를 {q[5]:.0f}% → {open_pct:.0f}% 로 엽니다 (다른 관절은 그대로).")
    arm.release_stop()
    say(f"결과: {arm.move_joints(target, speed_pct=10)}")
    return 0


def set_opening(hub, arm_id: str, path: Path | None = None) -> int:
    """집게 토크만 풀고 사람이 손으로 벌림을 맞춘 뒤 그 값을 저장한다. 팔은 움직이지 않는다."""
    from app.skills import pick_place as pk

    slot = hub.follower_ids().get(arm_id)
    say(f"{arm_id}: 지금 집게 연 값 {pk.DEFAULT_SETUPS[arm_id].open_pct:.1f}%")
    say("연결하는 순간 팔 전체 토크가 잠깐 꺼집니다. 팔을 손으로 먼저 받치세요.")
    if input("받쳤으면 Enter (다른 글자 = 취소): ") != "":
        say("취소했습니다.")
        return 0
    got = hub.connect_one_arm(slot) if slot else None
    arm = hub.arm(slot) if slot else None
    if arm is None or not getattr(got, "ok", False):
        say(f"{arm_id} 를 못 엽니다: {getattr(got, 'msg', '자리를 모름')}")
        return 1
    if not arm.free_gripper():
        say(f"집게 토크를 못 풀었습니다: {arm.error}")
        arm.hold_gripper()
        return 1
    say("집게만 풀렸습니다 (다른 관절은 버팁니다). 손으로 원하는 벌림에 맞추세요.")
    try:
        ans = input("맞췄으면 그대로 두고 Enter (q = 저장 안 함): ")
    finally:  # Ctrl+C 여도 집게를 풀린 채 두지 않는다
        pct = arm.hold_gripper()
    if pct is None:
        say(f"집게 값을 못 읽어 저장하지 않았습니다: {arm.error}")
        return 1
    if ans.strip().lower() == "q":
        say(f"저장하지 않았습니다 (지금 {pct:.1f}%).")
        return 0
    why = pk.opening_problem(pct)
    if why:
        say(f"저장하지 않았습니다: {why}. 다시 실행해 맞추세요.")
        return 1
    where = pk.save_opening(arm_id, pct, path)
    say(f"저장: {arm_id} 는 {pct:.1f}% 로 열고 집습니다 (도구 · 앱 다음 실행부터).")
    say(f"  파일: {where}  — 지우면 코드 기본값으로 돌아갑니다.")
    if pct < 30:
        say("⚠ 30% 아래: 25mm 조각 둘레 여유가 작습니다 (팔 2 는 30% 에서 2번 빈 집게, 12/14).")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan-only", action="store_true", help="카메라만 열어 칸마다 조각을 본다")
    ap.add_argument("--slots", default="", help="이 칸만 (예: S1,S4)")
    ap.add_argument("--passes", default="AB", choices=["A", "B", "AB"])
    ap.add_argument("--mock", action="store_true", help="가짜 장비 (팔 안 움직임)")
    ap.add_argument(
        "--release", choices=["follower_1", "follower_2"], help="그 팔 집게만 연다 (쥔 조각 놓기)"
    )
    ap.add_argument(
        "--grip",
        choices=["follower_1", "follower_2"],
        help="그 팔 집게만 토크를 풀어 손으로 벌림을 맞추고 저장한다",
    )
    ap.add_argument(
        "--unfold",
        choices=["follower_1", "follower_2"],
        help="접힌 그 팔을 대기 자세로 펴고 끝낸다 (점 찍기 앞에)",
    )
    ap.add_argument(
        "--no-fold", action="store_true", help="시작 · 끝에 팔을 접지 않는다 (기본은 접기)"
    )
    ap.add_argument("--fold", action="store_true", help="두 팔을 접힌 자세로 접고 끝낸다 (앱 없이)")
    ap.add_argument(
        "--retry",
        action="store_true",
        help="못 집은 칸을 그 자리에서 한 번 더 (기본은 다음 칸으로)",
    )
    a = ap.parse_args(argv)

    from app.core import config_v2
    from app.core.layout import load_soma_slots
    from app.ui.v2 import runtime as rt

    cfg = config_v2.load()
    _storage, arm_of, _c = load_soma_slots()
    want = {s.strip().upper() for s in a.slots.split(",") if s.strip()}
    plan: dict[str, list[str]] = {}
    for sid in sorted(arm_of, key=lambda s: int(s[1:])):
        if want and sid not in want:
            continue
        plan.setdefault(arm_of[sid], []).append(sid)
    if want - set(arm_of):
        say(f"모르는 칸: {sorted(want - set(arm_of))}")
        return 2

    from app.skills import pick_place as pk

    mock_opening = None
    if a.mock:  # 가짜 장비는 이 PC 의 값을 읽지도 쓰지도 않는다
        mock_opening = Path(tempfile.gettempdir()) / "pick_compare-mock-gripper.json"
    elif pk.apply_openings():
        say(
            "집게 연 값: "
            + " · ".join(f"{k} {s.open_pct:.1f}%" for k, s in pk.DEFAULT_SETUPS.items())
        )
    hub = rt.build_hub(cfg, mock=a.mock)
    if a.grip:
        try:
            return set_opening(hub, a.grip, mock_opening)
        finally:
            hub.close()
    if a.release:
        try:
            return release_held(hub, a.release)
        finally:
            hub.close()
    if not a.mock and not a.plan_only:
        # 앱과 같은 팔 움직임 기록 (logs/hanbang2/motion-날짜.jsonl): 집게 닫힘 · 관절 · 부하를 나중에 읽는다
        from app.hw.motion_log import MotionLog

        hub.motion_log = MotionLog(ROOT / "logs" / "hanbang2")
    stop = threading.Event()
    beat_stop = threading.Event()

    def beat():  # 허브 작업의 심박 — 끊기면 허브가 팔을 세운다 (앱과 같은 보호)
        while not beat_stop.is_set():
            hub.beat()
            time.sleep(0.5)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    rows: list[dict] = []
    world = None
    code = 0
    beating = False
    try:
        say("장치 연결 중…")
        connect(hub, a.plan_only, a.mock)
        world = start_world(cfg, hub, a.mock)
        since = 0.0
        if not a.plan_only and not a.unfold and (a.fold or not a.no_fold):
            # 12/16: 펴진 팔이 위 카메라를 가린다 — 먼저 접고 나서 칸을 본다 (끝날 때도 접는다)
            up = set(hub.skill_arms())
            fold_ids = [x for x in ("follower_1", "follower_2") if x in up]
            if a.fold and not fold_ids:
                say("접을 수 있는 팔이 없습니다 (정지·토크·연결 확인).")
                return 1
            if fold_ids:
                ans = input(f"\n먼저 팔을 접습니다 {fold_ids}. 팔 둘레를 비우고 Enter (q = 끝): ")
                if ans.strip().lower() == "q":
                    return 0
                beating = True
                threading.Thread(target=beat, daemon=True).start()
                if fold_arms(hub, world, cfg, fold_ids, stop, blind_ok=True):
                    since = time.time()  # 접은 뒤의 화면으로 칸을 본다
                elif a.fold or stop.is_set():
                    return 1
                elif input("접지 않고 그대로 시작하려면 Enter (q = 끝): ").strip().lower() == "q":
                    return 1
                if a.fold:
                    return 0
        say("작업대 화면을 기다리는 중…")
        ws = fresh_ws(world, since, FIRST_WS_WAIT_S, stop)
        if ws is None:
            say("작업대 화면이 안 옵니다 (위 카메라 · 보정 · 모델 확인). 끝냅니다.")
            return 1
        seen = pieces_by_slot(ws)
        say("\n칸별로 보이는 조각:")
        for arm, sids in plan.items():
            for sid in sids:
                o = seen.get(sid)
                if o is None:
                    what = "— 안 보임"
                else:
                    yaw = o.get("yaw_deg")
                    ang = "각도 모름 (가렸을 수 있음)" if yaw is None else f"각도 {yaw:.0f}°"
                    what = f"{o['cls']} (신뢰 {o.get('confidence', 0):.2f}) {ang}"
                say(f"  {sid} ({arm}): {what}")
        if a.plan_only:
            return 0
        if a.unfold:
            if a.unfold not in set(hub.skill_arms()):
                say(f"연결·사용 가능하지 않은 팔: {a.unfold} — 끝냅니다 (정지·토크·연결 확인).")
                return 1
            if input(f"{a.unfold} 팔 둘레를 비우고 Enter (q = 끝): ").strip().lower() == "q":
                return 0
            beating = True
            threading.Thread(target=beat, daemon=True).start()
            ok = unfold_if_folded(hub, world, cfg, [a.unfold], stop)
            say(
                "폈습니다 (대기 자세). 이미 펴져 있었으면 움직이지 않습니다."
                if ok
                else "펴지 못했습니다."
            )
            return 0 if ok else 1
        arms_up = set(hub.skill_arms())
        miss = [x for x in plan if x not in arms_up]
        if miss:
            say(f"연결·사용 가능하지 않은 팔: {miss} — 끝냅니다 (정지·토크·연결 확인).")
            return 1
        if not beating:
            threading.Thread(target=beat, daemon=True).start()
        for p in a.passes:
            if stuck_arms(rows):  # 쥔 채 다음 판을 시작하면 첫 걸음에서 집게가 열려 떨어진다
                say(f"⚠ {stuck_arms(rows)} 가 대기 자리가 아닐 수 있어 다음 판을 하지 않습니다.")
                break
            ans = input(
                f"\n판 {p} ({PASS_NAMES[p]}) 시작 — 팔 둘레를 비우고 손은 작업대 밖에."
                " Enter = 시작 / q = 끝: "
            )
            if ans.strip().lower() == "q":
                break
            say(f"--- 판 {p} 시작 (Ctrl+C = 정지) ---")
            rows += run_pass(hub, world, cfg, p, plan, stop, a.retry)
            ok, tried, total = count(rows, p)
            say(f"--- 판 {p} 끝: {ok} / {total} 성공 ---")
            save(rows, stamp)
        summary(rows, a.passes, list(plan))
        say(f"\n결과 파일: {save(rows, stamp)}")
        stuck = stuck_arms(rows)
        if stuck:
            say(
                f"⚠ {stuck} 는 대기 자리가 아닐 수 있어요 (위 이유). 눈으로 확인하고 손으로 받치세요."
            )
        elif a.no_fold:
            say("팔은 대기 자리에 있습니다 (--no-fold: 접지 않음).")
        elif (
            input("\n팔을 접습니다. 팔 둘레를 비우고 Enter (q = 그대로 둠): ").strip().lower()
            != "q"
        ):
            fold_arms(hub, world, cfg, list(plan), stop)
    except KeyboardInterrupt:
        stop.set()
        say("\nCtrl+C — 두 팔을 그 자리에 세웁니다 (토크 유지).")
        try:
            failed = hub.stop_all()
            say(f"정지 명령 실패: {failed}" if failed else "두 팔 정지 완료.")
        except Exception as e:  # 정지 중 오류도 알린다
            say(f"정지 중 오류: {type(e).__name__}: {e}")
        if rows:
            say(f"지금까지 결과: {save(rows, stamp)}")
        code = 130
    finally:
        beat_stop.set()
        try:
            if world is not None:
                world.stop()
        except Exception:
            pass
        try:
            hub.close()
        except Exception:
            pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())
