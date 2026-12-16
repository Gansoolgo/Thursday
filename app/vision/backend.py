"""추론 백엔드 — 모델 실행은 여기 한 곳에서만 (D-17 이식성 규칙 1, 리뷰: 박휘성 · 김효신).

1단계(노트북): OpenVINO GenAI (Whisper · 소형 언어 모델) + MediaPipe (손).
2단계(Pi + Hailo)로 옮길 때는 이 파일의 함수 속만 바꾸고, 부르는 쪽(app/ui)은 그대로 둔다.
다른 폴더는 OpenVINO · MediaPipe 를 직접 import 하지 않는다.
"""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path

import numpy as np

_LLM_LOCK = threading.Lock()
_CACHE: dict[str, object] = {}
# 모델마다 잠금 하나: 미리 읽기 스레드와 첫 요청이 같은 모델을 두 번 읽지 않게.
# 다른 모델(Whisper 등)은 Phi 를 읽는 동안 기다리지 않는다
_LOAD_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_LOCK = threading.Lock()


def available_devices() -> list[str]:
    import openvino as ov

    return list(ov.Core().available_devices)


def _get(name: str, make):
    if name not in _CACHE:
        with _LOCKS_LOCK:
            lock = _LOAD_LOCKS.setdefault(name, threading.Lock())
        with lock:
            if name not in _CACHE:
                _CACHE[name] = make()
    return _CACHE[name]


def whisper_transcribe(
    model_dir: Path,
    device: str,
    audio_16k: np.ndarray,
    language: str = "ko",
    initial_prompt: str | None = None,
) -> str:
    """16 kHz 모노 float32 → 글자. initial_prompt = 앞에 들은 셈 치는 예문 (우리 단어를 알려 줌)."""
    import openvino_genai as og

    pipe = _get(f"asr:{model_dir}:{device}", lambda: og.WhisperPipeline(str(model_dir), device))
    kw = {"language": f"<|{language}|>", "task": "transcribe"}
    if initial_prompt:
        kw["initial_prompt"] = initial_prompt
    r = pipe.generate(audio_16k.tolist(), **kw)
    return r.texts[0].strip()


def llm_warm(model_dir: Path, device: str) -> None:
    """언어 모델을 미리 읽어 둔다 (첫 대답이 모델 읽기 8~10초 때문에 늦지 않게)."""
    import openvino_genai as og

    _get(f"llm:{model_dir}:{device}", lambda: og.LLMPipeline(str(model_dir), device))


def llm_generate_json(
    model_dir: Path,
    device: str,
    prompt: str | list[dict[str, str]],
    schema: dict | None,
    max_new_tokens: int = 160,
) -> str:
    # 조립 추천과 음성 명령이 같은 모델을 동시에 실행하지 않게 한다.
    with _LLM_LOCK:
        return _generate_json(model_dir, device, prompt, schema, max_new_tokens)


def _generate_json(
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


def _wide(v: float) -> float:
    return min(2.0, max(-1.0, v))


def hand_landmarks(model_path: Path, rgb: np.ndarray) -> list[list[tuple[float, float]]]:
    """손마다 마디 21개 (x, y). 0~1 정규화 좌표 (MediaPipe Hand Landmarker)."""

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
    # 화면 가장자리에서는 MediaPipe 좌표가 0~1 밖으로 나올 수 있다. 0~1 로 잘라 버리면 화면 밖의
    # 두 손끝이 같은 점이 되어 손가락을 벌려도 '집기' 로 읽히므로, 거리가 보존되도록 넓은 범위
    # (-1~2)까지만 제한한다 (화면에 쓰는 쪽이 커서 위치를 0~1 로 자른다). 숫자가 아닌 손은 뺀다.
    hands = []
    for hand in res.hand_landmarks:
        pts = [(float(p.x), float(p.y)) for p in hand]
        if not all(math.isfinite(v) for pt in pts for v in pt):
            continue
        hands.append([(_wide(x), _wide(y)) for x, y in pts])
    return hands


def _infer(model, batch: np.ndarray):
    """컴파일한 모델로 한 번 추론 → 출력들 (모델 출력 순서).

    부를 때마다 추론 요청을 새로 만든다. `model(batch)` 는 모델 안의 요청 하나를 함께 써서, 두
    스레드가 같은 모델을 동시에 부르면 `RuntimeError: Infer Request is busy` 가 난다 (12/15 조립:
    팔 1 · 팔 2 손목 맞추기가 동시에 조각 분할을 불러 팔 2 가 STATE_INVALID 로 섬, 두 번).
    요청을 따로 만들면 OpenVINO 가 동시 추론을 받는다.
    """
    return model.create_infer_request().infer(batch).values()


def soma_segmentation(
    model_path: Path,
    device: str,
    rgb: np.ndarray,
    confidence: float = 0.5,
    box_grow: float = 0.0,
) -> list[tuple[str, float, np.ndarray]]:
    """팀 YOLO OpenVINO 모델에서 (조각 ID, 점수, 원본 해상도 마스크)를 얻는다.

    마스크는 모델 상자 안으로 자른다. box_grow 만큼 상자를 넓혀 자를 수 있다 (0.15 = 가로 · 세로
    15%). 손목 카메라처럼 조각이 가까우면 상자가 조각 끝보다 짧게 나와 끝 칸이 잘린다 (#183).
    넓히면 상자 밖 배경 조각이 섞일 수 있어, 쓰는 쪽에서 가장 큰 덩어리만 남긴다.
    """
    if box_grow < 0:
        raise ValueError("box_grow 는 0 이상이어야 합니다.")
    import openvino as ov
    from PIL import Image

    if rgb.ndim != 3 or rgb.shape[2] != 3 or not rgb.size or rgb.dtype != np.uint8:
        raise ValueError("비어 있지 않은 RGB uint8 이미지가 필요합니다.")
    height, width = rgb.shape[:2]
    ratio = 640 / max(height, width)
    w, h = max(1, round(width * ratio)), max(1, round(height * ratio))
    x, y = (640 - w) // 2, (640 - h) // 2
    padded = np.full((640, 640, 3), 114, dtype=np.uint8)
    padded[y : y + h, x : x + w] = Image.fromarray(rgb).resize((w, h), Image.Resampling.BILINEAR)
    batch = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32) / 255
    model = _get(
        f"soma-seg:{model_path.resolve()}:{device}",
        lambda: ov.Core().compile_model(model_path, device),
    )
    rows, proto = _infer(model, batch)
    if rows.shape != (1, 43, 8400) or proto.shape != (1, 32, 160, 160):
        raise ValueError("지원하는 팀 YOLO 분할 출력 형식이 아닙니다.")
    rows = rows[0].T
    classes = rows[:, 4:11].argmax(axis=1)
    scores = rows[:, 4:11].max(axis=1)
    boxes = np.column_stack((rows[:, :2] - rows[:, 2:4] / 2, rows[:, :2] + rows[:, 2:4] / 2))
    area = (boxes[:, 2:] - boxes[:, :2]).clip(0).prod(axis=1)
    remaining = np.flatnonzero(scores >= confidence)
    remaining = remaining[np.argsort(-scores[remaining])]
    axis = (np.arange(160) + 0.5) * 4
    detections = []
    while remaining.size and len(detections) < 50:
        idx, rest = remaining[0], remaining[1:]
        lo = np.maximum(boxes[idx, :2], boxes[rest, :2])
        hi = np.minimum(boxes[idx, 2:], boxes[rest, 2:])
        intersection = (hi - lo).clip(0).prod(axis=1)
        union = np.maximum(area[idx] + area[rest] - intersection, 1e-6)
        remaining = rest[(classes[rest] != classes[idx]) | (intersection / union <= 0.5)]
        left, top, right, bottom = boxes[idx]
        gx, gy = (right - left) * box_grow / 2, (bottom - top) * box_grow / 2
        left, top, right, bottom = left - gx, top - gy, right + gx, bottom + gy
        mask = (rows[idx, 11:] @ proto[0].reshape(32, -1)).reshape(160, 160) > 0
        mask &= ((axis >= top) & (axis < bottom))[:, None]
        mask &= ((axis >= left) & (axis < right))[None, :]
        mask_image = Image.fromarray(mask).resize((640, 640), Image.Resampling.NEAREST)
        mask_image = mask_image.crop((x, y, x + w, y + h))
        mask_image = mask_image.resize((width, height), Image.Resampling.NEAREST)
        if mask_image.getbbox():
            # 반 4 = 갈색 조각, 반 5 = 초록 조각으로 학습했다. 12/15 팀 결정으로 초록 = A, 갈색 = B.
            piece_id = f"soma_{'vltzbap'[classes[idx]]}_0"
            detections.append((piece_id, float(scores[idx]), np.asarray(mask_image)))
    return detections


PALM_CLASSES = ("left_palm", "right_palm", "hand_other", "palm_area")  # hand3_v2 클래스 순서 (#38)
GRIP_ON_PALM = "gripper_on_palm"  # hand3_v3 의 5번째 클래스: 손바닥 바로 위에 그리퍼가 옴
PALM_CLASSES_V3 = (*PALM_CLASSES, GRIP_ON_PALM)


def palm_classes(channels: int) -> tuple[str, ...]:
    """손바닥 모델 출력의 채널 수 (4 + 클래스 수 + 마스크 32) → 클래스 이름. 모르면 ValueError."""
    for names in (PALM_CLASSES, PALM_CLASSES_V3):
        if channels == 4 + len(names) + 32:
            return names
    raise ValueError("지원하는 손바닥 분할 출력 형식이 아닙니다.")


def palm_model_classes(model_path: Path) -> tuple[str, ...]:
    """손바닥 모델 파일의 클래스 이름 (추론하지 않고 출력 크기만 읽는다)."""
    import openvino as ov

    shape = ov.Core().read_model(model_path).outputs[0].get_partial_shape()
    return palm_classes(shape[1].get_length())


def palm_segmentation(
    model_path: Path,
    device: str,
    rgb: np.ndarray,
    confidence: float = 0.5,
    cache_tag: str = "",
) -> list[tuple[str, float, np.ndarray]]:
    """손바닥 분할 (박휘성 hand3_v2 · v3, #38 · #230): (클래스, 점수, 원본 해상도 마스크).

    cache_tag: 다른 스레드에서 따로 부를 때 다른 이름을 주면 모델을 따로 올린다 (한 모델을 두
    스레드가 같이 부르지 않게 — 위 카메라 손바닥 스레드와 측면 화면 스레드).

    클래스: left_palm · right_palm (손바닥이 위인 손 전체) · hand_other (손바닥 아닌 손) ·
    palm_area (손가락을 뺀 손바닥 부분) · v3 만 gripper_on_palm (손바닥 위 그리퍼 도착).
    클래스 수는 출력 크기로 안다. 손 클래스(앞 셋)끼리는 같은 손이면 점수 높은 것 하나만
    남긴다. 손 윤곽과 손바닥 부분은 겹쳐도 둘 다 남긴다 (spikes/hand3/hand3_view.py 와 같음).
    입력은 RGB uint8 (확인 도구는 BGR 을 받아 뒤집는다 — 여기서는 뒤집지 않는다).
    """
    import openvino as ov
    from PIL import Image

    if rgb.ndim != 3 or rgb.shape[2] != 3 or not rgb.size or rgb.dtype != np.uint8:
        raise ValueError("비어 있지 않은 RGB uint8 이미지가 필요합니다.")
    height, width = rgb.shape[:2]
    ratio = 640 / max(height, width)
    w, h = max(1, round(width * ratio)), max(1, round(height * ratio))
    x, y = (640 - w) // 2, (640 - h) // 2
    padded = np.full((640, 640, 3), 114, dtype=np.uint8)
    padded[y : y + h, x : x + w] = Image.fromarray(rgb).resize((w, h), Image.Resampling.BILINEAR)
    batch = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32) / 255
    model = _get(
        f"palm-seg:{Path(model_path).resolve()}:{device}:{cache_tag}",
        lambda: ov.Core().compile_model(model_path, device),
    )
    rows, proto = _infer(model, batch)
    if rows.ndim != 3 or rows.shape[::2] != (1, 8400) or proto.shape != (1, 32, 160, 160):
        raise ValueError("지원하는 손바닥 분할 출력 형식이 아닙니다.")
    names = palm_classes(rows.shape[1])
    nc = len(names)
    rows = rows[0].T
    classes = rows[:, 4 : 4 + nc].argmax(axis=1)
    scores = rows[:, 4 : 4 + nc].max(axis=1)
    boxes = np.column_stack((rows[:, :2] - rows[:, 2:4] / 2, rows[:, :2] + rows[:, 2:4] / 2))
    area = (boxes[:, 2:] - boxes[:, :2]).clip(0).prod(axis=1)
    remaining = np.flatnonzero(scores >= confidence)
    remaining = remaining[np.argsort(-scores[remaining])]
    axis = (np.arange(160) + 0.5) * 4
    detections = []
    while remaining.size and len(detections) < 20:
        idx, rest = remaining[0], remaining[1:]
        lo = np.maximum(boxes[idx, :2], boxes[rest, :2])
        hi = np.minimum(boxes[idx, 2:], boxes[rest, 2:])
        intersection = (hi - lo).clip(0).prod(axis=1)
        union = np.maximum(area[idx] + area[rest] - intersection, 1e-6)
        same = (classes[rest] == classes[idx]) | ((classes[rest] < 3) & (classes[idx] < 3))
        remaining = rest[~same | (intersection / union <= 0.5)]
        left, top, right, bottom = boxes[idx]
        mask = (rows[idx, 4 + nc :] @ proto[0].reshape(32, -1)).reshape(160, 160) > 0
        mask &= ((axis >= top) & (axis < bottom))[:, None]
        mask &= ((axis >= left) & (axis < right))[None, :]
        mask_image = Image.fromarray(mask).resize((640, 640), Image.Resampling.NEAREST)
        mask_image = mask_image.crop((x, y, x + w, y + h))
        mask_image = mask_image.resize((width, height), Image.Resampling.NEAREST)
        if mask_image.getbbox():
            detections.append((names[classes[idx]], float(scores[idx]), np.asarray(mask_image)))
    return detections
