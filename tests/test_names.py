"""카메라 · 로봇팔 자리 이름 읽기 · 보정 id 기본값 테스트 (Issue #78).

이름 파일(logs/hanbang/names.yaml)은 한방 v2 가 읽기만 한다 (app/hw/hub.py).
"""

from app.hw import hub as hb


def test_default_names_when_no_file(tmp_path):
    p = tmp_path / "names.yaml"
    assert hb.cam_name("left", p) == hb.CAM_SLOTS["left"]
    assert hb.arm_name("follower_a", p) == hb.ARM_SLOTS["follower_a"][0]


def test_saved_names_are_used(tmp_path):
    p = tmp_path / "names.yaml"
    p.write_text(
        "cameras:\n  left: '  손목 카메라 A '\narms:\n  leader_b: 오른손 리더\n", encoding="utf-8"
    )
    assert hb.cam_name("left", p) == "손목 카메라 A"
    assert hb.arm_name("leader_b", p) == "오른손 리더"
    assert hb.cam_name("top", p) == hb.CAM_SLOTS["top"]  # 안 바꾼 자리는 기본값


def test_blank_name_falls_back_to_default(tmp_path):
    p = tmp_path / "names.yaml"
    p.write_text("cameras:\n  left: '   '\narms:\n  follower_a: ''\n", encoding="utf-8")
    assert hb.cam_name("left", p) == hb.CAM_SLOTS["left"]
    assert hb.arm_name("follower_a", p) == hb.ARM_SLOTS["follower_a"][0]


def test_broken_file_falls_back_to_defaults(tmp_path):
    p = tmp_path / "names.yaml"
    p.write_text("cameras: [깨진", encoding="utf-8")
    assert hb.cam_name("left", p) == hb.CAM_SLOTS["left"]


def test_default_calibration_ids_match_team_record():
    """신재석 11-27 보정 기록의 id 와 같아야 한방이 그 보정 파일을 찾는다."""
    from app.ui import settings

    ids = {k: settings.robot_default(k).get("id") for k in hb.ARM_SLOTS}
    assert ids == {
        "follower_a": "follower_1",
        "leader_a": "leader_1",
        "follower_b": "follower_2",
        "leader_b": "leader_2",
    }
    assert {v[2] for v in hb.ARM_SLOTS.values()} == set(ids.values())


def test_names_file_is_under_repo_from_any_folder(tmp_path, monkeypatch):
    """다른 폴더에서 켜도 이름 파일은 저장소 logs/hanbang 에서 읽는다."""
    from app.ui import settings

    monkeypatch.chdir(tmp_path)
    assert hb.NAMES_PATH.is_absolute()
    assert hb.NAMES_PATH == settings.ROOT / "logs" / "hanbang" / "names.yaml"
