"""팔을 접힌 자세로 (터미널, 한방 없이) — 앱의 "팔 접어 줘" 와 같은 코드 (standby.go_fold).

12/09: 위 카메라가 마커를 다 보려면 팔을 접어 둬야 하는데, 앱을 켜고 끄기가 번거로워 만들었다.
새 길 계산은 없다. 접힌 자세 값은 config/hanbang_v2.yaml fold · wrist_roll, 길 · 높이 · 범위
검사와 실행은 app/skills/standby (plan_fold · go_fold) 그대로다.

앱과 다른 점:
- 손 감지가 없다 (ik_pick_place 와 같음). 사람이 팔 둘레를 비우고 Ctrl+C 로 멈춘다.
- 매트 위 가장 높은 물체를 모르므로 세운 조각 높이(standby.STANDING_TOP_MM)로 보고 길을 높게 잡는다.

    python -X utf8 spikes/fold_arm.py --arm follower_1 --plan-only   # 팔 연결해 읽기만, 계획 확인
    python -X utf8 spikes/fold_arm.py --arm follower_1              # Enter 뒤 저속으로 접기 · 집게 닫기
    python -X utf8 spikes/fold_arm.py --arm follower_1 --keep-grip  # 집게는 그대로 (조각을 쥐었을 때)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import config_v2
from app.skills import pick_place as pk
from app.skills import standby as sb


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="팔을 접힌 자세로 (앱의 '팔 접어 줘' 와 같은 코드)")
    ap.add_argument("--arm", required=True, choices=["follower_1", "follower_2"])
    ap.add_argument("--plan-only", action="store_true", help="연결해 관절만 읽고 갈 수 있는지만 봄")
    ap.add_argument(
        "--keep-grip", action="store_true", help="집게는 닫지 않고 그대로 (조각을 쥐고 있을 때)"
    )
    args = ap.parse_args(argv)

    cfg = config_v2.load()
    fold_q = cfg.fold_joints(args.arm)
    if fold_q is None:
        sys.exit(f"config/hanbang_v2.yaml fold.{args.arm} 이 없습니다")
    roll = cfg.roll_deg(args.arm)
    # 도착 뒤 빈 집게 닫기 — 집게 안이 비었다고 사람이 Enter 로 확인한 뒤에만 (Codex 12/09 F7)
    grip = None if args.keep_grip else sb.empty_close_pct(args.arm)
    top = sb.STANDING_TOP_MM

    from spikes.ik_pick_place import STOPPED_NOTE, connect

    arm = connect(args.arm)
    try:
        q = arm.read_joints()
        if q is None:
            sys.exit(f"관절 읽기 실패: {arm.error}")
        k = pk.real_kinematics(args.arm)
        x, y, z = (float(v) for v in k.tip(q[:5])[:3])
        print(f"지금 손끝 ({x:.0f}, {y:.0f}, 높이 {z:.0f}) · 접힌 자세 {list(fold_q)}")
        if sb.at_fold(k.tip, q, fold_q, roll, grip):
            print("이미 접힌 자세입니다.")
            return
        why = sb.dry_run(
            "fold", arm, args.arm, fold_q, obstacle_top_mm=top, roll=roll, close_pct=grip
        )
        if why:
            sys.exit(f"출발 안 함: {why}")
        print(f"갈 수 있음 (속도 {sb.STANDBY_SPEED_PCT:.0f}% · 길은 매트 위 {top:.0f}mm 물체 기준)")
        if args.plan_only:
            return
        ask = "팔 둘레를 비우고"
        if grip is not None:
            ask += " 집게 안이 비었는지 보고 (도착 뒤 집게를 닫음, 쥔 채면 q 뒤 --keep-grip)"
        # 빈 Enter 만 진행 — 다른 글자 (q · 아니요 등) 는 모두 그만 (Codex 재검토 F7)
        if input(f"{ask} Enter (다른 글자 = 그만, 움직이는 중 Ctrl+C = 멈춤): ") != "":
            return
        arm.release_stop()
        try:
            r = sb.go_fold(arm, args.arm, fold_q, obstacle_top_mm=top, roll=roll, close_pct=grip)
        except KeyboardInterrupt:
            arm.stop()
            print("\n중단 — 멈춤 명령을 보냈습니다.")
            print(STOPPED_NOTE)
            return
        print(f"결과: {r.status} {r.failure_code or ''} · {r.observations}")
        if r.status != "SUCCESS":
            print(STOPPED_NOTE)
    finally:
        arm.close()


if __name__ == "__main__":
    main()
