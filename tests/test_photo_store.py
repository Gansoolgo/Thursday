"""촬영 → PC 저장 → 구글 드라이브 복사 테스트 (Issue #114).

드라이브는 Drive 데스크톱 앱이 만든 '폴더' 라서 테스트에서는 임시 폴더로 대신한다.
"""

from app.ui import photo_store as ps

PNG = b"\x89PNG\r\n\x1a\nfake"


def test_save_local_numbers_files(tmp_path):
    base = tmp_path / "photos" / "block_a" / "블록_1차"
    p1 = ps.save_local(base, "left", PNG)
    p2 = ps.save_local(base, "left", PNG)
    p3 = ps.save_local(base, "right", PNG)
    assert [p.name for p in (p1, p2, p3)] == ["left_001.png", "left_002.png", "right_001.png"]
    assert p1.read_bytes() == PNG


def test_shot_goes_to_pc_then_drive(tmp_path):
    base, drive = tmp_path / "pc", tmp_path / "drive"
    drive.mkdir()
    res = ps.save_shots(base, [("left", PNG), ("right", PNG)], drive, "block_a", "블록_1차")
    assert [p.name for p in res["local"]] == ["left_001.png", "right_001.png"]
    dst = drive / "data" / "block_a" / "블록_1차"
    assert sorted(p.name for p in dst.iterdir()) == ["left_001.png", "right_001.png"]
    assert res["copied"] == 2 and res["error"] is None


def test_local_kept_when_drive_missing_or_unset(tmp_path):
    base = tmp_path / "pc"
    no_drive = ps.save_shots(base, [("left", PNG)], tmp_path / "없는폴더", "block_a", "x")
    unset = ps.save_shots(base, [("left", PNG)], None, "block_a", "x")
    assert (base / "left_001.png").exists() and (base / "left_002.png").exists()
    assert no_drive["copied"] == 0 and no_drive["error"]  # 경고 문장
    assert unset["copied"] == 0 and unset["error"] is None  # 드라이브를 안 쓰면 경고 없음


def test_only_missing_files_are_uploaded_again(tmp_path):
    base, drive = tmp_path / "pc", tmp_path / "drive"
    drive.mkdir()
    ps.save_shots(base, [("left", PNG)], None, "block_a", "x")  # 드라이브 없이 찍음
    ps.save_shots(base, [("left", PNG)], drive, "block_a", "x")  # 두 번째는 드라이브에 바로
    st = ps.drive_status(base, drive, "block_a", "x")
    assert st == {"local": 2, "drive": 1, "missing": ["left_001.png"]}
    assert ps.upload_missing(base, drive, "block_a", "x") == 1
    assert ps.drive_status(base, drive, "block_a", "x")["missing"] == []
    assert ps.upload_missing(base, drive, "block_a", "x") == 0  # 다시 해도 안 올림


def test_drive_dir_is_remembered(tmp_path):
    cfg = tmp_path / "drive.yaml"
    assert ps.load_drive_dir(cfg) == ""
    ps.save_drive_dir(r"G:\공유\학습사진", cfg)
    assert ps.load_drive_dir(cfg) == r"G:\공유\학습사진"
    ps.save_drive_dir("  ", cfg)  # 비우면 지움
    assert ps.load_drive_dir(cfg) == ""
