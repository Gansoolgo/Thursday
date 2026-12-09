"""config/devices.yaml 읽기 (D-17 이식성 규칙 2).

장치 이름 · 추론 장치 · 모델 경로는 config/ 에서 읽는다.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEVICES_YAML = ROOT / "config" / "devices.yaml"


@cache
def devices_config() -> dict:
    from app.core import local_config

    if not DEVICES_YAML.exists():
        raise FileNotFoundError(
            f"{DEVICES_YAML} 가 없습니다 (D-17: 장치 · 모델 설정은 config/ 에서 읽음)"
        )
    # config/local/devices.yaml 이 있으면 이 PC 값으로 덮는다 (모델 경로 · 포트 등)
    return local_config.load_yaml(DEVICES_YAML) or {}


def model_id(key: str) -> str:
    return str(devices_config()["models"][key])


def inference_device(key: str) -> str:
    return str(devices_config()["inference"][key])


def robot_default(slot: str) -> dict:
    return dict(devices_config().get("robots", {}).get(slot) or {})


def camera_default(slot: str) -> str:
    return str(devices_config().get("cameras", {}).get(slot) or "none")
