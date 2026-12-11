"""소마 큐브 판독 부품(cube_live) 녹화 채점 (#228, 로컬 전용 · 팔 안 움직임).

12/09~10 실물 녹화(위 깊이 · 위 색 · 옆 색, 1초마다 raw_*.npz)를 CubeLive.step 에 넣고,
사람이 붙인 정답(구간마다 큐브에 있는 조각 글자)과 비교해 점수를 낸다.
녹화는 레포에 없다 (약 1.7 GB) — 폴더 모양:
  DATA/<녹화>/raw_HHMMSS.npz        top · top_d · side
  DATA/eval/truth.json             {녹화: [구간 정답 글자 | null(안 셈)]}
  DATA/eval/<녹화>/segs.json       [구간 시작 HHMMSS, ...]
  DATA/session/<세션>/calib.json   위 카메라 보정 (soma_real)
  DATA/soma_colors.json            색표 (rec1 은 colors_rec1.json)
  (있으면) DATA/eval/answers.json · hand.json · items_base.json
                                   사람이 사진으로 확인한 답 · 손이 들어간 구간 → 83구간 채점

쓰기:
  python spikes/cube_live_replay.py --data C:/Users/lenovo/Thursday-data/cube_recs
  python spikes/cube_live_replay.py --data ... --rec live_rec8 --out logs/cube_live/rec8.json
기준 (12/10 실물 판독기): 정답 75구간 67/75 · 사람 확인 답 포함 83구간 73/83.
애매함: 틀린 판독 10개 중 질문 4개 · 맞은 판독 73개 중 괜히 질문 8개 (83구간, multi 는 안 셈).
옆 카메라는 팀 config H.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.vision import cube_live as cl  # noqa: E402
from app.vision import cube_live_cam as cam  # noqa: E402


def secs(stamp: str) -> int:
    return int(stamp[:2]) * 3600 + int(stamp[2:4]) * 60 + int(stamp[4:6])


def letters(state: dict) -> str:
    return "".join(sorted(p[5:].upper() for p in state))


def run(data: Path, rec: str, session: Path) -> tuple[list, list, list]:
    """녹화 하나 → ([(시각, 큐브 조각 글자)] 바뀔 때마다, [(시각, 애매함 종류)], [? 받은 시각])."""
    colors = data / ("colors_rec1.json" if rec == "rec1" else "soma_colors.json")
    cams = cam.CubeCameras.from_session(session, colors)
    cams.use_motion = False  # 녹화는 1~2초 간격이라 밝기 변화로는 못 봄 → 높이만
    live = cl.CubeLive(cams=cams)
    events: list[tuple[str, str]] = []
    asks: dict[tuple[float, str], str] = {}
    for f in sorted((data / rec).glob("raw_*.npz")):
        z = np.load(f)
        stamp = f.stem[4:]
        r = live.step(z["top"], z["top_d"], z["side"], float(secs(stamp)))
        cur = letters(r.pieces)
        if not events or events[-1][1] != cur:
            events.append((stamp, cur))
        for q in r.ambiguous:
            asks.setdefault((q["t"], q["kind"]), q["say"])
    unsure = [
        t for t, s in live.log if "?" in s.split(" (")[0]
    ]  # ? 받기 · 바꿔 끼움 (옮김 ~ 은 아님)
    return events, [[t, k, say] for (t, k), say in sorted(asks.items())], unsure


def labels83(data: Path, rec: str, segs: list[str], labels: list) -> list | None:
    """사람이 사진으로 확인한 답(answers)을 더하고 손 구간(hand)은 뺀 정답 (파일 없으면 None)."""
    ev = data / "eval"
    if not all((ev / f).exists() for f in ("answers.json", "hand.json", "items_base.json")):
        return None
    ans = json.loads((ev / "answers.json").read_text(encoding="utf-8"))
    hand = json.loads((ev / "hand.json").read_text(encoding="utf-8"))
    items = json.loads((ev / "items_base.json").read_text(encoding="utf-8"))
    items = {f"{x['r']}_{x['i']}": x for x in items}
    out = []
    for i in range(len(segs)):
        k = f"{rec}_{i}"
        a = ans.get(k)
        if hand.get(k):
            out.append(None)
            continue
        tc = items[k]["rd"] if a and a["v"] == "ok" else (a.get("cells") if a else None)
        out.append(
            "".join(sorted(tc)) if tc is not None else (labels[i] if i < len(labels) else None)
        )
    return out


def ask_table(segs, labels, events, asks, unsure) -> list[list[int]]:
    """[맞음/틀림][질문 없음/있음] 구간 수 — 구간 안에 애매함(multi 빼고)이나 '?' 받기가 있었나."""
    tab = [[0, 0], [0, 0]]
    lo = 0
    for i, (t, lab) in enumerate(zip(segs, labels, strict=True)):
        end = min(secs(segs[i + 1]) if i + 1 < len(segs) else secs(t) + 10, secs(t) + 10)
        start, lo = lo, end
        if lab is None:
            continue
        st = ""
        for et, s in events:
            if secs(et) < end:
                st = s
        flagged = any(start <= tt < end for tt, k, _ in asks if k != "multi")
        flagged = flagged or any(start <= tt < end for tt in unsure)
        tab[int(st != lab)][int(flagged)] += 1
    return tab


def score(segs: list[str], labels: list, events: list) -> tuple[int, int, list[str]]:
    """구간마다: 구간 끝(다음 구간 시작, 최대 10초) 직전의 판독 글자가 정답과 같으면 맞음."""
    good = n = 0
    miss = []
    for i, (t, lab) in enumerate(zip(segs, labels, strict=True)):
        if lab is None:
            continue
        end = min(secs(segs[i + 1]) if i + 1 < len(segs) else secs(t) + 10, secs(t) + 10)
        st = ""
        for et, s in events:
            if secs(et) < end:
                st = s
        n += 1
        if st == lab:
            good += 1
        else:
            miss.append(f"{i}:{lab or '-'}≠{st or '-'}")
    return good, n, miss


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--rec", default="", help="녹화 하나만 (안 주면 정답 있는 것 전부)")
    ap.add_argument("--session", default="", help="세션 폴더 (기본: DATA/session 안 첫 폴더)")
    ap.add_argument("--out", default=None, type=Path, help="결과 json")
    a = ap.parse_args()
    truth = json.loads((a.data / "eval" / "truth.json").read_text(encoding="utf-8"))
    recs = [a.rec] if a.rec else list(truth)
    session = Path(a.session) if a.session else sorted((a.data / "session").iterdir())[0]
    t0 = time.time()
    with ProcessPoolExecutor(min(9, len(recs))) as ex:
        res = ex.map(run, [a.data] * len(recs), recs, [session] * len(recs))
        evs = dict(zip(recs, res, strict=True))
    ok = total = ok83 = total83 = 0
    tab = [[0, 0], [0, 0]]
    kinds: dict[str, int] = {}
    rows, out = [], {}
    for rec in recs:
        events, asks, unsure = evs[rec]
        segs = json.loads((a.data / "eval" / rec / "segs.json").read_text(encoding="utf-8"))
        good, n, miss = score(segs, truth[rec], events)
        ok, total = ok + good, total + n
        rows.append(f"  {rec:11s} {good:2d}/{n:2d}  {' '.join(miss)}")
        out[rec] = {
            "score": [good, n],
            "miss": miss,
            "events": events,
            "ambiguous": asks,
            "unsure": unsure,
        }
        for _, k, _ in asks:
            kinds[k] = kinds.get(k, 0) + 1
        lab83 = labels83(a.data, rec, segs, truth[rec])
        if lab83 is not None:
            g83, n83, m83 = score(segs, lab83, events)
            ok83, total83 = ok83 + g83, total83 + n83
            out[rec]["score83"], out[rec]["miss83"] = [g83, n83], m83
            t = ask_table(segs, lab83, events, asks, unsure)
            tab = [[tab[i][j] + t[i][j] for j in range(2)] for i in range(2)]
    print(f"맞음 {ok}/{total} ({100 * ok / max(1, total):.0f}%)  {time.time() - t0:.0f}초")
    print("\n".join(rows))
    if total83:
        print(f"사람 확인 답 포함: 맞음 {ok83}/{total83}")
        print(
            f"질문(애매함 · '?' 받기): 틀린 판독 {sum(tab[1])}개 중 {tab[1][1]}개에 질문 · "
            f"맞은 판독 {sum(tab[0])}개 중 {tab[0][1]}개에 괜히 질문"
        )
    print("애매함 종류별 수:", kinds)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
