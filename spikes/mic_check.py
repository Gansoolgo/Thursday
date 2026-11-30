"""마이크 음량과 Enter로 끝낸 발화의 음성 인식 시간을 점검한다."""

from __future__ import annotations

import argparse
import json
import math
import time
import wave
from array import array
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

if __package__:
    from . import asr
else:
    import asr


QUIET_SECONDS = 3
# 16비트 PCM의 한 단계보다 낮은 값. 디지털 무음과 로그 계산에 사용한다.
FLOOR_DBFS = -100
# 음성 평균이 최대 신호의 약 3%보다 낮으면 입력 레벨을 확인한다.
LOW_SPEECH_DBFS = -30
# 정수 표현의 양 끝에 닿으면 파형이 잘렸을 가능성이 있다.
PCM_MIN, PCM_MAX = -32768, 32767
# 잡음이 최대 신호의 1%를 넘거나 말과 잡음의 RMS 차이가 15 dB 미만이면 경고한다.
HIGH_NOISE_DBFS = -40
LOW_SNR_DB = 15
# 한국어 인식에서 최대 신호의 0.1% 미만인 입력은 무음으로 본다.
SILENCE_DBFS = -60


def dbfs(amplitude):
    return max(FLOOR_DBFS, 20 * math.log10(amplitude)) if amplitude else FLOOR_DBFS


def levels(samples):
    return {
        "duration_s": len(samples) / asr.SAMPLE_RATE,
        "peak_dbfs": dbfs(max(map(abs, samples), default=0) / -PCM_MIN),
        "rms_dbfs": dbfs(math.sqrt(mean(x * x for x in samples)) / -PCM_MIN)
        if samples
        else FLOOR_DBFS,
        "clipping_ratio": sum(x in (PCM_MIN, PCM_MAX) for x in samples) / len(samples)
        if samples
        else 0.0,
    }


def warnings(speech, noise_dbfs, snr_db):
    messages = []
    if speech["rms_dbfs"] < LOW_SPEECH_DBFS:
        messages.append("너무 작음")
    if speech["clipping_ratio"] > 0:
        messages.append("잘림")
    if noise_dbfs > HIGH_NOISE_DBFS or snr_db < LOW_SNR_DB:
        messages.append("잡음 많음")
    return messages


def record_audio(sounddevice, device_index, *, seconds=None):
    # record_voice와 같은 RawInputStream 콜백으로 16 kHz 단일 채널 PCM을 받는다.
    blocks, statuses = [], []

    def callback(indata, frames, timing, status):
        blocks.append(bytes(indata))
        if status:
            statuses.append(str(status))

    with sounddevice.RawInputStream(
        device=device_index,
        samplerate=asr.SAMPLE_RATE,
        channels=1,
        dtype="int16",
        callback=callback,
    ):
        if seconds is None:
            input("녹음 중입니다. Enter를 누르면 끝납니다. ")
        else:
            sounddevice.sleep(seconds * 1000)
        ended = time.perf_counter()
    if statuses:
        raise ValueError(f"녹음 중 마이크 오류: {statuses[0]}")
    samples = array("h", b"".join(blocks))
    if seconds is not None:
        samples = samples[: seconds * asr.SAMPLE_RATE]
    if not samples:
        raise ValueError("입력 장치에서 받은 소리가 없습니다.")
    return samples, ended


def save_wav(folder, filename, samples):
    if folder is None:
        return
    folder.mkdir(parents=True, exist_ok=True)
    with wave.open(str(folder / filename), "wb") as output:
        output.setparams((1, 2, asr.SAMPLE_RATE, 0, "NONE", "not compressed"))
        output.writeframes(samples.tobytes())


def recognize(pipe, samples, lang):
    if lang == "ko" and levels(samples)["rms_dbfs"] < SILENCE_DBFS:
        return ""
    result = asr.transcribe(pipe, [x / -PCM_MIN for x in samples], language=lang)
    text = result.texts[0] if result.texts else ""
    return asr.correct_transcript(text) if lang == "ko" else text


def run(args, sounddevice, make_pipeline):
    default_index = sounddevice.default.device[0]
    devices = {
        index: device["name"]
        for index, device in enumerate(sounddevice.query_devices())
        if device["max_input_channels"] > 0
    }
    print("입력 장치 목록")
    for index, name in devices.items():
        print(f"  {index} | {name}" + (" (기본)" if index == default_index else ""))
    selected = default_index if args.device_index is None else args.device_index
    if selected not in devices:
        raise ValueError("--device-index로 목록에 있는 입력 장치를 선택해 주세요.")
    print(f"선택한 입력 장치 {selected} | {devices[selected]}")
    rows = [
        {
            "type": "device",
            "index": selected,
            "name": devices[selected],
            "default_index": default_index,
        }
    ]

    input(f"Enter를 누른 뒤 {QUIET_SECONDS}초 동안 조용히 있어 주세요. ")
    noise, _ = record_audio(sounddevice, selected, seconds=QUIET_SECONDS)
    noise_metrics = levels(noise)
    noise_dbfs = noise_metrics["rms_dbfs"]
    print(f"잡음 바닥 {noise_dbfs:.1f} dBFS")
    rows.append({"type": "noise", **noise_metrics})
    save_wav(args.save_wav, "noise.wav", noise)

    input("Enter를 누른 뒤 평소 음량으로 한 문장을 말해 주세요. ")
    speech, _ = record_audio(sounddevice, selected)
    speech_metrics = levels(speech)
    snr_db = speech_metrics["rms_dbfs"] - noise_dbfs
    alerts = warnings(speech_metrics, noise_dbfs, snr_db)
    print(
        f"최고 {speech_metrics['peak_dbfs']:.1f} dBFS | "
        f"평균 {speech_metrics['rms_dbfs']:.1f} dBFS | "
        f"잘림 {speech_metrics['clipping_ratio']:.2%} | 신호 대 잡음비 {snr_db:.1f} dB"
    )
    for alert in alerts:
        print(f"경고 — {alert}")
    rows.append({"type": "speech", **speech_metrics, "snr_db": snr_db, "warnings": alerts})
    save_wav(args.save_wav, "speech.wav", speech)

    trials = []
    if args.model is not None:
        commands = list(asr.load_commands(args.commands).items())[: args.count]
        started = time.perf_counter()
        pipe = make_pipeline(str(args.model), args.device)
        loaded = time.perf_counter()
        asr.transcribe(pipe, [x / -PCM_MIN for x in speech], language=args.lang)
        warmup_s = time.perf_counter() - loaded
        load_s = loaded - started
        print(f"모델 로드 {load_s:.3f}초 | 예열 {warmup_s:.3f}초")
        rows.append(
            {
                "type": "model",
                "load_s": load_s,
                "warmup_s": warmup_s,
                "language": args.lang,
                "model": str(args.model),
                "device": args.device,
            }
        )
        for number, reference in commands:
            input(f"[{number}] {reference}\nEnter를 누르면 녹음을 시작합니다. ")
            audio, ended = record_audio(sounddevice, selected)
            text = recognize(pipe, audio, args.lang)
            print(f"인식 결과 | {text or '(인식된 글자 없음)'}", flush=True)
            elapsed = time.perf_counter() - ended
            cer = asr.character_error_rate(reference, text)
            print(f"글자 오류율 {cer:.1%} | 말 끝 Enter부터 표시까지 {elapsed:.3f}초")
            trials.append(
                {
                    "type": "transcript",
                    "number": number,
                    "reference": reference,
                    "text": text,
                    "cer": cer,
                    "end_to_display_s": elapsed,
                }
            )
            save_wav(args.save_wav, f"command-{number}.wav", audio)
        rows.extend(trials)

    summary = {"type": "summary", "count": len(trials), "warnings": alerts}
    print(f"요약 | 인식 {len(trials)}문장 | 경고 {', '.join(alerts) or '없음'}")
    if trials:
        summary.update(
            mean_cer=mean(row["cer"] for row in trials),
            mean_end_to_display_s=mean(row["end_to_display_s"] for row in trials),
            max_end_to_display_s=max(row["end_to_display_s"] for row in trials),
        )
        print(
            f"평균 글자 오류율 {summary['mean_cer']:.1%} | "
            f"표시까지 평균 {summary['mean_end_to_display_s']:.3f}초 | "
            f"최대 {summary['max_end_to_display_s']:.3f}초"
        )
    rows.append(summary)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="\n", dir=args.out.parent, delete=False
    ) as output:
        temporary_path = Path(output.name)
        try:
            for row in rows:
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.close()
            temporary_path.replace(args.out)
        finally:
            output.close()
            temporary_path.unlink(missing_ok=True)
    print(f"점검 결과 저장 | {args.out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device-index", type=int)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--device", choices=("CPU", "GPU", "NPU"), default="CPU")
    parser.add_argument("--lang", choices=("ko", "en"), default="ko")
    parser.add_argument("--commands", type=Path, default=asr.COMMANDS)
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--out", type=Path, default=asr.ROOT / "outputs" / "mic_check.jsonl")
    parser.add_argument(
        "--save-wav", nargs="?", type=Path, const=asr.ROOT / "outputs" / "mic_check_wav"
    )
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count는 1 이상이어야 합니다.")
    if args.model is not None and not args.model.is_dir():
        parser.error(f"로컬 모델 폴더가 없습니다: {args.model}")
    try:
        import sounddevice

        make_pipeline = None
        if args.model is not None:
            from openvino_genai import WhisperPipeline

            make_pipeline = WhisperPipeline
        run(args, sounddevice, make_pipeline)
    except (EOFError, KeyboardInterrupt):
        print("\n점검을 종료했습니다.")
    except (ImportError, OSError, ValueError, RuntimeError, wave.Error) as error:
        parser.exit(1, f"점검 실패: {error}\n")


if __name__ == "__main__":
    main()
