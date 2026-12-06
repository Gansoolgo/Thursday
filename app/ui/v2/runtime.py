"""한방 v2 실행에 필요한 것을 만든다: 장치 모음 → 두뇌 → 화면 서버 (작업 2.1).

- 실장비: `Hub()` 가 config/devices.yaml · 이 PC 의 짝 맞추기를 읽는다.
- `--mock`: 가짜 팔 4 · 가짜 카메라로 돈다. 맥에서 화면을 개발 · 확인할 때 쓴다.
  v1 의 이름 · 짝 맞추기 파일은 읽지 않는다 (빈 임시 경로를 준다).
"""

from __future__ import annotations

import tempfile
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
    return hb.Hub(gesture_source=cfg.gesture_camera)


def build_brain(
    cfg: V2Config,
    hub: hb.Hub,
    *,
    log_dir: Path | None = LOG_DIR,
    record_dir: Path | None = None,
) -> br.Brain:
    """두뇌. 부품은 실제(계획기 · Gate · Skill). World State 는 #195 병합 전이라 없다 (None).

    사건 기록은 log_dir/<날짜>.jsonl 에 덧붙고 (None 이면 메모리에만), 모터 온도는 장치 모음이
    잴 때마다 사건 기록으로 간다 (기록 · 그래프 탭). 연결하기 전에 불러야 팔 일꾼이 이 길을 쓴다.
    녹화 · 사진은 record_dir (기본 logs/hanbang2) 아래 recordings · photos 에 남는다.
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
    brain = br.Brain(hub, br.default_parts(cfg), config=cfg, eventlog=log, recorder=recorder)
    holder["brain"] = brain
    return brain


def build_pico(cfg: V2Config, *, mock: bool):
    """Pico 비상 정지 상태 읽기 (읽기만 한다). --mock 은 가짜 (정상 RUN)."""
    return MockPico() if mock else PicoMonitor(port=cfg.pico_port)
