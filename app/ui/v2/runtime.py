"""한방 v2 실행에 필요한 것을 만든다: 장치 모음 → 두뇌 → 화면 서버 (작업 2.1).

- 실장비: `Hub()` 가 config/devices.yaml · 이 PC 의 짝 맞추기를 읽는다.
- `--mock`: 가짜 팔 4 · 가짜 카메라로 돈다. 맥에서 화면을 개발 · 확인할 때 쓴다.
  v1 의 이름 · 짝 맞추기 파일은 읽지 않는다 (빈 임시 경로를 준다).
"""

from __future__ import annotations

import tempfile
import time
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
        arm_factory=lambda port, role, arm_id: MockSO101Arm(port, role, arm_id),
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
    # 손짓 카메라는 허브의 gesture 자리가 한 번만 연다 (설정 탭 미리보기도 그 자리를 본다).
    # 손짓 스레드는 build_gesture 의 HubCamera 로 그 자리의 화면을 읽는다 — 직접 열지 않는다.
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
) -> br.Brain:
    """두뇌. 부품은 실제(계획기 · Gate · Skill). World State 는 #195 병합 전이라 없다 (None).

    사건 기록은 log_dir/<날짜>.jsonl 에 덧붙고 (None 이면 메모리에만), 모터 온도는 장치 모음이
    잴 때마다 사건 기록으로 간다 (기록 · 그래프 탭). 연결하기 전에 불러야 팔 일꾼이 이 길을 쓴다.
    녹화 · 사진은 record_dir (기본 logs/hanbang2) 아래 recordings · photos 에 남는다.
    voice: (두뇌) → 귀 · 입 스레드(VoiceLoop). 주면 두뇌의 말하기가 그 입으로 간다.
    gesture: (두뇌) → 손짓 스레드(GestureLoop). 두뇌는 이 값을 스냅숏에 싣기만 한다.
    eyes: (두뇌) → 위 카메라 손 감지 스레드(EyesLoop). 두뇌의 eyes() 를 불러 안전 3 · 4 를 잇는다.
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
    brain = br.Brain(
        hub,
        br.default_parts(cfg),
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
        # 시각을 화면보다 먼저 읽는다: 읽는 사이 새 화면이 와도 화면은 그 시각보다 같거나 새롭다.
        # (화면을 먼저 읽으면 옛 화면에 새 시각이 붙어 낡은 손을 신선하다고 믿는다)
        t = hub.frame_time("top")
        rgb, _ = hub.frame("top")
        return rgb, (t or None)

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


GESTURE_STALE_S = 2.0  # 손짓 카메라의 마지막 화면이 이만큼 낡으면 화면이 안 오는 것으로 본다


class HubCamera:
    """허브의 손짓 카메라 자리("gesture")를 GestureLoop 의 카메라처럼 쓰게 한다.

    카메라를 직접 열지 않는다 — 허브가 한 번만 연다 (손짓 스레드와 "모두 연결"이 같은 usb 를
    두 번 열지 않고, 설정 탭 미리보기도 같은 자리를 본다).
    """

    status, error = "연결됨", ""

    def __init__(self, hub: hb.Hub, source: str):
        self.hub, self.source = hub, source

    def open(self) -> str:
        if self.hub.cam("gesture") is None:
            r = self.hub.connect_cam("gesture", self.source)
            if not r.ok:
                self.error = r.msg
                return "연결 실패"
        self.error = ""
        return "연결됨"

    def read(self):
        t = self.hub.frame_time("gesture")  # 시각을 먼저 읽는다 (옛 화면에 새 시각이 붙지 않게)
        rgb, _ = self.hub.frame("gesture")
        if rgb is None or time.time() - t > GESTURE_STALE_S:
            return None, None
        return rgb, None

    def close(self) -> None:
        # 연달아 안 오면 손짓 스레드가 닫고 다시 연다 — 허브 자리를 끊어 다시 연결하게 한다
        self.hub.disconnect_cam("gesture")


def build_gesture(
    cfg: V2Config,
    *,
    mock: bool,
    mock_hand: tuple[float, float] | None = None,
    hub: hb.Hub | None = None,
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
        kind = cfg.gesture_camera.partition(":")[0]
        if kind != "usb":
            return GestureLoop()
        if hub is None:
            return GestureLoop(off_reason="손짓 카메라를 열 허브가 없어요")

        def detect(rgb):
            from app.ui import ai  # 모델 위치는 v1 과 같다 (처음 쓸 때 확인)
            from app.vision import gesture

            path = ai.model_path("hand")
            if path is None:
                raise FileNotFoundError("hand_landmarker.task")
            return gesture.detect(path, rgb)

        camera = HubCamera(hub, cfg.gesture_camera)
        return GestureLoop(camera=camera, detect=detect, label=cfg.gesture_camera)

    return make


def build_pico(cfg: V2Config, *, mock: bool):
    """Pico 비상 정지 상태 읽기 (읽기만 한다). --mock 은 가짜 (정상 RUN)."""
    return MockPico() if mock else PicoMonitor(port=cfg.pico_port)
