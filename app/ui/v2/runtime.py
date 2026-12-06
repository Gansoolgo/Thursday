"""한방 v2 실행에 필요한 것을 만든다: 장치 모음 → 두뇌 → 화면 서버 (작업 2.1).

- 실장비: `Hub()` 가 config/devices.yaml · 이 PC 의 짝 맞추기를 읽는다.
- `--mock`: 가짜 팔 4 · 가짜 카메라로 돈다. 맥에서 화면을 개발 · 확인할 때 쓴다.
  v1 의 이름 · 짝 맞추기 파일은 읽지 않는다 (빈 임시 경로를 준다).
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path

from app.core import brain as br
from app.core.config_v2 import V2Config
from app.core.eventlog import EventLog
from app.core.recorder import Recorder
from app.hw import hub as hb
from app.hw import robot as rb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from app.hw.pico import MockPico, PicoMonitor

LOG_DIR = Path(__file__).resolve().parents[3] / "logs" / "hanbang2"  # .gitignore 의 logs/ 안
MOCK_CAMERAS = {"left": "usb:1", "right": "usb:2", "side": "usb:3", "top": "usb:4"}
# --mock 팔로워의 시작 자세 (관절 6개, 마지막은 집게 %). 관절이 모두 0° 이면 손끝이 매트 (16, 153)
# 높이 256mm 로 확인한 범위(app/skills/motion.CHECKED_AREA) 밖이라 Skill 이 OUT_OF_REACH 로 멈춘다.
# 팔 1: 확인 범위 가운데 (175, 317.5) 위 60mm 를 IK(app/skills/ik.mat_to_joints, 방향 0°)로 구한 값.
# 팔 2 는 확인 범위가 아직 없어 Skill 이 쓰지 않으므로 그대로 둔다.
MOCK_START_JOINTS = {"follower_1": [-42.6, 17.3, -13.6, 95.0, 56.1, 0.0]}
# --mock 팔로워의 집게는 닫으면 이 값(%)에서 멈춘다 — 늘 조각을 쥔 것처럼 (가짜 팔은 조각이 없어
# 끝까지 닫히면 Skill 이 GRASP_FAILED 로 본다). 닫기 5 · 열기 40 사이, 판정 여유 3 보다 넉넉히.
MOCK_GRIP_HOLD_PCT = 15.0


def mock_devices() -> dict:
    """가짜 장치 설정: 팔 4 (포트 이름만) · 카메라 4 (손짓 카메라는 설정값 gesture.camera)."""
    robots = {
        slot: {"port": f"MOCK-{slot}", "id": arm_id}
        for slot, (_, _, arm_id) in hb.ARM_SLOTS.items()
    }
    return {"robots": robots, "cameras": dict(MOCK_CAMERAS)}


def build_mock_hub(cfg: V2Config) -> hb.Hub:
    scratch = Path(tempfile.gettempdir()) / "hanbang-v2-mock"  # 없는 경로 = 이름 · 짝 없음
    return hb.Hub(
        arm_factory=lambda port, role, arm_id: MockSO101Arm(
            port,
            role,
            arm_id,
            joints=MOCK_START_JOINTS.get(arm_id) if role == "follower" else None,
            grip_hold_pct=MOCK_GRIP_HOLD_PCT if role == "follower" else None,
        ),
        cam_factory=lambda src: MockCamera(index=int(src.partition(":")[2] or 0)),
        find_ports=lambda: [rb.PortInfo(f"MOCK-{slot}", "가짜 포트") for slot in hb.ARM_SLOTS],
        devices=mock_devices(),
        gesture_source=cfg.gesture_camera,
        names_path=scratch / "names.yaml",
        pairs_path=scratch / "cam_pairs.yaml",
    )


def build_hub(cfg: V2Config, *, mock: bool) -> hb.Hub:
    if mock:
        return build_mock_hub(cfg)
    return hb.Hub(gesture_source=cfg.gesture_camera)


def build_brain(
    cfg: V2Config,
    hub: hb.Hub,
    *,
    log_dir: Path | None = LOG_DIR,
    record_dir: Path | None = None,
    voice: Callable | None = None,
    gesture: Callable | None = None,
    eyes: Callable | None = None,
    world: Callable | None = None,
) -> br.Brain:
    """두뇌. 부품은 실제(계획기 · Gate · Skill). World State 는 world 가 주는 작업대 보기 결과다.

    사건 기록은 log_dir/<날짜>.jsonl 에 덧붙고 (None 이면 메모리에만), 모터 온도는 장치 모음이
    잴 때마다 사건 기록으로 간다 (기록 · 그래프 탭). 연결하기 전에 불러야 팔 일꾼이 이 길을 쓴다.
    녹화 · 사진은 record_dir (기본 logs/hanbang2) 아래 recordings · photos 에 남는다.
    voice: (두뇌) → 귀 · 입 스레드(VoiceLoop). 주면 두뇌의 말하기가 그 입으로 간다.
    gesture: (두뇌) → 손짓 스레드(GestureLoop). 두뇌는 이 값을 스냅숏에 싣기만 한다.
    eyes: (두뇌) → 위 카메라 손 감지 스레드(EyesLoop). 두뇌의 eyes() 를 불러 안전 3 · 4 를 잇는다.
    world: (두뇌) → 작업대 보기(WorldLoop · SampleWorld, 작업 4.4). 없으면 World State 없음(None)
        → 로봇 명령은 "작업대 칸 상태를 아직 몰라요" 로 멈춘다.
    스레드는 화면 서버가 켜질 때 시작한다.
    """
    log = EventLog(log_dir=log_dir)
    if hub.on_temps is None:
        hub.on_temps = log.add_temps
    base = Path(record_dir) if record_dir is not None else LOG_DIR
    holder: dict = {}
    recorder = Recorder(
        hub,
        root=base / "recordings",
        photos_dir=base / "photos",
        fps=cfg.record_fps,
        max_minutes=cfg.record_max_minutes,
        min_free_gb=cfg.record_min_free_gb,
        world=lambda: holder["brain"].parts.world_state(),
        hands=lambda: list(holder["brain"].hands),
    )

    def world_state() -> dict | None:
        w = holder.get("world")
        return None if w is None else w.latest()

    brain = br.Brain(
        hub,
        br.default_parts(cfg, world_state=world_state),
        config=cfg,
        eventlog=log,
        recorder=recorder,
        speak=lambda text: holder["voice"].say(text) if holder.get("voice") else None,
    )
    holder["brain"] = brain
    if voice is not None:
        brain.voice = holder["voice"] = voice(brain)
    if gesture is not None:
        brain.gesture = gesture(brain)
    if eyes is not None:
        brain.eyes_loop = eyes(brain)
    if world is not None:
        brain.world_loop = holder["world"] = world(brain)
    return brain


def build_voice(cfg: V2Config, *, mock: bool) -> Callable:
    """귀 · 입 스레드를 만드는 함수 (두뇌를 받아 VoiceLoop 을 돌려준다).

    실장비: 노트북 마이크 · Whisper(app.ui.ai.transcribe) · Windows 한국어 음성.
    --mock: 마이크 없이 입만 (소리 대신 기록하는 가짜 말하기). 모델 · 마이크는 쓸 때 처음 불러온다.
    """
    from app.core.voice_loop import VoiceLoop
    from app.hw import speaker as spk

    def make(brain) -> VoiceLoop:
        kw = dict(
            wake_words=cfg.wake_words,
            answer_timeout_s=cfg.answer_timeout_s,
            threshold_dbfs=cfg.threshold_dbfs,
            mic_device=cfg.mic_device,
        )
        if mock:
            return VoiceLoop(brain, speaker=spk.make_speaker("mock"), **kw)

        from app.hw.microphone import open_microphone

        def transcribe(wav: bytes) -> dict:
            from app.ui import ai  # 모델은 처음 말을 알아들을 때 읽는다

            return ai.transcribe(wav)

        return VoiceLoop(
            brain,
            open_mic=open_microphone,
            transcribe=transcribe,
            speaker=spk.make_speaker(),
            **kw,
        )

    return make


def build_eyes(cfg: V2Config, hub: hb.Hub, *, mock: bool) -> Callable:
    """위 카메라 손 감지 스레드를 만드는 함수 (두뇌를 받아 EyesLoop 을 돌려준다, 작업 4.8).

    화면은 허브의 위 카메라("top")가 들고 있는 마지막 장, 모델은 app/vision 의 추론 백엔드 한 곳
    (손 모델 위치는 v1 과 같다). --mock: 모델 없이 손이 없는 것으로 알린다 (가짜 카메라 화면 기준).
    카메라 · 모델은 쓸 때 처음 불러온다.
    """
    from app.core.eyes_loop import EyesLoop

    def frame() -> tuple:
        rgb, _ = hub.frame("top")
        return rgb, (hub.frame_time("top") or None)

    def detect(rgb):
        from app.ui import ai
        from app.vision import backend

        path = ai.model_path("hand")
        if path is None:
            raise FileNotFoundError("hand_landmarker.task")
        return backend.hand_centers(path, rgb)

    def make(brain) -> EyesLoop:
        return EyesLoop(
            brain,
            frame=frame,
            detect=(lambda _rgb: []) if mock else detect,
            period_s=cfg.eyes_period_s,
            max_age_s=max(cfg.hand_fresh_s / 2, cfg.eyes_period_s * 2),
        )

    return make


def _top_frame(hub: hb.Hub) -> tuple:
    """위 카메라 마지막 화면과 그 화면을 받은 시각. 읽는 사이 새 화면이 오면 다시 읽는다."""
    for _ in range(3):
        t1 = hub.frame_time("top")
        rgb, _ = hub.frame("top")
        if t1 and rgb is not None and hub.frame_time("top") == t1:
            return rgb, t1
    return None, None


def world_extras(hub: hb.Hub, brain, H=None, calibrated: frozenset = frozenset()) -> dict:
    """World State 의 비전이 모르는 값 (interfaces 1장): 팔 상태 · 손 · 비상 정지.

    팔: 연결 안 됨 → DISCONNECTED, 정지 상태 → ESTOP, 작업 · 원격조작 중 → MOVING, 아니면 IDLE.
        보정은 config/robot_calibration.yaml 에 그 팔(보정 id)이 있으면 됨. 쥔 것은 모름(None).
    손: 두뇌의 마지막 손 감지(위 카메라 픽셀). H 로 작업대 mm 로 옮기고, 구역은 늘 robot 으로
        둔다 (어디인지 몰라도 안전한 쪽 — Skill 이 그 손 가까운 팔을 쓰지 않음).
    """
    import numpy as np

    from app.core.types import ARM_IDS

    robots = {a: {"state": "DISCONNECTED", "calibrated": False, "holding": None} for a in ARM_IDS}
    busy = hub.busy()
    for slot, (_, role, default_id) in hb.ARM_SLOTS.items():
        if role != "follower":
            continue
        a = hub.arm(slot)
        arm_id = getattr(a, "arm_id", None) or default_id
        if a is None:
            robots[arm_id] = {"state": "DISCONNECTED", "calibrated": False, "holding": None}
            continue
        pair = slot.rsplit("_", 1)[-1]
        state = "ESTOP" if hub.estop else "MOVING" if busy or hub.teleop.get(pair) else "IDLE"
        robots[arm_id] = {"state": state, "calibrated": arm_id in calibrated, "holding": None}
    hands = []
    for h in list(brain.hands):
        u, v = (h["u"], h["v"]) if isinstance(h, dict) else (h[0], h[1])
        x = y = 0.0
        if H is not None:
            p = np.asarray(H, float) @ np.array([float(u), float(v), 1.0])
            if abs(p[2]) > 1e-12:
                x, y = float(p[0] / p[2]), float(p[1] / p[2])
        hands.append({"pose_mm": [x, y, 0.0], "still": False, "zone": "robot"})
    return {"robots": robots, "hands": hands, "estop": bool(hub.estop)}


def mock_world() -> dict:
    """--mock 용 손으로 쓴 World State: T 조각이 칸 3(S3)에 방향 0° (12/04 실물 시험과 같은 자리).

    samples/world_state_c.json (12/04 기록) 과 같은 값. 칸은 config/slots_soma.yaml 그대로.
    """
    from app.ui import slots as sl
    from app.vision.world_state import _slot_dict

    slots = {s.id: _slot_dict(s) for s in sl.soma_slots()}
    slots["S3"]["occupied_by"] = "soma_t_0"
    obj = {
        "id": "soma_t_0",
        "cls": "soma_t",
        "confidence": 1.0,
        "pose_mm": [135.0, 295.0, 12.5],
        "yaw_deg": 0.0,
        "slot_id": "S3",
    }
    return {
        "scene_id": "mock_sample",
        "timestamp": 0.0,
        "objects": [obj],
        "slots": slots,
        "robots": {},
        "hands": [],
        "safety": {"estop": False, "human_in_zone": False},
        "valid": True,
    }


def build_world(cfg: V2Config, hub: hb.Hub, *, mock: bool) -> Callable:
    """작업대 보기를 만드는 함수 (두뇌를 받아 WorldLoop · SampleWorld 를 돌려준다, 작업 4.4).

    실장비: 위 카메라("top") 마지막 화면 → app/vision/world_state.build_world_state
        (팀 보정 H · config/slots_soma.yaml 칸 · 팀 분할 모델). 모델 · 보정이 없으면 스레드는
        멈추고 World State 는 없음(None) → 로봇 명령은 보류된다.
    --mock: 손으로 쓴 샘플(mock_world)을 낸다. 팔 · 손 · 비상 정지는 가짜 장비 값으로 채운다.
    모델은 처음 계산할 때 불러온다.
    """
    from app.core.world_loop import SampleWorld, Unavailable, WorldLoop
    from app.vision import robot_calib

    try:
        calibrated = frozenset(robot_calib.load_all())
    except Exception:  # 보정 파일이 망가졌으면 보정 안 된 것으로 (Gate 가 그 팔을 쓰지 않음)
        calibrated = frozenset()

    if mock:

        def make_mock(brain) -> SampleWorld:
            return SampleWorld(
                mock_world(), extras=lambda: world_extras(hub, brain, None, calibrated)
            )

        return make_mock

    from app.ui import slots as sl
    from app.vision import world_state as vw

    try:
        H, size, why = vw.load_top_h()
    except Exception as e:  # 보정 파일을 못 읽음 → 작업대 보기 끔 (이유만 남김)
        H, size, why = None, None, f"보정 파일을 못 읽음: {type(e).__name__}: {e}"
    slots = sl.soma_slots()
    seg: dict = {}

    def build(rgb, *, timestamp, slot_filter):
        if H is None:
            raise Unavailable(why)
        if "run" not in seg:
            seg["run"] = vw.default_segmenter()  # 모델이 없으면 FileNotFoundError → 스레드 멈춤
        return vw.build_world_state(
            rgb,
            H=H,
            slots=slots,
            image_size=size,
            segment=seg["run"],
            slot_filter=slot_filter,
            timestamp=timestamp,
        )

    def make(brain) -> WorldLoop:
        return WorldLoop(
            frame=lambda: _top_frame(hub),
            build=build,
            extras=lambda: world_extras(hub, brain, H, calibrated),
            moving=lambda: hub.busy() or any(hub.teleop.values()),
            period_s=cfg.world_period_s,
            max_age_s=cfg.world_fresh_s,
        )

    return make


def build_gesture(
    cfg: V2Config, *, mock: bool, mock_hand: tuple[float, float] | None = None
) -> Callable:
    """손짓 스레드를 만드는 함수 (두뇌를 받아 GestureLoop 을 돌려준다).

    실장비: gesture.camera 가 usb:<번호> 이면 그 카메라 + MediaPipe 손 마디. none 이면 꺼 둔다.
    --mock: 카메라 없이 꺼 둔다. mock_hand=(x, y) 이면 그 화면 점에 가짜 손을 두고 몇 초마다 집는다.
    카메라 · 모델은 쓸 때 처음 불러온다.
    """
    from app.core.gesture_loop import FakeCamera, GestureLoop, ScriptedHands

    def make(_brain) -> GestureLoop:
        if mock:
            if mock_hand is None:
                return GestureLoop(off_reason="손짓 카메라가 꺼져 있어요 (--mock)")
            return GestureLoop(
                camera=FakeCamera(),
                detect=ScriptedHands(*mock_hand),
                label=f"mock:{mock_hand[0]},{mock_hand[1]}",
            )
        kind, _, num = cfg.gesture_camera.partition(":")
        if kind != "usb":
            return GestureLoop()
        from app.hw.camera import USBCamera

        def detect(rgb):
            from app.ui import ai  # 모델 위치는 v1 과 같다 (처음 쓸 때 확인)
            from app.vision import gesture

            path = ai.model_path("hand")
            if path is None:
                raise FileNotFoundError("hand_landmarker.task")
            return gesture.detect(path, rgb)

        return GestureLoop(camera=USBCamera(int(num)), detect=detect, label=cfg.gesture_camera)

    return make


def build_pico(cfg: V2Config, *, mock: bool):
    """Pico 비상 정지 상태 읽기 (읽기만 한다). --mock 은 가짜 (정상 RUN)."""
    return MockPico() if mock else PicoMonitor(port=cfg.pico_port)
