"""Pico 브리지를 거쳐 서보 현재 위치만 읽는 시험 도구 (#13). 쓰기 명령은 보내지 않는다.

쓰기 (저장소 맨 위에서, pyserial 이 있는 Python):
    python firmware/pico_estop/tools/read_positions.py COM11          # 팔로워 1 포트 (Pico)
    python firmware/pico_estop/tools/read_positions.py COM11 --loop   # 1초마다 계속

- 모터 1~6 에 READ(현재 위치 56번지, 2바이트) 를 보내고 응답을 출력한다.
- 응답 시간(왕복 ms)도 보여 준다 → Pico 를 거쳐 늦어지는 정도.
- 응답이 없으면: 기판 전원 · 점퍼 A · TX/RX 방향 · GND 를 확인한다.
"""

from __future__ import annotations

import argparse
import sys
import time

import serial

IDS = (1, 2, 3, 4, 5, 6)
NAMES = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")


def checksum(body: bytes) -> int:
    return (~sum(body)) & 0xFF


def read_packet(mid: int, addr: int = 56, n: int = 2) -> bytes:
    body = bytes([mid, 4, 0x02, addr, n])
    return b"\xff\xff" + body + bytes([checksum(body)])


def parse_status(buf: bytes, mid: int):
    """buf 안에서 mid 의 상태 패킷을 찾아 (오류, 값들) 을 돌려준다. 없으면 None."""
    i = 0
    while i + 6 <= len(buf):
        if buf[i] == 0xFF and buf[i + 1] == 0xFF and buf[i + 2] == mid:
            ln = buf[i + 3]
            end = i + 4 + ln
            if end <= len(buf):
                pkt = buf[i:end]
                # 보낸 READ 를 기판이 되돌려 준 것(명령 0x02)은 건너뜀
                if checksum(pkt[2:-1]) == pkt[-1] and pkt[4] != 0x02:
                    return pkt[4], pkt[5:-1]
        i += 1
    return None


def read_all(port: serial.Serial) -> list[str]:
    rows = []
    for mid, name in zip(IDS, NAMES, strict=True):
        port.reset_input_buffer()
        t0 = time.perf_counter()
        port.write(read_packet(mid))
        buf = b""
        got = None
        while time.perf_counter() - t0 < 0.05:
            buf += port.read(64)
            got = parse_status(buf, mid)
            if got:
                break
        ms = (time.perf_counter() - t0) * 1000
        if got is None:
            rows.append(f"  모터 {mid} {name:13s}: 응답 없음 ({ms:.1f}ms 기다림)")
        else:
            err, data = got
            pos = data[0] | (data[1] << 8) if len(data) >= 2 else None
            rows.append(
                f"  모터 {mid} {name:13s}: 위치 {pos:5d} (0~4095)  오류 {err}  왕복 {ms:.1f}ms"
            )
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Pico 브리지를 거쳐 서보 현재 위치 읽기 (읽기만)")
    ap.add_argument("port", help="팔로워 포트 (Pico 의 follower_1 bus, 예: COM11)")
    ap.add_argument("--loop", action="store_true", help="1초마다 계속 (Ctrl+C 로 끝)")
    args = ap.parse_args(argv)
    try:
        port = serial.Serial(args.port, 1_000_000, timeout=0.005)
    except serial.SerialException as e:
        sys.exit(f"포트를 못 엶: {e}")
    try:
        while True:
            print(time.strftime("%H:%M:%S"))
            print("\n".join(read_all(port)))
            if not args.loop:
                break
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        port.close()


if __name__ == "__main__":
    main()
