"""카메라 · 로봇팔 자리 이름 바꾸기 · 보정 id 기본값 테스트 (Issue #78)."""

from app.ui import devices as dv


def test_default_names_when_no_file(tmp_path):
    p = tmp_path / "names.yaml"
    assert dv.cam_name("left", p) == dv.CAM_SLOTS["left"]
    assert dv.arm_name("follower_a", p) == dv.ARM_SLOTS["follower_a"][0]


def test_saved_names_are_used_and_kept(tmp_path):
    p = tmp_path / "names.yaml"
    dv.save_names({"left": "  손목 카메라 A "}, {"leader_b": "오른손 리더"}, p)
    assert dv.cam_name("left", p) == "손목 카메라 A"
    assert dv.arm_name("leader_b", p) == "오른손 리더"
    assert dv.cam_name("top", p) == dv.CAM_SLOTS["top"]  # 안 바꾼 자리는 기본값


def test_blank_unknown_and_default_names_are_not_stored(tmp_path):
    p = tmp_path / "names.yaml"
    dv.save_names(
        {"left": "   ", "nope": "x", "side": dv.CAM_SLOTS["side"]},
        {"follower_a": ""},
        p,
    )
    assert dv.load_names(p) == {"cameras": {}, "arms": {}}
    assert dv.cam_name("left", p) == dv.CAM_SLOTS["left"]


def test_reset_to_defaults(tmp_path):
    p = tmp_path / "names.yaml"
    dv.save_names({"right": "B 손목"}, {}, p)
    dv.save_names({}, {}, p)
    assert dv.cam_name("right", p) == dv.CAM_SLOTS["right"]


def test_broken_file_falls_back_to_defaults(tmp_path):
    p = tmp_path / "names.yaml"
    p.write_text("cameras: [깨진", encoding="utf-8")
    assert dv.cam_name("left", p) == dv.CAM_SLOTS["left"]


def test_default_calibration_ids_match_team_record():
    """신재석 11-27 보정 기록의 id 와 같아야 한방이 그 보정 파일을 찾는다."""
    from app.ui import settings

    ids = {k: settings.robot_default(k).get("id") for k in dv.ARM_SLOTS}
    assert ids == {
        "follower_a": "follower_1",
        "leader_a": "leader_1",
        "follower_b": "follower_2",
        "leader_b": "leader_2",
    }
    assert {v[2] for v in dv.ARM_SLOTS.values()} == set(ids.values())


def test_names_file_is_under_repo_from_any_folder(tmp_path, monkeypatch):
    """다른 폴더에서 켜도 이름 파일은 저장소 logs/hanbang 에 (폴더마다 따로 생기지 않게)."""
    from app.ui import settings

    monkeypatch.chdir(tmp_path)
    assert dv.NAMES_PATH.is_absolute()
    assert dv.NAMES_PATH == settings.ROOT / "logs" / "hanbang" / "names.yaml"
