import json
from argparse import Namespace
from array import array
from types import SimpleNamespace

import pytest

from spikes import mic_check


def test_pcm_levels():
    silence = mic_check.levels([0, 0])
    assert silence["peak_dbfs"] == silence["rms_dbfs"] == mic_check.FLOOR_DBFS
    assert silence["clipping_ratio"] == 0

    normal = mic_check.levels([8192, -8192, 0, 0])
    assert normal["peak_dbfs"] == pytest.approx(-12.0412)
    assert normal["rms_dbfs"] == pytest.approx(-15.0515)
    assert normal["clipping_ratio"] == 0

    clipped = mic_check.levels([-32768, 32767, 0, 0])
    assert clipped["peak_dbfs"] == 0
    assert clipped["clipping_ratio"] == 0.5


def test_warnings():
    assert mic_check.warnings(mic_check.levels([8192]), -60, 48) == []
    assert mic_check.warnings(mic_check.levels([32]), -60, 0) == ["너무 작음", "잡음 많음"]
    assert mic_check.warnings(mic_check.levels([32767]), -35, 35) == ["잘림", "잡음 많음"]


class FakeWhisper:
    def __init__(self):
        self.calls = []

    def generate(self, samples, *, language, task):
        self.calls.append((samples, language, task))
        return SimpleNamespace(texts=["hello"])


def test_recognition_language(monkeypatch):
    monkeypatch.setattr(mic_check.asr, "correct_transcript", lambda text: f"보정 {text}")
    pipe = FakeWhisper()
    assert mic_check.recognize(pipe, [0], "en") == "hello"
    assert pipe.calls == [([0.0], "en", "transcribe")]
    assert mic_check.recognize(pipe, [0], "ko") == ""
    assert len(pipe.calls) == 1
    assert mic_check.recognize(pipe, [8192], "ko") == "보정 hello"
    assert pipe.calls[-1] == ([0.25], "ko", "transcribe")


class FakeSounddevice:
    default = SimpleNamespace(device=(1, -1))

    def __init__(self):
        self.frames = iter([[32] * 48000, [8192], [8192]])

    def query_devices(self):
        return [
            {"name": "출력", "max_input_channels": 0},
            {"name": "기본 마이크", "max_input_channels": 1},
            {"name": "외장 마이크", "max_input_channels": 1},
        ]

    def RawInputStream(self, *, device, samplerate, channels, dtype, callback):
        assert (device, samplerate, channels, dtype) == (2, 16000, 1, "int16")
        frames = next(self.frames)

        class Stream:
            def __enter__(self):
                callback(array("h", frames).tobytes(), len(frames), None, None)

            def __exit__(self, *exc_info):
                pass

        return Stream()

    def sleep(self, milliseconds):
        assert milliseconds == 3000


@pytest.mark.parametrize("with_model", [False, True])
def test_report_and_no_default_wav(tmp_path, monkeypatch, capsys, with_model):
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    monkeypatch.setattr(mic_check.asr, "load_commands", lambda path: {"01": "hello", "02": "world"})
    args = Namespace(
        device_index=2,
        save_wav=None,
        model=tmp_path if with_model else None,
        device="GPU",
        lang="en",
        commands=None,
        count=1,
        out=tmp_path / "report.jsonl",
    )
    pipe = FakeWhisper()
    mic_check.run(args, FakeSounddevice(), lambda *args: pipe)
    rows = [json.loads(line) for line in args.out.read_text(encoding="utf-8").splitlines()]
    expected = ["device", "noise", "speech"]
    if with_model:
        expected += ["model", "transcript"]
    assert [row["type"] for row in rows] == [*expected, "summary"]
    assert rows[0]["index"] == 2
    assert rows[1]["duration_s"] == 3
    summary = rows[-1]
    assert summary["count"] == int(with_model)
    assert summary["warnings"] == []
    assert len(pipe.calls) == 2 * with_model
    if with_model:
        assert summary["mean_cer"] == 0
        elapsed = rows[-2]["end_to_display_s"]
        assert summary["mean_end_to_display_s"] == summary["max_end_to_display_s"] == elapsed
    assert not list(tmp_path.rglob("*.wav"))
    output = capsys.readouterr().out
    assert "기본 마이크 (기본)" in output
    assert f"요약 | 인식 {int(with_model)}문장 | 경고 없음" in output
