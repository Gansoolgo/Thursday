"""공통 설정(config/*.yaml) 위에 이 PC 값(config/local/*.yaml)을 덮어 읽기.

- `config/local/` 안의 파일은 Git 에 올라가지 않는다 (.gitignore).
  README · *.example.yaml 만 올린다.
- 같은 이름의 파일이 있으면 깊은 병합: 묶음(dict)은 키마다 덮고,
  그 밖의 값(숫자 · 글자 · 목록)은 통째로 바꾼다.
- 덮어쓰기는 `config/` 바로 아래 파일을 읽을 때만 한다. 시험용 임시 파일에는 붙지 않는다.
- 덮어쓴 키는 로그에 한 줄 남긴다. 값은 비밀일 수 있으므로 쓰지 않는다.
- 환경 변수 THURSDAY_NO_LOCAL_CONFIG=1 이면 덮어쓰지 않는다 (pytest 가 PC 마다 같은 결과를 내게).
"""

from __future__ import annotations

import copy
import logging
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
LOCAL_DIR = CONFIG_DIR / "local"
NO_LOCAL_ENV = "THURSDAY_NO_LOCAL_CONFIG"

log = logging.getLogger(__name__)
_LOGGED: set[tuple[str, tuple[str, ...]]] = set()  # 같은 덮어쓰기를 여러 번 읽어도 한 번만 적는다


def _note(lp: Path, keys: list[str]) -> None:
    shown = lp.relative_to(ROOT).as_posix() if lp.is_relative_to(ROOT) else str(lp)
    mark = (shown, tuple(keys))
    if mark in _LOGGED:
        return
    _LOGGED.add(mark)
    # 로깅 설정이 없는 앱에서도 보이게 warning 으로 (값은 쓰지 않는다)
    log.warning("이 PC 설정 덮어쓰기: %s → %s", shown, ", ".join(keys))


def deep_merge(base: dict, over: dict, where: str = "") -> tuple[dict, list[str]]:
    """base 위에 over 를 덮은 새 dict 와 덮어쓴 키 목록("voice.mic_device" 꼴)을 돌려준다.

    base 는 바꾸지 않는다. 둘 다 묶음이면 안으로 들어가 키마다 덮고, 아니면 over 값으로 바꾼다.
    """
    out = copy.deepcopy(base) if isinstance(base, dict) else {}
    keys: list[str] = []
    for k, v in (over or {}).items():
        name = f"{where}{k}"
        if isinstance(out.get(k), dict) and isinstance(v, dict):
            out[k], sub = deep_merge(out[k], v, f"{name}.")
            keys += sub
        else:
            out[k] = copy.deepcopy(v)
            keys.append(name)
    return out, keys


def local_path(path: str | Path, local_dir: Path | None = None) -> Path | None:
    """공통 설정 파일 path 에 짝지어지는 이 PC 파일. config/ 바로 아래 파일이 아니면 None."""
    p = Path(path)
    local_dir = LOCAL_DIR if local_dir is None else local_dir
    try:
        if p.resolve().parent != CONFIG_DIR.resolve():
            return None
    except OSError:
        return None
    return Path(local_dir) / p.name


def enabled() -> bool:
    return os.environ.get(NO_LOCAL_ENV, "").strip() not in ("1", "true", "yes")


def _read(path: Path, loader=None):
    import yaml

    text = Path(path).read_text(encoding="utf-8")
    return yaml.load(text, Loader=loader) if loader is not None else yaml.safe_load(text)


def overlay(
    data, path: str | Path, loader=None, local_dir: Path | None = None
) -> tuple[object, list[str]]:
    """이미 읽은 공통 설정 data 위에 이 PC 파일을 덮는다. (결과, 덮어쓴 키 목록)."""
    lp = local_path(path, local_dir)
    if lp is None or not enabled() or not lp.is_file():
        return data, []
    over = _read(lp, loader)
    if over is None:  # 빈 파일 = 덮을 것 없음
        return data, []
    if not isinstance(over, dict):
        raise ValueError(f"{lp} 는 묶음(키: 값)이어야 합니다")
    if data is not None and not isinstance(data, dict):
        raise ValueError(f"{path} 는 묶음(키: 값)이어야 합니다")
    merged, keys = deep_merge(data or {}, over)
    if keys:
        _note(lp, keys)
    return merged, keys


def load_yaml(path: str | Path, loader=None, local_dir: Path | None = None):
    """공통 설정 YAML 을 읽고, config/local/ 에 같은 이름 파일이 있으면 덮어 돌려준다.

    공통 파일이 없으면 FileNotFoundError (부르는 쪽이 지금까지처럼 처리).
    """
    data = _read(Path(path), loader)
    merged, _ = overlay(data, path, loader, local_dir)
    return merged
