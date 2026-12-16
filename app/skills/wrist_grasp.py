"""손목 카메라로 보고 고쳐 잡기 — 공통 맞추기 단계 (#183 뒤).

기준: docs/plan/proposals/2026-12-07_wrist-grasp-auto.md
(2 · 4 · 5절, Q2 가 · Q3 가 · Q5 나).

집기 바로 앞에서 손목 사진으로 조각 자리를 고치고, 고친 조각 자리만 돌려준다.
집고 옮기는 계획은 부르는 Skill 이 지금 계획기로 만든다 (Q1 가).
잡힘 확인 · 다시 잡기 순서도 여기 있다.

- 팔은 넘겨받은 팔 (JobArm · SO101Arm 모양) 의 move_joints 로만 움직인다.
  모든 이동은 한 걸음짜리 motion.execute 라서 걸음마다 위험 검사 · step_guard 가 돈다.
- 이동 · 사진 · 계산 사이마다 작업 취소 · 팔 정지를 본다. 켜져 있으면 다음 이동 없이 ESTOP.
- 정지를 풀지 않는다 (release_stop 금지). 다시 시작은 사람이 한다.
- 비전 계산은 app/vision/wrist_align.py (compare_ref · is_held) 를 고치지 않고 쓴다.
- 정답 세트 · 칸 배치 맞추기 · 손목 마스크 · 살색 비율은 app/vision/wrist_ref.py 몫이다.
  여기서는 함수로 받는다 (pick_ref · segment · hand_frac). ref_pick 은 wrist_ref 결과를
  pick_ref 가 돌려줄 값으로 바꾼다.
- 집기 (5단계) 도 함수로 받는다 (grasp). Skill 이 고친 ObjectInfo 로 지금 계획기를 돌려
  "A 위로 들기" 까지 실행하고 GraspRun 을 돌려준다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from app.core.types import ObjectInfo
from app.skills import motion
from app.vision import wrist_align as wa
from app.vision import wrist_ref as wr

MAX_RETRIES = 2  # Skill 안 재시도 (Q3 가). 시도는 최대 1 + 2 = 3번
HOLD_CODES = frozenset({"ESTOP", "STATE_INVALID", "TIMEOUT"})  # interfaces 8장: 멈추고 사람 확인


@dataclass(frozen=True)
class AlignConfig:
    """맞추기 숫자. 실물 시험 전 제안 값이다 (문서 2절 · 5절)."""

    stop_mm: float = 1.0  # 남은 양 멈춤 기준 (spike 값, R0 로 정함. 앱 값은 wrist_pick.APP_ALIGN)
    stop_yaw_deg: float = 1.0  # 남은 돌림 기준 (제안 1°, R0 로 정함)
    max_fixes: int = 4  # 한 시도에서 고쳐 옮기는 최대 횟수
    max_step_mm: float = 15.0  # 한 번에 이보다 어긋나면 TOO_FAR (compare_ref)
    max_total_mm: float = 20.0  # 고친 양 합: 위 카메라 값 기준, 모든 시도를 통틀어 (리뷰 ⑥)
    max_step_yaw_deg: float = 10.0  # 한 번에 돌릴 수 있는 양
    max_total_yaw_deg: float = 15.0  # 돌린 양 합: 고친 양 합과 같은 방식으로 셈
    fix_yaw: bool = True  # Q5 나. 끄면 위치만 고친다 (k_yaw 확인 시험에서 떨어질 때)
    # compare_ref 는 IoU 하한이 없다 → 이보다 낮게 겹치면 결과를 쓰지 않는다.
    # [확인 필요] 기본값. 12/07 실물 시험 2 의 IoU 는 0.87~0.94 였다.
    min_iou: float = 0.8
    # 손목 사진 살색 비율이 이보다 크면 손이 보임으로 멈춤 (spike HAND_MAX).
    # None = 멈추지 않고 기록만 (12/16 사용자: 정지는 Pico 가 맡음)
    hand_max: float | None = 0.02
    timeout_s: float | None = 30.0  # 맞추기 전체 (집기 실행 시간은 빼고 셈). None = 상한 없음
    # 첫 시도는 손목 카메라 없이 위 · 측면 카메라 값으로 바로 집고, 못 잡았을 때만 손목으로 고친다
    # (12/16 사용자 결정. 잡힘은 held_by 로 판정 — 앱은 집게 부하)
    plain_first: bool = False
    # 멈추고 사람을 부르는 대신 (HOLD) 그 조각 실패 (GRASP_FAILED) 로 끝낸다 — 조립은 그 조각만
    # 미루고 계속한다 (12/16 사용자). ■ 정지 · 작업 취소 (ESTOP) 만 그대로
    keep_going: bool = False
    settle_wait_s: float = 0.5  # 이동이 끝나고 첫 관절 읽기까지
    settle_poll_s: float = 0.1  # 관절 읽기 간격
    settle_tol_deg: float = 0.3  # settle_window_s 앞 값과 차이가 모든 관절 이 안이면 멈춤
    settle_max_s: float = 1.5  # 이 안에 안 멈추면 마지막 값을 쓰고 기록
    # 이만큼 떨어진 두 값을 비교한다. 서보에 I 항을 넣으면 (devices.yaml pid) 작은 이동 뒤 1초쯤
    # 천천히 더 간다 (12/15 측정: 최대 1°/s) — 0.1초 간격 비교로는 멈춘 것처럼 보인다
    settle_window_s: float = 0.1
    frame_wait_s: float = 1.0  # [확인 필요] 멈춘 뒤 사진을 기다리는 최대 시간
    frame_poll_s: float = 0.03  # [확인 필요] 사진 다시 보기 간격
    max_retries: int = MAX_RETRIES
    gripper_settle_s: float = 0.6  # 집게 열기를 기다리는 시간 (motion.execute settle_s)
    floor_below_mm: float = 5.0  # 보는 자세끼리 옮길 때 보는 높이 − 이만큼 아래로 안 감
    # 손목을 돌릴 때 실제 회전 중심이 계산 손끝에서 벗어난 만큼 (매트 mm, 정답 사진 방향 기준).
    # 조각이 θ 돌아 있으면 보는 자리가 (R(θ) − I) d 만큼 어긋난다 → 미리 더해 간다.
    # 팔마다 spikes/wrist_view_error.py 로 잰다 (wrist_pick.VIEW_ROT_OFFSET_MM). (0, 0) = 예전
    rot_offset_mm: tuple[float, float] = (0.0, 0.0)
    # 잡힘 판정. "photo" = 집게 (다 안 닫힘) + 손목 사진 잡힘 네모 둘 다 (12/07 Q2 가).
    # "grip" = 집게가 다 안 닫힘 + 든 뒤 집게 부하가 한 번이라도 held_load_pct 이상 (12/15 사용자
    # 결정: 네모가 T 막대 끝 등 약한 자리라 쥐었는데 안 잡힘으로 보고 놓음. 하루 기록에서 쥠은 위치
    # 8~20% · 부하 중간 8~20%, 빈 집게는 부하 3% 이하). 사진 네모 결과는 기록만 남긴다.
    held_by: str = "photo"
    held_load_pct: float = 5.0
    held_load_reads: int = 5  # 부하를 읽어 보는 횟수 (settle_poll_s 간격)


@dataclass(frozen=True)
class RefPick:
    """2단계 결과: (팔, 조각, 자세) 정답 세트와, 위 카메라 칸 배치에 맞춘 돌림 θ · 옮김 t.

    정답 조각 자리 p 는 지금 R(θ) p + t 에 있다고 본다 (spike match_footprint 와 같은 뜻).
    """

    ref: wa.WristRef
    g_ref_xy: tuple[float, float]  # 정답 사진 때 실제 집게 끝 (매트 x, y)
    view_z: float  # 정답 사진 때 손끝 높이 = 보는 높이 (mm)
    view_yaw: float  # 정답 사진 때 방향 (solve 에 그대로 넘기는 값, °)
    theta_deg: float
    t_xy: tuple[float, float]
    yaw_checked: bool = False  # 이 (팔, 층 높이) 의 k_yaw 확인 시험을 통과했나 (Q5 나)
    # 정답 사진 때 손목 돌림 관절 (명령값, °). 있으면 보는 자세는 이 값 + θ 쪽 해를 고른다 — IK 는
    # 집게 방향을 180° 같은 것으로 봐서 θ 가 90° 가까우면 카메라가 반대로 도는 해를 골랐다 (12/15
    # 팔 2 V 를 90° 돌려 놓자 사진이 180° 뒤집혀 50mm 어긋남).
    # None = 예전처럼 지금 자세에 가까운 해.
    view_roll: float | None = None


ROLL_TOL_DEG = 45.0  # 보는 자세 손목 돌림이 (정답 + θ) 에서 이보다 벌어지면 그 해는 쓰지 않음


@dataclass(frozen=True)
class RefMismatch:
    """2단계: 세트는 있지만 위 카메라 칸 배치와 MATCH_RMS_MM 넘게 다름.

    위 카메라가 본 자세 · 방향이 틀렸을 수 있으므로 지금 방식으로 집지 않고 HOLD 한다
    (세트 없음 → SKIPPED 와 다름, 12/07 리뷰 ⑤).
    """

    reason: str


def ref_pick(
    rs: wr.RefSet,
    piece: str,
    posture: int,
    foot_now: np.ndarray,
    yaw_checked: bool = False,
) -> RefPick | RefMismatch | str:
    """정답 세트 + 위 카메라 조각 (조각 · 바닥 자세 번호 · 칸 가운데) → 2단계 결과.

    - 조각이나 바닥 자세가 세트와 다름 → 그 자세의 세트가 없는 것 (글, SKIPPED)
    - 칸 배치 차이 > MATCH_RMS_MM → RefMismatch (HOLD)
    - 맞음 → RefPick (θ, t)
    foot_now: wrist_ref.cell_centers(자세 칸, World State 방향, 무게중심).
    """
    if piece != rs.piece or int(posture) != rs.posture:
        return f"정답 세트 없음 ({piece} 자세 {int(posture)}, 세트는 {rs.piece} 자세 {rs.posture})"
    theta, t, rms = wr.match_ref(rs, piece, posture, foot_now)
    if not rms <= wr.MATCH_RMS_MM:
        return RefMismatch(f"칸 배치 차이 {rms:.1f}mm > {wr.MATCH_RMS_MM:.0f}mm — 위 카메라 확인")
    return RefPick(
        rs.ref,
        (float(rs.g_ref[0]), float(rs.g_ref[1])),
        float(rs.view_z),
        float(rs.view_yaw),
        float(theta),
        (float(t[0]), float(t[1])),
        yaw_checked,
        None if rs.view_seed is None else float(rs.view_seed[4]),
    )


@dataclass(frozen=True)
class GraspRun:
    """Skill 이 고친 자리로 집어 든 결과 ("A 위로 들기" 까지).

    status: "LIFTED" (집게로 쥐고 들었음) | "MISSED" (집게가 다 닫힘) | "ESTOP" |
        "OUT_OF_REACH" (계획 못 풂) | 그 밖 (실패, STATE_INVALID 로 봄).
    up_joints: 집는 자리 바로 위 자세 (관절 5개).
        다시 잡을 때 집게를 연 뒤 여기로 수직으로 올라간다.
    MISSED 뒤 팔에 정지가 걸려 있으면 다시 잡지 않는다 (ESTOP).
    grasp 는 motion.execute(..., stop_on_missed=False) 로 실행한다. 그래야 MISSED 에 팔이 서지 않고,
    그 걸음 뒤 (들기 · 옮기기) 는 보내지 않는다 (문서 Q3, 12/07 리뷰 ②).
    """

    status: str
    up_joints: tuple[float, ...] | None = None
    message: str = ""


@dataclass
class AlignResult:
    status: str  # "SUCCESS" | "SKIPPED" (세트 없음 → 지금 방식) | "FAILED" | "HOLD"
    code: str | None  # 실패 코드 (interfaces 8장)
    obj_corrected: ObjectInfo | None  # 고친 조각 자리. SKIPPED 면 받은 그대로
    steps: list[dict]  # 손목 사진마다 기록
    attempts: int = 0
    retries: int = 0
    wrist_aligned: bool = True
    reason: str = ""
    failures: list[str] = field(default_factory=list)  # 실패한 시도마다 이유

    def observations(self) -> dict:
        """SkillResult.observations 에 넣을 값."""
        return {
            "wrist_aligned": self.wrist_aligned,
            "attempts": self.attempts,
            "retries": self.retries,
            "attempt_failures": list(self.failures),
            **({"wrist_reason": self.reason} if self.reason else {}),
        }


class _Halt(Exception):
    """맞추기를 여기서 끝낸다 (실패 코드 · 이유)."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code, self.reason = code, reason


@dataclass
class _Track:
    """지금 믿는 조각 자세 (θ, t) 와 그 시작점."""

    rp: RefPick
    obj: ObjectInfo
    p_ref: np.ndarray  # 위 카메라 조각 가운데를 정답 기준으로 옮긴 자리
    # 합을 세는 기준 = 위 카메라 값. 시도가 바뀌어도 그대로, 위 카메라로 다시 보면 새 값 (리뷰 ⑥)
    theta0: float  # 위 카메라 값의 θ
    first_xy: np.ndarray  # 위 카메라 값으로 정한 첫 보는 자리 (집게 끝 매트 x, y)
    theta: float
    t: np.ndarray
    sag: np.ndarray = field(default_factory=lambda: np.zeros(2))  # 가려던 곳 − 실제 손끝 (x, y)


def rot(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array([[c, -s], [s, c]])


def wrap180(deg: float) -> float:
    return (deg + 180.0) % 360.0 - 180.0


def status_of(code: str) -> str:
    return "HOLD" if code in HOLD_CODES else "FAILED"


class WristAligner:
    """팔 하나의 손목 맞추기 · 잡힘 확인 · 다시 잡기.

    arm: JobArm · SO101Arm 모양 (read_joints · move_joints · read_motors · stop · stopped).
    setup: pick_place.ArmSetup 모양 (open_pct · close_pct · area · speed_pct).
    solve · tip: motion.Solver · 관절 → 손끝 매트 좌표 (pick_place.Kinematics).
    cams · cam_name: snapshot(name) → (사진, 찍힌 시각) 모양 (app.hw.wrist_camera).
        한방 v2 hub 는 HubWristCameras 로 감싸서 넘긴다 (hub.frame 은 (rgb, depth) 를 준다).
    segment(사진) → 조각 마스크 (없으면 None). hand_frac(사진) → 살색 비율 (0~1).
    pick_ref(arm_id, obj) → RefPick, 세트를 못 쓰는 이유 (글) → SKIPPED,
        RefMismatch (칸 배치 차이 > 6mm) → STATE_INVALID. ref_pick 이 만들어 준다.
    held_calib: 잡힘 확인 네모 · 문턱 (wrist_held.yaml). None 이거나 네모 (held_box_px) 가 없으면
        맞추기까지만 하고 집기 전에 STATE_INVALID.
        네모 없이는 손목 사진이 늘 "안 잡힘" 이라 매번 3번 집게 된다 (리뷰 ①).
        grasp=None (맞추기만, R0) 은 네모 없이 돈다.
    pick_problem(obj) → 집을 수 없는 이유 (팔 2 칸별 값 · S7 등) 또는 "".
        출발 전 (위 카메라 자리) 과 집기 전 (고친 자리) 에 본다.
    relocate() → 위 카메라로 다시 본 조각 (놓친 뒤 손목 사진에 조각이 없을 때 한 번).
    danger() → 모터 위험 이유 또는 "" (motion.danger_check).
    cancelled() → 작업 취소인가 (hub cancel).
    """

    def __init__(
        self,
        arm,
        arm_id: str,
        *,
        setup,
        solve: motion.Solver,
        tip: Callable[[Sequence[float]], np.ndarray],
        cams,
        cam_name: str,
        segment: Callable[[np.ndarray], np.ndarray | None],
        hand_frac: Callable[[np.ndarray], float],
        pick_ref: Callable[[str, ObjectInfo], RefPick | str],
        held_calib: wa.WristCalib | None = None,
        pick_problem: Callable[[ObjectInfo], str] | None = None,
        relocate: Callable[[], ObjectInfo | None] | None = None,
        danger: Callable[[], str] | None = None,
        cancelled: Callable[[], bool] | None = None,
        config: AlignConfig | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        photo_dir: Path | None = None,
    ):
        # photo_dir: 주면 맞추기가 멈출 때 마지막 손목 사진 · 마스크 · 이유를 남긴다 (12/15 IoU 0.72
        # 로 멈췄는데 사진이 없어 원인을 못 봄). 남기다 실패해도 맞추기 결과는 그대로.
        self.photo_dir = photo_dir
        self._last_photo: tuple | None = None
        self.arm = arm
        self.arm_id = arm_id
        self.setup = setup
        self.solve = solve
        self.tip = tip
        self.cams = cams
        self.cam_name = cam_name
        self.segment = segment
        self.hand_frac = hand_frac
        self.pick_ref = pick_ref
        self.held_calib = held_calib
        self.pick_problem = pick_problem
        self.relocate = relocate
        # 모터 부하 · 온도 검사는 늘 켠다. 따로 안 주면 이 팔의 danger_check (12/07 Codex)
        self.danger = danger if danger is not None else motion.danger_check(arm)
        self.cancelled = cancelled
        self.config = config or AlignConfig()
        self.clock = clock
        self.sleep = sleep
        self._reset()

    # ---------------- 밖에서 부르는 것 ----------------
    def run(
        self,
        obj: ObjectInfo,
        grasp: Callable[[ObjectInfo], GraspRun] | None = None,
        retry_budget: int = MAX_RETRIES,
        approach: Callable[[], tuple[str, str] | None] | None = None,
    ) -> AlignResult:
        """맞추기 → (grasp 가 있으면) 집기 · 잡힘 확인 · 다시 잡기.

        grasp=None: 맞추기만 한다 (실물 R0). 성공하면 팔은 보는 자세에 있다.
        grasp 가 있으면 SUCCESS 는 "집게와 손목 사진 둘 다 잡힘" 이다.
        이때 팔은 쥔 채 A 위에 있다.
        retry_budget: 남은 재시도 예산. 시도는 최대 1 + min(max_retries, retry_budget) 번.
        approach: 출발 전 검사를 지난 뒤, 첫 보는 자세로 가기 전에 부른다. Skill 이 확인한 길로
            조각 위까지 데려온다 (대기 자리는 확인 범위 밖). 못 가면 (실패 코드, 이유).
        SKIPPED 는 팔을 움직이기 전에만 나온다. 정답 세트가 없거나 손목이 볼 수 없는 자리
        (보는 자세가 범위 밖 · IK 못 풂) 면 지금 방식으로 집는다 (12/08 사용자 결정).
        """
        self._reset()
        try:
            return self._run(obj, grasp, retry_budget, approach)
        except _Halt as h:
            self._keep_photo(obj, h)
            if self.config.keep_going and h.code != "ESTOP":
                # 팔을 세우지 않는다 — 부르는 쪽이 빈 집게로 대기 자리로 데려가고 조각을 미룬다
                why = h.reason if h.code == "GRASP_FAILED" else f"{h.code}: {h.reason}"
                return self._result("FAILED", "GRASP_FAILED", None, why)
            if h.code == "TIMEOUT":
                self._stop_arm()  # 맞추기가 너무 오래 걸림 → 팔 세움
            # 정지 · 작업 취소 · 손으로 끝난 시도는 재시도로 세지 않는다 (설계 Q3 1))
            cut = h.code in ("ESTOP", "ARM_CONFLICT")
            return self._result(status_of(h.code), h.code, None, h.reason, cut=cut)
        except Exception as e:
            # 예상 못 한 예외도 사진 · 기록 · Traceback 을 남기고 그대로 던진다 (12/15 팔 2 L
            # 맞추기 중 이유 모를 STATE_INVALID — 부르는 쪽이 팔을 세우는 동작은 그대로)
            import traceback

            self._steps.append({"attempt": self._attempt, "traceback": traceback.format_exc()})
            self._keep_photo(obj, _Halt("ERROR", f"{type(e).__name__}: {e}"))
            raise

    def _keep_photo(self, obj: ObjectInfo, h: _Halt) -> Path | None:
        """멈춘 시도의 마지막 손목 사진 (원본 · 마스크 테두리) 과 이유 · 기록을 남긴다."""
        if self.photo_dir is None or self._last_photo is None:
            return None
        try:
            import json

            import cv2

            img, mask = self._last_photo
            folder = Path(self.photo_dir)
            folder.mkdir(parents=True, exist_ok=True)
            stem = f"{time.strftime('%Y%m%d_%H%M%S')}_{self.arm_id}_{obj.cls}_{h.code}"
            arr = np.asarray(img)
            if arr.ndim == 2:  # 흑백 · 마스크 모양 사진 (시험의 가짜 카메라)
                arr = np.repeat(
                    (arr.astype(np.uint8) * (255 if arr.dtype == bool else 1))[..., None], 3, -1
                )
            bgr = np.ascontiguousarray(arr[:, :, ::-1])
            cv2.imencode(".png", bgr)[1].tofile(str(folder / f"{stem}.png"))
            if mask is not None:
                cs, _ = cv2.findContours(
                    np.asarray(mask, np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                over = bgr.copy()
                cv2.drawContours(over, cs, -1, (0, 0, 255), 2)
                cv2.imencode(".png", over)[1].tofile(str(folder / f"{stem}_mask.png"))
            info = {
                "arm": self.arm_id,
                "piece": obj.cls,
                "pose_mm": [float(v) for v in obj.pose_mm],
                "yaw_deg": obj.yaw_deg,
                "code": h.code,
                "reason": h.reason,
                "steps": self._steps,
            }
            (folder / f"{stem}.json").write_text(
                json.dumps(info, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
            )
            return folder / f"{stem}.png"
        except Exception:  # 기록은 덤 — 맞추기 결과를 바꾸지 않는다
            return None

    # ---------------- 흐름 ----------------
    def _reset(self) -> None:
        self._cls = ""
        self._last_photo = None
        self._steps: list[dict] = []
        self._failures: list[str] = []
        self._attempt = 0
        self._used_s = 0.0
        self._seg_t0 = self.clock()
        self._view_xy: np.ndarray | None = None  # 마지막 보는 자세에서 가려던 x, y (처짐 재기)
        self._move_timeout = ""  # 움직이는 중 시간 초과 이유
        self._may_relocate = False
        self._relocated = False

    def _run(self, obj, grasp, retry_budget, approach) -> AlignResult:
        self._cls = obj.cls  # 손 비율 기록용
        self._check()
        if obj.yaw_deg is None:
            raise _Halt("GRASP_FAILED", "조각 방향을 모름")
        track = self._start(obj)
        if isinstance(track, str):  # 세트 없음 · 칸 배치 다름 → 지금 방식으로 집게 알림
            return self._result("SKIPPED", None, obj, track, aligned=False)
        tries = 1
        if grasp is not None:
            tries += max(0, min(int(self.config.max_retries), int(retry_budget)))
        if approach is not None:
            self._approach(approach)
        after_miss = False
        if grasp is not None and self.config.plain_first:
            self._held_box_check()
            # 첫 시도: 손목 사진 없이 위 · 측면 카메라 값 그대로 집는다 (12/16 사용자)
            self._attempt += 1
            self._steps.append({"attempt": self._attempt, "plain": True})
            why, up = self._grasp_once(grasp, obj)
            if not why:
                return self._result("SUCCESS", None, obj, aligned=False)
            self._failures.append(f"시도 {self._attempt} (손목 안 봄): {why}")
            self._retreat(track, up)  # 집게 열고 올라가 보는 자세로 → 손목으로 고친다
            if self._attempt >= tries:
                raise _Halt("GRASP_FAILED", f"{self._attempt}번 시도에 못 잡음 — {why}")
            after_miss = True
        else:
            self._goto_view(track, first=True)
        while True:
            self._attempt += 1
            self._may_relocate = after_miss and not self._relocated
            track, why = self._align(track)
            up = None
            grasped = False
            if not why:
                obj_c = self._corrected(track)
                if grasp is None:
                    return self._result("SUCCESS", None, obj_c)
                self._held_box_check()
                self._problem(obj_c, "고친 자리")
                why, up = self._grasp_once(grasp, obj_c)
                if not why:
                    return self._result("SUCCESS", None, obj_c)
                grasped = True
            self._failures.append(f"시도 {self._attempt}: {why}")
            if grasped:
                self._retreat(track, up)  # 집게 열고 보는 자세로 (마지막 시도도)
            if self._attempt >= tries:
                raise _Halt("GRASP_FAILED", f"{self._attempt}번 시도에 못 잡음 — {why}")
            after_miss = grasped

    def _held_box_check(self) -> None:
        no_box = self.held_calib is None or self.held_calib.held_box_px is None
        if self.config.held_by == "photo" and no_box:
            # 잡힘 확인을 못 하니 집지 않음 (리뷰 ①, 네모 없는 보정값도 · 12/07 Codex)
            raise _Halt("STATE_INVALID", f"{self.arm_id} 잡힘 네모 없음 (wrist_held.yaml)")

    def _start(self, obj: ObjectInfo) -> _Track | str:
        """1 · 2 · 3단계: 위 카메라 자세 → 정답 세트 · (θ, t) → 첫 보는 자리 (출발 전 검사)."""
        rp = self.pick_ref(self.arm_id, obj)
        if isinstance(rp, RefMismatch):  # 위 카메라 값을 믿을 수 없음 → 집지 않음 (리뷰 ⑤)
            raise _Halt("STATE_INVALID", rp.reason)
        if isinstance(rp, str):
            return rp
        self._problem(obj, "위 카메라 자리")
        th0 = float(rp.theta_deg)
        t0 = np.asarray(rp.t_xy, float)
        p_ref = rot(-th0) @ (np.asarray(obj.pose_mm[:2], float) - t0)
        first = rot(th0) @ np.asarray(rp.g_ref_xy, float) + t0
        track = _Track(rp, obj, p_ref, th0, first, th0, t0.copy())
        try:
            self._view_pose(track)  # 범위 · IK 를 움직이기 전에 본다
        except _Halt as h:
            if h.code != "OUT_OF_REACH":
                raise
            return h.reason  # 손목이 볼 수 없는 자리 → 위 카메라 값으로 (12/08)
        return track

    def _align(self, track: _Track) -> tuple[_Track, str]:
        """4단계: 사진 → 고칠 양 → 고친 보는 자세.

        끝나면 (track, ""), 기준 밖이면 (track, 이유).
        """
        cfg = self.config
        fixes = 0
        while True:
            self._check()
            mask, q = self._photo(track)
            try:
                off = wa.compare_ref(track.rp.ref, mask, cfg.max_step_mm)
                cleaned = False
                if off.status == "OK" and not off.iou >= cfg.min_iou and self._last_photo:
                    # 덜 겹치면 흰 종이 · 반사가 섞였는지 색으로 빼고 한 번 더 (12/15 팔 1)
                    m2 = wr.clean_mask(self._last_photo[0], mask)
                    if m2 is not None:
                        off2 = wa.compare_ref(track.rp.ref, m2, cfg.max_step_mm)
                        if off2.status == "OK" and off2.iou > off.iou:
                            off, mask, cleaned = off2, m2, True
                            self._last_photo = (self._last_photo[0], m2)
            except np.linalg.LinAlgError as e:  # J 가 풀리지 않음 → 움직이지 않음
                raise _Halt("STATE_INVALID", f"손목 비교 계산 실패 ({e})") from e
            self._check()
            rec = {
                "attempt": self._attempt,
                "fix": fixes,
                "status": off.status,
                "iou": float(off.iou),
                "cleaned": cleaned,
                "joints_actual": [float(v) for v in q],
            }
            self._steps.append(rec)
            if off.status == "NOT_FOUND":
                if self._may_relocate:  # 놓친 뒤 조각이 밀림 → 위 카메라로 한 번 다시 봄
                    track = self._relocate_track()
                    fixes = 0
                    continue
                raise _Halt("STATE_INVALID", "손목 사진에 조각이 없음")
            if off.status == "TOO_FAR":
                raise _Halt(
                    "STATE_INVALID",
                    f"한 번에 {cfg.max_step_mm:.0f}mm 넘게 어긋남 — 위 카메라 보정 확인",
                )
            if off.status != "OK":
                raise _Halt("STATE_INVALID", f"손목 비교 결과 {off.status}")
            if not off.iou >= cfg.min_iou:
                raise _Halt("STATE_INVALID", f"정답과 겹침 IoU {off.iou:.2f} < {cfg.min_iou:.2f}")
            g_ref = np.asarray(track.rp.g_ref_xy, float)
            g_now = np.asarray(self.tip(q), float)[:2]  # 실제 관절로 (5절)
            corr = rot(track.theta) @ np.array([off.dx_mm, off.dy_mm], float)
            target = g_now + corr
            yaw_on = cfg.fix_yaw and track.rp.yaw_checked
            dyaw = float(off.dyaw_deg) if yaw_on else 0.0
            if abs(dyaw) > cfg.max_step_yaw_deg:
                raise _Halt("STATE_INVALID", f"한 번에 {dyaw:.1f}° 돌려야 함 — 돌리지 않음")
            theta = track.theta + dyaw
            if abs(theta - track.theta0) > cfg.max_total_yaw_deg:
                raise _Halt(
                    "STATE_INVALID",
                    f"돌린 양 합 {theta - track.theta0:.1f}° > {cfg.max_total_yaw_deg:.0f}°",
                )
            dist = math.hypot(off.dx_mm, off.dy_mm)
            done = dist <= cfg.stop_mm and abs(dyaw) <= cfg.stop_yaw_deg
            # 보는 자리에는 회전 중심 보정 (R(θ) − I) d 가 이미 들어 있다 (_view_pose). 지금 집게 끝
            # (g_now) 에도 그 보정이 들어 있으므로, 조각 쪽 값 t 와 합에서는 빼야 한다.
            # 안 빼면 고칠 때마다 한 번 더 더해져 남은 거리가 |(R − I) d| 에서 멈추고
            # 합도 그만큼 부푼다 (12/16 팔 2 T · V · Z)
            shift = (rot(theta) - np.eye(2)) @ np.asarray(cfg.rot_offset_mm, float)
            t_new = target - rot(theta) @ g_ref - shift
            total = float(np.hypot(*(target - shift - track.first_xy)))
            rec.update(
                corr_mm=[float(v) for v in corr],
                dist_mm=dist,
                dyaw_deg=dyaw,
                grip_now=[float(v) for v in g_now],
                theta_deg=theta,
                t=[float(v) for v in t_new],
                total_mm=total,
                done=done,
            )
            # 합 상한은 멈춤 판단보다 먼저 본다.
            # 다 맞았어도 합이 넘은 자리로는 집지 않는다 (12/07 Codex)
            if total > cfg.max_total_mm:
                raise _Halt("STATE_INVALID", f"고친 양 합 {total:.1f}mm > {cfg.max_total_mm:.0f}mm")
            if not done and fixes >= cfg.max_fixes:
                # 보내지 않은 고침은 track 에 넣지 않는다. 넣으면 다음 시도가 같은 양을 또 더한다
                return track, f"{cfg.max_fixes}번 고쳐도 기준 밖 (남은 {dist:.1f}mm)"
            track.theta, track.t = theta, t_new
            if done:
                return track, ""
            self._goto_view(track, first=False)
            fixes += 1

    def _relocate_track(self) -> _Track:
        self._may_relocate = False
        self._relocated = True
        obj = None if self.relocate is None else self.relocate()
        if obj is None or obj.yaw_deg is None:
            raise _Halt("STATE_INVALID", "놓친 뒤 조각을 다시 못 찾음")
        track = self._start(obj)
        if isinstance(track, str):
            raise _Halt("STATE_INVALID", f"다시 본 조각: {track}")
        self._goto_view(track, first=False)
        return track

    def _approach(self, approach) -> None:
        self._check()
        self._used_s += self.clock() - self._seg_t0  # 다가가는 시간은 맞추기 시간에 넣지 않음
        try:
            bad = approach()
        finally:
            self._seg_t0 = self.clock()
        self._check()
        if bad:
            raise _Halt(*bad)

    def _grasp_once(self, grasp, obj_c: ObjectInfo) -> tuple[str, tuple | None]:
        """5 · 6단계: 집어 들기 → 잡힘 확인. 잡히면 "".

        집게와 손목 사진 둘 다 잡힘이어야 잡힘이다 (Q2 가).
        """
        self._check()  # 넘기기 바로 전에 정지 · 취소를 한 번 더 본다 (12/07 Codex)
        self._used_s += self.clock() - self._seg_t0  # 집기 시간은 맞추기 시간에 넣지 않음
        try:
            g = grasp(obj_c)
        finally:
            self._seg_t0 = self.clock()
        self._view_xy = None
        self._check()
        if g.status == "ESTOP":
            raise _Halt("ESTOP", g.message or "집는 중 정지")
        if g.status == "OUT_OF_REACH":
            raise _Halt("OUT_OF_REACH", g.message or "고친 자리로 계획을 못 풂")
        if g.status == "MISSED":
            return "집게가 다 닫힘 (MISSED)", g.up_joints
        if g.status != "LIFTED":
            raise _Halt("STATE_INVALID", g.message or f"집기 결과 {g.status}")
        _, t_set = self._settle()
        self._check()
        img = self._fresh(t_set)
        mask = None
        if img is None:
            if self.config.held_by != "grip":  # 카메라 문제를 재시도로 덮지 않음 (Q2 가)
                raise _Halt("STATE_INVALID", "들어 올린 뒤 손목 사진 없음")
            # 부하로 판정 — 사진은 기록용이라 없어도 계속한다 (12/16)
            self._steps.append({"attempt": self._attempt, "held_photo": "없음"})
        else:
            self._last_photo = (img, None)
            self._hand(img, "held")
            mask = self.segment(img)
            self._last_photo = (img, mask)
        self._check()
        has_box = self.held_calib is not None and self.held_calib.held_box_px is not None
        photo = bool(has_box and mask is not None and wa.is_held(mask, self.held_calib))
        frac = None
        if mask is not None and has_box:
            x0, y0, x1, y1 = self.held_calib.held_box_px
            box = np.asarray(mask, bool)[y0:y1, x0:x1]
            frac = float(box.mean()) if box.size else None
        rec = {"attempt": self._attempt, "held_photo": photo, "held_frac": frac}
        if self.config.held_by == "grip":
            load = self._grip_load()
            seen = load is not None and load >= self.config.held_load_pct
            rec.update(held_by="grip", grip_load_max=load)
            why = f"집게 부하 {load}% < {self.config.held_load_pct:.0f}% (안 잡힘)"
        else:
            seen = photo
            why = "손목 사진: 안 잡힘"
        self._steps.append(rec)
        if not seen or not photo:  # 안 잡힘 · 사진만 다른 경우 사진을 남긴다 (네모 다시 만들 때)
            self._keep_photo(obj_c, _Halt("NOT_HELD" if not seen else "PHOTO_DIFF", str(rec)))
        return ("" if seen else why), g.up_joints

    def _grip_load(self) -> float | None:
        """든 뒤 집게 부하 (%) 의 가장 큰 값 (held_load_reads 번 읽음). 못 읽으면 None."""
        read = getattr(self.arm, "read_motors", None)
        if read is None:
            return None
        best = None
        for i in range(max(1, int(self.config.held_load_reads))):
            if i:
                self.sleep(self.config.settle_poll_s)
            try:
                ms = read()
            except Exception:
                ms = None
            for m in ms or ():
                if getattr(m, "name", "") == "gripper" and m.load_pct is not None:
                    v = float(m.load_pct)
                    best = v if best is None else max(best, v)
            if best is not None and best >= self.config.held_load_pct:
                break
        return None if best is None else round(best, 1)

    def _retreat(self, track: _Track, up: Sequence[float] | None) -> None:
        """7단계: 집게를 열고 그 자리에서 수직으로 올라간 다음 옆으로 보는 자세로."""
        open_pct = float(self.setup.open_pct)
        q = self._read()
        here = np.asarray(self.tip(q), float)
        xy = (float(here[0]), float(here[1]))
        self._move("집게 열기 (다시 잡기)", q[:5], open_pct, kind="open", spot_xy=xy)
        floor = track.rp.view_z - self.config.floor_below_mm
        if up is None:
            if here[2] < floor:
                raise _Halt("STATE_INVALID", "수직으로 올라갈 자세(up_joints)가 없음")
        else:
            self._move("집는 자리 위로", up[:5], open_pct, spot_xy=xy)
            # 명령 높이가 아니라 처짐까지 든 실제 높이로 본다 (12/07 Codex 재검토)
            q_up, _ = self._settle()
            top = np.asarray(self.tip(q_up), float)
            if top[2] < floor:  # 두 층 조각 · 처짐: 보는 높이까지 수직으로 더 올라감
                yaw = wrap180(track.rp.view_yaw + track.theta)
                lift = self.solve(
                    float(top[0]), float(top[1]), track.rp.view_z, yaw, list(q_up[:5]), False
                )
                if lift is None:
                    raise _Halt("STATE_INVALID", "보는 높이로 수직으로 올라갈 자세를 못 풂")
                self._move("보는 높이로 (수직)", lift[:5], open_pct, spot_xy=xy)
                q_top, _ = self._settle()
                if float(np.asarray(self.tip(q_top), float)[2]) < floor:
                    raise _Halt("STATE_INVALID", "보는 높이까지 못 올라감 (처짐)")
        self._goto_view(track, first=False)

    # ---------------- 이동 ----------------
    def _view_pose(self, track: _Track) -> tuple[np.ndarray, float, list[float]]:
        """보는 자리 (명령 x, y) · 방향 · 관절 5개. 범위 밖 · IK 못 풂이면 OUT_OF_REACH."""
        rp = track.rp
        want = rot(track.theta) @ np.asarray(rp.g_ref_xy, float) + track.t
        d = np.asarray(self.config.rot_offset_mm, float)
        want = want + (rot(track.theta) - np.eye(2)) @ d  # 회전 중심 어긋남 (12/15 팔 2 약 18mm)
        # [확인 필요] 처짐 보정: 지난 이동의 (가려던 곳 − 실제) 손끝 차이를 더해 명령한다.
        # 목표는 실제 관절로 만들지만 (5절), 그 목표를 그대로 명령하면
        # 처짐이 일정할 때 다시 같은 만큼 처져 남은 양이 줄지 않는다.
        cmd = want + track.sag
        yaw = wrap180(rp.view_yaw + track.theta)
        area = self.setup.area
        for p in (want, cmd):
            if area is None or not motion.inside(area, float(p[0]), float(p[1])):
                raise _Halt("OUT_OF_REACH", f"보는 자리 ({p[0]:.0f}, {p[1]:.0f}) 가 확인한 범위 밖")
        q_now = self._read()
        seed = [float(v) for v in q_now[:5]]
        roll = None if rp.view_roll is None else rp.view_roll + track.theta
        if roll is not None:
            seed[4] = roll  # 카메라가 조각과 같이 도는 쪽 해 (180° 뒤집힌 해 말고)
        q = self.solve(float(cmd[0]), float(cmd[1]), rp.view_z, yaw, seed, False)
        if q is None:
            raise _Halt("OUT_OF_REACH", f"보는 자리 ({cmd[0]:.0f}, {cmd[1]:.0f}) IK 못 풂")
        if roll is not None and abs(float(q[4]) - roll) > ROLL_TOL_DEG:
            raise _Halt(
                "OUT_OF_REACH",
                f"보는 자세 손목이 {roll:.0f}° 쪽으로 못 돎 (해 {float(q[4]):.0f}°, 손목 범위 밖)",
            )
        return cmd, yaw, [float(v) for v in q[:5]]

    def _goto_view(self, track: _Track, first: bool) -> None:
        cmd, _, q = self._view_pose(track)
        floor = None if first else track.rp.view_z - self.config.floor_below_mm
        self._move("보는 자세", q, float(self.setup.open_pct), floor=floor)
        self._view_xy = np.asarray(cmd, float)

    def _move(
        self,
        name: str,
        q5: Sequence[float],
        grip: float,
        kind: str = "move",
        spot_xy: tuple[float, float] | None = None,
        floor: float | None = None,
    ) -> None:
        self._check()
        self._view_xy = None
        self._move_timeout = ""
        s = self.setup
        step = motion.Step(
            name,
            (*(float(v) for v in q5[:5]), float(grip)),
            kind,
            spot_xy=spot_xy,
            guard_floor_mm=floor,
        )
        r = motion.execute(
            self.arm,
            motion.Plan([step]),
            s.speed_pct,
            s.close_pct,
            s.open_pct,
            self._danger,
            settle_s=self.config.gripper_settle_s,
            guard=motion.step_guard(self.tip, s.area),
        )
        if r.status != "DONE":
            if self._move_timeout:  # 움직이는 중 시간 초과로 세움
                raise _Halt("TIMEOUT", f"{name}: {self._move_timeout}")
            code = "ESTOP" if r.status == "ESTOP" else "STATE_INVALID"
            raise _Halt(code, f"{name}: {r.status} {r.message}".strip())

    # ---------------- 사진 ----------------
    def _photo(self, track: _Track) -> tuple[np.ndarray | None, list[float]]:
        """멈출 때까지 기다림 → 실제 관절 → 그 뒤 찍힌 손목 사진 → 마스크 (5절)."""
        q, t_set = self._settle()
        # 처짐 = 가려던 곳(solve 에 넘긴 x, y) − 실제 손끝. 명령 관절의 손끝으로 재면 안 된다:
        # 팔 2 명령에는 처짐 상쇄값(hold_bias_deg)이 이미 들어 있어 두 번 보정된다 (12/08).
        if self._view_xy is not None:
            track.sag = self._view_xy - np.asarray(self.tip(q), float)[:2]
        self._check()
        img = self._fresh(t_set)
        if img is None:
            raise _Halt("STATE_INVALID", "멈춘 뒤 찍힌 손목 사진이 없음")
        self._last_photo = (img, None)  # 손 · 분할에서 멈춰도 사진은 남게
        self._hand(img)
        mask = self.segment(img)
        self._last_photo = (img, mask)
        self._check()
        return mask, q

    def _settle(self) -> tuple[list[float], float]:
        """move_joints 가 끝난 뒤 관절이 멈출 때까지 기다림 → (실제 관절, 멈춘 시각)."""
        cfg = self.config
        t0 = self.clock()
        self.sleep(cfg.settle_wait_s)
        hist = [(self.clock(), self._read())]
        while True:
            if self.clock() - t0 >= cfg.settle_max_s:
                self._steps.append({"attempt": self._attempt, "settle": "멈춤 확인 못 함"})
                return hist[-1][1], self.clock()
            self.sleep(cfg.settle_poll_s)
            now, cur = self.clock(), self._read()
            # settle_window_s 보다 앞선 값 중 가장 가까운 것과 비교 (천천히 가는 움직임도 잡게)
            old = [q for t, q in hist if now - t >= cfg.settle_window_s - 1e-9]
            hist.append((now, cur))
            if old and all(
                abs(float(a) - float(b)) <= cfg.settle_tol_deg
                for a, b in zip(cur, old[-1], strict=True)
            ):
                return cur, now

    def _fresh(self, after: float) -> np.ndarray | None:
        """after 보다 뒤에 찍힌 손목 사진 (이동 중 사진은 버림).

        frame_wait_s 안에 없으면 None.
        """
        cfg = self.config
        end = self.clock() + cfg.frame_wait_s
        while True:
            img, t = self.cams.snapshot(self.cam_name)
            if img is not None and t is not None and t > after:
                return img
            if self.clock() >= end:
                return None
            self._check()
            self.sleep(cfg.frame_poll_s)

    def _hand(self, img: np.ndarray, where: str = "view") -> None:
        frac = float(self.hand_frac(img))
        # 판정과 무관하게 매번 남긴다: 손 없는 때의 실제 값으로 문턱 여유를 본다 (12/16)
        self._steps.append(
            {"attempt": self._attempt, "hand_frac": round(frac, 5), "hand_where": where}
        )
        self._log_hand(frac, where)
        if self.config.hand_max is not None and frac > self.config.hand_max:
            raise _Halt("ARM_CONFLICT", f"손목 사진에 손이 보임 (살색 {frac:.1%})")

    def _log_hand(self, frac: float, where: str) -> None:
        """살색 비율을 photo_dir/hand_frac-날짜.jsonl 에 한 줄 (성공한 조립에서도 남는다).

        기록은 덤 — 실패해도 맞추기를 바꾸지 않는다.
        """
        if self.photo_dir is None:
            return
        try:
            import json

            folder = Path(self.photo_dir)
            folder.mkdir(parents=True, exist_ok=True)
            row = {
                "t": time.strftime("%H:%M:%S"),
                "arm": self.arm_id,
                "piece": self._cls,
                "attempt": self._attempt,
                "where": where,
                "frac": round(frac, 5),
                "limit": self.config.hand_max,
            }
            with (folder / f"hand_frac-{time.strftime('%Y%m%d')}.jsonl").open(
                "a", encoding="utf-8"
            ) as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            return

    # ---------------- 도우미 ----------------
    def _corrected(self, track: _Track) -> ObjectInfo:
        xy = rot(track.theta) @ track.p_ref + track.t
        o = track.obj
        assert o.yaw_deg is not None
        yaw = float(o.yaw_deg) + (track.theta - track.theta0)
        return replace(o, pose_mm=(float(xy[0]), float(xy[1]), float(o.pose_mm[2])), yaw_deg=yaw)

    def _problem(self, obj: ObjectInfo, where: str) -> None:
        if self.pick_problem is None:
            return
        bad = self.pick_problem(obj)
        if bad:
            raise _Halt("OUT_OF_REACH", f"{where}: {bad}")

    def _read(self) -> list[float]:
        q = self.arm.read_joints()
        if q is None:
            raise _Halt("STATE_INVALID", "관절 읽기 실패")
        return [float(v) for v in q]

    def _halted(self) -> bool:
        if bool(getattr(self.arm, "stopped", False)):
            return True
        return self.cancelled is not None and bool(self.cancelled())

    def _check(self) -> None:
        """이동 · 사진 · 계산 사이마다: 정지 · 취소 → ESTOP, 너무 오래 → TIMEOUT."""
        if self._halted():
            raise _Halt("ESTOP", "정지 · 작업 취소")
        over = self._overtime()
        if over:
            raise _Halt("TIMEOUT", over)

    def _overtime(self) -> str:
        if self.config.timeout_s is None:
            return ""
        used = self._used_s + self.clock() - self._seg_t0
        if used > self.config.timeout_s:
            return f"맞추기 {used:.0f}초 > {self.config.timeout_s:.0f}초"
        return ""

    def _danger(self) -> str:
        """움직이는 동안 (motion.execute): 정지 · 취소 · 시간 초과 · 모터 위험이면 이유."""
        if self._halted():
            return "정지 · 작업 취소"
        over = self._overtime()  # 이동 중에도 시간 제한을 본다 (12/07 Codex 3차)
        if over:
            self._move_timeout = over
            return over
        return self.danger()

    def _stop_arm(self) -> None:
        try:
            self.arm.stop()
        except Exception:  # 세우기가 실패해도 결과는 돌려준다
            pass

    def _result(
        self,
        status: str,
        code: str | None,
        obj_c: ObjectInfo | None,
        reason: str = "",
        aligned: bool = True,
        cut: bool = False,
    ) -> AlignResult:
        retries = max(0, self._attempt - 1 - (1 if cut and self._attempt > 1 else 0))
        return AlignResult(
            status,
            code,
            obj_c,
            list(self._steps),
            attempts=self._attempt,
            retries=retries,
            wrist_aligned=aligned,
            reason=reason,
            failures=list(self._failures),
        )
