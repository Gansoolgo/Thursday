r"""한국어 명령 WAV의 오프라인 음성 인식 측정기.

    python -X utf8 spikes/asr.py --model C:/models/asr/whisper-base-int8-ov
        --device CPU --audio samples/voice_ko/KH_quiet

PowerShell에서는 위 명령을 한 줄로 입력한다. 처리 시간은 generate 호출만 잰다.
CER 평균과 일치 수는 예열을 제외한 측정 횟수 기준이다.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import time
import unicodedata
import wave
from functools import cache, lru_cache
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ROOT / "samples" / "voice_ko" / "commands.txt"
SAMPLE_RATE = 16_000
LATENCY_LIMIT_S = 1.5


def load_commands(path: Path) -> dict[str, str]:
    """녹음 번호의 앞자리 0을 유지하고 파일 순서대로 읽는다."""
    commands = {}
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        number, separator, sentence = (part.strip() for part in line.partition("|"))
        if not separator or not re.fullmatch(r"[0-9]+", number) or not sentence or "|" in sentence:
            raise ValueError(f"{path}:{line_no} — 번호 | 문장 형식이 필요합니다.")
        if number in commands:
            raise ValueError(f"{path}:{line_no} — 중복 번호 {number}")
        commands[number] = sentence
    if not commands:
        raise ValueError(f"{path} — 명령이 없습니다.")
    return commands


def normalize(text: str) -> str:
    return "".join(
        char.upper()
        for char in unicodedata.normalize("NFC", text)
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )


def edit_distance(reference: str, hypothesis: str) -> int:
    previous = list(range(len(hypothesis) + 1))
    for i, expected in enumerate(reference, 1):
        current = [i]
        for j, actual in enumerate(hypothesis, 1):
            current.append(
                min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (expected != actual))
            )
        previous = current
    return previous[-1]


def character_error_rate(reference: str, hypothesis: str) -> float:
    """정규화 뒤 삽입·삭제·치환 수를 정답 길이로 나눈다."""
    expected, actual = normalize(reference), normalize(hypothesis)
    if not expected:
        raise ValueError("정규화한 정답에 글자가 있어야 합니다.")
    return edit_distance(expected, actual) / len(expected)


# 소마큐브 작업대의 등록 이름. 동작은 가까운 활용형만 비교한다.
_OBJECT_WORDS = (
    "드라이버",
    "손수건",
    "소마 트레이",
    "번개 모양 조각",
    "왼나사 조각",
    "오른나사 조각",
)
_SLOT_WORDS = ("반납 칸", "보관 칸", "조립 줄", "트레이 자리")
_ACTION_WORDS = ("건네줘", "놓아 줘", "넣어 줘", "옮겨 줘", "정리해 줘", "확인해 줘")
_NUMBERS = {
    "일": "1",
    "이": "2",
    "삼": "3",
    "사": "4",
    "오": "5",
    "육": "6",
    "원": "1",
    "투": "2",
    "쓰리": "3",
    "포": "4",
    "파이브": "5",
    "식스": "6",
}
_LETTERS = {"브이": "V", "티": "T", "엘": "L", "피": "P", "비": "B", "제트": "Z"}
_PARTICLE = r"(?:으로|에게|에서|에는|부터|까지|은|는|이|가|을|를|에|로|도|만)?"


_KNOWN_NAMES = {normalize(name): name for name in (*_OBJECT_WORDS, *_SLOT_WORDS, *_ACTION_WORDS)}


@lru_cache(maxsize=4096)
def _near_name(word: str) -> str | None:
    """한 글자만 틀린 긴 표현 중 후보가 하나일 때만 제안한다."""
    if len(word) < 4:
        return None
    near = [
        name
        for compact, name in _KNOWN_NAMES.items()
        if len(compact) == len(word) and edit_distance(compact, word) == 1
    ]
    return near[0] if len(near) == 1 else None


def correct_transcript(text: str, *, fuzzy: bool = True) -> str:
    """인식한 발음을 기호로 표기하고, 선택적으로 가까운 등록 이름으로 고친다."""
    letters = "|".join(_LETTERS)
    text = re.sub(
        rf"(?<!\w)({letters})(?=\s*조각{_PARTICLE}(?!\w))",
        lambda match: _LETTERS[match[1]],
        text,
    )
    numbers = "|".join(_NUMBERS)
    text = re.sub(
        rf"(?<!\w)(에이|에스|[ASas])\s*({numbers}|[1-6])(?={_PARTICLE}(?!\w))",
        lambda match: (
            ("S" if match[1].upper() in {"에스", "S"} else "A") + _NUMBERS.get(match[2], match[2])
        ),
        text,
    )
    if not fuzzy:
        return text

    words = list(re.finditer(r"[가-힣]+", text))
    edits = []
    end = 0
    for index, first in enumerate(words):
        if first.start() < end:
            continue
        for last in reversed(words[index : index + 3]):
            phrase = text[first.start() : last.end()]
            if not re.fullmatch(r"[가-힣]+(?:\s+[가-힣]+)*", phrase):
                continue
            compact = normalize(phrase)
            if compact in _KNOWN_NAMES:
                end = last.end()
                break
            candidate = _near_name(compact)
            if candidate:
                edits.append((first.start(), last.end(), candidate))
                end = last.end()
                break
    for start, end, candidate in reversed(edits):
        text = text[:start] + candidate + text[end:]
    return text


@cache
def _load_rule_plan():
    path = Path(__file__).with_name("llm_plan.py")
    spec = importlib.util.spec_from_file_location("llm_plan_for_asr", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.rule_plan


def meaning_match(reference: str, hypothesis: str) -> bool | None:
    """두 문장 모두 규칙이 계획을 만들었을 때 판단과 실행 단계가 같은지 본다."""
    rule_plan = _load_rule_plan()
    expected, actual = rule_plan(reference), rule_plan(hypothesis)
    if expected is None or actual is None:
        return None
    return (expected["decision"], expected["steps"]) == (actual["decision"], actual["steps"])


def read_wav(path: Path) -> tuple[list[float], float]:
    """16비트 PCM을 16 kHz 모노 파형으로 바꾸고 원본 길이(초)를 반환한다."""
    with wave.open(str(path), "rb") as source:
        return decode_wav(source)


def decode_wav(source) -> tuple[list[float], float]:
    """열린 PCM WAV를 Whisper 입력으로 바꾼다."""
    import numpy as np

    if source.getsampwidth() != 2 or source.getcomptype() != "NONE":
        raise ValueError("16비트 PCM WAV가 필요합니다.")
    frames, channels, rate = source.getnframes(), source.getnchannels(), source.getframerate()
    raw = source.readframes(frames)
    if not frames or len(raw) != frames * channels * 2:
        raise ValueError("WAV가 비어 있거나 잘렸습니다.")
    samples = np.frombuffer(raw, dtype="<i2").reshape(-1, channels)
    mono = samples.mean(axis=1) / 32768
    if rate != SAMPLE_RATE:
        count = max(1, round(frames * SAMPLE_RATE / rate))
        positions = np.arange(count) * (rate / SAMPLE_RATE)
        mono = np.interp(positions, np.arange(frames), mono)
    return mono.tolist(), frames / rate


def summarize(rows: list[dict]) -> dict:
    times = [row["generate_s"] for row in rows]
    files = {row["file"] for row in rows}
    return {
        "files": len(files),
        "runs": len(rows),
        "mean_cer": mean(row["cer"] for row in rows) if rows else None,
        "exact": sum(row["exact_match"] for row in rows),
        "meaning_matches": sum(row["meaning_match"] is True for row in rows),
        "meaning_judged": sum(row["meaning_match"] is not None for row in rows),
        "meaning_unknown": sum(row["meaning_match"] is None for row in rows),
        "mean_s": mean(times) if times else None,
        "max_s": max(times) if times else None,
        "over_limit": sum(seconds > LATENCY_LIMIT_S for seconds in times),
    }


def print_summary(summary: dict, load_s: float, warmup_s: float) -> None:
    judged = summary["meaning_judged"]
    matches = summary["meaning_matches"]
    accuracy = f" ({matches / judged:.1%})" if judged else ""
    print("| 항목 | 결과 |")
    print("|---|---|")
    print(f"| 파일 / 측정 횟수 | {summary['files']} / {summary['runs']} |")
    print(f"| CER 평균 / 완전 일치 | {summary['mean_cer']:.1%} / {summary['exact']} |")
    print(f"| 뜻 일치 / 판단 가능 | {matches} / {judged}{accuracy} |")
    print(f"| 규칙으로 판단 불가 | {summary['meaning_unknown']} |")
    print(f"| 처리 시간 평균 / 최대 | {summary['mean_s']:.3f}초 / {summary['max_s']:.3f}초 |")
    print(f"| {LATENCY_LIMIT_S}초 초과 | {summary['over_limit']} |")
    print(f"| 모델 올리기 / 예열 | {load_s:.3f}초 / {warmup_s:.3f}초 |")


def transcribe(pipe, samples: list[float], *, language: str = "ko"):
    return pipe.generate(samples, language=language, task="transcribe")


def measure(args: argparse.Namespace) -> None:
    commands = load_commands(args.commands)
    recordings = []
    missing = []
    for number, reference in commands.items():
        path = args.audio / f"{number}.wav"
        if path.is_file():
            samples, duration = read_wav(path)
            recordings.append((number, reference, path, samples, duration))
        else:
            missing.append(path.name)
    if not recordings:
        raise ValueError(f"{args.audio} — 명령 번호에 해당하는 WAV가 없습니다.")
    if missing:
        print("녹음 없음:", ", ".join(missing))

    from openvino_genai import WhisperPipeline

    started = time.perf_counter()
    pipe = WhisperPipeline(str(args.model), args.device)
    load_s = time.perf_counter() - started
    started = time.perf_counter()
    transcribe(pipe, recordings[0][3])
    warmup_s = time.perf_counter() - started

    rows = []
    for number, reference, path, samples, duration in recordings:
        for repeat in range(1, args.repeat + 1):
            started = time.perf_counter()
            result = transcribe(pipe, samples)
            elapsed = time.perf_counter() - started
            text = result.texts[0] if result.texts else ""
            raw_text = text
            if args.postfix:
                text = correct_transcript(text)
            rows.append(
                {
                    "model": str(args.model),
                    "device": args.device,
                    "audio_dir": str(args.audio),
                    "number": number,
                    "file": path.name,
                    "repeat": repeat,
                    "reference": reference,
                    "text": text,
                    **({"raw_text": raw_text} if args.postfix else {}),
                    "audio_s": duration,
                    "generate_s": elapsed,
                    "cer": character_error_rate(reference, text),
                    "exact_match": normalize(reference) == normalize(text),
                    "meaning_match": meaning_match(reference, text),
                }
            )
            print(
                f"{path.name} ({repeat}/{args.repeat}) {duration:.3f}초 → {elapsed:.3f}초 | {text}"
            )

    summary = summarize(rows)
    print_summary(summary, load_s, warmup_s)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", encoding="utf-8", newline="\n") as output:
            for row in rows:
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
            run_summary = {
                "type": "summary",
                "load_s": load_s,
                "warmup_s": warmup_s,
                "missing": missing,
                **summary,
            }
            output.write(json.dumps(run_summary, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path("C:/models/asr/whisper-base-int8-ov"))
    parser.add_argument("--device", choices=("CPU", "GPU", "NPU"), required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--commands", type=Path, default=COMMANDS)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--postfix", action="store_true", help="인식 문장의 등록 이름을 보정합니다."
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat는 1 이상이어야 합니다.")
    if not args.model.is_dir():
        parser.error(f"로컬 모델 폴더가 없습니다: {args.model}")
    try:
        measure(args)
    except (ImportError, OSError, ValueError, wave.Error) as error:
        parser.exit(1, f"측정 실패: {error}\n")


if __name__ == "__main__":
    main()
