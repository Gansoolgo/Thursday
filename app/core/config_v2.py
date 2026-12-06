"""한방 v2 설정 읽기 — config/hanbang_v2.yaml (docs/plan/hanbang-v2/design.md 5절).

- 파일에 없는 값은 기본값을 쓴다 (기본값 = 이 파일의 DEFAULTS, 설정 파일 주석과 같다).
- 모양이 틀린 값(숫자 자리에 글자, 범위 밖)은 켜기 전에 ValueError 로 멈춘다.
  잘못된 안전 값(예: 화면 소식 감시 0초)으로 조용히 켜지지 않게 하려는 것이다.
- 화면 서버 주소는 설정으로 바꿀 수 없다. 늘 127.0.0.1 이다 (같은 노트북 밖에서 조작하지 못하게).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "hanbang_v2.yaml"
HOST = "127.0.0.1"  # 바꿀 수 없음
SUPPORTED_WORLDS = ("soma",)  # 한방 v2 는 소마 작업대만 쓴다 (design.md 5절)

DEFAULTS: dict = {
    "world": "soma",
    "voice": {
        "wake_words": ["써스데이", "Thursday"],
        "answer_timeout_s": 8.0,
        "threshold_dbfs": -38.0,
        "mic_device": None,
    },
    "confirm_timeout_s": 10.0,
    "gate": {"max_steps": 12},
    "safety": {
        "heartbeat_s": 3.0,
        "hand_fresh_s": 4.0,
        "eyes_period_s": 0.5,
        "world_period_s": 1.0,
        "world_fresh_s": 10.0,
    },
    "gesture": {"camera": "none"},
    "pico": {"port": None},
    "server": {"port": 8502},
    "record": {"fps": 15, "max_minutes": 10, "min_free_gb": 2.0},
}


@dataclass(frozen=True)
class V2Config:
    world: str
    wake_words: tuple[str, ...]
    answer_timeout_s: float
    threshold_dbfs: float
    mic_device: int | str | None
    confirm_timeout_s: float
    max_steps: int
    heartbeat_s: float
    hand_fresh_s: float
    eyes_period_s: float
    world_period_s: float
    world_fresh_s: float
    gesture_camera: str
    pico_port: str | None
    host: str
    port: int
    record_fps: int
    record_max_minutes: float
    record_min_free_gb: float


def _merge(base: dict, over: dict, where: str = "") -> dict:
    """기본값 위에 파일 값을 덮는다. 모르는 키는 오타일 수 있으므로 멈춘다."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k not in base:
            raise ValueError(f"모르는 설정 키: {where}{k}")
        if isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise ValueError(f"{where}{k} 는 묶음(키: 값)이어야 합니다")
            out[k] = _merge(base[k], v, f"{where}{k}.")
        else:
            out[k] = v
    return out


def _num(value, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 는 숫자여야 합니다: {value!r}")
    if not lo <= float(value) <= hi:
        raise ValueError(f"{name} 는 {lo}~{hi} 사이여야 합니다: {value}")
    return float(value)


def _int(value, name: str, lo: int, hi: int) -> int:
    """정수 자리. 1.5 처럼 소수부가 있는 값은 조용히 자르지 않고 멈춘다."""
    n = _num(value, name, lo, hi)
    if not n.is_integer():
        raise ValueError(f"{name} 는 정수여야 합니다: {value!r}")
    return int(n)


def _source(value, name: str) -> str:
    """카메라 연결 값: none | usb:<번호>. 적은 값만 받는다 (null · 빈 값 · 숫자는 오류)."""
    if not isinstance(value, str):
        raise ValueError(f"{name} 는 none 또는 usb:<번호> 여야 합니다: {value!r}")
    s = value.strip()
    if s == "none":
        return s
    kind, _, num = s.partition(":")
    if kind != "usb" or not (num.isascii() and num.isdigit()):
        raise ValueError(f"{name} 는 none 또는 usb:<번호> 여야 합니다: {value!r}")
    return s


def from_dict(data: dict | None) -> V2Config:
    """dict(설정 파일 내용) → V2Config. 없는 값은 기본값."""
    if data is not None and not isinstance(data, dict):
        raise ValueError("설정 파일 맨 위는 묶음(키: 값)이어야 합니다")
    c = _merge(DEFAULTS, data or {})
    words = c["voice"]["wake_words"]
    if (
        not isinstance(words, list)
        or not words
        or not all(isinstance(w, str) and w.strip() for w in words)
    ):
        raise ValueError("voice.wake_words 는 빈칸 없는 글자 목록이어야 합니다")
    if not isinstance(c["world"], str) or c["world"].strip() not in SUPPORTED_WORLDS:
        raise ValueError(
            f"world 는 {', '.join(SUPPORTED_WORLDS)} 중 하나여야 합니다: {c['world']!r}"
        )
    mic = c["voice"]["mic_device"]
    if mic is not None and (isinstance(mic, bool) or not isinstance(mic, (int, str))):
        raise ValueError(f"voice.mic_device 는 번호 · 이름 · null 이어야 합니다: {mic!r}")
    pico = c["pico"]["port"]
    if pico is not None and (not isinstance(pico, str) or not pico.strip()):
        raise ValueError(f"pico.port 는 포트 이름 또는 null 이어야 합니다: {pico!r}")
    cfg = V2Config(
        world=c["world"].strip(),
        wake_words=tuple(str(w).strip() for w in words),
        answer_timeout_s=_num(c["voice"]["answer_timeout_s"], "voice.answer_timeout_s", 1, 60),
        threshold_dbfs=_num(c["voice"]["threshold_dbfs"], "voice.threshold_dbfs", -90, -1),
        mic_device=mic,
        confirm_timeout_s=_num(c["confirm_timeout_s"], "confirm_timeout_s", 1, 60),
        max_steps=_int(c["gate"]["max_steps"], "gate.max_steps", 1, 20),
        heartbeat_s=_num(c["safety"]["heartbeat_s"], "safety.heartbeat_s", 0.5, 10),
        hand_fresh_s=_num(c["safety"]["hand_fresh_s"], "safety.hand_fresh_s", 0.5, 10),
        eyes_period_s=_num(c["safety"]["eyes_period_s"], "safety.eyes_period_s", 0.05, 5),
        world_period_s=_num(c["safety"]["world_period_s"], "safety.world_period_s", 0.2, 30),
        world_fresh_s=_num(c["safety"]["world_fresh_s"], "safety.world_fresh_s", 1, 60),
        gesture_camera=_source(c["gesture"]["camera"], "gesture.camera"),
        pico_port=pico.strip() if pico is not None else None,
        host=HOST,
        port=_int(c["server"]["port"], "server.port", 1024, 65535),
        record_fps=_int(c["record"]["fps"], "record.fps", 1, 30),
        record_max_minutes=_num(c["record"]["max_minutes"], "record.max_minutes", 0.1, 120),
        record_min_free_gb=_num(c["record"]["min_free_gb"], "record.min_free_gb", 0, 1000),
    )
    if cfg.eyes_period_s * 2 > cfg.hand_fresh_s:
        # 손 감지 주기가 신선한 시간의 절반을 넘으면, 멀쩡히 돌아도 작업이 늘 멈춘다
        raise ValueError(
            f"safety.eyes_period_s({cfg.eyes_period_s}) 의 2배가 "
            f"safety.hand_fresh_s({cfg.hand_fresh_s}) 를 넘으면 안 됩니다"
        )
    return cfg


def _strict_loader():
    """같은 키가 두 번 나오면 멈추는 YAML 읽기 (앞 값이 조용히 사라져 검증을 피하지 않게)."""
    import yaml

    class Strict(yaml.SafeLoader):
        pass

    def construct(loader, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in seen:
                raise ValueError(f"설정 파일에 같은 키가 두 번 있습니다: {key}")
            seen.add(key)
        return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)

    Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct)
    return Strict


def load(path: str | Path = CONFIG_PATH) -> V2Config:
    """설정 파일을 읽는다. 파일이 없으면 기본값만으로."""
    import yaml

    p = Path(path)
    if not p.exists():
        return from_dict(None)
    return from_dict(yaml.load(p.read_text(encoding="utf-8"), Loader=_strict_loader()))
