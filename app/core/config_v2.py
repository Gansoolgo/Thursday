"""한방 v2 설정 읽기 — config/hanbang_v2.yaml (docs/plan/hanbang-v2/design.md 5절).

- 파일에 없는 값은 기본값을 쓴다 (기본값 = 이 파일의 DEFAULTS, 설정 파일 주석과 같다).
- 모양이 틀린 값(숫자 자리에 글자, 범위 밖)은 켜기 전에 ValueError 로 멈춘다.
  잘못된 안전 값(예: 화면 소식 감시 0초)으로 조용히 켜지지 않게 하려는 것이다.
- 화면 서버 주소는 설정으로 바꿀 수 없다. 늘 127.0.0.1 이다 (같은 노트북 밖에서 조작하지 못하게).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "hanbang_v2.yaml"
HOST = "127.0.0.1"  # 바꿀 수 없음
SUPPORTED_WORLDS = ("soma",)  # 한방 v2 는 소마 작업대만 쓴다 (design.md 5절)
# 귀가 듣는 곳: local = 노트북 마이크 직접, browser = 화면(Chrome)이 보낸 소리 (작업 3.4)
MIC_SOURCES = ("local", "browser")
# Whisper 예문: "티 조각초" → "T 조각 줘", "소스디" → "써스데이" (작업 3.4 실험 (6))
ASR_PROMPT = "써스데이, T 조각 줘. 써스데이, L 조각 줘. 녹화 시작해 줘. 사진 찍어 줘."

DEFAULTS: dict = {
    "world": "soma",
    "voice": {
        "wake_words": ["써스데이", "서스데이", "Thursday"],
        "answer_timeout_s": 8.0,
        "threshold_dbfs": -38.0,
        "mic_device": None,
        # 작업 3.4 — 대화처럼 듣기
        "pre_roll_s": 0.3,
        "tail_s": 0.2,
        "follow_up_s": 10.0,
        "barge_in": True,
        "mic_source": "local",
        "join_gap_s": 1.5,
        "gain_to_dbfs": -24.0,
        # 서로 한마디씩 (12/14) — 말 끝 쉼 · 한 마디 최대 길이 · "네?" · 되묻기
        "end_silence_s": 0.8,
        "max_speech_s": 15.0,
        "ack_wake": True,
        "reprompt": True,
        # 음성 인식에 미리 들려주는 예문 (우리 단어). null = 끔
        "asr_prompt": ASR_PROMPT,
        "asr_prompt_max_diff": 0.45,
    },
    "confirm_timeout_s": 10.0,
    # 사람이 시킨 일도 "응" 을 받고 움직일지 (true = 예전 v2). false = D-18 확인 모드 표대로
    # 사람이 시킨 일은 Gate 통과 뒤 바로 실행, 로봇이 먼저 하는 일 · Gate 되묻기만 묻는다
    "confirm_commands": True,
    # 앱(화면 서버)을 켤 때 장치를 다 연결할지 ("다 연결해 줘" 와 같음). 연결만 — 팔은 안 움직임
    "connect_at_start": False,
    # 할 일이 끝나고 이 초 동안 아무 일이 없으면 접힌 자세(fold)로 (R5). 0 = 바로, null = 끔
    "rest_fold_s": None,
    # 앱을 켜고 팔이 연결되면 묻지 않고 접힌 자세로 (12/11 결정)
    "start_fold": False,
    # 사람 구역 · 건넴 띠 · 다른 팔 쪽에 있어도 그 자리에서 들어 스스로 돌아오기 (12/11 결정)
    "fold_anywhere": False,
    # 켤 때 · 정면 카메라가 다시 연결될 때 마커가 이 mm 넘게 틀어졌으면 팔을 막기. null = 끔
    "calib_block_mm": None,
    # 칸 밖 조각이 그대로 있고 로봇 쪽에 손이 이 초 동안 없으면 묻지 않고 칸에 정리 (12/11 결정).
    # null = 끔
    "auto_tidy_s": None,
    "gate": {"max_steps": 12},
    "safety": {
        "heartbeat_s": 3.0,
        "hand_fresh_s": 4.0,
        "eyes_period_s": 0.5,
        "world_period_s": 1.0,
        "world_fresh_s": 10.0,
        "world_by_arm": False,
    },
    "gesture": {"camera": "none"},
    "pico": {"port": None},
    "server": {"port": 8502},
    "record": {"fps": 15, "max_minutes": 10, "min_free_gb": 2.0},
    # 팔마다 대기 자세 = 손끝 매트 좌표 [x, y, z] mm (작업대 좌표 table). null = 끔 (예전 동작)
    "standby": {"follower_1": None, "follower_2": None},
    # 팔마다 접힌 자세 = 손끝 [x, y, z] mm 또는 관절 5개 (도). null = 끔. "팔 접어 줘" 등
    "fold": {"follower_1": None, "follower_2": None},
    # 팔마다 대기 · 접힌 자세(손끝 설정)의 손목 돌림 = 관절 5 (도). null = 손목 그대로 (예전 동작)
    "wrist_roll": {"follower_1": None, "follower_2": None},
    # 집을 때 카메라 보조. 모두 꺼짐 = 지금 방식 그대로
    "camera_assist": {
        "wrist_align": {"follower_1": False, "follower_2": False},
        "side": False,
    },
}
# 대기 자세 손끝 높이 범위 (mm). 아래: 세운 조각(50mm) + 여유 2.5mm 위 — 가는 길의 바닥 기준
# (app/skills/standby.path_floor) 보다 높아야 세운 조각이 있어도 갈 수 있다.
STANDBY_Z_MM = (60.0, 250.0)


@dataclass(frozen=True)
class V2Config:
    world: str
    wake_words: tuple[str, ...]
    answer_timeout_s: float
    threshold_dbfs: float
    mic_device: int | str | None
    confirm_timeout_s: float
    max_steps: int
    heartbeat_s: float
    hand_fresh_s: float
    eyes_period_s: float
    world_period_s: float
    world_fresh_s: float
    world_by_arm: bool
    gesture_camera: str
    pico_port: str | None
    host: str
    port: int
    record_fps: int
    record_max_minutes: float
    record_min_free_gb: float
    # ((팔 id, (x, y, z) mm), ...) — 값을 넣은 팔만. 비어 있으면 대기 자세 기능 꺼짐
    standby: tuple[tuple[str, tuple[float, float, float]], ...] = ()
    # 작업 3.4 — 말 앞뒤 여유 · 이어 말하기 · 끼어들기 · 마이크 출처
    pre_roll_s: float = 0.3
    tail_s: float = 0.2
    follow_up_s: float = 10.0
    barge_in: bool = True
    mic_source: str = "local"
    join_gap_s: float = 1.5
    gain_to_dbfs: float | None = -24.0
    asr_prompt: str | None = ASR_PROMPT
    asr_prompt_max_diff: float = 0.45
    # 서로 한마디씩 (12/14)
    end_silence_s: float = 0.8
    max_speech_s: float = 15.0
    ack_wake: bool = True
    reprompt: bool = True

    # ((팔 id, (손끝 x, y, z) 또는 (관절 5개)), ...) — 값을 넣은 팔만. 비어 있으면 접기 꺼짐.
    # 두뇌는 관절 5개 값으로만 접는다 (손끝 값은 가르친 모양과 달라 부딪힘, 12/09)
    fold: tuple[tuple[str, tuple[float, ...]], ...] = ()
    confirm_commands: bool = True
    connect_at_start: bool = False  # 앱을 켤 때 장치를 다 연결 (12/09 재석 결정, 준비 상태 R)
    rest_fold_s: float | None = None  # 끝난 뒤 이 초 조용하면 접힌 자세로 (R5). 0 = 바로
    start_fold: bool = False  # 켜고 연결되면 묻지 않고 접기 (12/11 결정)
    fold_anywhere: bool = False  # 제 구역 밖에서도 들어서 돌아오기 (standby.far_plan)
    calib_block_mm: float | None = None  # 켤 때 마커가 이만큼 넘게 틀어졌으면 팔 막기 (결정 2-3)
    auto_tidy_s: float | None = None  # 칸 밖 조각 + 로봇 쪽 손이 이 초 없음 → 묻지 않고 정리
    # ((팔 id, 손목 돌림 도), ...) — 값을 넣은 팔만. 없는 팔은 대기 · 접기 때 손목 그대로
    wrist_roll: tuple[tuple[str, float], ...] = ()
    # 손목 맞추기를 켠 것: "팔" (모든 조각) 또는 "팔:조각" (그 조각만). 비어 있으면 맞추지 않음
    wrist_align_arms: tuple[str, ...] = ()
    side_assist: bool = False  # 측면 카메라 보조 (가림 · 칸 확인 · 각도)

    def roll_deg(self, arm_id: str) -> float | None:
        """그 팔의 대기 · 접힌 자세 손목 돌림 (관절 5, 도). 설정하지 않았으면 None."""
        return dict(self.wrist_roll).get(arm_id)

    def standby_mm(self, arm_id: str) -> tuple[float, float, float] | None:
        """그 팔의 대기 자세 손끝 (x, y, z) mm. 설정하지 않았으면 None."""
        return dict(self.standby).get(arm_id)

    def fold_joints(self, arm_id: str) -> tuple[float, ...] | None:
        """그 팔의 접힌 자세: 손끝 (x, y, z) mm 또는 관절 5개 (도). 설정하지 않았으면 None."""
        return dict(self.fold).get(arm_id)


def _merge(base: dict, over: dict, where: str = "") -> dict:
    """기본값 위에 파일 값을 덮는다. 모르는 키는 오타일 수 있으므로 멈춘다."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k not in base:
            raise ValueError(f"모르는 설정 키: {where}{k}")
        if isinstance(base[k], dict):
            if not isinstance(v, dict):
                raise ValueError(f"{where}{k} 는 묶음(키: 값)이어야 합니다")
            out[k] = _merge(base[k], v, f"{where}{k}.")
        else:
            out[k] = v
    return out


def _num(value, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 는 숫자여야 합니다: {value!r}")
    if not lo <= float(value) <= hi:
        raise ValueError(f"{name} 는 {lo}~{hi} 사이여야 합니다: {value}")
    return float(value)


def _int(value, name: str, lo: int, hi: int) -> int:
    """정수 자리. 1.5 처럼 소수부가 있는 값은 조용히 자르지 않고 멈춘다."""
    n = _num(value, name, lo, hi)
    if not n.is_integer():
        raise ValueError(f"{name} 는 정수여야 합니다: {value!r}")
    return int(n)


def _bool(value, name: str) -> bool:
    """켜고 끄는 자리. "false" 같은 글자는 참으로 읽히지 않게 멈춘다."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} 는 true 또는 false 여야 합니다: {value!r}")
    return value


def _source(value, name: str) -> str:
    """카메라 연결 값: none | usb:<번호>. 적은 값만 받는다 (null · 빈 값 · 숫자는 오류)."""
    if not isinstance(value, str):
        raise ValueError(f"{name} 는 none 또는 usb:<번호> 여야 합니다: {value!r}")
    s = value.strip()
    if s == "none":
        return s
    kind, _, num = s.partition(":")
    if kind != "usb" or not (num.isascii() and num.isdigit()):
        raise ValueError(f"{name} 는 none 또는 usb:<번호> 여야 합니다: {value!r}")
    return s


def _standby(table: dict) -> tuple[tuple[str, tuple[float, float, float]], ...]:
    """standby 묶음 → ((팔 id, (x, y, z)), ...). 손끝이 그 팔의 확인 범위 밖이면 멈춘다.

    확인 범위 = 집어 옮기기를 실제 팔로 확인한 매트 네모 (motion.CHECKED_AREA) ± AREA_MARGIN_MM.
    Skill 출발 검사(motion._start_area_problem)와 같은 기준이다. 그 밖에 쉬면 다음 명령의
    출발 검사(OUT_OF_REACH)에 걸린다. 여유를 주는 까닭: 칸 바로 옆(칸 밖)에 쉬어 위 카메라에서
    칸을 가리지 않게 (12/08 실물 시험).
    """
    out = []
    for arm_id, v in table.items():
        if v is None:
            continue
        name = f"standby.{arm_id}"
        if not isinstance(v, list) or len(v) != 3:
            raise ValueError(f"{name} 는 [x, y, z] (mm) 또는 null 이어야 합니다: {v!r}")
        x, y, z = (_num(n, name, -1000, 1000) for n in v)
        _num(z, f"{name} 높이 z", *STANDBY_Z_MM)
        from app.skills import motion  # 확인 범위는 motion 에 한 벌만 둔다

        area = motion.CHECKED_AREA.get(arm_id)
        m = motion.AREA_MARGIN_MM
        if area is None or not motion.inside(area, x, y, m):
            (x0, x1), (y0, y1) = area or ((0, 0), (0, 0))
            raise ValueError(
                f"{name} 손끝 ({x:g}, {y:g}) 가 {arm_id} 확인 범위 밖입니다 "
                f"(x {x0 - m:g}~{x1 + m:g}, y {y0 - m:g}~{y1 + m:g})"
                " — 범위 안 값으로 고치거나 null 로 두세요"
            )
        out.append((arm_id, (x, y, z)))
    return tuple(out)


def _fold(table: dict) -> tuple[tuple[str, tuple[float, ...]], ...]:
    """fold 묶음 → ((팔 id, (손끝 3개 또는 관절 5개)), ...). 숫자 · 개수만 본다.

    받침 가까이인지 · 관절 범위 안인지는 움직이기 전에 Skill(standby.plan_fold) 이 그 팔의
    기구학으로 본다 (설정을 읽을 때는 팔 보정값을 모른다).
    """
    out = []
    for arm_id, v in table.items():
        if v is None:
            continue
        name = f"fold.{arm_id}"
        if not isinstance(v, list) or len(v) not in (3, 5):
            raise ValueError(
                f"{name} 는 손끝 [x, y, z] (mm) · 관절 5개 [j1, j2, j3, j4, j5] (도) 또는 "
                f"null 이어야 합니다: {v!r}"
            )
        lim = 1000 if len(v) == 3 else 180
        out.append((arm_id, tuple(_num(n, name, -lim, lim) for n in v)))
    return tuple(out)


def _wrist_roll(table: dict) -> tuple[tuple[str, float], ...]:
    """wrist_roll 묶음 → ((팔 id, 도), ...). 숫자이고 그 팔의 관절 5 범위 안이어야 한다.

    관절 5 범위 = motion.joint_limits (팔 1 은 케이블 때문에 -70° 까지). 범위 밖 값은
    역기구학이 범위로 잘라 다른 값으로 조용히 가므로 켜기 전에 멈춘다.
    """
    from app.skills import motion  # 관절 범위는 motion 에 한 벌만 둔다

    out = []
    for arm_id, v in table.items():
        if v is None:
            continue
        lo, hi = motion.joint_limits(arm_id)
        out.append((arm_id, _num(v, f"wrist_roll.{arm_id}", lo[4], hi[4])))
    return tuple(out)


def _wrist_align(table: dict) -> tuple[str, ...]:
    """camera_assist.wrist_align 묶음 → ("팔", "팔:조각", ...).

    팔마다 true (모든 조각) · false · 조각 이름 목록 ([soma_l, soma_v]). 모르는 조각 이름은 오타일
    수 있으므로 멈춘다.
    """
    from app.skills.grasp import SHAPES

    out = []
    for arm, on in table.items():
        name = f"camera_assist.wrist_align.{arm}"
        if not isinstance(on, list):
            out += [arm] if _bool(on, name) else []
            continue
        if bad := [p for p in on if p not in list(SHAPES)]:
            raise ValueError(f"{name} 에 모르는 조각: {bad} — {', '.join(SHAPES)} 중에서 고르세요")
        out += [f"{arm}:{piece}" for piece in dict.fromkeys(on)]
    return tuple(out)


def _yes_no(v, name: str) -> bool:
    if not isinstance(v, bool):
        raise ValueError(f"{name} 는 true 또는 false 여야 합니다: {v!r}")
    return v


def from_dict(data: dict | None) -> V2Config:
    """dict(설정 파일 내용) → V2Config. 없는 값은 기본값."""
    if data is not None and not isinstance(data, dict):
        raise ValueError("설정 파일 맨 위는 묶음(키: 값)이어야 합니다")
    c = _merge(DEFAULTS, data or {})
    words = c["voice"]["wake_words"]
    if (
        not isinstance(words, list)
        or not words
        or not all(isinstance(w, str) and w.strip() for w in words)
    ):
        raise ValueError("voice.wake_words 는 빈칸 없는 글자 목록이어야 합니다")
    if not isinstance(c["world"], str) or c["world"].strip() not in SUPPORTED_WORLDS:
        raise ValueError(
            f"world 는 {', '.join(SUPPORTED_WORLDS)} 중 하나여야 합니다: {c['world']!r}"
        )
    mic = c["voice"]["mic_device"]
    if mic is not None and (isinstance(mic, bool) or not isinstance(mic, (int, str))):
        raise ValueError(f"voice.mic_device 는 번호 · 이름 · null 이어야 합니다: {mic!r}")
    tail, end = c["voice"]["tail_s"], c["voice"]["end_silence_s"]
    if isinstance(tail, (int, float)) and isinstance(end, (int, float)) and tail >= end:
        raise ValueError(f"voice.tail_s({tail}) 는 voice.end_silence_s({end}) 보다 짧아야 합니다")
    barge = c["voice"]["barge_in"]
    if not isinstance(barge, bool):
        raise ValueError(f"voice.barge_in 는 true 또는 false 여야 합니다: {barge!r}")
    source = c["voice"]["mic_source"]
    if not isinstance(source, str) or source.strip() not in MIC_SOURCES:
        raise ValueError(
            f"voice.mic_source 는 {' · '.join(MIC_SOURCES)} 중 하나여야 합니다: {source!r}"
        )
    gain = c["voice"]["gain_to_dbfs"]
    if gain is not None:
        gain = _num(gain, "voice.gain_to_dbfs", -40, -6)
    prompt = c["voice"]["asr_prompt"]
    if prompt is not None and (not isinstance(prompt, str) or not prompt.strip()):
        raise ValueError(f"voice.asr_prompt 는 글자 또는 null 이어야 합니다: {prompt!r}")
    rest = c["rest_fold_s"]
    if rest is not None:
        rest = _num(rest, "rest_fold_s", 0, 3600)
    calib_mm = c["calib_block_mm"]
    if calib_mm is not None:
        calib_mm = _num(calib_mm, "calib_block_mm", 5, 100)  # 5 = 알림 기준 (table_calib.WARN_MM)
    tidy = c["auto_tidy_s"]
    if tidy is not None:
        tidy = _num(tidy, "auto_tidy_s", 1, 600)
    pico = c["pico"]["port"]
    if pico is not None and (not isinstance(pico, str) or not pico.strip()):
        raise ValueError(f"pico.port 는 포트 이름 또는 null 이어야 합니다: {pico!r}")
    cfg = V2Config(
        world=c["world"].strip(),
        wake_words=tuple(str(w).strip() for w in words),
        answer_timeout_s=_num(c["voice"]["answer_timeout_s"], "voice.answer_timeout_s", 1, 60),
        threshold_dbfs=_num(c["voice"]["threshold_dbfs"], "voice.threshold_dbfs", -90, -1),
        mic_device=mic,
        confirm_timeout_s=_num(c["confirm_timeout_s"], "confirm_timeout_s", 1, 60),
        max_steps=_int(c["gate"]["max_steps"], "gate.max_steps", 1, 20),
        heartbeat_s=_num(c["safety"]["heartbeat_s"], "safety.heartbeat_s", 0.5, 10),
        hand_fresh_s=_num(c["safety"]["hand_fresh_s"], "safety.hand_fresh_s", 0.5, 10),
        eyes_period_s=_num(c["safety"]["eyes_period_s"], "safety.eyes_period_s", 0.05, 5),
        world_period_s=_num(c["safety"]["world_period_s"], "safety.world_period_s", 0.2, 30),
        world_fresh_s=_num(c["safety"]["world_fresh_s"], "safety.world_fresh_s", 1, 60),
        world_by_arm=_yes_no(c["safety"]["world_by_arm"], "safety.world_by_arm"),
        gesture_camera=_source(c["gesture"]["camera"], "gesture.camera"),
        pico_port=pico.strip() if pico is not None else None,
        host=HOST,
        port=_int(c["server"]["port"], "server.port", 1024, 65535),
        record_fps=_int(c["record"]["fps"], "record.fps", 1, 30),
        record_max_minutes=_num(c["record"]["max_minutes"], "record.max_minutes", 0.1, 120),
        record_min_free_gb=_num(c["record"]["min_free_gb"], "record.min_free_gb", 0, 1000),
        standby=_standby(c["standby"]),
        fold=_fold(c["fold"]),
        wrist_roll=_wrist_roll(c["wrist_roll"]),
        wrist_align_arms=_wrist_align(c["camera_assist"]["wrist_align"]),
        side_assist=_bool(c["camera_assist"]["side"], "camera_assist.side"),
        pre_roll_s=_num(c["voice"]["pre_roll_s"], "voice.pre_roll_s", 0, 1),
        tail_s=_num(c["voice"]["tail_s"], "voice.tail_s", 0, 0.48),
        follow_up_s=_num(c["voice"]["follow_up_s"], "voice.follow_up_s", 0, 60),
        barge_in=barge,
        mic_source=source.strip(),
        join_gap_s=_num(c["voice"]["join_gap_s"], "voice.join_gap_s", 0, 3),
        gain_to_dbfs=gain,
        asr_prompt=prompt.strip() if prompt is not None else None,
        asr_prompt_max_diff=_num(
            c["voice"]["asr_prompt_max_diff"], "voice.asr_prompt_max_diff", 0, 1
        ),
        end_silence_s=_num(c["voice"]["end_silence_s"], "voice.end_silence_s", 0.3, 2),
        max_speech_s=_num(c["voice"]["max_speech_s"], "voice.max_speech_s", 3, 30),
        ack_wake=_bool(c["voice"]["ack_wake"], "voice.ack_wake"),
        reprompt=_bool(c["voice"]["reprompt"], "voice.reprompt"),
        confirm_commands=_yes_no(c["confirm_commands"], "confirm_commands"),
        connect_at_start=_yes_no(c["connect_at_start"], "connect_at_start"),
        rest_fold_s=rest,
        start_fold=_yes_no(c["start_fold"], "start_fold"),
        fold_anywhere=_yes_no(c["fold_anywhere"], "fold_anywhere"),
        calib_block_mm=calib_mm,
        auto_tidy_s=tidy,
    )
    if cfg.eyes_period_s * 2 > cfg.hand_fresh_s:
        # 손 감지 주기가 신선한 시간의 절반을 넘으면, 멀쩡히 돌아도 작업이 늘 멈춘다
        raise ValueError(
            f"safety.eyes_period_s({cfg.eyes_period_s}) 의 2배가 "
            f"safety.hand_fresh_s({cfg.hand_fresh_s}) 를 넘으면 안 됩니다"
        )
    return cfg


def _strict_loader():
    """같은 키가 두 번 나오면 멈추는 YAML 읽기 (앞 값이 조용히 사라져 검증을 피하지 않게)."""
    import yaml

    class Strict(yaml.SafeLoader):
        pass

    def construct(loader, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in seen:
                raise ValueError(f"설정 파일에 같은 키가 두 번 있습니다: {key}")
            seen.add(key)
        return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)

    Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct)
    return Strict


def load(path: str | Path = CONFIG_PATH) -> V2Config:
    """설정 파일을 읽는다. 파일이 없으면 기본값만으로."""
    import yaml

    p = Path(path)
    if not p.exists():
        return from_dict(None)
    return from_dict(yaml.load(p.read_text(encoding="utf-8"), Loader=_strict_loader()))
