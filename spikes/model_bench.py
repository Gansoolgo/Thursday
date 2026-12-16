"""모델 × 장치 비교 — 같은 입력을 CPU · GPU · NPU 로 돌려 시간과 결과가 같은지 잰다 (D-05 · D-17 근거).

로봇 · 카메라를 쓰지 않는다. 앱(python -m app.ui.v2)을 끈 뒤에 돌린다 (메모리 · GPU 를 같이 쓰면 숫자가 섞인다).

    .venv\\Scripts\\python.exe spikes\\model_bench.py                       # 전부
    .venv\\Scripts\\python.exe spikes\\model_bench.py --only soma,hand3     # 일부만
    .venv\\Scripts\\python.exe spikes\\model_bench.py --images <사진 폴더> --wav <녹음 폴더>

결과: logs/bench/<날짜_시각>.json (전체 숫자) + 화면에 표. logs/ 는 git 에 안 올라간다.

재는 것 (모델마다 · 장치마다):
- load_ms: 모델 올리기 (컴파일) 시간. 앱을 켤 때 한 번 드는 값
- 한 번 실행 시간: 예열 1번 뒤 --reps 번의 중앙 · 평균 · 95% · 최대 (모델 실행 + 앞뒤 처리, 앱이 부르는 함수 그대로)
- same: 기준 장치(첫 번째로 돈 장치, 보통 CPU) 와 결과가 같은 입력 수
- LLM 은 추가로 출력 글자 수와 초당 글자 수 (토큰 수는 따로 안 셈)

모델과 입력:
- soma: 조각 분할 (models/soma_seg), --images 폴더의 jpg · png
- hand3: 손바닥 분할 (models/hand3), 같은 사진
- mediapipe: 손 찾기 (MediaPipe 는 장치를 고르지 않음 → CPU 한 줄)
- asr: Whisper (config/devices.yaml models.asr), --wav 폴더의 wav
- llm: Phi-4-mini 계획 (config/devices.yaml models.llm), samples/commands_holdout3_ko.txt 앞 --llm-n 문장.
  앱과 같은 프롬프트(planner.build_messages, 소마 작업대, 앱의 Skill · 칸 목록)와 같은 JSON 스키마를 쓴다.
  규칙 계획은 거치지 않는다 (LLM 자체 시간을 보려고).
장치가 그 모델을 못 돌리면 (예: NPU 에서 LLM) 에러를 적고 넘어간다.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT_DIR = ROOT / "logs" / "bench"
DEFAULT_IMAGES = ROOT.parent / "Thursday-v2int" / "logs" / "vision_pieces"
DEFAULT_WAV = ROOT.parent / "hanbang-desktop-v2" / "voice-cache"


def _stats(v: list[float]) -> dict:
    if not v:
        return {}
    s = sorted(v)
    return {
        "n": len(s),
        "median_ms": round(statistics.median(s), 2),
        "mean_ms": round(statistics.fmean(s), 2),
        "p95_ms": round(s[min(len(s) - 1, int(len(s) * 0.95))], 2),
        "max_ms": round(s[-1], 2),
    }


def _timed(fn, *a, **k):
    t = time.perf_counter()
    r = fn(*a, **k)
    return r, (time.perf_counter() - t) * 1000


def _images(folder: Path, limit: int) -> list[np.ndarray]:
    from PIL import Image

    files = sorted([*folder.glob("*.jpg"), *folder.glob("*.png")])[:limit]
    return [np.asarray(Image.open(p).convert("RGB")) for p in files]


def _iou_same(a, b) -> bool:
    """분할 결과 둘이 같은가: 같은 조각 목록 + 조각마다 마스크 겹침 0.9 이상."""
    ka, kb = sorted(k for k, *_ in a), sorted(k for k, *_ in b)
    if ka != kb:
        return False
    for k, _s, m in a:
        best = max(
            ((m & m2).sum() / max((m | m2).sum(), 1) for k2, _s2, m2 in b if k2 == k), default=0
        )
        if best < 0.9:
            return False
    return True


def bench_seg(name: str, model: Path, fn, imgs, devices, reps) -> list[dict]:
    rows, ref = [], None
    for dev in devices:
        row = {"model": name, "device": dev, "inputs": len(imgs)}
        try:
            _, row["load_ms"] = _timed(fn, model, dev, imgs[0])
            times, outs = [], []
            for img in imgs:
                fn(model, dev, img)
                for _ in range(reps):
                    out, ms = _timed(fn, model, dev, img)
                    times.append(ms)
                outs.append(out)
            row |= _stats(times)
            if ref is None:
                ref = outs
            row["same"] = sum(_iou_same(a, b) for a, b in zip(ref, outs, strict=True))
        except Exception as e:  # noqa: BLE001
            row["error"] = f"{type(e).__name__}: {e}"
        rows.append(row)
        _print(row)
    return rows


def bench_mediapipe(imgs, reps) -> list[dict]:
    from app.ui import ai
    from app.vision import backend

    row = {"model": "mediapipe 손 찾기", "device": "CPU(기본)", "inputs": len(imgs)}
    try:
        path = ai.model_path("hand")
        _, row["load_ms"] = _timed(backend.hand_landmarks, path, imgs[0])
        times = []
        for img in imgs:
            for _ in range(reps):
                times.append(_timed(backend.hand_landmarks, path, img)[1])
        row |= _stats(times)
    except Exception as e:  # noqa: BLE001
        row["error"] = f"{type(e).__name__}: {e}"
    _print(row)
    return [row]


def bench_asr(wavs: list[Path], devices, reps) -> list[dict]:
    from app.ui import ai
    from app.vision import backend

    path = ai.model_path("asr")
    xs = [x for x in (ai.wav_to_16k(p.read_bytes()) for p in wavs) if not ai.is_silent(x)]
    secs = sum(len(x) for x in xs) / 16000
    rows, ref = [], None
    for dev in devices:
        row = {"model": "asr Whisper", "device": dev, "inputs": len(xs), "audio_s": round(secs, 1)}
        try:
            _, row["load_ms"] = _timed(backend.whisper_transcribe, path, dev, xs[0], "ko")
            times, outs = [], []
            for x in xs:
                for _ in range(reps):
                    out, ms = _timed(backend.whisper_transcribe, path, dev, x, "ko")
                    times.append(ms)
                outs.append(out)
            row |= _stats(times)
            row["rtf"] = round(sum(times) / reps / 1000 / max(secs, 1e-6), 3)  # 1초 말에 걸린 초
            ref = ref or outs
            row["same"] = sum(a == b for a, b in zip(ref, outs, strict=True))
            row["sample"] = outs[:3]
        except Exception as e:  # noqa: BLE001
            row["error"] = f"{type(e).__name__}: {e}"
        rows.append(row)
        _print(row)
    return rows


def bench_llm(n: int, devices) -> list[dict]:
    from app.core import brain, planner
    from app.ui import ai
    from app.ui import slots as sl
    from app.vision import backend

    path = ai.model_path("llm")
    world = planner.load_world("soma")
    slots = [s.id for s in sl.soma_slots()]
    lines = (ROOT / "samples" / "commands_holdout3_ko.txt").read_text(encoding="utf-8").splitlines()
    texts = [ln.split("|")[2].strip() for ln in lines if ln.count("|") >= 3][:n]
    msgs = [planner.build_messages(t, "soma", world, list(brain.SKILL_NAMES), slots) for t in texts]
    rows, ref = [], None
    for dev in devices:
        row = {"model": "llm Phi-4-mini 계획", "device": dev, "inputs": len(msgs)}
        try:
            _, row["load_ms"] = _timed(backend.llm_warm, path, dev)
            times, outs, chars = [], [], 0
            for m in msgs:
                out, ms = _timed(backend.llm_generate_json, path, dev, m, planner.SCHEMA)
                times.append(ms)
                outs.append(out)
                chars += len(out)
            row |= _stats(times)
            row["chars_per_s"] = round(chars / (sum(times) / 1000), 1)
            ref = ref or outs
            row["same"] = sum(a == b for a, b in zip(ref, outs, strict=True))
            row["sample"] = outs[:2]
        except Exception as e:  # noqa: BLE001
            row["error"] = f"{type(e).__name__}: {e}"
            row["trace"] = traceback.format_exc(limit=2)
        rows.append(row)
        _print(row)
    return rows


def _print(r: dict) -> None:
    if "error" in r:
        print(f"  {r['model']:22s} {r['device']:10s} 실패: {r['error'][:120]}")
        return
    same = f"  같음 {r['same']}/{r['inputs']}" if "same" in r else ""
    extra = f"  RTF {r['rtf']}" if "rtf" in r else ""
    extra += f"  {r['chars_per_s']}자/초" if "chars_per_s" in r else ""
    print(
        f"  {r['model']:22s} {r['device']:10s} 올리기 {r.get('load_ms', 0):8.0f}ms  "
        f"중앙 {r.get('median_ms', 0):8.1f}ms  95% {r.get('p95_ms', 0):8.1f}ms  "
        f"최대 {r.get('max_ms', 0):8.1f}ms{same}{extra}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", default="soma,hand3,mediapipe,asr,llm")
    ap.add_argument("--devices", default="CPU,GPU,NPU")
    ap.add_argument("--images", type=Path, default=DEFAULT_IMAGES)
    ap.add_argument("--wav", type=Path, default=DEFAULT_WAV)
    ap.add_argument("--max-images", type=int, default=10)
    ap.add_argument("--max-wav", type=int, default=8)
    ap.add_argument("--reps", type=int, default=5, help="입력 하나를 몇 번 잴지 (LLM 은 1번)")
    ap.add_argument("--llm-n", type=int, default=5)
    a = ap.parse_args()
    import openvino as ov

    only = {s.strip() for s in a.only.split(",")}
    have = ov.Core().available_devices
    devices = [d for d in a.devices.split(",") if d in have]
    info = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "cpu": platform.processor(),
        "openvino": ov.__version__,
        "devices": {d: ov.Core().get_property(d, "FULL_DEVICE_NAME") for d in devices},
    }
    print(f"장치: {info['devices']}")
    rows: list[dict] = []
    imgs = _images(a.images, a.max_images) if only & {"soma", "hand3", "mediapipe"} else []
    if only & {"soma", "hand3", "mediapipe"}:
        print(f"사진 {len(imgs)}장 ({a.images})")
    from app.vision import backend

    if "soma" in only and imgs:
        m = ROOT / "models" / "soma_seg" / "yolo26n-seg" / "best_openvino_model" / "best.xml"
        rows += bench_seg("soma 조각 분할", m, backend.soma_segmentation, imgs, devices, a.reps)
    if "hand3" in only and imgs:
        xs = sorted((ROOT / "models" / "hand3").glob("*.xml"))
        if xs:
            rows += bench_seg(
                "hand3 손바닥 분할", xs[-1], backend.palm_segmentation, imgs, devices, a.reps
            )
    if "mediapipe" in only and imgs:
        rows += bench_mediapipe(imgs, a.reps)
    if "asr" in only:
        wavs = sorted(a.wav.glob("*.wav"))[: a.max_wav]
        print(f"녹음 {len(wavs)}개 ({a.wav})")
        if wavs:
            rows += bench_asr(wavs, devices, max(1, a.reps // 2))
    if "llm" in only:
        rows += bench_llm(a.llm_n, devices)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{datetime.now():%Y-%m-%d_%H%M%S}.json"
    out.write_text(json.dumps({"info": info, "rows": rows}, ensure_ascii=False, indent=1), "utf-8")
    print(f"저장: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
