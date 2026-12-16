"""한방 v2 소마 큐브 카드 — 놓은 순서 = 팔이 가져다준 순서, 빈 판이면 처음부터 (12/16 사용자).

CubeLoop.given_order 가 있으면 status()["given"] 에 가져다준 조각 글자를 순서대로 낸다.
큐브가 비었다고 읽히면 (다 빼고 다시 시작) 그때까지 가져다준 것은 지우고 처음부터 센다.
실제 카메라 · 팔은 쓰지 않는다.
"""

from __future__ import annotations

from test_cube_loop_v2 import SOL, Clock, FakeLive, frames_at

from app.ui.v2 import cube


def make(state, given):
    clock, live = Clock(), FakeLive(state)
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    loop.given_order = lambda: tuple(given)
    return clock, live, loop


def test_given_order_follows_delivery():
    """가져다준 순서대로 글자를 낸다 (판독 순서가 아니라)."""
    a, b = sorted(SOL)[:2]
    _, _, loop = make({a: SOL[a]}, [b, a])
    loop.step_once()
    assert loop.status()["given"] == [b[5:].upper(), a[5:].upper()]


def test_given_order_restarts_when_cube_empty():
    """큐브가 비었다고 읽히면 그때까지 가져다준 것은 빼고 처음부터."""
    a, b = sorted(SOL)[:2]
    given = [a]
    clock, live, loop = make({a: SOL[a]}, given)
    loop.step_once()
    assert loop.status()["given"] == [a[5:].upper()]
    live.state = {}
    clock.t += 1
    loop.step_once()
    assert loop.status()["given"] == []
    given.append(b)
    live.state = {b: SOL[b]}
    clock.t += 1
    loop.step_once()
    assert loop.status()["given"] == [b[5:].upper()]


def test_no_given_order_keeps_old_shape():
    """조립 흐름이 없으면 given 은 None (카드는 판독 순서를 쓴다)."""
    clock, live = Clock(), FakeLive({})
    loop = cube.CubeLoop(frames=frames_at(clock), make_live=lambda: live, wall=clock)
    loop.step_once()
    assert loop.status()["given"] is None


def test_obs_near_is_bool_with_motion():
    """움직임 감지가 켜진 실물 판독에서도 Obs.near 는 True/False (배열이면 판독이 에러로 멈춤)."""
    import inspect

    from app.vision import cube_live_cam as cam

    src = inspect.getsource(cam.CubeCameras.observe)
    assert "near = _inmat" not in src
