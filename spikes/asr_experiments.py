"""#29의 저장된 WAV만 사용해 오프라인 ASR 개선을 비교한다."""

from __future__ import annotations

import argparse
import ctypes
import json
import re
import time
from collections import Counter
from ctypes import wintypes
from pathlib import Path

import asr
import numpy as np
from openvino_genai import WhisperPipeline

MODELS = Path("C:/models/asr")
AUDIO = asr.COMMANDS.parent / "s1_quiet"
OUTPUT = asr.ROOT / "outputs/asr"
NAMES = (
    "V 조각, T 조각, L 조각, P 조각, Z 조각, B 조각, 번개 모양 조각, "
    "왼나사 조각, 오른나사 조각, 소마 트레이, 드라이버, 손수건, 보관 칸, "
    "조립 줄, 반납 칸, 트레이 자리, S1, S2, S3, A1, A2, A4, A6"
)
SETTINGS = {
    "baseline": {},
    "names": {"initial_prompt": NAMES},
    "verbs": {"initial_prompt": NAMES + ". 건네줘, 놓아 줘, 옮겨 줘, 정리해 줘, 확인해 줘."},
    "short": {"initial_prompt": "소마큐브 작업대. 조각, 보관 칸, 조립 줄, 반납 칸."},
    "phonetic": {"initial_prompt": NAMES + ". 브이 조각, 에이 일, 에스 삼."},
    "legacy": {
        "initial_prompt": (
            "로봇팔 작업대 명령. V 조각, L 조각, T 조각, Z 조각, P 조각, 나사 조각, "
            "번개 모양 조각, 소마 트레이, 드라이버, 손수건. 보관 칸 S1 S2 S3, "
            "조립 줄 A1 A2 A6, 반납 칸, 트레이 자리. "
            "건네줘, 놓아 줘, 옮겨 줘, 정리해 줘, 확인해 줘."
        )
    },
    "hotwords": {"hotwords": NAMES},
    "beam1": {"num_beams": 1},
    "beam3": {"num_beams": 3},
    "beam5": {"num_beams": 5},
    "repeat3": {"no_repeat_ngram_size": 3},
}
AUDIO_METHODS = ("gain", "trim", "highpass")
VALID_PARTS = {*SETTINGS, *AUDIO_METHODS, "notation", "postfix"}

# 발화에 없던 작업 관련 이름·동작의 출현을 세는 고정 목록이다.
_TERMS = {
    "번개 모양 조각": r"번개(?:모양)?조각",
    "왼나사 조각": r"왼나사조각",
    "오른나사 조각": r"오른나사조각",
    "나사 모양 조각": r"나사(?:모양)?조각",
    "소마 트레이": r"소마트레이",
    "트레이 자리": r"트레이자리",
    "반납 칸": r"반납칸",
    "드라이버": r"드라이버",
    "손수건": r"손수건",
    "가위": r"가위",
    "건네기": r"건네|건내|가져다|넘겨",
    "놓기": r"놓아|놓고|놓으|놔|넣어|둬|두고|올려놓",
    "옮기기": r"옮겨|옮기",
    "정리": r"정리",
    "확인": r"확인",
    "던지기": r"던져|던지",
    "닦기": r"닦아|닦을",
}
_ORDINALS = {
    "첫": 1,
    "한": 1,
    "두": 2,
    "둘": 2,
    "세": 3,
    "셋": 3,
    "네": 4,
    "넷": 4,
    "다섯": 5,
    "여섯": 6,
}


def terms(text: str) -> Counter:
    compact = asr.normalize(asr.correct_transcript(text, fuzzy=False))
    found = []
    found.extend(match[1] + " 조각" for match in re.finditer(r"([A-Z])조각", compact))
    found.extend(re.findall(r"[AS][0-9]+", compact))
    for match in re.finditer(
        r"(조립줄|보관칸)([1-6]|첫|한|두|둘|세|셋|네|넷|다섯|여섯)(?:번째|번|째)"
        r"|([1-6]|첫|한|두|둘|세|셋|네|넷|다섯|여섯)(?:번째|번|째)(조립줄|보관칸)",
        compact,
    ):
        area, digit = (match[1], match[2]) if match[1] else (match[4], match[3])
        found.append(("A" if area == "조립줄" else "S") + str(_ORDINALS.get(digit, digit)))
    # 긴 물건 이름 안의 짧은 별칭은 한 번만 센다.
    for name, pattern in _TERMS.items():
        compact, count = re.subn(pattern, " ", compact)
        found.extend([name] * count)
    return Counter(found)


def additions(reference: str, hypothesis: str) -> list[str]:
    expected, actual = terms(reference), terms(hypothesis)
    # 맨몸으로 쓴 '줘/주세요'도 문맥에 따라 건네기를 뜻한다.
    if "건네기" not in expected and not expected["놓기"] and re.search(r"줘|주세요", reference):
        if not expected.keys() & {"정리", "확인", "옮기기", "던지기", "닦기"}:
            expected["건네기"] = 1
    return sorted((actual - expected).elements())


_STOCK_PHRASE = re.compile(
    r"안녕히가세요|안녕하세요|안녕|수고하셨습니다|감사합니다|고맙습니다|"
    r"잘지내셨죠|시청해주셔서|구독과좋아요"
)


def stock_additions(reference: str, hypothesis: str) -> list[str]:
    """작업 용어 집계에서 빠지는 인사·감사 문구와 반복 횟수를 센다."""
    expected = Counter(_STOCK_PHRASE.findall(asr.normalize(reference)))
    actual = Counter(_STOCK_PHRASE.findall(asr.normalize(hypothesis)))
    return sorted((actual - expected).elements())


def preprocess(samples: list[float], method: str) -> list[float]:
    signal = np.asarray(samples)
    if method == "gain":
        peak = np.max(np.abs(signal))
        return (signal * (0.9 / peak)).tolist() if peak else samples
    if method == "trim":
        frame = asr.SAMPLE_RATE // 50
        padded = np.pad(signal, (0, -signal.size % frame)).reshape(-1, frame)
        rms = np.sqrt(np.mean(padded**2, axis=1))
        voiced = np.flatnonzero(rms > max(0.001, 0.06 * rms.max()))
        if voiced.size:
            return signal[max(0, voiced[0] - 8) * frame : (voiced[-1] + 9) * frame].tolist()
    if method == "highpass":
        spectrum = np.fft.rfft(signal)
        frequency = np.fft.rfftfreq(signal.size, 1 / asr.SAMPLE_RATE)
        return np.fft.irfft(spectrum * frequency / np.hypot(frequency, 80), n=signal.size).tolist()
    return samples


class ProcessMemory(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("faults", wintypes.DWORD),
        ("peak", ctypes.c_size_t),
        ("current", ctypes.c_size_t),
        ("peak_paged", ctypes.c_size_t),
        ("paged", ctypes.c_size_t),
        ("peak_nonpaged", ctypes.c_size_t),
        ("nonpaged", ctypes.c_size_t),
        ("pagefile", ctypes.c_size_t),
        ("peak_pagefile", ctypes.c_size_t),
    ]


def memory_mib() -> dict:
    """조회 기능이 있으면 프로세스의 작업 집합을 MiB 단위로 기록한다."""
    try:
        kernel = ctypes.windll.kernel32
        get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
    except (AttributeError, OSError):
        return {"rss_mib": None, "peak_rss_mib": None}
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    get_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessMemory), wintypes.DWORD]
    stats = ProcessMemory()
    stats.cb = ctypes.sizeof(stats)
    if not get_memory(kernel.GetCurrentProcess(), ctypes.byref(stats), stats.cb):
        return {"rss_mib": None, "peak_rss_mib": None}
    return {"rss_mib": stats.current / 2**20, "peak_rss_mib": stats.peak / 2**20}


def run(args: argparse.Namespace) -> None:
    model_path = MODELS / args.model
    if not model_path.is_dir():
        raise FileNotFoundError(f"로컬 모델 폴더가 없습니다: {model_path}")
    recordings = [
        (number, reference, asr.read_wav(AUDIO / f"{number}.wav")[0])
        for number, reference in asr.load_commands(asr.COMMANDS).items()
    ]
    started = time.perf_counter()
    pipe = WhisperPipeline(str(model_path), args.device)
    load_s = time.perf_counter() - started
    loaded_memory = memory_mib()
    for label, parts in args.cases:
        config = {"language": "ko", "task": "transcribe"}
        for part in parts:
            config.update(SETTINGS.get(part, {}))
        audio = next((part for part in parts if part in AUDIO_METHODS), "")
        correct = {"notation", "postfix"}.intersection(parts)
        path = OUTPUT / f"improve_{args.tag}_{args.model}_{args.device}_{label}.jsonl"
        rows = []
        with path.open("w", encoding="utf-8") as output:
            started = time.perf_counter()
            pipe.generate(preprocess(recordings[0][2], audio), **config)
            warmup_s = time.perf_counter() - started
            for number, reference, samples in recordings:
                started = time.perf_counter()
                result = pipe.generate(preprocess(samples, audio), **config)
                raw = result.texts[0] if result.texts else ""
                text = asr.correct_transcript(raw, fuzzy="postfix" in parts) if correct else raw
                elapsed = time.perf_counter() - started
                row = {
                    "file": f"{number}.wav",
                    "reference": reference,
                    "text": text,
                    "raw_text": raw,
                    "generate_s": elapsed,
                    "cer": asr.character_error_rate(reference, text),
                    "exact_match": asr.normalize(reference) == asr.normalize(text),
                    "meaning_match": asr.meaning_match(reference, text),
                    "added_terms": additions(reference, text),
                    "stock_additions": stock_additions(reference, text),
                }
                rows.append(row)
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
                output.flush()
            summary = {
                "type": "summary",
                "label": label,
                "parts": parts,
                "config": config,
                "model": args.model,
                "device": args.device,
                "load_s": load_s,
                "warmup_s": warmup_s,
                "loaded_memory": loaded_memory,
                **memory_mib(),
                "added_terms": sum(len(row["added_terms"]) for row in rows),
                "stock_additions": sum(len(row["stock_additions"]) for row in rows),
                "affected": sum(bool(row["added_terms"]) for row in rows),
                **asr.summarize(rows),
            }
            output.write(json.dumps(summary, ensure_ascii=False) + "\n")
            print(json.dumps(summary, ensure_ascii=False), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="whisper-small-int8-ov")
    parser.add_argument("--device", choices=("CPU", "GPU", "NPU"), required=True)
    parser.add_argument("--tag", default="dev")
    parser.add_argument("--cases", nargs="+", default=["baseline"])
    args = parser.parse_args()
    args.cases = [(label, label.split("+")) for label in args.cases]
    if any(part not in VALID_PARTS for _, parts in args.cases for part in parts):
        parser.error("알 수 없는 실험 설정입니다.")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    run(args)


if __name__ == "__main__":
    main()
