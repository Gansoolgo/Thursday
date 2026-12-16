# ruff: noqa: E501  — 안내 문장(한글)과 프롬프트가 길어서 이 파일만 줄 길이 검사를 풉니다
"""Thursday 한방 — 실제 AI 모델 연결 (Issue #70, 리뷰: 김효신 · 박휘성).

- 음성 → 글자: Whisper (OpenVINO GenAI, whisper-large-v3-turbo-int8, 내장 GPU). 모델 선정은 #29 결과를 따름. 조용하면 인식하지 않음 (Whisper 는 무음에서 말을 지어냄).
- 말 → 계획(Plan JSON): 소형 언어 모델 (OpenVINO GenAI, Phi-4-mini-instruct-int4, 내장 GPU). 모델 선정은 #6 결과를 따름.
- 블록 색 인식 · 손수건 상태: app/vision/detect.py, 모델 실행: app/vision/backend.py (D-17 규칙 1).
- 손 찾기: MediaPipe Hand Landmarker (손 위 전달 · 손 보이면 정지).
- 손수건 상태: 천 윤곽의 꼭짓점 수로 펴짐 / 모서리 1 · 2개 접힘 / 구김 판단 (D-07, 규칙).
모델 파일은 레포에 넣지 않고 Hugging Face 캐시(~/.cache/huggingface) · ~/.cache/thursday 에 받습니다.
모델이 없으면 가짜 결과 대신 '모델 없음' 을 알려 줍니다.
"""

from __future__ import annotations

import io
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

from app.core import planner
from app.ui import logic, settings
from app.vision import backend

# 모델 이름 · 추론 장치는 config/devices.yaml 에서 (D-17 규칙 2). 여기는 화면에 보일 설명만.
MODELS = {
    "asr": "음성 인식 Whisper",
    "llm": "AI 계획 소형 언어 모델",
    "hand": "손 인식 (MediaPipe)",
}
CACHE = Path.home() / ".cache" / "thursday"
SILENCE_RMS = 0.01  # 이보다 조용하면 '말 없음'


# ---------------- 모델 준비 ----------------
def _repo(key: str) -> str:
    return settings.model_id(key)


def model_path(key: str) -> Path | None:
    ref = _repo(key)
    if key == "hand":
        p = CACHE / Path(ref.split("/")[-1])
        return p if p.exists() else None
    if Path(ref).exists():  # 로컬 폴더 경로
        return Path(ref)
    from huggingface_hub import snapshot_download

    try:
        return Path(snapshot_download(ref, local_files_only=True))
    except Exception:
        return None


def model_status(key: str) -> str:
    return "준비됨" if model_path(key) else "모델 없음 — 2-1 · 2-4 · 3-1 에서 내려받기"


def download(key: str) -> Path:
    ref = _repo(key)
    if key == "hand":
        CACHE.mkdir(parents=True, exist_ok=True)
        dst = CACHE / Path(ref.split("/")[-1])
        urllib.request.urlretrieve(ref, dst)  # noqa: S310 — config/devices.yaml 의 공식 MediaPipe 주소
        return dst
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(ref))


def devices() -> list[str]:
    return backend.available_devices()


def default_device(key: str) -> str:
    return settings.inference_device(key)


# ---------------- 음성 → 글자 ----------------
def wav_to_16k(wav_bytes: bytes) -> np.ndarray:
    """WAV(16비트 PCM) → 16 kHz 모노 float32 (-1~1)."""
    with wave.open(io.BytesIO(wav_bytes)) as wf:
        sr, ch, sw, n = wf.getframerate(), wf.getnchannels(), wf.getsampwidth(), wf.getnframes()
        raw = wf.readframes(n)
    if sw != 2:
        raise ValueError(f"16비트 WAV 만 지원합니다 (지금 {sw * 8}비트)")
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != 16000 and len(x):
        t_new = np.arange(0, len(x) / sr, 1 / 16000)
        x = np.interp(t_new, np.arange(len(x)) / sr, x).astype(np.float32)
    return x


def is_silent(x: np.ndarray) -> bool:
    return len(x) < 1600 or float(np.sqrt(np.mean(x**2))) < SILENCE_RMS


def transcribe(
    wav_bytes: bytes,
    device: str | None = None,
    prompt: str | None = None,
    max_diff: float | None = None,
) -> dict:
    """{text, ms, silent}. 조용하면 인식하지 않는다.

    prompt(예문)를 주면 예문 없이 한 번 · 예문을 주고 한 번 듣는다. 두 결과가 가까우면 예문 쪽
    ("티 조각초" → "T 조각 줘"), 멀면 예문 없는 쪽을 쓴다 (잡음을 예문 속 명령으로 지어낸 것).
    이때 {plain: 예문 없이 들은 말, prompted: 예문 쪽을 썼는지} 도 붙는다.
    """
    device = device or default_device("asr")
    x = wav_to_16k(wav_bytes)
    if is_silent(x):
        return {"text": "", "ms": 0, "silent": True}
    path = model_path("asr")
    if path is None:
        raise FileNotFoundError("음성 인식 모델이 없습니다")
    t0 = time.perf_counter()
    text = backend.whisper_transcribe(path, device, x, "ko")
    if not prompt:
        return {
            "text": text,
            "ms": int((time.perf_counter() - t0) * 1000),
            "silent": False,
        }
    from app.core import voice

    hinted = backend.whisper_transcribe(path, device, x, "ko", initial_prompt=prompt)
    limit = voice.PROMPT_MAX_DIFF if max_diff is None else max_diff
    chosen = voice.pick_prompted(text, hinted, limit)
    return {
        "text": chosen,
        "ms": int((time.perf_counter() - t0) * 1000),
        "silent": False,
        "plain": text,
        "hinted": hinted,  # 예문을 준 쪽 글자 (이름 판단에 쓴다, 12/14)
        "prompted": chosen == hinted and hinted != text,
    }


# ---------------- 말 → 계획 (Plan JSON) ----------------
SYSTEM = planner.SYSTEM
parse_json = planner.parse_json


def with_world_state(messages: list[dict], world_state: dict | None) -> list[dict]:
    """World State 요약(보이는 물건 · 빈 칸, 좌표 없음)을 사용자 말 바로 앞에 붙인다 (#87, interfaces.md 3장).

    매번 바뀌는 내용이라 시스템 문장(고정) 뒤 · 마지막 사용자 말 앞에 둔다 — 고정된 앞부분은
    그대로라 접두 캐시(앞부분 계산 재사용)를 해치지 않는다 (#163 리뷰).
    World State 가 없으면 그대로 — 지금처럼 등록된 물건 · Skill · 칸 목록만.
    """
    summary = logic.world_state_summary(world_state)
    if not summary:
        return messages
    out = [dict(m) for m in messages]
    last = max(i for i, m in enumerate(out) if m.get("role") == "user")
    out[last]["content"] = f"{summary}\n\n{out[last]['content']}"
    return out


def build_prompt(
    text: str,
    task: str,
    objects: list[str],
    skills: list[str],
    slots: list[str],
    world_state: dict | None = None,
) -> str:
    world = planner.load_world(settings.devices_config()["planner_world"], objects)
    messages = with_world_state(
        planner.build_messages(text, task, world, skills, slots), world_state
    )
    return "\n".join(message["content"] for message in messages)


def plan_schema(objects: list[str], skills: list[str], slots: list[str]) -> dict:
    """기존 호출자가 사용하는 interfaces.md 3장 스키마."""
    return planner.SCHEMA


def plan(
    text: str,
    task: str,
    objects: list[str],
    skills: list[str],
    slots: list[str],
    device: str | None = None,
    world_state: dict | None = None,
) -> dict:
    """화면용 계획과 Plan JSON, 모델 원문, 소요 시간, 사용한 경로를 반환한다.

    world_state 가 있으면 모델에 보이는 물건 · 빈 칸 요약을 함께 준다 (규칙 계획은 그대로).
    """
    t0 = time.perf_counter()
    world = planner.load_world(settings.devices_config()["planner_world"], objects)

    def generate(messages, schema):
        path = model_path("llm")
        if path is None:
            raise FileNotFoundError("AI 계획 모델이 없습니다")
        messages = with_world_state(messages, world_state)
        return backend.llm_generate_json(path, device or default_device("llm"), messages, schema)

    plan_json, raw, route = planner.plan_hybrid(text, task, world, skills, slots, generate)
    return {
        "plan": logic.from_plan_json(plan_json),
        "plan_json": plan_json,
        "raw": raw,
        "ms": int((time.perf_counter() - t0) * 1000),
        "route": route,
    }


# ---------------- 영상 (app/vision) ----------------
from app.vision.detect import HSV, cloth_state, detect_blocks, draw_boxes  # noqa: E402, F401 — 화면들이 ai.* 로 씀


def detect_hands(rgb: np.ndarray, depth: np.ndarray | None = None) -> list[dict]:
    """[{u, v, depth_mm|None}] 손 중심. 모델이 없으면 FileNotFoundError."""
    path = model_path("hand")
    if path is None:
        raise FileNotFoundError("손 인식 모델(hand_landmarker.task)이 없습니다")
    out = []
    for u, v in backend.hand_centers(path, rgb):
        dmm = None
        if depth is not None and 0 <= v < depth.shape[0] and 0 <= u < depth.shape[1]:
            patch = depth[max(0, v - 3) : v + 4, max(0, u - 3) : u + 4]
            vals = patch[patch > 0]
            dmm = int(np.median(vals)) if vals.size else None
        out.append({"u": u, "v": v, "depth_mm": dmm})
    return out
