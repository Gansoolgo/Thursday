"""카메라-로봇팔 좌표 보정 도구 (#9). 사람이 실행한다 — AI 는 실행하지 않는다.

팔을 움직이는 명령은 없다. 관절 각도를 읽기만 하고, 토크는 사람이 키로 끄고 켠다.

순서 (팔로워 1 먼저)
1. 카메라 보정이 최신인지 확인: python spikes/calibration.py health  (틀어졌으면 calibrate)
2. 검증 종이(마커 10~15, 20~25)를 팔이 닿는 곳에 평평하게 놓는다.
3. 점 모으기 (위 0번 + 측면 1번, 마커 위치는 두 카메라 평균 · 차이 크면 위 카메라만):
       python spikes/robot_calib.py collect --arm follower_1 --cams 0,1 --box-mm 50
   - m          : 팔을 치운 채 마커 위치 찍기 (카메라 → 작업대 좌표)
   - t          : 토크 끄기(3초 안에 두 번, 팔을 손으로 받칠 것) · 켜기(한 번, 그 자리 유지)
   - 스페이스   : 그리퍼를 닫고 끝을 "지금 마커" 중심에 댄 채 누름 → 관절 각도 저장
   - n          : 지금 마커 건너뛰기 (팔이 안 닿음)
   - b          : 그리퍼 끝을 높이 잰 상자 윗면에 대고 누름 (높이만 아는 점)
   - z          : 그리퍼 끝을 매트 아무 곳에 대고 누름 (높이 0)
   - u          : 마지막 점 지우기
   - q / Esc    : 저장하고 끝 (토크는 그대로 둠 → 끄기 전에 팔을 받칠 것)
4. 맞추기:  python spikes/robot_calib.py fit logs/robot_calib/<파일>.json --holdout 2 --save
5. 확인:    python spikes/robot_calib.py check --arm follower_1 --cams 0,1
   그리퍼 끝 위치(보정값으로 계산)를 화면에 점으로 그림. 마커 중심에 대고 스페이스 → 오차 기록.

점 파일: logs/robot_calib/ (git 제외). 보정값: config/robot_calibration.yaml (git).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vision import robot_calib as rc  # noqa: E402

LOG_DIR = ROOT / "logs" / "robot_calib"
DEVICES_YAML = ROOT / "config" / "devices.yaml"
DEFAULT_IDS = "10-15,20-25"  # 검증 종이 마커 (spikes/calibration.py VERIFY_SHEETS)
CONFIRM_S = 3.0  # 토크 끄기 두 번 누르기 시간
READS = 5  # 한 점에서 관절을 몇 번 읽어 평균낼지
TORQUE_TEXT = {True: "켜짐", False: "꺼짐"}
# 두 카메라가 잰 마커 위치 차이가 이보다 크면 평균하지 않고 위 카메라 값만 쓴다.
# 측면 카메라 확인 점 오차가 11/30 평균 9.7mm 였음 → 10mm.
MAX_CAM_DIFF_MM = 10.0


# ---------------- 장치 없이 도는 부분 (테스트) ----------------
def parse_ids(text: str) -> list[int]:
    """ "10-15,20-25" → [10, ..., 15, 20, ..., 25]."""
    out: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = (int(v) for v in part.split("-"))
            out.extend(range(a, b + 1))
        else:
            out.append(int(part))
    return out


def mean_joints(reads: list[list[float] | None]) -> tuple[float, ...] | None:
    """여러 번 읽은 관절값(6개, 그리퍼 포함)의 평균 → 관절 5개. 못 읽은 것은 뺌."""
    ok = [r[:5] for r in reads if r is not None]
    if not ok:
        return None
    return tuple(round(float(v), 2) for v in np.mean(np.array(ok, float), axis=0))


def pick_holdout(points: list[rc.TouchPoint], n: int) -> list[rc.TouchPoint]:
    """xyz 점 가운데 n 개를 고르게 골라 확인용(holdout)으로 표시한 새 목록."""
    xyz = [i for i, p in enumerate(points) if p.kind == "xyz"]
    chosen = set()
    if n > 0 and xyz:
        step = len(xyz) / n
        chosen = {xyz[int(step * k + step / 2)] for k in range(min(n, len(xyz)))}
    return [
        rc.TouchPoint(p.q_deg, p.target_mm, p.kind, p.label, i in chosen)
        for i, p in enumerate(points)
    ]


@dataclass
class Session:
    """점 모으기 상태: 마커 위치 · 지금 마커 · 모은 점."""

    arm_id: str
    box_mm: float | None = None
    targets: dict[int, tuple[float, float]] = field(default_factory=dict)
    order: list[int] = field(default_factory=list)
    done: set[int] = field(default_factory=set)
    skipped: set[int] = field(default_factory=set)
    points: list[rc.TouchPoint] = field(default_factory=list)

    def set_targets(self, table_xy: dict[int, tuple[float, float]], ids: list[int]) -> None:
        self.targets = {i: tuple(map(float, table_xy[i])) for i in ids if i in table_xy}
        self.order = [i for i in ids if i in self.targets]

    def current(self) -> int | None:
        for i in self.order:
            if i not in self.done and i not in self.skipped:
                return i
        return None

    def skip(self) -> int | None:
        c = self.current()
        if c is not None:
            self.skipped.add(c)
        return self.current()

    def record_marker(self, q: tuple[float, ...]) -> rc.TouchPoint | None:
        c = self.current()
        if c is None:
            return None
        x, y = self.targets[c]
        p = rc.TouchPoint(q, (x, y, 0.0), "xyz", f"m{c}")
        self.points.append(p)
        self.done.add(c)
        return p

    def record_height(self, q: tuple[float, ...], box: bool) -> rc.TouchPoint | None:
        if box and self.box_mm is None:
            return None
        z = float(self.box_mm) if box else 0.0
        n = sum(1 for p in self.points if p.kind == "z")
        p = rc.TouchPoint(q, (0.0, 0.0, z), "z", f"{'box' if box else 'mat'}{n}")
        self.points.append(p)
        return p

    def undo(self) -> rc.TouchPoint | None:
        if not self.points:
            return None
        p = self.points.pop()
        if p.label.startswith("m") and p.label[1:].isdigit():
            self.done.discard(int(p.label[1:]))
        return p

    def to_json(self, meta: dict | None = None) -> dict:
        return {
            "arm_id": self.arm_id,
            "box_mm": self.box_mm,
            "targets": {str(k): list(v) for k, v in self.targets.items()},
            "points": [p.to_dict() for p in self.points],
            **(meta or {}),
        }


def combine_cams(
    per_cam: dict[int, dict[int, tuple[float, float]]],
    main_cam: int,
    max_diff_mm: float = MAX_CAM_DIFF_MM,
) -> tuple[dict[int, tuple[float, float]], list[dict]]:
    """카메라마다 잰 마커 작업대 좌표 → 마커마다 하나.

    두 대 모두 봤고 차이가 max_diff_mm 이하 → 평균 ("mean")
    차이가 크면 → main_cam(위 카메라) 값 ("main_only"), 한 대만 봤으면 그 값 ("single").
    rows: 마커마다 어떻게 정했는지와 카메라 차이 (기록용).
    """
    ids = sorted({i for m in per_cam.values() for i in m})
    targets: dict[int, tuple[float, float]] = {}
    rows = []
    for i in ids:
        seen = {c: np.array(m[i], float) for c, m in per_cam.items() if i in m}
        diff = None
        if len(seen) >= 2:
            vals = list(seen.values())
            diff = float(max(np.linalg.norm(a - b) for a in vals for b in vals))
            if diff <= max_diff_mm:
                xy, use = np.mean(vals, axis=0), "mean"
            elif main_cam in seen:
                xy, use = seen[main_cam], "main_only"
            else:
                continue
        else:
            xy, use = next(iter(seen.values())), "single"
        targets[i] = (float(xy[0]), float(xy[1]))
        rows.append(
            {
                "id": i,
                "use": use,
                "diff_mm": None if diff is None else round(diff, 2),
                "cams": {str(c): [round(float(v), 2) for v in p] for c, p in seen.items()},
            }
        )
    return targets, rows


def load_points(path: Path) -> tuple[str, list[rc.TouchPoint], dict]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return d["arm_id"], [rc.TouchPoint.from_dict(p) for p in d["points"]], d


def fit_report(calib: rc.ArmCalibration, points: list[rc.TouchPoint], fk=None) -> str:
    """사람이 읽는 결과 표."""
    lines = [
        f"팔 {calib.arm_id}: 받침 x {calib.x_mm:.1f} · y {calib.y_mm:.1f} · z {calib.z_mm:.1f} mm, "
        f"방향 {calib.forward_deg:.2f}°",
        "관절 영점 보정(°): "
        + ", ".join(
            f"{n} {v:+.2f}" for n, v in zip(rc.JOINT_NAMES, calib.offsets_deg, strict=True)
        ),
    ]
    for name, title in (("fit", "맞춘 점"), ("holdout", "확인 점")):
        s = calib.stats.get(name)
        if not s:
            continue
        t = f"{title} {s['points']}개: "
        if "xy_mean_mm" in s:
            t += f"평면 평균 {s['xy_mean_mm']:.1f} · 최대 {s['xy_max_mm']:.1f} mm, "
        t += f"높이 평균 {s['z_mean_mm']:.1f} · 최대 {s['z_max_mm']:.1f} mm"
        lines.append(t)
    lines.append("점마다 (mm):")
    for e in rc.point_errors(calib, points, fk):
        tag = " [확인]" if e["holdout"] else ""
        xy = f"평면 {e['xy']:5.1f} " if "xy" in e else " " * 11
        lines.append(f"  {e['label']:>6}{tag:6} {xy}높이 {e['z']:+6.1f}")
    return "\n".join(lines)


# ---------------- 장치 (사람이 실행) ----------------
def _read_yaml(path: Path) -> dict:
    import yaml

    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def connect_arm(arm_id: str):
    """config/devices.yaml 에서 id 가 arm_id 인 팔로워를 시리얼로 찾아 연결 (토크 켜짐)."""
    from app.hw import robot as rb

    robots = _read_yaml(DEVICES_YAML).get("robots") or {}
    cfg = next((v for v in robots.values() if (v or {}).get("id") == arm_id), None)
    if cfg is None:
        sys.exit(f"config/devices.yaml robots 에 id {arm_id} 가 없습니다")
    arm = rb.SO101Arm(port="", role="follower", arm_id=arm_id)
    port = rb.pick_port(rb.find_ports(), cfg.get("port"), cfg.get("serial"))
    if not port:
        sys.exit(f"팔 포트를 못 찾았습니다 (시리얼 {cfg.get('serial')})")
    arm.port = port
    status = arm.connect()
    if not arm.ok:
        sys.exit(f"팔 연결: {status} {arm.error}")
    return arm


class Torque:
    """t 키: 켜져 있으면 3초 안에 두 번 → 끄기, 꺼져 있으면 한 번 → 그 자리에서 켜기."""

    def __init__(self, arm):
        self.arm, self.until = arm, 0.0

    def press(self) -> str:
        now = time.time()
        if self.arm.torque_on is False:
            self.arm.stop()  # 목표 = 지금 자리 → 켜도 튀지 않음
            ok = self.arm.torque(True)
            self.arm.release_stop()
            return "토크 켜짐 (그 자리 유지)" if ok else self.arm.error
        if now < self.until:
            self.until = 0.0
            return "토크 꺼짐 — 손으로 움직이세요" if self.arm.torque(False) else self.arm.error
        self.until = now + CONFIRM_S
        return f"팔이 떨어집니다! 손으로 받치고 {CONFIRM_S:.0f}초 안에 t 한 번 더"


def read_q(arm) -> tuple[float, ...] | None:
    reads = []
    for _ in range(READS):
        reads.append(arm.read_joints())
        time.sleep(0.02)
    return mean_joints(reads)


def _calib_tools():
    from spikes import calibration as cal

    return cal


CAM_FILE_KEY = {0: "front", 1: "side"}  # HP60C 번호 → 보정 파일 이름


def camera_h(cam: int, team: Path | None = None, local: Path | None = None):
    """카메라 보정 (H 3x3, 출처 글). 한방과 같게 이 PC 값(logs/hanbang/)이 있으면 그것, 없으면 팀 값(config/)."""
    from app.vision import table_calib as tc

    kw = {k: v for k, v in (("team", team), ("local", local)) if v is not None}
    c = tc.load(**kw)["cameras"].get(CAM_FILE_KEY[cam])
    if not c or "H" not in c:
        raise SystemExit(
            f"카메라 {cam} 보정값이 없습니다 (spikes/calibration.py calibrate --cam {cam})"
        )
    return np.array(c["H"], float), f"{c.get('source', '?')} {c.get('date', '')}".strip()


def _snapshot_markers(cal, src, cam: int, ids: list[int]) -> dict[int, tuple[float, float]]:
    det, _ = cal.average_detections(src, cal.DEFAULT_MARKERS["dictionary"], 10)
    h, _src = camera_h(cam)
    out = {}
    for i, c in det.items():
        if i in ids:
            x, y = cal.apply_h(h, [cal.marker_center(c)])[0]
            out[i] = (float(x), float(y))
    return out


def _snapshot_all(cal, srcs: dict, ids: list[int], max_diff_mm: float):
    per_cam = {cam: _snapshot_markers(cal, s, cam, ids) for cam, s in srcs.items()}
    targets, rows = combine_cams(per_cam, next(iter(srcs)), max_diff_mm)
    return targets, rows, per_cam


def cams_text(rows: list[dict]) -> str:
    diffs = [r["diff_mm"] for r in rows if r["diff_mm"] is not None]
    t = f"마커 {len(rows)}개"
    if diffs:
        t += f", 카메라 차이 평균 {np.mean(diffs):.1f} · 최대 {np.max(diffs):.1f} mm"
    bad = [r["id"] for r in rows if r["use"] == "main_only"]
    return t + (f", 차이 커서 위 카메라만: {bad}" if bad else "")


def _draw(bgr, lines: list[str], marks: dict, h, highlight=None, tip=None):
    import cv2

    out = bgr.copy()
    inv = np.linalg.inv(h)
    for i, (x, y) in marks.items():
        u, v = _cal_apply(inv, x, y)
        col = (0, 0, 255) if i == highlight else (0, 200, 0)
        cv2.circle(out, (u, v), 6 if i == highlight else 3, col, 2)
        cv2.putText(out, str(i), (u + 6, v - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1)
    if tip is not None:
        u, v = _cal_apply(inv, tip[0], tip[1])
        cv2.drawMarker(out, (u, v), (255, 0, 255), cv2.MARKER_CROSS, 18, 2)
    for k, t in enumerate(lines):
        cv2.putText(out, t, (8, 20 + 20 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3)
        cv2.putText(out, t, (8, 20 + 20 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
    return out


def _cal_apply(inv, x, y) -> tuple[int, int]:
    p = inv @ np.array([x, y, 1.0])
    return int(p[0] / p[2]), int(p[1] / p[2])


def _tip(calib, q):
    if calib is None or q is None:
        return None
    try:
        return calib.tcp_table(q)
    except RuntimeError:  # 순운동학 없음 (#126 병합 전)
        return None


def cmd_collect(args) -> None:
    import cv2

    cal = _calib_tools()
    ids = parse_ids(args.ids)
    cams = parse_ids(args.cams)
    srcs = {c: cal.Source(c, None) for c in cams}
    src, (h, _) = srcs[cams[0]], camera_h(cams[0])  # 화면은 첫 카메라(위)
    h_src = {c: camera_h(c)[1] for c in cams}
    print("카메라 보정:", ", ".join(f"{c}번 = {t}" for c, t in h_src.items()))
    cam_rows: list[dict] = []
    arm = connect_arm(args.arm)
    tq = Torque(arm)
    ses = Session(args.arm, args.box_mm)
    prev = rc.load(args.arm)  # 있으면 그리퍼 끝 위치를 화면에 그림
    msg = "m: 팔을 치운 채 마커 찍기"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out_path = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}.json"
    try:
        while True:
            rgb = src.read()
            if rgb is None:
                time.sleep(0.03)
                continue
            q = mean_joints([arm.read_joints()])
            cur = ses.current()
            n_xyz = sum(p.kind == "xyz" for p in ses.points)
            n_z = len(ses.points) - n_xyz
            lines = [
                f"{args.arm}  토크: {TORQUE_TEXT.get(arm.torque_on, '?')}"
                f"  점: 마커 {n_xyz} · 높이 {n_z}",
                f"지금 마커: {cur if cur is not None else '없음'}"
                + (f" ({ses.targets[cur][0]:.0f}, {ses.targets[cur][1]:.0f}) mm" if cur else ""),
                msg,
            ]
            view = _draw(rgb[:, :, ::-1], lines, ses.targets, h, cur, _tip(prev, q))
            cv2.imshow("robot_calib collect", view)
            k = cv2.waitKey(30) & 0xFF
            if k in (ord("q"), 27):
                break
            if k == ord("m"):
                found, cam_rows, _ = _snapshot_all(cal, srcs, ids, args.max_diff_mm)
                ses.set_targets(found, ids)
                msg = cams_text(cam_rows)
            elif k == ord("t"):
                msg = tq.press()
            elif k == ord(" "):
                qq = read_q(arm)
                p = ses.record_marker(qq) if qq else None
                msg = f"저장 {p.label} {qq}" if p else "저장 못 함 (마커 없음 또는 관절 못 읽음)"
            elif k in (ord("b"), ord("z")):
                qq = read_q(arm)
                p = ses.record_height(qq, box=k == ord("b")) if qq else None
                msg = f"저장 {p.label} 높이 {p.target_mm[2]:.0f}" if p else "저장 못 함 (--box-mm?)"
            elif k == ord("n"):
                msg = f"건너뜀 → 다음 {ses.skip()}"
            elif k == ord("u"):
                p = ses.undo()
                msg = f"지움 {p.label}" if p else "지울 점 없음"
            if ses.points:
                meta = {
                    "cams": cams,
                    "camera_calib": {str(c): t for c, t in h_src.items()},
                    "cam_markers": cam_rows,
                    "date": f"{datetime.now():%Y-%m-%d %H:%M}",
                }
                out_path.write_text(
                    json.dumps(ses.to_json(meta), ensure_ascii=False, indent=1), encoding="utf-8"
                )
    finally:
        cv2.destroyAllWindows()
        for s in srcs.values():
            s.close()
        arm.close()  # 토크는 그대로
    print(f"점 {len(ses.points)}개 저장: {out_path}" if ses.points else "저장한 점 없음")


def cmd_fit(args) -> None:
    arm_id, points, meta = load_points(Path(args.points))
    points = pick_holdout(points, args.holdout)
    joints = () if args.no_offsets else rc.DEFAULT_FIT_JOINTS
    calib = rc.fit(arm_id, points, fit_joints=joints)
    calib.stats["points_file"] = Path(args.points).name
    calib.stats["date"] = meta.get("date", "")
    print(fit_report(calib, points))
    if args.save:
        rc.save(calib)
        print(f"저장: {rc.CONFIG_PATH.relative_to(ROOT)} ({arm_id})")


def cmd_check(args) -> None:
    """보정값으로 계산한 그리퍼 끝을 화면에 그림. 마커 중심에 대고 스페이스 → 오차 기록."""
    import cv2

    cal = _calib_tools()
    calib = rc.load(args.arm)
    if calib is None:
        sys.exit(f"{args.arm} 보정값이 없습니다 (fit --save 먼저)")
    ids = parse_ids(args.ids)
    cams = parse_ids(args.cams)
    srcs = {c: cal.Source(c, None) for c in cams}
    src, (h, _) = srcs[cams[0]], camera_h(cams[0])
    arm = connect_arm(args.arm)
    tq = Torque(arm)
    marks: dict[int, tuple[float, float]] = {}
    rows: list[dict] = []
    msg = "m: 팔을 치운 채 마커 찍기 → 끝을 마커 중심에 대고 스페이스"
    try:
        while True:
            rgb = src.read()
            if rgb is None:
                time.sleep(0.03)
                continue
            q = mean_joints([arm.read_joints()])
            tip = _tip(calib, q)
            near = None
            if tip is not None and marks:
                near = min(marks, key=lambda i: np.hypot(*(np.array(marks[i]) - tip[:2])))
            lines = [
                f"{args.arm} 끝: "
                + (f"({tip[0]:.0f}, {tip[1]:.0f}, {tip[2]:.0f}) mm" if tip is not None else "?"),
                f"가까운 마커 {near}  기록 {len(rows)}개",
                msg,
            ]
            cv2.imshow("robot_calib check", _draw(rgb[:, :, ::-1], lines, marks, h, near, tip))
            k = cv2.waitKey(30) & 0xFF
            if k in (ord("q"), 27):
                break
            if k == ord("m"):
                marks, cam_rows, _ = _snapshot_all(cal, srcs, ids, args.max_diff_mm)
                msg = cams_text(cam_rows)
            elif k == ord("t"):
                msg = tq.press()
            elif k == ord(" ") and near is not None:
                qq = read_q(arm)
                t = calib.tcp_table(qq)
                d = t - np.array([*marks[near], 0.0])
                rows.append({"id": near, "xy": float(np.hypot(d[0], d[1])), "z": float(d[2])})
                msg = f"마커 {near}: 평면 {rows[-1]['xy']:.1f} mm, 높이 {d[2]:+.1f} mm"
    finally:
        cv2.destroyAllWindows()
        for s in srcs.values():
            s.close()
        arm.close()
    if rows:
        xy = [r["xy"] for r in rows]
        print(f"확인 {len(rows)}점: 평면 평균 {np.mean(xy):.1f} · 최대 {np.max(xy):.1f} mm")
        for r in rows:
            print(f"  마커 {r['id']}: 평면 {r['xy']:.1f}, 높이 {r['z']:+.1f}")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        p = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{args.arm}_check.json"
        p.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(f"저장: {p}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="카메라-로봇팔 좌표 보정 (#9)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="그리퍼 끝을 마커 · 상자에 대고 관절 각도 모으기")
    c.add_argument("--arm", default="follower_1")
    c.add_argument("--box-mm", type=float, default=None, help="상자 높이 (자로 잰 값)")
    f = sub.add_parser("fit", help="모은 점으로 보정값 맞추기")
    f.add_argument("points")
    f.add_argument("--holdout", type=int, default=2, help="확인용으로 남길 마커 점 수")
    f.add_argument("--no-offsets", action="store_true", help="관절 영점은 맞추지 않음")
    f.add_argument("--save", action="store_true", help="config/robot_calibration.yaml 에 저장")
    k = sub.add_parser("check", help="보정 확인: 끝을 마커에 대고 오차 재기")
    k.add_argument("--arm", default="follower_1")
    for s in (c, k):
        s.add_argument(
            "--cams", default="0,1", help="HP60C 번호, 첫 번째가 화면 (0 = 위, 1 = 측면)"
        )
        s.add_argument("--max-diff-mm", type=float, default=MAX_CAM_DIFF_MM)
        s.add_argument("--ids", default=DEFAULT_IDS)
    args = ap.parse_args(argv)
    {"collect": cmd_collect, "fit": cmd_fit, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    main()
