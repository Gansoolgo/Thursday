"""Skill 수준 전수 탐색을 명령줄에서 돌린다 (작업 1.4 · 1.5).

다른 버전의 app 코드로 돌릴 수 있다 (--app-root). 기준(가르친 값 · 탐색 코드)은 이 저장소 것이다.

    python -m tests.scenario.run_sweep --out logs/variables/x.md
    python -m tests.scenario.run_sweep --app-root C:/dev/Thursday-pre80ad184 \
        --chains give fold --pieces soma_t soma_l --yaws 0 90 --out logs/variables/pre.md

실제 로봇은 움직이지 않는다 (가짜 팔).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-root", default=None, help="이 폴더의 app 을 쓴다 (기본: 이 저장소)")
    ap.add_argument("--chains", nargs="*", default=None)
    ap.add_argument("--pieces", nargs="*", default=None)
    ap.add_argument("--yaws", nargs="*", type=float, default=None)
    ap.add_argument("--arms", nargs="*", default=None)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    paths = [str(ROOT)]
    if a.app_root:
        paths = [str(Path(a.app_root).resolve()), str(ROOT)]
    sys.path[:0] = paths
    import app  # noqa: F401 — 어느 app 을 쓰는지 기록용
    from tests.scenario import axes  # 경로를 맞춘 뒤 import (app 버전이 여기서 정해진다)

    kw = {}
    for name in ("chains", "pieces", "yaws", "arms"):
        if getattr(a, name):
            kw[name] = getattr(a, name)
    cs = list(axes.cases(**kw))
    t0 = time.perf_counter()
    outs = axes.run_all(cs, a.workers, paths)
    wall = time.perf_counter() - t0
    title = "Skill 수준 전수 탐색" + (f" (app: {a.app_root})" if a.app_root else "")
    text = axes.report(outs, title)
    text += f"\n- app 위치: `{Path(sys.modules['app'].__file__).parent}`\n"
    text += f"- 실제 걸린 시간 (여러 프로세스): {wall:.0f}초\n"
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
