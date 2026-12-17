"""한방 v2 실행에 필요한 것을 만든다: 장치 모음 → 두뇌 → 화면 서버 (작업 2.1).

- 실장비: `Hub()` 가 config/devices.yaml · 이 PC 의 짝 맞추기를 읽는다.
- `--mock`: 가짜 팔 4 · 가짜 카메라로 돈다. 맥에서 화면을 개발 · 확인할 때 쓴다.
  v1 의 이름 · 짝 맞추기 파일은 읽지 않는다 (빈 임시 경로를 준다).
"""

from __future__ import annotations

import dataclasses
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from app.core import brain as br
from app.core.config_v2 import V2Config
from app.core.eventlog import EventLog
from app.core.recorder import Recorder
from app.core.speech_style import SpeechStyle
from app.hw import hub as hb
from app.hw import robot as rb
from app.hw.mock_arm import MockSO101Arm
from app.hw.mock_camera import MockCamera
from app.hw.pico import MockPico, PicoMonitor

LOG_DIR = Path(__file__).resolve().parents[3] / "logs" / "hanbang2"  # .gitignore 의 logs/ 안
# Pico 초록 버튼으로 앱을 끝낼 때 남기는 표시. 다시 켠 앱이 읽고 지운다 (12/17)
PICO_RESTART_MARK = LOG_DIR.parent / "pico_restart.mark"
PICO_RESTART_MAX_S = 180.0  # 이보다 오래된 표시는 다시 켠 것으로 보지 않는다 (런처가 바로 켬)
MOCK_CAMERAS = {"left": "usb:1", "right": "usb:2", "side": "usb:3", "top": "usb:4"}
# --mock 팔로워의 시작 자세 (관절 6개, 마지막은 집게 %). 관절이 모두 0° 이면 손끝이 매트 (16, 153)
# 높이 256mm 로 확인한 범위(app/skills/motion.CHECKED_AREA) 밖이라 Skill 이 OUT_OF_REACH 로 멈춘다.
# 팔 1: 확인 범위 가운데 (175, 317.5) 위 60mm 를 IK(app/skills/ik.mat_to_joints, 방향 0°)로 구한 값.
# 팔 2 는 확인 범위가 아직 없어 Skill 이 쓰지 않으므로 그대로 둔다.
MOCK_START_JOINTS = {"follower_1": [-42.6, 17.3, -13.6, 95.0, 56.1, 0.0]}
# --mock 팔로워의 집게는 닫으면 이 값(%)에서 멈춘다 — 늘 조각을 쥔 것처럼 (가짜 팔은 조각이 없어
# 끝까지 닫히면 Skill 이 GRASP_FAILED 로 본다). 닫기 5 · 열기 40 사이, 판정 여유 3 보다 넉넉히.
MOCK_GRIP_HOLD_PCT = 15.0
# 작업대 보기: 팔이 멈추고 이만큼 지나 찍힌 위 카메라 화면부터 쓴다 (카메라 지연 · 흔들림, R6-F2)
WORLD_SETTLE_S = 0.5
# 관절이 이보다 많이 바뀌면 팔이 움직인 것 (엔코더 잡음 0.1° 대보다 넉넉히)
MOTION_TOL_DEG = 1.0
# 손 정지 판단: 이 시간 안에 움직임을 본 팔은 아직 움직이는 것으로 본다 (D-20, 손 감지 0.5초의 2배)
HAND_MOVING_S = 1.0
# 손바닥 모델 결과를 MediaPipe 손에 붙여도 되는 나이 (위 카메라 화면 시각 차이, 초). 더 낡으면
# 손바닥을 모르는 것으로 본다 — 손바닥 추론은 손 정지와 따로 돈다 (Codex: 정지를 늦추지 않게)
PALM_MAX_AGE_S = 0.3
# 건네는 동안 손바닥 · 그리퍼 도착을 볼 때 (palm_look) 위 카메라 화면이 지금보다 이만큼 넘게
# 낡았으면 안 보이는 것으로 본다 (휘성 spikes/hand3/palm_handover.py FRESH_S 와 같은 값)
PALM_LOOK_MAX_AGE_S = 0.6
# 화면에 그릴 손바닥 윤곽 (판단에는 안 씀). 이보다 낡으면 그리지 않는다
PALM_VIEW_MAX_AGE_S = 0.5
PALM_SIDE_MAX_AGE_S = 1.0
PALM_SIDE_PERIOD_S = 0.2  # 측면 손바닥은 화면용이라 천천히 (위 카메라 손바닥 추론을 덜 방해하게)
GIVE_TOP_KEEP = 20  # 손 높이 재기용으로 들고 있는 위 카메라 손바닥 결과 수 (약 1초)
PALM_SIDE_IDLE_S = 3.0  # 이만큼 아무도 측면 그림을 안 찾으면 측면 추론을 쉰다


COVER_HIST_S = (
    5.0  # 칸 가림 판단용으로 손바닥 · MediaPipe 결과를 쌓아 두는 시간 (판독 1~2초보다 길게)
)


def _keep(hist: list, t: float, value) -> None:
    """(시각, 값) 을 쌓고 COVER_HIST_S 보다 오래된 것은 버린다 (손 감지 · 손바닥 스레드가 씀)."""
    hist.append((t, value))
    while hist and t - hist[0][0] > COVER_HIST_S:
        hist.pop(0)


def _nearest(hist: list, ts: float):
    """ts 에 가장 가까운 (시각, 값). PALM_MAX_AGE_S 보다 멀면 None."""
    best = min(list(hist), key=lambda e: abs(e[0] - ts), default=None)
    return best if best is not None and abs(best[0] - ts) <= PALM_MAX_AGE_S else None


def _pair_at(palm_hist: list, mp_hist: list, ts: float):
    """World State 화면 시각 ts 에 맞는 (손바닥 결과, MediaPipe 결과) 한 쌍. 둘 다 ts 에서
    PALM_MAX_AGE_S 안이고 서로도 PALM_MAX_AGE_S 안이어야 한다 (Codex 12/12 F1 재검토:
    ts 앞뒤로 갈라진 두 결과는 서로 다른 순간이라 짝을 맞출 수 없다). 없으면 None."""
    last, mp = _nearest(palm_hist, ts), _nearest(mp_hist, ts)
    if last is None or last[1] is None or mp is None:
        return None
    if abs(last[0] - mp[0]) > PALM_MAX_AGE_S:
        return None
    return last, mp


def _hand_uv(h) -> tuple[float, float]:
    """MediaPipe 손 하나 → 픽셀 (u, v). (u, v) 묶음이든 dict 든 읽는다."""
    u, v = (h["u"], h["v"]) if isinstance(h, dict) else (h[0], h[1])
    return float(u), float(v)


def mock_devices() -> dict:
    """가짜 장치 설정: 팔 4 (포트 이름만) · 카메라 4 (손짓 카메라는 설정값 gesture.camera)."""
    robots = {
        slot: {"port": f"MOCK-{slot}", "id": arm_id}
        for slot, (_, _, arm_id) in hb.ARM_SLOTS.items()
    }
    return {"robots": robots, "cameras": dict(MOCK_CAMERAS)}


def build_mock_hub(cfg: V2Config) -> hb.Hub:
    scratch = Path(tempfile.gettempdir()) / "hanbang-v2-mock"  # 없는 경로 = 이름 · 짝 없음
    return hb.Hub(
        arm_factory=lambda port, role, arm_id: MockSO101Arm(
            port,
            role,
            arm_id,
            joints=MOCK_START_JOINTS.get(arm_id) if role == "follower" else None,
            grip_hold_pct=MOCK_GRIP_HOLD_PCT if role == "follower" else None,
            release_on_open=role == "follower",  # 놓으면 조각이 빠진다 (빈 집게 닫기)
        ),
        cam_factory=lambda src: MockCamera(index=int(src.partition(":")[2] or 0)),
        find_ports=lambda: [rb.PortInfo(f"MOCK-{slot}", "가짜 포트") for slot in hb.ARM_SLOTS],
        devices=mock_devices(),
        gesture_source=cfg.gesture_camera,
        names_path=scratch / "names.yaml",
        pairs_path=scratch / "cam_pairs.yaml",
    )


def mark_pico_restart(path: Path = PICO_RESTART_MARK) -> None:
    """Pico 초록 버튼으로 끝낸다고 적어 둔다 (못 적어도 앱 끄기는 그대로)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{time.time():.3f}", encoding="utf-8")
    except OSError:
        pass


def took_pico_restart(path: Path = PICO_RESTART_MARK, max_s: float = PICO_RESTART_MAX_S) -> bool:
    """방금 Pico 초록 버튼으로 다시 켠 앱인가. 표시는 읽은 뒤 지운다 (한 번만 참)."""
    try:
        t = float(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        t = None
    try:
        path.unlink()
    except OSError:
        pass
    # 적을 때 소수 셋째 자리로 반올림해 바로 읽으면 조금 미래일 수 있다 (CI 12/17)
    return t is not None and -1.0 <= time.time() - t <= max_s


def build_hub(cfg: V2Config, *, mock: bool) -> hb.Hub:
    if mock:
        return build_mock_hub(cfg)
    # 손짓 카메라는 허브의 gesture 자리가 한 번만 연다 (설정 탭 미리보기도 그 자리를 본다).
    # 손짓 스레드는 build_gesture 의 HubCamera 로 그 자리의 화면을 읽는다 — 직접 열지 않는다.
    return hb.Hub(gesture_source=cfg.gesture_camera)


def _world_why(world) -> str | None:
    """작업대 보기가 지금 결과를 못 내는 까닭 (녹화 기록용)."""
    if world is None:
        return None
    why = getattr(world, "why", None)
    return why() if why is not None else getattr(world, "reason", None)


def build_brain(
    cfg: V2Config,
    hub: hb.Hub,
    *,
    log_dir: Path | None = LOG_DIR,
    record_dir: Path | None = None,
    voice: Callable | None = None,
    gesture: Callable | None = None,
    eyes: Callable | None = None,
    world: Callable | None = None,
    cube: Callable | None = None,
) -> br.Brain:
    """두뇌. 부품은 실제(계획기 · Gate · Skill). World State 는 world 가 주는 작업대 보기 결과다.

    사건 기록은 log_dir/<날짜>.jsonl 에 덧붙고 (None 이면 메모리에만), 모터 온도는 장치 모음이
    잴 때마다 사건 기록으로 간다 (기록 · 그래프 탭). 연결하기 전에 불러야 팔 일꾼이 이 길을 쓴다.
    녹화 · 사진은 record_dir (기본 logs/hanbang2) 아래 recordings · photos 에 남는다.
    voice: (두뇌) → 귀 · 입 스레드(VoiceLoop). 주면 두뇌의 말하기가 그 입으로 간다.
    gesture: (두뇌) → 손짓 스레드(GestureLoop). 두뇌는 이 값을 스냅숏에 싣기만 한다.
    eyes: (두뇌) → 위 카메라 손 감지 스레드(EyesLoop). 두뇌의 eyes() 를 불러 안전 3 · 4 를 잇는다.
    world: (두뇌) → 작업대 보기(WorldLoop · SampleWorld, 작업 4.4). 없으면 World State 없음(None)
        → 로봇은 화면을 기다리고, 계속 없으면 다시 요청하라고 안내한다. Skill 실행은 첫 Skill 직전에
        Gate 가 본 World State 를 world.check 로 다시 확인하고 (R6-F5), 놓은 뒤 확인 · 다음 단계는
        world.observe 로 팔이 멈춘 뒤 찍힌 새 화면을 기다린다 (R6-F1).
    cube: (두뇌) → 소마 큐브 판독(CubeLoop · SampleCube, #235). 화면에 판독 결과를 보이고,
        실장비 판독은 조립 흐름에도 잇는다 (attach_cube).
    스레드는 화면 서버가 켜질 때 시작한다.
    """
    log = EventLog(log_dir=log_dir)
    if hub.on_temps is None:
        hub.on_temps = log.add_temps
    # 팔 움직임 기록 (보낸 명령 · 실제 관절값 · 부하, logs/hanbang2/motion-날짜.jsonl, 12/11 팔 튐).
    # 진짜 팔일 때만 — 가짜 팔(--mock · 시험)은 기록하지 않는다
    if hub.motion_log is None and log_dir is not None and hub.arm_factory is rb.SO101Arm:
        from app.hw.motion_log import MotionLog

        hub.motion_log = MotionLog(log_dir)
    base = Path(record_dir) if record_dir is not None else LOG_DIR
    holder: dict = {}
    recorder = Recorder(
        hub,
        root=base / "recordings",
        photos_dir=base / "photos",
        fps=cfg.record_fps,
        max_minutes=cfg.record_max_minutes,
        min_free_gb=cfg.record_min_free_gb,
        world=lambda: holder["brain"].parts.world_state(),
        hands=lambda: list(holder["brain"].hands),
        world_reason=lambda: _world_why(holder.get("world")),
    )

    def world_state() -> dict | None:
        w = holder.get("world")
        return None if w is None else w.latest()

    def observe(cancelled=None) -> dict | None:
        """놓은 뒤 확인 · 다음 단계: 팔이 멈춘 뒤 새 화면을 기다린다."""
        w = holder.get("world")
        return None if w is None else w.observe(cancelled=cancelled)

    def run_steps(steps, ws, arms, cancelled):
        from app.core.types import SkillResult
        from app.skills import registry

        # Gate 뒤 작업 시작을 기다리는 사이 낡았을 수 있다 → 첫 Skill 직전에 다시 본다 (R6-F5)
        w = holder.get("world")
        why = None if w is None else w.check(ws)
        if why is not None:
            t = time.time()
            return [SkillResult("HOLD", "STATE_INVALID", {"reason": why}, t, t)]
        return registry.run_steps(steps, ws, arms, cancelled, observe=observe, make=make)

    # 대기 자세(config standby)가 있는 팔은 놓은 뒤 그 자리에서 쉰다 (없으면 Skill 기본값).
    # 손목 돌림(config wrist_roll)이 있으면 쉬는 자리에서도 그 손목으로 (12/08)
    standby = dict(cfg.standby)
    rolls = dict(cfg.wrist_roll)

    def make(name, arms, obs):
        from app.skills import pick_place as pk
        from app.skills import registry

        setups = pk.setups_with_standby(standby, rolls=rolls) if standby else None
        posture = None
        # 확실히 모르는 물체가 있으면 쥔 조각을 덜 들지도, 기울여 집지도 않게 (결정 13 · 14)
        sees_all = world_sees_all(holder.get("world"))
        if name == "pick_place":  # 비전이 맞춘 자세 → 그 조각을 집고, 옆 조각 모양도 안다 (#16)
            posture = vision_posture(holder.get("world"))
        kw = {"setups": setups, "posture": posture, "sees_all": sees_all}
        return registry.make_skill(name, arms, obs, **kw)

    parts = dataclasses.replace(
        br.default_parts(cfg, world_state=world_state),
        run_steps=run_steps,
        observe=observe,  # 접힌 팔을 편 뒤 새 화면 기다리기 (R3)
    )
    brain = br.Brain(
        hub,
        parts,
        config=cfg,
        eventlog=log,
        recorder=recorder,
        speak=lambda text: holder["voice"].say(text) if holder.get("voice") else None,
        speech_style=SpeechStyle(),  # 소리로 낼 말만 짧게 (#280, 화면 글자는 그대로)
    )
    holder["brain"] = brain
    attach_assembly(brain, wrist_aligner(cfg, hub))
    keep_going(brain)
    if voice is not None:
        brain.voice = holder["voice"] = voice(brain)
    if gesture is not None:
        brain.gesture = gesture(brain)
    if eyes is not None:
        brain.eyes_loop = eyes(brain)
    if world is not None:
        brain.world_loop = holder["world"] = world(brain)
        if cfg.world_by_arm and getattr(brain, "assembly", None) is not None:
            # 한 팔이 움직여도 다른 팔은 자기 쪽 화면으로 이어 간다 (결정 1-3)
            brain.assembly.world_by_arm = lambda: holder["world"].latest(by_arm=True)
    if cube is not None:
        brain.cube_loop = cube(brain)
        attach_cube(brain)
    return brain


def keep_going(brain, on: bool | None = None) -> None:
    """config/grasp.yaml keep_going: 소프트웨어 정지 없이 이어 감 (12/16 사용자, 정지는 Pico)."""
    from app.core import grasp_config

    rules = grasp_config.load()
    if on is None:
        on = rules.keep_going
    brain.hand_stops = not on
    a = getattr(brain, "assembly", None)
    if a is not None:
        a.keep_going = on
        a.palm_fixed = rules.palm_fixed  # 처음 본 손바닥 자리에 고정해 놓기 (12/17)
        a.fold_after_miss = rules.fold_after_miss  # 못 집으면 접었다가 다시 보고 집기 (12/17)


SIDE_TARGETS = 3  # 조립 중 측면으로 늘 다시 맞출 조각 수 (곧 집을 조각, 화면 순위 위에서부터)


def side_targets(brain, keep: int = SIDE_TARGETS) -> list[str] | None:
    """측면 도움이 늘 확인할 조각: 조립 중 화면이 곧 건넬 조각 ("soma_x"). None 이면 모든 조각.

    빈 큐브면 화면이 뽑아 둔 첫 조각부터, 그다음은 판독 화면 순위 (next_moves) 에서 아직 안 건넨
    조각. 조립 중이 아니거나 화면 순위가 없으면 None (사람 명령으로 집을 수 있어 모두 본다).
    나머지 조각은 측면으로 보지 않고, 위에서 헷갈리면 차례가 올 때까지 집지 않음으로 둔다
    (12/16 — 모두 맞추면 한 장에 4초 넘게 걸림).
    """
    a = getattr(brain, "assembly", None)
    rank = getattr(a, "screen_rank", None)
    if a is None or not getattr(a, "active", False) or rank is None:
        return None
    busy = {p for p, _ in a.holding.values()} | {j.piece for j in a.jobs.values() if j.piece}
    done = set(a.placed) | busy | set(a.excluded)
    want: list[str] = []
    opening = getattr(a, "screen_opening", None)
    if not a.placed and not busy and opening is not None:
        first = opening(None)
        if first:
            want.append(first)
    seen = dict(getattr(a.bench, "seen", None) or {})
    want += [p for p in rank(seen) if p not in done and p not in want]
    return want[:keep]


def attach_cube(brain) -> None:
    """큐브 판독 스레드의 마지막 판독을 조립 흐름에 잇는다 (grasp-rules-relax 결정 6).

    실장비 판독(CubeLoop.latest)만 잇는다. 가짜 장비(SampleCube)는 조립과 상관없는 순서로 놓는
    흉내라 잇지 않는다 — 조립은 예전처럼 조각 종류만으로 고른다.
    """
    asm_ = getattr(brain, "assembly", None)
    latest = getattr(getattr(brain, "cube_loop", None), "latest", None)
    if asm_ is not None and callable(latest):
        from app.core.cube_advisor import CubeAdvisor

        asm_.cube = latest
        asm_.cube_why = getattr(brain.cube_loop, "stalled", None)
        asm_.advisor = CubeAdvisor()
        from app.ui.v2.cube import CubeLoop, next_moves

        if isinstance(brain.cube_loop, CubeLoop):

            def delivery_queue():
                if not getattr(asm_, "active", False):
                    return ()
                aside = getattr(asm_, "aside", ())
                skip = getattr(asm_, "screen_skip", ())
                return tuple(p for p in asm_.placed if p not in aside) + tuple(
                    p for p in asm_.order if p not in skip
                )

            brain.cube_loop.delivery_queue = delivery_queue
            # 빈 큐브의 첫 조각: 화면에 뽑아 둔 조각을 팔도 건넨다 (12/16)
            asm_.screen_opening = brain.cube_loop.opening
            brain.cube_loop.given_order = lambda: tuple(getattr(asm_, "placed", ()))
            asm_.screen_rank = lambda seen: [
                "soma_" + m["piece"].lower() for m in next_moves(seen, keep=7)
            ]
            # 판독기 주도 조립: 조립 흐름도 판독기의 같은 계획을 따른다 (다음 조각 · 건넬 차례)
            asm_.plan = getattr(brain.cube_loop, "plan", None)


def warm_llm() -> threading.Thread | None:
    """언어 모델(Phi)을 뒤에서 미리 읽는다. 첫 대답 · 계획이 모델 읽기(8~10초)로 늦지 않게.

    모델이 없으면 None. 읽다 실패해도 조용히 넘어간다 (처음 쓸 때 다시 읽고, 그때 이유가 남는다).
    """
    from app.ui import ai

    path = ai.model_path("llm")
    if path is None:
        return None

    def work() -> None:
        try:
            from app.vision import backend

            backend.llm_warm(path, ai.default_device("llm"))
        except Exception:  # 미리 읽기는 덤 — 실패해도 앱은 그대로 켠다
            pass

    t = threading.Thread(target=work, name="llm-warm", daemon=True)
    t.start()
    return t


def build_voice(cfg: V2Config, *, mock: bool) -> Callable:
    """귀 · 입 스레드를 만드는 함수 (두뇌를 받아 VoiceLoop 을 돌려준다).

    실장비: 노트북 마이크 · Whisper(app.ui.ai.transcribe) · Windows 한국어 음성.
    --mock: 마이크 없이 입만 (소리 대신 기록하는 가짜 말하기). 모델 · 마이크는 쓸 때 처음 불러온다.
    """
    from app.core.voice_loop import VoiceLoop
    from app.hw import speaker as spk

    def make(brain) -> VoiceLoop:
        kw = dict(
            wake_words=cfg.wake_words,
            answer_timeout_s=cfg.answer_timeout_s,
            threshold_dbfs=cfg.threshold_dbfs,
            mic_device=cfg.mic_device,
            pre_roll_s=cfg.pre_roll_s,
            tail_s=cfg.tail_s,
            follow_up_s=cfg.follow_up_s,
            barge_in=cfg.barge_in,
            join_gap_s=cfg.join_gap_s,
            gain_to_dbfs=cfg.gain_to_dbfs,
            end_silence_s=cfg.end_silence_s,
            max_speech_s=cfg.max_speech_s,
            ack_wake=cfg.ack_wake,
            reprompt=cfg.reprompt,
        )
        if mock:
            return VoiceLoop(brain, speaker=spk.make_speaker("mock"), **kw)

        from app.hw.microphone import open_microphone

        browser = None
        if cfg.mic_source == "browser":  # 화면(Chrome)이 보낸 소리 (작업 3.4)
            from app.hw.browser_mic import BrowserMic

            browser = BrowserMic()

        def transcribe(wav: bytes) -> dict:
            from app.ui import ai  # 모델은 처음 말을 알아들을 때 읽는다

            return ai.transcribe(wav, prompt=cfg.asr_prompt, max_diff=cfg.asr_prompt_max_diff)

        loop = VoiceLoop(
            brain,
            open_mic=browser or open_microphone,
            transcribe=transcribe,
            speaker=spk.make_speaker(),
            **kw,
        )
        loop.browser_mic = browser  # 서버 /ws/mic 가 여기에 소리를 넣는다
        return loop

    return make


def build_eyes(cfg: V2Config, hub: hb.Hub, *, mock: bool) -> Callable:
    """위 카메라 손 감지 스레드를 만드는 함수 (두뇌를 받아 EyesLoop 을 돌려준다, 작업 4.8).

    화면은 허브의 위 카메라("top")가 들고 있는 마지막 장, 모델은 app/vision 의 추론 백엔드 한 곳
    (손 모델 위치는 v1 과 같다). --mock: 모델 없이 손이 없는 것으로 알린다 (가짜 카메라 화면 기준).
    카메라 · 모델은 쓸 때 처음 불러온다.
    """
    from app.core.eyes_loop import EyesLoop

    def frame() -> tuple:
        # 시각을 화면보다 먼저 읽는다: 읽는 사이 새 화면이 와도 화면은 그 시각보다 같거나 새롭다.
        # (화면을 먼저 읽으면 옛 화면에 새 시각이 붙어 낡은 손을 신선하다고 믿는다)
        t = hub.frame_time("top")
        rgb, _ = hub.frame("top")
        seen["frame_t"] = t or None  # 손 감지가 이제 볼 화면의 시각 — 손바닥 결과를 이것과 견준다
        return rgb, (t or None)

    seen: dict = {}  # 마지막으로 손을 찾은 화면 크기 (너비, 높이) — 구역 판단이 H 를 믿을지
    # 손바닥 모델 (손 위 건네기 자리, #38): 손 감지가 처음 돌 때 따로 스레드를 띄워 새 화면마다
    # 돌린다. "last" = (화면 시각, 손바닥 손 목록). 모델이 없으면 "missing" = True
    palm: dict = {}

    def load_palm() -> None:
        """손바닥 모델을 찾는다 (설정 읽기 · 파일 확인만, 모델은 처음 부를 때 올림).
        없으면 palm["missing"] — 첫 화면부터 예전처럼 MediaPipe 손만 (스레드도 띄우지 않음)."""
        try:
            from app.vision.palm import default_palm_finder

            palm["run"] = default_palm_finder()
        except Exception as e:  # 설정이 깨져도 손 감지(정지)는 계속
            palm["run"], palm["error"] = None, f"{type(e).__name__}: {e}"
        if palm["run"] is None:
            palm["missing"] = True

    def find_palms(rgb):
        """손바닥 모델 손 목록. 실패하면 None (→ 그 화면은 손바닥을 모름)."""
        try:
            out = palm["run"](rgb)
        except Exception as e:  # 손바닥 모델이 깨져도 손 감지(정지)는 계속 — 손바닥 정보만 없음
            palm["error"] = f"{type(e).__name__}: {e}"
            return None
        palm.pop("error", None)
        return out

    def palm_loop() -> None:
        """새 위 카메라 화면마다 손바닥을 찾아 palm["last"] 에 둔다."""
        # 그리퍼 도착을 아는 모델(v3)인지 첫 결과보다 먼저 정한다 — 결과가 있어야 건네기를 시작한다
        try:
            palm["arrival"] = bool(getattr(palm["run"], "sees_arrival", lambda: False)())
        except Exception as e:  # 모르면 도착을 요구하는 쪽 (열지 않는 쪽) 으로
            palm["arrival"], palm["error"] = True, f"{type(e).__name__}: {e}"
        done = 0.0
        while True:
            t = hub.frame_time("top")
            if not t or t == done:
                time.sleep(0.02)
                continue
            rgb, depth = hub.frame("top")
            if rgb is None:
                time.sleep(0.02)
                continue
            out = find_palms(rgb)
            done = t
            if "give" in palm:  # 손 높이 재기를 켰을 때만 (결정 20) — 사진과 같은 때의 깊이
                palm["top"] = [*palm.get("top", ())[-(GIVE_TOP_KEEP - 1) :], (t, out, depth)]
            palm["last"] = (t, out)
            _keep(palm.setdefault("hist", []), t, out)  # 칸 가림 판단이 판독 화면 때 결과를 찾게
            if out is None:
                time.sleep(0.2)  # 깨진 모델을 쉬지 않고 다시 부르지 않게

    def palms_now() -> tuple[list[dict], bool] | None:
        """지금 화면에 붙일 (손바닥 손 목록, 아는가). 모델이 없으면 None (palm 키 없이 예전처럼).
        아직 결과가 없거나 낡았거나 실패했으면 ([], False) — 손바닥을 모름: 건네기를 시작하지
        않고, 놓기 직전이면 놓지 않는다 (가려서 못 본 손과 다르게, Codex F2)."""
        if "run" not in palm:
            load_palm()
        if palm.get("missing"):
            return None
        if "thread" not in palm:
            palm["thread"] = threading.Thread(target=palm_loop, name="palm", daemon=True)
            palm["thread"].start()
        last = palm.get("last")
        if last is None or last[1] is None:
            return [], False
        # 손 감지(MediaPipe)가 실제로 본 화면의 시각과 견준다 — 가장 새 화면이 아니라 (Codex R-F2).
        # 손바닥 결과는 그 손 화면과 PALM_MAX_AGE_S 안이어야 붙인다
        t = seen.get("frame_t") or hub.frame_time("top")  # (frame 을 거치지 않은 시험 호출)
        return (last[1], True) if t and abs(t - last[0]) <= PALM_MAX_AGE_S else ([], False)

    def palm_look(judge: Callable | None):
        """지금 보이는 손바닥 · 그리퍼 도착 (놓을 곳 기준 매트 mm, assembly.PalmLook).

        그리퍼 도착을 모르는 모델이면 None. 결과가 없거나 낡았거나 mm 로 못 옮기면 빈 것 (안 보임).
        좌표는 손 구역 판단기(judge)가 palm_mm 을 만드는 길 그대로다 (보정 · 다시 맞추기 포함).
        도착 상자도 손바닥 높이에 있어 같은 palm_offset_mm 을 더한다.
        """
        from app.core.assembly import PalmLook

        if not palm.get("arrival"):
            return None
        last = palm.get("last")
        if judge is None or last is None or last[1] is None:
            return PalmLook()
        if not 0 <= time.time() - last[0] <= PALM_LOOK_MAX_AGE_S:
            return PalmLook()

        def to_mm(points: list[dict]) -> tuple:
            views = judge(points)
            return tuple(v["palm_mm"] for v in views or [] if v.get("palm_mm") is not None)

        # 손바닥은 손 중심(u, v)도 같이 준다 — 보정할 팔은 손 중심 x 로 고른다 (Codex R-F4)
        palms = [h for h in last[1] if h.get("palm") is not None]
        grips = [{"u": u, "v": v, "palm": (u, v)} for u, v in getattr(last[1], "grips", ())]
        return PalmLook(to_mm(palms), to_mm(grips), last[0])

    def palm_view() -> list[dict] | None:
        """화면에 그릴 위 카메라 손바닥 모델 손 (판단에는 안 씀, 손바닥 스레드 결과를 읽기만).
        모델이 없거나 아직 안 불렀으면 None (예전처럼 손 원만), 결과가 없거나 낡았으면 []."""
        if "run" not in palm or palm.get("missing"):
            return None
        last = palm.get("last")
        t = hub.frame_time("top")
        if last is None or last[1] is None or not t or abs(t - last[0]) > PALM_VIEW_MAX_AGE_S:
            return []
        return last[1]

    # 칸 가림 판단용 위 카메라 보정 (매트 mm → 픽셀). 처음 쓸 때 읽고, 다시 맞추면 비운다
    # gen 은 다시 맞출 때마다 늘린다 — 옛 보정을 읽던 판단이 그 결과를 캐시에 넣지 않게 (F2)
    top_h: dict = {"gen": 0}
    top_h_lock = threading.Lock()  # gen 비교 · 저장 · 비우기만 잡는다 (파일 읽기는 밖에서)

    def slot_covered(slot: dict, ts: float | None) -> bool | None:
        """전달 칸이 지금 손에 가렸나 (두뇌 _watch_handover 가 부름). 손바닥 모델 손 윤곽
        (손바닥 위 · 손등 · 쥔 손)이 칸 사각형과 화면에서 겹치면 True, 안 겹치면 False.

        ts 는 World State 화면 시각이다. 판독이 1~2초 걸리므로 최신 결과가 아니라 그 화면에 가장
        가까운 손바닥 결과 · MediaPipe 결과를 쓴다 (최근 COVER_HIST_S 동안 쌓아 둠, Codex F1).
        모르면 None (→ 두뇌가 손 거리로 판단): 손바닥 모델이 없음 · 그 화면에서 PALM_MAX_AGE_S
        안의 손바닥 · MediaPipe 결과가 없음 · 그때 MediaPipe 가 본 손 중 손바닥 모델 손과 짝이
        없는 손이 있음 (손바닥 모델이 놓친 손이 칸을 가렸을 수 있다) · 보정 · 칸 정보가 없음.
        """
        import numpy as np

        from app.vision import palm as pm

        if "run" not in palm or palm.get("missing"):
            return None
        if not ts:
            return None
        got = _pair_at(palm.get("hist") or [], seen.get("mp") or [], ts)
        if got is None:
            return None
        last, mp = got
        if any(i is None for i in pm.pair(mp[1], last[1])):
            return None
        with top_h_lock:
            gen, inv, size = top_h["gen"], top_h.get("H"), top_h.get("size")
            loaded = "H" in top_h
        if not loaded:
            try:
                from app.vision import world_state as vw

                H, size, _ = vw.load_top_h()
                inv = None if H is None else np.linalg.inv(np.asarray(H, float))
            except Exception:
                inv, size = None, None
            with top_h_lock:
                if top_h["gen"] != gen:
                    return None  # 읽는 동안 다시 맞췄다 — 옛 보정일 수 있어 쓰지도 넣지도 않는다
                top_h["H"], top_h["size"] = inv, size
        center, dims = slot.get("center_mm"), slot.get("size_mm")
        if inv is None or not size or not center or not dims:
            return None
        cx, cy, w, h = float(center[0]), float(center[1]), float(dims[0]), float(dims[1])
        corners = [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2), (cx + w / 2, cy + h / 2)]
        corners.append((cx - w / 2, cy + h / 2))
        pts = np.column_stack([np.asarray(corners), np.ones(4)]) @ inv.T
        px = pts[:, :2] / pts[:, 2:3]
        hands = last[1]
        shape = next((x["mask"].shape for x in hands if x.get("mask") is not None), None)
        if shape is None:
            return False  # 손바닥 모델이 이 화면에서 손을 하나도 못 봄 (MediaPipe 도 짝이 다 맞음)
        px = px * np.array([shape[1] / size[0], shape[0] / size[1]])  # 보정 화면 → 이 화면 크기
        return pm.covers(hands, px)

    def side_loop() -> None:
        """누가 측면 그림을 찾는 동안만 측면 화면에서 손바닥을 찾아 palm["side"] 에 둔다.
        위 카메라 손바닥 스레드와 모델을 따로 쓴다 (cache_tag).
        손 높이 재기를 켰으면 (결정 20 · 22) 조립하는 동안에는 쉬지 않고 돌며 그쪽에도 넘긴다."""
        done = 0.0
        fed = False
        while True:
            give = palm.get("give")
            try:
                giving = give is not None and give.wants()
                if fed and not giving:
                    give.reset()
            except Exception as e:
                palm["give_error"], giving = f"{type(e).__name__}: {e}", False
            fed = giving
            if (
                not giving
                and time.monotonic() - palm.get("side_want", float("-inf")) > PALM_SIDE_IDLE_S
            ):
                palm.pop("side", None)
                time.sleep(0.2)
                continue
            rgb, t, depth = _cam_shot(hub, "side")
            if rgb is None or t == done:
                time.sleep(0.05)
                continue
            try:
                out = palm["side_run"](rgb)
            except Exception as e:  # 화면용이라 깨져도 그림만 없음
                palm["side_error"] = f"{type(e).__name__}: {e}"
                out = None
            done = t
            palm["side"] = (t, out, (int(rgb.shape[1]), int(rgb.shape[0])))
            if not giving:
                time.sleep(PALM_SIDE_PERIOD_S)
            elif out is None:
                time.sleep(0.2)  # 깨진 모델을 쉬지 않고 다시 부르지 않게
            else:
                try:
                    give.feed(rgb, t, depth, out)
                except Exception as e:  # 못 재면 '모름' — 정한 높이로 놓거나 놓지 않는다
                    palm["give_error"] = f"{type(e).__name__}: {e}"

    side_lock = threading.Lock()  # 화면 서버와 두뇌가 같이 불러도 스레드는 하나만

    def start_side() -> bool:
        """측면 손바닥 스레드를 띄운다 (이미 돌면 그대로). 모델이 없으면 False."""
        with side_lock:
            if "side_thread" not in palm:
                from app.vision.palm import default_palm_finder

                palm["side_run"] = default_palm_finder(cache_tag="side")
                if palm["side_run"] is None:
                    return False
                palm["side_thread"] = threading.Thread(
                    target=side_loop, name="palm-side", daemon=True
                )
                palm["side_thread"].start()
        return True

    def attach_side_give(brain) -> None:
        """측면으로 손 높이 재기 · 가려진 손 확인을 조립에 끼운다 (결정 20 · 22).
        config/handover_band.yaml hand_height 의 use · side_still 이
        모두 꺼져 있으면 (기본) 안 한다."""
        a = getattr(brain, "assembly", None)
        rule = getattr(getattr(a, "settings", None), "hand_height", None)
        if rule is None or not (rule.use or rule.side_still):
            return
        from app.skills import ik
        from app.vision.side_give import SideGive

        def to_mm(h: dict):
            # palm_look 과 같은 길 (보정할 팔은 손 중심 x 로 고른다)
            views = brain.judge_hands([h]) if brain.judge_hands is not None else None
            return views[0].get("palm_mm") if views else None

        palm["give"] = SideGive(
            ik.CALIB_MAT,
            rule,
            a.settings.release_near_mm,
            running=lambda: a.active,
            palms=lambda: list(palm.get("top", ())),
            to_mm=to_mm,
            note=lambda d: brain.log.note("손 높이", d),
        )
        a.hand_top, a.side_still = palm["give"].hand_top, palm["give"].still
        try:
            ok = start_side()
        except Exception as e:  # 모델이 깨져도 조립은 그대로 (높이를 모름)
            ok, palm["side_error"] = False, f"{type(e).__name__}: {e}"
        if not ok:
            brain.log.note("손 높이", {"why": "측면 손바닥 모델이 없음"})

    def palm_side_view() -> tuple[list[dict], tuple[int, int]] | None:
        """측면 화면에 그릴 (손바닥 모델 손, 화면 크기). 없으면 None. 판단에는 안 쓴다.
        위 카메라 손바닥 모델을 이미 불렀을 때만 돈다 (모델 찾기는 손 감지 스레드가 한다)."""
        palm["side_want"] = time.monotonic()
        if "run" not in palm or palm.get("missing"):
            return None
        if not start_side():
            return None
        side = palm.get("side")
        t = hub.frame_time("side")
        if side is None or side[1] is None or not t or abs(t - side[0]) > PALM_SIDE_MAX_AGE_S:
            return None
        return side[1], side[2]

    def detect(rgb):
        from app.ui import ai
        from app.vision import backend
        from app.vision.palm import merge

        path = ai.model_path("hand")
        if path is None:
            raise FileNotFoundError("hand_landmarker.task")
        shape = getattr(rgb, "shape", None)  # 크기를 모르면 구역 판단이 H 를 믿지 않는다
        seen["size"] = (int(shape[1]), int(shape[0])) if shape is not None else None
        hands = backend.hand_centers(path, rgb)
        # 칸 가림 판단(slot_covered)이 이 화면의 MediaPipe 손이 모두 손바닥 모델 손과 짝인지 본다
        if seen.get("frame_t"):
            _keep(seen.setdefault("mp", []), seen["frame_t"], [_hand_uv(h) for h in hands])
        # 손 정지는 MediaPipe 손으로 (예전 그대로). 손바닥 모델은 따로 도는 스레드의 마지막 결과를
        # 붙이기만 한다 (palm.merge) — 손바닥 추론을 기다리지 않는다. 붙이다 깨져도 MediaPipe 손은
        # 그대로 알린다 — 손바닥 쪽 잘못이 손 정지를 막지 않게
        try:
            got = palms_now()
            if got is None:
                return hands
            return merge(hands, got[0], known=got[1])
        except Exception as e:
            palm["error"] = f"{type(e).__name__}: {e}"
            return hands

    def make(brain) -> EyesLoop:
        # 구역 판단 (D-20). --mock 은 위 카메라 보정이 없어 판단하지 않는다 (손이 보이면 다 멈춤).
        motion = ArmMotion(hub)

        def new_judge() -> Callable:
            return load_hand_judge(frame_size=lambda: seen.get("size"))

        if brain is not None:  # (두뇌 없이 손 감지 스레드만 만드는 시험)
            if not mock:
                brain.judge_hands = new_judge()
                # 화면 그리기용 손바닥 모델 결과 (서버 overlay 가 읽음, 판단에는 안 씀)
                brain.palm_view = palm_view
                brain.palm_side_view = palm_side_view
                # 전달 칸 쓴 조각 세기: 칸이 손 윤곽에 가렸나 (모르면 두뇌가 손 거리로)
                brain.slot_covered = slot_covered
                # 손 위 건네기: 그리퍼 도착(hand3_v3)이 보여야 집게를 연다
                brain.palm_look = lambda: palm_look(brain.judge_hands)
                attach_side_give(brain)
            brain.moving_arms = lambda: motion.poll() | motion.recent(HAND_MOVING_S)
        find = (lambda _rgb: []) if mock else detect

        def detect_and_track(rgb):
            # 손 감지마다 관절 기준값을 새로 잡는다 — 정지 판단 때 처음 보는 팔이 되어
            # 움직임을 놓치지 않게 (ArmMotion 은 처음 본 팔을 움직이지 않은 것으로 본다)
            motion.poll()
            return find(rgb)

        loop = EyesLoop(
            brain,
            frame=frame,
            detect=detect_and_track,
            period_s=cfg.eyes_period_s,
            max_age_s=max(cfg.hand_fresh_s / 2, cfg.eyes_period_s * 2),
        )

        def reload_judge() -> None:
            """위 카메라를 다시 맞춘 뒤: 판단기를 바꾸고 옛 H 로 한 판단은 버린다.

            손 감지는 '아직 안 돎'으로 되돌린다 — 옛 '손 없음'도 믿지 않고, 새 손 감지
            (brain.eyes)가 올 때까지 움직임을 막는다. 보이던 손의 구역은 '모름',
            멈춘 손 기록은 처음부터.
            """
            judge = new_judge()  # 파일 읽기는 잠금 밖에서 (손 감지를 오래 막지 않게)
            with top_h_lock:  # 칸 가림 판단도 새 보정으로 칸을 그린다 (Codex F2)
                top_h["gen"] += 1
                top_h.pop("H", None)
                top_h.pop("size", None)
            if "give" in palm:
                palm["give"].reset()
            with loop.report_lock:
                brain.judge_hands = judge
                brain.hand_at = float("-inf")
                hands, _ = brain.hand_seen
                if hands:
                    brain.hand_seen = (hands, None)
                old = brain.still
                brain.still = type(old)(old.window_s, old.tol_mm, old.gap_s)

        if brain is not None and not mock:
            brain.reload_hand_judge = reload_judge
        return loop

    return make


def wrist_aligner(cfg: V2Config, hub: hb.Hub) -> Callable | None:
    """손목 맞추기를 켠 팔이 있으면 pick_hold 에 줄 함수, 없으면 None (지금 방식 그대로).

    config/hanbang_v2.yaml camera_assist.wrist_align.<팔> (기본 꺼짐).
    """
    if not cfg.wrist_align_arms:
        return None
    from app.hw import wrist_camera as wc
    from app.skills import wrist_pick

    cams = wc.HubWristCameras(hub, rotate=wc.rotations(hub._devices()))
    return wrist_pick.factory(
        cfg.wrist_align_arms,
        cams,
        photo_dir=wrist_pick.PHOTO_DIR,
        load_pieces=wrist_pick._model_pieces,
    )


def attach_assembly(brain: br.Brain, aligner: Callable | None = None) -> None:
    """조립 흐름(건넴 띠 건네기, D-14 · D-20)을 두뇌에 끼운다.

    config/handover_band.yaml · config/zones.yaml · config/slots_soma.yaml 을 읽는다. 하나라도
    없거나 틀리면 조립 없이 켜고 (나머지 기능은 그대로) 이유를 "준비 안 됨" 에 보인다.
    Skill 은 작업마다 그 작업이 잡은 팔(hub.start_job 의 pick)로 만든다.
    조각 자세는 데모 약속을 쓴다: 사람이 수납칸에 조각을 기본 자세(grasp.SHAPES, 뒤집지 않음)로
    놓는다 (pick_place.canonical_posture, 12/07). 기본 flat_posture 는 V · T 만 알아
    7조각을 다 건네지 못한다.
    """
    try:
        from app.core import grasp_config
        from app.core import hand_zone as hz
        from app.core.layout import load_soma_slots
        from app.core.types import Slot
        from app.skills import band_handover as bh
        from app.skills import pick_place as pk

        settings = bh.load_settings()
        rules = grasp_config.load()
        zones = hz.load()
        band_x, band_y = zones.band_x_mm, zones.band_y_mm
        storage, storage_arm, cfg = load_soma_slots()
        slots = {sl.id: sl for sl in storage}
        # 전달 칸 (손이 없을 때 쥔 조각을 놓는 곳, next-piece-flow.md 2장) · 가르친 놓는 자세
        size = tuple(float(v) for v in cfg["slot_mm"])
        hand_slots = {
            str(hid): Slot(str(hid), "handover", (*map(float, h["center_mm"]), 0.0), size, None)
            for hid, h in (cfg.get("handover") or {}).items()
        }
        handover_slot = {h["arm"]: str(hid) for hid, h in (cfg.get("handover") or {}).items()}
        poses = pk.load_handover_poses()
    except Exception as e:
        brain.assembly_error = f"{type(e).__name__}: {e}"
        return
    brain.attach_assembly(
        lambda arms: bh.BandHandover(
            arms,
            settings,
            band_x,
            posture=pk.canonical_posture,
            slots=slots,
            handover_slots=hand_slots,
            handover_poses=poses,
            aligner=aligner,
            band_y=band_y,
            sees_all=world_sees_all(getattr(brain, "world_loop", None)),
        ),
        settings,
        storage_arm,
        handover_slot,
        loose_above_y=band_y[1] if rules.pick_loose else None,  # 건넴 띠보다 로봇 쪽 (결정 5-b)
        retry_other=rules.retry_other,
    )


def hand_judge(
    H,
    zones,
    arms: dict,
    size: tuple[int, int] | None = None,
    frame_size: Callable | None = None,
    handover: dict | None = None,
    clear_mm: float = 100.0,
    palm_target: Callable[..., tuple[float, float]] | None = None,
) -> Callable[[list], list[dict] | None]:
    """손 목록(위 카메라 픽셀) → 손마다 {x_mm, y_mm, zone, arm, handover_arm} 를 돌려주는 함수.

    palm_target: (손바닥 x, y, 손 중심 x) mm → 조각을 놓을 곳 (band_handover.Settings.palm_target,
    손이 떠 있어 생기는 어긋남 보정). palm_mm 에 이 값을 넣는다. None 이면 보정 없이.

    손이 dict 이고 "palm" 키가 있으면 (손바닥 모델이 돎, app/vision/palm.merge) palm_mm 도 붙인다:
    손바닥 부분 중심의 매트 mm, 손바닥이 위가 아니면 None. 손바닥 자리를 mm 로 못 옮기면 None.
    palm_down: 손바닥 모델이 그 손을 손등 등으로 봄 (가려서 못 본 손은 False).
    palm_unknown: 손바닥 결과가 없거나 낡음 (가려서 못 본 손과 달리 놓지 않는다).

    H: 위 카메라 픽셀 → 매트 mm, size: 보정한 화면 크기, zones: hand_zone.Zones,
    arms: {팔 id: 받침 회전축 매트 좌표}, handover: {전달 칸 id: ((x, y), 그 칸에 놓는 팔)}.
    handover_arm: 손이 전달 칸 가운데에서 clear_mm 안이면 그 칸 팔 (D-01, 가장 가까운 칸),
    아니면 None.
    하나라도 없거나, 지금 화면 크기(frame_size())가 보정 크기와 다르거나, 손 하나라도 mm 로
    못 옮기면(숫자가 아닌 좌표 포함) None (→ 두뇌는 손이 보이면 다 멈춤, D-20).
    """
    import math

    import numpy as np

    from app.core import hand_zone as hz

    def near_slot(x: float, y: float) -> str | None:
        d = {
            arm: math.hypot(x - c[0], y - c[1])
            for c, arm in (handover or {}).values()
            if math.hypot(x - c[0], y - c[1]) < clear_mm
        }
        return min(sorted(d), key=d.get) if d else None

    def judge(hands: list) -> list[dict] | None:
        if H is None or zones is None or not arms or not handover:
            return None
        if not all(math.isfinite(float(x)) for c, _ in handover.values() for x in c):
            return None  # 전달 칸 위치를 믿을 수 없음 (Codex 재검토 F1)
        if size is not None and frame_size is not None and frame_size() != tuple(size):
            return None
        h3 = np.asarray(H, float)
        out = []
        for h in hands:
            u, v = (h["u"], h["v"]) if isinstance(h, dict) else (h[0], h[1])
            p = h3 @ np.array([float(u), float(v), 1.0])
            if not (np.all(np.isfinite(p)) and abs(p[2]) > 1e-12):  # 나누기 전에 (F4)
                return None
            x, y = float(p[0] / p[2]), float(p[1] / p[2])
            if not (math.isfinite(x) and math.isfinite(y)):  # 보정 행렬이 이상함 (Codex F4)
                return None
            zone, arm = hz.zone_of(x, y, zones), hz.nearest_arm(x, y, arms)
            view = {"x_mm": x, "y_mm": y, "zone": zone, "arm": arm, "handover_arm": near_slot(x, y)}
            if isinstance(h, dict) and "palm" in h:
                pm = to_mm(h["palm"])
                if pm is not None and palm_target is not None:
                    pm = palm_target(pm[0], pm[1], x)  # 팔은 손 중심 x 로 (조립 흐름과 같게)
                    pm = pm if all(math.isfinite(float(v)) for v in pm) else None
                view["palm_mm"] = pm
                view["palm_down"] = bool(h.get("palm_down"))
                view["palm_unknown"] = bool(h.get("palm_unknown"))
            out.append(view)
        return out

    def to_mm(px) -> tuple[float, float] | None:
        """손바닥 픽셀 → 매트 mm. 없거나 못 옮기면 None (손바닥이 위가 아닌 것과 같게 본다)."""
        if px is None:
            return None
        try:
            q = np.asarray(H, float) @ np.array([float(px[0]), float(px[1]), 1.0])
        except (TypeError, ValueError, IndexError):
            return None
        if not (np.all(np.isfinite(q)) and abs(q[2]) > 1e-12):
            return None
        x, y = float(q[0] / q[2]), float(q[1] / q[2])
        return (x, y) if math.isfinite(x) and math.isfinite(y) else None

    return judge


def load_hand_judge(frame_size: Callable | None = None) -> Callable[[list], list[dict] | None]:
    """실장비용 hand_judge: 위 카메라 보정 · config/zones.yaml · 팔 받침 위치 ·
    config/slots_soma.yaml 전달 칸(config/grasp.yaml hand_clear_mm 안 손, Skill 의 _hand_near 와
    같은 거리)을 읽는다.

    "가까운 팔"은 Skill 과 같은 계산(pick_place._pan_xy, 받침 회전축)을 쓴다 — 두뇌와 Skill 이
    같은 손을 두고 다른 팔을 가까운 팔로 보지 않게. 하나라도 못 읽으면 늘 None 을 돌려준다.
    """
    try:
        from app.core import grasp_config
        from app.core import hand_zone as hz
        from app.core.layout import load_soma_slots
        from app.skills import ik
        from app.skills.pick_place import _pan_xy
        from app.vision import world_state as vw

        H, size, _ = vw.load_top_h()
        clear_mm = grasp_config.load().hand_clear_mm
        zones = hz.load()
        arms = {a: _pan_xy(a) for a in ik.CALIB_MAT}
        handover = {
            str(k): ((float(h["center_mm"][0]), float(h["center_mm"][1])), str(h["arm"]))
            for k, h in load_soma_slots()[2]["handover"].items()
        }
    except Exception:  # 보정 · 구역 · 칸 파일이 없거나 틀림 → 구역 모름 (대비책)
        return hand_judge(None, None, {})
    try:  # 손바닥 → 놓을 곳 보정 (건넴 설정). 깨져도 손 구역 판단은 그대로 (조립은 따로 꺼짐)
        from app.skills import band_handover as bh

        palm_target = bh.load_settings().palm_target
    except Exception:
        palm_target = None
    return hand_judge(
        H,
        zones,
        arms,
        size=size,
        frame_size=frame_size,
        handover=handover,
        clear_mm=clear_mm,
        palm_target=palm_target,
    )


def _cam_frame(hub: hb.Hub, slot: str) -> tuple:
    """카메라 마지막 화면과 그 화면을 받은 시각. 읽는 사이 새 화면이 오면 다시 읽는다."""
    return _cam_shot(hub, slot)[:2]


def _cam_shot(hub: hb.Hub, slot: str) -> tuple:
    """_cam_frame 에 같은 화면의 깊이까지: (화면, 시각, 깊이)."""
    for _ in range(3):
        t1 = hub.frame_time(slot)
        rgb, depth = hub.frame(slot)
        if t1 and rgb is not None and hub.frame_time(slot) == t1:
            return rgb, t1, depth
    return None, None, None


def _top_frame(hub: hb.Hub) -> tuple:
    return _cam_frame(hub, "top")


class ArmMotion:
    """팔로워가 실제로 움직였는지 관절값으로 본다 (R6-F1 · F2).

    작업(hub.busy) 중이어도 팔이 멈춰 있으면 움직임이 아니다 (놓은 뒤 확인 화면을 읽어야 함).
    원격조작이 켜져 있거나 연결된 팔의 관절값을 못 읽으면 움직이는 것으로 본다 (안전한 쪽).
    처음 보는 팔은 기준값만 잡는다 (켜자마자 첫 명령이 MOVING 으로 막히지 않게 — 그 뒤 움직이면
    다음 물음에서 잡힌다). 기준 관절값은 움직임을 볼 때만 바꾸므로 천천히 움직여도 쌓이면 잡히고,
    물어보는 사이에 움직였다 멈춰도 잡힌다 (화면을 찍은 때 움직였는지).
    """

    def __init__(self, hub: hb.Hub, tol_deg: float = MOTION_TOL_DEG, wall=time.time):
        self.hub, self.tol, self.wall = hub, tol_deg, wall
        self._ref: dict[str, list[float]] = {}  # 자리 → 기준 관절값
        self._at: dict[str, float] = {}  # 팔(보정 id) → 마지막으로 움직임을 본 시각
        self._lock = threading.Lock()

    def poll(self) -> set[str]:
        """지난번에 물은 뒤 움직인(또는 움직이는) 팔 (보정 id)."""
        moved: set[str] = set()
        with self._lock:
            now = self.wall()
            for slot, (_, role, default_id) in hb.ARM_SLOTS.items():
                if role != "follower":
                    continue
                a = self.hub.arm(slot)
                if a is None:
                    self._ref.pop(slot, None)  # 다시 연결하면 처음 보는 팔
                    continue
                arm_id = getattr(a, "arm_id", None) or default_id
                j = self.hub.joints(slot)
                if j is not None and slot not in self._ref:
                    self._ref[slot] = [float(x) for x in j]  # 처음 봄: 기준만
                ref = self._ref.get(slot)
                still = (
                    not self.hub.teleop.get(slot.rsplit("_", 1)[-1])
                    and j is not None
                    and ref is not None
                    and len(j) == len(ref)
                    and max(abs(float(x) - float(y)) for x, y in zip(j, ref, strict=True))
                    <= self.tol
                )
                if not still:
                    moved.add(arm_id)
                    self._at[arm_id] = now
                    if j is not None:
                        self._ref[slot] = [float(x) for x in j]
        return moved

    def recent(self, within_s: float) -> set[str]:
        """within_s 안에 움직임을 본 팔."""
        now = self.wall()
        with self._lock:
            return {a for a, t in self._at.items() if now - t <= within_s}


def world_extras(
    hub: hb.Hub,
    brain,
    H=None,
    calibrated: frozenset = frozenset(),
    motion: ArmMotion | None = None,
) -> dict:
    """World State 의 비전이 모르는 값 (interfaces 1장): 팔 상태 · 손 · 비상 정지.

    팔: 연결 안 됨 → DISCONNECTED, 모두 정지 → ESTOP, 팔 하나만 세운 팔(hub.arm_stops,
        D-20) → HOLD (ESTOP 이면 Gate 가 다른 팔 계획까지 막는다), 원격조작 중이거나 관절이
        움직였으면 (motion, 멈춘 뒤 WORLD_SETTLE_S 까지) → MOVING, 아니면 IDLE. 작업 중이어도
        멈춰 있으면 IDLE (R6-F1). 보정은 config/robot_calibration.yaml 에 그 팔(보정 id)이
        있으면 됨. 쥔 것은 조립 흐름이 쥐고 기다리는 조각만 안다 (그 밖은 None).
    손: 두뇌의 마지막 손 감지(위 카메라 픽셀). 두뇌가 구역을 판단했으면(brain.hand_seen, D-20)
        그 위치 · 구역 · 멈춘 손(still)을 쓴다. 판단이 없으면 H 로 작업대 mm 로 옮기고
        구역은 robot 으로 둔다 (어디인지 몰라도 안전한 쪽 — Skill 이 그 손 가까운 팔을 쓰지 않음).
    """
    import numpy as np

    from app.core.types import ARM_IDS

    robots = {a: {"state": "DISCONNECTED", "calibrated": False, "holding": None} for a in ARM_IDS}
    assembly = getattr(brain, "assembly", None)
    held = {} if assembly is None else assembly.held_ids()  # 조립이 쥐고 기다리는 조각
    moved = set() if motion is None else motion.poll() | motion.recent(WORLD_SETTLE_S)
    for slot, (_, role, default_id) in hb.ARM_SLOTS.items():
        if role != "follower":
            continue
        a = hub.arm(slot)
        arm_id = getattr(a, "arm_id", None) or default_id
        if a is None:
            robots[arm_id] = {"state": "DISCONNECTED", "calibrated": False, "holding": None}
            continue
        pair = slot.rsplit("_", 1)[-1]
        moving = arm_id in moved or hub.teleop.get(pair)
        held_arm = arm_id in getattr(hub, "arm_stops", {})  # 팔 하나 정지 (D-20)
        state = "ESTOP" if hub.estop else "HOLD" if held_arm else "MOVING" if moving else "IDLE"
        robots[arm_id] = {
            "state": state,
            "calibrated": arm_id in calibrated,
            "holding": held.get(arm_id),
        }
    hands = []
    seen, views = getattr(brain, "hand_seen", (list(brain.hands), None))
    if views is not None and len(views) == len(seen):
        for vw in views:
            pose = [float(vw["x_mm"]), float(vw["y_mm"]), 0.0]
            hands.append({"pose_mm": pose, "still": bool(vw.get("still")), "zone": vw["zone"]})
        return {"robots": robots, "hands": hands, "estop": bool(hub.estop)}
    for h in list(seen):
        u, v = (h["u"], h["v"]) if isinstance(h, dict) else (h[0], h[1])
        x = y = 0.0
        if H is not None:
            p = np.asarray(H, float) @ np.array([float(u), float(v), 1.0])
            if abs(p[2]) > 1e-12:
                x, y = float(p[0] / p[2]), float(p[1] / p[2])
        hands.append({"pose_mm": [x, y, 0.0], "still": False, "zone": "robot"})
    return {"robots": robots, "hands": hands, "estop": bool(hub.estop)}


def mock_world() -> dict:
    """--mock 용 손으로 쓴 World State: T 조각이 칸 3(S3)에 방향 0° (12/04 실물 시험과 같은 자리).

    samples/world_state_c.json (12/04 기록) 과 같은 값. 칸은 config/slots_soma.yaml 그대로.
    """
    from app.ui import slots as sl
    from app.vision.world_state import _slot_dict

    slots = {s.id: _slot_dict(s) for s in sl.soma_slots()}
    slots["S3"]["occupied_by"] = "soma_t_0"
    obj = {
        "id": "soma_t_0",
        "cls": "soma_t",
        "confidence": 1.0,
        "pose_mm": [135.0, 295.0, 12.5],
        "yaw_deg": 0.0,
        "slot_id": "S3",
    }
    return {
        "scene_id": "mock_sample",
        "timestamp": 0.0,
        "objects": [obj],
        "slots": slots,
        "robots": {},
        "hands": [],
        "safety": {"estop": False, "human_in_zone": False},
        "valid": True,
    }


def world_sees_all(world_loop) -> Callable[[], bool] | None:
    """Skill 의 sees_all: 작업대 보기 (WorldLoop) 가 모르는 물체가 없다고 보나. 없으면 None."""
    got = getattr(world_loop, "sees_all", None)
    return got if callable(got) else None


def vision_posture(world_loop) -> Callable | None:
    """pick_place 의 posture: 작업대 보기(WorldLoop)가 맞춘 자세를 먼저, 없으면 기본 규칙.

    기본 규칙(pick_place.flat_posture)은 누운 V · T 만 안다. 비전이 자세를 맞췄으면 L · Z · P ·
    A · B 도 그 칸으로 집고, 옆 조각을 넓은 네모 대신 실제 칸으로 피한다 (#16). 높이가 그 자세와
    안 맞으면 pick_place 가 다시 막는다 (_height_ok). 작업대 보기가 없으면 None (Skill 기본값).
    """
    if world_loop is None or not callable(getattr(world_loop, "posture", None)):
        return None
    from app.skills import pick_place as pk

    def posture(obj):
        cells = world_loop.posture(obj)
        return cells if cells is not None else pk.flat_posture(obj)

    return posture


def build_world(cfg: V2Config, hub: hb.Hub, *, mock: bool) -> Callable:
    """작업대 보기를 만드는 함수 (두뇌를 받아 WorldLoop · SampleWorld 를 돌려준다, 작업 4.4).

    실장비: 위 카메라("top") 마지막 화면 → app/vision/world_state.build_world_state
        (팀 보정 H · config/slots_soma.yaml 칸 · 팀 분할 모델). 모델 · 보정이 없으면 스레드는
        멈추고 World State 는 없음(None) → 로봇 명령은 보류된다.
    설정 camera_assist.side 가 켜져 있으면 측면 카메라("side")로 자세 · 가림 · 칸 · 각도를
    다시 본다 (app/vision/side_assist.py). 꺼져 있으면 위 카메라만 본다.
    --mock: 손으로 쓴 샘플(mock_world)을 낸다. 팔 · 손 · 비상 정지는 가짜 장비 값으로 채운다.
    모델은 처음 계산할 때 불러온다. 결과를 버린 까닭은 바뀔 때마다 사건 기록 파일에
    {"type": "world", ...} 한 줄로 남는다 (진행 줄 · 화면은 그대로).
    """
    from app.core.world_loop import SampleWorld, Unavailable, WorldLoop
    from app.vision import robot_calib

    try:
        calibrated = frozenset(robot_calib.load_all())
    except Exception:  # 보정 파일이 망가졌으면 보정 안 된 것으로 (Gate 가 그 팔을 쓰지 않음)
        calibrated = frozenset()

    if mock:

        def make_mock(brain) -> SampleWorld:
            motion = ArmMotion(hub)
            return SampleWorld(
                mock_world(),
                extras=lambda: world_extras(hub, brain, None, calibrated, motion),
                max_age_s=cfg.world_fresh_s,
            )

        return make_mock

    from app.ui import slots as sl
    from app.vision import world_state as vw

    def read_h() -> tuple:
        try:
            return vw.load_top_h()
        except Exception as e:  # 보정 파일을 못 읽음 → 작업대 보기 끔 (이유만 남김)
            return None, None, f"보정 파일을 못 읽음: {type(e).__name__}: {e}"

    calib = {"top": read_h()}  # (H, 화면 크기, 이유) — 다시 맞추면 통째로 바꾼다
    slots = sl.soma_slots()
    seg: dict = {}
    side = None
    if cfg.side_assist:
        from app.vision import side_assist

        side = side_assist.SideBuilder(lambda: _cam_frame(hub, "side"))

    sides = vw.load_sides() if cfg.world_by_arm else None  # 팔 쪽별 믿음 (기본 꺼짐)
    shot: dict = {}  # 마지막으로 넘긴 화면의 시각 · 깊이 — 조각 높이를 잰다 (결정 10)

    def top_frame() -> tuple:
        rgb, t, shot["depth"] = _cam_shot(hub, "top")
        shot["t"] = t
        return rgb, t

    def build(rgb, *, timestamp, slot_filter, moving_arms=()):
        H, size, why = calib["top"]
        if H is None:
            raise Unavailable(why)
        if "run" not in seg:
            seg["run"] = vw.default_segmenter()  # 모델이 없으면 FileNotFoundError → 스레드 멈춤
        if side is not None:
            return side(
                rgb,
                H=H,
                slots=slots,
                image_size=size,
                segment=seg["run"],
                slot_filter=slot_filter,
                timestamp=timestamp,
                sides=sides,
                moving_arms=moving_arms,
            )
        return vw.build_world_state(
            rgb,
            H=H,
            slots=slots,
            image_size=size,
            segment=seg["run"],
            slot_filter=slot_filter,
            timestamp=timestamp,
            sides=sides,
            moving_arms=moving_arms,
            depth_mm=shot.get("depth") if shot.get("t") == timestamp else None,
        )

    def make(brain) -> WorldLoop:
        motion = ArmMotion(hub)
        log = getattr(brain, "log", None)
        if side is not None:
            side.targets = lambda: side_targets(brain)

        def on_reason(reason: str | None, info: dict) -> None:
            log.note("world", {"reason": reason, **info})

        loop = WorldLoop(
            on_reason=None if log is None else on_reason,
            frame=top_frame,
            build=build,
            extras=lambda: world_extras(hub, brain, calib["top"][0], calibrated, motion),
            moving=motion.poll,  # 움직인 팔들. 작업 중이어도 팔이 멈췄으면 본다 (R6-F1)
            sides=sides,
            source=lambda: hub.cam("top"),  # 끊기거나 다시 연결하면 앞 결과를 안 씀 (R6-F4)
            period_s=cfg.world_period_s,
            max_age_s=cfg.world_fresh_s,
            settle_s=WORLD_SETTLE_S,
        )

        def reload_calib() -> None:
            """위 카메라를 다시 맞춘 뒤: 새 H 를 읽고 옛 결과를 버린다. 멈춰 있었으면 다시 켠다."""
            calib["top"] = read_h()
            if side is not None:
                side.reset()
            loop.invalidate("카메라 보정이 바뀌어 새 화면을 기다려요")
            if loop._thread is not None:  # 서버가 켠 적이 있을 때만
                loop.start()  # 돌고 있으면 아무것도 안 한다

        loop.reload_calib = reload_calib
        if side is not None:

            def reload_side() -> None:
                """측면 카메라를 다시 맞춘 뒤: 앞 계산을 버린다."""
                side.reset()
                loop.invalidate("측면 카메라 보정이 바뀌어 새 화면을 기다려요")

            loop.reload_side = reload_side
        return loop

    return make


def build_cube(
    cfg: V2Config, hub: hb.Hub, *, mock: bool, config_path: Path | None = None
) -> Callable:
    """소마 큐브 판독을 만드는 함수 (두뇌를 받아 CubeLoop · SampleCube 를 돌려준다, #235).

    실장비: 위 카메라("top") 색 + 깊이 · 옆 카메라("side") 색 → app/vision/cube_live.CubeLive.
        보정 세션 · 색표 경로는 config/cube_live.yaml. 비어 있거나 없으면 꺼진 채 이유만 보인다.
        팔이 움직이는 동안에도 계속 읽는다 (12/16). 큐브 위 팔 · 손은 판독기가 손으로 보고 건너뛴다.
    --mock: 해답 하나를 4초마다 한 조각씩 놓는 가짜 보고 (SampleCube).
    """
    from app.ui.v2 import cube as cb

    if mock:
        return lambda brain: cb.SampleCube()

    conf = cb.load_config(config_path or cb.CONFIG_PATH)

    def make_live():
        if not conf["session"] or not conf["colors"]:
            raise FileNotFoundError(
                "config/cube_live.yaml 에 session(위 카메라 보정 폴더) · colors(색표) "
                "경로를 넣어 주세요"
            )
        from app.vision import cube_live as cl
        from app.vision import cube_live_cam as cc

        cams = cc.CubeCameras.from_session(Path(conf["session"]), Path(conf["colors"]))
        return cl.CubeLive(cams=cams)

    def frames() -> tuple:
        rgb, depth = hub.frame("top")
        side, _ = hub.frame("side")
        return rgb, depth, side, hub.frame_time("top") or None

    def make(brain) -> cb.CubeLoop:
        loop = cb.CubeLoop(
            frames=frames,
            make_live=make_live,
            period_s=conf["period_s"],
            max_age_s=conf["max_age_s"],
        )
        log = getattr(brain, "log", None)
        if log is not None:  # 판독 상태가 바뀔 때마다 사건 기록에 {"type": "cube", ...} (12/16)
            loop.on_note = lambda snap: log.note("cube", snap)
        if conf["reader_led"]:  # 판독기 주도 조립 (시험용, docs/intent/reader-led-assembly.md)
            from app.core.reader_plan import ReaderPlan

            loop.plan = ReaderPlan()
        return loop

    return make


GESTURE_STALE_S = 2.0  # 손짓 카메라의 마지막 화면이 이만큼 낡으면 화면이 안 오는 것으로 본다


class HubCamera:
    """허브의 손짓 카메라 자리("gesture")를 GestureLoop 의 카메라처럼 쓰게 한다.

    카메라를 직접 열지 않는다 — 허브가 한 번만 연다 (손짓 스레드와 "모두 연결"이 같은 usb 를
    두 번 열지 않고, 설정 탭 미리보기도 같은 자리를 본다).
    """

    status, error = "연결됨", ""

    def __init__(self, hub: hb.Hub, source: str):
        self.hub, self.source = hub, source

    def open(self) -> str:
        if self.hub.cam("gesture") is None:
            r = self.hub.connect_cam("gesture", self.source)
            if not r.ok:
                self.error = r.msg
                return "연결 실패"
        self.error = ""
        return "연결됨"

    def read(self):
        t = self.hub.frame_time("gesture")  # 시각을 먼저 읽는다 (옛 화면에 새 시각이 붙지 않게)
        rgb, _ = self.hub.frame("gesture")
        if rgb is None or time.time() - t > GESTURE_STALE_S:
            return None, None
        return rgb, None

    def close(self) -> None:
        # 연달아 안 오면 손짓 스레드가 닫고 다시 연다 — 허브 자리를 끊어 다시 연결하게 한다
        self.hub.disconnect_cam("gesture")


def build_gesture(
    cfg: V2Config,
    *,
    mock: bool,
    mock_hand: tuple[float, float] | None = None,
    hub: hb.Hub | None = None,
) -> Callable:
    """손짓 스레드를 만드는 함수 (두뇌를 받아 GestureLoop 을 돌려준다).

    실장비: gesture.camera 가 usb:<번호> 이면 그 카메라 + MediaPipe 손 마디. none 이면 꺼 둔다.
    --mock: 카메라 없이 꺼 둔다. mock_hand=(x, y) 이면 그 화면 점에 가짜 손을 두고 몇 초마다 집는다.
    카메라 · 모델은 쓸 때 처음 불러온다.
    """
    from app.core.gesture_loop import FakeCamera, GestureLoop, ScriptedHands

    def make(_brain) -> GestureLoop:
        if mock:
            if mock_hand is None:
                return GestureLoop(off_reason="손짓 카메라가 꺼져 있어요 (--mock)")
            return GestureLoop(
                camera=FakeCamera(),
                detect=ScriptedHands(*mock_hand),
                label=f"mock:{mock_hand[0]},{mock_hand[1]}",
            )
        kind = cfg.gesture_camera.partition(":")[0]
        if kind != "usb":
            return GestureLoop()
        if hub is None:
            return GestureLoop(off_reason="손짓 카메라를 열 허브가 없어요")

        def detect(rgb):
            from app.ui import ai  # 모델 위치는 v1 과 같다 (처음 쓸 때 확인)
            from app.vision import gesture

            path = ai.model_path("hand")
            if path is None:
                raise FileNotFoundError("hand_landmarker.task")
            return gesture.detect(path, rgb)

        camera = HubCamera(hub, cfg.gesture_camera)
        return GestureLoop(camera=camera, detect=detect, label=cfg.gesture_camera)

    return make


def build_pico(cfg: V2Config, *, mock: bool):
    """Pico 비상 정지 상태 읽기 (읽기만 한다). --mock 은 가짜 (정상 RUN)."""
    return MockPico() if mock else PicoMonitor(port=cfg.pico_port)
