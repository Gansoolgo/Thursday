"""추론 백엔드 — 모델 실행은 여기 한 곳에서만 (D-17 이식성 규칙 1, 리뷰: 박휘성 · 김효신).

1단계(노트북): OpenVINO GenAI (Whisper · 소형 언어 모델) + MediaPipe (손).
2단계(Pi + Hailo)로 옮길 때는 이 파일의 함수 속만 바꾸고, 부르는 쪽(app/ui)은 그대로 둔다.
다른 폴더는 OpenVINO · MediaPipe 를 직접 import 하지 않는다.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

_CACHE: dict[str, object] = {}


def available_devices() -> list[str]:
    import openvino as ov

    return list(ov.Core().available_devices)


def _get(name: str, make):
    if name not in _CACHE:
        _CACHE[name] = make()
    return _CACHE[name]


def whisper_transcribe(
    model_dir: Path, device: str, audio_16k: np.ndarray, language: str = "ko"
) -> str:
    """16 kHz 모노 float32 → 글자."""
    import openvino_genai as og

    pipe = _get(f"asr:{model_dir}:{device}", lambda: og.WhisperPipeline(str(model_dir), device))
    r = pipe.generate(audio_16k.tolist(), language=f"<|{language}|>", task="transcribe")
    return r.texts[0].strip()


def llm_generate_json(
    model_dir: Path,
    device: str,
    prompt: str | list[dict[str, str]],
    schema: dict | None,
    max_new_tokens: int = 160,
) -> str:
    """언어 모델 출력 글자. schema 가 있으면 구조화 출력으로 그 JSON 모양만 나오게 한다."""
    import openvino_genai as og

    pipe = _get(f"llm:{model_dir}:{device}", lambda: og.LLMPipeline(str(model_dir), device))
    use_messages = isinstance(prompt, list)
    if use_messages:
        tokenizer = pipe.get_tokenizer()
        try:
            prompt = tokenizer.apply_chat_template(
                prompt, add_generation_prompt=True, extra_context={"enable_thinking": False}
            )
        except TypeError:
            prompt = tokenizer.apply_chat_template(prompt, add_generation_prompt=True)
    cfg = og.GenerationConfig()
    if use_messages:
        cfg.apply_chat_template = False
    cfg.max_new_tokens, cfg.do_sample = max_new_tokens, False
    if schema is not None and hasattr(og, "StructuredOutputConfig"):
        cfg.structured_output_config = og.StructuredOutputConfig(json_schema=json.dumps(schema))
    return str(pipe.generate(prompt, cfg))


def llm_converse(pipe, tokenizer, messages, max_new_tokens: int) -> str:
    """올려 둔 계획기 모델로 일반 대화 답변을 생성한다."""
    import openvino_genai as og

    prompt = tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, extra_context={"enable_thinking": False}
    )
    cfg = og.GenerationConfig()
    cfg.max_new_tokens = max_new_tokens
    cfg.do_sample = False
    cfg.apply_chat_template = False
    return str(pipe.generate(prompt, cfg)).strip()


def hand_centers(model_path: Path, rgb: np.ndarray) -> list[tuple[int, int]]:
    """손 중심 픽셀 [(u, v)] — MediaPipe Hand Landmarker."""

    def make():
        import mediapipe as mp
        from mediapipe.tasks.python import vision
        from mediapipe.tasks.python.core.base_options import BaseOptions

        opts = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model_path)), num_hands=2
        )
        return mp, vision.HandLandmarker.create_from_options(opts)

    mp, lm = _get(f"hand:{model_path}", make)
    res = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
    h, w = rgb.shape[:2]
    return [
        (int(np.mean([p.x for p in hand]) * w), int(np.mean([p.y for p in hand]) * h))
        for hand in res.hand_landmarks
    ]
