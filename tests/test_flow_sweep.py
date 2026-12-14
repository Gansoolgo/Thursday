"""두뇌 · 조립 흐름 수준 탐색 (작업 1.6). 기본 실행에서는 건너뛴다.

돌리기 (PowerShell, 저장소 맨 위에서):
    $env:THURSDAY_SWEEP = "1"; python -m pytest tests/test_flow_sweep.py -q -s
보고서: logs/variables/<날짜>_flow-sweep.md (logs/ 는 커밋하지 않는다).

test_variable_sweep.py 와 같게 환경 변수로 켠다 (공통 파일에 표식을 등록하지 않으려고).
찾은 것이 있어도 이 시험은 실패하지 않는다 — 보고서를 사람이 나눈다 (작업 1.7).
"""

import datetime as dt
import os
import time
from pathlib import Path

import pytest

from tests.scenario import flow

ROOT = Path(__file__).resolve().parents[1]

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("THURSDAY_SWEEP") != "1", reason="전수 탐색은 THURSDAY_SWEEP=1 일 때만"
    ),
]


def test_flow_sweep_writes_report():
    t0 = time.perf_counter()
    outs = flow.run_all(flow.cases())
    wall = time.perf_counter() - t0
    text = flow.report(outs) + f"\n- 실제 걸린 시간 (여러 프로세스): {wall:.0f}초\n"
    out_dir = ROOT / "logs" / "variables"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{dt.date.today():%Y-%m-%d}_flow-sweep.md"
    path.write_text(text, encoding="utf-8")
    print(f"\n보고서: {path} ({wall:.0f}초)")
    assert outs
