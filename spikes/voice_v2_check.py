r"""한방 v2 말 조각 자르기 측정 — 같은 녹음을 세 가지로 인식해 글자 오류율(CER)을 비교한다.

v1 은 버튼 사이 녹음을 통째로, v2 는 소리 크기로 자른 말 조각을 Whisper 에 넘긴다 (PR #215 댓글).
같은 녹음으로 아래 셋을 비교해 v2 의 자르기가 인식을 망치는지 잰다. 인식은 v2 와 같은 ai.transcribe.

    v2      : app/core/voice.SpeechSegment 그대로 자른 조각 (지금 v2)
    padded  : 같은 조각에 앞 0.3초 · 뒤 0.2초 여유
    whole   : 녹음 통째 (v1 처럼)

사람이 PowerShell 에서 직접 실행한다 (팔은 안 씀). 인식 모델이 있는 PC 에서:

    # 1) 마이크로 새로 녹음하며 재기 (문장마다 Enter → 말하기 → Enter)
    .venv\Scripts\python -X utf8 spikes\voice_v2_check.py --mic --wake
    # 2) 이미 있는 녹음(번호.wav, spikes/record_voice.py 로 만든 것)으로 재기
    .venv\Scripts\python -X utf8 spikes\voice_v2_check.py --wav-dir samples\voice_ko\KH_quiet

--wake: 문장 앞에 "써스데이," 를 붙여 말하게 하고 호출어를 알아들었는지도 센다.
--threshold: 말 조각 기준 소리 크기 (안 주면 config/hanbang_v2.yaml voice.threshold_dbfs).
결과 표 · results.jsonl (· --mic 녹음) 은 logs/voice_v2_check/<시각>/ 에 남는다 (Git 제외).
본인 동의한 팀원 목소리만 녹음한다.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import wave
from collections.abc import Callable
from pathlib import Path
from statistics import mean

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.voice import (  # noqa: E402
    BLOCK_SIZE,
    END_SILENCE_BLOCKS,
    SAMPLE_RATE,
    SpeechSegment,
    VoiceTurn,
    level_up,
    samples_to_wav,
)
from spikes.asr import COMMANDS, character_error_rate, load_commands  # noqa: E402

BLOCK = BLOCK_SIZE
PRE_S = 0.3  # 앞 여유 (초)
POST_S = 0.2  # 뒤 여유 (초)
SOFT_DB = 15.0  # 기준보다 이만큼 작은 소리까지 '약한 시작' 으로 센다
WAYS = ("v2", "padded", "whole", "fixed")
# fixed = 작업 3.4 로 고친 귀와 같은 값 (config/hanbang_v2.yaml voice 기본값)
JOIN_S = 1.5  # 짧은 조각 뒤 이어진 말 붙이기
GAIN_DBFS = -24.0  # 작은 목소리 키우기
WAKE = ("써스데이", "서스데이", "Thursday")  # config/hanbang_v2.yaml wake_words 와 같게
LOG = ROOT / "logs" / "voice_v2_check"


# ---------------- 자르기 (계산만) ----------------
def segments_v2(samples: np.ndarray, threshold_dbfs: float) -> list[tuple[int, int]]:
    """v2 SpeechSegment 로 자른 조각 (표본 번호 [시작, 끝)).

    v2 는 마이크가 계속 열려 있어 말 뒤에 조용함이 이어진다. 녹음이 말 끝에서 바로 멈췄어도
    조각이 나오게 뒤에 조용함(조각 끝 판정 + 여유)을 붙여 넣는다.
    """
    x = np.asarray(samples, dtype=np.int16)
    x = np.concatenate([x, np.zeros((END_SILENCE_BLOCKS + 5) * BLOCK, np.int16)])
    seg = SpeechSegment(threshold_dbfs)
    spans = []
    for i in range(len(x) // BLOCK):
        block = x[i * BLOCK : (i + 1) * BLOCK]
        out = seg.feed(block.tobytes(), (i + 1) * BLOCK / SAMPLE_RATE)
        if out is not None:
            speech, started_at, _ = out
            start = round(started_at * SAMPLE_RATE)
            spans.append((start, min(start + len(speech), len(samples))))
    return spans


def pad(
    spans: list[tuple[int, int]], n: int, pre_s: float = PRE_S, post_s: float = POST_S
) -> list[tuple[int, int]]:
    """조각 앞뒤에 여유를 붙인다 (녹음 밖으로는 안 나감, 겹치면 하나로)."""
    out: list[tuple[int, int]] = []
    for s, e in spans:
        s, e = max(0, s - round(pre_s * SAMPLE_RATE)), min(n, e + round(post_s * SAMPLE_RATE))
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def level_dbfs(samples: np.ndarray) -> float:
    """RMS 소리 크기 (dBFS). 소리가 없으면 -120."""
    x = np.asarray(samples, dtype=float)
    rms = float(np.sqrt(np.mean(x**2))) if len(x) else 0.0
    return round(20 * np.log10(rms / 32768), 1) if rms > 0 else -120.0


def peak_dbfs(samples: np.ndarray) -> float:
    """가장 큰 순간 소리 (dBFS, 0 = 최대). 소리가 없으면 -120."""
    peak = float(np.abs(np.asarray(samples, dtype=float)).max(initial=0))
    return round(20 * np.log10(peak / 32768), 1) if peak > 0 else -120.0


def onset_ms(samples: np.ndarray, start: int, threshold_dbfs: float) -> float:
    """조각 바로 앞에 이어진 '기준보다 작지만 조용하지 않은' 소리 길이 (ms) = 잘려 나간 약한 시작."""
    floor = threshold_dbfs - SOFT_DB
    i, n = start, 0
    while i - BLOCK >= 0 and level_dbfs(samples[i - BLOCK : i]) >= floor:
        i -= BLOCK
        n += 1
    return n * BLOCK / SAMPLE_RATE * 1000


def wake_ok(text: str) -> bool:
    """귀(VoiceTurn)와 같은 규칙으로 호출어인지 본다 (띄어쓰기 · 한 소리 차이 포함)."""
    return VoiceTurn(WAKE).addressed(text)


def fixed_text(samples: np.ndarray, threshold_dbfs: float, transcribe: Callable) -> str:
    """고친 귀(작업 3.4)처럼 듣는다: 앞뒤 여유 · 짧은 조각 붙이기 · 작은 목소리 키우기.

    붙인 조각이 나오면 앞의 (잘못 들은) 짧은 조각 글자를 그것으로 바꾼다.
    호출어로 시작하는 말을 받으면 다음 조각에 붙이지 않는다 (VoiceLoop 과 같은 규칙).
    """
    x = np.asarray(samples, dtype=np.int16)
    x = np.concatenate([x, np.zeros((END_SILENCE_BLOCKS + 5) * BLOCK, np.int16)])
    seg = SpeechSegment(threshold_dbfs, PRE_S, POST_S, JOIN_S)
    texts: list[str] = []
    last_start = None
    for i in range(len(x) // BLOCK):
        out = seg.feed(x[i * BLOCK : (i + 1) * BLOCK].tobytes(), (i + 1) * BLOCK / SAMPLE_RATE)
        if out is None:
            continue
        speech, started_at, _ = out
        text = transcribe(samples_to_wav(level_up(speech, GAIN_DBFS)))["text"].strip()
        if started_at == last_start and texts:
            texts[-1] = text  # 붙여 다시 들은 조각
        else:
            texts.append(text)
        last_start = started_at
        if wake_ok(text):
            seg.drop_carry()
    return " ".join(t for t in texts if t)


# ---------------- 비교 ----------------
def _join(samples: np.ndarray, spans: list[tuple[int, int]], transcribe: Callable) -> str:
    texts = [transcribe(samples_to_wav(samples[s:e].tolist()))["text"].strip() for s, e in spans]
    return " ".join(t for t in texts if t)


def _cer(reference: str, text: str) -> float:
    return round(min(character_error_rate(reference, text), 9.99), 3)


def compare(
    samples: np.ndarray, reference: str, transcribe: Callable, threshold_dbfs: float
) -> dict:
    """한 녹음을 세 가지로 인식한 결과. transcribe(wav 바이트) → {"text": …} (v2 와 같은 ai.transcribe)."""
    x = np.asarray(samples, dtype=np.int16)
    spans = segments_v2(x, threshold_dbfs)
    cut = {
        "v2": spans,
        "padded": pad(spans, len(x)),
        "whole": [(0, len(x))],
    }
    ways = {}
    for way in WAYS:
        if way == "fixed":
            text = fixed_text(x, threshold_dbfs, transcribe)
        else:
            text = _join(x, cut[way], transcribe) if cut[way] else ""
        ways[way] = {"text": text, "cer": _cer(reference, text), "wake": wake_ok(text)}
    speech = np.concatenate([x[s:e] for s, e in spans]) if spans else x[:0]
    return {
        "reference": reference,
        "seconds": round(len(x) / SAMPLE_RATE, 2),
        "segments": len(spans),
        "speech_dbfs": level_dbfs(speech),
        "peak_dbfs": peak_dbfs(x),
        "onset_ms": max((onset_ms(x, s, threshold_dbfs) for s, _ in spans), default=0.0),
        "ways": ways,
    }


def summarize(rows: list[dict]) -> dict:
    out = {}
    for way in WAYS:
        got = [r["ways"][way] for r in rows if way in r["ways"]]  # 옛 결과에는 fixed 가 없다
        out[way] = {
            "n": len(got),
            "cer": round(mean(g["cer"] for g in got), 3) if got else None,
            "wake": sum(bool(g.get("wake")) for g in got),
        }
    return out


# ---------------- 녹음 · 실행 ----------------
def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1 or w.getframerate() != SAMPLE_RATE:
            raise ValueError(f"{path.name}: 16 kHz 모노 16비트 WAV 만 됩니다")
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").copy()


def record_until_enter() -> np.ndarray:
    import sounddevice

    blocks, errors = [], []

    def cb(indata, frames, timing, status):
        blocks.append(bytes(indata))
        if status:
            errors.append(str(status))

    # v2 와 같은 설정 (16 kHz · 모노 · 16비트 · 320 표본 블록, 시스템 기본 마이크)
    with sounddevice.RawInputStream(
        samplerate=SAMPLE_RATE, blocksize=BLOCK, channels=1, dtype="int16", callback=cb
    ):
        input("  말하세요… 끝나면 Enter ")
    if errors:
        print(f"  ※ 마이크 경고: {errors[0]}")
    return np.frombuffer(b"".join(blocks), dtype="<i2").copy()


def default_threshold() -> float:
    from app.core import config_v2

    return config_v2.load().threshold_dbfs


def show(no: str, row: dict) -> None:
    print(
        f"[{no}] 정답: {row['reference']}  (조각 {row['segments']}개 · 말 {row['speech_dbfs']} dBFS"
        f" · 잘린 약한 시작 {row['onset_ms']:.0f} ms)"
    )
    for way in WAYS:
        w = row["ways"][way]
        mark = " 호출어O" if w["wake"] else ""
        print(f"   {way:6s} CER {w['cer']:.2f}{mark}  「{w['text']}」")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--mic", action="store_true", help="문장마다 마이크로 녹음")
    src.add_argument("--wav-dir", type=Path, help="번호.wav 녹음 폴더")
    ap.add_argument("--commands", type=Path, default=COMMANDS)
    ap.add_argument("--wake", action="store_true", help='문장 앞에 "써스데이," 를 붙여 말함')
    ap.add_argument("--threshold", type=float, default=None, help="말 조각 기준 (dBFS)")
    ap.add_argument("--limit", type=int, default=0, help="앞에서 몇 문장만")
    args = ap.parse_args()

    threshold = default_threshold() if args.threshold is None else args.threshold
    commands = load_commands(args.commands)
    items = list(commands.items())[: args.limit or None]
    out = LOG / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    print(f"말 조각 기준 {threshold} dBFS · 결과 폴더 {out}")

    from app.ui import ai  # 인식 모델은 처음 부를 때 읽는다

    if ai.model_path("asr") is None:
        sys.exit("음성 인식 모델이 없어요 — desktop/README.md 1번으로 먼저 내려받으세요")
    ai.transcribe(samples_to_wav([0] * SAMPLE_RATE))  # 예열 (조용함이라 인식은 안 함)

    rows = []
    for no, sentence in items:
        ref = f"써스데이, {sentence}" if args.wake else sentence
        if args.mic:
            input(f"\n[{no}] 「{ref}」 — Enter 를 누르고 1초 쉬었다 말하세요 ")
            x = record_until_enter()
            with wave.open(str(out / f"{no}.wav"), "wb") as w:
                w.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
                w.writeframes(x.tobytes())
        else:
            f = args.wav_dir / f"{no}.wav"
            if not f.exists():
                print(f"[{no}] 녹음 없음 — 건너뜀")
                continue
            x = read_wav(f)
        row = {"no": no, **compare(x, ref, ai.transcribe, threshold)}
        rows.append(row)
        show(no, row)
        with (out / "results.jsonl").open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(row, ensure_ascii=False) + "\n")

    s = summarize(rows)
    lines = ["| 방식 | 문장 | CER 평균 | 호출어 알아들음 |", "|---|---:|---:|---:|"]
    for way in WAYS:
        wake = f"{s[way]['wake']}/{s[way]['n']}" if args.wake else "-"
        lines.append(f"| {way} | {s[way]['n']} | {s[way]['cer']} | {wake} |")
    table = "\n".join(lines)
    (out / "summary.md").write_text(f"기준 {threshold} dBFS\n\n{table}\n", encoding="utf-8")
    print("\n" + table)
    print(f"\n결과: {out}")


if __name__ == "__main__":
    main()
