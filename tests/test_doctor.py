"""새 PC 점검(python -m app.doctor) 항목 판정 — 임시 파일만 쓰고 장치는 열지 않는다."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import yaml

from app import doctor
from app.doctor import MISSING, OK, WARN


def _status(checks):
    return {c.name: c.status for c in checks}


# ---------------- 대기 자세 ----------------
def test_standby_missing_and_present():
    vals = {"follower_1": (175.0, 317.5, 120.0), "follower_2": None}
    cfg = SimpleNamespace(standby_mm=vals.get)
    got = _status(doctor.check_v2_config(lambda: cfg))
    assert got["한방 v2 설정 읽기"] == OK
    assert got["대기 자세 follower_1"] == OK
    assert got["대기 자세 follower_2"] == MISSING


def test_v2_config_error_is_missing():
    def bad():
        raise ValueError("모르는 설정 키: standby.follower_9")

    (c,) = doctor.check_v2_config(bad)
    assert c.status == MISSING and "follower_9" in c.detail


# ---------------- 모델 ----------------
def test_models(tmp_path):
    seg = tmp_path / "seg"
    seg.mkdir()
    (seg / "best.xml").write_text("", encoding="utf-8")
    hand_dir = tmp_path / "hand"
    hand_dir.mkdir()
    (hand_dir / "hand_landmarker.task").write_bytes(b"x")
    llm_dir = tmp_path / "llm"
    llm_dir.mkdir()
    devices = {
        "models": {
            "asr": "OpenVINO/whisper",  # 캐시에 없음
            "llm": str(llm_dir),  # 로컬 폴더
            "hand": "https://example.invalid/a/hand_landmarker.task",
            "soma_seg": "seg",  # 저장소 기준 상대 경로
        }
    }
    looked = []

    def hf(ref):
        looked.append(ref)
        return None

    got = _status(doctor.check_models(devices, root=tmp_path, hand_cache=hand_dir, hf_lookup=hf))
    assert got == {
        "음성 인식 Whisper (asr)": MISSING,
        "LLM (llm)": OK,
        "손 모델 (hand)": OK,
        "소마 분할 모델 (soma_seg)": OK,
    }
    assert looked == ["OpenVINO/whisper"]  # 로컬 폴더가 있으면 캐시를 찾지 않는다


def test_models_hf_cache_and_empty(tmp_path):
    devices = {"models": {"asr": "OpenVINO/w", "llm": None}}
    got = _status(
        doctor.check_models(
            devices, root=tmp_path, hand_cache=tmp_path, hf_lookup=lambda r: tmp_path
        )
    )
    assert got["음성 인식 Whisper (asr)"] == OK
    assert got["LLM (llm)"] == MISSING
    assert got["손 모델 (hand)"] == MISSING
    assert got["소마 분할 모델 (soma_seg)"] == MISSING


def test_soma_seg_folder_without_xml_is_missing(tmp_path):
    (tmp_path / "seg").mkdir()
    assert doctor.model_found("soma_seg", "seg", root=tmp_path) is None


# ---------------- 카메라 번호 표 ----------------
@pytest.mark.parametrize(
    ("text", "status"),
    [
        (None, MISSING),
        ("", MISSING),
        ("0=1-2\n", MISSING),  # 측면 없음
        ("0=1-2\n1=\n", MISSING),  # 빈 값
        ("0=1-2\n1=1-3\n", OK),
        ("# 주석\n 1 = 1-3 \n0=1-2\n2=1-4\n", OK),
    ],
)
def test_ports_table(tmp_path, text, status):
    f = tmp_path / "hp60c_ports.txt"
    if text is not None:
        f.write_text(text, encoding="utf-8")
    assert doctor.check_ports_table(f).status == status


# ---------------- 팔 포트 ----------------
def test_robot_ports():
    devices = {
        "robots": {
            "follower_a": {"port": None, "serial": "5B3D", "id": "follower_1"},
            "follower_b": {"port": "COM7", "id": "follower_2"},
            "leader_a": {"port": None, "serial": None},
        }
    }
    got = _status(doctor.check_robot_ports(devices))
    assert got == {
        "팔 포트 follower_a": OK,
        "팔 포트 follower_b": OK,
        "팔 포트 leader_a": WARN,  # 리더는 가르치기 때만
        "팔 포트 leader_b": WARN,
    }
    assert _status(doctor.check_robot_ports({}))["팔 포트 follower_a"] == MISSING


# ---------------- 보정 ----------------
def _calib_repo(root, cams=("front", "side"), robot=True):
    cfg = root / "config"
    (cfg / "calibration" / "robots" / "so_follower").mkdir(parents=True)
    (cfg / "calibration" / "robots" / "so_follower" / "follower_1.json").write_text(
        json.dumps({"a": 1}), encoding="utf-8"
    )
    (cfg / "camera_calibration.yaml").write_text(
        yaml.safe_dump({"cameras": {c: {"H": [[1]]} for c in cams}}), encoding="utf-8"
    )
    if robot:
        (cfg / "robot_calibration.yaml").write_text("arms: {}\n", encoding="utf-8")
    return cfg


def test_calibration_all_present(tmp_path):
    cfg = _calib_repo(tmp_path)
    pc = tmp_path / "lerobot"
    (pc / "robots" / "so_follower").mkdir(parents=True)
    (pc / "robots" / "so_follower" / "follower_1.json").write_text(
        json.dumps({"a": 1}), encoding="utf-8"
    )
    got = _status(doctor.check_calibration(cfg, pc, tmp_path / "no_local.yaml"))
    assert got == {
        "팀 카메라 보정": OK,
        "팀 팔 위치 보정": OK,
        "팔 모터 보정 follower_1": OK,
    }


def test_calibration_missing_and_local_override(tmp_path):
    cfg = _calib_repo(tmp_path, cams=("front",), robot=False)
    local_cam = tmp_path / "camera_calibration.yaml"
    local_cam.write_text("cameras: {}\n", encoding="utf-8")
    got = _status(doctor.check_calibration(cfg, tmp_path / "empty_pc", local_cam))
    assert got == {
        "팀 카메라 보정": MISSING,  # side 없음
        "팀 팔 위치 보정": MISSING,
        "팔 모터 보정 follower_1": MISSING,  # LeRobot 폴더에 없음
        "이 PC 카메라 보정": WARN,  # 팀 값을 덮는 이 PC 보정
    }


# ---------------- config/local 목록 ----------------
def test_check_local(tmp_path):
    cfg = tmp_path / "config"
    local = cfg / "local"
    local.mkdir(parents=True)
    assert [c.status for c in doctor.check_local(local, cfg)] == [WARN]  # 덮어쓰기 없음
    (cfg / "devices.yaml").write_text("models: {llm: a, asr: b}\n", encoding="utf-8")
    (local / "devices.yaml").write_text("models: {llm: c}\n", encoding="utf-8")
    (local / "devices.example.yaml").write_text("models: {zzz: 1}\n", encoding="utf-8")
    (c,) = doctor.check_local(local, cfg)
    assert c.status == OK and "models.llm" in c.detail and "c" not in c.detail.split(": ")[1]
    (local / "devices.yaml").write_text("modles: {llm: c}\n", encoding="utf-8")  # 오타
    (c,) = doctor.check_local(local, cfg)
    assert c.status == WARN and "modles" in c.detail
    (local / "other.yaml").write_text("a: 1\n", encoding="utf-8")
    assert _status(doctor.check_local(local, cfg))["이 PC 설정 other.yaml"] == WARN


# ---------------- 전체 · 종료 코드 ----------------
def test_main_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(
        doctor, "run_all", lambda: [doctor.Check("a", OK), doctor.Check("b", WARN, fix="x")]
    )
    assert doctor.main([]) == 0
    out = capsys.readouterr().out
    assert "[통과] a" in out and "[주의] b" in out and "고치기: x" in out
    monkeypatch.setattr(doctor, "run_all", lambda: [doctor.Check("c", MISSING, "없음", "넣기")])
    assert doctor.main([]) == 1
    assert "빠짐 1" in capsys.readouterr().out


def test_run_all_reads_only(monkeypatch):
    """실제 저장소로 전체 점검이 돌아간다 (값이 PC 마다 달라 판정은 보지 않음)."""
    checks = doctor.run_all()
    assert checks and all(c.status in (OK, MISSING, WARN) for c in checks)
    names = {c.name for c in checks}
    assert {"대기 자세 follower_1", "HP60C 카메라 번호 표", "팀 카메라 보정"} <= names
