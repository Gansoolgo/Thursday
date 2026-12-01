"""Enter로 시작과 끝을 정해 한국어 명령을 한 문장씩 녹음한다.

    python -X utf8 spikes/record_voice.py --speaker KH --out samples/voice_ko/KH --noise quiet
"""

from __future__ import annotations

import argparse
import re
import wave
from collections.abc import Callable
from pathlib import Path

if __package__:
    from .asr import COMMANDS, SAMPLE_RATE, load_commands
else:
    from asr import COMMANDS, SAMPLE_RATE, load_commands


def recording_dir(speaker: str, out: Path, noise: str | None) -> Path:
    for label in (speaker, noise):
        if label is not None and not re.fullmatch(r"[\w-]+", label):
            raise ValueError("이름 약어와 소음 조건에는 글자, 숫자, 밑줄, 붙임표만 쓸 수 있습니다.")
    return out.with_name(f"{speaker}_{noise}") if noise else out


def record_audio(sounddevice) -> bytes:
    blocks = []
    statuses = []

    def callback(indata, frames, timing, status):
        blocks.append(bytes(indata))
        if status:
            statuses.append(str(status))

    with sounddevice.RawInputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="int16", callback=callback
    ):
        input("녹음 중입니다. Enter를 누르면 끝납니다. ")
    if statuses:
        raise ValueError(f"녹음 중 마이크 오류: {statuses[0]}")
    return b"".join(blocks)


def record_commands(commands: dict[str, str], folder: Path, record: Callable[[], bytes]) -> None:
    print("본인 동의한 팀원 목소리만 녹음해 주세요.")
    for number, sentence in commands.items():
        path = folder / f"{number}.wav"
        if path.exists():
            print(f"{path.name} — 기존 녹음 사용")
            continue
        input(f"[{number}] {sentence}\nEnter를 누르면 녹음을 시작합니다. ")
        audio = record()
        if not audio:
            raise ValueError(f"{number}번에 녹음된 소리가 없습니다.")
        folder.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            output.writeframes(audio)
        print(f"저장: {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speaker", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--noise")
    args = parser.parse_args()
    try:
        import sounddevice

        folder = recording_dir(args.speaker, args.out, args.noise)
        record_commands(load_commands(COMMANDS), folder, lambda: record_audio(sounddevice))
    except ModuleNotFoundError as error:
        if error.name != "sounddevice":
            raise
        print("녹음하려면 현재 가상환경에 sounddevice를 설치해 주세요.")
    except (EOFError, KeyboardInterrupt):
        print("\n녹음을 종료했습니다.")
    except (OSError, ValueError) as error:
        parser.exit(1, f"녹음 실패: {error}\n")


if __name__ == "__main__":
    main()
