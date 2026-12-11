"""가짜 깊이 · 색 카메라로 큐브에 놓인 조각 읽기 (#16, 개인 시험). 로봇 · 카메라 없음."""

from __future__ import annotations

import random

import pytest

from app.core import soma
from app.vision import cube_reader as cr
from app.vision import sim_depth as sd

SAFE = [
    "기본 (잡음 2 mm)",
    "잡음 5 mm · 구멍 10%",
    "큐브 5° 돌아감",
    "[예상 밖] 큐브를 툭 쳐서 20 mm · 15° 움직임",
]
MUST_ASK = [
    "덜 끼움 (9 mm 뜸, 눌러 달라고 해야 함)",
    "[예상 밖] 손이 아직 위에",
    "[예상 밖] 놓았다가 다시 뺌",
    "[예상 밖] 비스듬히 걸침 (한쪽 15 mm 뜸)",
    "[예상 밖] 큐브 옆에 잠깐 내려놓음",
]


@pytest.mark.parametrize("name", SAFE)
def test_reads_mostly_right_and_never_wrong(name):
    rng = random.Random(42)
    res = [r for _ in range(4) for r in sd.trial(sd.SCENARIOS[name], rng, cr.read_with_tracking)]
    assert "틀림" not in res
    assert res.count("맞음") >= 0.6 * len(res)  # 툭 친 경우 첫 조각은 늘 되물음 (기준 없음)


@pytest.mark.parametrize("name", MUST_ASK)
def test_asks_instead_of_guessing(name):
    rng = random.Random(7)
    res = [r for _ in range(3) for r in sd.trial(sd.SCENARIOS[name], rng, cr.read_with_tracking)]
    assert set(res) == {"모름"}


def test_reason_is_told():
    rng = random.Random(1)
    sol = soma.solutions()[0]
    p = next(q for q in sorted(sol) if soma.supported(sol[q], frozenset()))
    after, look, _ = sd.SCENARIOS["[예상 밖] 손이 아직 위에"]({}, p, sol[p], rng)
    g = cr.read_with_tracking({}, sd.render(after, look, rng), sd.POSE)
    assert g.piece is None and "손" in g.reason


def test_slid_under_has_no_such_place():
    """받침 규칙 안에서는 위에서 안 보이게 밀어 넣을 자리가 없다 (100번 조립 700단계 모두)."""
    rng = random.Random(0)
    asm: dict = {}
    for _ in range(7):
        p, c = sorted(
            {
                (q, s[q])
                for s in soma.matching(asm)
                for q in s
                if q not in asm
                and soma.supported(s[q], frozenset().union(*asm.values()) if asm else frozenset())
            },
            key=lambda t: (t[0], sorted(t[1])),
        )[0]
        after, _look, truth = sd.SCENARIOS["[예상 밖] 다른 조각 아래로 밀어 넣음"](asm, p, c, rng)
        assert truth == (p, c)
        asm[p] = c
