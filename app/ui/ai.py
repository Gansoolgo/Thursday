# ruff: noqa: E501  — 안내 문장(한글)과 프롬프트가 길어서 이 파일만 줄 길이 검사를 풉니다
"""Thursday 한방 — 실제 AI 모델 연결 (Issue #70, 리뷰: 김효신 · 박휘성).

- 음성 → 글자: Whisper (OpenVINO GenAI, whisper-small-int8). 조용하면 인식하지 않음 (Whisper 는 무음에서 말을 지어냄).
- 말 → 계획(Plan JSON): 소형 언어 모델 (OpenVINO GenAI, Qwen2.5-1.5B-Instruct-int4, 내장 GPU). 모델 선정은 #6 결과를 따름.
- 블록 색 인식: 카메라 영상에서 6색 블록 찾기 (OpenCV HSV). 보정(0-3)이 있으면 작업대 mm · 칸까지.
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

MODELS = {
    "asr": ("OpenVINO/whisper-small-int8-ov", "음성 인식 Whisper small (int8, 약 260 MB)"),
    "llm": ("OpenVINO/Qwen2.5-1.5B-Instruct-int4-ov", "AI 계획 Qwen2.5-1.5B (int4, 약 940 MB)"),
}
HAND_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
CACHE = Path.home() / ".cache" / "thursday"
SILENCE_RMS = 0.01  # 이보다 조용하면 '말 없음'

_PIPES: dict[str, object] = {}


# ---------------- 모델 준비 ----------------
def model_path(key: str) -> Path | None:
    if key == "hand":
        p = CACHE / "hand_landmarker.task"
        return p if p.exists() else None
    from huggingface_hub import snapshot_download

    try:
        return Path(snapshot_download(MODELS[key][0], local_files_only=True))
    except Exception:
        return None


def model_status(key: str) -> str:
    return "준비됨" if model_path(key) else "모델 없음 — 0-5 시작 전 점검 / 2-1 · 3-1 에서 내려받기"


def download(key: str) -> Path:
    if key == "hand":
        CACHE.mkdir(parents=True, exist_ok=True)
        dst = CACHE / "hand_landmarker.task"
        urllib.request.urlretrieve(HAND_URL, dst)
        return dst
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(MODELS[key][0]))


def devices() -> list[str]:
    import openvino as ov

    return list(ov.Core().available_devices)


def _pipe(key: str, device: str):
    """한 번 불러온 모델은 다시 쓰기 (불러오기 몇 초 걸림)."""
    name = f"{key}:{device}"
    if name not in _PIPES:
        import openvino_genai as og

        path = model_path(key)
        if path is None:
            raise FileNotFoundError(f"{MODELS[key][1]} 모델이 없습니다")
        _PIPES[name] = (
            og.WhisperPipeline(str(path), device)
            if key == "asr"
            else og.LLMPipeline(str(path), device)
        )
    return _PIPES[name]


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


def transcribe(wav_bytes: bytes, device: str = "CPU") -> dict:
    """{text, ms, silent}. 조용하면 인식하지 않는다."""
    x = wav_to_16k(wav_bytes)
    if is_silent(x):
        return {"text": "", "ms": 0, "silent": True}
    t0 = time.perf_counter()
    r = _pipe("asr", device).generate(x.tolist(), language="<|ko|>", task="transcribe")
    return {
        "text": r.texts[0].strip(),
        "ms": int((time.perf_counter() - t0) * 1000),
        "silent": False,
    }


# ---------------- 말 → 계획 (Plan JSON) ----------------
SYSTEM = """너는 작업대 조수 로봇팔의 계획기다. 사용자 말을 보고 JSON 하나만 출력한다. 설명 금지.
형식: {"decision": "act" | "ask" | "reject", "steps": [{"skill": 이름, "args": {"object_id": 물건, "slot_id": 칸}}], "question": 되물을 말 또는 null, "reply": 사용자에게 할 짧은 말}
규칙:
- skill 은 반드시 아래 목록 중 하나. 목록에 없는 동작이면 decision="reject".
- object_id 는 반드시 아래 물건 목록 중 하나. 없으면 decision="reject".
- slot_id 는 아래 칸 목록 중 하나 (필요할 때만).
- 무엇을 원하는지 하나로 정해지지 않으면 decision="ask", question 에 짧게 되묻는다.
- 위험하거나 사람에게 해가 되는 요청은 decision="reject".
- 좌표나 속도 숫자는 절대 쓰지 않는다 (칸 ID 만, D-16).
- reply 와 question 은 반드시 짧은 한국어.
예시:
사용자: "파랑 블록 줘" → {"decision": "act", "steps": [{"skill": "hand_over", "args": {"object_id": "block_blue"}}], "question": null, "reply": "파랑 블록 드릴게요"}
사용자: "트레이를 T 에 놓아 줘" → {"decision": "act", "steps": [{"skill": "pick_place", "args": {"object_id": "block_tray", "slot_id": "T"}}], "question": null, "reply": "트레이를 T 에 놓을게요"}
사용자: "블록 하나 줘" → {"decision": "ask", "steps": [], "question": "어떤 색 블록을 드릴까요?", "reply": "어떤 색이요?"}
사용자: "칼 가져와" → {"decision": "reject", "steps": [], "question": null, "reply": "등록되지 않은 물건이에요"}"""


def build_prompt(
    text: str, task: str, objects: list[str], skills: list[str], slots: list[str]
) -> str:
    return (
        f"{SYSTEM}\n작업: {task}\nskill 목록: {', '.join(skills)}\n물건 목록: {', '.join(objects)}\n칸 목록: {', '.join(slots)}\n"
        f'사용자: "{text}" →'
    )


def plan_schema(objects: list[str], skills: list[str], slots: list[str]) -> dict:
    """구조화 출력용 JSON 스키마 — 모델이 목록 밖 Skill · 물건 · 칸이나 깨진 JSON 을 낼 수 없게 한다."""
    return {
        "type": "object",
        "properties": {
            "decision": {"enum": ["act", "ask", "reject"]},
            "steps": {
                "type": "array",
                "maxItems": 12,
                "items": {
                    "type": "object",
                    "properties": {
                        "skill": {"enum": skills},
                        "args": {
                            "type": "object",
                            "properties": {
                                "object_id": {"enum": objects},
                                "slot_id": {"enum": slots},
                            },
                        },
                    },
                    "required": ["skill", "args"],
                },
            },
            "question": {"type": ["string", "null"]},
            "reply": {"type": "string"},
        },
        "required": ["decision", "steps", "question", "reply"],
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
    device: str = "GPU",
) -> dict:
    """{plan(dict|None), raw, ms}. 모델 출력이 JSON 이 아니면 plan=None (→ 안전 검사 2번에서 거절)."""
    import openvino_genai as og

    cfg = og.GenerationConfig()
    cfg.max_new_tokens, cfg.do_sample = 160, False
    if hasattr(
        og, "StructuredOutputConfig"
    ):  # 깨진 JSON · 목록 밖 값 방지 (OpenVINO GenAI 구조화 출력)
        cfg.structured_output_config = og.StructuredOutputConfig(
            json_schema=json.dumps(plan_schema(objects, skills, slots))
        )
    t0 = time.perf_counter()
    raw = str(_pipe("llm", device).generate(build_prompt(text, task, objects, skills, slots), cfg))
    return {"plan": parse_json(raw), "raw": raw, "ms": int((time.perf_counter() - t0) * 1000)}


# ---------------- 블록 색 인식 (OpenCV HSV) ----------------
HSV = {  # (H 낮음, H 높음, S 최소, V 최소) — OpenCV H 는 0~179. 조명에 따라 2-2 설정에서 조절 가능하게 할 예정
    "red": [(0, 8, 90, 70), (170, 179, 90, 70)],
    "orange": [(9, 20, 110, 90)],
    "yellow": [(21, 34, 90, 90)],
    "green": [(40, 85, 70, 50)],
    "blue": [(95, 130, 90, 50)],
    "white": [(0, 179, 0, 200)],
}


def detect_blocks(rgb: np.ndarray, min_area: int = 250, H=None, slots=None) -> list[dict]:
    """카메라 화면에서 6색 블록. H(보정)가 있으면 작업대 mm, slots 가 있으면 가장 가까운 칸."""
    import cv2

    from app.ui import calib as cb

    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    out = []
    for color, ranges in HSV.items():
        mask = np.zeros(hsv.shape[:2], np.uint8)
        for h1, h2, smin, vmin in ranges:
            smax = 40 if color == "white" else 255
            mask |= cv2.inRange(hsv, (h1, smin, vmin), (h2, smax, 255))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        n, _, stats, cent = cv2.connectedComponentsWithStats(mask)
        for i in range(1, n):
            x, y, w, h, area = stats[i]
            if area < min_area or w > rgb.shape[1] * 0.5 or h > rgb.shape[0] * 0.5:
                continue
            fill = area / float(w * h)
            d = {
                "color": color,
                "u": int(cent[i][0]),
                "v": int(cent[i][1]),
                "box": [int(x), int(y), int(w), int(h)],
                "conf": round(min(1.0, fill), 2),
                "x_mm": None,
                "y_mm": None,
                "slot": None,
            }
            if H is not None:
                mx, my = cb.to_mm(H, [[cent[i][0], cent[i][1]]])[0]
                d["x_mm"], d["y_mm"] = round(float(mx), 1), round(float(my), 1)
                if slots:
                    s = min(
                        slots, key=lambda s: (s.center_mm[0] - mx) ** 2 + (s.center_mm[1] - my) ** 2
                    )
                    if (
                        abs(s.center_mm[0] - mx) <= s.size_mm[0] / 2 + 10
                        and abs(s.center_mm[1] - my) <= s.size_mm[1] / 2 + 10
                    ):
                        d["slot"] = s.id
            out.append(d)
    return out


def draw_boxes(rgb: np.ndarray, dets: list[dict], hands: list[dict] | None = None) -> np.ndarray:
    import cv2

    img = rgb.copy()
    for d in dets:
        x, y, w, h = d["box"]
        cv2.rectangle(img, (x, y), (x + w, y + h), (124, 240, 160), 2)
        cv2.putText(
            img,
            f"{d['color']} {d['conf']:.2f}",
            (x, max(12, y - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
        )
    for hd in hands or []:
        cv2.circle(img, (hd["u"], hd["v"]), 18, (240, 180, 60), 3)
    return img


# ---------------- 손 찾기 (MediaPipe) ----------------
def detect_hands(rgb: np.ndarray, depth: np.ndarray | None = None) -> list[dict]:
    """[{u, v, depth_mm|None}] 손 중심 (손목~손가락 평균). 모델이 없으면 FileNotFoundError."""
    if "hand" not in _PIPES:
        path = model_path("hand")
        if path is None:
            raise FileNotFoundError("손 인식 모델(hand_landmarker.task)이 없습니다")
        import mediapipe as mp
        from mediapipe.tasks.python import vision
        from mediapipe.tasks.python.core.base_options import BaseOptions

        opts = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(path)), num_hands=2
        )
        _PIPES["hand"] = (mp, vision.HandLandmarker.create_from_options(opts))
    mp, lm = _PIPES["hand"]
    res = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    h, w = rgb.shape[:2]
    out = []
    for hand in res.hand_landmarks:
        u = int(np.mean([p.x for p in hand]) * w)
        v = int(np.mean([p.y for p in hand]) * h)
        dmm = None
        if depth is not None and 0 <= v < depth.shape[0] and 0 <= u < depth.shape[1]:
            patch = depth[max(0, v - 3) : v + 4, max(0, u - 3) : u + 4]
            vals = patch[patch > 0]
            dmm = int(np.median(vals)) if vals.size else None
        out.append({"u": u, "v": v, "depth_mm": dmm})
    return out


# ---------------- 손수건 상태 (규칙) ----------------
def cloth_state(rgb: np.ndarray, min_area_frac: float = 0.03) -> dict:
    """가장 큰 밝은 덩어리(손수건)의 윤곽 꼭짓점 수로 판단: 4 = 펴짐, 5 = 모서리 1개, 6 = 2개, 그 외 · 오목함 = 구김."""
    import cv2

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    _, mask = cv2.threshold(
        cv2.GaussianBlur(gray, (5, 5), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cs:
        return {"state": None, "vertices": 0, "solidity": 0.0, "contour": None}
    c = max(cs, key=cv2.contourArea)
    area = cv2.contourArea(c)
    if area < min_area_frac * rgb.shape[0] * rgb.shape[1]:
        return {"state": None, "vertices": 0, "solidity": 0.0, "contour": None}
    approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
    solidity = area / max(1.0, cv2.contourArea(cv2.convexHull(c)))
    nv = len(approx)
    state = (
        "crumpled"
        if solidity < 0.9 or nv > 6
        else {4: "flat", 5: "c1", 6: "c2"}.get(nv, "crumpled")
    )
    return {
        "state": state,
        "vertices": nv,
        "solidity": round(float(solidity), 3),
        "contour": approx.reshape(-1, 2).tolist(),
    }
