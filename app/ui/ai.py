# ruff: noqa: E501  — 안내 문장(한글)과 프롬프트가 길어서 이 파일만 줄 길이 검사를 풉니다
"""Thursday 한방 — 실제 AI 모델 연결 (Issue #70, 리뷰: 김효신 · 박휘성).

- 음성 → 글자: Whisper (OpenVINO GenAI, whisper-small-int8). 조용하면 인식하지 않음 (Whisper 는 무음에서 말을 지어냄).
- 말 → 계획(Plan JSON): 소형 언어 모델 (OpenVINO GenAI, Qwen2.5-1.5B-Instruct-int4, 내장 GPU). 모델 선정은 #6 결과를 따름.
- 블록 색 인식 · 손수건 상태: app/vision/detect.py, 모델 실행: app/vision/backend.py (D-17 규칙 1).
- 손 찾기: MediaPipe Hand Landmarker (손 위 전달 · 손 보이면 정지).
- 손수건 상태: 천 윤곽의 꼭짓점 수로 펴짐 / 모서리 1 · 2개 접힘 / 구김 판단 (D-07, 규칙).
모델 파일은 레포에 넣지 않고 Hugging Face 캐시(~/.cache/huggingface) · ~/.cache/thursday 에 받습니다.
모델이 없으면 가짜 결과 대신 '모델 없음' 을 알려 줍니다.
"""

from __future__ import annotations

import io
import json
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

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


def transcribe(wav_bytes: bytes, device: str | None = None) -> dict:
    """{text, ms, silent}. 조용하면 인식하지 않는다."""
    device = device or default_device("asr")
    x = wav_to_16k(wav_bytes)
    if is_silent(x):
        return {"text": "", "ms": 0, "silent": True}
    path = model_path("asr")
    if path is None:
        raise FileNotFoundError("음성 인식 모델이 없습니다")
    t0 = time.perf_counter()
    text = backend.whisper_transcribe(path, device, x, "ko")
    return {
        "text": text,
        "ms": int((time.perf_counter() - t0) * 1000),
        "silent": False,
    }


# ---------------- 말 → 계획 (Plan JSON) ----------------
SYSTEM = """너는 작업대 조수 로봇팔의 계획기다. 사용자 말을 보고 JSON 하나만 출력한다. 설명 금지.
형식 (interfaces.md 3장): {"decision": "execute" | "ask" | "reject", "goal": 짧은 목표, "task_id": null, "steps": [{"skill": 이름, "object_id": 물건 또는 null, "slot_id": 칸 또는 null}], "question": 되물을 말 또는 null, "reason": 거절 이유 또는 null}
규칙:
- skill 은 반드시 아래 목록 중 하나. 목록에 없는 동작이면 decision="reject".
- object_id 는 반드시 아래 물건 목록 중 하나. 없으면 decision="reject".
- slot_id 는 아래 칸 목록 중 하나 (필요 없으면 null).
- 무엇을 원하는지 하나로 정해지지 않으면 decision="ask", question 에 짧게 되묻는다.
- 위험하거나 사람에게 해가 되는 요청은 decision="reject".
- 좌표나 속도 숫자는 절대 쓰지 않는다 (칸 ID 만, D-16).
- goal · question · reason 은 짧은 한국어. ask 면 question, reject 면 reason 을 채우고 steps 는 빈 배열.
예시:
사용자: "파랑 블록 줘" → {"decision": "execute", "goal": "파랑 블록 드릴게요", "task_id": null, "steps": [{"skill": "hand_over", "object_id": "block_blue", "slot_id": null}], "question": null, "reason": null}
사용자: "트레이를 T 에 놓아 줘" → {"decision": "execute", "goal": "트레이를 T 에 놓을게요", "task_id": null, "steps": [{"skill": "pick_place", "object_id": "block_tray", "slot_id": "T"}], "question": null, "reason": null}
사용자: "블록 하나 줘" → {"decision": "ask", "goal": "블록 전달", "task_id": null, "steps": [], "question": "어떤 색 블록을 드릴까요?", "reason": null}
사용자: "칼 가져와" → {"decision": "reject", "goal": "칼 전달", "task_id": null, "steps": [], "question": null, "reason": "등록되지 않은 물건이에요"}"""


def build_prompt(
    text: str, task: str, objects: list[str], skills: list[str], slots: list[str]
) -> str:
    return (
        f"{SYSTEM}\n작업: {task}\nskill 목록: {', '.join(skills)}\n물건 목록: {', '.join(objects)}\n칸 목록: {', '.join(slots)}\n"
        f'사용자: "{text}" →'
    )


def plan_schema(objects: list[str], skills: list[str], slots: list[str]) -> dict:  # noqa: ARG001
    """구조화 출력용 JSON 스키마 = interfaces.md 3장 그대로 ("이 스키마를 그대로 넣습니다").

    물건 · 칸이 목록에 있는지는 Gate 4 · 6번이 본다 (리뷰 #77). 인자는 호출 모양을 유지하려고 남겨 둠.
    """
    return {
        "type": "object",
        "properties": {
            "decision": {"enum": ["execute", "ask", "reject"]},
            "goal": {"type": "string"},
            "task_id": {"type": ["string", "null"]},
            "steps": {
                "type": "array",
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "properties": {
                        "skill": {
                            "enum": ["pick_place", "hand_over", "optimize_layout", "verify_result"]
                        },
                        "object_id": {"type": ["string", "null"]},
                        "slot_id": {"type": ["string", "null"]},
                    },
                    "required": ["skill", "object_id", "slot_id"],
                },
            },
            "question": {"type": ["string", "null"]},
            "reason": {"type": ["string", "null"]},
        },
        "required": ["decision", "goal", "task_id", "steps", "question", "reason"],
    }


def parse_json(out: str) -> dict | None:
    a, b = out.find("{"), out.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        v = json.loads(out[a : b + 1])
    except json.JSONDecodeError:
        return None
    return v if isinstance(v, dict) else None


def plan(
    text: str,
    task: str,
    objects: list[str],
    skills: list[str],
    slots: list[str],
    device: str | None = None,
) -> dict:
    """{plan(dict|None), plan_json, raw, ms}. 구조화 출력으로 목록 밖 값 · 깨진 JSON 을 막고, 그래도 아니면 plan=None (→ 검사 2번 거절)."""
    path = model_path("llm")
    if path is None:
        raise FileNotFoundError("AI 계획 모델이 없습니다")
    t0 = time.perf_counter()
    raw = backend.llm_generate_json(
        path,
        device or default_device("llm"),
        build_prompt(text, task, objects, skills, slots),
        plan_schema(objects, skills, slots),
    )
    plan_json = parse_json(
        raw
    )  # interfaces.md 3장 모양 (#6 계획기와 같은 모양) — 기록 · 디버그용으로 같이 남김
    return {
        "plan": logic.from_plan_json(plan_json),  # 화면용 내부 모양 (act · args · reply)
        "plan_json": plan_json,
        "raw": raw,
        "ms": int((time.perf_counter() - t0) * 1000),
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
