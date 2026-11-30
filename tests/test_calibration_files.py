"""팀 보정값(config/calibration) 적용 테스트 (Issue #90). 파일 복사만 — 모터는 건드리지 않는다."""

import json

from app.hw import calibration as cal

F1 = "robots/so_follower/follower_1.json"
L1 = "teleoperators/so_leader/leader_1.json"


def _calib(pan_min=608):
    joints = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
    return {
        j: {
            "id": i + 1,
            "drive_mode": 0,
            "homing_offset": -10,
            "range_min": pan_min,
            "range_max": 3000,
        }
        for i, j in enumerate(joints)
    }


def _repo(tmp_path):
    repo = tmp_path / "repo"
    for rel in (F1, L1):
        p = repo / rel
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(_calib()), encoding="utf-8")
    (repo / "README.md").write_text("설명", encoding="utf-8")
    return repo, tmp_path / "pc"


def test_missing_files_are_copied_and_readme_ignored(tmp_path):
    repo, pc = _repo(tmp_path)
    assert {r["state"] for r in cal.status(repo, pc)} == {"없음"}
    done = cal.apply_missing(repo, pc)
    assert sorted(done) == sorted([F1, L1])
    assert {r["state"] for r in cal.status(repo, pc)} == {"적용됨"}
    assert not (pc / "README.md").exists()


def test_different_local_file_is_not_overwritten_automatically(tmp_path):
    repo, pc = _repo(tmp_path)
    (pc / F1).parent.mkdir(parents=True)
    (pc / F1).write_text(json.dumps(_calib(pan_min=700)), encoding="utf-8")
    assert cal.apply_missing(repo, pc) == [L1]
    st = {r["file"]: r["state"] for r in cal.status(repo, pc)}
    assert st[F1] == "다름" and st[L1] == "적용됨"
    assert json.loads((pc / F1).read_text(encoding="utf-8"))["shoulder_pan"]["range_min"] == 700


def test_overwrite_backs_up_old_file(tmp_path):
    repo, pc = _repo(tmp_path)
    (pc / F1).parent.mkdir(parents=True)
    (pc / F1).write_text(json.dumps(_calib(pan_min=700)), encoding="utf-8")
    out = cal.apply_repo(repo, pc)
    assert F1 in out["replaced"] and len(out["backups"]) == 1
    assert (
        json.loads(out["backups"][0].read_text(encoding="utf-8"))["shoulder_pan"]["range_min"]
        == 700
    )
    assert {r["state"] for r in cal.status(repo, pc)} == {"적용됨"}


def test_status_rows_have_id_and_kind(tmp_path):
    repo, pc = _repo(tmp_path)
    rows = {r["id"]: r for r in cal.status(repo, pc)}
    assert rows["follower_1"]["kind"] == "팔로워" and rows["leader_1"]["kind"] == "리더"


def test_joint_table_from_file(tmp_path):
    repo, _ = _repo(tmp_path)
    rows = cal.joint_table(repo / F1)
    assert len(rows) == 6 and rows[0]["관절"] == "shoulder_pan" and rows[0]["MIN"] == 608


def test_broken_json_is_reported_not_crashing(tmp_path):
    repo, pc = _repo(tmp_path)
    (repo / F1).write_text("{깨짐", encoding="utf-8")
    st = {r["file"]: r["state"] for r in cal.status(repo, pc)}
    assert st[F1] == "레포 파일 오류"
    assert F1 not in cal.apply_missing(repo, pc)


def test_team_files_in_repo_are_valid():
    rows = cal.status(cal.REPO_DIR, cal.REPO_DIR)  # 같은 폴더 비교 = 모양만 검사
    assert {r["id"] for r in rows} == {"follower_1", "follower_2", "leader_1", "leader_2"}
    assert all(r["state"] == "적용됨" for r in rows)


def test_team_files_found_from_any_folder(tmp_path, monkeypatch):
    """한방을 저장소가 아닌 폴더에서 켜도 레포 보정 파일 4개를 찾는다 (실행 위치 기준 경로 버그)."""
    monkeypatch.chdir(tmp_path)
    assert cal.REPO_DIR.is_absolute()
    assert len(cal.repo_files()) == 4
    assert {r["id"] for r in cal.status(pc=tmp_path / "pc")} == {
        "follower_1",
        "follower_2",
        "leader_1",
        "leader_2",
    }
