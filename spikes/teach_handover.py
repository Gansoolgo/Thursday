"""전달 칸에 놓는 자세를 손으로 가르쳐 config/handover_poses.yaml 에 저장한다 (#10, 사람이 실행).

    python spikes/teach_handover.py --arm follower_1 --slot H1

    python spikes/teach_handover.py --arm follower_1 --slot H1 --leader   # 리더암으로

리더 모드 (--leader): 리더를 움직이면 팔로워가 따라가고 (원격조작), Enter 를 누른 순간 팔로워에
**보낸 목표값**을 저장한다. 팔로워가 제 힘으로 그 자세에 있는 것을 보며 맞추므로, 저장한 목표를
다시 보내면 처짐까지 같은 자리로 간다. 토크는 풀지 않는다.

손 모드 흐름: 연결 → (팔을 손으로 받침) 토크 풀기 → 칸 위 자세로 옮기고 Enter → 놓는 자세로 옮기고 Enter
→ (팔을 받침) 지금 자세를 목표로 써서 토크 다시 켜기 → 파일에 저장.
- 팔은 명령으로 움직이지 않는다. 토크를 다시 켤 때는 지금 읽은 자세를 목표로 먼저 보내
  예전 목표로 튀어 가지 않게 한다 (STS3215 는 목표를 받으면 그 모터 토크가 다시 켜진다).
  읽기 · 목표 보내기가 실패하면 토크를 켜지 않고 저장도 하지 않는다 (팔은 받친 채 내려놓는다).
- 저장 전에 손끝 위치 · 높이를 보여 주고 Skill 과 같은 기준(칸 위 40mm · 놓기 12.5mm 이상)으로 확인한다.
  쥔 조각이 기울어 더 낮아지는지는 Skill 이 조각 모양으로 다시 본다.
- 파일은 새 내용 전체를 확인한 뒤에 바꾼다 (틀리면 기존 파일 그대로).
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.skills import motion  # noqa: E402
from app.skills.pick_place import HANDOVER_POSES, load_handover_poses  # noqa: E402

STEPS = (
    ("above", "칸 위", "손가락 사이 가운데를 전달 칸 가운데 위로, 손끝은 매트 위 약 5~7cm"),
    ("release", "놓는 자세", "같은 자리에서 손끝이 매트 위 약 2~3cm 가 되게 내림"),
)


def check(arm_id: str, key: str, q5) -> tuple[str, bool]:
    """계산한 손끝 (x, y, 높이) 설명과, Skill 높이 기준을 넘는지.

    Skill 은 놓는 손끝이 칸 안, 칸 위 손끝이 칸 ± 20mm 안이어야 쓴다 (칸 좌표는 여기서 모름).
    """
    x, y, z = (float(v) for v in motion.tip_mat(arm_id, q5)[:3])
    need = motion.TAUGHT_ABOVE_MIN_Z_MM if key == "above" else motion.RELEASE_MIN_Z_MM
    msg = f"손끝 (계산) x {x:.0f} · y {y:.0f} · 높이 {z:.0f}mm (칸 범위와 비교하세요)"
    if z >= need:
        return msg, True
    return f"{msg} — {need:.1f}mm 보다 낮아 Skill 이 거절합니다. 더 높게", False


def save(path: Path, slot: str, arm_id: str, poses: dict[str, list[float]], note: str) -> None:
    """칸 · 팔 하나를 더하거나 바꿔 쓴다. 새 내용 전체를 Skill 이 읽을 수 있을 때만 파일을 바꾼다.

    - 잠금 파일 (<파일>.lock, 만들 때 이미 있으면 실패) 로 두 팔을 동시에 가르쳐도 한쪽 값이
      사라지지 않게 한다. 남은 잠금 파일은 다른 가르치기가 없는 것을 확인하고 지운다.
    - 새 내용은 같은 폴더의 이름이 겹치지 않는 임시 파일에 쓰고 확인한 뒤 바꿔 넣는다.
    """
    import yaml

    lock = path.with_name(path.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise RuntimeError(f"다른 가르치기가 저장 중입니다 ({lock} — 아니면 지우고 다시)") from None
    os.close(fd)
    tmp = None
    try:
        load_handover_poses(path)  # 지금 파일이 틀렸으면 덮어쓰기 전에 멈춘다
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        lines = text.splitlines()
        head = lines[
            : next((i for i, ln in enumerate(lines) if not ln.startswith("#")), len(lines))
        ]
        data = yaml.safe_load(text) or {}
        data.setdefault(slot, {})[arm_id] = {**poses, "taught": note}
        body = yaml.safe_dump(data, allow_unicode=True, sort_keys=True, default_flow_style=None)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".new")
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(head) + ("\n" if head else "") + body)
        load_handover_poses(tmp)  # 새 내용이 틀리면 (관절 범위 등) 기존 파일은 그대로
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)


UNKNOWN_NOTE = (
    "토크 상태를 모릅니다 — 일부 모터에 힘이 들어가 있을 수 있으니 팔을 받친 채 전원을 끄세요"
)


def restore_torque(arm) -> str:
    """지금 자세를 목표로 보낸 뒤 토크를 켠다. "on" (켜짐) · "off" (모두 풀림) · "unknown".

    하나라도 실패하면 토크를 다시 모두 풀어 보고, 그것도 실패하면 "unknown" (상태 모름).

    목표 보내기가 중간에 실패하면 목표를 받은 모터만 토크가 켜졌을 수 있다 (STS3215) → 모두 다시
    풀어 상태를 하나로 맞춘다 (사람이 팔을 받치고 있는 때만 부른다).
    """
    q = arm.read_joints()
    if q is None:
        print(f"관절 읽기 실패 ({arm.error}) — 토크를 켜지 않습니다")
        return "off"
    res = arm.move_joints(list(q), speed_pct=5)  # 목표 = 지금 위치 → 튀지 않게
    if res == "SUCCESS" and arm.torque(True):
        print("토크 켜기: 됨")
        return "on"
    # 목표를 받은 모터 · 토크 켜기가 된 모터만 켜졌을 수 있다 → 모두 다시 풀어 한 상태로 맞춘다
    err = f"{res} {arm.error}" if res != "SUCCESS" else arm.error
    if arm.torque(False):
        print(f"토크 켜기 실패 ({err}) — 켜졌을 수 있는 모터를 다시 풀었습니다")
        return "off"
    print(f"토크 켜기 실패 ({err}) · 다시 풀기도 실패 ({arm.error})")
    return "unknown"


ALIGN_DEG = 10.0  # 원격조작을 (다시) 켤 때 리더와 팔로워가 이보다 많이 다르면 먼저 천천히 옮긴다
CATCH_UP_SPEED_PCT = (
    10.0  # 그때 팔로워가 리더 자세로 옮겨 가는 속도 (motion.SPEED_PCT 와 같은 저속)
)
TELEOP_HZ = 60.0  # 한방 원격조작과 같은 박자 (app/ui/devices.py TeleopWorker)


def limit_goal(arm_id: str, j) -> list[float]:
    """리더 관절값을 그 팔로워가 갈 수 있는 범위로 자른다 (관절 1~5, 집게는 그대로).

    SO101Arm 은 모든 팔에 같은 범위만 자른다. 팔 1 손목 돌리기 -70° 처럼 팔마다 좁은 범위
    (motion.joint_limits) 는 여기서 잘라야 원격조작 중에도 케이블이 걸리지 않는다.
    """
    lo, hi = motion.joint_limits(arm_id)
    out = [float(v) for v in j]
    for i in range(min(5, len(out))):
        out[i] = min(max(out[i], lo[i]), hi[i])
    return out


class Teleop(threading.Thread):
    """리더 관절값 → 팔로워 목표를 TELEOP_HZ 번/초 (follower.send_joints, 한 박자 6° 까지).

    pause() 동안은 보내지 않는다 — 팔로워는 마지막 목표에 토크로 머문다.
    arm_id 를 주면 목표를 그 팔 범위로 자른다 (limit_goal).
    """

    def __init__(self, leader, follower, hz: float = TELEOP_HZ, arm_id: str | None = None):
        super().__init__(daemon=True)
        self.leader, self.follower, self.period = leader, follower, 1.0 / hz
        self.arm_id = arm_id
        self.lock = threading.Lock()
        self.on = False
        self.run_flag = True
        self.error = ""

    def run(self) -> None:
        while self.run_flag:
            with self.lock:
                if self.on:
                    j = self.leader.read_joints()
                    if j is not None and self.arm_id is not None:
                        j = limit_goal(self.arm_id, j)
                    if j is None:
                        self.error, self.on = "리더 읽기 실패", False
                    elif not self.follower.send_joints(j):
                        self.error, self.on = f"팔로워 명령 실패 {self.follower.error}", False
            time.sleep(self.period)

    def pause(self) -> None:
        with self.lock:  # 보내는 중인 한 박자가 끝난 뒤에 멈춘다
            self.on = False

    def resume(self) -> None:
        with self.lock:
            self.error, self.on = "", True

    def stop(self) -> None:
        self.pause()
        self.run_flag = False


def sent_goal(follower) -> list[float] | None:
    """원격조작으로 팔로워에 마지막으로 보낸 목표 (관절 6개). 저장은 이 값으로 한다.

    읽은 자세는 팔 무게로 처진 값이라, 그걸 목표로 다시 보내면 한 번 더 처진다.
    보낸 목표를 다시 보내면 원격조작 때와 같은 자리로 간다. (SO101Arm 이 공개하지 않는 값이라
    여기서만 읽는다.)
    """
    g = getattr(follower, "_teleop_goal", None)
    return None if g is None else [float(v) for v in g]


MAT_AREA = ((0.0, 600.0), (0.0, 450.0))  # 매트 전체 (자동 이동은 손끝이 매트 위 · 이 안에서만)
RANGE_TOL_DEG = (
    3.0  # 옮긴 뒤 읽은 관절이 범위에서 이만큼까지 벗어나도 된다 (원격조작 한 박자 6° 보다 작게)
)


class MoveRefused(RuntimeError):
    """자동 이동을 하지 않음 — 리더를 다른 자세로 옮기면 다시 할 수 있다."""


def catch_up(
    leader, follower, speed: float = CATCH_UP_SPEED_PCT, arm_id: str | None = None
) -> None:
    """원격조작을 (다시) 켜기 전에: 리더와 ALIGN_DEG 넘게 다르면 팔로워를 리더 자세로 천천히 옮긴다.

    원격조작은 한 박자(1/60초)에 6° 까지 따라가므로, 멀리 떨어진 채 켜면 팔로워가 빠르게 움직인다.
    그래서 먼저 move_joints 저속으로 옮기고, 원격조작은 그 자리에서 출발하게 한다 (teleop_reset).
    arm_id 를 주면: 목표를 그 팔 범위로 자르고 (limit_goal), 가는 길의 계산 손끝이 매트 위
    (MAT_AREA) · RELEASE_MIN_Z_MM 이상인지 보고 아니면 MoveRefused (움직이지 않음). 옮긴 뒤
    읽은 자세가 범위에서 RANGE_TOL_DEG 넘게 벗어나 있으면 RuntimeError (원격조작을 켜지 않음).
    실패하면 RuntimeError.
    """
    j = leader.read_joints()
    if j is None:
        raise RuntimeError(f"리더 읽기 실패: {leader.error}")
    if arm_id is not None:
        j = limit_goal(arm_id, j)
    ref = sent_goal(follower) or follower.read_joints()
    # 팔로워가 이미 범위 밖이면 가까워도 옮긴다 — 원격조작은 지금 위치에서 6° 씩 가므로
    # 범위 밖에서 출발하면 자른 목표를 줘도 처음 몇 박자는 범위 밖 값을 보낸다
    outside = (
        ref is not None
        and arm_id is not None
        and limit_goal(arm_id, ref) != [float(v) for v in ref]
    )
    if (
        ref is not None
        and not outside
        and max(abs(float(a) - float(b)) for a, b in zip(j, ref, strict=True)) <= ALIGN_DEG
    ):
        return
    if arm_id is not None:
        start = ref if ref is not None else follower.read_joints()
        if start is None:
            raise RuntimeError(f"팔로워 읽기 실패: {follower.error}")
        pts = motion.path_tips(lambda v: motion.tip_mat(arm_id, v), start, j)
        bad = motion.area_problem(pts, MAT_AREA) or motion.floor_problem(
            pts, motion.RELEASE_MIN_Z_MM
        )
        if bad:
            raise MoveRefused(f"자동으로 옮기지 않습니다: {bad}")
    print(f"  팔로워가 리더 자세로 천천히 옮겨 갑니다 (속도 {speed:.0f}%) …")
    res = follower.move_joints(list(j), speed_pct=speed)
    if res != "SUCCESS":
        raise RuntimeError(f"팔로워 옮기기 실패: {res} {follower.error}")
    if arm_id is not None:
        # SUCCESS 는 목표를 다 보냈다는 뜻 — 실제로 범위 안에 왔는지 읽어서 본다
        now = follower.read_joints()
        lo, hi = motion.joint_limits(arm_id)
        out = (
            None
            if now is None
            else [
                i + 1
                for i in range(5)
                if not lo[i] - RANGE_TOL_DEG <= float(now[i]) <= hi[i] + RANGE_TOL_DEG
            ]
        )
        if out is None or out:
            raise RuntimeError(
                f"팔로워가 관절 범위 안으로 오지 못했습니다 (관절 {out}) — 원격조작을 켜지 않습니다"
            )
    follower.teleop_reset()


def align(leader, follower, arm_id: str) -> None:
    """catch_up 을 하되, 자동 이동이 거절되면 리더를 옮기게 하고 다시 한다."""
    while True:
        try:
            catch_up(leader, follower, arm_id=arm_id)
            return
        except MoveRefused as e:
            print(f"  {e}")
            input("  리더를 매트 위 높은 자세로 옮긴 뒤 Enter: ")


def teach_with_leader(args, connect) -> dict[str, list[float]] | None:
    """리더암 원격조작으로 가르친다. 저장할 관절값 {above, release} 또는 None (그만둠)."""
    lead_id = args.arm.replace("follower", "leader")
    print(f"리더 모드: {lead_id} 를 움직이면 {args.arm} 가 따라갑니다 (한방은 꺼 두세요).")
    if input("팔로워 주변이 비었고 리더를 손에 쥐었으면 y: ").strip() != "y":
        print("그만둡니다 (연결 안 함)")
        return None
    fol = connect(args.arm)
    lead = connect(lead_id, "leader")
    tele = Teleop(lead, fol, arm_id=args.arm)
    poses: dict[str, list[float]] = {}
    try:
        cur = fol.read_joints()
        if cur is None:
            sys.exit(f"팔로워 관절 읽기 실패: {fol.error}")
        input(
            "리더를 원하는 자세에 두고 Enter → 팔로워가 리더 자세로 천천히 옮겨 간 뒤 따라갑니다: "
        )
        align(lead, fol, args.arm)
        fol.teleop_reset()  # 첫 목표는 팔로워 지금 위치에서 출발
        tele.start()
        tele.resume()
        for key, name, how in STEPS:
            while True:
                input(f"\n[{name}] 리더로 팔로워를 옮김: {how}. 리더를 가만히 두고 Enter: ")
                tele.pause()
                if tele.error:
                    print(f"  원격조작 멈춤: {tele.error}")
                goal, now = sent_goal(fol), fol.read_joints()
                if goal is None:
                    print("  아직 보낸 목표가 없습니다 — 다시")
                    align(lead, fol, args.arm)
                    tele.resume()
                    continue
                q5 = [round(v, 2) for v in goal[:5]]
                msg, ok = check(args.arm, key, q5)
                print(f"  보낸 목표 관절 1~5 = {q5} · {msg}")
                if now is not None:
                    x, y, z = (float(v) for v in motion.tip_mat(args.arm, now[:5])[:3])
                    print(
                        f"  (지금 읽은 자세의 계산 손끝 ({x:.0f}, {y:.0f}, 높이 {z:.0f}) — 처짐 참고)"
                    )
                if ok:
                    keep = (
                        input("  이 값으로 할까요? (Enter = 예, r = 다시): ").strip().lower() != "r"
                    )
                else:
                    keep = (
                        input(
                            "  Skill 이 거절할 값입니다. 그래도 저장하려면 y, 다시 하려면 Enter: "
                        )
                        .strip()
                        .lower()
                        == "y"
                    )
                if keep:
                    poses[key] = q5
                align(lead, fol, args.arm)
                tele.resume()
                if keep:
                    break
        input("\n리더로 팔로워를 쉬는 자세로 옮긴 뒤 Enter (원격조작 끝, 팔로워 토크 유지): ")
    except (KeyboardInterrupt, EOFError, RuntimeError) as e:
        tele.stop()
        fol.stop()
        if isinstance(e, RuntimeError):
            print(f"\n{e}")
        print("\n중단 — 팔로워를 그 자리에 멈췄습니다 (토크 유지). 저장하지 않습니다.")
        return None
    finally:
        tele.stop()
        if tele.is_alive():
            tele.join(timeout=1.0)
        fol.close()
        lead.close()
    return poses


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="전달 칸에 놓는 자세 가르치기 (#10)")
    ap.add_argument("--arm", required=True, choices=["follower_1", "follower_2"])
    ap.add_argument("--slot", required=True, help="전달 칸 id (팔 1 = H1, 팔 2 = H2)")
    ap.add_argument("--out", type=Path, default=HANDOVER_POSES)
    ap.add_argument("--who", default="", help="누가 가르쳤나 (파일에 참고로 남김)")
    ap.add_argument(
        "--leader",
        action="store_true",
        help="리더암 원격조작으로 가르침 (토크를 풀지 않음, 보낸 목표를 저장 → 처짐까지 같게 재현)",
    )
    args = ap.parse_args(argv)

    from datetime import date

    from spikes.ik_pick_place import connect

    if args.leader:
        got = teach_with_leader(args, connect)
        if not got or len(got) != len(STEPS):
            return
        note = f"{date.today().isoformat()} {args.who} (리더)".strip()
        save(args.out, args.slot, args.arm, got, note)
        print(f"\n저장: {args.out} {args.slot}.{args.arm}")
        return

    # 연결하면 팔로워 토크가 켜진다 (LeRobot) → 연결 전에 받치게 한다. 취소하면 연결도 안 함
    if (
        input(
            "팔을 손으로 받치고 있으면 y 입력 (연결하면 토크가 켜지고, 곧 토크를 풉니다): "
        ).strip()
        != "y"
    ):
        print("그만둡니다 (연결 안 함)")
        return
    arm = connect(args.arm)
    released = False
    state = "off"
    poses: dict[str, list[float]] = {}
    try:
        if not arm.torque(False):
            print(f"토크 풀기 실패: {arm.error}")
            return
        released = True
        for key, name, how in STEPS:
            while True:
                input(f"\n[{name}] {how}. 자리를 잡았으면 Enter: ")
                q = arm.read_joints()
                if q is None:
                    print("관절 읽기 실패 — 다시")
                    continue
                q5 = [round(float(v), 2) for v in q[:5]]
                msg, ok = check(args.arm, key, q5)
                print(f"  관절 1~5 = {q5} · {msg}")
                if ok:
                    keep = (
                        input("  이 값으로 할까요? (Enter = 예, r = 다시): ").strip().lower() != "r"
                    )
                else:
                    keep = (
                        input(
                            "  Skill 이 거절할 값입니다. 그래도 저장하려면 y, 다시 하려면 Enter: "
                        )
                        .strip()
                        .lower()
                        == "y"
                    )
                if keep:
                    poses[key] = q5
                    break
    finally:
        if released:
            try:
                input("\n팔을 손으로 받치고 Enter → 지금 자세를 목표로 보내고 토크를 켭니다: ")
            except (EOFError, KeyboardInterrupt):
                print("\n입력이 끊겨 토크를 켜지 않았습니다.")
            else:
                try:
                    state = restore_torque(arm)
                except (EOFError, KeyboardInterrupt):  # 일부 모터만 켜졌을 수 있다
                    print("\n토크를 켜는 도중 끊겼습니다 — 모두 다시 풀어 봅니다.")
                    state = "off" if arm.torque(False) else "unknown"
            if state == "off":
                print(
                    "토크가 풀린 채입니다 — 팔을 받친 채 내려놓고, 한방이나 이 도구로 다시 켜세요."
                )
            elif state == "unknown":
                print(UNKNOWN_NOTE)
        arm.close()
    if not released or len(poses) != len(STEPS):
        return
    if state != "on":
        sys.exit("토크를 다시 켜지 못해 저장하지 않습니다 (가르친 값은 위에 출력됨)")
    note = f"{date.today().isoformat()} {args.who}".strip()
    save(args.out, args.slot, args.arm, poses, note)
    print(f"\n저장: {args.out} {args.slot}.{args.arm}")


if __name__ == "__main__":
    main()
