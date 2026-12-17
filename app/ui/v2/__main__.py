"""한방 v2 화면 실행.

    python -m app.ui.v2          # 실장비
    python -m app.ui.v2 --mock   # 가짜 장비 (맥 개발 · 확인용)

주소는 http://127.0.0.1:<server.port> (config/hanbang_v2.yaml, 기본 8502).
같은 노트북 밖에서는 열리지 않는다.
v1(Streamlit)과 동시에 켜지 않는다 — 같은 COM 포트 · 카메라 · 마이크를 잡는다.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from app.core import config_v2
from app.skills import pick_place
from app.ui.v2 import calib, runtime, server
from app.vision import table_calib as tc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.ui.v2", description="Thursday 화면 서버")
    ap.add_argument("--mock", action="store_true", help="가짜 팔 · 카메라로 실행 (맥 개발용)")
    ap.add_argument(
        "--mock-hand",
        metavar="X,Y",
        help="--mock 에서 화면 점 (0~1) 에 가짜 손을 두고 몇 초마다 집는다 (손짓 시험용)",
    )
    ap.add_argument("--config", default=str(config_v2.CONFIG_PATH), help="설정 파일 경로")
    args = ap.parse_args(argv)
    if args.config != str(config_v2.CONFIG_PATH) and not Path(args.config).is_file():
        # 기본 위치는 파일이 없어도 기본값으로 켜지만, 사람이 직접 적은 경로가 없으면 켜지 않는다
        print(f"설정 오류: 설정 파일을 찾을 수 없어요: {args.config}", file=sys.stderr)
        return 2
    try:
        cfg = config_v2.load(args.config)
    except ValueError as e:  # 잘못된 안전 값으로 조용히 켜지 않는다
        print(f"설정 오류: {e}", file=sys.stderr)
        return 2
    mock_hand = None
    if args.mock_hand is not None:  # 빈 값("")도 잘못된 값으로 막는다 (조용히 실장비로 켜지지 않게)
        try:
            mock_hand = tuple(float(v) for v in args.mock_hand.split(","))
            if len(mock_hand) != 2 or not all(0.0 <= v <= 1.0 for v in mock_hand):
                raise ValueError
        except ValueError:
            print("--mock-hand 는 0~1 사이 두 수 (예: 0.5,0.05) 여야 합니다", file=sys.stderr)
            return 2
        if not args.mock:
            print("--mock-hand 는 --mock 과 같이 써야 합니다", file=sys.stderr)
            return 2
    if not args.mock:  # 손으로 맞춘 집게 연 값 (spikes/pick_compare.py --grip)
        try:
            opened = pick_place.apply_openings()
        except ValueError as e:
            print(f"설정 오류: {e}", file=sys.stderr)
            return 2
        if opened:
            print(f"집게 연 값 (손으로 맞춘 값): {opened}", flush=True)
    hub = runtime.build_hub(cfg, mock=args.mock)
    # 가짜 장비로 돌 때는 사건 기록을 파일에 쓰지 않는다 (메모리에만)
    # 녹화 · 사진도 가짜 장비일 때는 임시 폴더에 둔다 (진짜 녹화와 섞이지 않게)
    mock_dir = Path(tempfile.gettempdir()) / "hanbang-v2-mock" / "logs"
    brain = runtime.build_brain(
        cfg,
        hub,
        log_dir=None if args.mock else runtime.LOG_DIR,
        record_dir=mock_dir if args.mock else None,
        voice=runtime.build_voice(cfg, mock=args.mock),
        gesture=runtime.build_gesture(cfg, mock=args.mock, mock_hand=mock_hand, hub=hub),
        eyes=runtime.build_eyes(cfg, hub, mock=args.mock),
        world=runtime.build_world(cfg, hub, mock=args.mock),
        cube=runtime.build_cube(cfg, hub, mock=args.mock),
    )
    # 가짜 장비로는 이 PC 의 진짜 보정값 · 보정 기록을 읽지도 쓰지도 않는다
    calib_dir = mock_dir if args.mock else tc.LOCAL_PATH.parent
    monitor = calib.CalibMonitor(
        hub,
        local=calib_dir / tc.LOCAL_PATH.name,
        history=calib_dir / calib.HISTORY_NAME,
    )
    runtime.warm_llm()  # Phi 를 뒤에서 미리 읽는다 (첫 대답이 8~10초 걸리지 않게)
    kind = "가짜 장비" if args.mock else "실장비"
    if not args.mock:  # Pico 로 다시 켰으면 켤 때 접기는 반쯤 닫힌 집게도 접는다 (12/17 결정)
        brain.pico_restarted = runtime.took_pico_restart()
    print(f"Thursday ({kind}) http://{cfg.host}:{cfg.port} — 끄려면 Ctrl+C", flush=True)
    try:
        code = server.serve(brain, cfg, pico=runtime.build_pico(cfg, mock=args.mock), calib=monitor)
    finally:
        hub.close()
    if code == server.RESTART_EXIT:
        if not args.mock:
            runtime.mark_pico_restart()
        print("Pico 초록 버튼 — 앱을 다시 켜는 코드로 끝내요", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
