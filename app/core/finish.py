"""[종료] 버튼 (결정 3): 하던 일을 바로 멈추고, 팔마다 쥔 것을 놓은 뒤 접는다.

  begin()  도는 작업의 팔을 하나씩 세운다 (hub.stop_arm — ■ 정지가 아니라 손이 없으면 저절로 풀림)
  tick()   쥔 팔은 조립 흐름(assembly_end)이 비우고, 빈 팔부터 접는다. 두뇌 시계가 부른다

■ 정지 · 원격조작 · 끄기가 끼면 그만둔다. 손 · 부하 · 작업대 검사는 원래 길을 그대로 지난다.
"""

from __future__ import annotations

RETRY_S = 3.0  # 접기를 못 시작했을 때 다시 해 보기까지
TRIES = 3  # 한 팔을 접어 보는 횟수
TELL_WAIT_S = 15.0  # 이만큼 아무것도 못 하면 무엇을 기다리는지 한 번 말한다
SAY = "종료할게요. 쥔 조각은 놓고 팔을 접을게요."
WAIT_SAY = "종료를 기다리고 있어요. 손을 작업대에서 빼 주시고, 카메라가 작업대를 보는지 봐 주세요."
BUSY_SAY = "종료하는 중이에요. 팔을 다 접은 뒤 다시 말해 주세요."


class Finish:
    def __init__(self, brain):
        self.b = brain
        self.run: dict | None = None

    @property
    def on(self) -> bool:
        return self.run is not None

    def begin(self, seq: int) -> dict:
        """두뇌 잠금 안에서 부른다. seq: 종료를 받아들인 때의 정지 번호 — 바뀌면 그만둔다."""
        b, hub = self.b, self.b.hub
        if b.closing:
            return {"ok": False, "msg": "앱을 끄는 중이에요."}
        if hub.estop:
            msg = "정지 중이에요. 팔 주변을 확인하고 정지를 푼 뒤 종료를 눌러 주세요."
            b._say(msg)
            return {"ok": False, "msg": msg}
        if self.on:
            return {"ok": True, "msg": "이미 종료하는 중이에요."}
        here = self._connected()
        teleop = {a for a, s in here.items() if hub.teleop.get(s.rsplit("_", 1)[-1])}
        busy = (hub.busy_arms() | teleop) & set(here)
        job = b.job
        if job is not None and not job["m"]["done"]:
            job["stopped"] = "finish"
        if not all([hub.stop_arm(a, "종료") for a in sorted(busy)]):
            failed = b.stop("finish")  # 하나만 세우지 못함 — 모두 정지로 물러난다
            return {"ok": False, "msg": b._stopped_words("팔을 세우지 못해 멈췄어요.", failed)}
        if b.assembly is not None:
            b.assembly.begin_end(direct=b.cfg.fold_anywhere, seq=seq)
        self.run = {
            "seq": seq,
            "arms": set(here) & {a for a, _ in b.cfg.fold},
            "left": set(),  # 접지 못하고 둔 팔
            "tries": {},
            "going": None,  # 지금 접는 (팔들, hub 작업)
            "next": float("-inf"),
            "moved": b.clock(),
            "told": False,
        }
        b._step("act", "EXECUTE", "종료: 하던 일을 멈추고 쥔 것을 놓은 뒤 팔을 접음")
        b._say(SAY)
        return {"ok": True, "msg": SAY}

    def close(self) -> None:
        """앱을 끄기 시작함 (두뇌 잠금 안): 종료 흐름을 버리고 놓던 작업도 다음 걸음 전에 멈춘다."""
        asm = self.b.assembly
        if self.on and asm is not None:
            asm.ending = False
            for j in list(asm.jobs.values()):
                j.m["cancel"] = j.m["quit"] = True
        self.run = None

    def _connected(self) -> dict[str, str]:
        """연결된 팔로워 {보정 id: 자리} (세워 둔 팔 · 원격조작 중인 팔도)."""
        out = {}
        for arm_id, slot in self.b.hub.follower_ids().items():
            a = self.b.hub.arm(slot)
            if a is not None and a.ok:
                out[arm_id] = slot
        return out

    def _end(self, words: str) -> None:
        self.run = None
        # 그만둔 뒤에 시작되지 않게: 손이 비키길 기다리던 접기 · 예약된 쉬는 자세 접기
        self.b.waiting = self.b.rest_since = self.b.rest_pending = None
        if self.b.assembly is not None:
            self.b.assembly.ending = False
        self.b.tidy.blocked = True  # 종료한 뒤 저절로 정리를 시작하지 않는다
        self.b._say(words)

    def _leave(self, arm: str, why: str) -> None:
        """그 팔은 접지 않고 둔다. why 가 비면 이미 말한 것이다."""
        from app.core.brain import _arm_name

        self.run["arms"].discard(arm)
        self.run["left"].add(arm)
        if why:
            self.b._say(f"{_arm_name(arm)}은 접지 못했어요. {why}")

    def tick(self) -> None:
        """두뇌 잠금 안, 조립 흐름 tick 뒤에 부른다."""
        from app.core.brain import _arm_name

        r, b, hub = self.run, self.b, self.b.hub
        if r is None:
            return
        if b.closing:
            self.close()
            return
        if hub.estop or r["seq"] != b._stop_seq():
            self._end("정지가 있어서 종료를 그만뒀어요. 정지를 푼 뒤 종료를 다시 눌러 주세요.")
            return
        if any(hub.teleop.values()):
            self._end("원격조작을 켜서 종료를 그만뒀어요.")
            return
        b.fold_todo = None  # 접다가 손 때문에 선 팔도 여기서 다시 접는다
        if not self._fold_done():
            return
        self._drop_out()
        if not r["arms"]:
            left = " · ".join(_arm_name(a) for a in sorted(r["left"]))
            self._end(f"종료했어요. {left}은 확인해 주세요." if left else "팔을 접고 종료했어요.")
            return
        if b.job is not None or b.waiting is not None:
            return
        free = self._free()
        now = b.clock()
        if b.assembly is not None and b.assembly.jobs:
            r["moved"] = now
        if not r["told"] and now - r["moved"] > TELL_WAIT_S:
            r["told"] = True
            b._say(WAIT_SAY)
        if free and now >= r["next"]:
            self._fold(free, now)

    def _fold_done(self) -> bool:
        """접던 작업이 끝났으면 거둔다. 아직 도는 중이면 False."""
        from app.core.brain import _own_trouble

        r, b = self.run, self.b
        if r["going"] is None:
            return True
        arms, m = r["going"]
        if not m["done"] or b.job is not None:
            return False
        r["going"], r["moved"] = None, b.clock()
        for a in arms:
            if a in r["arms"] and _own_trouble(m, (a,)):  # 모터 · 통신 — 저절로 다시 안 한다
                self._leave(a, "팔을 확인해 주세요.")
        return True

    def _drop_out(self) -> None:
        """이번 종료에서 더 기다리지 않을 팔을 뺀다."""
        asm, here = self.b.assembly, self._connected()
        for a in sorted(self.run["arms"]):
            if a in self.b.hub.arm_holds:
                self._leave(a, "팔을 확인하고 화면에서 정지를 푼 뒤 종료를 다시 눌러 주세요.")
            elif a not in here:
                self._leave(a, "연결이 끊겼어요.")
            elif asm is not None and a in asm.end_failed:
                self._leave(a, "")  # 조립 흐름이 이미 말했다

    def _free(self) -> list[str]:
        """지금 접어도 되는 빈 팔. 이미 접힌 팔은 끝난 것으로 뺀다."""
        from app.skills import motion

        r, b, hub, asm = self.run, self.b, self.b.hub, self.b.assembly
        away = hub.busy_arms() | set(hub.arm_stops)
        arms, out = hub.skill_arms(), []
        todo = set(b._fold_arms())
        for a in sorted(r["arms"] - away):
            if a not in arms or (asm is not None and asm.end_busy(a)):
                continue
            if motion.grip_state(arms[a]) == motion.GRIP_HELD:
                if asm is None:
                    self._leave(a, "쥔 것이 있어요. 손으로 받아 주세요.")
                else:
                    asm.end_drop(a)  # 말로 시킨 일 중 쥔 채 섰다 — 그 자리에 내려놓는다
            elif a not in todo:
                r["arms"].discard(a)
            elif motion.grip_state(arms[a]) is None and self._maybe_held(a, arms[a]):
                self._leave(a, "집게가 반쯤 닫혀 있어요. 쥔 것이 있는지 봐 주세요.")
            elif r["tries"].get(a, 0) >= TRIES:
                self._leave(a, "팔을 매트 로봇 쪽으로 옮긴 뒤 종료를 다시 눌러 주세요.")
            else:
                out.append(a)
        return out

    @staticmethod
    def _maybe_held(arm_id: str, arm) -> bool:
        """쥐었는지 적힌 것이 없는 팔의 집게가 반쯤 닫혀 있나 (다 닫힘 · 다 열림은 빈 집게)."""
        from app.skills import standby as sb

        q = arm.read_joints()
        if q is None:
            return False  # 접기가 관절을 다시 읽고, 못 읽으면 시작하지 않는다
        half = sb.half_closed(q, sb.empty_open_pct(arm_id))
        return half and sb.grip_open(q, sb.empty_close_pct(arm_id))

    def _fold(self, free: list[str], now: float) -> None:
        from app.core.brain import _arm_name
        from app.skills import standby as sb

        r, b = self.run, self.b
        if b.cfg.fold_anywhere:
            b._mark_far(free)
        near = b._danger_to(free)
        free = [a for a in free if a not in near]
        try:
            top = sb.obstacle_top(b.parts.world_state())
        except Exception:
            top = None
        if not free or top is None:
            return  # 손이 비키거나 작업대가 보일 때까지
        tries = max(r["tries"].get(a, 0) for a in free)
        if tries:
            free = free[:1]  # 한 번 안 됐다 — 한 팔씩 해 본다
        r["next"] = now + RETRY_S
        names = ", ".join(_arm_name(a) for a in free)
        go = b._go_now(
            "fold", tuple(free), f"{names} 접기 (종료)", rest=True, seq=r["seq"], todo=tries
        )
        if go:
            r["going"] = (tuple(free), b.job["m"])
            for a in free:
                r["tries"][a] = r["tries"].get(a, 0) + 1
