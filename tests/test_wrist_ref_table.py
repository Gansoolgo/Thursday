"""손목 정답 사진 오차 표 (spikes/wrist_ref_table.py). 만든 파일로만 확인 (팔 · 카메라 없음)."""

import json

import numpy as np
import pytest

from app.vision import wrist_align as wa
from app.vision import wrist_ref as wr
from spikes import wrist_ref_table as tb


def run(logs, at, name, errs=(1.0, 2.0, 3.0, 2.0), status="OK", done=True):
    folder = logs / f"20261214_{at}_{name}"
    folder.mkdir(parents=True)
    if done:
        checks = [{"moved_mm": [5, 0], "status": "OK", "err_mm": e, "iou": 0.9} for e in errs]
        checks[0]["status"] = status
        checks.append({"turned_deg": 5.0, "status": "OK", "err_deg": -1.5, "iou": 0.8})
        (folder / "report.json").write_text(json.dumps({"checks": checks}), encoding="utf-8")


def save_set(refs, arm="follower_1", piece="soma_l", posture=0, j_yaw=90.0):
    j = wr.j_path(arm, 1, refs)
    wr.save_j(j, np.eye(2) * 3, -1.0, j_yaw)
    mask = np.ones((10, 10), bool)
    rs = wr.RefSet(
        wa.WristRef(mask, np.eye(2) * 3, -1.0),
        np.zeros(3),
        np.zeros((4, 2)),
        np.zeros(2),
        0.0,
        90.0,
        45.0,
        arm,
        piece,
        posture=posture,
    )
    wr.save_ref(rs, wr.ref_path(arm, piece, refs, posture), j_name=j.stem)


@pytest.fixture
def dirs(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    return tmp_path / "logs", refs


def rows(dirs):
    return [line.strip("| ").split(" | ") for line in tb.table(*dirs).splitlines()[2:]]


def test_one_row_per_arm_and_piece_with_the_latest_run(dirs):
    logs, refs = dirs
    run(logs, "100000", "follower_1_soma_l_p0_j", errs=(9.0, 9.0, 9.0, 9.0))
    run(logs, "110000", "follower_1_soma_l_p0_j")
    run(logs, "120000", "follower_2_soma_p_p0_j")
    (logs / "memo").mkdir()  # 다른 폴더는 건너뛴다
    save_set(refs)
    one, two = rows(dirs)
    assert one == [
        "follower_1",
        "soma_l (0 기본)",
        "1",
        "12/14 11:00",
        "2.0 / 3.0",
        "1.5",
        "0.80",
        "-",
    ]
    assert two[:3] == ["follower_2", "soma_p (0 기본)", "2"]
    assert "정답 세트 파일 없음" in two[-1]


def test_failed_checks_are_counted_and_not_averaged(dirs):
    """못 찾은 회의 err_mm 는 팔이 간 거리일 뿐이라 평균에 넣지 않는다."""
    logs, refs = dirs
    run(logs, "100000", "follower_1_soma_l_p0_j", errs=(50.0, 1.0, 1.0, 1.0), status="NOT_FOUND")
    save_set(refs)
    (one,) = rows(dirs)
    assert one[4] == "1.0 / 1.0"
    assert "5번 중 1번 실패 (NOT_FOUND)" in one[-1]


def test_stopped_run_and_newer_j_are_told(dirs):
    logs, refs = dirs
    run(logs, "100000", "follower_1_soma_v_p0_ref")
    run(logs, "110000", "follower_1_soma_l_p0_j")  # 같은 팔 · 1층의 J 를 다시 잼
    run(logs, "120000", "follower_1_soma_l_p0_ref", done=False)
    run(logs, "130000", "follower_1_soma_t_p0_ref", done=False)
    save_set(refs)
    save_set(refs, piece="soma_v")
    by = {r[1][:6]: r for r in rows(dirs)}
    assert "J 를 다시 잼" in by["soma_v"][-1]
    assert by["soma_l"][3] == "12/14 11:00" and "끝까지 못 함" in by["soma_l"][-1]
    assert by["soma_t"][4] == "-" and "끝까지 못 함" in by["soma_t"][-1]


def test_set_the_app_cannot_use_is_told(dirs):
    logs, refs = dirs
    run(logs, "100000", "follower_1_soma_l_p0_j")
    save_set(refs, j_yaw=0.0)  # J 를 다른 방향으로 다시 쟀다
    assert "못 씀" in rows(dirs)[0][-1]


def test_no_records(tmp_path, capsys):
    assert tb.main(["--logs", str(tmp_path / "x"), "--refs", str(tmp_path)]) == 1
    assert "촬영 기록이 없습니다" in capsys.readouterr().out
