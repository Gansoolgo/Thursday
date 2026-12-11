"""팔 관절값을 Enter 칠 때마다 한 줄씩 저장한다 (사람이 실행하는 확인 도구).

쓰기:
    python spikes/mark_joints.py --port COM6 --id follower_1
    python spikes/mark_joints.py --port COM6 --id follower_1 --free   # 토크 끄고 손으로 옮기며
    - Enter: 지금 관절값을 읽어 저장 (메모를 적고 Enter 하면 메모도 같이 저장)
    - q + Enter: 끝

--free: 연결한 뒤 "네" 를 입력해야 토크를 끈다 (끄는 순간 팔이 자기 무게로 떨어진다 —
반드시 손으로 잡고). 끝낼 때 다시 묻는다: 팔을 잡은 채 Enter 하면 **지금 자리를 목표로
먼저 쓰고** 토크를 켠다 (목표가 옛 자리로 남아 있으면 켜는 순간 그쪽으로 튄다).
"n" 이면 토크를 끈 채 끝낸다.

저장: logs/joint_marks/<날짜>.jsonl, 한 줄에 {"time", "arm", "note", "joints"}.
joints 순서: 어깨 돌림, 어깨 들기, 팔꿈치, 손목 굽힘, 손목 돌림 (도), 집게 (%).

주의
- AI 는 이 도구를 실행하지 않는다 (AGENTS.md 4). 연결할 때 LeRobot 이 서보 설정을 쓰고
  팔로워 토크를 켠다. 팔을 손으로 받칠 수 있게 준비한 뒤 실행한다.
- 앱이 같은 포트를 잡고 있으면 연결이 실패한다. 앱을 먼저 끈다.
- --free 없이 쓰면 토크는 끄지 않는다 (팔이 떨어지지 않게, app/hw/robot.py 와 같음).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.hw.robot import JOINTS, SO101Arm  # noqa: E402

OUT_DIR = ROOT / "logs" / "joint_marks"


def hold_here(arm: SO101Arm) -> None:
    """끝낼 때: 사람이 고르면 지금 자리를 목표로 쓰고 토크를 켠다.

    빈 Enter = 켜기, n = 끈 채 끝. 다른 입력(오타 등)은 다시 묻는다 — 잘못 친 글자로 토크를
    켜지 않게 (Codex R-F8)."""
    while True:
        try:
            ans = input("팔을 잡은 채 Enter = 지금 자리에서 토크 켜기 · n = 꺼진 채 끝> ").strip()
        except (KeyboardInterrupt, EOFError):
            ans = "n"
        if ans == "" or ans.lower() == "n":
            break
        print("Enter(켜기) 또는 n(끈 채 끝)만 받아요. 다시 골라 주세요.")
    if ans.lower() == "n":
        print("토크를 끈 채 끝냅니다. 팔을 내려놓아 주세요.")
        return
    try:
        with arm.lock:
            pos = arm.bus.sync_read("Present_Position")
            arm.bus.sync_write("Goal_Position", pos)  # 켜는 순간 옛 목표로 튀지 않게
    except Exception as e:
        print(f"지금 자리를 목표로 쓰지 못해 토크를 켜지 않습니다: {e}")
        return
    print("토크 켬" if arm.torque(True) else f"토크 켜기 실패: {arm.error}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Enter 칠 때마다 팔 관절값 저장")
    ap.add_argument("--port", required=True, help="예: COM6 (팔로워 1) · COM9 (팔로워 2)")
    ap.add_argument("--id", required=True, help="예: follower_1 · follower_2")
    ap.add_argument("--role", default="follower", choices=["follower", "leader"])
    ap.add_argument("--free", action="store_true", help="토크를 끄고 손으로 옮기며 잰다")
    a = ap.parse_args()

    arm = SO101Arm(a.port, a.role, a.id)
    status = arm.connect()
    print(status, arm.error)
    if not arm.ok:
        arm.close()
        return 1
    # 저장 폴더는 토크를 끄기 전에 만든다 — 끈 뒤 실패하면 팔을 받친 채 끝나지 않게 (Codex R-NEW2)
    try:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"저장 폴더를 만들지 못해 끝냅니다 (토크는 그대로): {e}")
        arm.close()
        return 1
    free = False
    if a.free and a.role == "follower":
        print("토크를 끄면 팔이 자기 무게로 떨어집니다. 팔을 손으로 잡으세요.")
        # PowerShell 콘솔에서 한글 입력이 빈 값으로 들어오는 일이 있어 y 도 받는다 (12/11)
        ans = input("잡았으면 '네' 또는 'y' 입력 후 Enter (다른 것은 토크 유지)> ").strip()
        if ans == "네" or ans.lower() == "y":
            free = arm.torque(False)
            print("토크 꺼짐 — 손으로 옮기며 재세요" if free else f"토크 끄기 실패: {arm.error}")
        else:
            print("토크를 그대로 둡니다")
    out = OUT_DIR / f"{time.strftime('%Y-%m-%d')}.jsonl"
    print(f"저장 파일: {out}")
    print("Enter = 저장 (메모를 적고 Enter 해도 됨) · q + Enter = 끝")
    n = 0
    try:
        while True:
            note = input(f"[{n + 1}번째] 메모> ").strip()
            if note.lower() == "q":
                break
            q = arm.read_joints()
            if q is None:
                print("관절 읽기 실패 — 다시 Enter 해 주세요", arm.error)
                continue
            n += 1
            row = {
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "arm": a.id,
                "note": note,
                "joints": [round(float(v), 2) for v in q],
            }
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print("  " + " · ".join(f"{name} {v:.1f}" for name, v in zip(JOINTS, q, strict=True)))
            print(f"  저장함 ({n}개)")
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        if free:
            hold_here(arm)
        arm.close()
    print(f"끝. {n}개 저장: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
