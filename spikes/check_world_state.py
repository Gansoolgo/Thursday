"""위 카메라 사진 한 장(또는 여러 장) → World State 를 뽑아 사람이 잰 값과 비교한다 (Issue #14).

app/vision/world_state.py 는 실제 카메라 사진으로 한 번도 돌려 보지 않았다. 이 도구는 그 첫 시험용이다.
로봇은 움직이지 않는다 (카메라 읽기 · 모델 추론 · 파일 쓰기만).

    # 카메라로 (config/devices.yaml 의 cameras.top. 비어 있으면 --source hp60c:0)
    python spikes/check_world_state.py --camera --source hp60c:0 --frames 5
    # 저장된 사진으로 (깊이 · 빈 매트 깊이는 16비트 PNG, 단위 mm)
    python spikes/check_world_state.py --image logs/top.png --depth logs/top_depth.png
    # 사람이 매트 눈금으로 잰 값과 비교 + 실험 기록 초안
    python spikes/check_world_state.py --camera --truth logs/world_truth.yaml --record-draft

출력: 조각 표 · 칸 지도 · valid 와 이유 · 오차 표. 겹쳐 그린 사진은 logs/world_state_check/ 에 저장 (커밋 안 됨).
못 돌리는 이유(모델 · 카메라 · 보정 없음)는 출력하고 끝난다 (종료 코드 2). 정답 양식: samples/world_truth_example.yaml
"""

from __future__ import annotations

import argparse
import datetime as dt
import math
import platform
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import world_state as vw  # noqa: E402

OUT_DIR = ROOT / "logs" / "world_state_check"
RECORD_DIR = ROOT / "docs" / "records" / "experiments"
RECORD_NAME = "2026-12-07_14_world-state-camera.md"
SLOTS_PATH = ROOT / "config" / "slots_soma.yaml"
DEVICES_PATH = ROOT / "config" / "devices.yaml"
UNKNOWN = "(확인 필요)"
EXIT_NO_RUN = 2  # 못 돌리는 이유를 출력하고 끝남
EXIT_TRUTH_FAIL = 3  # 돌렸지만 --truth 파일을 못 읽거나 비교에 실패함


# ---------------- 입력 ----------------
def load_slots(path: Path = SLOTS_PATH) -> list[dict]:
    """config/slots_soma.yaml → 칸 목록 (수납 S1~S7 + 전달 H1 · H2)."""
    import yaml

    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    size = [float(v) for v in cfg["slot_mm"]]
    out = []
    for zone in ("storage", "handover"):
        for sid, s in (cfg.get(zone) or {}).items():
            c = [float(v) for v in s["center_mm"]]
            out.append({"id": str(sid), "zone": zone, "center_mm": [*c, 0.0], "size_mm": size})
    return out


def read_png(path: Path, gray16: bool = False) -> np.ndarray:
    """PNG → RGB uint8 (gray16=True 면 깊이용 uint16 그대로)."""
    from PIL import Image

    with Image.open(path) as im:
        if gray16:
            return np.asarray(im).astype(np.uint16)
        return np.asarray(im.convert("RGB"), np.uint8)


def top_camera_source(devices_path: Path = DEVICES_PATH) -> str | None:
    """devices.yaml 의 cameras.top → 'hp60c:<번호>' | 'usb:<번호>'. 정할 수 없으면 None."""
    import yaml

    cfg = yaml.safe_load(Path(devices_path).read_text(encoding="utf-8")) or {}
    want = str((cfg.get("cameras") or {}).get("top") or "none").strip()
    if want == "hp60c":
        return "hp60c:0"
    if want.startswith(("hp60c:", "usb:")):
        return want
    return None  # none · usb@위치 는 USB 번호를 찾아야 해서 --source 로 직접 받는다


def grab_frames(
    source: str,
    n: int,
    interval_s: float = 0.2,
    make_camera: Callable | None = None,
    timeout_s: float | None = None,
) -> tuple[list[tuple[np.ndarray, np.ndarray | None]], str | None]:
    """카메라에서 서로 다른 새 화면 n 장 → ([(rgb, depth)], 실패 이유).

    프레임 순번(frame_seq)을 주는 카메라(HP60C)는 순번이 바뀐 화면만 새 화면으로 센다.
    연결할 때 이미 있던 화면(initial_seq)이나 같은 순번을 다시 읽은 것(bridge 가 멈춤)은
    세지 않는다. 시간 안에 n 장이 안 오면 받은 만큼만 돌려준다 (0 장이면 이유).
    """
    try:
        if make_camera is None:
            from app.hw.hub import make_camera
        cam = make_camera(source)
        status = cam.open()
        if status != "연결됨":
            return [], f"카메라 {source} 열기 실패: {getattr(cam, 'error', '') or status}"
    except Exception as e:  # 카메라 · 라이브러리 문제로 죽지 않는다
        return [], f"카메라 {source} 열기 실패: {type(e).__name__}: {e}"
    frames: list[tuple[np.ndarray, np.ndarray | None]] = []
    last_seq = getattr(cam, "initial_seq", None)  # 이 순번의 화면은 새 것으로 치지 않는다
    stale = 0
    try:
        wait = timeout_s if timeout_s is not None else 3.0 + n * (interval_s + 1.0)
        deadline = time.monotonic() + wait
        while len(frames) < n and time.monotonic() < deadline:
            rgb, depth = cam.read()
            if rgb is None:
                time.sleep(0.05)
                continue
            seq = getattr(cam, "frame_seq", None)
            if seq is not None and seq == last_seq:  # 같은 화면을 또 읽음
                stale += 1
                time.sleep(0.05)
                continue
            last_seq = seq if seq is not None else last_seq
            frames.append((rgb, depth))
            time.sleep(interval_s)
    finally:
        cam.close()
    if not frames:
        why = "새 화면이 오지 않음 (bridge 가 멈췄을 수 있음)" if stale else "화면이 오지 않음"
        return [], f"카메라 {source} 에서 {why}"
    return frames, None


# ---------------- 한 번 돌리기 ----------------
@dataclass
class Report:
    """한 번 돌린 결과 (화면 출력 · 겹침 그림 · 실험 기록 초안이 같이 쓴다)."""

    command: str = ""
    source: str = ""
    n_frames: int = 0  # 처리한 횟수
    distinct_frames: int = 0  # 그중 서로 다른 사진 (같은 사진 반복은 한 장)
    requested_frames: int = 0  # --frames 로 요청한 장수
    warnings: list[str] = field(default_factory=list)  # 입력 조합 경고 (깊이 등)
    truth_error: str | None = None  # --truth 를 줬는데 비교에 실패한 이유
    result: vw.VisionResult | None = None
    valid_frames: int = 0
    frame_lines: list[str] = field(default_factory=list)
    seconds: list[float] = field(default_factory=list)  # 사진 한 장 처리 시간 (실측)
    stop_reason: str | None = None
    detections: list = field(default_factory=list)  # 마지막 사진의 (조각 ID, 점수, 마스크)
    cam: object = None
    image_path: Path | None = None
    truth_rows: list[dict] = field(default_factory=list)
    truth_summary: dict = field(default_factory=dict)
    model_path: str = UNKNOWN
    device: str = UNKNOWN
    calib_note: str = UNKNOWN


def run_check(
    frames: Sequence[tuple[np.ndarray, np.ndarray | None]],
    *,
    slots: list[dict],
    segment: vw.Segmenter | None = None,
    H=None,
    image_size: tuple[int, int] | None = None,
    empty_depth_mm: np.ndarray | None = None,
    depth_override: np.ndarray | None = None,
) -> Report:
    """사진 여러 장을 한 SlotFilter 로 차례로 처리한다 (연속 프레임 3프레임 규칙까지 본다)."""
    rep = Report(n_frames=len(frames), requested_frames=len(frames))
    rep.distinct_frames = len({hash(np.ascontiguousarray(f[0]).tobytes()) for f in frames})
    seg = segment
    if seg is None:
        try:
            seg = vw.default_segmenter()
        except Exception as e:
            rep.stop_reason = f"소마 분할 모델을 못 씀: {type(e).__name__}: {e}"
            return rep
    if H is None:
        rep.stop_reason = "위 카메라 보정(H)이 없어 좌표를 못 구함"
        return rep

    def capture(rgb):
        dets = seg(rgb)
        rep.detections = list(dets)
        return dets

    sf = vw.SlotFilter()
    for i, (rgb, depth) in enumerate(frames, 1):
        t0 = time.perf_counter()
        r = vw.build_world_state(
            rgb,
            H=H,
            slots=slots,
            image_size=image_size,
            segment=capture,
            depth_mm=depth_override if depth_override is not None else depth,
            empty_depth_mm=empty_depth_mm,
            slot_filter=sf,
        )
        rep.seconds.append(time.perf_counter() - t0)
        rep.result = r
        rep.valid_frames += bool(r.world["valid"])
        pending = [n for n in r.notes if "바뀌는 중" in n]
        rep.frame_lines.append(
            f"처리 {i}/{len(frames)}: 조각 {len(r.world['objects'])}개, "
            f"valid={r.world['valid']}" + (f" ({pending[0]})" if pending else "")
        )
    w = rep.result.world
    rep.cam, _ = vw._camera(H, (frames[-1][0].shape[1], frames[-1][0].shape[0]))
    if any(n.startswith("조각 분할 실패") for n in rep.result.notes):
        rep.stop_reason = next(n for n in rep.result.notes if n.startswith("조각 분할 실패"))
    elif not w["valid"] and rep.cam is None:
        rep.stop_reason = "; ".join(rep.result.notes) or "카메라 보정을 못 씀"
    return rep


# ---------------- 표 · 지도 ----------------
def format_objects(world: dict) -> str:
    rows = [("id", "cls", "conf", "x_mm", "y_mm", "z_mm", "yaw_deg", "slot")]
    for o in world["objects"]:
        x, y, z = o["pose_mm"]
        yaw = "모름" if o["yaw_deg"] is None else f"{o['yaw_deg']:.1f}"
        rows.append(
            (o["id"], o["cls"], f"{o['confidence']:.2f}", f"{x:.1f}", f"{y:.1f}", f"{z:.1f}",
             yaw, o["slot_id"] or "-")
        )  # fmt: skip
    if len(rows) == 1:
        return "(조각 없음)"
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)) for r in rows)


def format_slot_map(world: dict) -> str:
    """칸 지도: 사용자 자리에서 본 매트 (x 오른쪽, y 로봇 쪽이 위). 칸마다 들어 있는 조각 ID."""
    slots = world["slots"]
    cols = sorted({round(s["center_mm"][0]) for s in slots.values()})
    rows = sorted({round(s["center_mm"][1]) for s in slots.values()}, reverse=True)
    cell = {(round(s["center_mm"][0]), round(s["center_mm"][1])): s for s in slots.values()}
    lines = []
    for y in rows:
        parts = []
        for x in cols:
            s = cell.get((x, y))
            parts.append("" if s is None else f"{s['id']}={s['occupied_by'] or '비어 있음'}")
        if any(parts):
            lines.append(f"y={y:>4}  " + " | ".join(p for p in parts if p))
    return "\n".join(lines)


def format_validity(rep: Report) -> str:
    w = rep.result.world
    lines = [f"valid = {w['valid']}  (처리 {rep.n_frames}회 중 valid {rep.valid_frames}회)"]
    if rep.distinct_frames < rep.n_frames:
        lines.append(
            f"주의: 서로 다른 사진은 {rep.distinct_frames}장뿐 (같은 사진 반복) "
            "→ 연속 프레임을 실측한 것이 아니다"
        )
    if not w["valid"]:
        lines += [f"  - {n}" for n in rep.result.notes] or ["  - 이유 기록 없음"]
    elif rep.result.notes:
        lines.append("참고:")
        lines += [f"  - {n}" for n in rep.result.notes]
    return "\n".join(lines)


# ---------------- 정답 비교 ----------------
def load_truth(path: Path) -> dict[str, dict]:
    """정답 yaml → {조각 id: {x, y, yaw_deg?, slot?, yaw_period_deg?}}."""
    import yaml

    d = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    pieces = d.get("pieces")
    if not isinstance(pieces, dict) or not pieces:
        raise ValueError(
            "정답 파일에 pieces: 가 없거나 비어 있음 (samples/world_truth_example.yaml 참고)"
        )
    return {str(k): dict(v or {}) for k, v in pieces.items()}


def angle_diff(a: float, b: float, period: float = 360.0) -> float:
    """두 각도 차 (도, 부호 없음). period 가 90 이면 90° 돌려 같은 모양은 같다고 본다."""
    d = (a - b) % period
    return min(d, period - d)


def compare_truth(world: dict, truth: dict[str, dict]) -> tuple[list[dict], dict]:
    """World State 와 사람이 잰 값 → (조각별 오차 행, 요약).

    위치 오차는 x · y 거리 (mm), 각도 오차는 yaw_deg 차 (도). 정답에 없는 항목은 비교하지 않는다.
    """
    objs = {o["id"]: o for o in world["objects"]}
    rows: list[dict] = []
    for tid, t in truth.items():
        o = objs.get(tid)
        row: dict = {"id": tid, "found": o is not None}
        if o is not None:
            if "x" in t and "y" in t:
                dx, dy = o["pose_mm"][0] - float(t["x"]), o["pose_mm"][1] - float(t["y"])
                row.update(dx=dx, dy=dy, pos_err=math.hypot(dx, dy))
            if t.get("yaw_deg") is not None:
                if o["yaw_deg"] is None:
                    row["yaw_err"] = None  # 비전이 각도를 모른다고 함
                else:
                    period = float(t.get("yaw_period_deg") or 360.0)
                    row["yaw_err"] = angle_diff(o["yaw_deg"], float(t["yaw_deg"]), period)
            if "slot" in t:
                want = t["slot"] or None
                # 이번 사진에서 조각 위치가 속한 칸. 확정 칸(slot_id)과 다르면 3프레임 규칙이 아직
                # 못 채운 것이라 칸 비교 점수에서 뺀다 (위치 · 각도 진단값은 그대로).
                now = next(
                    (sid for sid, sl in world["slots"].items() if vw.in_slot(o["pose_mm"], sl)),
                    None,
                )
                if now != o["slot_id"]:
                    row.update(slot_truth=want, slot_got=o["slot_id"], slot_pending=True)
                else:
                    row.update(slot_truth=want, slot_got=o["slot_id"], slot_ok=now == want)
        rows.append(row)
    extra = sorted(set(objs) - set(truth))
    pos = [r["pos_err"] for r in rows if "pos_err" in r]
    yaw = [r["yaw_err"] for r in rows if r.get("yaw_err") is not None]
    slots = [r["slot_ok"] for r in rows if "slot_ok" in r]
    summary = {
        "truth_count": len(truth),
        "found": sum(r["found"] for r in rows),
        "missing": [r["id"] for r in rows if not r["found"]],
        "extra": extra,
        "pos_median": statistics.median(pos) if pos else None,
        "pos_max": max(pos) if pos else None,
        "yaw_median": statistics.median(yaw) if yaw else None,
        "yaw_max": max(yaw) if yaw else None,
        "yaw_unknown": [r["id"] for r in rows if "yaw_err" in r and r["yaw_err"] is None],
        "slot_ok": sum(slots),
        "slot_total": len(slots),
        "slot_pending": sum(bool(r.get("slot_pending")) for r in rows),
    }
    return rows, summary


def _f(v, unit: str = "") -> str:
    return "-" if v is None else f"{v:.1f}{unit}"


def format_truth(rows: list[dict], s: dict) -> str:
    head = ("id", "찾음", "dx_mm", "dy_mm", "위치오차_mm", "각도오차_deg", "칸(정답→결과)")
    table = [head]
    for r in rows:
        if not r["found"]:
            table.append((r["id"], "못 찾음", "-", "-", "-", "-", "-"))
            continue
        yaw = "모름" if "yaw_err" in r and r["yaw_err"] is None else _f(r.get("yaw_err"))
        slot = "-"
        if r.get("slot_pending"):
            slot = f"{r['slot_truth'] or '-'}→미확정 (3프레임 규칙 대기, 점수 제외)"
        elif "slot_ok" in r:
            slot = f"{r['slot_truth'] or '-'}→{r['slot_got'] or '-'} " + (
                "일치" if r["slot_ok"] else "다름"
            )
        table.append((r["id"], "예", _f(r.get("dx")), _f(r.get("dy")), _f(r.get("pos_err")), yaw, slot))  # fmt: skip
    widths = [max(len(str(r[i])) for r in table) for i in range(len(head))]
    lines = ["  ".join(str(c).ljust(w) for c, w in zip(r, widths, strict=True)) for r in table]
    lines.append(
        f"위치 오차: 중간값 {_f(s['pos_median'], ' mm')} · 최대 {_f(s['pos_max'], ' mm')}"
        f" / 각도 오차: 중간값 {_f(s['yaw_median'], '°')} · 최대 {_f(s['yaw_max'], '°')}"
        f" / 칸 일치 {s['slot_ok']}/{s['slot_total']}"
        + (f" (미확정 {s['slot_pending']}개 제외)" if s["slot_pending"] else "")
        + f" / 찾음 {s['found']}/{s['truth_count']}"
    )
    if s["missing"]:
        lines.append(f"정답에 있는데 못 찾은 조각: {', '.join(s['missing'])}")
    if s["extra"]:
        lines.append(f"정답에 없는데 찾은 조각: {', '.join(s['extra'])}")
    if s["yaw_unknown"]:
        lines.append(f"각도를 모른다고 한 조각: {', '.join(s['yaw_unknown'])}")
    return "\n".join(lines)


# ---------------- 겹쳐 그리기 ----------------
def draw_overlay(rgb: np.ndarray, rep: Report, slots: list[dict]) -> np.ndarray:
    """사진 위에 칸 상자 · 조각 가운데 · 방향 화살표 · 마스크를 그린다. BGR 로 돌려준다."""
    import cv2

    img = np.ascontiguousarray(rgb[:, :, ::-1])
    cam, w = rep.cam, rep.result.world
    kept = {o["id"] for o in w["objects"]}
    for raw_id, _score, mask in rep.detections:  # 마스크: 쓴 것 초록 · 뺀 것 회색
        m = np.asarray(mask, bool)
        if m.shape == img.shape[:2]:
            color = (0, 200, 0) if raw_id in kept or _renamed(raw_id, kept) else (140, 140, 140)
            img[m] = (0.6 * img[m] + 0.4 * np.array(color)).astype(np.uint8)
    if cam is None:
        return img
    for s in w["slots"].values():  # 칸 상자 (World State 의 칸: 가운데는 늘 (x, y, z))
        cx, cy = s["center_mm"][:2]
        hx, hy = s["size_mm"][0] / 2, s["size_mm"][1] / 2
        quad = np.array(
            [
                [cx - hx, cy - hy, 0],
                [cx + hx, cy - hy, 0],
                [cx + hx, cy + hy, 0],
                [cx - hx, cy + hy, 0],
            ]
        )
        pts = cam.project(quad).round().astype(np.int32)
        full = s["occupied_by"]
        cv2.polylines(img, [pts], True, (0, 140, 255) if full else (200, 200, 200), 2)
        cv2.putText(
            img, s["id"], tuple(pts[0] + [3, -4]), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 140, 255), 1
        )
    for o in w["objects"]:  # 조각 가운데 · 방향
        x, y, z = o["pose_mm"]
        c = cam.project(np.array([[x, y, z]]))[0]
        cv2.circle(img, (round(c[0]), round(c[1])), 5, (0, 0, 255), -1)
        if o["yaw_deg"] is not None:
            a = math.radians(o["yaw_deg"])
            e = cam.project(np.array([[x + 35 * math.cos(a), y + 35 * math.sin(a), z]]))[0]
            cv2.arrowedLine(
                img, (round(c[0]), round(c[1])), (round(e[0]), round(e[1])), (0, 0, 255), 2
            )
        cv2.putText(img, f"{o['id']} {o['slot_id'] or ''}", (round(c[0]) + 6, round(c[1]) - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 0), 1)  # fmt: skip
    cv2.putText(img, f"valid={w['valid']}", (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0) if w["valid"] else (0, 0, 255), 2)  # fmt: skip
    return img


def _renamed(raw_id: str, kept: set[str]) -> bool:
    """모델이 준 이름('soma_z_0')이 ID 를 다시 붙인 뒤에도 같은 종류로 남아 있나."""
    cls = vw._cls(raw_id)
    return any(k.rsplit("_", 1)[0] == cls for k in kept)


def save_overlay(
    rgb: np.ndarray, rep: Report, slots: list[dict], out_dir: Path = OUT_DIR
) -> Path | None:
    """겹쳐 그린 PNG 저장. 못 하면 None (이유는 출력)."""
    try:
        import cv2

        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"check_{dt.datetime.now():%Y%m%d_%H%M%S}.png"
        if not cv2.imwrite(str(path), draw_overlay(rgb, rep, slots)):
            raise OSError("imwrite 실패")
        return path
    except Exception as e:
        print(f"겹침 그림 저장 못 함: {type(e).__name__}: {e}")
        return None


# ---------------- 실험 기록 초안 ----------------
def _fmt(v, nd: int = 1) -> str:
    return UNKNOWN if v is None else f"{v:.{nd}f}"


def draft_body(rep: Report, today: dt.date, fresh: bool) -> str:
    """실험 기록 초안 본문. 실제 실행한 명령 · 출력 숫자만 쓰고 모르는 칸은 (확인 필요)."""
    w = rep.result.world if rep.result else None
    s = rep.truth_summary
    avg = statistics.mean(rep.seconds) if rep.seconds else None
    lines: list[str] = []
    if fresh:
        lines += [
            "# 실험 기록: 위 카메라 사진 → World State 첫 실제 사진 시험",
            "",
            f"결론: {UNKNOWN}",
            "",
            f"- 결과: {UNKNOWN}",
            f"- 날짜: {today.isoformat()}",
            f"- 작성자: {UNKNOWN} (초안: Claude)",
            "- 관련 Issue: #14",
            "",
            "## 1. 무엇을 알고 싶었나",
            "app/vision/world_state.py 가 실제 위 카메라 사진에서 조각 위치 · 각도 · 칸을 맞게 뽑는지.",
            f"통과 기준: {UNKNOWN}",
            "",
            "## 2. 결과",
        ]
    else:
        lines += ["", f"## {today.isoformat()} 추가 실행", ""]
    lines += [
        "| 조건 | 시도 | valid | 사진 한 장 평균 시간 | 기준 |",
        "|---|---|---|---|---|",
        f"| {rep.source or UNKNOWN} | 처리 {rep.n_frames}회 (서로 다른 사진 {rep.distinct_frames}장"
        f"{f', 요청 {rep.requested_frames}장' if rep.requested_frames != rep.n_frames else ''}) | "
        f"valid {rep.valid_frames}회 | "
        f"{_fmt(avg, 2) + '초' if avg is not None else UNKNOWN} | {UNKNOWN} |",
        "",
    ]
    if rep.stop_reason:
        lines += [f"- 못 돌린 이유: {rep.stop_reason}"]
    if w is not None:
        lines += [f"- 마지막 사진: 조각 {len(w['objects'])}개, valid={w['valid']}"]
        if not w["valid"]:
            lines += [f"  - valid=False 이유: {n}" for n in rep.result.notes] or [
                "  - 이유 기록 없음"
            ]
    if s:
        lines += [
            f"- 정답과 비교 (조각 {s['truth_count']}개 중 {s['found']}개 찾음): "
            f"위치 오차 중간값 {_fmt(s['pos_median'])} mm · 최대 {_fmt(s['pos_max'])} mm, "
            f"각도 오차 중간값 {_fmt(s['yaw_median'])}° · 최대 {_fmt(s['yaw_max'])}°, "
            f"칸 일치 {s['slot_ok']}/{s['slot_total']}"
            + (f" (미확정 {s['slot_pending']}개 제외)" if s["slot_pending"] else ""),
        ]
    elif rep.truth_error:
        lines += [
            f"- 정답과 비교: 실패 (--truth 를 줬지만 비교하지 못함): {rep.truth_error}",
            f"  위치 · 각도 오차는 {UNKNOWN}",
        ]
    else:
        lines += [f"- 정답과 비교: 안 함 (--truth 없이 실행). 위치 · 각도 오차는 {UNKNOWN}"]
    lines += [f"- 입력 주의: {x}" for x in rep.warnings]
    lines += [f"- 겹침 그림: {rep.image_path or UNKNOWN}", f"- 사진·영상: {UNKNOWN}", ""]
    if fresh:
        lines += [
            "## 3. 잘 안 된 것과 원인",
            f"- {UNKNOWN}",
            "",
            "## 4. 다음 할 일",
            f"- {UNKNOWN}",
            "",
            "---",
            "",
            "## 부록",
            "",
            "### 환경",
            "| 항목 | 값 |",
            "|---|---|",
            f"| 장치 | {UNKNOWN} |",
            f"| OS | {platform.platform()} |",
            f"| 주요 버전 | python {platform.python_version()}, numpy {np.__version__} |",
            f"| 모델 | {rep.model_path} (추론 장치 {rep.device}) |",
            f"| 하드웨어 상태 | {UNKNOWN} (조명 · 카메라 위치 · 조각 놓은 자리) |",
            f"| 위 카메라 보정 | {rep.calib_note} |",
            "",
        ]
    lines += [
        "### 방법" if fresh else "#### 방법",
        "",
        "```powershell",
        rep.command or UNKNOWN,
        "```",
        "",
        "### 에러 원문과 자세한 숫자" if fresh else "#### 자세한 숫자",
        "",
        "```text",
    ]
    if w is not None:
        lines += [format_objects(w), "", format_slot_map(w), "", *rep.frame_lines]
    if rep.truth_rows:
        lines += ["", format_truth(rep.truth_rows, s)]
    lines += ["```", ""]
    return "\n".join(lines)


def write_draft(rep: Report, today: dt.date | None = None, record_dir: Path | None = None) -> Path:
    """초안을 만든다. 같은 이름 파일이 이미 있으면 날짜 절로 덧붙인다 (기존 내용은 안 고침)."""
    today = today or dt.date.today()
    record_dir = record_dir or RECORD_DIR  # 호출할 때의 값 (테스트가 바꿀 수 있게)
    path = record_dir / RECORD_NAME
    record_dir.mkdir(parents=True, exist_ok=True)
    if path.exists():
        old = path.read_text(encoding="utf-8")
        path.write_text(
            old.rstrip("\n") + "\n" + draft_body(rep, today, fresh=False), encoding="utf-8"
        )
    else:
        path.write_text(draft_body(rep, today, fresh=True), encoding="utf-8")
    return path


# ---------------- 실행 ----------------
def _config_info() -> tuple[str, str]:
    try:
        import yaml

        cfg = yaml.safe_load(DEVICES_PATH.read_text(encoding="utf-8")) or {}
        return str((cfg.get("models") or {}).get("soma_seg", UNKNOWN)), str(
            (cfg.get("inference") or {}).get("soma_seg", "CPU")
        )
    except Exception:
        return UNKNOWN, UNKNOWN


def depth_warnings(has_depth: bool, has_empty: bool) -> list[str]:
    """깊이 입력 조합이 높이로 자세 고르기에 못 쓰이면 이유 (없으면 빈 목록)."""
    if has_empty and not has_depth:
        return ["--empty-depth 를 줬지만 이번 사진에 깊이가 없어 높이로 자세를 고르지 않았다"]
    if has_depth and not has_empty:
        return ["깊이는 있지만 --empty-depth(빈 매트 깊이)가 없어 높이로 자세를 고르지 않았다"]
    return []


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="위 카메라 사진 → World State 정확도 확인 (로봇은 안 움직임)"
    )
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--camera", action="store_true", help="devices.yaml 의 위 카메라에서 읽기")
    src.add_argument("--image", type=Path, help="저장된 위 카메라 사진 (PNG)")
    ap.add_argument(
        "--source", help="카메라 연결을 직접 지정: hp60c:0 | usb:<번호> (--camera 와 함께)"
    )
    ap.add_argument(
        "--depth", type=Path, help="--image 와 함께: 사진과 같은 크기의 깊이 PNG (16비트, mm)"
    )
    ap.add_argument(
        "--empty-depth",
        type=Path,
        help="빈 매트의 깊이 PNG (높이로 자세를 고를 때. --camera 는 카메라의 깊이와 같이 쓴다)",
    )
    ap.add_argument("--frames", type=int, default=1, help="연속 사진 장수 (3프레임 규칙 확인용)")
    ap.add_argument(
        "--truth", type=Path, help="사람이 잰 값 yaml (samples/world_truth_example.yaml)"
    )
    ap.add_argument(
        "--record-draft", action="store_true", help=f"docs/records/experiments/{RECORD_NAME} 초안"
    )
    ap.add_argument("--no-overlay", action="store_true", help="겹침 그림을 저장하지 않음")
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.camera and args.depth:  # 카메라 모드는 카메라가 주는 깊이를 쓴다 (조용히 무시하지 않음)
        ap.error("--depth 는 --image 와 함께만 쓴다 (--camera 는 카메라의 깊이를 쓴다)")
    rep = Report(
        command="python spikes/check_world_state.py "
        + " ".join(argv if argv is not None else sys.argv[1:])
    )
    rep.model_path, rep.device = _config_info()

    def stop(reason: str) -> int:
        print(f"못 돌림: {reason}")
        rep.stop_reason = reason
        if args.record_draft:
            _draft(rep, args)
        return EXIT_NO_RUN

    slots = load_slots()
    n = max(1, args.frames)
    # 1. 사진
    try:
        if args.camera:
            source = args.source or top_camera_source()
            if not source:
                return stop(
                    "devices.yaml 의 cameras.top 이 none 이거나 usb@위치 라 번호를 모름 → --source hp60c:0"
                )
            rep.source = f"위 카메라 {source}"
            frames, bad = grab_frames(source, n)
            if bad:
                return stop(bad)
            if len(frames) < n:
                print(f"주의: 새 화면 {n}장을 요청했지만 {len(frames)}장만 받았다")
        else:
            rep.source = f"저장된 사진 {args.image}"
            rgb = read_png(args.image)
            depth = read_png(args.depth, gray16=True) if args.depth else None
            frames = [(rgb, depth)] * n  # 같은 사진 반복 (서로 다른 사진 수는 따로 센다)
        empty = read_png(args.empty_depth, gray16=True) if args.empty_depth else None
    except Exception as e:
        return stop(f"사진 · 깊이 읽기 실패: {type(e).__name__}: {e}")
    # 2. 보정
    H, size, calib_note = vw.load_top_h()
    rep.calib_note = calib_note
    if H is None:
        return stop(calib_note)
    print(calib_note)
    # 3. World State
    done = run_check(frames, slots=slots, H=H, image_size=size, empty_depth_mm=empty)
    done.requested_frames = n
    done.warnings = depth_warnings(frames[-1][1] is not None, empty is not None)
    done.command, done.source = rep.command, rep.source
    done.model_path, done.device, done.calib_note = rep.model_path, rep.device, calib_note
    rep = done
    if rep.stop_reason and rep.result is None:
        return stop(rep.stop_reason)
    w = rep.result.world
    print("\n".join(rep.frame_lines))
    for x in rep.warnings:
        print(f"주의: {x}")
    print("\n[조각]\n" + format_objects(w))
    print("\n[칸 지도]\n" + format_slot_map(w))
    print("\n[valid]\n" + format_validity(rep))
    if rep.seconds:
        print(
            f"\n사진 한 장 처리 평균 {statistics.mean(rep.seconds):.2f}초 (최대 {max(rep.seconds):.2f}초)"
        )
    if args.truth:
        try:
            rep.truth_rows, rep.truth_summary = compare_truth(w, load_truth(args.truth))
            print("\n[정답과 비교]\n" + format_truth(rep.truth_rows, rep.truth_summary))
        except Exception as e:
            rep.truth_error = f"{type(e).__name__}: {e}"
            print(f"\n정답 비교 못 함: {rep.truth_error}")
    if not args.no_overlay:
        rep.image_path = save_overlay(frames[-1][0], rep, slots)
        if rep.image_path:
            print(f"\n겹침 그림: {rep.image_path}")
    if rep.stop_reason:
        print(f"\n못 돌린 이유: {rep.stop_reason}")
    if args.record_draft:
        _draft(rep, args)
    if rep.stop_reason:
        return EXIT_NO_RUN
    return EXIT_TRUTH_FAIL if rep.truth_error else 0


def _draft(rep: Report, args) -> None:
    try:  # 못 돌린 경우(rep.result 없음)도 이유만 담은 초안을 남긴다
        path = write_draft(rep)
        print(f"기록 초안: {path}\n기록 초안을 만들었어요. 숫자와 결론을 확인해 주세요")
    except OSError as e:
        print(f"기록 초안 저장 못 함: {e}")


if __name__ == "__main__":
    sys.exit(main())
