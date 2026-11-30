"""실제 모델 없이 #6 영어 비교의 입력·생성·요약을 확인한다."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

from spikes import llm_plan, llm_plan_en

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_parallel_command_files():
    korean, english = (SAMPLES / f"commands_holdout3_{lang}.txt" for lang in ("ko", "en"))
    ko_commands, en_commands = map(llm_plan.load_commands, (korean, english))
    assert len(ko_commands) == len(en_commands) == 40
    for ko, en in zip(ko_commands, en_commands, strict=True):
        assert ko[1:] == en[1:]
        assert en[0] and not re.search("[가-힣ㄱ-ㅣ]", en[0])

    def fields(path):
        return [
            line.split("|")
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]

    for ko, en in zip(fields(korean), fields(english), strict=True):
        assert ko[:2] == en[:2]
        assert ko[3:] == en[3:]


def test_english_prompt_preserves_world_and_examples():
    messages = llm_plan_en.build_messages_en("Hand me the V piece.")
    assert not any(re.search("[가-힣ㄱ-ㅣ]", message["content"]) for message in messages)
    positions = r"\w+_0@S[1-9]"
    assert re.findall(positions, messages[0]["content"]) == re.findall(positions, llm_plan.WORLD_V4)
    assert messages[-1] == {"role": "user", "content": "Hand me the V piece."}
    answers = [
        json.loads(message["content"]) for message in messages if message["role"] == "assistant"
    ]
    for english, (_, korean) in zip(answers, llm_plan.V4_SHOTS, strict=True):
        assert llm_plan.schema_ok(english)
        for key in ("decision", "steps", "task_id"):
            assert english[key] == korean[key]


def test_measure_and_summary_with_fake_engine(monkeypatch, tmp_path, capsys):
    sent = []

    class FakeTokenizer:
        def apply_chat_template(self, messages, *, add_generation_prompt, extra_context):
            assert add_generation_prompt and extra_context == {"enable_thinking": False}
            return messages

        def encode(self, prompt):
            return SimpleNamespace(input_ids=SimpleNamespace(data=[[1, 2]]))

    def generate(prompts, config):
        sent.extend(prompts)
        return SimpleNamespace(
            texts=[json.dumps(llm_plan.V4_SHOTS[0][1])],
            perf_metrics=SimpleNamespace(
                get_ttft=lambda: SimpleNamespace(mean=10),
                get_num_generated_tokens=lambda: 12,
            ),
        )

    engine = {
        "pipe": SimpleNamespace(generate=generate),
        "tok": FakeTokenizer(),
        "cfg": object(),
        "load_s": 1,
        "warmup_s": 2,
        "ov_genai": "fake",
    }
    monkeypatch.setattr(llm_plan, "load_pipeline", lambda *_: engine)
    output = tmp_path / "results.jsonl"
    for lang in ("ko", "en"):
        commands = tmp_path / f"{lang}.txt"
        command = "저거 줘" if lang == "ko" else "Hand me the P piece."
        expected = "모호 | ask | -" if lang == "ko" else "정상 | execute | hand_over soma_p_0 -"
        classification, decision, steps = expected.split(" | ")
        commands.write_text(
            f"1 | {classification} | {command} | {decision} | {steps}\n", encoding="utf-8"
        )
        assert llm_plan_en.main([
            "--lang", lang, "--model", "fake-model", "--commands", str(commands),
            "--repeat", "2", "--out", str(output),
        ]) == 0
    assert len(sent) == 4
    assert sent[0] == llm_plan.build_messages("저거 줘")
    assert sent[2] == llm_plan_en.build_messages_en("Hand me the P piece.")
    records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert [record["lang"] for record in records] == ["ko", "en"]
    assert all(record["mode"] == "llm" and record["input_tokens"] == 2 for record in records)
    assert all(run["route"] == "llm" for record in records for run in record["rows"][0]["runs"])
    capsys.readouterr()
    monkeypatch.setattr(llm_plan, "load_pipeline", None)
    assert llm_plan_en.main(["--summary", str(output)]) == 0
    table = capsys.readouterr().out
    assert "| 평균 시간 | 최대 시간 |" in table
    assert "| ko | fake-model | GPU | 0.0% (0/2) | 2/2 |" in table
    assert "| en | fake-model | GPU | 100.0% (2/2) | 0/2 |" in table
