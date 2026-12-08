"""처짐 보정: 도착한 관절을 읽어 모자란 만큼 다시 명령한다 (팔 2, #183).

기준: 2026-12-08 처짐 조사 3장 A. 서보 설정(PID · 영점 · 토크)은 쓰지 않는다.
이 파일은 계산만 한다. 움직이기 · 길 검사 · 부하 · 온도 · 비상 정지는 motion.execute 가 한다.
motion.execute 에 SagComp 를 주지 않으면 지금과 똑같이 돈다 (기본 꺼짐).

- 가려던 자세 = 명령 − hold_bias_deg − cmd_bias_deg. 명령을 가려던 자세로 보면 두 번 보정된다.
  팔 2 의 cmd_bias_deg 는 0 이다. 고치는 관절에 값이 생기면 만들 때 거절한다.
- Step.sag == "measure": 도착 뒤 읽고 다시 명령한다. 더한 값은 남는다.
- Step.sag == "apply": 남은 값을 명령에 더해 보낸다 (내려가기 · 쥐기 · 올라가기).
- 한 번에 더하는 양 · 합계에 상한이 있다. 차이가 stuck_deg 보다 크면 걸린 것으로 보고 멈춘다.
- 어깨(lift)만 고친다. 팔꿈치는 한계에 대고 밀 수 있어 넣지 않는다 (#213).

아래 숫자는 실물 시험 전 시작값이다 (T1 에서 확인).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.skills import ik

ARMS = ("follower_2",)  # 이 보정을 쓰는 팔
LIFT = 1  # 관절 순서에서 어깨(shoulder_lift)
# 보정을 켜면 손끝이 명령 높이까지 내려가 지금까지 확인한 것보다 낮아진다 (조사 0장 2번)
MIN_GRASP_Z_MM = 12.0


@dataclass(frozen=True)
class SagConfig:
    joints: tuple[int, ...] = (LIFT,)
    tol_deg: float = 0.3  # 이 안이면 더 고치지 않는다
    max_step_deg: float = 2.0  # 한 번에 더하는 상한
    max_total_deg: float = 3.0  # 더한 값 합의 상한
    stuck_deg: float = 4.5  # 차이가 이보다 크면 걸린 것으로 보고 멈춘다
    max_tries: int = 2  # 다시 명령하는 횟수
    settle_s: float = 0.5  # 도착 뒤 읽기 전에 기다리는 시간


class SagStuck(Exception):
    """차이가 너무 크다 — 걸렸을 수 있으니 더 밀지 않는다."""


class SagComp:
    """팔 하나의 처짐 보정 상태. offset_deg = 지금 명령에 더하는 값 (관절 5개)."""

    def __init__(self, arm_id: str, config: SagConfig | None = None):
        if arm_id not in ARMS:
            raise ValueError(f"처짐 보정은 {', '.join(ARMS)} 에만 씁니다 (받은 팔: {arm_id})")
        c = ik.CALIB_MAT[arm_id]
        self.arm_id = arm_id
        self.config = config or SagConfig()
        self.hold_bias = tuple(float(v) for v in c.hold_bias_deg)
        # cmd_bias_deg 는 접힌 자세에서 올 때만 더해져 명령만 보고는 알 수 없다
        if any(c.cmd_bias_deg[i] for i in self.config.joints):
            raise ValueError(f"{arm_id}: 고치는 관절에 cmd_bias_deg 가 있어 쓸 수 없습니다")
        self.reset()

    def reset(self) -> None:
        self.offset_deg = [0.0] * 5
        self.log: list[dict] = []

    def intended(self, command: Sequence[float]) -> list[float]:
        """명령 관절 → 가려던 관절 (관절 5개). 명령에 넣어 둔 처짐 상쇄값을 뺀다."""
        return [float(command[i]) - self.hold_bias[i] for i in range(5)]

    def command(self, planned: Sequence[float]) -> list[float]:
        """계획한 명령 (관절 5개 + 집게) 에 지금 보정값을 더한 명령."""
        out = [float(v) for v in planned]
        for i in self.config.joints:
            out[i] += self.offset_deg[i]
        return out

    def residual(self, planned: Sequence[float], actual: Sequence[float]) -> dict[int, float]:
        """보정하는 관절마다 가려던 값 − 읽은 값 (도)."""
        goal = self.intended(planned)
        return {i: goal[i] - float(actual[i]) for i in self.config.joints}

    def check_stuck(self, planned: Sequence[float], actual: Sequence[float]) -> float:
        """→ 가장 큰 차이 (도). stuck_deg 보다 크면 SagStuck."""
        worst = max(abs(v) for v in self.residual(planned, actual).values())
        if worst > self.config.stuck_deg:
            raise SagStuck(
                f"가려던 곳과 {worst:.1f}° 차이 (> {self.config.stuck_deg:.1f}°) — 걸렸을 수 있음"
            )
        return worst

    def update(self, planned: Sequence[float], actual: Sequence[float]) -> bool:
        """읽은 관절로 보정값을 고친다 → 다시 명령해야 하면 True.

        차이가 stuck_deg 보다 크면 SagStuck. 상한에 닿아 더 못 바꾸면 False.
        """
        cfg = self.config
        worst = self.check_stuck(planned, actual)
        err = self.residual(planned, actual)
        if worst <= cfg.tol_deg:
            return False
        changed = False
        for i, e in err.items():
            step = max(-cfg.max_step_deg, min(cfg.max_step_deg, e))
            new = max(-cfg.max_total_deg, min(cfg.max_total_deg, self.offset_deg[i] + step))
            changed = changed or abs(new - self.offset_deg[i]) > 1e-9
            self.offset_deg[i] = new
        return changed

    def record(self, step: str, planned: Sequence[float], actual: Sequence[float], tries: int):
        """결과 기록 하나 (시험 도구 로그 · 화면 글)."""
        row = {
            "step": step,
            "tries": tries,
            "residual_deg": {
                str(i): round(v, 2) for i, v in self.residual(planned, actual).items()
            },
            "offset_deg": [round(v, 2) for v in self.offset_deg],
        }
        self.log.append(row)
        left = max(abs(v) for v in row["residual_deg"].values())
        added = ", ".join(f"{self.offset_deg[i]:+.1f}°" for i in self.config.joints)
        return f"처짐 보정({step}): {tries}번 · 더한 값 {added} · 남은 차이 {left:.1f}°"
