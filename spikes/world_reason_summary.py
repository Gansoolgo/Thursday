"""진행 기록(logs/hanbang2/<날짜>.jsonl)에서 작업대 보기가 결과를 못 낸 까닭을 표로 낸다.

    python spikes/world_reason_summary.py logs/hanbang2/2026-12-09.jsonl

파일만 읽는다 (카메라 · 팔 · 모델을 열지 않는다).
- 보기 까닭: 보기 스레드가 결과를 버리거나 못 믿은 까닭별 횟수 · 시간 합계
  (한 실행의 마지막 까닭은 그 실행의 마지막 기록 줄까지만 잰다).
- 읽을 때 까닭: 결과는 있었지만 읽는 순간 못 쓴 횟수.
- 막힌 때: 작업대 때문에 명령이 멈춘 줄과 바로 그때의 까닭.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 작업대 상태 때문에 멈춘 진행 줄에 들어 있는 글 (brain · safety_gate · world_loop 의 말)
BLOCK_MARKS = (
    "작업대 칸 상태를",
    "STATE_INVALID",
    "카메라나 로봇 보정 상태를 믿을 수 없",
    "Gate 가 본",
)
SAME_BLOCK_S = 2.0  # 이 안에 이어진 줄은 같은 멈춤 (실행 안 함 + 로봇 말)
OK = "정상"


def read_rows(paths: list[Path]) -> tuple[list[dict], int]:
    """(줄 목록, 못 읽은 줄 수)."""
    rows, bad = [], 0
    for path in paths:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            if isinstance(row, dict):
                rows.append(row)
            else:
                bad += 1
    return rows, bad


def summarize(rows: list[dict]) -> dict:
    """{"loop": {까닭: [횟수, 초]}, "read": {까닭: 횟수}, "blocks": [...], "runs", "world_rows"}."""
    loop: dict[str, list] = {}
    read: dict[str, int] = {}
    blocks: list[dict] = []
    runs = world_rows = 0
    cur = last = None  # 지금 보기 까닭 (kind, 시작 at) · 풀린 마지막 까닭 (kind, 풀린 at)
    reading = None  # 지금 읽을 때 까닭
    end_at = 0.0  # 이번 실행의 마지막 at
    blocked_at = None

    def close(at: float) -> None:
        nonlocal cur, last
        if cur is not None:
            loop[cur[0]][1] += max(0.0, at - cur[1])
            last, cur = (cur[0], at), None

    for row in rows:
        at = row.get("at")
        if not isinstance(at, int | float):
            continue  # 사건(event) 줄에는 at 이 없다
        if runs == 0 or at < end_at or row.get("start"):  # 앱을 다시 켬
            close(end_at)
            runs += 1
            last = reading = blocked_at = None
        end_at = at
        if row.get("type") == "world":
            world_rows += 1
            kind = row.get("kind")
            if row.get("src") == "read":
                reading = kind
                if kind:
                    read[kind] = read.get(kind, 0) + 1
            elif cur is None or cur[0] != kind:  # 같은 까닭에 칸만 바뀐 줄은 이어서 잰다
                close(at)
                if kind:
                    loop.setdefault(kind, [0, 0.0])[0] += 1
                    cur = (kind, at)
        elif row.get("type") == "step":
            text = str(row.get("t") or "")
            if not any(mark in text for mark in BLOCK_MARKS):
                continue
            same = blocked_at is not None and at - blocked_at <= SAME_BLOCK_S
            blocked_at = at
            if same:
                continue
            b = {"run": runs, "at": at, "text": text, "view": OK, "for_s": None, "read": reading}
            if cur is not None:
                b["view"], b["for_s"] = cur[0], round(at - cur[1], 1)
            b["last"] = None if last is None else (last[0], round(at - last[1], 1))
            blocks.append(b)
    close(end_at)
    return {
        "loop": loop,
        "read": read,
        "blocks": blocks,
        "runs": runs,
        "world_rows": world_rows,
    }


def report(s: dict) -> str:
    out = [f"실행 {s['runs']}번 · 작업대 까닭 줄 {s['world_rows']}개"]
    if not s["world_rows"]:
        out.append("작업대 까닭 줄이 없어요 (이 기록이 생기기 전 파일이거나 --mock 실행).")
    out += ["", "[보기 까닭] 횟수 | 합계(초) | 까닭"]
    for kind, (n, sec) in sorted(s["loop"].items(), key=lambda kv: (-kv[1][1], kv[0])):
        out.append(f"{n:4d} | {sec:8.1f} | {kind}")
    out += ["", "[읽을 때 까닭] 횟수 | 까닭"]
    for kind, n in sorted(s["read"].items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f"{n:4d} | {kind}")
    out += ["", f"[막힌 때] {len(s['blocks'])}번 — 실행#, 켠 뒤 초 | 그때 보기 까닭 | 멈춘 줄"]
    counts: dict[str, int] = {}
    for b in s["blocks"]:
        view = b["view"]
        if b["for_s"] is not None:
            view += f" ({b['for_s']}초째)"
        elif b["last"] is not None:
            view += f" (앞 까닭: {b['last'][0]}, {b['last'][1]}초 전에 풀림)"
        if b["read"]:
            view += f" / 읽을 때: {b['read']}"
        out.append(f"#{b['run']} {b['at']:8.1f} | {view} | {b['text'][:80]}")
        key = b["view"] if b["view"] != OK or not b["read"] else f"읽을 때: {b['read']}"
        counts[key] = counts.get(key, 0) + 1
    out += ["", "[막힌 때의 까닭 합계] 횟수 | 까닭"]
    for kind, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f"{n:4d} | {kind}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+", type=Path, help="logs/hanbang2/<날짜>.jsonl")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # 콘솔이 못 그리는 글자가 있어도 끝까지
    try:
        rows, bad = read_rows(args.files)
    except OSError as e:
        print(f"기록 파일을 못 읽어요: {e}")
        return 2
    print(report(summarize(rows)))
    if bad:
        print(f"\n(못 읽은 줄 {bad}개는 건너뜀)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
