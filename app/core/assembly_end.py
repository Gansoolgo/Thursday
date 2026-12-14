"""[종료] 때 조립 흐름이 하는 일: 쥔 조각을 칸이나 그 자리에 놓아 팔을 비운다 (결정 3).

두뇌 쪽 순서 (하던 일 세우기 · 빈 팔 접기) 는 app/core/finish.py. 여기서는 팔마다
  선 자리 → (전달 칸 · 손 위에 있었으면) 대기 자리 → 원래 칸 · 가까운 빈 칸에 놓기
순서로 하고, 칸에 놓을 계획이 안 서면 말하고 그 자리에 수직으로 내려놓는다. 그것도 안 되면 쥔 채
까닭을 말하고 그 팔은 움직이지 않는다.
"""

from __future__ import annotations

import time

from app.core.types import SkillResult

END_WAIT_S = 15.0  # 믿을 수 있는 작업대 화면을 기다리는 시간 — 넘으면 그 팔은 쥔 채 둔다
END_TRIES = 3  # 움직이기 직전 다시 보니 안 된 횟수 — 넘으면 다음 방법으로


class EndFlow:
    """Assembly 에 섞는 종료 흐름. 상태는 _end_reset 이 만든다."""

    def _end_reset(self) -> None:
        self.ending = False
        self.end_direct = False
        self.end_failed: dict[str, str] = {}  # 놓지 못해 쥔 채 두는 팔 → 까닭 (이미 말했다)
        self.end_unknown: set[str] = set()  # 조립이 집지 않은 것을 쥔 팔
        self.end_noback: set[str] = set()  # 대기 자리로 못 돌아가는 팔
        self.end_wait: dict[str, float] = {}  # 팔 → 화면을 기다리기 시작한 시각
        self.end_tries: dict[str, int] = {}

    def begin_end(self, direct: bool = False, seq: int | None = None) -> None:
        """조립을 그만두고 쥔 조각을 놓기 시작한다. 하던 작업은 부르는 쪽이 이미 세웠다.

        direct: 빈 팔은 대기 자리를 거치지 않고 선 자리에서 바로 접을 수 있다 (fold_anywhere).
        seq: 종료를 받아들인 때의 정지 번호 (없으면 지금).
        """
        self._end_reset()
        self.ending, self.end_direct = True, direct
        self.active = False
        self.stop_seq = self._seq() if seq is None else seq
        self.ask = self.asking = None
        self.keep, self.no_back = {}, {}
        self.wait_clear.clear()
        self.no_arrival.clear()

    def end_busy(self, arm: str) -> bool:
        """그 팔이 아직 접으면 안 되는가 (놓는 중 · 놓을 것이 남음)."""
        return arm in self.jobs or arm in self._end_arms()

    def end_drop(self, arm: str) -> None:
        """조립이 집지 않은 것을 쥔 팔 (말로 시킨 일 중 섰음): 그 자리에 내려놓게 한다."""
        self.end_unknown.add(arm)

    def _end_arms(self) -> set[str]:
        return set(self.holding) | self.astray | set(self.cut) | self.end_unknown

    def _tick_end(self, fresh: bool, danger: set) -> list[str]:
        if self.hub.estop or self._seq() != self.stop_seq:
            self.ending = False  # 정지가 있었다 — 다시 누를 때까지 움직이지 않는다
            return []
        if not fresh or None in danger or self.hands() is None:
            return []  # 손을 모르면 새로 움직이지 않는다
        if any(self.hub.teleop.values()):
            return []  # 사람이 팔을 움직이는 중 — 종료는 Finish 가 그만둔다
        side = self._views(self.world_state())
        say: list[str] = []
        for arm in sorted(self._end_arms()):
            if arm in self.jobs or arm in self.end_failed:
                continue
            if arm in self.hub.arm_stops or arm in danger:
                continue
            entry = self.cut.get(arm)
            if entry is not None:
                why = self._cut_moved(arm, pushed=arm in self.reopen or not entry.get("human"))
                if why:
                    return say + self._halt(f"{_arm(arm)}이 멈춘 뒤 {why}.")
                del self.cut[arm]
                self.unfolded_at[arm] = self.clock()  # 이 뒤에 찍힌 화면만 믿는다
                continue
            say += self._end_arm(arm, side.get(arm))
        return say

    def _end_arm(self, arm: str, ws) -> list[str]:
        from app.core.assembly import _valid, piece_name

        held = arm in self.holding or arm in self.end_unknown
        if arm in self.astray and not held and self.end_direct and arm not in self.reopen:
            self._end_free(arm)  # 빈 팔 — 대기 자리를 거치지 않고 바로 접는다
            return []
        seen = _valid(ws) and float(ws.get("timestamp") or 0.0) > self.unfolded_at.get(
            arm, float("-inf")
        )
        if arm in self.astray and arm not in self.end_noback:
            adrift = arm in self.adrift
            if self.zone_ok(arm) if adrift else self.slot_ok(arm):
                return []  # 손이 비킬 때까지
            if not adrift or seen:
                self._start_back(arm, ws)
                return []
            if not self._end_late(arm):
                return []
            self.end_noback.add(arm)
        if arm in self.astray and not held:
            if arm in self.reopen:
                return self._end_fail(arm, "쥐었는지 모름")
            self._end_free(arm)
            return []
        if not seen:
            if not self._end_late(arm):
                return []
            return self._end_fail(arm, "작업대가 안 보임")
        self.end_wait.pop(arm, None)
        if arm in self.holding:
            piece = self.holding[arm][0]
            bad = self._back_problem(arm, piece, ws, set())
            if not bad:
                if not self.zone_ok(arm):  # 수납칸 쪽 손이 비킬 때까지 기다린다
                    self._start_put_back(arm, piece, self._back_slots(arm, piece, ws))
                return []
            name = piece_name(piece)
        else:
            bad, name = "집은 칸을 모름", "쥔 것"
        if self._under_ok(arm):
            return []  # 팔 아래쪽에 손이 있다
        if self._start_set_down(arm):
            return [f"{name}을 칸에 놓을 수 없어서 ({bad}) 그 자리에 천천히 내려놓을게요."]
        return []

    def _end_free(self, arm: str) -> None:
        self.astray.discard(arm)
        self.adrift.discard(arm)
        self.reopen.discard(arm)

    def _end_late(self, arm: str) -> bool:
        now = self.clock()
        return now - self.end_wait.setdefault(arm, now) > END_WAIT_S

    def _end_again(self, arm: str) -> bool:
        """한 번 더 해 볼까 (움직이지 않고 끝난 것을 센다)."""
        self.end_tries[arm] = self.end_tries.get(arm, 0) + 1
        return self.end_tries[arm] < END_TRIES

    def _end_fail(self, arm: str, why: str) -> list[str]:
        self.end_failed[arm] = why
        return [
            f"{_arm(arm)}이 쥔 것을 내려놓지 못했어요 ({why}). 그대로 들고 있을게요. "
            "주변을 치운 뒤 종료를 다시 눌러 주세요."
        ]

    # ---------- 그 자리에 내려놓기 ----------
    def _under_ok(self, arm: str) -> str:
        """그 팔이 아래로 내려가도 되면 "", 아니면 이유. 손이 하나라도 보이면 안 된다.

        떠 있는 손은 화면 자리와 실제 자리가 수십 mm 어긋난다 (palm_offset_mm). 구역 · 팔 쪽
        경계로 거르면 바로 아래의 손을 사람 쪽 · 다른 팔 쪽으로 잘못 볼 수 있다.
        """
        views = self.hands()
        if views is None:
            return "손 위치를 모름"
        return "작업대에 손이 보임" if views else ""

    def _start_set_down(self, arm: str) -> bool:
        from app.core.assembly import _valid

        piece = self.holding.get(arm, ("", None))[0]
        geom = self.held_geom.get(arm) if piece else None

        def work(cancelled, arms):
            t = time.time()
            if cancelled():
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            now = self._fresh_ws(t, cancelled, arm)  # 내려갈 자리를 움직이기 직전 화면으로 본다
            if cancelled():
                return SkillResult("HOLD", "ESTOP", {"reason": "정지 — 실행 안 함"}, t, t)
            if not _valid(now):  # 새 화면이 없거나, 왔어도 믿을 수 없다
                obs = {
                    "stage": "plan",
                    "reason": "믿을 작업대 화면이 안 옴",
                    "recheck": True,
                }
                return SkillResult("FAILED", "STATE_INVALID", obs, t, time.time())
            others = self._not_held(self._objects(now), arm)
            return self.make_skill(arms).set_down(
                arm, geom, hand_ok=lambda: self._under_ok(arm), others=others
            )

        return self._start(arm, "setdown", piece, f"종료: {_arm(arm)} 내려놓기", work)

    def _set_down_done(self, arm: str, piece: str, r, ok: bool, stopped: bool, why: str) -> list:
        from app.core.assembly import piece_name

        obs = (r.observations or {}) if r is not None else {}
        name = piece_name(piece) if piece else "쥔 것"
        if obs.get("release_unknown"):
            return self._halt(f"{name}을 내려놓았는지 몰라요 ({why}).")
        if ok or obs.get("released"):
            self._end_gone(arm, piece)
            said = [f"{name}을 그 자리에 내려놓았어요."]
            if r is not None:
                self.unfolded_at[arm] = r.finished_at
            if ok or stopped:
                return said
            if obs.get("hand_gone") and self.hub.stop_arm(arm, str(obs["hand_gone"])):
                return said
            return said + self._halt(f"{_arm(arm)}이 내려놓고 올라오다 멈췄어요 ({why}).")
        if stopped:
            return []  # 손이 비키면 선 자리에서 다시 본다
        if obs.get("hand_gone"):
            if self.hub.stop_arm(arm, str(obs["hand_gone"])):
                return []
            return self._halt(f"손이 보였는데 {_arm(arm)} 하나만 세우지 못했어요.")
        if obs.get("stage") != "plan":
            return self._halt(f"{name}을 내려놓다가 {_arm(arm)}이 멈췄어요 ({why}).")
        if "쥔 조각 없음" in str(obs.get("reason", "")):
            self._end_gone(arm, piece)
            return [f"{name}을 놓친 것 같아요. 매트를 봐 주세요."] if piece else []
        if obs.get("recheck") and self._end_again(arm):
            return []
        return self._end_fail(arm, why)

    def _end_gone(self, arm: str, piece: str) -> None:
        """그 팔은 이제 비었다."""
        self._let_go(arm, piece)
        self.end_unknown.discard(arm)
        self._end_free(arm)


def _arm(arm: str) -> str:
    from app.core.assembly import arm_name

    return arm_name(arm)
