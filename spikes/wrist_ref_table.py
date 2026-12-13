"""손목 정답 사진 · J 촬영 결과를 팔 · 조각별 오차 표로 모은다 (#183, 결정 10).

팔 · 카메라를 열지 않는다. wrist_ref_capture.py 가 남긴 파일만 읽는다:
logs/wrist_ref/<시각>_<팔>_<조각>_p<자세>_<명령>/report.json 과 config/calibration/wrist_ref/.

- 팔 · 조각 · 자세마다 가장 나중에 끝까지 찍은 것 하나를 쓴다.
- 옮김 오차: 팔을 5mm 씩 네 쪽으로 옮겨, 실제로 간 거리와 손목으로 잰 거리의 차이 (mm).
- 돌림 오차: 손목을 5° 돌려 본 차이 (°). 돌림 고침은 yaw 명령으로 켠 팔 · 층에서만 쓴다.
- 합격 선은 없다. 숫자를 보고 어느 팔 · 조각을 켤지는 팀이 정한다.

    .venv\\Scripts\\python.exe -X utf8 spikes\\wrist_ref_table.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.skills import grasp  # noqa: E402
from app.vision import soma_pose as sp  # noqa: E402
from app.vision import wrist_ref as wr  # noqa: E402

LOG_DIR = ROOT / "logs" / "wrist_ref"
RUN = re.compile(r"(\d{8}_\d{6})_(follower_\d)_(soma_\w)_p(\d+)_(j|ref)")
HEAD = (
    "팔",
    "조각 (자세)",
    "층",
    "찍은 때",
    "옮김 오차 평균 / 최대 mm",
    "돌림 오차 °",
    "겹침 최소",
    "비고",
)


def layers_of(piece: str, posture: int) -> int:
    cells = sp.resting_postures(grasp.SHAPES[piece])[posture].cells
    return int(round((wr.view_height(cells) - wr.VIEW_ABOVE_MM) / wr.CUBE))


def runs(log_dir: Path) -> list[dict]:
    """촬영 폴더들, 오래된 것부터. 끝까지 못 찍은 것은 checks 가 None."""
    out = []
    for folder in sorted(Path(log_dir).glob("*")):
        m = RUN.fullmatch(folder.name)
        if m is None:
            continue
        at, arm, piece, posture, cmd = m.groups()
        report = folder / "report.json"
        checks = None
        if report.exists():
            checks = json.loads(report.read_text(encoding="utf-8"))["checks"]
        out.append(
            {
                "at": at,
                "arm": arm,
                "piece": piece,
                "posture": int(posture),
                "layers": layers_of(piece, int(posture)),
                "cmd": cmd,
                "checks": checks,
            }
        )
    return out


def set_problem(run: dict, ref_dir: Path) -> str:
    """앱이 이 팔 · 조각 · 자세의 정답 세트를 못 쓰는 이유. 쓸 수 있으면 빈 글."""
    try:
        path = wr.find_ref(run["arm"], run["piece"], run["posture"], ref_dir)
        if path is None:
            return "정답 세트 파일 없음"
        wr.load_ref(path)
    except Exception as e:  # 파일이 깨짐 · J 없음 · J 방향이 다름
        return f"정답 세트를 못 씀: {e}"
    return ""


def row(key: tuple, all_runs: list[dict], ref_dir: Path) -> tuple[str, ...]:
    arm, piece, posture = key
    mine = [r for r in all_runs if (r["arm"], r["piece"], r["posture"]) == key]
    done = [r for r in mine if r["checks"] is not None]
    last = (done or mine)[-1]
    notes = [p for p in [set_problem(last, ref_dir)] if p]
    mm = turn = iou = "-"
    if done:
        seen = [c for c in last["checks"] if c["status"] != "NOT_FOUND"]
        bad = [c["status"] for c in last["checks"] if c["status"] != "OK"]
        if bad:
            notes.append(f"확인 {len(last['checks'])}번 중 {len(bad)}번 실패 ({', '.join(bad)})")
        e = [c["err_mm"] for c in seen if "err_mm" in c]
        a = [abs(c["err_deg"]) for c in seen if "err_deg" in c]
        mm = f"{sum(e) / len(e):.1f} / {max(e):.1f}" if e else "-"
        turn = f"{max(a):.1f}" if a else "-"
        iou = f"{min(c['iou'] for c in seen):.2f}" if seen else "-"
        # 같은 팔 · 층의 J 를 이 뒤에 다시 쟀으면 위 숫자는 옛 J 로 잰 것이다
        if any(
            r["cmd"] == "j"
            and r["checks"] is not None
            and (r["arm"], r["layers"]) == (arm, last["layers"])
            and r["at"] > last["at"]
            for r in all_runs
        ):
            notes.append("이 뒤에 J 를 다시 잼 → ref 로 다시 확인")
    if mine[-1]["checks"] is None:
        notes.append("마지막 촬영을 끝까지 못 함")
    at = last["at"]
    return (
        arm,
        f"{piece} ({posture}{' 기본' if posture == wr.canonical_index(piece) else ''})",
        str(last["layers"]),
        f"{at[4:6]}/{at[6:8]} {at[9:11]}:{at[11:13]}",
        mm,
        turn,
        iou,
        " · ".join(notes) or "-",
    )


def table(log_dir: Path = LOG_DIR, ref_dir: Path = wr.REF_DIR) -> str:
    """팔 · 조각 · 자세마다 한 줄인 Markdown 표. 찍은 것이 없으면 빈 글."""
    got = runs(log_dir)
    keys = sorted({(r["arm"], r["piece"], r["posture"]) for r in got})
    if not keys:
        return ""
    rows = [HEAD, ("---",) * len(HEAD), *(row(k, got, ref_dir) for k in keys)]
    return "\n".join("| " + " | ".join(r) + " |" for r in rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--logs", type=Path, default=LOG_DIR)
    ap.add_argument("--refs", type=Path, default=wr.REF_DIR)
    a = ap.parse_args(argv)
    text = table(a.logs, a.refs)
    print(text or f"촬영 기록이 없습니다: {a.logs}")
    return 0 if text else 1


if __name__ == "__main__":
    raise SystemExit(main())
