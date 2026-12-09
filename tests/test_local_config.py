"""이 PC 설정 덮어쓰기(config/local/) — 병합 규칙 · local 없을 때 그대로 · 로그에 값 안 남김."""

from __future__ import annotations

import logging

import pytest
import yaml

from app.core import config_v2, local_config
from app.ui import settings

DEVICES = local_config.CONFIG_DIR / "devices.yaml"
V2 = local_config.CONFIG_DIR / "hanbang_v2.yaml"


@pytest.fixture
def local_dir(tmp_path, monkeypatch):
    """덮어쓰기를 켜고 config/local/ 대신 임시 폴더를 쓴다."""
    monkeypatch.delenv(local_config.NO_LOCAL_ENV, raising=False)
    monkeypatch.setattr(local_config, "LOCAL_DIR", tmp_path)
    local_config._LOGGED.clear()
    settings.devices_config.cache_clear()
    yield tmp_path
    settings.devices_config.cache_clear()


def _write(path, data):
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


# ---------------- 병합 규칙 ----------------
def test_deep_merge_overrides_per_key_and_keeps_base():
    base = {"a": {"x": 1, "y": 2}, "b": [1, 2], "c": "keep"}
    merged, keys = local_config.deep_merge(base, {"a": {"y": 20, "z": 3}, "b": [9]})
    assert merged == {"a": {"x": 1, "y": 20, "z": 3}, "b": [9], "c": "keep"}
    assert keys == ["a.y", "a.z", "b"]
    assert base == {"a": {"x": 1, "y": 2}, "b": [1, 2], "c": "keep"}  # 원본은 그대로


def test_deep_merge_value_replaces_dict_and_null_overrides():
    merged, keys = local_config.deep_merge({"a": {"x": 1}, "p": 5}, {"a": None, "p": None})
    assert merged == {"a": None, "p": None}
    assert keys == ["a", "p"]


def test_local_path_only_for_files_directly_in_config(tmp_path):
    assert local_config.local_path(DEVICES, tmp_path) == tmp_path / "devices.yaml"
    assert local_config.local_path(tmp_path / "devices.yaml", tmp_path) is None
    assert local_config.local_path(local_config.CONFIG_DIR / "worlds" / "soma.yaml") is None


# ---------------- local 없을 때 = 예전과 같음 ----------------
def test_no_local_file_reads_common_file_unchanged(local_dir):
    raw = yaml.safe_load(DEVICES.read_text(encoding="utf-8"))
    assert local_config.load_yaml(DEVICES) == raw
    assert settings.devices_config() == raw


def test_no_local_file_v2_config_unchanged(local_dir):
    raw = yaml.load(V2.read_text(encoding="utf-8"), Loader=config_v2._strict_loader())
    assert config_v2.load() == config_v2.from_dict(raw)


def test_env_switch_turns_overlay_off(local_dir, monkeypatch):
    _write(local_dir / "devices.yaml", {"models": {"llm": "D:/x"}})
    monkeypatch.setenv(local_config.NO_LOCAL_ENV, "1")
    assert local_config.load_yaml(DEVICES)["models"]["llm"] != "D:/x"


def test_empty_local_file_changes_nothing(local_dir):
    (local_dir / "devices.yaml").write_text("# 모두 주석\n", encoding="utf-8")
    raw = yaml.safe_load(DEVICES.read_text(encoding="utf-8"))
    assert local_config.load_yaml(DEVICES) == raw


def test_example_files_change_nothing(local_dir):
    """예시 파일을 그대로 복사해도 공통 값과 같다 (예시 숫자로 팔이 움직이지 않게)."""
    for name in ("devices", "hanbang_v2"):
        src = local_config.CONFIG_DIR / "local" / f"{name}.example.yaml"
        (local_dir / f"{name}.yaml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    raw = yaml.safe_load(DEVICES.read_text(encoding="utf-8"))
    assert local_config.load_yaml(DEVICES) == raw
    cfg = config_v2.load()
    assert cfg.standby_mm("follower_1") is None and cfg.standby_mm("follower_2") is None


# ---------------- local 있을 때 ----------------
def test_devices_local_overrides_only_given_keys(local_dir):
    _write(local_dir / "devices.yaml", {"models": {"llm": "D:/models/phi"}})
    raw = yaml.safe_load(DEVICES.read_text(encoding="utf-8"))
    got = settings.devices_config()
    assert got["models"]["llm"] == "D:/models/phi"
    assert got["models"]["asr"] == raw["models"]["asr"]  # 같은 묶음의 다른 키는 그대로
    assert got["robots"] == raw["robots"]
    assert settings.model_id("llm") == "D:/models/phi"


def test_v2_local_standby_is_used_and_checked(local_dir):
    _write(local_dir / "hanbang_v2.yaml", {"standby": {"follower_1": [175.0, 317.5, 120.0]}})
    cfg = config_v2.load()
    assert cfg.standby_mm("follower_1") == (175.0, 317.5, 120.0)
    assert cfg.standby_mm("follower_2") is None
    assert cfg.port == config_v2.load(V2).port  # 다른 값은 공통 그대로


def test_v2_local_unknown_key_or_bad_value_stops(local_dir):
    _write(local_dir / "hanbang_v2.yaml", {"standby": {"follower_9": [1, 2, 3]}})
    with pytest.raises(ValueError, match="모르는 설정 키"):
        config_v2.load()
    _write(local_dir / "hanbang_v2.yaml", {"safety": {"heartbeat_s": "빠르게"}})
    with pytest.raises(ValueError):
        config_v2.load()


def test_v2_local_duplicate_key_stops(local_dir):
    (local_dir / "hanbang_v2.yaml").write_text(
        "server:\n  port: 8600\nserver:\n  port: 8601\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="두 번"):
        config_v2.load()


def test_v2_temp_config_path_has_no_overlay(local_dir, tmp_path_factory):
    """시험 · --config 로 준 config/ 밖 파일에는 덮어쓰기가 붙지 않는다."""
    _write(local_dir / "hanbang_v2.yaml", {"server": {"port": 8600}})
    other = tmp_path_factory.mktemp("cfg") / "hanbang_v2.yaml"
    _write(other, {"server": {"port": 8700}})
    assert config_v2.load(other).port == 8700
    assert config_v2.load().port == 8600


def test_local_top_level_must_be_mapping(local_dir):
    (local_dir / "devices.yaml").write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ValueError, match="묶음"):
        local_config.load_yaml(DEVICES)


def test_log_names_keys_but_not_values(local_dir, caplog):
    _write(local_dir / "devices.yaml", {"models": {"llm": "D:/secret-folder"}})
    with caplog.at_level(logging.INFO, logger="app.core.local_config"):
        local_config.load_yaml(DEVICES)
        local_config.load_yaml(DEVICES)  # 두 번 읽어도 한 줄
    lines = [r.getMessage() for r in caplog.records]
    assert len(lines) == 1
    assert "models.llm" in lines[0]
    assert "secret-folder" not in lines[0]
