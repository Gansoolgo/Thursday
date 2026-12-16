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
    import yaml

    if not DEVICES_YAML.exists():
        raise FileNotFoundError(
            f"{DEVICES_YAML} 가 없습니다 (D-17: 장치 · 모델 설정은 config/ 에서 읽음)"
        )
    return yaml.safe_load(DEVICES_YAML.read_text(encoding="utf-8")) or {}


def model_id(key: str) -> str:
    # 개인 PC에 따로 설치한 계획 모델 경로는 공유하지 않는다.
    local = DEVICES_YAML.with_name("llm.local.txt")
    if key == "llm" and local.is_file():
        path = local.read_text(encoding="utf-8-sig").strip()
        if path and Path(path).is_dir():
            return path
    return str(devices_config()["models"][key])


def inference_device(key: str) -> str:
    return str(devices_config()["inference"][key])


def robot_default(slot: str) -> dict:
    return dict(devices_config().get("robots", {}).get(slot) or {})


def camera_default(slot: str) -> str:
    return str(devices_config().get("cameras", {}).get(slot) or "none")
