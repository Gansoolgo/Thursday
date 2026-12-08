"""손목 카메라 감싸개 — 손목 맞추기가 쓰는 모양 `snapshot(name) → (rgb, 찍힌 시각)` (#183 뒤).

- snapshot(name): 그 카메라의 사진 (RGB) 과, 그 사진이 이 시각 **뒤에** 찍혔다고 믿을 수 있는 시각
  (time.time() 초, 찍힌 시각의 아래 끝). 사진이 없거나 시각을 믿을 수 없으면 (None, None).
- 손목 맞추기는 팔이 멈춘 시각보다 뒤 시각인 사진만 쓴다 (설계 5절). 그래서 시각은 늦게 잡으면
  안 되고, 모르면 사진을 주지 않는다.

세 가지가 있다.
- `HubWristCameras`: 한방 v2 hub (`frame(slot) → (rgb, depth)` · `frame_time(slot)`) 를 감쌈.
- `WristCameras`: 한방 밖 시험용. 직접 연 카메라 (`read() → (rgb, _)`).
- `MockWristCameras`: 시험용 가짜.

거꾸로 달린 손목 카메라 (팔 2) 는 `config/devices.yaml` 의 `camera_rotate_deg` 만큼 돌려 준다
(`rotations()`). 기준 사진을 찍는 쪽과 맞추는 쪽이 같은 감싸개를 써야 한다.
[확인 필요] 팔 2 카메라가 집게에 달린 위치가 팔 1 과 같은지 — 팔마다 기준 · J 를 따로 잰다.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping

import numpy as np

Shot = tuple[np.ndarray | None, float | None]


def rotations(devices: Mapping) -> dict[str, int]:
    """devices.yaml 내용 → {카메라 자리: 돌림 각도}. 0 · 180 만 (사진 크기가 안 바뀜)."""
    got = devices.get("camera_rotate_deg") or {}
    if not isinstance(got, Mapping):
        raise ValueError(f"camera_rotate_deg 는 묶음(자리: 각도)이어야 합니다: {got!r}")
    out = {}
    for name, deg in got.items():
        if isinstance(deg, bool) or deg not in (0, 180):
            raise ValueError(f"camera_rotate_deg.{name} 는 0 또는 180 이어야 합니다: {deg!r}")
        out[str(name)] = int(deg)
    return out


def _turn(rgb: np.ndarray, deg: int) -> np.ndarray:
    return np.ascontiguousarray(rgb[::-1, ::-1]) if deg == 180 else rgb


class HubWristCameras:
    """한방 v2 hub 의 손목 카메라.

    hub 는 사진과 시각을 따로 준다 (`frame` · `frame_time`). 그 사이에 일꾼이 새 사진을 받으면
    옛 사진에 새 시각이 붙을 수 있다 → 시각을 앞뒤로 두 번 읽어 같을 때만 쓴다 (12/07 Codex).
    hub 의 시각은 일꾼이 사진을 **받은** 시각이라 찍힌 시각보다 늦다 (12/07 Codex 재검토).
    그래서 받은 시각 − max_latency_s 를 "이 뒤에 찍힘" 시각으로 준다.
    [확인 필요] max_latency_s: 찍힘 → 일꾼이 받음 최대 지연. 실물 카메라로 잰다.
    """

    def __init__(self, hub, max_latency_s: float = 0.25, rotate: Mapping[str, int] | None = None):
        self.hub = hub
        self.max_latency_s = float(max_latency_s)
        self.rotate = dict(rotate or {})

    def snapshot(self, name: str) -> Shot:
        t1 = self.hub.frame_time(name)
        got = self.hub.frame(name)
        t2 = self.hub.frame_time(name)
        rgb = got[0] if isinstance(got, tuple) else got
        if rgb is None or not t1 or t1 != t2:
            return None, None
        return _turn(rgb, self.rotate.get(name, 0)), float(t1) - self.max_latency_s


class WristCameras:
    """이름 → 열린 카메라 (app.hw.camera.USBCamera 처럼 read() → (rgb, _)).

    열고 닫기는 부르는 쪽이 한다.

    OpenCV 는 옛 화면을 쌓아 두었다가 돌려준다. 그래서 읽은 시각은 찍힌 시각이 아니다.
    읽는 데 걸린 시간으로 옛 화면을 가려내지 않는다 (옛 화면도 풀기 · 스레드 때문에 늦게 나올 수
    있음, 12/07 Codex 재검토). 대신 spike 처럼 flush_reads 장을 연달아 읽고 마지막 장을 쓴다.
    쌓인 옛 화면이 flush_reads − 1 장 이하이면 마지막 장은 이 snapshot 을 시작한 뒤에 받은 화면이다.
    거기에 찍힘 → 받음 지연 (max_latency_s) 을 빼서 "시작 시각 − max_latency_s" 를 준다.
    [확인 필요] flush_reads (OpenCV 버퍼 깊이 + 1 이상) · max_latency_s: 실물 카메라로 잰다.

    프레임 순번(frame_seq)을 주는 카메라(HP60C bridge)는 쌓인 화면이 없고 마지막 화면만 준다.
    bridge 가 멈추면 같은 화면이 계속 읽히므로, 시작할 때 읽은 순번에서 바뀐 화면이 올 때까지
    seq_wait_s 동안 기다린다. 안 바뀌면 (None, None) — 옛 화면을 새 자세의 사진으로 쓰지 않게
    (12/09 Codex F5).
    """

    def __init__(
        self,
        cams: Mapping[str, object],
        clock: Callable[[], float] = time.time,
        flush_reads: int = 8,
        max_latency_s: float = 0.1,
        rotate: Mapping[str, int] | None = None,
        seq_wait_s: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.rotate = dict(rotate or {})
        self.cams = dict(cams)
        self.clock = clock
        self.flush_reads = max(1, int(flush_reads))
        self.max_latency_s = float(max_latency_s)
        self.seq_wait_s = float(seq_wait_s)
        self.sleep = sleep

    def snapshot(self, name: str) -> Shot:
        cam = self.cams.get(name)
        if cam is None:
            return None, None
        t0 = self.clock()
        if hasattr(cam, "frame_seq"):
            return self._new_frame(cam, name, t0)
        rgb = None
        for _ in range(self.flush_reads):
            rgb, _ = cam.read()
            if rgb is None:
                return None, None
        return _turn(rgb, self.rotate.get(name, 0)), t0 - self.max_latency_s

    def _new_frame(self, cam, name: str, t0: float) -> Shot:
        """순번이 시작 때 화면에서 바뀐 첫 화면 (= 시작 뒤에 bridge 가 쓴 화면)."""
        rgb, _ = cam.read()
        if rgb is None:
            return None, None
        first = cam.frame_seq
        while True:
            rgb, _ = cam.read()
            if rgb is None:
                return None, None
            if cam.frame_seq != first:
                return _turn(rgb, self.rotate.get(name, 0)), t0 - self.max_latency_s
            if self.clock() - t0 > self.seq_wait_s:
                return None, None  # 화면이 멈춤 (bridge 확인)
            self.sleep(0.01)


class MockWristCameras:
    """가짜 손목 카메라. render(name) 이 그 순간의 사진을 만든다.

    시험에서는 마스크를 사진 대신 그대로 준다.
    실제 장치를 열지 않는다. 찍은 시각은 clock() (시험에서는 가짜 시계).
    """

    def __init__(
        self,
        render: Callable[[str], np.ndarray | None],
        clock: Callable[[], float] = time.time,
    ):
        self.render = render
        self.clock = clock
        self.shots = 0  # snapshot() 을 부른 수

    def snapshot(self, name: str) -> Shot:
        self.shots += 1
        img = self.render(name)
        if img is None:
            return None, None
        return img, self.clock()
