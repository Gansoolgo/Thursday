"""지킬 조건 검사(tests/scenario/invariants.py) 시험 — 작업 1.2.

조건마다 깨는 가짜 기록 · 지키는 가짜 기록을 하나 이상 둔다.
"""

from tests.scenario import invariants as inv

FOLD = inv.RestSpec("fold", (0.0, -100.0, 95.0, 60.0, 0.0, None), tol_deg=8.0)


# ---------------------------------------------------------------- I1
def test_i1_fold_all_joints_ok():
    assert inv.check_rest("follower_1", [2.0, -97.0, 90.0, 62.0, 5.0, 3.0], FOLD) == []


def test_i1_tip_right_but_wrist_left_turned_is_caught():
    """12/09 오후 현상: 받침 · 어깨는 맞는데 손목 · 집게가 건넨 자세 그대로."""
    v = inv.check_rest("follower_1", [0.0, -100.0, 95.0, 20.0, 85.0, 40.0], FOLD)
    assert [x.rule for x in v] == ["I1", "I1"]
    assert {x.detail["joint"] for x in v} == {3, 4}
    assert "손목 돌림" in v[1].what


def test_i1_gripper_checked_when_spec_gives_it():
    spec = inv.RestSpec("standby", (None, None, None, None, 0.0, 2.0), grip_tol=5.0)
    assert inv.check_rest("follower_2", [10, 20, 30, 40, 1.0, 4.0], spec) == []
    v = inv.check_rest("follower_2", [10, 20, 30, 40, 1.0, 40.0], spec)
    assert len(v) == 1 and v[0].key == "I1:standby:follower_2:집게"


def test_i1_unreadable_joints_is_violation():
    v = inv.check_rest("follower_1", None, FOLD)
    assert len(v) == 1 and v[0].rule == "I1"


# ---------------------------------------------------------------- I2
CAM = inv.Box("카메라 거치대", (250.0, 520.0, 0.0), (350.0, 560.0, 400.0))


def test_i2_clear_path_ok():
    pts = [(200, 300, 80), (220, 350, 60), (240, 400, 40)]
    assert inv.check_clearance("follower_1", pts, floor_mm=27.5, boxes=[CAM]) == []


def test_i2_floor_and_box_each_reported_once():
    pts = [(200, 300, 20), (210, 300, 10), (300, 540, 100), (301, 541, 120)]
    v = inv.check_clearance("follower_1", pts, floor_mm=27.5, boxes=[CAM])
    assert sorted(x.key for x in v) == ["I2:follower_1:floor", "I2:follower_1:카메라 거치대"]


def test_i2_margin_widens_box():
    pts = [(245, 530, 100)]
    assert inv.check_clearance("follower_1", pts, 27.5, [CAM]) == []
    assert len(inv.check_clearance("follower_1", pts, 27.5, [CAM], margin_mm=10)) == 1


# ---------------------------------------------------------------- I3
LIMITS = {"follower_1": ((-110, -110, -110, -110, -150), (110, 110, 110, 110, 150))}


def test_i3_inside_limits_ok():
    moves = [inv.Move("follower_1", (0, 10, -20, 30, 140, 50), step="집기")]
    assert inv.check_limits(moves, LIMITS) == []


def test_i3_outside_limits_reported_once_per_joint():
    moves = [
        inv.Move("follower_1", (0, 10, -20, 30, 160, 50), step="손목 맞추기"),
        inv.Move("follower_1", (0, 10, -20, 30, 170, 50), step="손목 맞추기"),
        inv.Move("follower_1", (0, 10, -20, 30, 0, 120), step="열기"),
    ]
    v = inv.check_limits(moves, LIMITS)
    assert sorted(x.key for x in v) == ["I3:follower_1:손목 돌림", "I3:follower_1:집게"]


def test_i3_unknown_arm_is_skipped():
    assert inv.check_limits([inv.Move("x", (999,) * 6)], LIMITS) == []


# ---------------------------------------------------------------- I4
def test_i4_same_state_ok():
    rem = {"held:follower_1": "T", "used": ["L", "T"], "slot:H1": None}
    act = {"held:follower_1": "T", "used": ("T", "L"), "slot:H1": None, "extra": 1}
    assert inv.check_state(rem, act) == []


def test_i4_mismatch_caught():
    rem = {"held:follower_1": "T", "used": ["L"]}
    act = {"held:follower_1": None, "used": ["L", "V"]}
    v = inv.check_state(rem, act)
    assert sorted(x.key for x in v) == ["I4:held:follower_1", "I4:used"]


# ---------------------------------------------------------------- I5
def test_i5_no_move_while_stopped_ok():
    moves = [inv.Move("follower_1", (0,) * 6, t=1.0), inv.Move("follower_1", (0,) * 6, t=5.0)]
    stops = [inv.Stop(2.0, "follower_1", "손")]
    rel = [inv.Release(4.0, "follower_1")]
    assert inv.check_stops(moves, stops, rel) == []


def test_i5_move_before_release_caught():
    moves = [inv.Move("follower_1", (0,) * 6, t=3.0, step="집기")]
    v = inv.check_stops(moves, [inv.Stop(2.0, None, "■")], [inv.Release(4.0, None)])
    assert len(v) == 1 and v[0].key == "I5:follower_1:moved"


def test_i5_other_arm_stop_does_not_block():
    moves = [inv.Move("follower_2", (0,) * 6, t=3.0)]
    assert inv.check_stops(moves, [inv.Stop(2.0, "follower_1")], []) == []


def test_i5_release_all_frees_single_arm_stop():
    moves = [inv.Move("follower_1", (0,) * 6, t=5.0)]
    assert inv.check_stops(moves, [inv.Stop(2.0, "follower_1")], [inv.Release(4.0)]) == []


def test_i5_resume_must_keep_piece_and_path():
    same = inv.Resume(5.0, "follower_1", "T", "T", ("위로", "건넴"), ("위로", "건넴"))
    assert inv.check_stops([], [], [], [same]) == []
    bad = inv.Resume(5.0, "follower_1", "T", "L", ("위로", "건넴"), ("집기", "위로"))
    assert sorted(x.key for x in inv.check_stops([], [], [], [bad])) == [
        "I5:follower_1:path",
        "I5:follower_1:piece",
    ]


# ---------------------------------------------------------------- I6
def test_i6_refusal_with_reason_ok():
    cmds = [inv.Command("T 조각 줘", 10.0, "refused", reason="정지", safety=True)]
    says = [inv.Say("정지 상태라 움직이지 않아요.", 10.5)]
    assert inv.check_silent(cmds, says) == []


def test_i6_silent_refusal_caught():
    cmds = [inv.Command("조립 시작", 10.0, "refused"), inv.Command("T 조각 줘", 30.0, "started")]
    v = inv.check_silent(cmds, [inv.Say("다른 말", 20.0)])
    assert len(v) == 1 and v[0].rule == "I6"


# ---------------------------------------------------------------- I7
def test_i7_repeat_within_window_caught_once():
    says = [
        inv.Say("T 조각을 들고 기다릴게요.", 1.0),
        inv.Say("T 조각을 들고 기다릴게요.", 5.0),
        inv.Say("T 조각을 들고 기다릴게요.", 9.0),
    ]
    v = inv.check_repeats(says, window_s=20)
    assert len(v) == 1 and v[0].rule == "I7"


def test_i7_numbers_only_difference_is_same_words():
    says = [inv.Say("팔 1 (지금 손끝 237, 473)", 1.0), inv.Say("팔 1 (지금 손끝 238, 470)", 2.0)]
    assert len(inv.check_repeats(says)) == 1


def test_i7_repeat_after_window_or_allowed_ok():
    says = [inv.Say("다 했어요.", 1.0), inv.Say("다 했어요.", 60.0)]
    assert inv.check_repeats(says, window_s=20) == []
    says = [inv.Say("다 했어요.", 1.0), inv.Say("다 했어요.", 2.0)]
    assert inv.check_repeats(says, allow=["다 했어요"]) == []


# ---------------------------------------------------------------- I8
def test_i8_ready_command_started_ok():
    cmds = [inv.Command("T 조각 줘", 0.0, "asked")]
    says = [inv.Say("T 조각을 드릴까요?", 1.0), inv.Say("작업대를 보는 중이에요.", 0.5)]
    assert inv.check_ready(cmds, says) == []


def test_i8_readiness_refusal_caught():
    cmds = [inv.Command("조립 시작", 0.0, "refused", reason="작업대 칸 상태를 모름")]
    v = inv.check_ready(cmds)
    assert len(v) == 1 and v[0].rule == "I8"


def test_i8_folded_arm_refusal_words_caught_even_if_outcome_unclear():
    """접힌 자세에서 시켰더니 "범위 밖 · 준비 자세로 옮길까요?" 로 되물음 (12/09 사용자)."""
    cmds = [inv.Command("T 조각 줘", 0.0, "asked"), inv.Command("응", 5.0, "started")]
    says = [
        inv.Say(
            "팔 1이 매트 확인 범위 밖에 있어요 (지금 손끝 237, 473). 준비 자세로 천천히 옮길까요?",
            1.0,
        )
    ]
    v = inv.check_ready(cmds, says)
    assert len(v) == 1 and "범위 밖" in v[0].what


def test_i8_safety_refusal_and_not_ready_are_ignored():
    cmds = [
        inv.Command("T 조각 줘", 0.0, "refused", reason="로봇 구역 손", safety=True),
        inv.Command("조립 시작", 10.0, "refused", ready=False, reason="카메라 끊김"),
    ]
    says = [inv.Say("작업대 칸 상태를 아직 몰라서 조립을 시작하지 않았어요.", 10.5)]
    assert inv.check_ready(cmds, says) == []


def test_readiness_patterns_match_refusal_table_words():
    for text in (
        "작업대 칸 상태를 아직 몰라요.",
        "작업대 칸 상태를 몰라 다음 조각을 집지 못해요.",
        "손 감지가 안 돌아서 조립을 시작하지 않았어요.",
        "팔 2이 기다리는 자리 쪽 길 밖에 있어요 (x).",
    ):
        assert inv.readiness_refusal(text), text
    for text in ("정지 상태라 움직이지 않아요.", "로봇 구역이나 전달 칸에 손이 보여요."):
        assert not inv.readiness_refusal(text), text
