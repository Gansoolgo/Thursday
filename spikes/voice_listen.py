"""노트북 마이크로 호출어와 질문 뒤 응답을 시험한다."""

import argparse
import math
import os
import subprocess
import time
from array import array
from pathlib import Path

from app.hw.microphone import open_microphone
from spikes import asr
from spikes.voice_turn import VoiceTurn

BLOCK_SIZE = 320
BLOCK_SECONDS = BLOCK_SIZE / asr.SAMPLE_RATE
END_SILENCE_BLOCKS = 25
MAX_BLOCKS = 300
QUESTION = "트레이를 정리할까요?"


class SpeechSegment:
    """음량과 0.5초 무음으로 발화를 분리한다. 긴 소리는 끝날 때까지 버린다."""

    def __init__(self, threshold_dbfs):
        self.threshold = 32768 * 10 ** (threshold_dbfs / 20)
        self.reset()

    def reset(self):
        self.samples = array("h")
        self.started_at = 0.0
        self.blocks = 0
        self.quiet = 0
        self.discard = False

    def feed(self, data, finished_at):
        block = array("h")
        block.frombytes(data)
        if not block:
            return None
        loud = math.sqrt(sum(x * x for x in block) / len(block)) >= self.threshold
        if not self.blocks:
            if not loud:
                return None
            self.started_at = finished_at - len(block) / asr.SAMPLE_RATE
        self.blocks += 1
        self.quiet = 0 if loud else self.quiet + 1
        if self.blocks > MAX_BLOCKS:
            self.discard = True
        if not self.discard:
            self.samples.extend(block)
        if self.quiet < END_SILENCE_BLOCKS:
            return None
        utterance = None
        if not self.discard and self.blocks - self.quiet >= 5:
            speech = self.samples[: -self.quiet * BLOCK_SIZE]
            utterance = speech, self.started_at, finished_at - self.quiet * BLOCK_SECONDS
        self.reset()
        return utterance


def speak_text(text):
    """Windows 내장 음성으로 재생하고 실제 재생이 끝날 때까지 기다린다."""
    subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "Add-Type -AssemblyName System.Speech; "
            "$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$speaker.Speak($env:THURSDAY_DEMO_QUESTION)",
        ],
        env={**os.environ, "THURSDAY_DEMO_QUESTION": text},
        check=True,
        timeout=15,
    )


def speak_question():
    speak_text(QUESTION)


def run(args, recognize, speak=speak_question):
    turn = VoiceTurn(wake_words=tuple(args.wake_word) if args.wake_word else ("써스데이", "Thursday"))
    segment = SpeechSegment(args.threshold_dbfs)
    question_number = 0
    print("호출 대기 중. 질문 시험은 ‘써스데이, 질문 시험’. 종료는 Ctrl+C.", flush=True)
    with open_microphone(args.device_index, asr.SAMPLE_RATE, BLOCK_SIZE) as stream:
        while True:
            data, overflow = stream.read(BLOCK_SIZE)
            now = time.monotonic()
            if overflow:
                segment.reset()
                turn.reset()
                print("입력이 밀려 현재 요청을 취소했어요. 다시 불러 주세요.", flush=True)
                continue
            captured_at = now - stream.read_available / asr.SAMPLE_RATE
            utterance = segment.feed(bytes(data), captured_at)
            if utterance is None:
                if not segment.blocks:
                    turn.expire(now)
                continue
            samples, started_at, finished_at = utterance
            result = turn.accept(recognize(samples), started_at, finished_at)
            if result is None:
                continue
            if result.stop:
                print("대기 중인 요청을 중단했어요.", flush=True)
            elif result.question_id is not None:
                print(f"질문 {result.question_id} 답변: {result.text}", flush=True)
            elif result.text.rstrip(".?!").strip() == "질문 시험":
                question_number += 1
                question_id = str(question_number)
                turn.question_started(question_id)
                # 자기 질문이 입력 버퍼에 들어오지 않도록 재생 중 캡처를 멈춘다.
                stream.abort()
                print(f"Thursday: {QUESTION}", flush=True)
                speak()
                turn.question_finished(question_id, time.monotonic())
                stream.start()
            else:
                print(f"호출 후 명령: {result.text}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--device", choices=("CPU", "GPU", "NPU"), default="CPU")
    parser.add_argument("--device-index", type=int)
    parser.add_argument("--lang", choices=("ko", "en"), default="ko")
    parser.add_argument("--wake-word", action="append")
    parser.add_argument("--threshold-dbfs", type=float, default=-38.0)
    args = parser.parse_args()
    if not args.model.is_dir():
        parser.error(f"로컬 Whisper 모델 폴더가 없습니다: {args.model}")
    if not -90 <= args.threshold_dbfs < 0:
        parser.error("--threshold-dbfs는 -90 이상, 0 미만이어야 합니다.")
    try:
        from openvino_genai import WhisperPipeline

        pipe = WhisperPipeline(str(args.model), args.device)

        def recognize(samples):
            result = asr.transcribe(pipe, [sample / 32768 for sample in samples], language=args.lang)
            return result.texts[0] if result.texts else ""

        run(args, recognize)
    except KeyboardInterrupt:
        print("\n호출 대기를 종료했습니다.")
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"음성 시험 실패: {error}\n")


if __name__ == "__main__":
    main()
