"""app/ui/ai.py 테스트.

- 계산 부분(음성 변환 · JSON 꺼내기 · 블록 색 · 손수건 윤곽)은 항상 시험.
- 실제 모델 시험은 모델이 이 PC 에 있을 때만 (CI 에는 모델이 없어서 건너뜀).
"""

import io
import wave

import numpy as np
import pytest

from app.ui import ai
from app.ui import logic as lg

cv2 = pytest.importorskip("cv2")


def _wav(x: np.ndarray, sr: int = 48000) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()


def test_wav_resampled_to_16k_and_silence_detected():
    sr = 48000
    tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(sr) / sr)
    x = ai.wav_to_16k(_wav(tone, sr))
    assert abs(len(x) - 16000) <= 2 and x.dtype == np.float32
    assert not ai.is_silent(x)
    assert ai.is_silent(ai.wav_to_16k(_wav(np.zeros(sr), sr)))


def test_silent_audio_is_not_transcribed():
    r = ai.transcribe(_wav(np.zeros(48000)), device="CPU")
    assert r == {"text": "", "ms": 0, "silent": True}


def test_parse_json_from_model_output():
    assert ai.parse_json('설명 {"decision": "act", "steps": []} 끝') == {
        "decision": "act",
        "steps": [],
    }
    assert ai.parse_json("JSON 아님") is None
    assert ai.parse_json("{깨진 json") is None


def test_prompt_lists_only_registered_things():
    p = ai.build_prompt("노랑 줘", "block_a", ["block_yellow"], ["hand_over"], ["H"])
    assert "block_yellow" in p and "hand_over" in p and "노랑 줘" in p


def test_detect_blocks_finds_colored_squares():
    img = np.full((240, 320, 3), 60, np.uint8)
    img[40:80, 40:80] = (220, 30, 30)  # 빨강 (RGB)
    img[120:160, 200:240] = (30, 60, 220)  # 파랑
    colors = sorted(d["color"] for d in ai.detect_blocks(img, min_area=200))
    assert colors == ["blue", "red"]


def _poly(points):
    img = np.zeros((300, 300, 3), np.uint8)
    cv2.fillPoly(img, [np.array(points, np.int32)], (230, 230, 230))
    return img


def test_cloth_state_by_corners():
    assert ai.cloth_state(_poly([(50, 50), (250, 50), (250, 250), (50, 250)]))["state"] == "flat"
    assert (
        ai.cloth_state(_poly([(50, 50), (190, 50), (250, 110), (250, 250), (50, 250)]))["state"]
        == "c1"
    )
    assert (
        ai.cloth_state(_poly([(50, 50), (190, 50), (250, 110), (250, 250), (110, 250), (50, 190)]))[
            "state"
        ]
        == "c2"
    )
    assert ai.cloth_state(np.zeros((100, 100, 3), np.uint8))["state"] is None


@pytest.mark.skipif(ai.model_path("llm") is None, reason="AI 계획 모델이 이 PC 에 없음 (CI)")
def test_real_llm_plan_passes_gate():
    objs = ["block_yellow", "block_blue", "block_red", "block_tray"]
    skills = ["pick_place", "hand_over", "verify_result"]
    r = ai.plan("노랑 블록 줘", "block_a", objs, skills, ["S1", "T", "H"])
    g = lg.gate_plan("노랑 블록 줘", r["plan"], skills=skills, objects=objs, slots=["S1", "T", "H"])
    assert r["plan"] is not None, r["raw"]
    assert g["v"] in ("OK", "ASK"), (g, r["raw"])


def test_models_and_devices_come_from_config():
    from app.ui import settings

    cfg = settings.devices_config()
    assert set(cfg["models"]) >= {"asr", "llm", "hand"} and set(cfg["inference"]) >= {"asr", "llm"}
    assert ai.default_device("llm") == cfg["inference"]["llm"]


def test_plan_schema_and_prompt_follow_interfaces_ch3():
    s = ai.plan_schema(["block_blue"], ["hand_over"], ["H"])
    assert s["properties"]["decision"]["enum"] == ["execute", "ask", "reject"]
    assert s["required"] == ["decision", "goal", "task_id", "steps", "question", "reason"]
    assert s["properties"]["steps"]["items"]["required"] == ["skill", "object_id", "slot_id"]
    assert '"decision": "execute"' in ai.SYSTEM and '"args"' not in ai.SYSTEM


def test_transcribe_with_prompt_runs_twice_and_keeps_close_result(monkeypatch, tmp_path):
    calls = []

    def fake(path, device, x, lang, initial_prompt=None):
        calls.append(initial_prompt)
        return "T 조각 줘." if initial_prompt else "티 조각초"

    monkeypatch.setattr(ai, "model_path", lambda kind: tmp_path)
    monkeypatch.setattr(ai.backend, "whisper_transcribe", fake)
    tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(48000) / 48000)
    r = ai.transcribe(_wav(tone), device="CPU", prompt="써스데이, T 조각 줘.")
    assert calls == [None, "써스데이, T 조각 줘."]
    assert r["text"] == "T 조각 줘." and r["plain"] == "티 조각초" and r["prompted"] is True


def test_transcribe_with_prompt_drops_made_up_command(monkeypatch, tmp_path):
    def fake(path, device, x, lang, initial_prompt=None):
        return "사진 찍어 줘." if initial_prompt else "감사합니다."

    monkeypatch.setattr(ai, "model_path", lambda kind: tmp_path)
    monkeypatch.setattr(ai.backend, "whisper_transcribe", fake)
    tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(48000) / 48000)
    r = ai.transcribe(_wav(tone), device="CPU", prompt="사진 찍어 줘.")
    assert r["text"] == "감사합니다." and r["prompted"] is False


def test_transcribe_without_prompt_runs_once(monkeypatch, tmp_path):
    calls = []

    def fake(path, device, x, lang, initial_prompt=None):
        calls.append(initial_prompt)
        return "녹화 시작해줘"

    monkeypatch.setattr(ai, "model_path", lambda kind: tmp_path)
    monkeypatch.setattr(ai.backend, "whisper_transcribe", fake)
    tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(48000) / 48000)
    r = ai.transcribe(_wav(tone), device="CPU")
    assert calls == [None] and r["text"] == "녹화 시작해줘"
