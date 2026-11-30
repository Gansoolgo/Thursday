"""저장된 Whisper 결과와 모의 작업대에서 음성 확인 질문을 시험한다."""

import argparse
import json
import time
from collections import Counter
from functools import cache
from pathlib import Path

from speech_gate import handle_speech
from types_draft import load_world
from world_gate import lp


def load_transcripts(path: Path) -> dict[str, dict]:
    """asr.py에서 생성한 한 파일당 한 번의 인식 결과를 읽는다."""
    transcripts = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("type") == "summary":
            continue
        number = row["number"]
        if number in transcripts or row.get("repeat") != 1:
            raise ValueError(f"{path}: {number}번은 한 번만 인식한 결과가 필요합니다.")
        if not isinstance(row["text"], str):
            raise ValueError(f"{path}: {number}번 인식 결과가 문장이 아닙니다.")
        transcripts[number] = row
    if not transcripts:
        raise ValueError(f"{path}: 인식 결과가 없습니다.")
    return transcripts


def match_alternatives(primary: dict[str, dict], alternative: dict[str, dict]) -> None:
    if primary.keys() != alternative.keys():
        raise ValueError("두 인식 결과의 녹음 번호가 다릅니다.")
    for number, row in primary.items():
        other = alternative[number]
        fields = ("audio_dir", "file", "audio_s", "reference")
        if any(row[field] != other[field] for field in fields):
            raise ValueError(f"{number}번 녹음의 경로나 정보가 다릅니다.")


def run(args: argparse.Namespace) -> Counter:
    primary = load_transcripts(args.primary)
    auxiliary = load_transcripts(args.alternative) if args.alternative else None
    if args.require_agreement and auxiliary is None:
        raise ValueError("--require-agreement에는 --alternative가 필요합니다.")
    if auxiliary is not None:
        match_alternatives(primary, auxiliary)
    world = load_world(args.scene)

    @cache
    def load_engine():
        return lp.load_pipeline(args.model, args.device, 200)

    engine = load_engine if args.model else None
    outcomes = Counter()
    with args.out.open("x", encoding="utf-8") as output:
        for number, row in primary.items():
            alternatives = (auxiliary[number]["text"],) if auxiliary is not None else ()
            started = time.perf_counter()
            gate, plan, route, _, _ = handle_speech(
                row["text"], world, engine, alternatives=alternatives,
                require_agreement=args.require_agreement,
            )
            elapsed = time.perf_counter() - started
            outcomes[gate.verdict] += 1
            entry = {
                "number": number,
                "route": route,
                "gate": gate.verdict,
                "code": gate.reason_code,
                "message": gate.message,
                "plan": plan,
                "planner_s": elapsed,
            }
            output.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if args.model:
        print(f"계획 모델 {'올림' if load_engine.cache_info().currsize else '호출 없음'}")
    return outcomes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--alternative", type=Path)
    parser.add_argument("--require-agreement", action="store_true", help="두 인식으로 같은 계획이 나와야 통과")
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--model", type=Path, help="생략하면 규칙으로 확인합니다.")
    parser.add_argument("--device", choices=("CPU", "GPU", "NPU"), default="GPU")
    parser.add_argument("--out", type=Path, required=True, help="새 계획 결과 JSONL 경로")
    try:
        outcomes = run(parser.parse_args())
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    print(" · ".join(f"{verdict} {outcomes[verdict]}" for verdict in ("OK", "ASK", "REJECT")))


if __name__ == "__main__":
    main()
